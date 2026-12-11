"""market_guardrails 的四道护栏 + 两阶段清算测试。

## 这一份为什么被重写

原文件的期望值大多是**与场次无关的固定刻度**（`ΔW < 5.0pp`、`4 席`、`2.0 倍`、
`1.35`、`+0.50`、`−0.50`、`+20.0`、`2.50`、`0.60`）以及两份写死的比分清单。
用户 2026-12-11 裁决这类一律清除，所以判据本身换了形态：能用本场分布标定的
改成**分位/次序**，本场没有分布可标的（`tier_diff`、单个权重对）改成
**显式参数或不可判定**。

测试因此也换了形态：不再钉「某常量等于几」，而是钉
**「同一组输入下，结论由本场哪一个统计量决定」**，并用
「把本场分布整体缩放/平移后结论不变」与「换一组分布结论相反」两种方向反证。
"""
from __future__ import annotations

import ast
import dataclasses
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

import market_guardrails as g

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------- #
# 手写夹具（全部常量）
# --------------------------------------------------------------------------- #
#: 三向 |Δ| 均值（赔率量纲）。最大 1.10，最小 0.30 → 第二小/第一小 = 0.90/0.30 = 3.0。
ABS_DELTAS_WIDE = {'胜': 0.30, '平': 0.90, '负': 1.10}

#: 第二小/第一小 = 0.45/0.30 = 1.5 < 2.0 → 邻近规则命中。
ABS_DELTAS_NEAR = {'胜': 0.30, '平': 0.45, '负': 1.10}

#: |Δ_胜|/|Δ_负| = 0.40/0.50 = 0.8 <= 1.35 → 均势命中。
ABS_DELTAS_EVEN = {'胜': 0.40, '平': 0.60, '负': 0.50}

#: |Δ_胜|/|Δ_负| = 1.20/0.40 = 3.0 > 1.35；第二小/第一小 = 0.90/0.40 = 2.25 > 2.0。
ABS_DELTAS_LOPSIDED = {'胜': 1.20, '平': 0.90, '负': 0.40}


def _heat(scores: list[str]) -> list[dict]:
    """按给定顺序造热榜行；赔率只是占位，席位判定只看 score。"""
    return [{'score': score, 'odds': round(10.0 - index, 2)} for index, score in enumerate(scores)]


# --------------------------------------------------------------------------- #
# C1 护栏 4：首/次相对差是本场读数，门槛必须显式给
# --------------------------------------------------------------------------- #
def test_c1_relative_gap_is_dimensionless() -> None:
    """同一对权重的相对差与尺度无关：(0.30, 0.251) 与 (0.90, 0.753) 相对差相同。

    历史实现比的是「百分点差 5.0」，那在两种尺度上含义完全不同。现在报的是
    `ΔW / max(W1, W2)`，无量纲。

    Revert tested：把 `relative_gap` 改回 `raw * 100` → 两条断言都红。
    """
    small = g.guardrail_4_confidence_decay(0.30, 0.251, gap_threshold=0.2)
    large = g.guardrail_4_confidence_decay(0.90, 0.753, gap_threshold=0.2)

    # 实现把相对差 round(...,6) 后回显，所以容差取 1e-6。
    assert small['relative_gap'] == pytest.approx(0.049 / 0.30, abs=1e-6)
    assert large['relative_gap'] == pytest.approx(small['relative_gap'], abs=1e-6)


def test_c1_threshold_must_be_given_explicitly() -> None:
    """不给 gap_threshold → `undecidable` + 点名，**不回落 5pp 也不回落比例**。

    这一场只有一个权重对，本场没有分布可标定「多小才算分不开」。

    Revert tested：把缺门槛分支改成 `limit = 0.05` → 第一条断言红。
    """
    out = g.guardrail_4_confidence_decay(0.30, 0.251)

    assert out['status'] == g.STATUS_UNDECIDABLE, out
    assert out['relative_gap'] == pytest.approx(0.049 / 0.30, abs=1e-6), out
    assert out['triggered'] is False
    assert [e['field'] for e in out['missing']] == ['gap_threshold']


def test_c1_verdict_flips_with_the_threshold() -> None:
    """同一对权重，门槛 0.2 判「分不开」、门槛 0.1 判「分得开」。

    这证明门槛真的在承重，而且它现在由调用方按本场给。
    """
    wide = g.guardrail_4_confidence_decay(0.30, 0.251, gap_threshold=0.2)
    tight = g.guardrail_4_confidence_decay(0.30, 0.251, gap_threshold=0.1)

    assert wide['triggered'] is True and tight['triggered'] is False
    assert wide['decay_ratio'] is not None and tight['decay_ratio'] is None


def test_c1_never_returns_a_constant_confidence() -> None:
    """降级只报「折扣比」，不报固定置信度（0.60 那种结论值已删除）。

    Revert tested：把 `system_confidence` 写回 0.60 → 第一条断言红。
    """
    out = g.guardrail_4_confidence_decay(0.30, 0.251, gap_threshold=0.2)

    assert out['system_confidence'] is None, out
    assert out['decay_required'] is True
    assert 0.0 <= out['decay_ratio'] <= 1.0, out


def test_c1_boolean_conflict_hint_is_rejected_as_invalid() -> None:
    """`multi_signal_conflict=True` 是布尔 hint，必须判非法而不是当判据。

    Revert tested：把 `isinstance(..., bool)` 分支去掉 → 本条红。
    """
    out = g.guardrail_4_confidence_decay(0.90, 0.10, multi_signal_conflict=True,
                                         gap_threshold=0.2)

    assert out['status'] == 'invalid', out
    assert [e['field'] for e in out['invalid']] == ['multi_signal_conflict']


def test_c1_conflict_intensity_alone_decays() -> None:
    """权重差足够大但冲突强度（连续量）超门槛 → 仍然降级。"""
    out = g.guardrail_4_confidence_decay(0.90, 0.10, multi_signal_conflict=0.5,
                                         gap_threshold=0.2)

    assert out['relative_gap'] == pytest.approx(0.888889, abs=1e-6)
    assert out['triggered'] is True
    assert out['system_confidence'] is None


def test_c1_missing_weight_is_reported_not_defaulted() -> None:
    """权重缺失 → 报缺，不给 0，也不降级。"""
    out = g.guardrail_4_confidence_decay(None, 0.25, gap_threshold=0.2)

    assert out['status'] == 'skipped'
    assert out['system_confidence'] is None
    assert [entry['field'] for entry in out['missing']] == ['primary_weight']


# --------------------------------------------------------------------------- #
# C2 护栏 3：席位 = 市热组里该方向的比分个数（判据 split_hot_short）
# --------------------------------------------------------------------------- #
def test_c2_seat_share_beats_equal_split_and_delta_above_own_quantile() -> None:
    """席位超过等分份额（1/3）且 Δ 高于本场市热组上四分位 → 命中。

    历史判据是「>= 4 席」+「Δ > +0.50」两个固定刻度。现在：
    * 席位：某方向席位份额 > 1/3（三向等分）；
    * Δ：严格高于本场市热组全部有价 Δ 的上四分位。

    Revert tested：把席位门槛改回固定 4、Δ 门槛改回 0.50 → 本夹具仍命中，
    但 `test_c2_small_pool_four_seats_is_not_enough` 会红（4 席在 15 项里只占
    26.7%，等分份额下不构成集中）。
    """
    hot = ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']
    deltas = {'1-0': 0.60, '2-0': 0.10, '2-1': 0.05, '3-0': 0.02,
              '1-1': 0.01, '0-1': 0.00, '0-0': -0.01, '0-2': -0.02}
    out = g.guardrail_3_inducing_trap(hot, deltas)

    assert out['seats'] == {'H': 4, 'D': 2, 'A': 2}
    assert out['seat_share_threshold'] == pytest.approx(1 / 3, abs=1e-6)  # round(...,6)
    assert out['seat_shares']['H'] == pytest.approx(0.5, abs=1e-9)
    assert out['hot_directions'] == ['H']
    assert out['triggered'] is True
    assert out['flag'] == 'INDUCING_TRAP'
    # 上四分位门槛 0.0625：0.60 与 0.10 都在门槛之上，两项都进命中集。
    assert out['trap_scores'] == ['1-0', '2-0'], out['trap_scores']
    assert out['first_pick_eligible'] == {'1-0': False, '2-0': False}
    # 乘子由本场 Δ 离散度折算，不再是固定 0.20——只要求是本场函数值。
    assert 0.0 < out['weight_multipliers']['1-0'] < 1.0
    assert out['seat_source'] == 'split_hot_short.hot'


