"""市热 / 市短的唯一分类器。

去水用比例法：仅对市场波胆与竞彩比分双方均有有效赔率的项归一化，
得到 p_mkt_nv、p_jc_nv。缺项不进入去水差名单，也不把残差摊回其余项。

锚点 p_anchor = 0.5 * (p_mkt_nv + p_jc_nv)。
相对差 rel_diff = (p_mkt_nv - p_jc_nv) / p_anchor；p_anchor <= 0 当中性。

分桶相对阈值（未舍入原值比较，恰好等于阈值算中性）：
  p_anchor >= 0.05 → ±0.08（main）
  0.01 <= p_anchor < 0.05 → ±0.14（mid）
  p_anchor < 0.01 → ±0.25（tail）

rel_diff > +thr → 市热；rel_diff < -thr → 市短；其余中性，不进名单。
既有过滤保留：缺赔、总进球 ≥ 7、任一侧赔率 ≥ 50 不进归一化与群组；
15～25 保留并标爆点。``round`` 只用于核对列和汇总里的展示数字。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Union


@dataclass
class RawScoreOdds:
    score: str
    market_odds: Optional[float]
    jc_odds: Optional[float]


@dataclass
class OddsPair:
    """参考实现入参。``score_line`` 接到流水线的 ``score``。"""
    score_line: str
    market_odds: Optional[float]
    jc_odds: Optional[float]


@dataclass
class BucketThresholds:
    """分桶相对阈值。本次固化默认值，可调但不在这里扫参。"""
    main_rel: float = 0.08
    mid_rel: float = 0.14
    tail_rel: float = 0.25


@dataclass
class DejuicedScoreItem:
    score: str
    side: str                       # 'W' / 'D' / 'L' / 'OTHER'
    goals: int
    market_odds: float
    jc_odds: float
    raw_odds_diff: float            # 仅作核对：展示用的 market_odds - jc_odds
    market_dejuiced_prob: float     # 市场去水概率（未舍入，供复算）
    jc_dejuiced_prob: float         # 竞彩去水概率（未舍入，供复算）
    delta_prob: float               # 未舍入绝对差：p_mkt_nv - p_jc_nv（排序/展示）
    label: str                      # '市热' / '市短' / '中性'
    is_explosive: bool = False      # 15~25 赔率区间有效中高赔候选
    p_anchor: float = 0.0           # 0.5 * (p_mkt_nv + p_jc_nv)
    rel_diff: float = 0.0           # 未舍入相对差
    bucket: str = ""                # 'main' / 'mid' / 'tail'
    threshold: float = 0.0          # 本项所用相对阈值


OddsInput = Union[RawScoreOdds, OddsPair]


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


def _as_raw(item: Any) -> RawScoreOdds:
    if isinstance(item, RawScoreOdds):
        return item
    if isinstance(item, OddsPair):
        return RawScoreOdds(item.score_line, item.market_odds, item.jc_odds)
    score = getattr(item, "score", None)
    if score is None:
        score = getattr(item, "score_line", "")
    return RawScoreOdds(
        str(score or ""),
        getattr(item, "market_odds", None),
        getattr(item, "jc_odds", None),
    )


def _positive_odds(value: Optional[float]) -> bool:
    return value is not None and value > 0.0


def bucket_threshold(p_anchor: float, thresholds: BucketThresholds) -> tuple[str, float]:
    """按锚点概率选桶。边界：0.05 进 main，0.01 进 mid。"""
    if p_anchor >= 0.05:
        return "main", float(thresholds.main_rel)
    if p_anchor >= 0.01:
        return "mid", float(thresholds.mid_rel)
    return "tail", float(thresholds.tail_rel)


def label_from_relative(
    rel_diff: float,
    p_anchor: float,
    thresholds: BucketThresholds,
) -> tuple[str, str, float]:
    """未舍入相对差对照本桶阈值。恰好等于 ±thr 算中性。"""
    bucket, thr = bucket_threshold(p_anchor, thresholds)
    if p_anchor <= 0.0:
        return "中性", bucket, thr
    if rel_diff > thr:
        return "市热", bucket, thr
    if rel_diff < -thr:
        return "市短", bucket, thr
    return "中性", bucket, thr


class HotShortDejuiceClassifier:
    """
    基于分桶相对去水概率差的市热 / 市短分类器。
    市场 = 境外主流 25/26 项波胆；竞彩 = 中国竞彩 31 项比分盘。
    """

    def __init__(
        self,
        thresholds: Optional[BucketThresholds] = None,
        max_odds_cutoff: float = 50.0,
        max_goals_cutoff: int = 7,
        explosive_min_odds: float = 15.0,
        explosive_max_odds: float = 25.0,
        main_rel: float = 0.08,
        mid_rel: float = 0.14,
        tail_rel: float = 0.25,
    ) -> None:
        self.thresholds = thresholds or BucketThresholds(
            main_rel=main_rel, mid_rel=mid_rel, tail_rel=tail_rel,
        )
        self.max_odds_cutoff = max_odds_cutoff
        self.max_goals_cutoff = max_goals_cutoff
        self.explosive_min_odds = explosive_min_odds
        self.explosive_max_odds = explosive_max_odds

    def _dejuice_pool(self, odds_list: List[float]) -> List[float]:
        """比例法去水。池内各项均已确认双方有效，不补零、不摊残差。"""
        inv_probs = [1.0 / o for o in odds_list]
        total_inv = sum(inv_probs)
        if total_inv <= 0:
            return [0.0 for _ in odds_list]
        return [p / total_inv for p in inv_probs]

    def classify(self, raw_items: Sequence[OddsInput] | Iterable[Any]) -> Dict[str, Any]:
        valid_raw: List[tuple[RawScoreOdds, str, int]] = []
        excluded: List[Dict[str, Any]] = []

        for raw in raw_items:
            item = _as_raw(raw)
            side, goals = _parse_side_and_goals(item.score)
            if not _positive_odds(item.market_odds) or not _positive_odds(item.jc_odds):
                excluded.append({"score": item.score, "reason": "missing_odds"})
                continue
            market_odds = float(item.market_odds)  # type: ignore[arg-type]
            jc_odds = float(item.jc_odds)  # type: ignore[arg-type]
            if market_odds <= 1.0 or jc_odds <= 1.0:
                excluded.append({"score": item.score, "reason": "invalid_odds<=1"})
                continue
            if goals >= self.max_goals_cutoff or max(market_odds, jc_odds) >= self.max_odds_cutoff:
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
                "skipped": excluded,
                "neutral_count": 0,
                "signals": {},
                "hot_scores": [],
                "short_scores": [],
            }

        market_pool = [float(x[0].market_odds) for x in valid_raw]  # type: ignore[arg-type]
        jc_pool = [float(x[0].jc_odds) for x in valid_raw]  # type: ignore[arg-type]

        p_mkt_list = self._dejuice_pool(market_pool)
        p_jc_list = self._dejuice_pool(jc_pool)

        classified: List[DejuicedScoreItem] = []
        hot_items: List[DejuicedScoreItem] = []
        short_items: List[DejuicedScoreItem] = []
        neutral_items: List[DejuicedScoreItem] = []
        explosive_scores: List[str] = []
        signals: Dict[str, Dict[str, Any]] = {}

        for idx, (raw, side, goals) in enumerate(valid_raw):
            m_odds = float(raw.market_odds)  # type: ignore[arg-type]
            j_odds = float(raw.jc_odds)      # type: ignore[arg-type]
            pm = p_mkt_list[idx]
            pj = p_jc_list[idx]
            dp = pm - pj
            p_anchor = 0.5 * (pm + pj)
            if p_anchor <= 0.0:
                rel_diff = 0.0
            else:
                rel_diff = (pm - pj) / p_anchor
            label, bucket, thr = label_from_relative(rel_diff, p_anchor, self.thresholds)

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
                p_anchor=p_anchor,
                rel_diff=rel_diff,
                bucket=bucket,
                threshold=thr,
            )
            classified.append(entry)
            signals[raw.score] = {
                "p_mkt_nv": pm,
                "p_jc_nv": pj,
                "p_anchor": p_anchor,
                "rel_diff": rel_diff,
                "bucket": bucket,
                "threshold": thr,
                "label": label,
            }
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
        hot_scores = [g.score for g in hot_items]
        short_scores = [g.score for g in short_items]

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
            "skipped": excluded,
            "neutral_count": len(neutral_items),
            "signals": signals,
            "hot_scores": hot_scores,
            "short_scores": short_scores,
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

    列顺序固定为先市场波胆、后竞彩。``-`` 与 ``—`` 都是缺赔。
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
    thresholds: Optional[BucketThresholds] = None,
    max_odds_cutoff: float = 50.0,
    max_goals_cutoff: int = 7,
) -> Dict[str, Any]:
    """文本解析后直接交给去水分类器。"""
    raw_odds_list = parse_31_table_to_raw_odds(table_text)
    classifier = HotShortDejuiceClassifier(
        thresholds=thresholds,
        max_odds_cutoff=max_odds_cutoff,
        max_goals_cutoff=max_goals_cutoff,
    )
    classification = classifier.classify(raw_odds_list)
    return {
        "parsed_count": len(raw_odds_list),
        "raw_odds": raw_odds_list,
        "classification": classification,
    }


def roster_sets(classification: Dict[str, Any]) -> tuple[set[str], set[str]]:
    """给需要 ``set(hot)`` / ``set(short)`` 的调用方。优先用比分名单。"""
    hot = classification.get("hot_scores")
    short = classification.get("short_scores")
    if hot is None:
        hot = [
            getattr(item, "score", item) if not isinstance(item, str) else item
            for item in (classification.get("hot") or [])
        ]
    if short is None:
        short = [
            getattr(item, "score", item) if not isinstance(item, str) else item
            for item in (classification.get("short") or [])
        ]
    return set(hot), set(short)
