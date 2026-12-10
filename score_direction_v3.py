"""核心判别逻辑 v3（用户 2026-12-10 14:24 逐字给定实现）。

来源：`internal/2026-12-10-attribution-rules-v3.md` §0。

## 逐字照搬的范围

函数名、签名、公式、常量、`round(..., 4)`、`dataclass` 字段全部照用户原文。
唯一的差异是**三处收紧**（用户 2026-12-10 14:26 与后续硬指令要求）：

1. 删除原文 §0 第 39-42 行那个**方向级指标默认值常量字典**（整块删除，一行不留）；
2. `identify_direction_and_matrix` 的三个参数 `dir_metrics` / `short_matrix` /
   `hot_matrix` 删默认值、改必填（原文用 `= SHORT_SCORES` 等默认参数）；
3. `draw_balance_hint` / `high_scoring_hint` 不再接受调用方写死的布尔，改由
   本场数据经 `derive_draw_balance_hint` / `derive_high_scoring_hint` 导出。

三处收紧的理由与等价性证明见报告「对用户原文实现的三处收紧」一节；除这三处，
其余公式与字段与原文逐字一致（由 `tests/test_direction_v3_equivalence.py` 对拍）。

## 为什么不许有默认值（实测，不是洁癖）

用原文那个默认值常量跑静态矩阵时，计数固定，实测：

    avg_dev = (3.30 + 5.26 + 5.69) / 3 = 4.75
    胜: 9 + (3.30-4.75)*0.35 + (5-4)*0.15 = 8.6425
    平: 4 + 1.2                            = 5.2000
    负: 9 + (5.69-4.75)*0.35 + (3-6)*0.15 = 8.8790

`max` 恒为「负」；`|胜−负| = 0.2365 ≤ 0.35`，所以 `draw_balance_hint=True`
时恒为「平」。**只传默认值 = 每场恒判同一方向，零判别力。** 任何默认值都是
一个静默的常量退路口，所以整块删除而不是「保留当降级用」。

同理，`short_matrix` / `hot_matrix` 若用静态 31 项目录，`combined_sum` 恒为
胜9/平4/负9：本场真实项数必须由调用方传入（见 `per_match_matrices`）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from typing import Any, Mapping, Sequence

#: 三个方向，顺序即并列时的输出次序（与用户原文一致）。
DIRECTIONS: tuple[str, str, str] = ("胜", "平", "负")

#: 市短 31 项目录的矩阵视图（**静态基线**，只作结构输出与测试对照）。
#: 生产调用**不得**把它传给 `compare_short_vs_hot_counts`（见 `per_match_matrices`）。
SHORT_SCORES: dict[str, list[str]] = {
    "胜": ["3-1", "4-0", "4-1", "4-2"],
    "平": ["0-0", "1-1"],
    "负": ["0-1", "0-2", "0-3", "0-4", "1-4", "2-4"],
}

#: 市热 31 项目录的矩阵视图（同上，静态基线）。
HOT_SCORES: dict[str, list[str]] = {
    "胜": ["1-0", "2-0", "2-1", "3-0", "3-2"],
    "平": ["2-2", "3-3"],
    "负": ["1-2", "1-3", "2-3"],
}

DRAW_SPECIFIC_SCORES: list[str] = ["0-0", "1-1", "2-2", "3-3"]
DRAW_OTHER_SCORE: str = "平其它"

#: 平局平衡提示的得分接近阈值（用户原文 §0 第 229 行的 `0.35`，逐字保留）。
DRAW_BALANCE_SCORE_GAP = 0.35

#: 「未定」是方向判定给不出的确定值，不是第四个方向。
#: 调用方必须把它与胜/平/负区分对待：池不收窄、候选交回上层。
DIRECTION_UNDECIDED = "未定"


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
    # ---- 以下是本模块在原文之外**只增不改**的留痕字段 ----
    #: 是否走了「指标缺失」的降级路径（True 时 `predicted_direction` 必为「未定」）。
    degraded: bool = False
    #: 缺失明细，逐项写成 `'胜.signed_diff'` 这种可定位的形式。
    missing: list[str] | None = None
    #: 两个 hint 的导出依据（本项目口径，不是原文）。
    hints: dict[str, Any] | None = None


def _finite(value: Any) -> float | None:
    """转成有限 float；None / 非数 / NaN / inf 一律视为「缺失」。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def compare_short_vs_hot_counts(
    short_matrix: Mapping[str, Sequence[str]],
    hot_matrix: Mapping[str, Sequence[str]],
) -> dict[str, dict]:
    """对比市短与市热在胜、平、负各方向的数量及两矩阵同向数量之和。

    与用户原文的差别：两个参数**必填、无默认值**。原文默认取静态 31 项目录，
    那样 `combined_sum` 恒为 胜9/平4/负9、逐场不变（零判别力）。生产调用必须
    传本场实际分组矩阵，见 `per_match_matrices`。
    """
    comparison: dict[str, dict] = {}
    for d in DIRECTIONS:
        s_cnt = len(short_matrix.get(d, []))
        h_cnt = len(hot_matrix.get(d, []))
        comparison[d] = {
            "short_count": s_cnt,
            "hot_count": h_cnt,
            "combined_sum": s_cnt + h_cnt,
            "short_minus_hot": s_cnt - h_cnt,
            "hot_minus_short": h_cnt - s_cnt,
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
    """结合某方向「市短/市热数量」与「均差/偏离度」识别方向特征并计算综合得分。

    公式与用户原文逐字一致（含 `round(score, 4)`）。
    """
    combined = short_cnt + hot_cnt
    dev_delta = deviation - avg_deviation

    if direction == "平":
        # 平局具体比分少（4项具体 + 平其它），偏离度与数量需做专项平衡
        profile = (
            f"平局少比分专项(具体4项+{DRAW_OTHER_SCORE})｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
            f"均差{signed_diff:+.2f},偏离度{deviation:.2f}"
        )
        # 给予平局适度专项权重，防止被高项数胜/负完全淹没
        score = combined * 1.0 + (1.2 if dev_delta >= 0 else 0.4)
        return profile, round(score, 4)

    if dev_delta < 0:
        tier_desc = "偏离度低于均值(定价相对稳健)"
    elif dev_delta > 0:
        tier_desc = "偏离度高于均值(折让/分歧更强)"
    else:
        tier_desc = "偏离度居中"

    if short_cnt > hot_cnt:
        struct_desc = "市短项数占优"
    elif hot_cnt > short_cnt:
        struct_desc = "市热项数占优"
    else:
        struct_desc = "市短市热项数持平"

    profile = (
        f"{struct_desc}、{tier_desc}｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
        f"均差{signed_diff:+.2f},偏离度{deviation:.2f}"
    )
    score = combined * 1.0 + dev_delta * 0.35 + (hot_cnt - short_cnt) * 0.15
    return profile, round(score, 4)


def _judge_matrix_from_direction(
    direction: str,
    short_cnt: int,
    hot_cnt: int,
    signed_diff: float,
    deviation: float,
    avg_deviation: float,
    high_scoring_hint: bool = False,
) -> tuple[str, str, list[str] | None]:
    """方向已定后，依据均差与偏离度判断比分更易出自市热还是市短。

    **单向**：只读方向与已算好的读数，不回写方向、不改候选定序。
    平局返回的 `draw_sub_pool` 是**整组二元组**（高平 2-2/3-3 或低平 0-0/1-1），
    绝不缩成单点。
    """
    dev_delta = deviation - avg_deviation

    if direction == "平":
        if high_scoring_hint or signed_diff > 0:
            return (
                "市热",
                f"平局方向结合高进攻/均差特征({signed_diff:+.2f})，更倾向市热高平(2-2/3-3)",
                list(HOT_SCORES["平"]),
            )
        return (
            "市短",
            f"平局方向常规偏离特征(均差{signed_diff:+.2f},偏离度{deviation:.2f})，更倾向市短低平(0-0/1-1)",
            list(SHORT_SCORES["平"]),
        )

    # 胜 / 负方向：偏离度明显高于均值或市短项数显著占优 -> 倾向市短；否则倾向市热
    if dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2:
        return (
            "市短",
            f"{direction}向偏离度({deviation:.2f})高于均值({avg_deviation:.2f})且短项({short_cnt})较多，比分更易出自市短",
            None,
        )

    return (
        "市热",
        f"{direction}向偏离度({deviation:.2f})相对克制或热项({hot_cnt})占优(均差{signed_diff:+.2f})，比分更易出自市热",
        None,
    )


def _check_metrics(dir_metrics: Any) -> tuple[dict[str, dict[str, float]], list[str]]:
    """逐方向显式校验本场指标；缺什么就记什么，**不猜不补**。

    缺失判定（用户 2026-12-10 硬指令）：缺 `signed_diff` 或 `deviation`、
    非数、NaN / inf、`deviation < 0`、该方向零个有价比分（`counted == 0`）
    一律按缺失处理，写成 `'胜.signed_diff'` 这种可定位的条目。
    """
    metrics: dict[str, dict[str, float]] = {}
    missing: list[str] = []
    source = dir_metrics if isinstance(dir_metrics, Mapping) else {}

    for d in DIRECTIONS:
        entry = source.get(d)
        if not isinstance(entry, Mapping):
            missing.append(f"{d}.signed_diff")
            missing.append(f"{d}.deviation")
            continue
        signed = _finite(entry.get("signed_diff"))
        dev = _finite(entry.get("deviation"))
        counted = _finite(entry.get("counted"))
        if signed is None:
            missing.append(f"{d}.signed_diff")
        if dev is None:
            missing.append(f"{d}.deviation")
        elif dev < 0:
            missing.append(f"{d}.deviation")
        # `counted == 0` = 该方向没有任何有价比分，均值无定义（不是 0）。
        # 调用方没给 `counted` 时不据此判缺（兼容只给两项的最小形状）。
        if counted is not None and counted <= 0:
            missing.append(f"{d}.counted")
        if signed is not None and dev is not None:
            metrics[d] = {"signed_diff": signed, "deviation": dev}
    return metrics, missing


def identify_direction_and_matrix(
    dir_metrics: Mapping[str, Mapping[str, float]],
    short_matrix: Mapping[str, Sequence[str]],
    hot_matrix: Mapping[str, Sequence[str]],
    draw_balance_hint: bool,
    high_scoring_hint: bool,
) -> IdentificationResult:
    """综合规则（用户原文 §0 的 `identify_direction_and_matrix`）。

    1. 对比市短与市热在胜、平、负数量及同向数量之和；
    2. 结合各方向数量与均差/偏离度识别方向特征（含平局少比分专项规则）；
    3. 判定胜/平/负方向后，依据该方向均差与偏离度判断比分更易出自市热还是市短。

    ## 与原文的三处差异（三处收紧）

    * 五个参数**全部必填、无默认值**：原文的 `dir_metrics=None` 会回落到
      那个默认值常量（已整块删除，全仓零命中），`short_matrix=SHORT_SCORES`
      等会让 `combined_sum` 恒为 9/4/9；
    * 指标缺失时**不猜不补**：直接返回 `predicted_direction='未定'` +
      `degraded=True` + `missing=[...]`，绝不回落到任何默认值；
    * 两个 hint 是**入参**，由调用方用 `derive_*` 从本场数据导出，
      不在本函数内部写死。
    """
    metrics_map, missing = _check_metrics(dir_metrics)
    if missing:
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=(
                "本场方向级指标缺失，不猜不补：缺少 " + '、'.join(missing)
                + "；如需判定请补齐该方向全部有价比分的 Δ 与 |Δ|"
            ),
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={},
            matrix_comparison={},
            degraded=True,
            missing=missing,
            hints={"draw_balance_hint": bool(draw_balance_hint),
                   "high_scoring_hint": bool(high_scoring_hint)},
        )

    comparison = compare_short_vs_hot_counts(
        short_matrix=short_matrix, hot_matrix=hot_matrix,
    )
    avg_dev = sum(metrics_map[d]["deviation"] for d in DIRECTIONS) / len(DIRECTIONS)

    assessments: dict[str, DirectionAssessment] = {}
    for d in DIRECTIONS:
        s_cnt = comparison[d]["short_count"]
        h_cnt = comparison[d]["hot_count"]
        c_sum = comparison[d]["combined_sum"]
        s_diff = metrics_map[d]["signed_diff"]
        dev = metrics_map[d]["deviation"]

        profile, d_score = _build_direction_profile(
            direction=d,
            short_cnt=s_cnt,
            hot_cnt=h_cnt,
            signed_diff=s_diff,
            deviation=dev,
            avg_deviation=avg_dev,
        )
        assessments[d] = DirectionAssessment(
            direction=d,
            short_count=s_cnt,
            hot_count=h_cnt,
            combined_count=c_sum,
            signed_diff=s_diff,
            deviation=dev,
            count_diff_hot_minus_short=h_cnt - s_cnt,
            direction_profile=profile,
            score_for_direction=d_score,
        )

    # 方向判定：若胜负胶着且触发平局平衡提示，平局可被选出；否则按综合方向得分选最高者
    if draw_balance_hint and abs(
        assessments["胜"].score_for_direction - assessments["负"].score_for_direction
    ) <= DRAW_BALANCE_SCORE_GAP:
        chosen_dir = "平"
        dir_reason = "胜负方向得分接近且触发平局平衡提示，按平局少比分专项定为【平】"
    else:
        chosen_dir = max(DIRECTIONS, key=lambda d: assessments[d].score_for_direction)
        best = assessments[chosen_dir]
        dir_reason = (
            f"按同向数量之和({best.combined_count})、短/热分布({best.short_count}/{best.hot_count})及"
            f"均差({best.signed_diff:+.2f})/偏离度({best.deviation:.2f})综合判定主方向为【{chosen_dir}】"
        )

    chosen_ass = assessments[chosen_dir]
    likely_matrix, matrix_reason, draw_pool = _judge_matrix_from_direction(
        direction=chosen_dir,
        short_cnt=chosen_ass.short_count,
        hot_cnt=chosen_ass.hot_count,
        signed_diff=chosen_ass.signed_diff,
        deviation=chosen_ass.deviation,
        avg_deviation=avg_dev,
        high_scoring_hint=high_scoring_hint,
    )

    return IdentificationResult(
        predicted_direction=chosen_dir,
        direction_reason=dir_reason,
        likely_matrix=likely_matrix,
        matrix_reason=matrix_reason,
        draw_sub_pool=draw_pool,
        direction_assessments={k: asdict(v) for k, v in assessments.items()},
        matrix_comparison=comparison,
        degraded=False,
        missing=[],
        hints={"draw_balance_hint": bool(draw_balance_hint),
               "high_scoring_hint": bool(high_scoring_hint)},
    )


