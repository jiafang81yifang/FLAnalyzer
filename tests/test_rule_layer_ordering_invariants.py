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
import functools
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


def test_adapter_clears_secondary_when_it_collides_with_the_new_primary() -> None:
    """换首位后次选与首选撞车时，适配层必须把次选置空。

    这条钉的是**适配层**那一侧的行为（`run_critical_matrix` 里换 `首选波胆`
    之后对 `次选波胆` 的收口），不是规则层。
    """
    import inspect

    src = inspect.getsource(DSA.run_critical_matrix)
    assert "_secondary_cleared = bool(_new_second) and _new_second == _new_first" in src, (
        '换首位后没有对「次选==首选」收口：同一比分会被印成两位'
    )
    assert "gated['次选波胆'] = '' if _secondary_cleared else _new_second" in src, (
        '撞车置空没有落到 `次选波胆` 上'
    )
    assert "'secondary_cleared': bool(" in src, '撞车置空的事实没有留痕'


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


# --------------------------------------------------------------------------- #
# 生产链路的两条护栏（用户 2026-12-10 约束 5）
# --------------------------------------------------------------------------- #
def _run_production(**kwargs):
    """跑一次 `run_critical_matrix`（用 sweep 网格的真实输入）。"""
    case = sweep._pick(12)
    pack = sweep._pack(case)
    probs = dict(sweep._raw_probability_vector(case))
    base = {
        'pack': pack, 'poisson_probs': probs, 'ou_line': 2.5, 'over_odds': 1.90,
        'max_exposure_dir': 'neutral', 'hot_score': '', 'defense_focus': 'neutral',
    }
    base.update(kwargs)
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(**base)


#: 抽样下标。**两次教训**：
#:
#: 1. 2026-12-10 首版只抽 [0,3,12,27,41]，恰好全落在「闸门没换位」的组里，
#:    25% 的改写组次一个都没抓到；
#: 2. 改抽 `range(0,200,5)` 之后仍然漏掉 case#1 —— 那正是被人工抽查发现的那组，
#:    因为 1 不是 5 的倍数。
#:
#: 所以这里用**连续区间 0..119**（sweep 网格按 index 轮转表形/边界/锁态，
#: 120 组已覆盖四轮），并显式并入已知问题下标。宁可慢一点，不要假绿。
_INVARIANT_INDICES = sorted(set(range(120)) | {1, 6, 7, 14, 22, 25, 26, 34, 42, 52})


@pytest.mark.parametrize('index', _INVARIANT_INDICES)
def test_rule_layer_never_rewrites_the_engine_ranking(index) -> None:
    """护栏一：**规则层**不得改写引擎排序（闸门换位是既有合法行为）。

    精确形式：
      * 闸门没换位（`plausibility_gate.demoted` 为空）→ 两份排序必须逐位相同；
      * 闸门换过位 → 只允许「首位换成闸门 promote 的那个」，集合仍相同。

    这条挡的是「规则层或选号层偷偷写 `完整推演排序`」：实测 2026-12-10 首版
    接线时选号层仍在校验后写这个字段，200 组里有 50 组被改。
    """
    case = sweep._pick(index)
    pack = sweep._pack(case)
    probs = dict(sweep._raw_probability_vector(case))
    if not probs:
        pytest.skip('该组无概率向量')
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
            max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
        )
    if not out.get('available'):
        pytest.skip(f'case#{index} 引擎不可用（{out.get("reason")!r}），无排序可比')
    final = list(out['完整推演排序'])
    raw = list(out['完整推演排序_raw'])
    gate = out.get('plausibility_gate') or {}

    # 集合永远相同（不删项、不新增项）。
    assert sorted(x[0] for x in final) == sorted(x[0] for x in raw), (
        f'case#{index}: 比分集合被改'
    )
    if not gate.get('demoted'):
        assert final == raw, (
            f'case#{index}: 闸门没换位，排序却被改写——有别的层在写 完整推演排序'
        )
    else:
        # 闸门换位是**唯一**允许的改动，且**只动首位**。
        #
        # 2026-12-10 变异测试补：这一支原先只断言「首位 = gate.promoted」，
        # 于是「借闸门换位之名把第 2..n 位偷偷重排」能整条通过（实测：把
        # `raw[1:]` 倒序后守卫仍绿）。所以这里再加两条：
        #   * 首位必须是闸门 promote 的那个；
        #   * 第 2..n 位必须与 raw **逐位相同**（一个都不许动）。
        promoted = str(gate.get('promoted'))
        assert str(final[0][0]) == promoted, (
            f'case#{index}: 换位后首位 {final[0][0]!r} ≠ 闸门 promote {promoted!r}'
        )
        # 闸门的**精确语义**是「把 promoted 稳定提到首位，其余项保持原相对次序」
        # （实测 25/25 组吻合），不是「与首位交换」。所以整条 final 由 raw 与
        # promoted 完全决定，可以逐位断言 —— 这比「只看首位」强得多：
        # 任何层若借闸门换位之名重排其余项，这里立刻红。
        expected = expected_after_gate_promotion([r[0] for r in raw], promoted)
        assert [r[0] for r in final] == expected, (
            f'case#{index}: 闸门换位后的排序不等于「promoted 提到首位 + 其余保持次序」\n'
            f'  final   ={[r[0] for r in final]}\n'
            f'  expected={expected}'
        )