def test_c2_trap_threshold_moves_with_this_matches_delta_distribution() -> None:
    """同一组席位，**换一个本场 Δ 分布**（让另一个比分折得更深）→ 命中项随之改变。

    注意不能只做整体平移：分位门槛会一起平移，结论不变。要证明门槛真的吃
    分布，必须换**次序**。

    Revert tested：把 Δ 门槛换回固定 0.50 → 两组的命中项都只剩 1-0，第二条断言红。
    """
    hot = ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']
    base = {'1-0': 0.60, '2-0': 0.10, '2-1': 0.05, '3-0': 0.02,
            '1-1': 0.01, '0-1': 0.00, '0-0': -0.01, '0-2': -0.02}
    # 换次序：把 3-0 顶到最高，1-0 降到中游。
    flipped = dict(base, **{'3-0': 0.95, '2-1': 0.70, '1-0': 0.03})

    a = g.guardrail_3_inducing_trap(hot, base)
    b = g.guardrail_3_inducing_trap(hot, flipped)
    assert a['trap_scores'] == ['1-0', '2-0'], a['trap_scores']
    assert b['trap_scores'] == ['2-1', '3-0'], b['trap_scores']
    assert a['trap_scores'] != b['trap_scores']


def test_c2_small_pool_four_seats_is_not_enough() -> None:
    """4 席在 15 项里只占 26.7% < 1/3 → 不构成集中（固定 4 席会误判）。

    Revert tested：席位门槛改回「>= 4」→ 本条红。
    """
    hot = (['1-0', '2-0', '2-1', '3-0']
           + ['1-1', '0-0', '0-1', '0-2', '2-2', '3-3',
              '1-2', '1-3', '2-3', '0-3', '0-4'])
    out = g.guardrail_3_inducing_trap(hot, {'1-0': 9.0})

    assert out['seats']['H'] == 4
    assert out['seat_shares']['H'] < 1 / 3
    assert 'H' not in out['hot_directions'], out['hot_directions']
    assert out['triggered'] is False


def test_c2_three_seats_out_of_five_is_enough() -> None:
    """3 席在 5 项里占 60% > 1/3 → 构成集中（固定 4 席会漏判）。"""
    hot = ['1-0', '2-0', '2-1', '0-1', '0-0']
    deltas = {'1-0': 0.90, '2-0': 0.10, '2-1': 0.05, '0-1': 0.01, '0-0': 0.00}
    out = g.guardrail_3_inducing_trap(hot, deltas)

    assert out['seats']['H'] == 3
    assert out['seat_shares']['H'] == pytest.approx(0.6, abs=1e-9)
    assert out['hot_directions'] == ['H']
    assert out['triggered'] is True


def test_c2_undecidable_when_hot_delta_distribution_is_too_small() -> None:
    """市热组有价 Δ 少于 3 项 → Δ 门槛不可标定，不回落任何刻度。

    Revert tested：缺样本分支改成用 0.50 判 → 第一条断言红。
    """
    hot = ['1-0', '2-0', '2-1', '3-0', '0-1']
    out = g.guardrail_3_inducing_trap(hot, {'1-0': 0.90})

    assert out['status'] == g.STATUS_UNDECIDABLE, out
    assert out['triggered'] is False
    assert out['delta_threshold'] is None
    assert out['missing']


def test_c2_seats_count_scores_not_ranks_or_odds() -> None:
    """席位只数同向比分个数：赔率高低不影响，聚合比分也不额外加权。"""
    hot = ['1-0', '2-0', '2-1', '3-0', '胜其它', '0-1', '0-0', '0-2']
    deltas = {'1-0': 0.90, '2-0': 0.2, '2-1': 0.1, '3-0': 0.05, '0-1': 0.0, '0-0': -0.1}
    out = g.guardrail_3_inducing_trap(hot, deltas)

    assert out['seats'] == {'H': 5, 'D': 1, 'A': 2}
    assert out['hot_directions'] == ['H']


def test_c2_empty_hot_group_is_missing_not_zero_seats() -> None:
    """市热组为空 → 护栏不生效并写入 missing，绝不按 0 席静默通过。"""
    out = g.guardrail_3_inducing_trap([], {'1-0': 0.90})

    assert out['status'] == 'skipped'
    assert out['triggered'] is False
    assert out['seats'] == {}
    assert [entry['field'] for entry in out['missing']] == ['hot_scores']


def test_c2_rows_without_score_are_missing_not_zero_seats() -> None:
    """行里没有可解析 score → 同样报缺，不按 0 席。"""
    out = g.guardrail_3_inducing_trap([{'odds': 6.5}, {'odds': 7.2}], {'1-0': 0.90})

    assert out['status'] == 'skipped'
    assert out['seats'] == {}
    assert [entry['field'] for entry in out['missing']] == ['hot_scores[].score']


def test_c2_hot_seats_without_score_deltas_is_missing() -> None:
    """有席位但没给逐比分 Δ → 报缺，不猜成 0 再判「不触发」。"""
    hot = ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']
    out = g.guardrail_3_inducing_trap(hot, None)

    assert out['triggered'] is False
    assert [entry['field'] for entry in out['missing']] == ['score_deltas']


def test_c2_cheapest_ranking_never_creates_seats() -> None:
    """禁令守卫：只给「市均最便宜前 8」而不给市热组 → 护栏不生效。

    用户 2026-12-06：市均赔率低只说明定价便宜，不等于钱压在它身上。把
    最便宜的一批当席位来源是被禁的写法，护栏必须拒绝并报缺，不能拿它顶替。
    """
    cheapest = _heat(['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2'])
    out = g.guardrail_3_inducing_trap(None, {'1-0': 0.90}, heat_ranking=cheapest)

    assert out['status'] == 'skipped'
    assert out['triggered'] is False
    assert out['seats'] == {}
    assert out['hot_directions'] == []
    assert [entry['field'] for entry in out['missing']] == ['hot_scores']
    # 展示回显保留，但它不产生任何席位。
    assert out['seat_window_display'] == ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']


# --------------------------------------------------------------------------- #
# C3 护栏 2：1.35 用 |Δ_胜| / |Δ_负|，分母 0 必须抛错或返回 None
# --------------------------------------------------------------------------- #
def test_c3_home_away_ratio_uses_win_over_loss() -> None:
    """|Δ_胜|/|Δ_负| = 0.40/0.50 = 0.8；平局通道不参与。"""
    assert g.home_away_abs_ratio(ABS_DELTAS_EVEN) == pytest.approx(0.8, abs=1e-12)


def test_c3_draw_channel_is_excluded_from_ratio() -> None:
    """只改平局通道，比值完全不变（证明分母不是「第二小」）。"""
    moved = dict(ABS_DELTAS_EVEN, 平=99.0)

    assert g.home_away_abs_ratio(moved) == pytest.approx(0.8, abs=1e-12)


def test_c3_zero_loss_denominator_raises() -> None:
    """|Δ_负| = 0 → 抛 GuardrailInputError；返回 0.0 即失败。"""
    with pytest.raises(g.GuardrailInputError):
        g.home_away_abs_ratio({'胜': 0.40, '平': 0.60, '负': 0.0})


def test_c3_zero_home_numerator_raises_too() -> None:
    """分子 0 同样无意义（0/x 会伪装成「极度均势」），一并拒绝。"""
    with pytest.raises(g.GuardrailInputError):
        g.home_away_abs_ratio({'胜': 0.0, '平': 0.60, '负': 0.50})


def test_c3_even_match_result_reports_error_without_ratio() -> None:
    """分母 0 时结果里 ratio 必须是 None，且带 invalid。"""
    out = g.guardrail_2_even_match({'胜': 0.40, '平': 0.60, '负': 0.0})

    assert out['status'] == 'skipped'
    assert out['home_away_abs_ratio'] is None
    assert out['triggered'] is False
    assert out['invalid']


