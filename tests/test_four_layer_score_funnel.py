"""先过滤再四层加权：硬过滤、回捞、分项、缺口、陷阱与回测两列。"""
from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

funnel = importlib.import_module("four_layer_score_funnel")
recognizer = importlib.import_module("system_recognizer")
risk = importlib.import_module("risk_control")
pipe = importlib.import_module("blade_deepseek_pipeline")
review = importlib.import_module("daily_dejuice_review")
dejuice = importlib.import_module("hot_short_dejuice")


def _store_snapshots(tmp_path, monkeypatch, fixture_id, snaps) -> None:
    slot = importlib.import_module("api_football_slot_pipeline")
    db = tmp_path / "feature_store.db"
    monkeypatch.setenv("FEATURE_DB_PATH", str(db))
    conn = slot.connect_slot_db(str(db))
    try:
        for window, fetched_at, cs in snaps:
            slot.persist_raw_snapshot({
                "fixture_id": fixture_id,
                "fetched_at": fetched_at,
                "window_tag": window,
                "cs_json": cs,
            }, conn)
    finally:
        conn.close()


def _rows():
    return [
        {"score": "1-0", "market_odds": 6.2, "jc_odds": 5.8, "in_short": True},
        {"score": "2-0", "market_odds": 6.9, "jc_odds": 6.6, "in_short": True},
        {"score": "2-1", "market_odds": 6.8, "jc_odds": 6.4, "in_short": True},
        {"score": "3-1", "market_odds": 11.0, "jc_odds": 10.2, "in_short": True},
        {"score": "3-0", "market_odds": 12.5, "jc_odds": 12.0},
        {"score": "4-0", "market_odds": 21.0, "jc_odds": 19.0},
        {"score": "0-0", "market_odds": 9.5, "jc_odds": 9.8},
        {"score": "1-1", "market_odds": 7.1, "jc_odds": 7.4},
        {"score": "0-1", "market_odds": 13.0, "jc_odds": 12.2},
        {"score": "0-2", "market_odds": 16.0, "jc_odds": 15.0},
    ]


def _base(**extra):
    payload = {
        "entries": _rows(),
        "api_dir": "W",
        "ah_line": -0.50,
        "ou_line": 2.5,
        "ou_over": 1.85,
        "ou_under": 2.05,
        "total_goals": {"0球": 8.4, "1球": 4.2, "2球": 3.6, "3球": 3.8, "4球": 6.1},
    }
    payload.update(extra)
    return payload


def _select(**extra):
    data = _base(**extra)
    entries = data.pop("entries")
    return funnel.select_core_scores(entries, **data)


def _by_score(result, score):
    for item in result["ranked"]:
        if item["score"] == score:
            return item
    raise AssertionError(score)


def test_01_live_odds_above_50_are_dropped() -> None:
    rows = _rows() + [{"score": "4-2", "market_odds": 50.01, "jc_odds": 40.0}]
    result = _select(entries=rows)
    assert "4-2" in result["filtered_gt50"]
    assert "4-2" not in result["candidate_scores"]
    assert result["primary_score"] != "4-2"


def test_02_crossed_50_rescues_2_5() -> None:
    rows = _rows() + [{
        "score": "2-5", "market_odds": 48.0, "jc_odds": 44.0, "early_odds": 62.0,
    }]
    result = _select(entries=rows)
    assert funnel.crossed_50(62.0, 48.0)
    assert "2-5" in result["rescued"]
    assert "2-5" not in result["filtered_gt50"]
    assert "2-5" in result["candidate_scores"]


def test_03_drop_below_15_percent_is_not_rescued() -> None:
    rows = _rows() + [{
        "score": "2-5", "market_odds": 48.0, "jc_odds": 44.0, "early_odds": 55.0,
    }]
    drop = (55.0 - 48.0) / 55.0
    assert drop < 0.15
    assert not funnel.crossed_50(55.0, 48.0)
    result = _select(entries=rows)
    assert "2-5" not in result["rescued"]
    assert "2-5" in result["candidate_scores"]


def test_04_empty_pool_falls_back_to_all() -> None:
    rows = [
        {"score": "1-0", "market_odds": 61.0, "jc_odds": 55.0},
        {"score": "2-0", "market_odds": 72.0, "jc_odds": 66.0},
        {"score": "2-1", "market_odds": 80.0, "jc_odds": 70.0},
    ]
    result = _select(entries=rows)
    assert result["fallback_all_filtered"] is True
    assert result["primary_score"]
    assert result["secondary_score"]
    assert set(result["candidate_scores"]) == {"1-0", "2-0", "2-1"}
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "全池筛空" in text


