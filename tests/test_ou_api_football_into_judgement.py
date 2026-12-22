"""大小球盘口与 API-Football 研判接线。

公司页 405 继续披露，不编盘口。澳客没给出线时，本场已取到的 API-Football
大小球进入研判槽。汇总卡和最终判定只印盘口线，不由首选比分反推大/小。
胜平负、总进球对照优先读竞彩列表盘。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')


def _odds_payload(bets, bookmaker='Pinnacle'):
    return {
        'response': [{
            'bookmakers': [{
                'id': 4,
                'name': bookmaker,
                'bets': bets,
            }],
        }],
    }


def test_parser_pairs_the_same_ou_line_and_prefers_two_five() -> None:
    payload = _odds_payload([
        {'id': 5, 'name': 'Goals Over/Under', 'values': [
            {'value': 'Over 1.5', 'odd': '1.40'},
            {'value': 'Under 1.5', 'odd': '2.80'},
            {'value': 'Over 2.5', 'odd': '1.95'},
            {'value': 'Under 2.5', 'odd': '1.85'},
            {'value': 'Over 3.5', 'odd': '2.70'},
            {'value': 'Under 3.5', 'odd': '1.45'},
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['ou_line'] == 2.5
    assert markets['ou_over'] == 1.95
    assert markets['ou_under'] == 1.85


def test_parser_reads_home_away_asian_handicap_and_picks_the_main_line() -> None:
    payload = _odds_payload([
        {'id': 4, 'name': 'Asian Handicap', 'values': [
            {'value': 'Home -1', 'odd': '2.40'},
            {'value': 'Away -1', 'odd': '1.55'},
            {'value': 'Home -0.5', 'odd': '1.95'},
            {'value': 'Away -0.5', 'odd': '1.90'},
            {'value': 'Home +0.5', 'odd': '1.40'},
            {'value': 'Away +0.5', 'odd': '2.80'},
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['asian_handicap'] == -0.5
    assert markets['asian_handicap_odds'] == {'home': 1.95, 'away': 1.90}


def test_parser_fills_ah_ou_from_another_bookmaker_when_preferred_lacks_them() -> None:
    payload = {
        'response': [{
            'bookmakers': [
                {'id': 4, 'name': 'Pinnacle', 'bets': [
                    {'id': 1, 'name': 'Match Winner', 'values': [
                        {'value': 'Home', 'odd': '2.10'},
                        {'value': 'Draw', 'odd': '3.40'},
                        {'value': 'Away', 'odd': '3.60'},
                    ]},
                ]},
                {'id': 8, 'name': 'Bet365', 'bets': [
                    {'id': 4, 'name': 'Asian Handicap', 'values': [
                        {'value': 'Home -0.5', 'odd': '1.93'},
                        {'value': 'Away -0.5', 'odd': '1.91'},
                    ]},
                    {'id': 5, 'name': 'Goals Over/Under', 'values': [
                        {'value': 'Over 2.5', 'odd': '1.88'},
                        {'value': 'Under 2.5', 'odd': '1.96'},
                    ]},
                ]},
            ],
        }],
    }
    markets = app.parse_api_football_markets(payload)
    assert markets['bookmaker'] == 'Pinnacle'
    assert markets['match_winner']['Home'] == 2.1
    assert markets['asian_handicap'] == -0.5
    assert markets['ou_line'] == 2.5
    assert markets['ou_over'] == 1.88
    assert markets['ou_under'] == 1.96


def test_parser_does_not_invent_a_line_from_one_sided_quotes() -> None:
    payload = _odds_payload([
        {'id': 5, 'name': 'Goals Over/Under', 'values': [
            {'value': 'Over 2.5', 'odd': '1.95'},
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['ou_line'] is None
    assert markets['ou_over'] is None
    assert markets['ou_under'] is None


def test_api_football_replaces_okooo_for_all_three_markets() -> None:
    rec: dict = {}
    ou, ah, one, filled = app.apply_api_football_analysis_lines(
        3.0, 0.5, {'Home': 2.1, 'Draw': 3.2, 'Away': 3.6},
        {
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 2.02,
            'total_goals': {'0球': 8.0, '2球': 3.2},
            'asian_handicap': -0.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
            'match_winner': {'Home': 1.9, 'Draw': 3.4, 'Away': 4.1},
        },
        rec,
    )
    assert ou == 2.5
    assert ah == -0.25
    assert one['Home'] == 1.9
    assert '大小球' in filled
    assert '总进球' in filled
    assert rec['ou_line'] == 2.5
    assert rec['ah_channel'] == 'api_football'
    assert rec['odds_1x2_channel'] == 'api_football'

    kept_ou, kept_ah, kept_one, kept_filled = app.apply_api_football_analysis_lines(
        3.0, 0.5, {'Home': 2.1, 'Draw': 3.2, 'Away': 3.6},
        {'ou_line': 2.5},
        {},
    )
    assert kept_ou is None
    assert kept_ah is None
    assert kept_one == {}
    assert kept_filled == []


def test_500_lines_restore_into_analysis_locals_without_marking_six_market() -> None:
    rec = {
        'ou_line': 2.94,
        'ou_channel': 'fallback_500',
        'asian_handicap': -0.5,
        'ah_channel': 'fallback_500',
        'odds_1x2': {'Home': 2.1, 'Draw': 3.4, 'Away': 3.6},
        'odds_1x2_channel': 'fallback_500',
        'six_market_mobile': {
            'ou_line': None,
            'boards_hit': {'大小球': False},
            'missing': ['大小球'],
        },
    }
    ou, ah, one, filled = app.restore_analysis_lines_from_rec(None, None, {}, rec)
    assert ou is None
    assert ah is None
    assert one == {}
    assert filled == []
    assert rec['six_market_mobile']['ou_line'] is None
    kept_ou, kept_ah, kept_one, kept_filled = app.restore_analysis_lines_from_rec(
        3.0, 0.5, {'Home': 2.2, 'Draw': 3.1, 'Away': 3.5}, rec,
    )
    assert kept_ou is None
    assert kept_ah is None
    assert kept_one == {}
    assert kept_filled == []


def test_missing_api_football_line_stays_empty() -> None:
    ou, ah, one, filled = app.apply_api_football_analysis_lines(
        None, None, {}, {'ou_line': None, 'match_winner': {'Home': 1.9}}, {},
    )
    assert ou is None
    assert ah is None
    assert one == {}
    assert filled == []


def test_api_football_fill_does_not_mark_six_market_hit() -> None:
    rec = {
        'six_market_mobile': {
            'ou_line': None,
            'boards_hit': {'大小球': False},
            'missing': ['大小球'],
        },
    }
    app.apply_api_football_analysis_lines(
        None, None, {}, {'total_goals': {'2球': 3.2}}, rec,
    )
    six = rec['six_market_mobile']
    assert six['ou_line'] is None
    assert six['boards_hit']['大小球'] is False
    assert '大小球' in six['missing']
    assert rec['ou_line'] is None
    assert rec['api_football_ou']['total_goals']['2球'] == 3.2
    assert not hasattr(app, '_mobile_ou_line')


def test_unused_match_card_stays_invalid_even_if_a_line_exists() -> None:
    rec = {
        'analysis_invalid': True,
        'analysis_invalid_reason': '未取到外部赛事接口数据',
        'ou_line': 2.5,
        'api_football_market': {'ou_line': 2.5},
        'predicted_score': '1-0',
        'second_score': '2-0',
        'predicted_result': '胜',
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert card['analysis_invalid'] is True
    assert card['ou'] == '无效'
    assert card['first'] == '无效'
    assert card['direction'] == '无效'


def test_summary_card_reads_api_football_total_goals_when_okooo_board_is_empty() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'six_market_mobile': {'ou_line': None},
        'api_football_market': {
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 2.02,
            'total_goals': {'1球': 4.10, '2球': 3.20},
            'match_winner': {'Home': 1.80, 'Draw': 3.40, 'Away': 4.20},
            'asian_handicap': -0.25,
        },
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert '盘口 2.50' in card['ou']
    assert '大 1.85' in card['ou']
    assert '小 2.02' in card['ou']
    assert '总进球' not in card['ou']
    assert '总进球' in str(card.get('others') or '')
    assert '4.10' in str(card.get('others') or '') or '3.20' in str(card.get('others') or '')
    assert card['direction'] == '胜'
    assert card['ou'] not in ('大', '小', '走')


def test_summary_card_does_not_use_okooo_line_when_api_football_has_none() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'ou_line': 3.0,
        'ou_channel': 'mobile',
        'six_market_mobile': {'ou_line': 3.0},
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert card['derived']['line'] is None
    assert card['ou'] == '接口大小球未取到'


def test_summary_card_names_missing_line_instead_of_the_ban_leftover() -> None:
    rec = {'predicted_score': '0-0', 'six_market_mobile': {}}
    card = app._batch_result_card_from_payload(rec, {}, first_score='0-0')
    assert card['derived']['line'] is None
    assert card['ou'] == '接口大小球未取到'


def test_compare_prefers_jingcai_list_boards_over_market_one_x_two() -> None:
    payload = {
        'api_football_usage': {'used': True},
        'api_football_market': {
            'match_winner': {'Home': 1.90, 'Draw': 3.40, 'Away': 4.20},
            'total_goals': {'0球': 8.0, '1球': 4.0, '2球': 3.2},
        },
        'odds_1x2': {'Home': 1.90, 'Draw': 3.40, 'Away': 4.20},
        'jc_list_boards': {
            'blocks': {
                '胜平负': {'odds_1x2': {'Home': 2.10, 'Draw': 3.20, 'Away': 3.50}},
                '总进球': {'odds': {'0': 9.0, '1': 4.5, '2': 3.0}},
            },
        },
    }
    text = '\n'.join(pipe.format_api_football_odds_compare_tg_lines(payload))
    assert '2.10' in text
    assert '3.50' in text
    assert '研判：' not in text
    unused = dict(payload)
    unused['api_football_usage'] = {'used': False}
    unused['analysis_invalid'] = True
    assert pipe.format_api_football_odds_compare_tg_lines(unused) == []
