"""方向锁必须真的进仲裁的方向投票（P1 / P2 / P14），且 `scores` 不得裁剪同向合法比分（P8c）。

## 三条缺陷的实测形态（修复前，`master` @ 3d84aef）

**缺陷 1：锁方向不进投票，输出与锁相反。**

`UnifiedConvergenceArbitrator.arbitrate` 把 `_lock_side_and_picks` 返回的
`lock_side`（`'home' / 'draw' / 'away'` 这样的**单个字符串**）当第一个实参
传给 `convergence_arbitrator.resolve_direction(scores, *args)`。那个形参期望
的是**比分清单**，它的 `_parse` 只认 `int-int`：

    resolve_direction('away', 'home')
      -> direction='胜', counts={'胜':0,'平':0,'负':0}, conflict=False, source='module'
    resolve_direction(['0-1','1-2'], 'home')
      -> direction='负', counts={'胜':0,'平':0,'负':2}, conflict=True, source='lock'

字符串被 `list()` 拆成 `['a','w','a','y']`，逐字符解析全失败，`counts` 恒全 0，
`lock_direction` 恒为空，`conflict` 恒为 False。后果两条：

1. 锁「负」+ 模块票 `home` → 仲裁方向输出 **「胜」**，与锁完全相反；
2. `[方向容错] 输出与方向锁一致。` 这行日志在**说谎**（它以为锁没参与，
   而锁其实压根没算数）。

`P14` 补一条：改成传中文 `'负'` 也一样失效 —— 所以修法只能是**传比分清单**。

**缺陷 2：`scores` 被当成白名单，把引擎的同向合法产出改小。**

    snap_score_pair('0-2', '0-1', 锁负 + scores=['0-1'])  ->  ('0-1', '')

`0-2` 是负向、锁也是负，只是不在锁随身带的清单里。本仓的既定语义是「锁只按
**方向**收窄候选池」（`run_critical_matrix` 的 `_kept` 只比 `_score_wdl`），
所以 `0-2` 是合法产出，不该被清单替换。

**缺陷 3：锁读失败与没锁在下游完全同形。**

`run_critical_matrix` 以前不读 `matrix_direction_lock` 的 `reason`，
四种失败 + 抛异常五条路径全部收敛成 `direction_lock_applied=''`、报告不印那一行。
「你下了锁但没生效」与「本场本来没锁」看不出区别。

## 本文件钉什么

1. 锁方向真的进投票：锁负 + 模块票 home → 输出负，`conflict=True`；
2. 日志不再说谎：同一场不许同时出现「输出与方向锁一致」；
3. 锁里没有比分清单时**不退回传字符串**，而是走 `lock_direction=` 显式通道，
   并把依据记成 `declared_direction`（两条路径下游可分辨）；
4. `scores` 只是推荐清单：同向比分不被替换，跨方向才替换；
5. 锁读不出来时 `direction_lock_unreadable` 有值、报告印一行、且那行**不写**
   「未启用锁」以外的误导说法；
6. 引擎文件一字不动。
"""
from __future__ import annotations

import ast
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
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    arb_mod = importlib.import_module('convergence_arbitrator')

DA = pipe.DeepSeekAnalyzer
SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

#: 两个真实场次的模块票形状（005 海伦芬 / 006 热那亚），只保留方向与比分，
#: 置信度取自实机日志量级。整表内嵌，不读网络、不读文件。
CASES = {
    '005': [
        ('名单过滤模块', 'home', '2-1', '1-0', 0.78),
        ('V-Entropy量化引擎', 'home', '1-0', '0-0', 0.60),
        ('泊松期望模型', 'draw', '1-1', '2-2', 0.50),
    ],
    '006': [
        ('名单过滤模块', 'home', '1-0', '0-0', 0.80),
        ('泊松期望模型', 'draw', '0-0', '1-1', 0.62),
        ('拓扑博弈论过滤器', 'home', '2-1', '1-1', 0.55),
    ],
}


def _payload(direction: str, scores: list[str] | None) -> dict:
    return {'direction_lock': {
        'locked': True, 'direction': direction,
        'scores': list(scores or []), 'source': 'operator',
    }}