def test_selection_layer_is_read_only() -> None:
    """选号层不得再写排序或三格：定序权已移交规则层。

    2026-12-10 首版接线时两层同时定序，是「完整推演排序被改」的主因。
    """
    import inspect

    src = inspect.getsource(DSA.run_critical_matrix)
    assert "gated['完整推演排序'] = list(selection['ranked'])" not in src, (
        '选号层仍在写 完整推演排序'
    )
    assert "gated['首选波胆'] = selection['primary']" not in src, (
        '选号层仍在写 首选波胆'
    )
    assert "selection['read_only'] = True" in src, '选号层没有标明只读'


@pytest.mark.parametrize('index', [0, 3, 12, 27, 41])
def test_decision_three_cells_derive_from_rule_layer_ranked(index) -> None:
    """护栏二：`首选波胆`/`次选波胆`/`主推赛果` 严格由 `rule_layer.ranked` 派生。

    「只覆盖三格、不留排序」会退化成无法复盘的补丁；所以这里钉住三格与
    `rule_layer.ranked` 前两位的一致性，并核对撞车置空的事实被记录。
    """
    case = sweep._pick(index)
    pack = sweep._pack(case)
    probs = dict(sweep._raw_probability_vector(case))
    if not probs:
        pytest.skip('该组无概率向量')
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
            max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
        )
    layer = out.get('rule_layer') or {}
    ranked = list(layer.get('ranked') or [])
    if not ranked:
        # 方向未形成时规则层不接管，三格交回引擎结论——这是允许的形状，
        # 但要能从 `rule_layer` 看出「没接管」而不是「接管了却留空」。
        assert layer.get('ranked') in (None, []), layer
        return
    assert str(out['首选波胆']) == str(ranked[0][0]), (
        f'case#{index}: 首选波胆 {out["首选波胆"]!r} ≠ rule_layer.ranked[0] {ranked[0][0]!r}'
    )
    if len(ranked) >= 2:
        expected_second = '' if str(ranked[1][0]) == str(ranked[0][0]) else str(ranked[1][0])
        assert str(out['次选波胆']) == expected_second, (
            f'case#{index}: 次选波胆 {out["次选波胆"]!r} ≠ 由 ranked[1] 派生的 '
            f'{expected_second!r}'
        )
    assert str(out['主推赛果']) == str(pipe._score_wdl(str(ranked[0][0]))), (
        f'case#{index}: 主推赛果与 ranked[0] 不同向'
    )
    # `rule_layer.ranked` 必须是**完整**的排序：与引擎排序同集合（含被降位项）。
    assert {str(r[0]) for r in ranked} == {str(r[0]) for r in (out['完整推演排序'] or [])}, (
        f'case#{index}: rule_layer.ranked 丢了项'
    )


