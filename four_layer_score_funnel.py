"""两个核心比分：先硬过滤，再按四层加权打分。

临场市均波胆高于 50 且未跨线回捞的比分先剔除，再算最低市均。
四层权重 0.30 / 0.25 / 0.25 / 0.20。市热且非市短再减 0.15。
缺亚盘、大小球或胜平负时披露缺口，不编造盘口。总进球只进第二层，不顶替大小球。
拒判观望不出精确比分。高波动需校准仍按漏斗给出两个精确比分。评分最高不等于可以下结论。
"""
from __future__ import annotations

import math
import re
from typing import Any

MISSING = "—"
MISSING_AH = "接口亚盘未取到"
MISSING_OU = "接口大小球未取到"
MISSING_GOALS = "接口总进球未取到"
MISSING_WDL = "接口胜平负未取到"
MISSING_CS = "接口波胆未取到"
MISSING_EARLY = "早盘市均未取到"

W_L1 = 0.30
W_L2 = 0.25
W_L3 = 0.25
W_L4 = 0.20
L1_CORE = 1.0
L1_EDGE = 0.55
L1_OTHER = 0.10
L1_DRAW_BONUS = 0.25
L2_VALLEY = 1.0
L2_SECOND = 0.85
L2_MISSING = 0.30
L2_TIGHT = 0.20
L4_SHORT = 0.65
L4_DISCOUNT_CAP = 0.35
HOT_PENALTY = 0.15
ODDS_CUT = 50.0
CROSS_DROP = 0.15
TRAP_DRAW = 0.40
SHORT_EPS = 0.0015
GOAL_CAP = 6
_GOAL_MORE = re.compile(r"^(?:more|over|above)\s*(\d+)\+?$", re.IGNORECASE)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _odd(value: Any) -> float | None:
    number = _num(value)
    if number is None or number <= 1.0:
        return None
    return number


def _text(value: Any) -> str:
    return str(value or "").strip()


def _fmt(value: Any) -> str:
    number = _num(value)
    if number is None:
        return MISSING
    return f"{number:.2f}"


def parse_score(score: Any) -> tuple[int, int] | None:
    text = _text(score).replace("：", "-").replace(":", "-")
    parts = text.split("-")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    return int(parts[0]), int(parts[1])


def score_margin(score: Any) -> int | None:
    parsed = parse_score(score)
    if parsed is None:
        return None
    return parsed[0] - parsed[1]


def score_goals(score: Any) -> int | None:
    parsed = parse_score(score)
    if parsed is None:
        return None
    return parsed[0] + parsed[1]


def _entry_field(entry: Any, name: str, default: Any = None) -> Any:
    if isinstance(entry, dict):
        return entry.get(name, default)
    return getattr(entry, name, default)


def _early_odd(entry: Any) -> float | None:
    for name in (
        "early_odds",
        "early_market_odds",
        "opening_odds",
        "market_odds_early",
        "early",
    ):
        odd = _odd(_entry_field(entry, name))
        if odd is not None:
            return odd
    return None


def crossed_50(early_odds: Any, market_odds: Any) -> bool:
    """早盘高于 50、临场回到 50 及以内、且降幅至少 15%。缺早盘不豁免。"""
    early = _odd(early_odds)
    live = _odd(market_odds)
    if early is None or live is None:
        return False
    if not (early > ODDS_CUT and live <= ODDS_CUT):
        return False
    drop = (early - live) / early
    return drop >= CROSS_DROP


def ah_margin_sets(line: float) -> tuple[set[int], set[int]]:
    """按盘口给出核心净胜球与边界净胜球。净胜球为主队减客队。"""
    if line <= -1.75:
        return {2, 3}, {1, 4}
    if line <= -1.0:
        return {1, 2}, {0, 3}
    if line <= -0.25:
        return {1}, {0, 2}
    if line < 0.25:
        return {0}, {1, -1}
    if line < 1.0:
        return {-1}, {0, -2}
    return {-2, -3}, {-1, -4}


