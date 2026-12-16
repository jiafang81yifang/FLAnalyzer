"""平局「这一臂」的准入守卫：参战只看保护项，不看分流项。

## 这个文件钉的三件事

### 一、方向由三向标定得分定，受保护得分不改方向

`G_attack` 只进定平之后的分流。λ 缺了只影响比分池，不改已经定下的方向。

| 情形 | `predicted_direction` | `draw_sub_pool` | `likely_matrix` | `degraded` |
|---|---|---|---|---|
| 胜/负分出高低 | 较高的一侧 | `None` | 市热/市短 | 侧别给不出才是 True |
| 胜/负并列 | `未定` | `None` | `未定` | True |
| 保护项缺 | 仍是胜/负里较高的一侧 | `None` | 按该方向 | 不因保护项缺而降级 |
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
    """受保护得分可以更高，方向仍是胜/负里较高的一侧。"""
    res = _run(2.6, 2.4)
    assert res.predicted_direction == '负', res.direction_reason
    prot = res.hints['draw_protection']['protected']['s_draw_prot']
    competing = max(
        res.direction_assessments['胜']['score_for_direction'],
        res.direction_assessments['负']['score_for_direction'],
    )
    assert prot > competing
    assert '超过' not in res.direction_reason
    assert '未超过' not in res.direction_reason


def test_missing_lambda_still_decides_the_direction() -> None:
    """λ 缺失不改方向，也不把方向改成平。"""
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '负', res.direction_reason
    assert res.draw_sub_pool is None


@pytest.mark.parametrize('lam_home,lam_away', [
    (None, None), (2.6, 2.4), (0.0, 0.0), (9.9, 0.1),
])
def test_lambda_availability_never_flips_the_direction(lam_home, lam_away) -> None:
    """**核心断言**：同输入只改 λ，方向必须相同。"""
    res = _run(lam_home=lam_home, lam_away=lam_away)
    assert res.predicted_direction == '负', (lam_home, lam_away, res.predicted_direction)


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
    """λ 缺失时方向仍是负，不把分流缺项写成方向结论。"""
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction == '负'
    assert res.draw_sub_pool is None, res.draw_sub_pool
    assert res.likely_matrix == '市热', res.likely_matrix
    assert res.degraded is False
    assert not any('G_attack' in str(m) for m in (res.missing or [])), res.missing


def test_draw_verdict_with_split_gives_the_two_item_group() -> None:
    """λ 给足也不因分流把方向改成平，比分池不按平局二元组给出。"""
    res = _run(lam_home=2.6, lam_away=2.4)
    assert res.predicted_direction == '负'
    assert res.degraded is False, res.missing
    assert res.draw_sub_pool is None
    assert res.likely_matrix == '市热', res.likely_matrix


@pytest.mark.parametrize('lam_home,lam_away,expect_pool', [
    (2.6, 2.4, True),
    (None, None, False),
    (0.0, 0.0, False),
])
def test_split_availability_tracks_lambda_only(lam_home, lam_away, expect_pool) -> None:
    """分流读数仍跟着 λ 走，但不改方向，也不给出平局比分池。"""
    res = _run(lam_home=lam_home, lam_away=lam_away)
    split = (res.hints['draw_protection'].get('split') or {})
    assert bool(split.get('available')) is expect_pool, split
    assert res.draw_sub_pool is None, res.draw_sub_pool
    assert res.predicted_direction == '负', res.predicted_direction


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
    """`N_draw = 0` 时受保护得分不可算，方向仍是标定得分最高者，不因此改判。"""
    res = _run(lam_home=2.6, lam_away=2.4, metrics=_NO_DRAW_METRICS,
               short=_NO_DRAW_SHORT, hot=_NO_DRAW_HOT)
    assert res.predicted_direction == '胜', res.predicted_direction
    assert '超过' not in res.direction_reason
    assert res.degraded is False
    assert res.draw_sub_pool is None


def test_protection_missing_names_the_draw_arm_reason() -> None:
    """保护项缺时，缺项写在保护读数上，不写进方向结论。"""
    res = _run(lam_home=2.6, lam_away=2.4, metrics=_NO_DRAW_METRICS,
               short=_NO_DRAW_SHORT, hot=_NO_DRAW_HOT)
    calc = res.hints['draw_protection']
    assert calc['available'] is False
    assert any('N_draw' in str(m) for m in calc['missing']), calc['missing']
    assert not any('N_draw' in str(m) for m in (res.missing or []))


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
    assert res.predicted_direction == '胜', '标定不齐却改了方向'
    assert res.degraded is False