def test_05_min_market_is_computed_after_the_filter() -> None:
    rows = _rows() + [{"score": "5-0", "market_odds": 4.10, "jc_odds": 4.00}]
    # 4.10 若保留会成为最低市均；先把它抬到 50 以上再确认最低市均仍来自过滤后的池。
    rows[-1]["market_odds"] = 51.0
    result = _select(entries=rows)
    assert "5-0" in result["filtered_gt50"]
    kept_min = min(row["market_odds"] for row in _rows())
    assert result["min_market_odds"] == kept_min
    assert result["min_market_odds"] != 51.0


def test_06_layer_components_follow_the_weights() -> None:
    result = _select()
    item = result["ranked"][0]
    expected = (
        0.30 * item["l1"] + 0.25 * item["l2"] + 0.25 * item["l3"] + 0.20 * item["l4"]
    )
    if item["hot_not_short"]:
        expected = max(0.0, expected - 0.15)
    assert item["total"] == expected
    assert result["weights"] == {"l1": 0.30, "l2": 0.25, "l3": 0.25, "l4": 0.20}


def test_07_hot_but_not_short_loses_015() -> None:
    plain = [
        {"score": "1-0", "market_odds": 8.0, "jc_odds": 5.0},
        {"score": "2-0", "market_odds": 5.0, "jc_odds": 8.0},
    ]
    result = _select(entries=plain, total_goals={"1球": 3.5, "2球": 3.5})
    cold = _by_score(result, "1-0")
    hot = _by_score(result, "2-0")
    assert hot["hot_not_short"] is True
    assert cold["hot_not_short"] is False
    raw_hot = 0.30 * hot["l1"] + 0.25 * hot["l2"] + 0.25 * hot["l3"] + 0.20 * hot["l4"]
    assert hot["total"] == max(0.0, raw_hot - 0.15)
    assert result["primary_score"] == "1-0"


def test_08_equal_totals_sort_by_lower_market_odds() -> None:
    # 两比分池会互相改标签。加平价填充项，让 1-0 保持中性、2-0 可以单独落成市短。
    fillers = [
        {"score": "0-0", "market_odds": 9.0, "jc_odds": 9.0},
        {"score": "1-1", "market_odds": 7.5, "jc_odds": 7.5},
        {"score": "2-1", "market_odds": 8.8, "jc_odds": 8.8},
        {"score": "0-1", "market_odds": 11.0, "jc_odds": 11.0},
    ]
    left = {"score": "1-0", "market_odds": 8.0, "jc_odds": 8.0}
    goals = {"1球": 3.4, "2球": 3.4}

    def _probe(jc_odds: float):
        trial = {"score": "2-0", "market_odds": 8.4, "jc_odds": jc_odds}
        return _select(entries=[left, trial, *fillers], total_goals=goals)

    # 竞彩越低，2-0 的折价越高。在市短区间里二分，再用相邻浮点对齐未舍入原值。
    low, high = 8.4 * (1.0 - 0.34), 8.4 * (1.0 - 0.12)
    for _ in range(80):
        mid = (low + high) / 2.0
        probe = _probe(mid)
        a = _by_score(probe, "1-0")
        b = _by_score(probe, "2-0")
        if b["total"] < a["total"]:
            high = mid
        else:
            low = mid
    chosen = None
    probe_jc = low
    for _ in range(8):
        for candidate in (probe_jc, math.nextafter(probe_jc, 0.0), math.nextafter(probe_jc, 20.0)):
            probe = _probe(candidate)
            a = _by_score(probe, "1-0")
            b = _by_score(probe, "2-0")
            if a["total"] == b["total"] and b["in_short"] and not a["in_hot"]:
                chosen = candidate
                break
        if chosen is not None:
            break
        probe = _probe(probe_jc)
        a = _by_score(probe, "1-0")
        b = _by_score(probe, "2-0")
        probe_jc = math.nextafter(probe_jc, 0.0 if b["total"] < a["total"] else 20.0)
    assert chosen is not None
    probe = _probe(chosen)
    a = _by_score(probe, "1-0")
    b = _by_score(probe, "2-0")
    assert a["total"] == b["total"]
    assert a["market_odds"] < b["market_odds"]
    assert probe["primary_score"] == "1-0"
    assert probe["secondary_score"] == "2-0"


def test_09_missing_asian_handicap_is_disclosed() -> None:
    result = _select(ah_line=None)
    assert result["primary_score"] is None
    assert result["secondary_score"] is None
    assert "接口亚盘未取到" in result["gaps"]
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "接口亚盘未取到" in text
    assert "首选比分 —" in text


