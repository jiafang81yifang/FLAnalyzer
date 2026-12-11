"""逐比分统一指标：一张表回答「这个比分在本场的两个读数」。

用户 2026-12-11 逐字给定（`spec-2026-12-11-unified-scoreline-metric.py`）：类名、
枚举值、字段名、`prob_eps` 默认值、`to_llm_dict` 的键与正负号含义都不改。

## 两个量纲，不许读成一个

`to_llm_dict` 同时给两个「差」，它们**单位不同、含义不同**：

* `raw_odds_diff` = `O_mkt − O_jc`，**绝对差值**，单位是赔率。`+0.50` 就是
  市均比竞彩高五毛，与赔率本身多大无关。
* `jc_discount_pct` = `(O_mkt − O_jc) / O_mkt × 100`，**比值百分数**。同一个
  `+0.50` 在 3.00 的赔率上是 `+16.67%`，在 15.00 上只有 `+3.33%`。

两者符号约定一致（正 = 竞彩赔率更低 = 压赔；负 = 竞彩更高 = 高赔放水），但
**不能互换、不能互相校验**：折价率排序会把高赔比分排到前面，绝对差排序会把
低赔比分排到前面，这不是 bug 而是量纲不同。给模型的字段名已经把这件事写死，
报告里也必须分列印。

## 分层：动态 tag 不是静态类型

`market_tag` 的回答是「**本场**这个比分的市均去水概率比竞彩高还是低」——
判据是 `mkt_fair_prob − jc_fair_prob`，容差 `prob_eps`，两侧概率缺一就是
`缺赔`。这是**动态层**，只用于本场排序与归因计数。

矩阵「分类」（市短 / 市热 / 缺赔 / 未知）仍是
`score_attribution_rules.static_matrix_type` 的 31 项**静态表**，唯一出处不变。
同一个比分可以「静态属于市热」而「本场归属市短」，报告必须分栏印、各自标层名。
本模块**不产出**静态类型，也不得被当成静态类型的来源。

## 与 `score_attribution_rules.dynamic_hot_short` 的关系

判定层是 `dynamic_hot_short`（`split_hot_short` 的去水概率差），本模块只做逐比分
的展示/载荷视图。两者若不一致，以判定层为权威；`tests/test_unified_scoreline_metric.py`
在既有 fixture 上钉住两边同标签，标签差异即红。

## `prob_eps` 是容差，不是兜底

它只负责「两侧概率几乎相等 → 同价」这一件事。概率为 `None`（缺赔）时**必须先
返回 `缺赔`**，不许因为 `diff` 算不出来（或被当成 0）就落进「同价」；把
`prob_eps` 调大到能吞掉几乎全部比分同样是缺陷，两条都有守卫。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from scoreline_arbitration import jc_discount_rate


class MarketSideTag(str, Enum):
    MARKET_HOT = "市热"     # 市均去水概率 > 竞彩去水概率
    MARKET_SHORT = "市短"   # 市均去水概率 < 竞彩去水概率
    EVEN = "同价"           # 差值在容差内
    MISSING = "缺赔"        # 数据缺失，不估算


@dataclass(frozen=True)
class UnifiedScorelineMetric:
    score: str
    side: str                       # "胜" | "平" | "负"（调用方填，唯一出处 `_score_wdl`）
    market_odds: Optional[float]    # 市均赔率 O_mkt
    jc_odds: Optional[float]        # 竞彩赔率 O_jc
    mkt_fair_prob: Optional[float]  # 市均去水概率 P_mkt_fair (0~1)
    jc_fair_prob: Optional[float]   # 竞彩去水概率 P_jc_fair (0~1)
    prob_eps: float = 1e-4

    @property
    def is_valid(self) -> bool:
        return (
            self.market_odds is not None
            and self.jc_odds is not None
            and math.isfinite(self.market_odds)
            and math.isfinite(self.jc_odds)
            and self.market_odds > 1.0
            and self.jc_odds > 1.0
        )

    @property
    def raw_odds_diff(self) -> Optional[float]:
        """O_mkt - O_jc：>0 竞彩低于市均，<0 竞彩高于市均（**绝对差值**，单位赔率）"""
        if not self.is_valid:
            return None
        assert self.market_odds is not None and self.jc_odds is not None
        return round(self.market_odds - self.jc_odds, 4)

    @property
    def jc_discount_rate(self) -> Optional[float]:
        """(O_mkt - O_jc) / O_mkt：正值为压赔折价，负值为高赔放水（**比值**）。

        唯一实现是 `scoreline_arbitration.jc_discount_rate`——与
        `ScorelineOdds.discount_rate` 同一个函数，不在这里另写一遍。
        """
        if not self.is_valid:
            return None
        return jc_discount_rate(self.market_odds, self.jc_odds)

    @property
    def jc_discount_pct(self) -> Optional[float]:
        rate = self.jc_discount_rate
        return round(rate * 100.0, 2) if rate is not None else None

    @property
    def fair_prob_diff(self) -> Optional[float]:
        """P_mkt_fair - P_jc_fair：>0 为市热，<0 为市短"""
        if (
            self.mkt_fair_prob is None
            or self.jc_fair_prob is None
            or not (math.isfinite(self.mkt_fair_prob) and math.isfinite(self.jc_fair_prob))
        ):
            return None
        return self.mkt_fair_prob - self.jc_fair_prob

    @property
    def market_tag(self) -> MarketSideTag:
        if not self.is_valid:
            return MarketSideTag.MISSING
        diff = self.fair_prob_diff
        if diff is None:
            return MarketSideTag.MISSING
        if diff > self.prob_eps:
            return MarketSideTag.MARKET_HOT
        if diff < -self.prob_eps:
            return MarketSideTag.MARKET_SHORT
        return MarketSideTag.EVEN

    def to_llm_dict(self) -> dict[str, object]:
        """输出给 DeepSeek 的统一字段字典，正负号含义固定不变。

        两个「差」的量纲不同，读的人（模型、报告）必须分开理解：

        * `jc_discount_pct`：`(O_mkt − O_jc) / O_mkt × 100`，**比值百分数**；
          正=竞彩压赔，负=竞彩放水。它回答「竞彩相对市均便宜/贵了百分之几」。
        * `raw_odds_diff`：`O_mkt − O_jc`，**绝对差值**（单位赔率）；
          正=竞彩更低。它回答「差了几个赔率点」，与赔率本身的大小无关。

        两者不可互相换算、不可互相校验：+0.50 的绝对差在 3.00 上是 16.67%
        折价，在 15.00 上只有 3.33%。

        `market_tag` 只是**本场**去水概率高低的归属（动态层），不是 31 项静态
        矩阵类型；静态类型由 `score_attribution_rules.static_matrix_type` 给。
        """
        return {
            "score": self.score,
            "side": self.side,
            "market_odds": round(self.market_odds, 2) if self.market_odds else None,
            "jc_odds": round(self.jc_odds, 2) if self.jc_odds else None,
            "jc_discount_pct": self.jc_discount_pct,   # 正=竞彩压赔，负=竞彩放水（比值百分数）
            "raw_odds_diff": self.raw_odds_diff,       # 市均 - 竞彩（正=竞彩更低，绝对差值）
            "market_tag": self.market_tag.value,       # 仅表示去水概率高低归属（动态层）
        }
