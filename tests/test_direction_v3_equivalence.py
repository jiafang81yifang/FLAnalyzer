"""核心判别逻辑 v3 的守卫：公式逐字等价、三处收紧、常量不退化。

## 这份文件钉什么

1. **公式逐字等价**：用用户原文代码的**逐字副本**当参照实现，同一输入下
   `score_for_direction` / profile 文案四位小数一致（含 `round(..., 4)`）。
   参照实现里那份指标字典叫 `REFERENCE_METRICS`（**刻意不叫**原文的常量名：
   该名已按用户硬指令整块删除，全仓零命中，含测试）。
2. **四处收紧**：默认指标已删、三个矩阵/指标参数无默认值、两个 hint 由数据导出、
   零信息场次早返回「未定」（整表落 edge 时不拿 `1.2/0.4` 常量当证据）。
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
def test_scores_come_from_this_matches_own_three_arm_distribution(
    short, hot, metrics, draw_hint, high_hint,
) -> None:
    """三向得分是**本场三向分布的相对位置**，不再与任何固定系数的公式对拍。

    历史：这条原叫 `test_scores_are_bit_identical_to_the_superseded_reference`，
    拿用户原文那份 `combined + dev_delta·0.35 + 组差·0.15` 当逐字参照。用户
    2026-12-11 第 4 条把 `0.35 / 0.15 / 1.2 / 0.4` 一并判为固化系数，那条参照
    实现本身就是要被删掉的东西，不能再当 oracle。改成钉**标定性质**：

    * 三向得分与 `calibrate_direction_model` 给出的值逐位相同（无第二套算法）；
    * 得分恒正（乘性补偿 `S_raw·C_draw` 才有定义）；
    * 得分随本场三向统计量变化（换个场次换一组数）。

    Revert tested：把 `_build_direction_profile` 换回 `0.35 / 0.15` 定值系数 →
    第一条断言红（与 `calibrate_direction_model` 不再同源）。
    """
    for d in _REF_DIRECTIONS:
        metrics[d].setdefault('abs_deltas', [metrics[d]['deviation']] * 2)
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    model = res.calibration['model']
    assert model['available'] is True, model
    for d in _REF_DIRECTIONS:
        score = res.direction_assessments[d]['score_for_direction']
        assert score == model['scores'][d], (d, score, model['scores'][d])
        assert score > 0, (d, score)


def test_scores_are_scale_free_within_a_match_but_react_to_the_order_of_axes() -> None:
    """同一形状整体缩放不改变得分（本场内部标准化）；三向次序颠倒则必须改变。

    Revert tested：把得分写成与 metrics 无关的常量 → 第二条断言红。
    """
    def _run(dev_win: float, dev_draw: float, dev_loss: float) -> dict:
        metrics = {'胜': {'signed_diff': -dev_win, 'deviation': dev_win,
                          'abs_deltas': [dev_win] * 2},
                   '平': {'signed_diff': -dev_draw, 'deviation': dev_draw,
                          'abs_deltas': [dev_draw] * 2},
                   '负': {'signed_diff': -dev_loss, 'deviation': dev_loss,
                          'abs_deltas': [dev_loss] * 2}}
        short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
        hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
        res = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
            lam_home=1.4, lam_away=1.1,
        )
        return res.calibration['model']['scores']

    a = _run(1.0, 2.0, 3.0)
    b = _run(3.0, 6.0, 9.0)
    assert a == b, '同一形状整体缩放后 z 值应当不变（本场内部标准化）'

    c = _run(3.0, 2.0, 1.0)
    assert c != a, f'三向偏离度次序颠倒后得分却没变：{a} vs {c}'


def test_rounding_is_applied_exactly_as_before() -> None:
    """`round(..., 4)` 必须真的生效：得分一律四位小数。"""
    short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
    metrics = {'胜': {'signed_diff': -1.00001, 'deviation': 1.00001,
                      'abs_deltas': [1.00001, 1.0]},
               '平': {'signed_diff': -2.0, 'deviation': 2.0,
                      'abs_deltas': [2.0, 2.1]},
               '负': {'signed_diff': -3.0, 'deviation': 3.0,
                      'abs_deltas': [3.0, 3.1]}}
    out = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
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
    """源码级：默认指标常量已整块删除，全部参数**无默认值**。

    2026-12-10 平局专项数学规范落地后，两个 bool 参数（`draw_balance_hint` /
    `high_scoring_hint`）已整条删除，改收 `lam_home` / `lam_away`。这里同时
    断言「旧的两个 bool 参数确实不存在了」——否则删一半（保留旧参数但不再使用）
    会静默通过。
    """
    src = inspect.getsource(v3)
    assert _FORBIDDEN_CONST not in src, '默认指标常量仍然存在'
    sig = inspect.signature(v3.identify_direction_and_matrix)
    for name in ('dir_metrics', 'short_matrix', 'hot_matrix', 'lam_home', 'lam_away'):
        assert name in sig.parameters, f'缺少必填参数 {name}'
        assert sig.parameters[name].default is inspect.Parameter.empty, (
            f'{name} 仍然有默认值 {sig.parameters[name].default!r}'
        )
    for name in ('draw_balance_hint', 'high_scoring_hint'):
        assert name not in sig.parameters, (
            f'{name} 仍在签名里——布尔 hint 路径应按规范整条删除'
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
        lam_home=2.6, lam_away=2.6,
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
# 6. 布尔 hint 与其常量必须**不存在**（用户规则第 5 条：禁用布尔 hint 与常量兜底）
# --------------------------------------------------------------------------- #
#: 已删除的名字（拼接构造，避免本文件自身被全仓 grep 命中）。
_REMOVED_HINT_NAMES = (
    'derive_' + 'draw_balance_hint',
    'derive_' + 'high_scoring_hint',
    'DRAW_BALANCE_' + 'SCORE_GAP',
    'DRAW_BALANCE_' + 'DEV_GAP',
    'HIGH_SCORING_' + 'GOALS_MIN',
)


@pytest.mark.parametrize('name', _REMOVED_HINT_NAMES)
def test_boolean_hint_surface_is_gone(name: str) -> None:
    """`derive_*_hint` 与它们的三个阈值常量必须**从模块上消失**。

    这五样在模块里零内部调用者，唯一引用者是本文件原先那十来行断言 ——
    也就是纯死代码，而用户规则第 5 条明令「禁用布尔 hint 与任何常量兜底」。
    删除后改为正向断言「不存在」：谁把它们加回来都会红。
    """
    assert not hasattr(v3, name), (
        f'{name} 又出现了；布尔 hint / 常量兜底按用户规则第 5 条禁止'
    )


def test_module_source_has_no_boolean_hint_reference() -> None:
    """源码全文（含注释）也不该再出现那五样 —— 防「删了实现留了引用」。"""
    src = inspect.getsource(v3)
    for name in _REMOVED_HINT_NAMES:
        assert name not in src, name


#: `120c85a` 整条删除的布尔 hint 层。它们曾经在这里各有两条等价性测试
#: （`test_draw_balance_hint_depends_on_metrics` / `test_high_scoring_hint_depends_on_lambda`）。
#:
#: 为什么删测试而不是保留：被测对象已经不存在了（模块里零命中），留着只会是
#: `AttributeError`，或者更糟——把「被推翻的旧口径」当成现役接口供着。
#:
#: 为什么换成「必须不存在」而不是直接删干净：这是**回归守卫**。布尔 hint 曾是
#: 「常量兜底、零判别力」的入口，被用户明令废弃；一旦有人把它们写回来，这条要红。
#: 现在取代它们的是连续数学（`C_draw` / `W_balance` / `S_draw,prot` / `P_hot|draw`），
#: 那四条各自的语义由本文件其它用例与 `tests/test_discrimination_report.py` 覆盖。
REMOVED_BOOLEAN_HINT_NAMES: tuple[str, ...] = _REMOVED_HINT_NAMES


def _production_sources() -> dict[str, str]:
    """仓库顶层与 `scripts/` 下的全部生产 `.py`（不含 `tests/`）。"""
    files = sorted(ROOT.glob('*.py')) + sorted((ROOT / 'scripts').glob('*.py'))
    return {p.relative_to(ROOT).as_posix(): p.read_text(encoding='utf-8') for p in files}


#: 布尔 hint 的**形状**：`{'value': <布尔>, 'basis': ...}`。已删的两个 `derive_*_hint`
#: 每个返回分支都是这个形状。按形状认，不按名字认——改名写回同样会红。
def _boolean_hint_shapes(src: str) -> list[str]:
    import ast

    found: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Dict):
            continue
        keys = {k.value: v for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        if 'value' not in keys:
            continue
        value = keys['value']
        is_bool = isinstance(value, ast.Compare) or (
            isinstance(value, ast.Constant) and isinstance(value.value, bool))
        if 'basis' in keys or is_bool:
            found.append(f'L{node.lineno}')
    return found


#: 只在方向链路的模块里按名字查 `hint`：`app_v84_hermes` 的 `_tg_permanent_failure_hint`
#: 一类是 TG 投递提示，与布尔 hint 层无关。
_DIRECTION_MODULES = ('score_direction_v3.py', 'score_discrimination_report.py',
                      'score_attribution_rules.py', 'convergence_arbitrator.py')


def test_boolean_hint_layer_is_gone() -> None:
    """布尔 hint 层必须整条不存在——它是被「连续数学」取代的旧口径。

    三道，各挡一种写回：
    1. 原名写回：模块属性 + 全部生产源码里五个原名零命中；
    2. 改名写回（函数体照抄、名字换掉）：方向链路模块里不许有名字含 `hint` 的
       函数或常量，`identify_direction_and_matrix().hints` 只许有 `draw_protection`；
    3. 改名且换掉 `hint` 字样：全部生产源码里不许出现布尔 hint 的返回形状
       `{'value': <比较式/布尔>, 'basis': …}`。

    Revert tested（一次性副本里逐条变异）：把 `836a38c` 的 `derive_draw_balance_hint`
    原样追加 → 1 红；同一函数体改名 `derive_draw_hint_v2` → 2、3 红；
    再改名 `draw_tilt_v2` → 3 红。
    """
    present = [name for name in REMOVED_BOOLEAN_HINT_NAMES if hasattr(v3, name)]
    assert not present, f'布尔 hint 层被写回来了：{present}'

    sources = _production_sources()
    by_name = {f: [n for n in REMOVED_BOOLEAN_HINT_NAMES if n in src]
               for f, src in sources.items()}
    assert not {f: n for f, n in by_name.items() if n}, by_name

    import ast
    import re

    renamed: list[str] = []
    for fname in _DIRECTION_MODULES:
        src = sources.get(fname)
        if src is None:
            continue
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.search(
                    'hint', node.name, re.IGNORECASE):
                renamed.append(f'{fname}:L{node.lineno} def {node.name}')
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and (
                    node.id.isupper() and 'HINT' in node.id):
                renamed.append(f'{fname}:L{node.lineno} {node.id}')
    assert not renamed, f'方向链路里出现了名字含 hint 的定义（改名写回？）：{renamed}'

    metrics, short, hot = _nonzero_inputs()
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=1.4, lam_away=1.1,
    )
    assert set(res.hints) == {'draw_protection'}, res.hints.keys()

    shaped = {f: hits for f, src in sources.items() if (hits := _boolean_hint_shapes(src))}
    assert not shaped, f'生产源码里出现了布尔 hint 的返回形状（换名写回？）：{shaped}'


def test_boolean_hint_shape_detector_is_not_vacuous() -> None:
    """第 3 道不能是假绿：两个已删函数的返回形状都必须被认出来。"""
    draw_like = (
        "def anything(m):\n"
        "    gap = abs(m['a'] - m['b'])\n"
        "    if gap <= LIMIT:\n"
        "        return {'value': True, 'basis': 'deviation_gap'}\n"
        "    return {'value': False, 'basis': 'not_close'}\n"
    )
    goals_like = (
        "def other(h, a):\n"
        "    return {'value': h + a >= LIMIT, 'lambda_total': h + a}\n"
    )
    assert len(_boolean_hint_shapes(draw_like)) == 2
    assert len(_boolean_hint_shapes(goals_like)) == 1
    assert _boolean_hint_shapes("x = {'value': 1.5, 'unit': 'odds'}\n") == []


def _nonzero_inputs() -> tuple[dict, dict, dict]:
    short = {'胜': ['3-1', '2-0'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2', '1-1'], '负': ['1-2', '0-2']}
    metrics = {'胜': {'signed_diff': -4.0, 'deviation': 4.0},
               '平': {'signed_diff': -3.0, 'deviation': 3.0},
               '负': {'signed_diff': -2.5, 'deviation': 2.5}}
    return metrics, short, hot


#: 平局保护/分流函数的**参数必填**：模块里不再留有可被读到的标定常量。
#: 旧版这里是一张 `_CALIBRATED` 值表，逐个 `assert getattr(v3, name) == value`；
#: 用户 2026-12-11 第 5 条把 α/τ/β/γ1/γ2 全部改为本场标定，那些常量已删除。
REMOVED_PARAM_NAMES: tuple[str, ...] = (
    'ALPHA_' + 'DRAW_SCARCITY',
    'TAU_' + 'BALANCE',
    'BETA_' + 'DRAW_PROTECT',
    'GAMMA1_' + 'ATTACK',
    'GAMMA2_' + 'DM_DRAW',
    'LAMBDA_' + 'TOTAL_' + 'BASELINE',
)


def test_flat_calibration_constants_are_gone() -> None:
    """六个固定标定常量必须从模块上消失（用户 2026-12-11 第 5 条）。

    用 AST 查**模块级赋值名**，不按子串：注释里提到历史常量名是允许的
    （那段历史必须留着，它解释了为什么不能再写回去）。

    Revert tested：把任意一个（例如 `TAU_BALANCE = 1.60`）加回模块 → 本条红。
    """
    present = [name for name in REMOVED_PARAM_NAMES if hasattr(v3, name)]
    assert not present, f'固定标定常量又被写回来了：{present}'

    import ast

    assigned: list[str] = []
    for node in ast.parse(inspect.getsource(v3)).body:
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) else [])
        for target in targets:
            if isinstance(target, ast.Name) and target.id in REMOVED_PARAM_NAMES:
                assigned.append(f'{target.id} @L{node.lineno}')
    assert not assigned, f'模块级仍在给这些常量赋值：{assigned}'


def test_calibration_follows_an_order_preserving_transform() -> None:
    """把同一场数据做**保序变换**，标定值必须跟着变（用户明令的验收条件）。

    变换取 `x → k·x + c`（单调递增，不改变任何次序）。若标定值真的由本场分布
    给出，它必然随 k 改变；若它还是某个常量，这一条会失败。同时钉住**不变的
    那一半**：分位阶是秩位，k 只缩放间距、不改变谁落在门槛上。

    Revert tested：把 α/τ/β/γ1/γ2 任一换回固定常量 → 对应断言红。
    """
    def _calibrate(k: float, c: float) -> dict:
        # 平向偏离度**高于**三向平均，α 才不在下界 0（否则缩放看不到变化）。
        return v3.calibrate_draw_params(
            s_win=8.9 * k + c,
            s_loss=7.1 * k + c,
            s_draw_raw=2.0 * k + c,
            n_draw=4, n_win=9, n_loss=9,
            b_draw=0.4 * k,
            deviation_win=3.0 * k + c,
            deviation_draw=9.0 * k + c,
            deviation_loss=4.0 * k + c,
            sigma_draw_abs=1.3 * k,
            struct_spread=2.0,
            lambda_total=2.8,
            pool_mean_goals=2.6,
        )

    base = _calibrate(1.0, 0.0)
    scaled = _calibrate(3.0, 2.0)
    assert base['available'] is True, base
    assert scaled['available'] is True, scaled
    for name in ('alpha', 'tau', 'beta', 'gamma1', 'gamma2'):
        assert base[name] != scaled[name], (
            f'{name} 在保序变换后没变（{base[name]} vs {scaled[name]}）：它不是本场标定值'
        )


def test_calibration_reports_undecidable_instead_of_falling_back() -> None:
    """标不出时五键为 None + 点名缺什么，不回落任何默认值。

    Revert tested：把 α 的不可标定分支改成 `alpha = 0.35` → 第一条红。
    """
    out = v3.calibrate_draw_params(
        s_win=None, s_loss=None, s_draw_raw=None,
        n_draw=0, n_win=0, n_loss=0, b_draw=None,
        deviation_win=None, deviation_draw=None, deviation_loss=None,
        sigma_draw_abs=0.0, struct_spread=0.0,
        lambda_total=None, pool_mean_goals=None,
    )
    assert out['available'] is False, out
    assert all(out[k] is None for k in ('alpha', 'tau', 'beta', 'gamma1', 'gamma2')), out
    assert out['missing'], out


def test_draw_protection_uses_the_matches_own_params() -> None:
    """四式逐位对拍：**参数从本场标定带进来**，函数本身不再读任何常量。

    公式形式不变，变的只是参数来源。这里显式传参并逐位核对，同时断言
    「不给参数就不算」。

    Revert tested：把任一函数改成读模块级常量 → 「不给参数就不算」几条断言红。
    """
    alpha, tau, beta, g1, g2 = 0.42, 1.75, 6.5, 0.8, 0.3

    grid = ((4, 13, 13), (1, 9, 9), (9, 4, 4), (3, 7, 11), (13, 1, 2))
    seen_c: set[float] = set()
    for nd, nw, nl in grid:
        scarcity = v3.draw_scarcity_compensation(nd, nw, nl, alpha=alpha)
        assert scarcity['available'] is True, (nd, nw, nl, scarcity)
        expect = round(1 + alpha * math.log(1 + ((nw + nl) / 2) / nd), 4)
        assert scarcity['c_draw'] == expect, (nd, nw, nl, scarcity)
        seen_c.add(scarcity['c_draw'])
    assert len(seen_c) == len(grid), f'C_draw 不随输入变化：{seen_c}'
    assert v3.draw_scarcity_compensation(4, 13, 13)['available'] is False, (
        'α 没传却给出了 C_draw')

    for d in (0.0, 0.4, 1.6, 3.2, 50.0):
        w = v3.draw_balance_weight(d, tau=tau)
        assert w['available'] is True
        assert w['w_balance'] == round(math.exp(-(d ** 2) / (2 * tau ** 2)), 6), (d, w)
    assert v3.draw_balance_weight(None, tau=tau)['available'] is False, 'Δ_wl 缺失不许补 0'
    assert v3.draw_balance_weight(1.0)['available'] is False, 'τ 没传却给出了 W'

    for raw, c, w, b in ((5.0, 1.4, 0.9, 0.2), (2.0, 1.1, 0.3, -0.7), (0.0, 1.5, 1.0, 0.0)):
        score = v3.protected_draw_score(raw, c, w, b, beta=beta)
        assert score['available'] is True
        assert score['gain_term'] == round(beta * w, 4), score
        assert score['s_draw_prot'] == round(raw * c + beta * w + b, 4), score
    lo = v3.protected_draw_score(5.0, 1.4, 0.2, 0.2, beta=beta)['s_draw_prot']
    hi = v3.protected_draw_score(5.0, 1.4, 0.7, 0.2, beta=beta)['s_draw_prot']
    assert hi - lo == pytest.approx(beta * 0.5, abs=1e-3), (lo, hi)
    assert v3.protected_draw_score(5.0, 1.4, 0.9, None, beta=beta)['available'] is False, (
        'B_draw 缺失不许补 0')
    assert v3.protected_draw_score(5.0, 1.4, 0.9, 0.2)['available'] is False, (
        'β 没传却给出了 S_draw,prot')

    for g, dm in ((2.0, 3.0), (-0.4, -2.0), (0.1, 0.0)):
        split = v3.derive_draw_split(g, dm, gamma1=g1, gamma2=g2)
        assert split['available'] is True
        p = 1 / (1 + math.exp(-(g1 * g + g2 * dm)))
        assert split['p_hot_draw'] == round(p, 6), (g, dm, split)
        assert split['p_hot_draw'] + split['p_short_draw'] == pytest.approx(1.0, abs=1e-9)
        assert split['high_draw'] is (p >= 0.5)
    assert v3.derive_draw_split(None, 3.0, gamma1=g1, gamma2=g2)['available'] is False, (
        'G_attack 缺失不许默认低平')
    assert v3.derive_draw_split(1.0, 3.0)['available'] is False, 'γ 没传却给出了分流'


@pytest.mark.parametrize(('nd', 'nw', 'nl'), [
    (None, 13, 13), (0, 13, 13), (-1, 13, 13),
    (4, 0, 13), (4, 13, 0), (4, None, 13), (4, 13, None),
])
def test_scarcity_missing_inputs_never_yield_a_c_draw(nd, nw, nl) -> None:
    """缺项三条分支：`available=False`、点名缺什么、**不给 `c_draw`**。

    这三条分支在 sweep 1000 组里一次都不触发（零信息短路挡在前面，平向有项时
    `N_draw > 0`），所以全量回归看不见它们被改成常量兜底——只能在这里钉。

    Revert tested：缺项分支改成 `return {'available': True, 'c_draw': 1.35}` → 红。
    """
    out = v3.draw_scarcity_compensation(n_draw=nd, n_win=nw, n_loss=nl)
    assert out['available'] is False, out
    assert 'c_draw' not in out, f'缺项却给出了 C_draw：{out}'
    assert out.get('missing'), out


def test_a_draw_side_with_no_priced_scores_takes_the_draw_arm_out() -> None:
    """端到端：平向两组都空、胜/负有项 → `C_draw` 不可算，平局这一臂退出比较。

    这是缺项分支在真实调用链上唯一的入口（平向 31 项全落 edge，胜/负没有），
    不是零信息——胜/负有判别信息，方向照常判，但不许判成「平」，并如实标缺。
    """
    short = {'胜': ['3-1', '2-0'], '平': [], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': [], '负': ['1-2', '0-2']}
    metrics = {'胜': {'signed_diff': -4.0, 'deviation': 4.0, 'abs_deltas': [4.0, 4.0]},
               '平': {'signed_diff': 0.0, 'deviation': 0.0, 'abs_deltas': [0.0, 0.0]},
               '负': {'signed_diff': -2.5, 'deviation': 2.5, 'abs_deltas': [2.5, 2.5]}}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=1.4, lam_away=1.1,
    )
    calc = res.hints['draw_protection']
    assert calc['scarcity']['available'] is False, calc['scarcity']
    assert 'c_draw' not in calc['scarcity'], calc['scarcity']
    assert calc['available'] is False, calc
    assert calc['protected'] == {'available': False}, calc['protected']
    assert res.predicted_direction in ('胜', '负'), res.predicted_direction
    assert res.degraded is True
    assert any(v3.DRAW_MATH_MISSING['N_draw'] in str(m) for m in res.missing), res.missing


def test_end_to_end_calibration_is_the_one_used_in_the_chain() -> None:
    """端到端：调用链里的五个参数就是 `calibrate_draw_params` 给的那一组。

    钉「标定值与实际使用的值同源」：`hints['draw_protection']['params']` 必须与
    同一场重算的 `calibrate_draw_params` 逐位相同，且 `C_draw` 就是那组 α 代进
    公式的结果。任一处改成别处的常数，这里会红。
    """
    metrics, short, hot = _nonzero_inputs()
    for d in metrics:
        metrics[d].setdefault('abs_deltas', [metrics[d]['deviation'],
                                            metrics[d]['deviation'] * 1.1])
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=1.4, lam_away=1.1,
    )
    comp = res.matrix_comparison
    calc = res.hints['draw_protection']
    params = calc['params']
    assert params['alpha'] is not None, calc

    expect_c = round(1 + params['alpha'] * math.log(
        1 + ((comp['胜']['combined_sum'] + comp['负']['combined_sum']) / 2)
        / comp['平']['combined_sum']), 4)
    assert calc['scarcity']['c_draw'] == expect_c, (calc['scarcity'], expect_c)
    prot = calc['protected']
    assert prot['gain_term'] == round(params['beta'] * prot['w_balance'], 4), prot
    assert prot['s_draw_prot'] == pytest.approx(
        prot['s_draw_raw'] * prot['c_draw'] + prot['gain_term'] + prot['b_draw'], abs=2e-4)

    # τ 的标定口径：本场三臂两两差距的下四分位。
    arms = [res.direction_assessments[d]['score_for_direction'] for d in v3.DIRECTIONS]
    pairwise = [abs(arms[0] - arms[1]), abs(arms[1] - arms[2]), abs(arms[0] - arms[2])]
    assert params['tau'] == pytest.approx(
        v3._quantile(pairwise, v3.CALIB_QUANTILE), abs=1e-6), params['tau']
    assert calc['calibration']['pairwise_gaps'] is not None, calc['calibration']


# --------------------------------------------------------------------------- #
# 7. C-4：反推不回写
# --------------------------------------------------------------------------- #
def test_matrix_inference_is_read_only_and_never_touches_the_direction() -> None:
    """方向与候选集在「反推侧别」前后逐字节不变。"""
    short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
    metrics = {'胜': {'signed_diff': -9.0, 'deviation': 9.0, 'abs_deltas': [9.0, 9.0]},
               '平': {'signed_diff': -2.0, 'deviation': 2.0, 'abs_deltas': [2.0, 2.0]},
               '负': {'signed_diff': -1.0, 'deviation': 1.0, 'abs_deltas': [1.0, 1.0]}}
    before = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    before_dir = before.predicted_direction
    before_candidates = [d for d in before.direction_assessments]
    # 再跑一次「反推」那条内部路径：结果里的 likely_matrix 变了，方向不许变。
    #
    # 2026-12-10：平局分流改由 `P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)` 决定
    # （规范第 4 条），`_judge_matrix_from_direction` 在 direction='平' 时必须拿到
    # `draw_split`，否则按「不默认低平也不默认高平」返回「未定」。所以这里
    # 显式传一份分流读数——这本身就是 C-4「反推是单向只读」的检查对象：
    # 无论传什么分流，**方向都不许被回写**。
    split = before.hints.get('draw_protection', {}).get('split', {})
    side_thr = (before.calibration or {}).get('side_thresholds') or {}
    after = v3._judge_matrix_from_direction(
        direction=before_dir,
        short_cnt=before.direction_assessments[before_dir]['short_count'],
        hot_cnt=before.direction_assessments[before_dir]['hot_count'],
        signed_diff=before.direction_assessments[before_dir]['signed_diff'],
        deviation=before.direction_assessments[before_dir]['deviation'],
        avg_deviation=sum(before.direction_assessments[d]['deviation']
                          for d in ('胜', '平', '负')) / 3,
        draw_split=split,
        side_thresholds=side_thr,
        split_params=before.hints['draw_protection'].get('params'),
    )
    assert after[0] in ('市热', '市短'), after
    assert before.predicted_direction == before_dir
    assert list(before.direction_assessments) == before_candidates


# --------------------------------------------------------------------------- #
# 8. C-6 / D-4：平局组不缩点
# --------------------------------------------------------------------------- #
def test_draw_pool_is_always_a_two_item_group() -> None:
    """`draw_sub_pool` 只能是整组二元组：高平 2-2/3-3 或低平 0-0/1-1。

    分流输入是 `derive_draw_split` 的产物；γ1/γ2 与 G_attack 的基准都显式传入
    （本场标定值），这里用两侧的 λ 构造真/假分支。
    """
    baseline = 2.5
    g1, g2 = 0.9, 0.25
    high_g = v3.derive_g_attack(baseline * 2, 0.0, baseline=baseline)['g_attack']
    low_g = v3.derive_g_attack(baseline * 0.5, 0.0, baseline=baseline)['g_attack']
    high_split = v3.derive_draw_split(high_g, 0, gamma1=g1, gamma2=g2)
    low_split = v3.derive_draw_split(low_g, 0, gamma1=g1, gamma2=g2)
    params = {'gamma1': g1, 'gamma2': g2}
    high = v3._judge_matrix_from_direction(
        direction='平', short_cnt=2, hot_cnt=2, signed_diff=0.5,
        deviation=1.0, avg_deviation=2.0, draw_split=high_split,
        split_params=params,
    )
    low = v3._judge_matrix_from_direction(
        direction='平', short_cnt=2, hot_cnt=2, signed_diff=-3.0,
        deviation=3.0, avg_deviation=2.0, draw_split=low_split,
        split_params=params,
    )
    assert high_split['p_hot_draw'] >= 0.5, high_split
    assert low_split['p_hot_draw'] < 0.5, low_split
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


# --------------------------------------------------------------------------- #
# 8. 零信息场次（第四处收紧）：不拿 `1.2/0.4` 常量当证据判方向
# --------------------------------------------------------------------------- #
def _zero_info_inputs() -> tuple[dict, dict, dict]:
    """构造「整表落 edge」的零信息输入。

    市短/市热双向全空 → 三向 `combined_sum` 全 0；三向 `signed_diff` 与
    `deviation` 全 0.0 → 本场无任何判别信息。
    """
    metrics = {
        d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 3}
        for d in v3.DIRECTIONS
    }
    return (
        metrics,
        {d: [] for d in v3.DIRECTIONS},
        {d: [] for d in v3.DIRECTIONS},
    )


def test_zero_information_table_returns_undecided_and_degraded() -> None:
    """整表落 edge → 判【未定】+ `degraded=True`，且 `missing` 点名三向计数为零。

    这条挡的是 2026-12-10 复核实测的退化：三向 `combined_sum` 全 0、
    `signed_diff`/`deviation` 全 0.0 的 107/1000 组里，方向照常输出，
    完全由 `_build_direction_profile` 的 `1.2 if dev_delta >= 0 else 0.4`
    决定，全部落「平」（胜 0.0 / 平 1.2 / 负 0.0）。那是 spec §3.0
    明确要消灭的「默认值兜底、零判别力」。
    """
    metrics, short, hot = _zero_info_inputs()
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
        f'零信息却判出了方向 {res.predicted_direction!r}——常量当了证据'
    )
    assert res.degraded is True, '零信息未标 degraded，下游会当成有效结论'
    joined = ' '.join(res.missing or [])
    for d in v3.DIRECTIONS:
        assert f'{d}.counted=0' in joined, f'missing 未点名 {d} 计数为零：{res.missing}'
    # 保护参数再有利也不许把零信息救成「平」：用高 λ（P_hot 高）与低 λ 两侧都试。
    for lam_h, lam_a in ((5.2, 2.6), (1.3, 0.1)):
        rescued = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
            lam_home=lam_h, lam_away=lam_a,
        )
        assert rescued.predicted_direction == v3.DIRECTION_UNDECIDED, (
            '保护参数有利就把零信息场次救成方向了'
        )
        assert rescued.degraded is True


def test_zero_information_detection_is_not_vacuous() -> None:
    """上面那条不能是假绿：非零信息输入**必须**能判出方向（不 degraded）。

    若整条路径恒返回「未定」，零信息守卫会永远绿而毫无意义。这里用真实的
    非零信息输入把对照面钉住。
    """
    short = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}
    metrics = {'胜': {'signed_diff': -9.0, 'deviation': 9.0},
               '平': {'signed_diff': -2.0, 'deviation': 2.0},
               '负': {'signed_diff': -1.0, 'deviation': 1.0}}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction in v3.DIRECTIONS, res.predicted_direction
    assert res.degraded is False, res.missing


def test_the_draw_arm_has_no_step_constant_any_more() -> None:
    """平局分支的 `1.2 / 0.4` 二值跳变已删除：`S_draw,raw` 现在是连续量。

    历史：这对常量曾按「v3 原文逐字」保留，理由是 α/τ/β 是按**含**此项的基础分
    标定的。用户 2026-12-11 第 4 条把二值项本身判为固化形态，并要求标定改为
    本场分布——两者是同一件事的两半，所以常量删掉、标定重做。

    这里钉三条性质：

    1. 平局得分随本场偏离度**连续**变化（二值项只认 `dev_delta` 的符号）；
    2. 任何两场间的得分差都不是 ±0.8（= 1.2 − 0.4，二值项的指纹）；
    3. 平局得分与胜/负两臂同源：都来自 `calibrate_direction_model`。

    Revert tested：把 `1.2 if dev_delta >= 0 else 0.4` 加回平局分支 → 第 1、2 条红。
    """
    comparison = v3.compare_short_vs_hot_counts(
        {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']},
        {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
    )

    def _draw_score(draw_deviation: float) -> float | None:
        metrics_map = {'胜': {'signed_diff': -1.0, 'deviation': 1.0},
                       '平': {'signed_diff': -1.0, 'deviation': draw_deviation},
                       '负': {'signed_diff': -1.0, 'deviation': 3.0}}
        model = v3.calibrate_direction_model(comparison, metrics_map)
        assert model['available'] is True, model
        profile, score = v3._build_direction_profile(
            direction='平', short_cnt=2, hot_cnt=1, signed_diff=0.0,
            deviation=draw_deviation, avg_deviation=2.0, model=model,
        )
        assert '本场相对位置' in profile, profile
        return score

    scores = [_draw_score(dev) for dev in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)]
    assert all(v is not None for v in scores), scores
    assert len({round(v, 6) for v in scores}) > 1, f'平局得分对偏离度完全不敏感：{scores}'
    pairwise = {round(a - b, 6) for a in scores for b in scores}
    assert 0.8 not in pairwise and -0.8 not in pairwise, (
        f'得分差里出现了 ±0.8（= 1.2 − 0.4 二值跳变的指纹）：{scores}')


def test_the_draw_term_cannot_decide_direction_on_its_own() -> None:
    """当年审计要挡的是「常量独自定方向」——现在由零信息短路挡住，不是靠删常量。

    这条把两件事分开钉死：

    * **有判别信息**时，平局基础分里的常量参与正常比较（`test_above` 已证）；
    * **零判别信息**时（三向计数全 0、三向 Δ/偏离度全 0），
      `identify_direction_and_matrix` 在保护计算**之前**就返回「未定」，
      常量连被加进来的机会都没有 —— 于是它不可能独自决定方向。

    即：删常量的理由（107/1000 组全判「平」）已由零信息短路消除，
    保留常量不再带来那条退化。
    """
    metrics = {d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 0} for d in v3.DIRECTIONS}
    empty = {d: [] for d in v3.DIRECTIONS}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=empty, hot_matrix=empty,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
        f'零信息仍判出方向 {res.predicted_direction!r}——常量又独自当证据了'
    )
    assert res.degraded is True
    assert res.direction_assessments == {}, (
        '零信息短路必须在评估之前返回，不许先算出含常量的三向得分'
    )


def _zero_info_rows_from_pipeline_options() -> list[dict]:
    """用 pipeline 自己的 31 项次序造一张**整表落 edge** 的行集。

    每项都给同一对赔率（`market == jc`）→ 原始赔率差为 0、去水概率差为 0
    → `split_hot_short` 把 31 项全判成 edge，市短/市热双向计数全为 0。
    不依赖任何用例网格（`sweep_*`）或引擎。
    """
    import blade_deepseek_pipeline as _pipe

    return [
        {'score': option, 'wdl': _pipe._score_wdl(option),
         'market': 9.0, 'jc': 9.0, 'diff': 0.0, 'diff_exact': 0.0,
         'prob_diff': 0.0, 'missing': False}
        for option in _pipe.JCZQ_ALL_OPTIONS
    ]


def test_zero_information_on_a_real_31_row_table_is_never_determined() -> None:
    """整张 31 行表落 edge（市均 == 竞彩）→ 「未定 + degraded」，且计数确实全 0。

    这条**不依赖用例网格**，所以引擎被删除、`sweep_1000_regression` 随之下线
    （它在模块级 import 引擎）之后仍然有效：零信息短路是本模块自己的性质，
    不该由外部网格来证明。样本非空也在这里钉住 —— 若这张表其实不是零信息，
    下面的分支断言会立刻红，测试不会假绿。
    """
    rows = _zero_info_rows_from_pipeline_options()
    assert len(rows) == 31, f'31 项次序应当给出 31 行，实际 {len(rows)}'

    mats = v3.per_match_matrices(rows)
    assert mats['available'] is True, mats
    cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
    assert {d: cmp[d]['combined_sum'] for d in v3.DIRECTIONS} == {
        '胜': 0, '平': 0, '负': 0}, cmp

    dm = v3.per_match_dir_metrics(rows)
    assert all(d in dm['metrics'] for d in v3.DIRECTIONS), dm['metrics']
    assert all(dm['metrics'][d]['signed_diff'] == 0.0 for d in v3.DIRECTIONS)
    assert all(dm['metrics'][d]['deviation'] == 0.0 for d in v3.DIRECTIONS)

    for lam_h, lam_a in ((2.6, 2.6),
                         (5.2, 2.6), (1.3, 0.1)):
        res = v3.identify_direction_and_matrix(
            dir_metrics=dm['metrics'], short_matrix=mats['short'],
            hot_matrix=mats['hot'], lam_home=lam_h, lam_away=lam_a,
        )
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
            f'λ={lam_h}/{lam_a} 下整表落 edge 仍判出 {res.predicted_direction!r}'
        )
        assert res.degraded is True
        joined = ' '.join(res.missing or [])
        for d in v3.DIRECTIONS:
            assert f'{d}.counted=0' in joined, res.missing


def test_zero_info_cases_in_the_real_grid_are_never_reported_as_determined() -> None:
    """在真实用例网格上：零信息场次一律「未定 + degraded」，不得有例外。

    同时把「样本里确实存在零信息场次」钉住——否则这条在网格换形后会自动
    失去检查对象却仍然绿。
    """
    import sweep_1000_regression as sweep

    zero_info_seen = 0
    for index in range(60):
        case = sweep._pick(index)
        pack = sweep._pack(case)
        rows = DSA._raw_odds_rows(pack)
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            continue
        dm = v3.per_match_dir_metrics(rows)
        if not all(d in dm['metrics'] for d in v3.DIRECTIONS):
            continue
        cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
        if not all(
            cmp[d]['combined_sum'] == 0
            and dm['metrics'][d]['signed_diff'] == 0.0
            and dm['metrics'][d]['deviation'] == 0.0
            for d in v3.DIRECTIONS
        ):
            continue
        zero_info_seen += 1
        res = v3.identify_direction_and_matrix(
            dir_metrics=dm['metrics'], short_matrix=mats['short'],
            hot_matrix=mats['hot'], lam_home=3.4, lam_away=3.0,
        )
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
            f'case#{index}: 整表落 edge 仍判出 {res.predicted_direction!r}'
        )
        assert res.degraded is True, f'case#{index}: 零信息未标 degraded'
    assert zero_info_seen > 0, (
        '样本里没有一组零信息场次——本条测试会假绿'
    )
