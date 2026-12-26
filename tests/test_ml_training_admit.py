"""完场样本按四列契约入训练集。

用户贴出的周六001（接口赛事编号 1593726）接口数据齐全：胜平负、亚盘、大小球、
总进球、波胆都取到了。贴文盘口是大小球 2.50、亚盘 -0.75。报告没有写出
lam_h/lam_a，先前夹具却自带 λ，并把盘口写成 3.25 / -0.25。

本文件按分析落盘路径核对：接口盘口先写入记录，再用同一条 MLE 求解写出冻结
λ，历史记录带上这些冻结值后，重跑学习应收 4 列。缺冻结 λ 时不从特征向量、
均值、零或赔率反推补。本环境没有 API 密钥，没有现场重拉 1593726。
"""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
engine = importlib.import_module('blade_ml_engine')

FIXTURE_ID = '1593726'
POSTED_OU_LINE = 2.50
POSTED_AH_LINE = -0.75
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def _correct_scores_28() -> dict[str, float]:
    scores: dict[str, float] = {}
    n = 0
    for home in range(6):
        for away in range(6):
            if n >= 28:
                return scores
            scores[f'{home}-{away}'] = 7.5 + n * 0.1
            n += 1
    return scores


def _posted_api_boards() -> dict:
    """与用户贴文一致的盘口。胜平负报价贴文未写出数字，这里只作求解输入。"""
    scores = _correct_scores_28()
    return {
        'match_winner': {'Home': 1.95, 'Draw': 3.50, 'Away': 3.80},
        'asian_handicap': POSTED_AH_LINE,
        'asian_handicap_label': '-0.75',
        'asian_handicap_odds': {'home': 1.90, 'away': 1.94},
        'ou_line': POSTED_OU_LINE,
        'ou_over': 1.88,
        'ou_under': 1.96,
        'total_goals': {
            '0球': 12.0, '1球': 5.5, '2球': 3.6, '3球': 3.4,
            '4球': 4.8, '5球': 8.0, '6球': 15.0, '7+': 21.0,
        },
        'correct_score': scores,
        'scores': scores,
    }


def _freeze_lambda_onto(rec: dict, lam_h: float, lam_a: float) -> None:
    rec['frozen_lambda'] = {
        'home': float(lam_h),
        'away': float(lam_a),
        'home_key': 'lam_h',
        'away_key': 'lam_a',
        'source': 'mle_base+lambda_calibrator+frozen',
    }
    rec['lam_h'] = float(lam_h)
    rec['lam_a'] = float(lam_a)
    rec['lambda_home'] = float(lam_h)
    rec['lambda_away'] = float(lam_a)


def _analysis_persisted_record(*, nested_only: bool = False, freeze: bool = True) -> dict:
    """走分析落盘同一步：接口盘口写入记录，MLE 形成 λ，再按冻结点落盘。"""
    boards = _posted_api_boards()
    rec: dict = {
        'match': '周六001 西悉尼 vs 纽卡斯尔',
        'home_team': '西悉尼',
        'away_team': '纽卡斯尔',
        'fixture_id': FIXTURE_ID,
        'actual_score': '4-2',
        'predicted_score': '2-1',
        'second_score': '3-2',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_fixture_id': FIXTURE_ID,
    }
    ou_line, asian_handicap, odds_1x2, filled = app.apply_api_football_analysis_lines(
        None, None, {}, boards, rec,
    )
    assert '大小球' in filled and '亚盘' in filled and '胜平负' in filled
    assert ou_line == pytest.approx(POSTED_OU_LINE)
    assert asian_handicap == pytest.approx(POSTED_AH_LINE)
    if freeze:
        lam_h, lam_a = app.calc_lambda_from_odds(
            odds_1x2, app.standardize_ah_line(asian_handicap), ou_line,
        )
        mle = getattr(app.calc_lambda_from_odds, 'last_mle_result', None) or {}
        assert mle.get('success') is True
        assert lam_h is not None and lam_a is not None
        _freeze_lambda_onto(rec, lam_h, lam_a)
    rec['feature_vector'] = app.build_feature_vector(rec, {}, {})
    if nested_only:
        rec.pop('ou_line', None)
        rec.pop('asian_handicap', None)
        rec.pop('ah_line', None)
        rec.pop('ou_channel', None)
        rec.pop('ah_channel', None)
    return rec


