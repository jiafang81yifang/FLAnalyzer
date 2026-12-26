"""已取到的 API-Football 赔率进入 31 项市均列，并与竞彩胜平负、总进球对照。

缺的比分不进市均列：不补 0，也不用别的公司赔率凑。研判用未舍入隐含概率差，
格子只渲染两位。未用的场次不出这两段对照，也不给首选。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
guard = importlib.import_module('tests.tg_text_guard')

DSA = pipe.DeepSeekAnalyzer


def _implied_gap(market: dict[str, float], jingcai: dict[str, float], items: tuple[str, ...]) -> str:
    """测试自己算一遍未舍入概率差，不读被测函数的中间量。"""
    mass_m = sum(1.0 / market[item] for item in items)
    mass_j = sum(1.0 / jingcai[item] for item in items)
    deltas = {
        item: (1.0 / market[item]) / mass_m - (1.0 / jingcai[item]) / mass_j
        for item in items
    }
    best = max(deltas.values())
    winners = [item for item in items if deltas[item] == best]
    return '、'.join(winners)


def test_partial_correct_score_quotes_drop_missing_and_foreign_books() -> None:
    holder = {
        'api_football_usage': {'used': True, 'reason_code': 'ok'},
        'api_football_market': {
            'scores': {'1-0': 6.6, '0-0': 8.25, '9-9': 3.0, '2-0': 0, '1-1': 1.0},
        },
        'correct_score_page_avg': {'1-0': 9.99, '2-0': 11.0, '0-1': 4.2},
    }
    quotes = pipe.api_football_cs31_market_quotes(holder)
    assert quotes == {'1-0': 6.6, '0-0': 8.25}
    collected = DSA._collect_legal_cs_market_odds(holder, [])
    assert collected == {'1-0': 6.6, '0-0': 8.25}
    provenance = DSA.resolve_cs31_provenance(holder)
    assert provenance['source'] == 'api_football'
    assert provenance['provenance'] == {'1-0': 'api_football', '0-0': 'api_football'}
    assert 0 not in (quotes or {}).values()
    assert 11.0 not in (quotes or {}).values()


def test_unused_match_keeps_the_existing_market_page() -> None:
    holder = {
        'api_football_usage': {'used': False, 'reason': '本场没有取到赔率'},
        'analysis_invalid': True,
        'correct_score_page_avg': {'1-0': 9.99},
        'api_football_market': {'scores': {'1-0': 6.6}},
    }
    assert pipe.api_football_cs31_market_quotes(holder) is None
    assert DSA._collect_legal_cs_market_odds(holder, [])['1-0'] == 9.99


def test_retargeted_table_uses_api_quotes_and_leaves_missing_cells_empty() -> None:
    old = DSA.build_theo_mkt_31_pack(
        [],
        extra_market_odds={'1-0': 9.99, '2-0': 12.0},
        market_provenance={'1-0': 'desktop_cs', '2-0': 'desktop_cs'},
        jc_score_odds={'1-0': 7.1, '2-0': 8.4},
        lam_home=1.35,
        lam_away=1.05,
        home='曼城',
        away='阿森纳',
    )
    payload = {
        'api_football_usage': {'used': True, 'reason_code': 'ok'},
        'home': '曼城',
        'away': '阿森纳',
        'jc_score_odds': {'1-0': 7.1, '2-0': 8.4},
        'api_football_market': {
            'scores': {'1-0': 6.606},
            'match_winner': {'Home': 1.501, 'Draw': 4.0, 'Away': 6.0},
            'total_goals': {'0球': 8.0, '1球': 4.0, '2球': 3.2, '7+': 2.1},
        },
        'odds_1x2': {'Home': 1.499, 'Draw': 3.8, 'Away': 7.0},
        'total_goals_odds': {'0': 8.0, '1': 4.0, '2': 3.5, '7+': 8.0},
        'theo_mkt_31_pack': old,
    }
    fresh = pipe.cs31_pack_with_api_football_market(
        old, pipe.api_football_cs31_market_quotes(payload),
        jc_score_odds=payload['jc_score_odds'],
    )
    by_score = {row['score']: row for row in fresh['rows']}
    assert by_score['1-0']['market_odds_raw'] == 6.606
    assert by_score['2-0']['market_odds_raw'] is None
    assert by_score['1-0']['market_source'] == 'api_football'
    assert all(row.get('market_odds_raw') != 9.99 for row in fresh['rows'])
    assert all(row.get('market_odds_raw') != 12.0 for row in fresh['rows'])

    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        ds_payload=payload,
        theo_mkt_31_pack=old,
        theo_mkt_31_tg_lines=['  01 1-0  9.99  澳比'],
        home='曼城',
        away='阿森纳',
    ))
    assert '6.61' in text
    assert '9.99' not in text
    assert '12.00' not in text
    assert '外比' in text
    assert '市均=外盘' in text
    assert '澳比' not in text
    assert '【胜平负赔率对比】' not in text
    assert '【总进球赔率对比】' not in text
    assert '本场已用 API-Football' in text
    # 逐场拆解在这份只有一格市均的夹具上会点名缺度量。那是既有渲染，
    # 本测试只守卫 31 表。胜平负/总进球对照仍由直调渲染器核口径。
    owned = text[text.index('📈【31项市均×竞彩对比表】'):]
    guard.assert_no_english(owned, extra_names=('曼城', '阿森纳'))
    # 对照表已停发，正文里剩下的 `|` 网格在「本场已取数据」。
    af_start = text.index('【本场已取数据】')
    af_end = text.index('📈【31项市均×竞彩对比表】')
    guard.assert_report_aligned(text[af_start:af_end])


def test_one_x2_verdict_uses_unrounded_probability_not_the_displayed_odds() -> None:
    market = {'Home': 2.001, 'Draw': 3.40, 'Away': 3.50}
    jingcai = {'home': 2.004, 'draw': 3.40, 'away': 3.50}
    compared = pipe.compare_api_football_board(market, jingcai, ('胜', '平', '负'), goals=False)
    expected = _implied_gap(
        {'胜': 2.001, '平': 3.40, '负': 3.50},
        {'胜': 2.004, '平': 3.40, '负': 3.50},
        ('胜', '平', '负'),
    )
    assert compared['winners'] == []
    assert compared['verdict'] == ''
    assert expected in ('胜', '平', '负')
    lines = pipe.format_api_football_odds_compare_tg_lines({
        'api_football_usage': {'used': True},
        'api_football_market': {'match_winner': dict(market), 'total_goals': {}},
        'odds_1x2': jingcai,
    })
    text = '\n'.join(lines)
    assert '2.00' in text
    assert '2.001' not in text
    assert '2.004' not in text
    assert market['Home'] == 2.001
    guard.assert_no_english(text)
    guard.assert_report_aligned(text)


def test_total_goals_verdict_skips_seven_plus_and_long_odds() -> None:
    market = {'0球': 8.0, '1球': 4.0, '2球': 3.2, '3球': 2.0, '7+': 2.1}
    jingcai = {'0': 8.0, '1': 4.0, '2': 3.5, '3': 60.0, '7+': 8.0}
    compared = pipe.compare_api_football_board(
        market, jingcai, pipe.GOAL_BUCKETS, goals=True,
    )
    by_item = {row['item']: row for row in compared['rows']}
    assert by_item['7+']['in_norm'] is False
    assert by_item['3球']['in_norm'] is False
    assert by_item['2球']['in_norm'] is True
    assert compared['winners'] == []
    assert compared['verdict'] == ''
    lines = pipe._af_compare_table('【总进球赔率对比】', compared)
    text = '\n'.join(lines)
    assert '2.10' in text
    assert '60.00' in text
    assert '研判：' not in text
    guard.assert_report_aligned(text)


def test_missing_side_of_a_comparison_is_a_dash_and_unused_omits_the_section() -> None:
    lines = pipe.format_api_football_odds_compare_tg_lines({
        'api_football_usage': {'used': True},
        'api_football_market': {'match_winner': {'Home': 1.9, 'Draw': 3.4}},
        'odds_1x2': {'Home': 1.8, 'Draw': 3.5, 'Away': 4.2},
        'total_goals_odds': {'2': 3.3},
    })
    text = '\n'.join(lines)
    assert '—' in text
    assert '0.00' not in text.split('研判')[0]
    # 负侧没有市均，格子是缺值，不是 0。
    negative = [line for line in lines if line.startswith('|') and '负' in line.split('|')[1]]
    assert negative and '—' in negative[0]
    assert pipe.format_api_football_odds_compare_tg_lines({
        'api_football_usage': {'used': False, 'reason': '没匹配上'},
        'analysis_invalid': True,
        'api_football_market': {'match_winner': {'Home': 1.9, 'Draw': 3.4, 'Away': 4.0}},
    }) == []
    judgement = pipe.invalid_analysis_judgement('没匹配上')
    assert judgement['primary_score'] == ''
    assert judgement['secondary_score'] == ''
    assert judgement['direction'] == ''
    assert judgement['ou'] == ''
