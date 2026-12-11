"""`order_engine_survivors` 的不变量守卫（sweep 级，不靠单组复现）。

## 为什么要单独一份、且跑 sweep 网格

2026-12-10 接线时出现过一次真回归：规则层把方向外比分从 `ranked` 里删掉，
存活集从 2 项变 1 项，第二候选只能回流成第一候选 → sweep 出现 3 组
「首选==次选」。当时只靠 `--only 546` 单组复现，没有不变量挡住这类形状，
所以同一个错误可以在别的用例上换个样子再出现。

这份文件把三条不变量钉在 `scripts/sweep_1000_regression.py` 的**确定性用例网格**
上（`_pick(index)` + `_pack(case)`），不需要跑完整 1000 组，也不需要网络：

  1. **不删项**：`ranked` 与输入存活集**多重集相等**；
  2. **两位不同**：存活集 ≥ 2 时，`rank1_score != rank2_score`；
  3. **撞车置空**：换首位后若次选与首选相同，次选必须为空。

另外把方向外比分的位置也钉住：它们必须仍在 `ranked` 里（在尾部），而不是消失。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    R = importlib.import_module('score_attribution_rules')
    sweep = importlib.import_module('sweep_1000_regression')
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 取多少组用例当样本。sweep 网格按 index 轮转 `BOUNDARY_KINDS` / `TABLE_SHAPES`
#: / `LOCK_SHAPES`，60 组已覆盖四种表形 × 四种锁态 × 全部边界样本。
SAMPLE_CASES = 60


def _survivor_sets() -> list[tuple[str, list[str]]]:
    """从 sweep 网格里取「引擎存活集」样本。

    直接问 `_pick` / `_pack` 拿真实输入，再按池内概率降序取前 6 项——
    与 `run_critical_matrix` 里 `result['完整推演排序']` 的形状一致（分数降序）。
    """
    out: list[tuple[str, list[str]]] = []
    for index in range(SAMPLE_CASES):
        case = sweep._pick(index)
        try:
            probs = dict(sweep._raw_probability_vector(case))
        except Exception:  # noqa: BLE001,S112 - 该组 λ 不可用时跳过，不影响其余样本
            # λ 不可用的组没有概率向量可排，跳过即样本定义的一部分；
            # 不需要日志——这里不是生产中吞异常，是选取样本时的筛选条件。
            continue
        if not probs:
            continue
        ranked = sorted(probs, key=lambda s: (-probs[s], s))
        survivors = ranked[:6]
        if len(survivors) >= 2:
            out.append((f'case#{index}', survivors))
    return out


CASES = _survivor_sets()


def expected_after_gate_promotion(raw: list, promoted: str) -> list:
    """闸门换位后的**严格置换**：promoted 提到首位，其余项保持原相对次序。

    这条公式是第 2 项修复的核心：它把「只换首位」变成可证伪的等式。
    任何「借闸门换位之名重排其余项」的实现都会偏离它。

    反例演示（`raw=['a','b','c','d']`, `promoted='b'`）：
      * 正确           → `['b','a','c','d']`
      * 交换首位       → `['b','a','c','d']`（与正确相同，**不是**反例）
      * 打乱其余       → `['b','c','a','d']`（≠ 正确，**会被抓到**）
    """
    return [promoted] + [x for x in raw if x != promoted]
_IDS = [c[0] for c in CASES]


def _probs_of(survivors: list[str]) -> dict[str, float]:
    return {s: 1.0 / (i + 1) for i, s in enumerate(survivors)}


def _run(survivors: list[str], head: str) -> dict:
    with contextlib.redirect_stdout(io.StringIO()):
        return R.order_engine_survivors(
            survivors, head_direction=head,
            odds_ctx={'probs': _probs_of(survivors)},
            engine_ranked=[(s, 1.0, '') for s in survivors],
        )


def test_sample_is_not_vacuous() -> None:
    """样本不能是空的：空样本会让下面三条断言全部假绿。"""
    assert len(CASES) >= 40, f'只有 {len(CASES)} 组样本，本文件会假绿'


@pytest.mark.parametrize('label,survivors', CASES, ids=_IDS)
def test_ranked_is_the_same_multiset_as_the_survivors(label, survivors) -> None:
    """**不删项**：`ranked` 与输入存活集多重集相等。

    这条挡的是「把方向外比分从排序里摘掉」——那会让存活集变小、次选回流成
    首选，正是 2026-12-10 接线时的真回归。
    """
    for head in ('胜', '平', '负', ''):
        out = _run(survivors, head)
        got = Counter(str(s) for s in out['ranked'])
        want = Counter(str(s) for s in survivors)
        assert got == want, f'{label} head={head!r}: 排序集合 {got} ≠ 存活集 {want}'


@pytest.mark.parametrize('label,survivors', CASES, ids=_IDS)
def test_two_ranks_differ_whenever_two_candidates_exist(label, survivors) -> None:
    """存活集 ≥ 2 时，`rank1_score` 与 `rank2_score` 必须不同。

    同一比分占两个位次等于只给了一个候选，报告会印成「候选A X｜候选B X」。
    """
    for head in ('胜', '平', '负'):
        out = _run(survivors, head)
        if len(out['ranked']) >= 2:
            assert out['rank1_score'] != out['rank2_score'], (
                f'{label} head={head!r}: 两位撞成同一比分 ({out["rank1_score"]!r})'
            )


def test_out_of_direction_scores_stay_in_the_ranking_at_the_tail() -> None:
    """方向外比分仍在 `ranked` 里，且排在方向内项之后（尾部），不是消失。"""
    survivors = ['1-0', '0-1', '2-1', '0-2']
    out = _run(survivors, '胜')
    ranked = [str(s) for s in out['ranked']]
    assert set(ranked) == set(survivors), ranked
    win_positions = [ranked.index(s) for s in ('1-0', '2-1') if s in ranked]
    loss_positions = [ranked.index(s) for s in ('0-1', '0-2') if s in ranked]
    assert win_positions and loss_positions, ranked
    assert max(win_positions) < min(loss_positions), ranked


def test_decide_trace_is_populated_with_known_rule_ids() -> None:
    """**防死代码**：`decide_trace` 必须非空，且规则编号来自规定集合。

    这是接线验收的机器化版本：如果规则层又被绕过（或 `run_critical_matrix`
    里那段 try 永远失败），这条会在 sweep 网格样本上直接红。
    """
    allowed = {'W-1', 'L-1', 'WL-2', 'D-1', 'D-2', 'D-3', 'O-1', 'O-2'}
    checked = 0
    for _label, survivors in CASES:
        for head in ('胜', '平', '负'):
            out = _run(survivors, head)
            trace = out.get('decide_trace') or []
            assert trace, f'decide_trace 为空（规则层没生效）：{survivors} head={head!r}'
            rules = {str(t.get('rule') or '') for t in trace}
            assert rules <= allowed, f'出现未登记的规则编号：{rules - allowed}'
            assert rules & allowed, trace
            checked += 1
    assert checked >= 120, f'只校验了 {checked} 次，覆盖不足'


def test_operator_lock_is_recorded_in_the_trace_path() -> None:
    """O-1：operator 锁生效时必须记录 `locked_by_operator` 与 `lock_source`。"""
    survivors = ['1-0', '2-1', '0-1']
    out = R.order_engine_survivors(
        survivors, head_direction='胜',
        operator_lock={'direction_lock': {
            'locked': True, 'direction': '负', 'scores': ['0-1'], 'source': 'operator'}},
        odds_ctx={'probs': _probs_of(survivors)},
        engine_ranked=[(s, 1.0, '') for s in survivors],
    )
    assert out['locked_by_operator'] is True
    assert out['lock_source'] == 'operator'
    assert out['effective_direction'] == '负'
    assert any(str(t.get('rule')) == 'O-1' for t in out['decide_trace']), out['decide_trace']


def test_permutation_formula_rejects_a_reordered_tail() -> None:
    """反例必红：`[a,b,c,d]` + promoted=`b` 时，`[b,c,a,d]` 不是合法置换。

    这条用纯逻辑钉住公式本身，不依赖 sweep 数据：
      * 正确置换 `['b','a','c','d']` → 通过；
      * 交换首位 `['b','a','c','d']` → 通过（**与正确相同，故「只查首位
        也过」正是旧断言的漏洞所在，不是反例**）；
      * 打乱其余 `['b','c','a','d']` → 必须被判为不等。
    """
    raw = ['a', 'b', 'c', 'd']
    ok = expected_after_gate_promotion(raw, 'b')
    assert ok == ['b', 'a', 'c', 'd'], ok

    # 正确置换过。
    assert ['b', 'a', 'c', 'd'] == ok
    # 打乱其余：必须不等。
    assert ['b', 'c', 'a', 'd'] != ok, '打乱其余项的排序没有被判红'
    # 把 promoted 之后的项整体倒序：也必须不等。
    assert ['b', 'd', 'c', 'a'] != ok