def _history_persist_keys() -> set[str]:
    tree = ast.parse(APP_SOURCE)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Subscript)
                and isinstance(target.value, ast.Name)
                and target.value.id == 'history'
            ):
                return {
                    key.value for key in node.value.keys
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                }
    raise AssertionError('analyze_match 里找不到 history[...] = {...} 的记录组装')


@pytest.fixture(autouse=True)
def isolated_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv('BLADE_HEADLESS', '1')
    monkeypatch.setenv('MODELS_DIR', str(tmp_path / 'models'))
    monkeypatch.delenv('FEATURE_DB_PATH', raising=False)
    monkeypatch.delenv('FEATURE_DB_FILE', raising=False)
    monkeypatch.delenv('API_FOOTBALL_KEY', raising=False)
    monkeypatch.delenv('BLADE_API_FOOTBALL_KEY', raising=False)
    monkeypatch.setattr(app, 'HISTORY_FILE', str(tmp_path / 'match_history.json'))
    yield


def test_analysis_history_persist_keeps_frozen_lambda_and_api_channels() -> None:
    keys = _history_persist_keys()
    for name in (
        'lam_h', 'lam_a', 'lambda_home', 'lambda_away', 'frozen_lambda',
        'ou_line', 'asian_handicap', 'ah_line', 'ou_channel', 'ah_channel',
        'api_football_market', 'api_football_usage', 'feature_vector',
    ):
        assert name in keys, f'分析落盘缺 {name}'


def test_complete_api_finished_match_enters_four_column_contract() -> None:
    rec = _analysis_persisted_record()
    assert rec['ou_line'] == pytest.approx(POSTED_OU_LINE)
    assert rec['asian_handicap'] == pytest.approx(POSTED_AH_LINE)
    assert rec['lam_h'] is not None and rec['lam_a'] is not None
    assert rec['frozen_lambda']['home'] == pytest.approx(rec['lam_h'])
    assert rec['frozen_lambda']['away'] == pytest.approx(rec['lam_a'])
    rows = engine._extract_training_rows({FIXTURE_ID: rec})
    assert len(rows) == 1
    assert rows[0]['lam_h'] == pytest.approx(rec['lam_h'])
    assert rows[0]['lam_a'] == pytest.approx(rec['lam_a'])
    assert rows[0]['ou_line'] == pytest.approx(POSTED_OU_LINE)
    assert rows[0]['ah_line'] == pytest.approx(POSTED_AH_LINE)
    assert rows[0]['home_goals'] == 4
    assert rows[0]['away_goals'] == 2

    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is True
    assert pack['feature_count'] == 4
    assert pack['sample_count'] == 1
    assert rec['predicted_score'] == '2-1'
    assert rec['second_score'] == '3-2'


def test_nested_api_lines_admit_when_top_level_contract_keys_absent() -> None:
    """接口盘口已落在嵌套包、顶层键还没抄过去：仍按接口实测入列，不编造。"""
    rec = _analysis_persisted_record(nested_only=True)
    assert rec.get('ou_line') is None
    assert rec.get('asian_handicap') is None
    rows = engine._extract_training_rows({FIXTURE_ID: rec})
    assert len(rows) == 1
    assert rows[0]['ou_line'] == pytest.approx(POSTED_OU_LINE)
    assert rows[0]['ah_line'] == pytest.approx(POSTED_AH_LINE)
    pack = engine.learn_match_after_result(dict(rec), history={FIXTURE_ID: rec}, save=False)
    assert pack['feature_count'] == 4
    assert pack['missing'] == []


