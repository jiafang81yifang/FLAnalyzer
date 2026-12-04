"""五阶批判性逻辑绞杀引擎（用户 2026-12-04 给定，逐字实现）。

本模块是**全仓唯一**产出「主推赛果 / 首选波胆 / 次选波胆」的地方。其它任何
路径若也要给出这三个结论，一律改为消费本引擎的 `execute()` 返回，或删除。

纯函数、无副作用、不联网、不读时钟，可被 `scripts/build_single_file.py`
内嵌进单文件版本。
"""
from dataclasses import dataclass

# ruff: noqa: RUF059, SIM102
# `_stage5_shortfall_game_scoring` 里 `h, a, res, total_goals = ...` 的 `h` / `a`
# 未被使用，`_stage3_trap_counter_kill` 的嵌套 if 也不合并：这两处都是**用户给定
# 代码的原文**，逐字照抄是本模块的硬约束（改一个字就会让用户样例失配）。
# 该文件只在上面这一行声明豁免，别处照常检查。


@dataclass
class MatchContextV2:
    """单场比赛的市场、风控及【市热·市短分布】全维度上下文"""
    candidates_15: list[str]                   # A1阶段筛选出的15个初始比分
    poisson_probs: dict[str, float]            # 各比分的泊松基础概率 {"1-0": 0.12, ...}

    # --- 1. 庄家基础敞口 ---
    max_exposure_dir: str                      # 庄家最大敞口方向: 'home', 'away', 'draw', 'neutral'
    hot_score: str                             # 资金最集中的单一高危比分，如 "2-0"
    defense_focus: str                         # 庄家防守重点: 'home_win', 'away_win', 'draw', 'neutral'

    # --- 2. 新增：【市热 · 市短分布】核心数据 ---
    market_heat_dirs: list[str]                # 市热方向（必发/市场资金过度拥挤的方向），如 ['home'] 或 ['away', 'over']
    market_heat_scores: list[str]              # 市热比分（交易量占比极高、庄家盈亏为深负的比分），如 ['2-0', '2-1']
    market_short_dirs: list[str]               # 市短方向（资金极度冷清、庄家正盈利最大的方向），如 ['draw', 'under']
    market_short_scores: list[str]             # 市短比分（市场交易盲区但庄家盈亏最丰厚的比分），如 ['0-0', '1-1']
    heat_concentration_ratio: float = 0.0      # 市热集中度 (0.0~1.0)，如 >0.65 代表极度过热，触发"全向熔断"

    # --- 3. 盘口与陷阱信号 ---
    ou_line: float = 2.5                       # 大小球盘口，如 1.5, 2.5
    over_odds: float = 1.90                    # 大球即时赔率
    ah_trajectory: str = 'neutral'             # 亚指轨迹: 'home_strengthen', 'home_weaken', 'neutral'
    ou_trajectory: str = 'neutral'             # 大小球轨迹: 'over_strengthen', 'under_strengthen', 'neutral'
    is_trap: bool = False                      # 陷阱预警信号
    is_knockout_second_leg: bool = False       # 淘汰赛次回合保守修正
    famous_side_in_blind: str | None = None # 数据真空期名气更占优的一方: 'home', 'away', None


