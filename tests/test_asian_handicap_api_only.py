"""亚盘只读本场 API-Football 的盘口、主、客。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
ou = importlib.import_module('ou_tension')


def _odds_payload(values):
    return {
        'response': [{
            'bookmakers': [{
                'id': 4,
                'name': 'Pinnacle',
                'bets': [{
                    'id': 4,
                    'name': 'Asian Handicap',
                    'values': values,
                }],
            }],
        }],
    }


def test_parser_keeps_the_api_sign_and_both_prices() -> None:
    negative = app.parse_api_football_markets(_odds_payload([
        {'value': 'Home -1.25', 'odd': '1.93'},
        {'value': 'Away -1.25', 'odd': '1.96'},
    ]))
    assert negative['asian_handicap'] == -1.25
    assert negative['asian_handicap_odds'] == {'home': 1.93, 'away': 1.96}

    positive = app.parse_api_football_markets(_odds_payload([
        {'value': 'Home +1.25', 'odd': '1.93'},
        {'value': 'Away +1.25', 'odd': '1.96'},
    ]))
    assert positive['asian_handicap'] == 1.25
    assert positive['asian_handicap_odds'] == {'home': 1.93, 'away': 1.96}


def test_report_prints_line_home_and_away_to_two_decimals() -> None:
    rec = {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'match_winner': {'Home': 1.91, 'Draw': 3.40, 'Away': 4.20},
            'asian_handicap': 1.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
        },
    }
    pack = ou.read_api_football_ah(rec, rec)
    assert pack['available'] is True
    assert pack['side'] == '主赢盘'
    assert pack['label'] == '主赢盘 盘口 1.25，主 1.93，客 1.96'
    lines = pipe.format_api_football_match_data_tg_lines(rec)
    text = '\n'.join(lines)
    assert '亚盘' in text
    assert '| 1.25 | 1.93 | 1.96 |' in text
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0')
    assert card['ah'] == '主赢盘 盘口 1.25，主 1.93，客 1.96'
    assert '亚盘' not in str(card.get('others') or '')


def test_negative_line_is_not_rewritten_to_match_the_example() -> None:
    rec = {
        'api_football_market': {
            'asian_handicap': -1.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
        },
    }
    pack = ou.read_api_football_ah(rec, rec)
    assert pack['side'] == '主赢盘'
    assert pack['label'] == '主赢盘 盘口 -1.25，主 1.93，客 1.96'


def test_missing_api_handicap_is_named_and_other_sources_do_not_fill() -> None:
    rec = {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'match_winner': {'Home': 1.20, 'Draw': 6.50, 'Away': 12.00},
        },
        'asian_handicap': -0.75,
        'ah_channel': 'mobile',
        'six_market_mobile': {'asian_handicap': -0.75, 'jc_handicap': -1},
        'fallback_500_ah': -0.25,
        'jc_handicap': -1,
        'odds_1x2': {'Home': 1.50, 'Draw': 4.00, 'Away': 6.00},
    }
    pack = ou.read_api_football_ah(rec, rec)
    assert pack['available'] is False
    assert pack['label'] == '接口亚盘未取到'
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0')
    others = str(card.get('others') or '')
    assert card['ah'] == '接口亚盘未取到'
    assert '亚盘-0.75' not in others
    assert '-0.25' not in others


def test_line_without_both_prices_is_a_gap() -> None:
    rec = {
        'api_football_market': {'asian_handicap': -0.75},
        'ah_channel': 'api_football',
        'asian_handicap': -0.75,
    }
    pack = ou.read_api_football_ah(rec, rec)
    assert pack['available'] is False
    assert pack['label'] == '接口亚盘未取到'


def test_not_ready_summary_reads_api_handicap_not_okooo() -> None:
    rec = {
        'judgment_ready': False,
        'six_market_mobile': {'asian_handicap': -0.75, 'jc_handicap': -1},
        'asian_handicap': -0.75,
        'ah_channel': 'mobile',
        'api_football_market': {
            'asian_handicap': 1.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
        },
    }
    payload = {
        'judgment_ready': False,
        'api_football_market': rec['api_football_market'],
        'cross_market_board': {'six_market_mobile': rec['six_market_mobile']},
    }
    card = app._batch_result_card_from_payload(rec, payload)
    assert card['not_ready'] is True
    others = str(card.get('others') or '')
    assert '亚盘主赢盘 盘口 1.25，主 1.93，客 1.96' in others
    assert '亚盘-0.75' not in others


def test_not_ready_summary_names_the_missing_api_handicap() -> None:
    rec = {
        'judgment_ready': False,
        'six_market_mobile': {'asian_handicap': -0.75, 'jc_handicap': -1},
        'asian_handicap': -0.75,
        'ah_channel': 'mobile',
    }
    payload = {
        'judgment_ready': False,
        'cross_market_board': {'six_market_mobile': rec['six_market_mobile']},
    }
    card = app._batch_result_card_from_payload(rec, payload)
    assert card['not_ready'] is True
    others = str(card.get('others') or '')
    assert '接口亚盘未取到' in others
    assert '亚盘-0.75' not in others


def test_apply_does_not_keep_a_line_without_both_prices() -> None:
    rec: dict = {}
    _ou, ah, _one, filled = app.apply_api_football_analysis_lines(
        None, -0.5, {},
        {'asian_handicap': -0.25},
        rec,
    )
    assert ah is None
    assert '亚盘' not in filled
    assert rec.get('asian_handicap') is None
    assert rec.get('ah_channel') == ''