# --------------------------------------------------------------------------- #
# 本场分组矩阵与方向级指标（v3 §3 / C-3：不许用静态 9/4/9）
# --------------------------------------------------------------------------- #
def per_match_matrices(rows: Any) -> dict[str, Any]:
    """从本场 31 表算出**本场实际**分组矩阵（不是静态 31 项目录）。

    * 分组判据是去水隐含概率差（`split_hot_short`），**不改**；
    * `short` / `hot` 各自按方向分组，得到 `{'胜': [...], '平': [...], '负': [...]}`；
    * 拿不到有价行时返回 `available=False`，调用方必须据此走「未定」，**不得**
      回落到 `SHORT_SCORES` / `HOT_SCORES`（那会让 `combined_sum` 恒为 9/4/9）。

    返回 `{available, short, hot, priced_rows, missing_rows, static_baseline}`。
    """
    import blade_deepseek_pipeline as _pipe  # 惰性：避免循环导入

    analyzer = _pipe.DeepSeekAnalyzer
    clean = [r for r in (rows or []) if isinstance(r, dict) and r.get('score')]
    if not clean:
        return {
            'available': False,
            'short': {d: [] for d in DIRECTIONS},
            'hot': {d: [] for d in DIRECTIONS},
            'priced_rows': 0,
            'missing_rows': 0,
            'reason': 'no_rows',
            'static_baseline': compare_short_vs_hot_counts(SHORT_SCORES, HOT_SCORES),
        }

    parts = analyzer.split_hot_short(clean)

    def _group(items: Any) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {d: [] for d in DIRECTIONS}
        for row in items:
            direction = str(row.get('wdl') or _pipe._score_wdl(row.get('score')))
            if direction in out:
                out[direction].append(str(row.get('score')))
        return out

    priced = sum(1 for r in clean if r.get('market') is not None and r.get('jc') is not None)
    return {
        'available': priced > 0,
        'short': _group(parts['short']),
        'hot': _group(parts['hot']),
        'priced_rows': priced,
        'missing_rows': len(parts['missing']),
        'reason': '' if priced > 0 else 'no_priced_rows',
        'static_baseline': compare_short_vs_hot_counts(SHORT_SCORES, HOT_SCORES),
    }


