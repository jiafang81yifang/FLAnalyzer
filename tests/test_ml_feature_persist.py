"""r13 实机日志：分析阶段写了 `fund_*`/`zs_*`，完场取分时却是「特征0」。

用户日志里每一场都是同一行：

    [本场机器学习] 周六020 完场1-2 训练未训练（特征0：本场没有可用的特征向量） 样本1 特征0

而同一场分析阶段明明写了 7 个 `fund_` + 14 个 `zs_` + 主客必发增益。三个断点：

1. **写库主键缺失** —— `analyze_match` 组装的 `history[str(fid)]` 里没有
   `fixture_id`/`id`，`save_features_to_db` 取不到主键就 `return False`，且
   调用方把 False 当普通返回值丢掉。本场特征一条都没进 `match_features`。
2. **完场取分只写赛果** —— `update_match_result` → `update_feature_result_in_db`
   用 `INSERT ... ON CONFLICT` 只带赛果列，`feature_json` 为 NULL。于是库里
   有行（`--diagnose` 的 `match_features=118` 就是这类行）但没有任何特征列。
3. **日志把「契约不收」说成「没有特征」** —— 落盘的是分析特征向量，训练契约
   仍是四列 λ。单场入口必须按这四列决定是否入训练集：四列齐全就入，缺列点名，
   特征为空仍写「特征0」。

这里钉住的是：特征能落盘、读得回；四列齐全的完场样本入训练集；缺列不编造；
以及特征真的为空时仍然是「特征0」。
"""
from __future__ import annotations

import importlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
engine = importlib.import_module('blade_ml_engine')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


@pytest.fixture(autouse=True)
def isolated_feature_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """每个用例一个独立的特征库 + 历史文件，别读到仓库里那份。"""
    monkeypatch.setenv('BLADE_HEADLESS', '1')
    monkeypatch.setenv('MODELS_DIR', str(tmp_path / 'models'))
    monkeypatch.delenv('FEATURE_DB_PATH', raising=False)
    monkeypatch.delenv('FEATURE_DB_FILE', raising=False)
    monkeypatch.delenv('FLANALYZER_MODELS_DIR', raising=False)
    monkeypatch.setattr(app, 'HISTORY_FILE', str(tmp_path / 'match_history.json'))
    yield


def _analysis_feature_vector() -> dict[str, float]:
    """分析阶段真实的形状：7 个 fund_ + 14 个 zs_ + 必发增益 + 基础特征。"""
    fv: dict[str, float] = {'lam_hist_bias_factor': 1.02, 'feature_total_count': 26}
    fv.update({f'fund_{name}': float(index) for index, name in enumerate(
        ('home_rest_days', 'away_rest_days', 'home_strength', 'away_strength',
         'injury_home_n', 'injury_away_n', 'referee_strict'),
    )})
    fv.update({f'zs_{name}': float(index) for index, name in enumerate(
        ('trap_hot_n', 'defensive_value_n', 'tail_mispricing_n', 'neutral_no_evidence_n',
         'overround_avg', 'bias_anchor_mean', 'bias_tail_mean', 'edge_max', 'kelly_mean',
         'kelly_std', 'fair_prob_top', 'score_n', 'books_n', 'available'),
    )})
    fv['bf_lambda_gain_home'] = 0.5
    fv['bf_lambda_gain_away'] = 0.0
    return fv


def _read_row(fixture_id: str) -> dict:
    with sqlite3.connect(app.resolve_feature_db_path()) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            'SELECT * FROM match_features WHERE fixture_id=?', (fixture_id,),
        ).fetchone()
    return dict(row) if row is not None else {}


def _history_record(fid: str, feature_vector: dict) -> dict:
    """`analyze_match` 组装出来的 history 记录形状（含本次修复新增的主键）。"""
    return {
        'match': '周六020',
        'home_team': '甲',
        'away_team': '乙',
        'time': '2026-12-05 20:00',
        'league': '测试联赛',
        'status': 'pending',
        'actual_score': '➖',
        'predicted_score': '2-1',
        'second_score': '1-1',
        'fixture_id': fid,
        'fixture_id_500': '1430592',
        'okooo_match_id': '1341682',
        'lam_h': 1.95,
        'lam_a': 1.19,
        'lambda_home': 1.9693,
        'lambda_away': 1.1901,
        'ou_line': 2.5,
        'asian_handicap': -0.5,
        'feature_vector': feature_vector,
    }