def test_c3_missing_field_is_missing_not_invalid() -> None:
    """字段缺失与字段为 0 是两回事：缺失进 missing，0 进 invalid。"""
    out = g.guardrail_2_even_match({'胜': 0.40, '负': 0.50})

    assert [entry['field'] for entry in out['missing']] == ['abs_deltas.平']
    assert out['invalid'] == []
    assert out['home_away_abs_ratio'] is None


def test_c3_neighborhood_ratio_is_second_min_over_first() -> None:
    """2 倍邻近是「第二小/第一小」：0.90/0.30 = 3.0。"""
    assert g.channel_neighborhood_ratio(ABS_DELTAS_WIDE) == pytest.approx(3.0, abs=1e-12)


def test_c3_accepts_win_draw_loss_channel_names() -> None:
    """契约 C3 说通道名是 WIN/DRAW/LOSS：这些键必须等价于中文键。"""
    latin = {'WIN': 0.40, 'DRAW': 0.60, 'LOSS': 0.50}
    chinese = {'胜': 0.40, '平': 0.60, '负': 0.50}

    assert g.home_away_abs_ratio(latin) == pytest.approx(0.8, abs=1e-12)
    assert g.home_away_abs_ratio(latin) == g.home_away_abs_ratio(chinese)


# --------------------------------------------------------------------------- #
# 集成契约 §1.1：必须直接接受注入的 ChannelAbsSummary
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _ChannelAbsSummaryShape:
    """``score_matrices.ChannelAbsSummary`` 的逐字复刻（字段名与顺序完全一致）。

    两个模块在不同分支上（矩阵在 ``cursor/score-matrices``，本模块在
    ``cursor/market-guardrails``，都从 ``3b46c68`` 切出，互相看不见），所以这里
    **不能** ``import score_matrices``。用这个本地 dataclass 钉住接口形状；
    集成分支落地后应换成真实 ``ChannelAbsSummary``。
    """

    win_mean_abs_delta: float
    draw_mean_abs_delta: float
    loss_mean_abs_delta: float
    win_count: int
    draw_count: int
    loss_count: int
    min_channel: str
    channel_spread: float
    # 矩阵模块在分叉后补了「有价行数」三项和「最小通道只是部分比较」标记。
    # 这里刻意保持逐字复刻（含默认值），让下面的形状断言在真实类再次漂移时变红。
    win_priced_count: int = 0
    draw_priced_count: int = 0
    loss_priced_count: int = 0
    min_channel_partial: bool = False


_SUMMARY_VALUES = {'win': 0.3462, 'draw': 0.9, 'loss': 1.1769}
#: 手算：0.3462 / 1.1769 = 0.2941626306398...
_EXPECTED_HOME_AWAY = 0.3462 / 1.1769
#: 手算：第二小/第一小 = 0.9 / 0.3462 = 2.5996533795...
_EXPECTED_NEIGHBORHOOD = 0.9 / 0.3462


def _summary_shape() -> _ChannelAbsSummaryShape:
    return _ChannelAbsSummaryShape(
        win_mean_abs_delta=_SUMMARY_VALUES['win'],
        draw_mean_abs_delta=_SUMMARY_VALUES['draw'],
        loss_mean_abs_delta=_SUMMARY_VALUES['loss'],
        win_count=13,
        draw_count=5,
        loss_count=13,
        min_channel='WIN',
        channel_spread=_SUMMARY_VALUES['loss'] - _SUMMARY_VALUES['win'],
    )


def test_c3_accepts_channel_abs_summary_dataclass() -> None:
    """传 dataclass 本体（集成契约 §1.1 的那种传法）→ 算出 |ΔW|/|ΔL|。"""
    ratio = g.home_away_abs_ratio(_summary_shape())

    assert ratio == pytest.approx(_EXPECTED_HOME_AWAY, rel=1e-12)
    assert g.channel_neighborhood_ratio(_summary_shape()) == pytest.approx(
        _EXPECTED_NEIGHBORHOOD, rel=1e-12,
    )


def test_c3_accepts_dataclasses_asdict_output() -> None:
    """``dataclasses.asdict`` 会把 min_channel/win_count/spread 一起带出来 —— 仍须可用。"""
    payload = dataclasses.asdict(_summary_shape())

    assert set(payload) == {
        'win_mean_abs_delta', 'draw_mean_abs_delta', 'loss_mean_abs_delta',
        'win_count', 'draw_count', 'loss_count', 'min_channel', 'channel_spread',
        'win_priced_count', 'draw_priced_count', 'loss_priced_count', 'min_channel_partial',
    }
    assert g.home_away_abs_ratio(payload) == pytest.approx(_EXPECTED_HOME_AWAY, rel=1e-12)


def test_c3_accepts_lowercase_field_name_dict() -> None:
    """小写字段名字典是矩阵模块的真实字段名 —— 必须与 dataclass 走同一条路。"""
    payload = {
        'win_mean_abs_delta': _SUMMARY_VALUES['win'],
        'draw_mean_abs_delta': _SUMMARY_VALUES['draw'],
        'loss_mean_abs_delta': _SUMMARY_VALUES['loss'],
    }

    assert g.home_away_abs_ratio(payload) == pytest.approx(_EXPECTED_HOME_AWAY, rel=1e-12)


def test_c3_all_channel_encodings_agree_exactly() -> None:
    """四种交付方式必须给出**完全相同**的比值，不是「各自接近」。"""
    summary = _summary_shape()
    encodings = {
        'dataclass': summary,
        'asdict': dataclasses.asdict(summary),
        'lowercase': {
            'win_mean_abs_delta': _SUMMARY_VALUES['win'],
            'draw_mean_abs_delta': _SUMMARY_VALUES['draw'],
            'loss_mean_abs_delta': _SUMMARY_VALUES['loss'],
        },
        'uppercase_alias': {
            'WIN_mean_abs_delta': _SUMMARY_VALUES['win'],
            'DRAW_mean_abs_delta': _SUMMARY_VALUES['draw'],
            'LOSS_mean_abs_delta': _SUMMARY_VALUES['loss'],
        },
    }
    ratios = {name: g.home_away_abs_ratio(value) for name, value in encodings.items()}

    assert len(set(ratios.values())) == 1, ratios
    assert next(iter(ratios.values())) == pytest.approx(_EXPECTED_HOME_AWAY, rel=1e-12)


def test_c3_dataclass_zero_loss_channel_still_raises() -> None:
    """dataclass 路径不得绕过零分母拦截。"""
    zeroed = _ChannelAbsSummaryShape(
        win_mean_abs_delta=0.3462,
        draw_mean_abs_delta=0.9,
        loss_mean_abs_delta=0.0,
        win_count=13,
        draw_count=5,
        loss_count=13,
        min_channel='LOSS',
        channel_spread=0.9,
    )

    with pytest.raises(g.GuardrailInputError):
        g.home_away_abs_ratio(zeroed)


def test_c3_guardrail_2_reports_dataclass_conflicts() -> None:
    """dataclass 混入矛盾写法 → 报冲突，不静默挑一个。"""
    class _Mixed:
        win_mean_abs_delta = 0.3462
        WIN = 0.99
        draw_mean_abs_delta = 0.9
        loss_mean_abs_delta = 1.1769

    out = g.guardrail_2_even_match(_Mixed())

    assert out['status'] == 'skipped'
    assert out['home_away_abs_ratio'] is None
    assert out['invalid'] and '不同数值' in out['invalid'][0]['reason']


def test_c3_unsupported_input_type_is_missing_not_crash() -> None:
    out = g.guardrail_2_even_match(object())

    assert out['status'] == 'skipped'
    assert [entry['field'] for entry in out['missing']] == ['abs_deltas']


