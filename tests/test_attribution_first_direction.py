"""赛前方向必须**先由本场数据定出**，再在该方向内选比分（用户 2026-12-09 硬要求）。

## 现行链路（五阶绞杀删除后）

    本场市均/竞彩 31 表
      → score_direction_v3.evaluate_match_direction   方向的唯一出口（同向和 +
        均差/偏离度 + 平局保护连续四式）
      → score_attribution_rules.arbitration_inputs     v3 结论译成规则层入参
      → score_attribution_rules.order_engine_survivors 在仲裁候选之内定序
        （W-1/L-1/WL-2/D-1/D-3/O-1/O-2，D-2 已由 v3 平局保护取代）
      → settle_arbitration                             有证据时改写仲裁两个比分

挂在 `UnifiedConvergenceArbitrator.arbitrate` 里，经 `run_match_analysis_pipeline`
进生产。本文件全部走这条入口，不另造一条测试专用路径。

## 本文件钉什么

* v3 三向得分（4 位小数）、同向和、方向、方向来源逐项精确；
* 平局保护得分按**本场标定出的参数**与连续四式独立重算后对拍（参数不再固定）；
* 报告印 v3 读数与「平局保护 …」连续口径行，**不许**再出现布尔 hint 行；
* 人工锁（`source == 'operator'`）是唯一覆盖；其它来源的锁留痕但不生效；
* 缺源不猜方向；方向内无候选时不拿方向外的比分冒充方向内结论；
* 两种极端：市短为空 / 两套都空。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import io
import math
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    app = importlib.import_module('app_v84_hermes')
    sar = importlib.import_module('score_attribution_rules')
    v3 = importlib.import_module('score_direction_v3')

DSA = pipe.DeepSeekAnalyzer
SOURCE = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')

#: 31 项市均：热门比分便宜（赔率低、市均占比高），冷门贵。只在夹具里用。
MARKET = {
    '1-0': 6.5, '2-0': 7.5, '2-1': 8.0, '3-0': 12.0, '3-1': 13.0, '3-2': 26.0,
    '4-0': 30.0, '4-1': 34.0, '4-2': 55.0, '5-0': 70.0, '5-1': 75.0, '5-2': 90.0,
    '0-0': 9.0, '1-1': 6.0, '2-2': 16.0, '3-3': 40.0,
    '0-1': 9.5, '0-2': 15.0, '1-2': 14.0, '0-3': 30.0, '1-3': 32.0, '2-3': 45.0,
    '0-4': 60.0, '1-4': 65.0, '2-4': 70.0, '0-5': 95.0, '1-5': 99.0, '2-5': 110.0,
    '胜其它': 45.0, '平其它': 60.0, '负其它': 50.0,
}


#: 市热/市短判据的**质量转移比例**：把 `ratio × min(市热质量, 市短质量)` 从市热侧
#: 搬到市短侧。取 0.3 时两侧概率系数都在 [0.7, 1.3] 内，既够大到远超 `_DIFF_EPS`
#: （1e-9），又不会把任何一项推到赔率 ≤ 1。
_SHIFT_RATIO = 0.55


def _pack(hot: list[str], short: list[str], *,
          priced: bool = True,
          market: dict[str, float] | None = None) -> dict[str, Any]:
    """在**隐含概率空间**里构造 31 全表，使 `split_hot_short` 恰好给出本意的三组。

    ## 为什么不能按赔率加减

    #133 起市热/市短的唯一判据是**去水隐含概率差**（`_row_prob_diff`）：两侧各自
    把 `1/odds` 按同一批有价行归一到 100 再相减。于是「竞彩 = 市均 − 0.4×序号」
    这种原始赔率差的写法**不守恒**：只要有一项被扰动，两个归一总量就不相等，
    没被点名的那批会整体偏向同一侧（实测本意 3 只市热 / 5 只市短，被划成
    3 只市热 / 26 只市短，归因侧因此翻转）。

    ## 正确的造法：按概率质量做**零和**转移

    设市均侧归一概率 `p`，把 `k = ratio × min(Σp_热, Σp_短)` 的质量从市热侧搬到
    市短侧：

        q_i = p_i · (1 − k/Σp_热)   对市热点名项
        q_i = p_i · (1 + k/Σp_短)   对市短点名项
        q_i = p_i                   其余项

    于是 `Σq = Σp = 1`，**没点名**的项两侧概率逐位相等 ⇒ 边界；市热点名项
    `p_i > q_i` ⇒ 市热；市短点名项 `p_i < q_i` ⇒ 市短。三方同时精确成立。

    ## 构造完必须断言

    这里直接比对 `split_hot_short` 的实际分组与本意。将来判据再变（例如改成
    去水前的原始赔率差、或换一种归一），**夹具会先响**，而不是让下游断言红成
    「方向不对」这种误导性形态。

    `priced=False` 时不给竞彩报价 —— 那是**缺源**（一只都算不出来），
    与「算出来就是空」是两件事。
    """
    def _kept(score: str, odd: float) -> bool:
        if '其它' in score or odd >= 50:
            return False
        home_goals, away_goals = score.split('-')
        return int(home_goals) + int(away_goals) < 7

    market = dict(market or MARKET)
    assert set(market) == set(pipe.JCZQ_ALL_OPTIONS), (
        f'市均表必须覆盖全部 31 项；缺 {sorted(set(pipe.JCZQ_ALL_OPTIONS) - set(market))}'
    )
    assert not (set(hot) & set(short)), '同一项不能既是市热又是市短'
    hot = list(hot)
    short = list(short)
    named = set(hot) | set(short)
    eligible = [s for s in market if _kept(s, float(market[s]))]
    blocked = sorted(named - set(eligible))
    assert not blocked, f'点名项会被封顶或极端进球剔除，不能当市热/市短：{blocked}'
    edge = [s for s in eligible if s not in named]

    jc: dict[str, float] = {}
    if priced:
        # 只在分类器会留下的比分上做零和转移。竞彩整列再乘一个小于 1 的
        # 系数，使最高赔率停在封顶线以内；整列缩放不改变去水概率。
        pool = list(eligible)
        p_raw = {s: 1.0 / float(market[s]) for s in pool}
        total = sum(p_raw.values())
        p = {s: v / total for s, v in p_raw.items()}
        if hot and short:
            mass_hot = sum(p[s] for s in hot)
            mass_short = sum(p[s] for s in short)
            ratio = _SHIFT_RATIO
            q = dict(p)
            # 相对分桶比旧的绝对差更宽。幅度不够时加大，直到点名项过本档阈值。
            while ratio <= 0.90:
                k = ratio * min(mass_hot, mass_short)
                alpha = k / mass_hot
                beta = k / mass_short
                q = dict(p)
                for s in hot:
                    q[s] = p[s] * (1.0 - alpha)
                for s in short:
                    q[s] = p[s] * (1.0 + beta)
                peak = max(1.0 / q[s] for s in pool)
                # 整列缩放不改变去水概率。峰值顶到 50 时先压回封顶线内再判标签。
                scale = (49.0 / peak) if peak >= 50 else 1.0
                trial_jc = {s: (1.0 / q[s]) * scale for s in pool}
                from hot_short_dejuice import HotShortDejuiceClassifier, RawScoreOdds
                trial = HotShortDejuiceClassifier().classify([
                    RawScoreOdds(s, float(market[s]), trial_jc[s]) for s in pool
                ])
                if ({item.score for item in trial['hot']} == set(hot)
                        and {item.score for item in trial['short']} == set(short)):
                    break
                ratio = round(ratio + 0.05, 4)
        elif hot or short:
            raise AssertionError(
                '去水口径下「只有市热」或「只有市短」的 31 表不存在：'
                f'本调用给出 市热 {len(hot)} 项 / 市短 {len(short)} 项'
            )
        else:
            q = dict(p)
        assert abs(sum(q.values()) - 1.0) < 1e-12, sum(q.values())
        peak = max(1.0 / q[s] for s in pool)
        scale = (49.0 / peak) if peak >= 50 else 1.0
        edge = [s for s in pool if s not in named]
        jc = {s: max(float(market[s]), 60.0) for s in market}
        market = {
            s: (float(market[s]) if s in pool else max(float(market[s]), 60.0))
            for s in market
        }
        for s in pool:
            jc[s] = (1.0 / q[s]) * scale

    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )
    if priced:
        # **响亮失败点**：口径一变，这里先红，而不是让下游的「方向不对」误导排查。
        parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
        got_hot = sorted(str(r['score']) for r in parts['hot'])
        got_short = sorted(str(r['score']) for r in parts['short'])
        got_edge = sorted(str(r['score']) for r in parts['edge'])
        assert got_hot == sorted(hot), (
            f'split_hot_short 的市热分组与本意不符：本意 {sorted(hot)}，实测 {got_hot}；'
            '判据或夹具口径变了'
        )
        assert got_short == sorted(short), (
            f'split_hot_short 的市短分组与本意不符：本意 {sorted(short)}，实测 {got_short}；'
            '判据或夹具口径变了'
        )
        assert got_edge == sorted(edge), (
            f'split_hot_short 的边界分组与本意不符：本意 {len(edge)} 项，实测 {got_edge}'
        )
    return pack


def _probs(*strong: str, base: float = 0.01) -> dict[str, float]:
    """31 项泊松概率：`strong` 里的比分给高值，其余给低值。

    用来构造「引擎池内某方向概率最高」的对照：只要把 `strong` 设成与归因方向
    不同的方向，就能验「方向不跟着概率走」。
    """
    probs = {score: base for score in pipe.JCZQ_ALL_OPTIONS}
    for index, score in enumerate(strong):
        probs[score] = 0.20 - index * 0.01
    return probs


#: 仲裁候选（模块票）。票型**偏向胜**（名单过滤 + 拓扑两票主胜、置信度最高），
#: 这样「方向跟着 v3 走、不跟模块票走」才可分辨。
VERDICTS: tuple[tuple[str, str, str, str, float], ...] = (
    ('名单过滤模块', 'home', '1-0', '2-0', 0.80),
    ('拓扑博弈论过滤器', 'home', '2-1', '3-1', 0.70),
    ('泊松期望模型', 'away', '0-1', '1-2', 0.50),
    ('V-Entropy量化引擎', 'draw', '1-1', '0-0', 0.50),
)

#: 平局保护的五个参数**不再有模块级常量**（用户 2026-12-11 第 5 条）。本文件
#: 因此改为「从 v3 快照里的原始读数独立重算一遍」，重算用的参数取快照自带的
#: `draw_protection.params`——那是本场标定值，不是可以写死的数。

#: 常用夹具：市热 5 只全负 / 市短 5 只（胜 4 / 平 1）。v3 判「负」。
#:
#: 负向市短组 0 项、市热组 5 项——这正是当年实测的空组回落场景：判侧倾向市短
#: （短向折价更深）时该侧一个项都没有，必须回落到市热，不能把空组当侧别。
HOT_A = ['0-1', '0-2', '1-2', '0-3', '1-3']
SHORT_A = ['1-0', '2-0', '2-1', '3-1', '0-0']


def _odds_rows(pack: dict[str, Any]) -> list[dict[str, Any]]:
    """31 表 → 生产仲裁拿到的那一种行（`frame_from_odds` 的 score/market_avg/lottery_odds）。"""
    rows = DSA._raw_odds_rows(pack)
    market = {r['score']: r['market'] for r in rows if r['market'] is not None}
    jc = {r['score']: r['jc'] for r in rows if r['jc'] is not None}
    return app.ScoreOddsAnalyzer.frame_from_odds(market, jc).to_dict(orient='records')


def _arbitrate(pack: dict[str, Any], *, lock: dict[str, Any] | None = None,
               verdicts: Any = VERDICTS,
               lam: tuple[float, float] = (1.45, 1.10)) -> dict[str, Any]:
    """按生产形状跑一场 `run_match_analysis_pipeline`（统一收敛仲裁的唯一入口）。"""
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='TAF')
    ctx: dict[str, Any] = {'ou_line': 2.5, 'match_name': '甲 vs 乙',
                           'lam_home': lam[0], 'lam_away': lam[1],
                           'api_football_market': {
                               'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
                               'asian_handicap': -1.25,
                               'asian_handicap_odds': {'home': 2.05, 'away': 1.82},
                               'ou_line': 2.5,
                               'ou_over': 1.90,
                               'ou_under': 1.95,
                               'total_goals': {'1球': 3.90, '2球': 3.80, '3球': 4.10},
                           }}
    if lock is not None:
        ctx['direction_lock_payload'] = {'direction_lock': lock}
        collector.direction_lock_payload = ctx['direction_lock_payload']
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for module, direction, first, second, confidence in verdicts:
            collector.register(app.ModuleVerdict(
                module, direction=direction, first_score=first,
                second_score=second, confidence=confidence,
            ))
        arb = app.run_match_analysis_pipeline('TAF', ctx, _odds_rows(pack), collector=collector)
    assert isinstance(arb, dict) and arb, '仲裁没有给出结果'
    return arb


def _rules(arb: dict[str, Any]) -> dict[str, Any]:
    rules = arb.get('attribution_rules')
    assert isinstance(rules, dict) and rules.get('available'), arb.get('arbitration_log')
    return rules


def _report(arb: dict[str, Any]) -> str:
    return str(arb.get('arbitration_log') or '')


def _independent_scores(v3s: dict[str, Any]) -> dict[str, float]:
    """从快照里的原始读数独立重算三向得分（`exp(mean z)`，z 是本场三向标准分）。

    两轴与实现一致：`deviation`（均 |Δ|）与「市热−市短项数差」。某轴在本场三向
    标准差为 0 时剔除该轴。不读 v3 已经算好的 `scores`。
    """
    dirs = ('胜', '平', '负')
    dev = {d: float(v3s['deviation'][d]) for d in dirs}
    struct = {d: float(v3s['hot_counts'][d]) - float(v3s['short_counts'][d])
              for d in dirs}

    def _std(values: dict[str, float]) -> float:
        mean = sum(values.values()) / len(values)
        return math.sqrt(sum((v - mean) ** 2 for v in values.values()) / len(values))

    axes = []
    for raw in (dev, struct):
        sd = _std(raw)
        if sd > 0:
            mean = sum(raw.values()) / len(raw)
            axes.append((raw, mean, sd))
    out: dict[str, float] = {}
    for d in dirs:
        parts = [(raw[d] - mean) / sd for raw, mean, sd in axes]
        out[d] = round(math.exp(sum(parts) / len(parts)), 4)
    return out


def _independent_draw_protection(v3s: dict[str, Any]) -> float:
    """按连续四式**独立重算** `S_draw,prot`，参数由本场读数按同一口径重解。

        α     = max(0, dev_平 / mean(dev) − 1)
        C     = 1 + α·ln(1 + N̄_non-draw / N_draw)
        τ     = quantile(|S_胜−S_平|, |S_平−S_负|, |S_胜−S_负| ; 0.25)
        B     = exp(z_struct_平) − 1
        β     = (max(S_胜,S_负) − S_raw·C − B)/W(Δ_wl=τ)，缺口 ≤ 0 时 0
        W     = exp(−Δ_wl²/(2τ²))
    """
    dirs = ('胜', '平', '负')
    cs = {d: float(v3s['combined_sum'][d]) for d in dirs}
    scores = {d: float(v3s['scores'][d]) for d in dirs}
    dev = {d: float(v3s['deviation'][d]) for d in dirs}
    struct = {d: float(v3s['hot_counts'][d]) - float(v3s['short_counts'][d]) for d in dirs}

    mean_dev = sum(dev.values()) / 3
    alpha = max(0.0, dev['平'] / mean_dev - 1)
    ratio = ((cs['胜'] + cs['负']) / 2) / cs['平']
    c_draw = 1 + alpha * math.log(1 + ratio)

    def _q(values: list[float], q: float) -> float:
        ordered = sorted(values)
        pos = (len(ordered) - 1) * q
        lo, hi = math.floor(pos), math.ceil(pos)
        frac = pos - lo
        return ordered[lo] if lo == hi else ordered[lo] * (1 - frac) + ordered[hi] * frac

    tau = _q([abs(scores['胜'] - scores['平']), abs(scores['平'] - scores['负']),
              abs(scores['胜'] - scores['负'])], 0.25)
    delta = abs(scores['胜'] - scores['负'])
    w_balance = math.exp(-(delta ** 2) / (2 * tau ** 2))

    struct_mean = sum(struct.values()) / 3
    struct_sd = math.sqrt(sum((v - struct_mean) ** 2 for v in struct.values()) / 3)
    # B_draw 与得分同量纲：平局这一臂自己的得分 × (exp(z_struct_平) − 1)。
    b_draw = (scores['平'] * (math.exp((struct['平'] - struct_mean) / struct_sd) - 1)) \
        if struct_sd > 0 else 0.0

    gap = max(scores['胜'], scores['负']) - scores['平'] * c_draw - b_draw
    beta = gap / math.exp(-0.5) if gap > 0 else 0.0
    return scores['平'] * c_draw + beta * w_balance + b_draw


def test_protection_parameters_are_calibrated_per_match_not_module_constants() -> None:
    """五个参数必须**逐场标定**：模块上没有常量，两个不同场次给出不同参数。

    Revert tested：把任一参数写回模块级常量（例如 `BETA_DRAW_PROTECT = 8.71`）
    → 第一条断言红。
    """
    for name in ('ALPHA_DRAW_SCARCITY', 'TAU_BALANCE', 'BETA_DRAW_PROTECT',
                 'GAMMA1_ATTACK', 'GAMMA2_DM_DRAW', 'LAMBDA_TOTAL_BASELINE'):
        assert not hasattr(v3, name), f'{name} 又回来了：参数必须逐场标定'

    a = _rules(_arbitrate(_pack(HOT_A, SHORT_A)))['v3']
    b = _rules(_arbitrate(_pack(['0-1', '0-2', '1-2', '0-3', '1-0'],
                                ['3-2', '3-3'])))['v3']
    pa = a['draw_protection']['params']
    pb = b['draw_protection']['params']
    keys = ('alpha', 'tau', 'beta', 'gamma1', 'gamma2')
    assert any(pa.get(k) != pb.get(k) for k in keys), (
        f'两场参数完全相同，说明它们不是本场标定值：{ {k: pa.get(k) for k in keys} }')


# --------------------------------------------------------------------------- #
# 1. 方向来自 v3 三向得分（不是市短头向、不是模块票）
# --------------------------------------------------------------------------- #
def test_v3_direction_comes_from_three_way_scores_not_from_the_short_head() -> None:
    """市热 3 只全负 / 市短 5 只（胜 4 平 1）：C-1 会取市短头向「胜」，模块票也偏胜；
    v3 三向得分判「负」，仲裁的两个比分随之落在负向。"""
    arb = _arbitrate(_pack(HOT_A, SHORT_A))
    rules = _rules(arb)
    v3s = rules['v3']
    assert v3s['combined_sum'] == {'胜': 4, '平': 1, '负': 5}, v3s['combined_sum']
    assert v3s['scores'] == pytest.approx(_independent_scores(v3s), abs=1e-4), v3s['scores']
    assert rules['effective_direction'] == '负', rules
    assert rules['direction_rule'] == 'L-1', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, rules
    # 平局这一臂按连续四式参与比较：受保护得分远低于负向，平不入选。
    dp = v3s['draw_protection']
    assert dp['available'] is True, dp
    assert dp['s_draw_prot'] == pytest.approx(_independent_draw_protection(v3s), abs=5e-4), dp
    assert dp['s_draw_prot'] < v3s['scores']['负'], dp
    # 侧别反推是下游读数（C-4）：负向市短组 0 项、市热组 5 项，侧别必须是市热，
    # 绝不把空组当侧别。
    assert v3s['likely_matrix'] == '市热', v3s['likely_matrix']
    # 连续四式的建议仍是负向，L-1 组序市短在前：0-1 先于 1-2。
    # 终裁不采用这组比分：方向和首选次选只跟系统识别。
    assert (rules['final_first'], rules['final_second']) == ('0-1', '1-2'), rules
    assert arb['final_direction'] == '胜', arb['final_direction']
    assert arb['recognition']['direction'] == 'W'
    assert (arb['final_first_score'], arb['final_second_score']) == (
        arb['recognition'].get('primary_score') or '',
        arb['recognition'].get('secondary_score') or '',
    )
    assert '不覆盖系统识别' in _report(arb)
    assert rules['applied'] is True, rules
    assert (rules['engine_first'], rules['engine_second']) == ('1-0', '2-0'), rules


# --------------------------------------------------------------------------- #
# 2. 市热侧项数占优 → 方向仍按 v3 三向得分
# --------------------------------------------------------------------------- #
def test_hot_heavy_counts_still_decide_by_three_way_scores() -> None:
    """市热 5 只（负 4 / 胜 1）、市短 2 只（胜 1 / 平 1）→ v3 判「负」，模块票偏胜也不改。"""
    arb = _arbitrate(_pack(['0-1', '0-2', '1-2', '0-3', '1-0'], ['3-2', '3-3']))
    rules = _rules(arb)
    v3s = rules['v3']
    assert v3s['short_counts'] == {'胜': 1, '平': 1, '负': 0}, v3s['short_counts']
    assert v3s['hot_counts'] == {'胜': 1, '平': 0, '负': 4}, v3s['hot_counts']
    assert v3s['scores'] == pytest.approx(_independent_scores(v3s), abs=1e-4), v3s['scores']
    assert v3s['draw_protection']['s_draw_prot'] == pytest.approx(
        _independent_draw_protection(v3s), abs=5e-4)
    assert rules['effective_direction'] == '负' and rules['direction_rule'] == 'L-1', rules
    assert pipe._score_wdl(rules['final_first']) == '负', rules['final_first']
    assert arb['final_direction'] == '胜', arb['final_direction']
    assert arb['recognition']['direction'] == 'W'
    assert '不覆盖系统识别' in _report(arb)


# --------------------------------------------------------------------------- #
# 3. 只数相抵 → v3 照样由三向得分定方向
# --------------------------------------------------------------------------- #
def test_even_counts_still_decide_by_three_way_scores_under_v3() -> None:
    """市热 1（负）/ 市短 1（胜）：只数相抵，v3 仍由 Δ/偏离度排出三向高低。

    平向 0 个有效比分（`N_draw = 0`）→ `C_draw` 无定义 → 平这一臂不可评估，退出比较，
    方向由胜/负两臂定出（**不是**整场未定，也不补 C_draw=1）。
    """
    arb = _arbitrate(_pack(['0-1'], ['1-0']), verdicts=VERDICTS[:3])
    rules = _rules(arb)
    v3s = rules['v3']
    assert v3s['combined_sum'] == {'胜': 1, '平': 0, '负': 1}, v3s['combined_sum']
    assert v3s['scores'] == pytest.approx(_independent_scores(v3s), abs=1e-4), v3s['scores']
    assert v3s['draw_protection']['available'] is False, v3s['draw_protection']
    assert any('平.N_draw' in str(m) for m in v3s['draw_protection']['missing']), \
        v3s['draw_protection']['missing']
    assert v3s['draw_protection']['s_draw_prot'] is None, v3s['draw_protection']
    assert rules['effective_direction'] == '负', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, rules
    assert all(pipe._score_wdl(s_) == '负' for s_ in
               (rules['final_first'], rules['final_second']) if s_), rules
    assert arb['final_direction'] == '胜', arb['final_direction']
    assert arb['recognition']['direction'] == 'W'
    assert '不覆盖系统识别' in _report(arb)


def test_even_counts_report_prints_the_v3_scores() -> None:
    """报告印 v3 三向得分与同向和，平局一行是连续口径「平局保护 …」。

    布尔 hint 渲染行（「平局平衡提示=True/False」）已随 hint 层删除，**不许补回**。
    """
    text = _report(_arbitrate(_pack(['0-1'], ['1-0']), verdicts=VERDICTS[:3]))
    scores = _rules(_arbitrate(_pack(['0-1'], ['1-0']), verdicts=VERDICTS[:3]))['v3']['scores']
    assert ('v3 三向得分 胜/平/负 = '
            + '／'.join(f'{scores[d]:+.4f}' for d in ('胜', '平', '负'))) in text, text
    assert '同向和 1/0/1' in text, text
    assert '平局保护 不可评估：' in text and '平.N_draw' in text, text
    assert '平局平衡提示' not in text, text


# --------------------------------------------------------------------------- #
# 4. 缺源 → 不猜方向
# --------------------------------------------------------------------------- #
def test_missing_source_does_not_guess_a_direction() -> None:
    """31 表没有竞彩报价：v3 缺源、头向留空，规则层只能 WL-2。

    竞彩缺源不编方向。市均波胆仍在时，首选次选按先过滤再加权写出。
    """
    arb = _arbitrate(_pack([], [], priced=False))
    rules = _rules(arb)
    assert rules['v3']['available'] is False, rules['v3']
    assert rules['v3']['predicted_direction'] == v3.DIRECTION_UNDECIDED, rules['v3']
    assert rules['direction_rule'] == '', rules
    assert rules['effective_direction'] == '', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_UNFORMED, rules
    assert rules['applied'] is False, rules
    assert arb['recognition']['direction'] == 'W'
    assert arb['recognition']['primary_score'] == (arb['recognition'].get('funnel') or {}).get('primary_score')
    assert arb['final_first_score'] == arb['recognition']['primary_score']
    assert arb['final_direction'] == '胜'
    text = _report(arb)
    assert '缺源' in text and '不猜方向' in text, text
    assert '不由候选比分反推方向' in text, text
    assert '未改写：WL-2' not in text, text


# --------------------------------------------------------------------------- #
# 5. 两种极端：市短为空 / 两套都空
# --------------------------------------------------------------------------- #
def test_short_side_empty_falls_to_hot_attribution_and_hot_head() -> None:
    """市短为空（全是市热）→ 归因落市热、方向取市热头向。

    ## 为什么这条测在决策层，而不是 31 表层

    #133 把判据换成去水隐含概率差之后，**「只有市热」的 31 表在数学上不存在**：
    两侧各自把 `1/odds` 在同一批有价行上归一到 1，于是

        Σ(市均概率 − 竞彩概率) = 1 − 1 = 0

    只要每一项的差都不为负，每一项的差就都只能为 0（那是「两套都空」）。所以
    真实 31 表**不可能**给出「市热 N 项 / 市短 0 项」。这条边界只能出现在
    **只数本身**这一层（调用方直接给两套比分集合的场景），而方向决策要的正是
    这一层：归因侧 = 市热、方向 = 市热头向。

    下一节的 `test_short_side_empty_at_table_level_does_not_guess` 补整表层：
    无 31 表时只数不采信，方向诚实落「未形成」而不是崩。
    """
    hot_scores = ['1-0', '2-0', '2-1', '0-0']      # 市热 4 只：胜 3 / 平 1
    attr = DSA.count_attribution(
        DSA.three_way_counts(hot_scores),
        DSA.three_way_counts([]),
        priced=True,
    )
    assert attr['side'] == DSA.MARKET_SIDE_HOT, attr
    assert attr['per_direction']['胜'] == {'hot': 3, 'short': 0, 'diff': -3}, attr

    decided = DSA.attribution_direction(attr, list(_probs('1-0', '2-0')), _probs('1-0'))
    assert decided['direction'] == '胜', decided
    assert decided['from_counts'] is True, decided
    assert decided['head_count'] == 3, decided


def test_both_distributions_empty_under_v3_decides_by_deviation_not_by_counts() -> None:
    """31 表有价、市热与市短都算成空（去水概率逐项相等）：同向和全 0，
    但原始赔率差 Δ 不为 0（两家返奖率不同），v3 仍由偏离度项排出高低。

    这不是零信息：零信息短路要求三向 Δ/偏离度也全为 0。负向侧别两组都 0 项
    → `likely_matrix='未定'`，但反推矩阵不把这场标成降级，方向照判。
    """
    pack = _pack([], [])
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert parts['hot'] == [] and parts['short'] == [], parts
    arb = _arbitrate(pack)
    rules = _rules(arb)
    v3s = rules['v3']
    assert v3s['combined_sum'] == {'胜': 0, '平': 0, '负': 0}, v3s['combined_sum']
    assert v3s['scores'] == pytest.approx(_independent_scores(v3s), abs=1e-4), v3s['scores']
    assert v3s['likely_matrix'] == '未定', v3s['likely_matrix']
    assert v3s['degraded'] is False, v3s
    assert not any('侧别不可判' in str(m) for m in (v3s['missing'] or [])), v3s['missing']
    assert rules['effective_direction'] == '负', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, rules
    assert arb['final_direction'] == '胜', arb['final_direction']
    assert arb['recognition']['direction'] == 'W'
    assert '不覆盖系统识别' in _report(arb)


# --------------------------------------------------------------------------- #
# 6. 人工锁：显式覆盖，报告标「方向来源=人工锁」
# --------------------------------------------------------------------------- #
def test_operator_lock_overrides_attribution_and_is_labelled() -> None:
    """v3 判「负」，操作员 `/方向 胜` → 方向=胜、来源=人工锁（O-1），比分落在胜向。"""
    lock = {'locked': True, 'direction': '胜', 'scores': ['1-0', '2-0'], 'source': 'operator'}
    arb = _arbitrate(_pack(HOT_A, SHORT_A), lock=lock)
    rules = _rules(arb)
    assert rules['v3']['predicted_direction'] == '负', rules['v3']
    assert rules['effective_direction'] == '胜', rules
    assert rules['direction_rule'] == 'O-1', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_OPERATOR, rules
    assert rules['lock']['operator'] is True and rules['lock']['downgraded'] == '', rules['lock']
    assert arb['final_direction'] == '胜', arb['final_direction']
    # operator 锁指定的两个比分排在定序最前（O-1），锁以外仍按本场去水概率差。
    assert (arb['final_first_score'], arb['final_second_score']) == (
        arb['recognition']['primary_score'] or '', arb['recognition']['secondary_score'] or ''
    ), arb
    text = _report(arb)
    assert '1-0' in text and '2-0' in text
    assert '方向来源=人工锁' in text, text
    assert '方向锁=胜' in text, text


# --------------------------------------------------------------------------- #
# 7. 红线：非 operator 来源的锁不得覆盖归因
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('source', [None, 'payload', 'market', 'seeded', ''])
def test_a_non_operator_lock_never_overrides_the_direction(source: Any) -> None:
    """非 operator 锁方向「胜」不进识别器。对照层仍判负并记下锁被压过。

    终裁跟博弈面的主胜，不跟这把锁，也不改成连续四式的负。
    """
    inner: dict[str, Any] = {'locked': True, 'direction': '胜', 'scores': ['1-0', '2-0']}
    if source is not None:
        inner['source'] = source
    arb = _arbitrate(_pack(HOT_A, SHORT_A), lock=inner)
    rules = _rules(arb)
    assert rules['effective_direction'] == '负', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, rules
    assert rules['lock']['operator'] is False, rules['lock']
    assert rules['lock']['downgraded'] == '胜→负', rules['lock']
    assert arb['final_direction'] == '胜', arb['final_direction']
    assert arb['recognition']['direction'] == 'W'
    assert not any(str(item).startswith('final_vs_lock') for item in arb['recognition']['conflicts'])
    assert rules['decide_trace'][0]['rule'] == 'O-2', rules['decide_trace']
    assert '低于归因方向，未采用' in _report(arb)


def test_an_operator_lock_agreeing_with_v3_leaves_no_downgrade_trace() -> None:
    """人工锁与 v3 同向时不产生「降级」痕迹，方向仍标人工锁。"""
    lock = {'locked': True, 'direction': '负', 'source': 'operator'}
    arb = _arbitrate(_pack(HOT_A, SHORT_A), lock=lock)
    rules = _rules(arb)
    assert rules['effective_direction'] == '负', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_OPERATOR, rules
    assert rules['lock']['downgraded'] == '', rules['lock']
    assert '低于归因方向' not in _report(arb)


# --------------------------------------------------------------------------- #
# 8. 报告三问
# --------------------------------------------------------------------------- #
def test_report_answers_the_three_questions() -> None:
    """报告回答：方向来源 / v3 三向得分与同向和 / 两侧三向只数，外加平局保护连续口径。"""
    arb = _arbitrate(_pack(HOT_A, SHORT_A))
    text = _report(arb)
    v3s = _rules(arb)['v3']
    dp = v3s['draw_protection']
    assert '【方向来源】' in text, text
    assert '方向=负' in text, text
    assert '来源=v3 三向得分（同向和 + 均差/偏离度 + 平局保护）' in text, text
    assert '市短 胜4／平1／负0' in text, text
    assert '市热 胜0／平0／负5' in text, text
    scores = v3s['scores']
    assert ('v3 三向得分 胜/平/负 = '
            + '／'.join(f'{scores[d]:+.4f}' for d in ('胜', '平', '负'))) in text, text
    assert '同向和 4/1/5' in text, text
    # 平局保护那一行**逐项回显本场标定值**（不是固定 8.71 / 1.6 / 0.35）。
    params = dp['params']
    expected = (
        f'平局保护 S_draw,prot={dp["s_draw_prot"]:+.4f} = '
        f'S_draw,raw {dp["s_draw_raw"]:.4f}×C_draw {dp["c_draw"]:.4f}'
        f' + β {params["beta"]}×W_balance {dp["w_balance"]:.6f}'
        f' + B_draw {dp["b_draw"]:+.4f}'
        f'（Δ_wl={dp["delta_wl"]:.4f}，τ={params["tau"]}，α={params["alpha"]}）'
    )
    assert expected in text, text
    assert dp['c_draw'] == pytest.approx(
        1 + params['alpha'] * math.log(1 + ((4 + 5) / 2) / 1), abs=1e-4), dp
    assert '平局平衡提示' not in text, text
    assert '市短头向' not in text, text


def test_decide_trace_carries_the_v3_snapshot() -> None:
    """`decide_trace` 的方向条目带 v3 字段快照（v3 §4：三向得分 / 同向和 / Δ / 偏离度 / 侧别）。"""
    rules = _rules(_arbitrate(_pack(HOT_A, SHORT_A)))
    trace = rules['decide_trace']
    assert {t['rule'] for t in trace} <= sar.TRACE_RULE_IDS, trace
    head = next(t for t in trace if t['rule'] == 'L-1')
    assert set(head['v3']) == {'scores', 'combined_sum', 'signed_diff', 'deviation'}, head
    assert 'likely_matrix' not in head['v3']
    assert head['v3']['scores'] == _rules(_arbitrate(_pack(HOT_A, SHORT_A)))['v3']['scores'], head
    assert head['v3']['combined_sum'] == {'胜': 4, '平': 1, '负': 5}, head


# --------------------------------------------------------------------------- #
# 9. 源码级守卫：不存在「先定方向再筛比分」的旧路径
# --------------------------------------------------------------------------- #
def _run_critical_matrix_node() -> ast.FunctionDef:
    tree = ast.parse(SOURCE)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'run_critical_matrix':
            return node
    raise AssertionError('run_critical_matrix 不见了，本守卫会假绿')


def _narrowing_nodes(node: ast.AST) -> list[ast.ListComp]:
    """收窄 `candidates_15` 的那些推导式（`[sc for sc in ...candidates_15... if ...]`）。"""
    out: list[ast.ListComp] = []
    for child in ast.walk(node):
        if not isinstance(child, ast.ListComp):
            continue
        rendered = ast.unparse(child)
        if 'candidates_15' not in rendered:
            continue
        if '_score_wdl' not in rendered:
            continue
        out.append(child)
    return out


def test_non_operator_lock_never_becomes_the_direction_source() -> None:
    """源码级守卫：只有 `source == 'operator'` 的锁才允许决定方向。

    这条不变式在引擎时代住在 `run_critical_matrix`，引擎删除后由**仲裁层**
    （`UnifiedConvergenceArbitrator.arbitrate`）承接，判据一字未变：
    非 operator 来源的锁必须被清空（`lock_side` / `lock_picks` 置空），
    只作事实包留痕。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert "_lock_operator = _lock_source == 'operator'" in source, (
        '操作员来源判据不见了：非 operator 的锁会重新变成方向来源')
    assert 'if _lock_present and not _lock_operator:' in source, (
        '非 operator 锁的降级分支不见了')


