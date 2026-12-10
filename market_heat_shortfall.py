"""市热 / 市短的资金口径供给层（用户 2026-12-04 给定，逐字实现）。

与 `blade_deepseek_pipeline.DeepSeekAnalyzer.split_hot_short` 的**赔率差口径**
是两个不同来源，永不混排：

* **资金口径**（本模块）：成交量占比 vs 隐含概率 + 庄家盈亏。能算出
  `heat_concentration_ratio`（市热集中度），这是「极度过热全向熔断」的输入。
* **赔率差口径**（`split_hot_short`）：去水隐含概率差（市均占比 − 竞彩占比），
  市均占比低于竞彩为市短、高于为市热、相等为边界、缺赔 missing。它算不出集中度。
  **注意符号已随口径反转**：旧口径「市均原始赔率低 = 市短」，在新口径下同一项
  通常落在市热一侧（市均赔率低 ⇒ 按 1/odds 归一后的占比更高 ⇒ 判市热）。

**方向判定一律由 `split_hot_short` 的比分归因给出。** 资金口径只提供方向层
**读数**与集中度：读数进报告展示，集中度喂引擎的「极度过热全向熔断」，
两者都不参与方向判定、不参与候选收窄。

纯函数、无副作用、不联网、可被 `scripts/build_single_file.py` 内嵌。
"""
from dataclasses import dataclass
from typing import Any


@dataclass
class OutcomeMarketData:
    """单个选项（胜平负 / 大小球 / 具体波胆）的交易与盈亏快照"""
    key: str                     # 标识: 如 'home', 'draw', 'away', 'over', 'under' 或 '1-0', '0-0'
    implied_prob: float          # 理论隐含概率 (0.0 ~ 1.0)，由赔率或泊松分布得出
    volume_share: float          # 实际成交量占比 (0.0 ~ 1.0)
    back_pending_vol: float      # 买方挂牌量（主买热度）
    lay_pending_vol: float       # 卖方挂牌量（庄家/大户承接阻力）
    bookmaker_pnl: float         # 庄家盈亏值（负数表示庄家亏钱/赔付风险，正数表示庄家赚钱）


def _population_std(values: list[float]) -> float:
    """总体标准差（ddof=0），与 `numpy.std(values)` 逐位同值。

    为什么不用 numpy：本模块要进单文件内嵌运行时，内嵌层只保证标准库。
    这里按定义实现 `sqrt(mean((x - mean)^2))`，不做任何四舍五入，故与
    `np.std` 的 float64 结果一致（守卫 `test_pnl_std_is_population_not_sample`
    钉住 ddof=0：换成样本标准差后数值与排序都会变）。
    """
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    return float(variance ** 0.5)