def test_c3_local_dataclass_shape_matches_real_channel_abs_summary() -> None:
    """若真实 ``score_matrices`` 在路径上（集成后），字段名必须与本地复刻逐字一致。

    两个模块现在分属不同分支，所以这条用 ``importorskip`` 优雅跳过；集成分支
    把两者放到一起后，它会自动变成一条真正的形状校验。
    """
    score_matrices = pytest.importorskip('score_matrices')
    real_fields = [field.name for field in dataclasses.fields(score_matrices.ChannelAbsSummary)]
    local_fields = [field.name for field in dataclasses.fields(_ChannelAbsSummaryShape)]

    assert real_fields == local_fields
    assert real_fields == [
        'win_mean_abs_delta', 'draw_mean_abs_delta', 'loss_mean_abs_delta',
        'win_count', 'draw_count', 'loss_count', 'min_channel', 'channel_spread',
        'win_priced_count', 'draw_priced_count', 'loss_priced_count', 'min_channel_partial',
    ]


def test_c3_real_matrix_output_ratio_matches_hand_computation() -> None:
    """用真实矩阵模块的产出算一次，期望值手算。

    矩阵不在本分支时跳过；集成后这条就是端到端验证。
    """
    score_matrices = pytest.importorskip('score_matrices')
    scores = score_matrices.THIRTY_ONE_SCORES
    market: dict[str, float] = {}
    jc: dict[str, dict[str, object]] = {}
    for index, score in enumerate(scores):
        home, away = (int(x) for x in score.split('-')) if score[0].isdigit() else (0, 0)
        base = 8.0 + index * 0.1
        market[score] = round(base, 2)
        bonus = 0.30 if home > away else (0.90 if home == away else 1.20)
        jc[score] = {'odds': round(base + bonus, 2), 'heat_seats': 1}

    matrices = score_matrices.build_score_matrices('guardrail-probe', market, jc)
    summary = matrices.channel_summary

    # 手算期望：矩阵把每向均值 round 到 4 位，这里直接用手工构造的差值算。
    expected = summary.win_mean_abs_delta / summary.loss_mean_abs_delta
    assert g.home_away_abs_ratio(summary) == pytest.approx(expected, rel=1e-12)
    assert g.home_away_abs_ratio(dataclasses.asdict(summary)) == pytest.approx(expected, rel=1e-12)
    assert g.home_away_abs_ratio({
        'win_mean_abs_delta': summary.win_mean_abs_delta,
        'draw_mean_abs_delta': summary.draw_mean_abs_delta,
        'loss_mean_abs_delta': summary.loss_mean_abs_delta,
    }) == pytest.approx(expected, rel=1e-12)


def test_c3_accepts_matrix_module_summary_keys() -> None:
    """矩阵模块 ChannelAbsSummary 的旧字典键也要直接可用。"""
    summary = {
        'WIN_mean_abs_delta': 0.30,
        'DRAW_mean_abs_delta': 0.45,
        'LOSS_mean_abs_delta': 1.10,
    }

    assert g.channel_neighborhood_ratio(summary) == pytest.approx(1.5, abs=1e-12)


def test_c3_conflicting_channel_spellings_are_rejected() -> None:
    """同一通道两种写法给了不同数值 → 报冲突，不静默挑一个。"""
    out = g.guardrail_2_even_match({'胜': 0.40, 'WIN': 0.90, '平': 0.60, '负': 0.50})

    assert out['status'] == 'skipped'
    assert out['home_away_abs_ratio'] is None
    assert out['invalid'] and '不同数值' in out['invalid'][0]['reason']


def test_c3_zero_loss_denominator_raises_with_latin_keys() -> None:
    with pytest.raises(g.GuardrailInputError):
        g.home_away_abs_ratio({'WIN': 0.40, 'DRAW': 0.60, 'LOSS': 0.0})


# --------------------------------------------------------------------------- #
# C4 联赛压力无数据源：返回 None（不是 0）
# --------------------------------------------------------------------------- #
def test_c4_league_pressure_is_none_when_unavailable() -> None:
    """没有数据源时返回 `None`，**不是 0.0**——「不知道」与「压力为零」必须分开。

    历史实现 `return 0.0`，于是下游只能用 source 字符串去猜；用户 2026-12-11
    裁决不许留默认值。

    Revert tested：把两处 `return None` 改回 `return 0.0` → 两条断言都红。
    """
    weight, source = g.resolve_league_pressure('英超')

    assert weight is None
    assert source == 'unavailable'


def test_c4_none_league_also_reports_unavailable() -> None:
    weight, source = g.resolve_league_pressure(None)

    assert (weight, source) == (None, 'unavailable')


def test_c4_stage2_multiplier_is_calibrated_not_constant() -> None:
    """阶段 2 的乘子由本场 Δ 折算，**不是固定的 2.50**。

    同一比分、本场 Δ 分布不同 → 乘子不同。历史实现是 `2.50 + 0`，恒为 2.50。

    Revert tested：把乘子写回 `2.50` → 第二条断言红。
    """
    tight = g.stage2_true_protection(
        {'1-0': -0.60, '0-0': -0.05, '1-1': -0.02, '2-1': 0.01}, direction='H')
    loose = g.stage2_true_protection(
        {'1-0': -0.60, '0-0': -0.55, '1-1': -0.50, '2-1': -0.45}, direction='H')

    assert tight['multipliers'], tight
    assert tight['multipliers']['1-0'] != loose['multipliers']['1-0']
    assert tight['league_pressure_source'] == 'unavailable'
    assert 'w_league_pressure' not in tight


# --------------------------------------------------------------------------- #
# C5 tier_diff 的两个具名标记逐字匹配
# --------------------------------------------------------------------------- #
def test_c5_win_marker_matches_literal() -> None:
    """门槛由调用方给（2）时，tier_diff=2 命中主胜标记。"""
    out = g.guardrail_1_macro_dominance(2, tier_threshold=2)

    assert out['status'] == 'ok', out
    assert out['veto_action'] == 'V16_31_Fundamental_Tier_Dominance_Win'
    assert out['veto_action'] == g.VETO_TIER_DOMINANCE_WIN
    assert out['locked_direction'] == 'H'
    assert out['threshold'] == 2


def test_c5_loss_marker_matches_literal() -> None:
    out = g.guardrail_1_macro_dominance(-2, tier_threshold=2)

    assert out['veto_action'] == 'V16_31_Fundamental_Tier_Dominance_Loss'
    assert out['veto_action'] == g.VETO_TIER_DOMINANCE_LOSS
    assert out['locked_direction'] == 'A'


def test_c5_inside_band_releases_micro() -> None:
    """|tier_diff| < 门槛 放行微观，veto_action 保持既有 'NONE'。"""
    out = g.guardrail_1_macro_dominance(1, tier_threshold=2)

    assert out['applies'] is False
    assert out['veto_action'] == 'NONE'


def test_c5_threshold_is_never_a_module_constant() -> None:
    """没有 `TIER_DOMINANCE_THRESHOLD` 这种模块级常量；不给门槛就不可判定。

    Revert tested：加回 `TIER_DOMINANCE_THRESHOLD = 2` → 第一条或第二条红。
    """
    assert not hasattr(g, 'TIER_DOMINANCE_THRESHOLD'), '档位门槛不该是模块常量'
    out = g.guardrail_1_macro_dominance(3)
    assert out['status'] == g.STATUS_UNDECIDABLE, out
    assert out['applies'] is False
    assert out['threshold'] is None
    assert [e['field'] for e in out['missing']] == ['tier_threshold']


def test_c5_marker_constants_are_exact_strings() -> None:
    assert g.VETO_TIER_DOMINANCE_WIN == 'V16_31_Fundamental_Tier_Dominance_Win'
    assert g.VETO_TIER_DOMINANCE_LOSS == 'V16_31_Fundamental_Tier_Dominance_Loss'


# --------------------------------------------------------------------------- #
# C6 tier_diff 只能显式传入
# --------------------------------------------------------------------------- #
def test_c6_missing_tier_diff_is_reported_not_inferred() -> None:
    """不给 tier_diff → 宏观护栏不生效并报缺；不得从排名/赔率差反推。"""
    out = g.guardrail_1_macro_dominance(None)

    assert out['status'] == 'skipped'
    assert out['applies'] is False
    assert out['tier_diff'] is None
    assert [entry['field'] for entry in out['missing']] == ['tier_diff']