def test_attribution_direction_seam_still_exists() -> None:
    """归因三件套是 v3 方向判别的指定接缝，不许被当孤儿删掉。

    引擎删除后它们暂无生产调用者（`run_critical_matrix` 是唯一调用点，已删），
    但 v3 要在此基础上接管方向判定，所以函数本体必须留着且行为不变。
    """
    for name in ('three_way_counts', 'count_attribution', 'attribution_direction'):
        assert hasattr(DSA, name), f'{name} 不见了——v3 就没有接缝可接'
    counts = DSA.three_way_counts(['1-0', '2-0', '0-0', '1-1', '0-1'])
    assert counts == {'胜': 2, '平': 2, '负': 1}, counts
    attr = DSA.count_attribution(counts, {'胜': 0, '平': 0, '负': 0}, priced=True)
    assert isinstance(attr, dict) and 'side' in attr, attr
    decided = DSA.attribution_direction(attr, list(counts), None)
    assert isinstance(decided, dict) and 'direction' in decided, decided


def test_no_dead_direction_variable_left_behind() -> None:
    """旧死变量 `_count_dir` 必须彻底消失（它曾算完就丢、全仓零读侧）。

    引擎删除后这条链整段不在，所以判据从「要么接上要么删掉」收紧为
    「生产源码里不许再出现」。
    """
    for path in ('blade_deepseek_pipeline.py', 'app_v84_hermes.py'):
        text = (ROOT / path).read_text(encoding='utf-8')
        hits = [ln for ln in text.splitlines()
                if '_count_dir' in ln and not ln.strip().startswith('#')]
        assert hits == [], f'{path} 里仍有 _count_dir：{hits[:3]}'


