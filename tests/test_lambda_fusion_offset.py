"""λ 融合与自偏移的回归守卫（PAR-73：「λ 融合被自偏移抵消」）。

缺陷形状（已复现，origin/master c08b928）：

    alpha_market = 0.70 → alpha_history = 0.30
    offset_frac  = 0.30（与 alpha_history 同值）
    |Δ| > offset_threshold(0.4) 且未触 offset_cap(0.35) 时
    offset = Δ × 0.30

    旧实现：fused = α·I + (1−α)·H； final = fused + offset
          = α·I + (1−α)·H + (1−α)(I−H)
          = I·[α + (1−α)] + H·[(1−α) − (1−α)]
          ≡ I                                    ← 历史先验被精确抵消

实测（implied=2.0 / history=1.0，auto_offset 默认参数）：
    final = 2.0000 = implied，`🎯 [λ偏移补偿·融合后] fused=(1.700,1.000)
    offset=(+0.300,+0.000) → final=(2.000,1.000)`
也就是注释承诺的「70% 市场 + 30% 历史」在 |Δ| ∈ (0.4, 1.17] 这一段完全不生效，
必发缺失时的「50/50」同样被抵消。

修法：offset 只修正**市场隐含 λ 这个估计量自身**的系统性偏差，一次性作用在
融合**之前**；alpha 只负责在「修正后的市场估计」与历史先验之间分配信任：

    implied_adj = clamp(implied − offset)
    final       = implied_adj × α + history × (1 − α)

本文件钉住的是「融合权重真的起作用」这件事本身，而不是某组具体数值：

  1. |Δ| 越过阈值后，final 既不恒等于 implied、也不恒等于 history；
  2. alpha=0 → final 恰为 history；alpha=1 → final 恰为修过偏差的 implied；
  3. offset=0 → 退化为纯加权 (1−β)·I + β·H；
  4. 有必发 / 无必发两条路径上 alpha 都真的参与（同一组输入给出不同 final）；
  5. 旧的 `fuse→offset` 口径在 frac == alpha_history 时恒等于 implied
     （把缺陷写成断言，防止「换个系数凑数」再回来）。
"""
from __future__ import annotations

import pytest

import app_v84_hermes as app

#: 一组刻意避开融合后两条既有规则的样本：OU=2.75 < 3.0（不触发 OU 下限），
#: 且融合后总量 > 0.8×OU（不触发总量兜底），所以 final 就是融合结果本身。
AH_LINE = -0.75          # 主让 0.75
OU_LINE = 2.75
IMPLIED_H = (OU_LINE - AH_LINE) / 2.0   # 1.75
IMPLIED_A = (OU_LINE + AH_LINE) / 2.0   # 1.00