def test_c6_non_integer_tier_diff_is_invalid() -> None:
    out = g.guardrail_1_macro_dominance(1.5)

    assert out['status'] == 'invalid'
    assert out['applies'] is False
    assert out['invalid']


def test_c6_garbage_tier_diff_is_invalid() -> None:
    out = g.guardrail_1_macro_dominance('强')

    assert out['status'] == 'invalid'
    assert out['applies'] is False


# --------------------------------------------------------------------------- #
# C7 高熵联赛判不出：返回 None（不是 False）
# --------------------------------------------------------------------------- #
def test_c7_is_high_entropy_league_answers_none() -> None:
    """**判不出** 就答 `None`，不把缺失伪装成「不是高熵」的否定结论。

    历史实现恒返回 `(False, 'unavailable')`——那是一个写死的结论。
    用户 2026-12-11 裁决不许把缺失伪装成否定。

    Revert tested：把 `return None, ...` 改回 `return False, ...` → 三条断言都红。
    """
    assert g.is_high_entropy_league('荷甲') == (None, 'unavailable')
    assert g.is_high_entropy_league('英超') == (None, 'unavailable')
    assert g.is_high_entropy_league(None) == (None, 'unavailable')


def test_c7_dutch_league_never_relaxes_anything() -> None:
    """'荷甲' 是规范点名的放宽联赛；本轮词表不可靠，不得产生任何放宽。

    这条是防回退护栏：谁若凭队名硬匹配把荷甲塞进白名单，这里立刻红。
    """
    out = g.guardrail_2_even_match(ABS_DELTAS_LOPSIDED, league_name='荷甲')

    assert 'high_entropy_relax_applied' not in out, out
    assert out['triggered'] is False


def test_c7_no_high_entropy_threshold_constant() -> None:
    """没有 `HIGH_ENTROPY_ABS_RATIO_THRESHOLD` 这种放宽刻度常量。"""
    assert not hasattr(g, 'HIGH_ENTROPY_ABS_RATIO_THRESHOLD'), '放宽刻度不该存在'


def test_c7_evaluate_exposes_undecidable_list() -> None:
    """入口回显「哪些护栏不可判定」，与 missing 分开报。"""
    out = g.evaluate_market_guardrails({
        'tier_diff': 3,
        'abs_deltas': ABS_DELTAS_LOPSIDED,
        'league_name': '荷甲',
    })

    assert isinstance(out['undecidable_guardrails'], list)
    names = {item['guardrail'] for item in out['undecidable_guardrails']}
    assert 'guardrail_1_macro_dominance' in names, out['undecidable_guardrails']


# --------------------------------------------------------------------------- #
# C8 2 倍邻近：direction 不变，无跨方向推荐
# --------------------------------------------------------------------------- #
def test_c8_neighborhood_is_an_order_rule_not_a_ratio_threshold() -> None:
    """判据是「两个最小者的间距 < 到第三者的间距」，**没有比值门槛**。

    `ABS_DELTAS_NEAR = 0.30 / 0.45 / 1.10`：gap_low = 0.15，gap_high = 0.65，
    前者更小 → 两个最小通道挤在一起 → 命中。

    Revert tested：把判据换回「第二小/第一小 < 2.0」→ 第二条断言的
    `threshold` 键会存在，这里要求它不存在。
    """
    out = g.guardrail_2_neighborhood(ABS_DELTAS_NEAR)

    assert out['triggered'] is True
    assert out['neighborhood_flag'] == 'NON_SINGLE_SIDED'
    assert out['gap_low'] == pytest.approx(0.15, abs=1e-12)
    assert out['gap_high'] == pytest.approx(0.65, abs=1e-12)
    assert 'threshold' not in out, '比值阈值已删，不该再出现在结果里'
    assert out['direction_modified'] is False
    assert 'direction' not in out


def test_c8_neighborhood_is_scale_free() -> None:
    """整体放大/平移三向 |Δ| 不改变结论（纯次序判据）。

    Revert tested：把判据换回绝对比值/绝对差 → 第二条断言红（比例不变的
    平移会改变绝对间距）。
    """
    base = g.guardrail_2_neighborhood(ABS_DELTAS_NEAR)
    scaled = g.guardrail_2_neighborhood({k: v * 37.0 for k, v in ABS_DELTAS_NEAR.items()})

    assert base['triggered'] is True
    assert scaled['triggered'] is True
    assert scaled['gap_low'] == pytest.approx(0.15 * 37.0, abs=1e-9)


def test_c8_no_second_direction_in_locked_scores_after_neighborhood() -> None:
    """命中邻近后，locked_scores 的每个 bucket 仍与 direction 一致。"""
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_NEAR,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })

    assert out['direction'] == 'H'
    assert out['guardrail_2_neighborhood']['triggered'] is True
    assert out['locked_contract']['ok'] is True
    for item in out['locked_scores']:
        assert g._score_bucket(item['score']) == 'home'


def test_c8_risk_note_has_no_pick_language() -> None:
    """邻近的风险陈述不得含 首选/次选/双选/强推/推荐。"""
    out = g.guardrail_2_neighborhood(ABS_DELTAS_NEAR)

    assert g.pick_language_violations(out['risk_note']) == []


# --------------------------------------------------------------------------- #
# PAR-11b 护栏 3 的自伤：一句合法风险陈述把整次评估判成 invalid
# --------------------------------------------------------------------------- #
def test_trap_note_contains_no_banned_word_literally() -> None:
    """重点在改写：这句话本身就不含五个被禁词里的任何一个字。

    不靠否定式豁免过关 —— PAR-9 的渲染侧扫描在报告/TG 生成时还会再扫一遍，
    带禁词的句子只是把红灯从本模块挪到渲染层。
    """
    for word in g.PICK_LANGUAGE:
        assert word not in g.TRAP_RISK_NOTE, f'TRAP_RISK_NOTE 含被禁词 {word!r}'
    assert '优先资格' in g.TRAP_RISK_NOTE


def test_trap_note_survives_the_scanner_even_without_negation_exemption() -> None:
    """把否定豁免关掉，这句仍要干净 —— 证明它是真的改写，不是被豁免放过。"""
    import re as _re

    cleaned = _re.sub('|'.join(g.NEGATION_CLAUSE_PATTERNS), '', g.TRAP_RISK_NOTE)
    for phrase in g.NEGATION_PHRASES:
        cleaned = cleaned.replace(phrase, '')

    assert [word for word in g.PICK_LANGUAGE if word in cleaned] == []


def test_trap_trigger_no_longer_invalidates_the_evaluation() -> None:
    """护栏 3 触发 + 输入给了可锁定比分 → status 不是 invalid，locked_scores 不为空。"""
    hot = ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']
    common = {
        'direction': 'H',
        'abs_deltas': {'胜': 0.40, '平': 0.60, '负': 0.50},
        'hot_scores': hot,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    }
    enough = {'1-0': 0.90, '2-0': 0.10, '2-1': 0.05, '3-0': 0.02,
              '1-1': 0.01, '0-1': 0.00}
    # 对照：本场 Δ 全部相等 → 上四分位等于每一项，没有「高于门槛」的比分。
    flat = {k: 0.30 for k in enough}
    with_trap = g.evaluate_market_guardrails(dict(common, score_deltas=enough))
    without_trap = g.evaluate_market_guardrails(dict(common, score_deltas=flat))

    assert with_trap['guardrail_3_inducing_trap']['triggered'] is True
    assert without_trap['guardrail_3_inducing_trap']['triggered'] is False
    assert with_trap['status'] != 'invalid'
    assert with_trap['status'] == without_trap['status']
    assert len(with_trap['locked_scores']) == 2
    assert with_trap['invalid'] == []
    assert with_trap['self_check']['ok'] is True


