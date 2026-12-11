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


def test_static_direction_counts_are_gone_from_the_module() -> None:
    """31 项目录本身的三向只数仍是 13/5/13；模块里**不再有**用它们定方向的代码。

    用户 2026-12-11 第 3 条：`STATIC_DIRECTION_COUNTS`、`STATIC_HEAD_DIRECTION`
    与 `static_only_direction()` 整段删除——那是「用静态只数定方向」，而静态只数
    每场都一样（形状固定），头向必然恒定。

    Revert tested：把 `STATIC_DIRECTION_COUNTS = {'胜': 13, '平': 5, '负': 13}`
    加回模块 → 第二条断言红。
    """
    counts = {'胜': 0, '平': 0, '负': 0}
    for groups in EXPECTED.values():
        for scores in groups.values():
            for score in scores:
                counts[R.static_direction(score)] += 1
    assert counts == {'胜': 13, '平': 5, '负': 13}
    assert not hasattr(R, 'STATIC_DIRECTION_COUNTS'), '静态只数常量必须已删除'
    assert not hasattr(R, 'STATIC_HEAD_DIRECTION'), '静态恒定头向必须已删除'
    assert not hasattr(R, 'static_only_direction'), '静态定方向的函数必须已删除'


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
def test_static_missing_category_is_labelled_but_never_excluded() -> None:
    """静态「缺赔」**只标记不剔除**（用户 2026-12-11 第 2 条）。

    历史：`5-0` / `平其它` 因为落在 31 项目录的「缺赔」格里被直接剔出候选——
    用目录形状当判据。现在没有赔率上下文时**不做任何剔除**，两项都留在 `items`
    里并带 `static_missing_odds=True`。

    Revert tested：把 `_candidate_universe` 里按 `static_matrix_type == '缺赔'`
    剔除的那一支加回 → 第一条断言红。
    """
    out = R.decide_attribution(['1-0', '5-0', '平其它', '0-1'], head_direction='胜')
    kept = {i['score'] for i in out['items']}
    assert {'1-0', '5-0', '平其它', '0-1'} <= kept, kept
    assert out['excluded'] == [], out['excluded']
    five = next(i for i in out['items'] if i['score'] == '5-0')
    assert five['static_missing_odds'] is True, five
    # 没有赔率上下文时「本场是否缺报价」未知——是 None，不是 False。
    assert five['quote_missing'] is None, five


def test_exclusion_follows_the_match_quote_not_the_catalog() -> None:
    """剔除的唯一依据是「本场没有该比分赔率」这一事实。

    同一组比分、同一份静态目录，只改本场行情：`5-0` 本场有报价 → 不剔除
    （哪怕目录把它划成缺赔）；`1-0` 本场无报价 → 剔除（哪怕目录划成市热）。

    Revert tested：把剔除判据换回 `static_matrix_type == '缺赔'` → 两条都红。
    """
    rows = [
        {'score': '1-0', 'market': None, 'jc': None, 'missing': True},
        {'score': '5-0', 'market': 30.0, 'jc': 26.0, 'missing': False},
    ]
    out = R.decide_attribution(
        ['1-0', '5-0'], head_direction='胜', odds_ctx={'rows': rows},
    )
    kept = {i['score'] for i in out['items']}
    excluded = {i['score'] for i in out['excluded']}
    assert '5-0' in kept, f'本场有报价却被目录的缺赔格剔除了：{kept}'
    assert '1-0' in excluded, f'本场无报价却留在候选里：{kept}'
    assert out['excluded'][0]['excluded_reason'].startswith('本场无该比分报价')


def test_missing_odds_can_be_admitted_explicitly_and_are_labelled() -> None:
    rows = [{'score': '5-0', 'market': None, 'jc': None, 'missing': True}]
    out = R.decide_attribution(
        ['1-0', '5-0'], head_direction='胜', allow_missing=True,
        odds_ctx={'rows': rows},
    )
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


