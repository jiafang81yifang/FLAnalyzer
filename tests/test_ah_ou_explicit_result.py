"""汇总必须给出亚盘和大小球赛果，且不由首选比分反推。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
ou = importlib.import_module('ou_tension')

MATCHES = (
    {
        'name': '布拉加 vs 维塞乌',
        'ah': -1.25, 'home': 1.95, 'away': 1.93,
        'line': 2.50, 'over': 1.74, 'under': 2.15,
        'ah_text': '客赢盘 盘口 -1.25，主 1.95，客 1.93',
        'ou_text': '大球 盘口 2.50，大 1.74，小 2.15',
    },
    {
        'name': '国际米兰 vs 拉齐奥',
        'ah': -0.75, 'home': 1.98, 'away': 1.91,
        'line': 2.50, 'over': 1.54, 'under': 2.55,
        'ah_text': '客赢盘 盘口 -0.75，主 1.98，客 1.91',
        'ou_text': '大球 盘口 2.50，大 1.54，小 2.55',
    },
    {
        'name': '里斯本 vs 埃斯托里',
        'ah': -2.00, 'home': 1.87, 'away': 2.02,
        'line': 2.50, 'over': 1.36, 'under': 3.22,
        'ah_text': '主赢盘 盘口 -2.00，主 1.87，客 2.02',
        'ou_text': '大球 盘口 2.50，大 1.36，小 3.22',
    },
)


def _rec(match: dict, first: str = '1-0') -> dict:
    return {
        'match': match['name'],
        'predicted_score': first,
        'second_score': '0-0',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'ou_line': match['line'],
            'ou_over': match['over'],
            'ou_under': match['under'],
            'asian_handicap': match['ah'],
            'asian_handicap_odds': {'home': match['home'], 'away': match['away']},
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
        },
    }


def test_three_matches_print_explicit_ah_and_ou_results() -> None:
    for match in MATCHES:
        rec = _rec(match)
        card = app._batch_result_card_from_payload(rec, rec, first_score='1-0', second_score='0-0')
        assert card['ah'] == match['ah_text'], (match['name'], card['ah'])
        assert card['ou'] == match['ou_text'], (match['name'], card['ou'])
        assert '赢盘' in card['ah']
        assert card['ou'].startswith(('大球', '小球', '胶着'))
        assert not card['ou'].startswith(('偏大', '偏小'))
        assert '亚盘' not in str(card.get('others') or '')


def test_results_do_not_follow_the_preferred_score() -> None:
    match = MATCHES[0]
    low = app._batch_result_card_from_payload(_rec(match, '0-0'), {}, first_score='0-0')
    high = app._batch_result_card_from_payload(_rec(match, '3-0'), {}, first_score='3-0')
    assert low['ah'] == high['ah'] == match['ah_text']
    assert low['ou'] == high['ou'] == match['ou_text']


def test_missing_quotes_are_gaps_not_invented_results() -> None:
    rec = {
        'predicted_score': '1-0',
        'api_football_market': {
            'asian_handicap': -1.25,
            'ou_line': 2.50,
        },
        'asian_handicap': -0.75,
        'ou_line': 3.50,
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0')
    assert card['ah'] == '接口亚盘未取到'
    assert card['ou'] == '接口大小球未取到'
    pack_ah = ou.read_api_football_ah(rec, rec)
    pack_ou = ou.read_api_football_ou(rec, rec)
    assert pack_ah['label'] == '接口亚盘未取到'
    assert pack_ou['label'] == '接口大小球未取到'


def test_tied_quotes_name_the_tie() -> None:
    rec = {
        'api_football_market': {
            'ou_line': 2.5, 'ou_over': 1.90, 'ou_under': 1.90,
            'asian_handicap': -0.5,
            'asian_handicap_odds': {'home': 1.95, 'away': 1.95},
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
        },
    }
    card = app._batch_result_card_from_payload(rec, rec, first_score='1-0')
    assert card['ou'] == '胶着 盘口 2.50，大 1.90，小 1.90'
    assert card['ah'] == '水位并列 盘口 -0.50，主 1.95，客 1.95'