def _goal_bucket_label(bucket: int) -> str:
    """报告用档名。6 球档写 6球，7 球及以上写 7+。"""
    if bucket >= 7:
        return "7+"
    return f"{int(bucket)}球"


def _parse_goal_bucket(raw: Any) -> int | None:
    """把本场总进球键收成 0..6 或 7+。

    认得 `0`..`6`、`N球`、`7`/`7球`/`7+`/`7plus`、`more 7`/`over 7`/`above 7`、
    `avg_0`，以及 8 及以上的裸数字。6 只进 6 球档；7 与 7+ 进 7+ 档，不并进 6 球档。
    """
    text = _text(raw)
    if not text:
        return None
    lowered = text.lower()
    if lowered.startswith("avg_"):
        lowered = lowered[4:].strip()
    more = _GOAL_MORE.match(lowered)
    if more:
        number = int(more.group(1))
        return min(7, number)
    if lowered in {"7+", "7plus", "7+plus"}:
        return 7
    if lowered.endswith("球"):
        lowered = lowered[:-1].strip()
    if lowered in {"7+", "7plus"}:
        return 7
    if lowered.isdigit():
        number = int(lowered)
        if number < 0:
            return None
        return min(7, number)
    return None


def _goal_odds(total_goals: Any) -> dict[int, float]:
    raw = total_goals if isinstance(total_goals, dict) else {}
    out: dict[int, float] = {}
    for key, value in raw.items():
        goals = _parse_goal_bucket(key)
        if goals is None:
            continue
        odd = _odd(value)
        if odd is None:
            continue
        previous = out.get(goals)
        if previous is None or odd < previous:
            out[goals] = odd
    return out


def goal_valley(total_goals: Any) -> dict[str, Any]:
    quoted = _goal_odds(total_goals)
    if not quoted:
        return {
            "available": False,
            "valley": None,
            "valley_odds": None,
            "second": None,
            "second_odds": None,
            "tight": False,
        }
    ordered = sorted(quoted.items(), key=lambda item: (item[1], item[0]))
    valley, valley_odds = ordered[0]
    second = None
    second_odds = None
    tight = False
    if len(ordered) > 1:
        second, second_odds = ordered[1]
        tight = (second_odds - valley_odds) <= L2_TIGHT
    return {
        "available": True,
        "valley": valley,
        "valley_odds": valley_odds,
        "second": second,
        "second_odds": second_odds,
        "tight": tight,
        "quoted": quoted,
    }


def _wdl_side(direction: Any) -> str:
    text = _text(direction).upper()
    mapping = {
        "W": "W", "D": "D", "L": "L",
        "胜": "W", "平": "D", "负": "L",
        "主胜": "W", "平局": "D", "客胜": "L",
        "HOME": "W", "DRAW": "D", "AWAY": "L",
    }
    return mapping.get(text) or mapping.get(_text(direction), "")


def _clean_rows(entries: Any) -> list[dict[str, Any]]:
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in entries or []:
        parsed = parse_score(_entry_field(raw, "score"))
        if parsed is None:
            continue
        score = f"{parsed[0]}-{parsed[1]}"
        if score in seen:
            continue
        seen.add(score)
        market = _odd(_entry_field(raw, "market_odds", _entry_field(raw, "market")))
        if market is None:
            market = _odd(_entry_field(raw, "market_avg"))
        jc = _odd(_entry_field(raw, "jc_odds", _entry_field(raw, "jc")))
        if jc is None:
            jc = _odd(_entry_field(raw, "lottery_odds"))
        cleaned.append({
            "score": score,
            "market_odds": market,
            "jc_odds": jc,
            "early_odds": _early_odd(raw),
            "live_cs_odds": _odd(_entry_field(raw, "live_cs_odds")),
            "in_short": bool(_entry_field(raw, "in_short")),
            "in_hot": bool(_entry_field(raw, "in_hot")),
            "delta_p": _num(_entry_field(raw, "delta_p")),
            "margin": parsed[0] - parsed[1],
            "goals": parsed[0] + parsed[1],
        })
    return cleaned