def test_rule_layer_does_not_take_over_when_direction_is_unformed() -> None:
    """方向未形成（缺源/只数不指定）时规则层**不接管**，不自己推一个方向。

    这条挡的是「用 WL-2 从第一候选反推方向」被误用到缺源场次：那会把
    「没有结论」变成「有结论」（实测会把 005/前进之鹰这类缺源场次凭空改成平局）。
    """
    case = sweep._pick(12)
    probs = dict(sweep._raw_probability_vector(case)) or {}
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack={}, poisson_probs=probs, candidates_15=['1-0', '1-1', '0-1'],
            max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
            ou_line=2.5, over_odds=1.90,
        )
    decision = out.get('direction_decision') or {}
    if not decision.get('direction'):
        layer = out.get('rule_layer') or {}
        assert not layer.get('ranked'), f'方向未形成却接管了：{layer}'


def _run_case(index: int) -> dict:
    case = sweep._pick(index)
    pack = sweep._pack(case)
    probs = dict(sweep._raw_probability_vector(case))
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(
            pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
            max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
        )


@functools.lru_cache(maxsize=1)
def _reader_block_survey() -> tuple[tuple[int, bool, object], ...]:
    """样本普查：每组「规则层是否接管」+「闸门是否换位」。

    返回 `(index, rule_layer_formed, demoted)` 三元组。参数化与下面的覆盖守卫
    共用同一份普查，避免两处各算一遍、各说一套。
    """
    rows: list[tuple[int, bool, object]] = []
    for index in range(SAMPLE_CASES):
        out = _run_case(index)
        formed = bool((out.get('rule_layer') or {}).get('ranked_scores'))
        demoted = (out.get('plausibility_gate') or {}).get('demoted')
        rows.append((index, formed, demoted if formed else None))
    return tuple(rows)


#: 规则层接管的组才是本条测试的有效样本（方向未形成的由上面那条专门覆盖）。
_READER_BLOCK_IDS = [f'case{i}' for i, formed, _ in _reader_block_survey() if formed]


def test_reader_block_sample_covers_both_gate_branches() -> None:
    """样本必须**同时**含「换位」与「未换位」两组，否则下面那条会退化成单支假绿。

    这条是 2026-12-10 回归的直接教训：`test_reader_block_names_both_rankings_separately`
    原先只取 case#3，而无条件断言 `完整推演排序 == 完整推演排序_raw`。一旦该组
    发生合法闸门换位（`demoted='0-2' / promoted='0-1'`），断言就红——**测试写错了**，
    不是代码错。改成两支都断言之后，这里再钉住样本确实覆盖两支，防止有人把
    换位样本从参数化里删掉、让另一支失去检查对象。
    """
    survey = _reader_block_survey()
    formed = [r for r in survey if r[1]]
    swapped = [r[0] for r in formed if r[2]]
    steady = [r[0] for r in formed if not r[2]]
    assert len(formed) >= 20, f'规则层接管样本只有 {len(formed)} 组，本条测试会假绿'
    assert swapped, '样本里没有一组发生闸门换位——换位分支无从覆盖'
    assert steady, '样本里没有一组未换位——等值分支无从覆盖'


@pytest.mark.parametrize('index', [int(i[4:]) for i in _READER_BLOCK_IDS], ids=_READER_BLOCK_IDS)
def test_reader_block_names_both_rankings_separately(index: int) -> None:
    """约束 2：读者可见块必须把两个排序**分名**写出。

    `完整推演排序` 是引擎原始推演（审计用、永不改），`规则层排序` 是最终决策序。
    读者不能把前者误读成结论；也不许把前者删掉或改名糊过去。

    **两份排序的关系分两支断言**（闸门换位是既有合法行为，不是规则层改写）：

      * 闸门没换位（`plausibility_gate.demoted` 为空）→ 逐位相同；
      * 闸门换过位 → 只允许「promoted 提到首位 + 其余保持原相对次序」这一个置换，
        公式与 `test_rule_layer_never_rewrites_the_engine_ranking` 共用。

    2026-12-10 修正：原实现只取 case#3 且无条件要求逐位相同，在该组发生合法换位
    后变红。当时若把断言直接放宽（或翻成「长度相等」）就会丢掉「规则层不许借闸门
    之名改写排序」这条守卫，所以两条分支都保留。
    """
    out = _run_case(index)
    layer = out.get('rule_layer') or {}
    if not layer.get('ranked_scores'):
        pytest.skip('该组方向未形成，规则层不接管（另一条测试已覆盖）')
    with contextlib.redirect_stdout(io.StringIO()):
        text = '\n'.join(DSA.format_critical_matrix_tg_lines(out))
    assert '规则层排序（最终决策序）' in text, text[-2000:]
    # 引擎原始推演仍必须存在（不许删掉或改名糊过去）。
    assert '完整推演排序' in str(out) and out.get('完整推演排序') is not None

    raw = [r[0] for r in (out.get('完整推演排序_raw') or [])]
    final = [r[0] for r in (out.get('完整推演排序') or [])]
    gate = out.get('plausibility_gate') or {}
    promoted = gate.get('promoted')
    if not gate.get('demoted'):
        assert final == raw, (
            f'case#{index}: 闸门没换位，`完整推演排序` 却 ≠ `完整推演排序_raw`\n'
            f'  final={final}\n  raw  ={raw}'
        )
    else:
        assert promoted is not None, f'case#{index}: 闸门给了 demoted 却没给 promoted'
        expected = expected_after_gate_promotion(raw, str(promoted))
        assert final == expected, (
            f'case#{index}: 换位后排序不等于「promoted 提到首位 + 其余保持次序」\n'
            f'  final   ={final}\n  expected={expected}\n  raw={raw} promoted={promoted!r}'
        )


