"""2026-12-13 核心风控进真实仲裁：方向、首选、次选、防冷。

利物浦示例走 `run_match_analysis_pipeline`，不另造一条只调演示类的旁路。
合同类 `SixMatchAuditUpgrader.audit` 的返回值在同一组数字上再对一次。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    risk = importlib.import_module('risk_control')


def _liverpool_scores():
    return [
        risk.MatchScore('2-1', 8.30, 6.50, in_short=True),
        risk.MatchScore('3-1', 13.55, 11.00, in_short=True),
        risk.MatchScore('1-1', 7.38, 6.50, in_short=True),
        risk.MatchScore('0-0', 15.39, 15.00, in_hot=True),
        risk.MatchScore('0-5', 650, 350, in_short=True),
    ]


def _liverpool_input():
    return risk.MatchAuditInput(
        scores=_liverpool_scores(),
        model_probs={'W': 0.5395, 'D': 0.2300, 'L': 0.2305},
        goal_avg_odds={'0球': 5.13, '2球': 6.36, '3球': 9.50},
        short_head_side='L',
    )


def test_liverpool_contract_audit_is_draw_nil_nil():
    """规格底部：0球均赔最低且 0-0 未抬赔，方向平，首选 0-0，次选 1-1。"""
    audited = risk.SixMatchAuditUpgrader(_liverpool_input()).audit('W')
    assert audited['direction'] == 'D'
    assert audited['primary_score'] == '0-0'
    assert audited['secondary_score'] == '1-1'
    assert audited['removed_count'] == 1
    assert '0-5' not in audited['explosive_candidates']
    assert any('0球低均赔' in note for note in audited['notes'])


def test_noise_drops_cap_items_and_keeps_15_to_25():
    """赔率 ≥50 或总进球 ≥7 剔除；15～25 留在有效爆点里。"""
    scores = [
        risk.MatchScore('4-2', 20.0, 18.0, in_short=True),
        risk.MatchScore('3-2', 16.5, 15.0, in_hot=True),
        risk.MatchScore('4-3', 12.0, 11.0),
        risk.MatchScore('0-5', 80.0, 40.0),
        risk.MatchScore('胜其它', 40.0, 30.0),
    ]
    cleaned, removed, explosive = risk.SixMatchAuditUpgrader(
        risk.MatchAuditInput(scores=scores)
    ).filter_noise()
    assert [item.score for item in cleaned] == ['4-2', '3-2']
    assert {item.score for item in removed} == {'4-3', '0-5', '胜其它'}
    assert {item.score for item in explosive} == {'4-2', '3-2'}
    stats = risk.SixMatchAuditUpgrader(
        risk.MatchAuditInput(scores=scores)
    ).compute_trimmed_side_stats(cleaned)
    assert stats['W']['count'] == 2
    assert stats['L']['count'] == 0
    assert stats['L']['mean_diff'] == 0.0


def test_false_draw_block_and_home_fuse():
    """0-0 与 1-1 都被抬赔则不让平局反超；主胜 50%～60% 且市短头向客则次选拆平。"""
    lifted = risk.MatchAuditInput(
        scores=[
            risk.MatchScore('0-0', 10.0, 12.0),
            risk.MatchScore('1-1', 6.0, 8.0),
            risk.MatchScore('1-0', 5.0, 4.2, in_short=True),
        ],
        model_probs={'W': 0.40, 'D': 0.25, 'L': 0.35},
        goal_avg_odds={'0球': 8.0, '2球': 4.0},
    )
    blocked = risk.SixMatchAuditUpgrader(lifted).audit('D')
    assert blocked['direction'] == 'W'
    assert any('防误触' in note for note in blocked['notes'])

    fused = risk.MatchAuditInput(
        scores=[
            risk.MatchScore('2-1', 8.0, 6.0, in_short=True),
            risk.MatchScore('1-0', 7.0, 6.5, in_short=True),
            risk.MatchScore('2-0', 9.0, 8.0, in_hot=True),
            risk.MatchScore('1-1', 6.5, 6.0),
            risk.MatchScore('0-0', 15.0, 14.0),
        ],
        model_probs={'W': 0.55, 'D': 0.25, 'L': 0.20},
        goal_avg_odds={'0球': 9.0, '2球': 4.5},
        short_head_side='L',
    )
    home = risk.SixMatchAuditUpgrader(fused).audit('W')
    assert home['direction'] == 'W'
    assert home['secondary_score'] == '1-1'
    assert any('防冷熔断' in note for note in home['notes'])


def test_dominant_probability_blocks_static_reversal():
    """主胜概率达到 70% 时覆盖方向锁负，并记下与锁的冲突。静态方向不再另写一套。"""
    judged = risk.judge_rows(
        [
            {'score': '1-0', 'market_avg': 6.0, 'lottery_odds': 5.0, 'pool': '市短'},
            {'score': '2-0', 'market_avg': 8.0, 'lottery_odds': 7.0, 'pool': '市短'},
            {'score': '0-1', 'market_avg': 7.0, 'lottery_odds': 4.0, 'pool': '市短'},
        ],
        lock_dir='负',
        static_direction='负',
        model_probs={'W': 0.72, 'D': 0.14, 'L': 0.14},
        goal_avg_odds={'0球': 9.0, '2球': 4.2, '3球': 5.0},
        gate_inputs={'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'total_goals': {'2球': 3.2},
        }},
    )
    assert judged['override_direction'] is True
    assert judged['direction_cn'] == '胜'
    # 夹具没有亚盘主客水位。缺亚盘不编造首选、次选。
    assert judged['primary_score'] == ''
    assert judged['secondary_score'] == ''
    assert '接口亚盘未取到' in ((judged.get('funnel') or {}).get('gaps') or [])
    assert judged['recognition']['direction'] == 'W'
    assert 'final_vs_lock(W!=L)' in judged['conflicts']
    assert not any('概率面保护' in note for note in judged['notes'])
    assert any('系统识别' in line for line in judged['log_lines'])
    assert any('—' in line for line in judged['log_lines'])


def test_liverpool_on_the_real_arbitration_path():
    """同一组利物浦数字走统一收敛仲裁，方向、首选、次选被闷平防线改写。"""
    rows = [
        {'score': '2-1', 'market_avg': 8.30, 'lottery_odds': 6.50},
        {'score': '3-1', 'market_avg': 13.55, 'lottery_odds': 11.00},
        {'score': '1-1', 'market_avg': 7.38, 'lottery_odds': 6.50},
        {'score': '0-0', 'market_avg': 15.39, 'lottery_odds': 15.00},
        {'score': '0-5', 'market_avg': 650, 'lottery_odds': 350},
    ]
    collector = app.OneMatchOnePlanCollector(match_name='利物浦 vs 利兹联', fixture_id='LIV')
    collector.register(app.ModuleVerdict(
        '泊松期望模型', direction='home', first_score='2-1', second_score='3-1',
        confidence=0.8,
    ))
    ctx = {
        'match_name': '利物浦 vs 利兹联',
        'ou_line': 2.5,
        'api_football_market': {
            'match_winner': {'Home': 3.40, 'Draw': 1.85, 'Away': 3.60},
            'asian_handicap': 0.0,
            'total_goals': {'0球': 5.13, '2球': 6.36, '3球': 9.50},
        },
        'model_probs': {'W': 0.5395, 'D': 0.2300, 'L': 0.2305},
        'goal_avg_odds': {'0球': 5.13, '2球': 6.36, '3球': 9.50},
        'short_head_side': 'L',
        'lam_home': 1.7,
        'lam_away': 0.9,
    }
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        arb = app.run_match_analysis_pipeline('LIV', ctx, rows, collector=collector)
    assert arb['final_direction'] == '平', arb.get('arbitration_log')
    assert arb['direction_code'] == 'draw'
    text = arb['arbitration_log']
    assert '0球低均赔' not in text
    assert '第一步' in text and '第四步' in text
    assert '0-5' in text
    assert arb['final_first_score'] in ('0-0', '1-1', '')
    rules = arb['attribution_rules']['risk_control']
    assert rules['removed_count'] == 1
    assert '0-0' in (arb.get('cold_cover') or []) or rules['primary_score'] == '0-0'