def _arbitrate(case: str, payload: dict | None, ou_line: float = 2.5) -> tuple[dict, list[str], object]:
    """跑一场完整的仲裁，返回 `(结果, 日志行, 收款器)`。"""
    collector = app.OneMatchOnePlanCollector(match_name=case, fixture_id=f'T{case}')
    if payload:
        collector.direction_lock_payload = payload
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        for module, direction, first, second, confidence in CASES[case]:
            collector.register(app.ModuleVerdict(
                module, direction=direction, first_score=first,
                second_score=second, confidence=confidence,
            ))
        ctx = {'ou_line': ou_line}
        if payload:
            ctx['direction_lock_payload'] = payload
        result = app.UnifiedConvergenceArbitrator.arbitrate(collector, ctx)
    return result, str(result.get('arbitration_log') or '').splitlines(), collector


# --------------------------------------------------------------------------- #
# 缺陷 1：锁方向真的进投票
# --------------------------------------------------------------------------- #
def test_resolve_direction_counts_a_score_list_but_not_a_side_name() -> None:
    """根因守卫：同一个函数，比分清单数得出方向，侧名字符串数不出来。

    这条**故意**同时钉住「修好的形状」与「出 bug 的形状」：以后若有人把第一个
    实参改回侧名，上面那条会红；若有人给字符串分支加「能迭代就当比分」的宽容，
    下面那条会红——两种改法都会让锁重新失效。
    """
    direction, resolution = arb_mod.resolve_direction(['0-1', '1-2'], 'home')
    assert direction == '负'
    assert resolution['counts'] == {'胜': 0, '平': 0, '负': 2}
    assert resolution['conflict'] is True
    assert resolution['source'] == 'lock'

    # 反证：侧名字符串被逐字符解析，counts 全 0，锁方向没进投票。
    bugged, bugged_res = arb_mod.resolve_direction('away', 'home')
    assert bugged == '胜', bugged
    assert bugged_res['counts'] == {'胜': 0, '平': 0, '负': 0}, bugged_res
    assert bugged_res['conflict'] is False


def test_lock_negative_with_a_home_module_vote_never_outputs_a_home_win() -> None:
    """**用户点名的钉子**：锁=负 + 模块票=home → 仲裁不得输出「胜」。

    修复前实测 `final_direction='胜' / direction_code='home'`；这就是
    「下了 /方向 负，仲裁却给主胜」的现场。

    这里用**锁内没有比分清单**的形态：`register` 没有同向比分可吸附，模块票
    原样留在 `home`，于是「锁负 vs 模块 home」这一对被完整地摆到投票面前。
    （锁内**有**清单时 `register` 会把模块票吸附成 away，那一层不在本条判据里，
    下面 `test_the_cold_hedge_exemption_cannot_silence_the_lock` 用压赔模块的
    豁免分支把「模块票仍是 home」重新造出来。）
    """
    payload = _payload('负', [])
    result, log, collector = _arbitrate('005', payload)
    assert {v.direction for v in collector.get_all()} == {'home', 'draw'}, (
        '本用例的前提是模块票没有被吸附干净，否则测不到锁与模块票的正面冲突'
    )
    assert result['final_direction'] == '负', (
        f"锁=负 而仲裁输出 {result['final_direction']!r}；"
        '锁方向没有进方向投票'
    )
    assert result['direction_code'] == 'away'
    resolution = result['direction_resolution']
    assert resolution['lock_direction'] == '负', resolution
    assert resolution['conflict'] is True, resolution
    assert resolution['source'] == 'lock', resolution
    assert any('模块方向与方向锁不一致' in line for line in log), log


def test_the_cold_hedge_exemption_cannot_silence_the_lock() -> None:
    """压赔模块带庄家操控标记时跳过吸附（既有豁免），锁仍必须赢下方向。

    这是 P2 的第二条放大路径：`register` 对
    `比分博弈与压赔矩阵` + `bookmaker_manipulation_detected` 不做锁吸附，
    模块票因此可以带着与锁相反的方向进投票。修复前这种场次照样写
    「输出与方向锁一致」，而输出是 `胜`。
    """
    payload = _payload('负', ['0-1'])
    collector = app.OneMatchOnePlanCollector(match_name='压赔豁免', fixture_id='TCOLD')
    collector.direction_lock_payload = payload
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        collector.register(app.ModuleVerdict(
            '比分博弈与压赔矩阵', direction='home', first_score='2-1',
            second_score='1-0', confidence=0.9,
            bookmaker_manipulation_detected=True,
        ))
        result = app.UnifiedConvergenceArbitrator.arbitrate(
            collector, {'direction_lock_payload': payload, 'ou_line': 2.5})
    assert collector.get_all()[0].direction == 'home', '豁免分支没有生效，本用例失去意义'
    assert result['final_direction'] == '负', result['direction_resolution']
    log = str(result.get('arbitration_log') or '')
    assert '输出与方向锁一致' not in log, log
    assert '模块方向与方向锁不一致' in log, log