def per_match_dir_metrics(rows: Any) -> dict[str, Any]:
    """从本场 31 表算出**本场实际**方向级指标（v3 §3.2）。

    * `signed_diff[d]` = 该方向全部有价比分的 `Δ` 均值，`Δ = 市均赔率 − 竞彩官方赔率`；
    * `deviation[d]` = 该方向全部有价比分的 `|Δ|` 均值；
    * 缺赔项不计入，且返回 `counted`（计入 N 项）与 `missing`（缺 M 项）明细，
      分母不含糊；
    * 某个方向零个有价比分时该方向**不出现**在 `metrics` 里（由
      `identify_direction_and_matrix` 判成缺失），不拿 0 顶替。

    注意量纲（C-5 / C-6）：这里用的是**原始赔率差**，与分组判据（去水隐含概率差）
    是两个不同的量，不得互换。
    """
    import blade_deepseek_pipeline as _pipe

    analyzer = _pipe.DeepSeekAnalyzer
    clean = [r for r in (rows or []) if isinstance(r, dict) and r.get('score')]
    buckets: dict[str, list[float]] = {d: [] for d in DIRECTIONS}
    missing_by_dir: dict[str, int] = {d: 0 for d in DIRECTIONS}

    for row in clean:
        direction = str(row.get('wdl') or _pipe._score_wdl(row.get('score')))
        if direction not in buckets:
            continue
        diff = analyzer._row_diff(row)
        if diff is None:
            missing_by_dir[direction] += 1
            continue
        buckets[direction].append(float(diff))

    metrics: dict[str, dict[str, Any]] = {}
    for d in DIRECTIONS:
        values = buckets[d]
        if not values:
            continue  # 零个有价比分 -> 不出现 -> 上游判成缺失
        metrics[d] = {
            'signed_diff': sum(values) / len(values),
            'deviation': sum(abs(v) for v in values) / len(values),
            'counted': len(values),
            'missing': missing_by_dir[d],
        }
    return {
        'metrics': metrics,
        'counted_total': sum(len(v) for v in buckets.values()),
        'missing_total': sum(missing_by_dir.values()),
        'missing_by_dir': missing_by_dir,
    }