def _fill_delta_p(entries: list[dict[str, Any]]) -> None:
    need = [item for item in entries if item.get("delta_p") is None]
    if not need:
        return
    rows = [
        item for item in entries
        if item.get("market_odds") is not None and item.get("jc_odds") is not None
    ]
    if len(rows) < 2:
        return
    try:
        from hot_short_dejuice import HotShortDejuiceClassifier, RawScoreOdds
    except Exception:  # noqa: BLE001 - 去水模块缺失时保持缺口
        return
    try:
        classified = HotShortDejuiceClassifier().classify([
            RawScoreOdds(item["score"], item["market_odds"], item["jc_odds"])
            for item in rows
        ])
    except Exception:  # noqa: BLE001 - 去水失败不编造 ΔP
        return
    by_score = {
        str(getattr(item, "score", "")): item
        for item in (classified.get("items") or [])
    }
    for item in entries:
        got = by_score.get(item["score"])
        if got is None:
            continue
        delta = _num(getattr(got, "delta_prob", None))
        if delta is None:
            continue
        item["delta_p"] = delta
        label = str(getattr(got, "label", "") or "")
        item["in_short"] = label == "市短"
        item["in_hot"] = label == "市热"


def _is_short(item: dict[str, Any]) -> bool:
    delta = item.get("delta_p")
    if delta is not None:
        return delta < -SHORT_EPS
    return bool(item.get("in_short"))


def _is_hot(item: dict[str, Any]) -> bool:
    delta = item.get("delta_p")
    if delta is not None:
        return delta > SHORT_EPS
    return bool(item.get("in_hot"))


def _l1_score(margin: int, line: float, trap_risk: float | None) -> float:
    core, edge = ah_margin_sets(line)
    if margin in core:
        value = L1_CORE
    elif margin in edge:
        value = L1_EDGE
    else:
        value = L1_OTHER
    if trap_risk is not None and trap_risk >= TRAP_DRAW and margin == 0:
        value = min(1.0, value + L1_DRAW_BONUS)
    return value


def _score_goal_bucket(goals: int) -> int:
    """6 球比分只取 6 球档。7 球或以上只取 7+ 档。"""
    return 7 if int(goals) > GOAL_CAP else int(goals)


def _l2_score(goals: int, valley: dict[str, Any]) -> tuple[float, bool]:
    if not valley.get("available"):
        return L2_MISSING, True
    bucket = _score_goal_bucket(goals)
    quoted = valley.get("quoted") or {}
    goal_odds = quoted.get(bucket)
    if goal_odds is None:
        return L2_MISSING, True
    if bucket == valley.get("valley"):
        return L2_VALLEY, False
    if valley.get("tight") and bucket == valley.get("second"):
        return L2_SECOND, False
    valley_odds = float(valley["valley_odds"])
    ratio = valley_odds / float(goal_odds)
    return max(0.0, min(1.0, ratio)), False


def _missing_goal_buckets(scored: list[dict[str, Any]], valley: dict[str, Any]) -> list[int]:
    """评分池里用到、但本场接口没有报价的总进球档。不拿竞彩或其他来源补。"""
    if not valley.get("available"):
        return []
    quoted = valley.get("quoted") or {}
    missing: set[int] = set()
    for item in scored:
        bucket = _score_goal_bucket(int(item["goals"]))
        if bucket not in quoted:
            missing.add(bucket)
    return sorted(missing)


def _l4_score(item: dict[str, Any]) -> float:
    value = L4_SHORT if _is_short(item) else 0.0
    market = item.get("market_odds")
    jc = item.get("jc_odds")
    if market is not None and jc is not None and market > 0:
        discount = max(0.0, (market - jc) / market)
        value += min(L4_DISCOUNT_CAP, discount)
    return value


def _rank_key(item: dict[str, Any]) -> tuple:
    market = item.get("market_odds")
    return (-float(item["total"]), market if market is not None else 99.0, item["score"])