def test_10_missing_total_goals_uses_030_and_does_not_call_it_odds() -> None:
    result = _select(total_goals={})
    assert "接口总进球未取到" in result["gaps"]
    assert result["primary_score"]
    item = result["ranked"][0]
    assert item["l2"] == 0.30
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "接口总进球未取到" in text
    assert "不把缺测值写成实测赔率" in text
    assert "总进球赔率 0.30" not in text
    assert "实测赔率 0.30" not in text


def test_11_missing_early_odds_cannot_rescue() -> None:
    rows = _rows() + [{"score": "3-3", "market_odds": 66.0, "jc_odds": 60.0}]
    result = _select(entries=rows)
    assert "3-3" in result["filtered_gt50"]
    assert "3-3" not in result["rescued"]
    assert not funnel.crossed_50(None, 66.0)
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "早盘市均未取到" in text


def test_12_trap_risk_adds_draw_hedge() -> None:
    rows = [
        {"score": "1-1", "market_odds": 7.0, "jc_odds": 7.0},
        {"score": "1-0", "market_odds": 7.0, "jc_odds": 7.0},
    ]
    calm = _select(entries=rows, ah_line=0.0, trap_risk=0.10, total_goals={"1球": 3.5, "2球": 3.5})
    hedged = _select(entries=rows, ah_line=0.0, trap_risk=0.40, total_goals={"1球": 3.5, "2球": 3.5})
    assert _by_score(calm, "1-1")["l1"] == 1.0
    assert _by_score(hedged, "1-1")["l1"] == 1.0
    edge = _select(
        entries=[{"score": "1-0", "market_odds": 7.0, "jc_odds": 7.0},
                 {"score": "0-0", "market_odds": 8.0, "jc_odds": 8.0}],
        ah_line=-0.50,
        trap_risk=0.40,
        total_goals={"0球": 4.0, "1球": 3.5},
    )
    # 盘口 -0.50 时平局净胜球是边界 0.55，陷阱风险再加 0.25。
    assert _by_score(edge, "0-0")["l1"] == 0.80


def test_13_top_two_rescue_is_marked_in_chinese() -> None:
    rows = [
        {"score": "2-5", "market_odds": 12.0, "jc_odds": 7.0, "early_odds": 60.0, "in_short": True},
        {"score": "1-4", "market_odds": 13.0, "jc_odds": 12.0, "early_odds": 18.0},
        {"score": "0-3", "market_odds": 14.0, "jc_odds": 13.5},
    ]
    result = _select(
        entries=rows,
        api_dir="L",
        ah_line=1.25,
        total_goals={"6球": 4.0, "5球": 3.2, "3球": 5.5},
    )
    assert "2-5" in result["rescued"]
    assert result["primary_score"] == "2-5" or result["secondary_score"] == "2-5"
    assert "2-5" in result["rescued_picks"]
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "跨线回捞" in text
    assert "2-5" in text
    assert "首选比分" in text


def test_14_backtest_keeps_two_columns() -> None:
    dropped = _select(entries=_rows() + [{"score": "4-3", "market_odds": 58.0, "jc_odds": 50.0}])
    filtered = funnel.backtest_columns("4-3", dropped)
    assert filtered == {"filtered_gt50_hit": True, "rescued_hit": False}
    rescued = _select(
        entries=[
            {"score": "2-5", "market_odds": 8.0, "jc_odds": 7.2, "early_odds": 64.0, "delta_p": -0.01},
            {"score": "1-4", "market_odds": 14.0, "jc_odds": 13.5, "delta_p": 0.0},
            {"score": "0-3", "market_odds": 16.0, "jc_odds": 15.5, "delta_p": 0.0},
        ],
        api_dir="L",
        ah_line=1.25,
        total_goals={"7球": 3.1, "5球": 3.3, "3球": 4.2},
    )
    assert rescued["primary_score"] == "2-5" or rescued["secondary_score"] == "2-5"
    hit = funnel.backtest_columns("2-5", rescued)
    assert hit["rescued_hit"] is True
    assert hit["filtered_gt50_hit"] is False
    reviewed = review.review_single_settled_match(
        review.SettledMatchReviewInput(
            "R1", "回测", "2-5",
            [dejuice.RawScoreOdds("2-5", 11.0, 10.0), dejuice.RawScoreOdds("1-3", 12.0, 11.5)],
            pred_primary=rescued["primary_score"],
            pred_secondary=rescued["secondary_score"],
            funnel_result=rescued,
        ),
        dejuice.HotShortDejuiceClassifier(),
    )
    assert reviewed["rescued_hit"] is True
    assert reviewed["filtered_gt50_hit"] is False


def test_15_live_odds_of_exactly_50_stay() -> None:
    rows = _rows() + [{"score": "3-2", "market_odds": 50.0, "jc_odds": 40.0}]
    result = _select(entries=rows)
    assert "3-2" not in result["filtered_gt50"]
    assert "3-2" in result["candidate_scores"]