# --------------------------------------------------------------------------- #
# 两个 hint 由本场数据导出（不许写死布尔）
# --------------------------------------------------------------------------- #
#: 平局平衡提示的**偏离度接近**阈值（本项目口径，**已用 sweep 1000 标定**）。
#:
#: 含义：胜与负两侧的 `dev_delta = deviation − 三向均值` 之差不超过此值时，
#: 认为「胜负两向的结构强度接近」。与 `DRAW_BALANCE_SCORE_GAP`（原文的 0.35，
#: 作用于**得分**）是两个不同的量，不要合并。
#:
#: ## 标定（sweep 1000，可判 857 场）
#:
#: `|dev_delta_胜 − dev_delta_负|` 分布：
#:   p5=0.0000  p25=0.0981  p50=0.3326  p75=0.6669  p90=1.0069  p95=1.1546
#:   直方图（0.25 宽）：[0,0.25) 377｜[0.25,0.5) 166｜[0.5,0.75) 141｜
#:                     [0.75,1.0) 86｜[1.0,1.25) 57｜[1.25,1.5) 17｜其余 13
#:
#: 阈值 → 触发率：
#:   ≤0.00 15.40%｜≤0.05 20.77%｜**≤0.10 25.32%**｜≤0.12 28.70%｜
#:   ≤0.20 40.49%｜≤0.50 63.36%｜≤1.00 89.85%（旧值 1.0）
#:
#: 目标带 20%~30%（「胶着是少数情形」）：落在带内的阈值区间是 0.05~0.12。
#: **取 0.10**（25.32%），取带中部而非端点，避免贴着边界漂。
#: 旧值 1.0 的 89.85% 把「胶着」变成常态，与定义相反——这是本轮被推翻的关键。
#:
#: 局限：分布极度集中在 0 附近（44.0% 的场次 < 0.25），所以阈值每动 0.01
#: 触发率就跳 1~2 个百分点；0.10 是带内一个稳定点，不是唯一解。
DRAW_BALANCE_DEV_GAP = 0.10

