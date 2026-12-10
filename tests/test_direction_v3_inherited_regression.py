"""已继承的已知缺陷：v3 平向得分比 dbd1934 的测试期望少 `1.2 / 0.4`。

## 这条文件的用途

本轮任务是**只搬不改**：把 `dbd1934` 的 `score_direction_v3.py` 原样提取成独立
模块。那个版本本身就带着一处回归 —— 独立测量方在同一 SHA 上跑全量 pytest 得到
`7 failed / 3852 passed`，其中 5 条是 v3 平向得分变小：

    {'平': 1.0} != {'平': 1.4}      ← combined_sum=1，dev_delta<0
    {'平': 0.0} != {'平': 0.4}      ← combined_sum=0，dev_delta<0
    report 里找不到 'v3 三向得分 胜/平/负 = +0.3033／+0.4000／+4.1812'
    report 里找不到 '+2.6395／+1.4000／+6.9026'

胜/负两向**逐位相符**，只有平向少了常量。回归区间定位在
`d1be3ab..007d0c8`：那个提交里 `score_direction_v3.py` 改了 603 行、测试一行未动。

## 这里为什么是 `xfail(strict=True)`

这几条断言**故意写成会红的形状**，用 `xfail(strict=True)` 挂起：

* 现在：模块复现缺陷 → 断言按预期失败 → XPASS 不发生 → 套件是绿的，
  但这条记录把「缺陷已知、已接受、待单独一轮修」写进了可执行的代码；
* 将来修好那一刻：断言开始成立 → 变成 XPASS → `strict=True` 让它**立刻红**，
  逼修复者把这条记录改成正常的守卫（而不是留一条永远绿的空声明）。

不用 `skip` 的原因：skip 不会随模块行为变化而改变，修好了也看不出来。
不用「反过来断言现在的值」的原因：那会把缺陷写成规格，下次没人敢改。

## 不许在这里做的事

* 不改 `score_direction_v3.py` 去把 1.2/0.4 加回来 —— 那对常量是按用户
  2026-12-10 的平局专项数学规范**整条取代**的（`β·W_balance` + 连续 `B_draw`），
  加回去等于撤销那条规范，是另一个方向的问题；
* 不改 `dbd1934` 的断言去迁就现状 —— 那是把红改成绿，不是修好。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3

#: 被取代的常量：`_build_direction_profile` 的平局分支曾按 `dev_delta` 的符号加
#: `1.2` 或 `0.4`。用户 2026-12-10 的平局专项数学规范第 5 条把这对常量整条删除，
#: 换成连续的 `β·W_balance` + `B_draw`。**这就是本轮继承的缺口**：
#: 规范换掉了它们，但 `dbd1934` 的报告层测试仍按旧值断言。
LEGACY_DRAW_BONUS_WHEN_DEV_ABOVE_MEAN = 1.2
LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN = 0.4


def _draw_raw_score(*, combined: int, dev_delta_above_mean: bool) -> float:
    """造一场平向 `combined_sum` 给定的输入，取 `S_draw,raw`。

    `avg_deviation` 通过「三向平均」这一层无法直接指定，所以直接调
    `_build_direction_profile`：它是 `S_draw,raw` 的唯一产出点，也是回归的落点。
    `dev_delta = deviation − avg_deviation`，靠两个参数的差控制符号。
    """
    deviation = 10.0 if dev_delta_above_mean else 0.0
    avg_deviation = 0.0 if dev_delta_above_mean else 10.0
    _profile, score = v3._build_direction_profile(
        direction='平',
        short_cnt=combined,
        hot_cnt=0,
        signed_diff=0.0,
        deviation=deviation,
        avg_deviation=avg_deviation,
    )
    return score


def test_draw_raw_score_carries_no_constant_term_at_all() -> None:
    """规格（用户 2026-12-10 平局专项数学规范第 3 条）：`S_draw,raw = 同向数量之和`。

    这条**现在就是绿的**，钉住「模块自身的平局基础分没有常量项」。它与下面两条
    `xfail` 不矛盾：那两条测的是「旧报告层期望的常量还在不在」，这条测的是
    「新规范要求的形状对不对」。
    """
    for combined in (0, 1, 5, 13):
        for above in (True, False):
            score = _draw_raw_score(combined=combined, dev_delta_above_mean=above)
            assert score == float(combined), (
                f'combined={combined} above_mean={above}: '
                f'S_draw,raw={score} 不是同向和 {float(combined)}'
            )


@pytest.mark.xfail(
    strict=True,
    reason=(
        '已继承的已知缺陷（dbd1934 的回归 d1be3ab..007d0c8）：'
        '平向得分比旧报告层期望少 0.4；修复安排在单独一轮，不在本次提取里'
    ),
)
def test_inherited_regression_dev_below_mean_draw_score_is_short_by_0_4() -> None:
    """旧期望：`combined=1, dev_delta<0` 时平向得分应为 `1.4`，实际 `1.0`。

    对应独立测量方日志里的 `{'平': 1.0} != {'平': 1.4}`。
    """
    actual = _draw_raw_score(combined=1, dev_delta_above_mean=False)
    expected_legacy = 1.0 + LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN
    assert actual == expected_legacy, (
        f'平向得分 {actual} ≠ 旧期望 {expected_legacy}（差 '
        f'{expected_legacy - actual:+.1f}）'
    )


@pytest.mark.xfail(
    strict=True,
    reason=(
        '已继承的已知缺陷（dbd1934 的回归 d1be3ab..007d0c8）：'
        '平向得分比旧报告层期望少 0.4；修复安排在单独一轮，不在本次提取里'
    ),
)
def test_inherited_regression_empty_draw_branch_is_short_by_0_4() -> None:
    """旧期望：`combined=0, dev_delta<0` 时平向得分应为 `0.4`，实际 `0.0`。

    对应日志里的 `{'平': 0.0} != {'平': 0.4}`。这一条更能说明「整个保护贡献
    消失」而不是「数值偏移」：`0.4 → 0.0` 是常量项被整条拔掉的结果。
    """
    actual = _draw_raw_score(combined=0, dev_delta_above_mean=False)
    expected_legacy = 0.0 + LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN
    assert actual == expected_legacy, (
        f'平向得分 {actual} ≠ 旧期望 {expected_legacy}（差 '
        f'{expected_legacy - actual:+.1f}）'
    )


@pytest.mark.xfail(
    strict=True,
    reason=(
        '已继承的已知缺陷（dbd1934 的回归 d1be3ab..007d0c8）：'
        '平向得分比旧报告层期望少 1.2；修复安排在单独一轮，不在本次提取里'
    ),
)
def test_inherited_regression_dev_above_mean_draw_score_is_short_by_1_2() -> None:
    """旧期望：`combined=1, dev_delta>=0` 时平向得分应为 `2.2`，实际 `1.0`。

    日志里没有直接给出这一档，但它是同一对常量（`1.2 / 0.4`）的另一半，
    同一处删除造成；写出来是为了「根因覆盖全部分支」，不是为了凑数。
    """
    actual = _draw_raw_score(combined=1, dev_delta_above_mean=True)
    expected_legacy = 1.0 + LEGACY_DRAW_BONUS_WHEN_DEV_ABOVE_MEAN
    assert actual == expected_legacy, (
        f'平向得分 {actual} ≠ 旧期望 {expected_legacy}（差 '
        f'{expected_legacy - actual:+.1f}）'
    )


def test_win_and_loss_scores_are_unaffected_by_the_regression() -> None:
    """胜/负两向**逐位相符**（测量方日志如此），这也是回归只落在平向的证据。

    这条是上面三条 `xfail` 的对照组：如果哪天胜/负也变了，说明不是同一个缺口，
    那么「已继承缺陷」这句描述就错了，必须重新定位而不是继续挂 xfail。
    """
    win = v3._build_direction_profile(
        direction='胜', short_cnt=2, hot_cnt=3, signed_diff=-1.0,
        deviation=1.0, avg_deviation=2.0,
    )
    loss = v3._build_direction_profile(
        direction='负', short_cnt=2, hot_cnt=3, signed_diff=-1.0,
        deviation=1.0, avg_deviation=2.0,
    )
    # 公式：combined*1.0 + dev_delta*0.35 + (hot-short)*0.15
    expected = round(5 * 1.0 + (1.0 - 2.0) * 0.35 + (3 - 2) * 0.15, 4)
    assert win[1] == expected, (win[1], expected)
    assert loss[1] == expected, (loss[1], expected)