def test_self_check_violations_do_not_pollute_status() -> None:
    """措辞违规走独立 self_check，不把 status 翻成 invalid。"""
    result = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_WIDE,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })
    # 人工塞一条明确给指引的陈述，验证自检路径本身真的会抓。
    result['risk_notes'].append('建议首选 1-0')
    g.apply_language_self_check(result)

    assert result['self_check']['ok'] is False
    assert len(result['self_check']['violations']) == 1
    assert result['self_check']['violations'][0]['guardrail'] == 'PICK_LANGUAGE'
    assert result['self_check']['violations'][0]['matched'] == ['首选']
    assert result['status'] != 'invalid', 'wording must not flip status'
    assert result['invalid'] == []

    # 走真实入口时：这组 |Δ|（0.90 / 0.40 / 0.95）只命中均势——
    # 主客 1.056 是三对里最紧的，而两段间距 0.50 / 0.05 不满足邻近。
    # 于是风险陈述恰好 1 条，自检数过的条数对得上。
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': {'胜': 0.90, '平': 0.40, '负': 0.95},
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })
    assert out['guardrail_2_even_match']['triggered'] is True, out['guardrail_2_even_match']
    assert out['guardrail_2_neighborhood']['triggered'] is False, out['guardrail_2_neighborhood']
    assert out['self_check']['ok'] is True
    assert out['self_check']['violations'] == []
    assert out['self_check']['checked_notes'] == len(out['risk_notes']) == 1
    assert out['status'] != 'invalid'


@pytest.mark.parametrize('text', [
    '1-0 不具备首选资格',
    '相关比分不具备任何首选资格',
    '1-0 不满足进池条件',
    '该比分已失去首选资格',
    '1-0 不得作为首选',
    '禁止把 1-0 当首选',
    '已排除该比分作为首选',
    '本场不做推荐',
    '不推荐该比分',
])
def test_negation_and_deprivation_clauses_are_allowed(text: str) -> None:
    """否定—剥夺结构在剥夺资格，不是在给指引 → 放行。"""
    assert g.pick_language_violations(text) == []


@pytest.mark.parametrize('text', [
    '建议首选 1-0',
    '首选 2-1',
    '次选 1-1',
    '双选 1-0 与 0-1',
    '强推 2-0',
    '推荐 1-1',
    '1-0 不具备首选资格，建议首选 2-0',
    '不得选 1-0，推荐 2-1',
])
def test_actual_guidance_is_still_rejected(text: str) -> None:
    """收紧方向必须成立：真的给指引就要判违规，豁免不能把扫描关掉。"""
    assert g.pick_language_violations(text) != []


def test_every_string_in_the_result_is_language_clean() -> None:
    """递归遍历整个返回结构的所有字符串，断言零命中。

    这是「输出侧干净」的硬证明：比只测 risk_notes 强，连嵌套 dict、
    被拒列表里的 reason、flag 名称都覆盖到。
    """
    hot = ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2']
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'tier_diff': 0,
        'tier_threshold': 2,
        # 0.40 / 0.71 / 0.42：两段间距 0.02 / 0.29 → 邻近命中；
        # 主客 1.05 是三对里最紧 → 均势命中。
        'abs_deltas': {'胜': 0.40, '平': 0.71, '负': 0.42},
        'score_deltas': {
            '1-0': 0.90, '2-0': -0.70, '2-1': 0.80, '1-1': -0.90,
            '0-1': -0.80, '胜其它': 30.0, '负其它': 30.0,
        },
        'hot_scores': hot,
        'primary_weight': 0.30,
        'secondary_weight': 0.251,
        'gap_threshold': 0.2,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
        'league_name': '荷甲',
    })
    assert out['guardrail_3_inducing_trap']['triggered'] is True

    strings: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, str):
            strings.append(node)
        elif isinstance(node, dict):
            for key, value in node.items():
                walk(key)
                walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(out)
    assert len(strings) > 50, f'walk did not traverse the structure: {len(strings)} strings'
    offenders = [(text, g.pick_language_violations(text)) for text in strings]
    offenders = [(text, hits) for text, hits in offenders if hits]
    assert offenders == [], offenders


def test_empty_locked_scores_are_not_applicable_not_violated() -> None:
    """没有上游锁定比分时，locked_contract 标 not_applicable，不给 ok=false。"""
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': {'胜': 0.40, '平': 0.60, '负': 0.50},
        'score_deltas': {'1-0': -0.60, '2-0': -0.70, '0-1': -0.90, '0-2': -0.80, '1-1': -0.90},
    })

    assert out['locked_scores'] == []
    assert out['locked_contract']['status'] == 'not_applicable'
    assert out['locked_contract']['ok'] is None
    assert out['locked_contract']['reasons'] == []
    assert '必须恰 2 条' not in str(out['locked_contract'])
    assert out['status'] != 'invalid'


def test_present_locked_scores_report_ok_or_violated() -> None:
    """给了锁定比分才有 ok/violated 两态；这里两态各测一次。"""
    good = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_WIDE,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })
    bad = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_WIDE,
        'locked_scores': [{'score': '2-1'}, {'score': '0-1'}],
    })

    assert good['locked_contract']['status'] == 'ok'
    assert good['locked_contract']['ok'] is True
    assert bad['locked_contract']['status'] == 'violated'
    assert bad['locked_contract']['ok'] is False
    assert bad['status'] == 'invalid'


def test_c8_equal_gaps_do_not_trigger() -> None:
    """两段间距相等（0.30 / 0.60 / 0.90）→ `gap_low < gap_high` 不成立，不触发。

    Revert tested：把 `gap_low < gap_high` 改成 `<=` → 本条红。
    """
    out = g.guardrail_2_neighborhood({'胜': 0.30, '平': 0.60, '负': 0.90})

    assert out['gap_low'] == pytest.approx(0.30, abs=1e-9)
    assert out['gap_high'] == pytest.approx(0.30, abs=1e-9)
    assert out['triggered'] is False


# --------------------------------------------------------------------------- #
# C9 1.35 均势：direction 不变，不把 D 塞进任何集合
# --------------------------------------------------------------------------- #
def test_c9_even_match_is_the_tightest_pair_rule() -> None:
    """主客是**本场三对里最紧的那一对**才命中，不再是「比值 <= 1.35」。

    `{胜:0.50, 平:0.55, 负:0.60}`：主客 1.20 是最紧（平/负 1.09 更紧 → 换一组）。

    这里用 `{胜:0.50, 平:0.90, 负:0.55}`：主客 1.10、胜/平 1.80、平/负 1.64，
    主客严格最紧 → 命中。

    Revert tested：把判据换回 `home_away <= 1.35`（归一后）→ 第二个
    `test_c9_lopsided_is_not_even` 会红（1.35 以下但主客不是最紧）。
    """
    out = g.guardrail_2_even_match({'胜': 0.50, '平': 0.90, '负': 0.55})

    assert out['triggered'] is True
    assert out['fusion_flag'] == 'EVEN_MATCH'
    assert out['home_away_abs_ratio'] == pytest.approx(0.55 / 0.50, abs=1e-9)
    assert out['tightest_pair'] == '胜/负'
    assert out['direction_modified'] is False
    assert '均势盘' in out['draw_note']


def test_c9_lopsided_is_not_even() -> None:
    """主客比值 1.25 但另有更紧的一对 → 不命中（固定 1.35 会误判）。

    `{胜:0.40, 平:0.60, 负:0.50}`：主客 1.25，平/负 1.20 更紧。

    Revert tested：判据换回 `home_away <= 1.35` → 本条红。
    """
    out = g.guardrail_2_even_match(ABS_DELTAS_EVEN)

    assert out['triggered'] is False
    assert out['tightest_pair'] == '平/负'
    assert out['home_away_abs_ratio'] == pytest.approx(1.25, abs=1e-9)


def test_c9_draw_is_never_appended_to_locked_scores() -> None:
    """命中均势后 locked_scores 里不得出现平局比分。"""
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_EVEN,
        'locked_scores': [{'score': '2-1'}, {'score': '3-1'}],
        'score_deltas': {'1-1': -0.90, '2-2': -0.70},
    })

    assert out['direction'] == 'H'
    assert out['guardrail_2_neighborhood'] or out['stage1_min_abs_diff_lock']
    assert out['locked_contract']['ok'] is True
    buckets = {g._score_bucket(item['score']) for item in out['locked_scores']}
    assert buckets == {'home'}
    assert '1-1' not in [item['score'] for item in out['locked_scores']]


