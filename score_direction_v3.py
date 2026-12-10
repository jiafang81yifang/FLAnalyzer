"""核心判别逻辑 v3（用户 2026-12-10 14:24 逐字给定实现）。

来源：`internal/2026-12-10-attribution-rules-v3.md` §0。

## 逐字照搬的范围

函数名、公式、常量、`round(..., 4)`、`dataclass` 字段照用户原文。
差异集中在**平局保护**这条线，逐条列在下面「与原文的差异」一节。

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
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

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
#:
#: **注意**：布尔 `draw_balance_hint` 路径已按用户 2026-12-10 的平局专项数学定义
#: 整条删除（见 `draw_protection`）。这个常量仍被
#: 「平局在何种 Δ_wl 下方可反超」的定量说明引用，故保留，但**不再参与胜负判定**。
DRAW_BALANCE_SCORE_GAP = 0.35

# --------------------------------------------------------------------------- #
# 平局专项保护的数学参数（用户 2026-12-10 逐字定义，取值由分布标定）
# --------------------------------------------------------------------------- #
#: 稀疏度补偿强度 α，公式 `C_draw = 1 + α · ln(1 + N̄_non-draw / N_draw)`。
#:
#: ## 标定（sweep 1000，N=750 可判场）
#:
#: `N̄_non-draw / N_draw` 分布：p5=2.30 p25=2.60 p50=2.60 p75=2.60 p95=4.25
#: （N_平 恒为 4~5，胜负各 13 项 → 比值集中在 2.6，正是 31 项目录 13/5 的算术结果）
#:
#: α → `C_draw` 分位（p5/p50/p95）：
#:   0.25 → 1.298 / 1.320 / 1.415
#:   0.35 → 1.418 / 1.448 / 1.580
#:   0.40 → 1.478 / 1.512 / 1.663
#:   0.50 → 1.597 / 1.640 / 1.829
#:
#: 落点理由（**诚实标注：α 不可从本语料唯一确定**）：
#:
#: `N̄_non-draw / N_draw` 在本语料上几乎退化——750 组里只有 6 个不同取值
#: （2.3 / 2.6 / 2.833 / 3.5 / 4.25 / 4.5），p25~p75 全是 2.6。原因是
#: 31 项目录固定「平 5 项 vs 胜负各 13 项」，比值 2.6 是算术结果，不是分布特征。
#: 所以 α **无法**用分位数拟合出唯一值，只能在规范给的 [0.25, 0.50] 内选一点。
#:
#: 选取依据是「抵消项数劣势但不足以单凭数量翻盘」这个**可检验的上界**：取 0.35 时
#: C_draw 中位 1.448、p95 1.580 —— S_draw,raw 中位 5.0 × 1.580 ≈ 7.9，仍低于
#: 胜负竞争得分中位 14.16，即放大后仍不能靠数量取胜。α=0.50 也只是 1.829 倍
#: （5.0×1.83≈9.1），同样翻不了盘。所以 0.25~0.50 全区间都不会产生「α 独自定方向」，
#: 落点不敏感；取带中 0.35。
#:
#: **后果**：若真实数据里 N_平 与该比值的分布明显不同（例如平局有价项远多于 5），
#: α 需要重标。本语料给不出这个依据。
ALPHA_DRAW_SCARCITY = 0.35

#: 胶着带宽 τ，公式 `W_balance = exp(−Δ_wl² / (2τ²))`。
#:
#: ## 标定（sweep 1000，N=750 可判场；**口径必须写明**）
#:
#: `Δ_wl = |S_win − S_loss|`，取 v3 `direction_assessments[*]['score_for_direction']`。
#:
#: 两种口径都给，因为差一倍多，不写清就对不上：
#:
#:   N=750（剔除 107 个零信息组，本模块实际口径）：
#:     p10=0.3565  p25=1.5290  p50=2.5242  p75=3.0681  p90=3.4458
#:   N=857（含那 107 个组；它们 Δ_wl 恒为 0）：
#:     p10=0.0000  p25=0.6974  p50=2.3721  p75=2.9609  p90=3.4236
#:
#: 零信息组在 `identify_direction_and_matrix` 里**已在保护计算之前短路**，不可能
#: 走到这里，所以 τ 的标定样本是 N=750。N=857 的口径只是把 107 个 0 混进来，
#: p10 必然是 0、p25 被压低到 0.70 —— 两者不是谁算错，是样本定义不同。
#:
#: 落点理由：取 **1.60**（≈ N=750 的 p25 = 1.529）。这个 τ 下 W_balance 的分布为
#: p10=0.098 p25=0.159 p50=0.288 p75=0.633 p90=0.976，即**最紧四分之一**场次
#: W ≥ 0.63，中位场次只有 W=0.288 ——「胶着」不是常态，符合规范对 W 的定义。
#: 对照：τ=1.00 时 p10 处 W=0.003（几乎全灭）；τ=2.50 时中位 W=0.601（胶着变常态）。
#:
#: 带内比例（Δ_wl < 1.60）：N=750 口径 **25.73%**（193/750）；N=857 口径 35.01%。
TAU_BALANCE = 1.60

#: 保护增益 β，公式 `S_draw,prot = S_draw,raw·C_draw + β·W_balance + B_draw`。
#:
#: ## 标定口径：`β = β_req(Δ_wl = τ)`（不是「越过若干档」）
#:
#: `β_req = (max(S_胜,S_负) − S_draw,raw·C_draw − B_draw) / W_balance(Δ_wl)`。
#: 因为 `W_balance` 随 Δ 单调递减，`β_req` **必然随 Δ 单调递增**（实测分档印证，
#: 见下表），所以「固定 β 越过三档」这种说法没有定义——越过最宽那档就等于允许
#: 不胶着的场次也判平，那是过度保护。唯一有语义的取法是**在保护带边界上取**：
#:
#:     β = β_req(Δ_wl = τ)   ⇒  |Δ_wl| < τ 的场次平局有机会反超；
#:                              出带后随 W 衰减，自然输给胜负。
#:
#: ## 分档实测（sweep 1000，N=750 可判场，zero-info 107 组已短路剔除）
#:
#: 口径：`S_draw,raw` **含** `1.2 / 0.4` 平局项（即 `_build_direction_profile`
#: 平局分支的原文表达式）。
#:
#: **这张表为什么随常量一起重算**：`β_req` 的分子里有 `S_draw,raw·C_draw`
#: （`β_req = (max(S_胜,S_负) − S_draw,raw·C_draw − B_draw) / W_balance`），
#: 所以 `S_draw,raw` 的定义一变，整张分档表就跟着变。
#: 注意：**β 不在 `β_req` 的分子里** —— β 正是这张表要解出来的量，把它代回去
#: 就是循环定义。所以「改 β 导致分档表变化」这个说法不成立；变的是
#: `S_draw,raw`（常量恢复），不是 β。
#:
#:   Δ_wl ∈ [0.0, 0.5)   n= 95   β_req p25= 4.44  p50= 5.41  p75= 6.46
#:   Δ_wl ∈ [0.5, 1.0)   n= 47   β_req p25= 5.55  p50= 6.27  p75= 6.68
#:   Δ_wl ∈ [1.0, 1.6)   n= 51   β_req p25= 6.98  p50= 7.76  p75= 8.63
#:   Δ_wl ∈ [1.6, 2.5)   n=177   β_req p25=11.54  p50=16.17  p75=20.24
#:   Δ_wl ∈ [2.5, 3.5)   n=323   β_req p25=29.13  p50=36.97  p75=61.13
#:   Δ_wl ≥ 3.5          n= 57   β_req p25=92.72  p50=98.97  p75=108.92
#:
#: 在 τ=1.60 处的窄带（|Δ−τ| ≤ 0.15，n=30）取中位：`β_req = 8.71`。
#:
#: ## 取 8.71 后的实测表现（同语料 N=750）
#:
#:   * 平局 **188/750 = 25.07%**（分母 = 可判场次）；与真实足球平局基准 25~27% 对齐。
#:     **分母必须写出来**：同一个分子按 1000 组算只有 **188/1000 = 18.80%**，
#:     因为那 107 个零信息组已被短路成「未定」、不进可判集合。两个数都对，
#:     但引哪一个都必须说清分母，否则 25.07% 会被读成「占总场次四分之一」。
#:   * 带内（Δ_wl < τ）反超率 **180/193 = 93.3%**（分母 = 带内场次；占全样本 193/750 = 25.73%）；
#:   * 带外反超率 **1.4%**（8/557）—— 「胶着才保护」在数据上成立，不是口号。
#:
#: 逐档反超率（β=8.71）：
#:
#:   [0,0.5) 95/95=100.00%｜[0.5,1) 47/47=100.00%｜[1,1.6) 38/51=74.51%
#:   [1.6,2.5) 8/177=4.52%｜[2.5,3.5) 0/323=0.00%｜≥3.5 0/57=0.00%
#:
#: ## β 的取值对照（同一语料，同一个含常量的 S_draw,raw）
#:
#: | β | 平局率 | 带内反超 | 带外反超 | 判读 |
#: |---|---|---|---|---|
#: | 6.50 | 17.73% | 68.9% | 0.0% | 保护不足 |
#: | 8.50 | 24.67% | 92.7% | 1.1% | 接近但偏紧 |
#: | **8.71** | **25.07%** | **93.3%** | **1.4%** | **本轮取值：= β_req(τ)** |
#: | 9.73 | 28.40% | 97.9% | 4.3% | 过度保护（见下） |
#: | 12.00 | 32.00% | 100.0% | 8.4% | 明显过度 |
#:
#: ## 9.73 是怎么来的、为什么弃用
#:
#: `9.73` 是在**常量已被删掉的那版代码**上解的 β_req(τ)：`007d0c8` 删掉常量
#: （那版 `S_draw,raw = 同向和`，β 当时还是 8.50），到 `78c0199` 改标定为
#: β_req 口径并取值 9.73。在那一版的 `S_draw,raw` 上复算 β_req(τ) 得 9.74 ≈ 9.73。
#: 复算可验证这条因果：在**不含**常量的实现上，β_req(τ)=9.74；
#: 在**含**常量的实现上，同一个公式给 8.71。
#:
#: 常量按原文恢复后继续用 9.73，等于「用一条公式的标定值去驱动另一条公式」：
#: 同一份**含常量**的语料上，β=9.73 给平局 28.40%、带外反超 4.3%；
#: β=8.71 给平局 25.07%、带外反超 1.4% —— 后者才是 β_req(τ) 应有的落点。
#: 交叉对照：**不含**常量的实现上 β=9.73 曾给平局 25.20%、带外反超 1.6%；
#: 那个 1.6% 与含常量实现的 1.4% 同量级，说明 8.71 把「无常量版的保护强度」
#: 在常量版上复现了出来。跨实现的数不可直接相比，所以上面那张表只列同口径值。
#: 所以弃用 9.73，取同一口径下的 8.71。**历史留在这里**，不抹掉——9.73 不是算错，
#: 是配错了那版的 `S_draw,raw` 定义。
#:
#: 早前版本还曾取 6.50 / 8.50，两次都是**先写数再找依据**（一次按过时分档表，
#: 一次按「越过三档」这个无定义口径）。本注释的分档表与 τ 处取值是唯一依据。
BETA_DRAW_PROTECT = 8.71

#: 分流敏感度 γ1（作用在 `G_attack` 上）、γ2（作用在 `ΔM_draw` 上）。
#:
#: ## 标定（sweep 1000）
#:
#: `G_attack = ln(λ_total / 2.60)`：p10=-1.007 p50=0.192 p90=0.722
#: `ΔM_draw = hot_minus_short`（平向）：p10=-3.0 p50=-1.0 p90=3.0
#:
#: 取 γ1=0.90、γ2=0.22：
#:   * 中位场（G=0.192, ΔM=−1）→ z = 0.173 − 0.22 = −0.047 → P_hot = 0.488，
#:     恰在中线附近，不让任一档天然占优；
#:   * p90 档（G=0.722, ΔM=3）→ z = 0.650 + 0.66 = 1.310 → P_hot = 0.788；
#:   * p10 档（G=−1.007, ΔM=−3）→ z = −0.906 − 0.66 = −1.566 → P_hot = 0.173。
#: 即 z 的量程约 ±1.6，Sigmoid 全段可用而不饱和。γ1>γ2 反映「进球倾向是主信号、
#: 短/热项数差是次信号」。分流比例随实现一起实测报告，见报告 §平局分流。
GAMMA1_ATTACK = 0.90
GAMMA2_DM_DRAW = 0.22

#: `G_attack` 的对数基准（本场市场隐含总进球的参照中位）。
#:
#: 取 **2.60**：真实足球 λ_total 的典型中位在 2.5~2.8 区间（本项目 ten-match 夹具
#: 与公开赛果均落在其中），取区间中部。**这是本项目口径，不是用户原文**——原文
#: 只写 `ln(λ_total / baseline)`，未给 baseline 数值。合成 sweep 网格的 λ 中位是
#: 3.15（偏高），故换到真实分布时 G_attack 会整体下移，标定时须知这一点。
LAMBDA_TOTAL_BASELINE = 2.60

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
        # `S_draw,raw` = v3 原文的平局基础分，**含** `1.2 / 0.4` 二值项。
        #
        # ## 为什么这对常量必须留在这里（而不是被规范删掉）
        #
        # 平局专项数学规范（`2026-12-10-draw-protection-math-spec.md`）A 节的变量表
        # 逐字定义：`S_draw,raw` = 「v3 产出的平局基础得分（**未加保护前**）」。
        # 也就是说规范要复用的正是 v3 这个基础分，然后把它送进
        # `S_draw,prot = S_draw,raw·C_draw + β·W_balance + B_draw`。
        #
        # 规范取代的是**这对常量直接定方向**那条路径（布尔 hint 兜底），
        # 不是把常量从基础分里抹掉。抹掉它等于把 `S_draw,raw` 换了个定义，
        # 而 C_draw / W_balance / B_draw 三项的参数（α/τ/β）全部是按**含**此项的
        # `S_draw,raw` 标定的 —— 换定义后标定依据与实现不再对应。
        # 实测：抹掉后 `平` 向得分恒少 0.4（`dev_delta<0`）或 1.2（`dev_delta>=0`），
        # 两个互不相干的夹具都恰好差 0.4，正是「常量整项消失」的指纹。
        #
        # ## 当年审计为什么要求删它，以及为什么现在不需要删
        #
        # 独立复核（`2026-12-10-attribution-pr135-round2-review.md` §阻断 4）当时的
        # 指控是：整表落 edge 的 107/1000 组「三向计数全 0、三向 Δ/偏离度全 0」，
        # 方向却由 `1.2` 独自定成「平」。那个缺陷真实存在，但**根因是缺少零信息
        # 短路**，不是常量本身：`identify_direction_and_matrix` 现在在保护计算**之前**
        # 就判【未定】+ degraded（规范 B 节），那 107 组一组都走不到这里。
        # 实测（`tests/test_direction_v3_equivalence.py` 的零信息用例，三种 λ）：
        # 含此常量的实现照样返回「未定」，常量不再有独自定方向的机会。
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
    draw_split: Mapping[str, Any] | None = None,
) -> tuple[str, str, list[str] | None]:
    """方向已定后，依据均差与偏离度判断比分更易出自市热还是市短。

    **单向**：只读方向与已算好的读数，不回写方向、不改候选定序。
    平局返回的 `draw_sub_pool` 是**整组二元组**（高平 2-2/3-3 或低平 0-0/1-1），
    绝不缩成单点。

    ## 平局分流已由布尔 hint 换成连续数学

    用户 2026-12-10 的平局专项规范第 4 条：分流按
    `P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`，`≥ 0.5` 倾 2-2/3-3，否则倾 0-0/1-1。
    `draw_split` 就是 `derive_draw_split` 的产物。**不再读 `high_scoring_hint`，
    也不再读 `signed_diff > 0`**（后者是原实现里那条「均差为正就倾高平」的隐式判据，
    属被取代的布尔/单条件兜底）。

    `draw_split` 不可用（缺 G_attack 或 ΔM_draw）时返回 `available=False` 的三元组，
    由调用方标 degraded —— **不默认低平**。默认低平等于「缺数据时给个结论」。
    """
    dev_delta = deviation - avg_deviation

    if direction == "平":
        split = draw_split if isinstance(draw_split, Mapping) else {}
        if not split.get('available'):
            return (
                "未定",
                (f"平局分流失效（{split.get('reason') or '缺少 G_attack 或 ΔM_draw'}），"
                 "不默认低平也不默认高平"),
                None,
            )
        p_hot = float(split['p_hot_draw'])
        p_short = float(split['p_short_draw'])
        g_attack = float(split['g_attack'])
        d_m = float(split['d_m_draw'])
        if split['high_draw']:
            return (
                "市热",
                (f"P_hot|draw=σ({GAMMA1_ATTACK}·{g_attack:+.3f}+{GAMMA2_DM_DRAW}·{d_m:+.1f})"
                 f"={p_hot:.3f} ≥ 0.5（P_short|draw={p_short:.3f}），倾市热高平(2-2/3-3)"),
                list(HOT_SCORES["平"]),
            )
        return (
            "市短",
            (f"P_hot|draw=σ({GAMMA1_ATTACK}·{g_attack:+.3f}+{GAMMA2_DM_DRAW}·{d_m:+.1f})"
             f"={p_hot:.3f} < 0.5（P_short|draw={p_short:.3f}），倾市短低平(0-0/1-1)"),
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
        if dev is None or dev < 0:
            missing.append(f"{d}.deviation")
        # `counted == 0` = 该方向没有任何有价比分，均值无定义（不是 0）。
        # 调用方没给 `counted` 时不据此判缺（兼容只给两项的最小形状）。
        #
        # **这条分支不可达，别把它当主防线**：真正的拦截在
        # `per_match_dir_metrics` 的 `if not values: continue` —— 该方向零个有价
        # 比分时整个方向不会出现在 `metrics` 里，走不到这里。留着它只是第二道
        # 冗余（万一将来有人把 `counted` 透传进来）。**谁删了 `per_match_dir_metrics`
        # 那行 `continue`，这里并不会兜住**：缺失会变成「方向缺席」，由
        # `_check_metrics` 的 `not isinstance(entry, Mapping)` 分支报 `signed_diff`
        # + `deviation` 双缺失，仍会判「未定」，但不是靠这条。
        if counted is not None and counted <= 0:
            missing.append(f"{d}.counted")
        if signed is not None and dev is not None:
            metrics[d] = {"signed_diff": signed, "deviation": dev}
    return metrics, missing


def _compute_draw_protection(
    comparison: Mapping[str, Mapping[str, Any]],
    assessments: Mapping[str, Any],
    metrics_map: Mapping[str, Mapping[str, float]],
    avg_dev: float,
    lam_home: Any,
    lam_away: Any,
) -> dict[str, Any]:
    """把规范四条公式串起来，产出定方向与分流所需的全部读数。

    逐项按规范「落地口径 A 节」取值，**缺一项就不产出该读数**（对应子项
    `available=False` + `missing`），不补任何默认值。

    返回的 `available` 是「平局这一节能否被**完整**评估」（保护 + 分流都齐）。
    调用方只拿它决定**平局这一臂是否参与三向比较**，不再据此把整场判【未定】
    —— 见 `identify_direction_and_matrix` 里关于偏离规范 A 字面的说明。

    ## `B_draw` 的取值（本项目口径，规范未给公式）

    规范 A 节只说 B_draw 是「v3 平局方向的均差/偏离度调整项」，但 v3 原文的
    平局分支里**没有**这样的项（那里是 `同向和 + (1.2 或 0.4)`）。所以这里
    按 v3 **胜负分支**的同形调整项定义它：

        B_draw = (deviation_平 − avg_deviation) · 0.35 + (hot_cnt_平 − short_cnt_平) · 0.15

    系数 `0.35 / 0.15` 沿用 v3 胜负分支的原文数值，不新造系数。这样 B_draw 是
    本场数据的连续函数（不是常量），符合规范第 5 条「用连续数学取代二值兜底」。
    **这是本项目口径，不是用户原文**，报告与 PR 里必须如此标注。
    """
    missing: list[str] = []

    scarcity = draw_scarcity_compensation(
        n_draw=comparison['平']['combined_sum'],
        n_win=comparison['胜']['combined_sum'],
        n_loss=comparison['负']['combined_sum'],
    )
    if not scarcity['available']:
        missing.append(scarcity['missing'])

    s_win = _finite(assessments['胜'].score_for_direction) if '胜' in assessments else None
    s_loss = _finite(assessments['负'].score_for_direction) if '负' in assessments else None
    if s_win is None:
        missing.append(DRAW_MATH_MISSING['S_win'])
    if s_loss is None:
        missing.append(DRAW_MATH_MISSING['S_loss'])

    delta_wl = abs(s_win - s_loss) if (s_win is not None and s_loss is not None) else None
    weight = draw_balance_weight(delta_wl)
    if not weight['available']:
        missing.append(weight['missing'])

    # S_draw,raw = 平向同向数量之和（`_build_direction_profile` 平分支去掉常量后的返回值）
    s_draw_raw = _finite(assessments['平'].score_for_direction) if '平' in assessments else None
    if s_draw_raw is None:
        missing.append(DRAW_MATH_MISSING['S_draw_raw'])

    # B_draw：见 docstring，本项目口径。
    d_dev = _finite(metrics_map['平']['deviation']) if '平' in metrics_map else None
    if d_dev is None:
        missing.append(DRAW_MATH_MISSING['B_draw'])
        b_draw = None
    else:
        b_draw = (d_dev - avg_dev) * 0.35 + comparison['平']['hot_minus_short'] * 0.15

    protected = {'available': False}
    if scarcity['available'] and weight['available'] and s_draw_raw is not None and b_draw is not None:
        protected = protected_draw_score(
            s_draw_raw=s_draw_raw,
            c_draw=scarcity['c_draw'],
            w_balance=weight['w_balance'],
            b_draw=b_draw,
        )
        if not protected['available']:
            missing.append(protected['missing'])

    g_attack = derive_g_attack(lam_home, lam_away)
    if not g_attack['available']:
        missing.append(g_attack['missing'])

    split = derive_draw_split(
        g_attack['g_attack'] if g_attack['available'] else None,
        comparison['平']['hot_minus_short'],
    )

    # 去重但保序
    seen: set[str] = set()
    deduped = [m for m in missing if not (m in seen or seen.add(m))]

    return {
        # `available` = 平局这一节**能被完整评估**：保护项（C_draw / W_balance /
        # S_draw,raw / B_draw）与分流项（G_attack / ΔM_draw）都齐备。
        #
        # 调用方据此决定平局这一臂能否参与三向比较。为什么分流也算在内：
        # 分流给不出时就算判了「平」也拿不到比分池（`draw_sub_pool` 只能是
        # 整组二元组），一个**无法落到比分**的臂不该赢下方向比较。
        #
        # 实测依据（002 那场：λ 缺失 → `derive_draw_split` 算不出）：
        # 该场 `protected.available` 为 **True**、`S_draw,prot = 17.863`，
        # 而竞争方向 `max(S_胜, S_负) = 13.0353`。若**只看** protected 就让平臂
        # 参战，会判成「平」，但紧接着因缺分流而返回「平 + 侧别未定 + 无
        # draw_sub_pool」—— 方向给出了却落不到任何比分。
        # 两者都要（即只用本字段）时平臂退出，方向回到胜/负比较
        # （`胜 13.0353 / 负 12.2479` → 胜），与回归前 d1be3ab 的结论一致
        # （实测 `d1be3ab` 上 002 判「胜」）。
        #
        # ## 已知代价：方向因此依赖 λ 是否可得（**未收敛，不许当已解决**）
        #
        # `G_attack` 在代码里只出现在 `derive_draw_split`，但它**是否可得决定了
        # 平局臂参不参战**，于是 λ 的有无会改方向。实测 sweep 1000（857 组有 λ）：
        #
        #   同一场「λ 缺失」vs「λ 有值」方向不同 = **188/857 = 21.94%**
        #
        # 这是**数据可得性**在影响结论，不是足球信号。另一条路（闸门只看
        # `protected.available`）能做到 λ 无关（实测 0/857），但代价是 002 会输出
        # 「平」而 `draw_sub_pool=None`、`likely_matrix=未定`，且与 d1be3ab
        # 基线（胜）相反。两条都不干净；本轮按「复现 d1be3ab 基线」选前者，
        # 把 21.94% 留给下一轮定夺（见报告 §8）。
        'available': not deduped and bool(protected.get('available', False)),
        'missing': deduped,
        'scarcity': scarcity,
        'balance': weight,
        'protected': protected,
        'g_attack': g_attack,
        'split': split,
        'b_draw_formula': 'B_draw=(dev_平−avg_dev)·0.35+(hot−short)_平·0.15（本项目口径）',
        'params': {
            'alpha': ALPHA_DRAW_SCARCITY,
            'tau': TAU_BALANCE,
            'beta': BETA_DRAW_PROTECT,
            'gamma1': GAMMA1_ATTACK,
            'gamma2': GAMMA2_DM_DRAW,
            'lambda_baseline': LAMBDA_TOTAL_BASELINE,
        },
    }


def identify_direction_and_matrix(
    dir_metrics: Mapping[str, Mapping[str, float]],
    short_matrix: Mapping[str, Sequence[str]],
    hot_matrix: Mapping[str, Sequence[str]],
    lam_home: Any,
    lam_away: Any,
) -> IdentificationResult:
    """综合规则（用户原文 §0 的 `identify_direction_and_matrix`）。

    1. 对比市短与市热在胜、平、负数量及同向数量之和；
    2. 结合各方向数量与均差/偏离度识别方向特征（含平局少比分专项规则）；
    3. 判定胜/平/负方向后，依据该方向均差与偏离度判断比分更易出自市热还是市短。

    ## 与 v3 原文的差异（五处收紧 + 一次取代）

    * 参数**全部必填、无默认值**：原文的 `dir_metrics=None` 会回落到那个默认值
      常量（已整块删除，全仓零命中），`short_matrix=SHORT_SCORES` 等会让
      `combined_sum` 恒为 9/4/9；
    * 指标缺失时**不猜不补**：直接返回 `predicted_direction='未定'` +
      `degraded=True` + `missing=[...]`，绝不回落到任何默认值；
    * **零信息短路（规范 B 节，必须在保护计算之前）**：三向 `combined_sum` 全为 0
      且三向 `signed_diff` / `deviation` 全为 0.0 时判【未定】+ `degraded=True`。
      零信息下 C_draw=1、W_balance=1，`S_draw,prot` 只剩 β，而胜负得分均为 0
      —— β 会独自决定方向，那是「常量兜底」换了个入口；
    * **平局保护改为连续数学，取代布尔 hint**：`draw_balance_hint` /
      `high_scoring_hint` 两个 bool 参数已删除，改由
      `C_draw` / `W_balance` / `S_draw,prot` / `P_hot|draw` 四条公式决定，
      入参换成 `lam_home` / `lam_away`（`G_attack` 的来源）；
    * `_build_direction_profile` 的平局分支**保留** v3 原文的 `1.2 / 0.4` 二值项，
      即 `S_draw,raw = 同向和 + (1.2 或 0.4)`。被规范取代的是「用这对常量
      **直接定方向**」的布尔兜底，不是常量本身（规范 A 节把 `S_draw,raw`
      定义为「v3 产出的平局基础得分（未加保护前）」，原文含此项）；
    * 平局保护/分流所需变量缺失时，**只把平局这一臂标为不可评估**
      （`s_draw_prot = -inf` 不参与三向比较）+ `degraded=True` + `missing` 点名，
      方向仍由胜/负两臂定出。**这不是规范 A 表「→ 未定」的字面实现**，
      偏离理由见 `identify_direction_and_matrix` 里那段注释：
      按字面「缺任一项就整场未定」会让 3 条既有测试红
      （`even_counts` / `both_distributions_empty` / `case_002`），
      而那 3 条要的正是「缺 λ 也要能定方向」。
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
            hints={"draw_protection": {'available': False, 'missing': missing}},
        )

    comparison = compare_short_vs_hot_counts(
        short_matrix=short_matrix, hot_matrix=hot_matrix,
    )
    avg_dev = sum(metrics_map[d]["deviation"] for d in DIRECTIONS) / len(DIRECTIONS)

    # 零信息短路（规范 B 节：**必须在保护计算之前**）。
    #
    # 整张 31 项表全落在 edge（市均 == 竞彩，diff 全零）时，`short`/`hot` 双向全空，
    # 三向计数为 0、`signed_diff` 与 `deviation` 全为 0.0 —— 本场没有任何判别信息。
    #
    # 为什么必须挡在保护计算之前（规范原文理由）：零信息下 N_non-draw = 0 使
    # C_draw = 1、Δ_wl = 0 使 W_balance = 1，于是 S_draw,prot = β，而胜负得分均为 0
    # —— β 会独自决定方向。那正是 spec §3.0 要消灭的「常量兜底、零判别力」，
    # 只是换了个入口又回来。实测未拦时 107/1000 组全落「平」，就是这条路径。
    zero_info = all(
        comparison[d]["combined_sum"] == 0
        and metrics_map[d]["signed_diff"] == 0.0
        and metrics_map[d]["deviation"] == 0.0
        for d in DIRECTIONS
    )
    if zero_info:
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=(
                "本场 31 项全部落在 edge（市均 == 竞彩，diff 全零）："
                "市短/市热双向计数全为 0，三向均差与偏离度全为 0.0，"
                "无任何判别信息；按规范 B 节在保护计算之前短路，判【未定】"
            ),
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={},
            matrix_comparison={},
            degraded=True,
            missing=[
                "胜.counted=0", "平.counted=0", "负.counted=0",
                "全部31项落edge(市均==竞彩,diff全零)",
            ],
            hints={"draw_protection": {'available': False, 'missing': ['零信息短路']}},
        )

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

    # ------------------------------------------------------------------ #
    # 平局专项保护（连续数学，取代布尔 hint）
    #
    # 顺序严格按规范 D 节：数量与偏离 → 规则一 → 规则二 → 定方向 →
    # **平局保护** → 定平后分流。零信息已在上面短路，不进入这里。
    # ------------------------------------------------------------------ #
    draw_calc = _compute_draw_protection(
        comparison=comparison,
        assessments=assessments,
        metrics_map=metrics_map,
        avg_dev=avg_dev,
        lam_home=lam_home,
        lam_away=lam_away,
    )
    # 平局保护只决定「平」这一臂能不能参与三向比较，**不是**整场的准入闸门。
    #
    # 规范 D 节的顺序是：数量与偏离 → 规则一 → 规则二 → 定方向 → 平局保护 →
    # 定平后分流。保护与分流都在**定方向之后**，所以它们缺失时该影响的是
    # 「平局这一臂」和「定平后的比分分组」，不该把胜负方向一起废掉。
    #
    # 2026-12-10 的实测反例：002 那场 combined 13/5/13、三向指标齐全，只因为
    # pack 里没有 λ（`G_attack` 缺失）就整体判【未定】；而 `G_attack` 只进
    # `derive_draw_split`（决定定平后选高平还是低平），与「本场是胜/平/负」无关。
    # 现在这场的平局臂被判为不可评估，方向回到胜/负两臂比较
    # （13.0353 vs 12.2479 → 胜），与回归前 `d1be3ab` 的结论一致。
    draw_arm_available = bool(draw_calc.get('available'))
    draw_arm_missing = list(draw_calc.get('missing') or [])

    # 定方向：平局受保护得分**超过**两个竞争方向才定为平；
    # 否则按三向得分最高者（此时平局用的是受保护得分，不是 raw）。
    s_win = assessments["胜"].score_for_direction
    s_loss = assessments["负"].score_for_direction
    s_draw_prot = (float(draw_calc['protected']['s_draw_prot'])
                   if draw_arm_available else float('-inf'))
    competing = max(s_win, s_loss)

    candidates = {
        "胜": s_win,
        "平": s_draw_prot,
        "负": s_loss,
    }
    chosen_dir = max(DIRECTIONS, key=lambda d: candidates[d])
    if chosen_dir == "平":
        dir_reason = (
            f"平局受保护得分 {s_draw_prot:.4f}（raw {draw_calc['protected']['s_draw_raw']:.4f}"
            f"×C_draw {draw_calc['scarcity']['c_draw']:.4f} + β·W_balance "
            f"{draw_calc['protected']['gain_term']:.4f} + B_draw "
            f"{draw_calc['protected']['b_draw']:.4f}）"
            f"超过竞争方向 {competing:.4f}（胜 {s_win:.4f} / 负 {s_loss:.4f}），判【平】"
        )
    else:
        best = assessments[chosen_dir]
        if draw_arm_available:
            draw_note = f"（平局受保护得分 {s_draw_prot:.4f} 未超过 {competing:.4f}）"
        else:
            draw_note = (
                f"（平局这一臂不可评估：{'、'.join(draw_arm_missing) or '缺项'}；"
                "按规范 D 节不参与比较，方向由胜/负两臂定出）"
            )
        dir_reason = (
            f"按同向数量之和({best.combined_count})、短/热分布({best.short_count}/{best.hot_count})及"
            f"均差({best.signed_diff:+.2f})/偏离度({best.deviation:.2f})综合判定主方向为【{chosen_dir}】"
            + draw_note
        )

    chosen_ass = assessments[chosen_dir]
    likely_matrix, matrix_reason, draw_pool = _judge_matrix_from_direction(
        direction=chosen_dir,
        short_cnt=chosen_ass.short_count,
        hot_cnt=chosen_ass.hot_count,
        signed_diff=chosen_ass.signed_diff,
        deviation=chosen_ass.deviation,
        avg_deviation=avg_dev,
        draw_split=draw_calc.get('split'),
    )

    # 平局分流不可用 → 方向虽定，侧别与比分池给不出，标 degraded。
    if chosen_dir == "平" and not (draw_calc.get('split') or {}).get('available'):
        return IdentificationResult(
            predicted_direction=chosen_dir,
            direction_reason=dir_reason,
            likely_matrix="未定",
            matrix_reason=matrix_reason,
            draw_sub_pool=None,
            direction_assessments={k: asdict(v) for k, v in assessments.items()},
            matrix_comparison=comparison,
            degraded=True,
            missing=[(draw_calc.get('split') or {}).get('missing') or '平局分流缺项'],
            hints={"draw_protection": draw_calc},
        )

    # 方向由胜/负两臂定出，但平局这一臂没能参与比较 → 如实标 degraded。
    # 不把方向改成「未定」：胜负证据是齐的，废掉它等于用缺失的分流项
    # 否决已有的本场数据。`missing` 点名缺的是什么，读者能分辨「这场的平局
    # 没被评估过」与「这场判不出方向」。
    return IdentificationResult(
        predicted_direction=chosen_dir,
        direction_reason=dir_reason,
        likely_matrix=likely_matrix,
        matrix_reason=matrix_reason,
        draw_sub_pool=draw_pool,
        direction_assessments={k: asdict(v) for k, v in assessments.items()},
        matrix_comparison=comparison,
        degraded=not draw_arm_available,
        missing=draw_arm_missing if not draw_arm_available else [],
        hints={"draw_protection": draw_calc},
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
            # **主防线**：零个有价比分 -> 该方向不出现 -> 上游 `_check_metrics`
            # 按「方向缺席」判成缺失 -> `identify_direction_and_matrix` 判【未定】。
            # 不要删这行（`_check_metrics` 里那条 `counted <= 0` 是冗余第二道，
            # 删了这行它兜不住同样的语义）。
            continue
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

    **已废弃的判定入口**：布尔 `high_scoring_hint` 不再参与平局高低平分流，
    分流改由连续数学 `derive_draw_split`（`P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`）
    完成。本函数与 `HIGH_SCORING_GOALS_MIN` 仅保留为**兼容读**，供报告层展示
    「λ_total 是否越过旧阈值」；`identify_direction_and_matrix` 不再用它判方向。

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
# 平局专项保护的连续数学（用户 2026-12-10 逐字定义）
# --------------------------------------------------------------------------- #
#: 平局保护计算的失败原因（`missing` 用语），供报告与测试共用。
DRAW_MATH_MISSING = {
    'N_draw': '平.N_draw',
    'Nbar_non_draw': 'N̄_non_draw(胜/负有效比分数任一为0)',
    'S_win': '胜.score_for_direction',
    'S_loss': '负.score_for_direction',
    'S_draw_raw': '平.S_draw,raw',
    'B_draw': '平.B_draw',
    'G_attack': 'G_attack(无有效总进球报价)',
    'dM_draw': '平.hot_minus_short',
}


def draw_scarcity_compensation(
    n_draw: Any, n_win: Any, n_loss: Any,
) -> dict[str, Any]:
    """稀疏度补偿 `C_draw = 1 + α · ln(1 + N̄_non-draw / N_draw)`。

    公式逐字取自用户 2026-12-10 定义（`α = ALPHA_DRAW_SCARCITY`）。

    缺项处理（按规范 A 节）：`N_draw <= 0` 或胜/负任一为 0 → `available=False`，
    **不补默认值**——补了会让 C_draw 变成常量 1，正是要消灭的兜底。
    """
    nd = _finite(n_draw)
    nw = _finite(n_win)
    nl = _finite(n_loss)
    if nd is None or nw is None or nl is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['N_draw'],
                'reason': 'N_draw / N_win / N_loss 缺项，C_draw 不计算'}
    if nd <= 0:
        return {'available': False, 'missing': DRAW_MATH_MISSING['N_draw'],
                'reason': f'N_draw={nd:g} ≤ 0（平向零个有效具体比分），C_draw 无定义'}
    if nw <= 0 or nl <= 0:
        return {'available': False,
                'missing': DRAW_MATH_MISSING['Nbar_non_draw'],
                'reason': f'N_win={nw:g} / N_loss={nl:g} 有 0，N̄_non-draw 无定义'}
    n_bar = (nw + nl) / 2
    ratio = n_bar / nd
    c_draw = 1 + ALPHA_DRAW_SCARCITY * math.log(1 + ratio)
    return {
        'available': True,
        'n_draw': nd,
        'n_bar_non_draw': n_bar,
        'ratio': round(ratio, 4),
        'c_draw': round(c_draw, 4),
        'alpha': ALPHA_DRAW_SCARCITY,
    }