def test_16_drop_of_exactly_15_percent_is_rescued() -> None:
    early = 60.0
    live = 51.0
    assert (early - live) / early == 0.15
    # 临场仍高于 50，不能回捞。
    assert not funnel.crossed_50(early, live)
    live_ok = 50.0
    assert (early - live_ok) / early > 0.15
    rows = _rows() + [{"score": "2-4", "market_odds": 50.0, "jc_odds": 42.0, "early_odds": 60.0}]
    result = _select(entries=rows)
    assert "2-4" in result["rescued"]


def test_17_early_odds_are_not_invented_from_jingcai() -> None:
    rows = _rows() + [{"score": "4-1", "market_odds": 55.0, "jc_odds": 20.0}]
    result = _select(entries=rows)
    assert "4-1" in result["filtered_gt50"]
    assert "4-1" not in result["rescued"]


def test_18_goals_above_six_use_the_six_goal_bucket() -> None:
    valley = funnel.goal_valley({"2球": 3.2, "6球": 4.0, "7+": 9.5})
    assert valley["quoted"][6] == 4.0
    assert valley["quoted"][7] == 9.5
    result = _select(
        entries=[
            {"score": "3-3", "market_odds": 16.0, "jc_odds": 15.0},
            {"score": "4-3", "market_odds": 18.0, "jc_odds": 17.0},
            {"score": "2-0", "market_odds": 8.0, "jc_odds": 7.5},
        ],
        total_goals={"2球": 3.2, "6球": 4.0, "7+": 9.5},
    )
    assert _by_score(result, "3-3")["l2"] == 3.2 / 4.0
    assert _by_score(result, "4-3")["l2"] == 3.2 / 9.5


def test_19_missing_ou_does_not_use_total_goals() -> None:
    result = _select(ou_over=None, ou_under=None)
    assert result["primary_score"] is None
    assert "接口大小球未取到" in result["gaps"]


def test_20_trap_hold_emits_no_precise_scores() -> None:
    result = _select(trap_hold=True)
    assert result["status"] == "trap_hold"
    assert result["primary_score"] is None
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "陷阱门控触发，不出精确比分" in text


def test_21_l1_mapping_core_edge_and_other() -> None:
    assert funnel.ah_margin_sets(-1.75) == ({2, 3}, {1, 4})
    assert funnel.ah_margin_sets(-1.0) == ({1, 2}, {0, 3})
    assert funnel.ah_margin_sets(-0.25) == ({1}, {0, 2})
    assert funnel.ah_margin_sets(0.0) == ({0}, {1, -1})
    assert funnel.ah_margin_sets(0.75) == ({-1}, {0, -2})
    assert funnel.ah_margin_sets(1.0) == ({-2, -3}, {-1, -4})
    deep = _select(ah_line=-1.25)
    assert _by_score(deep, "2-0")["l1"] == 1.0
    assert _by_score(deep, "1-0")["l1"] == 1.0
    assert _by_score(deep, "3-0")["l1"] == 0.55
    half = _select(ah_line=-0.50)
    assert _by_score(half, "1-0")["l1"] == 1.0
    assert _by_score(half, "2-0")["l1"] == 0.55
    assert _by_score(half, "0-1")["l1"] == 0.10


def test_22_l2_valley_tight_second_and_ratio() -> None:
    valley = funnel.goal_valley({"1球": 5.0, "2球": 3.30, "3球": 3.40, "4球": 6.60})
    assert valley["valley"] == 2
    assert valley["second"] == 3
    assert valley["tight"] is True
    result = _select(total_goals={"1球": 5.0, "2球": 3.30, "3球": 3.40, "4球": 6.60})
    assert _by_score(result, "2-0")["l2"] == 1.0
    assert _by_score(result, "2-1")["l2"] == 0.85
    assert _by_score(result, "1-0")["l2"] == 3.30 / 5.0
    wide = funnel.goal_valley({"2球": 3.0, "3球": 3.30})
    assert wide["tight"] is False


def test_23_l3_is_min_over_market() -> None:
    result = _select()
    item = _by_score(result, "2-0")
    assert item["l3"] == result["min_market_odds"] / 6.9


def test_24_l4_short_plus_discount_caps_at_035() -> None:
    rows = [
        {"score": "1-0", "market_odds": 10.0, "jc_odds": 5.0, "delta_p": -0.01},
        {"score": "2-0", "market_odds": 10.0, "jc_odds": 10.0, "delta_p": 0.0},
    ]
    result = _select(entries=rows, total_goals={"1球": 3.5, "2球": 3.5})
    short = _by_score(result, "1-0")
    assert short["l4"] == 0.65 + 0.35
    plain = _by_score(result, "2-0")
    assert plain["l4"] == 0.0


