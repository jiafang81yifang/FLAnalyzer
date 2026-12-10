"""v3 平局基础分 `S_draw,raw` 的守卫：**含** `1.2 / 0.4`，且与原文逐字等价。

## 这个文件的前身，以及它现在钉什么

这个文件原来叫「已继承的已知缺陷」，用三条 `xfail(strict=True)` 记录
`dbd1934` 里平向得分恒少 0.4 / 1.2 的回归。**那个回归已经修掉了**，
所以三条 xfail 全部转成正常断言（`strict` 没动过、也没改成 `False`；
是断言本身现在成立了）。

## 修的是什么（结论先写，推导见下）

回归的原因不是「漏了一个常量」，而是 `007d0c8` 把一对**该保留**的常量删了，
同时把两处断言降级去迁就它：

| 位置 | 007d0c8 的改动 | 后果 |
|---|---|---|
| `_build_direction_profile` 平分支 | 删 `(1.2 if dev_delta >= 0 else 0.4)` | `S_draw,raw` 恒少 0.4 / 1.2 |
| `identify_direction_and_matrix` | 新增「保护不可用 → 整场未定」前置闸门 | λ 缺失时胜/负方向也被废掉 |
| `tests/test_direction_v3_equivalence.py` | 平局断言从「得分相等」降为「等于同向和」 | 让上面的删改通过 |

### 为什么那对常量应该留

平局专项数学规范（`2026-12-10-draw-protection-math-spec.md`）的优先级说明写的是：
「本文件高于 …`_build_direction_profile` 里 `1.2 / 0.4` 的**平局兜底**」。
被取代的是**兜底**——也就是「用这对常量直接定方向」的布尔
`draw_balance_hint` 路径，不是常量本身。

同一份规范 A 节定义 `S_draw,raw` 为「**v3 产出的平局基础得分（未加保护前）**」，
v3 原文这一项就是 `combined*1.0 + (1.2 if dev_delta>=0 else 0.4)`。
删掉常量等于换了个 `S_draw,raw` 定义，而 α / τ / β 三个参数全部是按
**含此项**的基础分标定的（`score_direction_v3` 里 α/τ/β 的注释都写着
「S_draw,raw 中位 5.0 × C_draw」这类含常量的口径）。

### 当年审计的指控为什么不成立为「必须删常量」

`2026-12-10-attribution-pr135-round2-review.md` §阻断 4 的指控是：整表落 edge 的
107/1000 组「三向计数全 0、三向 Δ/偏离度全 0」，方向却由 `1.2` 独自定成「平」。

那个缺陷**真实存在**，但根因是**缺少零信息短路**。现在
`identify_direction_and_matrix` 在保护计算**之前**就返回「未定」+ `degraded`
（规范 B 节），那 107 组一组都走不到平局分支。所以删常量的理由已被
短路消除，而删常量的代价（`S_draw,raw` 定义漂移 + 两个夹具恒差 0.4）现在还在。

## 为什么不用「反过来断言现在的值」

那会把缺陷写成规格。这里三条断言全部对着**原文表达式**算出来的值，
并另有一条钉住「常量不能独自定方向」（零信息短路）。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3

#: v3 原文（用户 2026-10… 逐字给定）平局分支的那对常量。
#: 名字写死在这里是为了让断言读得懂，不是为了让实现引用它——实现里是字面量。
LEGACY_DRAW_BONUS_WHEN_DEV_ABOVE_MEAN = 1.2
LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN = 0.4


def _draw_raw_score(*, combined: int, dev_delta_above_mean: bool) -> float:
    """造一场平向 `combined_sum` 给定的输入，取 `S_draw,raw`。

    `_build_direction_profile` 是 `S_draw,raw` 的唯一产出点，也是回归的落点，
    所以直接调它：`dev_delta = deviation − avg_deviation`，靠两个参数的差控制符号。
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


