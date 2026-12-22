"""规则正文仍矛盾的报告面与门控接线。内部缺项键保持原样。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
sdr = importlib.import_module('score_discrimination_report')
gate = importlib.import_module('trap_gate_score_engine')
jc = importlib.import_module('sporttery_jc')
guard = importlib.import_module('tests.tg_text_guard')

DSA = pipe.DeepSeekAnalyzer


def test_missing_metric_keys_stay_internal_and_render_chinese() -> None:
    rows = [
        {'score': option, 'market': None, 'jc': 6.5, 'wdl': '胜'}
        for option in ('1-0',)
    ]
    info = sdr.direction_metrics(rows)
    assert '胜.signed_diff' in info['missing']
    assert '胜.deviation' in info['missing']
    text = '\n'.join(sdr.format_match_discrimination_tg_lines(
        {'rows': [
            {'score': option, 'market': None, 'jc': 6.5,
             'market_odds_raw': None, 'jc_odds_raw': 6.5}
            for option in pipe.JCZQ_ALL_OPTIONS
        ]},
        home='甲队', away='乙队', match_id='9003',
    ))
    assert 'signed_diff' not in text
    assert 'deviation' not in text
    assert '胜向均差' in text
    assert '胜向偏离度' in text
    guard.assert_no_english(text, extra_names=('甲队', '乙队'))


def test_zero_info_reason_renders_without_english() -> None:
    rendered = sdr.render_gap_text(
        '本场 31 项全部落在 edge（市均 == 竞彩，diff 全零）：'
        '市短/市热双向计数全为 0，三向均差与偏离度全为 0.0，'
        '无任何判别信息；按规范 B 节在保护计算之前短路，判【未定】'
    )
    assert 'edge' not in rendered
    assert 'diff' not in rendered
    assert ' B ' not in rendered
    guard.assert_no_english(rendered)
    assert '中性' in rendered


def test_trap_gate_missing_wdl_side_is_dash_and_true_zero_stays() -> None:
    missing = '\n'.join(gate.format_trap_gate_tg_lines({
        'regime': '常规可算',
        'trap_risk': 0.0,
        'wdl': {'W': 0.5},
    }))
    assert '胜 0.50' in missing
    assert '平 —' in missing
    assert '负 —' in missing
    assert '平 0.00' not in missing
    zero = '\n'.join(gate.format_trap_gate_tg_lines({
        'regime': '常规可算',
        'trap_risk': 0.0,
        'wdl': {'W': 0.0, 'D': 0.0, 'L': 0.0},
    }))
    assert '胜 0.00' in zero
    assert '平 0.00' in zero
    assert '负 0.00' in zero


def test_gate_reads_asian_handicap_already_on_six_market() -> None:
    collected = gate.collect_gate_inputs({
        'six_market_mobile': {'asian_handicap': -0.75, 'ou_line': 2.75},
        'api_football_market': {
            'asian_handicap': -0.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
            'total_goals': {'2球': 3.2},
            'match_winner': {'Home': 1.9, 'Draw': 3.4, 'Away': 4.1},
        },
    })
    assert collected['ah_line'] == -0.25
    assert collected['ou_line'] is None
    pack = gate.run_trap_gate({
        'six_market_mobile': {'asian_handicap': -0.75, 'ou_line': 2.75},
        'api_football_market': {
            'asian_handicap': -0.25,
            'asian_handicap_odds': {'home': 1.93, 'away': 1.96},
            'total_goals': {'2球': 3.2},
            'match_winner': {'Home': 1.9, 'Draw': 3.4, 'Away': 4.1},
        },
        'lam_home': 1.45,
        'lam_away': 1.10,
    })
    flags = pack.get('quality_flags') or []
    assert 'missing:ah_line' not in flags


def test_gate_does_not_read_okooo_ou_when_api_football_has_none() -> None:
    collected = gate.collect_gate_inputs({
        'six_market_mobile': {'asian_handicap': -0.75, 'ou_line': 2.75},
        'ou_line': 2.75,
        'asian_handicap': -0.75,
    })
    assert collected['ah_line'] is None
    assert collected['ou_line'] is None


def test_merged_table_missing_market_uses_em_dash() -> None:
    lines = jc.format_merged_heat_jc_tg_lines({
        'rows': [{'score': '1-0', 'jc_odds': 3.4}],
    })
    body = '\n'.join(lines)
    assert '—' in body
    assert ' 1-0' in body
    assert not any(cell == '-' for cell in body.split())


def test_missing_head_share_is_em_dash_not_zero() -> None:
    pack = {
        'rows': [
            {'score': option, 'market': None, 'jc': 5.0,
             'market_odds_raw': None, 'jc_odds_raw': 5.0}
            for option in pipe.JCZQ_ALL_OPTIONS
        ],
    }
    payload = {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'scores': {option: 5.0 for option in pipe.JCZQ_ALL_OPTIONS},
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -0.50,
            'asian_handicap_label': '-0.50',
            'asian_handicap_odds': {'home': 1.90, 'away': 1.96},
            'ou_line': 2.50,
            'ou_over': 1.80,
            'ou_under': 2.05,
        },
        'jc_score_odds': {option: 5.0 for option in pipe.JCZQ_ALL_OPTIONS},
    }
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home='甲队', away='乙队', payload=payload,
    ))
    assert '头向无 —' in text
    assert '头向无 0.00%' not in text
