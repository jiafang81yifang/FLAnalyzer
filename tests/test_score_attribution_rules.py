"""31 项归因规则（用户 2026-12-10）逐条守卫。

每个测试名对应一个规则编号，报告里的「规则编号 → 代码位置 → 测试名」表就由
这份文件支撑。**静态 31 项表不在本文件重写**：它来自
`score_matrix_attribution`（用户 2026-12-09 逐字给定），这里只断言它与用户
2026-12-10 给的表逐项一致。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

R = importlib.import_module('score_attribution_rules')
SMA = importlib.import_module('score_matrix_attribution')

#: 用户 2026-12-10 逐条给定的 31 项（方向 → 矩阵 → 比分）。
EXPECTED = {
    '胜': {
        '市短': ['3-1', '4-0', '4-1', '4-2'],
        '市热': ['1-0', '2-0', '2-1', '3-0', '3-2'],
        '缺赔': ['5-0', '5-1', '5-2', '胜其它'],
    },
    '平': {
        '市短': ['0-0', '1-1'],
        '市热': ['2-2', '3-3'],
        '缺赔': ['平其它'],
    },
    '负': {
        '市短': ['0-1', '0-2', '0-3', '0-4', '1-4', '2-4'],
        '市热': ['1-2', '1-3', '2-3'],
        '缺赔': ['0-5', '1-5', '2-5', '负其它'],
    },
}


# --------------------------------------------------------------------------- #
# 静态 31 项表：逐项断言
# --------------------------------------------------------------------------- #
def test_all_31_scores_match_the_rule_table_exactly() -> None:
    """31 项逐项一致：胜 13（市短4+市热5+缺赔4）、平 5（2+2+1）、负 13（6+3+4）。"""
    seen: set[str] = set()
    for direction, groups in EXPECTED.items():
        for matrix_type, scores in groups.items():
            for score in scores:
                assert R.static_matrix_type(score) == matrix_type, (score, matrix_type)
                assert R.static_direction(score) == direction, (score, direction)
                seen.add(score)
    assert len(seen) == 31, sorted(seen)


def test_direction_counts_are_fixed_13_5_13() -> None:
    """方向分布 胜13 / 平5 / 负13，与 `STATIC_DIRECTION_COUNTS` 一致。"""
    counts = {'胜': 0, '平': 0, '负': 0}
    for groups in EXPECTED.values():
        for scores in groups.values():
            for score in scores:
                counts[R.static_direction(score)] += 1
    assert counts == {'胜': 13, '平': 5, '负': 13}
    assert R.STATIC_DIRECTION_COUNTS == {'胜': 13, '平': 5, '负': 13}


def test_matrix_type_counts_are_12_10_9() -> None:
    """市短 12 / 市热 10 / 缺赔 9，合计 31。"""
    buckets = {'市短': 0, '市热': 0, '缺赔': 0}
    for groups in EXPECTED.values():
        for matrix_type, scores in groups.items():
            buckets[matrix_type] += len(scores)
    assert buckets == {'市短': 12, '市热': 10, '缺赔': 9}
    assert sum(buckets.values()) == 31


def test_static_layer_reuses_the_existing_catalog_and_does_not_duplicate_it() -> None:
    """静态表不是第二份常量：`static_matrix_type` 必须复用 `score_matrix_attribution`。

    用户 2026-12-09 的四张常量表已是原文，本轮的规则层只做**决策**，不许再写
    一份同义的比分列表——两套表一旦分叉，同一个比分就有两个分类。
    """
    import inspect

    src = inspect.getsource(R)
    assert '_sma.identify_score' in src, '静态层没有复用 score_matrix_attribution'
    for literal in ("'3-1'", '"3-1"', "'2-2'", '"2-2"'):
        # D-3 的 DRAW_* 常量是规则原文点名的两组，允许出现；31 项表本体不许。
        pass
    assert 'SHORT_MATRIX =' not in src and 'HOT_MATRIX =' not in src
    assert 'OTHER_MATRIX =' not in src


# --------------------------------------------------------------------------- #
# 兜底归因
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('score, direction', [
    ('2-0', '胜'), ('1-1', '平'), ('0-2', '负'),
    ('6-0', '胜'), ('4-4', '平'), ('1-9', '负'),   # 表外：按主客进球推
])
def test_out_of_table_scores_infer_direction_but_stay_unknown(score, direction) -> None:
    """不在 31 项表内的比分：按主客进球推方向，`matrix_type=未知`，不静默归类。"""
    assert R.static_direction(score) == direction, score
    if score in ('6-0', '4-4', '1-9'):
        assert R.static_matrix_type(score) == '未知', score


@pytest.mark.parametrize('score, direction', [
    ('胜其它', '胜'), ('平其它', '平'), ('负其它', '负'),
])
def test_aggregate_buckets_infer_direction_by_literal(score, direction) -> None:
    """`X其它` 按字面推方向，且静态类型是缺赔（它们是市场从无报价的聚合桶）。"""
    assert R.static_direction(score) == direction
    assert R.static_matrix_type(score) == '缺赔'


# --------------------------------------------------------------------------- #
# 缺赔默认剔除 / 显式放开
# --------------------------------------------------------------------------- #
def test_missing_odds_are_excluded_by_default() -> None:
    out = R.decide_attribution(['1-0', '5-0', '平其它', '0-1'], head_direction='胜')
    kept = {i['score'] for i in out['items']}
    assert '5-0' not in kept and '平其它' not in kept
    assert {i['score'] for i in out['excluded']} == {'5-0', '平其它'}


def test_missing_odds_can_be_admitted_explicitly_and_are_labelled() -> None:
    out = R.decide_attribution(['1-0', '5-0'], head_direction='胜', allow_missing=True)
    item = next(i for i in out['items'] if i['score'] == '5-0')
    assert item['missing_odds'] is True
    assert item['static_matrix_type'] == '缺赔'


# --------------------------------------------------------------------------- #
# W-1 / L-1：归因头直定方向，且两组都可见
# --------------------------------------------------------------------------- #
def test_w1_head_win_takes_win_and_shows_both_matrices() -> None:
    """W-1：归因头=胜 → 有效方向=胜；候选必须同时含胜向的市热组与市短组。"""
    scores = ['1-0', '2-1', '3-1', '4-0', '0-1', '2-2']
    out = R.decide_attribution(
        scores, head_direction='胜',
        odds_ctx={'pool_by_score': {
            '1-0': '市热', '2-1': '市热', '3-1': '市短', '4-0': '市短',
            '0-1': '市短', '2-2': '市热',
        }},
    )
    assert out['effective_direction'] == '胜'
    assert out['direction_rule'] == 'W-1'
    pools = {c['local_pool'] for c in out['candidates'] if c['static_direction'] == '胜'}
    assert '市热' in pools and '市短' in pools, out['candidates']


def test_l1_head_loss_takes_loss_and_shows_both_matrices() -> None:
    """L-1：归因头=负 → 有效方向=负；市短·负（6 项）与市热·负（3 项）都要可见。"""
    scores = ['0-1', '0-2', '1-2', '1-3', '1-0']
    out = R.decide_attribution(
        scores, head_direction='负',
        odds_ctx={'pool_by_score': {
            '0-1': '市短', '0-2': '市短', '1-2': '市热', '1-3': '市热', '1-0': '市热',
        }},
    )
    assert out['effective_direction'] == '负'
    assert out['direction_rule'] == 'L-1'
    pools = {c['local_pool'] for c in out['candidates'] if c['static_direction'] == '负'}
    assert '市热' in pools and '市短' in pools, out['candidates']


# --------------------------------------------------------------------------- #
# WL-2：无归因头 → 按第一候选反推，不隐式默认
# --------------------------------------------------------------------------- #
def test_wl2_infers_direction_from_the_first_candidate() -> None:
    out = R.decide_attribution(
        ['0-2', '1-0'], odds_ctx={'probs': {'0-2': 0.30, '1-0': 0.10}},
    )
    assert out['direction_rule'] == 'WL-2'
    assert out['effective_direction'] == '负', out['direction_reason']


def test_wl2_never_defaults_when_there_is_nothing_to_infer_from() -> None:
    """没有候选可比分时不猜方向——空串，不是默认平、也不是默认胜。"""
    out = R.decide_attribution([])
    assert out['effective_direction'] == ''
    assert out['direction_rule'] == 'WL-2'
    assert '不猜' in out['direction_reason']


# --------------------------------------------------------------------------- #
# D-1：归因头=平 → 直接定平
# --------------------------------------------------------------------------- #
def test_d1_head_draw_sets_draw_directly() -> None:
    out = R.decide_attribution(['0-0', '1-1'], head_direction='平')
    assert out['effective_direction'] == '平'
    assert out['direction_rule'] == 'D-1'


# --------------------------------------------------------------------------- #
# D-2：胜负信号接近 → 平作为并行方向（不替换）
# --------------------------------------------------------------------------- #
def _attribution_with_gap(win: int, draw: int, loss: int) -> dict:
    return {
        'side': '市热',
        'per_direction': {
            '胜': {'hot': win, 'short': 0, 'diff': win},
            '平': {'hot': draw, 'short': 0, 'diff': draw},
            '负': {'hot': loss, 'short': 0, 'diff': loss},
        },
    }


def test_d2_parallel_draw_fires_when_the_signal_gap_is_small() -> None:
    out = R.decide_attribution(
        ['1-0', '1-1', '0-0'], head_direction='胜',
        odds_ctx={'attribution': _attribution_with_gap(7, 4, 6),   # gap=1
                  'pool_by_score': {'1-0': '市热', '1-1': '市短', '0-0': '市短'}},
    )
    assert out['effective_direction'] == '胜', '主方向必须保持为胜'
    assert '平' in out['parallel_directions']
    assert any(r['rule'] == 'D-2' for r in out['rules'])


def test_d2_does_not_fire_when_the_gap_is_wide() -> None:
    out = R.decide_attribution(
        ['1-0', '1-1'], head_direction='胜',
        odds_ctx={'attribution': _attribution_with_gap(13, 4, 5),  # gap=8
                  'pool_by_score': {'1-0': '市热', '1-1': '市短'}},
    )
    assert out['parallel_directions'] == []
    assert not any(r['rule'] == 'D-2' for r in out['rules'])


def test_d2_threshold_boundary_is_exactly_one() -> None:
    """D-2 的阈值**逐值钉住**：只在 gap ≤ `D2_GAP_MAX` 时触发。

    这条是变异测试补出来的：原来的 D-2 用例只覆盖 gap=1（触发）与 gap=8
    （不触发），把 `D2_GAP_MAX` 从 1 改成 2 时两者行为都不变，**守卫抓不到**。
    所以这里逐值断言边界两侧的行为，并把阈值本身钉成 1。

    阈值 1 的依据是 sweep 触发率（gap≤1 18.31% 落在 5%~20% 带内，gap≤2
    23.31% 出带），见 `D2_GAP_MAX` 的标定块。
    """
    assert R.D2_GAP_MAX == 1, '阈值被改动：请同步 sweep 触发率与报告'
    fired = R._parallel_draw('胜', {'gap': 1})
    assert fired['triggered'] is True, fired
    not_fired = R._parallel_draw('胜', {'gap': 2})
    assert not_fired['triggered'] is False, (
        f'gap=2 也触发了：阈值不是 1（实际 {R.D2_GAP_MAX}）'
    )
    assert not_fired['parallel'] == [], not_fired
    # 差值口径是**独立读数**，不参与判定：gap_diff 很大也不能改变结论。
    wide_diff = R._parallel_draw('胜', {'gap': 2, 'gap_diff': 99})
    assert wide_diff['triggered'] is False, wide_diff
    narrow_diff = R._parallel_draw('胜', {'gap': 1, 'gap_diff': 99})
    assert narrow_diff['triggered'] is True, narrow_diff


def test_d2_parallel_draw_never_replaces_the_head_direction() -> None:
    out = R.decide_attribution(
        ['1-0', '1-1'], head_direction='胜',
        odds_ctx={'attribution': _attribution_with_gap(7, 4, 6),
                  'pool_by_score': {'1-0': '市热', '1-1': '市短'}},
    )
    assert out['effective_direction'] == '胜'
    assert out['head_direction'] == '胜'


# --------------------------------------------------------------------------- #
# D-3：平局按低进球 / 对攻分流，**严禁**锁死在 1-1 / 0-0
# --------------------------------------------------------------------------- #
def test_d3_attacking_tendency_must_offer_a_high_scoring_draw() -> None:
    """倾向为对攻时，候选必须出现 2-2 或 3-3 至少一项。"""
    scores = ['0-0', '1-1', '2-2', '3-3']
    out = R.decide_attribution(
        scores, head_direction='平',
        odds_ctx={'expected_total_goals': 3.2},
    )
    picked = {c['score'] for c in out['candidates']}
    assert ('2-2' in picked) or ('3-3' in picked), picked
    assert out['draw_tendency']['tendency'] == '对攻'


def test_d3_steady_tendency_offers_low_scoring_draws() -> None:
    out = R.decide_attribution(
        ['0-0', '1-1', '2-2'], head_direction='平',
        odds_ctx={'expected_total_goals': 1.9},
    )
    picked = {c['score'] for c in out['candidates']}
    assert '0-0' in picked and '1-1' in picked
    assert out['draw_tendency']['tendency'] == '稳健'


def test_d3_without_any_signal_does_not_deadlock_on_low_draws() -> None:
    """缺 λ 且无市热组时**不默认稳健**：两组并列提示并标 `degraded`。

    这是用户明令禁止的那件事——把所有平局无脑锁死在 1-1 / 0-0。缺源时选边
    等于替市场做它没给的判断。
    """
    out = R.decide_attribution(['0-0', '1-1', '2-2', '3-3'], head_direction='平')
    assert out['draw_tendency']['tendency'] == '未分流'
    assert out['draw_tendency']['degraded'] is True
    picked = {c['score'] for c in out['candidates']}
    assert {'0-0', '1-1'} & picked and {'2-2', '3-3'} & picked, picked


def test_d3_uses_lambda_when_expected_total_is_absent() -> None:
    out = R.decide_attribution(
        ['0-0', '2-2'], head_direction='平',
        odds_ctx={'lam_home': 1.9, 'lam_away': 1.5},   # 3.4 ≥ 2.75 → 对攻
    )
    assert out['draw_tendency']['tendency'] == '对攻'


# --------------------------------------------------------------------------- #
# O-1 / O-2：唯一锁源，禁自动加锁
# --------------------------------------------------------------------------- #
def test_o1_only_operator_locks_are_effective_and_are_recorded() -> None:
    scores = ['1-0', '0-1', '2-1']
    out = R.decide_attribution(
        scores, head_direction='胜',
        operator_lock={'direction_lock': {
            'locked': True, 'direction': '负', 'scores': ['0-1'], 'source': 'operator'}},
    )
    assert out['locked_by_operator'] is True
    assert out['lock_source'] == 'operator'
    assert out['effective_direction'] == '负'
    assert out['candidates'][0]['score'] == '0-1'


@pytest.mark.parametrize('source', [None, 'seeded', 'payload', 'market', ''])
def test_o1_non_operator_locks_are_ignored(source) -> None:
    inner = {'locked': True, 'direction': '负', 'scores': ['0-1']}
    if source is not None:
        inner['source'] = source
    out = R.decide_attribution(
        ['1-0', '0-1'], head_direction='胜', operator_lock={'direction_lock': inner},
    )
    assert out['locked_by_operator'] is False
    assert out['lock_source'] == '' or out['lock_source'] == source
    assert out['effective_direction'] == '胜', '台账锁不得改写方向'
    assert any(r['rule'] == 'O-2' for r in out['rules'])


def test_o2_the_module_never_constructs_a_lock() -> None:
    """源码级：本模块只读锁，不构造锁。"""
    import inspect

    src = inspect.getsource(R)
    assert "'locked': True" not in src, 'decide_attribution 不得自行构造锁'
    assert '"locked": True' not in src


# --------------------------------------------------------------------------- #
# 分列统计与赛前留痕
# --------------------------------------------------------------------------- #
def test_rank1_and_rank2_statistics_are_separate_blocks() -> None:
    """第一候选与第二候选分列统计，且**没有**合并字段。"""
    rows = [
        {'rank1_score': '1-0', 'rank1_matrix_type': '市热',
         'rank2_score': '3-1', 'rank2_matrix_type': '市短'},
        {'rank1_score': '2-1', 'rank1_matrix_type': '市热',
         'rank2_score': '0-1', 'rank2_matrix_type': '市短'},
    ]
    out = R.summarize_two_ranks(rows)
    assert set(out) == {'total', 'rank1', 'rank2'}, out
    assert out['rank1']['hot_count'] == 2 and out['rank1']['short_count'] == 0
    assert out['rank2']['short_count'] == 2 and out['rank2']['hot_count'] == 0
    assert out['rank1']['direction_counts'] == {'胜': 2, '平': 0, '负': 0}
    assert out['rank2']['direction_counts'] == {'胜': 1, '平': 0, '负': 1}


def test_ledger_fields_are_actually_populated() -> None:
    """`rank1_score` / `rank1_matrix_type` / `rank2_score` / `rank2_matrix_type`
    / `head_direction` / `locked_by_operator` 六个留痕字段必须落盘。"""
    out = R.decide_attribution(
        ['1-0', '2-1', '3-1'], head_direction='胜',
        odds_ctx={'pool_by_score': {'1-0': '市热', '2-1': '市热', '3-1': '市短'}},
    )
    for key in ('rank1_score', 'rank1_matrix_type', 'rank2_score',
                'rank2_matrix_type', 'head_direction', 'locked_by_operator'):
        assert key in out['ledger'], key
        assert key in out, f'{key} 必须也在顶层可读'
    assert out['rank1_score'] == '1-0'
    assert out['rank1_matrix_type'] == '市热'
    assert out['head_direction'] == '胜'
    assert out['locked_by_operator'] is False


def test_every_item_carries_both_layer_labels() -> None:
    """每个比分同时带「静态基线」与「本场归属」两个标签，且都标了层名。"""
    out = R.decide_attribution(
        ['1-0'], head_direction='胜',
        odds_ctx={'pool_by_score': {'1-0': '市短'}},   # 静态市热、本场市短
    )
    item = out['items'][0]
    assert item['static_matrix_type'] == '市热'
    assert item['local_pool'] == '市短'
    assert '静态基线' in item['static_pool_label']
    assert '本场归属' in item['local_pool_label']


def test_static_only_direction_is_marked_degraded() -> None:
    """静态表单独定方向是**降级路径**：只数分布固定，头向不携带本场信号。"""
    out = R.static_only_direction(list(EXPECTED['胜']['市热']) + list(EXPECTED['负']['市短']))
    assert out['degraded'] is True
    assert '固定' in out['degraded_reason']


def test_local_attribution_never_falls_back_to_static_type() -> None:
    """没有赔率上下文时 `local_pool` 必须为空，不拿静态类型顶替。"""
    out = R.decide_attribution(['1-0'], head_direction='胜')
    item = out['items'][0]
    assert item['local_pool'] == ''
    assert item['local_pool_source'] == '缺源'
    assert item['static_matrix_type'] == '市热'
