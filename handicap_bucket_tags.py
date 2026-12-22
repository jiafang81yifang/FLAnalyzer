"""盘口桶、镜像波胆、防冷补位与异常降权。

分桶只读本场 API-Football 亚盘。缺亚盘时本场盘口桶无效，写「接口亚盘未取到」，
不用胜平负赔率差代理分桶。2.50 大球和 3.50 小球只读接口大小球对应盘口；
没有对应盘口时披露缺口，不用总进球或其他盘口的报价顶替。

核心波胆簇和防冷补位只作标签与候选，不写入可执行首选，也不绕过陷阱门控。
概率最高不作为首选依据。本模块不反推矩阵。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

FavSide = Literal["home", "away"]

MISSING_AH = "接口亚盘未取到"
MISSING_OU25 = "接口二点五大球未取到"
MISSING_OU35 = "接口三点五小球未取到"
MISSING_GOALS = "接口总进球未取到"
PENALTY_OBSERVE = 0.25
PENALTY_CAP = 0.80

BUCKET_CONFIG: dict[str, dict[str, Any]] = {
    "T0": {
        "abs_line": 0.00,
        "settlement": "win_full_draw_push",
        "home_core": ["1-1", "1-0", "0-1", "0-0"],
        "home_hedge": ["2-1", "1-2", "2-2"],
    },
    "T1": {
        "abs_line": 0.25,
        "settlement": "half_win_or_half_loss_on_draw",
        "home_core": ["2-1", "1-1", "1-0", "2-2"],
        "home_hedge": ["1-2", "0-1", "0-0"],
    },
    "T2": {
        "abs_line": 0.50,
        "settlement": "win_full_else_loss",
        "home_core": ["1-0", "2-1", "2-0", "1-1"],
        "home_hedge": ["1-2", "0-0", "2-2"],
    },
    "T3": {
        "abs_line": 0.75,
        "settlement": "win1_half_win_win2_full",
        "home_core": ["2-0", "2-1", "3-1", "1-0"],
        "home_hedge": ["1-1", "1-2", "3-0"],
    },
    "T4": {
        "abs_line": 1.00,
        "settlement": "win1_push_win2_full",
        "home_core": ["2-0", "1-0", "2-1", "3-0"],
        "home_hedge": ["1-1", "1-2", "3-1"],
    },
    "T5": {
        "abs_line": 1.25,
        "settlement": "win1_half_loss_win2_full",
        "home_core": ["2-0", "2-1", "3-1", "3-0"],
        "home_hedge": ["1-0", "1-1", "4-1"],
    },
    "T6": {
        "abs_line": 1.50,
        "settlement": "win2_full_win1_loss",
        "home_core": ["2-0", "3-0", "3-1", "4-0"],
        "home_hedge": ["2-1", "1-1", "4-1"],
    },
    "T7": {
        "abs_line": 1.75,
        "settlement": "win2_half_win_win3_full",
        "home_core": ["3-0", "3-1", "4-1", "4-0"],
        "home_hedge": ["2-0", "2-1", "5-1"],
    },
    "T8": {
        "abs_line": 2.50,
        "settlement": "extreme_split_2_to_3_goals",
        "home_core": ["3-0", "4-0", "4-1", "5-0"],
        "home_hedge": ["2-0", "3-1", "4-2"],
    },
}

SETTLEMENT_CN = {
    "T0": "胜则全赢、平局走水",
    "T1": "平局时赢半或输半",
    "T2": "胜则全赢，否则全输",
    "T3": "赢一球赢半、赢两球全赢",
    "T4": "赢一球走水、赢两球全赢",
    "T5": "赢一球输半、赢两球全赢",
    "T6": "赢两球全赢、赢一球全输",
    "T7": "赢两球赢半、赢三球全赢",
    "T8": "净胜两到三球的极端拆分",
}

BUCKET_CN = {
    "T0": "盘口桶零",
    "T1": "盘口桶一",
    "T2": "盘口桶二",
    "T3": "盘口桶三",
    "T4": "盘口桶四",
    "T5": "盘口桶五",
    "T6": "盘口桶六",
    "T7": "盘口桶七",
    "T8": "盘口桶八",
}

_GOAL_CN = {
    0: "零球",
    1: "一球",
    2: "二球",
    3: "三球",
    4: "四球",
    5: "五球",
    6: "六球",
    7: "七球以上",
}

#: 半档盘防冷优先保留卡在盘口边缘的一球差比分。主让五档补 1-0、1-1。
_HALF_EDGE_HEDGE = {
    "T3": {"home": ("1-1", "1-2"), "away": ("1-1", "2-1")},
    "T5": {"home": ("1-0", "1-1"), "away": ("0-1", "1-1")},
    "T7": {"home": ("2-1", "2-0"), "away": ("1-2", "0-2")},
}


def mirror_score(score: str) -> str:
    parts = score.split("-")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return score
    return f"{parts[1]}-{parts[0]}"


def build_mirror_table(config: dict[str, dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    table: dict[str, dict[str, list[str]]] = {}
    for bucket, cfg in config.items():
        h_core = list(cfg["home_core"])
        h_hedge = list(cfg["home_hedge"])
        table[bucket] = {
            "home_core": h_core,
            "away_core": [mirror_score(s) for s in h_core],
            "home_hedge": h_hedge,
            "away_hedge": [mirror_score(s) for s in h_hedge],
        }
    return table


MIRROR_TABLE = build_mirror_table(BUCKET_CONFIG)


def resolve_bucket(handicap: float | None) -> tuple[str, FavSide, bool]:
    """只按亚盘让球绝对值分桶。缺亚盘时返回空桶，不拿胜平负赔率差代理。"""
    if handicap is None:
        return "", "home", False
    abs_h = abs(float(handicap))
    fav_side: FavSide = "away" if handicap > 0 else "home"
    if abs_h < 0.125:
        return "T0", "home", False
    if abs_h <= 0.375:
        return "T1", fav_side, False
    if abs_h <= 0.625:
        return "T2", fav_side, False
    if abs_h <= 0.875:
        return "T3", fav_side, False
    if abs_h <= 1.125:
        return "T4", fav_side, False
    if abs_h <= 1.375:
        return "T5", fav_side, False
    if abs_h <= 1.625:
        return "T6", fav_side, False
    if abs_h <= 1.875:
        return "T7", fav_side, False
    return "T8", fav_side, False


@dataclass
class MatchTagResult:
    bucket: str
    fav_side: FavSide
    is_proxy_bucket: bool
    settlement: str
    core_scores: list[str]
    hedge_scores: list[str]
    tags: list[str] = field(default_factory=list)
    confidence_penalty: float = 0.0
    bucket_valid: bool = True
    missing_reasons: list[str] = field(default_factory=list)
    observe_only: bool = False
    writes_first_score: bool = False


def _prioritize_half_edge(bucket: str, fav_side: FavSide, hedge: list[str]) -> list[str]:
    wanted = _HALF_EDGE_HEDGE.get(bucket, {}).get(fav_side)
    if not wanted:
        return hedge
    front = [score for score in wanted if score in hedge]
    rest = [score for score in hedge if score not in front]
    return front + rest


def tag_match_snapshot(
    *,
    handicap: float | None,
    fav_side_odds: tuple[float, float] | None = None,
    odds_1x2: tuple[float, float, float] | None = None,
    ou_25_over: float | None = None,
    ou_35_under: float | None = None,
    goal_odds: dict[int, float] | None = None,
    has_7_plus_market: bool = True,
) -> MatchTagResult:
    """给一场比赛打盘口桶标签。胜平负只作对照入参，不参与分桶。"""
    del odds_1x2
    missing: list[str] = []
    if handicap is None:
        tags = [MISSING_AH]
        if ou_25_over is None:
            tags.append(MISSING_OU25)
            missing.append(MISSING_OU25)
        if ou_35_under is None:
            tags.append(MISSING_OU35)
            missing.append(MISSING_OU35)
        if not goal_odds:
            tags.append(MISSING_GOALS)
            missing.append(MISSING_GOALS)
        missing.insert(0, MISSING_AH)
        return MatchTagResult(
            bucket="",
            fav_side="home",
            is_proxy_bucket=False,
            settlement="",
            core_scores=[],
            hedge_scores=[],
            tags=tags,
            confidence_penalty=0.0,
            bucket_valid=False,
            missing_reasons=missing,
            observe_only=False,
            writes_first_score=False,
        )

    bucket, fav_side, is_proxy = resolve_bucket(handicap)
    cfg = BUCKET_CONFIG[bucket]
    mirror = MIRROR_TABLE[bucket]
    core = list(mirror["home_core"] if fav_side == "home" else mirror["away_core"])
    hedge = list(mirror["home_hedge"] if fav_side == "home" else mirror["away_hedge"])
    hedge = _prioritize_half_edge(bucket, fav_side, hedge)
    tags: list[str] = [f"bucket:{bucket}", f"fav:{fav_side}"]
    penalty = 0.0

    if fav_side_odds is not None:
        fav_o, dog_o = fav_side_odds
        if fav_o >= 2.00 and dog_o <= 1.88:
            tags.append("ah_fav_high_water_drag")
            penalty += 0.10

    if ou_25_over is None:
        tags.append(MISSING_OU25)
        missing.append(MISSING_OU25)
    if ou_35_under is None:
        tags.append(MISSING_OU35)
        missing.append(MISSING_OU35)

    big_goal_lock = ou_25_over is not None and ou_25_over <= 1.45
    if big_goal_lock:
        tags.append("ou25_big_goal_lock")
        hedge = [s for s in hedge if s != "0-0"]
        extra = ["2-2", "3-2"] if fav_side == "home" else ["2-2", "2-3"]
        for score in extra:
            if score not in hedge:
                hedge.append(score)

    if big_goal_lock and ou_35_under is not None and ou_35_under < 1.80:
        tags.append("conflict_ou35_under_vs_ou25_over")
        penalty += 0.15

    valleys: list[int] = []
    g5 = None
    g6 = None
    if goal_odds:
        g5, g6 = goal_odds.get(5), goal_odds.get(6)
        if g5 is not None and g6 is not None and g6 < g5:
            tags.append("goal_tail_inversion_6_lt_5")
            penalty += 0.15
        min_val = min(goal_odds.values())
        valleys = [k for k, v in goal_odds.items() if v == min_val]
        if len(valleys) >= 2:
            tags.append("goal_dual_valley")
            tags.append("goal_dual_valley_keys:" + ",".join(str(k) for k in valleys))
        if bucket in {"T6", "T7", "T8"} and (
            len(valleys) >= 2 or (g5 is not None and g6 is not None and g6 < g5)
        ):
            egg = "3-1" if fav_side == "home" else "1-3"
            hedge = [egg]
            tags.append("deep_bucket_hedge_trimmed")
    else:
        tags.append(MISSING_GOALS)
        missing.append(MISSING_GOALS)

    if not has_7_plus_market:
        tags.append("missing_7plus_market")
        penalty += 0.05

    penalty = round(min(penalty, PENALTY_CAP), 2)
    return MatchTagResult(
        bucket=bucket,
        fav_side=fav_side,
        is_proxy_bucket=is_proxy,
        settlement=cfg["settlement"],
        core_scores=core,
        hedge_scores=hedge,
        tags=tags,
        confidence_penalty=penalty,
        bucket_valid=True,
        missing_reasons=missing,
        observe_only=penalty >= PENALTY_OBSERVE,
        writes_first_score=False,
    )


def _goal_odds_from_labels(goals: Any) -> tuple[dict[int, float], bool]:
    raw = goals if isinstance(goals, dict) else {}
    out: dict[int, float] = {}
    has_7 = False
    for key, value in raw.items():
        text = str(key or "").strip()
        try:
            odd = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if odd <= 1.0:
            continue
        if text in {"7+", "7球", "7", "more 7"} or text.startswith("7"):
            has_7 = True
            continue
        digits = text.replace("球", "")
        if digits.isdigit():
            number = int(digits)
            if 0 <= number <= 6 and number not in out:
                out[number] = odd
            elif number >= 7:
                has_7 = True
    return out, has_7


def tag_from_api_football(rec: Any = None, payload: Any = None) -> MatchTagResult:
    """只读本场 API-Football 的亚盘、大小球和总进球。"""
    from ou_tension import (
        read_api_football_ah,
        read_api_football_ou_anchors,
        read_api_football_total_goals,
        read_api_football_wdl,
    )

    ah = read_api_football_ah(rec, payload)
    anchors = read_api_football_ou_anchors(rec, payload)
    goals_pack = read_api_football_total_goals(rec, payload)
    wdl = read_api_football_wdl(rec, payload)
    odds_1x2 = None
    odds = wdl.get("odds") if isinstance(wdl.get("odds"), dict) else {}
    if odds.get("Home") is not None and odds.get("Draw") is not None and odds.get("Away") is not None:
        odds_1x2 = (float(odds["Home"]), float(odds["Draw"]), float(odds["Away"]))

    handicap = ah.get("line") if ah.get("available") else None
    fav_side_odds = None
    if handicap is not None and ah.get("home") is not None and ah.get("away") is not None:
        if float(handicap) > 0:
            fav_side_odds = (float(ah["away"]), float(ah["home"]))
        else:
            fav_side_odds = (float(ah["home"]), float(ah["away"]))

    goal_odds, has_7 = _goal_odds_from_labels(goals_pack.get("total_goals"))
    return tag_match_snapshot(
        handicap=None if handicap is None else float(handicap),
        fav_side_odds=fav_side_odds,
        odds_1x2=odds_1x2,
        ou_25_over=anchors.get("ou_25_over"),
        ou_35_under=anchors.get("ou_35_under"),
        goal_odds=goal_odds or None,
        has_7_plus_market=has_7,
    )


def result_as_dict(result: MatchTagResult) -> dict[str, Any]:
    return {
        "bucket": result.bucket,
        "fav_side": result.fav_side,
        "is_proxy_bucket": False,
        "settlement": result.settlement,
        "core_scores": list(result.core_scores),
        "hedge_scores": list(result.hedge_scores),
        "tags": list(result.tags),
        "confidence_penalty": result.confidence_penalty,
        "bucket_valid": result.bucket_valid,
        "missing_reasons": list(result.missing_reasons),
        "observe_only": result.observe_only,
        "writes_first_score": False,
        "candidate_only": True,
    }


def _tag_cn(tag: str) -> str:
    if tag.startswith("bucket:"):
        return BUCKET_CN.get(tag.split(":", 1)[1], "")
    if tag == "fav:home":
        return "主让"
    if tag == "fav:away":
        return "客让"
    mapping = {
        "ah_fav_high_water_drag": "让球方高水拖累",
        "ou25_big_goal_lock": "二点五大球锁",
        "conflict_ou35_under_vs_ou25_over": "三点五小球与二点五大球冲突",
        "goal_tail_inversion_6_lt_5": "六球赔率低于五球",
        "goal_dual_valley": "总进球双谷值",
        "deep_bucket_hedge_trimmed": "深盘防冷只留一个破蛋镜像",
        "missing_7plus_market": "缺七球以上盘",
        MISSING_AH: MISSING_AH,
        MISSING_OU25: MISSING_OU25,
        MISSING_OU35: MISSING_OU35,
        MISSING_GOALS: MISSING_GOALS,
    }
    if tag in mapping:
        return mapping[tag]
    if tag.startswith("goal_dual_valley_keys:"):
        keys = []
        for part in tag.split(":", 1)[1].split(","):
            if part.isdigit():
                keys.append(_GOAL_CN.get(int(part), ""))
        keys = [item for item in keys if item]
        return "双谷值档 " + "、".join(keys) if keys else "总进球双谷值"
    return ""


def format_bucket_tg_lines(pack: Any) -> list[str]:
    """报告面全中文。数值两位。不印英文结算标识，也不把候选写成首选。"""
    data = pack if isinstance(pack, dict) else {}
    if not data and hasattr(pack, "bucket"):
        data = result_as_dict(pack)
    lines = ["【盘口桶】"]
    if not data or not data.get("bucket_valid"):
        reason = MISSING_AH
        reasons = data.get("missing_reasons") if isinstance(data, dict) else None
        if isinstance(reasons, list) and reasons:
            reason = str(reasons[0] or MISSING_AH)
        lines.append(f" {reason}")
        lines.append(" 本场盘口桶无效")
        extra = []
        if isinstance(reasons, list):
            extra = [str(item) for item in reasons[1:] if str(item).strip()]
        for item in extra:
            lines.append(f" {item}")
        lines.append(" 核心波胆与防冷补位只作标签和候选，不绕过陷阱门控")
        return lines

    bucket = str(data.get("bucket") or "")
    fav = "主让" if data.get("fav_side") == "home" else "客让"
    lines.append(f" {BUCKET_CN.get(bucket, '盘口桶')}；{fav}")
    settlement = SETTLEMENT_CN.get(bucket, "")
    if settlement:
        lines.append(f" 结算 {settlement}")
    core = "、".join(str(item) for item in (data.get("core_scores") or []) if str(item).strip()) or "—"
    hedge = "、".join(str(item) for item in (data.get("hedge_scores") or []) if str(item).strip()) or "—"
    lines.append(f" 核心波胆 {core}")
    lines.append(f" 防冷补位 {hedge}")
    shown = []
    for tag in data.get("tags") or []:
        text = _tag_cn(str(tag))
        if text and text not in shown and not text.startswith("盘口桶"):
            shown.append(text)
    lines.append(" 标签 " + ("、".join(shown) if shown else "无"))
    penalty = data.get("confidence_penalty")
    penalty_text = "—" if penalty is None else f"{float(penalty):.2f}"
    lines.append(f" 惩罚 {penalty_text}")
    if data.get("observe_only"):
        lines.append(" 惩罚达到零点二五，降级为仅观察或复核多源")
    for reason in data.get("missing_reasons") or []:
        text = str(reason or "").strip()
        if text:
            lines.append(f" {text}")
    lines.append(" 核心波胆与防冷补位只作标签和候选，不绕过陷阱门控")
    return lines


def apply_observe_route(judged: dict[str, Any], tags: dict[str, Any]) -> dict[str, Any]:
    """惩罚达到阈值时只降级观察。不把核心波胆或防冷写成可执行首选。"""
    out = dict(judged)
    out["handicap_bucket_tags"] = dict(tags)
    out["bucket_core_scores"] = list(tags.get("core_scores") or [])
    out["bucket_hedge_scores"] = list(tags.get("hedge_scores") or [])
    notes = [str(item) for item in (out.get("notes") or [])]
    logs = [str(item) for item in (out.get("log_lines") or [])]
    if not tags.get("bucket_valid"):
        notes.append(MISSING_AH)
        logs.append("[盘口桶] 接口亚盘未取到；本场盘口桶无效")
    else:
        core = "、".join(tags.get("core_scores") or []) or "—"
        hedge = "、".join(tags.get("hedge_scores") or []) or "—"
        logs.append(f"[盘口桶] 核心波胆 {core}；防冷补位 {hedge}；只作候选")
    status = str(out.get("status") or "")
    already_held = status in {"blocked_trap_gate", "calibrate_trap_gate"}
    if tags.get("observe_only") and not already_held:
        out["primary_score"] = ""
        out["secondary_score"] = ""
        out["status"] = "observe_bucket_penalty"
        out["override_scores"] = True
        out["override_secondary"] = True
        notes.append("惩罚达到零点二五，降级为仅观察或复核多源")
        logs.append("[盘口桶] 仅观察；首选 —；次选 —")
    out["notes"] = notes
    out["log_lines"] = logs
    return out