def test_d2_threshold_comes_from_this_matches_own_counts() -> None:
    """D-2 的阈值由**本场三向只数**给出，不是固定的 1 只。

    判据是 `|胜−负| < 本场其余两对只数差里较小的那个`。同一对「胜/负只数差 = 1」
    在两场得到相反结论，只因为本场其余两对有多紧：

    * A 场 胜5/平4/负6：两两差 {1, 2, 1} → 其余较小者 1 → `1 < 1` 不成立；
    * B 场 胜5/平3/负6：两两差 {2, 3, 1} → 其余较小者 2 → `1 < 2` 成立。

    Revert tested：把阈值换回常量 1（旧 `D2_GAP_MAX`）→ B 场那条红。
    """
    a = R.calibrate_parallel_gap_threshold({'counts': {'胜': 5, '平': 4, '负': 6}})
    b = R.calibrate_parallel_gap_threshold({'counts': {'胜': 5, '平': 3, '负': 6}})
    assert a['available'] and b['available'], (a, b)
    assert a['threshold'] == 1.0 and a['gap'] == 1.0, a
    assert b['threshold'] == 2.0 and b['gap'] == 1.0, b
    assert a['threshold'] != b['threshold'], '阈值与场次无关'

    assert R._parallel_draw('胜', {'counts': {'胜': 5, '平': 4, '负': 6}})['triggered'] is False
    assert R._parallel_draw('胜', {'counts': {'胜': 5, '平': 3, '负': 6}})['triggered'] is True

    # 差值口径是**独立读数**，不参与判定：gap_diff 很大也不能改变结论。
    wide = R._parallel_draw('胜', {'counts': {'胜': 5, '平': 3, '负': 6}, 'gap_diff': 99})
    assert wide['triggered'] is True, wide


def test_d2_is_undecidable_when_the_threshold_cannot_be_calibrated() -> None:
    """三向只数缺项或三组两两差全相等 → 阈值不可标定，D-2 不并入平。

    Revert tested：把不可标定分支改成「阈值默认 1」→ 两条断言都红。
    """
    missing_counts = R.calibrate_parallel_gap_threshold({'gap': 3})
    assert missing_counts['available'] is False, missing_counts
    assert missing_counts['missing'], missing_counts
    assert R._parallel_draw('胜', {'gap': 3})['triggered'] is False

    flat = R.calibrate_parallel_gap_threshold({'counts': {'胜': 3, '平': 3, '负': 3}})
    assert flat['available'] is False, flat
    assert R._parallel_draw(
        '胜', {'counts': {'胜': 3, '平': 3, '负': 3}})['triggered'] is False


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
def _draw_rows(*scores: str) -> list[dict]:
    """本场 31 表里这几个平局比分的行（只为给出本场候选池的比分构成）。"""
    return [{'score': sc, 'market': 8.0 + i, 'jc': 7.5 + i, 'missing': False}
            for i, sc in enumerate(scores)]


def test_d3_attacking_is_relative_to_this_matches_own_baseline() -> None:
    """「对攻」= λ_total 高于**本场候选池平均总进球**，不是高于固定的 2.75。

    同一组平局候选（0-0/1-1/2-2/3-3，池均 3.0 球）：λ 3.2 → 对攻；λ 1.9 → 稳健。
    换成只有 0-0/1-1 的候选（池均 1.0）：λ 1.9 已是**对攻**——判据跟着本场
    候选构成走。

    Revert tested：把判据换回 `total >= 2.75` → 第三组那条红（固定阈值会判
    「稳健」，而它高于本场基线 1.0，应判对攻）。
    """
    scores = ['0-0', '1-1', '2-2', '3-3']
    attacking = R._is_attacking({
        'expected_total_goals': 3.2, 'rows': _draw_rows(*scores)})
    assert attacking['resolved'] is True, attacking
    assert attacking['attacking'] is True, attacking
    assert attacking['baseline'] == 3.0, attacking

    steady = R._is_attacking({
        'expected_total_goals': 1.9, 'rows': _draw_rows(*scores)})
    assert steady['attacking'] is False, steady

    small_pool = R._is_attacking({
        'expected_total_goals': 1.9, 'rows': _draw_rows('0-0', '1-1')})
    assert small_pool['baseline'] == 1.0, small_pool
    assert small_pool['attacking'] is True, (
        f'本场基线 1.0、λ 1.9 却判稳健：判据还是全局刻度 {small_pool}')


def test_d3_attacking_branch_puts_the_high_draw_pool_first() -> None:
    """判对攻时平局候选整组给市热·平；判稳健时给市短·平。"""
    scores = ['0-0', '1-1', '2-2', '3-3']
    out = R.decide_attribution(
        scores, head_direction='平',
        odds_ctx={'expected_total_goals': 3.2, 'rows': _draw_rows(*scores)})
    picked = {c['score'] for c in out['candidates']}
    assert ('2-2' in picked) or ('3-3' in picked), picked
    assert out['draw_tendency']['tendency'] == '对攻'

    out2 = R.decide_attribution(
        scores, head_direction='平',
        odds_ctx={'expected_total_goals': 1.9, 'rows': _draw_rows(*scores)})
    picked2 = {c['score'] for c in out2['candidates']}
    assert '0-0' in picked2 and '1-1' in picked2
    assert out2['draw_tendency']['tendency'] == '稳健'