def select_core_scores(
    entries: Any,
    *,
    api_dir: Any = None,
    ah_line: Any = None,
    ah_home: Any = None,
    ah_away: Any = None,
    ou_line: Any = None,
    ou_over: Any = None,
    ou_under: Any = None,
    total_goals: Any = None,
    high_volatility: bool = False,
    trap_hold: bool = False,
    trap_risk: Any = None,
    early_board_missing: bool = False,
) -> dict[str, Any]:
    """先过滤，再四层加权，取前两名。缺盘口不编造，陷阱触发不出精确比分。"""
    del ah_home, ah_away, high_volatility
    gaps: list[str] = []
    notes: list[str] = []
    side = _wdl_side(api_dir)
    line = _num(ah_line)
    ou_quote_line = _num(ou_line)
    over = _odd(ou_over)
    under = _odd(ou_under)
    risk = _num(trap_risk)
    rows = _clean_rows(entries)
    _fill_delta_p(rows)

    if not side:
        gaps.append(MISSING_WDL)
    ah_ready = line is not None
    if not ah_ready:
        gaps.append(MISSING_AH)
    ou_ready = ou_quote_line is not None and over is not None and under is not None
    if not ou_ready:
        gaps.append(MISSING_OU)
    valley = goal_valley(total_goals)
    if not valley["available"]:
        gaps.append(MISSING_GOALS)
        notes.append("接口总进球未取到，第二层按缺测计，不把缺测值写成实测赔率")
    quoted_market = [item for item in rows if item.get("market_odds") is not None]
    if not quoted_market:
        gaps.append(MISSING_CS)

    filtered: list[str] = []
    rescued: list[str] = []
    kept: list[dict[str, Any]] = []
    missing_early = False
    for item in quoted_market:
        live = item.get("live_cs_odds")
        if live is None:
            live = float(item["market_odds"])
        else:
            live = float(live)
        rescued_flag = crossed_50(item.get("early_odds"), live)
        if live > ODDS_CUT and not rescued_flag:
            if item.get("early_odds") is None:
                missing_early = True
            filtered.append(item["score"])
            continue
        item = dict(item)
        item["rescued"] = rescued_flag
        if rescued_flag:
            rescued.append(item["score"])
        kept.append(item)
    if missing_early:
        notes.append(MISSING_EARLY + "，高于 50 的比分不回捞")

    fallback = False
    pool = kept
    if quoted_market and not kept:
        fallback = True
        pool = []
        for item in quoted_market:
            copy = dict(item)
            copy["rescued"] = False
            pool.append(copy)
        notes.append("全池筛空，放宽到全量池")

    min_market = None
    if pool:
        min_market = min(float(item["market_odds"]) for item in pool)
    if early_board_missing or any(item.get("early_odds") is None for item in quoted_market):
        if MISSING_EARLY not in notes:
            notes.append(MISSING_EARLY)

    scored: list[dict[str, Any]] = []
    if ah_ready and min_market is not None:
        for item in pool:
            l1 = _l1_score(int(item["margin"]), float(line), risk)
            l2, _missing_goal_bucket = _l2_score(int(item["goals"]), valley)
            l3 = float(min_market) / float(item["market_odds"])
            l4 = _l4_score(item)
            total = W_L1 * l1 + W_L2 * l2 + W_L3 * l3 + W_L4 * l4
            hot_not_short = _is_hot(item) and not _is_short(item)
            if hot_not_short:
                total = max(0.0, total - HOT_PENALTY)
            scored.append({
                **item,
                "l1": l1,
                "l2": l2,
                "l3": l3,
                "l4": l4,
                "hot_not_short": hot_not_short,
                "total": total,
            })
        scored.sort(key=_rank_key)
        notes.append(
            "过滤后最低市均 "
            + _fmt(min_market)
            + "；权重 0.30／0.25／0.25／0.20"
        )
        if valley.get("available"):
            notes.append(
                "总进球谷值 "
                + f"{_goal_bucket_label(int(valley['valley']))} {_fmt(valley['valley_odds'])}"
            )
    missing_buckets = _missing_goal_buckets(scored, valley)
    if missing_buckets and valley.get("available"):
        labels = "、".join(_goal_bucket_label(bucket) for bucket in missing_buckets)
        notes.append(
            "总进球缺赔 "
            + labels
            + "，第二层按缺测计，不把缺测值写成实测赔率"
        )

    ready = bool(side) and ah_ready and ou_ready and bool(quoted_market)
    primary = None
    secondary = None
    status = "ok"
    if not ready:
        status = "gap"
        notes.append("；".join(gaps) + "，不编造首选比分与次选比分")
    elif not scored:
        status = "gap"
        notes.append("没有可评分比分，不编造首选比分与次选比分")
    else:
        primary = scored[0]["score"]
        secondary = scored[1]["score"] if len(scored) > 1 else None

    rescued_picks = [
        item["score"] for item in scored[:2] if item.get("rescued")
    ]
    if trap_hold:
        status = "trap_hold"
        primary = None
        secondary = None
        rescued_picks = []
        notes.append("陷阱门控触发，不出精确比分")

    return {
        "status": status,
        "primary_score": primary,
        "secondary_score": secondary,
        "candidate_scores": [item["score"] for item in scored],
        "ranked": scored,
        "filtered_gt50": sorted(filtered),
        "rescued": sorted(rescued),
        "rescued_picks": rescued_picks,
        "fallback_all_filtered": fallback,
        "min_market_odds": min_market,
        "valley": valley,
        "gaps": gaps,
        "notes": notes,
        "ready": ready and not trap_hold,
        "trap_risk": risk,
        "weights": {"l1": W_L1, "l2": W_L2, "l3": W_L3, "l4": W_L4},
    }


