"""竞彩比分折价仲裁：折价率 Top N + 平局反超门控 + 首选/次选接管。

用户 2026-12-11 逐字给定，两版合并：门控与 Top N 用**第二版**
（`spec-2026-12-11-scoreline-gate-v2.py`），`arbitrate_match_prediction` 的组合
逻辑来自第一版（`spec-2026-12-11-scoreline-arbitration.py`）。符号名、数据类
字段、函数签名、返回值键名、`DrawGateConfig` 三个默认阈值、`block_reasons`
文案一律照原文，不增不改。

## 折价率只剩一个出处

`discount_rate = (市均 − 竞彩) / 市均`，量纲是**赔率比值**，不是百分点：

* 正值 = 竞彩赔率低于市均 = **压赔**（竞彩对这个比分更看好，把赔付压下来）；
* 负值 = 竞彩赔率高于市均 = **高赔放水**（竞彩不看好，用高赔把人推向别处）。

它与另一把尺子 `Δ = 市均赔率 − 竞彩官方赔率`（绝对差，单位是赔率）**不是同一
个量**：Δ=+0.50 在 3.00 的赔率上是 16.7% 的折价，在 15.00 的赔率上只有 3.3%。
两者都在仓里，用途不同——Δ 是 31 表逐项展示的「差」，折价率是排序/门控的判据。
全仓任何「竞彩折价 / 压赔深度」的算式都只认模块级 `jc_discount_rate()`：
`ScorelineOdds.discount_rate` 与 `UnifiedScorelineMetric.jc_discount_rate` 都是
它的投影，不许各自再写一遍。

## 方向不在数据类里

第二版 `ScorelineOdds` **没有** `side` 字段：方向不是比分对象的属性，而是
`blade_deepseek_pipeline._score_wdl(score)` 的读数。本模块在同方向候选处现算它，
**不复制**任何比分→方向表（那会是第二套判据）。

## 不重算平局保护

`s_draw_prot` / `s_win` / `s_loss` 是 `score_direction_v3` 已经算出的连续量
（`draw_protection.s_draw_prot` 与 `scores` 三向），本模块**只读、只比较**，
平局保护四式（α=0.35 / τ=1.6 / β=8.71 / γ1=0.9 / γ2=0.22）一个字都不动。
门控在它之上只加两层**折价证据**：核心平局折价门槛、0-0 高赔放水拦截。
这两层的阈值**不是字面量**：`calibrate_draw_gate()` 用本场有效比分的折价率分布
现算上四分位 / 中位 / 下四分位（用户 2026-12-11 判定原来的 0.05 / -0.15 / 0.03
是必须清除的固化阈值）。标定不可用时门控返回 `allow_draw_override=None` 并点名
缺什么，**不回落任何默认值**。

## 两个方向不许混成一个

`evaluate_draw_override_gate` 的 `final_direction` 是「门控 + 非平局得分优势」
给出的**兜底方向**，不是本场归因头向。`arbitrate_match_prediction` 里主推方向
优先取 `model_top_direction`（31 项归因头向，判据 `dev_delta >= 0.5 or
(short_cnt - hot_cnt) >= 2`）；只有在 `model_top_direction` 不合法且门控拦截时
才用 `fallback_direction`，且 `direction_source` 里带 `degraded` 标记，报告据此
照实披露，不静默回退。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Literal

SideType = Literal["胜", "平", "负"]

DIRECTIONS: tuple[str, str, str] = ("胜", "平", "负")

#: `direction_source` 里的降级标记。报告读它决定是否印「降级」字样：
#: 回退方向是「非平局得分更高」这一条，不是本场归因头向，必须让读者看见。
DIRECTION_SOURCE_DEGRADED_MARK = "degraded"

#: 主推方向的三个来源（与 `score_direction_v3` / `score_attribution_rules` 同一套
#: 中文词汇；报告直接印，不另立英文码）。
SOURCE_GATE_OVERRIDE = "平局反超门控放行"
SOURCE_MODEL_TOP = "模型概率面最高方向(平局门控拦截)"
SOURCE_SCORE_FALLBACK = "非平局得分优势回退(平局门控拦截)"
#: 方向定不出来时的降级来源：首选取本场折价最深的比分，方向按该比分反推。
#: 它是**折价读数**，不是归因结论，因此必然带 `degraded` 标记。
SOURCE_DEEPEST_DISCOUNT = "本场折价最深比分反推方向"


def jc_discount_rate(market_odds: Any, jc_odds: Any) -> float | None:
    """**全仓唯一**的竞彩折价率实现：`(O_mkt − O_jc) / O_mkt`。

    * 正数 = 竞彩赔率低于市均 = 压赔；负数 = 竞彩高于市均 = 高赔放水；
    * 量纲是**赔率比值**（不是百分点、也不是赔率绝对差）。

    `Δ = 市均赔率 − 竞彩官方赔率` 是另一个量（绝对差，单位赔率），31 表逐项展示
    的「差」用的是它。同一个 +0.50 的 Δ 在 3.00 上是 16.67% 折价，在 15.00 上
    只有 3.33%，所以两个量不可互换、不可互相校验。

    任一侧缺失 / 非有限 / ≤ 1 时返回 `None`（缺就是缺，不补 0）。
    """
    market = _finite_number(market_odds)
    jc = _finite_number(jc_odds)
    if market is None or jc is None or market <= 1.0 or jc <= 1.0:
        return None
    return (market - jc) / market


@dataclass(frozen=True)
class ScorelineOdds:
    score: str          # 例如 "0-0", "1-1", "1-2"
    market_odds: float  # 市均赔率（如澳客/外围均赔）
    jc_odds: float      # 竞彩赔率

    @property
    def is_valid(self) -> bool:
        return (
            math.isfinite(self.market_odds)
            and math.isfinite(self.jc_odds)
            and self.market_odds > 1.0
            and self.jc_odds > 1.0
        )

    @property
    def discount_rate(self) -> float:
        """竞彩相对市均的折价率：(市均 - 竞彩) / 市均。正数为压赔，负数为高赔放水。

        唯一实现是模块级 `jc_discount_rate`——本 property 只是它在数据类上的
        投影，不另写一遍算式。
        """
        rate = jc_discount_rate(self.market_odds, self.jc_odds)
        return float("nan") if rate is None else rate


def get_top_discounted_scores(
    items: Iterable[ScorelineOdds],
    top_n: int = 5,
    only_positive_discount: bool = True,
) -> list[dict[str, float | str]]:
    """计算竞彩折价率 Top N 比分，过滤无效/缺赔项。"""
    valid_items = [x for x in items if x.is_valid]
    if only_positive_discount:
        valid_items = [x for x in valid_items if x.discount_rate > 0]

    ranked = sorted(valid_items, key=lambda x: x.discount_rate, reverse=True)[:top_n]
    return [
        {
            "score": x.score,
            "market_odds": round(x.market_odds, 2),
            "jc_odds": round(x.jc_odds, 2),
            "discount_rate": round(x.discount_rate, 4),
            "discount_pct": f"{x.discount_rate * 100:.2f}%",
        }
        for x in ranked
    ]


@dataclass(frozen=True)
class DrawGateConfig:
    """平局反超门控的**本场标定值**（不含任何字面量阈值）。

    ## 为什么不再有 `0.05 / -0.15 / 0.03`

    用户 2026-12-11 判定那三个字面量是**固化阈值**，必须清除。同一个「5% 折价」
    在两类比赛里含义相反：

    * 全盘普遍压赔的场次（大量比分折价 8%~15%），5% 只是全场最浅的一档，
      「核心平局有 5%」不构成任何防守证据，门控却会放行；
    * 全盘高赔放水的场次（多数折价为负），某个平局 +5% 已是全场最强的压赔信号，
      门控却会拦截。

    阈值固定 = 丢掉「本场折价的相对位置」，只留一个与场次无关的绝对刻度。
    这与「禁用布尔 hint / 任何常量兜底」是同一条铁律。

    ## 字段（旧名 → 新名，语义已变）

    | 旧字段 | 新字段 | 含义 |
    |---|---|---|
    | `min_core_draw_discount=0.05` | `core_defense_floor` | 本场有效比分折价率的**上四分位**（Q3） |
    | `max_00_dump_tolerance=-0.15` | `dump_ceiling` | 本场**下四分位**（Q1） |
    | `min_11_discount_when_00_high=0.03` | `backup_floor` | 本场**中位数**（Q2） |

    三个值都由 `calibrate_draw_gate()` 从**本场数据**算出，没有一个能在数据缺席时
    被构造出来：默认构造的实例 `available=False`，门控据此返回不可判定。

    ## 分位阶为什么是 0.75 / 0.25 / 0.50（维度无关的比例）

    * 它们是**样本内的比例位置**，不是赔率刻度，也不是绝对百分数：`0.75` 的含义
      永远是「本场折价率最高的四分之一从这里开始」，与这场赔率是 3 还是 30、
      折价是 +2% 还是 +15% 无关。整场折价整体平移时三个门槛同步平移，
      「谁在本场相对更深」这个判断不变——这正是「相对位置」的定义。
    * 三分位 / 十分位同样可选；选四分位是因为本场有效比分通常 15~31 项，
      每档 4~8 个样本，分位点落在实测点上或其插值处，噪声不至于把门槛推到
      极端（十分位在 15 项样本上每档只有 1~2 个点，门槛等于某一项本身）。

    ## 唯一的非秩序锚：折价率的代数原点 0

    纯秩序统计量对「整体平移」是不变量：把全场折价率一齐抬高 10 个百分点，
    分位点和比分自身的折价同步上移，比较结果与平移前一模一样。那意味着
    「全场普遍压赔」与「全场普遍放水」两种完全不同的盘面会被判成同一个结论
    —— 这正是标定要挡掉的病，只不过换了个入口。

    所以规则里还有**一个**不来自分位的锚：`discount_rate` 的零点。它是公式自身的
    中性点（`O_mkt − O_jc = 0` ⟺ 竞彩与市均同价），由比值的定义给出，**不是**
    标定或调参的结果，也不在「被清除的固化阈值」之列（0.05 / -0.15 / 0.03 是
    人为刻度，0 是比值的代数原点）。

    三个门槛因此都是「本场分位」与「代数零点」的组合：

    | 门槛 | 取值 | 含义 |
    |---|---|---|
    | `core_defense_floor` | `max(Q3, 0)` | 必须**是本场前四分之一**，且**确实是压赔**（折价为负不算防守） |
    | `backup_floor` | `max(Q2, 0)` | 必须**不低于本场中位**，且**确实是压赔** |
    | `dump_ceiling` | `min(Q1, 0)` | 必须**落在本场后四分之一**，且**确实是放水**（折价为正不算放水） |

    为什么必须带这个锚：纯分位对整体平移是**不变量**——全场折价一齐抬高 10 个
    百分点，分位点与比分折价同步上移，比较结果一模一样。那样「全场普遍压赔」
    与「全场普遍放水」会被判成同一个结论，正是这套标定要挡掉的病。带上零点后，
    同一张表整体上移会改变「这还是不是压赔/放水」这件事，结论随之变化。
    """

    #: 本场有效比分折价率的上四分位（Q3）：核心平局要达到它才算「有真实防守」。
    core_defense_floor: float | None = None
    #: 本场下四分位（Q1）：0-0 低于它且在平局组内垫底，才判「高赔放水」。
    dump_ceiling: float | None = None
    #: 本场中位数（Q2）：0-0 放水时 1-1 至少要达到它才算兜底。
    backup_floor: float | None = None
    #: 标定用的有效比分样本数（不是平局样本数）。
    valid_sample_size: int = 0
    #: 平局组样本数。
    draw_sample_size: int = 0
    #: 三档分位阶，固定为比例；随配置一起带出，便于审计与守卫核对。
    quantile_ranks: tuple[float, float, float] = (0.75, 0.50, 0.25)
    #: 标定是否成立。False 时门控一律返回不可判定，不回落任何默认值。
    available: bool = False
    #: 不可判定的原因（逐条中文，进 `block_reasons`）。
    missing: tuple[str, ...] = ("未标定：三个门槛必须由 calibrate_draw_gate 从本场分布算出",)


#: 标定所需的最小有效比分样本数。低于它，四分位点就是「某一项本身」，
#: 门槛会随单个比分跳动，等于把噪声当刻度——所以取 8（四分位每档 2 个点起）。
MIN_VALID_SAMPLE_FOR_GATE = 8
#: 平局组至少要两项：一项时「0-0 在平局组内垫底」恒真，次序统计量没有意义。
MIN_DRAW_SAMPLE_FOR_GATE = 2


def quantile(sorted_values: list[float], q: float) -> float | None:
    """线性插值分位（与 numpy 默认的 linear 口径一致，本模块不引依赖）。

    `q` 必须是 (0, 1) 内的**比例**；空样本返回 None。
    """
    if not sorted_values:
        return None
    if q <= 0:
        return sorted_values[0]
    if q >= 1:
        return sorted_values[-1]
    position = (len(sorted_values) - 1) * q
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[int(position)]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def calibrate_draw_gate(items: Iterable[ScorelineOdds]) -> DrawGateConfig:
    """用**本场**有效比分的折价率分布标定三档门槛。没有默认值可回落。

    输入只能是本场数据：`items` 是全量比分（含非平局项）——分位必须建立在
    整张盘面上，只拿平局组算分位会让「3 项里的 Q3」恒等于最大值。

    不可判定的三种情形各自点名，返回 `available=False`：

    * 有效比分少于 `MIN_VALID_SAMPLE_FOR_GATE`（分位由单点噪声决定）；
    * 平局组少于 `MIN_DRAW_SAMPLE_FOR_GATE`（次序统计量无意义）；
    * 分位算不出有限数。
    """
    valid = [x for x in items if x.is_valid]
    draw_valid = [x for x in valid if _side_of(x.score) == "平"]
    missing: list[str] = []

    if len(valid) < MIN_VALID_SAMPLE_FOR_GATE:
        missing.append(
            f"有效比分 {len(valid)} 项少于标定所需 {MIN_VALID_SAMPLE_FOR_GATE} 项"
            "（分位点会落在单个项上）"
        )
    if len(draw_valid) < MIN_DRAW_SAMPLE_FOR_GATE:
        missing.append(
            f"平局组仅 {len(draw_valid)} 项（需 ≥{MIN_DRAW_SAMPLE_FOR_GATE} 项才能排次序）"
        )
    if missing:
        return DrawGateConfig(
            valid_sample_size=len(valid), draw_sample_size=len(draw_valid),
            available=False, missing=tuple(missing),
        )

    rates = sorted(x.discount_rate for x in valid)
    ranks = (0.75, 0.50, 0.25)
    q3, q2, q1 = (quantile(rates, q) for q in ranks)
    if not all(isinstance(v, float) and math.isfinite(v) for v in (q3, q2, q1)):
        return DrawGateConfig(
            valid_sample_size=len(valid), draw_sample_size=len(draw_valid),
            available=False,
            missing=("折价率分位无法形成有限数（样本含 NaN/inf）",),
        )
    # 分位与代数原点（0 = 竞彩与市均同价）取交：分位给「本场相对位置」，
    # 原点给「这是压赔还是放水」。见 `DrawGateConfig` 的 docstring。
    return DrawGateConfig(
        core_defense_floor=max(q3, 0.0),
        backup_floor=max(q2, 0.0),
        dump_ceiling=min(q1, 0.0),
        valid_sample_size=len(valid),
        draw_sample_size=len(draw_valid),
        quantile_ranks=ranks,
        available=True,
        missing=(),
    )


def evaluate_draw_override_gate(
    s_draw_prot: float | None,
    s_win: float | None,
    s_loss: float | None,
    draw_items: Iterable[ScorelineOdds],
    cfg: DrawGateConfig | None = None,
    calibration_items: Iterable[ScorelineOdds] | None = None,
) -> dict[str, object]:
    """平局反超门控：得分门槛 + **本场标定**的折价证据两层。

    1. 得分门槛：`S_draw_prot` 必须严格高于 `max(S_win, S_loss)`。这三个得分
       由 `score_direction_v3` 算出，本函数只比较、不重算。
    2. 折价证据（用户给定的两层，阈值全部来自本场分布）：
       * 核心平局（0-0 / 1-1 / 2-2）最大折价 ≥ 本场 Q3 → 有真实防守；
       * 0-0 折价 < 本场 Q1 **且** 在平局组内垫底 → 高赔放水；此时 1-1 必须
         ≥ 本场 Q2 才算兜底。
    3. 不可判定（任一项缺失 / 标定不成立）→ `allow_draw_override=None`，
       `block_reasons` 点名缺什么。**入参缺失一律当缺，不用 0.0 兜底**：
       得分缺失若被当成 0.0，门控会照常给出一个看起来正常的结论。

    `cfg` 不给时用 `calibration_items`（缺省 = `draw_items`）现标定。之所以把两者
    分开：分位必须建立在本场**全量**比分上，而 `draw_items` 只有平局项——只拿平局
    组算 Q3，门槛就恒等于平局组最大值。
    """
    missing_scores = [
        name for name, value in (
            ("s_draw_prot", s_draw_prot), ("s_win", s_win), ("s_loss", s_loss),
        ) if _finite_number(value) is None
    ]
    s_draw = _finite_number(s_draw_prot)
    s_w = _finite_number(s_win)
    s_l = _finite_number(s_loss)
    score_pass: bool | None = (
        None if missing_scores else bool(float(s_draw) > max(float(s_w), float(s_l)))
    )
    best_non_draw_score: float | None = (
        None if (s_w is None or s_l is None) else max(float(s_w), float(s_l))
    )

    draw_list = [x for x in draw_items if x.is_valid]
    valid_draws = {x.score: x for x in draw_list}
    core_scores = ("0-0", "1-1", "2-2")
    core_discounts = {
        s: valid_draws[s].discount_rate for s in core_scores if s in valid_draws
    }
    if cfg is None:
        basis = list(calibration_items) if calibration_items is not None else draw_list
        cfg = calibrate_draw_gate(basis)

    reasons: list[str] = []
    # 回退方向只在「两个非平局得分都存在」时才有定义；缺一个就走不可判定。
    fallback_direction = (
        None if best_non_draw_score is None
        else ("胜" if float(s_w) >= float(s_l) else "负")
    )

    if missing_scores:
        reasons.append(
            "平局保护得分缺失：" + "、".join(missing_scores)
            + "（门控得分门槛无法比较，不按 0 分参与）"
        )
    if not cfg.available:
        reasons.extend(cfg.missing or ("本场折价分位不可判定",))
    if reasons:
        reasons.append(
            "门控不可判定：缺项已在上面点名，不给放行/拦截结论（不回落默认阈值）"
        )
        return {
            "allow_draw_override": None,
            "final_direction": fallback_direction,
            "score_pass": score_pass,
            "has_real_draw_defense": None,
            "anti_dump_pass": None,
            "core_discounts": {k: round(v, 4) for k, v in core_discounts.items()},
            "calibration": _calibration_view(cfg),
            "block_reasons": reasons,
        }

    max_core_discount = max(core_discounts.values()) if core_discounts else float("-inf")
    d_00 = core_discounts.get("0-0", float("nan"))
    d_11 = core_discounts.get("1-1", float("nan"))
    # 平局组内的次序：0-0 是否垫底（`draw_rank_from_bottom` == 1）。
    draw_rates = sorted(x.discount_rate for x in draw_list)
    draw_rank_from_bottom = (
        draw_rates.index(d_00) + 1 if math.isfinite(d_00) and d_00 in draw_rates else None
    )

    # 规则 A：核心平局没有任何一项达到本场 Q3
    has_real_draw_defense = (
        math.isfinite(max_core_discount) and max_core_discount >= cfg.core_defense_floor
    )

    # 规则 B：0-0 既低于本场 Q1、又在平局组内垫底，才算高赔放水
    is_00_dumping = (
        math.isfinite(d_00)
        and d_00 < cfg.dump_ceiling
        and draw_rank_from_bottom == 1
    )
    is_11_defended = math.isfinite(d_11) and d_11 >= cfg.backup_floor
    anti_dump_pass = not (is_00_dumping and not is_11_defended)

    allow_draw_override = bool(score_pass and has_real_draw_defense and anti_dump_pass)

    if not score_pass:
        reasons.append(f"受保护得分({s_draw:.4f})未超过非平局最高分({best_non_draw_score:.4f})")
    if not has_real_draw_defense:
        reasons.append(
            f"核心平局最大折价率({max_core_discount:.2%})低于本场上四分位"
            f"({cfg.core_defense_floor:.2%})"
        )
    if not anti_dump_pass:
        reasons.append(
            f"0-0疑为竞彩高赔放水(折价{d_00:.2%}＜本场下四分位{cfg.dump_ceiling:.2%}"
            f"，平局组内第{draw_rank_from_bottom}低)且1-1折价({d_11:.2%})"
            f"低于本场中位({cfg.backup_floor:.2%})"
        )

    final_direction = "平" if allow_draw_override else fallback_direction

    return {
        "allow_draw_override": allow_draw_override,
        "final_direction": final_direction,
        "score_pass": score_pass,
        "best_non_draw_score": best_non_draw_score,
        "has_real_draw_defense": has_real_draw_defense,
        "anti_dump_pass": anti_dump_pass,
        "core_discounts": {k: round(v, 4) for k, v in core_discounts.items()},
        "calibration": _calibration_view(cfg),
        "draw_rank_from_bottom": draw_rank_from_bottom,
        "block_reasons": reasons,
    }


def _calibration_view(cfg: DrawGateConfig) -> dict[str, object]:
    """门控结果里随附的标定读数（审计与报告都用这一份，不另算）。"""
    return {
        "available": bool(cfg.available),
        "quantile_ranks": list(cfg.quantile_ranks),
        "core_defense_floor": cfg.core_defense_floor,
        "backup_floor": cfg.backup_floor,
        "dump_ceiling": cfg.dump_ceiling,
        "valid_sample_size": cfg.valid_sample_size,
        "draw_sample_size": cfg.draw_sample_size,
        "missing": list(cfg.missing),
    }


def _side_of(score: Any) -> str:
    """比分 → 胜平负。**唯一判据**是 `blade_deepseek_pipeline._score_wdl`。

    惰性 import：本模块可以被单文件版内嵌，那时 `blade_deepseek_pipeline` 已在
    `_sources` 里注册；写死一份比分→方向表就是第二套判据，明令禁止。
    """
    from blade_deepseek_pipeline import _score_wdl

    return str(_score_wdl(score) or "")


def parse_total_goals(score: str) -> int | None:
    """解析 '主-客' 标准比分的净进球数；非标准格式（如 '胜其它'）返回 None。"""
    parts = score.split("-")
    if len(parts) != 2:
        return None
    try:
        h, a = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    return (h + a) if (h >= 0 and a >= 0) else None


def compare_total_to_line(total_goals: Any, ou_line: Any) -> str:
    """总进球与盘口线的**唯一比较判据**：返回 `大` / `小` / `走水` / `待定`。

    `convergence_arbitrator.ou_from_scores` 与 `infer_ou_call` 都走这里，所以
    「总进球 vs 盘口线」在全仓只有一处实现。两个出口的**词汇不变**：
    报告面 `final_ou` 仍印 `大/小/走/空串`（`ou_verdict` 的历史三态），
    `infer_ou_call` 仍印 `大(2.50)/小(2.50)/走水(2.50)/待定`。
    """
    line = _finite_number(ou_line)
    goals = _finite_number(total_goals)
    if line is None or goals is None or line <= 0:
        return "待定"
    if goals > line:
        return "大"
    if goals < line:
        return "小"
    return "走水"


def finite_number(value: Any) -> float | None:
    """有限 float；None / 非数 / NaN / inf 一律视为「缺失」（返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