# --------------------------------------------------------------------------- #
# 用例 A：分析阶段写入含 fund_*/zs_* 的特征，完场取分时读得到、数量一致
# --------------------------------------------------------------------------- #
def test_analysis_features_are_readable_at_score_time() -> None:
    """写入侧 `save_features_to_db` 与完场读取侧必须看到同一批键。"""
    fid = 'm-persist-A'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)

    app.save_json(app.HISTORY_FILE, {fid: record})
    assert app.save_features_to_db(record, fv) is True

    # 分析阶段写完就能读到；这是 --diagnose「特征库场次」之外的按场读数。
    assert app._stored_feature_count(fid) == len(fv)

    # 完场取分：只更新赛果，不许把已有特征行冲掉。
    app.update_match_result(record, '1-2', status='completed', source='澳客网')

    row = _read_row(fid)
    assert row, '完场取分后特征行必须还在'
    payload = json.loads(row['feature_json'] or '{}')
    assert len(payload) == len(fv)
    assert sorted(payload) == sorted(fv)
    # `fund_*` / `zs_*` 必须在库里逐项可见（不是被白名单滤掉）。
    assert {k for k in payload if k.startswith('fund_')} == {k for k in fv if k.startswith('fund_')}
    assert {k for k in payload if k.startswith('zs_')} == {k for k in fv if k.startswith('zs_')}
    # 动态列也真的落到了 SQLite 表结构里，不只是 feature_json 里有字符串。
    for key in ('fund_home_rest_days', 'zs_trap_hot_n', 'bf_lambda_gain_home'):
        assert f'feat_{key}' in row, f'{key} 没有对应的动态列'
        assert row[f'feat_{key}'] == pytest.approx(fv[key])


def test_history_record_carries_the_feature_store_primary_key() -> None:
    """`analyze_match` 必须把 fid 落成 `fixture_id`，否则写库恒 False（r13 断点 1）。

    用 AST 定位 `history[str(fid)] = {...}` 这个字面量，不钉行号：只要那个 dict
    里有一项键为 `fixture_id`，就满足写库主键要求。
    """
    import ast

    tree = ast.parse(APP_SOURCE)
    targets = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Subscript):
                continue
            if not isinstance(target.value, ast.Name) or target.value.id != 'history':
                continue
            if not isinstance(node.value, ast.Dict):
                continue
            keys = [
                key.value for key in node.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]
            targets.append(keys)
    assert targets, 'analyze_match 里找不到 history[...] = {...} 的记录组装'
    assert any('fixture_id' in keys for keys in targets), (
        'history 记录里没有 fixture_id：save_features_to_db 会静默跳过，本场特征进不了特征库'
    )


def test_missing_primary_key_is_named_not_silently_dropped(capsys) -> None:
    """没有主键时写库不许一声不响：特征项数要点名。"""
    fv = _analysis_feature_vector()
    ok = app.save_features_to_db({'match': '周六020', 'feature_vector': fv}, fv)
    assert ok is False
    out = capsys.readouterr().out
    assert '没有 fixture_id' in out
    assert f'特征{len(fv)}项被跳过' in out


# --------------------------------------------------------------------------- #
# 用例 B：特征确实为空时，日志仍是「特征0」且原因精确
# --------------------------------------------------------------------------- #
def test_empty_feature_vector_still_logs_feature_zero(capsys) -> None:
    fid = 'm-empty-B'
    record = _history_record(fid, {})
    record['actual_score'] = '1-2'
    record['status'] = 'completed'
    record['result_source'] = 'api_football'
    for key in ('lam_h', 'lam_a', 'lambda_home', 'lambda_away', 'ou_line', 'asian_handicap'):
        record.pop(key, None)
    app.save_json(app.HISTORY_FILE, {fid: record})

    app.learn_completed_match(fid, record, notify=False)
    out = capsys.readouterr().out
    assert '未训练（特征0：本场没有可用的特征向量）' in out
    assert '未入训练集' not in out
    assert '落盘0' in out


def test_notification_body_admits_complete_contract_row(capsys, monkeypatch) -> None:
    """四列齐全时，TG 正文写训练已完成，入训练集 4 列。"""
    sent = []
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(app, '_ensure_deepseek_analyzer', lambda: None)

    fid = 'm-notify-F'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)
    record['actual_score'] = '1-2'
    record['status'] = 'completed'
    record['result_source'] = 'api_football'
    app.save_json(app.HISTORY_FILE, {fid: record})
    assert app.save_features_to_db(record, fv) is True

    app.learn_completed_match(fid, record, notify=True)
    capsys.readouterr()
    body = '\n'.join(sent)
    assert body, 'notify=True 应该发一条学习消息'
    assert '训练已完成' in body
    assert '本次未入训练集' not in body
    assert '入训练集4列' in body.replace(' ', '')
    assert f'落盘{len(fv)}项' in body.replace('落盘 ', '落盘')


def test_notification_body_still_says_feature_zero_when_empty(capsys, monkeypatch) -> None:
    sent = []
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(app, '_ensure_deepseek_analyzer', lambda: None)

    fid = 'm-notify-empty'
    record = _history_record(fid, {})
    record['actual_score'] = '1-2'
    record['status'] = 'completed'
    record['result_source'] = 'api_football'
    for key in ('lam_h', 'lam_a', 'lambda_home', 'lambda_away', 'ou_line', 'asian_handicap'):
        record.pop(key, None)
    app.save_json(app.HISTORY_FILE, {fid: record})

    app.learn_completed_match(fid, record, notify=True)
    capsys.readouterr()
    body = '\n'.join(sent)
    assert '本次未训练（特征 0）' in body
    assert '训练已完成' not in body


