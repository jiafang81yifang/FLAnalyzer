"""2026-12-14 系统识别器行为合同。

方向、首选、次选以 `SystemRecognizer.recognize` 为准。阈值和早退顺序
按合同锁死：缺字段先隔离；去噪之后、概率面之前做 0 球预警。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

recognizer = importlib.import_module("system_recognizer")
risk = importlib.import_module("risk_control")

ScoreEntry = recognizer.ScoreEntry
MatchPacket = recognizer.MatchPacket
SystemRecognizer = recognizer.SystemRecognizer


def _entry(score, market, jc, *, short=False, hot=False):
    return ScoreEntry(score, market, jc, in_short=short, in_hot=hot)


def _packet(**kwargs):
    kwargs.setdefault("match_id", "T1")
    kwargs.setdefault("entries", [])
    return MatchPacket(**kwargs)


def _recognize(**kwargs):
    # 胜平负只读 api_dir。旧夹具用锁或博弈面表达方向时，把它写成接口方向。
    if "api_dir" not in kwargs:
        kwargs["api_dir"] = kwargs.get("lock_dir") or kwargs.get("game_dir")
    return SystemRecognizer(_packet(**kwargs)).recognize()


def test_missing_fields_quarantine_keeps_the_lock_and_does_not_zero_fill():
    """缺字段：状态隔离，首选次选为空，不进权重学习。方向不从锁回填。"""
    blocked = _recognize(
        required_fields_present=False,
        missing_fields=["goal_avg_odds"],
        lock_dir="L",
        api_dir=None,
        model_probs={"W": 0.9, "D": 0.05, "L": 0.05},
        entries=[_entry("1-0", 0.0, 0.0)],
    )
    assert blocked["status"] == "blocked_missing_fields"
    assert blocked["direction"] is None
    assert blocked["primary_score"] is None
    assert blocked["secondary_score"] is None
    assert blocked["allow_weight_learning"] is False
    assert blocked["applied_rules"] == ["quarantine_missing_fields"]
    assert blocked["missing_fields"] == ["goal_avg_odds"]
    assert "explosive_scores" not in blocked

    empty_lock = _recognize(missing_fields=["model_probs"])
    assert empty_lock["direction"] is None
    assert empty_lock["primary_score"] is None
    assert empty_lock["allow_weight_learning"] is False

    judged = risk.judge_rows(
        [{"score": "1-0", "market_avg": 0, "lottery_odds": 6.5}],
        lock_dir="负",
        missing_fields=["市均"],
        model_probs={"W": 0.8},
    )
    assert judged["recognition"]["status"] == "blocked_missing_fields"
    assert judged["direction_cn"] == ""
    assert judged["primary_score"] == ""
    assert judged["secondary_score"] == ""
    assert judged["allow_weight_learning"] is False
    assert judged["recognition"]["direction"] in ("", None)
    assert any("不补零" in line for line in judged["log_lines"])


def test_noise_drops_50_or_7_goals_and_keeps_15_to_25():
    """赔率 ≥50 或总进球 ≥7 剔除；15～25 的市均（没有市均则用较大赔率）进爆点池。"""
    entries = [
        _entry("4-2", 20.0, 18.0),
        _entry("3-2", 16.5, 15.0),
        _entry("2-2", 15.0, 14.0),
        _entry("1-1", 25.0, 22.0),
        _entry("2-1", 14.99, 12.0),
        _entry("0-1", 25.01, 20.0),
        _entry("1-0", None, 20.0),
        _entry("0-2", 30.0, 20.0),
        _entry("3-0", 10.0, 60.0),
        _entry("4-3", 12.0, 11.0),
        _entry("0-5", 80.0, 40.0),
        _entry("胜其它", 40.0, 30.0),
    ]
    result = _recognize(entries=entries, game_dir="W")
    assert result["status"] == "ok"
    assert result["explosive_scores"] == ["4-2", "3-2", "2-2", "1-1", "1-0"]
    assert "4-3" not in result["explosive_scores"]
    assert "0-5" not in result["explosive_scores"]
    assert "3-0" not in result["explosive_scores"]
    assert "noise_filter_50_or_7goals" in result["applied_rules"]
    assert result["primary_score"] != "3-0"
    assert result["primary_score"] != "4-3"


def test_zero_goal_draw_runs_before_probability_protection():
    """0 球均赔不再另判胜平负。没有接口方向时不出方向，也不把首选改成 0-0。"""
    result = _recognize(
        entries=[
            _entry("0-0", 15.39, 15.00, hot=True),
            _entry("1-1", 7.38, 6.50, short=True),
            _entry("2-1", 8.30, 6.50, short=True),
            _entry("0-5", 650, 350),
        ],
        lock_dir="W",
        api_dir=None,
        model_probs={"W": 0.80, "D": 0.10, "L": 0.10},
        goal_avg_odds={"0球": 5.13, "2球": 6.36, "3球": 9.50},
    )
    assert result["direction"] is None
    assert result["primary_score"] is None
    assert "zero_goal_low_avg_alert" not in result["applied_rules"]
    assert not any(rule.startswith("prob_surface_protection") for rule in result["applied_rules"])
    assert "0-5" not in result["explosive_scores"]

    no_one_one = _recognize(
        entries=[_entry("0-0", 8.0, 7.0)],
        goal_avg_odds={"0球": 4.0, "1球": 5.0},
        lock_dir="W",
        api_dir=None,
        model_probs={"W": 0.9},
    )
    assert no_one_one["direction"] is None
    assert no_one_one["primary_score"] is None
    assert no_one_one["secondary_score"] is None


def test_probability_surface_overrides_the_lock_and_records_the_conflict():
    """概率面和锁都不改接口方向。冲突只记下来。"""
    strong = _recognize(
        entries=[
            _entry("1-0", 6.0, 5.0, short=True),
            _entry("0-1", 7.0, 6.0, hot=True),
        ],
        lock_dir="L",
        game_dir="L",
        api_dir="W",
        model_probs={"W": 0.70, "D": 0.15, "L": 0.15},
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert strong["direction"] == "W"
    assert strong["primary_score"] == "1-0"
    assert not any(rule.startswith("prob_surface_protection") for rule in strong["applied_rules"])
    assert "final_vs_lock(W!=L)" in strong["conflicts"]

    narrow = _recognize(
        entries=[
            _entry("1-0", 6.0, 5.0, short=True),
            _entry("2-0", 8.0, 7.0, short=True),
            _entry("0-1", 7.0, 6.0, hot=True),
        ],
        lock_dir="L",
        api_dir="W",
        model_probs={"W": 0.50, "D": 0.20, "L": 0.30},
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert narrow["direction"] == "W"
    assert "final_vs_lock(W!=L)" in narrow["conflicts"]

    held = _recognize(
        entries=[_entry(f"{index}-0", 6.0 + index, 5.0, short=True) for index in range(1, 6)]
        + [_entry("0-1", 7.0, 6.0, hot=True)],
        lock_dir="L",
        api_dir="L",
        model_probs={"W": 0.55, "D": 0.15, "L": 0.30},
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert held["direction"] == "L"
    assert not any(rule.startswith("prob_surface_protection") for rule in held["applied_rules"])
    assert not any(item.startswith("final_vs_lock") for item in held["conflicts"])
    assert "final_vs_prob(L!=W)" in held["conflicts"]


def test_lifted_nil_nil_and_one_one_fall_back_from_a_draw():
    """0-0 与 1-1 被抬赔时，也不从平局回退另判胜平负。方向只认接口。"""
    result = _recognize(
        entries=[
            _entry("0-0", 10.0, 12.0),
            _entry("1-1", 6.0, 8.0),
            _entry("1-0", 5.0, 4.2, short=True),
            _entry("0-1", 6.5, 6.0),
        ],
        lock_dir="D",
        api_dir="W",
        model_probs={"W": 0.40, "D": 0.25, "L": 0.35},
        goal_avg_odds={"0球": 8.0, "2球": 4.0},
    )
    assert result["direction"] == "W"
    assert "block_false_draw_upset" not in result["applied_rules"]
    assert result["primary_score"] == "1-0"

    away = _recognize(
        entries=[
            _entry("0-0", 10.0, 12.0),
            _entry("1-1", 6.0, 8.0),
            _entry("0-1", 5.0, 4.0),
        ],
        game_dir="D",
        api_dir="L",
        model_probs={"L": 0.42, "W": 0.20},
        goal_avg_odds={"0球": 8.0, "1球": 4.0},
    )
    assert away["direction"] == "L"
    assert away["primary_score"] == "0-1"

    default_home = _recognize(
        entries=[
            _entry("0-0", 10.0, 12.0),
            _entry("1-1", 6.0, 8.0),
            _entry("1-0", 5.0, 4.5),
        ],
        lock_dir="D",
        api_dir=None,
        goal_avg_odds={"0球": 8.0, "2球": 4.0},
    )
    assert default_home["direction"] is None
    assert "block_false_draw_upset" not in default_home["applied_rules"]


def test_secondary_prefers_a_different_both_teams_score_flag_or_a_one_goal_gap():
    """次选优先互有进球属性不同，或总进球差 1；没有则取价序第二名。"""
    complementary = _recognize(
        entries=[
            _entry("1-0", 6.0, 4.0),
            _entry("3-0", 10.0, 9.0),
            _entry("2-1", 8.0, 7.5),
        ],
        game_dir="W",
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert complementary["primary_score"] == "1-0"
    assert complementary["secondary_score"] == "2-1"

    neighbor = _recognize(
        entries=[
            _entry("1-0", 6.0, 4.0),
            _entry("3-0", 12.0, 11.0),
            _entry("2-0", 8.0, 7.0),
        ],
        game_dir="W",
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert neighbor["primary_score"] == "1-0"
    assert neighbor["secondary_score"] == "2-0"

    plain_second = _recognize(
        entries=[
            _entry("2-0", 6.0, 4.0),
            _entry("4-0", 12.0, 10.0),
        ],
        game_dir="W",
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
    )
    assert plain_second["primary_score"] == "2-0"
    assert plain_second["secondary_score"] == "4-0"


def test_home_win_cold_fuse_splits_the_secondary_to_one_one():
    """主胜概率 50%～60%、市短多于市热、市短头向为平或负：次选改为 1-1，没有则 0-0。"""
    fused = _recognize(
        entries=[
            _entry("2-1", 8.0, 6.0, short=True),
            _entry("1-0", 7.0, 6.5, short=True),
            _entry("2-0", 9.0, 8.0, hot=True),
            _entry("1-1", 6.5, 6.0),
            _entry("0-0", 15.0, 14.0),
        ],
        game_dir="W",
        model_probs={"W": 0.55, "D": 0.25, "L": 0.20},
        goal_avg_odds={"0球": 9.0, "2球": 4.5},
        short_head_side="L",
    )
    assert fused["direction"] == "W"
    assert fused["secondary_score"] == "1-1"
    assert "home_win_cold_fuse" in fused["applied_rules"]

    nil_nil = _recognize(
        entries=[
            _entry("1-0", 6.0, 5.0, short=True),
            _entry("2-0", 8.0, 7.0, short=True),
            _entry("0-0", 12.0, 11.0),
        ],
        lock_dir="W",
        model_probs={"W": 0.60, "D": 0.20, "L": 0.20},
        goal_avg_odds={"0球": 9.0, "2球": 4.0},
        short_head_side="D",
    )
    assert nil_nil["secondary_score"] == "0-0"

    for win_prob, head in ((0.49, "L"), (0.61, "L"), (0.55, "W")):
        skipped = _recognize(
            entries=[
                _entry("1-0", 6.0, 5.0, short=True),
                _entry("2-0", 8.0, 7.0, hot=True),
                _entry("1-1", 6.5, 6.0),
            ],
            game_dir="W",
            model_probs={"W": win_prob, "D": 0.2, "L": 0.2},
            goal_avg_odds={"0球": 9.0, "2球": 4.0},
            short_head_side=head,
        )
        assert "home_win_cold_fuse" not in skipped["applied_rules"], (win_prob, head)


def test_missing_market_average_stays_blank_and_is_not_replaced_by_jingcai():
    """缺市均仍是空，日志写「—」，不用竞彩数字填市均。"""
    judged = risk.judge_rows(
        [{"score": "1-0", "lottery_odds": 6.50, "in_short": True}],
        game_dir="W",
    )
    assert judged["recognition"]["status"] == "ok"
    text = "\n".join(judged["log_lines"])
    assert "市均 —" in text
    assert "市均 6.50" not in text
    assert "竞彩 6.50" in text
    built = risk.scores_from_rows([{"score": "1-0", "market_avg": 0, "lottery_odds": 6.5}])
    assert built[0].market_odds is None
    assert built[0].jc_odds == 6.5


def test_every_arbitration_calls_recognize_and_probability_can_override_the_lock():
    """终裁主路径每场都走 recognize；概率面覆盖锁，连续四式只留在对照行。"""
    _boot = io.StringIO()
    with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
        app = importlib.import_module("app_v84_hermes")
    collector = app.OneMatchOnePlanCollector(match_name="甲 vs 乙", fixture_id="REC1")
    collector.register(app.ModuleVerdict(
        "泊松期望模型", direction="away", first_score="0-1", second_score="0-2",
        confidence=0.8,
    ))
    ctx = {
        "match_name": "甲 vs 乙",
        "ou_line": 2.5,
        "direction_lock_payload": {
            "direction_lock": {
                "locked": True, "direction": "负", "scores": ["0-1"], "source": "operator",
            },
        },
        "model_probs": {"W": 0.82, "D": 0.09, "L": 0.09},
        "api_football_market": {
            "match_winner": {"Home": 1.70, "Draw": 3.60, "Away": 4.80},
            "asian_handicap": -0.5,
            "total_goals": {"2球": 3.20},
        },
        "goal_avg_odds": {"0球": 9.0, "2球": 4.2},
        "score_odds_rows": [
            {"score": "1-0", "market_avg": 6.0, "lottery_odds": 5.0, "in_short": True},
            {"score": "2-0", "market_avg": 8.0, "lottery_odds": 7.0, "in_short": True},
            {"score": "0-1", "market_avg": 7.0, "lottery_odds": 6.5, "in_hot": True},
        ],
    }
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        arb = app.UnifiedConvergenceArbitrator.arbitrate(collector, ctx)
    recognition = arb["recognition"]
    assert recognition["status"] == "ok"
    assert recognition["direction"] == "W"
    assert arb["final_direction"] == "胜"
    assert "prob_surface_protection" not in " ".join(recognition.get("applied_rules") or [])
    # ΔP 排序：2-0 的去水差高于 1-0，首选不再按原始赔率差取 1-0。
    assert arb["final_first_score"] == "2-0"
    assert arb["allow_weight_learning"] is True
    log = arb["arbitration_log"]
    assert "归因对照" in log and "不覆盖系统识别" in log
    assert "[系统识别]" in log
    assert "SystemRecognizer" not in log

    collector_gap = app.OneMatchOnePlanCollector(match_name="丙 vs 丁", fixture_id="REC2")
    collector_gap.register(app.ModuleVerdict(
        "名单过滤模块", direction="home", first_score="1-0", second_score="2-0",
        confidence=0.7,
    ))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        blocked = app.UnifiedConvergenceArbitrator.arbitrate(collector_gap, {
            "ou_line": 2.5,
            "api_football_market": {
                "match_winner": {"Home": 3.60, "Draw": 1.80, "Away": 4.20},
                "total_goals": {"0球": 8.0},
            },
            "missing_fields": ["goal_avg_odds"],
            "direction_lock_payload": {
                "direction_lock": {
                    "locked": True, "direction": "平", "source": "operator", "scores": ["0-0"],
                },
            },
            "score_odds_rows": [
                {"score": "1-0", "market_avg": 6.0, "lottery_odds": 5.0},
            ],
        })
    assert blocked["recognition"]["status"] == "blocked_missing_fields"
    assert blocked["final_direction"] == "平"
    assert blocked["final_first_score"] == ""
    assert blocked["final_second_score"] == ""
    assert blocked["allow_weight_learning"] is False
    assert "不补零" in blocked["arbitration_log"]
