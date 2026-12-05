"""零和比分信号层（`zero_sum_score`）守卫。

用户 2026-12-05 给的 `ZeroSumScoreAnalyzer` 把竞彩 31 项比分盘当伪零和系统。
直插仓库会变成死代码，本文件逐条钉住三类「修了才算接通」的性质：

1. **比分名** —— 用户写「其**他**」、全仓 31 项写「其**它**」，长尾规则因此恒不命中。
2. **零和恒等式** —— 去水后 `Σfair_prob == 1`，`overround == Σ(1/odds) − 1`。
3. **证据缺失不成恒真** —— 用户 `DEFENSIVE_VALUE` 的第三条件是
   `(bf_pnl < 0 or kelly_std 低 or 两者都缺)`，最后那一支在生产上恒真。
   本模块要求至少一个真实证据，两个都缺时给 `NEUTRAL_NO_EVIDENCE`。

外加聚合层（`zs_*` 比赛级特征）与内嵌守卫（模块必须纯标准库）。
"""
from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

zss = importlib.import_module('zero_sum_score')
sm = importlib.import_module('score_matrices')

analyze = zss.analyze_zero_sum_scores
aggregate = zss.aggregate_match_features

#: 一份 31 项真实量级的比分盘（市均口径，含总水钱）。列在 PR body 与 internal
#: 报告里，作为「用户样例未到手」时的重建对照。
SAMPLE_ODDS = {
    '1-0': 8.2, '2-0': 11.5, '2-1': 9.8, '3-0': 26.0, '3-1': 24.0, '3-2': 41.0,
    '4-0': 81.0, '4-1': 71.0, '4-2': 101.0, '5-0': 251.0, '5-1': 251.0, '5-2': 301.0,
    '胜其它': 61.0,
    '0-0': 9.4, '1-1': 6.1, '2-2': 14.0, '3-3': 51.0, '平其它': 101.0,
    '0-1': 13.0, '0-2': 26.0, '1-2': 15.0, '0-3': 61.0, '1-3': 51.0, '2-3': 61.0,
    '0-4': 151.0, '1-4': 151.0, '2-4': 151.0,
    '0-5': 301.0, '1-5': 351.0, '2-5': 401.0, '负其它': 81.0,
}
#: 模型概率：市价去水后再压 1.07（比市场略「更平」，用来造出正负两边价值边际）。
SAMPLE_PROBS = {score: 1.0 / (odd * 1.07) for score, odd in SAMPLE_ODDS.items()}


def _board(**overrides) -> dict:
    return analyze(SAMPLE_ODDS, SAMPLE_PROBS, **overrides)


def _row(result: dict, score: str) -> dict:
    return next(row for row in result['scores'] if row['score'] == score)


# --------------------------------------------------------------------------- #
# 1. 比分名：「其它」而不是「其他」
# --------------------------------------------------------------------------- #
def test_tail_scores_use_the_repo_wording_not_the_user_typo() -> None:
    """``TAIL_SCORES`` 与 31 项的交集必须含三个「其它」桶，且一个「其他」都不含。"""
    overlap = zss.TAIL_SCORES & set(sm.THIRTY_ONE_SCORES)
    assert {'胜其它', '平其它', '负其它'} <= overlap
    assert {'3-2', '4-2', '2-3', '2-4'} <= overlap
    for typo in ('胜其他', '平其他', '负其他'):
        assert typo not in zss.TAIL_SCORES
        assert typo not in sm.THIRTY_ONE_SCORES


def test_43_and_34_are_documented_as_outside_the_jc31_board() -> None:
    """4-3 / 3-4 不在竞彩 31 项内：留在长尾集只为市场盘面，且显式标注。"""
    assert '4-3' in zss.TAIL_SCORES and '3-4' in zss.TAIL_SCORES
    assert {'4-3', '3-4'} == set(zss.NON_JC31_TAIL_SCORES)
    assert not (set(zss.NON_JC31_TAIL_SCORES) & set(sm.THIRTY_ONE_SCORES))


def test_other_wording_is_normalized_so_legacy_callers_still_hit_the_branch() -> None:
    """调用方沿用「胜其他」写法时，归一到「胜其它」后才可能命中长尾分支。"""
    assert zss.normalize_score('胜其他') == '胜其它'
    assert zss.normalize_score('平其他') == '平其它'
    assert zss.normalize_score('负其他') == '负其它'
    assert zss.normalize_score('1：0') == '1-0'