# --------------------------------------------------------------------------- #
# 用例 C：特征落盘且四列齐全 → 入训练集 4 列；缺列才写未入
# --------------------------------------------------------------------------- #
def test_persisted_features_report_count_and_contract(capsys) -> None:
    fid = 'm-contract-C'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)
    record['actual_score'] = '1-2'
    record['status'] = 'completed'
    record['result_source'] = 'api_football'
    app.save_json(app.HISTORY_FILE, {fid: record})
    assert app.save_features_to_db(record, fv) is True

    pack = app.learn_completed_match(fid, record, notify=False)
    out = capsys.readouterr().out

    assert '未入训练集' not in out
    assert '训练已完成' in out
    # 不许再把「已落盘的特征」说成「没有可用的特征向量」。
    assert '本场没有可用的特征向量' not in out
    assert pack['persisted_feature_count'] == len(fv)
    assert pack['training_contract_columns'] == app._ML_TRAINING_CONTRACT
    assert pack['feature_count'] == 4
    assert pack['admitted'] is True


def test_persisted_features_without_contract_columns_stay_out(capsys) -> None:
    """特征落盘但四列缺盘口：不编造，报告写未入训练集。"""
    fid = 'm-contract-missing'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)
    record['actual_score'] = '1-2'
    record['status'] = 'completed'
    record['result_source'] = 'api_football'
    record.pop('ou_line', None)
    record.pop('asian_handicap', None)
    app.save_json(app.HISTORY_FILE, {fid: record})
    assert app.save_features_to_db(record, fv) is True

    pack = app.learn_completed_match(fid, record, notify=False)
    out = capsys.readouterr().out
    assert '未入训练集' in out
    assert f'特征已落盘{len(fv)}项' in out
    assert '大小球盘口' in out and '亚盘盘口' in out
    assert pack['feature_count'] == 0
    assert pack['admitted'] is False
    assert 'ou_line' in pack['missing'] and 'ah_line' in pack['missing']


def test_feature_store_broken_path_is_named(capsys) -> None:
    """特征向量非空、库里却查不到：必须报「落盘失败」，不能报「没有特征」。"""
    fid = 'm-broken-D'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)
    # 刻意不写库：模拟写库静默失败的现场。
    app.save_json(app.HISTORY_FILE, {fid: record})

    app.learn_completed_match(fid, record, notify=False)
    out = capsys.readouterr().out
    assert '特征落盘失败' in out
    assert f'本场 {len(fv)} 项特征未进特征库' in out
    assert '本场没有可用的特征向量' not in out


def test_unreadable_feature_store_is_not_reported_as_absent(capsys, monkeypatch) -> None:
    """库读不到 ≠ 库里没有：措辞必须分开，不许把「未知」写成「0 项」。"""
    fid = 'm-unreadable-E'
    fv = _analysis_feature_vector()
    record = _history_record(fid, fv)
    app.save_json(app.HISTORY_FILE, {fid: record})
    # 库先建好（只是这一场还没写进去），这样「读不到」才是连接故障而不是库不存在。
    app.ensure_feature_store_table()
    assert os.path.exists(app.resolve_feature_db_path())

    def _boom():
        raise RuntimeError('db locked')

    monkeypatch.setattr(app, 'get_feature_db_conn', _boom)
    pack = app.learn_completed_match(fid, record, notify=False)
    out = capsys.readouterr().out
    assert '特征落盘未核实' in out
    assert '未进特征库' not in out
    assert pack['feature_store_unreadable'] is True


# --------------------------------------------------------------------------- #
# 契约本身：四列 λ 回归，fund_*/zs_* 从来不在训练集里
# --------------------------------------------------------------------------- #
def test_training_contract_is_still_four_lambda_columns() -> None:
    """`_extract_training_rows` 只取四列；`fund_*`/`zs_*` 不在契约里（设计如此）。"""
    row = {
        'actual_score': '1-2',
        'status': 'completed',
        'result_source': 'api_football',
        'lam_h': 1.95, 'lam_a': 1.19, 'ou_line': 2.5, 'asian_handicap': -0.5,
        'feature_vector': _analysis_feature_vector(),
    }
    rows = engine._extract_training_rows({'x': row})
    assert len(rows) == 1
    assert sorted(rows[0]) == sorted(
        ['lam_h', 'lam_a', 'ou_line', 'ah_line', 'home_goals', 'away_goals'],
    )


def test_learn_match_after_result_admits_complete_contract_row() -> None:
    """四列齐全的完场样本入训练集，特征列数是契约的 4，不是落盘项数。"""
    rec = _history_record('m-e', _analysis_feature_vector())
    rec['actual_score'] = '1-2'
    rec['status'] = 'completed'
    rec['result_source'] = 'api_football'
    pack = engine.learn_match_after_result(rec, history={'m-e': rec}, save=False)
    assert pack['admitted'] is True
    assert pack['feature_count'] == 4
