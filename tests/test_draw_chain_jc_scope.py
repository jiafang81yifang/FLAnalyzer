"""平局链只谈竞彩 31 项里的平局（0-0/1-1/2-2/3-3）。

缺陷现场（43 场日志）：

    🧊 [平局阻吓·TG主检测] 平局阻吓识别：4-4被机构强力阻吓（弱阻吓，命中1项核心特征），
       为具备真实防范价值的目标平局；诱饵平局=0-0。

`4-4` 不在竞彩 31 项里——竞彩比分盘的平局只有 0-0/1-1/2-2/3-3，4-4 及以上统一归
「平其它」。同一份报告里的矩阵只列 31 项，读者无从对照这句话。

根因是**两个名字近似、基数不同的池**被混读：

    _gemini_pool15_enriched  15 项（DPS 过滤后）
    _pool15_enriched         31 项 = ranked_scores[:31]，来自完整 Dixon-Coles 矩阵

`detect_draw_deterrence` 的 TG 主检测调用点传的是后者。它按概率取前 31 项，而概率
排序**不是**竞彩 31 项：λh=2.2/λa=2.0 这种高进球期望场次里，4-4 的真实泊松概率能
排进前 31（本文件第一个用例就用真泊松前 31 项复现），所以缺陷只在高进球局暴露。

本文件钉住三件事：

  1. 收平局节点的判据是 `score_matrices.THIRTY_ONE_SCORES` 里的平局，不是「池里出现过」；
  2. 被剔掉的项如实记进 `excluded_non_jc`，并在 summary / report_lines 里写出来，
     不静默吞掉；
  3. 正常场次（池里只有四个竞彩平局）不许因此多出任何噪音台词。
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault('BLADE_HEADLESS', '1')
os.environ.setdefault('OKOOO_ROUTE', 'direct')

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
score_matrices = importlib.import_module('score_matrices')

#: 竞彩 31 项里的平局格。与 THIRTY_ONE_SCORES 同源，不在这里另写字面量以外的口径。
JC_DRAWS = ['0-0', '1-1', '2-2', '3-3']
PHRASE = '剔除非竞彩项'

#: detect_draw_deterrence 的既有返回键。下游 apply_draw_deterrence_flags 与 TG 渲染
#: 都读这些键，新增 excluded_non_jc 只能是**加**键，不能改名或删键。
LEGACY_KEYS = {
    'available', 'chain', 'chain_detail', 'deterrence_targets', 'decoy_draws',
    'decay_analysis', 'distortion_steps', 'cross_pairs', 'cross_features',
    'report_lines', 'summary',
}


def _poisson_matrix_top(lam_h: float, lam_a: float, limit: int = 31) -> list[str]:
    """完整 Dixon-Coles 网格（0-0 到 6-6）按概率降序取前 limit 项。

    这就是 `_pool15_enriched` 的真实来源形状：`ranked_scores[:31]`。
    """
    from scipy.stats import poisson

    grid = []
    for h in range(7):
        for a in range(7):
            grid.append((poisson.pmf(h, lam_h) * poisson.pmf(a, lam_a), f'{h}-{a}'))
    grid.sort(key=lambda x: (-x[0], x[1]))
    return [sc for _p, sc in grid[:limit]]


def _pool_from_scores(scores: list[str], probs: dict[str, float] | None = None) -> list[dict]:
    """按概率造一份 enriched 池（百分点刻度），理论/市场/IBI 都用确定值。"""
    pool = []
    for idx, sc in enumerate(scores):
        theory = (probs or {}).get(sc, max(0.4, 9.0 - idx * 0.25)) * 100.0
        # 平局档给一点可判定的形态：1-1 被压、0-0 被放任，其余贴平。
        if sc == '1-1':
            market, ibi = theory * 0.55, 0.20
        elif sc == '0-0':
            market, ibi = theory * 1.10, 1.90
        elif sc == '4-4':
            market, ibi = theory * 0.20, 0.10
        else:
            market, ibi = theory * 0.95, 1.20
        pool.append({
            'score': sc,
            'theory': theory,
            'market': market,
            'ibi': ibi,
            'delta': market - theory,
        })
    return pool


def test_high_goal_poisson_top31_really_contains_a_non_jc_draw() -> None:
    """λh=2.2/λa=2.0 的概率前 31 项里确实有 4-4——缺陷的入口就这么来的。

    这条是前置事实，不是断言行为：如果哪天排序变了导致 4-4 进不来，下面几个用例
    会变成「空转的绿」，这条会先红，提醒换一个高进球 λ 复现。
    """
    top31 = _poisson_matrix_top(2.2, 2.0)
    assert len(top31) == 31
    assert '4-4' in top31
    assert '4-4' not in score_matrices.THIRTY_ONE_SCORES


def test_non_jc_draws_are_kept_out_of_the_chain_and_named() -> None:
    """真泊松前 31 项做池：链只剩四个竞彩平局，4-4 记进 excluded_non_jc。"""
    top31 = _poisson_matrix_top(2.2, 2.0)
    result = app.detect_draw_deterrence(_pool_from_scores(top31))

    assert result['available'] is True
    assert result['chain'] == JC_DRAWS
    assert '4-4' in result['excluded_non_jc']
    assert PHRASE in result['summary']
    assert any(PHRASE in line for line in result['report_lines'])


def test_chain_is_a_goal_sorted_subset_of_the_jc_draws() -> None:
    """池里塞 4-4、5-5，chain 必须是 JC_DRAWS 的子集且按进球数升序，一个非竞彩项都不剩。"""
    pool = _pool_from_scores([*JC_DRAWS, '4-4', '5-5'])
    result = app.detect_draw_deterrence(pool)

    assert result['chain'] == JC_DRAWS
    assert set(result['chain']) <= set(JC_DRAWS)
    assert result['chain'] == sorted(result['chain'], key=lambda sc: int(sc.split('-')[0]))
    assert '4-4' in result['excluded_non_jc']
    assert '5-5' in result['excluded_non_jc']


def test_deterrence_targets_never_name_a_non_jc_score() -> None:
    """阻吓目标、诱饵、明细、交叉配对里都不许出现非竞彩比分。

    构造里 4-4 的形态（理论 5% 上下、市场压到两成、IBI 0.1）本来会命中特征1+特征2，
    过滤前它一定会进 deterrence_targets——这条是缺陷本体的断言。
    """
    pool = _pool_from_scores([*JC_DRAWS, '4-4', '5-5'])
    result = app.detect_draw_deterrence(pool)

    allowed = set(JC_DRAWS)
    assert {t['score'] for t in result['deterrence_targets']} <= allowed
    assert {d['score'] for d in result['decoy_draws']} <= allowed
    assert {d['score'] for d in result['chain_detail']} <= allowed
    for pair in result['cross_pairs']:
        assert set(pair['pair']) <= allowed
    for step in result['decay_analysis']:
        assert step['from'] in allowed and step['to'] in allowed


def test_cross_pairs_pair_the_two_ends_of_a_four_node_jc_chain() -> None:
    """交叉配对用过滤后的 chain 取两端：0-0×3-3 与 1-1×2-2，不再是 0-0×4-4。"""
    result = app.detect_draw_deterrence(_pool_from_scores([*JC_DRAWS, '4-4']))

    pairs = [tuple(p['pair']) for p in result['cross_pairs']]
    assert pairs == [('0-0', '3-3'), ('1-1', '2-2')]


def test_a_normal_match_gets_no_extra_noise() -> None:
    """回归：池里只有四个竞彩平局时，excluded_non_jc 必须是空表，summary 不许加那句话。"""
    result = app.detect_draw_deterrence(_pool_from_scores(JC_DRAWS))

    assert result['available'] is True
    assert result['excluded_non_jc'] == []
    assert PHRASE not in result['summary']
    assert not any(PHRASE in line for line in result['report_lines'])
    assert '剔除非竞彩项' not in result['summary']


def test_non_draw_scores_are_not_reported_as_excluded_draws() -> None:
    """`胜其它`/`1-0` 这种非平局项不是「被剔除的平局」，不许混进 excluded_non_jc。"""
    pool = _pool_from_scores([*JC_DRAWS, '1-0', '2-0', '胜其它', '平其它'])
    result = app.detect_draw_deterrence(pool)

    assert result['excluded_non_jc'] == []
    assert result['chain'] == JC_DRAWS


def test_legacy_return_keys_survive() -> None:
    """返回值仍含原有全部键，下游 apply_draw_deterrence_flags 与 TG 渲染不被破坏。"""
    result = app.detect_draw_deterrence(_pool_from_scores([*JC_DRAWS, '4-4']))
    assert LEGACY_KEYS <= set(result)
    assert 'excluded_non_jc' in result

    # 空池 / 单节点池走早退分支，键也必须齐（下游不看 available 就先 .get 键）。
    for empty in (None, [], _pool_from_scores(['0-0'])):
        early = app.detect_draw_deterrence(empty)
        assert LEGACY_KEYS <= set(early)
        assert early['excluded_non_jc'] == []
        assert early['available'] is False


def test_apply_flags_marks_only_jc_draws() -> None:
    """标记注入器只给竞彩平局打标；4-4 的 31 项记录上不许出现阻吓标记。"""
    result = app.detect_draw_deterrence(_pool_from_scores([*JC_DRAWS, '4-4']))
    records = [{'score': sc, 'option': sc} for sc in [*JC_DRAWS, '4-4', '1-0']]

    app.apply_draw_deterrence_flags(records, result)

    marked = {r['score'] for r in records if r.get('draw_deterrence')}
    assert marked <= set(JC_DRAWS)
    assert '4-4' not in marked


def test_jc_draw_scope_comes_from_the_31_score_table() -> None:
    """口径来源是 score_matrices.THIRTY_ONE_SCORES，不是本函数私设的字面量。"""
    assert list(app.draw_chain_jc_scores()) == JC_DRAWS
    assert set(JC_DRAWS) <= set(score_matrices.THIRTY_ONE_SCORES)


@pytest.mark.parametrize('score', ['4-4', '5-5', '6-6'])
def test_each_extra_high_draw_is_named_in_the_summary(score: str) -> None:
    result = app.detect_draw_deterrence(_pool_from_scores([*JC_DRAWS, score]))
    assert result['excluded_non_jc'] == [score]
    assert f'{PHRASE} {score}' in result['summary']