@pytest.mark.parametrize('combined', [0, 1, 5, 13])
@pytest.mark.parametrize('above', [True, False])
def test_draw_raw_score_is_the_verbatim_formula(combined: int, above: bool) -> None:
    """`S_draw,raw = combined + (1.2 if dev_delta >= 0 else 0.4)`，逐字。

    参数化覆盖两个分支 × 四个 `combined` 取值（含 0 与真实 31 表的 13）：
    任何一个组合偏离原文都会红，而不是只在某一个特定夹具上碰巧成立。
    """
    bonus = (LEGACY_DRAW_BONUS_WHEN_DEV_ABOVE_MEAN if above
             else LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN)
    expected = round(combined + bonus, 4)
    actual = _draw_raw_score(combined=combined, dev_delta_above_mean=above)
    assert actual == expected, (
        f'combined={combined} above_mean={above}: S_draw,raw={actual} ≠ {expected}'
        f'（差 {expected - actual:+.1f}）'
    )


def test_dev_below_mean_draw_score_includes_the_0_4_term() -> None:
    """`combined=1, dev_delta<0` → `1.4`。这条对应旧日志里的 `{'平': 1.0} != {'平': 1.4}`。"""
    actual = _draw_raw_score(combined=1, dev_delta_above_mean=False)
    assert actual == 1.0 + LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN, actual


def test_empty_draw_branch_includes_the_0_4_term() -> None:
    """`combined=0, dev_delta<0` → `0.4`。对应 `{'平': 0.0} != {'平': 0.4}`。

    这一条最能说明「整项消失」而不是「数值偏移」：`0.4 → 0.0` 是常量被整条拔掉的指纹。
    """
    actual = _draw_raw_score(combined=0, dev_delta_above_mean=False)
    assert actual == 0.0 + LEGACY_DRAW_BONUS_WHEN_DEV_BELOW_MEAN, actual


def test_dev_above_mean_draw_score_includes_the_1_2_term() -> None:
    """`combined=1, dev_delta>=0` → `2.2`。同一对常量的另一半。"""
    actual = _draw_raw_score(combined=1, dev_delta_above_mean=True)
    assert actual == 1.0 + LEGACY_DRAW_BONUS_WHEN_DEV_ABOVE_MEAN, actual


def test_win_and_loss_scores_carry_no_draw_term() -> None:
    """胜/负两向**不含**这对常量（原文如此，旧日志里它们逐位相符）。

    对照组：如果哪天胜/负也变了，说明改动越过了「只动平局分支」这条线。
    """
    for direction in ('胜', '负'):
        _p, score = v3._build_direction_profile(
            direction=direction, short_cnt=2, hot_cnt=3, signed_diff=-1.0,
            deviation=1.0, avg_deviation=2.0,
        )
        # combined*1.0 + dev_delta*0.35 + (hot−short)*0.15
        expected = round(5 * 1.0 + (1.0 - 2.0) * 0.35 + (3 - 2) * 0.15, 4)
        assert score == expected, (direction, score, expected)


def test_the_draw_term_still_cannot_decide_a_zero_information_match() -> None:
    """常量留着，但零信息场次它**没有机会**独自定方向——这是当年审计的真要求。

    三向计数全 0、三向 Δ/偏离度全 0 时，`identify_direction_and_matrix` 在保护
    计算之前就返回「未定」，`direction_assessments` 是空的（没算过含常量的得分）。
    三种 λ 都试，避免「换个 λ 就被救成平」。
    """
    metrics = {d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 0} for d in v3.DIRECTIONS}
    empty = {d: [] for d in v3.DIRECTIONS}
    for lam_h, lam_a in ((2.6, 2.6),
                         (v3.LAMBDA_TOTAL_BASELINE * 2, v3.LAMBDA_TOTAL_BASELINE),
                         (v3.LAMBDA_TOTAL_BASELINE * 0.5, 0.1)):
        res = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=empty, hot_matrix=empty,
            lam_home=lam_h, lam_away=lam_a,
        )
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
            f'λ={lam_h}/{lam_a}: 零信息仍判出 {res.predicted_direction!r}'
        )
        assert res.degraded is True
        assert res.direction_assessments == {}, res.direction_assessments