@pytest.mark.parametrize('case', ['005', '006'])
@pytest.mark.parametrize(('direction', 'code', 'scores'), [
    ('负', 'away', ['0-1']),
    ('平', 'draw', ['1-1']),
    ('胜', 'home', ['2-1', '2-0']),
])
def test_every_locked_direction_wins_the_vote_on_both_real_shapes(
        case: str, direction: str, code: str, scores: list[str]) -> None:
    """005 与 006 两场、三个方向：锁说什么，仲裁就输出什么。"""
    result, log, _ = _arbitrate(case, _payload(direction, scores),
                               ou_line=3.5 if case == '005' else 2.5)
    assert result['final_direction'] == direction, result['direction_resolution']
    assert result['direction_code'] == code
    # 锁内比分清单数出来的方向与锁一致时，依据要写「清单与锁方向一致」，
    # 不能含糊成一句「一致」。
    assert any('方向投票·锁' in line and direction in line for line in log), log


def test_a_lock_without_a_score_list_still_votes_as_a_declared_direction() -> None:
    """锁只给了方向、没有比分清单：仍然进投票，并如实记成「按方向票计入」。

    用户点名的红线：**不许**把 `lock_side` 当第一个实参传给 `resolve_direction`
    （那还是同一个 bug）。这里钉的是另一条路——`lock_direction=` 显式通道。
    """
    payload = _payload('负', [])
    result, log, collector = _arbitrate('006', payload)
    assert all(v.first_score == '' for v in collector.get_all()), (
        '这一场的模块比分应当被吸附干净（锁内无比分可填），'
        '否则本用例测的不是「没有清单」这条路径'
    )
    assert result['final_direction'] == '负', result['direction_resolution']
    resolution = result['direction_resolution']
    assert resolution['lock_vote_basis'] == 'declared_direction', resolution
    assert resolution['counts'] == {'胜': 0, '平': 0, '负': 0}, (
        f'scores 为空时 counts 必须是全 0（清单里确实没有比分），'
        f'got {resolution["counts"]}'
    )
    assert resolution['lock_direction'] == '负', resolution
    assert any('按方向票计入' in line for line in log), log


def test_the_vote_call_site_passes_the_score_list_not_the_side_name() -> None:
    """结构性守卫：仲裁那一行 `resolve_direction(...)` 的第一个实参必须是清单。

    AST 判据，不看注释、不看字符串：同一行里若把 `lock_picks` 换回 `lock_side`，
    这条立刻红。
    """
    tree = ast.parse(SOURCE)
    calls = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == 'resolve_direction'
    ]
    assert calls, '一个 resolve_direction 调用点都没找到，本守卫会假绿'
    offenders = []
    for call in calls:
        first = call.args[0] if call.args else None
        rendered = ast.unparse(first) if first is not None else ''
        if 'lock_side' in rendered:
            offenders.append((call.lineno, rendered))
    assert offenders == [], (
        f'`lock_side` 是英文侧名（单个字符串），被逐字符当比分解析会恒返回空方向：{offenders}'
    )
    # 正向：至少有一处把比分清单传进去。
    assert any(
        'lock_picks' in (ast.unparse(call.args[0]) if call.args else '') for call in calls
    ), '没有一处把锁的比分清单交给方向投票'


# --------------------------------------------------------------------------- #
# 缺陷 1 的第二半：`[方向容错]` 不许说谎
# --------------------------------------------------------------------------- #
def test_the_tolerance_log_line_never_claims_consistency_when_the_lock_lost() -> None:
    """锁负 + 模块票 home：要么输出负，要么明说没按锁投票；不许写「一致」。"""
    result, log, _ = _arbitrate('005', _payload('负', ['0-1']))
    said_consistent = [line for line in log if '方向锁一致' in line]
    if result['final_direction'] != '负':
        assert said_consistent == [], (
            f'输出是 {result["final_direction"]!r}（与锁负相反），'
            f'日志却写「一致」：{said_consistent}'
        )
    else:
        assert said_consistent, f'输出确实是锁方向，日志却没有一行说一致：{log}'