class CriticalMatrixEngineV2:
    """五阶批判性逻辑绞杀引擎（整合市热·市短博弈分布）"""

    def __init__(self, ctx: MatchContextV2):
        self.ctx = ctx
        self.logs: list[str] = []

    @staticmethod
    def _parse_score(score: str) -> tuple[int, int, str, int]:
        """解析比分 -> (主队进球, 客队进球, 胜平负结果, 总进球数)"""
        h, a = map(int, score.split('-'))
        res = 'home' if h > a else ('away' if h < a else 'draw')
        return h, a, res, h + a

    def _stage1_exposure_circuit_breaker(self, pool: list[str]) -> list[str]:
        """第一刀：敞口熔断（证伪原则 - 斩断庄家死穴）"""
        survived = []
        target_kill_dir = self.ctx.max_exposure_dir

        if target_kill_dir == 'neutral' and self.ctx.famous_side_in_blind:
            target_kill_dir = self.ctx.famous_side_in_blind
            self.logs.append(f"[第一刀-盲牌熔断] 触发名气重力逆向，锁定隐形敞口: {target_kill_dir}")

        for sc in pool:
            _, _, res, _ = self._parse_score(sc)
            if sc == self.ctx.hot_score:
                continue
            if target_kill_dir in ('home', 'away', 'draw') and res == target_kill_dir:
                continue
            survived.append(sc)

        self.logs.append(f"[第一刀-敞口熔断] 斩杀敞口 {target_kill_dir} 及热点 {self.ctx.hot_score}，剩余 {len(survived)} 个")
        return survived

    def _stage2_market_heat_purge(self, pool: list[str]) -> list[str]:
        """第二刀：【新增】市热剿杀（群聚效应证伪 - 逃离散户踩踏火坑）"""
        survived = []
        # 判断是否触发"极度市热核爆" (市热集中度 >= 60%)
        extreme_heat = self.ctx.heat_concentration_ratio >= 0.60

        for sc in pool:
            _, _, res, total_goals = self._parse_score(sc)

            # 1. 无条件清除"市热比分"（庄家盈亏深度负值区）
            if sc in self.ctx.market_heat_scores:
                continue

            # 2. 若某方向处于极度市热状态，直接封杀该方向所有比分
            if extreme_heat:
                if res in self.ctx.market_heat_dirs:
                    continue
                if 'over' in self.ctx.market_heat_dirs and total_goals > self.ctx.ou_line:
                    continue
                if 'under' in self.ctx.market_heat_dirs and total_goals < self.ctx.ou_line:
                    continue

            survived.append(sc)

        # 安全阀：防止过度绞杀导致空池
        if not survived:
            survived = [sc for sc in pool if sc not in self.ctx.market_heat_scores] or pool
            self.logs.append("[第二刀-市热安全阀] 极端市热剔除后触发回退保护")

        self.logs.append(f"[第二刀-市热剿杀] 清除市热比分 {self.ctx.market_heat_scores} (极度过热={extreme_heat})，剩余 {len(survived)} 个: {survived}")
        return survived

    def _stage3_trap_counter_kill(self, pool: list[str]) -> list[str]:
        """第三刀：陷阱反杀（逆向原则 - 刺穿超低水诱盘）"""
        survived = []
        is_over_trap = (self.ctx.ou_line <= 2.0 and self.ctx.over_odds <= 1.40) or \
                       (self.ctx.is_trap and self.ctx.ou_trajectory == 'over_strengthen')

        for sc in pool:
            _, _, res, total_goals = self._parse_score(sc)

            # 反杀超低水大球诱盘
            if is_over_trap and total_goals >= 2:
                continue

            # 识别"高水阻上"密码，防止误杀经济型小胜
            if self.ctx.max_exposure_dir == 'away' and self.ctx.ah_trajectory == 'home_weaken':
                if res == 'home' and total_goals > 2:
                    continue

            survived.append(sc)

        if not survived:
            survived = [sc for sc in pool if self._parse_score(sc)[3] <= 2] or pool
            self.logs.append("[第三刀-陷阱安全阀] 回退至总进球<=2防线")

        self.logs.append(f"[第三刀-陷阱反杀] 大球诱盘={is_over_trap}，剩余 {len(survived)} 个: {survived}")
        return survived

    def _stage4_cost_precision_trim(self, pool: list[str]) -> list[str]:
        """第四刀：成本精算（止损原则 - 剔除高赔付失控互捅局）"""
        survived = []
        for sc in pool:
            h, a, _, total_goals = self._parse_score(sc)
            if total_goals >= 4 or abs(h - a) >= 3:
                continue
            if self.ctx.is_knockout_second_leg and total_goals >= 3:
                continue
            survived.append(sc)

        final_pool = survived if survived else pool
        self.logs.append(f"[第四刀-成本精算] 锁定低赔付控场区间，剩余 {len(final_pool)} 个: {final_pool}")
        return final_pool

    def _stage5_shortfall_game_scoring(self, pool: list[str]) -> list[tuple[str, float, str]]:
        """第五步：博弈寻优（注入【市短分布】强力加权，锁定庄家利润最大化区）"""
        scored_candidates = []

        for sc in pool:
            h, a, res, total_goals = self._parse_score(sc)
            base_prob = self.ctx.poisson_probs.get(sc, 0.05)

            # 压低纯自然概率权重（仅占30%基础分），将主导权交给博弈结构与市短分布
            score_val = base_prob * 100 * 0.30
            tags = []

            # 1. 【市短比分】精准命中 (+60分核弹级加权 - 庄家利润最丰厚的盲区)
            if sc in self.ctx.market_short_scores:
                score_val += 60.0
                tags.append("市短盲区黄金比分")

            # 2. 【市短方向】匹配 (+40分加权 - 资金断层保护区)
            in_short_dir = False
            if res in self.ctx.market_short_dirs:
                in_short_dir = True
            if 'under' in self.ctx.market_short_dirs and total_goals < self.ctx.ou_line:
                in_short_dir = True
            if 'over' in self.ctx.market_short_dirs and total_goals > self.ctx.ou_line:
                in_short_dir = True

            if in_short_dir:
                score_val += 40.0
                tags.append("契合市短利润区")

            # 3. 庄家防守重点匹配 (+45分)
            if (self.ctx.defense_focus == 'draw' and res == 'draw') or \
               (self.ctx.defense_focus == 'home_win' and res in ('home', 'draw')) or \
               (self.ctx.defense_focus == 'away_win' and res in ('away', 'draw')):
                score_val += 45.0
                tags.append("防守重点覆盖")

            # 4. 博弈形态定性（三盘通杀 vs 弃卒保车）
            if total_goals == 0:
                score_val += 35.0
                tags.append("三盘通杀核弹")
            elif total_goals == 1 and res != self.ctx.max_exposure_dir:
                score_val += 30.0
                tags.append("一剑封喉冷门")
            elif sc == "1-1" and self.ctx.ou_line <= 1.5:
                score_val += 32.0
                tags.append("弃卒保车均衡")

            # 若残余池中仍残留非极端市热方向，进行隐性惩罚 (-25分)
            if res in self.ctx.market_heat_dirs:
                score_val -= 25.0
                tags.append("市热残余降权")

            tag_str = " + ".join(tags) if tags else "常规博弈留存"
            scored_candidates.append((sc, round(score_val, 2), tag_str))

        scored_candidates.sort(key=lambda x: x[1], reverse=True)
        return scored_candidates

    def execute(self) -> dict:
        """执行五阶批判性绞杀全管线"""
        p1 = self._stage1_exposure_circuit_breaker(self.ctx.candidates_15)
        p2 = self._stage2_market_heat_purge(p1)
        p3 = self._stage3_trap_counter_kill(p2)
        p4 = self._stage4_cost_precision_trim(p3)
        ranked = self._stage5_shortfall_game_scoring(p4)

        primary = ranked[0] if len(ranked) >= 1 else ("0-0", 0.0, "系统兜底")
        secondary = ranked[1] if len(ranked) >= 2 else ("1-1", 0.0, "系统兜底")

        # 终极一致性锁死：由首选波胆反向推导唯一主推赛果
        _, _, primary_res, _ = self._parse_score(primary[0])
        res_map = {'home': '胜', 'draw': '平', 'away': '负'}

        return {
            "主推赛果": res_map[primary_res],
            "首选波胆": primary[0],
            "首选博弈定性": primary[2],
            "次选波胆": secondary[0],
            "次选博弈定性": secondary[2],
            "完整推演排序": ranked,
            "五阶绞杀日志": self.logs
        }