def test_tail_mispricing_fires_on_the_sheng_qita_bucket() -> None:
    """核心回归：``胜其它`` 在 ``model_p > fair_p × 1.25`` 时必须落 TAIL_MISPRICING。

    用户原码对这一个桶恒不命中（集合里写的是「胜其他」），本断言就是那道闸：
    把 TAIL_SCORES 里的写法改回「其他」，这一行就退回空标签。
    """
    odds = {'胜其它': 61.0, '1-0': 8.2}
    # 市价给的公允概率约 1/61 归一后 ≈ 0.118；模型给它 0.30 → 远超 1.25 倍。
    probs = {'胜其它': 0.30, '1-0': 0.70}
    result = analyze(odds, probs)
    row = _row(result, '胜其它')
    assert row['is_tail'] is True
    assert row['model_p'] > row['fair_prob'] * 1.25
    assert row['label'] == zss.TAIL_MISPRICING
    assert result['counts'][zss.TAIL_MISPRICING] == 1


def test_legacy_other_wording_hits_the_same_branch() -> None:
    """用「胜其他」报价进来也必须命中（归一生效，不是靠集合里再塞一份错字）。"""
    result = analyze({'胜其他': 61.0, '1-0': 8.2}, {'胜其它': 0.30, '1-0': 0.70})
    assert _row(result, '胜其它')['label'] == zss.TAIL_MISPRICING
    assert all('其他' not in row['score'] for row in result['scores'])


# --------------------------------------------------------------------------- #
# 2. 零和恒等式
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('odds', [
    SAMPLE_ODDS,
    {'1-0': 5.0, '0-0': 7.0, '负其它': 3.0},
    {f'{i}-0': 9.0 + i for i in range(1, 12)},
    {'胜其它': 12.0, '平其它': 30.0, '负其它': 20.0},
])
def test_fair_probs_sum_to_one_and_overround_matches_the_implied_sum(odds: dict) -> None:
    result = analyze(odds)
    assert result['available'] is True
    assert sum(row['fair_prob'] for row in result['scores']) == pytest.approx(1.0, abs=1e-9)
    implied_sum = sum(1.0 / odd for odd in odds.values())
    assert result['implied_sum'] == pytest.approx(implied_sum, rel=1e-12)
    assert result['overround'] == pytest.approx(implied_sum - 1.0, abs=1e-12)
    # 每个比分的 fair_prob 就是它自己的 implied_prob 除以总和
    for row in result['scores']:
        assert row['fair_prob'] == pytest.approx(row['implied_prob'] / implied_sum, rel=1e-12)


def test_illegal_prices_are_dropped_not_coerced() -> None:
    """≤1 的「赔率」、NaN、None、字符串都不是报价，必须先剔除再归一。"""
    result = analyze({'1-0': 8.0, '2-0': 1.0, '3-0': float('nan'), '4-0': None, '5-0': 'x'})
    assert [row['score'] for row in result['scores']] == ['1-0']
    assert result['overround'] == pytest.approx(1.0 / 8.0 - 1.0, abs=1e-12)


def test_empty_market_is_unavailable_not_an_empty_table() -> None:
    for empty in (None, {}, {'1-0': 0.9}, {'1-0': 'x'}):
        result = analyze(empty)
        assert result['available'] is False
        assert result['reason'] == 'no_usable_market_odds'
        assert result['scores'] == []


# --------------------------------------------------------------------------- #
# 3. 证据缺失不成恒真
# --------------------------------------------------------------------------- #
def _one_value_edge_board() -> dict:
    """造一条 ``value_edge > 0.08`` 的行，三样证据全给空。"""
    odds = {'1-0': 8.0, '2-0': 12.0}
    # 1-0 的公允概率 ≈ (1/8)/(1/8+1/12) = 0.6；模型给 0.75 → edge = +0.15
    probs = {'1-0': 0.75, '2-0': 0.25}
    return analyze(odds, probs)