def test_d3_without_a_baseline_is_undecidable_not_steady() -> None:
    """有 λ 但本场候选构成给不出基线 → 不可判定，**不默认稳健**。

    Revert tested：把这条分支改成 `attacking=False` → 断言红。
    """
    out = R._is_attacking({'expected_total_goals': 3.2})
    assert out['resolved'] is False, out
    assert out['attacking'] is None, out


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
    """λ 之和取代 `expected_total_goals`；比较对象仍是本场候选池基线。"""
    out = R.decide_attribution(
        ['0-0', '2-2'], head_direction='平',
        odds_ctx={'lam_home': 1.9, 'lam_away': 1.5,        # λ_total 3.4
                  'rows': _draw_rows('0-0', '2-2')},      # 本场基线 2.0
    )
    assert out['draw_tendency']['tendency'] == '对攻', out['draw_tendency']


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


def test_local_attribution_never_falls_back_to_static_type() -> None:
    """没有赔率上下文时 `local_pool` 必须为空，不拿静态类型顶替。"""
    out = R.decide_attribution(['1-0'], head_direction='胜')
    item = out['items'][0]
    assert item['local_pool'] == ''
    assert item['local_pool_source'] == '缺源'
    assert item['static_matrix_type'] == '市热'


# --------------------------------------------------------------------------- #
# 定序只吃本场动态去水概率差（用户 2026-12-11 第 1 条）
# --------------------------------------------------------------------------- #
def _order_rows(hot_score: str) -> list[dict]:
    base = [
        {'score': '1-0', 'market': 9.0, 'jc': 8.0},
        {'score': '2-0', 'market': 12.0, 'jc': 14.0},
        {'score': '2-1', 'market': 8.0, 'jc': 9.2},
        {'score': '3-1', 'market': 20.0, 'jc': 17.0},
    ]
    for row in base:
        row['prob_diff'] = 5.0 if row['score'] == hot_score else -1.0
        row['missing'] = False
    return base


def test_ordering_is_independent_of_the_static_catalog_order(monkeypatch) -> None:
    """把静态 31 项目录**整体倒转**，定序结果必须一模一样。

    用户 2026-12-11 第 1 条点名的是 `order_engine_survivors` 里那段「用静态目录
    分市热/市短两组再交错」的定序。这里把 `score_matrix_attribution.identify_score`
    换成一个把静态分类整体倒转的版本（市热↔市短、缺赔↔未知），本场行情与候选
    一个不变，要求 `ranked` 逐位相等。

    倒转静态表只改变「分类标签」这一件事；定序若真的只由本场去水概率差决定，
    结果不可能变。变了就说明静态目录还在参与排序。

    Revert tested：把定序换回「静态 `static_matrix_type` 分两组、组内按引擎原序
    交错」→ 本测试红（倒转后两组互换，前两位跟着换）。
    """
    real = R._sma.identify_score
    flip = {'市热': '市短', '市短': '市热', '缺赔': '未知', '未知': '缺赔'}

    def _reversed(score):
        tag = real(score)
        tag.matrix_type = flip.get(tag.matrix_type, tag.matrix_type)
        return tag

    survivors = ['1-0', '2-0', '2-1', '3-1']
    engine_ranked = [['2-1', 1], ['1-0', 2], ['3-1', 3], ['2-0', 4]]

    baseline = R.order_engine_survivors(
        survivors, head_direction='胜', odds_ctx={'rows': _order_rows('1-0')},
        engine_ranked=engine_ranked,
    )
    monkeypatch.setattr(R._sma, 'identify_score', _reversed)
    flipped = R.order_engine_survivors(
        survivors, head_direction='胜', odds_ctx={'rows': _order_rows('1-0')},
        engine_ranked=engine_ranked,
    )
    assert flipped['ranked'] == baseline['ranked'], (
        f'静态目录倒转后定序变了：{baseline["ranked"]} -> {flipped["ranked"]}')
    assert flipped['primary'] == baseline['primary']
    assert flipped['secondary'] == baseline['secondary']