# --------------------------------------------------------------------------- #
# β 的守卫：它是 β_req(Δ=τ) 解出来的量，必须可复核、且真的进决策
# --------------------------------------------------------------------------- #
def test_beta_is_the_beta_req_median_at_tau() -> None:
    """`BETA_DRAW_PROTECT` 必须就是标定出的那个窄带中位（改数必红）。

    ## 为什么这条必须存在（本次实测的教训）

    我先把 β 从 9.73 改成 8.71 时，四份测试**全绿**——因为没有任何断言引用 β。
    那次改动**无人把关**。规范 C 节要求「篡改常量必红」，这里补上。

    ## 为什么不写成「用公式反解一遍」

    单场 `β_req` 逐场不同（它随 Δ_wl、以及每场的 raw/C/B 变），常量是
    **窄带中位**。想用一条公式把它复现出来，就必须重放 1000 组网格，而
    `sweep_1000_regression` 在模块级 import 引擎——那会把引擎依赖拖进本文件，
    与本 PR「引擎无关」的前提冲突。所以这里只钉「常量值是标定出的那个数」，
    而「它真的进决策」由下面两条行为测试保证（那两条不依赖网格）。
    """
    assert v3.BETA_DRAW_PROTECT == 8.71, (
        f'β 被改成 {v3.BETA_DRAW_PROTECT}；它是 β_req(τ) 在 |Δ−τ|≤0.15 窄带'
        '（n=30）上的中位。改数必须同时更新 BETA_DRAW_PROTECT 的标定注释，'
        '并重跑 scripts/calibrate_draw_protection.py --cases 1000'
    )


def test_beta_actually_enters_the_protected_score() -> None:
    """β 必须真的乘进 `gain_term`——「常量改了但没接线」也要红。"""
    out = v3.protected_draw_score(
        s_draw_raw=5.0, c_draw=1.45, w_balance=0.8, b_draw=1.0,
    )
    assert out['beta'] == v3.BETA_DRAW_PROTECT, out
    assert out['gain_term'] == round(v3.BETA_DRAW_PROTECT * 0.8, 4), out
    assert out['s_draw_prot'] == round(5.0 * 1.45 + v3.BETA_DRAW_PROTECT * 0.8 + 1.0, 4), out


def test_beta_is_load_bearing_for_the_direction() -> None:
    """β 足以翻转一个「只有保护项够大才判平」的场次——证明它不是装饰。

    夹具是本文件写死的一组本场矩阵与指标（取自 sweep case #7 的那一场，
    抄成字面量以摆脱对 `sweep_1000_regression` 的依赖）；实测该场：

        base = S_draw,raw·C_draw + B_draw ≈ 3.28
        gain = β·W_balance            ≈ 8.58   （β=8.71）
        comp = max(S_胜, S_负)         ≈ 8.97

    `base < comp < base + gain` —— 方向**只由** gain 决定。
    把 β 临时置 0（`monkeypatch`，不动生产代码），必须落到「负」。

    ## 这条是怎么写出来的（不是凑数）

    第一版我拿一个想当然的夹具写这条，结果 β=0 时仍判「平」——因为那场的
    `raw·C_draw` 自己就超过了竞争方向，β 在那场根本不承重。测试当场把它抓红。
    现在这组数是先扫 400 组筛出「去掉 gain 就不判平」的场次，再抄成字面量。
    """
    import pytest as _pytest

    metrics = {
        '胜': {'signed_diff': -1.39, 'deviation': 3.5875},
        '平': {'signed_diff': -1.005, 'deviation': 1.005},
        '负': {'signed_diff': 0.02, 'deviation': 2.82},
    }
    short = {
        '胜': ['2-0', '3-2', '5-2'], '平': ['0-0'],
        '负': ['0-4', '0-5', '1-3', '2-3', '负其它'],
    }
    hot = {
        '胜': ['1-0', '2-1', '4-0', '4-1', '5-1'], '平': ['3-3'],
        '负': ['0-1', '0-2', '1-5', '2-5'],
    }

    with_beta = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=3.0, lam_away=0.15,
    )
    assert with_beta.predicted_direction == '平', with_beta.predicted_direction

    with _pytest.MonkeyPatch.context() as mp:
        mp.setattr(v3, 'BETA_DRAW_PROTECT', 0.0)
        without_beta = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
            lam_home=3.0, lam_away=0.15,
        )
    assert without_beta.predicted_direction == '负', (
        f'β 置 0 后应落到「负」（base≈3.28 < comp≈8.97），实际 '
        f'{without_beta.predicted_direction!r}；说明这个常量在该场不承重'
    )