def backtest_columns(actual: Any, result: Any) -> dict[str, bool]:
    """回测两列：被 >50 剔除的实际比分，以及跨线回捞后命中的比分。"""
    pack = result if isinstance(result, dict) else {}
    score = ""
    parsed = parse_score(actual)
    if parsed is not None:
        score = f"{parsed[0]}-{parsed[1]}"
    filtered = score in set(pack.get("filtered_gt50") or [])
    picks = {
        _text(pack.get("primary_score")),
        _text(pack.get("secondary_score")),
    }
    rescued_hit = bool(score) and score in set(pack.get("rescued") or []) and score in picks
    return {
        "filtered_gt50_hit": filtered,
        "rescued_hit": rescued_hit,
    }


def _ah_line_only(record: Any, holder: Any, ah: dict[str, Any]) -> float | None:
    """第一层只需要盘口。水位缺失不编水位，也不把已取到的盘口丢掉。"""
    if ah.get("line") is not None:
        return _num(ah.get("line"))
    for source in (record, holder):
        if not isinstance(source, dict):
            continue
        market = source.get("api_football_market")
        if isinstance(market, dict) and market.get("asian_handicap") is not None:
            line = _num(market.get("asian_handicap"))
            if line is not None:
                return line
        if source.get("asian_handicap") is not None:
            line = _num(source.get("asian_handicap"))
            if line is not None:
                return line
    return None


def _api_fixture_id(*sources: Any) -> str:
    """只认本场 API-Football 的 fixture。澳客场次号不拿来查快照。"""
    for source in sources:
        if not isinstance(source, dict):
            continue
        market = source.get("api_football_market")
        if isinstance(market, dict) and str(market.get("fixture_id") or "").strip():
            return str(market.get("fixture_id")).strip()
        for key in ("api_football_fixture_id",):
            text = str(source.get(key) or "").strip()
            if text:
                return text
    return ""


def snapshot_cs_boards(fixture_id: Any) -> dict[str, Any]:
    """早盘取最早一档有该比分报价的更早快照。临场取当前快照。只有一档则早盘缺失。"""
    try:
        from api_football_slot_pipeline import load_fixture_cs_snapshots
        snaps = load_fixture_cs_snapshots(fixture_id)
    except Exception:  # noqa: BLE001 - 快照读不到就保持早盘缺口
        snaps = []
    quoted = [item for item in snaps if item.get("cs_odds")]
    if len(quoted) < 2:
        current = dict((quoted[-1].get("cs_odds") if quoted else {}) or {})
        return {"early": {}, "live": current, "missing": True}
    earlier = quoted[:-1]
    current = dict(quoted[-1].get("cs_odds") or {})
    early: dict[str, float] = {}
    for snap in earlier:
        for score, odd in (snap.get("cs_odds") or {}).items():
            if score not in early:
                early[str(score)] = float(odd)
    return {"early": early, "live": current, "missing": not bool(early)}