#: 高进攻提示的**期望总进球**阈值（本项目口径，**已用 sweep 1000 标定**）。
#:
#: `λ_home + λ_away` 达到此值时视为「高总进球倾向」，供
#: `_judge_matrix_from_direction` 在平局方向下偏向市热高平（2-2/3-3）。
#:
#: ## 标定（sweep 1000）
#:
#: λtotal 分布：p5=0.700 p25=1.900 p50=3.150 p75=4.250 p90=5.350 p95=5.900
#:
#: 阈值 → 高平占比：
#:   ≥2.75 58.34%｜≥3.00 53.50%｜≥3.30 46.10%｜≥3.75 35.00%｜
#:   **≥4.05 27.70%**｜≥4.35 20.40%｜≥4.50 18.00%
#:
#: 目标：把「高平」压到不以压倒性比例出现（< 30%）。**取 4.05**（27.70%）。
#: 旧值 2.75 的 58.34% 让「高平」成为多数档，等于把平局默认推向 2-2/3-3。
#:
#: ## 必须说清的局限
#:
#: sweep 的 λ 是**合成网格**（0.15~4.5 均匀取样，双高组合很多），λtotal 的
#: p50 = 3.15 明显高于真实比赛（真实多在 2.5~2.8）。所以 4.05 这个阈值在
#: **真实数据上会几乎不触发高平**——它在本批数据上达成「< 30%」，但换到真实
#: 分布上偏保守。本批数据无法标定真实值，故如实记录：**阈值在合成网格上标定，
#: 真实分布下需重标**。
HIGH_SCORING_GOALS_MIN = 4.05


