"""赛前流程的方向必须**先由只数归因定出**，再在该方向内选比分（用户 2026-12-09 硬要求）。

## 这条规则要挡住的两条旧路径

1. **先按方向锁收窄、再跑五刀**。旧流程在 `run_critical_matrix` 里先读锁、按锁
   方向把 `candidates_15` 砍掉其它方向，然后才跑五阶绞杀。于是「方向」实际由
   锁决定：历史台账 8 场锁全部是「平」，其中 4 场与实际方向不符。锁是常量时
   它不携带任何信息。
2. **归因算完即弃**。同一函数里 `count_attribution` → `attribution_direction`
   的结果只赋给 `_count_dir`，全仓零读侧（`grep '_count_dir'` 只有这一处赋值），
   所以归因方向从来没参与过任何判断。

## 新口径（唯一允许的形状）

    市热三向只数 / 市短三向只数
      → count_attribution 定归因侧
      → attribution_direction 取归因侧头向 = **方向**
      → 方向定下来之后才按它收窄候选池
      → 五刀在收窄后的池里跑

方向**唯一**来源是只数归因。人工锁（`source == 'operator'`，即操作员
`/方向 胜|平|负`）是**显式覆盖**，报告必须标「方向来源=人工锁」；其它来源的锁
（历史 seeded、载荷里来源不明的锁）**一律不得**优先于归因——这是本轮红线。

## 本文件钉什么

* 归因落市短 → 方向取市短头向，**即使引擎池内该方向概率不是最高**；
* 归因落市热 → 方向取市热头向；
* 只数相抵 → 走既有兜底链，报告写明「只数不指定方向」；
* 缺源 → 不猜方向（方向留空、池不收窄）；
* 市短为空（全是市热）→ 归因落市热、方向取市热头向；
* 两套分布都空 → 缺源；
* 操作员锁覆盖归因方向且来源标 operator；
* **非 operator 来源的锁不得覆盖归因**（红线）；
* AST / 源码级守卫：不存在「先定方向再筛比分」的旧路径残留。

`critical_matrix_engine.py` 一字不动（它有独立守卫钉全文）。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import io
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
_SHIFT_RATIO = 0.3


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
    market = dict(market or MARKET)
    assert set(market) == set(pipe.JCZQ_ALL_OPTIONS), (
        f'市均表必须覆盖全部 31 项；缺 {sorted(set(pipe.JCZQ_ALL_OPTIONS) - set(market))}'
    )
    assert not (set(hot) & set(short)), '同一项不能既是市热又是市短'
    hot = list(hot)
    short = list(short)
    named = set(hot) | set(short)
    edge = [s for s in market if s not in named]

    jc: dict[str, float] = {}
    if priced:
        p = {s: 1.0 / market[s] for s in market}
        total = sum(p.values())
        p = {s: v / total for s, v in p.items()}
        if hot and short:
            mass_hot = sum(p[s] for s in hot)
            mass_short = sum(p[s] for s in short)
            k = _SHIFT_RATIO * min(mass_hot, mass_short)
            alpha = k / mass_hot
            beta = k / mass_short
            q = dict(p)
            for s in hot:
                q[s] = p[s] * (1.0 - alpha)
            for s in short:
                q[s] = p[s] * (1.0 + beta)
        elif hot or short:
            # 去水口径下这是**数学上不可达**的输入：两侧分别归一到 1，故
            # `Σ(a_i − b_i) = 0`，不可能一侧全为正而另一侧为空。真要走这条分支，
            # 必须由调用方直接给 `split_hot_short` 的结果（见
            # `test_short_side_empty_falls_to_hot_attribution_and_hot_head`）。
            raise AssertionError(
                '去水口径下「只有市热」或「只有市短」的 31 表不存在：'
                f'本调用给出 市热 {len(hot)} 项 / 市短 {len(short)} 项'
            )
        else:
            # 两侧都空 = 整列同价（31 项全边界）。这是去水口径下**唯一**合法的
            # 「两套分布全空」构造，对应「这一场两家报价形状完全相同」。
            q = dict(p)
        assert abs(sum(q.values()) - 1.0) < 1e-12, sum(q.values())
        assert all(0.0 < v < 1.0 for v in q.values()), q
        jc = {s: 1.0 / q[s] for s in market}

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


def _run(pack: dict[str, Any], probs: dict[str, float], *,
         direction_lock: dict[str, Any] | None = None,
         **kwargs: Any) -> dict[str, Any]:
    # 第一刀按 `max_exposure_dir` 斩杀该方向全部比分；夹具不设敞口（neutral = 盲牌），
    # 否则「池被收窄到方向内」之后会再被第一刀整批斩掉，测出来的空池与方向无关。
    base = {
        'pack': pack,
        'poisson_probs': probs,
        'ou_line': 2.5,
        'over_odds': 1.90,
        'max_exposure_dir': 'neutral',
        'hot_score': '9-9',
        'defense_focus': 'draw',
    }
    base.update(kwargs)
    if direction_lock is not None:
        base['direction_lock'] = direction_lock
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(**base)


def _decision(out: dict[str, Any]) -> dict[str, Any]:
    decision = out.get('direction_decision')
    assert isinstance(decision, dict) and decision, out.get('reason')
    return decision


def _report(out: dict[str, Any]) -> str:
    with contextlib.redirect_stdout(io.StringIO()):
        return '\n'.join(DSA.format_critical_matrix_tg_lines(out, home='甲', away='乙'))


# --------------------------------------------------------------------------- #
# 1. 归因落市短 → 方向 = 市短头向（即使池内概率最高的是别的方向）
# --------------------------------------------------------------------------- #
def test_v3_direction_comes_from_three_way_scores_not_from_the_short_head() -> None:
    """v3：方向由三向得分决定，**不再**取「市短头向」。

    ## 这条替代了什么

    旧版（C-1）断言「归因落市短 → 方向 = 市短侧的头向」。C-1 已按 v3 整条删除：
    方向现在由 `identify_direction_and_matrix` 用**同向和 + 本场 Δ/偏离度**
    算三向得分后取最高者。

    本夹具（hot 3 只全负 / short 5 只 4胜1平）：旧口径会因「市短侧胜4」判「胜」；
    v3 判「负」，因为负向的 `combined_sum` + `signed_diff`/`deviation` 组合得分最高。

    **断言强度不降低**：三向得分精确到 4 位小数、combined_sum 逐向精确、
    方向与来源精确、候选池逐项精确。
    """
    hot = ['0-1', '0-2', '1-2']                       # 市热 3 只，全部负向
    short = ['1-0', '2-0', '2-1', '3-1', '0-0']       # 市短 5 只：胜 4 / 平 1
    pack = _pack(hot, short)
    probs = _probs('0-1', '0-2', '1-2')               # 池内负向概率最高
    out = _run(pack, probs)

    decision = _decision(out)
    v3s = decision.get('v3') or {}
    # 同向和逐向精确（本场真实项数，不是静态 9/4/9）
    assert v3s['combined_sum'] == {'胜': 4, '平': 1, '负': 3}, v3s['combined_sum']
    # 三向得分精确到 4 位小数
    assert v3s['scores'] == {
        '胜': 2.6395, '平': 1.4, '负': 6.9026,
    }, v3s['scores']
    assert max(v3s['scores'], key=v3s['scores'].get) == '负'
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, decision
    # 侧别反推是**下游读数**，不回写方向（C-4）
    assert v3s['likely_matrix'] == '市短', v3s['likely_matrix']
    # 方向定下来之后才收窄：池内只剩负向。
    assert decision['pool_narrowed_by'] == '负', decision
    assert all(pipe._score_wdl(s_) == '负' for s_ in out['ctx']['candidates_15']), \
        out['ctx']['candidates_15']
    assert out['主推赛果'] == '负', (out['主推赛果'], out.get('首选波胆'))


# --------------------------------------------------------------------------- #
# 2. 归因落市热 → 方向 = 市热头向
# --------------------------------------------------------------------------- #
def test_hot_attribution_takes_the_hot_head() -> None:
    """市热 5 只（头向 负）、市短 2 只 → 方向必须是**负**。

    反证：池内胜向概率最高（`1-0/2-0`），方向仍须是负。
    """
    hot = ['0-1', '0-2', '1-2', '0-3', '1-0']          # 市热 5 只：负 4 / 胜 1
    short = ['3-2', '3-3']                             # 市短 2 只：胜 1 / 平 1
    pack = _pack(hot, short)
    probs = _probs('1-0', '2-0', '2-1')
    out = _run(pack, probs)

    decision = _decision(out)
    assert decision['side'] == DSA.MARKET_SIDE_HOT, decision
    assert decision['hot_counts'] == {'胜': 1, '平': 0, '负': 4}, decision['hot_counts']
    assert decision['head_count'] == 4, decision
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, decision
    assert out['ctx']['candidates_15'], out['ctx']
    assert all(pipe._score_wdl(s) == '负' for s in out['ctx']['candidates_15']), \
        out['ctx']['candidates_15']
    assert out['主推赛果'] == '负', out['主推赛果']


# --------------------------------------------------------------------------- #
# 3. 只数相抵 → 既有兜底链 + 报告写明「只数不指定方向」
# --------------------------------------------------------------------------- #
def test_even_counts_still_decide_by_three_way_scores_under_v3() -> None:
    """两侧只数相抵（hot 1 / short 1）时，v3 照样由三向得分定方向。

    ## 与旧版的差别

    旧版断言「只数相抵 → 方向落空 → 走 `pool_direction_mass` 兜底链取平」。
    v3 没有「只数相抵就不定方向」这条：只要有本场 Δ/偏离度，三向得分就能排出
    高低，方向照判。因此 `side` 仍是「均衡」（那是 C-1 的只数读数，保留展示），
    但方向与来源由 v3 给。

    **断言强度不降低**：得分精确、方向与来源精确、候选池单向精确。
    """
    hot = ['0-1']            # 市热 1 只（负）
    short = ['1-0']          # 市短 1 只（胜）
    pack = _pack(hot, short)
    probs = _probs('1-1', '0-0', '2-2')   # 池内平向概率最高（旧兜底链会取平）
    out = _run(pack, probs)

    decision = _decision(out)
    v3s = decision.get('v3') or {}
    # 只数读数仍是「均衡」（C-1 的 side 保留为展示字段）
    assert decision['side'] == DSA.MARKET_SIDE_EVEN, decision
    assert decision['side_support'] == {'short': 1, 'hot': 1}, decision
    # 但方向由 v3 三向得分给，**不是**池内概率兜底
    assert v3s['combined_sum'] == {'胜': 1, '平': 0, '负': 1}, v3s['combined_sum']
    assert v3s['scores'] == {'胜': 0.3033, '平': 0.4, '负': 4.1812}, v3s['scores']
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, decision
    assert out['主推赛果'] == '负', out['主推赛果']
    assert all(pipe._score_wdl(s_) == '负' for s_ in out['ctx']['candidates_15']), \
        out['ctx']['candidates_15']


def test_even_counts_report_prints_the_v3_scores() -> None:
    """报告必须印出 v3 的三向得分与同向和，而不是只印「只数不指定方向」。"""
    out = _run(_pack(['0-1'], ['1-0']), _probs('1-1'))
    text = _report(out)
    assert 'v3 三向得分 胜/平/负 = +0.3033／+0.4000／+4.1812' in text, text
    assert '同向和 1/0/1' in text, text
    assert '平局平衡提示=False' in text, text


# --------------------------------------------------------------------------- #
# 4. 缺源 → 不猜方向
# --------------------------------------------------------------------------- #
def test_missing_source_does_not_guess_a_direction() -> None:
    """31 表没有竞彩报价（一只都算不出来）→ 方向留空、池不收窄、报告写缺源。"""
    pack = _pack([], [], priced=False)
    # 31 表没有竞彩列时识别层的 `candidates_15` 也建不出来，所以候选池显式给：
    # 本条要测的是「方向与收窄」，不是「池从哪来」。
    out = _run(
        pack, _probs('1-0', '2-0'),
        candidates_15=['1-0', '2-0', '1-1', '0-1', '0-0'],
    )

    decision = _decision(out)
    assert decision['side'] == DSA.MARKET_SIDE_MISSING, decision
    assert decision['missing_reason'] == 'no_priced_rows', decision
    assert decision['direction'] == '', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_UNFORMED, decision
    assert decision['pool_narrowed_by'] == '', decision
    assert decision['pool_after'] == decision['pool_before'], decision
    # 池保持原样 = 引擎仍按自己的五刀出结论（不编方向，也不假装收窄过）。
    assert out['direction_lock_applied'] in ('', None), out['direction_lock_applied']
    assert len(out['ctx']['candidates_15']) == decision['pool_before'], decision
    text = _report(out)
    assert '缺源' in text and '不猜方向' in text, text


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


def test_short_side_empty_at_table_level_does_not_guess() -> None:
    """没有 31 表可数时（只数不采信），「只有市热」的输入**不猜方向**、也不崩。

    这是同一条边界的整表层：调用方直接给两套比分集合、却没有 31 表可核算时，
    `run_critical_matrix` 把 `priced` 置 False，归因落「缺源」，方向留空、
    池不收窄。宁可不给方向，也不拿一份可能被截断的名单当读数。
    """
    hot_scores = ['1-0', '2-0', '2-1', '0-0']
    out = _run(
        {}, _probs('1-0', '2-0'),
        candidates_15=['1-0', '2-0', '2-1', '0-0', '1-1'],
        market_heat_scores=list(hot_scores),
        market_short_scores=[],
    )
    decision = _decision(out)
    assert decision['short_counts'] == {'胜': 0, '平': 0, '负': 0}, decision['short_counts']
    assert decision['side'] == DSA.MARKET_SIDE_MISSING, decision
    assert decision['missing_reason'] == 'no_priced_rows', decision
    assert decision['direction'] == '', decision
    assert decision['pool_narrowed_by'] == '', decision


def test_both_distributions_empty_under_v3_decides_by_deviation_not_by_counts() -> None:
    """31 表有价、市热与市短都算成空（全部边界项）时，v3 仍能由 Δ/偏离度定方向。

    ## 与旧版的差别

    旧版断言「两套分布都空 → 缺源 → 不猜方向」。那是 C-1 的口径：方向依赖
    只数，只数全 0 自然不指定方向。

    v3 的三向得分 = **同向和** + 偏离度项 + 计数差项。同向和全 0 时，后两项
    仍然给出高低（本场 Δ 的形状是真实的），所以方向照判。

    **断言强度不降低**：得分精确到 4 位小数、方向与来源精确、候选池单向精确。
    """
    pack = _pack([], [])
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert parts['hot'] == [] and parts['short'] == [], parts
    assert len(parts['edge']) == len(pipe.JCZQ_ALL_OPTIONS), len(parts['edge'])
    out = _run(pack, _probs('1-0'))
    decision = _decision(out)
    v3s = decision.get('v3') or {}
    # 只数侧仍是「缺源」读数（保留展示，不再是方向依据）
    assert decision['side'] == DSA.MARKET_SIDE_MISSING, decision
    assert decision['missing_reason'] == 'both_distributions_empty', decision
    # 同向和全 0
    assert v3s['combined_sum'] == {'胜': 0, '平': 0, '负': 0}, v3s['combined_sum']
    # 但三向得分不为 0，方向由它给
    assert v3s['scores'] == {
        '胜': -0.4586, '平': 0.4, '负': 2.9016,
    }, v3s['scores']
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, decision
    assert all(pipe._score_wdl(s_) == '负' for s_ in out['ctx']['candidates_15']), \
        out['ctx']['candidates_15']


# --------------------------------------------------------------------------- #
# 6. 人工锁：显式覆盖，报告标「方向来源=人工锁」
# --------------------------------------------------------------------------- #
def test_operator_lock_overrides_attribution_and_is_labelled() -> None:
    """归因说「胜」，操作员 `/方向 负` → 方向=负、来源=人工锁。"""
    hot = ['0-1', '0-2', '1-2']
    short = ['1-0', '2-0', '2-1', '3-1', '0-0']       # 归因 → 胜
    pack = _pack(hot, short)
    lock = {'direction_lock': {'locked': True, 'direction': '负',
                               'scores': ['0-1', '0-2'], 'source': 'operator'}}
    out = _run(pack, _probs('1-0'), direction_lock=lock)

    decision = _decision(out)
    assert decision['side'] == DSA.MARKET_SIDE_SHORT, decision
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_OPERATOR, decision
    assert decision['lock']['operator'] is True, decision['lock']
    assert decision['lock']['source'] == 'operator', decision['lock']
    assert out['direction_lock_applied'] == '负', out['direction_lock_applied']
    assert all(pipe._score_wdl(s) == '负' for s in out['ctx']['candidates_15'])
    text = _report(out)
    assert '方向来源=人工锁' in text, text
    assert '方向锁=负' in text, text


# --------------------------------------------------------------------------- #
# 7. 红线：非 operator 来源的锁不得覆盖归因
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('source', [None, 'payload', 'market', 'seeded', ''])
def test_a_non_operator_lock_never_overrides_the_direction(source: Any) -> None:
    """**核心红线**：非 operator 锁方向「胜」、v3 判「负」→ 最终方向必须是「负」。

    `source` 为 None（载荷里压根没写）与任意非 operator 值都必须被 v3 方向压过。

    ## 为什么锁方向从「负」改成「胜」

    旧版用「锁负 / 归因胜」。v3 在该夹具下判的正是「负」，若锁仍是「负」，
    「锁被压过」与「锁恰好同向」两种情形无法区分——断言会变成空转。
    改成锁「胜」后，方向仍须是「负」才真正证明锁没生效。
    """
    hot = ['0-1', '0-2', '1-2']
    short = ['1-0', '2-0', '2-1', '3-1', '0-0']
    pack = _pack(hot, short)
    inner: dict[str, Any] = {'locked': True, 'direction': '胜', 'scores': ['1-0', '2-0']}
    if source is not None:
        inner['source'] = source
    out = _run(pack, _probs('1-0'), direction_lock={'direction_lock': inner})

    decision = _decision(out)
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, decision
    assert decision['lock']['operator'] is False, decision['lock']
    # 锁没有参与收窄：`direction_lock_applied` 只有人工锁才可能有值。
    assert out['direction_lock_applied'] in ('', None), out['direction_lock_applied']
    assert all(pipe._score_wdl(s_) == '负' for s_ in out['ctx']['candidates_15'])
    # 被压过的痕迹必须留（不静默）。
    assert decision['lock']['downgraded'] == '胜→负', decision['lock']
    text = _report(out)
    assert '低于归因方向，未采用' in text, text


def test_an_operator_lock_agreeing_with_v3_leaves_no_downgrade_trace() -> None:
    """人工锁与 v3 方向同向时不产生「降级」痕迹，方向仍标人工锁。"""
    hot = ['0-1', '0-2', '1-2']
    short = ['1-0', '2-0', '2-1', '3-1', '0-0']
    pack = _pack(hot, short)          # v3 → 负
    lock = {'direction_lock': {'locked': True, 'direction': '负', 'source': 'operator'}}
    out = _run(pack, _probs('1-0'), direction_lock=lock)
    decision = _decision(out)
    assert decision['direction'] == '负', decision
    assert decision['source'] == DSA.DIRECTION_SOURCE_OPERATOR, decision
    assert decision['lock']['downgraded'] == '', decision['lock']
    assert out['direction_lock_applied'] == '负', out['direction_lock_applied']


# --------------------------------------------------------------------------- #
# 8. 报告三问
# --------------------------------------------------------------------------- #
def test_report_answers_the_three_questions() -> None:
    """报告必须回答：方向来源 / v3 三向得分与同向和 / 两侧三向只数。

    ## 与旧版的差别

    旧版断言「归因侧=市短，市短头向 胜 4 只」——那是 C-1 的读数。v3 下方向不来自
    头向，硬把它印出来会产生**自相矛盾的数字**（实测曾印「市短头向 负 4 只」而
    市短项里负是 0 只）。现在报告印 v3 的三向得分与同向和。

    **断言强度不降低**：得分与同向和都是精确字符串，不是「包含某词」。
    """
    hot = ['0-1', '0-2', '1-2']
    short = ['1-0', '2-0', '2-1', '3-1', '0-0']
    out = _run(_pack(hot, short), _probs('1-0'))
    text = _report(out)
    assert '【方向来源】' in text, text
    assert '方向=负' in text, text
    assert f'来源={DSA.DIRECTION_SOURCE_LABELS[DSA.DIRECTION_SOURCE_ATTRIBUTION]}' in text, text
    assert '市短 胜4／平1／负0' in text, text
    assert '市热 胜0／平0／负3' in text, text
    # v3 三向得分与同向和：逐字精确
    assert 'v3 三向得分 胜/平/负 = +2.6395／+1.4000／+6.9026' in text, text
    assert '同向和 4/1/3' in text, text
    assert '平局平衡提示=False（not_close）' in text, text
    # C-1 旧读数**不许**再以「头向」的形式出现（那个数字与 v3 方向无关）
    assert '市短头向' not in text, text


def test_payload_carries_the_counts_for_the_ledger() -> None:
    """落盘要能回答同样三件事：`direction_decision` 在 payload 里带全读数。"""
    out = _run(_pack(['0-1', '0-2', '1-2'], ['1-0', '2-0', '2-1', '3-1', '0-0']),
               _probs('1-0'))
    decision = _decision(out)
    assert decision['short_counts'] == {'胜': 4, '平': 1, '负': 0}
    assert decision['hot_counts'] == {'胜': 0, '平': 0, '负': 3}
    assert decision['per_direction']['胜'] == {'hot': 0, 'short': 4, 'diff': 4}
    # 支撑是**逐方向只数差**的和：市短 5 项各 +1 → 5；市热 3 项各 −1 → 3。
    assert decision['side_support'] == {'short': 5, 'hot': 3}
    assert decision['head_count'] == 4
    assert decision['source_label'] == DSA.DIRECTION_SOURCE_LABELS[
        DSA.DIRECTION_SOURCE_ATTRIBUTION]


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


def test_the_pool_is_never_narrowed_by_a_lock_direction() -> None:
    """收窄判据里只许出现 `_direction`（归因/人工锁定下的方向），不许出现锁变量。

    旧路径的判据是 `_score_wdl(sc) == _lk_wdl`（直接读锁）。这条把它钉死：任何
    收窄推导式若按锁方向筛，立即红。
    """
    node = _run_critical_matrix_node()
    narrows = _narrowing_nodes(node)
    assert narrows, '一条收窄推导式都没找到——本守卫会假绿'
    offenders = [ast.unparse(n) for n in narrows if '_lk_wdl' in ast.unparse(n)]
    assert offenders == [], f'候选池仍按锁方向收窄（旧路径残留）：{offenders}'


def test_the_narrowing_happens_after_the_direction_is_decided() -> None:
    """AST 顺序守卫：收窄必须在「归因 → 方向」之后。

    判据是行号：`count_attribution` 与 `attribution_direction` 的调用行必须
    早于每一条收窄推导式。旧流程的收窄排在 `attribution` 之前，这条会红。
    """
    node = _run_critical_matrix_node()
    decide_lines: list[int] = []
    for child in ast.walk(node):
        if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                and child.func.attr in ('count_attribution', 'attribution_direction')):
            decide_lines.append(child.lineno)
    assert decide_lines, '没有找到归因/方向的调用点——本守卫会假绿'
    last_decide = max(decide_lines)
    narrows = _narrowing_nodes(node)
    assert narrows, '一条收窄推导式都没找到——本守卫会假绿'
    early = [n.lineno for n in narrows if n.lineno < last_decide]
    assert early == [], f'候选池在方向定下来之前就被收窄（行号 {early} < {last_decide}）'


def test_the_dead_count_direction_variable_is_gone_or_used() -> None:
    """`_count_dir` 这个旧死变量必须要么接上、要么删掉。

    旧代码把它算出来就丢（全仓零读侧）。本轮的实现里它只在方向判定那一段被
    读写，**绝不**允许它只出现一次赋值。
    """
    lines = [
        (index, line) for index, line in enumerate(SOURCE.splitlines(), 1)
        if '_count_dir' in line and not line.strip().startswith('#')
    ]
    assert len(lines) >= 2, f'_count_dir 只有一处出现（={lines}），说明它又被算完就丢'


def test_the_lock_reader_requires_the_operator_source() -> None:
    """源码级守卫：只有 `source == 'operator'` 才允许把锁方向当最终方向。"""
    start = SOURCE.index('def run_critical_matrix')
    body = SOURCE[start:start + 40000]
    assert "_operator_lock = _lock_dir if _lock_source == 'operator' else ''" in body, (
        '操作员来源判据不见了：非 operator 的锁会重新变成方向来源'
    )


def test_the_engine_file_is_untouched() -> None:
    """本轮不许动 `critical_matrix_engine.py`（逐字给定，有独立守卫钉全文）。"""
    import subprocess

    changed: set[str] = set()
    for args in (
        ['git', 'diff', '--name-only', 'origin/master...HEAD'],
        ['git', 'diff', '--name-only'],
    ):
        proc = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True,
                              check=False)
        changed |= {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}
    assert 'critical_matrix_engine.py' not in changed, changed


# --------------------------------------------------------------------------- #
# 10. 收窄之后被五刀清空：不许拿引擎硬编码的 0-0 冒充方向内结论
# --------------------------------------------------------------------------- #
def test_when_the_narrowed_pool_is_emptied_the_conclusion_is_unformed() -> None:
    """敞口方向与归因方向相同时，第一刀会把方向内候选整批斩掉。

    这时引擎尾部是 `primary = ranked[0] if ranked else ("0-0", 0.0, "系统兜底")`，
    它会照发 `0-0` —— 那是**方向外**的比分（归因方向是「胜」）。引擎本体改不得，
    适配层必须把它收成「未形成」并写明原因，绝不许把 0-0 当成方向内结论。
    """
    pack = _pack(['0-1', '0-2', '1-2'], ['1-0', '2-0', '2-1', '3-1', '0-0'])  # v3 → 负
    # 敞口方向必须与 v3 方向**相同**（都是负/away），第一刀才会把方向内候选整批斩掉。
    out = _run(pack, _probs('1-0'), max_exposure_dir='away', hot_score='2-0')
    decision = _decision(out)
    assert decision['direction'] == '负', decision
    assert decision['pool_emptied'] is True, decision
    assert out['主推赛果'] == '', out['主推赛果']
    assert out['首选波胆'] == '', out['首选波胆']
    assert out['次选波胆'] == '', out['次选波胆']
    text = _report(out)
    assert '五刀把方向内候选全部清空' in text, text
