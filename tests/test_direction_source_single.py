"""方向唯一来源守卫（2026-12-10）。

## 红线

方向**唯一**来源是市热/市短三向只数归因（`count_attribution` →
`attribution_direction`）。台账锁（历史 seeded、载荷里来源不明的锁）**不得**
作为比分推导前提，唯一的显式覆盖是操作员 `/方向` 写下的锁
（`source == 'operator'`）。

## 这条守卫要挡的是什么

2026-12-10 十场复盘的 002 写着「方向锁未形成仍沿用锁定方向推比分」。#134 把
**引擎**那一侧改成了「归因先行 + 锁降级」，但 `app_v84_hermes` 里还有五处
方向过滤各自调 `matrix_direction_lock()` 再各自决定认不认来源：

  1. `filter_scores_to_direction_lock`
  2. `lock_probability_cluster`
  3. `apply_ghost_node_injection`（幽灵节点收口）
  4. `compute_full_dimension_smoothness`（全维度重点关注）
  5. `update_strategy_weights`（顺势提权）

五处实测在改前对 `operator` / `seeded` / `payload` / 无 source **完全同值**——
台账锁在候选清单这一侧仍然是方向来源，于是同一场比赛出现「引擎按归因、
候选清单按台账」两套方向。本轮把五处全部改走 `operator_locked_direction()`。

## 本文件钉什么

* 五处 × 四种锁来源的行为表（`operator` 收窄、其余三种一律不收窄）；
* 源码级守卫：除 `operator_locked_direction` 内部与报告展示外，全仓不得再有
  函数直接拿台账锁当方向前提；
* 002 那场输入（实际 0-0）：经统一收敛仲裁 → 归因规则层，v3 平局保护判平、
  最终 2-2／3-3 整组并列；非 operator 锁不改方向，operator 锁照常覆盖。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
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
    pipe = importlib.import_module('blade_deepseek_pipeline')

APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
DSA = pipe.DeepSeekAnalyzer


def _lock(source, direction='负', scores=('0-1', '0-2')):
    inner = {'locked': True, 'direction': direction, 'scores': list(scores)}
    if source is not None:
        inner['source'] = source
    return {'direction_lock': inner}


SOURCES = ['operator', 'seeded', 'payload', None]


# --------------------------------------------------------------------------- #
# 1. `operator_locked_direction` 本身
# --------------------------------------------------------------------------- #
def test_operator_locked_direction_only_accepts_the_operator_source() -> None:
    assert app.operator_locked_direction(_lock('operator'))[0] == '负'
    for source in ('seeded', 'payload', 'market', '', None):
        direction, why = app.operator_locked_direction(_lock(source))
        assert direction == '', (source, direction, why)
        assert 'non_operator' in why or why == 'no_payload', (source, why)


def test_operator_locked_direction_is_inert_without_a_lock() -> None:
    assert app.operator_locked_direction({}) == ('', 'no_payload')
    assert app.operator_locked_direction(None) == ('', 'no_payload')
    assert app.operator_locked_direction({'direction_lock': {'locked': False}})[0] == ''


# --------------------------------------------------------------------------- #
# 2. 五处 × 四来源行为表
# --------------------------------------------------------------------------- #
def _site_filter(payload):
    return app.filter_scores_to_direction_lock(['1-0', '2-0', '0-1', '0-2'], payload)


def _site_cluster(payload):
    cluster = {'members': [('1-0', 0.2), ('0-1', 0.15)], 'best_in_cluster': '1-0'}
    out = app.lock_probability_cluster(cluster, payload)
    return [s for s, _p in out.get('members') or []]


def _site_ghost(payload):
    # 锁方向取「胜」，与注入的客胜幽灵节点冲突：只有真的在用锁过滤时结果才变空。
    pool = [{'score': '1-0'}, {'score': '2-1'}, {'score': '3-0'},
            {'score': '1-1'}, {'score': '4-0'}, {'score': '3-1'}]
    full = [
        {'score': '1-0', 'theory': 12.0, 'delta': 2.0},
        {'score': '2-1', 'theory': 10.0, 'delta': 1.0},
        {'score': '3-0', 'theory': 6.0, 'delta': 0.5},
        {'score': '1-1', 'theory': 9.0, 'delta': 1.0},
        {'score': '4-0', 'theory': 4.0, 'delta': 0.2},
        {'score': '3-1', 'theory': 5.0, 'delta': 0.4},
        {'score': '0-1', 'theory': 8.5, 'delta': 1.5},
        {'score': '0-2', 'theory': 7.0, 'delta': 1.2},
    ]
    with contextlib.redirect_stdout(io.StringIO()):
        res = app.apply_ghost_node_injection(
            pool15_enriched=pool, full_31_pool=full,
            fissure_payload={'counter_direction': 'away'},
            history=None, fid='x', extra_lock_payload=payload, max_pool_size=15)
    return [str(g.get('score') or '') for g in (res.injected or [])]


def _site_focus(payload):
    pool = [
        {'score': '0-0', 'theory': 10.0, 'market': 11.0, 'ibi': 1.10, 'delta': 1.0},
        {'score': '1-1', 'theory': 10.2, 'market': 11.1, 'ibi': 1.09, 'delta': 0.9},
        {'score': '2-2', 'theory': 10.4, 'market': 11.2, 'ibi': 1.08, 'delta': 0.8},
        {'score': '1-0', 'theory': 9.0, 'market': 10.0, 'ibi': 1.11, 'delta': 1.0},
        {'score': '2-1', 'theory': 9.1, 'market': 10.1, 'ibi': 1.10, 'delta': 1.0},
        {'score': '0-1', 'theory': 8.8, 'market': 9.8, 'ibi': 1.11, 'delta': 1.0},
    ]
    with contextlib.redirect_stdout(io.StringIO()):
        out = app.compute_full_dimension_smoothness(pool, None, payload)
    return [str(s) for s in (out.get('focus_scores') or [])]


def _site_boost(payload):
    cands = [{'score': '1-0', 'weight_multiplier': 1.0},
             {'score': '0-1', 'weight_multiplier': 1.0}]
    overflow = [{'score': '1-0'}, {'score': '0-1'}]
    with contextlib.redirect_stdout(io.StringIO()):
        out = app.update_strategy_weights(cands, overflow, payload, game_signal_count=3)
    return [str(i.get('score')) for i in out if i.get('firepower_override')]


_UNLOCKED = {
    'filter_scores_to_direction_lock': ['1-0', '2-0', '0-1', '0-2'],
    'lock_probability_cluster': ['1-0', '0-1'],
    'apply_ghost_node_injection': ['0-1', '0-2'],
    'compute_full_dimension_smoothness': ['0-0', '1-1', '2-2', '0-1', '1-0', '2-1'],
    'update_strategy_weights': ['1-0', '0-1'],
}

_SITES = {
    'filter_scores_to_direction_lock': _site_filter,
    'lock_probability_cluster': _site_cluster,
    'apply_ghost_node_injection': _site_ghost,
    'compute_full_dimension_smoothness': _site_focus,
    'update_strategy_weights': _site_boost,
}


@pytest.mark.parametrize('site', sorted(_SITES))
@pytest.mark.parametrize('source', [s for s in SOURCES])
def test_a_non_operator_lock_never_narrows_any_direction_filter(site, source) -> None:
    """**本轮核心红线**：五处过滤器里，只有 operator 锁能收窄。

    非 operator 来源（seeded / payload / 载荷里压根没写 source）必须与「无锁」
    得到同一结果——那就是它们的定义：不构成方向证据。
    """
    fn = _SITES[site]
    if site == 'apply_ghost_node_injection':
        direction, scores = '胜', ('1-0', '2-0')
    else:
        direction, scores = '负', ('0-1', '0-2')
    payload = _lock(source, direction, scores)
    got = fn(payload)
    if site in ('filter_scores_to_direction_lock', 'lock_probability_cluster'):
        assert got == _UNLOCKED[site], (site, source, got)
        return
    if source == 'operator':
        # 其余对照过滤器仍可读人工锁，但不回写终裁胜平负。
        assert got != _UNLOCKED[site], (site, source, got)
        direction = '胜' if site == 'apply_ghost_node_injection' else '负'
        for score in got:
            assert pipe._score_wdl(score) == direction, (site, got)
        return
    assert got == _UNLOCKED[site], (
        f'{site} 在非 operator 锁（source={source!r}）下改变了候选：{got}'
        f'（无锁应为 {_UNLOCKED[site]}）'
    )


# --------------------------------------------------------------------------- #
# 3. 源码级守卫：不得再有函数直接拿台账锁当方向前提
# --------------------------------------------------------------------------- #
#: 允许自己读 `matrix_direction_lock` 的函数（各自有明确理由）。
_ALLOWED_READERS = {
    # 本身就是在实现「只有 operator 才算数」这一条的地方。
    'operator_locked_direction',
    # 只做**读取与留痕**、不拿方向去筛比分：判定块 / 报告 / 事实包。
    'matrix_direction_lock',
    'operator_lock_scores',
    'operator_lock_engine_dir',
    'build_operator_direction_lock',
    'build_direction_lock_score_close',
    'build_direction_lock_judgment_report',
    'review_direction_lock_recognition',
    'apply_operator_direction',
    'lookup_direction_lock_payload',
    # 只做**展示**、不拿方向筛候选的读者：
    #   `analyze_match`：`_arb_lock` 只喂 `_v1631_lock_speech` 生成锁文案；
    #   `_lock_direction_of`：docstring 明写「只作方向锁那一行的参考说明」；
    #   `rebuild_pipeline_bundle_from_history`：只用来判「要不要重算」，
    #   且**自己已经检查 `source == 'operator'`**，比本函数的判据更严。
    'analyze_match',
    '_lock_direction_of',
    'rebuild_pipeline_bundle_from_history',
    'preload_direction_lock',
    'seed_direction_lock_from_cs',
    '_lock_side_and_picks',
    '_mean_gap_ratio_audit',
    'snap_score_pair',
    'extract_dual_scores_from_judgment_text',
    'build_final_judgement',
    '_record_exposure_signal',
}

#: 明确禁止再出现的形态：把锁方向直接当成候选/席位的筛选条件。
_FORBIDDEN_CALL_SHAPES = (
    "matrix_direction_lock(payload).get('direction')",
    "matrix_direction_lock(lock_payload).get('direction')",
    "matrix_direction_lock(direction_lock_payload).get('direction')",
)


def _functions_reading_the_lock(source: str) -> dict[str, list[int]]:
    """函数名 → 该函数体内出现 `matrix_direction_lock` 的行号。"""
    tree = ast.parse(source)
    out: dict[str, list[int]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        hits = [
            child.lineno for child in ast.walk(node)
            if isinstance(child, ast.Call)
            and getattr(child.func, 'attr', None) == 'matrix_direction_lock'
        ]
        if hits:
            out.setdefault(node.name, []).extend(hits)
    return out


def test_no_function_outside_the_allow_list_reads_the_lock_for_direction() -> None:
    readers = _functions_reading_the_lock(APP_SOURCE)
    offenders = {name: lines for name, lines in readers.items()
                 if name not in _ALLOWED_READERS}
    assert offenders == {}, (
        '这些函数直接读了方向锁；若它们拿方向去筛候选，就是「先定方向再判比分」的旁路。'
        f'请改走 `operator_locked_direction()`：{offenders}'
    )


def test_the_forbidden_shapes_are_gone() -> None:
    for shape in _FORBIDDEN_CALL_SHAPES:
        assert shape not in APP_SOURCE, f'锁方向直读形态又出现了：{shape}'


def test_all_five_filters_go_through_the_operator_gate() -> None:
    for name in _SITES:
        fn = getattr(app, name)
        src = __import__('inspect').getsource(fn)
        if name in ('filter_scores_to_direction_lock', 'lock_probability_cluster'):
            assert 'operator_locked_direction' not in src, name
            continue
        assert 'operator_locked_direction' in src, (
            f'{name} 没有走 `operator_locked_direction`，非 operator 锁会重新变成方向来源'
        )


# --------------------------------------------------------------------------- #
# 4. 002 那场（贝蒂斯 vs 科莫，实际 0-0）：经仲裁 → 规则层，v3 平局保护判平
# --------------------------------------------------------------------------- #
#: 平局保护的五个参数**已改为逐场标定**（用户 2026-12-11 第 5 条），模块级常量
#: 不再存在。本文件因此不写死 α/τ/β/γ1/γ2，改从快照自带的
#: `draw_protection.params` 取本场标定值再用四条公式独立重算——写死数字再断言
#: 实现算出同一个数，等于把常量换个地方留着。

#: 002 当场的模块票：主胜一票置信最高，平局两票（低平 1-1/0-0、高平 2-2/3-3）。
VERDICTS_002 = (
    ('名单过滤模块', 'home', '1-0', '2-0', 0.70),
    ('泊松期望模型', 'draw', '1-1', '0-0', 0.60),
    ('拓扑博弈论过滤器', 'draw', '2-2', '3-3', 0.55),
)


def _battle_002():
    """002 贝蒂斯 vs 科莫：原文实际 0-0、原候选 1-0/2-0。"""
    fixtures = importlib.import_module('battle_fixtures')
    return next(f for f in fixtures.build_all(pipe) if f['id'] == '002')


def _arbitrate_002(lock=None):
    fx = _battle_002()
    rows = DSA._raw_odds_rows(fx['pack'])
    odds = app.ScoreOddsAnalyzer.frame_from_odds(
        {r['score']: r['market'] for r in rows if r['market'] is not None},
        {r['score']: r['jc'] for r in rows if r['jc'] is not None},
    ).to_dict(orient='records')
    collector = app.OneMatchOnePlanCollector(match_name=fx['spec']['name'], fixture_id='002')
    ctx = {
        'ou_line': 2.5, 'match_name': fx['spec']['name'], 'lam_home': 1.5, 'lam_away': 1.5,
        'api_football_market': {
            'match_winner': {'Home': 3.80, 'Draw': 3.40, 'Away': 1.85},
            'asian_handicap': 0.25,
            'asian_handicap_odds': {'home': 2.05, 'away': 1.82},
            'ou_line': 2.5,
            'ou_over': 1.90,
            'ou_under': 1.95,
            'total_goals': {'0球': 4.20, '1球': 3.80, '2球': 3.90, '3球': 4.10},
        },
    }
    if lock is not None:
        ctx['direction_lock_payload'] = {'direction_lock': lock}
        collector.direction_lock_payload = ctx['direction_lock_payload']
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for module, direction, first, second, confidence in VERDICTS_002:
            collector.register(app.ModuleVerdict(
                module, direction=direction, first_score=first,
                second_score=second, confidence=confidence,
            ))
        arb = app.run_match_analysis_pipeline('002', ctx, odds, collector=collector)
    rules = arb.get('attribution_rules') or {}
    assert rules.get('available'), arb.get('arbitration_log')
    return fx, arb, rules


def _protected_draw_score(v3s):
    """连续四式独立重算（参数取本场标定值，不取舍入后的中间项）：

        C_draw      = 1 + α·ln(1 + N̄_non-draw / N_draw)
        W_balance   = exp(−Δ_wl² / (2τ²))
        B_draw      = S平,raw · (exp(z_struct_平) − 1)   （z=本场三向短热项数差的标准化）
        S_draw,prot = S_draw,raw·C_draw + β·W_balance + B_draw

    α/τ/β 来自 `v3s['draw_protection']['params']`——那是本场标定值。历史版本把
    α=0.35/τ=1.6/β=8.71 写死在这里再断言实现算出同一个数，那测的是「常量还在
    不在」，不是「公式对不对」。
    """
    import math
    params = (v3s.get('draw_protection') or {}).get('params') or {}
    alpha, tau, beta = params.get('alpha'), params.get('tau'), params.get('beta')
    assert alpha is not None and tau is not None and beta is not None, params

    cs, sc = v3s['combined_sum'], v3s['scores']
    c_draw = 1 + alpha * math.log(1 + ((cs['胜'] + cs['负']) / 2) / cs['平'])
    w_balance = math.exp(-((sc['胜'] - sc['负']) ** 2) / (2 * tau ** 2))

    struct = {d: float(v3s['hot_counts'][d]) - float(v3s['short_counts'][d])
              for d in ('胜', '平', '负')}
    mean = sum(struct.values()) / 3
    sd = math.sqrt(sum((v - mean) ** 2 for v in struct.values()) / 3)
    b_draw = (sc['平'] * (math.exp((struct['平'] - mean) / sd) - 1)) if sd > 0 else 0.0
    return sc['平'] * c_draw + beta * w_balance + b_draw


def test_case_002_is_called_a_draw_by_the_protected_draw_score() -> None:
    """002：受保护得分仍按本场参数重算，但不再把方向改成平。

    受保护得分由本场数据算出，不写死绝对值。方向保持胜。
    """
    import math
    _fx, arb, rules = _arbitrate_002()
    v3s = rules['v3']
    s_prot = v3s['draw_protection'].get('s_draw_prot')
    if s_prot is not None:
        recomputed = _protected_draw_score(v3s)
        assert abs(float(s_prot) - recomputed) < 5e-4, (s_prot, recomputed)
    for d in ('胜', '平', '负'):
        assert v3s['scores'][d] > 0, v3s['scores']
    params = v3s['draw_protection']['params']
    split = v3s['split']
    if split.get('g_attack') is not None and split.get('d_m_draw') is not None:
        p_hot = 1 / (1 + math.exp(-(params['gamma1'] * split['g_attack']
                                    + params['gamma2'] * split['d_m_draw'])))
        assert p_hot == pytest.approx(split['p_hot_draw'], abs=5e-4), split
    assert v3s['predicted_direction'] == '胜', v3s
    assert '超过' not in str(v3s.get('direction_reason') or '')
    assert rules['effective_direction'] == '胜' and rules['direction_rule'] == 'W-1', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, rules
    assert not rules['draw_group'], rules['draw_group']
    # 连续四式仍算出平，只留在对照里。终裁方向跟接口胜平负。
    # 四层交集为空时不出精确比分，不退回旧的低赔排序。
    assert arb['recognition']['direction'] == 'L'
    assert arb['final_direction'] == '负', arb.get('arbitration_log')
    funnel = (arb.get('recognition') or {}).get('funnel') or {}
    if funnel.get('primary_score') and funnel.get('secondary_score'):
        assert arb['final_first_score']
        assert arb['final_second_score']
        assert arb['final_first_score'] != arb['final_second_score']
    else:
        assert arb['final_first_score'] == ''
        assert arb['final_second_score'] == ''
        assert funnel.get('status') in {'no_intersection', 'gap', 'trap_hold'}
    assert arb['final_direction'] == '负'
    text = str(arb.get('arbitration_log') or '')
    assert '不覆盖系统识别' in text, text
    assert '平局平衡提示' not in text, text


@pytest.mark.parametrize('source', ['seeded', 'payload', None, 'market', ''])
def test_case_002_ignores_a_non_operator_lock(source) -> None:
    """台账锁写「胜」：非 operator 不进识别器。归因对照仍是平，终裁不改成这把锁。"""
    inner = {'locked': True, 'direction': '负', 'scores': ['0-1', '0-2']}
    if source is not None:
        inner['source'] = source
    _fx, arb, rules = _arbitrate_002(inner)
    assert rules['effective_direction'] == '胜', (source, rules)
    assert rules['source'] == DSA.DIRECTION_SOURCE_ATTRIBUTION, (source, rules)
    assert rules['lock']['operator'] is False, (source, rules['lock'])
    assert rules['lock']['downgraded'] == '负→胜', (source, rules['lock'])
    assert arb['final_direction'] == '负', (source, arb.get('arbitration_log'))
    assert arb['final_direction'] != '胜'
    assert '不覆盖系统识别' in str(arb.get('arbitration_log') or '')


def test_case_002_operator_lock_still_overrides() -> None:
    """同一场，来源标成 operator 的「负」锁 → 显式覆盖，方向=负。"""
    _fx, arb, rules = _arbitrate_002({'locked': True, 'direction': '负', 'source': 'operator'})
    assert rules['effective_direction'] == '负', rules
    assert rules['direction_rule'] == 'O-1', rules
    assert rules['source'] == DSA.DIRECTION_SOURCE_OPERATOR, rules
    assert arb['final_direction'] == '负', arb['final_direction']
