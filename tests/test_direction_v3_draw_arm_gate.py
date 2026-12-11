"""平局「这一臂」的准入守卫：参战只看保护项，不看分流项。

## 这个文件钉的三件事

### 一、平局臂参战的条件 = 保护项齐备，**不含** `G_attack`

用户 2026-12-10 的硬规则把方向定义为「市短/市热**同向数量之和** + 该方向
**均差与偏离度**」的综合 —— λ 不在这个集合里。`G_attack` 只进
`derive_draw_split`，而规范 D 节的顺序是

    数量与偏离 → 规则一 → 规则二 → 定方向 → 平局保护 → 定平后分流

分流在**定平之后**。所以让 `G_attack` 的可得性决定平局臂参不参战，等于让一个
「只影响定平后选高平还是低平」的字段去否决方向。

| 情形 | `predicted_direction` | `draw_sub_pool` | `likely_matrix` | `degraded` |
|---|---|---|---|---|
| 保护项齐 + 分流齐 | 按比较（可能平） | 整组二元组 | 市热/市短 | False |
| 保护项齐 + 分流缺（如 λ 缺） | **按比较（可能平）** | `None` | `未定` | True |
| 保护项缺（α/τ/β/B 缺） | 由胜/负两臂定 | — | — | True |
| 零信息 | `未定` | `None` | `未定` | True |

### 二、λ 的可得性**不得**改变方向

同一组三向指标与分组矩阵，只改 λ，方向必须逐场相同。改前（闸门含分流项）
实盘口径 188/857 = 21.94% 会翻转；改后应为 0。

### 三、标定不出 → 显式不可判定

用户 2026-12-11 第 5 条把五参数改为本场标定。标不出（缺项、退化）时必须
`available=False` + 点名，**不许**用任何默认值把平局臂硬拉进来。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3

#: 一组「平局臂能赢」的输入：胜/负两臂的偏离度完全相等（这两轴分不出先后），
#: 平向偏离度居中最稳且两组都有项 → 平局臂得分最高。
#: 平向四个比分的 `|Δ|` 必须**不全相等**：γ1/γ2 的换算单位是本场平向折价率
#: 分布的离散度，全相等时它退化为 0、分流标不出（那是另一条分支）。
_METRICS = {
    '胜': {'signed_diff': -3.0, 'deviation': 3.0, 'abs_deltas': [2.0, 3.0, 4.0]},
    '平': {'signed_diff': -1.0, 'deviation': 4.0, 'abs_deltas': [1.0, 3.0, 5.0, 7.0]},
    '负': {'signed_diff': -3.0, 'deviation': 3.0, 'abs_deltas': [2.0, 3.0, 4.0]},
}
_SHORT = {'胜': ['3-1', '4-0'], '平': ['0-0', '1-1'], '负': ['0-1']}
_HOT = {'胜': ['1-0'], '平': ['2-2', '3-3'], '负': ['1-2', '1-3']}


def _run(lam_home=None, lam_away=None, metrics=None, short=None, hot=None):
    return v3.identify_direction_and_matrix(
        dir_metrics=metrics if metrics is not None else _METRICS,
        short_matrix=short if short is not None else _SHORT,
        hot_matrix=hot if hot is not None else _HOT,
        lam_home=lam_home, lam_away=lam_away,
    )


# --------------------------------------------------------------------------- #
# 一、方向不受 λ 影响
# --------------------------------------------------------------------------- #
def test_the_draw_arm_can_win_this_match() -> None:
    """前置：这组输入平局臂确实能赢（否则下面几条都是空断言）。"""
    assert _run(2.6, 2.4).predicted_direction == '平'


def test_missing_lambda_still_decides_the_direction() -> None:
    """λ 缺失时方向照出（该场判「平」），不因分流算不出而退回胜/负。"""
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '平', (
        f'λ 缺失时判了 {res.predicted_direction!r}；方向由同向和 + 均差/偏离度定，'
        'λ 只影响定平后的分流，不该改变方向'
    )


@pytest.mark.parametrize('lam_home,lam_away', [
    (None, None), (2.6, 2.4), (0.0, 0.0), (9.9, 0.1),
])
def test_lambda_availability_never_flips_the_direction(lam_home, lam_away) -> None:
    """**核心断言**：同输入只改 λ，方向必须相同。"""
    res = _run(lam_home=lam_home, lam_away=lam_away)
    assert res.predicted_direction == '平', (lam_home, lam_away, res.predicted_direction)


def test_zero_info_still_short_circuits_regardless_of_lambda() -> None:
    """零信息短路优先于一切：三向全 0 / 全 0.0 时，λ 有没有值都判未定。"""
    metrics = {d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 0}
               for d in v3.DIRECTIONS}
    empty = {d: [] for d in v3.DIRECTIONS}
    for lam_h, lam_a in ((None, None), (2.6, 2.6), (5.2, 2.6)):
        res = _run(lam_home=lam_h, lam_away=lam_a, metrics=metrics,
                   short=empty, hot=empty)
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (lam_h, res.predicted_direction)
        assert res.degraded is True
        assert res.direction_assessments == {}


# --------------------------------------------------------------------------- #
# 二、分流缺 ≠ 方向缺：给不出池就如实说，不推翻方向
# --------------------------------------------------------------------------- #
def test_draw_verdict_without_split_gives_no_pool_and_says_why() -> None:
    """判「平」但分流标不出 → `draw_sub_pool=None` + `likely_matrix=未定` + degraded。

    方向是定得的，只是给不出比分池。`missing` 必须点名缺的是 `G_attack`。
    """
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '平'
    assert res.draw_sub_pool is None, res.draw_sub_pool
    assert res.likely_matrix == '未定', res.likely_matrix
    assert res.degraded is True
    assert 'G_attack' in ' '.join(res.missing or []), res.missing


def test_draw_verdict_with_split_gives_the_two_item_group() -> None:
    """λ 给足 → 分流可算 → 必须给出**整组二元组**，且不再标 degraded。"""
    res = _run(lam_home=2.6, lam_away=2.4)
    assert res.predicted_direction == '平'
    assert res.degraded is False, res.missing
    assert res.draw_sub_pool in (['0-0', '1-1'], ['2-2', '3-3']), res.draw_sub_pool
    assert len(res.draw_sub_pool) == 2
    assert res.likely_matrix in ('市热', '市短'), res.likely_matrix


@pytest.mark.parametrize('lam_home,lam_away,expect_pool', [
    (2.6, 2.4, True),
    (None, None, False),
    (0.0, 0.0, False),
])
def test_split_availability_tracks_lambda_only(lam_home, lam_away, expect_pool) -> None:
    """分流的可用性跟着 λ 走，但**不**反过来影响方向。"""
    res = _run(lam_home=lam_home, lam_away=lam_away)
    assert (res.draw_sub_pool is not None) is expect_pool, res.draw_sub_pool
    assert res.predicted_direction == '平', res.predicted_direction


# --------------------------------------------------------------------------- #
# 三、保护项缺席：平局臂退出比较，方向不被整场废掉
# --------------------------------------------------------------------------- #
#: 平向两组都空、胜/负有项且**不并列**（胜向偏离度远高于负向）。
_NO_DRAW_METRICS = {
    '胜': {'signed_diff': -5.0, 'deviation': 5.0, 'abs_deltas': [5.0, 5.0, 5.0]},
    '平': {'signed_diff': 0.0, 'deviation': 0.0, 'abs_deltas': [0.0, 0.0]},
    '负': {'signed_diff': -1.0, 'deviation': 1.0, 'abs_deltas': [1.0, 1.0]},
}
_NO_DRAW_SHORT = {'胜': ['3-1'], '平': [], '负': ['0-1']}
_NO_DRAW_HOT = {'胜': ['1-0'], '平': [], '负': ['1-2']}


def test_zero_priced_draw_scores_only_disables_the_draw_arm() -> None:
    """`N_draw = 0`（平向零个有价比分）→ 平局臂算不出，方向仍由胜/负定。"""
    res = _run(lam_home=2.6, lam_away=2.4, metrics=_NO_DRAW_METRICS,
               short=_NO_DRAW_SHORT, hot=_NO_DRAW_HOT)
    assert res.predicted_direction in v3.DIRECTIONS, res.predicted_direction
    assert res.predicted_direction != '平', '平局臂算不出却判了平'
    assert res.degraded is True
    assert res.draw_sub_pool is None


def test_protection_missing_names_the_draw_arm_reason() -> None:
    """保护项缺时的 `missing` 要点名成因，不合并成一句笼统话。"""
    res = _run(lam_home=2.6, lam_away=2.4, metrics=_NO_DRAW_METRICS,
               short=_NO_DRAW_SHORT, hot=_NO_DRAW_HOT)
    assert res.degraded is True
    assert res.missing, '保护项缺却没写 missing'
    assert any('N_draw' in str(m) for m in res.missing), res.missing


def test_uncalibratable_params_never_pull_the_draw_arm_in() -> None:
    """平局这一臂在标定不齐时必须退出比较，且 `missing` 逐项点名。

    构造：平向两组都空 → `N_draw = 0`，α 的项数比无定义 → C_draw 不可算 →
    平局臂整条退出。**不许**把 α 换成任何默认值把它硬拉进来。

    Revert tested：给 `calibrate_draw_params` 的 α 分支加回固定值
    （`alpha = 0.35`）→ 本条红（`calc['available']` 变 True，missing 不再点名）。
    """
    res = _run(lam_home=2.6, lam_away=2.4, metrics=_NO_DRAW_METRICS,
               short=_NO_DRAW_SHORT, hot=_NO_DRAW_HOT)
    calc = res.hints['draw_protection']
    assert calc['available'] is False, calc
    assert calc['split_available'] is False, calc
    assert calc['missing'], calc
    assert any('N_draw' in str(m) for m in calc['missing']), calc['missing']
    assert calc['params']['alpha'] is None, calc['params']
    assert res.predicted_direction != '平', '标定不齐却判了平'
    assert res.degraded is True
