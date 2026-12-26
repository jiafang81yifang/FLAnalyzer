"""归一化、陷阱门控、状态路由与比分分布。

每场按三段走：先量级归一化，再过陷阱门控，最后按状态路由输出比分分布。
固定权重和单一泊松不得直接定首选。缺字段显式标记，禁止用均值或零冒充实测。
"""
from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

INPUT_VERSION = "2026-12-20.1"

REGIME_NORMAL = "常规可算"
REGIME_CALIBRATE = "高波动需校准"
REGIME_REFUSE = "拒判观望"

TRAP_SAMPLE = "样本污染"
TRAP_GAP = "映射与缺口"
TRAP_STRUCTURE = "结构错位"
TRAP_TAIL = "尾部噪声"
TRAP_LEAK = "时间穿越"

BUCKET_SHALLOW = "浅盘"
BUCKET_MID = "中盘"
BUCKET_DEEP = "深盘"
BUCKET_ULTRA = "超高球"

KL_CALIBRATE = 0.35
KL_REFUSE = 0.70
WASSERSTEIN_CALIBRATE = 0.55
WASSERSTEIN_REFUSE = 1.10
TRAP_RISK_CALIBRATE = 0.40
TRAP_RISK_REFUSE = 0.75
LINE_MOVE_SHARP = 0.50
XG_ODDS_DIVERGE = 0.18
DC_RHO = -0.13
TOP_K = 5
MAX_GOALS = 8
DECAY_HALF_LIFE_DAYS = 21.0
DECAY_HALF_LIFE_SHORT = 10.0

_POLLUTION_TAGS = frozenset({
    "red_card", "red", "红牌", "红牌早退",
    "penalty_shootout", "点球大战",
    "garbage_time", "垃圾时间",
    "rotation", "轮换", "替补轮换",
})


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