def test_25_display_uses_two_decimals_and_raw_rank() -> None:
    result = _select()
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "【四层评分】" in text
    item = result["ranked"][0]
    assert f"{item['total']:.2f}" in text
    assert result["ranked"][0]["total"] >= result["ranked"][1]["total"]


def test_26_recognizer_sees_scores_above_50_before_filtering() -> None:
    packet = recognizer.MatchPacket(
        match_id="F1",
        entries=[
            recognizer.ScoreEntry(row["score"], row["market_odds"], row["jc_odds"], in_short=bool(row.get("in_short")))
            for row in _rows()
        ] + [recognizer.ScoreEntry("4-2", 66.0, 50.0)],
        api_dir="W",
        ah_line=-0.50,
        ou_line=2.5,
        ou_over=1.85,
        ou_under=2.05,
        goal_avg_odds={"1球": 4.2, "2球": 3.6, "3球": 3.8},
    )
    recognized = recognizer.SystemRecognizer(packet).recognize()
    assert "4-2" in recognized["funnel"]["filtered_gt50"]
    assert recognized["primary_score"]
    assert recognized["primary_score"] != "4-2"


def test_27_judge_rows_reads_early_odds_and_trap_risk(tmp_path, monkeypatch) -> None:
    _store_snapshots(
        tmp_path, monkeypatch, "FX27",
        [
            ("T-24h", "2026-12-21T00:00:00+00:00", {"2-5": 60.0, "1-3": 20.0, "0-2": 18.0, "1-1": 12.0}),
            ("T-15m", "2026-12-21T20:00:00+00:00", {"2-5": 12.0, "1-3": 13.0, "0-2": 9.5, "1-1": 7.2}),
        ],
    )
    judged = risk.judge_rows(
        [
            {"score": "2-5", "market_avg": 12.0, "lottery_odds": 11.0},
            {"score": "1-3", "market_avg": 13.0, "lottery_odds": 12.2},
            {"score": "0-2", "market_avg": 9.5, "lottery_odds": 9.8},
            {"score": "1-1", "market_avg": 7.2, "lottery_odds": 7.6},
        ],
        match_id="F2",
        model_probs={"W": 0.16, "D": 0.22, "L": 0.62},
        lam_home=0.8,
        lam_away=1.7,
        gate_inputs={
            "league_name": "英超",
            "api_football_market": {
                "fixture_id": "FX27",
                "match_winner": {"Home": 4.80, "Draw": 3.60, "Away": 1.70},
                "asian_handicap": 1.25,
                "asian_handicap_odds": {"home": 1.82, "away": 2.05},
                "ou_line": 2.5,
                "ou_over": 1.85,
                "ou_under": 2.05,
                "total_goals": {"2球": 4.4, "3球": 3.9, "4球": 3.5, "7球": 8.0},
            },
        },
    )
    assert judged["funnel"]["primary_score"] == judged["recognition"]["primary_score"]
    assert "2-5" in (judged["funnel"].get("rescued") or [])
    assert judged["recognition"]["direction"] == "L"


def test_28_tg_reports_print_weighted_scores() -> None:
    payload = {
        "api_football_usage": {"used": True, "reason_code": "ok"},
        "analysis_invalid": False,
        "api_football_market": {
            "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
            "asian_handicap": -0.50,
            "asian_handicap_label": "-0.50",
            "asian_handicap_odds": {"home": 1.95, "away": 1.90},
            "ou_line": 2.50,
            "ou_over": 1.85,
            "ou_under": 2.05,
            "total_goals": {"0球": 8.4, "1球": 4.2, "2球": 3.6, "3球": 3.8, "4球": 6.1},
            "correct_score": {row["score"]: row["market_odds"] for row in _rows()},
            "scores": {row["score"]: row["market_odds"] for row in _rows()},
        },
        "jc_score_odds": {row["score"]: row["jc_odds"] for row in _rows()},
        "score_odds_rows": [
            {"score": row["score"], "market_odds": row["market_odds"], "jc_odds": row["jc_odds"]}
            for row in _rows()
        ],
    }
    analysis = "\n".join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    research = "\n".join(pipe.DeepSeekAnalyzer.format_hot_short_research_tg_lines(
        {}, home="甲", away="乙", payload=payload,
    ))
    final = "\n".join(pipe.format_final_judgement_section(
        {"api_football_market": payload["api_football_market"]},
        payload=payload,
    ))
    learning = "\n".join(pipe.DeepSeekAnalyzer.format_matrix_learning_tg_lines(payload, "2-1"))
    for text in (analysis, research, final, learning):
        assert "【四层评分】" in text
        assert "首选比分" in text
        assert "核心判别逻辑" not in text
        assert "逐场拆解" not in text
    trap_payload = dict(payload)
    trap_payload["regime"] = "拒判观望"
    trap_payload["trap_gate"] = {"regime": "拒判观望", "trap_risk": 0.91}
    trapped = "\n".join(pipe.format_final_judgement_lines(
        {"regime": "拒判观望", "trap_hold": True, "api_football_market": payload["api_football_market"]},
        payload=trap_payload,
    ))
    assert "陷阱门控触发，不出精确比分" in trapped


