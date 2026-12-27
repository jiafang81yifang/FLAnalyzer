"""大小球盘口锚点展示：有报价写成「2.5大球  赔率」「3.5小球  赔率」。

只改报告展示。大小球判定与不编赔率保持原样；缺值写「2.5大球  接口未取到」，
不再写「二点五大球：」「三点五小球：」。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
ou = importlib.import_module('ou_tension')


def _quoted_payload(**extra):
    payload = {
        'match': '布拉加 vs 维塞乌',
        'home': '布拉加',
        'away': '维塞乌',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -1.25,
            'asian_handicap_label': '-1.25',
            'asian_handicap_odds': {'home': 1.95, 'away': 1.93},
            'ou_line': 2.50,
            'ou_over': 1.74,
            'ou_under': 2.15,
            'ou_quotes': {
                '2.50': {'over': 1.33, 'under': 3.20},
                '3.50': {'over': 2.40, 'under': 1.95},
            },
            'ou_25_over': 1.33,
            'ou_35_under': 1.95,
        },
        'analysis_invalid': False,
    }
    payload.update(extra)
    return payload


def test_quoted_anchors_use_line_number_side_two_spaces_odds() -> None:
    text = '\n'.join(pipe.format_api_football_fetched_detail_lines(
        _quoted_payload(), _quoted_payload(), indent='',
    ))
    assert '2.5大球  1.33' in text
    assert '3.5小球  1.95' in text
    assert '二点五大球：1.33' not in text
    assert '三点五小球：1.95' not in text
    assert '2.5大球 1.33' not in text
    assert '3.5小球 1.95' not in text
    assert pipe.format_ou_anchor_quote_line(2.5, '大球', 1.33) == '2.5大球  1.33'
    assert pipe.format_ou_anchor_quote_line(3.5, '小球', 1.95) == '3.5小球  1.95'


def test_missing_anchors_use_the_same_wording_with_a_gap() -> None:
    text = '\n'.join(pipe.format_api_football_fetched_detail_lines(
        {'api_football_market': {'match_winner': {'Home': 1.70}}},
        {'api_football_market': {'match_winner': {'Home': 1.70}}},
        indent='',
    ))
    assert '2.5大球  接口未取到' in text
    assert '3.5小球  接口未取到' in text
    assert '二点五' not in text
    assert '三点五' not in text
    assert '1.33' not in text
    assert '1.95' not in text


def test_ou_judgement_text_is_unchanged_by_anchor_wording() -> None:
    payload = _quoted_payload()
    pack = ou.read_api_football_ou(payload)
    assert pack['label'].startswith('大球')
    assert '盘口 2.50' in pack['label']
    assert '大 1.74' in pack['label']
    assert '小 2.15' in pack['label']
    analysis = '\n'.join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    assert '赛果：胜；客赢盘；大球' in analysis
    assert '大球 盘口 2.50，大 1.74，小 2.15' in analysis
    assert '2.5大球  1.33' in analysis
    assert '3.5小球  1.95' in analysis
    assert '二点五大球：1.33' not in analysis
    assert '三点五小球：1.95' not in analysis


def test_tg_report_shows_new_anchor_wording() -> None:
    payload = _quoted_payload()
    analysis = '\n'.join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    assembled = '\n'.join(pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 布拉加 vs 维塞乌 2026-12-20 21:30',
        ds_payload=payload,
        home='布拉加',
        away='维塞乌',
        deepseek_section_lines=pipe.format_data_analysis_api_tg_lines(payload, rec=payload),
    ))
    assert '[周六001] 布拉加 vs 维塞乌 2026-12-20 21:30' in assembled
    assert '2.5大球  1.33' in analysis
    assert '3.5小球  1.95' in analysis
    assert '2.5大球  1.33' in assembled
    assert '3.5小球  1.95' in assembled
    assert 'Over' not in analysis
    assert 'Under' not in analysis


def test_embedded_single_file_copy_uses_new_anchor_wording() -> None:
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    embedded = source.split('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<', 1)[0]
    assert 'format_ou_anchor_quote_line' in embedded
    assert '2.5大球' in embedded
    assert '3.5小球' in embedded
    assert '二点五大球：{float(ou25):.2f}' not in embedded
    assert '三点五小球：{float(ou35):.2f}' not in embedded
    assert '二点五大球：' not in embedded
    assert '三点五小球：' not in embedded
    assert "2.5大球  接口未取到" in embedded
    assert "3.5小球  接口未取到" in embedded