def draw_balance_weight(delta_wl: Any, tau: Any = None) -> dict[str, Any]:
    """胜负胶着权重 `W_balance = exp(−Δ_wl² / (2τ²))` ∈ (0, 1]。

    公式逐字取自用户定义。`Δ_wl = |S_win − S_loss|`，`τ = TAU_BALANCE`。
    `Δ_wl` 缺失 → `available=False`，不拿 0 顶替（Δ=0 会让 W=1，等于假装最胶着）。
    """
    t = TAU_BALANCE if tau is None else _finite(tau)
    if t is None or t <= 0:
        return {'available': False, 'missing': 'τ', 'reason': f'τ={tau!r} 非正'}
    d = _finite(delta_wl)
    if d is None:
        return {'available': False, 'missing': 'Δ_wl',
                'reason': 'Δ_wl 缺失，W_balance 不计算'}
    w = math.exp(-(d ** 2) / (2 * t ** 2))
    return {'available': True, 'delta_wl': round(d, 4), 'tau': t,
            'w_balance': round(w, 6)}


def protected_draw_score(
    s_draw_raw: Any, c_draw: Any, w_balance: Any, b_draw: Any,
) -> dict[str, Any]:
    """平局受保护得分 `S_draw,prot = S_draw,raw · C_draw + β · W_balance + B_draw`。

    公式逐字取自用户定义（`β = BETA_DRAW_PROTECT`）。四项缺任一 → 不可计算。
    `B_draw` **不许补 0**：规范 A 节明确「缺失 → 未定，不补 0」。
    """
    raw = _finite(s_draw_raw)
    c = _finite(c_draw)
    w = _finite(w_balance)
    b = _finite(b_draw)
    if raw is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['S_draw_raw'],
                'reason': 'S_draw,raw 缺失'}
    if c is None:
        return {'available': False, 'missing': 'C_draw', 'reason': 'C_draw 缺失'}
    if w is None:
        return {'available': False, 'missing': 'W_balance', 'reason': 'W_balance 缺失'}
    if b is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['B_draw'],
                'reason': 'B_draw 缺失（规范要求不补 0）'}
    base = raw * c
    gain = BETA_DRAW_PROTECT * w
    total = base + gain + b
    return {
        'available': True,
        's_draw_raw': round(raw, 4),
        'c_draw': round(c, 4),
        'base_term': round(base, 4),
        'beta': BETA_DRAW_PROTECT,
        'w_balance': round(w, 6),
        'gain_term': round(gain, 4),
        'b_draw': round(b, 4),
        's_draw_prot': round(total, 4),
    }