def _api_total_goals_raw(*sources: Any) -> dict[str, Any]:
    """只收集本场 API-Football 总进球原键。竞彩总进球不进四层评分。"""
    merged: dict[str, Any] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        blocks: list[dict[str, Any]] = []
        market = source.get("api_football_market")
        if isinstance(market, dict):
            blocks.append(market)
        six = source.get("six_market_mobile")
        if isinstance(six, dict) and isinstance(six.get("api_football_boards"), dict):
            blocks.append(six.get("api_football_boards") or {})
        if str(source.get("source") or "") == "api_football":
            blocks.append(source)
        for block in blocks:
            raw = block.get("total_goals")
            if not isinstance(raw, dict) or not raw:
                continue
            for key, value in raw.items():
                if key not in merged:
                    merged[str(key)] = value
    return merged


def normalize_api_total_goals(raw: Any) -> dict[str, float]:
    """把本场接口总进球收成 0球..6球 / 7+。缺档不补，不读竞彩。"""
    quoted = _goal_odds(raw)
    out: dict[str, float] = {}
    for bucket, odd in quoted.items():
        out[_goal_bucket_label(int(bucket))] = float(odd)
    return out


def merge_api_total_goals(collected: Any, *sources: Any) -> dict[str, float]:
    """归一档与接口原键合并后再收档。`over 7` 这类原键不会被丢掉。"""
    merged: dict[str, Any] = dict(_api_total_goals_raw(*sources))
    if isinstance(collected, dict):
        merged.update(collected)
    return normalize_api_total_goals(merged)


def funnel_from_payload(
    payload: Any = None,
    rec: Any = None,
    *,
    rows: Any = None,
    trap_hold: bool = False,
    high_volatility: bool = False,
    trap_risk: Any = None,
) -> dict[str, Any]:
    """从本场载荷读取 API-Football 与比分盘，再走同一套先筛后算。"""
    del high_volatility
    holder = payload if isinstance(payload, dict) else {}
    record = rec if isinstance(rec, dict) else holder
    try:
        from ou_tension import (
            read_api_football_ah,
            read_api_football_cs,
            read_api_football_ou,
            read_api_football_total_goals,
            read_api_football_wdl,
        )
    except Exception:  # noqa: BLE001 - 读盘模块缺失时只披露缺口
        return select_core_scores([], trap_hold=trap_hold, trap_risk=trap_risk)
    wdl = read_api_football_wdl(record, holder)
    ah = read_api_football_ah(record, holder)
    ou = read_api_football_ou(record, holder)
    goals = read_api_football_total_goals(record, holder)
    cs = read_api_football_cs(record, holder)
    market = dict(cs.get("odds") or cs.get("scores") or {})
    jc_map: dict[str, Any] = {}
    boards = snapshot_cs_boards(_api_fixture_id(holder, record))
    early_map = dict(boards.get("early") or {})
    live_map = dict(boards.get("live") or {})
    for source in (holder, record):
        raw = source.get("jc_score_odds") or source.get("correct_score_jc_official") or {}
        if isinstance(raw, dict) and raw and not jc_map:
            jc_map = raw
    built: list[dict[str, Any]] = []
    source_rows = rows
    if source_rows is None:
        source_rows = holder.get("score_odds_rows") or record.get("score_odds_rows")
    if source_rows:
        for row in source_rows:
            if not isinstance(row, dict):
                continue
            score = row.get("score")
            parsed = parse_score(score)
            score_key = f"{parsed[0]}-{parsed[1]}" if parsed else str(score or "")
            early = early_map.get(score_key, early_map.get(str(score)))
            live_cs = live_map.get(score_key, live_map.get(str(score)))
            built.append({
                "score": score,
                "market_odds": row.get("market_odds", row.get("market_avg", row.get("market"))),
                "jc_odds": row.get("jc_odds", row.get("lottery_odds", row.get("jc"))),
                "early_odds": early,
                "live_cs_odds": live_cs,
                "in_short": row.get("in_short"),
                "in_hot": row.get("in_hot"),
                "delta_p": row.get("delta_p"),
            })
    else:
        scores = set(market) | {str(key) for key in jc_map}
        for score in scores:
            built.append({
                "score": score,
                "market_odds": market.get(score),
                "jc_odds": jc_map.get(score) if isinstance(jc_map, dict) else None,
                "early_odds": early_map.get(score) if isinstance(early_map, dict) else None,
                "live_cs_odds": live_map.get(score) if isinstance(live_map, dict) else None,
            })
    trap = holder.get("trap_gate") if isinstance(holder.get("trap_gate"), dict) else {}
    if not trap and isinstance(record.get("trap_gate"), dict):
        trap = record.get("trap_gate") or {}
    regime = str(holder.get("regime") or record.get("regime") or trap.get("regime") or "")
    hold = regime == "拒判观望" or (trap_hold and regime != "高波动需校准")
    risk = _num(trap_risk)
    if risk is None:
        risk = _num(trap.get("trap_risk"))
    if risk is None:
        risk = _num(holder.get("trap_risk") if holder.get("trap_risk") is not None else record.get("trap_risk"))
    direction = wdl.get("direction") if wdl.get("available") else ""
    return select_core_scores(
        built,
        api_dir=direction,
        ah_line=_ah_line_only(record, holder, ah),
        ah_home=ah.get("home") if ah.get("available") else None,
        ah_away=ah.get("away") if ah.get("available") else None,
        ou_line=ou.get("line") if ou.get("available") else None,
        ou_over=ou.get("over") if ou.get("available") else None,
        ou_under=ou.get("under") if ou.get("available") else None,
        total_goals=merge_api_total_goals(
            goals.get("total_goals") if goals.get("available") else {},
            record,
            holder,
        ),
        trap_hold=hold,
        trap_risk=risk,
        early_board_missing=bool(boards.get("missing")),
    )