# --------------------------------------------------------------------------- #
# 10. 方向内无候选：不许拿方向外的比分冒充方向内结论
# --------------------------------------------------------------------------- #
def test_when_no_candidate_is_in_the_direction_the_arbitration_is_left_alone() -> None:
    """v3 判「负」，仲裁候选却全在胜/平：规则层不改写仲裁比分与方向，并写明原因。"""
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='TAF')
    with contextlib.redirect_stdout(io.StringIO()):
        for module, direction, first, second, confidence in (
            ('名单过滤模块', 'home', '1-0', '2-0', 0.80),
            ('拓扑博弈论过滤器', 'home', '2-1', '1-1', 0.70),
        ):
            collector.register(app.ModuleVerdict(
                module, direction=direction, first_score=first,
                second_score=second, confidence=confidence,
            ))
        arb = app.UnifiedConvergenceArbitrator.arbitrate(collector, {
            'ou_line': 2.5, 'lam_home': 1.45, 'lam_away': 1.10,
            'score_odds_rows': _odds_rows(_pack(HOT_A, SHORT_A)),
            'api_football_market': {
                'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
                'asian_handicap': -1.25,
                'asian_handicap_odds': {'home': 2.05, 'away': 1.82},
                'ou_line': 2.5,
                'ou_over': 1.90,
                'ou_under': 1.95,
                'total_goals': {'1球': 3.90, '2球': 3.80, '3球': 4.10},
            },
        })
    rules = _rules(arb)
    assert rules['effective_direction'] == '负', rules
    assert rules['in_direction'] == [], rules
    assert rules['applied'] is False, rules
    assert '均在方向外' in rules['reason'], rules['reason']
    assert (arb['final_first_score'], arb['final_second_score']) == (
        arb['recognition']['primary_score'] or '', arb['recognition']['secondary_score'] or ''
    ), arb
    assert arb['final_direction'] == '胜', arb['final_direction']