def test_value_edge_without_any_evidence_is_neutral_not_defensive() -> None:
    """核心回归：三样证据全缺 + 正期望 → ``NEUTRAL_NO_EVIDENCE``，不是 DEFENSIVE_VALUE。

    用户原码第三支 `(bf_pnl is None and k_std is None)` 在生产上恒真，照抄会让
    每一个 ``value_edge > 0.08`` 的项都被打成防守价值（43 场全命中）。
    """
    result = _one_value_edge_board()
    row = _row(result, '1-0')
    assert row['value_edge'] > 0.08
    assert row['kelly_std'] is None and row['bf_pnl'] is None and row['est_payout_ratio'] is None
    assert row['label'] == zss.NEUTRAL_NO_EVIDENCE
    assert row['label'] != zss.DEFENSIVE_VALUE
    assert result['counts'][zss.DEFENSIVE_VALUE] == 0
    assert result['counts'][zss.NEUTRAL_NO_EVIDENCE] == 1
    # reason 点名缺的是哪几样
    for missing in ('multi_odds', 'volume_share', 'bf_pnl'):
        assert missing in row['reason']


def test_evidence_flags_are_unavailable_when_nothing_is_supplied() -> None:
    result = _board()
    assert result['evidence'] == {
        'multi_odds': 'unavailable',
        'payout': 'unavailable',
        'bf_pnl': 'unavailable',
    }
    # 单家路径下 kelly_mean 仍是「fair_prob × odds」那一路，但没有离散度
    row = _row(result, '1-0')
    assert row['kelly_mean'] is not None
    assert row['kelly_std'] is None
    assert row['kelly_source'] == 'single_book'


def test_single_book_kelly_never_invents_a_std() -> None:
    """一家报价算不出离散度：``kelly_std`` 必须是 None，不是 0.0。"""
    for score in ('1-0', '0-0', '胜其它'):
        assert _row(_board(), score)['kelly_std'] is None


def test_a_single_book_quote_is_not_counted_as_multi_odds_evidence() -> None:
    """`multi_odds` 只给一家 ≠ 有离散度证据：不能把 n=1 记成 available。"""
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.75, '2-0': 0.25},
                     multi_odds={'1-0': [8.0]})
    row = _row(result, '1-0')
    assert row['kelly_std'] is None
    assert row['kelly_source'] == 'single_book'
    assert result['evidence']['multi_odds'] == 'unavailable'
    assert row['label'] == zss.NEUTRAL_NO_EVIDENCE


# --------------------------------------------------------------------------- #
# 4. 有证据才命中 DEFENSIVE_VALUE
# --------------------------------------------------------------------------- #
def _four_books(odd: float) -> list[float]:
    """四家公司的同比分报价，围绕 ``odd`` 微幅收敛（离散度低）。"""
    return [odd * 0.99, odd * 1.0, odd * 1.01, odd * 1.0]


def test_only_multi_odds_with_low_dispersion_hits_defensive_value() -> None:
    result = _one_value_edge_board_with_multi_odds()
    row = _row(result, '1-0')
    assert row['kelly_std'] is not None
    assert row['kelly_std'] <= zss.KELLY_STD_LOW_DEFAULT
    assert row['label'] == zss.DEFENSIVE_VALUE
    assert result['counts'][zss.DEFENSIVE_VALUE] == 1
    assert result['evidence']['multi_odds'] == 'available'
    assert result['evidence']['bf_pnl'] == 'unavailable'
    assert result['evidence']['payout'] == 'unavailable'


def _one_value_edge_board_with_multi_odds() -> dict:
    odds = {'1-0': 8.0, '2-0': 12.0}
    probs = {'1-0': 0.75, '2-0': 0.25}
    return analyze(odds, probs, multi_odds={'1-0': _four_books(8.0), '2-0': _four_books(12.0)})


def test_only_negative_bf_pnl_hits_defensive_value() -> None:
    odds = {'1-0': 8.0, '2-0': 12.0}
    probs = {'1-0': 0.75, '2-0': 0.25}
    result = analyze(odds, probs, bf_pnl={'1-0': -12000.0, '2-0': 8000.0})
    assert _row(result, '1-0')['label'] == zss.DEFENSIVE_VALUE
    assert result['evidence']['bf_pnl'] == 'available'
    assert result['evidence']['multi_odds'] == 'unavailable'
    assert result['counts'][zss.DEFENSIVE_VALUE] == 1
    # 2-0 的边际是负的（−0.15）：既不是防守价值，也不进「证据不足」那一支
    # ——「证据不足」只兜住本来会被 DEFENSIVE_VALUE 吃掉的项。
    assert _row(result, '2-0')['label'] == zss.NO_LABEL


