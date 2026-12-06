"""量价背离 β：1e-6 量级的噪声不许判成「吸筹 / 派发」。

r14 实机日志同一批四场，β 全在 1e-6~5.8e-5，却给出方向明确的强判断，其中两条
自己就写着「β=0.0000≈0」：

    🔬 [量价背离β] β=2e-06   | PUBLIC_TRAP_DISTRIBUTION | …β=0.0000≈0/>0（…触发反向避风港特赦协议）
    🔬 [量价背离β] β=-1e-06  | SMART_MONEY_ACCUMULATION | …β=-0.0000<0（负弹性=真实方向…）
    🔬 [量价背离β] β=-0.0    | NEUTRAL                  | …β=-0.0000

根因是量纲：原始 β = ΔOdds / ΔVolume，ΔVolume 以「万」计，ΔOdds 是赔率绝对差，
两者差 4~6 个数量级，所以 β 恒在 1e-6，符号完全由舍入决定。判定却按 β 的符号走。

修法：判定改用尺度无关的标准化 β =（ΔOdds/上一档赔率）/（ΔVolume/上一档成交量），
并叠加「赔率相对变动 >=2%」「成交量相对增幅 >=10%」两条显著性门槛；原始 β 只留档。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def _vpd(prev_price, curr_price, prev_volume, curr_volume):
    return app.BetfairSqueezeAnalyzer().analyze_volume_price_divergence(
        prev_price=prev_price, curr_price=curr_price,
        prev_volume=prev_volume, curr_volume=curr_volume, direction_label='home')


# --------------------------------------------------------------------------- #
# 量纲：原始 β 恒在 1e-6，标准化 β 才可比
# --------------------------------------------------------------------------- #
def test_raw_beta_is_a_unit_ratio_not_a_direction() -> None:
    """原始 β 的量纲比 ΔOdds/ΔVolume 本身就是 1e-6 量级——四场实测都落在这里。"""
    for delta_odds, delta_vol in ((0.05, 29909.0), (0.55, 9431.0),
                                  (-0.12, 151972.0), (-0.07, 218742.0)):
        out = _vpd(2.10, 2.10 + delta_odds, 1000.0, 1000.0 + delta_vol)
        assert abs(out['beta']) < 1e-4, out
        # 标准化后是 1e-2 以下的无量纲比值，不再随「万」这个单位漂移。
        assert out['beta_std'] is not None and abs(out['beta_std']) < 5e-2, out


def test_beta_std_is_invariant_to_the_volume_unit() -> None:
    """把成交量单位从「万」换成「手」，标准化 β 不变——原始 β 会差一万倍。"""
    ten_k = _vpd(2.10, 2.00, 1000.0, 1600.0)
    units = _vpd(2.10, 2.00, 1_000_000.0, 1_600_000.0)
    assert ten_k['beta_std'] == pytest.approx(units['beta_std'])
    assert abs(ten_k['beta']) > 1e3 * abs(units['beta'])


# --------------------------------------------------------------------------- #
# A / B — r14 四场噪声必须 NEUTRAL
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    'prev_price,curr_price,prev_volume,curr_volume',
    [
        (2.10, 2.15, 1000.0, 30909.0),    # Δodds=+0.05 Δvol=+29909
        (2.00, 2.55, 1000.0, 10431.0),    # Δodds=+0.55 Δvol=+9431
        (2.10, 1.98, 1000.0, 152972.0),   # Δodds=-0.12 Δvol=+151972
        (2.10, 2.03, 1000.0, 219742.0),   # Δodds=-0.07 Δvol=+218742
    ],
)
def test_r14_noise_band_never_emits_a_direction(prev_price, curr_price,
                                                prev_volume, curr_volume) -> None:
    """用例 A 与用例 B：噪声带内必须 NEUTRAL，不得是吸筹/派发。"""
    out = _vpd(prev_price, curr_price, prev_volume, curr_volume)
    assert out['available'] is True
    assert out['verdict_tag'] == 'NEUTRAL', out
    assert '吸筹' not in out['verdict_text']
    assert '派发' not in out['verdict_text']


def test_case_a_is_neutral_not_public_trap_distribution() -> None:
    """用例 A 原文：Δodds=+0.05 / Δvol=+29909 曾被判成诱多派发。"""
    out = _vpd(2.10, 2.15, 1000.0, 30909.0)
    assert out['verdict_tag'] != 'PUBLIC_TRAP_DISTRIBUTION'
    assert out['verdict_tag'] == 'NEUTRAL'


def test_case_b_does_not_read_the_1e_6_sign_as_accumulation() -> None:
    """用例 B 原文：Δodds=-0.12 / Δvol=+151972，β=-1e-06 被判成主力吸筹。"""
    out = _vpd(2.10, 1.98, 1000.0, 152972.0)
    assert out['verdict_tag'] != 'SMART_MONEY_ACCUMULATION'
    assert out['verdict_tag'] == 'NEUTRAL'
    # 显著性说明：标准化 β 与相对变动都写在正文里，读者能看出为什么不是信号。
    assert '标准化β' in out['verdict_text']
    assert '噪声带' in out['verdict_text']


def test_zero_point_zero_and_negative_zero_agree() -> None:
    """`β=-0.0` 与 `β=-1e-06` 在数值上没有区别，判定必须一致。"""
    a = _vpd(2.10, 2.03, 1000.0, 219742.0)   # 原始 β 舍入成 -0.0
    b = _vpd(2.10, 1.98, 1000.0, 152972.0)   # 原始 β 舍入成 -1e-06
    assert a['verdict_tag'] == b['verdict_tag'] == 'NEUTRAL'


# --------------------------------------------------------------------------- #
# C — 真实强信号仍要判得出来（不能一刀切全 NEUTRAL）
# --------------------------------------------------------------------------- #
def test_case_c_accumulation_still_fires_on_a_real_signal() -> None:
    """赔率下压 5.6% + 放量 50%：真实的「放量压赔率」，必须判吸筹。"""
    out = _vpd(1.80, 1.70, 1000.0, 1500.0)
    assert out['verdict_tag'] == 'SMART_MONEY_ACCUMULATION', out
    assert '标准化β' in out['verdict_text']


def test_case_c_distribution_still_fires_on_a_real_signal() -> None:
    """放量 50% 却逆势抬价 8.3%：真实的诱多派发。"""
    out = _vpd(1.80, 1.95, 1000.0, 1500.0)
    assert out['verdict_tag'] == 'PUBLIC_TRAP_DISTRIBUTION', out


def test_a_single_odds_tick_with_huge_volume_is_still_neutral() -> None:
    """赔率只跳一个最小 tick（0.01）配巨量：比值再大也只是一个 tick，不是方向。"""
    out = _vpd(2.00, 2.01, 5000.0, 6000.0)
    assert out['verdict_tag'] == 'NEUTRAL', out


def test_volume_flat_means_no_elasticity_at_all() -> None:
    """成交量没动就没有弹性可言，赔率怎么动都不构成量价背离。"""
    out = _vpd(2.00, 1.90, 1000.0, 1000.0)
    assert out['verdict_tag'] == 'NEUTRAL', out
    assert '量价关系中性' in out['verdict_text']


# --------------------------------------------------------------------------- #
# D — 日志文本自相矛盾必须消失
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    'prev_price,curr_price,prev_volume,curr_volume',
    [
        (2.10, 2.15, 1000.0, 30909.0),
        (2.10, 1.98, 1000.0, 152972.0),
        (1.80, 1.70, 1000.0, 1500.0),
        (1.80, 1.95, 1000.0, 1500.0),
    ],
)
def test_the_approx_zero_marker_never_sits_next_to_a_verdict(prev_price, curr_price,
                                                             prev_volume, curr_volume) -> None:
    """用例 D：`≈0` 与「吸筹/派发」不得同时出现在一行里。"""
    text = _vpd(prev_price, curr_price, prev_volume, curr_volume)['verdict_text']
    assert not ('≈0' in text and ('吸筹' in text or '派发' in text)), text


def test_verdict_text_shows_the_same_standardised_beta_it_decided_on() -> None:
    """判断与显示用同一个值：正文里的标准化 β 必须就是 `beta_std`。"""
    out = _vpd(1.80, 1.70, 1000.0, 1500.0)
    assert f"{out['beta_std']:+.4f}" in out['verdict_text'], out
    neutral = _vpd(2.10, 2.15, 1000.0, 30909.0)
    assert f"{neutral['beta_std']:+.4f}" in neutral['verdict_text'], neutral


# --------------------------------------------------------------------------- #
# 「反向避风港特赦协议」零消费者 → 不许再宣称触发
# --------------------------------------------------------------------------- #
def test_the_amnesty_protocol_is_no_longer_claimed_anywhere() -> None:
    """全仓没有 `reverse_haven_amnesty` 的读取点，文案就不许说「触发」。"""
    assert 'reverse_haven_amnesty' not in APP_SOURCE
    assert '触发反向避风港特赦协议' not in APP_SOURCE
    assert '避风港' not in APP_SOURCE


def test_a_trap_verdict_says_it_is_recorded_without_a_consumer() -> None:
    """派发这条是记录性结论，正文如实标注它去哪了。"""
    out = _vpd(1.80, 1.95, 1000.0, 1500.0)
    assert '仅记录' in out['verdict_text']
    assert '主比分出口未消费' in out['verdict_text']


def test_printed_line_carries_both_betas_and_says_the_raw_one_is_only_archived() -> None:
    """打印行同时给出标准化 β 与原始 β，并标明后者量纲不同、仅留档。"""
    assert "标准化β={_vpd_result.get('beta_std')}" in APP_SOURCE
    assert '仅留档' in APP_SOURCE