def test_an_unrecognisable_lock_direction_is_announced_not_called_consistent() -> None:
    """锁里方向不在 胜/平/负（如残留英文 `away`）：不许写成「一致」。"""
    payload = {'direction_lock': {'locked': True, 'direction': 'neutral',
                                 'scores': [], 'source': 'operator'}}
    result, log, _ = _arbitrate('006', payload)
    assert [line for line in log if '方向锁一致' in line] == [], log
    assert any('方向锁存在但方向认不出' in line for line in log), log
    # 这种情况锁真的没法投票：输出只能是模块票，且 resolution 要说得清。
    assert result['direction_resolution']['lock_direction'] == ''
    assert result['direction_resolution']['source'] == 'module'


# --------------------------------------------------------------------------- #
# 缺陷 2：`scores` 是推荐清单，不是允许全集
# --------------------------------------------------------------------------- #
def test_a_same_direction_score_survives_even_when_it_is_not_in_the_lock_list() -> None:
    """同向比分是合法产出：不在锁的 `scores` 清单里也不许被替换。

    P8c 的最小现场：`0-2` 是负向（合法产出），锁的清单只有 `['0-1']`。
    判据是「**同向的输入比分一个都不丢**」——穷举全部同向 x 同向与同向 x 异向
    组合来钉，而不是只钉一个点位。
    """
    lock = _payload('负', ['0-1'])
    assert DA.snap_score_pair('0-2', '0-1', lock) == ('0-2', '0-1')
    assert DA.snap_score_pair('0-2', '', lock) == ('0-2', '')
    assert DA.snap_score_pair('0-2', '1-2', lock) == ('0-2', '1-2')


def test_no_in_direction_score_is_ever_dropped_by_the_lock_list() -> None:
    """穷举：锁负 + 清单只有 `0-1`，负向输入比分在任何组合下都不得从输出消失。

    这是 P8c 的判据本体。修复前实测 0 组违反（该档本来就只按方向判），
    所以这条主要是**回归钉子**：谁把清单改回白名单语义，它会立刻红。
    """
    lock = _payload('负', ['0-1'])
    negative = [s for s in pipe.JCZQ_ALL_OPTIONS if pipe._score_wdl(s) == '负']
    others = [s for s in pipe.JCZQ_ALL_OPTIONS if s not in negative]
    lost = []
    for token in negative:
        for other in negative[:6] + others[:6]:
            for a, b in ((token, other), (other, token)):
                first, second = DA.snap_score_pair(a, b, lock)
                if token not in (first, second):
                    lost.append((a, b, first, second))
        # 单值输入也要保住
        if token not in DA.snap_score_pair(token, '', lock):
            lost.append((token, '', *DA.snap_score_pair(token, '', lock)))
    assert lost == [], f'同向比分被锁内清单挤掉：{lost[:5]}'


def test_an_off_direction_score_is_still_replaced_from_the_lock_list() -> None:
    """跨方向仍然要吸附——那是 `snap_score_pair` 的本职，本修复不动它。"""
    lock = _payload('负', ['0-1', '0-2'])
    assert DA.snap_score_pair('1-0', '2-0', lock) == ('0-1', '0-2')


def test_an_off_direction_first_slot_cannot_eat_the_second_slots_spare() -> None:
    """异向的那一位不许抢走同向那一位的备用，把一对候选压成单个。

    修复前（单趟循环）实测 31 组这样的输入会被压掉第二位，例如：

        snap_score_pair('1-0', '0-1', 锁负/scores=['0-1','0-2'])  ->  ('0-1', '')

    `1-0` 先拿走了 `0-1`，轮到 `0-1` 时它已被用过，`dict.fromkeys` 去掉重复，
    一对合法的负向候选只剩一个。方向没错，但「一对」被压成了「一个」。
    """
    lock = _payload('负', ['0-1', '0-2'])
    assert DA.snap_score_pair('1-0', '0-1', lock) == ('0-2', '0-1')
    assert DA.snap_score_pair('0-1', '1-0', lock) == ('0-1', '0-2')