def derive_g_attack(lam_home: Any, lam_away: Any) -> dict[str, Any]:
    """`G_attack = ln(λ_total / baseline)`，baseline = `LAMBDA_TOTAL_BASELINE`。

    λ 缺任一侧或 λ_total ≤ 0 → 本函数返回 `available=False`（规范 A 节把这种
    情形记作「无有效报价 → 未定」）。注意：这个 `False` 只让**分流**算不出来，
    调用方据此把平局这一臂标为不可评估，**不等于整场未定**。
    """
    h = _finite(lam_home)
    a = _finite(lam_away)
    if h is None or a is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': 'λ 缺任一侧，G_attack 不计算'}
    total = h + a
    if total <= 0:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': f'λ_total={total:g} 非正，对数无定义'}
    g = math.log(total / LAMBDA_TOTAL_BASELINE)
    return {'available': True, 'lambda_total': round(total, 4),
            'baseline': LAMBDA_TOTAL_BASELINE, 'g_attack': round(g, 4)}


def derive_draw_split(g_attack: Any, d_m_draw: Any) -> dict[str, Any]:
    """`P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`，`P_short|draw = 1 − P_hot|draw`。

    公式逐字取自用户定义。`P_hot|draw ≥ 0.5` → 倾 2-2/3-3（市热高平），
    否则倾 0-0/1-1（市短低平）。缺项 → `available=False`，**不默认低平**。
    """
    g = _finite(g_attack)
    dm = _finite(d_m_draw)
    if g is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': 'G_attack 缺失，分流失效'}
    if dm is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['dM_draw'],
                'reason': 'ΔM_draw 缺失，分流失效'}
    z = GAMMA1_ATTACK * g + GAMMA2_DM_DRAW * dm
    p_hot = 1 / (1 + math.exp(-z))
    p_short = 1 - p_hot
    high = p_hot >= 0.5
    return {
        'available': True,
        'g_attack': round(g, 4),
        'd_m_draw': round(dm, 4),
        'gamma1': GAMMA1_ATTACK,
        'gamma2': GAMMA2_DM_DRAW,
        'z': round(z, 4),
        'p_hot_draw': round(p_hot, 6),
        'p_short_draw': round(p_short, 6),
        'prefer': '市热高平(2-2/3-3)' if high else '市短低平(0-0/1-1)',
        'high_draw': high,
    }


