"""周六008 普雷斯顿 vs 德比郡：匹配对上之后，胜平负要读到本场接口报价。

500 竞彩行是 2026-12-26 23:00、英冠、普雷斯顿 vs 德比郡。
API-Football 2026-12-05 快照里这两队的名字是 Preston、Derby。
本环境没有接口密钥，赔率夹具按官方 `/odds?fixture=` 形状构造，没有现场重拉。

首选公司有波胆、亚盘、大小球但没有完整 Match Winner 时，同一响应里
另一家公司的胜平负必须读进来。各家都没有完整胜平负时仍披露缺口，不编造。
"""
from __future__ import annotations

import importlib
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

af = importlib.import_module('api_football_fixtures')
app = importlib.import_module('app_v84_hermes')
ou = importlib.import_module('ou_tension')
funnel = importlib.import_module('four_layer_score_funnel')

KICKOFF_CN = '2026-12-26 23:00'
KICKOFF_UTC = datetime(2026, 12, 26, 15, 0, tzinfo=timezone.utc)
KICKOFF_EPOCH = int(KICKOFF_UTC.timestamp())
FIXTURE_ID = '908008'


def _fixture_row(home='Preston', away='Derby'):
    iso = KICKOFF_UTC.strftime('%Y-%m-%dT%H:%M:%S+00:00')
    return {
        'fixture': {'id': int(FIXTURE_ID), 'date': iso, 'timestamp': KICKOFF_EPOCH},
        'league': {'id': 40, 'name': 'Championship', 'season': 2026},
        'teams': {
            'home': {'id': 59, 'name': home},
            'away': {'id': 69, 'name': away},
        },
    }


def _record():
    return {
        'home_team': '普雷斯顿',
        'away_team': '德比郡',
        'time': KICKOFF_CN,
        'league': '英冠',
        'match': '周六008 普雷斯顿 vs 德比郡',
        'no': '周六008',
    }


def _wdl_bet(home, draw, away):
    return {
        'id': 1,
        'name': 'Match Winner',
        'values': [
            {'value': 'Home', 'odd': home},
            {'value': 'Draw', 'odd': draw},
            {'value': 'Away', 'odd': away},
        ],
    }


def _payload(bookmakers):
    return {
        'get': 'odds',
        'parameters': {'fixture': FIXTURE_ID},
        'errors': [],
        'results': 1,
        'paging': {'current': 1, 'total': 1},
        'response': [{
            'fixture': {'id': int(FIXTURE_ID), 'date': '2026-12-26T15:00:00+00:00'},
            'bookmakers': bookmakers,
        }],
    }


def test_saturday_008_names_kickoff_and_league_match() -> None:
    rec = _record()
    matched = af.match_fixture(rec, [_fixture_row()])
    assert matched['matched'] is True
    assert matched['reason'] == 'ok'
    assert matched['fixture_id'] == FIXTURE_ID
    assert matched['home'] == 'Preston'
    assert matched['away'] == 'Derby'
    assert matched['kickoff_delta_min'] == 0.0
    assert af.team_candidate_keys('普雷斯顿') == ['普雷斯顿']
    assert af.team_candidate_keys('德比郡') == ['德比郡']
    assert app._api_football_schedule_day(rec) == '2026-12-26'
    assert app._api_football_league_spec(rec) == (40, 2026, '英冠')


def test_snapshot_names_are_preston_and_derby_not_full_club_names() -> None:
    """对照表只认快照里的 Preston / Derby。全称对不上时不得假装匹配成功。"""
    missed = af.match_fixture(
        _record(),
        [_fixture_row('Preston North End', 'Derby County')],
    )
    assert missed['matched'] is False
    assert missed['reason'] == 'team_mismatch'