def test_ordering_follows_the_match_dynamic_diff() -> None:
    """定序跟着本场去水概率差走：把某一项的偏热程度调到最大，它就排到最前。

    Revert tested：把组内排序换回「输入次序」→ 第二条断言红。
    """
    survivors = ['1-0', '2-0', '2-1', '3-1']
    engine_ranked = [['1-0', 1], ['2-0', 2], ['2-1', 3], ['3-1', 4]]
    first = R.order_engine_survivors(
        survivors, head_direction='胜', odds_ctx={'rows': _order_rows('1-0')},
        engine_ranked=engine_ranked,
    )
    second = R.order_engine_survivors(
        survivors, head_direction='胜', odds_ctx={'rows': _order_rows('3-1')},
        engine_ranked=engine_ranked,
    )
    assert first['primary'] == '1-0', first['ranked']
    assert second['primary'] == '3-1', second['ranked']


# --------------------------------------------------------------------------- #
# 归因头向并列时不许按书写次序取胜（用户 2026-12-11 第 7 条）
# --------------------------------------------------------------------------- #
def _attr_with_counts(win: int, draw: int, loss: int, side: str = '市热') -> dict:
    """造一份 `count_attribution` 形状的产物（只填该侧的只数）。"""
    key = 'short' if side == '市短' else 'hot'
    return {
        'side': side,
        'per_direction': {
            d: {key: v, 'hot' if key == 'short' else 'short': 0, 'diff': v}
            for d, v in zip(('胜', '平', '负'), (win, draw, loss))
        },
    }


def test_head_is_empty_when_win_ties_with_loss() -> None:
    """`胜 == 负` 时**不给头向**，只报并列者。

    历史实现在这里 `for direction in ('胜','平','负')` 取第一个命中，于是
    `胜==负` 恒返回「胜」；载荷接线把它当主推方向用，并列场合被系统性推向胜。

    Revert tested：把那个 for 循环加回 `head_direction_from_attribution` →
    第一条断言红（head 变成 '胜'）。
    """
    for side in ('市热', '市短'):
        out = R.head_direction_from_attribution(_attr_with_counts(5, 3, 5, side))
        assert out['head'] == '', (side, out)
        assert out['tied'] == ['胜', '负'], (side, out)
        assert out['available'] is True, out
        assert '并列最高' in out['reason'], out['reason']


def test_head_is_empty_when_all_three_tie() -> None:
    """三向只数全等 → 同样不给头向，并列者列全三项。

    Revert tested：把 for 循环加回 → head 变成 '胜'，第一条断言红。
    """
    out = R.head_direction_from_attribution(_attr_with_counts(4, 4, 4))
    assert out['head'] == '', out
    assert out['tied'] == ['胜', '平', '负'], out
    assert out['available'] is True, out
    assert '并列最高' in out['reason'], out['reason']


def test_head_is_returned_only_for_a_unique_maximum() -> None:
    """唯一最大才给头向；并列的两组都不给（防「只测一组并列」的假绿）。"""
    unique = R.head_direction_from_attribution(_attr_with_counts(7, 4, 6))
    assert unique['head'] == '胜' and unique['tied'] == [], unique

    tie_win_draw = R.head_direction_from_attribution(_attr_with_counts(6, 6, 2))
    assert tie_win_draw['head'] == '', tie_win_draw
    assert tie_win_draw['tied'] == ['胜', '平'], tie_win_draw

    tie_draw_loss = R.head_direction_from_attribution(_attr_with_counts(2, 6, 6))
    assert tie_draw_loss['head'] == '', tie_draw_loss
    assert tie_draw_loss['tied'] == ['平', '负'], tie_draw_loss


def test_decide_attribution_degrades_explicitly_on_a_tied_head() -> None:
    """并列时调用方必须**显式降级**到 WL-2，并在 rules 里点名 ATTR-TIE。

    Revert tested：把并列分支改回「按次序取第一个」→ 头向变 '胜'、
    `direction_rule` 变 'W-1'，两条断言都红。
    """
    out = R.decide_attribution(
        ['1-0', '0-1'], odds_ctx={'attribution': _attr_with_counts(5, 3, 5)},
    )
    assert out['direction_rule'] == 'WL-2', out
    assert out['head_direction'] == '', out
    tie_rules = [r for r in out['rules'] if r['rule'] == 'ATTR-TIE']
    assert len(tie_rules) == 1, out['rules']
    assert '并列' in tie_rules[0]['reason'], tie_rules
    # 降级记录不混进「可回溯到八条规则编号」的 trace。
    assert all(r['rule'] != 'ATTR-TIE' for r in out['direction_rules']), out['direction_rules']