#: 模块内旧调用点的别名（同一个函数，不另写实现）。
_finite_number = finite_number


def infer_ou_call(primary_score: str | None, ou_line: float | None = None) -> str:
    """按首选比分总进球数与**本场**大小球盘口线判定大小球。

    `ou_line` 缺省 `None`（**不给默认 2.5**）：没有本场盘口线时结论只能是
    `待定`。给它一个默认值等于替这一场编一条线——那是「固化」的一种。
    """
    goals = parse_total_goals(primary_score) if primary_score else None
    if goals is None:
        return "待定"
    verdict = compare_total_to_line(goals, ou_line)
    if verdict == "待定":
        return "待定"
    return f"{verdict}({float(ou_line):.2f})"


def arbitrate_match_prediction(
    all_items: Iterable[ScorelineOdds],
    s_draw_prot: float,
    s_win: float,
    s_loss: float,
    model_top_direction: SideType | None = None,
    ou_line: float | None = None,
    gate_cfg: DrawGateConfig | None = None,
) -> dict[str, object]:
    """
    完整仲裁函数：
    1. 计算竞彩折价率 Top 5
    2. 运行平局反超门控（阈值由**本场**折价分布现标定）
    3. 确定主推方向、首选比分、次选比分及大小球判定

    `ou_line` 缺省 `None`（**不落 2.5**）：本场没抓到盘口线时 `ou_call` 只能是
    `待定`。给一个默认线等于替这一场编一条线，属于「固化」。

    `s_draw_prot` / `s_win` / `s_loss` 必须来自 `score_direction_v3` 的既有输出
    （`draw_protection.s_draw_prot` 与 `scores` 三向），本函数只比较、不重算。

    `model_top_direction` 是**本场 31 项归因头向**（`count_attribution` →
    `head_direction_from_attribution`，判据 `dev_delta >= 0.5 or
    (short_cnt - hot_cnt) >= 2`）。它为 `None` / 非法值时，方向只能取门控的
    非平局得分优势回退，`direction_source` 里会带 `degraded` 标记。

    `gate_cfg` 缺省为 `None`：门控用**本场全量比分**现标定。传一个具体配置只给
    测试与审计用（守卫要能构造固化阈值版做对照），生产链路一律走现标定。
    """
    valid_all = [x for x in all_items if x.is_valid]
    top5 = get_top_discounted_scores(valid_all, top_n=5, only_positive_discount=True)
    gate = evaluate_draw_override_gate(
        s_draw_prot=s_draw_prot,
        s_win=s_win,
        s_loss=s_loss,
        draw_items=[x for x in valid_all if _side_of(x.score) == "平"],
        cfg=gate_cfg,
        calibration_items=valid_all,
    )

    missing: list[str] = []
    if gate["allow_draw_override"] is True:
        main_direction: SideType | None = "平"
        direction_source = SOURCE_GATE_OVERRIDE
    elif model_top_direction in DIRECTIONS:
        main_direction = model_top_direction  # type: ignore[assignment]
        direction_source = SOURCE_MODEL_TOP
    elif gate.get("final_direction") in DIRECTIONS:
        # 门控拦截或不可判定 + 没有合法的归因头向：非平局得分优势是**唯一**还能
        # 拿到的方向。它不是归因结论，`direction_source` 必须带 degraded。
        main_direction = gate["final_direction"]  # type: ignore[assignment]
        direction_source = f"{SOURCE_SCORE_FALLBACK}·{DIRECTION_SOURCE_DEGRADED_MARK}"
    else:
        # 归因头向没有、门控也给不出非平局回退：方向就是不可判定。
        # 这里**不再**取 `max(...)` 或任何默认方向——那会造出一个看起来正常的结论。
        main_direction = None
        direction_source = ""
        missing.append("方向不可判定：无归因头向，且门控未给出非平局得分优势（缺 s_win/s_loss）")

    # 候选比分排序（用户原文的分层，逐层都只用**本场**数据）：
    #   1. 主推方向内、折价为正的项，按折价率降序；
    #   2. 主推方向内其余有效项（折价为负 = 高赔放水），仍按折价率降序。
    # 第 2 层不是「默认值」：它仍是本场同一个方向的真实报价，只是竞彩没压赔。
    # 去掉它会制造一个假的空结论（方向有证据、比分却「不可判定」）；拿别的方向的
    # 比分顶上则是另一个错误（首选方向与主推方向不一致）。
    candidate_scores: list[ScorelineOdds] = []
    if main_direction is not None:
        same_side = [x for x in valid_all if _side_of(x.score) == main_direction]
        candidate_scores = sorted(same_side, key=lambda x: x.discount_rate, reverse=True)
    if main_direction is None or not candidate_scores:
        # 方向定不出来（v3 未定 / 归因头向为空 / 门控给不出非平局回退）或该方向内
        # 一项有价都没有：首选取**本场折价最深**的那一项，方向按该比分反推。
        #
        # 为什么这不是「默认值」：它读的是同一个统计量（本场折价率），没有引入
        # 任何常量、清单或类别表；而且「折价最深的比分」在方向未定时正是唯一还能
        # 从数据里读到的结论。方向来源会标 degraded 并写明「按折价最深比分反推」，
        # 读者能分清这是折价读数、不是归因结论。
        deepest = sorted(
            [x for x in valid_all if x.discount_rate > 0],
            key=lambda x: x.discount_rate, reverse=True,
        )
        if deepest:
            candidate_scores = deepest
            derived = _side_of(deepest[0].score)
            if main_direction is None:
                missing.append(
                    "方向不可判定（v3 未定且无归因头向），首选取本场折价最深比分 "
                    f"{deepest[0].score}，方向按该比分反推为 {derived or '未定'}"
                )
            else:
                missing.append(
                    f"主推方向({main_direction})内无有价比分，首选取本场折价最深比分 "
                    f"{deepest[0].score}，方向按该比分反推为 {derived or '未定'}"
                )
            main_direction = derived if derived in DIRECTIONS else None
            direction_source = f"{SOURCE_DEEPEST_DISCOUNT}·{DIRECTION_SOURCE_DEGRADED_MARK}"
        elif main_direction is not None:
            missing.append(f"主推方向({main_direction})内没有任何有价比分，首选不可判定")
    if main_direction is not None and candidate_scores:
        # 次选必须与首选同一胜平负：跨方向的「①/②」是一份双边推荐。
        primary_side = main_direction
        candidate_scores = [x for x in candidate_scores if _side_of(x.score) == primary_side]
    primary_score = candidate_scores[0].score if candidate_scores else None
    secondary_score = candidate_scores[1].score if len(candidate_scores) >= 2 else None
    # `ou_call` 需要首选比分 + 本场盘口线；缺任一给「待定」，不编线也不编比分。
    ou_call = infer_ou_call(primary_score, ou_line=ou_line)

    return {
        "main_direction": main_direction,
        "direction_source": direction_source,
        "primary_score": primary_score,
        "secondary_score": secondary_score,
        "ou_call": ou_call,
        "top5_discounted": top5,
        "draw_gate": gate,
        "missing": missing,
    }
