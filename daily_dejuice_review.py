"""每日赛果复盘：实际比分落在市热、市短还是中性。

统计字段只使用 ``stats_summary`` 里已有的键。阵营分母只计这三格。
剔除和缺赛果不进分母。三种命中率不写进这一段。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from hot_short_dejuice import (
    BucketThresholds,
    DejuicedScoreItem,
    HotShortDejuiceClassifier,
    RawScoreOdds,
)


@dataclass
class SettledMatchReviewInput:
    match_id: str
    match_name: str
    actual_score: Optional[str]
    raw_odds_rows: List[RawScoreOdds]
    pred_primary: Optional[str] = None
    pred_secondary: Optional[str] = None
    funnel_result: Optional[Dict[str, Any]] = None


_REASON_CN = {
    "missing_odds": "缺赔",
    "invalid_odds<=1": "赔率无效",
    "extreme_odds_or_goals_noise": "极端封顶",
}


def _normalize_score_str(score: Optional[str]) -> Optional[str]:
    if not score:
        return None
    s = score.strip()
    if ":" in s and "-" not in s:
        s = s.replace(":", "-")
    return s


def _reason_cn(reason: str) -> str:
    return _REASON_CN.get(reason, "未入池")


def review_single_settled_match(
    record: SettledMatchReviewInput,
    classifier: HotShortDejuiceClassifier,
) -> Dict[str, Any]:
    actual = _normalize_score_str(record.actual_score)
    cls_out = classifier.classify(record.raw_odds_rows)
    items: List[DejuicedScoreItem] = cls_out.get("items", [])

    matched_item: Optional[DejuicedScoreItem] = None
    if actual:
        matched_item = next((it for it in items if it.score == actual), None)

    if not actual:
        bucket = "missing_actual"
        bucket_cn = "缺实际赛果"
    elif matched_item is not None:
        bucket = matched_item.label
        bucket_cn = matched_item.label
    else:
        excluded_reasons = [
            ex.get("reason", "excluded")
            for ex in cls_out.get("excluded", [])
            if _normalize_score_str(ex.get("score")) == actual
        ]
        reason = _reason_cn(str(excluded_reasons[0])) if excluded_reasons else "未入池"
        bucket = "filtered_or_unlisted"
        bucket_cn = f"已剔除/未入池（{reason}）"

    hit_primary = bool(
        actual and record.pred_primary and _normalize_score_str(record.pred_primary) == actual
    )
    hit_secondary = bool(
        actual and record.pred_secondary and _normalize_score_str(record.pred_secondary) == actual
    )

    reviewed = {
        "match_id": record.match_id,
        "match_name": record.match_name,
        "actual_score": actual,
        "actual_side_label": bucket,
        "actual_side_cn": bucket_cn,
        "delta_prob": matched_item.delta_prob if matched_item else None,
        "market_dejuiced_prob": matched_item.market_dejuiced_prob if matched_item else None,
        "jc_dejuiced_prob": matched_item.jc_dejuiced_prob if matched_item else None,
        "raw_odds_diff": matched_item.raw_odds_diff if matched_item else None,
        "pred_primary": record.pred_primary,
        "pred_secondary": record.pred_secondary,
        "hit_primary": hit_primary,
        "hit_secondary": hit_secondary,
        "group_summary": cls_out.get("summary", {}),
        "filtered_gt50_hit": False,
        "rescued_hit": False,
    }
    if record.funnel_result:
        from four_layer_score_funnel import backtest_columns
        columns = backtest_columns(actual, record.funnel_result)
        reviewed["filtered_gt50_hit"] = bool(columns["filtered_gt50_hit"])
        reviewed["rescued_hit"] = bool(columns["rescued_hit"])
    return reviewed


def _avg_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "—"
    return f"{float(value):.6f}"


def build_daily_dejuice_review(
    records: List[SettledMatchReviewInput],
    thresholds: Optional[BucketThresholds] = None,
    max_odds_cutoff: float = 50.0,
    max_goals_cutoff: int = 7,
) -> Dict[str, Any]:
    classifier = HotShortDejuiceClassifier(
        thresholds=thresholds,
        max_odds_cutoff=max_odds_cutoff,
        max_goals_cutoff=max_goals_cutoff,
    )

    per_match: List[Dict[str, Any]] = []
    side_counts: Dict[str, int] = {"市热": 0, "市短": 0, "中性": 0}
    side_delta_probs: Dict[str, List[float]] = {"市热": [], "市短": [], "中性": []}
    excluded_or_missing: List[Dict[str, Any]] = []

    primary_hits = 0
    any_score_hits = 0
    valid_settled_count = 0

    for rec in records:
        res = review_single_settled_match(rec, classifier)
        per_match.append(res)

        label = res["actual_side_label"]
        if label in side_counts:
            valid_settled_count += 1
            side_counts[label] += 1
            if res["delta_prob"] is not None:
                side_delta_probs[label].append(res["delta_prob"])
            if res["hit_primary"]:
                primary_hits += 1
            if res["hit_primary"] or res["hit_secondary"]:
                any_score_hits += 1
        else:
            excluded_or_missing.append(res)

    def _ratio(num: int, den: int) -> float:
        return round((num / den) * 100.0, 2) if den > 0 else 0.0

    stats_summary: Dict[str, Any] = {
        "total_records": len(records),
        "valid_settled_count": valid_settled_count,
        "excluded_or_missing_count": len(excluded_or_missing),
        "hot_count": side_counts["市热"],
        "short_count": side_counts["市短"],
        "neutral_count": side_counts["中性"],
        "hot_share_pct": _ratio(side_counts["市热"], valid_settled_count),
        "short_share_pct": _ratio(side_counts["市短"], valid_settled_count),
        "neutral_share_pct": _ratio(side_counts["中性"], valid_settled_count),
        "hot_avg_delta_prob": round(
            sum(side_delta_probs["市热"]) / len(side_delta_probs["市热"]), 6
        ) if side_delta_probs["市热"] else None,
        "short_avg_delta_prob": round(
            sum(side_delta_probs["市短"]) / len(side_delta_probs["市短"]), 6
        ) if side_delta_probs["市短"] else None,
        "primary_hit_count": primary_hits,
        "primary_hit_pct": _ratio(primary_hits, valid_settled_count),
        "any_score_hit_count": any_score_hits,
        "any_score_hit_pct": _ratio(any_score_hits, valid_settled_count),
    }

    lines: List[str] = [
        "【去水概率差口径 · 实际比分阵营统计】",
        (
            f"有效完赛 {valid_settled_count}/{len(records)} 场"
            f"（剔除/缺赛果 {len(excluded_or_missing)} 场，不计入阵营分母）"
        ),
        (
            f"落在市热: {side_counts['市热']}/{valid_settled_count} ({stats_summary['hot_share_pct']:.2f}%)"
            f"｜落在市短: {side_counts['市短']}/{valid_settled_count} ({stats_summary['short_share_pct']:.2f}%)"
            f"｜落在中性: {side_counts['中性']}/{valid_settled_count} ({stats_summary['neutral_share_pct']:.2f}%)"
        ),
        (
            f"市热去水概率差均值: {_avg_text(stats_summary['hot_avg_delta_prob'])}"
            f"｜市短去水概率差均值: {_avg_text(stats_summary['short_avg_delta_prob'])}"
        ),
    ]

    return {
        "per_match": per_match,
        "excluded_or_missing": excluded_or_missing,
        "stats_summary": stats_summary,
        "report_lines": lines,
    }
