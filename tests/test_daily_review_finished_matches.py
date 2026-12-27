"""每日学习报告和 12:00 准确率报告必须读到已经落盘的完场与接口数据。"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')

MARKET = {
    'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
    'asian_handicap': -0.50,
    'asian_handicap_label': '-0.50',
    'asian_handicap_odds': {'home': 1.95, 'away': 1.93},
    'ou_line': 2.50,
    'ou_over': 2.20,
    'ou_under': 1.70,
    'total_goals': {'4球': 4.10, '1球': 3.20},
    'scores': {'1-0': 6.50, '4-0': 21.00},
    'correct_score': {'1-0': 6.50, '4-0': 21.00},
}


def _stamp(hours_ago=None, clock=None):
    now = app._review_now()
    if clock is not None:
        day = now.date() if clock[0] == 'today' else (now.date() - timedelta(days=1))
        return f'{day.isoformat()} {clock[1]}'
    moment = now - timedelta(hours=hours_ago or 16)
    return moment.strftime('%Y-%m-%d %H:%M')


def _used_row(**extra):
    kickoff = extra.pop('kickoff', None) or _stamp(clock=('yesterday', '20:00'))
    row = {
        'match': '布拉加 vs 维塞乌',
        'time': kickoff,
        'match_time': kickoff,
        'actual_score': '4-0',
        'result_source': 'api_football',
        'status': 'completed',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': dict(MARKET),
        'analysis_invalid': False,
    }
    row.update(extra)
    return row


def _run_learning(history):
    sent: list[str] = []
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'send_tg', side_effect=lambda text, **kwargs: sent.append(str(text)) or True), \
         mock.patch.object(app, 'train_daily_poisson', return_value=(True, 'local_poisson', 1, 1)), \
         mock.patch.object(app, '_dl_fetch_yesterday_results', return_value={
             'updated': 0, 'skipped': 0, 'failed': 0, 'details': [],
         }), \
         mock.patch.object(app.os.path, 'exists', return_value=True), \
         contextlib.redirect_stdout(io.StringIO()), \
         contextlib.redirect_stderr(io.StringIO()):
        text = app.daily_result_learning_report()
    return text, sent


def _run_noon(history):
    sent: list[str] = []
    with mock.patch.object(app, 'auto_run', return_value=None), \
         mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'send_tg', side_effect=lambda text, **kwargs: sent.append(str(text)) or True), \
         mock.patch.object(app, '_dl_fetch_yesterday_results', return_value={
             'updated': 0, 'skipped': 0, 'failed': 0, 'details': [],
         }), \
         mock.patch.object(app.os.path, 'exists', return_value=True), \
         contextlib.redirect_stdout(io.StringIO()), \
         contextlib.redirect_stderr(io.StringIO()):
        text = app.daily_noon_analysis_report()
    return text, sent


def test_learning_and_noon_list_finished_api_fields() -> None:
    history = {'m1': _used_row()}
    learn, learn_sent = _run_learning(history)
    noon, noon_sent = _run_noon(history)
    for body in (learn, noon, '\n'.join(learn_sent), '\n'.join(noon_sent)):
        assert '没有可复盘的完场' not in body
        assert '暂无已完赛数据' not in body
        assert '布拉加 vs 维塞乌' in body
        assert '本场已用 API-Football' in body
        assert '胜平负：' in body
        assert '亚盘：' in body
        assert '盘口 -0.50' in body
        assert '主 1.95' in body
        assert '客 1.93' in body
        assert '大小球：' in body
        assert '盘口 2.50' in body
        assert '大 2.20' in body
        assert '小 1.70' in body
        assert '小球' in body
        assert '总进球：' in body
        assert '波胆：' in body
        assert '1-0 6.50' in body
        assert '\u94c1\u5f8b' not in body
    assert '赛果：胜；客赢盘；小球' in learn
    assert '赛果：胜；客赢盘；小球' in noon
    assert '完场 1 场' in noon
    assert '胜平负核对 1/1，100.00%' in noon


def test_match_time_only_and_today_overnight_are_reviewed() -> None:
    now = app._review_now()
    overnight_kick = now - timedelta(hours=3)
    if overnight_kick.date() != now.date():
        overnight_kick = now.replace(hour=0, minute=1, second=0, microsecond=0)
        if overnight_kick > now:
            overnight_kick = now - timedelta(minutes=5)
    overnight = _used_row(
        match='吉维森特 vs 阿罗卡',
        kickoff=overnight_kick.strftime('%Y-%m-%d %H:%M'),
        actual_score='1-0',
    )
    evening = _used_row(time='', match_time=_stamp(clock=('yesterday', '20:00')))
    history = {'night': overnight, 'eve': evening}
    collected = app.collect_finished_review_matches(history)
    assert set(collected) == {'night', 'eve'}
    learn, _sent = _run_learning(history)
    noon, _noon_sent = _run_noon(history)
    for body in (learn, noon):
        assert '吉维森特 vs 阿罗卡' in body
        assert '布拉加 vs 维塞乌' in body
        assert '没有可复盘的完场' not in body


def test_bundle_market_enters_review_when_top_level_missing() -> None:
    row = _used_row()
    market = row.pop('api_football_market')
    usage = row.pop('api_football_usage')
    row['pipeline_report_bundle'] = {
        'ds_payload': {
            'api_football_market': market,
            'api_football_usage': usage,
        },
    }
    facts = app._review_match_facts(row)
    assert '本场已用 API-Football' in facts
    assert '胜 1.70' in facts
    assert '盘口 -0.50' in facts
    assert '大 2.20' in facts
    learn, _sent = _run_learning({'m1': row})
    assert '胜 1.70' in learn
    assert '接口胜平负未取到' not in learn


def test_missing_ou_is_disclosed_and_not_replaced_by_total_goals() -> None:
    row = _used_row()
    market = dict(MARKET)
    for key in ('ou_line', 'ou_over', 'ou_under'):
        market.pop(key)
    row['api_football_market'] = market
    facts = app._review_match_facts(row)
    assert '接口大小球未取到' in facts
    assert '大小球：大球' not in facts
    assert '大小球：小球' not in facts
    learn, _sent = _run_learning({'m1': row})
    noon, _noon_sent = _run_noon({'m1': row})
    for body in (learn, noon):
        assert '接口大小球未取到' in body
        assert '总进球：' in body


def test_unused_finished_match_is_invalid_and_not_filled_from_other_sources() -> None:
    row = {
        'match': '甲 vs 乙',
        'time': _stamp(clock=('yesterday', '19:30')),
        'match_time': _stamp(clock=('yesterday', '19:30')),
        'actual_score': '2-1',
        'status': 'completed',
        'api_football_usage': {'used': False, 'reason': '未取到'},
        'analysis_invalid': True,
        'odds_1x2': {'Home': 1.50, 'Draw': 3.40, 'Away': 5.00},
        'ou_line': 2.5,
        'ou_over': 1.80,
        'ou_under': 2.00,
    }
    learn, _sent = _run_learning({'u1': row})
    noon, _noon_sent = _run_noon({'u1': row})
    for body in (learn, noon):
        assert '甲 vs 乙' in body
        assert '分析无效' in body
        assert '1.50' not in body
        assert '胜平负：胜' not in body


def test_empty_history_does_not_invent_matches() -> None:
    learn, _sent = _run_learning({})
    noon, noon_sent = _run_noon({})
    assert '没有可复盘的完场' in learn
    assert '暂无已完赛数据' in noon
    assert '暂无已完赛数据' in '\n'.join(noon_sent)
    assert '布拉加' not in learn
    assert '布拉加' not in noon


def test_clean_old_data_keeps_finished_match_until_review(tmp_path, monkeypatch) -> None:
    kickoff = (app._review_now() - timedelta(hours=30)).strftime('%Y-%m-%d %H:%M')
    history = {
        'keep': _used_row(kickoff=kickoff),
        'drop': _used_row(
            match='旧场 vs 旧场',
            kickoff=(app._review_now() - timedelta(hours=50)).strftime('%Y-%m-%d %H:%M'),
        ),
    }
    path = tmp_path / 'match_history.json'
    path.write_text(json.dumps(history, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(path))
    app.clean_old_data()
    kept = json.loads(path.read_text(encoding='utf-8'))
    assert 'keep' in kept
    assert kept['keep']['api_football_market']['ou_line'] == 2.50
    assert 'drop' not in kept


def test_single_match_cache_clear_does_not_erase_history_api_fields(tmp_path, monkeypatch) -> None:
    path = tmp_path / 'match_history.json'
    history = {'m1': _used_row()}
    path.write_text(json.dumps(history, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(path))
    app._clear_finished_match_scrape_cache(okooo_match_id='1338031', fid='m1')
    kept = json.loads(path.read_text(encoding='utf-8'))
    assert kept['m1']['api_football_market']['match_winner']['Home'] == 1.70
    assert kept['m1']['actual_score'] == '4-0'