def test_no_pair_of_locked_scores_is_reduced_to_a_single_one() -> None:
    """穷举守卫：一对「同向 + 异向」的比分，输出必须是两个，不许只剩一个。

    判据只钉「两个槽都有内容输入时，输出也该有两个」——锁内有备用的情况下，
    任何一对非空输入都不该被压成单个。这是上一条的穷举版本：单点用例覆盖不到
    的全部排列都在这里。
    """
    lock = _payload('负', ['0-1', '0-2'])
    negative = [s for s in pipe.JCZQ_ALL_OPTIONS if pipe._score_wdl(s) == '负']
    positive = [s for s in pipe.JCZQ_ALL_OPTIONS if pipe._score_wdl(s) == '胜']
    shrunk = []
    for away in negative[:6]:
        for home in positive[:6]:
            for a, b in ((home, away), (away, home)):
                first, second = DA.snap_score_pair(a, b, lock)
                if not (first and second):
                    shrunk.append((a, b, first, second))
    assert shrunk == [], f'一对合法候选被压成单个：{shrunk}'


def test_an_off_direction_score_is_dropped_when_the_lock_has_no_spare() -> None:
    """锁内没有同向备用时，方向外的比分仍然被删掉（保留既有语义）。"""
    lock = _payload('平', [])
    assert DA.snap_score_pair('1-0', '1-1', lock) == ('1-1', '')


def test_the_engine_pair_is_not_shrunk_by_a_narrow_lock_list() -> None:
    """端到端：锁负 + 清单只有 `0-1` + 池里还有 `0-2` → 引擎首选 `0-2` 不被改小。

    修复前 `snap_score_pair('1-0','0-1', 锁负/scores=['0-1','0-2'])` 这类**相邻
    一对**会被压成单个（异向那位先吃掉备用，同向那位随后被去重），于是判定块
    回落仲裁时，报告里的一对候选会少一个。这里对引擎的真实产出跑一遍吸附，
    钉住「引擎那一对不再被改小」。
    """
    lock = _payload('负', ['0-1'])
    probs = {'0-1': 0.05, '0-2': 0.20, '1-2': 0.12}
    with contextlib.redirect_stdout(io.StringIO()):
        out = DA.run_critical_matrix(
            pack={}, candidates_15=['0-1', '0-2', '1-2'], poisson_probs=probs,
            max_exposure_dir='home', hot_score='9-9', defense_focus='away',
            market_heat_dirs=[], market_heat_scores=[],
            market_short_dirs=[], market_short_scores=[],
            ou_line=2.5, over_odds=1.90, direction_lock=lock,
        )
    assert out['direction_lock_applied'] == '负', out['direction_lock_applied']
    assert out['首选波胆'] == '0-2', out['完整推演排序'][:3]
    snapped = DA.snap_score_pair(out['首选波胆'], out['次选波胆'], lock)
    assert snapped[0] == '0-2', (
        f"引擎首选 {out['首选波胆']!r} 是负向、在锁的方向内，"
        f'却被锁内清单改成了 {snapped[0]!r}'
    )
    assert snapped == ('0-2', '0-1'), snapped


# --------------------------------------------------------------------------- #
# 缺陷 3：锁读不出来 ≠ 本场没锁
# --------------------------------------------------------------------------- #
def _run(payload=None) -> dict:
    kwargs = dict(
        pack={}, candidates_15=['0-1', '1-0'],
        poisson_probs={'0-1': 0.10, '1-0': 0.12},
        max_exposure_dir='home', hot_score='9-9', defense_focus='away',
        market_heat_dirs=[], market_heat_scores=[],
        market_short_dirs=[], market_short_scores=[],
        ou_line=2.5, over_odds=1.90,
    )
    if payload is not None:
        kwargs['direction_lock'] = payload
    with contextlib.redirect_stdout(io.StringIO()):
        return DA.run_critical_matrix(**kwargs)


def _report(result: dict) -> str:
    with contextlib.redirect_stdout(io.StringIO()):
        return '\n'.join(DA.format_critical_matrix_tg_lines(result, home='甲', away='乙'))


@pytest.mark.parametrize(('payload', 'reason'), [
    ({'direction_lock': {'locked': True, 'direction': 'away'}}, 'direction_not_wdl:away'),
    ({'direction_lock': {'locked': True, 'direction': ''}}, 'direction_not_wdl:empty'),
    ({'direction_lock': {'locked': False}}, 'no_lock_in_payload'),
    ({'wdl_discrete_vector': {}}, 'no_lock_in_payload'),
])
def test_an_unreadable_lock_leaves_a_reason_code(payload: dict, reason: str) -> None:
    """四个 reason 原样留在 `direction_lock_unreadable` 里（字面量是既有契约）。"""
    out = _run(payload)
    assert out['direction_lock_applied'] in ('', None), out['direction_lock_applied']
    assert out['direction_lock_unreadable'] == reason, out['direction_lock_unreadable']


