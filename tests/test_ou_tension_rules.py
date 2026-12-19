"""大小球张力五层闸门：先去水，再比水差、盘线位移和比分池。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

tension = importlib.import_module('ou_tension')
pipe = importlib.import_module('blade_deepseek_pipeline')
risk = importlib.import_module('risk_control')


def test_dejuice_then_under_when_over_water_is_higher() -> None:
    pack = tension.dejuice_ou(2.03, 1.83)
    assert pack is not None
    assert pack['delta'] == 2.03 - 1.83
    assert pack['p_under'] > pack['p_over']
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-0.5)
    assert judged['side'] == 'under'
    assert judged['p_under'] > judged['p_over']
    assert '偏小' in judged['label']
    assert judged['demote_high_scores'] is True


def test_gap_below_threshold_is_balanced_not_a_strong_side() -> None:
    judged = tension.judge_ou_tension(line=2.5, over=1.92, under=1.88, ah_line=-0.25)
    assert abs(judged['delta']) < 0.15
    assert judged['side'] == 'balanced'
    assert judged['label'].startswith('胶着')


def test_line_drop_and_under_water_drop_is_true_under() -> None:
    judged = tension.judge_ou_tension(
        line=3.0, over=1.95, under=1.85,
        open_line=3.5, open_over=1.90, open_under=1.95,
        ah_line=-0.5,
    )
    assert judged['movement'] == 'true_under'
    assert judged['strength'] == 'strong'
    assert '走小' in judged['label']


def test_line_rise_and_over_water_drop_is_true_over() -> None:
    judged = tension.judge_ou_tension(
        line=3.5, over=1.80, under=2.05,
        open_line=3.0, open_over=1.95, open_under=1.85,
        ah_line=-1.5,
    )
    assert judged['movement'] == 'true_over'
    assert '走大' in judged['label']
    assert judged['allow_high_scores'] is True


def test_high_line_with_over_water_higher_is_fake_tension() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-1.0)
    assert judged['fake_tension'] is True
    assert any('高线硬扛' in note for note in judged['notes'])


def test_under_bias_demotes_four_goal_scores_unless_strong_cover() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-0.5)
    gated = tension.apply_score_pool_gate(
        '4-0', '3-1', ['4-0', '3-1', '2-0', '1-0'], judged,
    )
    assert gated['primary_score'] == '2-0'
    assert '4-0' not in (gated['primary_score'], gated['secondary_score'])


def test_deep_handicap_and_over_allows_high_scores() -> None:
    judged = tension.judge_ou_tension(
        line=3.5, over=1.80, under=2.05, ah_line=-1.5,
        model_probs={'W': 0.72, 'D': 0.16, 'L': 0.12},
    )
    gated = tension.apply_score_pool_gate(
        '4-0', '3-0', ['4-0', '3-0', '2-0'], judged,
    )
    assert gated['primary_score'] == '4-0'
    assert gated['changed'] is False


def test_handicap_two_goals_against_under_cannot_keep_high_first() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-1.5)
    assert judged['prefer_low_win'] is True
    gated = tension.apply_score_pool_gate(
        '4-0', '5-0', ['4-0', '5-0', '3-0', '2-0'], judged,
    )
    assert gated['primary_score'] in ('2-0', '3-0')
    assert gated['primary_score'] not in ('4-0', '5-0')


def test_balanced_waters_and_missing_ah_hold_the_first_pick() -> None:
    judged = tension.judge_ou_tension(line=2.5, over=1.90, under=1.88)
    assert judged['hold_first_pick'] is True
    gated = tension.apply_score_pool_gate('1-0', '2-0', ['1-0', '2-0'], judged)
    assert gated['held'] is True
    assert gated['primary_score'] == ''
    assert gated['secondary_score'] == ''


def test_missing_waters_do_not_invent_a_side() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=None, under=1.83, ah_line=-0.5)
    assert judged['side'] == ''
    assert judged['label'] == '盘口 3.50'
    assert tension.dejuice_ou(2.03, None) is None


def test_capped_bucket_is_not_a_substitute_for_jingcai_five_nil() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-0.5)
    gated = tension.apply_score_pool_gate(
        '5-0', '胜其它', ['5-0', '胜其它', '2-0'], judged,
    )
    assert gated['primary_score'] == '2-0'
    assert gated['secondary_score'] != '胜其它'


def test_judgement_reads_tension_not_the_preferred_score() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-0.5)
    block = pipe.build_final_judgement(
        {
            'final_first_score': '0-0',
            'final_second_score': '1-0',
            'final_direction': '平',
        },
        3.5,
        ou_tension=judged,
    )
    assert block['direction'] == '平'
    assert '偏小' in block['ou']
    assert '由首选比分反推' not in '\n'.join(block['lines'])
    assert block['ou'] not in ('大', '小', '大球', '小球')


def test_unused_match_still_has_no_ou() -> None:
    block = pipe.invalid_analysis_judgement('未取到外部赛事接口数据')
    assert block['ou'] == ''
    assert block['primary_score'] == ''


def test_judge_rows_applies_the_pool_gate_after_recognize() -> None:
    rows = []
    for score, market, jc in (
        ('4-0', 18.0, 21.0),
        ('2-0', 8.0, 8.4),
        ('1-0', 7.5, 7.8),
        ('3-0', 12.0, 13.0),
        ('0-0', 11.0, 10.5),
        ('1-1', 8.0, 7.6),
        ('0-1', 9.0, 9.2),
    ):
        rows.append({
            'score': score,
            'market_odds': market,
            'jc_odds': jc,
            'in_hot': False,
            'in_short': True,
            'level': False,
        })
    judged = risk.judge_rows(
        rows,
        lock_dir='W',
        game_dir='W',
        match_id='tension-1',
        model_probs={'W': 0.55, 'D': 0.25, 'L': 0.20},
        goal_avg_odds={'0球': 12.0, '1球': 5.0, '2球': 3.5},
        ah_line=-0.5,
        ou_inputs={
            'line': 3.5,
            'over': 2.03,
            'under': 1.83,
            'ah_line': -0.5,
            'odds_1x2': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'model_probs': {'W': 0.55, 'D': 0.25, 'L': 0.20},
        },
    )
    assert judged['primary_score'] != '4-0'
    assert judged['ou_tension']['side'] == 'under'


def test_tg_lines_are_chinese_and_show_dejuiced_probs() -> None:
    judged = tension.judge_ou_tension(line=3.5, over=2.03, under=1.83, ah_line=-0.5)
    text = '\n'.join(tension.format_ou_tension_tg_lines(judged))
    assert '【大小球张力】' in text
    assert '去水后' in text
    assert '水差' in text
    assert 'Over' not in text
    assert 'Under' not in text