def test_29_line_without_water_can_still_score() -> None:
    judged = risk.judge_rows(
        [
            {"score": "1-0", "market_avg": 6.2, "lottery_odds": 5.8, "in_short": True},
            {"score": "2-0", "market_avg": 7.4, "lottery_odds": 7.0},
        ],
        gate_inputs={
            "api_football_market": {
                "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
                "asian_handicap": -0.5,
                "ou_line": 2.5,
                "ou_over": 1.85,
                "ou_under": 2.05,
                "total_goals": {"1球": 3.4, "2球": 3.5},
            },
        },
    )
    assert "接口亚盘未取到" not in ((judged.get("funnel") or {}).get("gaps") or [])
    assert judged["recognition"]["primary_score"]


def test_30_missing_line_does_not_invent_a_handicap() -> None:
    judged = risk.judge_rows(
        [{"score": "1-0", "market_avg": 6.2, "lottery_odds": 5.8}],
        gate_inputs={
            "api_football_market": {
                "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
                "ou_line": 2.5,
                "ou_over": 1.85,
                "ou_under": 2.05,
                "total_goals": {"1球": 3.4},
            },
        },
    )
    assert judged["primary_score"] == ""
    assert "接口亚盘未取到" in ((judged.get("funnel") or {}).get("gaps") or [])


def _rescue_market():
    return {
        "fixture_id": "FX25",
        "match_winner": {"Home": 4.80, "Draw": 3.60, "Away": 1.70},
        "asian_handicap": 1.25,
        "asian_handicap_odds": {"home": 1.82, "away": 2.05},
        "ou_line": 2.5,
        "ou_over": 1.85,
        "ou_under": 2.05,
        "total_goals": {"3球": 4.2, "5球": 3.4, "7球": 3.1},
        "correct_score": {"2-5": 48.0, "1-4": 14.0, "0-3": 16.0},
        "scores": {"2-5": 48.0, "1-4": 14.0, "0-3": 16.0},
    }


def test_31_earlier_snapshot_rescues_2_5(tmp_path, monkeypatch) -> None:
    _store_snapshots(
        tmp_path, monkeypatch, "FX25",
        [
            ("T-24h", "2026-12-21T00:00:00+00:00", {"2-5": 62.0, "1-4": 22.0, "0-3": 24.0}),
            ("T-15m", "2026-12-21T20:00:00+00:00", {"2-5": 48.0, "1-4": 14.0, "0-3": 16.0}),
        ],
    )
    rows = [
        {"score": "2-5", "market_avg": 48.0, "lottery_odds": 44.0},
        {"score": "1-4", "market_avg": 14.0, "lottery_odds": 10.0},
        {"score": "0-3", "market_avg": 16.0, "lottery_odds": 18.0},
    ]
    judged = risk.judge_rows(
        rows,
        match_id="FX25",
        model_probs={"W": 0.16, "D": 0.22, "L": 0.62},
        lam_home=0.8,
        lam_away=1.7,
        gate_inputs={"league_name": "英超", "api_football_market": _rescue_market()},
    )
    assert (62.0 - 48.0) / 62.0 >= 0.15
    assert "2-5" in (judged["funnel"].get("rescued") or [])
    payload = {
        "api_football_market": _rescue_market(),
        "jc_score_odds": {"2-5": 44.0, "1-4": 10.0, "0-3": 18.0},
        "score_odds_rows": [
            {"score": "2-5", "market_odds": 48.0, "jc_odds": 44.0},
            {"score": "1-4", "market_odds": 14.0, "jc_odds": 10.0},
            {"score": "0-3", "market_odds": 16.0, "jc_odds": 18.0},
        ],
    }
    reported = funnel.funnel_from_payload(payload, payload)
    assert "2-5" in (reported.get("rescued") or [])
    text = "\n".join(funnel.format_funnel_tg_lines(reported))
    assert "跨线回捞" in text
    assert "2-5" in text


