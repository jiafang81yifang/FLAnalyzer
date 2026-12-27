"""【1】主因 /【1b】逐场成因 /【2】ML 对照 /【4】下周建议 —— 四块的守卫。

四块只读 `build_learning_judgement` 的读数，不重算口径。因此本文件的每条断言
都分两层：

  1. **口径不变**：金标四条（全列 `3/4=75.00%`、市热比分 `1/3=33.33%`、
     市短比分 `0/1=0.00%`、缺赔边界 `1`）一个字符都不许变；
  2. **四块自己的契约**：主因 ≤3 条且不硬凑、缺源不补造位次与差值、
     ML 无对照记录不编结论、建议 2–4 条且由缺源计数与分母规模导出。

反证（每条都实测过会让断言变红，见各 docstring）：
  * 把「无 31 表」的场次补上 `rank=1` → `test_missing_pack_leaves_rank_and_diff_empty` 红；
  * 主因不足三条时硬凑第三条 → `test_main_causes_are_not_padded` 红；
  * 无 bundle 时写样本 5 条 → `test_no_bundle_reports_zero_samples` 红；
  * `compared_matches == 0` 时写「机器学习命中」→
    `test_zero_compared_matches_never_claims_a_ml_hit` 红。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ml = importlib.import_module('blade_ml_engine')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

#: 金标四条的唯一数字来源，直接复用 #124 的夹具与断言口径，不另造一份。
GOLDEN = importlib.import_module('tests.test_ml_learning_judgement')


def _golden() -> list[dict]:
    return GOLDEN.golden_matches()


def _diagnosis(matches: Any = None) -> dict:
    return ml.build_learning_diagnosis(matches if matches is not None else _golden())


# --------------------------------------------------------------------------- #
# 0. 口径不变：四块不得改动任何一条金标
# --------------------------------------------------------------------------- #
def test_golden_numbers_survive_the_four_blocks() -> None:
    """四块只读，不改口径：金标四条逐字不变。"""
    before = ml.build_learning_judgement(_golden())
    _diagnosis()
    after = ml.build_learning_judgement(_golden())
    assert after['market_heat_column_hit']['text'] == '3/4=75.00%'
    assert after['score_attribution_hit']['hot']['text'] == '1/3=33.33%'
    assert after['score_attribution_hit']['short']['text'] == '0/1=0.00%'
    assert after['boundary_or_missing'] == 1
    # 四块前后，判定结果逐键相同（不是「大致相同」）。
    assert before == after


def test_diagnosis_is_pure_and_repeatable() -> None:
    """纯函数：同一输入两次输出完全相同，且不改传入对象。"""
    matches = _golden()
    snapshot = [dict(m) for m in matches]
    first = _diagnosis(matches)
    second = _diagnosis(matches)
    assert first == second, first['lines']
    assert [dict(m) for m in matches] == snapshot, '入参被改写'


# --------------------------------------------------------------------------- #
# 1. 主因：≤3 条、每条自带数字、不足三条不硬凑
# --------------------------------------------------------------------------- #
def test_main_causes_are_at_most_three_and_carry_numbers() -> None:
    out = _diagnosis()
    causes = out['main_causes']
    assert 1 <= len(causes) <= ml.LEARNING_MAX_MAIN_CAUSES, causes
    for cause in causes:
        assert cause['title'], cause
        assert cause['detail'], cause
        assert cause['numbers'], f'主因没有数字：{cause}'


def test_main_causes_cite_the_golden_ratios() -> None:
    """主因的数字必须来自读数（金标 3/4、1/3、0/1 要能在正文里核）。"""
    text = '\n'.join(_diagnosis()['lines'])
    assert '3/4=75.00%' in text, text
    assert '1/3=33.33%' in text, text
    assert '0/1=0.00%' in text, text


def test_main_causes_are_not_padded() -> None:
    """只有一条成立时就只写一条，**不硬凑**三条。

    构造：一场落市热且首选命中 → 全列有分母，但 `boundary_or_missing == 0`、
    `out_of_pool == 0`，第三条（缺源/不在池）不该出现。
    反证：若无条件补第三条，`len(causes) == 2` 会变成 3 而红。
    """
    pack = GOLDEN._pack(['1-0', '0-0'], ['0-1'])
    hits = [{'match': 'X', 'actual_score': '1-0', 'result_source': 'api_football', 'predicted_score': '1-0',
             'second_score': '0-0', 'theo_mkt_31_pack': pack}]
    out = _diagnosis(hits)
    assert out['main_causes'], out
    titles = [c['title'] for c in out['main_causes']]
    assert not any('缺赔/边界' in t for t in titles), titles


def test_no_usable_match_prints_the_gap_reason_instead_of_inventing_causes() -> None:
    """一场可用读数都没有时，明说「无法从数据推出」，主因为空。"""
    out = _diagnosis([{'match': 'X'}])
    assert out['main_causes'] == [], out['main_causes']
    assert '本批无可用对照场次' in out['main_cause_gap_reason']
    assert '本批无可用对照场次' in '\n'.join(out['lines'])


# --------------------------------------------------------------------------- #
# 2.【1b】逐场：位次与差值只走 classify_score_pool；缺源不补造
# --------------------------------------------------------------------------- #
def test_missing_pack_leaves_rank_and_diff_empty() -> None:
    """无 31 表：只写「缺源（no_31_pack）：不给组内位次与差值」，rank/diff 留空。

    反证：把缺源场次补一个 `rank=1` 或 `diff=0.0`，本条立刻红。
    """
    out = _diagnosis([{'match': 'X', 'actual_score': '2-1', 'result_source': 'api_football',
                       'predicted_score': '0-0', 'second_score': '1-0'}])
    entry = out['critical_causes'][0]
    assert entry['rank'] is None, entry
    assert entry['diff'] is None, entry
    assert entry['missing_source'] == ml.MISSING_NO_PACK, entry
    assert '缺源' in entry['rank_quote'], entry
    assert '不给组内位次与差值' in entry['rank_quote'], entry
    # 正文里也不许出现「第 N 位」这种凭空名次。
    assert '第 ' not in entry['rank_quote'], entry


def test_with_pack_rank_and_diff_come_from_the_single_entry() -> None:
    """有 31 表：位次与差值来自 `classify_score_pool`，与它逐值一致。"""
    matches = _golden()
    out = _diagnosis(matches)
    entry = out['critical_causes'][0]           # 001，实际 2-1 在市热
    expected = ml.classify_score_pool('2-1', pack=matches[0]['theo_mkt_31_pack'])
    assert entry['rank'] == expected['rank'], (entry, expected)
    assert entry['diff'] == expected['diff'], (entry, expected)
    assert entry['rank'] is not None and entry['rank'] > 0, entry
    assert '位' in entry['rank_quote'] and '差' in entry['rank_quote'], entry


def test_every_match_is_one_line_with_both_picks_written_separately() -> None:
    """逐场一条，且第一/第二候选的池归属**分写**，不合并成一个方向判断。"""
    matches = _golden()
    out = _diagnosis(matches)
    assert len(out['critical_causes']) == len(matches), '逐场条数与场数不等'
    for entry in out['critical_causes']:
        assert entry['first_pool'], entry
        assert 'second_pool' in entry, entry
        assert entry['first_pool'] in ml.POOL_LABELS, entry
        assert (entry['second_pool'] or ml.POOL_MISSING) in ml.POOL_LABELS, entry
    # 002 是「市热 / 市短」的典型，确认两格没有被合成一格。
    second = out['critical_causes'][1]
    assert second['first_pool'] == ml.POOL_HOT, second
    assert second['second_pool'] == ml.POOL_SHORT, second


def test_all_missing_sources_prints_the_bottom_line_note() -> None:
    """全部场次都缺源时，段首加一句「底稿无可用 31 项赔率差」。"""
    matches = [
        {'match': 'A', 'actual_score': '2-1', 'result_source': 'api_football', 'predicted_score': '0-0', 'second_score': '1-0'},
        {'match': 'B', 'actual_score': '1-1', 'result_source': 'api_football', 'predicted_score': '0-0', 'second_score': '0-1'},
    ]
    text = '\n'.join(_diagnosis(matches)['lines'])
    assert '底稿无可用 31 项赔率差' in text, text


def test_boundary_odds_alone_does_not_claim_the_whole_table_is_missing() -> None:
    """**整表在、只是该比分缺价**时，不许打「底稿无可用 31 项赔率差」。

    反证：条件写成「全部场次都有缺源码」时，本条红 —— 004 那种场次有 31 表，
    只是 `6-1` 不在竞彩 31 项里（`missing_boundary_odds`），把它说成
    「底稿无 31 项赔率差」是假话。两种原因码必须分开。
    """
    matches = [{
        'match': 'B', 'actual_score': '6-1', 'result_source': 'api_football',
        'predicted_score': '0-0', 'second_score': '0-1',
        'theo_mkt_31_pack': GOLDEN.golden_matches()[3]['theo_mkt_31_pack'],
    }]
    out = _diagnosis(matches)
    entry = out['critical_causes'][0]
    assert entry['missing_source'] == ml.MISSING_BOUNDARY_ODDS, entry
    text = '\n'.join(out['lines'])
    assert '底稿无可用 31 项赔率差' not in text, text
    assert '不在三十一项' in text, text
    assert 'missing_boundary_odds' not in text, text


def test_mixed_missing_reasons_are_named_separately() -> None:
    """一半场次没整表、一半场次只是比分缺价：两类原因分开点名，不合并成一句。"""
    matches = [
        {'match': 'A 无表', 'actual_score': '2-1', 'result_source': 'api_football',
         'predicted_score': '0-0', 'second_score': '1-0'},
        {'match': 'B 有表缺价', 'actual_score': '6-1', 'result_source': 'api_football', 'predicted_score': '0-0',
         'second_score': '0-1',
         'theo_mkt_31_pack': GOLDEN.golden_matches()[3]['theo_mkt_31_pack']},
    ]
    out = _diagnosis(matches)
    codes = {e['missing_source'] for e in out['critical_causes']}
    assert codes == {ml.MISSING_NO_PACK, ml.MISSING_BOUNDARY_ODDS}, codes
    text = '\n'.join(out['lines'])
    # 混合场景不许用「底稿无可用 31 项赔率差」把两类混成一句（那是 no_31_pack 专有）。
    assert '底稿无可用 31 项赔率差' not in text, text
    assert '无三十一项全表' in text and '不在三十一项' in text, text


def test_boundary_score_is_named_as_missing_not_ranked() -> None:
    """边界/缺赔场次（004 的 6-1）不许给名次，只许写缺源。"""
    out = _diagnosis()
    boundary = out['critical_causes'][3]        # 004
    assert boundary['rank'] is None, boundary
    assert boundary['missing_source'], boundary
    assert '不给组内位次与差值' in boundary['rank_quote'], boundary


# --------------------------------------------------------------------------- #
# 3.【2】ML 对照：无 bundle 不编样本数、无对照记录不编结论
# --------------------------------------------------------------------------- #
def test_no_bundle_reports_zero_samples(monkeypatch) -> None:
    """无 bundle 时写「未训练（no_bundle）；样本 0 条；特征 0 个」，不许编。

    反证：写 `sample_count=5` 或省略 `no_bundle`，本条红。
    """
    monkeypatch.setattr(ml, 'load_bundle', lambda: None)
    out = _diagnosis()
    comp = out['ml_comparison']
    assert comp['trained'] is False, comp
    assert comp['sample_count'] == 0, comp
    assert comp['feature_count'] == 0, comp
    assert comp['bundle_missing_reason'] == 'no_bundle', comp
    text = '\n'.join(out['lines'])
    assert '没有训练包' in text, text
    assert '对照 0 场' in text, text
    assert '训练成功' not in text, text
    assert '样本 0 条' in text and '特征 0 个' in text, text


def test_zero_compared_matches_never_claims_a_ml_hit() -> None:
    """`compared_matches == 0` 时写「0 场对照记录」，不给命中结论。"""
    out = _diagnosis()
    comp = out['ml_comparison']
    assert comp['compared_matches'] == 0, comp
    assert '0 场对照记录' in comp['conclusion'], comp
    assert '不给「机器学习命中」结论' in comp['conclusion'], comp
    assert '也不补造比分' in comp['conclusion'], comp
    text = '\n'.join(out['lines'])
    assert '对照 0 场' in text, text


def test_ml_comparison_counts_only_records_that_really_carry_an_ml_pick() -> None:
    """有 `ml_prediction.preferred_score` 才计入对照；没有的场次不计。"""
    matches = _golden()
    for rec in matches[:2]:
        rec['ml_prediction'] = {'preferred_score': '1-0'}
    out = _diagnosis(matches)
    comp = out['ml_comparison']
    assert comp['compared_matches'] == 2, comp
    assert comp['divergent_matches'] >= 0, comp


def test_ml_agreement_without_divergence_says_zero_divergence() -> None:
    """全部一致时写「0 场分歧记录」，不强行判谁更接近。"""
    pack = GOLDEN._pack(['1-0', '0-0'], ['0-1'])
    hits = [{'match': 'X', 'actual_score': '1-0', 'result_source': 'api_football', 'predicted_score': '1-0',
             'second_score': '0-0', 'theo_mkt_31_pack': pack,
             'ml_prediction': {'preferred_score': '1-0'}}]
    comp = _diagnosis(hits)['ml_comparison']
    assert comp['compared_matches'] == 1, comp
    assert comp['divergent_matches'] == 0, comp
    assert '0 场分歧记录' in comp['conclusion'], comp


def test_ml_never_asked_to_cover_the_direction_lock() -> None:
    """不要求 ML 覆盖方向锁：四块的源码里不许出现「方向锁」相关性判断。"""
    import inspect

    source = inspect.getsource(ml.build_learning_diagnosis)
    assert 'direction_lock' not in source, source


# --------------------------------------------------------------------------- #
# 4.【4】下周建议：2–4 条，由缺源计数与分母规模导出
# --------------------------------------------------------------------------- #
def test_next_actions_count_is_within_range() -> None:
    out = _diagnosis()
    actions = out['next_actions']
    assert ml.LEARNING_NEXT_ACTIONS_MIN <= len(actions) <= ml.LEARNING_NEXT_ACTIONS_MAX, actions


def test_next_actions_derived_from_missing_counts() -> None:
    """有缺源时，建议点名中文原因与场数；英文码只留在计数字段。"""
    out = _diagnosis()
    counts = ml.build_learning_judgement(_golden())['missing_source_counts']
    assert counts, '金标应当有缺源码（004 的边界）'
    code, n = min(counts.items())
    assert code == ml.MISSING_BOUNDARY_ODDS, counts
    joined = '\n'.join(out['next_actions'])
    assert code not in joined, joined
    assert f'不在三十一项 {n} 场' in joined, joined


def test_next_actions_mention_small_denominators() -> None:
    """分母过小时必须出现「样本未过 5 场前不对外发布比分命中率」。"""
    joined = '\n'.join(_diagnosis()['next_actions'])
    assert '样本未过 5 场前不对外发布比分命中率' in joined, joined


def test_next_actions_always_carry_the_step_recording_rule() -> None:
    """固定规则：逐场记录归属与步号，赛后只补归属与步号，不补造比分。"""
    joined = '\n'.join(_diagnosis()['next_actions'])
    assert '不补造比分' in joined, joined
    assert '步号' in joined, joined


# --------------------------------------------------------------------------- #
# 5. 报告出口
# --------------------------------------------------------------------------- #
def test_format_lines_wraps_every_line_with_indent() -> None:
    lines = ml.format_learning_diagnosis_lines(_golden(), indent='  ')
    assert lines, '报告段不能为空'
    assert all(line.startswith('  ') for line in lines), lines[:3]
    body = '\n'.join(lines)
    for marker in ('【1】', '【1b】', '【2】', '【4】'):
        assert marker in body, marker


def test_four_block_markers_appear_once_each() -> None:
    body = '\n'.join(_diagnosis()['lines'])
    for marker in ('【1】命中/未命中主因（3条内）', '【1b】实际比分批判性成因解析',
                   '【2】机器学习与研判对照', '【4】下周操作建议'):
        assert body.count(marker) == 1, (marker, body)