def format_funnel_tg_lines(result: Any, *, indent: str = " ") -> list[str]:
    """TG 全中文。数值两位，缺值写 —。拒判或缺口时不出精确比分。"""
    pack = result if isinstance(result, dict) else {}
    pad = indent if indent is not None else ""
    lines = [f"{pad}【四层评分】"]
    for gap in pack.get("gaps") or []:
        lines.append(f"{pad}{gap}")
    for note in pack.get("notes") or []:
        text = str(note or "").strip()
        if text and text not in (pack.get("gaps") or []):
            lines.append(f"{pad}{text}")
    if pack.get("fallback_all_filtered"):
        lines.append(f"{pad}全池筛空，已放宽到全量池")
    status = str(pack.get("status") or "")
    if status == "trap_hold":
        lines.append(f"{pad}陷阱门控触发，不出精确比分")
        return lines
    primary = _text(pack.get("primary_score"))
    secondary = _text(pack.get("secondary_score"))
    if not primary:
        lines.append(f"{pad}首选比分 {MISSING}")
        lines.append(f"{pad}次选比分 {MISSING}")
        return lines
    ranked = {
        str(item.get("score")): item
        for item in (pack.get("ranked") or [])
        if isinstance(item, dict)
    }
    lines.append(f"{pad}首选比分 {primary}")
    lines.append(f"{pad}次选比分 {secondary or MISSING}")
    for label, score in (("首选比分", primary), ("次选比分", secondary)):
        item = ranked.get(score)
        if not item:
            continue
        lines.append(
            f"{pad}{label}分项 "
            f"亚盘 {_fmt(item.get('l1'))} "
            f"总进球 {_fmt(item.get('l2'))} "
            f"市均 {_fmt(item.get('l3'))} "
            f"市短 {_fmt(item.get('l4'))} "
            f"合计 {_fmt(item.get('total'))}"
        )
    rescued = [str(item) for item in (pack.get("rescued_picks") or []) if str(item)]
    if rescued:
        lines.append(f"{pad}跨线回捞 " + "、".join(rescued))
    return lines
