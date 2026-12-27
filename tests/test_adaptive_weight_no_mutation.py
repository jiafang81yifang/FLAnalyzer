"""自适应权重两处缺陷：类变量连场复利覆盖、模块命中率由同一个整体命中率乘常数。

缺陷一（用户 2026-12-05 实测）：`app_v84_hermes.py` 的权重调用点写着
「临时覆写仲裁器权重（仅当前场次有效）」，但 `MODULE_BASE_WEIGHTS` 是
`ClassVar`，没有还原也没有换场重置。下一场把上一场被改过的权重当静态基准，
`0.7×已污染值 + 0.3×动态值` 逐场复利。静态均值 0.6818，线上日志打 0.840，
正是漂移途中。

缺陷二：`_extract_module_hit_rates` 末尾十一个模块的命中率全部是
`overall_dir_rate * 常数`，常数与模块自身表现无关。`compute_adaptive_weights`
把它们线性映射到 `[0.3, 1.2]`，于是模块权重的相对关系完全由那几个常数决定，
历史数据只做整体缩放——历史再准也不可能让 DPS 超过名单过滤。

修复口径：权重只经入参传入（`arbitrate(..., weights=)`），类变量只读；
逐模块命中率只统计历史里真实记了该模块投票方向的场次，样本 < MIN_MATCHES
的模块不进 `module_rates`，保留静态权重。
"""
from __future__ import annotations

import contextlib
import copy
import importlib
import inspect
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')

SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

Learner = app.AdaptiveWeightLearner
Arbiter = app.UnifiedConvergenceArbitrator
STATIC = copy.deepcopy(Arbiter.MODULE_BASE_WEIGHTS)

DPS = 'DPS动态提权选择器'
LISTING = '名单过滤模块'


def _match(actual: str, votes: dict) -> dict:
    """一场已完赛的复盘记录，带逐模块票型。"""
    return {
        'status': 'completed', 'result_source': 'api_football',
        'actual_score': actual,
        'unified_arbitration': {'module_votes': {'module_directions': dict(votes)}},
    }


def _history(*records) -> dict:
    return {f'fid{i}': rec for i, rec in enumerate(records)}


def _call_site_block() -> str:
    """权重调用点（【新增技能】AdaptiveWeightLearner 那一段）的源码。"""
    start = SOURCE.index('AdaptiveWeightLearner 动态权重调整')
    end = SOURCE.index('接入比分博弈与压赔矩阵', start)
    return SOURCE[start:end]


def test_call_site_never_assigns_class_weights():
    """调用点不许再把 blended 赋给 MODULE_BASE_WEIGHTS。

    「仅当前场次有效」是句假话：没有还原代码，也没人换场重置，赋值就是把
    本场结论留成下一场的静态基准。这条守卫直接钉住那个赋值不存在。
    """
    block = _call_site_block()
    assert 'MODULE_BASE_WEIGHTS = ' not in block, '又出现类变量覆写'
    pipeline_call = SOURCE[SOURCE.index('run_match_analysis_pipeline(\n'):]
    assert 'weights=_awl_weights' in pipeline_call[:600], '本场权重必须经入参传下去'


def test_call_sites_pass_weights_through():
    """pipeline 与 arbitrate 都得有这个入参，否则权重无处可传。"""
    assert 'weights=None' in inspect.signature(Arbiter.arbitrate).parameters or \
        'weights' in inspect.signature(Arbiter.arbitrate).parameters
    assert 'weights' in inspect.signature(app.run_match_analysis_pipeline).parameters


# ── 缺陷一：类变量只读、同输入同输出 ───────────────────────────────────────

def test_module_base_weights_untouched_after_five_calls():
    """连续 5 次 compute_blended_weights 后类变量一个字都没变，5 次结果相同。"""
    history = _history(
        _match('2-0', {DPS: 'home', LISTING: 'away'}),
        _match('1-0', {DPS: 'home', LISTING: 'away'}),
        _match('3-1', {DPS: 'home', LISTING: 'away'}),
        _match('0-2', {DPS: 'home', LISTING: 'away'}),
    )
    snapshot = copy.deepcopy(Arbiter.MODULE_BASE_WEIGHTS)

    results = []
    for _ in range(5):
        blended, source = Learner.compute_blended_weights(
            Arbiter.MODULE_BASE_WEIGHTS, history)
        results.append((blended, source))
        assert Arbiter.MODULE_BASE_WEIGHTS == snapshot

    assert Arbiter.MODULE_BASE_WEIGHTS == snapshot
    assert Arbiter.MODULE_BASE_WEIGHTS == STATIC
    assert all(result == results[0] for result in results), '同输入必须同输出'
    assert results[0][1] == 'adaptive'


