"""终裁入口。每场先量级归一化，再过陷阱门控，最后按四层漏斗写出比分。

连续四式若仍在归因层计算，只能作对照，不能从这里覆盖识别结果。
缺字段不补零。缺市均保持为空，日志写「—」，不用竞彩报价填市均。
执行资格由陷阱门控单独裁决：拒判观望不出首选、次选；高波动需校准仍写出两个精确比分。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from system_recognizer import MatchPacket, ScoreEntry, SystemRecognizer

#: 报告缺值。判据比较不用这个符号。
MISSING = "—"

SIDE_TO_CN = {"W": "胜", "D": "平", "L": "负"}
CN_TO_SIDE = {
    "胜": "W", "平": "D", "负": "L",
    "主胜": "W", "平局": "D", "客胜": "L",
    "home": "W", "draw": "D", "away": "L",
    "W": "W", "D": "D", "L": "L",
}

#: 零封线 / 互有进球线（规格正文第 3 项）。
CLEAN_SHEET_SCORES = ("0-0", "1-0", "2-0", "3-0", "0-1", "0-2", "0-3")
BOTH_SCORE_SCORES = ("1-1", "2-1", "1-2", "2-2", "3-1", "1-3")

#: 概率面「单一方向明显占优」的下沿。规格举例是 >50% 或 >70%，取其中更宽的那条：
#: 唯一最大且严格大于 0.50。闷平防线与虚假平局拦截仍可改方向，静态比分仲裁不行。
DOMINANT_PROB_MIN = 0.50


@dataclass
class MatchScore:
    score: str
    market_odds: Optional[float]
    jc_odds: Optional[float]
    in_short: bool = False
    in_hot: bool = False
    level: bool = False
    early_odds: Optional[float] = None
    live_cs_odds: Optional[float] = None

    @property
    def diff(self) -> Optional[float]:
        """原始赔率差：市均 - 竞彩（正值表示竞彩更低/压赔更紧）"""
        if self.market_odds is None or self.jc_odds is None:
            return None
        return round(self.market_odds - self.jc_odds, 4)

    @property
    def total_goals(self) -> int:
        if "-" not in self.score:
            return 99
        parts = self.score.split("-")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return 99
        return int(parts[0]) + int(parts[1])

    @property
    def side(self) -> str:
        """'W' 主胜, 'D' 平, 'L' 客胜, 'OTHER' 其他"""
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
        if h > a:
            return "W"
        if h == a:
            return "D"
        return "L"


@dataclass
class MatchAuditInput:
    scores: List[MatchScore]
    model_probs: Dict[str, float] = field(default_factory=dict)  # 例如 {"W": 0.5395, "D": 0.22, "L": 0.2405}
    goal_avg_odds: Dict[str, float] = field(default_factory=dict)  # 例如 {"0球": 5.13, "2球": 6.36, "3球": 9.50}
    short_head_side: Optional[str] = None  # 市短头向 'W' / 'D' / 'L'


class SixMatchAuditUpgrader:
    """整合前六场复盘核心规则的比分与方向审计升级器"""

    NOISE_ODDS_MIN = 50.0
    NOISE_GOALS_MIN = 7
    EXPLOSIVE_ODDS_MIN = 15.0
    EXPLOSIVE_ODDS_MAX = 25.0

    def __init__(self, data: MatchAuditInput) -> None:
        self.data = data

    def filter_noise(self) -> Tuple[List[MatchScore], List[MatchScore], List[MatchScore]]:
        cleaned: List[MatchScore] = []
        removed: List[MatchScore] = []
        explosive_pool: List[MatchScore] = []

        for item in self.data.scores:
            odds_vals = [v for v in (item.market_odds, item.jc_odds) if v is not None]
            max_odds = max(odds_vals, default=0.0)
            ref_odds = item.market_odds if item.market_odds is not None else max_odds

            if item.total_goals >= self.NOISE_GOALS_MIN or max_odds >= self.NOISE_ODDS_MIN:
                removed.append(item)
                continue

            cleaned.append(item)
            if self.EXPLOSIVE_ODDS_MIN <= ref_odds <= self.EXPLOSIVE_ODDS_MAX:
                explosive_pool.append(item)

        return cleaned, removed, explosive_pool

    def compute_trimmed_side_stats(self, cleaned: List[MatchScore]) -> Dict[str, Dict[str, float]]:
        result: Dict[str, Dict[str, float]] = {}
        for side in ("W", "D", "L"):
            diffs = [
                it.diff
                for it in cleaned
                if it.side == side and it.diff is not None
            ]
            if not diffs:
                result[side] = {"count": 0.0, "mean_diff": 0.0, "mean_abs_diff": 0.0}
                continue
            result[side] = {
                "count": float(len(diffs)),
                "mean_diff": round(sum(diffs) / len(diffs), 4),
                "mean_abs_diff": round(sum(abs(d) for d in diffs) / len(diffs), 4),
            }
        return result

    def check_zero_goal_alert(self, cleaned: List[MatchScore]) -> bool:
        avg_map = self.data.goal_avg_odds or {}
        zero_avg = avg_map.get("0球")
        if zero_avg is None or not avg_map:
            return False

        is_lowest_avg = abs(zero_avg - min(avg_map.values())) < 1e-6
        s00 = next((it for it in cleaned if it.score == "0-0"), None)
        if not s00 or s00.market_odds is None or s00.jc_odds is None:
            return False

        not_lifted = s00.jc_odds <= s00.market_odds
        return bool(is_lowest_avg and not_lifted)

    def block_false_draw_upset(self, cleaned: List[MatchScore], candidate_dir: str) -> Tuple[str, Optional[str]]:
        if candidate_dir != "D":
            return candidate_dir, None

        low_draws = [it for it in cleaned if it.score in ("0-0", "1-1")]
        all_lifted = len(low_draws) == 2 and all(
            it.jc_odds is not None and it.market_odds is not None and it.jc_odds > it.market_odds
            for it in low_draws
        )
        if not all_lifted:
            return candidate_dir, None

        probs = self.data.model_probs or {}
        fallback_dir = max(
            (k for k in ("W", "L") if k in probs),
            key=lambda k: probs[k],
            default="W",
        )
        return fallback_dir, "触发平局防误触：0-0 与 1-1 均被抬赔放任，阻止虚假平局反超"

    def check_home_win_fuse(self, cleaned: List[MatchScore], current_dir: str) -> bool:
        win_prob = (self.data.model_probs or {}).get("W", 0.0)
        if current_dir != "W" or not (0.50 <= win_prob <= 0.60):
            return False

        short_cnt = sum(1 for it in cleaned if it.in_short)
        hot_cnt = sum(1 for it in cleaned if it.in_hot)
        head_is_d_or_l = self.data.short_head_side in ("D", "L")
        return bool(short_cnt > hot_cnt and head_is_d_or_l)

    def _pick_draw_hedge(self, cleaned: List[MatchScore]) -> str:
        s11 = next((it for it in cleaned if it.score == "1-1" and it.jc_odds is not None), None)
        s00 = next((it for it in cleaned if it.score == "0-0" and it.jc_odds is not None), None)
        if s11 and s00:
            return "1-1" if s11.jc_odds <= s00.jc_odds else "0-0"
        if s11:
            return "1-1"
        if s00:
            return "0-0"
        return "1-1"

    def audit(self, raw_direction: str) -> Dict[str, Any]:
        cleaned, removed, explosive_pool = self.filter_noise()
        stats = self.compute_trimmed_side_stats(cleaned)
        notes: List[str] = []

        if self.check_zero_goal_alert(cleaned):
            notes.append("触发 0球低均赔预警：0球均赔全场最低且 0-0 未抬赔放任")
            return {
                "direction": "D",
                "primary_score": "0-0",
                "secondary_score": "1-1",
                "explosive_candidates": [x.score for x in explosive_pool],
                "trimmed_stats": stats,
                "removed_count": len(removed),
                "notes": notes,
            }

        direction, block_reason = self.block_false_draw_upset(cleaned, raw_direction)
        if block_reason:
            notes.append(block_reason)

        if direction == "D":
            return {
                "direction": "D",
                "primary_score": "1-1",
                "secondary_score": "0-0",
                "explosive_candidates": [x.score for x in explosive_pool],
                "trimmed_stats": stats,
                "removed_count": len(removed),
                "notes": notes,
            }

        side_scores = [
            it for it in cleaned
            if it.side == direction and it.jc_odds is not None
        ]
        # 同差时按比分名。竞彩隐含概率更高（赔率更低）不得锁定首选。
        side_scores.sort(
            key=lambda it: (
                -(it.diff if it.diff is not None else 0.0),
                it.score,
            )
        )

        primary = side_scores[0].score if side_scores else None
        secondary = side_scores[1].score if len(side_scores) > 1 else None

        if self.check_home_win_fuse(cleaned, direction):
            secondary = self._pick_draw_hedge(cleaned)
            notes.append(f"触发主胜防冷熔断：次选拆分平局冷门位 {secondary}，避免双押主胜")

        return {
            "direction": direction,
            "primary_score": primary,
            "secondary_score": secondary,
            "explosive_candidates": [x.score for x in explosive_pool],
            "trimmed_stats": stats,
            "removed_count": len(removed),
            "notes": notes,
        }

    # ------------------------------------------------------------------ #
    # 规格正文四项研判。`audit` 定方向和两个比分，这里给防冷和交叉核对。
    # ------------------------------------------------------------------ #
    def group_structure(self, cleaned: List[MatchScore]) -> Dict[str, Any]:
        """市热 / 市短群组结构：项数、头向、赔率 ≤ 25 的核心压赔落在哪一侧。"""
        def _tally(flag: str) -> Dict[str, int]:
            counts = {"W": 0, "D": 0, "L": 0}
            for item in cleaned:
                if flag == "short" and item.in_short and item.side in counts:
                    counts[item.side] += 1
                if flag == "hot" and item.in_hot and item.side in counts:
                    counts[item.side] += 1
            return counts

        short_counts = _tally("short")
        hot_counts = _tally("hot")
        short_total = sum(short_counts.values())
        hot_total = sum(hot_counts.values())

        def _head(counts: Dict[str, int]) -> Optional[str]:
            if not any(counts.values()):
                return None
            best = max(counts.values())
            leaders = [side for side, count in counts.items() if count == best]
            if len(leaders) != 1:
                return None
            return leaders[0]

        core_counts = {"W": 0, "D": 0, "L": 0}
        for item in cleaned:
            if not item.in_short or item.side not in core_counts:
                continue
            ref = item.market_odds if item.market_odds is not None else item.jc_odds
            if ref is not None and ref <= self.EXPLOSIVE_ODDS_MAX:
                core_counts[item.side] += 1
        return {
            "short_counts": short_counts,
            "hot_counts": hot_counts,
            "short_total": short_total,
            "hot_total": hot_total,
            "short_head": _head(short_counts) or self.data.short_head_side,
            "hot_head": _head(hot_counts),
            "core_head": _head(core_counts),
            "core_counts": core_counts,
        }

    def ladder_extensions(self, cleaned: List[MatchScore]) -> List[str]:
        """同向多进 1 球。核心比分竞彩压赔（差为正）时，把相邻延伸放进防冷。"""
        by_score = {item.score: item for item in cleaned}
        found: List[str] = []
        for item in cleaned:
            if item.diff is None or item.diff <= 0 or item.side not in ("W", "D", "L"):
                continue
            if "-" not in item.score:
                continue
            home_s, away_s = item.score.split("-", 1)
            if not (home_s.isdigit() and away_s.isdigit()):
                continue
            home, away = int(home_s), int(away_s)
            if item.side == "W":
                neighbor = f"{home + 1}-{away}"
            elif item.side == "L":
                neighbor = f"{home}-{away + 1}"
            else:
                neighbor = f"{home + 1}-{away + 1}"
            if neighbor in by_score and neighbor not in found and neighbor != item.score:
                found.append(neighbor)
        return found

    def split_goal_lines(
        self,
        cleaned: List[MatchScore],
        *,
        lam_home: Any = None,
        lam_away: Any = None,
    ) -> Dict[str, Any]:
        """零封线对互有进球线。进球期望与总进球均赔一起看，缺了就写 —。"""
        present = {item.score for item in cleaned}
        clean_sheet = [score for score in CLEAN_SHEET_SCORES if score in present]
        both_score = [score for score in BOTH_SCORE_SCORES if score in present]
        lam_total = _finite_sum(lam_home, lam_away)
        avg = self.data.goal_avg_odds or {}
        low_band = _lowest_goal_band(avg)
        if lam_total is None and low_band is None:
            tendency = None
        elif low_band in ("0球", "1球") or (lam_total is not None and lam_total < 2.2):
            tendency = "零封"
        elif low_band in ("2球", "3球", "4球") or (lam_total is not None and lam_total >= 2.6):
            tendency = "对攻"
        else:
            tendency = "胶着"
        return {
            "clean_sheet": clean_sheet,
            "both_score": both_score,
            "lambda_total": lam_total,
            "low_band": low_band,
            "tendency": tendency,
        }

    def four_dimension(
        self,
        stats: Dict[str, Dict[str, float]],
        group: Dict[str, Any],
        lines: Dict[str, Any],
    ) -> Dict[str, Any]:
        """概率面、市短群、去噪压差、总进球均赔。三至四维同向则收紧，冲突或缺维则放宽防冷。"""
        dims: Dict[str, Optional[str]] = {
            "概率面": dominant_side(self.data.model_probs) or _argmax_side(self.data.model_probs),
            "市短群": group.get("core_head") or group.get("short_head"),
            "去噪压差": _press_side(stats),
            "进球均赔": "D" if lines.get("low_band") == "0球" else None,
        }
        present = {name: side for name, side in dims.items() if side}
        votes: Dict[str, int] = {}
        for side in present.values():
            votes[side] = votes.get(side, 0) + 1
        agreed = max(votes, key=lambda key: votes[key]) if votes else None
        agree_n = votes.get(agreed, 0) if agreed else 0
        missing = [name for name, side in dims.items() if not side]
        widen = agree_n < 3 or bool(missing)
        return {
            "dims": dims,
            "agreed": agreed,
            "agree_n": agree_n,
            "missing": missing,
            "widen_cold": widen,
        }

    def run(
        self,
        raw_direction: str,
        *,
        static_direction: Optional[str] = None,
        lam_home: Any = None,
        lam_away: Any = None,
    ) -> Dict[str, Any]:
        """四步流程。`audit` 的方向与两个比分是合同；这里补研判，并挡住静态逆向覆盖。"""
        raw_side = normalize_side(raw_direction) or "W"
        static_side = normalize_side(static_direction) if static_direction else None
        cleaned, removed, explosive_pool = self.filter_noise()
        audited = self.audit(raw_side)
        notes = list(audited.get("notes") or [])
        direction = str(audited.get("direction") or raw_side)
        blocked_static = False
        dominant = dominant_side(self.data.model_probs)
        zero_goal = any("0球低均赔" in note for note in notes)
        false_draw = any("防误触" in note for note in notes)
        # 闷平、防误触是本规格的方向出口。除此之外，概率面明显占优时
        # 不让静态比分仲裁把主方向改到另一侧。
        if (
            dominant
            and static_side
            and static_side != dominant
            and not zero_goal
            and not false_draw
            and direction != dominant
        ):
            audited = self.audit(dominant)
            notes = list(audited.get("notes") or [])
            direction = str(audited.get("direction") or dominant)
            if direction == dominant:
                notes.append(
                    f"概率面{SIDE_TO_CN[dominant]}占优，静态比分仲裁未逆向覆盖主方向"
                )
                blocked_static = True
        elif (
            dominant
            and static_side
            and static_side != dominant
            and direction == dominant
            and not zero_goal
        ):
            notes.append(
                f"概率面{SIDE_TO_CN[dominant]}占优，静态比分仲裁未逆向覆盖主方向"
            )
            blocked_static = True

        stats = audited.get("trimmed_stats") or self.compute_trimmed_side_stats(cleaned)
        group = self.group_structure(cleaned)
        ladder = self.ladder_extensions(cleaned)
        lines = self.split_goal_lines(cleaned, lam_home=lam_home, lam_away=lam_away)
        resonance = self.four_dimension(stats, group, lines)
        cold = list(audited.get("explosive_candidates") or [])
        for score in ladder:
            if score not in cold:
                cold.append(score)
        fuse = any("防冷熔断" in note for note in notes)
        secondary = audited.get("secondary_score")
        if fuse and secondary and secondary not in cold:
            cold.append(str(secondary))
        if resonance.get("widen_cold"):
            for score in lines.get("clean_sheet") or []:
                if score not in cold and score != audited.get("primary_score"):
                    cold.append(score)
                    break

        pool_note = _pool_completeness(self.data.scores)
        steps = [
            _step_clean(pool_note, removed, explosive_pool),
            _step_direction(direction, notes, stats),
            _step_cross(lines, ladder, group),
            _step_output(direction, audited, cold),
        ]
        return {
            "audit": {**audited, "notes": notes, "direction": direction},
            "removed_scores": [item.score for item in removed],
            "group": group,
            "ladder": ladder,
            "lines": lines,
            "resonance": resonance,
            "cold_cover": cold,
            "steps": steps,
            "blocked_static": blocked_static,
            "pool": pool_note,
        }


def normalize_side(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    return CN_TO_SIDE.get(text) or CN_TO_SIDE.get(text.lower())


def dominant_side(probs: Any) -> Optional[str]:
    """唯一最大且严格大于 50% 才算概率面明显占优。"""
    mapped = _prob_map(probs)
    if not mapped:
        return None
    best = max(mapped.values())
    if best <= DOMINANT_PROB_MIN:
        return None
    leaders = [side for side, prob in mapped.items() if abs(prob - best) < 1e-12]
    if len(leaders) != 1:
        return None
    return leaders[0]


def judge_rows(
    rows: Any,
    *,
    raw_direction: Any = "",
    static_direction: Any = "",
    lock_dir: Any = None,
    game_dir: Any = None,
    match_id: Any = "",
    model_probs: Any = None,
    goal_avg_odds: Any = None,
    short_head_side: Any = None,
    lam_home: Any = None,
    lam_away: Any = None,
    ah_line: Any = None,
    required_fields_present: bool = True,
    missing_fields: Any = None,
    ou_inputs: Any = None,
    gate_inputs: Any = None,
) -> Dict[str, Any]:
    """仲裁每场都调用这里，这里每场都调用 `recognize()`。

    `raw_direction` 与 `static_direction` 不再决定方向。连续四式的建议留在
    调用方的对照日志里。胜平负、亚盘、大小球只读本场 API-Football。
    总进球只进第二层谷值，不顶替大小球。
    """
    del raw_direction, static_direction, goal_avg_odds, ah_line
    scores = scores_from_rows(rows)
    scores = _fill_snapshot_odds(scores, gate_inputs, ou_inputs)
    early_board_missing = True
    try:
        from four_layer_score_funnel import snapshot_cs_boards
        early_board_missing = bool(
            snapshot_cs_boards(_snapshot_fixture_id(gate_inputs, ou_inputs)).get("missing")
        )
    except Exception:  # noqa: BLE001 - 快照读不到就披露早盘缺口
        early_board_missing = True
    wdl_pack: Dict[str, Any] = {}
    ah_pack: Dict[str, Any] = {}
    ou_pack: Dict[str, Any] = {}
    try:
        from ou_tension import (
            read_api_football_ah,
            read_api_football_ou,
            read_api_football_total_goals,
            read_api_football_wdl,
        )
        holders = (
            gate_inputs if isinstance(gate_inputs, dict) else {},
            ou_inputs if isinstance(ou_inputs, dict) else {},
        )
        wdl_pack = read_api_football_wdl(*holders)
        ah_pack = read_api_football_ah(*holders)
        ou_pack = read_api_football_ou(*holders)
        goals_pack = read_api_football_total_goals(*holders)
    except Exception:  # noqa: BLE001 - 读不到就保持缺口
        wdl_pack, ah_pack, ou_pack, goals_pack = {}, {}, {}, {}
    api_side = {"胜": "W", "平": "D", "负": "L"}.get(str(wdl_pack.get("direction") or ""), None)
    api_ah = ah_pack.get("line") if ah_pack.get("line") is not None else None
    if api_ah is None:
        for holder in (
            gate_inputs if isinstance(gate_inputs, dict) else {},
            ou_inputs if isinstance(ou_inputs, dict) else {},
        ):
            market = holder.get("api_football_market") if isinstance(holder.get("api_football_market"), dict) else {}
            if market.get("asian_handicap") is not None:
                try:
                    api_ah = float(market.get("asian_handicap"))
                except (TypeError, ValueError):
                    api_ah = None
                if api_ah is not None:
                    break
    api_ah_home = ah_pack.get("home") if ah_pack.get("available") else None
    api_ah_away = ah_pack.get("away") if ah_pack.get("available") else None
    api_ou_line = ou_pack.get("line") if ou_pack.get("available") else None
    api_ou_over = ou_pack.get("over") if ou_pack.get("available") else None
    api_ou_under = ou_pack.get("under") if ou_pack.get("available") else None
    api_goals = dict(goals_pack.get("total_goals") or {}) if goals_pack.get("available") else {}
    try:
        from four_layer_score_funnel import merge_api_total_goals
        api_goals = merge_api_total_goals(
            api_goals,
            gate_inputs if isinstance(gate_inputs, dict) else {},
            ou_inputs if isinstance(ou_inputs, dict) else {},
        )
    except Exception:  # noqa: BLE001 - 漏斗读档失败时保持已收集的接口档
        api_goals = dict(api_goals)
    missing = [str(item) for item in (missing_fields or []) if str(item or "").strip()]
    present = bool(required_fields_present) and not missing
    head = normalize_side(short_head_side)
    if head is None and present:
        head = _infer_short_head(scores)
    # 去水概率差由全仓唯一实现算出，识别器排序用；缺项保持 None，不补 0。
    delta_p_by_score = _delta_p_by_score(scores)
    packet = MatchPacket(
        match_id=str(match_id or ""),
        entries=[
            ScoreEntry(
                score=item.score,
                market_odds=item.market_odds,
                jc_odds=item.jc_odds,
                in_short=item.in_short,
                in_hot=item.in_hot,
                level=item.level,
                delta_p=delta_p_by_score.get(item.score),
                early_odds=item.early_odds,
                live_cs_odds=item.live_cs_odds,
            )
            for item in scores
        ],
        lock_dir=normalize_side(lock_dir),
        game_dir=normalize_side(game_dir),
        model_probs=_prob_map(model_probs) if present else {},
        goal_avg_odds=api_goals,
        short_head_side=head,
        ah_line=api_ah,
        ah_home=api_ah_home,
        ah_away=api_ah_away,
        ou_line=api_ou_line,
        ou_over=api_ou_over,
        ou_under=api_ou_under,
        api_dir=api_side,
        early_board_missing=early_board_missing,
        required_fields_present=present,
        missing_fields=list(missing),
    )
    from trap_gate_score_engine import (
        apply_regime_route,
        collect_gate_inputs,
        run_trap_gate,
    )
    gate_payload = collect_gate_inputs(gate_inputs if isinstance(gate_inputs, dict) else {})
    gate_payload["ah_line"] = api_ah
    if gate_payload.get("lam_home") is None and lam_home is not None:
        gate_payload["lam_home"] = lam_home
    if gate_payload.get("lam_away") is None and lam_away is not None:
        gate_payload["lam_away"] = lam_away
    if gate_payload.get("model_probs") is None and model_probs is not None:
        gate_payload["model_probs"] = model_probs
    if isinstance(ou_inputs, dict):
        if ou_pack.get("available"):
            gate_payload["ou_line"] = ou_pack.get("line")
            gate_payload["api_football_ou"] = {
                "ou_line": ou_pack.get("line"),
                "ou_over": ou_pack.get("over"),
                "ou_under": ou_pack.get("under"),
                "total_goals": dict(api_goals),
                "source": "api_football",
            }
        elif api_goals:
            gate_payload["api_football_ou"] = {
                "total_goals": dict(api_goals),
                "source": "api_football",
            }
        if gate_payload.get("odds_1x2") is None and ou_inputs.get("odds_1x2") is not None:
            gate_payload["odds_1x2"] = ou_inputs.get("odds_1x2")
    if not gate_payload.get("match_id"):
        gate_payload["match_id"] = match_id
    trap_gate = run_trap_gate(gate_payload, score_rows=rows)
    regime = str(trap_gate.get("regime") or "")
    risk_value = trap_gate.get("trap_risk")
    try:
        risk_number = float(risk_value) if risk_value is not None else None
    except (TypeError, ValueError):
        risk_number = None
    packet.high_volatility = (
        regime in ("高波动需校准", "拒判观望")
        or (risk_number is not None and risk_number >= 0.40)
    )
    packet.trap_risk = risk_number
    recognized = SystemRecognizer(packet).recognize()
    _stamp_static_layers(recognized)
    # 方向只读本场 API-Football 胜平负。识别器、锁、概率面不再另判胜平负。
    direction_cn = str(wdl_pack.get("direction") or "")
    direction = api_side or ""
    recognized["api_football_wdl"] = wdl_pack
    recognized["direction"] = direction or None
    primary = recognized.get("primary_score") or ""
    secondary = recognized.get("secondary_score") or ""
    ou_tension_pack = ou_pack if isinstance(ou_pack, dict) else {}
    recognized["ou_tension"] = ou_tension_pack
    recognized["api_football_ah"] = ah_pack
    recognized["api_football_ou"] = ou_pack
    rules = [str(item) for item in (recognized.get("applied_rules") or [])]
    conflicts = [str(item) for item in (recognized.get("conflicts") or [])]
    notes = _chinese_rule_notes(rules, conflicts, recognized.get("direction_checks"))
    removed = _removed_scores(scores)
    explosive = [str(item) for item in (recognized.get("explosive_scores") or [])]
    status = str(recognized.get("status") or "")
    blocked_lock = any(item.startswith("final_vs_lock") for item in conflicts)
    log_lines = _recognition_log(
        scores,
        removed=removed,
        explosive=explosive,
        notes=notes,
        ah_line=gate_payload.get("ah_line"),
        direction_cn=direction_cn,
        primary=str(primary or ""),
        secondary=str(secondary or ""),
        status=status,
    )
    result = {
        "available": bool(scores) or status == "blocked_missing_fields",
        "override_direction": bool(direction_cn) or status == "blocked_missing_fields",
        "override_scores": status in ("ok", "blocked_missing_fields"),
        "override_secondary": status in ("ok", "blocked_missing_fields"),
        "direction_cn": direction_cn,
        "primary_score": str(primary or ""),
        "secondary_score": str(secondary or ""),
        "cold_cover": list(explosive),
        "notes": notes,
        "log_lines": log_lines,
        "trimmed_stats": {},
        "removed_count": len(removed),
        "removed_scores": removed,
        "steps": list(log_lines),
        "blocked_static": blocked_lock,
        "status": status,
        "allow_weight_learning": bool(recognized.get("allow_weight_learning")),
        "applied_rules": rules,
        "conflicts": conflicts,
        "recognition": recognized,
        "funnel": recognized.get("funnel") or {},
        "ou_tension": ou_tension_pack,
        "research": {},
        "trap_gate": trap_gate,
        "trap_risk": trap_gate.get("trap_risk"),
        "regime": trap_gate.get("regime"),
        "explain_snapshot": trap_gate.get("snapshot") or {},
        "score_interval": trap_gate.get("interval") or "",
    }
    routed = apply_regime_route(result, trap_gate)
    try:
        from handicap_bucket_tags import (
            apply_observe_route,
            full_label_as_dict,
            full_label_from_api_football,
        )
        holders = (
            gate_inputs if isinstance(gate_inputs, dict) else {},
            ou_inputs if isinstance(ou_inputs, dict) else {},
        )
        tag_pack = full_label_as_dict(full_label_from_api_football(*holders))
        routed = apply_observe_route(routed, tag_pack)
    except Exception:  # noqa: BLE001 - 盘口桶读不到就保持缺口，不改首选
        routed["handicap_bucket_tags"] = {
            "bucket_valid": False,
            "missing_reasons": ["接口亚盘未取到"],
            "core_scores": [],
            "hedge_scores": [],
            "writes_first_score": False,
            "candidate_only": True,
        }
    routed["steps"] = list(routed.get("log_lines") or [])
    return routed


def _removed_scores(scores: List[MatchScore]) -> List[str]:
    """与识别器同一条去噪条件，只用于中文日志里的剔除名单。"""
    removed: List[str] = []
    for item in scores:
        odds_vals = [value for value in (item.market_odds, item.jc_odds) if value is not None]
        max_odds = max(odds_vals, default=0.0)
        if item.total_goals >= 7 or max_odds >= 50.0:
            removed.append(item.score)
    return removed


def _side_cn(side: Any) -> str:
    return SIDE_TO_CN.get(str(side or ""), MISSING)


def _chinese_rule_notes(rules: List[str], conflicts: List[str], checks: Any = None) -> List[str]:
    """用户可见的说明。内部规则名留在 `applied_rules`，不写进这句话。"""
    notes: List[str] = []
    for rule in rules:
        if rule == "quarantine_missing_fields":
            notes.append("缺字段隔离，不补零，首选与次选留空；胜平负只读 API-Football")
        elif rule == "zero_goal_low_avg_alert":
            notes.append("0球低均赔预警：0球均赔全场最低且 0-0 竞彩不高于市均")
        elif rule.startswith("prob_surface_protection"):
            notes.append("概率面保护覆盖了初始方向")
        elif rule == "block_false_draw_upset":
            notes.append("平局防误触：0-0 与 1-1 竞彩都高于市均，回退到胜负较高的一侧")
        elif rule == "home_win_cold_fuse":
            notes.append("主胜防冷：次选拆出平局位")
        elif rule == "upset_risk_split":
            notes.append("方向有冷门风险，次选不与首选同押该极端方向")
        elif rule == "four_layer_funnel":
            notes.append("首选与次选按先过滤再四层加权写出")
    if isinstance(checks, dict):
        notes.append(
            "选比分前核对："
            f"概率面 {_side_cn(checks.get('prob_side'))}，"
            f"让球 {_side_cn(checks.get('handicap_side'))}，"
            f"去噪压差 {_side_cn(checks.get('press_side'))}"
        )
    if any(item.startswith("final_vs_lock") for item in conflicts):
        notes.append("终裁方向与方向锁不一致，已记下冲突")
    return notes


def _stamp_static_layers(recognized: Dict[str, Any]) -> None:
    """静态目录并列保留，并标层名。不把静态类型写进本场归属。"""
    rows = recognized.get("attributions")
    if not isinstance(rows, list):
        return
    try:
        import score_matrix_attribution as catalog
    except Exception:  # noqa: BLE001 - 目录模块缺失时只留识别归属
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        tag = catalog.identify_score(str(row.get("score") or ""))
        static = str(tag.matrix_type or "未知")
        row["static_matrix_type"] = static
        row["static_pool_label"] = f"静态基线（31项目录）：{static}"


def _recognition_log(
    scores: List[MatchScore],
    *,
    removed: List[str],
    explosive: List[str],
    notes: List[str],
    ah_line: Any,
    direction_cn: str,
    primary: str,
    secondary: str,
    status: str,
) -> List[str]:
    tag = "[系统识别]"
    dropped = "、".join(removed) or "无"
    kept = "、".join(explosive) or "无"
    gaps = []
    for item in scores:
        if item.market_odds is None:
            gaps.append(f"{item.score} 市均 {MISSING} 竞彩 {_fmt_num(item.jc_odds)}")
    gap_text = "、".join(gaps) if gaps else "无"
    extra = "；".join(notes) if notes else "方向按识别结果写出"
    if status == "blocked_missing_fields":
        extra = "缺字段隔离，不补零，不进权重学习"
    ah = _num(ah_line)
    lines = [
        f"{tag} 第一步 去噪：剔除 {dropped}；有效爆点 {kept}",
        f"{tag} 第二步 主方向 {direction_cn or MISSING}；{extra}",
        f"{tag} 第三步 交叉：缺市均 {gap_text}；亚盘 {_fmt_num(ah) if ah is not None else MISSING}",
        (
            f"{tag} 第四步 输出：方向 {direction_cn or MISSING}；"
            f"首选 {primary or MISSING}；次选 {secondary or MISSING}；"
            f"防冷 {kept}"
        ),
    ]
    return lines


def _delta_p_by_score(scores: List[MatchScore]) -> Dict[str, float]:
    """`{比分: 未舍入 ΔP}`，走全仓唯一的去水实现 `HotShortDejuiceClassifier`。

    识别器用它做跨项排序（见 `ScoreEntry.rank_key`）。缺市均或竞彩的项不进结果，
    调用方拿到 `None` 后按「ΔP 未知」处理——不补 0，也不拿绝对赔率顶替。

    分类器自带的三档剔除（≥50 / ≥7 球）按**定死口径**生效：这些行既不进归一化、
    也不进群组，因此不会出现在返回的 ΔP 里。调用方拿到 `None` 时按「ΔP 未知」
    处理，不补 0，也不拿绝对赔率顶替。
    """
    rows = []
    for item in scores or []:
        if item.market_odds is None or item.jc_odds is None:
            continue
        if item.market_odds <= 1 or item.jc_odds <= 1:
            continue
        rows.append({"score": item.score, "market": item.market_odds, "jc": item.jc_odds})
    if len(rows) < 2:
        return {}
    try:
        from hot_short_dejuice import HotShortDejuiceClassifier, RawScoreOdds
    except Exception:  # noqa: BLE001 - 模块缺失时不给 ΔP，识别器退到稳定兜底键
        return {}
    try:
        # **用分类器现有的池**：总进球 >= 7 或任一侧赔率 >= 50 的行不进归一化，
        # 也不进群组。这是用户定死的口径，不在这里放宽、不在这里另设阈值。
        #
        # 代价是这类行跨过 50 时归一化成员会变、ΔP 随之变；那属于三档绝对规则
        # 的正常后果，由 A5 按「命中集合是否真的变了」排除，不靠这里绕开。
        classifier = HotShortDejuiceClassifier()
        raws = [RawScoreOdds(str(r["score"]), r["market"], r["jc"]) for r in rows]
        result = classifier.classify(raws)
    except Exception:  # noqa: BLE001 - 去水失败不拖垮终裁
        return {}
    return {
        str(item.score): float(item.delta_prob)
        for item in (result.get("items") or [])
        if getattr(item, "delta_prob", None) is not None
    }


def _snapshot_fixture_id(*holders: Any) -> str:
    try:
        from four_layer_score_funnel import _api_fixture_id
    except Exception:  # noqa: BLE001 - 漏斗不可用时不查快照
        return ""
    return _api_fixture_id(*holders)


def _fill_snapshot_odds(scores: List[MatchScore], *holders: Any) -> List[MatchScore]:
    """早盘和临场接口波胆只读本场快照。行上的早盘、竞彩和当前市均都不顶替。"""
    try:
        from four_layer_score_funnel import snapshot_cs_boards
        boards = snapshot_cs_boards(_snapshot_fixture_id(*holders))
    except Exception:  # noqa: BLE001 - 快照读不到就保持缺口
        boards = {"early": {}, "live": {}, "missing": True}
    early = boards.get("early") or {}
    live = boards.get("live") or {}
    for item in scores:
        item.early_odds = early.get(item.score)
        item.live_cs_odds = live.get(item.score)
    return scores


def scores_from_rows(rows: Any) -> List[MatchScore]:
    """仲裁行 → 合同里的比分。认市均/竞彩两套键名，缺一侧就是缺。

    市均缺失时保持空，不用竞彩填进去。0 与不超过 1 的数当作缺报价，
    不把补出来的 0 当成真实赔率继续比较。
    """
    if hasattr(rows, "to_dict"):
        rows = rows.to_dict(orient="records")
    out: List[MatchScore] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        score = _norm_score(row.get("score"))
        if not score:
            continue
        market = _quote(row.get("market_odds", row.get("market_avg", row.get("market"))))
        jc = _quote(row.get("jc_odds", row.get("lottery_odds", row.get("jc"))))
        pool = str(row.get("pool") or row.get("matrix") or "")
        in_short = bool(row.get("in_short")) or pool in ("市短", "short")
        in_hot = bool(row.get("in_hot")) or pool in ("市热", "hot")
        out.append(MatchScore(
            score, market, jc, in_short=in_short, in_hot=in_hot,
        ))
    return _fill_hot_short(out)


def _fill_hot_short(scores: List[MatchScore]) -> List[MatchScore]:
    """行上没标市热/市短时，用全仓唯一的去水概率差分组，不另写一套。"""
    if not scores or any(item.in_short or item.in_hot for item in scores):
        return scores
    rows = []
    for item in scores:
        if item.market_odds is None or item.jc_odds is None:
            continue
        if item.market_odds <= 1 or item.jc_odds <= 1:
            continue
        rows.append({"score": item.score, "market": item.market_odds, "jc": item.jc_odds})
    if len(rows) < 2:
        return scores
    try:
        import blade_deepseek_pipeline as pipe
    except Exception:  # noqa: BLE001 - 分组模块缺失时保持未标注，不猜市热市短
        return scores
    parts = pipe.DeepSeekAnalyzer.split_hot_short(rows)
    short = {str(row.get("score") or "") for row in (parts.get("short") or [])}
    hot = {str(row.get("score") or "") for row in (parts.get("hot") or [])}
    level = {str(row.get("score") or "") for row in (parts.get("edge") or [])}
    for item in scores:
        item.in_short = item.score in short
        item.in_hot = item.score in hot
        item.level = item.score in level
    return scores


def aggregate_score_probs(prob_dict: Any) -> Dict[str, float]:
    """逐比分概率加总成胜/平/负。给不出三向就空字典，调用方写 —。"""
    totals = {"W": 0.0, "D": 0.0, "L": 0.0}
    seen = False
    for key, value in (prob_dict or {}).items() if isinstance(prob_dict, dict) else []:
        number = _num(value)
        side = MatchScore(_norm_score(key), None, None).side
        if number is None or side not in totals or number < 0:
            continue
        totals[side] += number
        seen = True
    grand = sum(totals.values())
    if not seen or grand <= 0:
        return {}
    return {side: totals[side] / grand for side in totals}


def _prob_map(probs: Any) -> Dict[str, float]:
    if not isinstance(probs, dict):
        return {}
    # 已经是胜平负份额（键是方向）时直接收。键是比分时走加总。
    mapped: Dict[str, float] = {}
    score_like = False
    for key, value in probs.items():
        side = normalize_side(key)
        number = _num(value)
        if side and number is not None:
            mapped[side] = number
        elif _norm_score(key) and "-" in _norm_score(key):
            score_like = True
    if mapped and not score_like:
        return mapped
    if score_like:
        return aggregate_score_probs(probs)
    return mapped


def _goal_map(raw: Any) -> Dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, float] = {}
    for key, value in raw.items():
        number = _num(value)
        if number is None:
            continue
        label = _goal_label(key)
        if label:
            out[label] = number
    return out


def _goal_label(key: Any) -> str:
    text = str(key or "").strip()
    lowered = text.lower()
    if lowered.startswith("avg_"):
        lowered = lowered[4:]
    if lowered in ("7+", "7plus"):
        return "7+"
    if text in ("0球", "1球", "2球", "3球", "4球", "5球", "6球", "7+"):
        return text
    if lowered.endswith("球"):
        lowered = lowered[:-1]
    if lowered.isdigit():
        number = int(lowered)
        return "7+" if number >= 7 else f"{number}球"
    return ""


def _infer_short_head(scores: List[MatchScore]) -> Optional[str]:
    counts = {"W": 0, "D": 0, "L": 0}
    for item in scores:
        if item.in_short and item.side in counts and item.total_goals < 7:
            odds_vals = [v for v in (item.market_odds, item.jc_odds) if v is not None]
            if odds_vals and max(odds_vals) >= 50:
                continue
            counts[item.side] += 1
    if not any(counts.values()):
        return None
    best = max(counts.values())
    leaders = [side for side, count in counts.items() if count == best]
    if len(leaders) != 1:
        return None
    return leaders[0]


def _press_side(stats: Dict[str, Dict[str, float]]) -> Optional[str]:
    ranked = []
    for side in ("W", "D", "L"):
        block = stats.get(side) or {}
        if float(block.get("count") or 0) <= 0:
            continue
        ranked.append((float(block.get("mean_diff") or 0.0), side))
    if not ranked:
        return None
    ranked.sort(reverse=True)
    if len(ranked) > 1 and abs(ranked[0][0] - ranked[1][0]) < 1e-9:
        return None
    return ranked[0][1]


def _argmax_side(probs: Any) -> Optional[str]:
    mapped = _prob_map(probs)
    if not mapped:
        return None
    best = max(mapped.values())
    leaders = [side for side, prob in mapped.items() if abs(prob - best) < 1e-12]
    if len(leaders) != 1:
        return None
    return leaders[0]


def _lowest_goal_band(avg: Dict[str, float]) -> Optional[str]:
    if not avg:
        return None
    best = min(avg.values())
    leaders = [label for label, value in avg.items() if abs(value - best) < 1e-6]
    if len(leaders) != 1:
        return None
    return leaders[0]


def _finite_sum(home: Any, away: Any) -> Optional[float]:
    left = _num(home)
    right = _num(away)
    if left is None or right is None:
        return None
    total = left + right
    if total < 0:
        return None
    return total


def _quote(value: Any) -> Optional[float]:
    """赔率。缺值、非数、以及不超过 1 的填充值都视为没有报价。"""
    number = _num(value)
    if number is None or number <= 1.0:
        return None
    return number


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _norm_score(value: Any) -> str:
    text = str(value or "").replace("：", "-").replace(":", "-").strip()
    return text


def _pool_completeness(scores: List[MatchScore]) -> Dict[str, Any]:
    try:
        import blade_deepseek_pipeline as pipe
        options = list(pipe.JCZQ_ALL_OPTIONS)
    except Exception:  # noqa: BLE001 - 清单拿不到就按缺，不编 31 项
        options = []
    have = {item.score for item in scores}
    if not options:
        return {"total": None, "present": len(have), "missing_scores": []}
    missing = [score for score in options if score not in have]
    return {"total": len(options), "present": len(options) - len(missing), "missing_scores": missing}


def _fmt_num(value: Any) -> str:
    number = _num(value)
    if number is None:
        return MISSING
    return f"{number:.2f}"


def _step_clean(pool: Dict[str, Any], removed: List[MatchScore], explosive: List[MatchScore]) -> str:
    total = pool.get("total")
    present = pool.get("present")
    if total:
        head = f"竞彩 31 项到齐 {present}/{total}"
    else:
        head = f"竞彩清单 {MISSING}"
    missing = pool.get("missing_scores") or []
    gap = "、".join(missing[:8]) if missing else "无"
    if missing and len(missing) > 8:
        gap += f" 等 {len(missing)} 项"
    dropped = "、".join(item.score for item in removed) or "无"
    kept = "、".join(item.score for item in explosive) or "无"
    return f"第一步 去噪：{head}；缺项 {gap}；剔除 {dropped}；有效爆点 {kept}"


def _step_direction(direction: str, notes: List[str], stats: Dict[str, Dict[str, float]]) -> str:
    parts = []
    for side in ("W", "D", "L"):
        block = stats.get(side) or {}
        count = float(block.get("count") or 0)
        if count <= 0:
            parts.append(f"{SIDE_TO_CN[side]} 均差 {MISSING} 偏离度 {MISSING}")
        else:
            parts.append(
                f"{SIDE_TO_CN[side]} 均差 {_fmt_num(block.get('mean_diff'))}"
                f" 偏离度 {_fmt_num(block.get('mean_abs_diff'))}"
            )
    extra = "；".join(notes) if notes else "平局防线未触发"
    return f"第二步 主方向 {SIDE_TO_CN.get(direction, MISSING)}；去噪后 {'；'.join(parts)}；{extra}"


def _step_cross(lines: Dict[str, Any], ladder: List[str], group: Dict[str, Any]) -> str:
    tendency = lines.get("tendency") or MISSING
    lam = lines.get("lambda_total")
    lam_text = _fmt_num(lam) if lam is not None else MISSING
    band = lines.get("low_band") or MISSING
    extend = "、".join(ladder) if ladder else "无"
    short_head = SIDE_TO_CN.get(str(group.get("short_head") or ""), MISSING)
    hot_head = SIDE_TO_CN.get(str(group.get("hot_head") or ""), MISSING)
    core = SIDE_TO_CN.get(str(group.get("core_head") or ""), MISSING)
    return (
        f"第三步 交叉：零封/对攻倾向 {tendency}；进球期望 {lam_text}；"
        f"最低均赔档 {band}；同向延伸 {extend}；"
        f"市短群指向 {short_head}；市热群指向 {hot_head}；核心压赔 {core}"
    )


def _step_output(direction: str, audited: Dict[str, Any], cold: List[str]) -> str:
    primary = audited.get("primary_score") or MISSING
    secondary = audited.get("secondary_score") or MISSING
    cover = "、".join(cold) if cold else "无"
    return (
        f"第四步 输出：方向 {SIDE_TO_CN.get(direction, MISSING)}；"
        f"首选 {primary}；次选 {secondary}；防冷 {cover}"
    )


def _chinese_log(
    ran: Dict[str, Any],
    *,
    ah_line: Any,
    direction_cn: str,
    primary: str,
    secondary: str,
) -> List[str]:
    tag = "[核心风控]"
    lines = [f"{tag} {step}" for step in (ran.get("steps") or [])]
    ah = _num(ah_line)
    lines.append(f"{tag} 亚盘 { _fmt_num(ah) if ah is not None else MISSING }")
    resonance = ran.get("resonance") or {}
    dims = resonance.get("dims") or {}
    dim_text = "、".join(
        f"{name} {SIDE_TO_CN.get(side, MISSING) if side else MISSING}"
        for name, side in dims.items()
    ) or MISSING
    agree = resonance.get("agree_n")
    agreed = SIDE_TO_CN.get(str(resonance.get("agreed") or ""), MISSING)
    lines.append(
        f"{tag} 四维共振 {dim_text}；同向 {agree if agree else 0} 维（{agreed}）；"
        f"{'放宽防冷' if resonance.get('widen_cold') else '收紧首选与次选'}"
    )
    lines.append(
        f"{tag} 判定 方向 {direction_cn or MISSING} 首选 {primary or MISSING} "
        f"次选 {secondary or MISSING} 防冷 "
        f"{'、'.join(ran.get('cold_cover') or []) or '无'}"
    )
    return lines