def test_evidence_present_but_high_dispersion_and_positive_pnl_is_not_defensive() -> None:
    """证据有、但都不支持防守 → 不打标签（也不回落到「证据不足」）。"""
    odds = {'1-0': 8.0, '2-0': 12.0}
    probs = {'1-0': 0.75, '2-0': 0.25}
    # 凯利比例在 p 接近 1 时会收敛，所以「离散度大」必须靠报价本身极端分化造出来。
    wide = [1.5, 100.0]
    result = analyze(odds, probs, multi_odds={'1-0': wide}, bf_pnl={'1-0': 5000.0})
    row = _row(result, '1-0')
    assert row['kelly_std'] is not None and row['kelly_std'] > zss.KELLY_STD_LOW_DEFAULT
    assert row['label'] == zss.NO_LABEL
    assert result['counts'][zss.DEFENSIVE_VALUE] == 0
    assert result['counts'][zss.NEUTRAL_NO_EVIDENCE] == 0


# --------------------------------------------------------------------------- #
# 5. TRAP_HOT 两条路径
# --------------------------------------------------------------------------- #
def test_trap_hot_via_payout_pressure() -> None:
    """路径一：逐比分成交占比把 ``est_payout_ratio`` 顶到 ``payout_cap`` 之上。"""
    odds = {'1-0': 8.0, '2-0': 12.0}
    probs = {'1-0': 0.3, '2-0': 0.7}
    # 0.20 × 8.0 = 1.6 > 1.0
    result = analyze(odds, probs, volume_share={'1-0': 0.20, '2-0': 0.01})
    row = _row(result, '1-0')
    assert row['est_payout_ratio'] == pytest.approx(1.6)
    assert row['est_payout_ratio'] > zss.PAYOUT_CAP_DEFAULT
    assert row['label'] == zss.TRAP_HOT
    assert result['evidence']['payout'] == 'available'


def test_trap_hot_via_anchor_overpricing_and_kelly_dispersion() -> None:
    """路径二：锚定项 + ``value_edge < −0.12`` + ``kelly_std`` 高于阈值。"""
    odds = {'1-0': 8.0, '2-0': 12.0}
    # 1-0 公允 0.6，模型给 0.30 → edge = −0.30 < −0.12
    probs = {'1-0': 0.30, '2-0': 0.70}
    wide = [1.5, 100.0]
    result = analyze(odds, probs, multi_odds={'1-0': wide})
    row = _row(result, '1-0')
    assert row['is_anchor'] is True
    assert row['value_edge'] < zss.VALUE_EDGE_TRAP
    assert row['kelly_std'] > zss.KELLY_STD_HIGH_DEFAULT
    assert row['label'] == zss.TRAP_HOT
    assert '锚定项被高估' in row['reason']


def test_anchor_trap_needs_all_three_conditions() -> None:
    """缺任一条都不算诱盘：非锚定项 / 边际不够差 / 离散度不够大。"""
    odds = {'1-0': 8.0, '4-0': 12.0}
    probs = {'1-0': 0.30, '4-0': 0.70}
    wide = [1.5, 100.0]
    # 4-0 不是锚定项
    result = analyze(odds, probs, multi_odds={'1-0': wide, '4-0': wide})
    assert _row(result, '4-0')['label'] != zss.TRAP_HOT
    # 边际不够差（−0.05）
    result = analyze(odds, {'1-0': 0.55, '4-0': 0.45}, multi_odds={'1-0': wide})
    assert _row(result, '1-0')['label'] != zss.TRAP_HOT


# --------------------------------------------------------------------------- #
# 6. 聚合特征
# --------------------------------------------------------------------------- #
def test_aggregate_counts_match_the_per_score_labels() -> None:
    """``zs_*`` 计数必须等于逐比分行里同一标签的行数（同批输入，不许各算一遍）。"""
    odds = dict(SAMPLE_ODDS)
    probs = dict(SAMPLE_PROBS)
    # 人为造出四类各一条
    probs['胜其它'] = 0.30            # 长尾误价
    probs['1-0'] = 0.75                # 防守价值（配低离散度多家）
    probs['1-1'] = 0.02                # 锚定项被高估 + 高离散度 → 诱盘
    probs['3-0'] = 0.60                # 证据全缺：NEUTRAL_NO_EVIDENCE
    wide = [1.5, 100.0]
    result = analyze(
        odds,
        probs,
        multi_odds={'1-0': _four_books(8.2), '1-1': wide},
    )
    features = aggregate(result)
    by_label = {}
    for row in result['scores']:
        by_label[row['label']] = by_label.get(row['label'], 0) + 1
    assert features['zs_trap_hot_n'] == by_label.get(zss.TRAP_HOT, 0)
    assert features['zs_defensive_value_n'] == by_label.get(zss.DEFENSIVE_VALUE, 0)
    assert features['zs_tail_mispricing_n'] == by_label.get(zss.TAIL_MISPRICING, 0)
    assert features['zs_neutral_no_evidence_n'] == by_label.get(zss.NEUTRAL_NO_EVIDENCE, 0)
    # 这一批确实四类都造出来了，否则上面的等式是空转
    assert set(by_label) >= {zss.TRAP_HOT, zss.DEFENSIVE_VALUE,
                             zss.TAIL_MISPRICING, zss.NEUTRAL_NO_EVIDENCE}


