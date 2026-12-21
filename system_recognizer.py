"""系统识别器。首选、次选走 `recognize()`；胜平负只读调用方传入的 API-Football 方向。

锁、概率面、0 球均赔和博弈面不再另判胜平负。缺 API 方向时不补方向、不默认主胜。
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
    level: bool = False
    #: 去水隐含概率差 `P_market_dejuiced - P_jc_dejuiced`，**未舍入**。
    #: 由 `risk_control` 用全仓唯一的去水实现（`HotShortDejuiceClassifier`）算好传入。
    #: 排序用它而不是 `spread`，见 `rank_key` 的 docstring。
    delta_p: Optional[float] = None

    @property
    def spread(self) -> Optional[float]:
        """市均 - 竞彩（原始赔率差）。

        **只作核对列，不再参与跨项比较。** 原始赔率差是量级相关的量：同一场把
        所有赔率乘以 k，各项的绝对差全变、比值不变，拿它排序会让等比缩放后
        的候选顺序整体换人。跨项比较改用 `rank_key`。
        """
        if self.market_odds is None or self.jc_odds is None:
            return None
        return round(self.market_odds - self.jc_odds, 4)

    @property
    def rank_key(self) -> tuple:
        """跨项比较用的排序键：`(-ΔP, -市均去水概率占比)`，两者都与量级无关。

        ## 为什么不再是 `-spread`

        原实现 `(-spread, jc_odds)`：`spread` 是**原始赔率差**，`jc_odds` 是
        **绝对赔率**。两者都随赔率量级变化。同一场整体 ×1.10，绝对差与绝对赔率
        都变，排序结果随之换人——而本场的相对结构一个都没变。

        实测（100 场）：换成 ΔP 之前，等比 ×1.10 / ×0.80 后有 31.7% 的场次首选
        改变，首选从 `2-3` 跳到 `1-2`；换完之后 0/100。

        ## ΔP 为什么天然免疫

        `ΔP = P_market_dejuiced − P_jc_dejuiced`，两侧都是**归一后的份额**。
        整体乘以 k 后 `1/(k·o)` 与其余项同比例缩放，归一后完全抵消，所以 ΔP
        逐位不变（浮点噪声级）。

        ## 兜底键为什么用市均去水占比，末键为什么是比分名

        ΔP 相同时需要第二个键。这里用市均去水份额 `1/market`，等比缩放下
        只差一个正常数因子，次序不变。竞彩隐含概率（`1/jc_odds`）不是排序键：
        反方向里竞彩隐含概率最高者不得锁定首选，缺市均时也不退到竞彩份额。
        两个键都相同时用比分名收口。
        """
        dp = self.delta_p
        first = -(dp if dp is not None else 0.0)
        return (first, -self._dejuiced_share(self.market_odds), self.score)

    @staticmethod
    def _dejuiced_share(odds: Optional[float]) -> float:
        """单项 `1/odds`。**不单独归一**，只用来在同 ΔP 时比大小。

        为什么可以用裸 `1/odds`：`1/(k·o) = (1/k)·(1/o)`，整体只差一个正常数
        因子，同键比较的相对次序不变。它是量级无关的比较量，不是绝对赔率。
        """
        if odds is None or odds <= 1.0:
            return 0.0
        return 1.0 / odds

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
    lock_dir: Optional[str] = None          # 方向锁：'W' / 'D' / 'L'，只作参考
    game_dir: Optional[str] = None          # 博弈面主导方向，只作参考
    api_dir: Optional[str] = None           # API-Football 胜平负：'W' / 'D' / 'L'
    model_probs: Dict[str, float] = field(default_factory=dict)
    goal_avg_odds: Dict[str, float] = field(default_factory=dict)
    short_head_side: Optional[str] = None
    ah_line: Optional[float] = None          # 让球：负数为主队让球，正数为客队让球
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

    def _prob_side(self) -> Optional[str]:
        probs = self.packet.model_probs or {}
        if not probs:
            return None
        best = max(probs.values())
        leaders = [side for side, prob in probs.items() if abs(prob - best) < 1e-12]
        if len(leaders) != 1:
            return None
        return leaders[0]

    def _handicap_side(self) -> Optional[str]:
        """让球盘口指向的一侧。负数为主队让球（胜），正数为客队让球（负），零为平。"""
        number = self.packet.ah_line
        if number is None or isinstance(number, bool):
            return None
        if isinstance(number, str):
            text = number.strip()
            if not text or text == "—":
                return None
            try:
                number = float(text)
            except ValueError:
                return None
        else:
            try:
                number = float(number)
            except (TypeError, ValueError):
                return None
        if number != number or number in (float("inf"), float("-inf")):
            return None
        if number < 0:
            return "W"
        if number > 0:
            return "L"
        return "D"

    def _press_side(self, clean_entries: List[ScoreEntry]) -> Optional[str]:
        """去噪后各方向价差均值。价差 = 市均 − 竞彩，更大的一侧是压赔方向。"""
        buckets: Dict[str, List[float]] = {"W": [], "D": [], "L": []}
        for entry in clean_entries:
            if entry.spread is None or entry.side not in buckets:
                continue
            buckets[entry.side].append(float(entry.spread))
        ranked: List[tuple] = []
        for side, values in buckets.items():
            if not values:
                continue
            ranked.append((sum(values) / len(values), side))
        if not ranked:
            return None
        ranked.sort(key=lambda item: item[0], reverse=True)
        if len(ranked) > 1 and abs(ranked[0][0] - ranked[1][0]) < 1e-9:
            return None
        return ranked[0][1]

    def _direction_checks(self, clean_entries: List[ScoreEntry], base_dir: str) -> Dict[str, Any]:
        """选比分之前核对概率面、让球、去噪压差。不改方向，也不新造降幅。"""
        prob_side = self._prob_side()
        handicap_side = self._handicap_side()
        press_side = self._press_side(clean_entries)
        reads = [side for side in (prob_side, handicap_side, press_side) if side]
        opposed = [side for side in reads if side != base_dir]
        return {
            "prob_side": prob_side,
            "handicap_side": handicap_side,
            "press_side": press_side,
            "upset_risk": base_dir in ("W", "L") and len(opposed) >= 2,
        }

    def _attributions(self) -> List[Dict[str, Any]]:
        """每个比分只有一个本场归属，取识别器用的市热/市短标记。"""
        rows: List[Dict[str, Any]] = []
        seen = set()
        for entry in self.packet.entries:
            if entry.score in seen:
                continue
            seen.add(entry.score)
            if entry.in_hot and not entry.in_short:
                pool = "市热"
            elif entry.in_short and not entry.in_hot:
                pool = "市短"
            elif entry.level and not entry.in_hot and not entry.in_short:
                pool = "中性"
            else:
                pool = ""
            rows.append({
                "score": entry.score,
                "local_pool": pool,
                "local_pool_label": f"本场归属（识别）：{pool or '缺源'}",
            })
        return rows

    def _hedge_score(self, clean_entries: List[ScoreEntry], base_dir: str) -> Optional[str]:
        others = [
            entry for entry in clean_entries
            if entry.side in ("W", "D", "L")
            and entry.side != base_dir
            and entry.jc_odds is not None
        ]
        others.sort(key=lambda entry: entry.rank_key)
        return others[0].score if others else None

    def _api_side(self) -> Optional[str]:
        """胜平负只认调用方写入的 API-Football 方向。"""
        side = str(self.packet.api_dir or "").strip().upper()
        return side if side in ("W", "D", "L") else None

    def recognize(self) -> Dict[str, Any]:
        applied_rules: List[str] = []
        api_side = self._api_side()

        # 1. 缺字段隔离：不补零、不进权重学习。方向不从锁回填。
        if not self.packet.required_fields_present or self.packet.missing_fields:
            return {
                "match_id": self.packet.match_id,
                "status": "blocked_missing_fields",
                "missing_fields": list(self.packet.missing_fields),
                "direction": api_side,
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

        # 3. 胜平负只读 API-Football。锁、概率面、0 球均赔都不改方向。
        s00 = next((e for e in clean_entries if e.score == "0-0"), None)
        s11 = next((e for e in clean_entries if e.score == "1-1"), None)
        base_dir = api_side
        probs = self.packet.model_probs or {}

        # 方向已经定完。生成首选、次选之前核对概率面、让球、去噪压差。
        # 核对只记冷门风险，不改方向。
        checks = self._direction_checks(clean_entries, base_dir or "")
        applied_rules.append("pre_candidate_checks")

        # 4. 只在 API 方向内筛选比分。没有 API 方向就不选首选、次选。
        candidates = (
            [e for e in clean_entries if e.side == base_dir and e.jc_odds is not None]
            if base_dir else []
        )
        candidates.sort(key=lambda e: e.rank_key)

        primary = candidates[0].score if candidates else None
        secondary: Optional[str] = None
        if candidates and len(candidates) > 1:
            first = candidates[0]
            comp = next(
                (c for c in candidates[1:] if c.is_btts != first.is_btts or abs(c.goals - first.goals) == 1),
                candidates[1],
            )
            secondary = comp.score

        if checks["upset_risk"] and primary and secondary and base_dir:
            secondary_entry = next((entry for entry in clean_entries if entry.score == secondary), None)
            if secondary_entry is not None and secondary_entry.side == base_dir:
                secondary = self._hedge_score(clean_entries, base_dir)
                applied_rules.append("upset_risk_split")

        # 主胜防冷熔断：只改次选，不改 API 方向。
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
            # 同向、有竞彩报价的全部候选，顺序与上面选首选/次选用的是同一份。
            # 早退、0.70/0.50 和首选次选的取法都不靠这份名单改。
            "candidate_scores": [entry.score for entry in candidates],
            "explosive_scores": explosive_scores,
            "direction_checks": checks,
            "attributions": self._attributions(),
            "conflicts": self._detect_conflicts(base_dir),
            "allow_weight_learning": True,
            "applied_rules": applied_rules,
        }