def test_preferred_bookmaker_without_match_winner_reads_the_same_fixture() -> None:
    payload = _payload([
        {'id': 4, 'name': 'Pinnacle', 'bets': [
            {'id': 8, 'name': 'Exact Score', 'values': [
                {'value': '1:0', 'odd': '7.50'},
                {'value': '1:1', 'odd': '6.00'},
            ]},
            {'id': 4, 'name': 'Asian Handicap', 'values': [
                {'value': 'Home -0.25', 'odd': '1.90'},
                {'value': 'Away +0.25', 'odd': '1.95'},
            ]},
            {'id': 5, 'name': 'Goals Over/Under', 'values': [
                {'value': 'Over 2.5', 'odd': '2.00'},
                {'value': 'Under 2.5', 'odd': '1.80'},
            ]},
        ]},
        {'id': 8, 'name': 'Bet365', 'bets': [
            _wdl_bet('2.70', '3.20', '2.57'),
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['bookmaker'] == 'Pinnacle'
    assert markets['correct_score'] == {'1-0': 7.5, '1-1': 6.0}
    assert markets['asian_handicap'] == -0.25
    assert markets['ou_line'] == 2.5
    assert markets['match_winner'] == {'Home': 2.70, 'Draw': 3.20, 'Away': 2.57}

    rec: dict = {}
    _ou, _ah, odds, filled = app.apply_api_football_analysis_lines(
        None, None, {}, markets, rec,
    )
    assert odds['Home'] == 2.70
    assert odds['Draw'] == 3.20
    assert odds['Away'] == 2.57
    assert '胜平负' in filled
    assert rec['odds_1x2_channel'] == 'api_football'
    pack = ou.read_api_football_wdl(rec, rec)
    assert pack['available'] is True
    assert pack['odds'] == {'Home': 2.70, 'Draw': 3.20, 'Away': 2.57}
    assert pack['missing_reason'] == ''


def test_incomplete_preferred_winner_does_not_mix_sides() -> None:
    payload = _payload([
        {'id': 4, 'name': 'Pinnacle', 'bets': [{
            'id': 1,
            'name': 'Match Winner',
            'values': [
                {'value': 'Home', 'odd': '2.70'},
                {'value': 'Away', 'odd': '2.57'},
            ],
        }]},
        {'id': 8, 'name': 'Bet365', 'bets': [
            _wdl_bet('2.40', '3.10', '2.90'),
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['match_winner'] == {'Home': 2.40, 'Draw': 3.10, 'Away': 2.90}


def test_preferred_complete_winner_is_kept() -> None:
    payload = _payload([
        {'id': 4, 'name': 'Pinnacle', 'bets': [_wdl_bet('2.10', '3.40', '3.60')]},
        {'id': 8, 'name': 'Bet365', 'bets': [_wdl_bet('2.70', '3.20', '2.57')]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['bookmaker'] == 'Pinnacle'
    assert markets['match_winner'] == {'Home': 2.10, 'Draw': 3.40, 'Away': 3.60}


def test_home_away_market_is_not_treated_as_match_winner() -> None:
    payload = _payload([
        {'id': 4, 'name': 'Pinnacle', 'bets': [{
            'id': 2,
            'name': 'Home/Away',
            'values': [
                {'value': 'Home', 'odd': '1.90'},
                {'value': 'Away', 'odd': '1.95'},
            ],
        }]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['match_winner'] == {}


def test_missing_winner_on_every_bookmaker_stays_a_gap() -> None:
    payload = _payload([
        {'id': 4, 'name': 'Pinnacle', 'bets': [
            {'id': 5, 'name': 'Goals Over/Under', 'values': [
                {'value': 'Over 2.5', 'odd': '2.00'},
                {'value': 'Under 2.5', 'odd': '1.80'},
            ]},
        ]},
        {'id': 8, 'name': 'Bet365', 'bets': [
            {'id': 8, 'name': 'Exact Score', 'values': [
                {'value': '1:1', 'odd': '6.00'},
            ]},
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['match_winner'] == {}
    rec: dict = {}
    _ou, _ah, odds, filled = app.apply_api_football_analysis_lines(
        None, None, {}, markets, rec,
    )
    assert odds == {}
    assert '胜平负' not in filled
    assert rec.get('odds_1x2_channel') == ''
    pack = ou.read_api_football_wdl(rec, {'api_football_market': markets})
    assert pack['available'] is False
    assert pack['label'] == '接口胜平负未取到'

    scored = funnel.select_core_scores(
        [{'score': '1-1', 'market_odds': 6.0, 'jc_odds': 5.25}],
        api_dir='',
        ah_line=-0.25,
        ah_home=1.90,
        ah_away=1.95,
        ou_line=2.5,
        ou_over=2.00,
        ou_under=1.80,
        total_goals={'2球': 3.2},
    )
    assert scored['status'] == 'gap'
    assert scored['primary_score'] is None
    assert scored['secondary_score'] is None
    assert '接口胜平负未取到' in '；'.join(scored.get('gaps') or [])