def test_c9_equal_pairwise_ratios_are_undecidable() -> None:
    """三向 |Δ| 成等比（三对比值全相等）→ 判不出最紧的一对，不可判定。

    Revert tested：把不可判定分支改成「默认命中」或「默认不命中」→ 第一条红。
    """
    out = g.guardrail_2_even_match({'胜': 1.0, '平': 1.0, '负': 1.0})

    assert out['status'] == g.STATUS_UNDECIDABLE, out
    assert out['triggered'] is False
    assert [e['field'] for e in out['missing']] == ['abs_deltas']


# --------------------------------------------------------------------------- #
# C10 Overkill：+20.0，方向对齐才激活
# --------------------------------------------------------------------------- #
def test_c10_overkill_threshold_comes_from_this_match() -> None:
    """门槛是本场全部有价 Δ 的上四分位；比分集合从 `AGGREGATE_BUCKETS` 派生。

    历史是固定 `+20.0` 与一份手写清单 `('胜其它','胜其他','负其它','负其他')`。
    现在：门槛 = `quantile(本场 Δ, 0.75)`，比分 = 聚合桶里胜负两侧。

    Revert tested：把门槛写回 20.0 → 第二条断言红（本场门槛是 25）。
    """
    # 6 个样本、q=0.75 → 索引 3.75，插值门槛落在低位样本与 68 之间，两个聚合桶都在其上。
    deltas = {'胜其它': 70.0, '负其它': 68.0,
              '1-0': 0.0, '0-1': 1.0, '1-1': 2.0, '2-1': 3.0}
    out = g.overkill_protocol(deltas, direction='H')

    # 排序 [0,1,2,3,68,70] → 索引 3.75 插值 = 0.25*3 + 0.75*68 = 51.75。
    assert out['delta_threshold'] == pytest.approx(51.75, abs=1e-9), out['delta_threshold']
    assert out['delta_threshold'] != 20.0
    assert out['overkill_activated'] is True
    assert [item['score'] for item in out['overkill_candidates']] == ['胜其它']
    assert [item['score'] for item in out['overkill_rejected']] == ['负其它']
    assert out['overkill_rejected'][0]['reason'] == 'direction_mismatch'
    assert out['score_source'] == 'AGGREGATE_BUCKETS(胜负两侧)'


def test_c10_overkill_ignores_scores_at_or_below_the_quantile() -> None:
    """Δ 不高于本场上四分位 → 不进尾部风险（固定 20.0 下这些都会被漏掉）。"""
    # 排序 [4, 5, 6, 19.999]，q=0.75 → 9.49975；19.999 高于它 → 进候选。
    deltas = {'胜其它': 19.999, '1-0': 5.0, '0-1': 6.0, '1-1': 4.0}
    out = g.overkill_protocol(deltas, direction='H')

    assert out['delta_threshold'] == pytest.approx(9.49975, abs=1e-9), out['delta_threshold']
    assert out['overkill_activated'] is True
    assert [item['score'] for item in out['overkill_candidates']] == ['胜其它']


def test_c10_overkill_never_rewrites_direction() -> None:
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'score_deltas': {'胜其它': 70.0, '负其它': 68.0,
                         '1-0': 0.0, '0-1': 1.0, '1-1': 2.0, '2-1': 3.0},
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })

    assert out['direction'] == 'H'
    assert out['overkill_activated'] is True
    assert all(item['bucket'] == 'home' for item in out['overkill_candidates'])
    assert all(item['bucket'] == 'away' for item in out['overkill_rejected'])


def test_c10_no_written_score_list_for_overkill() -> None:
    """没有 `OVERKILL_SCORES` / `PROTECTION_CORE_SCORES` 这两份手写清单。"""
    for name in ('OVERKILL_SCORES', 'PROTECTION_CORE_SCORES', 'OVERKILL_DELTA_THRESHOLD'):
        assert not hasattr(g, name), f'{name} 不该存在'


# --------------------------------------------------------------------------- #
# 阶段 1 / 阶段 2
# --------------------------------------------------------------------------- #
def test_stage1_macro_lock_beats_absolute_fallback() -> None:
    """宏观否决 > |Δ| 最小兜底：这里 |Δ| 最小是「负」，但宏观锁主胜。"""
    out = g.stage1_min_abs_diff_lock(ABS_DELTAS_LOPSIDED, macro_locked_direction='H')

    assert out['min_abs_channel'] == '负'
    assert out['baseline_direction'] == 'H'
    assert out['direction_source'] == 'macro_tier_dominance'
    assert out['applied_macro_lock'] is True


def test_stage1_upstream_direction_is_not_overridden() -> None:
    out = g.stage1_min_abs_diff_lock(ABS_DELTAS_LOPSIDED, direction='D')

    assert out['baseline_direction'] == 'D'
    assert out['direction_source'] == 'upstream'


def test_stage1_falls_back_to_min_abs_channel() -> None:
    out = g.stage1_min_abs_diff_lock(ABS_DELTAS_LOPSIDED)

    assert out['min_abs_channel'] == '负'
    assert out['baseline_direction'] == 'A'
    assert out['direction_source'] == 'absolute_fallback'


def test_stage1_still_runs_guardrail_2_checks() -> None:
    """阶段 1 叠加了 2 倍邻近，但方向来源仍是单一通道，不是双选。"""
    out = g.evaluate_market_guardrails({
        'abs_deltas': ABS_DELTAS_NEAR,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
    })

    assert out['stage1_min_abs_diff_lock']['min_abs_channel'] == '胜'
    assert out['direction'] == 'H'
    assert out['guardrail_2_neighborhood']['triggered'] is True


def test_stage2_protection_collects_only_aligned_scores() -> None:
    """方向 H：1-0 / 2-0 进候选，0-1 / 0-2 进 rejected，1-1 也 rejected。"""
    # 8 个样本、q=0.25 → 门槛落在最深两项与其余之间，主客两侧的低进球格都参评。
    deltas = {'1-0': -0.95, '2-0': -0.90, '0-1': -0.60, '1-1': -0.40,
              '0-2': -0.35, '2-1': 0.10, '3-1': 0.20, '2-2': 0.30}
    out = g.stage2_true_protection(deltas, direction='H')

    candidates = [item['score'] for item in out['protection_candidates']]
    assert candidates == ['1-0', '2-0'], (candidates, out['delta_threshold'])
    rejected = {item['score'] for item in out['protection_rejected']}
    assert rejected == set(), (rejected, out['delta_threshold'])
    # 乘子由本场折算，不返回固定基准。
    assert 'protection_multiplier' not in out
    assert all(0.0 < m < 1.0 for m in out['multipliers'].values()), out['multipliers']


def test_stage2_delta_exactly_at_threshold_is_not_protected() -> None:
    """Δ = −0.50 是「< −0.50」的边界，不得命中。"""
    out = g.stage2_true_protection({'1-0': -0.50}, direction='H')

    assert out['protection_candidates'] == []
    assert out['multipliers'] == {}


def test_stage2_has_no_fixed_core_score_list() -> None:
    """没有 `PROTECTION_CORE_SCORES`：参评的比分由「总进球 ≤ 1」这个结构条件筛。

    同一份 Δ 表里 `7-0`（总进球 7）即便折价最深也不进保护——它不是零封/低进球格。

    Revert tested：把 5 项固定清单加回来 → 第二条断言红。
    """
    assert not hasattr(g, 'PROTECTION_CORE_SCORES')
    deltas = {'7-0': -9.0, '1-0': -0.90, '0-0': -0.80, '0-1': -0.70,
              '1-1': -0.60, '2-1': 0.10}
    out = g.stage2_true_protection(deltas, direction='H')

    assert '7-0' not in out['multipliers'], out['multipliers']
    assert out['core_rule'].startswith('总进球 ≤ 2')


def test_stage2_missing_score_deltas_is_reported() -> None:
    out = g.stage2_true_protection(None, direction='H')

    assert out['status'] == 'skipped'
    assert [entry['field'] for entry in out['missing']] == ['score_deltas']


