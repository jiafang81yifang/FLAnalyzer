"""复盘与机器学习逐项比对 API-Football 赛果，只把正确项标绿。"""
from __future__ import annotations

import contextlib
import copy
import importlib
import io
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    app = importlib.import_module('app_v84_hermes')

import blade_ml_engine as engine
import result_comparison as rc


def fixture(home=2, away=1, status='FT', fid=123):
    return {
        'fixture': {'id': fid, 'status': {'short': status}},
        'goals': {'home': home, 'away': away},
        'score': {
            'fulltime': {'home': home, 'away': away},
            'halftime': {'home': 1, 'away': 0},
        },
    }


def record(finished=True):
    kickoff = (app._review_now() - timedelta(hours=4)).strftime('%Y-%m-%d %H:%M')
    if kickoff.endswith('22:00'):
        kickoff = kickoff[:-5] + '21:59'
    rec = {
        'match': '周六001 甲队 vs 乙队',
        'time': kickoff,
        'match_time': kickoff,
        'status': 'completed' if finished else 'pending',
        'actual_score': '2-1' if finished else '',
        'predicted_score': '2-1',
        'second_score': '0-0',
        'api_football_usage': {'used': True, 'fixture_id': '123'},
        'api_football_market': {
            'fixture_id': '123',
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -0.75,
            'asian_handicap_odds': {'home': 1.90, 'away': 2.00},
            'ou_line': 2.50,
            'ou_over': 1.80,
            'ou_under': 2.00,
            'ou_quotes': {'3.00': {'over': 2.10, 'under': 1.70}},
            'total_goals': {'3球': 3.20, '1球': 5.00},
            'correct_score': {'1-0': 6.50, '2-1': 7.00},
        },
        'ml_prediction': {
            'enabled': True,
            'reference': rc.ml_reference_snapshot({
                'available': True,
                'poisson_lambda': {'home': 1.5, 'away': 1.0},
                'top_scores': [('1-1', 0.12), ('2-1', 0.10)],
            }),
        },
    }
    if finished:
        rec['api_football_result'] = rc.parse_fixture_result(fixture())
    return rec


def rows(rec):
    return {row['key']: row for row in rc.compare(rec)['rows']}


class Response:
    status_code = 200

    def __init__(self, items, errors=None):
        self.items = items
        self.errors = errors or []

    def json(self):
        return {'response': self.items, 'errors': self.errors}


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    path = tmp_path / 'history.json'
    monkeypatch.setattr(app, 'HISTORY_FILE', str(path))
    monkeypatch.setattr(app, 'api_football_key_usable', lambda: True)
    monkeypatch.setattr(app, '_API_RESULT_CACHE', {})
    monkeypatch.setattr(app, '_FETCH_FAIL_COOLDOWN', {})
    monkeypatch.setattr(app, 'update_feature_result_in_db', lambda *a, **k: True)

    def no_okooo(*args, **kwargs):
        raise AssertionError('实际赛果不得读取澳客')

    monkeypatch.setattr(app, 'fetch_score_from_okooo', no_okooo)
    return path


def test_each_market_is_compared_separately():
    got = rows(record())
    for key in ('score_first', 'wdl', 'ou', 'total_goals', 'ah', 'ml_score_second', 'ml_wdl'):
        assert got[key]['correct'] is True, key
    for key in ('score_second', 'market_score', 'ml_score_first'):
        assert got[key]['correct'] is False, key
    assert got['ou_3']['correct'] is None
    assert got['ou_3']['status'] == '走盘'
    text = '\n'.join(rc.text_lines(record()))
    green = [line for line in text.splitlines() if rc.GREEN in line]
    assert len(green) == sum(row['correct'] is True for row in got.values())
    assert all('｜正确' in line for line in green)
    rendered = rc.html_table(record())
    assert rendered.count('data-correct="true"') == len(green)


@pytest.mark.parametrize('change', [
    {'api_football_result': None, 'result_source': '澳客网'},
    {'api_football_result': {'source': 'okooo', 'status': 'FT', 'score': '2-1'}},
    {'api_football_result': {'source': 'api_football', 'status': '2H', 'score': '2-1'}},
    {'api_football_result': {'source': 'api_football', 'status': 'FT', 'score': '2-1', 'fixture_id': '999'}},
])
def test_unverified_actual_results_are_never_green(change):
    rec = record()
    rec.update(change)
    assert rc.GREEN not in '\n'.join(rc.text_lines(rec))
    assert 'data-correct="true"' not in rc.html_table(rec)
    assert engine._parse_completed_score(rec) is None


