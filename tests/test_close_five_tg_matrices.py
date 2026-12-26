"""五张对照/矩阵表停发 TG：计算与渲染器仍在，电报正文不再出现表头或表体。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
jc = importlib.import_module('sporttery_jc')

DSA = pipe.DeepSeekAnalyzer

CLOSED_HEADERS = (
    '【胜平负赔率对比】',
    '【总进球赔率对比】',
    '市短比分矩阵',
    '市热·胜平负比分矩阵',
    '市均***竞彩对比表',
)

KEPT_MARKERS = (
    '[周六001] 甲队 vs 乙队',
    '31项市均×竞彩对比表',
    '【市热·市短分布｜冷门窗口】',
    '【市短 / 市热 研判】',
    '🧠【数据分析研判报告】',
    '【最终判定】',
)


def _pack() -> dict:
    return DSA.build_theo_mkt_31_pack(
        [],
        extra_market_odds={
            '1-0': 6.5, '2-0': 8.0, '2-1': 9.0, '0-0': 9.5, '1-1': 7.2,
            '0-1': 11.0, '0-2': 13.0, '1-2': 12.0, '2-2': 14.0,
        },
        jc_score_odds={
            '1-0': 7.1, '2-0': 8.8, '2-1': 9.6, '0-0': 8.4, '1-1': 6.8,
            '0-1': 10.2, '0-2': 14.5, '1-2': 13.1, '2-2': 15.0,
        },
        lam_home=1.35,
        lam_away=1.05,
        home='甲队',
        away='乙队',
    )


def _used_payload(pack: dict) -> dict:
    return {
        'match': '甲队 vs 乙队',
        'home': '甲队',
        'away': '乙队',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'total_goals': {'0球': 8.0, '1球': 4.2, '2球': 3.2, '3球': 3.8},
            'scores': {'1-0': 6.5, '2-0': 8.0, '0-0': 9.5, '1-1': 7.2, '0-1': 11.0},
            'asian_handicap': -0.5,
            'asian_handicap_odds': {'home': 1.90, 'away': 1.95},
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 1.95,
        },
        'odds_1x2': {'Home': 1.80, 'Draw': 3.50, 'Away': 4.40},
        'total_goals_odds': {'0': 8.2, '1': 4.0, '2': 3.4, '3': 3.9},
        'jc_score_odds': dict(pack and {
            row['score']: row.get('jc_odds_raw')
            for row in pack.get('rows') or []
            if row.get('jc_odds_raw')
        }),
        'theo_mkt_31_pack': pack,
        'analysis_invalid': False,
    }


def _header_lines(text: str) -> list[str]:
    heads: list[str] = []
    for line in text.splitlines():
        plain = DSA._plain_tg_line(line)
        plain = DSA._CLOSED_TG_MATRIX_PAGE_RE.sub('', plain).strip()
        if DSA._is_closed_tg_matrix_header(plain) or DSA._is_closed_tg_matrix_header(line):
            heads.append(line)
    return heads


def _assembled(**extra) -> str:
    pack = extra.pop('pack', None) or _pack()
    payload = extra.pop('payload', None) or _used_payload(pack)
    kwargs = {
        'title_line': '[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        'theo_mkt_31_pack': pack,
        'ds_payload': payload,
        'home': '甲队',
        'away': '乙队',
        'deepseek_section_lines': ['🧠【数据分析研判报告】', '  方向：胜'],
        'final_judgement': {
            'primary_score': '1-0',
            'secondary_score': '2-0',
            'direction': '胜',
            'ou': '大球',
        },
    }
    kwargs.update(extra)
    return '\n'.join(DSA.build_deepseek_only_tg_sections(**kwargs))


def test_renderers_still_build_the_five_tables() -> None:
    pack = _pack()
    payload = _used_payload(pack)
    compare = '\n'.join(pipe.format_api_football_odds_compare_tg_lines(payload))
    assert '【胜平负赔率对比】' in compare
    assert '【总进球赔率对比】' in compare
    short = DSA.format_short_score_matrix_tg_lines(pack, home='甲队', away='乙队')
    hot = DSA.format_jingcai_hot_wdl_matrix_tg_lines(pack, home='甲队', away='乙队')
    merged = jc.format_merged_heat_jc_tg_lines({
        'rows': [{'score': '1-0', 'heat': 0.12, 'jc_odds': 7.1}],
    })
    odds_table = DSA.format_market_vs_jingcai_odds_tg_lines(pack, home='甲队', away='乙队')
    assert short[0] == '市短比分矩阵'
    assert hot[0] == '市热·胜平负比分矩阵'
    assert merged[0] == '📊【市均***竞彩对比表】'
    assert odds_table[0] == '📈【市均***竞彩对比表】'
    compared = pipe.compare_api_football_board(
        payload['api_football_market']['match_winner'],
        payload['odds_1x2'],
        ('胜', '平', '负'),
        goals=False,
    )
    assert compared['rows']


def test_assembled_tg_omits_the_five_tables_and_keeps_other_reports() -> None:
    text = _assembled()
    assert _header_lines(text) == [], _header_lines(text)
    for marker in KEPT_MARKERS:
        assert marker in text, marker
    assert '本场已用 API-Football' in text
    assert '31项市均×竞彩对比表' in text
    assert '逐项见市短比分矩阵' not in text


def test_stale_caller_lines_cannot_put_the_tables_back() -> None:
    pack = _pack()
    payload = _used_payload(pack)
    text = _assembled(
        pack=pack,
        payload=payload,
        jingcai_hot_wdl_tg_lines=DSA.format_jingcai_hot_wdl_matrix_tg_lines(
            pack, home='甲队', away='乙队',
        ),
        jc_vs_hot_tg_lines=jc.format_merged_heat_jc_tg_lines({
            'rows': [{'score': '1-0', 'heat': 0.12, 'jc_odds': 7.1}],
        }),
        wdl_matrix_tg_lines=DSA.format_short_score_matrix_tg_lines(
            pack, home='甲队', away='乙队',
        ),
        market_vs_jingcai_tg_lines=DSA.format_market_vs_jingcai_odds_tg_lines(
            pack, home='甲队', away='乙队',
        ),
    )
    assert _header_lines(text) == [], _header_lines(text)
    assert '【市短 / 市热 研判】' in text
    assert '【最终判定】' in text


def test_paginated_and_summary_copies_are_stripped_before_send() -> None:
    pack = _pack()
    short = DSA.format_short_score_matrix_tg_lines(pack, home='甲队', away='乙队')
    hot = DSA.format_jingcai_hot_wdl_matrix_tg_lines(pack, home='甲队', away='乙队')
    compare = pipe.format_api_football_odds_compare_tg_lines(_used_payload(pack))
    merged = jc.format_merged_heat_jc_tg_lines({
        'rows': [{'score': '1-1', 'heat': 0.11, 'jc_odds': 6.8}],
    })
    leaked = '\n'.join([
        '[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        '📈【31项市均×竞彩对比表】',
        '  01 1-0  市均 6.50',
        '市短比分矩阵（1/2）',
        *short[1:],
        '\x0c市短比分矩阵（2/2）',
        '|【胜】| 1/13 | -0.60 | 1-0 |',
        ' 绝对均市-竞 胜=1.20',
        *hot,
        *compare,
        *merged,
        '【市热·市短分布｜冷门窗口】',
        ' 市热(1)：胜1',
        '【市短 / 市热 研判】',
        ' ① 分布项数：市短 1 项，市热 1 项',
        '🧠【数据分析研判报告】',
        '  方向：胜',
        '🎯【最终判定】',
        '  首选 1-0',
    ])
    cleaned = DSA.strip_judgment_tg_suppressed_sections(leaked)
    assert _header_lines(cleaned) == [], _header_lines(cleaned)
    assert '市短比分矩阵（' not in cleaned
    assert '|【胜】| 1/13 |' not in cleaned
    assert '绝对均市-竞' not in cleaned
    for marker in (
        '[周六001] 甲队 vs 乙队',
        '31项市均×竞彩对比表',
        '【市热·市短分布｜冷门窗口】',
        '【市短 / 市热 研判】',
        '🧠【数据分析研判报告】',
        '【最终判定】',
    ):
        assert marker in cleaned, marker


def test_research_keeps_missing_and_neutral_counts_without_closed_table_pointer() -> None:
    pack = _pack()
    payload = _used_payload(pack)
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home='甲队', away='乙队', payload=payload,
    ))
    assert '逐项见市短比分矩阵' not in text
    assert '【市短 / 市热 研判】' in text or text.startswith('🧠【市短 / 市热 研判】')
    if '缺赔 ' in text or '缺市均' in text:
        assert '项（不计入任何一侧）' in text
    if '中性 ' in text:
        assert '项（未过阈值，不计入任何一侧）' in text
    assembled = _assembled(pack=pack, payload=payload)
    assert '逐项见市短比分矩阵' not in assembled
    assert '【市短 / 市热 研判】' in assembled


def test_closed_tables_are_no_longer_required_or_registered() -> None:
    for name in (
        '市短比分矩阵',
        '市热·胜平负比分矩阵',
        '市均***竞彩对比表',
        '胜平负赔率对比',
        '总进球赔率对比',
    ):
        assert name not in DSA.REQUIRED_TG_SECTIONS
        assert name not in DSA.REGISTERED_TG_SECTIONS
    assert '31项市均×竞彩对比表' in DSA.REQUIRED_TG_SECTIONS
    assert '数据分析研判报告' in DSA.REQUIRED_TG_SECTIONS
