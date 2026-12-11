"""平局「这一臂」的准入守卫：参战只看保护项，不看分流项。

## 这个文件钉的两件事

### 一、平局臂参战的条件 = 保护项齐备，**不含** `G_attack`

用户 2026-12-10 的硬规则把方向定义为「市短/市热**同向数量之和** + 该方向
**均差与偏离度**」的综合 —— λ 不在这个集合里。`G_attack` 只进
`derive_draw_split`，而规范 D 节的顺序是

    数量与偏离 → 规则一 → 规则二 → 定方向 → 平局保护 → 定平后分流

分流在**定平之后**。所以让 `G_attack` 的可得性决定平局臂参不参战，等于让一个
「只影响定平后选高平还是低平」的字段去否决方向 —— 与当初那个整场准入闸门
（`if not draw_calc['available']: return 未定`）是同一类错误。

现在的口径：

| 情形 | `predicted_direction` | `draw_sub_pool` | `likely_matrix` | `degraded` |
|---|---|---|---|---|
| 保护项齐 + 分流齐 | 按比较（可能平） | 整组二元组 | 市热/市短 | False |
| 保护项齐 + 分流缺（如 λ 缺） | **按比较（可能平）** | `None` | `未定` | True |
| 保护项缺（C_draw/W/B 缺） | 由胜/负两臂定 | — | — | True |
| 零信息 | `未定` | `None` | `未定` | True |

### 二、λ 的可得性**不得**改变方向（实测 0%）

这是上面那条口径的直接推论，也是本文件最硬的一条断言：
同一组三向指标与分组矩阵，只改 λ，方向必须逐场相同。

改前（闸门含分流项）实测 188/857 = 21.94%；改后 0/857 = 0.00%。

### 关于规范 A 表字面

规范 A 变量表逐行写「缺失 → 未定」，字面照做 = 缺任一项就**整场**判未定。
本实现偏离它：保护项缺时只让平局这一臂退出比较，方向仍由胜/负两臂定出，
并 `degraded=True` + `missing` 点名。实测该偏离是必需的 —— 字面版在
`dbd1934` 树上多红 3 条（`even_counts` / `both_distributions_empty` /
`case_002`），而那 3 条要的正是「缺 λ 也要能定方向」。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3

#: 一组「保护项齐、分流因缺 λ 而算不出」的输入。
#: 实测：λ 缺失与 λ=2.6 都判「平」，差别只在 `draw_sub_pool`。
_METRICS = {
    '胜': {'signed_diff': -2.0, 'deviation': 2.0},
    '平': {'signed_diff': -1.0, 'deviation': 1.0},
    '负': {'signed_diff': -1.0, 'deviation': 1.0},
}
_SHORT = {'胜': ['3-1', '4-0'], '平': ['0-0'], '负': ['0-1']}
_HOT = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2', '1-3']}


def _run(lam_home=None, lam_away=None):
    return v3.identify_direction_and_matrix(
        dir_metrics=_METRICS, short_matrix=_SHORT, hot_matrix=_HOT,
        lam_home=lam_home, lam_away=lam_away,
    )


# --------------------------------------------------------------------------- #
# 一、方向不受 λ 影响
# --------------------------------------------------------------------------- #
def test_missing_lambda_still_decides_the_direction() -> None:
    """λ 缺失时方向照出（该场判「平」），不因分流算不出而退回胜/负。"""
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '平', (
        f'λ 缺失时判了 {res.predicted_direction!r}；方向由同向和 + 均差/偏离度定，'
        'λ 只影响定平后的分流，不该改变方向'
    )


def test_lambda_availability_never_flips_the_direction() -> None:
    """**核心断言**：同输入只改 λ，方向必须相同（改前 21.94% 会翻转）。"""
    without = _run(lam_home=None, lam_away=None)
    withlam = _run(lam_home=2.6, lam_away=2.6)
    assert without.predicted_direction == withlam.predicted_direction, (
        f'λ 缺失判 {without.predicted_direction!r}、λ 有值判 '
        f'{withlam.predicted_direction!r} —— 数据可得性改变了方向'
    )


def test_zero_info_still_short_circuits_regardless_of_lambda() -> None:
    """零信息短路优先于一切：三向全 0 / 全 0.0 时，λ 有没有值都判未定。"""
    metrics = {d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 0} for d in v3.DIRECTIONS}
    empty = {d: [] for d in v3.DIRECTIONS}
    for lam_h, lam_a in ((None, None), (2.6, 2.6),
                         (v3.LAMBDA_TOTAL_BASELINE * 2, v3.LAMBDA_TOTAL_BASELINE)):
        res = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=empty, hot_matrix=empty,
            lam_home=lam_h, lam_away=lam_a,
        )
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (lam_h, res.predicted_direction)
        assert res.degraded is True
        assert res.direction_assessments == {}


# --------------------------------------------------------------------------- #
# 二、分流缺 ≠ 方向缺：给不出池就如实说，不推翻方向
# --------------------------------------------------------------------------- #
def test_draw_verdict_without_split_gives_no_pool_and_says_why() -> None:
    """判「平」但分流缺 → `draw_sub_pool=None` + `likely_matrix=未定` + degraded。

    方向是定得的，只是给不出比分池。`missing` 必须点名缺 `G_attack`。
    """
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '平'
    assert res.draw_sub_pool is None, res.draw_sub_pool
    assert res.likely_matrix == '未定', res.likely_matrix
    assert res.degraded is True
    assert 'G_attack' in ' '.join(res.missing or []), res.missing


def test_draw_verdict_with_split_gives_the_two_item_group() -> None:
    """λ 给足 → 分流可算 → 必须给出**整组二元组**，且不再标 degraded。"""
    res = _run(lam_home=2.6, lam_away=2.6)
    assert res.predicted_direction == '平'
    assert res.degraded is False, res.missing
    assert res.draw_sub_pool in (['0-0', '1-1'], ['2-2', '3-3']), res.draw_sub_pool
    assert len(res.draw_sub_pool) == 2
    assert res.likely_matrix in ('市热', '市短'), res.likely_matrix


# --------------------------------------------------------------------------- #
# 三、保护项缺席时：平局臂退出比较，但方向不被整场废掉
# --------------------------------------------------------------------------- #
def test_zero_priced_draw_scores_only_disables_the_draw_arm() -> None:
    """`N_draw = 0`（平向零个有价比分）→ 平局臂算不出，方向仍由胜/负定。"""
    res = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS,
        short_matrix={'胜': [], '平': [], '负': ['0-1']},
        hot_matrix={'胜': ['1-0'], '平': [], '负': []},
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction in v3.DIRECTIONS, res.predicted_direction
    assert res.predicted_direction != '平', '平局臂算不出却判了平'
    assert res.degraded is True
    assert res.draw_sub_pool is None


def test_protection_missing_names_the_draw_arm_reason() -> None:
    """保护项缺时的 `missing` 要点名成因，不合并成一句笼统话。"""
    res = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS,
        short_matrix={'胜': [], '平': [], '负': ['0-1']},
        hot_matrix={'胜': ['1-0'], '平': [], '负': []},
        lam_home=2.6, lam_away=2.6,
    )
    assert res.degraded is True
    assert res.missing, '保护项缺却没写 missing'


# --------------------------------------------------------------------------- #
# 四、反向：平局臂确实能赢下方向（证明它不是被永久阉割）
# --------------------------------------------------------------------------- #
def test_draw_arm_can_win_the_direction() -> None:
    """平局受保护得分超过两个竞争方向时必须判「平」。"""
    metrics = {
        '胜': {'signed_diff': -3.0, 'deviation': 3.0},
        '平': {'signed_diff': -1.0, 'deviation': 1.0},
        '负': {'signed_diff': -3.0, 'deviation': 3.0},
    }
    short = {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2', '3-3'], '负': ['1-2']}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == '平', res.predicted_direction
    assert len(res.draw_sub_pool or []) == 2, res.draw_sub_pool


@pytest.mark.parametrize('lam_home,lam_away,expect_pool', [
    (2.6, 2.6, True),
    (None, None, False),
    (0.0, 0.0, False),
])
def test_split_availability_tracks_lambda_only(lam_home, lam_away, expect_pool) -> None:
    """分流的可用性跟着 λ 走，但**不**反过来影响方向。"""
    res = _run(lam_home=lam_home, lam_away=lam_away)
    assert (res.draw_sub_pool is not None) is expect_pool, res.draw_sub_pool
    assert res.predicted_direction == '平', res.predicted_direction
