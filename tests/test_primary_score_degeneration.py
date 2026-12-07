"""首选退化（0-0 恒为首选）的回归守卫。

## 缺陷（用户 r14 实机日志，22 场连跑）

10 场里 8 场的 `🎯 第三步矩阵结果: 首选=0-0`。最荒谬的是前进之鹰 vs 特温特：
λ=(1.055, 2.617) 合计 3.672、大小球盘口 3.5、市场最热是客胜 57.6%，
0-0 的泊松概率只有 2.54%，却当首选；同场次选才是 1-1。

## 根因（H2，不是 H1）

同池同入参下的 2×2×2 因子实验（7 场真实 λ / 盘口，见
`internal/2026-12-06-primary-score-degeneration.md`）：

| 第二刀 | 0-0∈市短比分(+60) | +35 三盘通杀 | 0-0 当首选 |
|---|---|---|---|
| 开 | 开 | 开 | 6/7 |
| **关** | 开 | 开 | **6/7** |
| **关** | 关 | **关** | **0/7** |

**把第二刀整个关掉，0-0 仍然 6/7 首选** —— 「第二刀清空池 → 安全阀回灌」不是
必要条件（H1 不成立）。算术上 H1 也不成立：原始赔率差口径下日志写的是
`市热 9 / 市短 18`，15 池最多被杀 9 项、至少存活 6 项，池不可能被清空；
极度过热熔断又需要 `heat_concentration_ratio`，赔率差口径根本算不出这个数。

真正的原因是第五步的两条固定加成：`total_goals == 0` 的 **+35**（三盘通杀核弹）
与「市短比分」命中项的 **+60**。两条都只有 0 球格能吃到，合计 95 分，比任何
非零球格的理论概率上限（≈11 分）高一个数量级。

## 修法

引擎本体（`critical_matrix_engine.py`）是用户逐字给定的，**一个字不改**。
界加在适配层 `run_critical_matrix` 上：首选的理论概率必须达到**池内最高理论
概率的 65%**，否则换成引擎排序里第一个达标的比分。**不删比分、不改分数**
（`完整推演排序_raw` 保留引擎原样那一份），也不「禁用 0-0」——低盘口场里 0-0
本来就是池内第一概率，它照旧当首选（用例 C 钉这一条）。

阈值 0.65 的依据：退化场里 0-0 的池内概率只有最高项的 27%–42%，而它该被保留的
场次都在 65% 以上。放宽到 0.45 时 7 场里 5 场仍是 0-0（等于没修），收紧到 0.75
会把合理首选 1-1 / 1-0 也挡掉。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    DSA = importlib.import_module('blade_deepseek_pipeline').DeepSeekAnalyzer
    pipe = importlib.import_module('blade_deepseek_pipeline')
    app = importlib.import_module('app_v84_hermes')

_poisson_score_probs = pipe._poisson_score_probs


# --------------------------------------------------------------------------- #
# 夹具：A1 的 15 池 = 泊松前 15（与 `execute_15to2_matrix` 的 step1_pool 同口径）
# --------------------------------------------------------------------------- #
def _pool(lh: float, la: float, force_zero_zero: bool = True) -> dict[str, float]:
    probs = {s: float(v) for s, v in _poisson_score_probs(lh, la).items() if '-' in s}
    pool = dict(sorted(probs.items(), key=lambda kv: -kv[1])[:15])
    if force_zero_zero and '0-0' not in pool:
        # 融合矩阵/市场修正后 0-0 进池是真实形状；这里显式放进去，
        # 让「0-0 在池内却被闸门拦下」这件事可测，而不是因为它没进池而侥幸通过。
        pool['0-0'] = probs['0-0']
    return pool


def _run(lh: float, la: float, ou: float, hot, short, focus: str, fav: str,
         hot_score: str = '', pool: dict[str, float] | None = None) -> dict:
    pool = pool if pool is not None else _pool(lh, la)
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(
            pack={},
            candidates_15=list(pool),
            poisson_probs=dict(pool),
            max_exposure_dir=fav,
            hot_score=hot_score or max(pool, key=lambda s: pool[s]),
            defense_focus=focus,
            market_heat_dirs=[],
            market_heat_scores=list(hot),
            market_short_dirs=[],
            market_short_scores=list(short),
            ou_line=ou,
            over_odds=1.95,
        )


def _wdl(score: str) -> str:
    h, a = (int(x) for x in score.split('-'))
    return '胜' if h > a else '负' if h < a else '平'


#: 前进之鹰形态：λ=(1.055, 2.617)、OU=3.5、客胜最热。
#: 市热/市短按去水概率差口径的分布形状（19/12 那一路：中高总进球格被竞彩压低）。
HERENVEEN_HOT = ['1-0', '2-0', '2-1', '3-0', '3-2', '4-0', '4-1', '0-1', '0-2']
HERENVEEN_SHORT = ['1-2', '0-2', '1-3', '0-3', '1-1', '1-4', '2-2', '2-3', '2-4', '1-5', '0-5']


# --------------------------------------------------------------------------- #
# 用例 A：前进之鹰形态 —— 首选不得是 0-0
# --------------------------------------------------------------------------- #
def test_case_a_heerenveen_shape_never_picks_zero_zero() -> None:
    """λ 合计 3.672、盘口 3.5，0-0 只有 2.54% —— 首选必须是合理比分。"""
    out = _run(1.055, 2.617, 3.5, HERENVEEN_HOT, HERENVEEN_SHORT, 'away_win', 'away', '1-2')
    assert out['available'] is True
    assert out['首选波胆'] != '0-0', (
        f"前进之鹰形态首选仍是 0-0；完整排序={out['完整推演排序'][:3]}"
    )
    # 首选总进球不得与 3.5 的盘口相差 2 球以上（0-0 是差 3.5 球）
    h, a = (int(x) for x in out['首选波胆'].split('-'))
    assert abs(h + a - 3.5) <= 2.5, f"首选 {out['首选波胆']} 与 OU=3.5 相差过大"


def test_case_a_gate_is_recorded_not_silent() -> None:
    """首位 0-0 必须被挡下，且任何替换都要留痕；不许静默改写名次。

    ## 为什么这条不再断言「闸门把 0-0 换下来」

    旧实现里，只要 `market_short_dirs` / `market_heat_dirs` 有一个是空的，
    `run_critical_matrix` 就把**整个第五步**的输入喂空——包括调用方明明给了的
    `market_short_scores`。于是 1-1 的 +60「市短盲区黄金比分」被丢掉，0-0 靠
    +35 独占首位，再由合理性闸门把 0-0 换下来。**闸门在替一个适配层缺陷兜底**。

    现在只清「真缺」的那几格（`market_short_dirs`），调用方给的
    `market_short_scores` 照常生效，1-1 的 +60 还在，它本来就该是第一。
    最终结论与旧路径一致（首选 1-1、主推 平），但不再需要闸门出手——
    所以这条改成断言**不变量**：0-0 不得成为首选；若闸门真的换了首位，
    就必须留下被换下者与概率。这样既守住原意，也不再依赖某一条兜底路径。
    """
    out = _run(1.055, 2.617, 3.5, HERENVEEN_HOT, HERENVEEN_SHORT, 'away_win', 'away', '1-2')
    assert out['首选波胆'] != '0-0', out['完整推演排序'][:3]
    gate = out.get('plausibility_gate') or {}
    if gate.get('demoted'):
        # 换了首位就必须留痕：被换下者、它的池内概率、接任者都在。
        assert gate.get('promoted') == out['首选波胆'], gate
        text = '\n'.join(out['五阶绞杀日志'])
        assert '[合理性闸门]' in text, text
        assert gate['demoted'] in text, text
    # 报告面不许出现裸「首选」（只许 `首选波胆` 这类确切短语）：
    # `scripts/scan_report_surfaces.py` 的措辞扫描会把它算成违规。
    for line in out['五阶绞杀日志']:
        if '合理性闸门' in line:
            assert '首选' not in line.replace('首选波胆', ''), line


def test_case_a_raw_ranking_is_preserved_for_audit() -> None:
    """引擎原样排序必须原封不动留着：闸门只换首位，不删不改分数。

    ## 为什么这里不再断言 `raw[0] == '0-0'`

    `raw` 保留的是引擎**原样**那一份，它长什么样取决于喂给引擎的入参。
    旧实现会因为缺 `market_short_dirs` 而把 `market_short_scores` 一起清空，
    于是 0-0 靠 +35 登顶、再由闸门换下来——`raw[0] == '0-0'` 是那条缺陷
    路径的副产物。现在只清真缺的那几格，1-1 的 +60 正常生效，引擎首位本来
    就是 1-1，闸门无需出手。

    真正要守的不变量与入参无关：`raw` 与最终排序是**同一个比分集合、同一批
    分数**，只可能换了顺序。这一条照旧钉死。
    """
    out = _run(1.055, 2.617, 3.5, HERENVEEN_HOT, HERENVEEN_SHORT, 'away_win', 'away', '1-2')
    raw = out.get('完整推演排序_raw') or []
    assert raw, '引擎原样排序必须留档'
    # 同一个比分集合、同一批分数，只换了顺序
    assert sorted(raw) == sorted(out['完整推演排序']), (raw, out['完整推演排序'])
    # 闸门没有换首位时，两份必须逐位一致（没有「静默改写」）。
    if not (out.get('plausibility_gate') or {}).get('demoted'):
        assert raw == list(out['完整推演排序']), (raw, out['完整推演排序'])


# --------------------------------------------------------------------------- #
# 用例 B：纽卡斯尔形态 —— 深盘 -0.75、主队强 → 首选在主胜方向
# --------------------------------------------------------------------------- #
def test_case_b_deep_home_handicap_primary_points_home() -> None:
    """λ=(1.743, 0.779) 深盘 -0.75：首选必须落在主胜方向。"""
    out = _run(
        1.743, 0.779, 2.5,
        ['0-3', '0-4', '1-3', '1-4', '2-3', '2-4', '0-5'],
        ['1-0', '2-0', '1-1', '0-0', '2-1', '0-1', '3-0'],
        'home_win', 'away', '1-0',
    )
    assert _wdl(out['首选波胆']) == '胜', (
        f"深盘主队强却给了 {out['首选波胆']}；排序={out['完整推演排序'][:3]}"
    )
    assert out['主推赛果'] == '胜', out['主推赛果']


def test_case_b_primary_and_direction_never_contradict() -> None:
    """`主推赛果` 必须由**最终**首选反推，否则报告会写「首选 2-0 / 主推 平」。"""
    out = _run(
        1.743, 0.779, 2.5,
        ['0-3', '0-4', '1-3', '1-4', '2-3', '2-4', '0-5'],
        ['1-0', '2-0', '1-1', '0-0', '2-1', '0-1', '3-0'],
        'home_win', 'away', '1-0',
    )
    assert out['主推赛果'] == _wdl(out['首选波胆']), (out['主推赛果'], out['首选波胆'])


# --------------------------------------------------------------------------- #
# 用例 C：低盘口 + 0-0 是池内第一概率 → 0-0 仍然可以当首选
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('ou', [1.5, 1.75, 2.0])
def test_case_c_low_line_zero_zero_still_allowed_as_primary(ou: float) -> None:
    """0-0 是池内第一概率、盘口 ≤2.0：闸门不得误伤它。

    这一条是「不许简单禁用 0-0」的硬约束：它不是按比分名字拦，而是按概率拦。
    """
    lh, la = 0.80, 0.72
    pool = _pool(lh, la)
    top = max(pool, key=lambda s: pool[s])
    assert top == '0-0', f'夹具前提不成立：池内第一概率是 {top}，不是 0-0'
    out = _run(lh, la, ou, ['1-0', '2-0'], ['0-0'], 'draw', 'home', '1-0', pool=pool)
    assert out['首选波胆'] == '0-0', (
        f"0-0 是池内第一概率（{pool['0-0'] * 100:.1f}%），闸门不该把它换掉；"
        f"实际 {out['首选波胆']}"
    )
    assert (out.get('plausibility_gate') or {}).get('demoted') is None


def test_case_c_zero_zero_survives_even_when_it_is_the_market_short() -> None:
    """0-0 同时是「市短比分之一」（吃 +60）时也必须照旧：闸门看概率，不看标签。"""
    out = _run(0.80, 0.72, 1.75, ['1-0', '2-0'], ['0-0'], 'draw', 'home', '1-0')
    assert out['首选波胆'] == '0-0', out['完整推演排序'][:3]


# --------------------------------------------------------------------------- #
# 闸门本身：只换首位、不达标就原样放行
# --------------------------------------------------------------------------- #
def test_gate_promotes_first_eligible_and_keeps_everything_else() -> None:
    ranked = [('0-0', 98.0, '三盘通杀核弹'), ('1-1', 2.0, '常规博弈留存'),
              ('2-1', 1.5, '常规博弈留存')]
    probs = {'0-0': 0.025, '1-1': 0.09, '2-1': 0.08}
    gate = DSA._plausibility_gate(ranked, ['0-0', '1-1', '2-1'], probs)
    assert gate['ranked'][0][0] == '1-1', gate
    assert gate['demoted'] == '0-0' and gate['promoted'] == '1-1'
    assert sorted(gate['ranked']) == sorted(ranked), '闸门不许改分数或删比分'


def test_gate_leaves_the_ranking_alone_when_nobody_qualifies() -> None:
    """整个排序里没有一个比分在池内（概率来源）时**原样返回**——绝不硬挑一个。"""
    ranked = [('4-0', 60.0, '市短盲区黄金比分'), ('5-0', 50.0, '常规博弈留存')]
    # 池内只有 1-0 / 1-1；排序里那两个不在池内，因此拿不到池内概率依据。
    gate = DSA._plausibility_gate(ranked, ['1-0', '1-1'], {'1-0': 0.12, '1-1': 0.10})
    assert gate['ranked'] == ranked, gate
    assert gate['demoted'] is None
    assert gate.get('no_eligible') is True


def test_gate_is_inert_without_probabilities() -> None:
    """没有概率就没有依据：池/概率缺任一项时闸门不加界。"""
    ranked = [('0-0', 98.0, '三盘通杀核弹')]
    assert DSA._plausibility_gate(ranked, [], {'0-0': 0.0})['ranked'] == ranked
    assert DSA._plausibility_gate(ranked, ['0-0'], {})['ranked'] == ranked
    assert DSA._plausibility_gate([], ['0-0'], {'0-0': 1.0})['ranked'] == []


def test_gate_floor_is_the_documented_ratio() -> None:
    """阈值是文档写的那一个数：改成别的值会让退化场回来或误伤合理首选。"""
    assert DSA.PRIMARY_FLOOR_RATIO == pytest.approx(0.65)


# --------------------------------------------------------------------------- #
# 用例 D：DPS 禁入数与池子缩减数一致
# --------------------------------------------------------------------------- #
def _dps_input(pool: list[str], probs: dict[str, float], market: dict[str, float]):
    """按生产形状构造 `process_and_filter` 的入参：15 池在前，池外补齐在后。"""
    inv = {k: 1.0 / v for k, v in market.items() if v and v > 0}
    total = sum(inv.values())
    raw = []
    for s in pool + [s for s in probs if '-' in s and s not in pool]:
        tp = float(probs.get(s, 0.0))
        mp = (inv.get(s, 0.0) / total) if total > 0 else 0.0
        raw.append({'score': s, 'theory_p': tp, 'market_p': mp,
                    'ibi': (mp / tp) if tp > 0 else 0.0, 'delta': mp - tp})
    return raw


#: 市均 25 项（海伦芬形状，取自 tests/test_engine_market_odds_input.py）。
MARKET_25 = {
    '1-0': 6.60, '2-0': 11.50, '2-1': 8.10, '3-0': 25.00, '3-1': 17.00, '3-2': 27.50,
    '4-0': 62.00, '4-1': 45.00, '4-2': 71.00, '5-0': 152.0, '5-1': 118.0, '5-2': 180.0,
    '0-0': 13.50, '1-1': 7.80, '2-2': 13.20, '3-3': 40.0,
    '0-1': 15.00, '0-2': 28.00, '1-2': 18.00, '1-3': 52.0, '0-3': 70.0,
    '2-3': 42.0, '0-4': 90.0, '1-4': 60.0, '2-4': 75.0,
}


def _run_dps(lh: float, la: float, *, with_pool_scores: bool = True) -> tuple[str, list, list]:
    probs = _poisson_score_probs(lh, la)
    pool = [s for s, _ in sorted(
        ((s, p) for s, p in probs.items() if '-' in s), key=lambda kv: -kv[1])[:15]]
    raw = _dps_input(pool, probs, MARKET_25)
    out = io.StringIO()
    kwargs = {'pool_scores': pool} if with_pool_scores else {}
    with contextlib.redirect_stdout(out):
        nodes, _nuclear = app.DynamicPoolSelector.process_and_filter(
            raw, match_id=f'dps-{lh}-{la}', **kwargs)
    lines = [ln for ln in out.getvalue().splitlines() if 'DPS禁入' in ln]
    return (lines[0].strip() if lines else ''), nodes, pool


@pytest.fixture(autouse=True)
def _clear_dps_cache():
    app._DPS_BAN_SUMMARY_SEEN.clear()
    yield
    app._DPS_BAN_SUMMARY_SEEN.clear()


@pytest.mark.parametrize('lh,la', [(1.055, 2.617), (1.743, 0.779), (0.882, 1.942),
                                   (1.529, 0.682), (2.137, 1.281)])
def test_case_d_ban_count_reconciles_with_pool_shrink(lh: float, la: float) -> None:
    """`池内禁入 + 池外替补 == 池规模 before − after`，且与返回池的实测一致。

    这就是用户日志里「禁入 n=14 而池子 15→14」的反面：那条 n 数的是**整个输入**
    里被禁的项数（含池外），池外项被禁并不直接改池规模；池内禁入才是与池子缩减
    同量纲的那个数。
    """
    line, nodes, pool = _run_dps(lh, la)
    assert line, '应当打出禁入汇总'
    got = {k: int(v) for k, v in re.findall(r'(池内禁入|池外禁入|n)=(\d+)', line)}
    m = re.search(r'池规模 (\d+)→(\d+)', line)
    assert m, line
    before, after = int(m.group(1)), int(m.group(2))
    # 恒等式：总数拆成池内 + 池外
    assert got['n'] == got['池内禁入'] + got['池外禁入'], line
    # 恒等式：池规模缩减 == 池内禁入 + 池外替补
    kept_from_pool = [n.score_str for n in nodes if n.score_str in set(pool)]
    assert after == len(kept_from_pool), (after, len(kept_from_pool), line)
    assert before - after == len(pool) - len(kept_from_pool), line
    m2 = re.search(r'池内禁入(\d+)\+池外替补(\d+)=(\d+)', line)
    assert m2, line
    inside, displaced, total = (int(x) for x in m2.groups())
    assert inside == got['池内禁入'], line
    assert inside + displaced == total == before - after, line


def test_case_d_ban_line_says_where_the_numbers_come_from() -> None:
    """禁入行必须同时给出池内/池外与池规模，读者不必再去猜「n 为什么对不上池子」。"""
    line, _nodes, _pool = _run_dps(1.055, 2.617)
    for marker in ('池内禁入=', '池外禁入=', '池规模 '):
        assert marker in line, line