def test_a_payload_with_no_lock_at_all_says_which_reason() -> None:
    """`no_derivation_rule` 与 `no_lock_in_payload` 都要能读出来，不许合并成同一句。"""
    out = _run({'wdl_discrete_vector': {'1-0': 0.4}, 'mkt_short_wdl_matrix': {'counts': {}}})
    assert out['direction_lock_unreadable'] == 'no_derivation_rule', out['direction_lock_unreadable']
    # 两个 reason 的报告行必须不同字（否则读者仍分不清「有矩阵但无规则」与「没锁」）。
    other = _run({'direction_lock': {'locked': False}})
    assert _report(out) != _report(other)


def test_no_lock_supplied_prints_nothing_extra() -> None:
    """本场**没传**锁时不许凭空冒出一行「锁读不出来」——那是正常状态。"""
    out = _run()
    assert out['direction_lock_unreadable'] == '', out['direction_lock_unreadable']
    assert '方向锁' not in _report(out), _report(out)


def test_a_readable_lock_never_sets_the_unreadable_field() -> None:
    """锁读得出来时 `direction_lock_unreadable` 必须是空串（两个字段互斥）。"""
    out = _run(_payload('负', ['0-1']))
    assert out['direction_lock_applied'] == '负'
    assert out['direction_lock_unreadable'] == ''
    assert '方向锁=负' in _report(out)


def test_the_report_says_the_lock_was_not_applied_instead_of_disabled() -> None:
    """「有锁但读不出来」必须单独一行，且**不许**写成「本场未启用锁」了事。

    措辞判据：那一行要同时说清「锁读不出来」与「结论没有按锁方向收窄」。
    """
    out = _run({'direction_lock': {'locked': True, 'direction': 'away'}})
    text = _report(out)
    line = next((ln for ln in text.splitlines() if '方向锁' in ln), '')
    assert line, text
    assert '方向锁未生效' in line, line
    assert 'direction_not_wdl:away' in line, line
    assert '没有按锁的方向收窄' in line or '没有按锁方向收窄' in line, line
    # 反面：不许出现「未启用锁」这种把「你下了锁」说成「你没下锁」的写法。
    assert '未启用方向锁' not in line, line


def test_a_raised_lock_read_is_recorded_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """读锁抛异常：以前 `except: _lk = {}` 一行日志都没有，现在必须留原因码。"""
    def _boom(*args, **kwargs):
        raise RuntimeError('lock reader exploded')

    monkeypatch.setattr(DA, 'matrix_direction_lock', staticmethod(_boom))
    out = _run(_payload('负', ['0-1']))
    assert out['direction_lock_unreadable'] == 'lock_read_error:RuntimeError', (
        out['direction_lock_unreadable']
    )
    assert out['direction_lock_applied'] in ('', None)
    line = next((ln for ln in _report(out).splitlines() if '方向锁' in ln), '')
    assert 'lock_read_error:RuntimeError' in line, line


# --------------------------------------------------------------------------- #
# 边界：引擎文件一个字不改
# --------------------------------------------------------------------------- #
def test_the_engine_file_is_not_touched() -> None:
    """本轮修法全部在适配层与仲裁层：`critical_matrix_engine.py` 不得出现在改动里。"""
    import subprocess

    changed: set[str] = set()
    for args in (
        ['git', 'diff', '--name-only', 'origin/master...HEAD'],
        ['git', 'diff', '--name-only'],
    ):
        out = subprocess.run(args, cwd=str(ROOT), capture_output=True, text=True, check=False).stdout
        changed |= {ln.strip() for ln in out.splitlines() if ln.strip()}
    assert 'critical_matrix_engine.py' not in changed, changed


def test_the_four_reason_literals_are_still_the_contract() -> None:
    """四个 reason 字面量是既有契约，不许被这次修复改动或改写。"""
    assert DA.matrix_direction_lock(None)['reason'] == 'payload_not_a_dict'
    assert DA.matrix_direction_lock({})['reason'] == 'no_lock_in_payload'
    assert DA.matrix_direction_lock(
        {'direction_lock': {'locked': True, 'direction': 'away'}})['reason'] \
        == 'direction_not_wdl:away'
    assert DA.matrix_direction_lock({'wdl_discrete_vector': {}})['reason'] == 'no_lock_in_payload'
    assert DA.matrix_direction_lock(
        {'wdl_discrete_vector': {'1-0': 0.4}})['reason'] == 'no_derivation_rule'
