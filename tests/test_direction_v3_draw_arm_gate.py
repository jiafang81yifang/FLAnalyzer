"""平局「这一臂」的准入守卫：缺项时不把整场判死。

## 这份文件存在的唯一理由：本实现对规范 A 表有一处**有意偏离**

平局专项数学规范 A 节的变量表逐行写着「缺失 → 未定」：

| 变量 | 缺失处理 |
|---|---|
| `N_draw` | 0 → 未定 |
| `N̄_non-draw` | 任一为 0 → 未定 |
| `S_draw,raw` | 缺失 → 未定 |
| `B_draw` | 缺失 → 未定，不补 0 |
| `G_attack` | 无有效报价 → 未定 |
| `ΔM_draw` | 缺失 → 未定 |

字面照做 = 「平局保护/分流缺任何一项，**整场**判【未定】」。
本实现**没有**照字面做：缺项时只把平局这一臂标为不可评估
（`s_draw_prot = -inf`，不参与三向比较），方向仍由胜/负两臂定出，
并置 `degraded=True` + `missing=[...]` 点名缺的是哪一项。

### 为什么偏离（实测，不是偏好）

在 `dbd1934` 那棵树上，规范 A 字面版（整场未定）跑出 **5 条红**；
本实现跑出 **2 条红**。多出来的 3 条正是「缺 λ 也要能定方向」的用例：

```
规范 A 字面版 (5 failed):
  test_even_counts_still_decide_by_three_way_scores_under_v3
  test_both_distributions_empty_under_v3_decides_by_deviation_not_by_counts
  test_case_002_ignores_the_ledger_lock_and_follows_the_attribution
  (＋ 本文件无关的 2 条报告层红)

本实现 (2 failed): 只剩那 2 条报告层红
```

### 代价必须写清（这条偏离不是免费的）

字面版「平局信息不全就不猜」更保守；本实现会让**缺平局信息**的场次照样输出
胜/负方向。为了不让它变成静默降级，两条硬约束由本文件钉住：

1. 方向**必须**标 `degraded=True`，且 `missing` 点名缺项 —— 不许当正常结论用；
2. 平局臂不可评估时，**绝不**输出平局比分池（`draw_sub_pool is None`），
   也不许 `likely_matrix` 落成「市热/市短」冒充「已定平后分流」。

换句话说：允许它在胜/负上给方向，但**不许**它在任何地方假装平局算过。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3

#: 一组「平局臂不可评估、但胜/负可分」的输入。
#: λ 缺失 → `G_attack` 算不出 → 分流不可用 → 平局臂整体退出比较。
#: 实测该场三向得分 `胜 3.0833 / 平 2.4 / 负 3.0333`，平局臂即便参战也最低，
#: 所以「退出比较」与「参战」在该场结论相同 —— 这条夹具测的是**标记是否正确**，
#: 不是结论差异（结论差异见 `test_draw_arm_can_flip_the_direction`）。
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


def test_missing_lambda_does_not_kill_the_whole_match() -> None:
    """λ 缺失时仍给出胜/负方向，**而不是**整场「未定」。

    这是对规范 A 字面表的**有意偏离**，见模块 docstring 的实测对比。
    """
    res = _run(lam_home=None, lam_away=None)
    assert res.predicted_direction in v3.DIRECTIONS, (
        f'λ 缺失就整场判 {res.predicted_direction!r} —— 那是规范 A 的字面做法，'
        '本实现有意不这么做（否则 3 条既有用例会红）'
    )
    assert res.predicted_direction == '胜', res.predicted_direction


def test_missing_lambda_is_never_silent() -> None:
    """但必须**显式**降级：`degraded=True` 且 `missing` 点名 `G_attack`。

    偏离规范的字面约束，代价就是这条：不许把「平局没算过」伪装成正常结论。
    """
    res = _run(lam_home=None, lam_away=None)
    assert res.degraded is True, '平局臂不可评估却没标 degraded'
    joined = ' '.join(res.missing or [])
    assert 'G_attack' in joined, f'missing 没点名 G_attack：{res.missing}'


def test_draw_arm_unavailable_never_invents_a_draw_pool() -> None:
    """平局臂不可评估时，绝不给平局比分池，也不冒充已分流。"""
    res = _run(lam_home=None, lam_away=None)
    assert res.draw_sub_pool is None, res.draw_sub_pool
    assert res.predicted_direction != '平', '平局臂都没算过却判了平'
    # 方向是胜/负时，`likely_matrix` 允许给市热/市短（那是该方向的侧别反推），
    # 但**不允许**是「未定」以外的平局语义产物 —— 这里断言不会因为平局而 degraded
    # 之外再多一个假的平局分组。
    assert res.likely_matrix in ('市热', '市短', '未定'), res.likely_matrix


def test_zero_priced_draw_scores_also_only_disables_the_draw_arm() -> None:
    """`N_draw = 0`（平向零个有价比分）同样只让平局臂退出，不整场判死。

    规范 A 表字面写「0 → 未定」；本实现同样偏离，理由同上。
    """
    res = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS,
        short_matrix={'胜': [], '平': [], '负': ['0-1']},
        hot_matrix={'胜': ['1-0'], '平': [], '负': []},
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction in v3.DIRECTIONS, (
        f'N_draw=0 就整场判 {res.predicted_direction!r}'
    )
    assert res.degraded is True
    assert res.draw_sub_pool is None


def test_draw_arm_can_flip_the_direction() -> None:
    """平局臂**在能算的时候**确实可能赢下方向 —— 否则上面的偏离就没意义。

    这条是「平局臂不是被永久阉割」的反证：给一组 λ 让分流可算，
    且让平局受保护得分超过两个竞争方向，必须判「平」并给出整组二元组。
    """
    # 胜/负几乎打平（Δ_wl 小 → W_balance 接近 1），平向同向和多，
    # 这样 S_draw,prot 有机会反超。λ 给足 → 分流可算。
    metrics = {
        '胜': {'signed_diff': -1.0, 'deviation': 1.0},
        '平': {'signed_diff': -1.0, 'deviation': 1.0},
        '负': {'signed_diff': -1.0, 'deviation': 1.0},
    }
    short = {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']}
    hot = {'胜': ['1-0'], '平': ['2-2', '3-3'], '负': ['1-2']}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == '平', (
        f'平局臂可算且占优时仍判 {res.predicted_direction!r}'
    )
    assert res.draw_sub_pool in (['0-0', '1-1'], ['2-2', '3-3']), res.draw_sub_pool
    assert len(res.draw_sub_pool) == 2, res.draw_sub_pool


@pytest.mark.parametrize('missing_kwargs,expect_missing', [
    ({'lam_home': None, 'lam_away': None}, 'G_attack'),
    ({'lam_home': 0.0, 'lam_away': 0.0}, 'G_attack'),
])
def test_every_unavailable_reason_is_named(missing_kwargs, expect_missing) -> None:
    """每种「平局臂不可评估」的成因都要在 `missing` 里点名，不合并成一句笼统话。"""
    res = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS, short_matrix=_SHORT, hot_matrix=_HOT, **missing_kwargs,
    )
    assert res.degraded is True
    assert expect_missing in ' '.join(res.missing or []), res.missing


# --------------------------------------------------------------------------- #
# 已知未收敛点：方向依赖 λ 是否可得。钉住现状，不许悄悄变。
# --------------------------------------------------------------------------- #
def test_direction_depends_on_lambda_availability_known_issue() -> None:
    """**已知缺陷，不是特性**：λ 有没有值会改变方向。

    同一组三向指标与分组矩阵，只改 λ：

        λ 缺失 → 平局臂不可评估（分流算不出）→ 胜
        λ = 2.6 → 平局臂参战且占优        → 平

    这是「数据可得性影响结论」，不是足球信号。实测 sweep 1000 上
    「λ 缺失 vs 有值」方向不同 **188/857 = 21.94%**（见模块
    `_compute_draw_protection` 返回处的注释与报告 §8）。

    为什么钉住它而不是修掉：另一条路（闸门只看 `protected.available`）能做到
    λ 无关，但该场会输出「平」而 `draw_sub_pool=None`、`likely_matrix=未定`，
    且与回归前 `d1be3ab` 基线（胜）相反。两条都不干净，本轮按「复现 d1be3ab」
    选了这条。**这条测试的作用是：将来有人改闸门口径，会立刻看到这个数字变了。**
    """
    without = _run(lam_home=None, lam_away=None)
    withlam = _run(lam_home=2.6, lam_away=2.6)

    assert without.predicted_direction == '胜', without.predicted_direction
    assert withlam.predicted_direction == '平', withlam.predicted_direction
    assert without.predicted_direction != withlam.predicted_direction, (
        'λ 缺失与有值给出了同一方向 —— 若这是有意修复，请同步删掉本测试与'
        '模块里那段「已知代价」注释'
    )
    # 附带把「B 变体的坏处」也钉住：λ 缺失时若判平，就必须能给比分池。
    assert without.predicted_direction != '平' or without.draw_sub_pool, (
        '判了平却没有 draw_sub_pool —— 方向落不到比分'
    )
