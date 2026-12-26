"""Regression guards for the 2026-12-26 CoreQuant / TG runtime log."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault('BLADE_HEADLESS', '1')
os.environ.setdefault('OKOOO_ROUTE', 'direct')

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
okooo = importlib.import_module('okooo_mobile_cs')

JC31 = {
    '1-0': 6.5, '2-0': 8.0, '2-1': 7.5, '3-0': 15.0, '3-1': 14.0, '3-2': 18.0,
    '4-0': 30.0, '4-1': 28.0, '4-2': 32.0, '5-0': 50.0, '5-1': 48.0, '5-2': 55.0,
    '胜其它': 20.0,
    '0-0': 9.0, '1-1': 6.0, '2-2': 12.0, '3-3': 40.0, '平其它': 80.0,
    '0-1': 7.0, '0-2': 9.5, '1-2': 8.5, '0-3': 16.0, '1-3': 15.0, '2-3': 19.0,
    '0-4': 35.0, '1-4': 30.0, '2-4': 34.0, '0-5': 60.0, '1-5': 55.0, '2-5': 70.0,
    '负其它': 22.0,
}
# 市场 25 项：竞彩独有的 5 球档和三个其它格没有独立报价。
MARKET25 = {
    key: odd for key, odd in JC31.items()
    if key not in ('胜其它', '平其它', '负其它', '5-2', '2-5', '5-1')
}


def test_empty_heal_does_not_fill_home_anchors_on_away_match() -> None:
    healed = app.sanitize_routing_payload(
        {'first_choice': '', 'secondary_choice': ''},
        true_iron_anchors=['1-0', '1-3'],
        legal_scores={'first_choice': '', 'secondary_choice': ''},
        direction='客胜',
    )
    assert healed['first_choice'] == ''
    assert healed['secondary_choice'] == ''


def test_empty_heal_accepts_recognizer_scores_that_fit_direction() -> None:
    healed = app.sanitize_routing_payload(
        {'first_choice': '', 'secondary_choice': ''},
        true_iron_anchors=['1-0', '1-3'],
        legal_scores={'first_choice': '0-2', 'secondary_choice': '0-3'},
        direction='客胜',
    )
    assert healed['first_choice'] == '0-2'
    assert healed['secondary_choice'] == '0-3'


def test_heal_replaces_conflicting_scores_with_legal_recognizer_scores() -> None:
    healed = app.sanitize_routing_payload(
        {'first_choice': '1-0', 'secondary_choice': '2-0'},
        legal_scores={'first_choice': '0-2', 'secondary_choice': '0-3'},
        direction='客胜',
    )
    assert healed['first_choice'] == '0-2'
    assert healed['secondary_choice'] == '0-3'


def test_heal_keeps_conflict_empty_when_no_legal_score() -> None:
    healed = app.sanitize_routing_payload(
        {'first_choice': '1-0', 'secondary_choice': '2-0'},
        legal_scores={'first_choice': '', 'secondary_choice': ''},
        direction='客胜',
    )
    assert healed['first_choice'] == ''
    assert healed['secondary_choice'] == ''


def test_direction_prior_stays_equal_without_ah_signal() -> None:
    result = app.compute_full_dimension_smoothness([])
    prior = result['direction_prior']
    assert prior['home'] == prior['draw'] == prior['away']
    assert abs(float(prior['home']) - 0.3333) < 0.0001


def test_structural_other_cells_are_not_a_market_fetch_gap() -> None:
    pack = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(
        [],
        lam_home=1.2,
        lam_away=1.6,
        jc_score_odds=JC31,
        extra_market_odds=MARKET25,
    )
    audit = pipe.DeepSeekAnalyzer.audit_theo_mkt_31_rows(
        pack['rows'],
        sources={
            'market_page': 25,
            'jc_score_odds': 31,
            'market_scores': list(MARKET25),
            'jc_scores': list(JC31),
            'frozen_lambda': '1.2/1.6',
        },
    )
    assert audit['complete'] is True, audit['missing']
    assert set(audit['market_absent_by_design']) >= {'胜其它', '平其它', '负其它'}
    for cell in ('胜其它', '平其它', '负其它'):
        why = audit['missing_sources'][cell]
        assert '市场盘没有这一格' in why
        assert '不补零' in why
        assert '都不含' not in why


def test_market_gap_directory_never_falls_back_to_empty() -> None:
    assert pipe.market_gap_directory()
    assert {'胜其它', '平其它', '负其它'} <= set(pipe.market_gap_directory())


def test_quoted_market_count_ignores_merged_empty_cells() -> None:
    merged = {key: MARKET25.get(key) for key in JC31}
    count, keys = app._quoted_cs_count(merged)
    assert count == 25
    assert '胜其它' not in keys
    assert app._quoted_cs_count(JC31)[0] == 31


def test_api_quotes_are_the_market_side_when_the_match_used_api() -> None:
    holder = {
        'api_football_usage': {'used': True},
        'api_football_market': {'correct_score': {'0-2': 8.4, '0-3': 12.1, '胜其它': 0}},
        'correct_score_books_avg': MARKET25,
        'jc_score_odds': JC31,
    }
    market, jc = app._arbitration_cs_maps(holder)
    assert set(market) == {'0-2', '0-3'}
    assert jc['胜其它'] == 20.0


def test_api_boards_are_not_reported_missing_when_okooo_top_level_is_empty() -> None:
    payload = {
        'api_football_market': {'asian_handicap': -0.75, 'ou_line': 2.5},
        'six_market_mobile': {
            'asian_handicap': None,
            'ou_line': None,
            'odds_1x2': {'home': 1.91, 'draw': 3.86, 'away': 2.8},
            'jc_handicap': -1.0,
            'total_goals_odds': {'2': 3.4},
            'htft_odds': {'胜胜': 3.1},
            'api_football_boards': {'asian_handicap': -0.75, 'ou_line': 2.5},
        },
    }
    gaps = pipe.DeepSeekAnalyzer.six_market_gaps(pipe.DeepSeekAnalyzer.six_market_union(payload))
    assert '亚盘让球' not in gaps
    assert '大小球' not in gaps


def test_six_market_union_lifts_api_football_ah_and_ou() -> None:
    payload = {
        'six_market_mobile': {
            'odds_1x2': {'home': 2.1, 'draw': 3.2, 'away': 3.4},
            'asian_handicap': None,
            'ou_line': None,
            'jc_handicap': -1.0,
            'total_goals_odds': {'2': 3.4},
            'htft_odds': {'胜胜': 3.1},
            'api_football_boards': {
                'asian_handicap': -0.5,
                'ou_line': 2.5,
            },
        }
    }
    union = pipe.DeepSeekAnalyzer.six_market_union(payload)
    assert union['asian_handicap'] == -0.5
    assert union['ou_line'] == 2.5
    assert pipe.DeepSeekAnalyzer.six_market_gaps(union) == []


def test_send_without_chat_id_does_not_latch_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[object] = []
    monkeypatch.setattr(app, '_tg_post', lambda url, payload: sent.append(payload) or True)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '')
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE', {'captured': '', 'printed': ''})
    monkeypatch.setattr(app, 'resolve_tg_chat_id_path', lambda path=None: '/nonexistent/tg_chat_id.txt')
    app.reset_tg_delivery_state()
    assert app.send_tg('阶段2研判正文已经生成，长度足够。') is False
    assert sent == []
    assert app.tg_delivery_disabled() is False
    assert app.tg_last_delivery_reason() == '缺少 chat_id'
    app.capture_tg_chat_id(8239001084, persist=False)
    monkeypatch.setattr(app, '_tg_post', lambda url, payload: sent.append(payload) or True)
    assert app.send_tg('会话记下之后这一条应该发出去。') is True
    assert sent
    app.reset_tg_delivery_state()


def test_scheduled_auto_run_still_skips_when_file_lock_held(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(app, 'acquire_auto_run_file_lock', lambda: None)
    called = {'matches': 0}
    monkeypatch.setattr(app, 'get_official_matches', lambda: called.__setitem__('matches', 1) or [])
    app.auto_run(wait_for_lock=False)
    assert called['matches'] == 0
    assert '本次跳过' in capsys.readouterr().out


def test_user_analyze_waits_until_file_lock_is_free(monkeypatch: pytest.MonkeyPatch) -> None:
    locks = [None, None, 'DEGRADED']
    sleeps: list[float] = []
    monkeypatch.setattr(app, 'acquire_auto_run_file_lock', lambda: locks.pop(0))
    monkeypatch.setattr(app.time, 'sleep', lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(app, 'release_auto_run_file_lock', lambda handle: None)
    monkeypatch.setattr(app, 'send_tg', lambda text, parse_mode=None: True)
    monkeypatch.setattr(app, 'clean_old_data', lambda: None)
    monkeypatch.setattr(app, 'get_official_matches', list)
    monkeypatch.setattr(app, 'reset_matrix_500_board_cache', lambda: None)
    monkeypatch.setattr(app, 'prefetch_matrix_500_board', lambda: None)
    app.auto_run(wait_for_lock=True)
    assert sleeps == [2, 2]
    assert locks == []


def test_okooo_cs_block_is_disclosed_not_parsed_as_scores() -> None:
    blocked = {
        'available': False,
        'reason': 'external_okooo_mobile_cs_fetch_failed',
        'odds': {},
        'stage': 'fetch_failed',
    }
    assert blocked['available'] is False
    assert blocked['odds'] == {}
    # 解析器拿到拦截页时不能把标题当成波胆。
    parsed = okooo._parse_cs_datatable('<html><title>405</title><body>blocked</body></html>')
    assert not (parsed or {}).get('page_avg')