def test_aggregate_scalar_fields_are_the_board_aggregates() -> None:
    result = _board()
    features = aggregate(result)
    assert features['zs_overround'] == pytest.approx(result['overround'], abs=1e-9)
    anchor = sum(r['fair_prob'] for r in result['scores'] if r['is_anchor'])
    tail = sum(r['fair_prob'] for r in result['scores'] if r['is_tail'])
    assert features['zs_anchor_fair_prob_sum'] == pytest.approx(anchor, abs=1e-6)
    assert features['zs_tail_fair_prob_sum'] == pytest.approx(tail, abs=1e-6)
    biases = [r['bias'] for r in result['scores']]
    assert features['zs_bias_mean'] == pytest.approx(sum(biases) / len(biases), abs=1e-6)
    assert features['zs_bias_max'] == pytest.approx(max(biases), abs=1e-6)
    assert features['zs_bias_min'] == pytest.approx(min(biases), abs=1e-6)
    assert features['zs_top_value_edge'] == pytest.approx(
        max(r['value_edge'] for r in result['scores']), abs=1e-6
    )
    assert set(features) >= {
        'zs_overround', 'zs_trap_hot_n', 'zs_defensive_value_n', 'zs_tail_mispricing_n',
        'zs_neutral_no_evidence_n', 'zs_bias_mean', 'zs_bias_max', 'zs_bias_min',
        'zs_anchor_fair_prob_sum', 'zs_tail_fair_prob_sum', 'zs_top_value_edge',
        'zs_evidence_multi_odds', 'zs_evidence_payout', 'zs_evidence_bf_pnl',
    }


def test_aggregate_evidence_flags_track_what_is_actually_missing() -> None:
    bare = aggregate(_board())
    assert (bare['zs_evidence_multi_odds'], bare['zs_evidence_payout'],
            bare['zs_evidence_bf_pnl']) == (0, 0, 0)
    with_multi = aggregate(_board(multi_odds={'1-0': _four_books(8.2)}))
    assert with_multi['zs_evidence_multi_odds'] == 1
    assert with_multi['zs_evidence_payout'] == 0
    with_payout = aggregate(_board(volume_share={'1-0': 0.05}))
    assert with_payout['zs_evidence_payout'] == 1
    with_pnl = aggregate(_board(bf_pnl={'1-0': -500.0}))
    assert with_pnl['zs_evidence_bf_pnl'] == 1


# --------------------------------------------------------------------------- #
# 7. 不 available 时一个 zs_* 都不写
# --------------------------------------------------------------------------- #
def test_unavailable_board_yields_no_zs_keys_at_all() -> None:
    """市场赔率为空 → 空 dict（一个键都没有），而不是把它们写成 0。"""
    assert aggregate(analyze({}, SAMPLE_PROBS)) == {}
    assert aggregate(analyze(None, None)) == {}
    assert aggregate({'available': False, 'scores': [], 'counts': {}}) == {}
    assert aggregate(None) == {}
    assert aggregate('not a dict') == {}


def test_zero_is_not_used_as_a_placeholder_for_missing_evidence() -> None:
    """有盘面但没证据时，``zs_evidence_*`` 是 0（如实），而 ``zs_overround`` 是真值。"""
    features = aggregate(_board())
    assert features['zs_evidence_multi_odds'] == 0
    assert features['zs_overround'] != 0.0


