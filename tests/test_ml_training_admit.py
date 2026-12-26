"""完场样本按四列契约入训练集。

用户贴出的周六001（接口赛事编号 1593726）接口数据齐全：胜平负、亚盘、大小球、
总进球、波胆都取到了，137 项特征也落了盘，报告却写「入训练集 0 列」。根因有两层：

1. 单场入口 `learn_match_after_result` 恒回 `feature_count: 0`，不管四列在不在；
2. `_extract_training_rows` 只读顶层 `ou_line` / `asian_handicap`，不读本场已
   落盘的 API-Football 亚盘、大小球。接口盘口只写在嵌套包里时，四列被判缺失。

本文件用夹具覆盖这条路径。本环境没有 API 密钥，没有现场重拉 1593726。
"""
from __future__ import annotations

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


def _api_market() -> dict:
    scores = _correct_scores_28()
    return {
        'match_winner': {'Home': 1.85, 'Draw': 3.70, 'Away': 3.90},
        'asian_handicap': -0.25,
        'asian_handicap_label': '-0.25',
        'asian_handicap_odds': {'home': 1.92, 'away': 1.94},
        'ou_line': 3.25,
        'ou_over': 1.90,
        'ou_under': 1.95,
        'total_goals': {
            '0球': 12.0, '1球': 5.5, '2球': 3.6, '3球': 3.4,
            '4球': 4.8, '5球': 8.0, '6球': 15.0, '7+': 21.0,
        },
        'correct_score': scores,
        'scores': scores,
    }


def _complete_finished_record(*, nested_only: bool = False) -> dict:
    market = _api_market()
    rec = {
        'match': '周六001 西悉尼 vs 纽卡斯尔',
        'home_team': '西悉尼',
        'away_team': '纽卡斯尔',
        'fixture_id': FIXTURE_ID,
        'actual_score': '4-2',
        'predicted_score': '2-1',
        'second_score': '3-2',
        'lam_h': 1.912,
        'lam_a': 1.455,
        'lambda_home': 1.9123,
        'lambda_away': 1.4551,
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': market,
        'api_football_fixture_id': FIXTURE_ID,
    }
    rec['feature_vector'] = app.build_feature_vector(rec, {}, {})
    if not nested_only:
        rec['ou_line'] = 3.25
        rec['asian_handicap'] = -0.25
        rec['ou_channel'] = 'api_football'
        rec['ah_channel'] = 'api_football'
    return rec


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


def test_complete_api_finished_match_enters_four_column_contract() -> None:
    rec = _complete_finished_record()
    rows = engine._extract_training_rows({FIXTURE_ID: rec})
    assert len(rows) == 1
    assert rows[0]['lam_h'] == pytest.approx(1.912)
    assert rows[0]['lam_a'] == pytest.approx(1.455)
    assert rows[0]['ou_line'] == pytest.approx(3.25)
    assert rows[0]['ah_line'] == pytest.approx(-0.25)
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
    rec = _complete_finished_record(nested_only=True)
    assert rec.get('ou_line') is None
    assert rec.get('asian_handicap') is None
    rows = engine._extract_training_rows({FIXTURE_ID: rec})
    assert len(rows) == 1
    assert rows[0]['ou_line'] == pytest.approx(3.25)
    assert rows[0]['ah_line'] == pytest.approx(-0.25)
    pack = engine.learn_match_after_result(dict(rec), history={FIXTURE_ID: rec}, save=False)
    assert pack['feature_count'] == 4
    assert pack['missing'] == []


def test_okooo_lines_do_not_fill_missing_api_contract_columns() -> None:
    rec = _complete_finished_record(nested_only=True)
    rec['api_football_market'] = {'match_winner': _api_market()['match_winner']}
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
    rec = _complete_finished_record()
    rec.pop('lam_h', None)
    rec.pop('lam_a', None)
    rec.pop('lambda_home', None)
    rec.pop('lambda_away', None)
    assert rec['feature_vector'].get('base_lambda_home_instant') is not None
    cols = engine.resolve_training_columns(rec)
    assert cols['lam_h'] is None and cols['lam_a'] is None
    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is False
    assert pack['feature_count'] == 0


def test_learn_completed_match_report_counts_four_training_columns(capsys, monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(text) or True)
    monkeypatch.setattr(app, '_ensure_deepseek_analyzer', lambda: None)

    rec = _complete_finished_record(nested_only=True)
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
    assert stored['ou_line'] == pytest.approx(3.25)
    assert stored['asian_handicap'] == pytest.approx(-0.25)


def test_unused_api_finished_match_does_not_enter_training() -> None:
    rec = _complete_finished_record()
    rec['api_football_usage'] = {'used': False, 'reason': '未配置'}
    pack = engine.learn_match_after_result(rec, history={FIXTURE_ID: rec}, save=False)
    assert pack['admitted'] is False
    assert pack['feature_count'] == 0
