"""盘口桶、镜像波胆、防冷补位和异常降权。

用户示例必须能复算分桶、镜像、防冷和降权。缺亚盘不用胜平负赔率差代理。
2.50 大球和 3.50 小球只读接口对应盘口。核心波胆不得绕过陷阱门控变成首选。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

tags = importlib.import_module('handicap_bucket_tags')
ou = importlib.import_module('ou_tension')
risk = importlib.import_module('risk_control')
app = importlib.import_module('app_v84_hermes')
guard = importlib.import_module('tests.tg_text_guard')


EXAMPLE_GOALS = {
    0: 15.0, 1: 8.5, 2: 4.6, 3: 4.33, 4: 4.33, 5: 6.0, 6: 5.0,
}


def test_user_example_buckets_mirrors_hedge_and_penalty() -> None:
    result = tags.tag_match_snapshot(
        handicap=-0.25,
        fav_side_odds=(2.01, 1.86),
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.74,
        goal_odds=dict(EXAMPLE_GOALS),
        has_7_plus_market=False,
    )
    assert result.bucket == 'T1'
    assert result.fav_side == 'home'
    assert result.is_proxy_bucket is False
    assert result.core_scores == ['2-1', '1-1', '1-0', '2-2']
    assert result.hedge_scores == ['1-2', '0-1', '2-2', '3-2']
    assert 'ah_fav_high_water_drag' in result.tags
    assert 'ou25_big_goal_lock' in result.tags
    assert 'conflict_ou35_under_vs_ou25_over' in result.tags
    assert 'goal_dual_valley' in result.tags
    assert 'missing_7plus_market' in result.tags
    assert 'goal_tail_inversion_6_lt_5' in result.tags
    assert result.confidence_penalty == 0.45
    assert result.observe_only is True
    assert result.writes_first_score is False


def test_missing_handicap_does_not_proxy_from_1x2() -> None:
    result = tags.tag_match_snapshot(
        handicap=None,
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.74,
        goal_odds=dict(EXAMPLE_GOALS),
        has_7_plus_market=False,
    )
    assert result.bucket_valid is False
    assert result.bucket == ''
    assert result.core_scores == []
    assert result.hedge_scores == []
    assert result.is_proxy_bucket is False
    assert '接口亚盘未取到' in result.tags
    source = (ROOT / 'handicap_bucket_tags.py').read_text(encoding='utf-8')
    assert 'gap < 0.35' not in source
    assert "tags.append(\"proxy_bucket\")" not in source
    bucket, _side, is_proxy = tags.resolve_bucket(None)
    assert bucket == ''
    assert is_proxy is False


def test_away_handicap_uses_mirrored_scores() -> None:
    result = tags.tag_match_snapshot(
        handicap=0.25,
        fav_side_odds=(1.90, 1.95),
        ou_25_over=1.90,
        ou_35_under=1.90,
        goal_odds={0: 9.0, 1: 5.0, 2: 3.5, 3: 4.0, 4: 6.0, 5: 8.0, 6: 12.0},
        has_7_plus_market=True,
    )
    assert result.bucket == 'T1'
    assert result.fav_side == 'away'
    assert result.core_scores == ['1-2', '1-1', '0-1', '2-2']
    assert result.hedge_scores == ['2-1', '1-0', '0-0']


def test_home_t5_keeps_edge_hedge_scores() -> None:
    result = tags.tag_match_snapshot(
        handicap=-1.25,
        ou_25_over=1.90,
        ou_35_under=1.90,
        goal_odds={2: 3.4, 3: 3.8},
        has_7_plus_market=True,
    )
    assert result.bucket == 'T5'
    assert result.hedge_scores[:2] == ['1-0', '1-1']


def test_deep_bucket_trims_hedge_on_dual_valley() -> None:
    result = tags.tag_match_snapshot(
        handicap=-1.50,
        ou_25_over=1.90,
        ou_35_under=1.90,
        goal_odds={2: 4.2, 3: 4.2, 5: 6.0, 6: 5.5},
        has_7_plus_market=True,
    )
    assert result.bucket == 'T6'
    assert result.hedge_scores == ['3-1']
    assert 'deep_bucket_hedge_trimmed' in result.tags
    assert 'goal_tail_inversion_6_lt_5' in result.tags


def test_bucket_boundaries() -> None:
    assert tags.resolve_bucket(0.0)[0] == 'T0'
    assert tags.resolve_bucket(-0.25)[0] == 'T1'
    assert tags.resolve_bucket(-0.50)[0] == 'T2'
    assert tags.resolve_bucket(-0.75)[0] == 'T3'
    assert tags.resolve_bucket(-1.00)[0] == 'T4'
    assert tags.resolve_bucket(-1.25)[0] == 'T5'
    assert tags.resolve_bucket(-1.50)[0] == 'T6'
    assert tags.resolve_bucket(-1.75)[0] == 'T7'
    assert tags.resolve_bucket(-2.00)[0] == 'T8'
    assert tags.resolve_bucket(-2.50)[0] == 'T8'


def test_two_five_under_is_not_three_five_under() -> None:
    rec = {
        'api_football_market': {
            'ou_line': 2.5,
            'ou_over': 1.39,
            'ou_under': 2.90,
            'asian_handicap': -0.25,
            'asian_handicap_odds': {'home': 2.01, 'away': 1.86},
            'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
            'total_goals': {
                '0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.33,
                '4球': 4.33, '5球': 6.0, '6球': 5.0,
            },
        },
    }
    anchors = ou.read_api_football_ou_anchors(rec, rec)
    assert anchors['ou_25_over'] == 1.39
    assert anchors['ou_35_under'] is None
    assert '接口三点五小球未取到' in anchors['missing']
    result = tags.tag_from_api_football(rec, rec)
    assert result.bucket == 'T1'
    assert 'conflict_ou35_under_vs_ou25_over' not in result.tags
    assert '接口三点五小球未取到' in result.missing_reasons
    # 2.50 小球 2.90 不得被当成 3.50 小球去打跨盘口冲突。
    assert result.hedge_scores == ['1-2', '0-1', '2-2', '3-2']


def test_parser_keeps_three_five_under_beside_main_line() -> None:
    payload = {
        'response': [{
            'bookmakers': [{
                'id': 4,
                'name': 'Pinnacle',
                'bets': [{
                    'id': 5,
                    'name': 'Goals Over/Under',
                    'values': [
                        {'value': 'Over 2.5', 'odd': '1.39'},
                        {'value': 'Under 2.5', 'odd': '2.90'},
                        {'value': 'Over 3.5', 'odd': '2.10'},
                        {'value': 'Under 3.5', 'odd': '1.74'},
                    ],
                }],
            }],
        }],
    }
    markets = app.parse_api_football_markets(payload)
    assert markets['ou_line'] == 2.5
    assert markets['ou_over'] == 1.39
    assert markets['ou_under'] == 2.90
    assert markets['ou_25_over'] == 1.39
    assert markets['ou_35_under'] == 1.74


def test_total_goals_do_not_replace_ou_anchors() -> None:
    rec = {
        'api_football_market': {
            'asian_handicap': -0.25,
            'total_goals': {'2球': 1.39, '3球': 1.74},
        },
    }
    anchors = ou.read_api_football_ou_anchors(rec, rec)
    assert anchors['ou_25_over'] is None
    assert anchors['ou_35_under'] is None


def test_tg_lines_are_chinese_and_two_decimals() -> None:
    result = tags.tag_match_snapshot(
        handicap=-0.25,
        fav_side_odds=(2.01, 1.86),
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.74,
        goal_odds=dict(EXAMPLE_GOALS),
        has_7_plus_market=False,
    )
    text = '\n'.join(tags.format_bucket_tg_lines(tags.result_as_dict(result)))
    assert '盘口桶一' in text
    assert '主让' in text
    assert '2-1、1-1、1-0、2-2' in text
    assert '1-2、0-1、2-2、3-2' in text
    assert '惩罚 0.45' in text
    assert 'win_full' not in text
    assert 'half_win' not in text
    assert 'bucket:' not in text
    assert 'T1' not in text
    assert guard.latin_tokens(text) == []
    missing = '\n'.join(tags.format_bucket_tg_lines(tags.result_as_dict(
        tags.tag_match_snapshot(handicap=None, odds_1x2=(1.80, 3.40, 4.20))
    )))
    assert '接口亚盘未取到' in missing
    assert '本场盘口桶无效' in missing
    assert guard.latin_tokens(missing) == []


def _rows():
    rows = []
    for score, market, jc in (
        ('2-1', 8.0, 8.4),
        ('1-1', 7.5, 7.8),
        ('1-0', 7.2, 7.6),
        ('2-2', 12.0, 11.5),
        ('0-0', 11.0, 10.5),
        ('0-1', 9.0, 9.2),
        ('1-2', 8.8, 9.1),
    ):
        rows.append({
            'score': score,
            'market_odds': market,
            'jc_odds': jc,
            'in_hot': False,
            'in_short': True,
            'level': False,
        })
    return rows


def test_core_cluster_does_not_bypass_trap_gate() -> None:
    judged = risk.judge_rows(
        _rows(),
        match_id='bucket-refuse',
        model_probs={'W': 0.62, 'D': 0.22, 'L': 0.16},
        lam_home=1.6,
        lam_away=0.9,
        gate_inputs={
            'snapshot_time': '2026-12-21T12:00:00+00:00',
            'kickoff': '2026-12-20T12:00:00+00:00',
            'api_football_market': {
                'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
                'asian_handicap': -0.25,
                'asian_handicap_odds': {'home': 2.01, 'away': 1.86},
                'ou_line': 2.5,
                'ou_over': 1.39,
                'ou_under': 2.90,
                'ou_25_over': 1.39,
                'ou_35_under': 1.74,
                'total_goals': {
                    '0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.33,
                    '4球': 4.33, '5球': 6.0, '6球': 5.0,
                },
                'correct_score': {
                    '1-0': 8.5, '2-1': 7.2, '1-1': 7.8, '2-2': 9.4,
                    '1-2': 10.0, '0-1': 11.0, '3-2': 13.0,
                },
            },
        },
    )
    assert judged['regime'] == '拒判观望'
    assert judged['primary_score'] == ''
    assert judged['secondary_score'] == ''
    pack = judged['handicap_bucket_tags']
    assert pack['writes_first_score'] is False
    assert pack['candidate_only'] is True
    assert pack['core_scores']
    assert judged['primary_score'] not in pack['core_scores'] or judged['primary_score'] == ''


def test_penalty_observe_does_not_promote_core_to_primary() -> None:
    judged = risk.judge_rows(
        _rows(),
        match_id='bucket-observe',
        model_probs={'W': 0.55, 'D': 0.25, 'L': 0.20},
        lam_home=1.4,
        lam_away=1.1,
        gate_inputs={
            'api_football_market': {
                'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
                'asian_handicap': -0.25,
                'asian_handicap_odds': {'home': 2.01, 'away': 1.86},
                'ou_line': 2.5,
                'ou_over': 1.39,
                'ou_under': 2.90,
                'ou_25_over': 1.39,
                'ou_35_under': 1.74,
                'total_goals': {
                    '0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.33,
                    '4球': 4.33, '5球': 6.0, '6球': 5.0,
                },
                'correct_score': {
                    '1-0': 8.5, '2-1': 7.2, '1-1': 7.8, '2-2': 9.4,
                    '1-2': 10.0, '0-1': 11.0, '3-2': 13.0,
                },
            },
        },
    )
    pack = judged['handicap_bucket_tags']
    assert pack['confidence_penalty'] == 0.45
    assert judged['primary_score'] == ''
    assert judged['status'] == 'observe_bucket_penalty'
    assert pack['action_tier'] == 'observe_verify'
    assert judged['primary_score'] != (pack['core_scores'][0] if pack['core_scores'] else None)
