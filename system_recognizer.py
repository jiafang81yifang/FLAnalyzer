"""2026-12-14 系统识别器。终裁每场的方向、首选、次选都走 `recognize()`。

阈值、早退顺序和返回字段按行为合同，不在这里改。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ScoreEntry:
    score: str
    market_odds: Optional[float]
    jc_odds: Optional[float]
    in_short: bool = False
    in_hot: bool = False

    @property
    def spread(self) -> Optional[float]:
        """市均 - 竞彩（正值表示竞彩更低/压赔更紧）"""
        if self.market_odds is None or self.jc_odds is None:
            return None
        return round(self.market_odds - self.jc_odds, 4)

    @property
    def goals(self) -> int:
        if "-" not in self.score:
            return 99
        parts = self.score.split("-")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return 99
        return int(parts[0]) + int(parts[1])

    @property
    def side(self) -> str:
        if self.score.startswith("胜"):
            return "W"
        if self.score.startswith("平"):
            return "D"
        if self.score.startswith("负"):
            return "L"
        if "-" not in self.score:
            return "OTHER"
        parts = self.score.split("-")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return "OTHER"
        h, a = int(parts[0]), int(parts[1])
        return "W" if h > a else ("D" if h == a else "L")

    @property
    def is_btts(self) -> bool:
        if "-" not in self.score:
            return False
        parts = self.score.split("-")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return False
        return int(parts[0]) > 0 and int(parts[1]) > 0


@dataclass
class MatchPacket:
    match_id: str
    entries: List[ScoreEntry]
    lock_dir: Optional[str] = None          # 方向锁：'W' / 'D' / 'L'
    game_dir: Optional[str] = None          # 博弈面主导方向
    model_probs: Dict[str, float] = field(default_factory=dict)
    goal_avg_odds: Dict[str, float] = field(default_factory=dict)
    short_head_side: Optional[str] = None
    required_fields_present: bool = True
    missing_fields: List[str] = field(default_factory=list)


class SystemRecognizer:
    """将去噪、概率面保护、平局防误触、0球预警与互补选码写入系统识别"""

    def __init__(self, packet: MatchPacket) -> None:
        self.packet = packet

    def _detect_conflicts(self, final_dir: str) -> List[str]:
        conflicts: List[str] = []
        probs = self.packet.model_probs or {}
        prob_dir = max(probs.items(), key=lambda kv: kv[1])[0] if probs else None

        if self.packet.lock_dir and final_dir != self.packet.lock_dir:
            conflicts.append(f"final_vs_lock({final_dir}!={self.packet.lock_dir})")
        if self.packet.game_dir and final_dir != self.packet.game_dir:
            conflicts.append(f"final_vs_game({final_dir}!={self.packet.game_dir})")
        if prob_dir and final_dir != prob_dir:
            conflicts.append(f"final_vs_prob({final_dir}!={prob_dir})")
        return conflicts

    def recognize(self) -> Dict[str, Any]:
        applied_rules: List[str] = []

        # 1. 缺字段隔离：不补零、不改方向锁、不进权重学习
        if not self.packet.required_fields_present or self.packet.missing_fields:
            return {
                "match_id": self.packet.match_id,
                "status": "blocked_missing_fields",
                "missing_fields": list(self.packet.missing_fields),
                "direction": self.packet.lock_dir,
                "primary_score": None,
                "secondary_score": None,
                "allow_weight_learning": False,
                "applied_rules": ["quarantine_missing_fields"],
            }

        # 2. 噪音清洗（剔除 >=50 赔率或 >=7 球远端项，保留 15~25 爆点池）
        clean_entries: List[ScoreEntry] = []
        explosive_scores: List[str] = []
        for e in self.packet.entries:
            max_o = max([x for x in (e.market_odds, e.jc_odds) if x is not None], default=0.0)
            if e.goals >= 7 or max_o >= 50.0:
                continue
            clean_entries.append(e)
            ref_o = e.market_odds if e.market_odds is not None else max_o
            if 15.0 <= ref_o <= 25.0:
                explosive_scores.append(e.score)
        applied_rules.append("noise_filter_50_or_7goals")

        # 3. 0球低均赔闷平防线检查
        avg_map = self.packet.goal_avg_odds or {}
        zero_avg = avg_map.get("0球")
        s00 = next((e for e in clean_entries if e.score == "0-0"), None)
        s11 = next((e for e in clean_entries if e.score == "1-1"), None)

        if (
            zero_avg is not None
            and avg_map
            and abs(zero_avg - min(avg_map.values())) < 1e-6
            and s00
            and s00.market_odds is not None
            and s00.jc_odds is not None
            and s00.jc_odds <= s00.market_odds
        ):
            applied_rules.append("zero_goal_low_avg_alert")
            final_dir = "D"
            return {
                "match_id": self.packet.match_id,
                "status": "ok",
                "direction": final_dir,
                "primary_score": "0-0",
                "secondary_score": "1-1" if s11 else None,
                "explosive_scores": explosive_scores,
                "conflicts": self._detect_conflicts(final_dir),
                "allow_weight_learning": True,
                "applied_rules": applied_rules,
            }

        # 4. 确定初始方向并执行概率面保护与平局防误触
        base_dir = self.packet.lock_dir or self.packet.game_dir or "W"
        probs = self.packet.model_probs or {}
        if probs:
            top_side, top_prob = max(probs.items(), key=lambda kv: kv[1])
            short_cnt = sum(1 for e in clean_entries if e.in_short)
            hot_cnt = sum(1 for e in clean_entries if e.in_hot)
            if top_prob >= 0.70 or (top_prob >= 0.50 and short_cnt <= hot_cnt + 3):
                if base_dir != top_side:
                    base_dir = top_side
                    applied_rules.append(f"prob_surface_protection({top_prob:.1%})")

        # 平局防误触：若判平但 0-0 与 1-1 均被竞彩抬赔放任，回退到概率面更高的胜/负方向
        if base_dir == "D" and s00 and s11:
            both_lifted = (
                s00.jc_odds is not None and s00.market_odds is not None and s00.jc_odds > s00.market_odds
                and s11.jc_odds is not None and s11.market_odds is not None and s11.jc_odds > s11.market_odds
            )
            if both_lifted:
                base_dir = max(
                    (k for k in ("W", "L") if k in probs),
                    key=lambda k: probs[k],
                    default="W",
                )
                applied_rules.append("block_false_draw_upset")

        # 5. 按方向筛选核心比分（兼顾零封/对攻互补与主胜防冷熔断）
        candidates = [e for e in clean_entries if e.side == base_dir and e.jc_odds is not None]
        candidates.sort(
            key=lambda e: (
                -(e.spread if e.spread is not None else 0.0),
                e.jc_odds if e.jc_odds is not None else 999.0,
            )
        )

        primary = candidates[0].score if candidates else None
        secondary: Optional[str] = None
        if candidates and len(candidates) > 1:
            first = candidates[0]
            comp = next(
                (c for c in candidates[1:] if c.is_btts != first.is_btts or abs(c.goals - first.goals) == 1),
                candidates[1],
            )
            secondary = comp.score

        # 主胜防冷熔断：W 概率在 50%~60% 且市短 > 市热且市短头向为 D/L 时，次选拆出平局位
        win_prob = probs.get("W", 0.0)
        short_cnt = sum(1 for e in clean_entries if e.in_short)
        hot_cnt = sum(1 for e in clean_entries if e.in_hot)
        if (
            base_dir == "W"
            and 0.50 <= win_prob <= 0.60
            and short_cnt > hot_cnt
            and self.packet.short_head_side in ("D", "L")
        ):
            secondary = "1-1" if s11 else ("0-0" if s00 else secondary)
            applied_rules.append("home_win_cold_fuse")

        return {
            "match_id": self.packet.match_id,
            "status": "ok",
            "direction": base_dir,
            "primary_score": primary,
            "secondary_score": secondary,
            "explosive_scores": explosive_scores,
            "conflicts": self._detect_conflicts(base_dir),
            "allow_weight_learning": True,
            "applied_rules": applied_rules,
        }