def test_gate_numbers_match_the_final_primary() -> None:
    """约束 3：闸门的 `head`/`head_prob` 必须与**规则层首位**同源同值。"""
    for index in (0, 3, 12, 27, 41):
        case = sweep._pick(index)
        pack = sweep._pack(case)
        probs = dict(sweep._raw_probability_vector(case))
        if not probs:
            continue
        with contextlib.redirect_stdout(io.StringIO()):
            out = DSA.run_critical_matrix(
                pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
                max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
            )
        gate = out.get('plausibility_gate') or {}
        if not gate or not (out.get('rule_layer') or {}).get('ranked_scores'):
            continue
        primary = str(out['首选波胆'])
        assert str(gate.get('head')) == primary, (
            f'case#{index}: gate.head {gate.get("head")!r} ≠ 首选波胆 {primary!r}'
        )
        assert gate.get('head_prob') == pytest.approx(
            float(probs.get(primary, 0.0) or 0.0)), (
            f'case#{index}: gate.head_prob 与首位概率不同值'
        )
        # 引擎原首位与原始概率必须留作追溯字段。
        assert 'engine_head' in gate and 'engine_head_prob' in gate, gate


# --------------------------------------------------------------------------- #
# 闸门换位：严格置换不变量（第 2 项修复）
# --------------------------------------------------------------------------- #
def test_gate_promotion_is_a_strict_permutation_of_the_raw_ranking() -> None:
    """端到端：`final` 必须**精确等于** raw 的严格置换（promoted 提前）。

    与 `test_rule_layer_never_rewrites_the_engine_ranking` 的分工：那条管
    「闸门没换位时逐位相等」，这条管「换位后必须是置换」。两条合起来把
    「借换位之名动第 2..n 位」这条缝隙堵死。
    """
    checked = 0
    for _label, survivors in CASES:
        case = _label
        idx = int(case.split('#')[1])
        c = sweep._pick(idx)
        pack = sweep._pack(c)
        probs = dict(sweep._raw_probability_vector(c))
        if not probs:
            continue
        with contextlib.redirect_stdout(io.StringIO()):
            out = DSA.run_critical_matrix(
                pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
                max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
            )
        if not out.get('available'):
            continue
        gate = out.get('plausibility_gate') or {}
        if not gate.get('demoted'):
            continue
        final = [str(r[0]) for r in (out.get('完整推演排序') or [])]
        raw = [str(r[0]) for r in (out.get('完整推演排序_raw') or [])]
        promoted = str(gate.get('promoted'))
        assert final == expected_after_gate_promotion(raw, promoted), (
            f'{case}: 换位后不是严格置换\n  final={final}\n  expected='
            f'{expected_after_gate_promotion(raw, promoted)}'
        )
        # 置换必然保持多重集（不删项、不新增）。
        assert Counter(final) == Counter(raw), f'{case}: 多重集不相等'
        checked += 1
    assert checked >= 1, '样本里没有闸门换位的组，本测试会假绿'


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