def extract_market_heat_and_shortfall(
    dir_snapshots: list[OutcomeMarketData],
    score_snapshots: list[OutcomeMarketData],
    heat_vol_ratio_th: float = 1.30,      # 市热阈值：成交占比 >= 理论概率的 1.30 倍
    short_vol_ratio_th: float = 0.65,     # 市短阈值：成交占比 <= 理论概率的 0.65 倍
    top_k_scores: int = 3                 # 最多提取前 K 个极端市热/市短比分
) -> dict[str, Any]:
    """
    自动计算市热·市短分布特征及市热集中度
    返回字典可直接解包注入 MatchContextV2
    """
    market_heat_dirs: list[str] = []
    market_short_dirs: list[str] = []

    # ---------------------------------------------------------
    # 1. 计算【方向维度】市热与市短 (胜平负 + 大小球)
    # ---------------------------------------------------------
    heat_volume_accumulator = 0.0
    total_dir_volume = sum(d.volume_share for d in dir_snapshots) or 1.0

    for item in dir_snapshots:
        safe_prob = max(item.implied_prob, 0.01)
        vol_ratio = item.volume_share / safe_prob

        # 挂牌失衡度：买方挂牌远大于卖方挂牌 (>1.5倍) 说明资金疯狂涌入排队
        pending_imbalance = item.back_pending_vol / max(item.lay_pending_vol, 1.0)

        # 判定【市热方向】：成交超配 + 庄家盈亏为负（或买盘挂牌严重踩踏）
        is_heat = (vol_ratio >= heat_vol_ratio_th and item.bookmaker_pnl < 0) or \
                  (pending_imbalance >= 1.8 and item.bookmaker_pnl < 0)

        # 判定【市短方向】：成交量萎缩断层 + 庄家盈亏为正（高利润保护区）
        is_short = (vol_ratio <= short_vol_ratio_th and item.bookmaker_pnl > 0)

        if is_heat:
            market_heat_dirs.append(item.key)
            heat_volume_accumulator += item.volume_share
        elif is_short:
            market_short_dirs.append(item.key)

    # 计算市热集中度 (0.0 ~ 1.0)，用于触发 V2 引擎的"极度过热全向熔断"
    # 归一化处理（因 dir_snapshots 包含胜平负和大小球两个独立市场，总份额约为 2.0）
    heat_concentration_ratio = round(min(heat_volume_accumulator / total_dir_volume, 1.0), 3)

    # ---------------------------------------------------------
    # 2. 计算【波胆维度】市热比分与市短比分
    # ---------------------------------------------------------
    heat_score_candidates: list[tuple[str, float]] = []
    short_score_candidates: list[tuple[str, float]] = []

    # 提取庄家盈亏标准差，用于动态衡量"深度亏损"与"丰厚盈利"
    pnls = [s.bookmaker_pnl for s in score_snapshots]
    pnl_std = _population_std(pnls) if len(pnls) > 1 else 1.0
    pnl_std = max(pnl_std, 1.0)

    for sc_item in score_snapshots:
        safe_prob = max(sc_item.implied_prob, 0.005)
        vol_ratio = sc_item.volume_share / safe_prob
        pending_pressure = sc_item.back_pending_vol / max(sc_item.lay_pending_vol, 1.0)

        # 综合热度压力指数 = 成交超配倍数 * 0.5 + 庄家亏损归一化强度 * 0.35 + 挂牌踩踏度 * 0.15
        loss_severity = max(-sc_item.bookmaker_pnl / pnl_std, 0.0)
        heat_index = (vol_ratio * 0.50) + (loss_severity * 0.35) + (min(pending_pressure, 3.0) * 0.15)

        # 综合市短保护指数 = 成交萎缩程度 * 0.5 + 庄家盈利归一化强度 * 0.5
        profit_strength = max(sc_item.bookmaker_pnl / pnl_std, 0.0)
        short_index = ((1.0 / max(vol_ratio, 0.1)) * 0.50) + (profit_strength * 0.50)

        # 过滤入围市热比分：必须是庄家亏钱项 且 成交占比超配
        if sc_item.bookmaker_pnl < 0 and vol_ratio >= 1.15:
            heat_score_candidates.append((sc_item.key, heat_index))

        # 过滤入围市短比分：必须是庄家赚钱项 且 成交量低于理论预期
        if sc_item.bookmaker_pnl > 0 and vol_ratio <= 0.85:
            short_score_candidates.append((sc_item.key, short_index))

    # 按指数降序截取 Top-K 极端比分
    heat_score_candidates.sort(key=lambda x: x[1], reverse=True)
    short_score_candidates.sort(key=lambda x: x[1], reverse=True)

    market_heat_scores = [x[0] for x in heat_score_candidates[:top_k_scores]]
    market_short_scores = [x[0] for x in short_score_candidates[:top_k_scores]]

    # 兜底校验：防止市热比分与市短比分出现任何交集
    market_short_scores = [s for s in market_short_scores if s not in market_heat_scores]

    return {
        "market_heat_dirs": market_heat_dirs,
        "market_heat_scores": market_heat_scores,
        "market_short_dirs": market_short_dirs,
        "market_short_scores": market_short_scores,
        "heat_concentration_ratio": heat_concentration_ratio
    }


if __name__ == "__main__":
    # 1. 模拟从必发 / 澳客抓取的胜平负与大小球资金快照
    raw_dirs = [
        OutcomeMarketData("home",  implied_prob=0.48, volume_share=0.71, back_pending_vol=85000, lay_pending_vol=12000, bookmaker_pnl=-42000),
        OutcomeMarketData("draw",  implied_prob=0.28, volume_share=0.14, back_pending_vol=5000,  lay_pending_vol=22000, bookmaker_pnl=+28000),
        OutcomeMarketData("away",  implied_prob=0.24, volume_share=0.15, back_pending_vol=6000,  lay_pending_vol=19000, bookmaker_pnl=+25000),
        OutcomeMarketData("over",  implied_prob=0.55, volume_share=0.78, back_pending_vol=62000, lay_pending_vol=9000,  bookmaker_pnl=-31000),
        OutcomeMarketData("under", implied_prob=0.45, volume_share=0.22, back_pending_vol=4000,  lay_pending_vol=18000, bookmaker_pnl=+29000),
    ]

    # 2. 模拟波胆交易明细快照
    raw_scores = [
        OutcomeMarketData("2-0", implied_prob=0.11, volume_share=0.24, back_pending_vol=18000, lay_pending_vol=2000, bookmaker_pnl=-19500),
        OutcomeMarketData("2-1", implied_prob=0.12, volume_share=0.21, back_pending_vol=15000, lay_pending_vol=3000, bookmaker_pnl=-14200),
        OutcomeMarketData("1-0", implied_prob=0.10, volume_share=0.13, back_pending_vol=8000,  lay_pending_vol=6000, bookmaker_pnl=-4500),
        OutcomeMarketData("1-1", implied_prob=0.11, volume_share=0.07, back_pending_vol=2100,  lay_pending_vol=9500, bookmaker_pnl=+11200),
        OutcomeMarketData("0-0", implied_prob=0.08, volume_share=0.03, back_pending_vol=900,   lay_pending_vol=8200, bookmaker_pnl=+15800),
        OutcomeMarketData("0-1", implied_prob=0.07, volume_share=0.04, back_pending_vol=1100,  lay_pending_vol=7400, bookmaker_pnl=+13400),
    ]

    # 3. 执行预处理特征提取
    extracted_features = extract_market_heat_and_shortfall(raw_dirs, raw_scores)
    for k, v in extracted_features.items():
        print(f"{k}: {v}")
