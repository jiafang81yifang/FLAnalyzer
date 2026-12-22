"""仲裁层要交出同向候选序，不能只留首选、次选两格。

识别器的早退、0.70 / 0.50 和去水口径都不在这里改。缺字段时候选序留空。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    recognizer = importlib.import_module('system_recognizer')

SOURCE = (ROOT / 'system_recognizer.py').read_text(encoding='utf-8')


def _arbitrate(rows, **ctx):
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='MULTI')
    collector.register(app.ModuleVerdict(
        '泊松期望模型', direction='away', first_score='0-1', second_score='0-2',
        confidence=0.8,
    ))
    payload = {
        'match_name': '甲 vs 乙',
        'ou_line': 2.5,
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -1.25,
            'asian_handicap_odds': {'home': 2.05, 'away': 1.82},
            'ou_line': 2.5,
            'ou_over': 1.90,
            'ou_under': 1.95,
            'total_goals': {'1球': 3.90, '2球': 3.80, '3球': 4.00},
        },
        'model_probs': {'W': 0.82, 'D': 0.09, 'L': 0.09},
        'goal_avg_odds': {'0球': 9.0, '2球': 4.2},
        'score_odds_rows': rows,
    }
    payload.update(ctx)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return app.UnifiedConvergenceArbitrator.arbitrate(collector, payload)


def test_recognizer_thresholds_and_early_exit_stay_put():
    """0.70 / 0.50 和缺字段早退仍在识别器里，本任务不改它们。"""
    assert 'api_dir' in SOURCE
    assert 'required_fields_present' in SOURCE
    assert 'top_prob >= 0.70' not in SOURCE


def test_same_direction_pool_is_longer_than_the_official_pair():
    """三个主胜报价都进候选序；顺序跟识别器的 ΔP，不退回原始赔率差。"""
    rows = [
        {'score': '1-0', 'market_avg': 6.0, 'lottery_odds': 5.0, 'in_short': True},
        {'score': '2-0', 'market_avg': 8.0, 'lottery_odds': 7.0, 'in_short': True},
        {'score': '2-1', 'market_avg': 9.0, 'lottery_odds': 8.5, 'in_short': True},
        {'score': '0-1', 'market_avg': 7.0, 'lottery_odds': 6.5, 'in_hot': True},
    ]
    arb = _arbitrate(rows)
    assert arb['final_direction'] == '胜'
    assert arb['final_first_score']
    assert arb['final_second_score']
    assert arb['scores'][0] == arb['final_first_score']
    assert arb['final_second_score'] in arb['scores']
    assert arb['scores'][:2] == [arb['final_first_score'], arb['final_second_score']]
    assert arb['recognition']['candidate_scores'] == arb['scores']
    assert 'four_layer_funnel' in (arb['recognition'].get('applied_rules') or [])


def test_missing_fields_leave_the_candidate_list_empty():
    """缺字段不补候选，也不把模块票写进候选序。"""
    arb = _arbitrate(
        [{'score': '1-0', 'market_avg': 6.0, 'lottery_odds': 5.0, 'in_short': True}],
        missing_fields=['goal_avg_odds'],
        direction_lock_payload={
            'direction_lock': {
                'locked': True, 'direction': '平', 'source': 'operator', 'scores': ['0-0'],
            },
        },
    )
    assert arb['recognition']['status'] == 'blocked_missing_fields'
    assert arb['final_first_score'] == ''
    assert arb['final_second_score'] == ''
    assert arb['scores'] == []
    assert '候选序' not in arb['arbitration_log']
    assert '0-1' not in arb['scores']
    assert '1-0' not in arb['scores']


def test_no_verdicts_fallback_has_an_empty_candidate_list():
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='EMPTY')
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        arb = app.UnifiedConvergenceArbitrator.arbitrate(collector, {'ou_line': 2.5})
    assert arb['scores'] == []
    assert arb['final_first_score'] == ''


def test_judgement_reads_the_second_candidate_when_the_pair_slot_is_empty():
    """次选槽空着时，判定块从候选序里取下一个不同的比分，不另找来源。"""
    pipe = importlib.import_module('blade_deepseek_pipeline')
    judged = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '', 'scores': ['1-0', '2-0', '2-1']},
        2.5,
    )
    assert judged['primary_score'] == '1-0'
    assert judged['secondary_score'] == '2-0'
    assert judged['source']['secondary_score'] == 'arbitration'


def test_candidate_scores_follow_the_recognizer_order():
    """候选序就是识别器选首选时排好的那一列，不另排一次。"""
    packet = recognizer.MatchPacket(
        match_id='ORD',
        entries=[
            recognizer.ScoreEntry('2-1', 9.0, 8.5, in_short=True),
            recognizer.ScoreEntry('1-0', 6.0, 5.0, in_short=True),
            recognizer.ScoreEntry('2-0', 8.0, 7.0, in_short=True),
            recognizer.ScoreEntry('0-1', 7.0, 6.5, in_hot=True),
        ],
        game_dir='W',
        api_dir='W',
        model_probs={'W': 0.82, 'D': 0.09, 'L': 0.09},
        goal_avg_odds={'1球': 3.90, '2球': 3.80, '3球': 4.00},
        ah_line=-1.25,
        ah_home=2.05,
        ah_away=1.82,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
    )
    result = recognizer.SystemRecognizer(packet).recognize()
    assert result['candidate_scores']
    assert result['primary_score'] == result['candidate_scores'][0]
    assert result['secondary_score'] in result['candidate_scores']
    assert result['direction'] == 'W'
    assert result['candidate_scores'][0] == result['primary_score']


@pytest.mark.parametrize('prob', [0.70, 0.50, 0.49])
def test_probability_thresholds_still_decide_the_direction(prob):
    """概率面不再决定方向。接口方向保持为负，候选仍落在该方向。"""
    short = prob >= 0.50
    packet = recognizer.MatchPacket(
        match_id='THR',
        entries=[
            recognizer.ScoreEntry('1-0', 6.0, 5.0, in_short=short, in_hot=not short),
            recognizer.ScoreEntry('0-1', 7.0, 6.0, in_hot=True),
        ],
        lock_dir='L',
        api_dir='L',
        model_probs={'W': prob, 'D': 0.1, 'L': round(0.9 - prob, 2)},
        goal_avg_odds={'1球': 3.80, '2球': 3.90},
        ah_line=1.25,
        ah_home=1.82,
        ah_away=2.05,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
    )
    result = recognizer.SystemRecognizer(packet).recognize()
    assert result['direction'] == 'L'
    assert result['candidate_scores']
    assert result['primary_score'] in set(result['candidate_scores'])
