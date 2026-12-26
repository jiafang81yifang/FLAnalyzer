"""2026-12-26 全场汇总：两个精确比分、让球结果、队名匹配、缺接口仍无效。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
funnel = importlib.import_module('four_layer_score_funnel')
gate = importlib.import_module('trap_gate_score_engine')
risk = importlib.import_module('risk_control')
af = importlib.import_module('api_football_fixtures')
ou = importlib.import_module('ou_tension')


def _market():
    return {
        'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
        'asian_handicap': -0.25,
        'asian_handicap_label': '-0.25',
        'asian_handicap_odds': {'home': 1.95, 'away': 1.95},
        'ou_line': 2.5,
        'ou_over': 1.74,
        'ou_under': 2.15,
        'total_goals': {'1球': 3.90, '2球': 3.40, '3球': 3.80},
        'correct_score': {
            '1-0': 6.20, '2-0': 6.90, '2-1': 6.80, '1-1': 7.10, '0-0': 9.50,
        },
    }


def _score_rows():
    return [
        {'score': '1-0', 'market_odds': 6.2, 'jc_odds': 5.8, 'in_short': True},
        {'score': '2-0', 'market_odds': 6.9, 'jc_odds': 6.6, 'in_short': True},
        {'score': '2-1', 'market_odds': 6.8, 'jc_odds': 6.4, 'in_short': True},
        {'score': '1-1', 'market_odds': 7.1, 'jc_odds': 7.4},
        {'score': '0-0', 'market_odds': 9.5, 'jc_odds': 9.8},
    ]


def test_high_volatility_funnel_still_picks_two_different_scores() -> None:
    payload = {
        'regime': '高波动需校准',
        'trap_gate': {'regime': '高波动需校准', 'interval': '1-1、1-0、0-0'},
        'api_football_market': _market(),
        'score_odds_rows': _score_rows(),
        'jc_score_odds': {row['score']: row['jc_odds'] for row in _score_rows()},
    }
    result = funnel.funnel_from_payload(payload, payload, trap_hold=True)
    assert result['status'] != 'trap_hold'
    assert result['primary_score']
    assert result['secondary_score']
    assert result['primary_score'] != result['secondary_score']
    assert '-' in result['primary_score']
    text = '\n'.join(funnel.format_funnel_tg_lines(result))
    assert '陷阱门控触发，不出精确比分' not in text
    assert result['primary_score'] in text
    assert result['secondary_score'] in text


def test_refuse_still_holds_scores() -> None:
    payload = {
        'regime': '拒判观望',
        'trap_gate': {'regime': '拒判观望', 'trap_risk': 0.91},
        'api_football_market': _market(),
        'score_odds_rows': _score_rows(),
    }
    result = funnel.funnel_from_payload(payload, payload)
    assert result['status'] == 'trap_hold'
    assert result['primary_score'] is None
    held = gate.apply_regime_route(
        {'primary_score': '1-0', 'secondary_score': '2-0', 'direction_cn': '胜'},
        {'regime': '拒判观望', 'interval': '1-0、2-0'},
    )
    assert held['primary_score'] == ''
    assert held['secondary_score'] == ''


def test_calibrate_route_keeps_two_exact_scores() -> None:
    routed = gate.apply_regime_route(
        {'primary_score': '1-0', 'secondary_score': '2-1', 'direction_cn': '胜'},
        {'regime': '高波动需校准', 'interval': '1-1、1-0、0-0'},
    )
    assert routed['primary_score'] == '1-0'
    assert routed['secondary_score'] == '2-1'
    assert routed['regime'] == '高波动需校准'


def test_high_volatility_summary_prints_two_exact_scores_not_the_same_interval() -> None:
    rec = {
        'predicted_score': '2-1',
        'second_score': '1-0',
        'regime': '高波动需校准',
        'score_interval': '1-1、1-0、0-0、2-1、2-0',
        'trap_gate': {'regime': '高波动需校准', 'interval': '1-1、1-0、0-0、2-1、2-0'},
        'api_football_usage': {'used': True},
        'api_football_market': _market(),
        'six_market_mobile': {
            'jc_handicap': -1.0,
            'jc_handicap_odds': {'home': 4.20, 'draw': 3.28, 'away': 1.68},
        },
        'jc_handicap': -1.0,
        'jc_handicap_odds': {'home': 4.20, 'draw': 3.28, 'away': 1.68},
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='2-1', second_score='1-0')
    assert card['first'] == '2-1'
    assert card['second'] == '1-0'
    assert '区间' not in card['first']
    assert '区间' not in card['second']
    assert card['ou'].startswith('大球')
    assert card['ah'].startswith('水位并列')
    assert '让负' in card['others']
    assert '让胜' in card['others']
    assert '让平' in card['others']
    assert '竞彩让球 -1.00' in card['others']


def test_handicap_uses_shortest_jingcai_quote_and_gap_when_missing() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'api_football_usage': {'used': True},
        'api_football_market': _market(),
        'jc_handicap': 1.0,
        'jc_handicap_odds': {'home': 1.80, 'draw': 3.85, 'away': 3.10},
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0', second_score='2-0')
    assert card['others'].startswith('让胜 竞彩让球 1.00')
    missing = dict(rec)
    missing.pop('jc_handicap_odds')
    gap = app._batch_result_card_from_payload(missing, missing, first_score='1-0', second_score='2-0')
    assert '让球胜平负未取到' in gap['others']
    assert '让胜 1.' not in gap['others']


def test_handicap_reads_odds_kept_on_the_six_market_pack() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'api_football_usage': {'used': True},
        'api_football_market': _market(),
        'six_market_mobile': {
            'jc_handicap': -2.0,
            'jc_handicap_odds': {'home': 2.10, 'draw': 3.40, 'away': 2.85},
        },
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert card['others'].startswith('让胜 竞彩让球 -2.00')
    merged = {}
    app._merge_okooo_detail_into_rec(
        merged,
        {
            'jc_handicap': -2.0,
            'jc_handicap_odds': {'home': 2.10, 'draw': 3.40, 'away': 2.85},
            'six_market_mobile': rec['six_market_mobile'],
        },
    )
    assert merged['jc_handicap_odds']['home'] == 2.10


def test_handicap_does_not_infer_from_preferred_score() -> None:
    rec = {
        'predicted_score': '3-0',
        'second_score': '2-0',
        'api_football_usage': {'used': True},
        'api_football_market': _market(),
        'jc_handicap': -1.0,
        'jc_handicap_odds': {'home': 4.20, 'draw': 3.28, 'away': 1.68},
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='3-0', second_score='2-0')
    assert card['others'].startswith('让负 ')


def test_missing_api_football_stays_invalid() -> None:
    rec = {
        'analysis_invalid': True,
        'analysis_invalid_reason': '未取到外部赛事接口数据：本场没有取到赔率',
        'predicted_score': '1-0',
        'second_score': '2-0',
        'api_football_market': _market(),
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0', second_score='2-0')
    assert card['analysis_invalid'] is True
    assert card['first'] == '无效'
    assert card['second'] == '无效'
    verdict = app.assess_api_football_match_usage(
        enabled=True,
        live={'ok': True, 'reason_code': 'ok'},
        fixture_id='12345',
        pack={'available': False, 'reason': 'no_market_for_fixture'},
        scores={},
        boards={},
    )
    assert verdict['used'] is False
    assert verdict['reason'] == '本场没有取到赔率'


def test_jingcai_spellings_for_the_two_invalid_and_related_matches() -> None:
    table = af.load_team_name_map()
    assert 'Wrexham' in (table.get('雷克斯汉姆') or [])
    assert 'Cardiff' in (table.get('加的夫城') or [])
    assert 'Nacional' in (table.get('葡萄牙国民') or [])
    assert af.team_candidate_keys('雷克斯汉姆') == ['雷克斯汉姆']
    assert af.team_candidate_keys('加的夫城') == ['加的夫城']
    assert af.team_candidate_keys('葡萄牙国民') == ['葡萄牙国民']
    assert af.team_candidate_keys('狼队') == ['狼队']
    assert af.team_candidate_keys('斯旺西') == ['斯旺西']
    assert af.team_candidate_keys('斯托克城') == ['斯托克城']
    old = dict(table)
    old.pop('雷克斯汉姆', None)
    assert af.team_candidate_keys('雷克斯汉姆', old) == []


def _fixture_row(fixture_id, home, away, epoch, league_id=40):
    return {
        'fixture': {'id': fixture_id, 'timestamp': epoch, 'date': '2026-12-26T15:00:00+00:00'},
        'teams': {'home': {'name': home}, 'away': {'name': away}},
        'league': {'id': league_id, 'name': 'Championship', 'season': 2026},
    }


def test_saturday_009_and_011_match_when_names_and_kickoff_align() -> None:
    epoch = af.shanghai_to_utc_epoch('2026-12-26 23:00')
    fixtures = [
        _fixture_row(900009, 'Stoke City', 'Wrexham', epoch),
        _fixture_row(900011, 'Wolves', 'Swansea', epoch),
        _fixture_row(900012, 'Cardiff', 'Millwall', epoch),
    ]
    stoke = af.match_fixture(
        {
            'home_team': '斯托克城',
            'away_team': '雷克斯汉姆',
            'time': '2026-12-26 23:00',
        },
        fixtures,
    )
    wolves = af.match_fixture(
        {
            'home_team': '狼队',
            'away_team': '斯旺西',
            'time': '2026-12-26 23:00',
        },
        fixtures,
    )
    cardiff = af.match_fixture(
        {
            'home_team': '加的夫城',
            'away_team': '米尔沃尔',
            'time': '2026-12-26 23:00',
        },
        fixtures,
    )
    assert stoke['matched'] is True
    assert stoke['fixture_id'] == '900009'
    assert wolves['matched'] is True
    assert wolves['fixture_id'] == '900011'
    assert cardiff['matched'] is True
    assert cardiff['fixture_id'] == '900012'


def test_matched_fixture_with_odds_is_used_empty_odds_stays_unused() -> None:
    used = app.assess_api_football_match_usage(
        enabled=True,
        live={'ok': True, 'reason_code': 'ok'},
        fixture_id='900011',
        pack={
            'available': True,
            'reason': 'ok',
            'markets': {'match_winner': {'Home': 1.38, 'Draw': 4.15, 'Away': 5.75}},
        },
        scores={},
        boards={'match_winner': {'Home': 1.38, 'Draw': 4.15, 'Away': 5.75}},
    )
    assert used['used'] is True
    unused = app.assess_api_football_match_usage(
        enabled=True,
        live={'ok': True, 'reason_code': 'ok'},
        fixture_id='900011',
        pack={'available': False, 'reason': 'no_odds'},
        scores={},
        boards={},
    )
    assert unused['used'] is False
    assert unused['reason'] == '本场没有取到赔率'


def test_tied_asian_water_stays_the_existing_explicit_result() -> None:
    rec = {'api_football_market': _market()}
    pack = ou.read_api_football_ah(rec, rec)
    assert pack['label'] == '水位并列 盘口 -0.25，主 1.95，客 1.95'
    ou_pack = ou.read_api_football_ou(rec, rec)
    assert ou_pack['label'].startswith('大球')


def test_final_judgement_keeps_two_scores_when_high_volatility() -> None:
    block = pipe.build_final_judgement(
        {
            'final_first_score': '2-1',
            'final_second_score': '1-0',
            'final_direction': '胜',
            'regime': '高波动需校准',
            'trap_gate': {'regime': '高波动需校准', 'interval': '1-1、1-0、0-0'},
            'api_football_market': _market(),
        },
        2.5,
        ou_tension=ou.read_api_football_ou({'api_football_market': _market()}),
    )
    assert block['primary_score'] == '2-1'
    assert block['secondary_score'] == '1-0'
    text = '\n'.join(pipe.format_final_judgement_lines(block))
    assert '2-1' in text
    assert '1-0' in text
    assert '高波动需校准，只给区间' not in text
