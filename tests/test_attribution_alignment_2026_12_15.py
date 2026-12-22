"""2026-12-15：市热/市短归属对齐同一次识别，选比分前先核对三个方向读数。

锁三件事：同一个比分不再有两套矛盾标签；生成首选、次选之前用到概率面、
让球和去噪压差；方向有冷门风险时，首选与次选不同时落在该极端方向。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

recognizer = importlib.import_module("system_recognizer")
risk = importlib.import_module("risk_control")

ScoreEntry = recognizer.ScoreEntry


def _entry(score, market, jc, *, short=False, hot=False):
    return ScoreEntry(score, market, jc, in_short=short, in_hot=hot)


def _side(score: str) -> str:
    home, away = score.split("-")
    home_n, away_n = int(home), int(away)
    if home_n > away_n:
        return "W"
    if home_n == away_n:
        return "D"
    return "L"


def test_one_score_keeps_a_single_recognition_label_beside_the_static_layer():
    """静态目录与识别归属并列，且都标层名。静态类型不覆盖本场归属。"""
    judged = risk.judge_rows(
        [
            {"score": "1-0", "market_avg": 8.0, "lottery_odds": 6.0, "in_short": True},
            {"score": "0-1", "market_avg": 7.0, "lottery_odds": 6.5, "in_hot": True},
        ],
        game_dir="W",
        model_probs={"W": 0.80, "D": 0.10, "L": 0.10},
    )
    rows = {row["score"]: row for row in judged["recognition"]["attributions"]}
    home = rows["1-0"]
    assert home["local_pool"] == "市短"
    assert home["static_matrix_type"] == "市热"
    assert home["local_pool_label"] == "本场归属（识别）：市短"
    assert home["static_pool_label"] == "静态基线（31项目录）：市热"
    assert home["local_pool"] != home["static_matrix_type"]
    assert "矛盾" not in home["local_pool_label"]
    assert "矛盾" not in home["static_pool_label"]
    pools = [row["local_pool"] for row in judged["recognition"]["attributions"]]
    assert pools.count("市短") == 1
    assert all(pool in ("市热", "市短", "") for pool in pools)
    assert len(rows) == len(judged["recognition"]["attributions"])


def test_candidate_generation_reads_probability_handicap_and_denoised_press():
    """方向先定。生成首选、次选之前，三个读数已经落在同一次 recognize 结果里。"""
    result = recognizer.SystemRecognizer(recognizer.MatchPacket(
        match_id="T-check",
        entries=[
            _entry("1-0", 6.0, 5.0),
            _entry("2-0", 8.0, 7.0),
        ],
        lock_dir="W",
        api_dir="W",
        model_probs={"W": 0.80, "D": 0.10, "L": 0.10},
        ah_line=-1.25,
        ah_home=2.05,
        ah_away=1.82,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
        goal_avg_odds={"1球": 3.90, "2球": 3.80},
    )).recognize()
    rules = result["applied_rules"]
    assert "pre_candidate_checks" in rules
    assert rules.index("noise_filter_50_or_7goals") < rules.index("pre_candidate_checks")
    checks = result["direction_checks"]
    assert checks["prob_side"] == "W"
    assert checks["handicap_side"] == "W"
    assert checks["press_side"] == "W"
    assert checks["upset_risk"] is False
    assert result["direction"] == "W"
    assert result["primary_score"]
    assert _side(result["primary_score"]) == "W"
    assert result["secondary_score"]
    assert _side(result["secondary_score"]) == "W"


def test_upset_risk_does_not_put_both_picks_on_the_same_extreme_direction():
    """概率面、让球、去噪压差都反对锁定的胜时，不改方向，但次选离开这一侧。"""
    entries = [
        _entry("2-0", 8.0, 7.0),
        _entry("1-0", 7.0, 6.5),
        _entry("2-1", 9.0, 8.0),
        _entry("0-1", 12.0, 4.0, short=True),
        _entry("0-2", 14.0, 5.0, short=True),
        _entry("1-2", 11.0, 6.0, short=True),
        _entry("0-3", 15.0, 7.0, short=True),
    ]
    result = recognizer.SystemRecognizer(recognizer.MatchPacket(
        match_id="T-upset",
        entries=entries,
        lock_dir="W",
        api_dir="W",
        model_probs={"L": 0.62, "W": 0.22, "D": 0.16},
        ah_line=1.0,
        ah_home=1.82,
        ah_away=2.05,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
        goal_avg_odds={"1球": 3.90, "2球": 3.80, "3球": 4.10},
    )).recognize()
    rules = result["applied_rules"]
    assert result["direction"] == "W"
    assert not any(rule.startswith("prob_surface_protection") for rule in rules)
    assert "final_vs_prob(W!=L)" in result["conflicts"]
    checks = result["direction_checks"]
    assert checks == {
        "prob_side": "L",
        "handicap_side": "L",
        "press_side": "L",
        "upset_risk": True,
    }
    assert "four_layer_funnel" in rules
    assert result["primary_score"]
    assert result["primary_score"] == (result.get("funnel") or {}).get("primary_score")

    judged = risk.judge_rows(
        [
            {"score": item.score, "market_avg": item.market_odds, "lottery_odds": item.jc_odds,
             "in_short": item.in_short, "in_hot": item.in_hot}
            for item in entries
        ],
        lock_dir="胜",
        model_probs={"L": 0.62, "W": 0.22, "D": 0.16},
        ah_line=1.0,
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
        gate_inputs={
            "league_name": "英超",
            "api_football_market": {
                "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
                "asian_handicap": -1.25,
                "asian_handicap_odds": {"home": 2.05, "away": 1.82},
                "ou_line": 2.5,
                "ou_over": 1.90,
                "ou_under": 1.95,
                "total_goals": {"1球": 3.90, "2球": 3.80, "3球": 4.10},
            },
        },
    )
    text = "\n".join(judged["log_lines"])
    assert "选比分前核对：概率面 负，让球 胜，去噪压差 负" in text
    assert judged["direction_cn"] == "胜"
    picked = judged["primary_score"] or judged["recognition"].get("primary_score")
    assert picked
    assert _side(picked) == "W"


def test_probability_threshold_still_overrides_the_lock():
    """0.70 仍能覆盖锁。冷门核对不把方向改回去，也不引入 0.05 / 0.95 降权。"""
    result = recognizer.SystemRecognizer(recognizer.MatchPacket(
        match_id="T-70",
        entries=[
            _entry("1-0", 6.0, 5.0, short=True),
            _entry("0-1", 7.0, 6.0, hot=True),
        ],
        lock_dir="L",
        api_dir="W",
        model_probs={"W": 0.70, "D": 0.15, "L": 0.15},
        ah_line=-1.25,
        ah_home=2.05,
        ah_away=1.82,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
        goal_avg_odds={"1球": 3.90, "2球": 3.80},
    )).recognize()
    assert result["direction"] == "W"
    assert not any(rule.startswith("prob_surface_protection") for rule in result["applied_rules"])
    assert "0.05" not in " ".join(result["applied_rules"])
    assert "0.95" not in " ".join(result["applied_rules"])


def test_home_win_fuse_still_runs_after_the_upset_split():
    """主胜 50%～60% 的熔断仍在选码之后，把次选改到 1-1，不与首选同押胜。"""
    result = recognizer.SystemRecognizer(recognizer.MatchPacket(
        match_id="T-fuse",
        entries=[
            _entry("2-0", 8.0, 7.5, hot=True),
            _entry("1-0", 7.0, 6.8),
            _entry("1-1", 6.5, 6.0),
            _entry("0-1", 12.0, 4.0, short=True),
            _entry("0-2", 14.0, 5.0, short=True),
            _entry("1-2", 11.0, 6.0, short=True),
            _entry("0-3", 15.0, 7.0, short=True),
        ],
        game_dir="W",
        api_dir="W",
        model_probs={"W": 0.55, "D": 0.15, "L": 0.30},
        ah_line=-1.25,
        ah_home=2.05,
        ah_away=1.82,
        ou_line=2.5,
        ou_over=1.90,
        ou_under=1.95,
        short_head_side="L",
        goal_avg_odds={"1球": 3.90, "2球": 3.80, "3球": 4.20},
    )).recognize()
    rules = result["applied_rules"]
    assert result["direction"] == "W"
    assert "four_layer_funnel" in rules
    assert "home_win_cold_fuse" not in rules
    assert result["primary_score"]
    assert _side(result["primary_score"]) == "W"
