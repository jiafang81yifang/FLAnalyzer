"""大小球只读本场 API-Football 盘口、大、小。旧的去水闸门和总进球顶替已删除。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ou = importlib.import_module('ou_tension')
pipe = importlib.import_module('blade_deepseek_pipeline')
risk = importlib.import_module('risk_control')


def test_old_tension_calculators_are_gone() -> None:
    source = (ROOT / 'ou_tension.py').read_text(encoding='utf-8')
    for name in (
        'dejuice_ou', 'judge_ou_tension', 'apply_score_pool_gate',
        'WATER_GAP', 'prefer_low_win', 'clean_sheet_tax',
    ):
        assert name not in source
        assert not hasattr(ou, name)


def test_collect_reads_api_football_ou_quotes_not_total_goals() -> None:
    rec = {
        'ou_line': 3.5,
        'ou_over': 2.03,
        'ou_under': 1.83,
        'ou_channel': 'mobile',
        'six_market_mobile': {'ou_line': 3.5, 'total_goals_odds': {'2': 9.9}},
        'fallback_500_ou': 2.94,
        'tg_avg_odds': {'2球': 8.8},
        'api_football_market': {
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 2.02,
            'total_goals': {'0球': 8.0, '1球': 4.1, '2球': 3.2},
        },
    }
    pack = ou.collect_ou_inputs(rec, rec)
    assert pack['line'] == 2.5
    assert pack['over'] == 1.85
    assert pack['under'] == 2.02
    assert pack['total_goals']['2球'] == 3.2
    assert pack['source'] == 'api_football'
    label = ou.judgement_ou_text(ou.read_api_football_ou(rec, rec))
    assert label.startswith('大球')
    assert '盘口 2.50' in label
    assert '大 1.85' in label
    assert '小 2.02' in label
    assert '总进球' not in label
    assert '3.50' not in label


def test_okooo_or_500_line_is_not_used_when_api_football_has_none() -> None:
    rec = {
        'ou_line': 3.5,
        'ou_channel': 'fallback_500',
        'six_market_mobile': {'ou_line': 2.75},
        'fallback_500_ou': 2.94,
        'api_football_market': {'ou_line': 2.5, 'total_goals': {'2球': 3.2}},
    }
    pack = ou.read_api_football_ou(rec, rec)
    assert pack['available'] is False
    assert pack['line'] is None
    assert pack['label'] == '接口大小球未取到'
    text = '\n'.join(ou.format_ou_tg_lines(pack))
    assert '接口大小球未取到' in text
    assert '总进球' not in text
    assert '3.50' not in text
    assert '2.75' not in text
    assert '2.94' not in text


def test_report_prints_api_football_ou_quotes() -> None:
    pack = ou.read_api_football_ou({
        'api_football_market': {
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 2.02,
            'total_goals': {'0球': 8.0, '2球': 3.2},
        },
    })
    assert pack['label'].startswith('大球')
    assert '盘口 2.50' in pack['label']
    assert '大 1.85' in pack['label']
    assert '小 2.02' in pack['label']
    assert '总进球' not in pack['label']
    text = '\n'.join(ou.format_ou_tg_lines(pack))
    assert '【大小球】' in text
    assert '出处 接口数据' in text
    assert '去水' not in text
    assert '水差' not in text
    assert 'Over' not in text


def test_judgement_reads_api_football_not_the_preferred_score() -> None:
    pack = ou.read_api_football_ou({
        'api_football_market': {
            'ou_line': 2.5, 'ou_over': 1.90, 'ou_under': 1.95,
            'total_goals': {'0球': 8.0, '1球': 4.1},
        },
    })
    block = pipe.build_final_judgement(
        {
            'final_first_score': '0-0',
            'final_second_score': '1-0',
            'final_direction': '平',
            'api_football_market': {
                'match_winner': {'Home': 1.80, 'Draw': 3.40, 'Away': 4.20},
                'ou_line': 2.5,
                'ou_over': 1.90,
                'ou_under': 1.95,
                'total_goals': {'0球': 8.0, '1球': 4.1},
            },
        },
        3.5,
        ou_tension=pack,
    )
    assert block['direction'] == '胜'
    assert '盘口 2.50' in block['ou']
    assert '总进球' not in block['ou']
    assert '由首选比分反推' not in '\n'.join(block['lines'])
    assert block['ou'] not in ('大', '小', '大球', '小球')


def test_unused_match_still_has_no_ou() -> None:
    block = pipe.invalid_analysis_judgement('未取到外部赛事接口数据')
    assert block['ou'] == ''
    assert block['primary_score'] == ''


def test_judge_rows_does_not_rewrite_scores_from_old_ou_pool() -> None:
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
        match_id='ou-af-1',
        model_probs={'W': 0.55, 'D': 0.25, 'L': 0.20},
        goal_avg_odds={'0球': 12.0, '1球': 5.0, '2球': 3.5},
        ah_line=-0.5,
        ou_inputs={
            'source': 'api_football',
            'ou_line': 2.5,
            'ou_over': 1.88,
            'ou_under': 1.96,
            'total_goals': {'0球': 8.0, '2球': 3.2},
            'ou_channel': 'api_football',
        },
        gate_inputs={
            'api_football_market': {
                'match_winner': {'Home': 1.70, 'Draw': 3.50, 'Away': 4.80},
                'asian_handicap': -0.5,
                'ou_line': 2.5,
                'ou_over': 1.88,
                'ou_under': 1.96,
                'total_goals': {'0球': 8.0, '2球': 3.2},
            },
        },
    )
    assert 'ou_tension_score_pool' not in (judged.get('applied_rules') or [])
    assert judged['ou_tension']['line'] == 2.5
    assert judged['ou_tension']['source'] == 'api_football'
    assert judged['direction_cn'] == '胜'