def test_pipeline_does_not_write_class_weights():
    """run_match_analysis_pipeline / arbitrate 传权重后类变量仍是静态原值。"""
    snapshot = copy.deepcopy(Arbiter.MODULE_BASE_WEIGHTS)
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='T1')
    collector.register(app.ModuleVerdict(
        DPS, direction='home', first_score='2-1', second_score='1-0', confidence=0.8,
    ))
    collector.register(app.ModuleVerdict(
        LISTING, direction='away', first_score='0-1', second_score='1-2', confidence=0.8,
    ))
    boosted = dict(snapshot)
    boosted[DPS] = 1.2

    with contextlib.redirect_stdout(io.StringIO()):
        as_default = Arbiter.arbitrate(collector, {})
        as_boosted = Arbiter.arbitrate(collector, {}, weights=boosted)

    assert Arbiter.MODULE_BASE_WEIGHTS == snapshot
    # 入参真的被用上了：同一票、不同权重，方向票分必然不同。
    assert as_default['module_votes']['direction_probs'] != \
        as_boosted['module_votes']['direction_probs']


def test_arbitrate_weights_parameter_defaults_to_class_var():
    """weights=None 与显式传静态字典等价；投票/收敛逻辑没被改动。"""
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='T2')
    collector.register(app.ModuleVerdict(
        LISTING, direction='home', first_score='2-0', second_score='1-0', confidence=0.9,
    ))
    with contextlib.redirect_stdout(io.StringIO()):
        implicit = Arbiter.arbitrate(collector, {})
        explicit = Arbiter.arbitrate(collector, {}, weights=dict(STATIC))
    assert implicit['final_direction'] == explicit['final_direction']
    assert implicit['final_first_score'] == explicit['final_first_score']
    assert implicit['convergence_score'] == explicit['convergence_score']


# ── 缺陷二：逐模块命中率只来自该模块自己的投票 ─────────────────────────────

def test_dps_outranks_listing_only_when_its_own_votes_are_right():
    """DPS 全中、名单过滤全错 → DPS 权重高于名单过滤；未投票模块等于静态值。"""
    history = _history(
        _match('2-0', {DPS: 'home', LISTING: 'away'}),
        _match('1-0', {DPS: 'home', LISTING: 'away'}),
        _match('3-1', {DPS: 'home', LISTING: 'away'}),
        _match('0-2', {DPS: 'away', LISTING: 'home'}),
    )
    blended, source = Learner.compute_blended_weights(STATIC, history)
    assert source == 'adaptive'
    rates = Learner._extract_module_hit_rates(history)
    assert rates[DPS] == pytest.approx(1.0)   # 4/4 命中
    assert rates[LISTING] == pytest.approx(0.0)  # 0/4 命中
    assert set(rates) == {DPS, LISTING}, '没有投票记录的模块不该出现在命中率里'
    assert blended[DPS] > blended[LISTING]
    assert blended[DPS] > STATIC[DPS]
    assert blended[LISTING] < STATIC[LISTING]

    for module in STATIC:
        if module in (DPS, LISTING):
            continue
        assert blended[module] == STATIC[module], f'{module} 没有真实样本，必须沿用静态'


def test_overall_rate_alone_cannot_move_module_ranking():
    """整体命中率只作统计：没有逐模块投票时，权重一律不动。"""
    high = _history(*[
        {'status': 'completed', 'result_source': 'api_football', 'actual_score': '1-0', 'predicted_result': 'home'}
        for _ in range(5)
    ])
    low = _history(*[
        {'status': 'completed', 'result_source': 'api_football', 'actual_score': '0-1', 'predicted_result': 'home'}
        for _ in range(5)
    ])
    for history in (high, low):
        blended, source = Learner.compute_blended_weights(STATIC, history)
        assert source == 'static'
        assert blended == STATIC