# --------------------------------------------------------------------------- #
# 独立门面：本模块对外的两个接缝（判读入口 + 归因契约映射）
# --------------------------------------------------------------------------- #
#: 本模块对 `blade_deepseek_pipeline` 的**全部依赖**，逐项列出以便核对。
#:
#: 这四项都是**纯函数 / 静态方法**，不读任何运行时状态、不产出任何引擎产物：
#:
#:   * `DeepSeekAnalyzer.split_hot_short(rows)` —— 分组判据（去水隐含概率差）
#:   * `DeepSeekAnalyzer._raw_odds_rows(pack)`  —— 31 表行（调用方传入，本模块不调）
#:   * `DeepSeekAnalyzer._row_diff(row)`        —— `Δ = 市均赔率 − 竞彩赔率`
#:   * `_score_wdl(score)`                      —— 比分 → 胜/平/负（模块级纯函数）
#:
#: 导入是**惰性**的（只在 `per_match_matrices` / `per_match_dir_metrics` 里），
#: 所以本模块在只做公式计算时连 pipeline 都不需要。独立性由
#: `tests/test_direction_v3_engine_independence.py` 用 AST + 运行时双保险钉住。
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

    这是仲裁层 / 报告层唯一需要调用的入口。它只依赖本模块自己的计算，加上
    pipeline 里那四个纯函数（见 `V3_PIPELINE_DEPENDENCIES`），不依赖任何
    引擎产物：输入只要本场 31 表行（`_raw_odds_rows` 的产物或其上游），
    加上可选的 λ。

    返回 `{available, degraded, reason, predicted_direction, direction_reason,
    likely_matrix, matrix_reason, draw_sub_pool, direction_assessments,
    matrix_comparison, dir_metrics, hints, static_baseline}`。

    任一层缺失（无有价行 / 指标缺方向 / λ 缺）都如实标 `degraded=True` 并给出
    原因，**不回落**任何默认指标、静态 9/4/9 或默认平局比分。
    """
    mats = per_match_matrices(rows)
    dm = per_match_dir_metrics(rows)

    base: dict[str, Any] = {
        'dir_metrics': dm,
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
        lam_home=lam_home,
        lam_away=lam_away,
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
        'draw_protection': (result.hints or {}).get('draw_protection') or {},
    }


# --------------------------------------------------------------------------- #
# 归因契约映射（纯函数，只做形状转换，不含任何判定逻辑）
# --------------------------------------------------------------------------- #
#: `attribution_direction` 契约里 `side` 的两个合法侧别字面量。
#:
#: 与 `_judge_matrix_from_direction` 的 `likely_matrix` 取值同一套：
#: 那边只产出「市热 / 市短 / 未定」三个值，这里只认前两个。
CONTRACT_SIDE_HOT = '市热'
CONTRACT_SIDE_SHORT = '市短'


def to_attribution_contract(result: IdentificationResult) -> dict[str, Any]:
    """把 v3 `IdentificationResult` 映射成 `attribution_direction` 的返回形状。

    **只产出契约里的四个键，不多不少**（形状取自指定的输出契约）：

        {'direction': '胜'|'平'|'负'|'',
         'from_counts': bool,
         'side': '市热'|'市短'|'',
         'counts': {'胜': n, '平': n, '负': n}}   # 三键恒在

    多一个键就是在定义新契约：调用方一旦读它，这个接缝就再也换不回去了。
    判别过程的可读理由留在 `result.direction_reason`，需要的人直接读
    `IdentificationResult`，不经这条契约。

    ## 为什么四键各自是这个取值（逐项给依据，不靠约定俗成）

    * `direction`：**只有** `胜/平/负` 算方向。`DIRECTION_UNDECIDED`（「未定」）
      与任何非三向取值一律映射成空串 —— 契约里空串就是「没有方向」，下游
      据此不收窄池子。把「未定」原样漏进 `direction` 会让下游把它当一个方向用。
    * `from_counts`：`direction` 非空时为 True。v3 的方向**永远**由本场数据
      算出（同向数量之和 + 偏离度 + 平局保护的连续数学），**不存在**「退回
      池内理论概率质量」那条兜底链，所以「有方向」等价于「归因侧给出了方向」。
      未定时为 False —— 没有方向，就谈不上「由只数定出」。这条与
      `attribution_direction` 的语义一致：`from_counts` 区分的是「归因定出」
      与「兜底猜出」，不是「用了乘法还是用了比较」。
    * `side`：取 `likely_matrix` 的 `市热` / `市短`。方向未定时 v3 把
      `likely_matrix` 写成「未定」（不做侧别反推），这里映射成空串，与
      `attribution_direction` 拿不到侧别时的空值同义。**不猜侧别**。
      注意这与 `attribution_direction` 的 `side`（只数归因落在哪一侧）不是
      同一个概念：v3 的侧别是「比分更易出自哪一侧」的反推读数。两者能对齐，
      是因为 `counts` 必须与 `side` 同源 —— 见下一条。
    * `counts`：**该侧**在三向上的项数，即 `matrix_comparison[d]['hot_count']`
      或 `['short_count']`，与 `side` 取同一列。这保持了
      `attribution_direction` 里 `counts` 的原义（归因侧各方向有多少只），
      不是 `combined_sum`（那是两侧之和，换了量纲会让人把 13/5/13 读成
      「一侧 13 只」）。侧别未定时三键为 0：没有侧别就没有「该侧项数」，
      填 combined_sum 会凭空造出一个侧别。

    ## 一个已知的取值组合（不是缺陷，是如实映射）

    方向已定但侧别未定会出现一次：`平` 且平局分流不可用（
    `_judge_matrix_from_direction` 返回「未定」并标 `degraded`）。此时
    `direction='平'`、`from_counts=True`、`side=''`、`counts` 三键全 0。
    不把 `combined_sum` 顶上来的理由同上：那会凭空造出一个侧别。

    ## 不做的事

    * 不读、不写任何全局状态，不 import pipeline，**不改** `result`；
    * 不把 `direction_assessments` / `matrix_comparison` / `draw_protection`
      折进返回值 —— 那些是 v3 的完整留痕，调用方要就该直接读 `result`。
    """
    if not isinstance(result, IdentificationResult):
        raise TypeError(
            f'to_attribution_contract 需要 IdentificationResult，收到 {type(result).__name__}'
        )

    direction = result.predicted_direction
    decided = direction in DIRECTIONS
    direction_out = direction if decided else ''

    side_raw = result.likely_matrix
    side = side_raw if side_raw in (CONTRACT_SIDE_HOT, CONTRACT_SIDE_SHORT) else ''

    counts = {d: 0 for d in DIRECTIONS}
    comparison = result.matrix_comparison if isinstance(result.matrix_comparison, Mapping) else {}
    if side:
        key = 'hot_count' if side == CONTRACT_SIDE_HOT else 'short_count'
        for d in DIRECTIONS:
            entry = comparison.get(d)
            if isinstance(entry, Mapping):
                counts[d] = int(entry.get(key) or 0)

    return {
        'direction': direction_out,
        'from_counts': bool(direction_out),
        'side': side,
        'counts': counts,
    }