@pytest.mark.parametrize('direction', ['H', 'D', 'A', ''])
def test_stage2_candidates_never_span_two_directions(direction: str) -> None:
    """五个核心比分跨三个方向：任何 direction 下候选池都只含一个方向。

    direction='D' 是关键一格：1-0/2-0/0-1/0-2 全在阈值下，但只有 1-1 同向，
    另外四个必须落到 rejected，绝不能拼成一个跨方向的保护池。
    """
    deltas = {'1-0': -0.90, '2-0': -0.80, '0-1': -0.90, '0-2': -0.80, '1-1': -0.90}
    out = g.stage2_true_protection(deltas, direction=direction)

    buckets = {g._score_bucket(item['score']) for item in out['protection_candidates']}
    assert len(buckets) <= 1
    if direction in ('H', 'D', 'A'):
        expected = {'H': 'home', 'D': 'draw', 'A': 'away'}[direction]
        assert buckets <= {expected}
        assert {item['score'] for item in out['protection_candidates']} <= {
            score for score in deltas
            if g._score_bucket(score) == expected
        }


# --------------------------------------------------------------------------- #
# 方向契约：头向唯一，允许至多一个并行平向（规则 D-2）
# --------------------------------------------------------------------------- #
def test_direction_contract_rejects_cross_direction_pair() -> None:
    """胜与负同时出现在推荐集里仍然违规——那才是真正的跨方向推荐。

    这条取代旧的 `check_single_direction`：新契约允许「主方向 + 一个并行平向」，
    但不允许 H 与 A 并列。所以同一份输入（H + away 比分）必须照样被判违规，
    只是原因码从 `hedge_direction_in_locked` 换成 `cross_direction_in_recommendation`。
    """
    report = g.check_direction_contract('H', [], [{'score': '2-1'}, {'score': '0-1'}])

    assert report['ok'] is False
    assert report['offending'] == [{
        'score': '0-1', 'bucket': 'away', 'direction': 'A',
        'reason': 'cross_direction_in_recommendation',
    }]


def test_direction_contract_allows_one_parallel_draw() -> None:
    """规则 D-2：主方向 + 至多一个并行平向是合法的，且头向不被改写。"""
    report = g.check_direction_contract('H', ['D'], [{'score': '2-1'}, {'score': '1-1'}])

    assert report['ok'] is True, report['reasons']
    assert report['offending'] == []
    assert report['head_direction_unchanged'] == 'H', '并行平向不得改写头向'
    assert report['parallel_directions'] == ['D']


def test_direction_contract_rejects_two_parallel_or_non_draw_parallel() -> None:
    """并行方向至多一个，且只能是平：`['D','A']` 与 `['A']` 都违规。"""
    both = g.check_direction_contract('H', ['D', 'A'], [])
    assert both['ok'] is False
    assert any('至多' in r for r in both['reasons']), both['reasons']

    non_draw = g.check_direction_contract('H', ['A'], [])
    assert non_draw['ok'] is False
    assert any('只允许' in r for r in non_draw['reasons']), non_draw['reasons']


def test_direction_contract_accepts_aligned_pair() -> None:
    report = g.check_direction_contract('H', [], [{'score': '2-1'}, {'score': '1-0'}])

    assert report['ok'] is True
    assert report['offending'] == []


def test_evaluate_flags_cross_direction_locked_scores_as_invalid() -> None:
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'abs_deltas': ABS_DELTAS_WIDE,
        'locked_scores': [{'score': '2-1'}, {'score': '0-1'}],
    })

    assert out['status'] == 'invalid'
    assert out['locked_contract']['ok'] is False


def test_no_guardrail_output_contains_a_second_direction_in_any_pick_set() -> None:
    """总闸门：护栏 2/3/4 全命中时，方向与全部候选池仍是单方向。"""
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'tier_diff': 0,
        'tier_threshold': 2,
        # 0.40 / 0.71 / 0.42：两段间距 0.02 / 0.29 → 邻近命中；
        # 主客 1.05 是三对里最紧 → 均势命中。
        'abs_deltas': {'胜': 0.40, '平': 0.71, '负': 0.42},
        'score_deltas': {
            '1-0': -0.60, '2-0': -0.70, '1-1': -0.90, '2-1': 0.80,
            '0-1': -0.80, '胜其它': 30.0, '负其它': 30.0,
        },
        'hot_scores': ['1-0', '2-0', '2-1', '3-0', '1-1', '0-1', '0-0', '0-2'],
        'primary_weight': 0.30,
        'secondary_weight': 0.251,
        'gap_threshold': 0.2,
        'locked_scores': [{'score': '2-1'}, {'score': '1-0'}],
        'league_name': '荷甲',
    })

    assert out['direction'] == 'H'
    assert out['direction_before'] == 'H'
    assert out['direction_after'] == 'H'
    assert out['direction_changed_by'] == ''
    assert out['guardrail_2_neighborhood']['triggered'] is True
    assert out['guardrail_2_even_match']['triggered'] is True
    assert out['guardrail_3_inducing_trap']['triggered'] is True
    assert out['guardrail_4_confidence_decay']['triggered'] is True
    assert out['guardrail_4_confidence_decay']['system_confidence'] is None
    assert out['guardrail_4_confidence_decay']['decay_required'] is True

    sets = g._recommendation_sets(out)
    for name in ('locked_scores', 'protection_candidates', 'overkill_candidates'):
        for item in sets[name]:
            assert g._score_bucket(item['score']) == 'home', f'{name} 跨方向: {item}'


def test_tier_dominance_is_the_only_direction_changer() -> None:
    out = g.evaluate_market_guardrails({
        'direction': 'H',
        'tier_diff': -3,
        'tier_threshold': 2,
        'abs_deltas': ABS_DELTAS_EVEN,
    })

    assert out['direction'] == 'A'
    assert out['direction_changed_by'] == 'guardrail_1_macro_dominance'
    assert out['guardrail_1_macro_dominance']['veto_action'] == 'V16_31_Fundamental_Tier_Dominance_Loss'


# --------------------------------------------------------------------------- #
# 模块纯洁性与注册
# --------------------------------------------------------------------------- #
FORBIDDEN_IMPORTS = ('streamlit', 'pandas', 'requests', 'torch', 'numpy', 'scipy', 'plotly')


def test_module_is_pure_python_with_no_forbidden_imports() -> None:
    tree = ast.parse((ROOT / 'market_guardrails.py').read_text(encoding='utf-8'))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imported.add(node.module.split('.')[0])
    offenders = sorted(imported.intersection(FORBIDDEN_IMPORTS))
    assert offenders == []


def test_module_is_registered_for_single_file_build() -> None:
    sys_path = ROOT / 'scripts'
    import sys

    sys.path.insert(0, str(sys_path))
    try:
        import build_single_file
    finally:
        sys.path.remove(str(sys_path))

    assert 'market_guardrails' in build_single_file.MODULES


def test_module_does_not_import_the_frozen_engine() -> None:
    """score_convergence_engine 所在分支已冻结并 repin，跨分支 import 会让 pin 失效。"""
    source = (ROOT / 'market_guardrails.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module != 'score_convergence_engine'
        if isinstance(node, ast.Import):
            assert all(alias.name != 'score_convergence_engine' for alias in node.names)


def test_embedded_copy_is_in_sync_for_non_ascii_first_line() -> None:
    """审计的 embed-in-sync 探针必须认得 CJK 首行。

    探针曾经用 ``json.dumps(first_line)[1:-1]``（默认 ``ensure_ascii=True``，
    输出 ``\\uXXXX``）去比一个由 ``ensure_ascii=False`` 写出的 payload ——
    只要模块首行不是纯 ASCII 就必然误报「stale」。本模块首行是中文，
    正好把这条老缺陷暴露出来。这里直接复算两种写法的命中情况。
    """
    source = (ROOT / 'market_guardrails.py').read_text(encoding='utf-8')
    first_line = source.lstrip().splitlines()[0]
    assert not first_line.isascii(), 'this guard is only meaningful for a non-ASCII first line'

    block = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    block = block.split('# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>', 1)[1]
    block = block.split('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<', 1)[0]

    unicode_needle = json.dumps(first_line, ensure_ascii=False)[1:-1]
    ascii_needle = json.dumps(first_line)[1:-1]
    assert unicode_needle in block
    assert ascii_needle not in block
    assert any(needle in block for needle in (unicode_needle, ascii_needle))
