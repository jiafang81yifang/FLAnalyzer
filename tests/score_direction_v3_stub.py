"""`score_direction_v3` 的**接线替身**（仅测试用，生产永不 import）。

## 它是什么、不是什么

判别本体由另一位同事在 `cursor/attribution-then-score-fix` 落地。本分支按
**外部依赖契约**接线，生产代码 `import score_direction_v3`，缺模块即抛
`ScoreDirectionV3Unavailable`。

在真模块落地之前，渲染层没法被端到端驱动，所以这里放一个**替身**：
它只提供契约要求的六个名字，用于验证「接线 + 渲染」这条链路。

**它不是 v3 的实现，不带任何判别口径**：

* `compare_short_vs_hot_counts` 只做 `len()` 计数 —— 那是三行算术，
  任何实现都必须得到同一个整数，不构成「第二套判别逻辑」；
* 方向挑选是替身自己的**简化**规则（同向之和最大者，平局保护看
  `draw_balance_hint`），**与 v3 的 `score_for_direction` 公式无关**；
* `_build_direction_profile` 只拼一行标签，不算分；
* `_judge_matrix_from_direction` 只按「市短项数是否显著多于市热」二选一。

因此：替身能证明「六件事都渲染出来了、数字来自本场矩阵、缺件不静默」，
**不能**证明「方向判得对」。后者必须等真模块落地后 rebase 再测。
报告里这条界线必须写清，不许把替身的输出当成 v3 的口径证据。

## 注入方式

只在 `tests/test_discrimination_report.py` 的夹具里
`sys.modules['score_direction_v3'] = <本模块>`，测试结束即摘除；生产代码
`import score_direction_v3` 永远拿真的那一个。
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

DIRECTIONS: tuple[str, str, str] = ('胜', '平', '负')

DRAW_SPECIFIC_SCORES: list[str] = ['0-0', '1-1', '2-2', '3-3']
DRAW_OTHER_SCORE = '平其它'


@dataclass
class DirectionAssessment:
    direction: str
    short_count: int
    hot_count: int
    combined_count: int
    signed_diff: float
    deviation: float
    count_diff_hot_minus_short: int
    direction_profile: str
    score_for_direction: float


@dataclass
class IdentificationResult:
    predicted_direction: str
    direction_reason: str
    likely_matrix: str
    matrix_reason: str
    draw_sub_pool: list[str] | None
    direction_assessments: dict[str, dict]
    matrix_comparison: dict[str, dict]


def compare_short_vs_hot_counts(
    short_matrix: dict[str, Sequence[str]],
    hot_matrix: dict[str, Sequence[str]],
) -> dict[str, dict]:
    """三向计数 + 同向数量之和。纯 `len()`，不含任何判别口径。"""
    comparison: dict[str, dict] = {}
    for direction in DIRECTIONS:
        short_n = len(short_matrix.get(direction, []))
        hot_n = len(hot_matrix.get(direction, []))
        comparison[direction] = {
            'short_count': short_n,
            'hot_count': hot_n,
            'combined_sum': short_n + hot_n,
            'short_minus_hot': short_n - hot_n,
            'hot_minus_short': hot_n - short_n,
        }
    return comparison


def _build_direction_profile(
    direction: str,
    short_cnt: int,
    hot_cnt: int,
    signed_diff: float,
    deviation: float,
    avg_deviation: float,
) -> tuple[str, float]:
    """替身标签：只拼一行说明，得分取同向之和（**不是 v3 的公式**）。"""
    combined = short_cnt + hot_cnt
    profile = (
        f'替身标签｜短{short_cnt}/热{hot_cnt}(和{combined})｜'
        f'均差{signed_diff:+.2f},偏离度{deviation:.2f}'
    )
    return profile, round(float(combined), 4)


def _judge_matrix_from_direction(
    direction: str,
    short_cnt: int,
    hot_cnt: int,
    signed_diff: float,
    deviation: float,
    avg_deviation: float,
    high_scoring_hint: bool = False,
) -> tuple[str, str, list[str] | None]:
    """替身的反推：平局看 `high_scoring_hint`，胜负看短项是否显著占优。"""
    if direction == '平':
        if high_scoring_hint or signed_diff > 0:
            return (
                '市热',
                f'替身：平局高进攻提示成立(均差{signed_diff:+.2f})，取市热高平',
                ['2-2', '3-3'],
            )
        return (
            '市短',
            f'替身：平局无高进攻提示(偏离度{deviation:.2f})，取市短低平',
            ['0-0', '1-1'],
        )
    if (short_cnt - hot_cnt) >= 2:
        return '市短', f'替身：{direction}向短项({short_cnt})显著多于热项({hot_cnt})', None
    return '市热', f'替身：{direction}向热项({hot_cnt})不少于短项({short_cnt})', None


def identify_direction_and_matrix(
    dir_metrics: dict[str, dict[str, float]],
    short_matrix: dict[str, Sequence[str]],
    hot_matrix: dict[str, Sequence[str]],
    draw_balance_hint: bool = False,
    high_scoring_hint: bool = False,
) -> IdentificationResult:
    """替身入口：三参数必填无默认，缺指标即抛（模拟 v3 的「缺失即未定」）。"""
    missing = [
        f'{d}.{key}'
        for d in DIRECTIONS
        for key in ('signed_diff', 'deviation')
        if not isinstance((dir_metrics or {}).get(d), dict)
        or (dir_metrics[d].get(key) is None)
    ]
    if missing:
        raise KeyError('替身：缺本场指标 ' + '/'.join(missing))

    comparison = compare_short_vs_hot_counts(
        short_matrix=short_matrix, hot_matrix=hot_matrix,
    )
    avg_dev = sum(
        float((dir_metrics or {})[d]['deviation']) for d in DIRECTIONS
    ) / len(DIRECTIONS)

    assessments: dict[str, DirectionAssessment] = {}
    for direction in DIRECTIONS:
        row = comparison[direction]
        signed = float(dir_metrics[direction]['signed_diff'])
        dev = float(dir_metrics[direction]['deviation'])
        profile, score = _build_direction_profile(
            direction, row['short_count'], row['hot_count'], signed, dev, avg_dev,
        )
        assessments[direction] = DirectionAssessment(
            direction=direction,
            short_count=row['short_count'],
            hot_count=row['hot_count'],
            combined_count=row['combined_sum'],
            signed_diff=signed,
            deviation=dev,
            count_diff_hot_minus_short=row['hot_minus_short'],
            direction_profile=profile,
            score_for_direction=score,
        )

    if draw_balance_hint:
        chosen = '平'
        reason = '替身：胶着提示成立，定为【平】'
    else:
        chosen = max(DIRECTIONS, key=lambda d: assessments[d].score_for_direction)
        best = assessments[chosen]
        reason = (
            f'替身：同向之和({best.combined_count})最高，定为【{chosen}】'
        )

    chosen_ass = assessments[chosen]
    likely_matrix, matrix_reason, draw_pool = _judge_matrix_from_direction(
        chosen, chosen_ass.short_count, chosen_ass.hot_count,
        chosen_ass.signed_diff, chosen_ass.deviation, avg_dev,
        high_scoring_hint=high_scoring_hint,
    )
    return IdentificationResult(
        predicted_direction=chosen,
        direction_reason=reason,
        likely_matrix=likely_matrix,
        matrix_reason=matrix_reason,
        draw_sub_pool=draw_pool,
        direction_assessments={k: asdict(v) for k, v in assessments.items()},
        matrix_comparison=comparison,
    )
