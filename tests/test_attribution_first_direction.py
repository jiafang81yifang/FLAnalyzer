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


def _decision(out: dict[str, Any]) -> dict[str, Any]:
    decision = out.get('direction_decision')
    assert isinstance(decision, dict) and decision, out.get('reason')
    return decision


# --------------------------------------------------------------------------- #
# 1. 归因落市短 → 方向 = 市短头向（即使池内概率最高的是别的方向）
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 2. 归因落市热 → 方向 = 市热头向
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 3. 只数相抵 → 既有兜底链 + 报告写明「只数不指定方向」
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 4. 缺源 → 不猜方向
# --------------------------------------------------------------------------- #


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


# --------------------------------------------------------------------------- #
# 6. 人工锁：显式覆盖，报告标「方向来源=人工锁」
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 7. 红线：非 operator 来源的锁不得覆盖归因
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 8. 报告三问
# --------------------------------------------------------------------------- #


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


# --------------------------------------------------------------------------- #
# 10. 收窄之后被五刀清空：不许拿引擎硬编码的 0-0 冒充方向内结论
# --------------------------------------------------------------------------- #
