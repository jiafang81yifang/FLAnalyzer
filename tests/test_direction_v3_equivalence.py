"""核心判别逻辑 v3 的守卫：公式逐字等价、三处收紧、常量不退化。

## 这份文件钉什么

1. **公式逐字等价**：用用户原文代码的**逐字副本**当参照实现，同一输入下
   `score_for_direction` / profile 文案四位小数一致（含 `round(..., 4)`）。
   参照实现里那份指标字典叫 `REFERENCE_METRICS`（**刻意不叫**原文的常量名：
   该名已按用户硬指令整块删除，全仓零命中，含测试）。
2. **三处收紧**：默认指标已删、三个矩阵/指标参数无默认值、两个 hint 由数据导出。
3. **常量退化已被挡住**：默认指标下恒判「负」/「平」的退化解必须**拿不到**；
   缺失输入一律返回 `未定`。
4. **本场实际矩阵**：两场不同的比赛 `combined_sum` 必须不同，不许恒为 9/4/9。
5. **C-4**：反推侧别不回写方向、不改候选集。
6. **C-6 / D-4**：`draw_sub_pool` 是整组二元组，不缩点，不默认 0-0/1-1。
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import io
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'tests', ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    v3 = importlib.import_module('score_direction_v3')
    sma = importlib.import_module('score_matrix_attribution')
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 用户原文实现的**逐字参照副本**（仅用于对拍；指标字典用局部变量）
# --------------------------------------------------------------------------- #
REFERENCE_METRICS: dict[str, dict[str, float]] = {
    "胜": {"signed_diff": -3.30, "deviation": 3.30},
    "平": {"signed_diff": -5.26, "deviation": 5.26},
    "负": {"signed_diff": -5.69, "deviation": 5.69},
}

_REF_DIRECTIONS = ("胜", "平", "负")


def _ref_build_profile(direction, short_cnt, hot_cnt, signed_diff, deviation, avg_deviation):
    """用户原文 `_build_direction_profile` 的逐字副本（只改名加前缀）。"""
    combined = short_cnt + hot_cnt
    dev_delta = deviation - avg_deviation

    if direction == "平":
        profile = (
            f"平局少比分专项(具体4项+平其它)｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
            f"均差{signed_diff:+.2f},偏离度{deviation:.2f}"
        )
        score = combined * 1.0 + (1.2 if dev_delta >= 0 else 0.4)
        return profile, round(score, 4)

    if dev_delta < 0:
        tier_desc = "偏离度低于均值(定价相对稳健)"
    elif dev_delta > 0:
        tier_desc = "偏离度高于均值(折让/分歧更强)"
    else:
        tier_desc = "偏离度居中"

    if short_cnt > hot_cnt:
        struct_desc = "市短项数占优"
    elif hot_cnt > short_cnt:
        struct_desc = "市热项数占优"
    else:
        struct_desc = "市短市热项数持平"

    profile = (
        f"{struct_desc}、{tier_desc}｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
        f"均差{signed_diff:+.2f},偏离度{deviation:.2f}"
    )
    score = combined * 1.0 + dev_delta * 0.35 + (hot_cnt - short_cnt) * 0.15
    return profile, round(score, 4)


def _ref_identify(dir_metrics, short_matrix, hot_matrix,
                  draw_balance_hint=False, high_scoring_hint=False):
    """用户原文 `identify_direction_and_matrix` 的逐字副本（只改函数名）。

    **不使用**任何默认参数：三个矩阵/指标都由调用方传入，与 v3 的收紧一致，
    这样对拍比的是公式本身。
    """
    metrics_map = {
        d: {
            "signed_diff": float(dir_metrics[d]["signed_diff"]),
            "deviation": float(dir_metrics[d]["deviation"]),
        }
        for d in _REF_DIRECTIONS
    }
    comparison = {}
    for d in _REF_DIRECTIONS:
        s_cnt = len(short_matrix.get(d, []))
        h_cnt = len(hot_matrix.get(d, []))
        comparison[d] = {
            "short_count": s_cnt, "hot_count": h_cnt,
            "combined_sum": s_cnt + h_cnt,
            "short_minus_hot": s_cnt - h_cnt,
            "hot_minus_short": h_cnt - s_cnt,
        }
    avg_dev = sum(metrics_map[d]["deviation"] for d in _REF_DIRECTIONS) / len(_REF_DIRECTIONS)
    scores = {}
    profiles = {}
    for d in _REF_DIRECTIONS:
        p, s = _ref_build_profile(
            d, comparison[d]["short_count"], comparison[d]["hot_count"],
            metrics_map[d]["signed_diff"], metrics_map[d]["deviation"], avg_dev,
        )
        scores[d] = s
        profiles[d] = p
    if draw_balance_hint and abs(scores["胜"] - scores["负"]) <= 0.35:
        chosen = "平"
    else:
        chosen = max(_REF_DIRECTIONS, key=lambda d: scores[d])
    return {'chosen': chosen, 'scores': scores, 'profiles': profiles,
            'comparison': comparison, 'avg_dev': avg_dev}


# --------------------------------------------------------------------------- #
# 1. 常量表零改动
# --------------------------------------------------------------------------- #
def test_module_constants_match_the_catalog_exactly() -> None:
    """`SHORT_SCORES` / `HOT_SCORES` 必须与既有 31 项目录逐项相等。"""
    assert v3.SHORT_SCORES == {k: list(v) for k, v in sma.SHORT_MATRIX.items()}
    assert v3.HOT_SCORES == {k: list(v) for k, v in sma.HOT_MATRIX.items()}
    assert sum(len(x) for x in v3.SHORT_SCORES.values()) == 12
    assert sum(len(x) for x in v3.HOT_SCORES.values()) == 10
    assert v3.DRAW_SPECIFIC_SCORES == ['0-0', '1-1', '2-2', '3-3']
    assert v3.DRAW_OTHER_SCORE == '平其它'


# --------------------------------------------------------------------------- #
# 2. 公式逐字等价（对拍）
# --------------------------------------------------------------------------- #
_PER_MATCH_CASES = [
    # (short, hot, metrics, draw_hint, high_hint)
    (
        {'胜': ['3-1', '4-0'], '平': ['0-0'], '负': ['0-1', '0-2', '0-3']},
        {'胜': ['1-0', '2-0', '2-1'], '平': ['2-2'], '负': ['1-2']},
        {'胜': {'signed_diff': -1.2345, 'deviation': 2.7182},
         '平': {'signed_diff': -3.5, 'deviation': 3.5},
         '负': {'signed_diff': -6.789, 'deviation': 6.789}},
        False, False,
    ),
    (
        {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']},
        {'胜': ['1-0'], '平': ['2-2', '3-3'], '负': ['1-2', '1-3']},
        {'胜': {'signed_diff': 0.4, 'deviation': 0.4},
         '平': {'signed_diff': -2.25, 'deviation': 2.25},
         '负': {'signed_diff': -2.6, 'deviation': 2.6}},
        True, False,
    ),
    (
        {'胜': ['4-1', '4-2'], '平': ['1-1'], '负': ['0-4', '1-4', '2-4']},
        {'胜': ['3-0', '3-2'], '平': ['3-3'], '负': ['2-3']},
        {'胜': {'signed_diff': -9.8765, 'deviation': 9.8765},
         '平': {'signed_diff': -4.0, 'deviation': 4.0},
         '负': {'signed_diff': -0.1234, 'deviation': 0.1234}},
        False, True,
    ),
]


@pytest.mark.parametrize('short,hot,metrics,draw_hint,high_hint', _PER_MATCH_CASES)
def test_scores_are_bit_identical_to_the_user_reference(short, hot, metrics,
                                                        draw_hint, high_hint) -> None:
    """同一输入下，三向 `score_for_direction` 与参照实现**四位小数一致**。"""
    ref = _ref_identify(metrics, short, hot, draw_hint, high_hint)
    got = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        draw_balance_hint=draw_hint, high_scoring_hint=high_hint,
    )
    assert got.degraded is False, got
    for d in _REF_DIRECTIONS:
        assert got.direction_assessments[d]['score_for_direction'] == ref['scores'][d], (
            d, got.direction_assessments[d]['score_for_direction'], ref['scores'][d]
        )
        # profile 文案也必须逐字一致（它是报告面的读数）。
        assert got.direction_assessments[d]['direction_profile'] == ref['profiles'][d], d
    assert got.predicted_direction == ref['chosen'], (got.predicted_direction, ref['chosen'])


def test_rounding_is_applied_exactly_as_in_the_reference() -> None:
    """`round(..., 4)` 必须真的生效：构造一个会产生 5 位小数的输入。"""
    short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
    metrics = {'胜': {'signed_diff': -1.00001, 'deviation': 1.00001},
               '平': {'signed_diff': -2.0, 'deviation': 2.0},
               '负': {'signed_diff': -3.0, 'deviation': 3.0}}
    out = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        draw_balance_hint=False, high_scoring_hint=False,
    )
    scores = [out.direction_assessments[d]['score_for_direction'] for d in _REF_DIRECTIONS]
    for value in scores:
        assert round(value, 4) == value, (value, '未按 round(...,4) 收口')


# --------------------------------------------------------------------------- #
# 3. 常量退化已被挡住
# --------------------------------------------------------------------------- #
def test_reference_metrics_reproduce_the_degenerate_solution_we_refuse() -> None:
    """用原文默认指标跑**静态**矩阵，确实恒为「负」——这就是必须删掉的原因。

    这条用参照实现演示退化解，证明「删默认值」不是洁癖：
    静态矩阵 + 静态指标 = 每场同一结论，零判别力。
    """
    ref = _ref_identify(REFERENCE_METRICS, v3.SHORT_SCORES, v3.HOT_SCORES)
    assert ref['chosen'] == '负', ref['chosen']
    assert ref['scores'] == {'胜': 8.6425, '平': 5.2, '负': 8.879}, ref['scores']
    assert abs(ref['scores']['胜'] - ref['scores']['负']) <= 0.35
    # 打开 hint 时退化成恒「平」——两种退化都复现出来了。
    ref_hint = _ref_identify(REFERENCE_METRICS, v3.SHORT_SCORES, v3.HOT_SCORES,
                             draw_balance_hint=True)
    assert ref_hint['chosen'] == '平', ref_hint['chosen']


#: 已删除的常量名（拼接构造，避免本文件自身被 `rg` 命中）。
_FORBIDDEN_CONST = 'DEFAULT' + '_DIR_' + 'METRICS'


def test_module_has_no_default_metrics_constant_and_no_default_arguments() -> None:
    """源码级：默认指标常量已整块删除，三个参数**无默认值**。"""
    src = inspect.getsource(v3)
    assert _FORBIDDEN_CONST not in src, '默认指标常量仍然存在'
    sig = inspect.signature(v3.identify_direction_and_matrix)
    for name in ('dir_metrics', 'short_matrix', 'hot_matrix'):
        assert sig.parameters[name].default is inspect.Parameter.empty, (
            f'{name} 仍然有默认值 {sig.parameters[name].default!r}'
        )
    for name in ('draw_balance_hint', 'high_scoring_hint'):
        assert sig.parameters[name].default is inspect.Parameter.empty, (
            f'{name} 仍然有默认值（不许写死布尔）'
        )


@pytest.mark.parametrize('bad_metrics,expect_missing', [
    ({}, ['胜.signed_diff', '胜.deviation']),
    ({'胜': {'signed_diff': 1.0}}, ['胜.deviation']),
    ({'胜': {'signed_diff': float('nan'), 'deviation': 1.0},
      '平': {'signed_diff': 1.0, 'deviation': 1.0},
      '负': {'signed_diff': 1.0, 'deviation': 1.0}}, ['胜.signed_diff']),
    ({'胜': {'signed_diff': 1.0, 'deviation': -0.5},
      '平': {'signed_diff': 1.0, 'deviation': 1.0},
      '负': {'signed_diff': 1.0, 'deviation': 1.0}}, ['胜.deviation']),
    ({'胜': {'signed_diff': float('inf'), 'deviation': 1.0},
      '平': {'signed_diff': 1.0, 'deviation': 1.0},
      '负': {'signed_diff': 1.0, 'deviation': 1.0}}, ['胜.signed_diff']),
    ({'胜': {'signed_diff': 1.0, 'deviation': 1.0, 'counted': 0},
      '平': {'signed_diff': 1.0, 'deviation': 1.0},
      '负': {'signed_diff': 1.0, 'deviation': 1.0}}, ['胜.counted']),
])
def test_missing_or_invalid_metrics_return_undecided(bad_metrics, expect_missing) -> None:
    """缺项 / NaN / inf / deviation<0 / counted==0 一律返回「未定」，不猜不补。"""
    out = v3.identify_direction_and_matrix(
        dir_metrics=bad_metrics,
        short_matrix={'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']},
        hot_matrix={'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
        draw_balance_hint=False, high_scoring_hint=False,
    )
    assert out.predicted_direction == v3.DIRECTION_UNDECIDED, out.predicted_direction
    assert out.predicted_direction not in ('胜', '平', '负')
    assert out.degraded is True
    for item in expect_missing:
        assert item in (out.missing or []), (item, out.missing)
    assert out.draw_sub_pool is None
    assert out.likely_matrix == '未定'


# --------------------------------------------------------------------------- #
# 4. 本场实际矩阵：两场不同比赛 combined_sum 必须不同
# --------------------------------------------------------------------------- #
def _rows_from_pack(pack):
    return DSA._raw_odds_rows(pack)


def _rows(pairs):
    """(score, wdl, market, jc) -> 最小 31 表行。Δ 由 market-jc 现算。"""
    import blade_deepseek_pipeline as _p
    out = []
    for score, wdl, market, jc in pairs:
        out.append({
            'score': score, 'wdl': wdl, 'market': market, 'jc': jc,
            'diff': round(market - jc, 2), 'diff_exact': market - jc,
            'prob_diff': -0.5, 'missing': market is None or jc is None,
        })
    return out


def test_combined_sum_varies_with_the_priced_set() -> None:
    """有价集合不同的两场，`combined_sum` 必须不同（证明没漏用静态 9/4/9）。

    ## 一个必须说清的数学事实

    `combined_sum[d] = short_count[d] + hot_count[d]` = **该方向在本场有价比分的总数**，
    与「怎么分组」无关。所以：

    * **31 项全有价**的两个场次，`combined_sum` 必然是 `13/5/13`（31 项的方向分布），
      不是 9/4/9、也**不可能不同**——这是算术恒等式，不是实现缺陷；
    * 只有**缺赔**让有价集合不同时，`combined_sum` 才会变。

    本仓库那 10 场复盘夹具恰好 31 项全有价，所以它们的 `combined_sum` 全部是
    13/5/13（实测 10/10 相同）。真正的逐场差异来自 `dir_metrics` 的
    `signed_diff` / `deviation`，那条由
    `test_per_match_dir_metrics_vary_across_matches` 单独钉住。
    """
    m1 = v3.per_match_matrices(_rows([
        ('1-0', '胜', 9.0, 10.0), ('0-0', '平', 11.0, 12.0), ('0-1', '负', 12.0, 13.0),
    ]))
    m2 = v3.per_match_matrices(_rows([
        ('1-0', '胜', 9.0, 10.0), ('2-0', '胜', 13.0, 14.0),
        ('0-0', '平', 11.0, 12.0), ('0-1', '负', 12.0, 13.0),
    ]))
    c1 = v3.compare_short_vs_hot_counts(m1['short'], m1['hot'])
    c2 = v3.compare_short_vs_hot_counts(m2['short'], m2['hot'])
    s1 = [c1[d]['combined_sum'] for d in ('胜', '平', '负')]
    s2 = [c2[d]['combined_sum'] for d in ('胜', '平', '负')]
    assert s1 != s2, (s1, s2)
    assert s1 == [1, 1, 1], s1
    assert s2 == [2, 1, 1], s2


def test_combined_sum_equals_the_direction_total_when_all_31_are_priced() -> None:
    """全 31 项有价时 `combined_sum` 恒为方向总数 `13/5/13`——**算术恒等式**。

    这条把「为什么 10 场夹具的 combined_sum 全都一样」写成可复算的断言，
    防止后来者把它误判成「又退化成常量」。
    """
    import battle_fixtures as fx

    built = {f['id']: f for f in fx.build_all(pipe)}
    sums = set()
    for fid in ('001', '005', '007'):
        m = v3.per_match_matrices(_rows_from_pack(built[fid]['pack']))
        c = v3.compare_short_vs_hot_counts(m['short'], m['hot'])
        sums.add(tuple(c[d]['combined_sum'] for d in ('胜', '平', '负')))
    assert sums == {(13, 5, 13)}, sums
    # 与 31 项目的方向分布一致（胜13/平5/负13），且与 9/4/9 不同。
    assert (13, 5, 13) != (9, 4, 9)


def test_per_match_matrices_groups_by_direction_and_covers_all_priced_scores() -> None:
    """分组必须覆盖本场全部有价比分，且每项只落一个方向。"""
    import battle_fixtures as fx

    built = {f['id']: f for f in fx.build_all(pipe)}
    rows = _rows_from_pack(built['001']['pack'])
    m = v3.per_match_matrices(rows)
    flat = [s for d in ('胜', '平', '负') for s in m['short'][d]]
    flat += [s for d in ('胜', '平', '负') for s in m['hot'][d]]
    assert len(flat) == len(set(flat)), '同一比分同时落在两个方向/组里'
    # 市短+市热 = 全部有价行减去边界项
    parts = DSA.split_hot_short(rows)
    assert len(flat) == len(parts['hot']) + len(parts['short'])


def test_per_match_matrices_reports_unavailable_without_priced_rows() -> None:
    """没有有价行时 `available=False`，**不回落静态 9/4/9**。"""
    m = v3.per_match_matrices([])
    assert m['available'] is False
    assert m['reason'] == 'no_rows'
    # 静态基线只作为对照输出，绝不能被当成结果使用。
    assert m['static_baseline'] == {
        '胜': {'short_count': 4, 'hot_count': 5, 'combined_sum': 9,
               'short_minus_hot': -1, 'hot_minus_short': 1},
        '平': {'short_count': 2, 'hot_count': 2, 'combined_sum': 4,
               'short_minus_hot': 0, 'hot_minus_short': 0},
        '负': {'short_count': 6, 'hot_count': 3, 'combined_sum': 9,
               'short_minus_hot': 3, 'hot_minus_short': -3},
    }


# --------------------------------------------------------------------------- #
# 5. 本场指标：值必须随场次变化，且分母可核对
# --------------------------------------------------------------------------- #
def test_per_match_dir_metrics_vary_across_matches() -> None:
    """两场的 `signed_diff` / `deviation` 必须不同（证明没漏用常量）。"""
    import battle_fixtures as fx

    built = {f['id']: f for f in fx.build_all(pipe)}
    a = v3.per_match_dir_metrics(_rows_from_pack(built['002']['pack']))
    b = v3.per_match_dir_metrics(_rows_from_pack(built['008']['pack']))
    assert a['metrics'] != b['metrics'], '两场指标完全相同，疑似用了常量'


def test_per_match_dir_metrics_accounts_for_every_priced_row() -> None:
    """分母可核对：`counted + missing` 必须等于该方向的有价/缺赔行数之和。"""
    import battle_fixtures as fx

    built = {f['id']: f for f in fx.build_all(pipe)}
    rows = _rows_from_pack(built['003']['pack'])
    out = v3.per_match_dir_metrics(rows)
    total = sum(m['counted'] for m in out['metrics'].values())
    assert total == out['counted_total']
    assert total + out['missing_total'] == len([r for r in rows if r.get('score')])


# --------------------------------------------------------------------------- #
# 6. hint 由数据导出（不许写死）
# --------------------------------------------------------------------------- #
def test_draw_balance_hint_depends_on_metrics() -> None:
    """同一函数、不同输入 → 不同取值（不是写死的布尔）。"""
    close = {'胜': {'deviation': 3.0}, '负': {'deviation': 3.4}}
    far = {'胜': {'deviation': 1.0}, '负': {'deviation': 9.0}}
    missing = {'胜': {'deviation': 3.0}}
    assert v3.derive_draw_balance_hint(close)['value'] is True
    assert v3.derive_draw_balance_hint(far)['value'] is False
    assert v3.derive_draw_balance_hint(missing)['basis'] == 'missing'


def test_high_scoring_hint_depends_on_lambda() -> None:
    """λ 高 → True；λ 低 → False；缺 λ → False 且标 missing。"""
    assert v3.derive_high_scoring_hint(1.9, 1.5)['value'] is True    # 3.4
    assert v3.derive_high_scoring_hint(1.1, 0.8)['value'] is False   # 1.9
    assert v3.derive_high_scoring_hint(None, 1.5)['basis'] == 'missing'
    assert v3.derive_high_scoring_hint(1.9, 1.5)['lambda_total'] == 3.4


# --------------------------------------------------------------------------- #
# 7. C-4：反推不回写
# --------------------------------------------------------------------------- #
def test_matrix_inference_is_read_only_and_never_touches_the_direction() -> None:
    """方向与候选集在「反推侧别」前后逐字节不变。"""
    short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
    metrics = {'胜': {'signed_diff': -9.0, 'deviation': 9.0},
               '平': {'signed_diff': -2.0, 'deviation': 2.0},
               '负': {'signed_diff': -1.0, 'deviation': 1.0}}
    before = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        draw_balance_hint=False, high_scoring_hint=False,
    )
    before_dir = before.predicted_direction
    before_candidates = [d for d in before.direction_assessments]
    # 再跑一次「反推」那条内部路径：结果里的 likely_matrix 变了，方向不许变。
    after = v3._judge_matrix_from_direction(
        direction=before_dir,
        short_cnt=before.direction_assessments[before_dir]['short_count'],
        hot_cnt=before.direction_assessments[before_dir]['hot_count'],
        signed_diff=before.direction_assessments[before_dir]['signed_diff'],
        deviation=before.direction_assessments[before_dir]['deviation'],
        avg_deviation=sum(before.direction_assessments[d]['deviation']
                          for d in ('胜', '平', '负')) / 3,
    )
    assert after[0] in ('市热', '市短')
    assert before.predicted_direction == before_dir
    assert list(before.direction_assessments) == before_candidates


# --------------------------------------------------------------------------- #
# 8. C-6 / D-4：平局组不缩点
# --------------------------------------------------------------------------- #
def test_draw_pool_is_always_a_two_item_group() -> None:
    """`draw_sub_pool` 只能是整组二元组：高平 2-2/3-3 或低平 0-0/1-1。"""
    high = v3._judge_matrix_from_direction(
        direction='平', short_cnt=2, hot_cnt=2, signed_diff=0.5,
        deviation=1.0, avg_deviation=2.0, high_scoring_hint=True,
    )
    low = v3._judge_matrix_from_direction(
        direction='平', short_cnt=2, hot_cnt=2, signed_diff=-3.0,
        deviation=3.0, avg_deviation=2.0, high_scoring_hint=False,
    )
    assert high[2] == ['2-2', '3-3'], high
    assert low[2] == ['0-0', '1-1'], low
    for pool in (high[2], low[2]):
        assert len(pool) == 2, pool
        assert pool not in (['0-0'], ['1-1'], ['2-2'], ['3-3'])


def test_draw_pool_is_none_for_win_and_loss() -> None:
    """胜/负方向的 `draw_sub_pool` 必须是 None（不是空列表，也不是默认低平）。"""
    for direction in ('胜', '负'):
        _m, _r, pool = v3._judge_matrix_from_direction(
            direction=direction, short_cnt=4, hot_cnt=5, signed_diff=-1.0,
            deviation=1.0, avg_deviation=2.0,
        )
        assert pool is None, (direction, pool)