def _parse_time(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        stamp = value
        if stamp.tzinfo is None:
            return stamp.replace(tzinfo=UTC)
        return stamp
    number = _num(value)
    if number is not None and number > 10_000:
        try:
            return datetime.fromtimestamp(number, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    text = _text(value).replace("Z", "+00:00")
    if not text:
        return None
    for candidate in (text, text.replace(" ", "T", 1)):
        try:
            stamp = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if stamp.tzinfo is None:
            return stamp.replace(tzinfo=UTC)
        return stamp
    return None


def _score_pair(score: Any) -> tuple[int, int] | None:
    text = _text(score).replace(":", "-").replace("：", "-")
    if "-" not in text:
        return None
    left, right = text.split("-", 1)
    if not (left.isdigit() and right.isdigit()):
        return None
    return int(left), int(right)


def _dejuice_1x2(odds: Any) -> dict[str, float] | None:
    pack = odds if isinstance(odds, dict) else {}
    home = _odd(pack.get("Home") or pack.get("home") or pack.get("胜") or pack.get("主胜"))
    draw = _odd(pack.get("Draw") or pack.get("draw") or pack.get("平") or pack.get("平局"))
    away = _odd(pack.get("Away") or pack.get("away") or pack.get("负") or pack.get("客胜"))
    if home is None or draw is None or away is None:
        return None
    raw = {"W": 1.0 / home, "D": 1.0 / draw, "L": 1.0 / away}
    total = sum(raw.values())
    if total <= 0:
        return None
    return {key: value / total for key, value in raw.items()}


def _side_of_probs(probs: dict[str, float] | None) -> str | None:
    if not probs:
        return None
    best = max(probs.values())
    leaders = [side for side, prob in probs.items() if abs(prob - best) < 1e-12]
    if len(leaders) != 1:
        return None
    return leaders[0]


def _ah_side(ah_line: Any) -> str | None:
    number = _num(ah_line)
    if number is None:
        return None
    if number < 0:
        return "W"
    if number > 0:
        return "L"
    return "D"


def poisson_pmf(lam: float, goals: int) -> float:
    if goals < 0:
        return 0.0
    if lam <= 0.0:
        return 1.0 if goals == 0 else 0.0
    log_p = -lam + goals * math.log(lam) - math.lgamma(goals + 1)
    return math.exp(log_p) if log_p > -745.0 else 0.0


def dc_tau(home: int, away: int, lam_h: float, lam_a: float, rho: float) -> float:
    if home == 0 and away == 0:
        raw = 1.0 - lam_h * lam_a * rho
    elif home == 0 and away == 1:
        raw = 1.0 + lam_h * rho
    elif home == 1 and away == 0:
        raw = 1.0 + lam_a * rho
    elif home == 1 and away == 1:
        raw = 1.0 - rho
    else:
        return 1.0
    return max(1e-6, raw)


def dixon_coles_matrix(
    lam_h: float,
    lam_a: float,
    *,
    rho: float = DC_RHO,
    max_goals: int = MAX_GOALS,
) -> dict[str, float]:
    cells: dict[str, float] = {}
    for home in range(max_goals + 1):
        ph = poisson_pmf(lam_h, home)
        for away in range(max_goals + 1):
            value = dc_tau(home, away, lam_h, lam_a, rho) * ph * poisson_pmf(lam_a, away)
            if value > 0.0:
                cells[f"{home}-{away}"] = value
    total = sum(cells.values())
    if total <= 0.0:
        return {}
    return {key: value / total for key, value in cells.items()}


def handicap_bucket(ah_line: Any, ou_line: Any = None, total_goals: Any = None) -> dict[str, Any]:
    """盘口深度只按 API-Football 亚盘线分桶。大小球看接口盘口，总进球另记。"""
    ah = _num(ah_line)
    line = _num(ou_line)
    goals = total_goals if isinstance(total_goals, dict) else {}
    missing: list[str] = []
    if ah is None:
        missing.append("ah_line")
    if line is None:
        missing.append("ou_line")
    bucket = ""
    if ah is not None and abs(ah) >= 1.5:
        bucket = BUCKET_DEEP
    elif ah is not None and abs(ah) >= 0.75:
        bucket = BUCKET_MID
    elif ah is not None:
        bucket = BUCKET_SHALLOW
    focus = ""
    if bucket == BUCKET_DEEP:
        focus = "穿盘尾部"
    elif bucket in (BUCKET_SHALLOW, BUCKET_MID):
        focus = "低比分中心"
    return {
        "bucket": bucket,
        "focus": focus,
        "ah_line": ah,
        "ou_line": line,
        "total_goals": dict(goals),
        "missing": missing,
    }


def league_relative_strength(
    *,
    team_attack: Any = None,
    team_defense: Any = None,
    league_avg_goals: Any = None,
    league_home_attack: Any = None,
    league_away_attack: Any = None,
) -> dict[str, Any]:
    """攻防相对联赛均值的对数比。任一侧缺失就记缺口，不拿 1.0 或 0 顶上。"""
    attack = _num(team_attack)
    defense = _num(team_defense)
    league = _num(league_avg_goals)
    home_base = _num(league_home_attack)
    away_base = _num(league_away_attack)
    missing: list[str] = []
    if attack is None:
        missing.append("team_attack")
    if defense is None:
        missing.append("team_defense")
    if league is None and home_base is None and away_base is None:
        missing.append("league_baseline")
    attack_log = None
    defense_log = None
    baseline = league
    if baseline is None and home_base is not None and away_base is not None:
        baseline = (home_base + away_base) / 2.0
    if attack is not None and baseline is not None and attack > 0 and baseline > 0:
        attack_log = math.log(attack / baseline)
    if defense is not None and baseline is not None and defense > 0 and baseline > 0:
        defense_log = math.log(defense / baseline)
    return {
        "attack_log_ratio": attack_log,
        "defense_log_ratio": defense_log,
        "league_avg_goals": baseline,
        "missing": missing,
        "available": attack_log is not None or defense_log is not None,
    }


def dynamic_decay_window(
    matches: Any,
    *,
    as_of: Any = None,
    injuries: Any = None,
    coach_change: Any = None,
    cup_rotation: Any = None,
) -> dict[str, Any]:
    """动态衰减窗口。没有逐场样本时窗口为空，不按近 N 场硬切。"""
    rows = [row for row in (matches or []) if isinstance(row, dict)]
    as_of_time = _parse_time(as_of)
    shorten = bool(injuries) or bool(coach_change) or bool(cup_rotation)
    half_life = DECAY_HALF_LIFE_SHORT if shorten else DECAY_HALF_LIFE_DAYS
    weighted: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    missing: list[str] = []
    if not rows:
        missing.append("recent_matches")
        return {
            "available": False,
            "half_life_days": half_life,
            "shortened": shorten,
            "effective_n": None,
            "rows": [],
            "excluded": [],
            "missing": missing,
        }
    weight_sum = 0.0
    for row in rows:
        tags = {_text(tag).lower() for tag in (row.get("tags") or row.get("flags") or [])}
        tags.update(_text(row.get("note")).lower().split())
        polluted = bool(tags & {item.lower() for item in _POLLUTION_TAGS})
        stamp = _parse_time(row.get("kickoff") or row.get("date") or row.get("time"))
        age_days = None
        if as_of_time is not None and stamp is not None:
            age_days = max(0.0, (as_of_time - stamp).total_seconds() / 86400.0)
        elif row.get("age_days") is not None:
            age_days = _num(row.get("age_days"))
        if age_days is None:
            missing.append("match_age")
            weight = None
        else:
            weight = math.exp(-math.log(2.0) * age_days / half_life)
        item = {
            "match_id": _text(row.get("match_id") or row.get("id")),
            "age_days": age_days,
            "weight": None if polluted else weight,
            "polluted": polluted,
            "goals_for": _num(row.get("goals_for") or row.get("gf")),
            "goals_against": _num(row.get("goals_against") or row.get("ga")),
            "xg_for": _num(row.get("xg_for") or row.get("xg")),
        }
        if polluted:
            excluded.append(item)
            continue
        weighted.append(item)
        if weight is not None:
            weight_sum += weight
    return {
        "available": bool(weighted),
        "half_life_days": half_life,
        "shortened": shorten,
        "effective_n": weight_sum if weight_sum > 0 else None,
        "rows": weighted,
        "excluded": excluded,
        "missing": sorted(set(missing)),
    }


def align_directions(
    *,
    odds_1x2: Any = None,
    model_probs: Any = None,
    ah_line: Any = None,
    ou_line: Any = None,
    lam_home: Any = None,
    lam_away: Any = None,
) -> dict[str, Any]:
    """胜平负、让球、大小球隐含一致性。冲突时区分强弱错位与节奏错位。"""
    market = _dejuice_1x2(odds_1x2)
    model = None
    if isinstance(model_probs, dict) and model_probs:
        cleaned = {key: _num(model_probs.get(key)) for key in ("W", "D", "L")}
        if all(value is not None and value >= 0 for value in cleaned.values()):
            total = sum(cleaned.values())  # type: ignore[arg-type]
            if total > 0:
                model = {key: float(cleaned[key]) / total for key in ("W", "D", "L")}
    wdl_side = _side_of_probs(model) or _side_of_probs(market)
    ah_side = _ah_side(ah_line)
    lam_h = _num(lam_home)
    lam_a = _num(lam_away)
    del ou_line
    expected_total = None
    if lam_h is not None and lam_a is not None and lam_h > 0 and lam_a > 0:
        expected_total = lam_h + lam_a
    missing: list[str] = []
    if market is None and model is None:
        missing.append("wdl_probs")
    if ah_side is None:
        missing.append("ah_line")
    if expected_total is None:
        missing.append("lambda")
    strength_mismatch = bool(wdl_side and ah_side and wdl_side != ah_side and "D" not in (wdl_side, ah_side))
    # 大小球不再拿盘口线和期望总进球比节奏。
    tempo_mismatch = False
    conflict = ""
    if strength_mismatch and tempo_mismatch:
        conflict = "强弱预期错位且攻防节奏错位"
    elif strength_mismatch:
        conflict = "强弱预期错位"
    elif tempo_mismatch:
        conflict = "攻防节奏错位"
    return {
        "wdl_side": wdl_side,
        "ah_side": ah_side,
        "market_probs": market,
        "model_probs": model,
        "expected_total": expected_total,
        "ou_line": None,
        "strength_mismatch": strength_mismatch,
        "tempo_mismatch": tempo_mismatch,
        "conflict": conflict,
        "aligned": not conflict and not missing,
        "missing": missing,
    }


def matchup_structure(stats: Any) -> dict[str, Any]:
    """有对位结构数据才拆破低位/防反击、定位球/运动战。没有就显式缺口。"""
    pack = stats if isinstance(stats, dict) else {}
    home = pack.get("home") if isinstance(pack.get("home"), dict) else pack
    away = pack.get("away") if isinstance(pack.get("away"), dict) else {}
    keys = (
        "shots_on_target", "shots", "set_piece_goals", "open_play_shots_on",
        "low_block_goals", "counter_goals_conceded",
    )
    present = {
        key: _num(home.get(key) if isinstance(home, dict) else None)
        for key in keys
    }
    away_present = {
        key: _num(away.get(key) if isinstance(away, dict) else None)
        for key in keys
    }
    has_home = any(value is not None for value in present.values())
    has_away = any(value is not None for value in away_present.values())
    if not has_home and not has_away:
        return {
            "available": False,
            "gap": "对位结构数据缺失",
            "shape": "",
            "home": present,
            "away": away_present,
        }
    home_low = present.get("low_block_goals")
    away_counter = away_present.get("counter_goals_conceded")
    set_piece = present.get("set_piece_goals")
    open_play = present.get("open_play_shots_on")
    shape = ""
    if home_low is not None and away_counter is not None:
        shape = "低比分集中" if home_low <= 0.4 and away_counter <= 0.3 else "比分扩散"
    elif set_piece is not None and open_play is not None:
        shape = "定位球偏多" if set_piece > 0 and open_play < 3 else "运动战为主"
    return {
        "available": True,
        "gap": "",
        "shape": shape,
        "home": present,
        "away": away_present,
    }


def _kl_divergence(left: dict[str, float], right: dict[str, float]) -> float | None:
    keys = set(left) | set(right)
    if not keys:
        return None
    total = 0.0
    for key in keys:
        p = left.get(key, 0.0)
        q = right.get(key, 0.0)
        if p <= 0.0:
            continue
        if q <= 0.0:
            return None
        total += p * math.log(p / q)
    return total


def _goals_distribution(matrix: dict[str, float]) -> list[float]:
    dist = [0.0] * 16
    for score, prob in matrix.items():
        pair = _score_pair(score)
        if pair is None:
            continue
        total = pair[0] + pair[1]
        if 0 <= total < len(dist):
            dist[total] += prob
    mass = sum(dist)
    if mass <= 0:
        return []
    return [value / mass for value in dist]


def _wasserstein_1d(left: list[float], right: list[float]) -> float | None:
    if not left or not right or len(left) != len(right):
        return None
    cdf_l = 0.0
    cdf_r = 0.0
    distance = 0.0
    for a, b in zip(left, right):
        cdf_l += a
        cdf_r += b
        distance += abs(cdf_l - cdf_r)
    return distance


def _market_score_probs(rows: Any) -> dict[str, float] | None:
    implied: dict[str, float] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        score = _text(row.get("score")).replace(":", "-")
        odds = _odd(row.get("market_odds") or row.get("market_avg") or row.get("market"))
        if not score or odds is None:
            continue
        implied[score] = 1.0 / odds
    total = sum(implied.values())
    if total <= 0:
        return None
    return {key: value / total for key, value in implied.items()}


def detect_traps(payload: dict[str, Any], normalized: dict[str, Any], aligned: dict[str, Any]) -> dict[str, Any]:
    flags: list[str] = []
    triggered: list[dict[str, Any]] = []
    risk = 0.0
    refuse = False
    calibrate = False

    decay = normalized.get("decay") if isinstance(normalized.get("decay"), dict) else {}
    excluded = list(decay.get("excluded") or [])
    if excluded:
        triggered.append({
            "trap": TRAP_SAMPLE,
            "action": "剔除污染场次并缩短有效窗口",
            "detail": f"剔除 {len(excluded)} 场",
        })
        risk += 0.18
        calibrate = True

    missing = list(normalized.get("quality_flags") or [])
    mapping_conflict = bool(payload.get("mapping_conflict") or payload.get("team_unaligned"))
    if mapping_conflict:
        triggered.append({
            "trap": TRAP_GAP,
            "action": "映射未对齐，本场拒判",
            "detail": "跨源队名或杯赛阶段未对齐",
        })
        flags.append("mapping_conflict")
        risk += 0.80
        refuse = True
    gap_fields = [item for item in missing if item]
    if gap_fields:
        triggered.append({
            "trap": TRAP_GAP,
            "action": "缺失项显式标记，禁止均值或零冒充实测",
            "detail": "、".join(gap_fields),
        })
        flags.extend(gap_fields)

    xg_home = _num(payload.get("home_xg") or payload.get("xg_home"))
    xg_away = _num(payload.get("away_xg") or payload.get("xg_away"))
    market_probs = aligned.get("market_probs") if isinstance(aligned.get("market_probs"), dict) else None
    if xg_home is not None and xg_away is not None and market_probs:
        xg_side = "W" if xg_home > xg_away + 0.15 else ("L" if xg_away > xg_home + 0.15 else "D")
        market_side = aligned.get("wdl_side")
        if market_side and xg_side != market_side:
            triggered.append({
                "trap": TRAP_STRUCTURE,
                "action": "高分歧告警，降低置信度或观望",
                "detail": "赔率方向与基本面统计背离",
            })
            risk += 0.28
            calibrate = True
            if abs((market_probs.get(market_side) or 0.0) - (market_probs.get(xg_side) or 0.0)) >= XG_ODDS_DIVERGE:
                refuse = True
    # 大小球盘线位移不再作为陷阱门控判定。盘口仍只读 API-Football。
    bucket = (normalized.get("handicap") or {}).get("bucket")
    congested = bool(payload.get("congested_schedule") or payload.get("motivation_decay"))
    mismatch = bool(aligned.get("strength_mismatch") or (
        aligned.get("ah_side") in ("W", "L") and abs(_num(payload.get("ah_line")) or 0.0) >= 1.5
    ))
    if bucket in (BUCKET_DEEP, BUCKET_ULTRA) and congested and mismatch:
        triggered.append({
            "trap": TRAP_TAIL,
            "action": "压缩高球格权重，向低方差比分收缩",
            "detail": "强弱悬殊且密集赛程或战意衰减",
        })
        risk += 0.22
        calibrate = True

    snapshot = _parse_time(payload.get("snapshot_time"))
    kickoff = _parse_time(payload.get("kickoff") or payload.get("match_time") or payload.get("time"))
    result_leaked = bool(payload.get("result_filled") or payload.get("feature_after_kickoff"))
    if snapshot is not None and kickoff is not None and snapshot > kickoff:
        triggered.append({
            "trap": TRAP_LEAK,
            "action": "特征快照晚于开赛，阻断训练与推理",
            "detail": "特征快照晚于开赛",
        })
        flags.append("time_leak")
        risk = 1.0
        refuse = True
    if result_leaked and not payload.get("allow_postmatch_audit"):
        triggered.append({
            "trap": TRAP_LEAK,
            "action": "赛果回填串扰滚动统计，阻断",
            "detail": "赛前特征里出现赛果",
        })
        flags.append("result_leak")
        risk = 1.0
        refuse = True

    kl = _num(payload.get("_kl"))
    wasserstein = _num(payload.get("_wasserstein"))
    if kl is not None:
        if kl >= KL_REFUSE:
            triggered.append({
                "trap": TRAP_STRUCTURE,
                "action": "市场隐含分布与模型基线 KL 超拒判阈值",
                "detail": f"KL {kl:.4f}",
            })
            risk = max(risk, 0.80)
            refuse = True
        elif kl >= KL_CALIBRATE:
            triggered.append({
                "trap": TRAP_STRUCTURE,
                "action": "跨源分歧升高，进入校准",
                "detail": f"KL {kl:.4f}",
            })
            risk = max(risk, 0.45)
            calibrate = True
    if wasserstein is not None:
        if wasserstein >= WASSERSTEIN_REFUSE:
            triggered.append({
                "trap": TRAP_STRUCTURE,
                "action": "总进球分布跨源偏离超拒判阈值",
                "detail": f"分布距离 {wasserstein:.4f}",
            })
            risk = max(risk, 0.80)
            refuse = True
        elif wasserstein >= WASSERSTEIN_CALIBRATE:
            triggered.append({
                "trap": TRAP_STRUCTURE,
                "action": "总进球分布跨源偏离升高，进入校准",
                "detail": f"分布距离 {wasserstein:.4f}",
            })
            risk = max(risk, 0.45)
            calibrate = True

    if aligned.get("conflict"):
        risk += 0.12
        calibrate = True

    risk = min(1.0, risk)
    if refuse or risk >= TRAP_RISK_REFUSE:
        regime = REGIME_REFUSE
    elif calibrate or risk >= TRAP_RISK_CALIBRATE:
        regime = REGIME_CALIBRATE
    else:
        regime = REGIME_NORMAL
    return {
        "trap_risk": risk,
        "regime": regime,
        "triggered": triggered,
        "quality_flags": sorted(set(flags)),
        "refuse": regime == REGIME_REFUSE,
        "calibrate": regime == REGIME_CALIBRATE,
    }


def _compress_tail(matrix: dict[str, float]) -> dict[str, float]:
    compressed: dict[str, float] = {}
    for score, prob in matrix.items():
        pair = _score_pair(score)
        if pair is None:
            compressed[score] = prob
            continue
        total = pair[0] + pair[1]
        factor = 0.45 if total >= 4 else 1.0
        compressed[score] = prob * factor
    mass = sum(compressed.values())
    if mass <= 0:
        return matrix
    return {key: value / mass for key, value in compressed.items()}


def _fuse_market(model: dict[str, float], market: dict[str, float]) -> dict[str, float]:
    keys = set(model) | set(market)
    fused = {}
    for key in keys:
        fused[key] = 0.5 * model.get(key, 0.0) + 0.5 * market.get(key, 0.0)
    mass = sum(fused.values())
    if mass <= 0:
        return model
    return {key: value / mass for key, value in fused.items()}


def _wdl_from_matrix(matrix: dict[str, float]) -> dict[str, float]:
    out = {"W": 0.0, "D": 0.0, "L": 0.0}
    for score, prob in matrix.items():
        pair = _score_pair(score)
        if pair is None:
            continue
        if pair[0] > pair[1]:
            out["W"] += prob
        elif pair[0] == pair[1]:
            out["D"] += prob
        else:
            out["L"] += prob
    return out


def _top_k(matrix: dict[str, float], k: int = TOP_K) -> list[dict[str, Any]]:
    ranked = sorted(matrix.items(), key=lambda item: item[1], reverse=True)[:k]
    return [{"score": score, "prob": prob} for score, prob in ranked]


def build_score_distribution(
    *,
    lam_home: Any,
    lam_away: Any,
    regime: str,
    market_rows: Any = None,
    compress_tail: bool = False,
) -> dict[str, Any]:
    lam_h = _num(lam_home)
    lam_a = _num(lam_away)
    if lam_h is None or lam_a is None or lam_h <= 0 or lam_a <= 0:
        return {
            "available": False,
            "reason": "lambda_not_formed",
            "matrix": {},
            "top_k": [],
            "wdl": {},
            "expected_total": None,
            "fused_market": False,
            "lam_home": lam_h,
            "lam_away": lam_a,
        }
    matrix = dixon_coles_matrix(lam_h, lam_a)
    fused = False
    market = _market_score_probs(market_rows)
    if regime == REGIME_NORMAL and market:
        matrix = _fuse_market(matrix, market)
        fused = True
    if compress_tail:
        matrix = _compress_tail(matrix)
    return {
        "available": bool(matrix),
        "reason": "",
        "matrix": matrix,
        "top_k": _top_k(matrix),
        "wdl": _wdl_from_matrix(matrix),
        "expected_total": lam_h + lam_a,
        "fused_market": fused,
        "lam_home": lam_h,
        "lam_away": lam_a,
        "rho": DC_RHO,
    }


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_present(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


def collect_gate_inputs(match_context: Any, extra: Any = None) -> dict[str, Any]:
    ctx = dict(match_context) if isinstance(match_context, dict) else {}
    if isinstance(extra, dict):
        for key, value in extra.items():
            ctx.setdefault(key, value)
    # 胜平负、亚盘、大小球只读本场 API-Football。大小球看盘口、大、小。
    six = _as_dict(ctx.get("six_market_mobile"))
    boards = _as_dict(ctx.get("cross_market_board"))
    board_six = _as_dict(boards.get("six_market_mobile"))
    api_market = _as_dict(ctx.get("api_football_market"))
    api_boards = _as_dict(six.get("api_football_boards")) or _as_dict(board_six.get("api_football_boards"))
    try:
        from ou_tension import read_api_football_ah, read_api_football_ou, read_api_football_wdl
        ou_pack = read_api_football_ou(ctx, ctx)
        ah_pack = read_api_football_ah(ctx, ctx)
        wdl_pack = read_api_football_wdl(ctx, ctx)
    except Exception:  # noqa: BLE001 - 读不到就保持缺口
        ou_pack, ah_pack, wdl_pack = {}, {}, {}
    goals = ou_pack.get("total_goals") if isinstance(ou_pack.get("total_goals"), dict) else {}
    if not goals:
        try:
            from ou_tension import read_api_football_total_goals
            goals_pack = read_api_football_total_goals(ctx, ctx)
            goals = goals_pack.get("total_goals") if isinstance(goals_pack.get("total_goals"), dict) else {}
        except Exception:  # noqa: BLE001 - 总进球读不到就保持缺口
            goals = {}
    ou_line = ou_pack.get("line") if ou_pack.get("available") else None
    ou_over = ou_pack.get("over") if ou_pack.get("available") else None
    ou_under = ou_pack.get("under") if ou_pack.get("available") else None
    ah_line = ah_pack.get("line") if ah_pack.get("available") else None
    open_ou_line = None
    winner = wdl_pack.get("odds") if isinstance(wdl_pack.get("odds"), dict) else {}
    odds_1x2 = dict(winner) if winner else {}
    market_keep = dict(api_market) if api_market else {}
    if ah_line is not None:
        market_keep.setdefault("asian_handicap", ah_line)
    if ou_line is not None:
        market_keep["ou_line"] = ou_line
        if ou_over is not None:
            market_keep["ou_over"] = ou_over
        if ou_under is not None:
            market_keep["ou_under"] = ou_under
    if odds_1x2:
        market_keep.setdefault("match_winner", dict(odds_1x2))
    if goals:
        market_keep.setdefault("total_goals", dict(goals))
    return {
        "match_id": ctx.get("match_id") or ctx.get("fixture_id") or "",
        "league": ctx.get("league") or ctx.get("league_name") or "",
        "kickoff": ctx.get("kickoff") or ctx.get("match_time") or ctx.get("time"),
        "snapshot_time": (
            ctx.get("snapshot_time")
            or ctx.get("odds_snapshot_time_curr")
            or ctx.get("odds_snapshot_time")
        ),
        "ah_line": ah_line,
        "ou_line": ou_line,
        "ou_over": ou_over,
        "ou_under": ou_under,
        "open_ou_line": open_ou_line,
        "odds_1x2": odds_1x2,
        "total_goals": dict(goals),
        "api_football_market": market_keep,
        "api_football_ou": {
            "ou_line": ou_line,
            "ou_over": ou_over,
            "ou_under": ou_under,
            "total_goals": dict(goals),
            "source": "api_football" if ou_line is not None or goals else "",
        },
        "model_probs": ctx.get("model_probs"),
        "lam_home": ctx.get("lam_home") if ctx.get("lam_home") is not None else ctx.get("lam_h"),
        "lam_away": ctx.get("lam_away") if ctx.get("lam_away") is not None else ctx.get("lam_a"),
        "home_xg": ctx.get("home_xg") or ctx.get("xg_home"),
        "away_xg": ctx.get("away_xg") or ctx.get("xg_away"),
        "team_attack": ctx.get("team_attack") or ctx.get("home_attack"),
        "team_defense": ctx.get("team_defense") or ctx.get("home_defense"),
        "league_avg_goals": ctx.get("league_avg_goals"),
        "league_home_attack": ctx.get("league_home_attack"),
        "league_away_attack": ctx.get("league_away_attack"),
        "recent_matches": ctx.get("recent_matches") or ctx.get("home_recent_matches"),
        "injuries": ctx.get("injuries") or ctx.get("injury_news"),
        "coach_change": ctx.get("coach_change"),
        "cup_rotation": ctx.get("cup_rotation"),
        "injury_news": ctx.get("injury_news"),
        "lineup_shock": ctx.get("lineup_shock"),
        "congested_schedule": ctx.get("congested_schedule"),
        "motivation_decay": ctx.get("motivation_decay"),
        "mapping_conflict": ctx.get("mapping_conflict"),
        "team_unaligned": ctx.get("team_unaligned"),
        "actual_score": ctx.get("actual_score"),
        "result_filled": ctx.get("result_filled"),
        "feature_after_kickoff": ctx.get("feature_after_kickoff"),
        "allow_postmatch_audit": ctx.get("allow_postmatch_audit"),
        "api_football_stats": ctx.get("api_football_stats") or ctx.get("matchup_stats"),
        "score_odds_rows": ctx.get("score_odds_rows"),
        "direction_type": ctx.get("direction_type") or ctx.get("lock_dir") or "",
    }


def normalize_match(payload: dict[str, Any]) -> dict[str, Any]:
    handicap = handicap_bucket(
        payload.get("ah_line"),
        payload.get("ou_line"),
        payload.get("total_goals"),
    )
    league = league_relative_strength(
        team_attack=payload.get("team_attack"),
        team_defense=payload.get("team_defense"),
        league_avg_goals=payload.get("league_avg_goals"),
        league_home_attack=payload.get("league_home_attack"),
        league_away_attack=payload.get("league_away_attack"),
    )
    decay = dynamic_decay_window(
        payload.get("recent_matches"),
        as_of=payload.get("snapshot_time") or payload.get("kickoff"),
        injuries=payload.get("injuries"),
        coach_change=payload.get("coach_change"),
        cup_rotation=payload.get("cup_rotation"),
    )
    quality_flags: list[str] = []
    quality_flags.extend(f"missing:{name}" for name in handicap.get("missing") or [])
    quality_flags.extend(f"missing:{name}" for name in league.get("missing") or [])
    quality_flags.extend(f"missing:{name}" for name in decay.get("missing") or [])
    if payload.get("snapshot_time") in (None, ""):
        quality_flags.append("missing:snapshot_time")
    if not _text(payload.get("league")):
        quality_flags.append("missing:league")
    return {
        "input_version": INPUT_VERSION,
        "handicap": handicap,
        "league": league,
        "decay": decay,
        "quality_flags": quality_flags,
    }


def run_trap_gate(payload: Any, *, score_rows: Any = None) -> dict[str, Any]:
    data = collect_gate_inputs(payload)
    if score_rows is not None:
        data["score_odds_rows"] = score_rows
    normalized = normalize_match(data)
    aligned = align_directions(
        odds_1x2=data.get("odds_1x2"),
        model_probs=data.get("model_probs"),
        ah_line=data.get("ah_line"),
        ou_line=data.get("ou_line"),
        lam_home=data.get("lam_home"),
        lam_away=data.get("lam_away"),
    )
    structure = matchup_structure(data.get("api_football_stats"))
    if not structure.get("available"):
        normalized["quality_flags"] = list(normalized.get("quality_flags") or []) + ["missing:matchup_structure"]

    preview = None
    lam_h = _num(data.get("lam_home"))
    lam_a = _num(data.get("lam_away"))
    if lam_h is not None and lam_a is not None and lam_h > 0 and lam_a > 0:
        preview = dixon_coles_matrix(lam_h, lam_a)
        market = _market_score_probs(data.get("score_odds_rows"))
        if preview and market:
            shared = {key: preview[key] for key in preview if key in market}
            market_shared = {key: market[key] for key in shared}
            model_mass = sum(shared.values())
            market_mass = sum(market_shared.values())
            if model_mass > 0 and market_mass > 0:
                model_n = {key: value / model_mass for key, value in shared.items()}
                market_n = {key: value / market_mass for key, value in market_shared.items()}
                data["_kl"] = _kl_divergence(market_n, model_n)
                data["_wasserstein"] = _wasserstein_1d(
                    _goals_distribution(model_n),
                    _goals_distribution(market_n),
                )

    gate = detect_traps(data, normalized, aligned)
    compress = any(item.get("trap") == TRAP_TAIL for item in gate.get("triggered") or [])
    distribution = build_score_distribution(
        lam_home=data.get("lam_home"),
        lam_away=data.get("lam_away"),
        regime=gate["regime"] if gate["regime"] != REGIME_REFUSE else REGIME_CALIBRATE,
        market_rows=data.get("score_odds_rows"),
        compress_tail=compress,
    )
    if gate["regime"] != REGIME_NORMAL:
        distribution["fused_market"] = False
        if lam_h is not None and lam_a is not None and lam_h > 0 and lam_a > 0:
            rebuilt = build_score_distribution(
                lam_home=lam_h,
                lam_away=lam_a,
                regime=REGIME_CALIBRATE,
                market_rows=None,
                compress_tail=compress,
            )
            distribution = rebuilt

    top_scores = [item["score"] for item in distribution.get("top_k") or []]
    interval = ""
    if top_scores:
        interval = "、".join(top_scores)
    executable = gate["regime"] == REGIME_NORMAL
    snapshot = {
        "input_version": INPUT_VERSION,
        "missing_flags": list(normalized.get("quality_flags") or []),
        "triggered_traps": [item.get("trap") for item in gate.get("triggered") or []],
        "lam_home": distribution.get("lam_home"),
        "lam_away": distribution.get("lam_away"),
        "regime": gate["regime"],
        "trap_risk": gate["trap_risk"],
        "handicap_bucket": (normalized.get("handicap") or {}).get("bucket") or "",
        "direction_conflict": aligned.get("conflict") or "",
        "matchup_gap": structure.get("gap") or "",
        "kl": data.get("_kl"),
        "wasserstein": data.get("_wasserstein"),
    }
    return {
        "input_version": INPUT_VERSION,
        "normalized": normalized,
        "alignment": aligned,
        "matchup": structure,
        "trap_risk": gate["trap_risk"],
        "regime": gate["regime"],
        "triggered": gate["triggered"],
        "quality_flags": snapshot["missing_flags"],
        "distribution": distribution,
        "top_k": distribution.get("top_k") or [],
        "interval": interval,
        "wdl": distribution.get("wdl") or {},
        "expected_total": distribution.get("expected_total"),
        "executable": executable,
        "snapshot": snapshot,
        "league": _text(data.get("league")),
        "direction_type": _text(data.get("direction_type")),
    }


def apply_regime_route(
    judged: dict[str, Any],
    gate: dict[str, Any],
) -> dict[str, Any]:
    """执行资格由门控单独裁决。概率最高不等于可以下结论。"""
    out = dict(judged)
    regime = str(gate.get("regime") or REGIME_NORMAL)
    out["trap_gate"] = gate
    out["trap_risk"] = gate.get("trap_risk")
    out["regime"] = regime
    out["explain_snapshot"] = gate.get("snapshot") or {}
    notes = [str(item) for item in (out.get("notes") or [])]
    logs = [str(item) for item in (out.get("log_lines") or [])]
    if regime == REGIME_REFUSE:
        out["primary_score"] = ""
        out["secondary_score"] = ""
        out["direction_cn"] = ""
        out["status"] = "blocked_trap_gate"
        out["override_scores"] = True
        out["override_secondary"] = True
        out["override_direction"] = True
        out["allow_weight_learning"] = False
        notes.append("陷阱门控拒判观望，不出可执行首选与次选")
        logs.append("[陷阱门控] 状态 拒判观望；首选 —；次选 —")
    elif regime == REGIME_CALIBRATE:
        interval = str(gate.get("interval") or "")
        primary = str(out.get("primary_score") or "").strip()
        secondary = str(out.get("secondary_score") or "").strip()
        if secondary and secondary == primary:
            secondary = ""
            out["secondary_score"] = ""
        out["status"] = "calibrate_trap_gate"
        out["override_scores"] = True
        out["override_secondary"] = True
        out["score_interval"] = interval
        notes.append("高波动需校准，保留风险提示；首选与次选仍按四层漏斗给出两个精确比分")
        logs.append(
            f"[陷阱门控] 状态 高波动需校准；首选 {primary or '—'}；次选 {secondary or '—'}"
        )
    else:
        logs.append("[陷阱门控] 状态 常规可算；执行资格通过")
    out["notes"] = notes
    out["log_lines"] = logs
    return out


_FLAG_CN = {
    "missing:ah_line": "缺让球盘",
    "missing:ou_line": "接口大小球未取到",
    "missing:total_goals": "接口总进球未取到",
    "missing:team_attack": "缺进攻系数",
    "missing:team_defense": "缺防守系数",
    "missing:league_baseline": "缺联赛基线",
    "missing:recent_matches": "缺近期样本",
    "missing:match_age": "缺场次时间",
    "missing:snapshot_time": "缺特征快照时间",
    "missing:league": "缺联赛",
    "missing:matchup_structure": "缺对位结构",
    "missing:wdl_probs": "缺胜平负概率",
    "missing:lambda": "缺期望进球",
    "mapping_conflict": "跨源映射未对齐",
    "time_leak": "特征快照晚于开赛",
    "result_leak": "赛果回填串扰",
}


def _flag_cn(flag: Any) -> str:
    text = str(flag or "").strip()
    if not text:
        return ""
    if text in _FLAG_CN:
        return _FLAG_CN[text]
    if text.startswith("missing:"):
        return "缺字段"
    if any("A" <= ch <= "Z" or "a" <= ch <= "z" for ch in text):
        return "缺字段"
    return text


def _wdl_side_text(value: Any) -> str:
    """胜平负期望一侧：有数写两位，缺了写 —，真零仍写 0.00。"""
    if value is None or value == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(number):
        return "—"
    return f"{number:.2f}"


def format_trap_gate_tg_lines(gate: Any) -> list[str]:
    pack = gate if isinstance(gate, dict) else {}
    if not pack:
        return ["【陷阱门控】", " 本场未形成门控读数"]
    risk = pack.get("trap_risk")
    risk_text = "—" if risk is None else f"{float(risk):.2f}"
    regime = str(pack.get("regime") or "—")
    flags = pack.get("quality_flags") or []
    flag_text = "、".join(_flag_cn(item) for item in flags if _flag_cn(item)) if flags else "无"
    traps = pack.get("triggered") or []
    trap_text = "、".join(str(item.get("trap") or "") for item in traps if isinstance(item, dict)) or "无"
    snap = pack.get("snapshot") if isinstance(pack.get("snapshot"), dict) else {}
    lam_h = snap.get("lam_home")
    lam_a = snap.get("lam_away")
    lam_text = "—"
    if lam_h is not None and lam_a is not None:
        lam_text = f"{float(lam_h):.2f} / {float(lam_a):.2f}"
    interval = str(pack.get("interval") or "") or "—"
    expected = pack.get("expected_total")
    expected_text = "—" if expected is None else f"{float(expected):.2f}"
    wdl = pack.get("wdl") if isinstance(pack.get("wdl"), dict) else {}
    wdl_text = "—"
    if wdl:
        wdl_text = (
            f"胜 {_wdl_side_text(wdl.get('W'))} "
            f"平 {_wdl_side_text(wdl.get('D'))} "
            f"负 {_wdl_side_text(wdl.get('L'))}"
        )
    conflict = ""
    alignment = pack.get("alignment") if isinstance(pack.get("alignment"), dict) else {}
    if alignment.get("conflict"):
        conflict = str(alignment.get("conflict"))
    matchup = pack.get("matchup") if isinstance(pack.get("matchup"), dict) else {}
    matchup_text = matchup.get("shape") or matchup.get("gap") or "—"
    lines = [
        "【陷阱门控】",
        f" 状态 {regime}；陷阱风险 {risk_text}",
        f" 触发规则 {trap_text}",
        f" 缺失标志 {flag_text}",
        f" 最终期望进球 {lam_text}；总进球期望 {expected_text}",
        f" 胜平负期望 {wdl_text}",
        f" 比分区间 {interval}",
        f" 对位结构 {matchup_text}",
    ]
    if conflict:
        lines.append(f" 方向对齐 {conflict}")
    if regime == REGIME_REFUSE:
        lines.append(" 本场拒判观望，不出可执行首选比分与次选比分")
    elif regime == REGIME_CALIBRATE:
        lines.append(" 本场高波动需校准，风险提示保留，首选与次选仍给两个精确比分")
    return lines


def _safe_metric_div(num: float, den: float) -> float | None:
    if den <= 0:
        return None
    return num / den


def log_loss(prob: Any, hit: bool) -> float | None:
    number = _num(prob)
    if number is None:
        return None
    clipped = min(1.0 - 1e-12, max(1e-12, number))
    return -math.log(clipped if hit else (1.0 - clipped))


def brier_score(prob: Any, hit: bool) -> float | None:
    number = _num(prob)
    if number is None:
        return None
    target = 1.0 if hit else 0.0
    return (number - target) ** 2


def audit_records_from_history(records: Any) -> list[dict[str, Any]]:
    """把落盘记录收成审计行。没有赛果或门控快照的场次不编造读数。"""
    rows = records.values() if isinstance(records, dict) else (records or [])
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        gate = row.get("trap_gate") if isinstance(row.get("trap_gate"), dict) else {}
        snap = row.get("explain_snapshot") if isinstance(row.get("explain_snapshot"), dict) else {}
        if not snap:
            snap = gate.get("snapshot") if isinstance(gate.get("snapshot"), dict) else {}
        actual = _text(row.get("actual_score"))
        if not actual:
            continue
        traps = snap.get("triggered_traps") or [
            item.get("trap") for item in (gate.get("triggered") or []) if isinstance(item, dict)
        ]
        predicted = _text(row.get("predicted_score") or row.get("first_score"))
        top = (gate.get("top_k") or [{}])
        first_top = top[0] if top and isinstance(top[0], dict) else {}
        out.append({
            "league": _text(row.get("league") or gate.get("league")),
            "handicap_bucket": _text(snap.get("handicap_bucket")),
            "direction_type": _text(row.get("predicted_result") or gate.get("direction_type")),
            "trap_tags": traps or ["无陷阱"],
            "actual_score": actual,
            "predicted_score": predicted,
            "predicted_prob": first_top.get("prob"),
            "expected_total": gate.get("expected_total") if gate else snap.get("expected_total"),
            "regime": _text(row.get("regime") or gate.get("regime") or snap.get("regime")),
            "trap_flagged": bool(traps),
            "trap_hit": bool(traps) and predicted != actual,
            "would_have_hit": bool(predicted and predicted == actual),
        })
    return out


def audit_buckets(records: Any) -> dict[str, Any]:
    """按联赛、盘口量级、方向类型、陷阱标签分桶。没有历史样本时不编回测数字。"""
    rows = [row for row in (records or []) if isinstance(row, dict)]
    if not rows:
        return {
            "available": False,
            "reason": "无历史样本",
            "buckets": {},
            "log_loss": None,
            "brier": None,
            "goals_mae": None,
            "trap_hit_rate": None,
            "false_kill_rate": None,
        }
    buckets: dict[str, dict[str, Any]] = {}

    def _slot(key: str) -> dict[str, Any]:
        if key not in buckets:
            buckets[key] = {
                "n": 0,
                "log_loss_sum": 0.0,
                "log_loss_n": 0,
                "brier_sum": 0.0,
                "brier_n": 0,
                "goals_abs_sum": 0.0,
                "goals_n": 0,
                "trap_hits": 0,
                "trap_flags": 0,
                "false_kills": 0,
                "refused": 0,
            }
        return buckets[key]

    totals = _slot("全部")
    for row in rows:
        league = _text(row.get("league")) or "联赛未标"
        bucket = _text(row.get("handicap_bucket")) or "盘口未分桶"
        direction = _text(row.get("direction_type")) or "方向未标"
        traps = row.get("trap_tags") or row.get("triggered_traps") or ["无陷阱"]
        if isinstance(traps, str):
            traps = [traps]
        keys = [
            f"联赛:{league}",
            f"盘口:{bucket}",
            f"方向:{direction}",
            *[f"陷阱:{_text(tag) or '无陷阱'}" for tag in traps],
            "全部",
        ]
        actual = _text(row.get("actual_score"))
        predicted = _text(row.get("predicted_score"))
        prob = row.get("predicted_prob")
        hit = bool(actual and predicted and actual == predicted)
        ll = log_loss(prob, hit) if actual and predicted else None
        br = brier_score(prob, hit) if actual and predicted else None
        expected = _num(row.get("expected_total"))
        actual_pair = _score_pair(actual)
        goals_err = None
        if expected is not None and actual_pair is not None:
            goals_err = abs(expected - (actual_pair[0] + actual_pair[1]))
        refused = str(row.get("regime") or "") == REGIME_REFUSE
        trap_flagged = bool(row.get("trap_flagged") or (traps and traps != ["无陷阱"]))
        trap_hit = bool(row.get("trap_hit"))
        false_kill = bool(refused and row.get("would_have_hit"))
        for key in keys:
            slot = _slot(key)
            slot["n"] += 1
            if ll is not None:
                slot["log_loss_sum"] += ll
                slot["log_loss_n"] += 1
            if br is not None:
                slot["brier_sum"] += br
                slot["brier_n"] += 1
            if goals_err is not None:
                slot["goals_abs_sum"] += goals_err
                slot["goals_n"] += 1
            if trap_flagged:
                slot["trap_flags"] += 1
                if trap_hit:
                    slot["trap_hits"] += 1
            if refused:
                slot["refused"] += 1
            if false_kill:
                slot["false_kills"] += 1

    summary = {}
    for key, slot in buckets.items():
        summary[key] = {
            "n": slot["n"],
            "log_loss": _safe_metric_div(slot["log_loss_sum"], slot["log_loss_n"]),
            "brier": _safe_metric_div(slot["brier_sum"], slot["brier_n"]),
            "goals_mae": _safe_metric_div(slot["goals_abs_sum"], slot["goals_n"]),
            "trap_hit_rate": _safe_metric_div(slot["trap_hits"], slot["trap_flags"]),
            "false_kill_rate": _safe_metric_div(slot["false_kills"], slot["refused"]),
        }
    all_slot = summary.get("全部") or {}
    return {
        "available": True,
        "reason": "",
        "buckets": summary,
        "log_loss": all_slot.get("log_loss"),
        "brier": all_slot.get("brier"),
        "goals_mae": all_slot.get("goals_mae"),
        "trap_hit_rate": all_slot.get("trap_hit_rate"),
        "false_kill_rate": all_slot.get("false_kill_rate"),
        "sample_n": totals["n"],
    }