def derive_draw_balance_hint(
    dir_metrics: Mapping[str, Mapping[str, float]],
    scores: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """由本场数据导出「平局平衡提示」，返回 `{value, basis, reason}`。

    两条任一成立即为 True：

    1. **偏离度接近**：胜与负的 `deviation` 相差 ≤ `DRAW_BALANCE_DEV_GAP`；
    2. **得分接近**：给了 `scores`（三向 `score_for_direction`）时，胜与负的
       得分相差 ≤ `DRAW_BALANCE_SCORE_GAP`（与原文同一阈值）。

    缺任一方向读数时返回 `value=False` + `basis='missing'`——**不猜**。
    """
    win = dir_metrics.get('胜') if isinstance(dir_metrics, Mapping) else None
    loss = dir_metrics.get('负') if isinstance(dir_metrics, Mapping) else None
    win_dev = _finite(win.get('deviation')) if isinstance(win, Mapping) else None
    loss_dev = _finite(loss.get('deviation')) if isinstance(loss, Mapping) else None
    if win_dev is None or loss_dev is None:
        return {'value': False, 'basis': 'missing',
                'reason': '胜或负方向的 deviation 缺失，平局平衡提示不成立（不猜）'}

    dev_gap = abs(win_dev - loss_dev)
    if dev_gap <= DRAW_BALANCE_DEV_GAP:
        return {'value': True, 'basis': 'deviation_gap', 'dev_gap': round(dev_gap, 4),
                'reason': f'胜/负偏离度相差 {dev_gap:.2f} ≤ {DRAW_BALANCE_DEV_GAP}，'
                          '胜负结构强度接近'}

    if isinstance(scores, Mapping):
        win_score = _finite(scores.get('胜'))
        loss_score = _finite(scores.get('负'))
        if win_score is not None and loss_score is not None:
            score_gap = abs(win_score - loss_score)
            if score_gap <= DRAW_BALANCE_SCORE_GAP:
                return {'value': True, 'basis': 'score_gap',
                        'score_gap': round(score_gap, 4),
                        'reason': f'胜/负得分相差 {score_gap:.4f} ≤ '
                                  f'{DRAW_BALANCE_SCORE_GAP}，胜负得分接近'}

    return {'value': False, 'basis': 'not_close', 'dev_gap': round(dev_gap, 4),
            'reason': f'胜/负偏离度相差 {dev_gap:.2f} > {DRAW_BALANCE_DEV_GAP}，'
                      '且得分不接近，不触发平局平衡提示'}


def derive_high_scoring_hint(lam_home: Any = None, lam_away: Any = None) -> dict[str, Any]:
    """由本场 `λ_home + λ_away` 导出「高进攻提示」，返回 `{value, basis, reason}`。

    λ 缺任一侧时返回 `value=False` + `basis='missing'`，**不拿默认 λ 顶替**。
    """
    home = _finite(lam_home)
    away = _finite(lam_away)
    if home is None or away is None:
        return {'value': False, 'basis': 'missing', 'lambda_total': None,
                'reason': 'λ 缺任一侧，高进攻提示不成立（不用默认 λ 顶替）'}
    total = home + away
    return {
        'value': total >= HIGH_SCORING_GOALS_MIN,
        'basis': 'lambda_total',
        'lambda_total': round(total, 4),
        'reason': f'期望总进球 {total:.2f} {"≥" if total >= HIGH_SCORING_GOALS_MIN else "<"} '
                  f'{HIGH_SCORING_GOALS_MIN}',
    }


# --------------------------------------------------------------------------- #
# 独立门面：引擎删除后仍可调用的唯一入口（接缝）
# --------------------------------------------------------------------------- #
#: 本模块对 `blade_deepseek_pipeline` 的**全部依赖**，逐项列出以便删除分支核对。
#:
#: 删五阶绞杀引擎（`critical_matrix_engine.py` / `run_critical_matrix` /
#: `format_critical_matrix_tg_lines` / `engine_ctx_from_pack`）**不会**影响本模块，
#: 因为这里只用到下面三个纯函数/静态方法，它们都不在删除范围内：
#:
#:   * `DeepSeekAnalyzer.split_hot_short(rows)` —— 分组判据（去水隐含概率差）
#:   * `DeepSeekAnalyzer._raw_odds_rows(pack)`  —— 31 表行（调用方传入，本模块不调）
#:   * `DeepSeekAnalyzer._row_diff(row)`        —— `Δ = 市均赔率 − 竞彩赔率`
#:   * `_score_wdl(score)`                      —— 比分 → 胜/平/负（模块级纯函数）
#:
#: **本模块不 import `critical_matrix_engine`**，也不碰 `MatchContextV2`。
V3_PIPELINE_DEPENDENCIES: tuple[str, ...] = (
    'DeepSeekAnalyzer.split_hot_short',
    'DeepSeekAnalyzer._raw_odds_rows',
    'DeepSeekAnalyzer._row_diff',
    '_score_wdl',
)


def evaluate_match_direction(
    rows: Any,
    *,
    lam_home: Any = None,
    lam_away: Any = None,
) -> dict[str, Any]:
    """**引擎无关**的方向判别门面：31 表行 → 方向 + 侧别 + 平局分组 + 全部读数。

    这是五阶绞杀引擎被删除后，仲裁层 / 报告层唯一需要调用的入口。
    它不依赖 `run_critical_matrix`、不依赖 `MatchContextV2`、不依赖任何引擎产物：
    输入只要本场 31 表行（`_raw_odds_rows` 的产物或其上游），加上可选的 λ。

    返回 `{available, degraded, reason, predicted_direction, direction_reason,
    likely_matrix, matrix_reason, draw_sub_pool, direction_assessments,
    matrix_comparison, dir_metrics, hints, static_baseline}`。

    任一层缺失（无有价行 / 指标缺方向 / λ 缺）都如实标 `degraded=True` 并给出
    原因，**不回落**任何默认指标、静态 9/4/9 或默认平局比分。
    """
    mats = per_match_matrices(rows)
    dm = per_match_dir_metrics(rows)
    draw_hint = derive_draw_balance_hint(dm['metrics'])
    high_hint = derive_high_scoring_hint(lam_home, lam_away)

    base: dict[str, Any] = {
        'dir_metrics': dm,
        'hints': {'draw': draw_hint, 'high': high_hint},
        'static_baseline': mats.get('static_baseline') or {},
        'matrix_comparison': {},
        'direction_assessments': {},
    }

    if not mats['available']:
        return {
            **base,
            'available': False,
            'degraded': True,
            'reason': f'本场没有有价 31 表（{mats.get("reason") or "no_priced_rows"}）',
            'predicted_direction': DIRECTION_UNDECIDED,
            'direction_reason': '无本场分组矩阵，不猜方向',
            'likely_matrix': '未定',
            'matrix_reason': '方向未定，不做侧别反推',
            'draw_sub_pool': None,
        }

    result = identify_direction_and_matrix(
        dir_metrics=dm['metrics'],
        short_matrix=mats['short'],
        hot_matrix=mats['hot'],
        draw_balance_hint=bool(draw_hint['value']),
        high_scoring_hint=bool(high_hint['value']),
    )
    return {
        **base,
        'available': True,
        'degraded': bool(result.degraded),
        'reason': '' if not result.degraded else '；'.join(result.missing or []),
        'predicted_direction': result.predicted_direction,
        'direction_reason': result.direction_reason,
        'likely_matrix': result.likely_matrix,
        'matrix_reason': result.matrix_reason,
        'draw_sub_pool': list(result.draw_sub_pool) if result.draw_sub_pool else None,
        'direction_assessments': result.direction_assessments,
        'matrix_comparison': result.matrix_comparison,
        'missing': list(result.missing or []),
    }