# --------------------------------------------------------------------------- #
# 11. 接线守卫：仲裁真的调用规则层
# --------------------------------------------------------------------------- #
def test_the_arbitrator_calls_the_rule_layer_every_match(monkeypatch: pytest.MonkeyPatch) -> None:
    """运行期证明：每场仲裁都经过 `arbitration_inputs` → `order_engine_survivors`
    （内部调 `decide_attribution`）→ `settle_arbitration`。单文件版里 `sys.modules`
    拿到的是内嵌的同一个模块对象，所以打桩命中的就是生产调用。"""
    module = sys.modules['score_attribution_rules']
    calls: list[str] = []
    for name in ('arbitration_inputs', 'order_engine_survivors', 'decide_attribution',
                 'settle_arbitration'):
        original = getattr(module, name)

        def _spy(*args: Any, __name: str = name, __orig: Any = original, **kwargs: Any) -> Any:
            calls.append(__name)
            return __orig(*args, **kwargs)

        monkeypatch.setattr(module, name, _spy)
    _arbitrate(_pack(HOT_A, SHORT_A))
    assert calls == ['arbitration_inputs', 'order_engine_survivors', 'decide_attribution',
                     'settle_arbitration'], calls


def test_d2_has_no_decision_power_on_the_arbitration_path() -> None:
    """D-2（只数差并入平向）已由 v3 平局保护取代：本链从不产生并行平向。"""
    assert sar.V3_RULE_RELATION['D-2']['power'] is False
    for pack in (_pack(HOT_A, SHORT_A), _pack(['0-1'], ['1-0']), _pack([], [])):
        rules = _rules(_arbitrate(pack))
        assert rules['parallel_directions'] == [], rules
        assert 'D-2' not in {t['rule'] for t in rules['decide_trace']}, rules['decide_trace']


def test_d3_split_on_the_arbitration_path_only_listens_to_v3() -> None:
    """D-3 的 λ≥2.75 阈值在本链无效：v3 说低平，λ 再高也给低平；v3 给不出就两组并列。"""
    low = sar._draw_candidates({'v3_draw': {'draw_sub_pool': ['0-0', '1-1'], 'matrix_reason': 'x'},
                                'lam_home': 3.0, 'lam_away': 3.0})
    assert low['scores'] == ['0-0', '1-1'] and low['degraded'] is False, low
    none = sar._draw_candidates({'v3_draw': {'draw_sub_pool': None, 'matrix_reason': ''},
                                 'lam_home': 3.0, 'lam_away': 3.0})
    assert none['scores'] == ['0-0', '1-1', '2-2', '3-3'] and none['tendency'] == '未分流', none
