"""反方向不得按竞彩隐含概率最高锁定首选；反推矩阵不得参与判别。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

recognizer = importlib.import_module('system_recognizer')
risk = importlib.import_module('risk_control')
report = importlib.import_module('score_discrimination_report')
v3 = importlib.import_module('score_direction_v3')

ScoreEntry = recognizer.ScoreEntry
MatchPacket = recognizer.MatchPacket
SystemRecognizer = recognizer.SystemRecognizer


def _recognize(**kwargs):
    kwargs.setdefault('match_id', 'BAN1')
    kwargs.setdefault('entries', [])
    if 'api_dir' not in kwargs:
        kwargs['api_dir'] = 'L' if (kwargs.get('model_probs') or {}).get('L', 0) >= 0.5 else 'W'
    side = kwargs.get('api_dir')
    if side == 'L':
        kwargs.setdefault('ah_line', 1.25)
        kwargs.setdefault('ah_home', 1.82)
        kwargs.setdefault('ah_away', 2.05)
    else:
        kwargs.setdefault('ah_line', -1.25)
        kwargs.setdefault('ah_home', 2.05)
        kwargs.setdefault('ah_away', 1.82)
    kwargs.setdefault('ou_line', 2.5)
    kwargs.setdefault('ou_over', 1.90)
    kwargs.setdefault('ou_under', 1.95)
    goals = dict(kwargs.get('goal_avg_odds') or {})
    for entry in kwargs.get('entries') or []:
        score = getattr(entry, 'score', '')
        if '-' in str(score):
            home, away = str(score).split('-', 1)
            if home.isdigit() and away.isdigit():
                goals[f'{int(home) + int(away)}球'] = 3.80
    kwargs['goal_avg_odds'] = goals
    return SystemRecognizer(MatchPacket(**kwargs)).recognize()


def test_reverse_direction_does_not_lock_primary_by_jingcai_implied_probability():
    """锁在主胜，概率面把方向翻到客胜。两条客胜 ΔP 与市均相同，竞彩赔率更低的不得当首选。"""
    result = _recognize(
        entries=[
            ScoreEntry('0-2', 6.0, 3.0, delta_p=0.02),
            ScoreEntry('0-1', 6.0, 9.0, delta_p=0.02),
            ScoreEntry('1-0', 5.0, 4.0, delta_p=0.05),
        ],
        lock_dir='W',
        model_probs={'L': 0.80, 'W': 0.10, 'D': 0.10},
        goal_avg_odds={'0球': 9.0, '2球': 4.0},
    )
    assert result['direction'] == 'L'
    assert result['primary_score'] == (result.get('funnel') or {}).get('primary_score')
    assert result['primary_score'] != '1-0'


def test_reverse_direction_still_ranks_by_unrounded_delta_p():
    """反方向里 ΔP 更高者仍是首选，即使它的竞彩隐含概率更低。"""
    result = _recognize(
        entries=[
            ScoreEntry('0-2', 6.0, 3.0, delta_p=0.001),
            ScoreEntry('0-1', 6.0, 9.0, delta_p=0.02),
            ScoreEntry('1-0', 5.0, 4.0, delta_p=0.05),
        ],
        lock_dir='W',
        model_probs={'L': 0.80, 'W': 0.10, 'D': 0.10},
        goal_avg_odds={'0球': 9.0, '2球': 4.0},
    )
    assert result['direction'] == 'L'
    assert result['primary_score'] in {None, '0-1', '0-2'}
    assert result['primary_score'] != '1-0'


def test_judge_rows_does_not_fill_a_missing_market_with_jingcai_probability():
    """消费识别结果的路径：反方向两条都缺市均时，不得按竞彩隐含概率最高写首选。"""
    judged = risk.judge_rows(
        [
            {'score': '0-2', 'lottery_odds': 3.0},
            {'score': '0-1', 'lottery_odds': 9.0},
            {'score': '1-0', 'market_avg': 5.0, 'lottery_odds': 4.5},
        ],
        lock_dir='胜',
        model_probs={'L': 0.80, 'W': 0.10, 'D': 0.10},
        goal_avg_odds={'0球': 9.0, '2球': 4.0},
        gate_inputs={'api_football_market': {
            'match_winner': {'Home': 4.20, 'Draw': 3.50, 'Away': 1.80},
            'asian_handicap': 1.25,
            'asian_handicap_odds': {'home': 1.82, 'away': 2.05},
            'ou_line': 2.5,
            'ou_over': 1.90,
            'ou_under': 1.95,
            'total_goals': {'1球': 3.80, '2球': 3.90},
        }},
    )
    recognition = judged['recognition']
    assert recognition['direction'] == 'L'
    assert recognition['primary_score'] not in {'0-2', '0-1'}
    assert judged['primary_score'] not in {'0-2', '0-1'}
    text = '\n'.join(judged['log_lines'])
    assert '竞彩隐含概率最高' not in text


def test_home_score_with_lower_jingcai_odds_does_not_steal_a_reverse_primary():
    """方向留在主胜时，客胜里竞彩隐含概率更高的比分不得变成首选。"""
    result = _recognize(
        entries=[
            ScoreEntry('1-0', 6.0, 8.0, delta_p=0.01),
            ScoreEntry('2-0', 7.0, 7.5, delta_p=0.03),
            ScoreEntry('0-1', 4.0, 4.20, delta_p=0.20),
        ],
        lock_dir='W',
        model_probs={'W': 0.80, 'D': 0.10, 'L': 0.10},
        goal_avg_odds={'0球': 9.0, '2球': 4.0},
    )
    assert result['direction'] == 'W'
    assert result['primary_score'] != '0-1'
    assert result['primary_score'] in {None, '1-0', '2-0'}


def test_audit_tie_does_not_use_jingcai_odds():
    """旧审计路径同差时按比分名，不按更低的竞彩赔率锁定首选。"""
    data = risk.MatchAuditInput(
        scores=[
            risk.MatchScore('0-2', 8.0, 3.0),
            risk.MatchScore('0-1', 14.0, 9.0),
            risk.MatchScore('1-0', 6.0, 5.0),
        ],
        model_probs={'W': 0.2, 'D': 0.2, 'L': 0.6},
        goal_avg_odds={'0球': 9.0, '2球': 4.0},
    )
    audited = risk.SixMatchAuditUpgrader(data).audit('L')
    assert audited['direction'] == 'L'
    assert audited['primary_score'] == '0-1'


def test_breakdown_lands_by_delta_p_not_by_the_reverse_matrix():
    """逐场拆解：ΔP 更高的比分落选，即使它在另一侧、市均占比更低、竞彩赔率更高。"""
    facts = {
        'rows': [
            {'score': '0-2', 'wdl': '负', 'delta_p': 0.01, 'jc': 3.0, 'market_pct': 0.40},
            {'score': '0-1', 'wdl': '负', 'delta_p': 0.05, 'jc': 9.0, 'market_pct': 0.10},
        ],
        'short_by_dir': {'胜': [], '平': [], '负': ['0-2']},
        'hot_by_dir': {'胜': [], '平': [], '负': ['0-1']},
        'parts': {'short': [], 'hot': [], 'edge': [], 'missing': []},
    }
    by_short = report._land_score('负', '市短', facts, [])
    by_hot = report._land_score('负', '市热', facts, [])
    assert by_short['scores'] == ['0-1']
    assert by_hot == by_short
    assert '反推矩阵：' not in by_short['basis']


def test_reverse_matrix_does_not_change_direction_or_the_breakdown(monkeypatch: pytest.MonkeyPatch):
    """把反推矩阵整侧对调：方向不变，逐场拆解正文也不变，且不出现反推结论或反超判定。"""
    from tests.test_discrimination_report import _lines, _pack, _text

    pack = _pack('short_many')
    before_lines = _lines(pack)
    before = _text(before_lines)
    before_res = v3.identify_direction_and_matrix(
        *_facts_args(pack),
    )

    real = v3._judge_matrix_from_direction

    def flipped(*args, **kwargs):
        side, reason, pool = real(*args, **kwargs)
        swap = {'市热': '市短', '市短': '市热'}
        return swap.get(side, side), reason, pool

    monkeypatch.setattr(v3, '_judge_matrix_from_direction', flipped)
    after_res = v3.identify_direction_and_matrix(*_facts_args(pack))
    after = _text(_lines(pack))

    assert after_res.predicted_direction == before_res.predicted_direction
    assert after_res.predicted_direction in ('胜', '负')
    assert after_res.likely_matrix != before_res.likely_matrix
    assert after == before
    assert '反推矩阵：' not in before
    assert '反超判定' not in before
    assert '超过竞争方向' not in before
    assert '由平局保护项定' not in before
    assert '最终归属比分' in before


def _facts_args(pack):
    facts = report.match_facts(pack, lam_home=1.4, lam_away=1.1)
    return (
        facts['metrics'],
        facts['short_by_dir'],
        facts['hot_by_dir'],
        facts['lam_home'],
        facts['lam_away'],
    )
