"""2026-12-27 系统融合检查：装配后的 TG 正文与各段渲染器结论一致。

逐条钉住本轮查出的融合缺陷：
  1. 同名小标题去重越过所属章节，【最终判定】丢了首选比分、次选比分；
  2. 模型失败原因把英文原因码原样写进正文；
  3. 2.5 大球、3.5 小球：有报价写「2.5大球  赔率」，缺值不写 2.5 这串数字；
  4. 市热超理论专表不在五张停发表里，照常发送；
  5. 本场未用 API-Football 时，31 表市均列仍填别家报价；
  6. 研判把封顶剔除的项算成「缺赔」；
  7. 0球~7+ 表比分读澳客页均，赔率去掉尾随 0；
  8. 外部赛事接口行夹英文、指向澳客。
"""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

TITLE = '[周六001] 甲队 vs 乙队 2026-11-28 03:30'
LATIN = re.compile(r'[A-Za-z]{2,}')

JC = {
    '1-0': 7.1, '2-0': 8.8, '2-1': 9.6, '0-0': 8.4, '1-1': 6.8,
    '0-1': 10.2, '0-2': 14.5, '1-2': 13.1, '2-2': 15.0, '5-2': 40.0,
    '胜其它': 60.0,
}
AF_SCORES = {
    '1-0': 6.5, '2-0': 8.0, '2-1': 9.0, '0-0': 9.5, '1-1': 7.2,
    '0-1': 11.0, '0-2': 13.0, '1-2': 12.0, '5-2': 35.0, '胜其它': 45.0,
}


def _payload(**extra) -> dict:
    payload = {
        'match': '甲队 vs 乙队',
        'home': '甲队',
        'away': '乙队',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'total_goals': {'0球': 8.0, '1球': 4.2, '2球': 3.2, '3球': 3.8},
            'correct_score': dict(AF_SCORES),
            'asian_handicap': -0.5,
            'asian_handicap_odds': {'home': 1.90, 'away': 1.95},
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 1.95,
        },
        'jc_score_odds': dict(JC),
        'analysis_invalid': False,
    }
    payload.update(extra)
    return payload


def _pack(market: dict | None = None) -> dict:
    return DSA.build_theo_mkt_31_pack(
        [],
        extra_market_odds=dict(market if market is not None else AF_SCORES),
        jc_score_odds=dict(JC),
        lam_home=1.35,
        lam_away=1.05,
        home='甲队',
        away='乙队',
    )


def _assembled(payload: dict, **extra) -> str:
    kwargs = {
        'title_line': TITLE,
        'ds_payload': payload,
        'home': '甲队',
        'away': '乙队',
        'deepseek_section_lines': pipe.format_data_analysis_api_tg_lines(payload, rec=payload),
        'final_judgement': {'api_football_market': payload.get('api_football_market')},
    }
    kwargs.update(extra)
    text = '\n\n'.join(DSA.build_deepseek_only_tg_sections(**kwargs))
    text = DSA.strip_judgment_tg_suppressed_sections(text)
    return DSA.collapse_repeated_judgment_blocks(text)


def _section(text: str, head: str) -> str:
    start = text.index(head)
    rest = text[start + len(head):]
    cut = re.search(r'\n(?:[^\s\w【]{1,3}\s*)?【|\x0c|\n\n\[', rest)
    return rest[: cut.start()] if cut else rest


# --------------------------------------------------------------------------- #
# 1. 最终判定保留首选比分、次选比分
# --------------------------------------------------------------------------- #
def test_final_judgement_keeps_its_scores_after_collapse() -> None:
    payload = _payload(theo_mkt_31_pack=_pack())
    text = _assembled(payload)
    research = _section(text, '【市短 / 市热 研判】')
    final = text[text.index('🎯【最终判定】'):]
    final = final[: final.index('【大小球】')]
    assert '首选比分' in research
    assert '【四层评分】' in final, final
    assert '首选比分' in final, final
    assert '次选比分' in final, final


def test_nested_headings_are_deduped_only_inside_their_parent() -> None:
    body = '\n'.join([
        '🧠【市短 / 市热 研判】',
        ' 【四层评分】',
        ' 首选比分 1-0',
        ' 【四层评分】',
        ' 首选比分 9-9',
        '🎯【最终判定】',
        ' 【四层评分】',
        ' 首选比分 1-0',
        '🎯【最终判定】',
        ' 【四层评分】',
        ' 首选比分 0-9',
    ])
    out = DSA.collapse_repeated_judgment_blocks(body)
    assert out.count('【最终判定】') == 1
    assert out.count('【四层评分】') == 2
    assert out.count('首选比分 1-0') == 2
    assert '9-9' not in out
    assert '0-9' not in out