def test_32_single_snapshot_does_not_rescue_and_discloses(tmp_path, monkeypatch) -> None:
    _store_snapshots(
        tmp_path, monkeypatch, "FX25",
        [("T-15m", "2026-12-21T20:00:00+00:00", {"2-5": 48.0, "1-4": 14.0, "0-3": 16.0})],
    )
    judged = risk.judge_rows(
        [
            {"score": "2-5", "market_avg": 48.0, "lottery_odds": 44.0, "early_odds": 62.0},
            {"score": "1-4", "market_avg": 14.0, "lottery_odds": 13.2},
            {"score": "0-3", "market_avg": 16.0, "lottery_odds": 15.4},
        ],
        match_id="FX25",
        model_probs={"W": 0.16, "D": 0.22, "L": 0.62},
        lam_home=0.8,
        lam_away=1.7,
        gate_inputs={
            "league_name": "英超",
            "api_football_market": _rescue_market(),
            "early_market_odds": {"2-5": 62.0},
            "jc_score_odds": {"2-5": 62.0},
        },
    )
    assert "2-5" not in (judged["funnel"].get("rescued") or [])
    notes = " ".join(judged["funnel"].get("notes") or [])
    assert "早盘市均未取到" in notes
    payload = {
        "api_football_market": _rescue_market(),
        "early_market_odds": {"2-5": 62.0},
        "opening_correct_score": {"2-5": 62.0},
        "jc_score_odds": {"2-5": 44.0, "1-4": 13.2, "0-3": 15.4},
        "score_odds_rows": [
            {"score": "2-5", "market_odds": 48.0, "jc_odds": 44.0, "early_odds": 62.0},
            {"score": "1-4", "market_odds": 14.0, "jc_odds": 13.2},
            {"score": "0-3", "market_odds": 16.0, "jc_odds": 15.4},
        ],
    }
    reported = funnel.funnel_from_payload(payload, payload)
    assert "2-5" not in (reported.get("rescued") or [])
    text = "\n".join(funnel.format_funnel_tg_lines(reported))
    assert "早盘市均未取到" in text
    assert "跨线回捞" not in text


def _full_goal_rows():
    scores = [
        "1-0", "2-0", "2-1", "3-0", "3-1", "3-2", "4-0", "4-1", "4-2", "5-0", "5-1", "5-2",
        "0-0", "1-1", "2-2", "3-3",
        "0-1", "0-2", "1-2", "0-3", "1-3", "2-3", "0-4", "1-4", "2-4", "0-5", "1-5", "2-5",
    ]
    return [
        {"score": score, "market_odds": 9.0 + index * 0.2, "jc_odds": 8.6 + index * 0.2}
        for index, score in enumerate(scores)
    ]


def test_33_more_and_over_seven_are_read_as_seven_plus() -> None:
    for key in ("more 7", "over 7", "7plus", "7+", "7球", "8"):
        quoted = funnel.goal_valley({"3球": 4.33, "6球": 15.0, key: 17.0})["quoted"]
        assert quoted[7] == 17.0
        assert quoted[6] == 15.0
        assert 6 in quoted and quoted[6] != 17.0
    result = _select(
        entries=[
            {"score": "3-3", "market_odds": 16.0, "jc_odds": 15.0},
            {"score": "5-2", "market_odds": 18.0, "jc_odds": 17.0},
            {"score": "2-0", "market_odds": 9.0, "jc_odds": 8.5},
        ],
        total_goals={"2球": 3.6, "3球": 4.33, "6球": 15.0, "over 7": 17.0},
    )
    assert _by_score(result, "3-3")["l2"] == 3.6 / 15.0
    assert _by_score(result, "5-2")["l2"] == 3.6 / 17.0
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "总进球缺赔" not in text
    assert "部分总进球档缺赔" not in text


def test_34_six_goal_score_does_not_use_seven_plus() -> None:
    result = _select(
        entries=[
            {"score": "3-3", "market_odds": 16.0, "jc_odds": 15.0},
            {"score": "4-3", "market_odds": 18.0, "jc_odds": 17.0},
            {"score": "1-1", "market_odds": 9.0, "jc_odds": 8.8},
        ],
        total_goals={"2球": 3.2, "6球": 4.0, "7+": 9.5},
    )
    assert _by_score(result, "3-3")["l2"] == 3.2 / 4.0
    assert _by_score(result, "4-3")["l2"] == 3.2 / 9.5
    missing_six = _select(
        entries=[
            {"score": "3-3", "market_odds": 16.0, "jc_odds": 15.0},
            {"score": "1-1", "market_odds": 9.0, "jc_odds": 8.8},
        ],
        total_goals={"2球": 3.2, "7+": 9.5},
    )
    assert _by_score(missing_six, "3-3")["l2"] == 0.30
    text = "\n".join(funnel.format_funnel_tg_lines(missing_six))
    assert "总进球缺赔 6球" in text
    assert "7+" not in text.split("总进球缺赔", 1)[1]