def test_okooo_lines_do_not_fill_missing_api_contract_columns() -> None:
    rec = _analysis_persisted_record(nested_only=True)
    rec['api_football_market'] = {'match_winner': _posted_api_boards()['match_winner']}
    rec['api_football_ou'] = {}
    rec['ou_line'] = 2.75
    rec['asian_handicap'] = -0.5
    rec['six_market_mobile'] = {'ou_line': 2.75, 'asian_handicap': -0.5}
    cols = engine.resolve_training_columns(rec)
    assert cols['ou_line'] is None
    assert cols['ah_line'] is None
    assert 'ou_line' in cols['missing'] and 'ah_line' in cols['missing']
    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is False
    assert pack['feature_count'] == 0


def test_missing_frozen_lambda_is_not_filled_from_feature_vector() -> None:
    rec = _analysis_persisted_record()
    rec.pop('lam_h', None)
    rec.pop('lam_a', None)
    rec.pop('lambda_home', None)
    rec.pop('lambda_away', None)
    rec.pop('frozen_lambda', None)
    assert rec['feature_vector'].get('base_lambda_home_instant') is not None
    cols = engine.resolve_training_columns(rec)
    assert cols['lam_h'] is None and cols['lam_a'] is None
    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is False
    assert pack['feature_count'] == 0


def test_frozen_lambda_block_alone_is_enough_for_training_columns() -> None:
    rec = _analysis_persisted_record()
    rec.pop('lam_h', None)
    rec.pop('lam_a', None)
    rec.pop('lambda_home', None)
    rec.pop('lambda_away', None)
    cols = engine.resolve_training_columns(rec)
    assert cols['lam_h'] == pytest.approx(rec['frozen_lambda']['home'])
    assert cols['lam_a'] == pytest.approx(rec['frozen_lambda']['away'])
    assert cols['missing'] == []


def test_learn_completed_match_report_counts_four_training_columns(capsys, monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(app, '_ensure_deepseek_analyzer', lambda: None)

    rec = _analysis_persisted_record(nested_only=True)
    app.save_json(app.HISTORY_FILE, {FIXTURE_ID: rec})
    assert app.save_features_to_db(rec, rec['feature_vector']) is True

    pack = app.learn_completed_match(FIXTURE_ID, rec, notify=True)
    out = capsys.readouterr().out
    body = '\n'.join(sent)
    assert pack['feature_count'] == 4
    assert pack['admitted'] is True
    assert '入训练集0列' not in body.replace(' ', '')
    assert '入训练集4列' in body.replace(' ', '')
    assert '本次未入训练集' not in body
    assert '训练已完成' in body
    assert '特征0' not in out
    assert rec['predicted_score'] == '2-1'
    assert rec['second_score'] == '3-2'
    stored = app.load_json(app.HISTORY_FILE)[FIXTURE_ID]
    assert stored['ou_line'] == pytest.approx(POSTED_OU_LINE)
    assert stored['asian_handicap'] == pytest.approx(POSTED_AH_LINE)


def test_rerun_learning_reads_persisted_frozen_lambda(capsys, monkeypatch) -> None:
    """完场入口若只带赛果，仍读历史里分析写下的冻结 λ，不另补。"""
    sent: list[str] = []
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(app, '_ensure_deepseek_analyzer', lambda: None)

    rec = _analysis_persisted_record()
    app.save_json(app.HISTORY_FILE, {FIXTURE_ID: rec})
    assert app.save_features_to_db(rec, rec['feature_vector']) is True

    thin = {
        'match': rec['match'],
        'fixture_id': FIXTURE_ID,
        'actual_score': '4-2',
        'predicted_score': '2-1',
        'second_score': '3-2',
        'feature_vector': rec['feature_vector'],
        'api_football_usage': rec['api_football_usage'],
    }
    pack = app.learn_completed_match(FIXTURE_ID, thin, notify=True)
    body = '\n'.join(sent)
    assert pack['admitted'] is True
    assert pack['feature_count'] == 4
    assert '入训练集4列' in body.replace(' ', '')
    assert '入训练集0列' not in body.replace(' ', '')
    capsys.readouterr()


def test_unused_api_finished_match_does_not_enter_training() -> None:
    rec = _analysis_persisted_record()
    rec['api_football_usage'] = {'used': False, 'reason': '未配置'}
    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is False
    assert pack['feature_count'] == 0
