"""API-Football v3 覆盖校验、配额缓存与槽位快照采集。

先读联赛 coverage，不支持的盘口标 source_not_collected，不空耗配额重试。
低频元数据按小时或日级缓存；赛前按 T-24h / T-6h / T-1h / T-15m 落快照。
读剩余配额头做节流。10054 / 429 / 502 走抖动退避；成片失败挂降权。

解析层禁止把 null 写成 0.0，也禁止默认 1-0。缺核心胜平负且无波胆时
hold_missing。缺亚盘写「接口亚盘未取到」，is_proxy_bucket 保持假。

赔率快照喂给 build_full_label。积分、伤停、阵容、事件只作辅助或复盘，
不改盘口桶边界，不改静态赔率 tags 哈希。竞彩与外盘比价另表，不进三项研判。
密钥不进本模块、仓库、单文件、报告或日志。
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from datetime import UTC, datetime
from typing import Any, Callable

from handicap_bucket_tags import (
    MISSING_AH,
    MISSING_CS,
    MISSING_WDL,
    SOURCE_NOT_COLLECTED,
    build_full_label,
    full_label_as_dict,
    snapshot_hash,
)

SNAPSHOT_WINDOWS = (
    ("T-24h", 24 * 3600),
    ("T-6h", 6 * 3600),
    ("T-1h", 3600),
    ("T-15m", 15 * 60),
)
META_TTL_SECONDS = {
    "countries": 24 * 3600,
    "leagues": 24 * 3600,
    "teams": 24 * 3600,
    "standings": 6 * 3600,
}
QUOTA_RESERVE_DAY = 50
MINUTE_RESERVE = 2
SYSTEMIC_STREAK_LIMIT = 2
JITTER_RETRIES = 3

_META_CACHE: dict[str, tuple[float, Any]] = {}
_COVERAGE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_RATE_STATE: dict[str, Any] = {}
_SYSTEMIC_STREAK = 0
_RETRY_SLEEP_ENABLED = True


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(ts: datetime | None = None) -> str:
    stamp = ts or _now()
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _epoch(value: Any) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        number = float(value)
        return number / 1000.0 if number > 1e12 else number
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return _epoch(int(text))
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def parse_odd(raw: Any) -> float | None:
    """赔率必须是有限且大于 1 的数。null / 空 / 0 一律是没有，不写成 0.0。"""
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value) or value <= 1.0:
        return None
    return value


def parse_handicap(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value):
        return None
    return value


def parse_ft_score(home: Any, away: Any) -> str | None:
    """赛后比分两边都必须是非负整数。缺一边就留空，不默认 1-0，也不默认 0-0。"""
    try:
        if home is None or away is None or home == "" or away == "":
            return None
        home_goals = int(home)
        away_goals = int(away)
    except (TypeError, ValueError, OverflowError):
        return None
    if home_goals < 0 or away_goals < 0:
        return None
    return f"{home_goals}-{away_goals}"


def _header_map(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    items = headers.items() if hasattr(headers, "items") else []
    return {str(key).lower(): str(value) for key, value in items if value not in (None, "")}


def note_rate_headers(headers: Any) -> dict[str, Any]:
    mapped = _header_map(headers)
    day_rem = mapped.get("x-ratelimit-requests-remaining")
    day_limit = mapped.get("x-ratelimit-requests-limit")
    minute_rem = mapped.get("x-ratelimit-remaining")
    minute_limit = mapped.get("x-ratelimit-limit")
    try:
        if day_rem not in (None, ""):
            _RATE_STATE["remaining_day"] = int(day_rem)
        if day_limit not in (None, ""):
            _RATE_STATE["limit_day"] = int(day_limit)
        if minute_rem not in (None, ""):
            _RATE_STATE["remaining_minute"] = int(minute_rem)
        if minute_limit not in (None, ""):
            _RATE_STATE["limit_minute"] = int(minute_limit)
    except (TypeError, ValueError, OverflowError):
        pass
    return dict(_RATE_STATE)


def rate_remaining_day() -> int | None:
    value = _RATE_STATE.get("remaining_day")
    return int(value) if isinstance(value, int) else None


def should_throttle() -> str:
    day = _RATE_STATE.get("remaining_day")
    minute = _RATE_STATE.get("remaining_minute")
    if isinstance(day, int) and day <= QUOTA_RESERVE_DAY:
        return "quota_reserved"
    if isinstance(minute, int) and minute <= MINUTE_RESERVE:
        return "minute_reserved"
    return ""


def parse_league_coverage(payload: Any) -> dict[str, Any]:
    body = payload if isinstance(payload, dict) else {}
    response = body.get("response")
    row = response[0] if isinstance(response, list) and response else body
    if not isinstance(row, dict):
        row = {}
    league = row.get("league") if isinstance(row.get("league"), dict) else {}
    seasons = row.get("seasons") if isinstance(row.get("seasons"), list) else []
    season_row = seasons[0] if seasons and isinstance(seasons[0], dict) else {}
    coverage = season_row.get("coverage") if isinstance(season_row.get("coverage"), dict) else {}
    fixtures = coverage.get("fixtures") if isinstance(coverage.get("fixtures"), dict) else {}
    return {
        "league_id": str(league.get("id") or row.get("id") or ""),
        "season": str(season_row.get("year") or ""),
        "odds": bool(coverage.get("odds")),
        "predictions": bool(coverage.get("predictions")),
        "standings": bool(coverage.get("standings")),
        "injuries": bool(coverage.get("injuries")),
        "events": bool(fixtures.get("events")),
        "lineups": bool(fixtures.get("lineups")),
        "statistics": bool(fixtures.get("statistics_fixtures") or fixtures.get("statistics")),
        "raw": coverage,
    }


def coverage_supports(coverage: dict[str, Any] | None, market: str) -> bool | None:
    """True 支持，False 明确不支持，None 尚未读到覆盖，调用方不得据此空耗重试。"""
    if not isinstance(coverage, dict) or not coverage:
        return None
    if market in {"odds", "wdl", "ah", "ou", "goals", "cs", "7plus"}:
        if "odds" not in coverage:
            return None
        return bool(coverage.get("odds"))
    if market not in coverage:
        return None
    return bool(coverage.get(market))


def remember_coverage(league_id: Any, season: Any, coverage: dict[str, Any]) -> None:
    key = (str(league_id or ""), str(season or ""))
    _COVERAGE_CACHE[key] = dict(coverage)


def cached_coverage(league_id: Any, season: Any) -> dict[str, Any] | None:
    key = (str(league_id or ""), str(season or ""))
    got = _COVERAGE_CACHE.get(key)
    return dict(got) if isinstance(got, dict) else None


def due_snapshot_window(kickoff: Any, now: Any = None) -> str:
    kick = _epoch(kickoff)
    current = _epoch(now) if now is not None else _now().timestamp()
    if kick is None or current is None:
        return "adhoc"
    remain = kick - current
    if remain <= 0:
        return "post"
    chosen = "adhoc"
    for name, seconds in SNAPSHOT_WINDOWS:
        if remain <= seconds:
            chosen = name
    return chosen


def load_fixture_cs_snapshots(
    fixture_id: Any,
    db_path: str | None = None,
) -> list[dict[str, Any]]:
    """只读本场已落库的 API-Football 波胆快照。库不存在时不新建。"""
    fid = str(fixture_id or "").strip()
    if not fid:
        return []
    path = resolve_slot_db_path(db_path)
    if not os.path.isfile(path):
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT snapshot_id, fetched_at, window_tag, cs_json
            FROM raw_odds_snapshots
            WHERE fixture_id = ?
            ORDER BY fetched_at ASC, snapshot_id ASC
            """,
            (fid,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        raw = _load_json(row["cs_json"])
        cs: dict[str, float] = {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                odd = parse_odd(value)
                if odd is None:
                    continue
                label = str(key).replace("：", "-").replace(":", "-").strip()
                if label:
                    cs[label] = odd
        out.append({
            "snapshot_id": int(row["snapshot_id"]),
            "fetched_at": str(row["fetched_at"] or ""),
            "window_tag": str(row["window_tag"] or ""),
            "cs_odds": cs,
        })
    return out


def resolve_slot_db_path(db_path: str | None = None) -> str:
    if db_path:
        return os.path.abspath(os.path.expanduser(db_path))
    env_path = os.environ.get("FEATURE_DB_PATH") or os.environ.get("FEATURE_DB_FILE")
    if env_path:
        return os.path.abspath(os.path.expanduser(env_path))
    models = os.environ.get("MODELS_DIR") or os.environ.get("FLANALYZER_MODELS_DIR") or "models"
    return os.path.abspath(os.path.join(models, "data", "feature_store.db"))


def connect_slot_db(db_path: str | None = None) -> sqlite3.Connection:
    path = resolve_slot_db_path(db_path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    ensure_slot_tables(conn)
    return conn


def ensure_slot_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS raw_odds_snapshots (
            snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
            fixture_id TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            bookmaker_id TEXT,
            handicap REAL,
            ah_fav_odds REAL,
            ah_dog_odds REAL,
            odds_1x2_json TEXT,
            ou_25_over REAL,
            ou_35_under REAL,
            goals_json TEXT,
            cs_json TEXT,
            has_7plus INTEGER,
            rate_rem_day INTEGER,
            fetch_err_code TEXT,
            window_tag TEXT,
            source_not_collected INTEGER,
            UNIQUE(fixture_id, fetched_at, window_tag)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS match_feature_labels (
            fixture_id TEXT NOT NULL,
            snapshot_id INTEGER NOT NULL,
            bucket TEXT,
            fav_side TEXT,
            is_proxy_bucket INTEGER NOT NULL DEFAULT 0,
            label_text TEXT,
            core_scores_json TEXT,
            hedge_scores_json TEXT,
            tags_json TEXT,
            confidence_penalty REAL,
            action_tier TEXT,
            actual_ft_score TEXT,
            PRIMARY KEY (fixture_id, snapshot_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS jingcai_offshore_compare (
            fixture_id TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            jingcai_json TEXT,
            offshore_json TEXT,
            PRIMARY KEY (fixture_id, fetched_at)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_football_aux_snapshots (
            fixture_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            payload_json TEXT,
            PRIMARY KEY (fixture_id, kind)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS api_football_meta_cache (
            cache_key TEXT PRIMARY KEY,
            kind TEXT,
            fetched_at TEXT,
            payload_json TEXT
        )
        """
    )
    conn.commit()


def _json_or_none(value: Any) -> str | None:
    if value in (None, "", {}, []):
        return None
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load_json(text: Any) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def snapshot_from_markets(
    *,
    fixture_id: str,
    markets: dict[str, Any] | None,
    bookmaker_id: Any = "",
    fetched_at: str | None = None,
    rate_rem_day: int | None = None,
    fetch_err_code: str = "",
    window_tag: str = "adhoc",
    source_not_collected: bool = False,
) -> dict[str, Any]:
    block = markets if isinstance(markets, dict) else {}
    wdl = block.get("match_winner") if isinstance(block.get("match_winner"), dict) else {}
    home = parse_odd(wdl.get("Home"))
    draw = parse_odd(wdl.get("Draw"))
    away = parse_odd(wdl.get("Away"))
    odds_1x2 = {"Home": home, "Draw": draw, "Away": away} if None not in (home, draw, away) else None
    ah_line = parse_handicap(block.get("asian_handicap"))
    ah_odds = block.get("asian_handicap_odds") if isinstance(block.get("asian_handicap_odds"), dict) else {}
    ah_home = parse_odd(ah_odds.get("home"))
    ah_away = parse_odd(ah_odds.get("away"))
    fav = dog = None
    if ah_line is not None and ah_home is not None and ah_away is not None:
        if ah_line > 0:
            fav, dog = ah_away, ah_home
        else:
            fav, dog = ah_home, ah_away
    goals_raw = block.get("total_goals") if isinstance(block.get("total_goals"), dict) else {}
    goals: dict[str, float] = {}
    has_7 = False
    for key, value in goals_raw.items():
        odd = parse_odd(value)
        if odd is None:
            continue
        text = str(key)
        if text in {"7+", "7球", "7", "more 7"} or text.startswith("7"):
            has_7 = True
            goals["7+"] = odd
            continue
        goals[text] = odd
    cs_raw = block.get("correct_score") if isinstance(block.get("correct_score"), dict) else {}
    cs: dict[str, float] = {}
    for key, value in cs_raw.items():
        odd = parse_odd(value)
        if odd is None:
            continue
        label = str(key).replace(":", "-")
        cs[label] = odd
    missing_core = odds_1x2 is None and not cs
    collected = bool(source_not_collected or missing_core or (not block))
    return {
        "fixture_id": str(fixture_id),
        "fetched_at": fetched_at or _iso(),
        "bookmaker_id": str(bookmaker_id or block.get("bookmaker") or ""),
        "handicap": ah_line,
        "ah_fav_odds": fav,
        "ah_dog_odds": dog,
        "odds_1x2_json": odds_1x2,
        "ou_25_over": parse_odd(block.get("ou_25_over")),
        "ou_35_under": parse_odd(block.get("ou_35_under")),
        "goals_json": goals or None,
        "cs_json": cs or None,
        "has_7plus": has_7,
        "rate_rem_day": rate_rem_day if rate_rem_day is not None else rate_remaining_day(),
        "fetch_err_code": str(fetch_err_code or ""),
        "window_tag": window_tag or "adhoc",
        "source_not_collected": collected and not (odds_1x2 or cs or ah_line is not None),
    }


def persist_raw_snapshot(row: dict[str, Any], conn: sqlite3.Connection | None = None) -> int:
    own = conn is None
    db = conn or connect_slot_db()
    try:
        cur = db.execute(
            """
            INSERT INTO raw_odds_snapshots (
                fixture_id, fetched_at, bookmaker_id, handicap, ah_fav_odds, ah_dog_odds,
                odds_1x2_json, ou_25_over, ou_35_under, goals_json, cs_json, has_7plus,
                rate_rem_day, fetch_err_code, window_tag, source_not_collected
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["fixture_id"],
                row["fetched_at"],
                row.get("bookmaker_id") or "",
                row.get("handicap"),
                row.get("ah_fav_odds"),
                row.get("ah_dog_odds"),
                _json_or_none(row.get("odds_1x2_json")),
                row.get("ou_25_over"),
                row.get("ou_35_under"),
                _json_or_none(row.get("goals_json")),
                _json_or_none(row.get("cs_json")),
                1 if row.get("has_7plus") else 0,
                row.get("rate_rem_day"),
                row.get("fetch_err_code") or "",
                row.get("window_tag") or "adhoc",
                1 if row.get("source_not_collected") else 0,
            ),
        )
        db.commit()
        return int(cur.lastrowid)
    finally:
        if own:
            db.close()


def _goal_odds_map(goals: Any) -> dict[int, float] | None:
    raw = goals if isinstance(goals, dict) else {}
    out: dict[int, float] = {}
    for key, value in raw.items():
        odd = parse_odd(value)
        if odd is None:
            continue
        text = str(key).replace("球", "")
        if text in {"7+", "7"}:
            continue
        if text.isdigit():
            number = int(text)
            if 0 <= number <= 6:
                out[number] = odd
    return out or None


def label_inputs_from_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    wdl = row.get("odds_1x2_json")
    if isinstance(wdl, str):
        wdl = _load_json(wdl)
    odds_1x2 = None
    if isinstance(wdl, dict):
        home, draw, away = parse_odd(wdl.get("Home")), parse_odd(wdl.get("Draw")), parse_odd(wdl.get("Away"))
        if None not in (home, draw, away):
            odds_1x2 = (home, draw, away)
    fav = parse_odd(row.get("ah_fav_odds"))
    dog = parse_odd(row.get("ah_dog_odds"))
    fav_side_odds = (fav, dog) if fav is not None and dog is not None else None
    cs = row.get("cs_json")
    if isinstance(cs, str):
        cs = _load_json(cs)
    cs_odds = None
    if isinstance(cs, dict):
        parsed = {str(k).replace(":", "-"): parse_odd(v) for k, v in cs.items()}
        cs_odds = {k: v for k, v in parsed.items() if v is not None} or None
    goals = row.get("goals_json")
    if isinstance(goals, str):
        goals = _load_json(goals)
    err = str(row.get("fetch_err_code") or "")
    clustered = err in {"net_winerror_10054", "quota_exhausted", "http_502", "http_503", "systemic"}
    return {
        "handicap": parse_handicap(row.get("handicap")),
        "fav_side_odds": fav_side_odds,
        "odds_1x2": odds_1x2,
        "ou_25_over": parse_odd(row.get("ou_25_over")),
        "ou_35_under": parse_odd(row.get("ou_35_under")),
        "goal_odds": _goal_odds_map(goals),
        "cs_odds": cs_odds,
        "has_7_plus_market": bool(row.get("has_7plus")),
        "fetch_error_10054": clustered or err == "net_winerror_10054",
        "source_not_collected": bool(row.get("source_not_collected")),
    }


def odds_tags_hash(row: dict[str, Any]) -> str:
    inputs = label_inputs_from_snapshot(row)
    return snapshot_hash({
        "handicap": inputs["handicap"],
        "fav_side_odds": list(inputs["fav_side_odds"]) if inputs["fav_side_odds"] else None,
        "odds_1x2": list(inputs["odds_1x2"]) if inputs["odds_1x2"] else None,
        "ou_25_over": inputs["ou_25_over"],
        "ou_35_under": inputs["ou_35_under"],
        "goal_odds": {str(k): v for k, v in (inputs["goal_odds"] or {}).items()},
        "cs_odds": dict(inputs["cs_odds"] or {}),
        "has_7_plus_market": inputs["has_7_plus_market"],
        "fetch_error_10054": inputs["fetch_error_10054"],
    })


def build_label_from_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    inputs = label_inputs_from_snapshot(row)
    result = build_full_label(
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
    pack = full_label_as_dict(result)
    pack["is_proxy_bucket"] = False
    if inputs["handicap"] is None:
        pack["missing_reasons"] = list(dict.fromkeys([*(pack.get("missing_reasons") or []), MISSING_AH]))
    if inputs["odds_1x2"] is None:
        pack["missing_reasons"] = list(dict.fromkeys([*(pack.get("missing_reasons") or []), MISSING_WDL]))
    if not inputs["cs_odds"]:
        pack["missing_reasons"] = list(dict.fromkeys([*(pack.get("missing_reasons") or []), MISSING_CS]))
    pack["snapshot_hash"] = odds_tags_hash(row)
    return pack


def persist_feature_label(
    *,
    fixture_id: str,
    snapshot_id: int,
    pack: dict[str, Any],
    actual_ft_score: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> None:
    own = conn is None
    db = conn or connect_slot_db()
    try:
        db.execute(
            """
            INSERT INTO match_feature_labels (
                fixture_id, snapshot_id, bucket, fav_side, is_proxy_bucket, label_text,
                core_scores_json, hedge_scores_json, tags_json, confidence_penalty,
                action_tier, actual_ft_score
            ) VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fixture_id, snapshot_id) DO UPDATE SET
                bucket=excluded.bucket,
                fav_side=excluded.fav_side,
                is_proxy_bucket=0,
                label_text=excluded.label_text,
                core_scores_json=excluded.core_scores_json,
                hedge_scores_json=excluded.hedge_scores_json,
                tags_json=excluded.tags_json,
                confidence_penalty=excluded.confidence_penalty,
                action_tier=excluded.action_tier,
                actual_ft_score=COALESCE(excluded.actual_ft_score, match_feature_labels.actual_ft_score)
            """,
            (
                str(fixture_id),
                int(snapshot_id),
                pack.get("bucket") or "",
                pack.get("fav_side") or "",
                pack.get("label_text_cn") or pack.get("label_text") or "",
                _json_or_none(pack.get("core_scores") or []),
                _json_or_none(pack.get("hedge_scores") or []),
                _json_or_none(pack.get("tags") or []),
                pack.get("confidence_penalty"),
                pack.get("action_tier") or "",
                actual_ft_score,
            ),
        )
        db.commit()
    finally:
        if own:
            db.close()


def backfill_actual_ft_score(
    fixture_id: str,
    home: Any,
    away: Any,
    conn: sqlite3.Connection | None = None,
) -> str | None:
    score = parse_ft_score(home, away)
    if score is None:
        return None
    own = conn is None
    db = conn or connect_slot_db()
    try:
        db.execute(
            "UPDATE match_feature_labels SET actual_ft_score=? WHERE fixture_id=?",
            (score, str(fixture_id)),
        )
        db.commit()
        return score
    finally:
        if own:
            db.close()


def persist_aux_snapshot(
    fixture_id: str,
    kind: str,
    payload: Any,
    conn: sqlite3.Connection | None = None,
) -> None:
    own = conn is None
    db = conn or connect_slot_db()
    try:
        db.execute(
            """
            INSERT INTO api_football_aux_snapshots (fixture_id, kind, fetched_at, payload_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(fixture_id, kind) DO UPDATE SET
                fetched_at=excluded.fetched_at,
                payload_json=excluded.payload_json
            """,
            (str(fixture_id), str(kind), _iso(), _json_or_none(payload) or "{}"),
        )
        db.commit()
    finally:
        if own:
            db.close()


def persist_jingcai_offshore_compare(
    fixture_id: str,
    jingcai: Any,
    offshore: Any,
    conn: sqlite3.Connection | None = None,
) -> None:
    """竞彩与外盘比价另表。调用方不得把这里的数字写进胜平负、亚盘、大小球研判。"""
    own = conn is None
    db = conn or connect_slot_db()
    try:
        db.execute(
            """
            INSERT INTO jingcai_offshore_compare (fixture_id, fetched_at, jingcai_json, offshore_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(fixture_id, fetched_at) DO UPDATE SET
                jingcai_json=excluded.jingcai_json,
                offshore_json=excluded.offshore_json
            """,
            (str(fixture_id), _iso(), _json_or_none(jingcai) or "{}", _json_or_none(offshore) or "{}"),
        )
        db.commit()
    finally:
        if own:
            db.close()


def aux_review_notes(aux: dict[str, Any] | None) -> list[str]:
    """积分、伤停、阵容、事件只出复盘提示，不改盘口桶。"""
    notes: list[str] = []
    block = aux if isinstance(aux, dict) else {}
    injuries = block.get("injuries")
    if isinstance(injuries, list) and injuries:
        notes.append("缺阵触发复核提示")
    events = block.get("events")
    if isinstance(events, list) and events:
        notes.append("赛后事件只作复盘")
    if block.get("standings"):
        notes.append("积分只作辅助特征")
    if block.get("lineups"):
        notes.append("阵容只作辅助特征")
    return notes


def ingest_odds_pack(
    *,
    fixture_id: str,
    pack: dict[str, Any] | None,
    kickoff: Any = None,
    now: Any = None,
    conn: sqlite3.Connection | None = None,
    aux: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = pack if isinstance(pack, dict) else {}
    markets = payload.get("markets") if isinstance(payload.get("markets"), dict) else payload
    window = due_snapshot_window(kickoff, now)
    row = snapshot_from_markets(
        fixture_id=str(fixture_id),
        markets=markets if isinstance(markets, dict) else {},
        bookmaker_id=payload.get("bookmaker") or (markets or {}).get("bookmaker"),
        rate_rem_day=rate_remaining_day(),
        fetch_err_code=str(payload.get("reason") or payload.get("fetch_err_code") or ""),
        window_tag=window,
        source_not_collected=bool(payload.get("source_not_collected") or (markets or {}).get("source_not_collected")),
    )
    if payload.get("fetch_error_10054") or payload.get("systemic_failure"):
        row["fetch_err_code"] = row.get("fetch_err_code") or "net_winerror_10054"
    own = conn is None
    db = conn or connect_slot_db()
    try:
        snapshot_id = persist_raw_snapshot(row, db)
        label = build_label_from_snapshot(row)
        persist_feature_label(fixture_id=str(fixture_id), snapshot_id=snapshot_id, pack=label, conn=db)
        notes = aux_review_notes(aux)
        if aux:
            for kind, body in aux.items():
                persist_aux_snapshot(str(fixture_id), str(kind), body, db)
        return {
            "snapshot_id": snapshot_id,
            "snapshot": row,
            "label": label,
            "aux_notes": notes,
            "window_tag": window,
            "is_proxy_bucket": False,
        }
    finally:
        if own:
            db.close()


def _cache_get(kind: str, key: str, now_ts: float) -> Any:
    slot = _META_CACHE.get(f"{kind}:{key}")
    if not slot:
        return None
    stored_at, payload = slot
    ttl = META_TTL_SECONDS.get(kind, 3600)
    if now_ts - stored_at > ttl:
        return None
    return payload


def _cache_put(kind: str, key: str, payload: Any, now_ts: float) -> None:
    _META_CACHE[f"{kind}:{key}"] = (now_ts, payload)


def fetch_cached_meta(
    kind: str,
    key: str,
    loader: Callable[[], Any],
    now_ts: float | None = None,
) -> Any:
    stamp = now_ts if now_ts is not None else _now().timestamp()
    cached = _cache_get(kind, key, stamp)
    if cached is not None:
        return cached
    payload = loader()
    _cache_put(kind, key, payload, stamp)
    return payload


def load_league_coverage(
    league_id: Any,
    season: Any,
    fetch: Callable[..., Any] | None,
    *,
    base_url: str,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    cached = cached_coverage(league_id, season)
    if cached is not None:
        return cached
    if not callable(fetch) or league_id in (None, ""):
        return {}

    def _load() -> dict[str, Any]:
        throttle = should_throttle()
        if throttle:
            return {}
        resp = fetch(
            f"{base_url.rstrip('/')}/leagues",
            headers=headers or {},
            timeout=15,
            params={"id": league_id, "season": season} if season not in (None, "") else {"id": league_id},
        )
        note_rate_headers(getattr(resp, "headers", None))
        try:
            body = resp.json() if resp is not None else {}
        except (ValueError, TypeError, AttributeError):
            body = {}
        return parse_league_coverage(body)

    coverage = fetch_cached_meta("leagues", f"{league_id}:{season}", _load)
    if coverage:
        remember_coverage(league_id, season, coverage)
    return coverage if isinstance(coverage, dict) else {}


def skip_unsupported_market(coverage: dict[str, Any] | None, market: str) -> dict[str, Any] | None:
    supported = coverage_supports(coverage, market)
    if supported is False:
        return {
            "available": False,
            "reason": SOURCE_NOT_COLLECTED,
            "source_not_collected": True,
            "market": market,
            "retry": False,
        }
    return None


def collect_batch(
    fixtures: list[dict[str, Any]],
    *,
    fetch_odds: Callable[[str], dict[str, Any]],
    fetch_coverage: Callable[[Any, Any], dict[str, Any]] | None = None,
    now: Any = None,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """批量采集：先覆盖，再按窗口抓赔率，最后打标。不支持的盘口不重试。"""
    own = conn is None
    db = conn or connect_slot_db()
    results: list[dict[str, Any]] = []
    try:
        for item in fixtures:
            fixture_id = str(item.get("fixture_id") or "").strip()
            if not fixture_id:
                continue
            coverage = item.get("coverage") if isinstance(item.get("coverage"), dict) else None
            if coverage is None and callable(fetch_coverage):
                coverage = fetch_coverage(item.get("league_id"), item.get("season"))
            skipped = skip_unsupported_market(coverage, "odds")
            if skipped:
                pack = {
                    "available": False,
                    "reason": SOURCE_NOT_COLLECTED,
                    "source_not_collected": True,
                    "markets": {},
                }
            else:
                throttle = should_throttle()
                if throttle:
                    pack = {
                        "available": False,
                        "reason": throttle,
                        "source_not_collected": True,
                        "markets": {},
                    }
                else:
                    pack = fetch_odds(fixture_id)
            ingested = ingest_odds_pack(
                fixture_id=fixture_id,
                pack=pack,
                kickoff=item.get("kickoff"),
                now=now,
                conn=db,
                aux=item.get("aux") if isinstance(item.get("aux"), dict) else None,
            )
            ingested["fixture_id"] = fixture_id
            ingested["skipped_unsupported"] = bool(skipped)
            results.append(ingested)
        return results
    finally:
        if own:
            db.close()


def reset_runtime_state() -> None:
    global _SYSTEMIC_STREAK
    _META_CACHE.clear()
    _COVERAGE_CACHE.clear()
    _RATE_STATE.clear()
    _SYSTEMIC_STREAK = 0