def test_35_missing_goal_buckets_are_named_and_not_filled() -> None:
    rows = _full_goal_rows()
    result = _select(
        entries=rows,
        total_goals={"0球": 8.4, "1球": 4.5, "2球": 4.4, "3球": 4.33, "4球": 6.1},
    )
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "过滤后最低市均 9.00" in text
    assert "权重 0.30／0.25／0.25／0.20" in text
    assert "总进球谷值 3球 4.33" in text
    assert "部分总进球档缺赔" not in text
    assert "总进球缺赔 5球、6球、7+" in text
    assert _by_score(result, "5-0")["l2"] == 0.30
    jingcai_fill = funnel.funnel_from_payload(
        {
            "api_football_market": {
                "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
                "asian_handicap": -0.50,
                "asian_handicap_odds": {"home": 1.95, "away": 1.90},
                "ou_line": 2.50,
                "ou_over": 1.85,
                "ou_under": 2.05,
                "total_goals": {"0球": 8.4, "1球": 4.5, "2球": 4.4, "3球": 4.33, "4球": 6.1},
                "correct_score": {row["score"]: row["market_odds"] for row in rows},
            },
            "total_goals_odds": {
                "0球": 8.4, "1球": 4.5, "2球": 4.4, "3球": 4.33,
                "4球": 6.1, "5球": 9.8, "6球": 17.0, "7+": 26.0,
            },
            "jc_score_odds": {row["score"]: row["jc_odds"] for row in rows},
            "score_odds_rows": rows,
        },
        {},
    )
    filled_text = "\n".join(funnel.format_funnel_tg_lines(jingcai_fill))
    assert "总进球缺赔 5球、6球、7+" in filled_text
    assert jingcai_fill["valley"]["quoted"].get(7) is None
    assert jingcai_fill["valley"]["quoted"].get(5) is None


def test_36_funnel_payload_reads_over_seven_from_api_market() -> None:
    rows = [
        {"score": "1-0", "market_odds": 9.0, "jc_odds": 8.5},
        {"score": "5-2", "market_odds": 18.0, "jc_odds": 16.0},
        {"score": "3-3", "market_odds": 16.0, "jc_odds": 15.0},
    ]
    payload = {
        "api_football_market": {
            "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
            "asian_handicap": -0.50,
            "asian_handicap_odds": {"home": 1.95, "away": 1.90},
            "ou_line": 2.50,
            "ou_over": 1.85,
            "ou_under": 2.05,
            "total_goals": {
                "0": 9.0, "1": 4.2, "2": 3.6, "3": 4.33,
                "4": 6.1, "5": 9.8, "6": 15.0, "over 7": 17.0,
            },
            "correct_score": {row["score"]: row["market_odds"] for row in rows},
        },
        "jc_score_odds": {row["score"]: row["jc_odds"] for row in rows},
        "score_odds_rows": rows,
    }
    reported = funnel.funnel_from_payload(payload, payload)
    assert reported["valley"]["quoted"][7] == 17.0
    assert reported["valley"]["quoted"][6] == 15.0
    text = "\n".join(funnel.format_funnel_tg_lines(reported))
    assert "总进球缺赔" not in text
    assert "部分总进球档缺赔" not in text
    assert _by_score(reported, "5-2")["l2"] != 0.30


def test_37_complete_api_goals_do_not_claim_missing_buckets() -> None:
    rows = _full_goal_rows()
    result = _select(
        entries=rows,
        total_goals={
            "0球": 8.4, "1球": 4.5, "2球": 4.4, "3球": 4.33,
            "4球": 6.1, "5球": 9.8, "6球": 17.0, "7+": 26.0,
        },
    )
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "总进球谷值 3球 4.33" in text
    assert "总进球缺赔" not in text
    assert "部分总进球档缺赔" not in text
    assert result["min_market_odds"] == 9.0
    assert result["weights"] == {"l1": 0.30, "l2": 0.25, "l3": 0.25, "l4": 0.20}


def test_38_missing_ou_still_does_not_borrow_total_goals() -> None:
    result = _select(
        ou_line=None,
        ou_over=None,
        ou_under=None,
        total_goals={"2球": 3.6, "3球": 4.33, "more 7": 17.0},
    )
    assert result["primary_score"] is None
    assert "接口大小球未取到" in result["gaps"]
    text = "\n".join(funnel.format_funnel_tg_lines(result))
    assert "接口大小球未取到" in text
    assert "大小球" not in "".join(
        note for note in result["notes"] if "总进球" in str(note)
    )
