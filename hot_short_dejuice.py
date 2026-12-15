"""市热 / 市短的唯一分类器。

阈值、剔除、爆点、标签和汇总字段与 2026-12-15 给出的
``HotShortDejuiceClassifier`` 一致。归属比较使用未舍入的 ΔP；
``round`` 只用于核对列和汇总里的展示数字。本模块没有演示入口。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class RawScoreOdds:
    score: str
    market_odds: Optional[float]
    jc_odds: Optional[float]


@dataclass
class DejuicedScoreItem:
    score: str
    side: str                       # 'W' / 'D' / 'L' / 'OTHER'
    goals: int
    market_odds: float
    jc_odds: float
    raw_odds_diff: float            # 仅作核对：展示用的 market_odds - jc_odds
    market_dejuiced_prob: float     # 市均去水概率（未舍入，供复算）
    jc_dejuiced_prob: float         # 竞彩去水概率（未舍入，供复算）
    delta_prob: float               # 未舍入核心差值：market - jc
    label: str                      # '市热' / '市短' / '中性'
    is_explosive: bool = False      # 15~25 赔率区间有效中高赔候选


def _parse_side_and_goals(score: str) -> tuple[str, int]:
    if score.startswith("胜"):
        return "W", 99
    if score.startswith("平"):
        return "D", 99
    if score.startswith("负"):
        return "L", 99
    if "-" in score:
        parts = score.split("-")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            h, a = int(parts[0]), int(parts[1])
            side = "W" if h > a else ("D" if h == a else "L")
            return side, h + a
    return "OTHER", 99


class HotShortDejuiceClassifier:
    """
    基于去水隐含概率差的市热 / 市短分类器：
      - delta_prob = P_market_dejuiced - P_jc_dejuiced
      - delta_prob > +eps  -> 市热（市场均赔去水概率高于竞彩）
      - delta_prob < -eps  -> 市短（市场均赔去水概率低于竞彩）
      - |delta_prob| <= eps -> 中性
    """

    def __init__(
        self,
        eps: float = 0.0015,
        max_odds_cutoff: float = 50.0,
        max_goals_cutoff: int = 7,
        explosive_min_odds: float = 15.0,
        explosive_max_odds: float = 25.0,
    ) -> None:
        self.eps = eps
        self.max_odds_cutoff = max_odds_cutoff
        self.max_goals_cutoff = max_goals_cutoff
        self.explosive_min_odds = explosive_min_odds
        self.explosive_max_odds = explosive_max_odds

    def _dejuice_pool(self, odds_list: List[float]) -> List[float]:
        """对单个有效赔率池计算去水隐含概率"""
        inv_probs = [1.0 / o for o in odds_list if o > 1.0]
        total_inv = sum(inv_probs)
        if total_inv <= 0:
            return [0.0 for _ in odds_list]
        return [p / total_inv for p in inv_probs]

    def classify(self, raw_items: List[RawScoreOdds]) -> Dict[str, Any]:
        valid_raw: List[tuple[RawScoreOdds, str, int]] = []
        excluded: List[Dict[str, Any]] = []

        for item in raw_items:
            side, goals = _parse_side_and_goals(item.score)
            if item.market_odds is None or item.jc_odds is None:
                excluded.append({"score": item.score, "reason": "missing_odds"})
                continue
            if item.market_odds <= 1.0 or item.jc_odds <= 1.0:
                excluded.append({"score": item.score, "reason": "invalid_odds<=1"})
                continue
            if goals >= self.max_goals_cutoff or max(item.market_odds, item.jc_odds) >= self.max_odds_cutoff:
                excluded.append({"score": item.score, "reason": "extreme_odds_or_goals_noise"})
                continue
            valid_raw.append((item, side, goals))

        if not valid_raw:
            return {
                "items": [],
                "hot": [],
                "short": [],
                "neutral": [],
                "explosive_scores": [],
                "summary": {},
                "excluded": excluded,
            }

        market_pool = [x[0].market_odds for x in valid_raw]  # type: ignore[arg-type]
        jc_pool = [x[0].jc_odds for x in valid_raw]          # type: ignore[arg-type]

        p_mkt_list = self._dejuice_pool(market_pool)
        p_jc_list = self._dejuice_pool(jc_pool)

        classified: List[DejuicedScoreItem] = []
        hot_items: List[DejuicedScoreItem] = []
        short_items: List[DejuicedScoreItem] = []
        neutral_items: List[DejuicedScoreItem] = []
        explosive_scores: List[str] = []

        for idx, (raw, side, goals) in enumerate(valid_raw):
            m_odds = float(raw.market_odds)  # type: ignore[arg-type]
            j_odds = float(raw.jc_odds)      # type: ignore[arg-type]
            pm = p_mkt_list[idx]
            pj = p_jc_list[idx]
            dp = pm - pj

            if dp > self.eps:
                label = "市热"
            elif dp < -self.eps:
                label = "市短"
            else:
                label = "中性"

            is_exp = (
                self.explosive_min_odds <= m_odds <= self.explosive_max_odds
                or self.explosive_min_odds <= j_odds <= self.explosive_max_odds
            )
            if is_exp:
                explosive_scores.append(raw.score)

            entry = DejuicedScoreItem(
                score=raw.score,
                side=side,
                goals=goals,
                market_odds=m_odds,
                jc_odds=j_odds,
                raw_odds_diff=round(m_odds - j_odds, 4),
                market_dejuiced_prob=pm,
                jc_dejuiced_prob=pj,
                delta_prob=dp,
                label=label,
                is_explosive=is_exp,
            )
            classified.append(entry)
            if label == "市热":
                hot_items.append(entry)
            elif label == "市短":
                short_items.append(entry)
            else:
                neutral_items.append(entry)

        def _group_stats(group: List[DejuicedScoreItem]) -> Dict[str, Any]:
            counts = {"W": 0, "D": 0, "L": 0, "OTHER": 0}
            for g in group:
                counts[g.side] = counts.get(g.side, 0) + 1
            n = len(group)
            head_side = max(("W", "D", "L"), key=lambda s: counts[s]) if n > 0 else None
            shown = [round(g.delta_prob, 6) for g in group]
            avg_dp = round(sum(shown) / n, 6) if n > 0 else 0.0
            avg_abs_dp = round(sum(abs(value) for value in shown) / n, 6) if n > 0 else 0.0
            return {
                "count": n,
                "side_counts": counts,
                "head_side": head_side,
                "avg_delta_prob": avg_dp,
                "avg_abs_delta_prob": avg_abs_dp,
                "scores": [g.score for g in group],
            }

        hot_stats = _group_stats(hot_items)
        short_stats = _group_stats(short_items)

        return {
            "items": classified,
            "hot": hot_items,
            "short": short_items,
            "neutral": neutral_items,
            "explosive_scores": explosive_scores,
            "summary": {
                "valid_count": len(classified),
                "excluded_count": len(excluded),
                "hot_minus_short_count": len(hot_items) - len(short_items),
                "hot": hot_stats,
                "short": short_stats,
                "neutral_count": len(neutral_items),
            },
            "excluded": excluded,
        }


_SCORE_TOKEN_PATTERN = r"(?:\d+-\d+|胜其它|平其它|负其它)"
_NUM_OR_DASH_PATTERN = r"(?:\d+(?:\.\d+)?|-|—)"

# 匹配类似：
# "  01  1-0       9.18 7.77%    9.00  7.61%    -0.38  澳比"
# "  10  5-0          - 1.75%   35.00  1.96%    -0.84  竞比"
# "  29  胜其它       - 4.09%   15.00  4.57%    -1.15  竞比"
_ROW_REGEX = re.compile(
    rf"^\s*\d+\s+({_SCORE_TOKEN_PATTERN})\s+({_NUM_OR_DASH_PATTERN})(?:\s+\d+(?:\.\d+)?%)?\s+({_NUM_OR_DASH_PATTERN})(?:\s+\d+(?:\.\d+)?%)?"
)

#: 附注里的比分不属 31 项。主表不收，也不从附注行另抽。
_FOOTNOTE_SCORES = frozenset({"3-4", "4-3", "4-4"})


def _to_float_or_none(token: str) -> Optional[float]:
    cleaned = token.strip()
    if cleaned in ("", "-", "—"):
        return None
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def parse_31_table_to_raw_odds(table_text: str) -> List[RawScoreOdds]:
    """将【31项市均×竞彩对比表】文本解析为 List[RawScoreOdds]。

    列顺序固定为先市均、后竞彩。``-`` 与 ``—`` 都是缺赔。
    """
    results: List[RawScoreOdds] = []
    seen_scores: set[str] = set()

    for raw_line in table_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if (
            line.startswith("序")
            or line.startswith("比分")
            or line.startswith("汇总")
            or line.startswith("附注")
            or ("赔率" in line and "占比" in line)
        ):
            continue

        match = _ROW_REGEX.match(raw_line)
        if not match:
            continue

        score, mkt_str, jc_str = match.group(1), match.group(2), match.group(3)
        if score in _FOOTNOTE_SCORES or score in seen_scores:
            continue
        seen_scores.add(score)

        results.append(
            RawScoreOdds(
                score=score,
                market_odds=_to_float_or_none(mkt_str),
                jc_odds=_to_float_or_none(jc_str),
            )
        )

    return results


def analyze_31_table_text(
    table_text: str,
    eps: float = 0.0015,
    max_odds_cutoff: float = 50.0,
    max_goals_cutoff: int = 7,
) -> Dict[str, Any]:
    """文本解析后直接交给去水分类器。"""
    raw_odds_list = parse_31_table_to_raw_odds(table_text)
    classifier = HotShortDejuiceClassifier(
        eps=eps,
        max_odds_cutoff=max_odds_cutoff,
        max_goals_cutoff=max_goals_cutoff,
    )
    classification = classifier.classify(raw_odds_list)
    return {
        "parsed_count": len(raw_odds_list),
        "raw_odds": raw_odds_list,
        "classification": classification,
    }
