"""侧别反推的**可达性**守卫：不给空组当侧别。

## 这个缺陷是什么

`_judge_matrix_from_direction` 在胜/负方向上按 v3 原文判据
`dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2` 判「更倾向市短还是市热」，
但**从不问那一侧组内有没有项**。实测（`dbd1934` 上同样复现，不是本 PR 引入）：

| 输入 | 修前返回 | 问题 |
|---|---|---|
| 短 0 / 热 13 / dev_delta=+112.90 | 市短 | 负向市短组 0 项 |
| 短 0 / 热 5 / dev_delta=+20.00 | 市短 | 胜向市短组 0 项 |
| 短 1 / 热 0 / dev_delta=-5.00 | 市热 | 市热组 0 项 |
| 短 0 / 热 1 / dev_delta=+10.00 | 市短 | 市短组 0 项 |

下游按「市短·负」去取比分必然取空 —— 侧别说的是「比分更易出自哪一侧」，
一个空组不可能给出任何比分。措辞还写成「短项(0)较多」，自相矛盾。

## 修法（判据不动，只加可达性约束）

`dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2` **原样保留**（那是 v3 的判侧规则）。
在它之后加一道：

1. 判据倾向的那一侧有项 → 用它（行为不变）；
2. 那一侧 0 项、另一侧有项 → 回落到另一侧；
3. 两侧都 0 → 返回 `未定`，由调用方标 `degraded` 并点名。

理由行同时改成「说出是哪条判据触发的」，不允许出现「短项(0)较多」这种读数。

## 覆盖要求（每条都能在守卫被拿掉时变红）

- 短 0 / 热 N 且 dev_delta 大 → 市热（**不是**市短）
- 短 N / 热 0 → 市短
- 两侧都 0 → 未定
- 正常双侧非空时判据结果不变（防回归）
- 理由行不许自相矛盾
- 端到端：两侧都 0 时 `degraded=True` 且 `missing` 点名
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3


def _judge(direction: str, short_cnt: int, hot_cnt: int, *,
           deviation: float, avg_deviation: float, signed_diff: float = 0.0):
    return v3._judge_matrix_from_direction(
        direction=direction,
        short_cnt=short_cnt,
        hot_cnt=hot_cnt,
        signed_diff=signed_diff,
        deviation=deviation,
        avg_deviation=avg_deviation,
    )


# --------------------------------------------------------------------------- #
# 1. 短 0 / 热 N 且 dev_delta 大 → 市热（空组不当选）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('direction,hot_cnt,deviation,avg_deviation', [
    ('负', 13, 188.11, 75.21),   # dev_delta = +112.90，判据倾向市短
    ('胜', 5, 30.00, 10.00),     # dev_delta = +20.00
    ('胜', 1, 10.00, 0.00),      # dev_delta = +10.00
])
def test_empty_short_side_falls_back_to_hot(direction, hot_cnt, deviation, avg_deviation) -> None:
    """市短组 0 项时，即使 `dev_delta >= 0.5` 倾向市短，也必须回落到市热。

    修前这里返回「市短」，下游按「市短·负」取比分取到空集。
    """
    side, reason, pool = _judge(
        direction, 0, hot_cnt, deviation=deviation, avg_deviation=avg_deviation,
    )
    assert side == '市热', f'{direction} 短0/热{hot_cnt} 返回了 {side!r}；市短组 0 项'
    assert pool is None
    assert '0 项' in reason, f'理由没说明为什么回落：{reason}'


# --------------------------------------------------------------------------- #
# 2. 短 N / 热 0 → 市短（另一侧空）
# --------------------------------------------------------------------------- #
# 注意：`short_cnt` 必须 <= 1，否则 `(short-hot) >= 2` 会让判据本身去选非空的
# 市短侧 —— 那就测不到回落路径了。这里只放「判据确实指向空侧」的输入。
@pytest.mark.parametrize('direction,short_cnt,deviation,avg_deviation', [
    ('负', 1, 0.0, 5.0),         # dev_delta = -5.00，判据倾向市热，但市热 0 项
    ('胜', 1, 0.0, 5.0),
    ('负', 1, 1.0, 1.0),         # dev_delta = 0，判据倾向市热
])
def test_empty_hot_side_falls_back_to_short(direction, short_cnt, deviation, avg_deviation) -> None:
    """市热组 0 项时必须回落到市短。"""
    side, reason, pool = _judge(
        direction, short_cnt, 0, deviation=deviation, avg_deviation=avg_deviation,
    )
    assert side == '市短', f'{direction} 短{short_cnt}/热0 返回了 {side!r}；市热组 0 项'
    assert pool is None
    assert '0 项' in reason, reason


# --------------------------------------------------------------------------- #
# 3. 两侧都 0 → 未定（不猜）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('direction,deviation,avg_deviation', [
    ('胜', 5.0, 0.0),
    ('负', 5.0, 0.0),
    ('胜', 0.0, 5.0),
    ('负', 0.0, 0.0),
])
def test_both_sides_empty_returns_undecided(direction, deviation, avg_deviation) -> None:
    """两侧都 0 项 → `未定`，绝不硬选一侧。"""
    side, reason, pool = _judge(
        direction, 0, 0, deviation=deviation, avg_deviation=avg_deviation,
    )
    assert side == '未定', f'{direction} 两侧都空却返回 {side!r}'
    assert pool is None
    assert '均 0 项' in reason, reason


# --------------------------------------------------------------------------- #
# 4. 正常双侧非空时，判据结果**不变**（防回归）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('direction,short_cnt,hot_cnt,deviation,avg_deviation,expected', [
    # dev_delta >= 0.5 → 市短
    ('胜', 1, 3, 1.0, 0.0, '市短'),
    ('负', 3, 1, 1.0, 0.0, '市短'),
    ('胜', 2, 2, 0.6, 0.0, '市短'),
    # 紧贴阈值下沿：把判据从 0.5 改成 0.6/0.51 时这条会红（实测过：
    # 早先一组用例最小值取 0.6，判据被改成 >=0.6 时全套仍绿 —— 没牙）。
    ('胜', 3, 2, 0.55, 0.0, '市短'),
    ('负', 2, 2, 0.5, 0.0, '市短'),   # 恰好等于 0.5 也算（>=）
    # (short - hot) >= 2 → 市短
    ('胜', 5, 2, 0.0, 1.0, '市短'),
    ('负', 4, 1, 0.0, 0.0, '市短'),
    # 项数差恰好 2（阈值下沿）：把 2 改成 3 时这条会红。
    # 实测：早先用例的差都是 3，判据改成 >=3 时全套仍绿 —— 没牙。
    ('胜', 3, 1, 0.0, 1.0, '市短'),   # 3-1=2，dev_delta=-1
    ('负', 3, 1, 0.0, 0.0, '市短'),   # 3-1=2，热组非空（走判据而非回落）
    # 两条都不满足 → 市热
    ('胜', 1, 3, 0.0, 1.0, '市热'),
    ('负', 2, 2, 0.4, 0.0, '市热'),
    ('胜', 3, 2, 0.0, 0.0, '市热'),   # 差 1 < 2 且 dev_delta = 0
])
def test_rule_is_unchanged_when_both_sides_are_non_empty(
    direction, short_cnt, hot_cnt, deviation, avg_deviation, expected,
) -> None:
    """两侧都有项时，判据 `dev_delta >= 0.5 or (short-hot) >= 2` 的结果必须与原文一致。

    这条是防回归：加可达性约束时若不小心动了判据本身，这里会红。
    """
    side, _reason, _pool = _judge(
        direction, short_cnt, hot_cnt, deviation=deviation, avg_deviation=avg_deviation,
    )
    assert side == expected, (
        f'{direction} 短{short_cnt}/热{hot_cnt} dev_delta={deviation - avg_deviation:+.2f} '
        f'期望 {expected}，实际 {side}'
    )


# --------------------------------------------------------------------------- #
# 5. 理由行不许自相矛盾
# --------------------------------------------------------------------------- #
def test_reason_never_claims_a_count_advantage_that_does_not_hold() -> None:
    """短 1 / 热 3、判据靠 dev_delta 触发时，理由**不许**写「短项较多」。

    实测修前一版写过「短项(1)多于热项(3)」—— 与数字直接矛盾。
    """
    side, reason, _ = _judge('胜', 1, 3, deviation=1.0, avg_deviation=0.0)
    assert side == '市短'
    assert '多于热项' not in reason, f'理由声称数量占优但 1 < 3：{reason}'
    assert '未达显著占优' in reason, (
        f'理由应说明是偏离度触发、短项未显著占优：{reason}'
    )


def test_reason_never_writes_zero_item_side_as_the_winner() -> None:
    """修前出现过「且短项(0)较多」这类读数；现在不允许。"""
    _side, reason, _ = _judge('负', 0, 13, deviation=188.11, avg_deviation=75.21)
    assert '短项(0)较多' not in reason, reason
    assert '较多' not in reason or '0 项' in reason, reason


# --------------------------------------------------------------------------- #
# 6. 端到端：两侧都 0 时 degraded + missing 点名
# --------------------------------------------------------------------------- #
def test_side_undecided_marks_degraded_end_to_end() -> None:
    """方向已定但侧别不可判 → `degraded=True` + `missing` 点名，不静默。

    构造：胜向两组都空（`short['胜']` 与 `hot['胜']` 都为空），
    但三向得分仍能定出「胜」。
    """
    # 胜向 dev_delta 最大 → 三向得分最高者仍是「胜」，但它的 short/hot 两组都空。
    metrics = {
        '胜': {'signed_diff': -1.0, 'deviation': 10.0},
        '平': {'signed_diff': -1.0, 'deviation': 0.5},
        '负': {'signed_diff': -1.0, 'deviation': 0.5},
    }
    short = {'胜': [], '平': ['0-0'], '负': ['0-1']}
    hot = {'胜': [], '平': [], '负': ['1-2']}
    res = v3.identify_direction_and_matrix(
        dir_metrics=metrics, short_matrix=short, hot_matrix=hot,
        lam_home=2.6, lam_away=2.6,
    )
    assert res.predicted_direction == '胜', res.predicted_direction
    assert res.likely_matrix == '未定', res.likely_matrix
    assert res.degraded is True, '侧别不可判却没标 degraded'
    assert any('侧别不可判' in m for m in (res.missing or [])), res.missing

    # 契约映射：方向非空、侧别为空、counts 三键全 0。（这是契约里第二个
    # 「方向已定但侧别为空」的组合，与「平 + 分流缺」并列。）
    contract = v3.to_attribution_contract(res)
    assert contract['direction'] == '胜', contract
    assert contract['from_counts'] is True, contract
    assert contract['side'] == '', contract
    assert contract['counts'] == {'胜': 0, '平': 0, '负': 0}, contract
