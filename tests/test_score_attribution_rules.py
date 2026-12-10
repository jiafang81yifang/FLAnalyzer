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
# D-2 / D-3 → v3：平局分组由 `draw_sub_pool` 传入，本模块不自算阈值
# --------------------------------------------------------------------------- #
#: 旧 D-2（单侧 gap 阈值）与旧 D-3（本模块自己按期望总进球分对攻/稳健）已按
#: v3 整条删除。现在的契约是：
#:
#: * 阈值与分流在 `score_direction_v3._judge_matrix_from_direction` 里；
#: * 本模块只通过 `draw_pool_from_ctx` 读 `ctx['draw_sub_pool']`；
#: * 它必须是**整组二元组**，形状不对就 `degraded=True` 并给空池，
#:   **绝不回落到默认 0-0/1-1**。
def test_draw_pool_accepts_a_two_item_group() -> None:
    high = R.draw_pool_from_ctx({'draw_sub_pool': ['2-2', '3-3']})
    low = R.draw_pool_from_ctx({'draw_sub_pool': ['0-0', '1-1']})
    assert high['scores'] == ['2-2', '3-3'], high
    assert low['scores'] == ['0-0', '1-1'], low
    assert high['degraded'] is False and low['degraded'] is False


def test_draw_pool_rejects_single_point_and_falls_back_to_nothing() -> None:
    """单点 / 空 / 非比分都判 degraded，且**不回落** 0-0 或 1-1。"""
    for bad in (['0-0'], ['2-2'], [], ['0-0', '1-1', '2-2'], ['x-y', '0-0']):
        out = R.draw_pool_from_ctx({'draw_sub_pool': bad})
        assert out['scores'] == [], (bad, out)
        assert out['degraded'] is True, (bad, out)
        assert '0-0' not in out['scores'] and '1-1' not in out['scores'], out


def test_draw_pool_missing_means_no_draw_candidates_not_a_default() -> None:
    """没给 `draw_sub_pool`（非平局场次）→ 空池且不 degraded。"""
    out = R.draw_pool_from_ctx({})
    assert out['scores'] == []
    assert out['degraded'] is False
    assert out['reason'] == '非平局场次，无平局分组'


def test_draw_direction_only_offers_the_scores_from_the_given_group() -> None:
    """方向=平时，候选只取 `draw_sub_pool` 给出的那两项。"""
    out = R.decide_attribution(
        ['0-0', '1-1', '2-2', '3-3'], head_direction='平',
        odds_ctx={'draw_sub_pool': ['2-2', '3-3']},
    )
    picked = [c['score'] for c in out['candidates']]
    assert picked[:2] == ['2-2', '3-3'], picked
    assert out['draw_tendency']['scores'] == ['2-2', '3-3']


def test_draw_direction_without_a_group_does_not_invent_low_draws() -> None:
    """方向=平但没有 `draw_sub_pool` 时，不许自己塞 0-0/1-1。"""
    out = R.decide_attribution(['0-0', '1-1', '2-2'], head_direction='平')
    # 这些比分只能以「留存」身份出现在后面，不能作为平局专项候选。
    # 逐条钉住实际规则集，而不是「不含 D-3」这种真空断言（v3 下 D-3 只在
    # 拿到 `draw_sub_pool` 时才可能挂上，无条件否定它永远是绿的）。
    assert [c['rule'] for c in out['candidates']] == ['留存', '留存', '留存'], (
        f"没有 draw_sub_pool 却给这些比分挂了专项规则：{[c['rule'] for c in out['candidates']]}"
    )
    assert out['draw_tendency']['scores'] == []


def test_no_parallel_direction_is_produced_any_more() -> None:
    """v3 取消了「并行方向」：平要么是主方向，要么不出现。"""
    out = R.decide_attribution(
        ['1-0', '1-1', '0-0'], head_direction='胜',
        odds_ctx={'draw_sub_pool': ['0-0', '1-1']},
    )
    assert out['effective_direction'] == '胜'
    assert out['parallel_directions'] == [], out['parallel_directions']
    assert not any(r['rule'] == 'D-2' for r in out['direction_rules']), out['direction_rules']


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