def _calibrate(hist_h, hist_a, **kwargs):
    return app.calibrate_lambdas_by_market(
        hist_h, hist_a, [],
        ref_ah_line=AH_LINE, ref_ou_line=OU_LINE,
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# 1. 融合权重真的起作用：final 既不恒等于 implied，也不恒等于 history
# --------------------------------------------------------------------------- #
def test_fusion_is_neither_the_market_nor_the_prior() -> None:
    """|Δ|=1.0 > 阈值 0.4：final 必须落在 implied 与 history 之间，两端都不等。

    缺陷现场这里给的是 1.7500（= implied，历史 0.75 完全没进来）。
    修正后 offset=clip(1.0×0.3, ±0.35)=0.30，α_market=0.70：
        final = (1.75−0.30)×0.70 + 0.75×0.30 = 1.015 + 0.225 = 1.240
    """
    final_h, final_a = _calibrate(0.75, 1.40)

    assert final_h != IMPLIED_H
    assert final_h != 0.75
    assert 0.75 < final_h < IMPLIED_H
    assert final_h == pytest.approx(1.240, abs=1e-9)

    # 客队方向 |Δ|=0.40 不超阈值 → 无 offset，纯加权
    #   1.00×0.70 + 1.40×0.30 = 0.70 + 0.42 = 1.12
    assert final_a == pytest.approx(1.120, abs=1e-9)


def test_the_offset_no_longer_reproduces_the_market_exactly() -> None:
    """PAR-73 的直接回归：offset_frac == alpha_history 时，final 不得恒等于 implied。

    旧口径 α·I+(1−α)·H+(1−α)(I−H) ≡ I，于是 `final == implied` 对任意 α 都成立——
    这正是缺陷。修正后同一组参数必须给出严格小于 implied 的值。
    α_market=0.50（必发缺失）时旧口径依然恒等于 I，所以两条路径都要验。
    """
    for betfair_missing in (False, True):
        final_h, _ = _calibrate(1.00, 1.00, betfair_missing=betfair_missing)
        assert final_h < IMPLIED_H - 1e-6, (betfair_missing, final_h)


def test_the_old_fuse_then_offset_formula_collapses_to_the_market() -> None:
    """把缺陷本身写成断言：证明「融合后再加一遍同比例 Δ」在代数上就是 no-op。

    这一条不依赖被测实现，只固定「为什么这是缺陷」这一事实，防止有人以
    「系数换一换就好了」的方式回归。
    """
    implied, history = 2.0, 1.0
    delta = implied - history
    for alpha_market in (0.90, 0.85, 0.78, 0.70, 0.50):
        alpha_history = 1.0 - alpha_market
        offset = delta * alpha_history          # 与 offset_frac 同比例
        fused = implied * alpha_market + history * alpha_history
        assert fused + offset == pytest.approx(implied), alpha_market


# --------------------------------------------------------------------------- #
# 2. alpha 的两个端点行为正确
# --------------------------------------------------------------------------- #
def test_alpha_zero_returns_the_prior() -> None:
    """alpha=0 → 只剩历史先验，offset 无从进入（它是作用在 implied 上的）。"""
    for offset in (0.0, 0.30, -0.30):
        assert app.fuse_lambda_with_prior(2.0, 1.0, 0.0, offset=offset) == pytest.approx(1.0)


def test_alpha_one_returns_the_bias_corrected_market() -> None:
    """alpha=1 → 只剩修过系统性偏差的市场估计，且 offset 只扣一次。"""
    assert app.fuse_lambda_with_prior(2.0, 1.0, 1.0, offset=0.0) == pytest.approx(2.0)
    assert app.fuse_lambda_with_prior(2.0, 1.0, 1.0, offset=0.30) == pytest.approx(1.70)
    # offset 若被重复施加一次（旧口径），这里会得到 2.0，不是 1.70
    assert app.fuse_lambda_with_prior(2.0, 1.0, 1.0, offset=0.30) != pytest.approx(2.0)


# --------------------------------------------------------------------------- #
# 3. offset=0 退化为纯加权
# --------------------------------------------------------------------------- #
def test_zero_offset_degrades_to_plain_weighted_mean() -> None:
    for alpha_market in (0.0, 0.25, 0.5, 0.70, 1.0):
        expected = 2.0 * alpha_market + 1.0 * (1.0 - alpha_market)
        got = app.fuse_lambda_with_prior(2.0, 1.0, alpha_market, offset=0.0)
        assert got == pytest.approx(expected), alpha_market


def test_calibration_with_offset_disabled_is_a_plain_weighted_mean() -> None:
    """auto_offset=False 时校准器整体退化为纯加权（不生成任何 offset）。"""
    final_h, final_a = _calibrate(0.75, 1.40, auto_offset=False)
    assert final_h == pytest.approx(IMPLIED_H * 0.70 + 0.75 * 0.30, abs=1e-9)
    assert final_a == pytest.approx(IMPLIED_A * 0.70 + 1.40 * 0.30, abs=1e-9)


def test_explicit_zero_offset_is_indistinguishable_from_no_offset() -> None:
    """显式 offset=0.0 与 auto_offset=False 必须是同一个结果。"""
    with_auto_off = _calibrate(0.75, 1.40, auto_offset=False)
    with_zero = _calibrate(0.75, 1.40, auto_offset=False, offset_h=0.0, offset_a=0.0)
    assert with_zero == with_auto_off


# --------------------------------------------------------------------------- #
# 4. 两条路径（有必发 / 无必发）上 alpha 都真的参与
# --------------------------------------------------------------------------- #
def test_betfair_missing_path_lowers_the_market_weight() -> None:
    """必发缺失把 α_market 从 0.70 拉到 0.50：同一组输入必须给出不同、且更靠先验的 final。

    缺陷现场这一档给的是 1.5500（= implied），「50/50」同样被抵消。
    修正后 final = (1.75−0.30)×0.50 + 0.75×0.50 = 0.725 + 0.375 = 1.100
    """
    with_bf, _ = _calibrate(0.75, 1.40, betfair_missing=False)
    without_bf, _ = _calibrate(0.75, 1.40, betfair_missing=True)

    assert with_bf != without_bf
    assert without_bf < with_bf                      # 更靠近历史先验 0.75
    assert without_bf == pytest.approx(1.100, abs=1e-9)


def test_missing_market_data_returns_the_prior_untouched() -> None:
    """无盘口 → 优雅降级，原样返回历史 λ（不许因为本改动改动这条路径）。"""
    final = app.calibrate_lambdas_by_market(1.4, 1.1, [])
    assert final == (1.4, 1.1)


# --------------------------------------------------------------------------- #
# 5. offset 的阈 / 顶边界仍然按老规则生成，只是施加位置变了
# --------------------------------------------------------------------------- #
def test_offset_is_zero_below_the_threshold() -> None:
    """|Δ| 不超阈值 → 不产生 offset，final 是纯加权（α=0.70）。

    implied 1.75 / history 1.50，Δ=0.25 < 0.4：
        final = 1.75×0.7 + 1.50×0.3 = 1.225 + 0.45 = 1.675
    """
    final_h, _ = _calibrate(1.50, 1.40)
    assert final_h == pytest.approx(1.675, abs=1e-9)


def test_offset_is_capped_before_it_enters_the_fusion() -> None:
    """|Δ|×frac 超过 cap → offset 封顶 0.35，再参与融合。

    α_market=0.78（AH 深 0.75 → 0.70；这里用 1.25 盘触发 0.78 档）
        Δ=1.25 → 1.25×0.3=0.375 > 0.35 → offset=0.35
    """
    final_h, _ = app.calibrate_lambdas_by_market(
        0.75, 1.40, [], ref_ah_line=-1.25, ref_ou_line=2.75,
    )
    implied_h = (2.75 - (-1.25)) / 2.0     # 2.00
    expected = (implied_h - 0.35) * 0.78 + 0.75 * 0.22
    assert final_h == pytest.approx(expected, abs=1e-9)
    assert final_h != pytest.approx(implied_h)   # 缺陷现场这里就是 2.0750