# --------------------------------------------------------------------------- #
# 2. 模型失败原因不夹英文
# --------------------------------------------------------------------------- #
def test_model_failure_reason_is_chinese_only() -> None:
    payload = _payload()
    for reason in ('empty_completion', 'HTTPError: 401 Unauthorized', 'timeout'):
        lines = pipe.format_data_analysis_api_tg_lines(payload, rec=payload, failure=reason)
        line = next(ln for ln in lines if '模型调用失败' in ln)
        assert not LATIN.search(line), line
    lines = pipe.format_data_analysis_api_tg_lines(payload, rec=payload, failure='empty_completion')
    assert any('模型返回空正文' in ln for ln in lines)
    assert pipe.tg_reason_text('模型未返回正文（原因未知）') == '模型未返回正文（原因未知）'


# --------------------------------------------------------------------------- #
# 3. 大小球锚点缺值写法
# --------------------------------------------------------------------------- #
def test_missing_ou_anchor_wording_in_every_report_surface() -> None:
    payload = _payload(theo_mkt_31_pack=_pack())
    text = _assembled(payload)
    assert '2.5大球  1.85' in text
    assert '三点五小球：接口三点五小球未取到' in text
    assert '3.5小球  接口未取到' not in text

    bare = {'api_football_market': {'match_winner': {'Home': 1.70}}}
    gaps = '\n'.join(pipe.format_api_football_fetched_detail_lines(bare, bare))
    assert '二点五大球：接口二点五大球未取到' in gaps
    assert '三点五小球：接口三点五小球未取到' in gaps
    assert '2.5' not in gaps
    assert '3.5' not in gaps


# --------------------------------------------------------------------------- #
# 4. 五张停发表不进 TG，31 表、研判、最终判定照常发
# --------------------------------------------------------------------------- #
def test_closed_tables_stay_out_and_kept_sections_are_sent() -> None:
    payload = _payload(theo_mkt_31_pack=_pack())
    text = _assembled(payload)
    for closed in ('胜平负赔率对比矩阵', '总进球赔率对比矩阵', '市短比分矩阵',
                   '市热·胜平负比分矩阵', '市热矩阵'):
        assert closed not in text, closed
    for kept in ('31项市均×竞彩对比表', '【市短 / 市热 研判】', '【最终判定】'):
        assert kept in text, kept
    assert '\u94c1\u5f8b' not in text


# --------------------------------------------------------------------------- #
# 5. 未用 API-Football 时 31 表市均列不出数
# --------------------------------------------------------------------------- #
def test_unused_match_does_not_fill_market_column_from_other_sources() -> None:
    okooo = {score: odd + 0.37 for score, odd in AF_SCORES.items()}
    payload = _payload(
        api_football_usage={'used': False, 'reason_code': 'no_fixture', 'reason': ''},
        analysis_invalid=True,
        theo_mkt_31_pack=_pack(okooo),
    )
    payload.pop('api_football_market')
    text = _assembled(
        payload,
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(_pack(okooo)),
    )
    assert '本场未用 API-Football，分析无效' in text
    table = text[text.index('31项市均×竞彩对比表'):text.index('汇总：')]
    assert f"{okooo['1-0']:.2f}" not in table
    assert '澳比' not in table
    assert '汇总：共31项' in text
    no_data = re.search(r'无数据项（(\d+)）', text)
    no_market = re.search(r'市均无报价（(\d+)）', text)
    assert no_data and no_market
    assert int(no_data.group(1)) + int(no_market.group(1)) == 31


# --------------------------------------------------------------------------- #
# 6. 缺赔与封顶剔除分开计数
# --------------------------------------------------------------------------- #
def test_research_counts_missing_odds_and_capped_items_separately() -> None:
    payload = _payload(theo_mkt_31_pack=_pack())
    pack = pipe.cs31_pack_with_api_football_market(
        _pack(), pipe.api_football_cs31_market_quotes(payload) or {}, jc_score_odds=JC,
    )
    research = DSA.build_hot_short_research(pack)
    assert set(research['capped']) == {'5-2', '胜其它'}
    assert '2-2' in research['missing_odds']
    assert set(research['missing']) == set(research['missing_odds']) | set(research['capped'])
    lines = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home='甲队', away='乙队', payload=payload,
    ))
    assert f" 缺赔 {len(research['missing_odds'])} 项（不计入任何一侧）" in lines
    assert ' 封顶剔除 2 项（其它桶、总进球≥7 或赔率≥50，不计入任何一侧）' in lines