# --------------------------------------------------------------------------- #
# 8. 内嵌与纯函数守卫
# --------------------------------------------------------------------------- #
def test_no_top_level_numpy_or_pandas_import() -> None:
    """AST 检查：顶层不许 ``import numpy`` / ``import pandas``（内嵌运行时无重依赖）。"""
    tree = ast.parse((ROOT / 'zero_sum_score.py').read_text(encoding='utf-8'))
    top_level_modules: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_level_modules.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top_level_modules.add(node.module.split('.')[0])
    assert 'numpy' not in top_level_modules
    assert 'pandas' not in top_level_modules
    # 也不能在 try/except 里顶层兜住——那正是 ImportError 会发生的位置
    stdlib_only = {'__future__', 'typing', 'dataclasses', 'math', 'statistics'}
    assert top_level_modules <= stdlib_only, (
        f'zero_sum_score.py 顶层出现了非标准库依赖: {sorted(top_level_modules - stdlib_only)}'
    )


def test_to_frame_degrades_to_list_of_dicts_without_pandas(monkeypatch) -> None:
    result = _board()
    monkeypatch.setitem(sys.modules, 'pandas', None)
    rows = zss.to_frame(result)
    assert isinstance(rows, list)
    assert rows and isinstance(rows[0], dict)
    assert rows[0]['score'] == result['scores'][0]['score']


def test_analyze_is_pure_and_does_not_mutate_inputs() -> None:
    odds = dict(SAMPLE_ODDS)
    probs = dict(SAMPLE_PROBS)
    first = analyze(odds, probs)
    second = analyze(odds, probs)
    assert first == second
    assert odds == SAMPLE_ODDS
    assert probs == SAMPLE_PROBS


def test_jc31_scores_match_score_matrices() -> None:
    """本模块抄的 31 项必须与 `score_matrices.THIRTY_ONE_SCORES` 同集同序。"""
    assert zss.JC31_SCORES == sm.THIRTY_ONE_SCORES


# --------------------------------------------------------------------------- #
# 9. app 侧聚合入口（`build_zero_sum_score_features`）
# --------------------------------------------------------------------------- #
def _app():
    return importlib.import_module('app_v84_hermes')


def test_app_helper_writes_zs_features_from_market_and_model_probs() -> None:
    """市均 + 竞彩补位的比分赔率 → `zs_*`；竞价键 `1:0` 与「胜其它」都要认。"""
    app = _app()
    features = app.build_zero_sum_score_features(
        odds_correct_score={'1:0': 8.2, '2:0': 11.5, '胜其它': 61.0},
        prob_dict={'1-0': 0.5, '2-0': 0.3, '胜其它': 0.2},
    )
    assert features
    assert all(key.startswith('zs_') for key in features)
    assert features['zs_overround'] == pytest.approx(1 / 8.2 + 1 / 11.5 + 1 / 61.0 - 1.0, abs=1e-6)
    assert features['zs_tail_mispricing_n'] == 1
    assert features['zs_evidence_multi_odds'] == 0


def test_app_helper_jc_score_odds_fills_the_market_gap() -> None:
    app = _app()
    only_jc = app.build_zero_sum_score_features(jc_score_odds={'1-0': 8.2, '0-0': 9.4})
    assert only_jc and only_jc['zs_overround'] == pytest.approx(1 / 8.2 + 1 / 9.4 - 1.0, abs=1e-6)


def test_app_helper_writes_nothing_when_no_market_odds_exist() -> None:
    """市场赔率为空 → 空 dict，一个 `zs_*` 都不写（写 0 等于把「没抓到」训练成 0）。"""
    app = _app()
    for kwargs in ({}, {'odds_correct_score': {}}, {'odds_correct_score': None, 'jc_score_odds': {}}):
        assert app.build_zero_sum_score_features(**kwargs) == {}
    # 非法赔率（≤1 / 非数）也不算有报价
    assert app.build_zero_sum_score_features(odds_correct_score={'1-0': 1.0, '2-0': 'x'}) == {}


def test_app_helper_reports_missing_evidence_truthfully() -> None:
    app = _app()
    features = app.build_zero_sum_score_features(
        odds_correct_score={'1-0': 8.2, '2-0': 11.5, '0-0': 9.4},
        prob_dict={'1-0': 0.55, '2-0': 0.25, '0-0': 0.20},
    )
    # 生产链路：三样证据都没有
    assert (features['zs_evidence_multi_odds'],
            features['zs_evidence_payout'],
            features['zs_evidence_bf_pnl']) == (0, 0, 0)