def test_overall_stat_kept_as_real_data():
    """整体方向命中率与样本数仍是真数据，独立于模块命中率保留。"""
    history = _history(*[
        {
            'status': 'completed', 'result_source': 'api_football',
            'actual_score': '1-0' if i < 2 else '0-1',
            'predicted_result': 'home',
        }
        for i in range(4)
    ])
    scan = Learner._scan_history(history)
    assert scan['stats']['total'] == 4
    assert scan['stats']['dir_hits'] == 2
    assert scan['stats']['overall_dir_rate'] == pytest.approx(0.5)
    assert scan['module_rates'] == {}


def test_aggregate_direction_probs_is_not_misread_as_module_votes():
    """线上 `direction_probs` 是 {home/draw/away: 占比}，不是逐模块票型。

    这种形状必须读成「没有逐模块记录」，不能把 home/draw/away 当成三个模块名。
    """
    aggregate = _history(*[
        {
            'status': 'completed', 'result_source': 'api_football',
            'actual_score': '1-0',
            'unified_arbitration': {
                'module_votes': {'direction_probs': {'home': 0.6, 'draw': 0.1, 'away': 0.3}},
            },
        }
        for _ in range(4)
    ])
    assert Learner._module_vote_direction(aggregate['fid0']) == {}
    assert Learner._extract_module_hit_rates(aggregate) == {}

    blended, source = Learner.compute_blended_weights(STATIC, aggregate)
    assert source == 'static'
    assert blended == STATIC


def test_module_directions_recorded_by_arbitrate_are_per_module():
    """arbitrate 落盘的 module_directions 是逐模块票型，可直接喂给命中率统计。"""
    collector = app.OneMatchOnePlanCollector(match_name='甲 vs 乙', fixture_id='T3')
    collector.register(app.ModuleVerdict(
        DPS, direction='home', first_score='2-1', second_score='1-0', confidence=0.8,
    ))
    collector.register(app.ModuleVerdict(
        LISTING, direction='away', first_score='0-1', second_score='1-2', confidence=0.8,
    ))
    with contextlib.redirect_stdout(io.StringIO()):
        result = Arbiter.arbitrate(collector, {})
    assert result['module_votes']['module_directions'] == {DPS: 'home', LISTING: 'away'}
    assert Learner._module_vote_direction({'unified_arbitration': result}) == {
        DPS: 'home', LISTING: 'away',
    }


def test_no_per_module_votes_falls_back_to_static():
    """3 场历史但没有任何逐模块投票 → source='static'，日志不出现「动态权重生效」。"""
    history = _history(*[
        {'status': 'completed', 'result_source': 'api_football', 'actual_score': score}
        for score in ('1-0', '0-1', '2-1')
    ])
    blended, source = Learner.compute_blended_weights(STATIC, history)
    assert source == 'static'
    assert blended == STATIC

    line = Learner.describe_adaptation(STATIC, {}, source)
    assert '动态权重生效' not in line
    assert '全部沿用静态权重' in line
    assert '0/11' in line


def test_log_reports_sampled_and_static_counts():
    """有样本时如实报 8/11 这类计数，并给出平均权重。"""
    rates = {name: 0.5 for name in list(STATIC)[:8]}
    _blended, source = Learner.compute_blended_weights(STATIC, {}, module_hit_rates=rates)
    assert source == 'adaptive'
    line = Learner.describe_adaptation(STATIC, rates, source)
    assert '8/11 模块有≥3场真实样本' in line
    assert '其余沿用静态' in line
    assert '平均权重=' in line
    assert '动态权重生效' not in line


def test_module_weights_are_stable_across_many_matches():
    """43 场连跑：每场都由同一份静态基准算出，第 1 场与第 43 场权重相同。"""
    history = _history(
        _match('2-0', {DPS: 'home', LISTING: 'away'}),
        _match('1-0', {DPS: 'home', LISTING: 'away'}),
        _match('0-1', {DPS: 'away', LISTING: 'home'}),
    )
    snapshot = copy.deepcopy(Arbiter.MODULE_BASE_WEIGHTS)
    trajectories = []
    for _ in range(43):
        blended, _source = Learner.compute_blended_weights(
            Arbiter.MODULE_BASE_WEIGHTS, history)
        trajectories.append(blended)
        assert Arbiter.MODULE_BASE_WEIGHTS == snapshot

    assert trajectories[0] == trajectories[-1]
    assert trajectories[0] == trajectories[21]
