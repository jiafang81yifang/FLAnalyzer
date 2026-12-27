"""盘口桶、槽位拼装、优先级与异常降权。

分桶只读本场 API-Football 亚盘。缺亚盘时本场盘口桶无效，写「接口亚盘未取到」，
不用胜平负赔率差代理分桶，也不挂代理分桶标记。2.50 大球和 3.50 小球只读接口
大小球对应盘口；没有对应盘口时披露缺口，不用总进球或其他盘口的报价顶替。
胜平负、波胆、大小球、总进球、亚盘只读本场 API-Football。

核心波胆簇和防冷补位只作标签与候选，不写入可执行首选，也不绕过陷阱门控。
penalty >= 0.50 禁止输出主推比分。概率最高不作为首选依据。本模块不反推矩阵。
市短压阻和市均乘竞彩差正文没有新阈值，本模块不另造刻度。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

FavSide = Literal["home", "away"]

MISSING_AH = "接口亚盘未取到"
MISSING_OU25 = "接口二点五大球未取到"
MISSING_OU35 = "接口三点五小球未取到"
MISSING_GOALS = "接口总进球未取到"
MISSING_WDL = "接口胜平负未取到"
MISSING_CS = "接口波胆未取到"
SOURCE_NOT_COLLECTED = "source_not_collected"
PENALTY_OBSERVE = 0.25
PENALTY_HOLD = 0.50
PENALTY_CAP = 0.80
PENALTY_10054 = 0.10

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
    0: "零",
    1: "一",
    2: "二",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
    7: "七",
}

#: 半档盘防冷优先保留卡在盘口边缘的一球差比分。主让五档补 1-0、1-1。
_HALF_EDGE_HEDGE = {
    "T3": {"home": ("1-1", "1-2"), "away": ("1-1", "2-1")},
    "T5": {"home": ("1-0", "1-1"), "away": ("0-1", "1-1")},
    "T7": {"home": ("2-1", "2-0"), "away": ("1-2", "0-2")},
}

#: 盘口结算边界：让方净胜球落在这些档，视为卡在结算边上。
_SETTLEMENT_EDGE = {
    "T0": {0},
    "T1": {0},
    "T2": {0, 1},
    "T3": {1},
    "T4": {1},
    "T5": {1},
    "T6": {1, 2},
    "T7": {2, 3},
    "T8": {2, 3},
}

_CLEAN_SHEET = {"1-0", "2-0", "3-0", "0-1", "0-2", "0-3", "0-0"}
_HIGH_DRAW = ("1-1", "2-2", "0-0")
_S4_PREFIXES = (
    "goal_tail",
    "goal_dual",
    "conflict_",
    "missing_",
    "proxy_",
    "net_",
    "source_not_collected",
)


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


@dataclass
class FullLabelOutput:
    bucket: str
    fav_side: str
    label_text: str
    core_scores: list[str]
    hedge_scores: list[str]
    tags: list[str] = field(default_factory=list)
    confidence_penalty: float = 0.0
    action_tier: str = "actionable"  # actionable | observe_verify | hold_missing
    settlement: str = ""
    snapshot_hash: str = ""
    bucket_valid: bool = True
    missing_reasons: list[str] = field(default_factory=list)
    s0: str = ""
    s1: str = ""
    s2: str = ""
    s3: str = ""
    s4: str = ""
    label_text_cn: str = ""
    writes_first_score: bool = False
    forbid_primary: bool = False
    direction_lock: bool = False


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


def _parse_score(score: str) -> tuple[int, int] | None:
    parts = str(score or "").split("-")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    return int(parts[0]), int(parts[1])


def _fav_margin(score: str, fav_side: str) -> int | None:
    parsed = _parse_score(score)
    if parsed is None:
        return None
    home, away = parsed
    return (home - away) if fav_side != "away" else (away - home)


def _score_goals(score: str) -> int | None:
    parsed = _parse_score(score)
    if parsed is None:
        return None
    return parsed[0] + parsed[1]


def _goal_valleys(goal_odds: dict[int, float] | None) -> list[int]:
    if not goal_odds:
        return []
    min_val = min(goal_odds.values())
    return [k for k, v in goal_odds.items() if v == min_val]


def _p5_sort(
    scores: list[str],
    *,
    bucket: str,
    fav_side: str,
    valleys: list[int],
    cs_odds: dict[str, float] | None,
) -> list[str]:
    """盘口结算边界、谷值球数、波胆升序做交集排序。"""
    edge_set = _SETTLEMENT_EDGE.get(bucket, set())

    def key(score: str) -> tuple[int, int, float, str]:
        margin = _fav_margin(score, fav_side)
        goals = _score_goals(score)
        on_edge = 0 if margin is not None and margin in edge_set else 1
        if valleys:
            on_valley = 0 if goals in valleys else 1
        else:
            on_valley = 0
        # 交集优先：结算边且谷值球数同时成立。
        intersection = 0 if on_edge == 0 and on_valley == 0 else 1
        odd = 999.0
        if cs_odds and score in cs_odds:
            try:
                odd = float(cs_odds[score])
            except (TypeError, ValueError):
                odd = 999.0
        return (intersection, on_edge + on_valley, odd, score)

    return sorted(list(scores), key=key)


def _mute_win(fav_side: str) -> str:
    return "0-1" if fav_side == "away" else "1-0"


def _forbid_mute_first(scores: list[str], fav_side: str) -> list[str]:
    mute = _mute_win(fav_side)
    if scores and scores[0] == mute:
        rest = [item for item in scores if item != mute]
        return rest + [mute]
    return list(scores)


def _dedupe(items: list[str]) -> list[str]:
    out: list[str] = []
    for score in items:
        if score not in out:
            out.append(score)
    return out


def _raise_front(items: list[str], wanted: list[str]) -> list[str]:
    items = _dedupe(items)
    front = [score for score in wanted if score in items]
    rest = [score for score in items if score not in front]
    return front + rest


def _apply_p3_p4_p5(
    *,
    base: MatchTagResult,
    fav_side_odds: tuple[float, float] | None,
    odds_1x2: tuple[float, float, float] | None,
    ou_25_over: float | None,
    goal_odds: dict[int, float] | None,
    cs_odds: dict[str, float] | None,
    tags: list[str],
) -> tuple[list[str], list[str], list[str]]:
    core = list(base.core_scores)
    hedge = list(base.hedge_scores)
    valleys = _goal_valleys(goal_odds)
    big_goal_lock = ou_25_over is not None and ou_25_over <= 1.45
    conflict = "conflict_ou35_under_vs_ou25_over" in tags

    high_water = False
    if fav_side_odds is not None:
        fav_o, dog_o = fav_side_odds
        high_water = fav_o >= 2.00 and dog_o <= 1.88
    draw_split = odds_1x2 is not None and odds_1x2[1] <= 3.25
    if high_water or draw_split:
        tags.append("unlock_unilateral_cover")
        mirror = MIRROR_TABLE.get(base.bucket) or {}
        opp_core = list(
            mirror.get("away_core") if base.fav_side == "home" else mirror.get("home_core") or []
        )
        for score in opp_core:
            if score not in hedge and score not in core:
                hedge.append(score)
        draws = [score for score in _HIGH_DRAW if not (big_goal_lock and score == "0-0")]
        for score in draws:
            if score not in hedge and score not in core:
                hedge.append(score)
        hedge = _raise_front(hedge, opp_core + draws)
        tags.append("raise_mirror_hedge")
        tags.append("raise_high_draw")

    # P5 先做交集排序；冲突时再把 1-0 闷胜移出首位，避免被升序重新顶回去。
    core = _p5_sort(
        core,
        bucket=base.bucket,
        fav_side=base.fav_side,
        valleys=valleys,
        cs_odds=cs_odds,
    )
    hedge = _dedupe(_p5_sort(
        hedge,
        bucket=base.bucket,
        fav_side=base.fav_side,
        valleys=valleys,
        cs_odds=cs_odds,
    ))
    if conflict:
        tags.append("forbid_lock_mute_win_first")
        core = _forbid_mute_first(core, base.fav_side)
    return core, hedge, tags


def _s1_parts(
    *,
    bucket: str,
    fav_side_odds: tuple[float, float] | None,
    odds_1x2: tuple[float, float, float] | None,
    tags: list[str],
) -> list[str]:
    parts: list[str] = []
    extreme_1x2 = odds_1x2 is not None and min(odds_1x2[0], odds_1x2[2]) <= 1.15
    if extreme_1x2 or bucket == "T8":
        parts.append("极度悬殊")
    elif fav_side_odds is not None:
        fav_o, dog_o = fav_side_odds
        if abs(fav_o - dog_o) <= 0.09:
            parts.append("平水对冲")
        elif fav_o >= 2.00:
            parts.append("高水承压")
        elif fav_o <= 1.85:
            parts.append("低水护盘")
        else:
            parts.append("常规水位")
    if odds_1x2 is not None and odds_1x2[1] <= 3.25:
        parts.append("平局分流")
        if "draw_absorption" not in tags:
            tags.append("draw_absorption")
    return parts


def _s2_text(ou_25_over: float | None, goal_odds: dict[int, float] | None) -> str:
    if ou_25_over is None:
        ou_tag = "大小球缺口"
    elif ou_25_over <= 1.45:
        ou_tag = "极端大球"
    elif ou_25_over <= 1.75:
        ou_tag = "中高大球"
    elif ou_25_over <= 2.00:
        ou_tag = "正常偏紧"
    else:
        ou_tag = "小球占优"
    valley_tag = ""
    if goal_odds:
        min_g = min(goal_odds.values())
        valleys = [k for k, v in goal_odds.items() if v == min_g]
        valley_tag = (
            f"双谷{'/'.join(map(str, valleys))}球"
            if len(valleys) >= 2
            else f"{valleys[0]}球轴"
        )
    return f"{ou_tag}({valley_tag})" if valley_tag else ou_tag


def _s3_text(
    *,
    bucket: str,
    odds_1x2: tuple[float, float, float] | None,
    cs_odds: dict[str, float] | None,
) -> str:
    extreme_1x2 = odds_1x2 is not None and min(odds_1x2[0], odds_1x2[2]) <= 1.15
    if extreme_1x2 or bucket == "T8":
        return "穿盘分水岭与破蛋边界"
    if cs_odds:
        top_scores = [k for k, _ in sorted(cs_odds.items(), key=lambda kv: kv[1])[:5]]
        clean_cnt = sum(1 for s in top_scores if s in _CLEAN_SHEET)
        return "零封主导" if clean_cnt >= 3 else "带球对攻/常规双核"
    return "镜像默认重心"


def _s4_short(tags: list[str]) -> list[str]:
    return [t for t in tags if t.startswith(_S4_PREFIXES)]


def _action_tier(penalty: float) -> str:
    if penalty >= PENALTY_HOLD:
        return "hold_missing"
    if penalty >= PENALTY_OBSERVE:
        return "observe_verify"
    return "actionable"


def snapshot_hash(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _valley_cn(goal_odds: dict[int, float] | None) -> str:
    if not goal_odds:
        return ""
    min_g = min(goal_odds.values())
    valleys = [k for k, v in goal_odds.items() if v == min_g]
    if len(valleys) >= 2:
        return "双谷" + "/".join(_GOAL_CN.get(k, str(k)) for k in valleys) + "球"
    return _GOAL_CN.get(valleys[0], str(valleys[0])) + "球轴"


def _s2_cn(ou_25_over: float | None, goal_odds: dict[int, float] | None) -> str:
    raw = _s2_text(ou_25_over, goal_odds)
    valley = _valley_cn(goal_odds)
    if "(" in raw and valley:
        return raw.split("(", 1)[0] + "（" + valley + "）"
    return raw.replace("(", "（").replace(")", "）")


def _s4_cn(tag: str) -> str:
    mapping = {
        "goal_tail_inversion_6_lt_5": "尾倒挂",
        "goal_dual_valley": "双谷值",
        "missing_7plus_market": "缺七球以上",
        "missing_core_snapshot": "缺核心赔率",
        "conflict_ou35_under_vs_ou25_over": "高线冲突",
        "net_winerror_10054": "连接中断",
        SOURCE_NOT_COLLECTED: "采集缺口",
        MISSING_AH: "缺亚盘",
        MISSING_OU25: "缺二点五大球",
        MISSING_OU35: "缺三点五小球",
        MISSING_GOALS: "缺总进球",
        MISSING_WDL: "缺胜平负",
        MISSING_CS: "缺波胆",
    }
    if tag in mapping:
        return mapping[tag]
    if tag.startswith("missing_"):
        return "采集缺口"
    if tag.startswith("net_"):
        return "连接中断"
    if tag.startswith("conflict_"):
        return "高线冲突"
    if tag.startswith("goal_tail"):
        return "尾倒挂"
    if tag.startswith("goal_dual"):
        return "双谷值"
    return ""


def _label_cn(
    *,
    bucket: str,
    fav_side: str,
    s1: str,
    s2: str,
    s3: str,
    s4_short: list[str],
    penalty: float,
    fallback: str = "",
) -> str:
    if fallback:
        return fallback
    side_cn = "主让" if fav_side == "home" else "客让"
    if bucket == "T0":
        side_cn = "平手"
    bucket_cn = BUCKET_CN.get(bucket, "盘口桶")
    text = f"[{bucket_cn} {side_cn}] {s1} + {s2} + {s3}"
    shown = []
    for tag in s4_short:
        item = _s4_cn(tag)
        if item and item not in shown:
            shown.append(item)
    if shown:
        text += f" ｜ 降权：{'，'.join(shown)}（{penalty:.2f}）"
    return text


def _hold_output(
    *,
    label_text: str,
    label_text_cn: str,
    tags: list[str],
    missing: list[str],
    snapshot: str,
) -> FullLabelOutput:
    return FullLabelOutput(
        bucket="NA",
        fav_side="unknown",
        label_text=label_text,
        core_scores=[],
        hedge_scores=[],
        tags=tags,
        confidence_penalty=0.80,
        action_tier="hold_missing",
        snapshot_hash=snapshot,
        bucket_valid=False,
        missing_reasons=missing,
        s0="待补全快照",
        s4="缺核心赔率",
        label_text_cn=label_text_cn,
        writes_first_score=False,
        forbid_primary=True,
        direction_lock=False,
    )


def build_full_label(
    *,
    handicap: float | None,
    fav_side_odds: tuple[float, float] | None = None,
    odds_1x2: tuple[float, float, float] | None = None,
    ou_25_over: float | None = None,
    ou_35_under: float | None = None,
    goal_odds: dict[int, float] | None = None,
    cs_odds: dict[str, float] | None = None,
    has_7_plus_market: bool = True,
    fetch_error_10054: bool = False,
    source_not_collected: bool = False,
) -> FullLabelOutput:
    """槽位拼装。缺核心胜平负或波胆不生成方向锁。缺亚盘不分桶、不挂 proxy。"""
    snap = snapshot_hash({
        "handicap": handicap,
        "fav_side_odds": list(fav_side_odds) if fav_side_odds else None,
        "odds_1x2": list(odds_1x2) if odds_1x2 else None,
        "ou_25_over": ou_25_over,
        "ou_35_under": ou_35_under,
        "goal_odds": {str(k): v for k, v in (goal_odds or {}).items()},
        "cs_odds": dict(cs_odds or {}),
        "has_7_plus_market": has_7_plus_market,
        "fetch_error_10054": fetch_error_10054,
    })
    # P1：核心 1X2 或波胆缺失时不生成方向锁。只认调用方传入的接口快照。
    if odds_1x2 is None or not cs_odds:
        tags = ["missing_core_snapshot"]
        missing = []
        if odds_1x2 is None:
            tags.append(MISSING_WDL)
            missing.append(MISSING_WDL)
        if not cs_odds:
            tags.append(MISSING_CS)
            missing.append(MISSING_CS)
        if fetch_error_10054:
            tags.append("net_winerror_10054")
        if source_not_collected:
            tags.append(SOURCE_NOT_COLLECTED)
        return _hold_output(
            label_text="[待补全快照] 缺核心赔率，禁止方向锁",
            label_text_cn="[待补全快照] 缺核心赔率，禁止方向锁",
            tags=tags,
            missing=missing,
            snapshot=snap,
        )

    if handicap is None:
        tags = [MISSING_AH]
        missing = [MISSING_AH]
        penalty = 0.0
        if fetch_error_10054:
            tags.append("net_winerror_10054")
            penalty = min(PENALTY_CAP, round(penalty + PENALTY_10054, 2))
        if source_not_collected:
            tags.append(SOURCE_NOT_COLLECTED)
        if ou_25_over is None:
            tags.append(MISSING_OU25)
            missing.append(MISSING_OU25)
        if not has_7_plus_market:
            tags.append("missing_7plus_market")
            penalty = min(PENALTY_CAP, round(penalty + 0.05, 2))
        s4_short = _s4_short(tags)
        label_cn = MISSING_AH + "。本场盘口桶无效，禁止方向锁"
        return FullLabelOutput(
            bucket="",
            fav_side="unknown",
            label_text=label_cn,
            core_scores=[],
            hedge_scores=[],
            tags=tags,
            confidence_penalty=penalty,
            action_tier=_action_tier(penalty) if penalty >= PENALTY_OBSERVE else "hold_missing",
            snapshot_hash=snap,
            bucket_valid=False,
            missing_reasons=missing,
            s0=MISSING_AH,
            s4="缺亚盘",
            label_text_cn=label_cn,
            writes_first_score=False,
            forbid_primary=True,
            direction_lock=False,
        )

    base = tag_match_snapshot(
        handicap=handicap,
        fav_side_odds=fav_side_odds,
        odds_1x2=odds_1x2,
        ou_25_over=ou_25_over,
        ou_35_under=ou_35_under,
        goal_odds=goal_odds,
        has_7_plus_market=has_7_plus_market,
    )
    tags = list(base.tags)
    penalty = base.confidence_penalty
    if fetch_error_10054:
        tags.append("net_winerror_10054")
        penalty = min(PENALTY_CAP, round(penalty + PENALTY_10054, 2))
    if source_not_collected and SOURCE_NOT_COLLECTED not in tags:
        tags.append(SOURCE_NOT_COLLECTED)

    s1_parts = _s1_parts(
        bucket=base.bucket,
        fav_side_odds=fav_side_odds,
        odds_1x2=odds_1x2,
        tags=tags,
    )
    s1_text = "/".join(s1_parts) if s1_parts else "水位待核"
    s2_text = _s2_text(ou_25_over, goal_odds)
    s3_text = _s3_text(bucket=base.bucket, odds_1x2=odds_1x2, cs_odds=cs_odds)

    core_scores, hedge_scores, tags = _apply_p3_p4_p5(
        base=base,
        fav_side_odds=fav_side_odds,
        odds_1x2=odds_1x2,
        ou_25_over=ou_25_over,
        goal_odds=goal_odds,
        cs_odds=cs_odds,
        tags=tags,
    )

    s4_short = _s4_short(tags)
    s4_text = f" ｜ 降权:{','.join(s4_short)} (pen={penalty:.2f})" if s4_short else ""
    side_cn = "主让" if base.fav_side == "home" else "客让"
    if base.bucket == "T0":
        side_cn = "平手"
    label_text = f"[{base.bucket}-{side_cn}] {s1_text} + {s2_text} + {s3_text}{s4_text}"
    s2_cn = _s2_cn(ou_25_over, goal_odds)
    label_cn = _label_cn(
        bucket=base.bucket,
        fav_side=base.fav_side,
        s1=s1_text,
        s2=s2_cn,
        s3=s3_text,
        s4_short=s4_short,
        penalty=penalty,
    )
    tier = _action_tier(penalty)
    forbid = penalty >= PENALTY_HOLD
    return FullLabelOutput(
        bucket=base.bucket,
        fav_side=base.fav_side,
        label_text=label_text,
        core_scores=core_scores,
        hedge_scores=hedge_scores,
        tags=tags,
        confidence_penalty=penalty,
        action_tier=tier,
        settlement=base.settlement,
        snapshot_hash=snap,
        bucket_valid=True,
        missing_reasons=list(base.missing_reasons),
        s0=f"{BUCKET_CN.get(base.bucket, '')} {side_cn}".strip(),
        s1=s1_text,
        s2=s2_cn,
        s3=s3_text,
        s4="，".join(dict.fromkeys(item for item in (_s4_cn(tag) for tag in s4_short) if item)),
        label_text_cn=label_cn,
        writes_first_score=False,
        forbid_primary=forbid,
        direction_lock=True,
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


def _cs_odds_from_block(raw: Any) -> dict[str, float]:
    src = raw if isinstance(raw, dict) else {}
    out: dict[str, float] = {}
    for key, value in src.items():
        text = str(key or "").strip().replace(":", "-")
        parsed = _parse_score(text)
        if parsed is None:
            continue
        try:
            odd = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if odd <= 1.0:
            continue
        label = f"{parsed[0]}-{parsed[1]}"
        if label not in out:
            out[label] = odd
    return out


def _read_inputs(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    from ou_tension import (
        read_api_football_ah,
        read_api_football_cs,
        read_api_football_ou_anchors,
        read_api_football_total_goals,
        read_api_football_wdl,
    )

    ah = read_api_football_ah(rec, payload)
    anchors = read_api_football_ou_anchors(rec, payload)
    goals_pack = read_api_football_total_goals(rec, payload)
    wdl = read_api_football_wdl(rec, payload)
    cs_pack = read_api_football_cs(rec, payload)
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
    holders = []
    for holder in (rec, payload):
        if isinstance(holder, dict):
            holders.append(holder)
    fetch_error = False
    not_collected = False
    for holder in holders:
        if holder.get("fetch_error_10054") or holder.get("net_winerror_10054"):
            fetch_error = True
        market = holder.get("api_football_market") if isinstance(holder.get("api_football_market"), dict) else {}
        if market.get("fetch_error_10054") or market.get("reason") == "net_winerror_10054":
            fetch_error = True
        if (
            holder.get("source_not_collected")
            or market.get("source_not_collected")
            or market.get("reason") == SOURCE_NOT_COLLECTED
        ):
            not_collected = True
    return {
        "handicap": None if handicap is None else float(handicap),
        "fav_side_odds": fav_side_odds,
        "odds_1x2": odds_1x2,
        "ou_25_over": anchors.get("ou_25_over"),
        "ou_35_under": anchors.get("ou_35_under"),
        "goal_odds": goal_odds or None,
        "cs_odds": cs_pack.get("odds") or None,
        "has_7_plus_market": has_7,
        "fetch_error_10054": fetch_error,
        "source_not_collected": not_collected,
        "cs_available": bool(cs_pack.get("available")),
        "wdl_available": bool(wdl.get("available")),
    }


def tag_from_api_football(rec: Any = None, payload: Any = None) -> MatchTagResult:
    """只读本场 API-Football 的亚盘、大小球和总进球。"""
    inputs = _read_inputs(rec, payload)
    return tag_match_snapshot(
        handicap=inputs["handicap"],
        fav_side_odds=inputs["fav_side_odds"],
        odds_1x2=inputs["odds_1x2"],
        ou_25_over=inputs["ou_25_over"],
        ou_35_under=inputs["ou_35_under"],
        goal_odds=inputs["goal_odds"],
        has_7_plus_market=inputs["has_7_plus_market"],
    )


def full_label_from_api_football(rec: Any = None, payload: Any = None) -> FullLabelOutput:
    inputs = _read_inputs(rec, payload)
    return build_full_label(
        handicap=inputs["handicap"],
        fav_side_odds=inputs["fav_side_odds"],
        odds_1x2=inputs["odds_1x2"],
        ou_25_over=inputs["ou_25_over"],
        ou_35_under=inputs["ou_35_under"],
        goal_odds=inputs["goal_odds"],
        cs_odds=inputs["cs_odds"],
        has_7_plus_market=inputs["has_7_plus_market"],
        fetch_error_10054=inputs["fetch_error_10054"],
        source_not_collected=inputs["source_not_collected"],
    )


def result_as_dict(result: MatchTagResult | FullLabelOutput) -> dict[str, Any]:
    if isinstance(result, FullLabelOutput):
        return full_label_as_dict(result)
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


def full_label_as_dict(result: FullLabelOutput) -> dict[str, Any]:
    return {
        "bucket": result.bucket,
        "fav_side": result.fav_side,
        "is_proxy_bucket": False,
        "settlement": result.settlement,
        "core_scores": list(result.core_scores),
        "hedge_scores": list(result.hedge_scores),
        "tags": list(result.tags),
        "confidence_penalty": result.confidence_penalty,
        "action_tier": result.action_tier,
        "snapshot_hash": result.snapshot_hash,
        "bucket_valid": result.bucket_valid,
        "missing_reasons": list(result.missing_reasons),
        "observe_only": result.action_tier in {"observe_verify", "hold_missing"},
        "forbid_primary": result.forbid_primary or result.action_tier == "hold_missing",
        "writes_first_score": False,
        "candidate_only": True,
        "direction_lock": result.direction_lock,
        "label_text": result.label_text,
        "label_text_cn": result.label_text_cn,
        "s0": result.s0,
        "s1": result.s1,
        "s2": result.s2,
        "s3": result.s3,
        "s4": result.s4,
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
        "draw_absorption": "平局分流",
        "unlock_unilateral_cover": "解除单边穿盘锁",
        "raise_mirror_hedge": "抬升同桶镜像防冷",
        "raise_high_draw": "抬升高平补位",
        "forbid_lock_mute_win_first": "禁止把闷胜锁为首选",
        "missing_core_snapshot": "缺核心赔率",
        "net_winerror_10054": "连接中断",
        SOURCE_NOT_COLLECTED: "采集缺口",
        MISSING_AH: MISSING_AH,
        MISSING_OU25: MISSING_OU25,
        MISSING_OU35: MISSING_OU35,
        MISSING_GOALS: MISSING_GOALS,
        MISSING_WDL: MISSING_WDL,
        MISSING_CS: MISSING_CS,
    }
    if tag in mapping:
        return mapping[tag]
    if tag.startswith("goal_dual_valley_keys:"):
        keys = []
        for part in tag.split(":", 1)[1].split(","):
            if part.isdigit():
                keys.append(_GOAL_CN.get(int(part), "") + "球")
        keys = [item for item in keys if item != "球"]
        return "双谷值档 " + "、".join(keys) if keys else "总进球双谷值"
    return ""


def format_bucket_tg_lines(pack: Any) -> list[str]:
    """报告面全中文。数值两位。不印英文结算标识，也不把候选写成首选。"""
    data = pack if isinstance(pack, dict) else {}
    if not data and hasattr(pack, "bucket"):
        data = result_as_dict(pack)
    lines = ["【槽位标签】"]
    label_cn = str(data.get("label_text_cn") or "").strip()
    if label_cn:
        lines.append(f" {label_cn}")
    if not data or not data.get("bucket_valid"):
        reason = MISSING_AH
        reasons = data.get("missing_reasons") if isinstance(data, dict) else None
        if isinstance(reasons, list) and reasons:
            reason = str(reasons[0] or MISSING_AH)
        if not label_cn:
            lines.append(f" {reason}")
        if data.get("direction_lock") is False or not data.get("bucket_valid"):
            lines.append(" 本场不生成方向锁")
        if MISSING_AH in (reasons or []) or reason == MISSING_AH:
            lines.append(" 本场盘口桶无效")
        extra = []
        if isinstance(reasons, list):
            extra = [str(item) for item in reasons[1:] if str(item).strip()]
        for item in extra:
            lines.append(f" {item}")
        if data.get("forbid_primary") or data.get("action_tier") == "hold_missing":
            lines.append(" 禁止输出主推比分")
        lines.append(" 核心波胆与防冷补位只作标签和候选，不绕过陷阱门控")
        return lines

    bucket = str(data.get("bucket") or "")
    fav = "主让" if data.get("fav_side") == "home" else "客让"
    if bucket == "T0":
        fav = "平手"
    if not label_cn:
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
    if data.get("action_tier") == "observe_verify" or (
        data.get("observe_only") and data.get("action_tier") != "hold_missing"
    ):
        lines.append(" 惩罚达到零点二五，降级为仅观察或复核多源")
    if data.get("forbid_primary") or data.get("action_tier") == "hold_missing" or (
        penalty is not None and float(penalty) >= PENALTY_HOLD
    ):
        lines.append(" 惩罚达到零点五零，禁止输出主推比分")
    for reason in data.get("missing_reasons") or []:
        text = str(reason or "").strip()
        if text:
            lines.append(f" {text}")
    lines.append(" 核心波胆与防冷补位只作标签和候选，不绕过陷阱门控")
    return lines


def apply_observe_route(judged: dict[str, Any], tags: dict[str, Any]) -> dict[str, Any]:
    """惩罚分档只降级或禁主推。陷阱门控仍单独裁决执行资格。"""
    out = dict(judged)
    out["handicap_bucket_tags"] = dict(tags)
    out["slot_label"] = dict(tags)
    out["bucket_core_scores"] = list(tags.get("core_scores") or [])
    out["bucket_hedge_scores"] = list(tags.get("hedge_scores") or [])
    notes = [str(item) for item in (out.get("notes") or [])]
    logs = [str(item) for item in (out.get("log_lines") or [])]
    if not tags.get("bucket_valid"):
        reason = MISSING_AH
        reasons = tags.get("missing_reasons") or []
        if reasons:
            reason = str(reasons[0] or MISSING_AH)
        notes.append(reason)
        logs.append(f"[槽位标签] {reason}；本场不生成方向锁")
    else:
        core = "、".join(tags.get("core_scores") or []) or "—"
        hedge = "、".join(tags.get("hedge_scores") or []) or "—"
        logs.append(f"[槽位标签] 核心波胆 {core}；防冷补位 {hedge}；只作候选")
    status = str(out.get("status") or "")
    already_held = status in {"blocked_trap_gate", "calibrate_trap_gate"}
    penalty = tags.get("confidence_penalty")
    try:
        penalty_n = float(penalty) if penalty is not None else 0.0
    except (TypeError, ValueError):
        penalty_n = 0.0
    # 槽位缺核心快照时不生成方向锁；执行资格仍由陷阱门控单独裁决。
    slot_ready = bool(tags.get("direction_lock")) and bool(tags.get("bucket_valid"))
    forbid = slot_ready and (
        bool(tags.get("forbid_primary"))
        or penalty_n >= PENALTY_HOLD
        or tags.get("action_tier") == "hold_missing"
    )
    observe = slot_ready and (bool(tags.get("observe_only")) or penalty_n >= PENALTY_OBSERVE)
    mute = _mute_win(str(tags.get("fav_side") or "home"))
    conflict = "conflict_ou35_under_vs_ou25_over" in (tags.get("tags") or [])
    if conflict and str(out.get("primary_score") or "") == mute and not already_held:
        out["primary_score"] = ""
        out["override_scores"] = True
        notes.append("高线冲突，禁止把闷胜锁为首选")
        logs.append("[槽位标签] 高线冲突；闷胜不锁首选")
    if (forbid or observe) and not already_held:
        out["primary_score"] = ""
        out["secondary_score"] = ""
        out["override_scores"] = True
        out["override_secondary"] = True
        if forbid:
            out["status"] = "hold_missing_penalty"
            notes.append("惩罚达到零点五零，禁止输出主推比分")
            logs.append("[槽位标签] 禁止主推；首选 —；次选 —")
        else:
            out["status"] = "observe_bucket_penalty"
            notes.append("惩罚达到零点二五，降级为仅观察或复核多源")
            logs.append("[槽位标签] 仅观察；首选 —；次选 —")
    out["notes"] = notes
    out["log_lines"] = logs
    return out