def test_missing_predictions_and_invalid_analysis_are_not_green():
    rec = record()
    rec['predicted_score'] = ''
    rec['first_score'] = '2-1'
    rec['second_score'] = ''
    got = rows(rec)
    assert got['score_first']['correct'] is None
    assert got['score_second']['correct'] is None
    rec['analysis_invalid'] = True
    assert all(row['correct'] is None for row in rc.compare(rec)['rows'])
    assert rc.GREEN not in '\n'.join(rc.text_lines(rec))


def test_only_finished_regulation_scores_are_used():
    assert rc.parse_fixture_result(fixture(status='2H')) is None
    item = fixture(status='AET')
    item['goals'] = {'home': 3, 'away': 1}
    assert rc.parse_fixture_result(item)['score'] == '2-1'
    item['score']['fulltime'] = {'home': None, 'away': None}
    assert rc.parse_fixture_result(item) is None
    assert rc.parse_fixture_result(fixture(0, 0))['score'] == '0-0'


def test_missing_over_under_is_not_replaced_by_total_goals():
    rec = record()
    market = rec['api_football_market']
    for key in ('ou_line', 'ou_over', 'ou_under', 'ou_quotes'):
        market.pop(key)
    got = rows(rec)
    assert got['ou']['correct'] is None
    assert got['ml_ou']['correct'] is None
    assert got['total_goals']['correct'] is True


def test_fetch_uses_api_football_and_rejects_other_fixtures(isolated, monkeypatch):
    calls = []

    def get(url, **kwargs):
        calls.append((url, kwargs.get('params')))
        return Response([fixture(fid=999), fixture()])

    monkeypatch.setattr(app, 'safe_api_get', get)
    learned = []
    sent = []
    monkeypatch.setattr(app, 'learn_completed_match', lambda fid, info, notify=True: learned.append(fid))
    monkeypatch.setattr(app, 'send_tg', lambda text, **kw: sent.append(text))
    rec = record(finished=False)
    assert app.auto_fetch_result_for_match('ok1', rec, notify=True)
    assert calls == [('https://v3.football.api-sports.io/fixtures', {'id': '123'})]
    assert rec['actual_score'] == '2-1'
    assert rec['result_source'] == 'api_football'
    assert learned == ['ok1']
    assert rc.GREEN in sent[0]
    assert engine._parse_completed_score(rec) == (2, 1)


def test_api_failure_does_not_fall_back(isolated, monkeypatch):
    monkeypatch.setattr(app, 'safe_api_get', lambda *a, **k: None)
    rec = record(finished=False)
    assert app.auto_fetch_result_for_match('ok1', rec, notify=False) is False
    assert rec['status'] == 'pending'
    assert not rc.actual_result(rec)


def test_legacy_completed_record_is_backfilled_and_persisted(isolated, monkeypatch):
    rec = record()
    rec.pop('api_football_result')
    rec['actual_score'] = '0-3'
    rec['result_source'] = '澳客网'
    isolated.write_text(json.dumps({'ok1': rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'safe_api_get', lambda *a, **k: Response([fixture()]))
    data = app.load_json(str(isolated))
    assert app._sync_api_football_results(data) == 1
    saved = json.loads(isolated.read_text(encoding='utf-8'))['ok1']
    assert saved['actual_score'] == '2-1'
    assert saved['api_football_result']['source'] == 'api_football'


def test_review_and_learning_reports_survive_telegram_filtering():
    first = record()
    second = copy.deepcopy(first)
    second['match'] = '周六002 丙队 vs 丁队'
    batch = {'1': first, '2': second}
    report = app._api_football_review_report(batch, '复盘')
    learning = '\n'.join(app.DeepSeekAnalyzer.format_matrix_learning_tg_lines(first, '2-1'))
    for text, count in ((report, 2), (learning, 1), (rc.batch_text(batch), 2)):
        cleaned = app.DeepSeekAnalyzer.strip_judgment_tg_suppressed_sections(text)
        cleaned = app.DeepSeekAnalyzer.collapse_repeated_judgment_blocks(cleaned)
        assert cleaned.count('赛果比对：') == count
        assert cleaned.count('比对·首选比分：预测 2-1｜实际 2-1｜正确 🟢') == count


def test_generated_green_marks_are_replaced_and_html_is_escaped():
    rec = record()
    rec['predicted_score'] = '0-1'
    rec['match'] = '<script>x</script>'
    text = app._with_comparison('模型结论 🟢', rec, single=True)
    assert '模型结论 🟢' not in text
    assert '比对·首选比分：预测 0-1｜实际 2-1｜错误' in text
    rendered = rc.html_table(rec)
    assert '<script>' not in rendered
    assert '&lt;script&gt;' in rendered