# --------------------------------------------------------------------------- #
# 7. 0球~7+ 表不读澳客页均，赔率两位
# --------------------------------------------------------------------------- #
def test_goal_table_skips_page_averages_and_keeps_two_decimals() -> None:
    rec = {
        'correct_score_page_avg': {'3:3': 21.0, '1:0': 5.5},
        'correct_score_jc_official': {'4-4': 60.0},
        'jc_score_odds': {'0-0': 8.0},
        'tg_avg_odds': {'avg_7plus': 30.0},
        'six_market_mobile': {'total_goals_odds': {'7+': 25.0}},
        'api_football_market': {
            'total_goals': {'0球': 9.0, '1球': 4.5, '2球': 3.2},
            'correct_score': {'1-0': 6.5, '0-0': 9.0},
        },
    }
    built = app.goal_table_payload(rec, {})
    # 接口 1-0、0-0，竞彩补位 4-4；澳客页均的 3-3、1-0 不进表。
    assert built['score_options'] == 3
    assert built['avg_columns'] == 3
    text = '\n'.join(app.build_goal_table_tg_messages(built))
    assert '6.50' in text
    assert '9.00' in text
    assert '4.50' in text
    assert '21.00' not in text and '| 21 ' not in text
    assert '窄屏压缩' not in text
    assert '竞比' not in text
    assert '500均' not in text
    for cell in re.findall(r'\|\s*([\d.]+)\s*(?=\|)', text):
        if '.' in cell:
            assert re.fullmatch(r'\d+\.\d{2}', cell), cell


# --------------------------------------------------------------------------- #
# 8. 外部赛事接口行
# --------------------------------------------------------------------------- #
def test_api_status_line_has_no_english_and_no_other_source() -> None:
    for code in ('missing_key', 'bad_key_shape', 'unauthorized', 'network', 'quota_exhausted'):
        line = DSA.api_football_status_tg_line({'api_football_status': {'reason_code': code}})
        assert not LATIN.search(line), line
        assert '澳客' not in line, line


# --------------------------------------------------------------------------- #
# 9. 缺队名标注不当成队名
# --------------------------------------------------------------------------- #
def test_placeholder_team_names_render_as_missing_pair() -> None:
    lines = DSA.format_theo_mkt_31_tg_lines(
        _pack(), home='未形成（缺队名）', away='未形成（缺队名） 2026-12-06 20:00',
    )
    assert lines[1] == f' {pipe.TEAM_PAIR_NOT_FORMED}', lines[:2]
    half = DSA.format_theo_mkt_31_tg_lines(_pack(), home='甲队', away='未形成（缺队名）')
    assert half[1] == ' 甲队 对 未形成（缺客队名）', half[:2]


# --------------------------------------------------------------------------- #
# 10. 市热超理论专表：未用接口写缺口，用了接口按接口市均数，冒号全角
# --------------------------------------------------------------------------- #
def _over_theo_line(text: str) -> str:
    head = text.index('📉【市热超理论专表】')
    return text[head:].splitlines()[1]


def test_over_theory_count_is_a_gap_when_api_football_was_not_used() -> None:
    okooo = {score: odd + 0.37 for score, odd in AF_SCORES.items()}
    payload = _payload(
        api_football_usage={'used': False, 'reason_code': 'no_fixture', 'reason': ''},
        analysis_invalid=True,
        theo_mkt_31_pack=_pack(okooo),
    )
    payload.pop('api_football_market')
    text = _assembled(
        payload,
        mkt_over_theo_tg_lines=['📉【市热超理论专表】', '  条数: 17'],
    )
    line = _over_theo_line(text)
    assert line == '  条数：— 本场未用 API-Football', line
    assert '17' not in line
    assert '0' not in line
    assert '条数:' not in text


def test_over_theory_count_follows_api_football_quotes_when_used() -> None:
    okooo = {score: odd + 0.37 for score, odd in AF_SCORES.items()}
    payload = _payload(theo_mkt_31_pack=_pack(okooo))
    text = _assembled(
        payload,
        mkt_over_theo_tg_lines=['📉【市热超理论专表】', '  条数: 99'],
    )
    rebuilt = pipe.cs31_pack_with_api_football_market(
        _pack(okooo), pipe.api_football_cs31_market_quotes(payload) or {}, jc_score_odds=JC,
    )
    assert _over_theo_line(text) == f"  条数：{rebuilt['pos_count']}"
    assert '条数:' not in text


def test_over_theory_renderer_uses_full_width_colon_and_gap() -> None:
    assert DSA.format_mkt_over_theo_tg_lines({'pos_count': 5}) == [
        '📉【市热超理论专表】', '  条数：5',
    ]
    assert DSA.format_mkt_over_theo_tg_lines({'pos_count': 5}, api_football_used=False) == [
        '📉【市热超理论专表】', '  条数：— 本场未用 API-Football',
    ]
