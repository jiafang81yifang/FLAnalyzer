"""侧别反推的两条不变量：**门槛来自本场分布**、**不给空组当侧别**。

## 这一份为什么被重写

原文件钉的是 v3 原文判据 `dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2` 的
逐值行为。用户 2026-12-11 第 4 条把这两个数判为「与场次无关的固定刻度」，
要求改为本场 `dev_delta` 与计数差的分位阈值。判据一变，原来那些「边界值
0.5 / 2」用例就没有被测对象了，所以整份重写；**保留下来的是当时实测出来的
另一条缺陷**：判据倾向的那一侧可能是空组，空组给不出任何比分。

## 现在的判据（`calibrate_side_thresholds`）

* **偏离度轴**：本方向全部有价比分的 `|Δ|`，门槛取其**上四分位**；判据是
  该方向平均 `|Δ|` 严格大于该分位——折价整体偏深，而不是被个别比分拉着。
  逐比分 `|Δ|` 不齐时整场退成「三向 `deviation` 的上四分位」这一档，
  `dev_caliber` 写明用了哪一档（一档判定只用一个口径）。
* **项数轴**：三向 `市短项数 − 市热项数` 的上四分位，判据同样严格大于。

两轴任一成立即倾市短，否则倾市热。门槛标不出时给「未定」，不回落默认侧别。

## 覆盖要求（每条都能在对应守卫被拿掉时变红）

- 同一组计数，只换本场 `|Δ|` 分布 → 门槛不同、判侧结论可以相反
- 空组不当选：判据倾向空侧时回落到另一侧
- 两侧都空 → 未定
- 门槛不可标定 → 未定，且点名缺什么
- 端到端：侧别不可判时 `degraded=True` 且 `missing` 点名
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3


def _comparison(short_win: int = 1, hot_win: int = 3,
                short_draw: int = 1, hot_draw: int = 1,
                short_loss: int = 1, hot_loss: int = 1) -> dict:
    """三向 (市短, 市热) 项数 → `compare_short_vs_hot_counts` 的形状。"""
    pairs = {'胜': (short_win, hot_win),
             '平': (short_draw, hot_draw),
             '负': (short_loss, hot_loss)}
    out = {}
    for d, (s_cnt, h_cnt) in pairs.items():
        out[d] = {
            'short_count': s_cnt,
            'hot_count': h_cnt,
            'combined_sum': s_cnt + h_cnt,
            'short_minus_hot': s_cnt - h_cnt,
            'hot_minus_short': h_cnt - s_cnt,
        }
    return out


def _metrics(abs_win, abs_draw, abs_loss) -> dict:
    out = {}
    for d, values in (('胜', abs_win), ('平', abs_draw), ('负', abs_loss)):
        if values is None:
            continue
        out[d] = {
            'signed_diff': -sum(values) / len(values),
            'deviation': sum(values) / len(values),
            'abs_deltas': list(values),
        }
    return out


def _judge(direction: str, short_cnt: int, hot_cnt: int, *,
           deviation: float, thresholds: dict, avg_deviation: float = 0.0,
           signed_diff: float = 0.0):
    return v3._judge_matrix_from_direction(
        direction=direction,
        short_cnt=short_cnt,
        hot_cnt=hot_cnt,
        signed_diff=signed_diff,
        deviation=deviation,
        avg_deviation=avg_deviation,
        side_thresholds=thresholds,
    )


# --------------------------------------------------------------------------- #
# 1. 门槛来自本场：同样的计数，换 |Δ| 分布就换结论
# --------------------------------------------------------------------------- #
def test_side_threshold_is_calibrated_from_this_matches_own_distribution() -> None:
    """同一组项数、同一个 `deviation`，两个场次的 `|Δ|` 分布不同 → 结论相反。

    Revert tested：把门槛换回固定 0.5（旧 `dev_delta >= 0.5`）→ 第二条断言红。
    """
    comp = _comparison(short_win=1, hot_win=3)
    low_bar = v3.calibrate_side_thresholds(
        comp, _metrics([1.0, 1.0, 1.0, 9.0], [2.0, 2.0], [2.0, 2.0]))
    high_bar = v3.calibrate_side_thresholds(
        comp, _metrics([4.0, 4.0, 4.0, 4.2], [1.0, 1.0], [1.0, 1.0]))

    assert low_bar['available'] is True, low_bar
    assert high_bar['available'] is True, high_bar
    assert low_bar['dev_caliber'] == 'within_direction', low_bar
    assert low_bar['dev_bar']['胜'] != high_bar['dev_bar']['胜'], (
        low_bar['dev_bar'], high_bar['dev_bar'])

    # 同一 deviation=4.05：A 场门槛 3.0（超过 → 倾市短）；B 场门槛 4.15（未超过）。
    side_a, _, _ = _judge('胜', 1, 3, deviation=4.05, thresholds=low_bar)
    side_b, _, _ = _judge('胜', 1, 3, deviation=4.05, thresholds=high_bar)
    assert side_a == '市短', (side_a, low_bar['dev_bar'])
    assert side_b == '市热', (side_b, high_bar['dev_bar'])


def test_side_count_axis_is_strictly_greater_than_the_three_way_quantile() -> None:
    """项数轴门槛是三向短热项数差的上四分位，且必须**严格大于**。

    三向差为 {+2, 0, −2} → 上四分位 +1.0。胜向差 +2 > 1.0 倾市短；
    差恰好 1.0 不倾市短。

    Revert tested：把严格大于改成 `>=` → 第二条断言红。
    """
    comp = _comparison(short_win=3, hot_win=1,
                       short_draw=1, hot_draw=1,
                       short_loss=1, hot_loss=3)
    thr = v3.calibrate_side_thresholds(
        comp, _metrics([1.0, 1.0], [1.0, 1.0], [1.0, 1.0]))
    assert thr['count_gap'] == {'胜': 2, '平': 0, '负': -2}, thr
    assert thr['count_threshold'] == 1.0, thr

    side, reason, _ = _judge('胜', 3, 1, deviation=1.0, thresholds=thr)
    assert side == '市短', (side, reason)
    assert '上四分位' in reason, reason

    equal, _, _ = _judge('胜', 2, 1, deviation=1.0, thresholds=thr)
    assert equal == '市热', equal


# --------------------------------------------------------------------------- #
# 2. 空组不当选：判据倾向空侧时回落到另一侧
# --------------------------------------------------------------------------- #
def test_empty_short_side_falls_back_to_hot() -> None:
    """市短组 0 项时，即使两轴都倾向市短，也必须回落到市热。

    下游按「市短·负」取比分必然取空 —— 侧别说的是「比分更易出自哪一侧」，
    一个空组不可能给出任何比分。
    """
    comp = _comparison(short_win=0, hot_win=5)
    # 胜向 |Δ| = [1,1,1,9]：上四分位 3.0；均值 5.0 > 3.0 → 倾向市短，
    # 但市短组 0 项，必须回落到市热。
    thr = v3.calibrate_side_thresholds(
        comp, _metrics([1.0, 1.0, 1.0, 9.0], [1.0, 1.0], [1.0, 1.0]))
    assert thr['dev_bar']['胜'] == 3.0, thr
    side, reason, pool = _judge('胜', 0, 5, deviation=5.0, thresholds=thr)
    assert side == '市热', f'短0/热5 返回了 {side!r}；市短组 0 项'
    assert pool is None
    assert '0 项' in reason, f'理由没说明为什么回落：{reason}'


def test_empty_hot_side_falls_back_to_short() -> None:
    """市热组 0 项时必须回落到市短。"""
    # 胜向短热差 +1，三向差 {+1, +5, +3} → 项数门槛 4.0，不达标；
    # 偏离度均值 6.0 也不严格大于本向上四分位 6.0。判据倾向**市热**，
    # 但市热组 0 项 → 回落到市短。
    comp = _comparison(short_win=1, hot_win=0,
                       short_draw=5, hot_draw=0,
                       short_loss=3, hot_loss=0)
    thr = v3.calibrate_side_thresholds(
        comp, _metrics([5.0, 5.0, 5.0, 9.0], [1.0, 1.0], [1.0, 1.0]))
    assert thr['available'] is True, thr
    assert thr['count_threshold'] == 4.0, thr
    assert thr['dev_bar']['胜'] == 6.0, thr
    side, reason, pool = _judge('胜', 1, 0, deviation=6.0, thresholds=thr)
    assert side == '市短', f'短1/热0 返回了 {side!r}；市热组 0 项'
    assert pool is None
    assert '0 项' in reason, reason


@pytest.mark.parametrize('direction', ['胜', '负'])
def test_both_sides_empty_returns_undecided(direction) -> None:
    """两侧都 0 项 → `未定`，绝不硬选一侧。"""
    comp = _comparison(short_win=0, hot_win=0)
    thr = v3.calibrate_side_thresholds(
        comp, _metrics([1.0, 1.0], [1.0, 1.0], [1.0, 1.0]))
    side, reason, pool = _judge(direction, 0, 0, deviation=5.0, thresholds=thr)
    assert side == '未定', f'{direction} 两侧都空却返回 {side!r}'
    assert pool is None
    assert '均 0 项' in reason, reason


# --------------------------------------------------------------------------- #
# 3. 门槛标不出 → 未定 + 点名
# --------------------------------------------------------------------------- #
def test_side_is_undecided_when_the_thresholds_cannot_be_calibrated() -> None:
    """两轴都标不出时给「未定」，不回落默认侧别、也不退化成「两侧都显著」。

    Revert tested：把不可标定分支改成默认倾市热 → 第一条断言红。
    """
    comp = _comparison(short_win=1, hot_win=1,
                       short_draw=1, hot_draw=1,
                       short_loss=1, hot_loss=1)   # 三向项数差全 0
    thr = v3.calibrate_side_thresholds(comp, _metrics(None, None, None))
    assert thr['available'] is False, thr
    assert thr['missing'], thr
    side, reason, pool = _judge('胜', 1, 1, deviation=1.0, thresholds=thr)
    assert side == '未定', (side, reason)
    assert pool is None
    assert '不可标定' in reason, reason


def test_deviation_axis_falls_back_to_three_way_when_per_score_deltas_are_missing() -> None:
    """逐比分 `|Δ|` 不齐时，偏离度轴**整体退到三向 deviation 口径**并写明。

    一档判定只用一个口径：只要有一个方向拿不到逐比分 `|Δ|` 分布，整场就退成
    「三向 deviation 的上四分位」，不会同一场里三个方向各用一套。

    Revert tested：去掉退档（缺分布的方向按「无门槛」放行）→ `dev_caliber`
    恒为 `within_direction`，第一条断言红。
    """
    comp = _comparison()
    metrics = _metrics([1.0, 1.0], [2.0, 2.0], [3.0, 3.0])
    metrics['负'].pop('abs_deltas')   # 均值在、分布不在
    thr = v3.calibrate_side_thresholds(comp, metrics)
    assert thr['dev_caliber'] == 'three_way', thr
    assert set(thr['dev_bar']) == {'胜', '平', '负'}, thr
    assert len(set(thr['dev_bar'].values())) == 1, thr


# --------------------------------------------------------------------------- #
# 4. 端到端：侧别不可判 → degraded + missing 点名
# --------------------------------------------------------------------------- #
def test_side_undecided_marks_degraded_end_to_end() -> None:
    """方向已定但侧别不可判 → `degraded=True` + `missing` 点名，不静默。

    三向「市短−市热」都等于 +1 → 项数轴退化；三向 deviation 都等于 5.0 →
    偏离度轴（退档口径）也退化。两轴都标不出 → 侧别不可判。方向仍能定出
    （负向同向和 5 > 胜/平各 3）。
    """
    metrics = {
        '胜': {'signed_diff': -5.0, 'deviation': 5.0, 'abs_deltas': [5.0]},
        '平': {'signed_diff': -5.0, 'deviation': 5.0, 'abs_deltas': [5.0]},
        '负': {'signed_diff': -5.0, 'deviation': 5.0, 'abs_deltas': [5.0]},
    }
    short = {'胜': ['3-1', '4-0'], '平': ['0-0', '1-1'], '负': ['0-1', '0-2', '0-3']}
    hot = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2', '1-3']}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == '负', res.predicted_direction
    assert res.likely_matrix == '未定', res.likely_matrix
    assert res.degraded is True, '侧别不可判却没标 degraded'
    assert any('侧别不可判' in m for m in (res.missing or [])), res.missing

    contract = v3.to_attribution_contract(res)
    assert contract['direction'] == '负', contract
    assert contract['from_counts'] is True, contract
    assert contract['side'] == '', contract
    assert contract['counts'] == {'胜': 0, '平': 0, '负': 0}, contract
