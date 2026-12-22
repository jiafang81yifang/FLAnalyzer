"""2026-12-20 归一化、陷阱门控、状态路由。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

gate = importlib.import_module("trap_gate_score_engine")
risk = importlib.import_module("risk_control")
engine = importlib.import_module("blade_ml_engine")
pipe = importlib.import_module("blade_deepseek_pipeline")


def _rows():
    rows = []
    for score, market, jc in (
        ("2-0", 8.0, 8.4),
        ("1-0", 7.5, 7.8),
        ("3-0", 12.0, 13.0),
        ("0-0", 11.0, 10.5),
        ("1-1", 8.0, 7.6),
        ("0-1", 9.0, 9.2),
        ("2-1", 8.8, 9.1),
    ):
        rows.append({
            "score": score,
            "market_odds": market,
            "jc_odds": jc,
            "in_hot": False,
            "in_short": True,
            "level": False,
        })
    return rows


def test_handicap_buckets_and_missing_are_explicit() -> None:
    shallow = gate.handicap_bucket(-0.25, 2.25, {"2球": 3.2})
    deep = gate.handicap_bucket(-1.75, 2.5, {"2球": 3.2})
    ultra = gate.handicap_bucket(-0.5, 3.75, {"2球": 3.2})
    missing = gate.handicap_bucket(None, None)
    assert shallow["bucket"] == "浅盘"
    assert deep["bucket"] == "深盘"
    assert ultra["bucket"] == "浅盘"
    assert missing["bucket"] == ""
    assert "ah_line" in missing["missing"]
    assert "ou_line" in missing["missing"]
    assert "total_goals" not in missing["missing"]


def test_league_baseline_does_not_fill_mean_or_zero() -> None:
    out = gate.league_relative_strength(team_attack=None, league_avg_goals=None)
    assert out["available"] is False
    assert out["attack_log_ratio"] is None
    assert "team_attack" in out["missing"]
    assert "league_baseline" in out["missing"]
    formed = gate.league_relative_strength(team_attack=1.8, team_defense=0.9, league_avg_goals=1.2)
    assert formed["attack_log_ratio"] is not None
    assert formed["attack_log_ratio"] > 0


def test_dynamic_decay_excludes_polluted_matches() -> None:
    window = gate.dynamic_decay_window(
        [
            {"match_id": "a", "age_days": 3, "tags": ["红牌早退"], "goals_for": 4},
            {"match_id": "b", "age_days": 6, "goals_for": 1},
        ],
        injuries=["主力缺阵"],
    )
    assert window["shortened"] is True
    assert window["excluded"]
    assert all(not row["polluted"] for row in window["rows"])
    empty = gate.dynamic_decay_window(None)
    assert empty["available"] is False
    assert empty["effective_n"] is None
    assert "recent_matches" in empty["missing"]


def test_direction_alignment_names_the_conflict() -> None:
    aligned = gate.align_directions(
        odds_1x2={"Home": 1.70, "Draw": 3.80, "Away": 4.60},
        ah_line=0.5,
        ou_line=2.5,
        lam_home=1.8,
        lam_away=0.7,
    )
    assert aligned["strength_mismatch"] is True
    assert "强弱预期错位" in aligned["conflict"]


def test_matchup_structure_gap_is_explicit() -> None:
    gap = gate.matchup_structure({})
    assert gap["available"] is False
    assert gap["gap"] == "对位结构数据缺失"
    formed = gate.matchup_structure({
        "home": {"low_block_goals": 0.2, "set_piece_goals": 0.4, "open_play_shots_on": 4},
        "away": {"counter_goals_conceded": 0.2},
    })
    assert formed["available"] is True
    assert formed["shape"] == "低比分集中"


def test_time_leak_refuses_and_blocks_learning() -> None:
    pack = gate.run_trap_gate({
        "snapshot_time": "2026-12-20T20:00:00+00:00",
        "kickoff": "2026-12-20T18:00:00+00:00",
        "lam_home": 1.4,
        "lam_away": 1.1,
        "ah_line": -0.5,
        "ou_line": 2.5,
    })
    assert pack["regime"] == "拒判观望"
    assert pack["executable"] is False
    assert any(item["trap"] == "时间穿越" for item in pack["triggered"])


def test_mapping_conflict_refuses() -> None:
    pack = gate.run_trap_gate({"mapping_conflict": True, "lam_home": 1.3, "lam_away": 1.0})
    assert pack["regime"] == "拒判观望"


def test_score_engine_uses_dixon_coles_and_fuses_only_when_normal() -> None:
    normal = gate.build_score_distribution(
        lam_home=1.5, lam_away=1.1, regime="常规可算",
        market_rows=_rows(),
    )
    held = gate.build_score_distribution(
        lam_home=1.5, lam_away=1.1, regime="高波动需校准",
        market_rows=_rows(),
    )
    assert normal["available"] is True
    assert normal["fused_market"] is True
    assert held["fused_market"] is False
    assert normal["top_k"]
    assert abs(sum(normal["wdl"].values()) - 1.0) < 1e-9
    missing = gate.build_score_distribution(lam_home=None, lam_away=1.1, regime="常规可算")
    assert missing["available"] is False
    assert missing["lam_home"] is None


def test_probability_max_is_not_execution_eligibility() -> None:
    judged = risk.judge_rows(
        _rows(),
        lock_dir="W",
        game_dir="W",
        match_id="trap-1",
        model_probs={"W": 0.62, "D": 0.22, "L": 0.16},
        goal_avg_odds={"0球": 12.0, "1球": 5.0, "2球": 3.5},
        ah_line=-0.5,
        lam_home=1.6,
        lam_away=0.9,
        gate_inputs={
            "snapshot_time": "2026-12-21T12:00:00+00:00",
            "kickoff": "2026-12-20T12:00:00+00:00",
            "ah_line": -0.5,
            "ou_line": 2.5,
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
    assert judged["regime"] == "拒判观望"
    assert judged["primary_score"] == ""
    assert judged["secondary_score"] == ""
    assert judged["allow_weight_learning"] is False
    rec = judged["recognition"]
    assert rec.get("primary_score")


def test_normal_regime_keeps_recognizer_picks() -> None:
    judged = risk.judge_rows(
        _rows(),
        lock_dir="W",
        game_dir="W",
        match_id="trap-ok",
        model_probs={"W": 0.62, "D": 0.22, "L": 0.16},
        goal_avg_odds={"0球": 12.0, "1球": 5.0, "2球": 3.5},
        ah_line=-0.5,
        lam_home=1.6,
        lam_away=0.9,
        gate_inputs={
            "ah_line": -0.5,
            "ou_line": 2.5,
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
    assert judged["regime"] == "常规可算"
    assert judged["primary_score"]
    assert judged["explain_snapshot"]["input_version"]
    assert "lam_home" in judged["explain_snapshot"]


def test_tg_refuse_has_no_executable_picks() -> None:
    block = pipe.build_final_judgement(
        {
            "final_first_score": "2-1",
            "final_second_score": "1-0",
            "final_direction": "胜",
            "regime": "拒判观望",
            "trap_gate": {"regime": "拒判观望", "trap_risk": 0.91, "interval": "1-0、2-1"},
        },
        2.5,
    )
    text = "\n".join(pipe.format_final_judgement_lines(block))
    assert block["primary_score"] == ""
    assert block["secondary_score"] == ""
    assert "2-1" not in text
    assert "1-0" not in text
    assert "首选 2-1" not in text and "次选 1-0" not in text
    assert "陷阱门控触发，不出精确比分" in text
    assert "赛果：" in text
    lines = gate.format_trap_gate_tg_lines(
        block["trap_gate"] | {
            "regime": "拒判观望",
            "trap_risk": 0.91,
            "quality_flags": ["missing:ah_line", "missing:snapshot_time"],
        }
    )
    joined = "\n".join(lines)
    assert "拒判观望" in joined
    assert "trap_risk" not in joined
    assert "regime" not in joined
    assert "ah_line" not in joined
    assert "snapshot_time" not in joined
    assert "缺让球盘" in joined
    assert "缺特征快照时间" in joined


def test_poisson_does_not_emit_first_pick() -> None:
    out = engine.predict_match_ml({"lam_h": 1.4, "lam_a": 1.1})
    assert out["available"] is True
    assert out["preferred_score"] == ""
    assert out["top_scores"]


def test_history_audit_skips_unsettled_and_does_not_invent() -> None:
    empty = gate.audit_buckets(gate.audit_records_from_history({}))
    assert empty["available"] is False
    assert empty["log_loss"] is None
    rows = gate.audit_records_from_history({
        "1": {
            "league": "英超",
            "actual_score": "1-0",
            "predicted_score": "1-0",
            "predicted_result": "胜",
            "regime": "常规可算",
            "trap_gate": {
                "league": "英超",
                "regime": "常规可算",
                "expected_total": 2.3,
                "top_k": [{"score": "1-0", "prob": 0.16}],
                "snapshot": {"handicap_bucket": "浅盘", "triggered_traps": []},
            },
        },
        "2": {"league": "英超", "predicted_score": "2-1"},
    })
    assert len(rows) == 1
    filled = gate.audit_buckets(rows)
    assert filled["sample_n"] == 1
    assert filled["log_loss"] is not None


def test_audit_without_history_does_not_invent_numbers() -> None:
    empty = gate.audit_buckets([])
    assert empty["available"] is False
    assert empty["reason"] == "无历史样本"
    assert empty["log_loss"] is None
    assert empty["brier"] is None
    filled = gate.audit_buckets([
        {
            "league": "英超",
            "handicap_bucket": "浅盘",
            "direction_type": "胜",
            "trap_tags": ["无陷阱"],
            "actual_score": "1-0",
            "predicted_score": "1-0",
            "predicted_prob": 0.18,
            "expected_total": 2.4,
            "regime": "常规可算",
        }
    ])
    assert filled["available"] is True
    assert filled["sample_n"] == 1
    assert filled["log_loss"] is not None
    assert "联赛:英超" in filled["buckets"]
