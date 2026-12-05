"""零和比分信号层（`zero_sum_score`）守卫。

用户 2026-12-05 给的 `ZeroSumScoreAnalyzer` 把竞彩 31 项比分盘当伪零和系统。
本文件钉两件事：

1. **公式逐位照抄用户原文**——`value_edge = model_p*odds−1`、`bias` 三项、
   `kelly = ref_prob*odds`、`payout_cap=0.96`、`high_dispersion=0.08`、
   低离散度 `= high*0.5`、`TRAP_HOT` 第二条带 `score in ANCHOR_SCORES`；
2. **只做三处必要修正**——比分名「其他→其它」、证据缺失不成恒真、
   逐比分资金无来源时如实标缺。用 `_user_reference` 逐位对比，
   差异只能出现在后两处。

第一轮实现曾把公式改成 `model_p − fair_prob`、`bias` 两项、凯利比例、阈值
1.0/0.15/0.05 —— 那不是「融入」而是重写，本文件的逐位对比就是防止它再发生。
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

# --------------------------------------------------------------------------- #
# 用户原始样例（2026-12-05 用户消息逐字照抄，五项、三样证据齐全）
# --------------------------------------------------------------------------- #
#: 用户原文的 ``sample_scores``，一行不改。
USER_SAMPLE_SCORES = [
    {"score": "1-0", "odds": 6.2, "multi_odds": [6.0, 6.3, 6.1, 6.5], "volume_share": 0.17, "bf_pnl": 4500},
    {"score": "2-0", "odds": 6.8, "multi_odds": [6.5, 7.2, 6.4, 7.3], "volume_share": 0.16, "bf_pnl": 8200},
    {"score": "1-1", "odds": 6.5, "multi_odds": [6.4, 6.5, 6.6, 6.5], "volume_share": 0.11, "bf_pnl": -9500},
    {"score": "0-1", "odds": 11.5, "multi_odds": [11.0, 11.5, 11.2, 11.4], "volume_share": 0.05, "bf_pnl": -6200},
    {"score": "2-1", "odds": 8.5, "multi_odds": [8.2, 8.8, 8.4, 8.6], "volume_share": 0.12, "bf_pnl": 2100},
]
#: 用户原文的 ``pred_probs``，一行不改。
USER_PRED_PROBS = {"1-0": 0.14, "2-0": 0.11, "1-1": 0.17, "0-1": 0.10, "2-1": 0.10}

#: 拆成模块入参（用户原文是「一个比分一条记录」，模块按比分索引）。
SAMPLE_ODDS = {row['score']: row['odds'] for row in USER_SAMPLE_SCORES}
SAMPLE_PROBS = dict(USER_PRED_PROBS)
SAMPLE_MULTI_ODDS = {row['score']: list(row['multi_odds']) for row in USER_SAMPLE_SCORES}
SAMPLE_VOLUME_SHARE = {row['score']: row['volume_share'] for row in USER_SAMPLE_SCORES}
SAMPLE_BF_PNL = {row['score']: row['bf_pnl'] for row in USER_SAMPLE_SCORES}


def _user_sample(*, with_multi=True, with_volume=True, with_pnl=True) -> dict:
    """用用户原文那五项跑一遍，可按证据逐项开关（用来分别验证各条路径）。"""
    return analyze(
        SAMPLE_ODDS,
        SAMPLE_PROBS,
        SAMPLE_MULTI_ODDS if with_multi else None,
        SAMPLE_VOLUME_SHARE if with_volume else None,
        SAMPLE_BF_PNL if with_pnl else None,
    )


def _row(result: dict, score: str) -> dict:
    return next(row for row in result['scores'] if row['score'] == score)


# --------------------------------------------------------------------------- #
# 0. 公式逐位对齐用户原文（反证：改回第一轮那套公式，本组全红）
# --------------------------------------------------------------------------- #
def test_value_edge_is_expected_return_not_probability_gap() -> None:
    """`value_edge = model_p * odds − 1.0`，不是 `model_p − fair_prob`。"""
    result = analyze(SAMPLE_ODDS, SAMPLE_PROBS, SAMPLE_MULTI_ODDS)
    for row in result['scores']:
        model_p = SAMPLE_PROBS[row['score']]
        assert row['value_edge'] == pytest.approx(model_p * row['odds'] - 1.0, abs=1e-12)
        # 概率差与期望收益在同一行上必须能分开；否则两套公式会被误认为等价
        if abs(row['value_edge'] - (model_p - row['fair_prob'])) > 1e-6:
            assert row['value_edge'] != pytest.approx(model_p - row['fair_prob'], abs=1e-6)


def test_value_edge_scale_differs_from_probability_gap() -> None:
    """同一个 0.08 在两个量上差一个数量级：8 倍赔率下 +0.08 期望 ≈ 概率差 +0.01。"""
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.14, '2-0': 0.02})
    row = _row(result, '1-0')
    # 隐含 1/8 = 0.125；公允 = 0.125/(0.125+0.0833) = 0.6；model 0.14 → edge = 0.12
    assert row['value_edge'] == pytest.approx(0.14 * 8.0 - 1.0, abs=1e-12)
    assert row['value_edge'] == pytest.approx(0.12, abs=1e-12)
    model_gap = 0.14 - row['fair_prob']
    assert row['value_edge'] > model_gap  # 期望收益的量纲被赔率放大


def test_bias_has_all_three_terms() -> None:
    """`+0.25` 锚定 / `−0.20` 长尾 / `+(fair_p − model_p) * 3.0` 市场背离。"""
    result = analyze(SAMPLE_ODDS, SAMPLE_PROBS)
    for row in result['scores']:
        score = row['score']
        expected = 0.0
        if score in zss.ANCHOR_SCORES:
            expected += 0.25
        if score in zss.TAIL_SCORES:
            expected -= 0.20
        expected += (row['fair_prob'] - SAMPLE_PROBS[score]) * 3.0
        assert row['bias'] == pytest.approx(expected, abs=1e-12)


def test_bias_third_term_actually_moves_the_number() -> None:
    """把第三项拿掉 bias 会变——证明它没有被静默丢弃（第一轮就是丢在这里）。"""
    result = analyze(SAMPLE_ODDS, SAMPLE_PROBS)
    row = _row(result, '1-0')
    without_third = 0.25  # 1-0 是锚定项
    assert row['bias'] == pytest.approx(
        without_third + (row['fair_prob'] - SAMPLE_PROBS['1-0']) * 3.0, abs=1e-12
    )
    assert row['bias'] != pytest.approx(without_third, abs=1e-6)


def test_bias_anchor_and_tail_constants_are_the_user_numbers() -> None:
    # 一个既非锚定也非长尾的比分的 bias 只由第三项决定
    result = analyze({'4-1': 8.0, '1-0': 8.0}, {'4-1': 0.03, '1-0': 0.03})
    row = _row(result, '4-1')
    assert row['is_anchor'] is False and row['is_tail'] is False
    assert row['bias'] == pytest.approx((row['fair_prob'] - 0.03) * 3.0, abs=1e-12)


def test_kelly_is_ref_prob_times_odds_not_the_kelly_fraction() -> None:
    """`kelly = ref_prob × odds`（变量名沿用用户原文，实际算的是期望返还倍数）。"""
    result = analyze(SAMPLE_ODDS, SAMPLE_PROBS, SAMPLE_MULTI_ODDS)
    row = _row(result, '1-0')
    books = SAMPLE_MULTI_ODDS['1-0']
    expected = [SAMPLE_PROBS['1-0'] * odd for odd in books]
    assert row['kelly_mean'] == pytest.approx(sum(expected) / len(expected), abs=1e-12)
    assert row['kelly_std'] == pytest.approx(zss.population_std(expected), abs=1e-12)
    # 与凯利比例 (p·o−1)/(o−1) 不同值（后者在这组输入上约 0.0156）
    fraction = (SAMPLE_PROBS['1-0'] * SAMPLE_ODDS['1-0'] - 1.0) / (SAMPLE_ODDS['1-0'] - 1.0)
    assert row['kelly_mean'] != pytest.approx(fraction, abs=1e-3)


def test_kelly_std_is_population_std_ddof0() -> None:
    values = SAMPLE_MULTI_ODDS['1-0']
    mean = sum(values) / len(values)
    expected = (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5
    assert zss.population_std(values) == pytest.approx(expected, abs=1e-15)


def test_default_thresholds_are_the_user_numbers() -> None:
    assert zss.PAYOUT_CAP_DEFAULT == 0.96
    assert zss.HIGH_DISPERSION_DEFAULT == 0.08
    assert zss.LOW_DISPERSION_FACTOR == 0.5
    assert zss.VALUE_EDGE_STRONG == 0.08
    assert zss.VALUE_EDGE_TRAP == -0.12
    assert zss.TAIL_MULTIPLE_DEFAULT == 1.25
    assert zss.ANCHOR_BIAS_DELTA == 0.25
    assert zss.TAIL_BIAS_DELTA == -0.20
    assert zss.MODEL_DIVERGENCE_WEIGHT == 3.0
    result = analyze(SAMPLE_ODDS, SAMPLE_PROBS)
    assert result['params']['payout_cap'] == 0.96
    assert result['params']['high_dispersion_threshold'] == 0.08
    # 低离散度由 high × 0.5 派生，不另立常数
    assert result['params']['low_dispersion_threshold'] == pytest.approx(0.04)


# --------------------------------------------------------------------------- #
# 1. 与用户原文逐位对比：数值必须全同，标签差异只允许出现在批准的两处
# --------------------------------------------------------------------------- #
def _user_reference(market_odds, model_probs, multi_odds=None, volume_share=None, bf_pnl=None) -> list[dict]:
    """用户原文的逐字实现（**故意**保留「其他」拼写与「两者都缺」恒真那一支）。

    只为对照而生：用来证明本模块的差异只在这两处，其余逐位相同。
    """
    user_tail = {
        '胜其他', '平其他', '负其他',
        '3-2', '4-2', '2-3', '2-4', '4-3', '3-4',
    }
    user_anchor = {'1-0', '2-0', '2-1', '3-0', '3-1', '0-0', '1-1', '2-2'}
    payout_cap, high_dispersion = 0.96, 0.08
    multi_odds = multi_odds or {}
    volume_share = volume_share or {}
    bf_pnl = bf_pnl or {}

    implied = {s: 1.0 / o for s, o in market_odds.items()}
    total = sum(implied.values())
    fair = {s: v / total for s, v in implied.items()}
    out = []
    for score, odds in market_odds.items():
        fair_p = fair[score]
        model_p = model_probs.get(score)
        value_edge = model_p * odds - 1.0 if model_p is not None else None
        bias = 0.0
        if score in user_anchor:
            bias += 0.25
        if score in user_tail:
            bias -= 0.20
        if model_probs and score in model_probs:
            bias += (fair_p - model_p) * 3.0

        books = multi_odds.get(score) or []
        k_vals = [model_p * b for b in books] if model_p is not None else []
        if k_vals:
            k_mean = sum(k_vals) / len(k_vals)
            k_std = (sum((v - k_mean) ** 2 for v in k_vals) / len(k_vals)) ** 0.5
        else:
            k_mean = model_p * odds if model_p is not None else None
            k_std = None

        share = volume_share.get(score)
        payout_r = share * odds if share is not None else None
        pnl = bf_pnl.get(score)

        label = ''
        if (payout_r is not None and payout_r > payout_cap) or (
            score in user_anchor and value_edge is not None and value_edge < -0.12
            and (k_std is not None and k_std > high_dispersion)
        ):
            label = 'TRAP_HOT'
        elif score in user_tail and model_p is not None and model_p > fair_p * 1.25:
            label = 'TAIL_MISPRICING'
        elif value_edge is not None and value_edge > 0.08 and (
            (pnl is not None and pnl < 0)
            or (k_std is not None and k_std < high_dispersion * 0.5)
            or (pnl is None and k_std is None)      # ← 恒真那一支
        ):
            label = 'DEFENSIVE_VALUE'

        out.append({
            'score': score, 'odds': odds, 'implied_prob': implied[score], 'fair_prob': fair_p,
            'kelly_mean': k_mean, 'kelly_std': k_std, 'est_payout_ratio': payout_r,
            'bf_pnl': pnl, 'bias': bias, 'value_edge': value_edge, 'label': label,
        })
    return out


NUMERIC_FIELDS = ('odds', 'implied_prob', 'fair_prob', 'kelly_mean', 'kelly_std',
                  'est_payout_ratio', 'bf_pnl', 'bias', 'value_edge')


def _assert_numerically_identical(ours: dict, ref: list[dict]) -> None:
    """逐位比对：9 个数值列 abs=1e-12 全同（含 est_payout_ratio / bf_pnl）。"""
    assert [r['score'] for r in ours['scores']] == [r['score'] for r in ref]
    for mine, theirs in zip(ours['scores'], ref):
        for field in NUMERIC_FIELDS:
            if mine[field] is None or theirs[field] is None:
                assert mine[field] is theirs[field], (mine['score'], field)
            else:
                assert mine[field] == pytest.approx(theirs[field], abs=1e-12), (mine['score'], field)


def test_matches_user_reference_on_the_user_sample_verbatim() -> None:
    """用户原文那五项（三样证据齐全）：**每一条数值与标签都与用户原逻辑相同**。

    这份数据三样证据都有，所以那条「两者都缺」的恒真分支根本走不到——
    差异为零。这是「公式照抄」最直接的证据。
    """
    ours = _user_sample()
    ref = _user_reference(SAMPLE_ODDS, SAMPLE_PROBS, SAMPLE_MULTI_ODDS,
                          SAMPLE_VOLUME_SHARE, SAMPLE_BF_PNL)
    _assert_numerically_identical(ours, ref)
    assert [r['label'] or '—' for r in ours['scores']] == [r['label'] or '—' for r in ref]
    # 用户样例确实把三类规则都点亮了，否则上面的相等是空转
    labels = [r['label'] for r in ours['scores']]
    assert labels == ['TRAP_HOT', 'TRAP_HOT', 'DEFENSIVE_VALUE', 'DEFENSIVE_VALUE', 'TRAP_HOT']


def test_matches_user_reference_numerically_without_any_evidence() -> None:
    """三样证据全缺时数值仍逐位相同（只有标签从 DEFENSIVE_VALUE 变成证据不足）。"""
    ours = _user_sample(with_multi=False, with_volume=False, with_pnl=False)
    ref = _user_reference(SAMPLE_ODDS, SAMPLE_PROBS)
    _assert_numerically_identical(ours, ref)
    differing = [
        (mine['score'], theirs['label'], mine['label'])
        for mine, theirs in zip(ours['scores'], ref)
        if mine['label'] != theirs['label']
    ]
    for score, user_label, our_label in differing:
        assert (user_label, our_label) == ('DEFENSIVE_VALUE', 'NEUTRAL_NO_EVIDENCE'), (
            score, user_label, our_label
        )
    assert differing, '样例没有触发证据缺失差异'


def test_only_the_tail_bucket_name_differs_on_a_qita_row() -> None:
    """带一个「胜其它」桶：用户恒不命中长尾，本模块命中；数值仍逐位相同。"""
    ours = analyze({'胜其它': 20.0, '1-0': 8.0}, {'胜其它': 0.90, '1-0': 0.10})
    # 用户侧集合里写「胜其他」，所以这一行恒不命中长尾
    ref = _user_reference({'胜其它': 20.0, '1-0': 8.0}, {'胜其它': 0.90, '1-0': 0.10})
    user_row = next(r for r in ref if r['score'] == '胜其它')
    our_row = _row(ours, '胜其它')
    assert user_row['label'] != 'TAIL_MISPRICING'
    assert our_row['label'] == zss.TAIL_MISPRICING
    # 数值仍逐位相同，除了 bias 里那 −0.20 的长尾项——那正是比分名修正的必然结果
    for field in ('value_edge', 'fair_prob', 'kelly_mean'):
        assert our_row[field] == pytest.approx(user_row[field], abs=1e-12)
    assert our_row['bias'] == pytest.approx(user_row['bias'] - 0.20, abs=1e-12)


# --------------------------------------------------------------------------- #
# 2. 比分名（批准修正 #1）
# --------------------------------------------------------------------------- #
def test_tail_scores_use_the_repo_wording_not_the_user_typo() -> None:
    overlap = zss.TAIL_SCORES & set(sm.THIRTY_ONE_SCORES)
    assert {'胜其它', '平其它', '负其它'} <= overlap
    assert {'3-2', '4-2', '2-3', '2-4'} <= overlap
    for typo in ('胜其他', '平其他', '负其他'):
        assert typo not in zss.TAIL_SCORES
        assert typo not in sm.THIRTY_ONE_SCORES


def test_43_and_34_are_documented_as_outside_the_jc31_board() -> None:
    assert '4-3' in zss.TAIL_SCORES and '3-4' in zss.TAIL_SCORES
    assert {'4-3', '3-4'} == set(zss.NON_JC31_TAIL_SCORES)
    assert not (set(zss.NON_JC31_TAIL_SCORES) & set(sm.THIRTY_ONE_SCORES))


def test_other_wording_is_normalized_so_legacy_callers_still_hit_the_branch() -> None:
    assert zss.normalize_score('胜其他') == '胜其它'
    assert zss.normalize_score('平其他') == '平其它'
    assert zss.normalize_score('负其他') == '负其它'
    assert zss.normalize_score('1：0') == '1-0'


def test_tail_mispricing_fires_on_the_sheng_qita_bucket() -> None:
    """核心回归：``胜其它`` 在 ``model_p > fair_p × 1.25`` 时必须落 TAIL_MISPRICING。"""
    result = analyze({'胜其它': 20.0, '1-0': 8.0}, {'胜其它': 0.90, '1-0': 0.10})
    row = _row(result, '胜其它')
    assert row['is_tail'] is True
    assert row['model_p'] > row['fair_prob'] * 1.25
    assert row['label'] == zss.TAIL_MISPRICING
    assert result['counts'][zss.TAIL_MISPRICING] == 1


def test_legacy_other_wording_hits_the_same_branch() -> None:
    result = analyze({'胜其他': 20.0, '1-0': 8.0}, {'胜其它': 0.90, '1-0': 0.10})
    assert _row(result, '胜其它')['label'] == zss.TAIL_MISPRICING
    assert all('其他' not in row['score'] for row in result['scores'])


# --------------------------------------------------------------------------- #
# 3. 零和恒等式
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
    for row in result['scores']:
        assert row['fair_prob'] == pytest.approx(row['implied_prob'] / implied_sum, rel=1e-12)


def test_illegal_prices_are_dropped_not_coerced() -> None:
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
# 4. 证据缺失不成恒真（批准修正 #3）
# --------------------------------------------------------------------------- #
def test_value_edge_without_any_evidence_is_neutral_not_defensive() -> None:
    """三样证据全缺 + 正期望 → ``NEUTRAL_NO_EVIDENCE``，不是 DEFENSIVE_VALUE。"""
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.20, '2-0': 0.02})
    row = _row(result, '1-0')
    assert row['value_edge'] > 0.08
    assert row['kelly_std'] is None and row['bf_pnl'] is None and row['est_payout_ratio'] is None
    assert row['label'] == zss.NEUTRAL_NO_EVIDENCE
    assert row['label'] != zss.DEFENSIVE_VALUE
    assert result['counts'][zss.DEFENSIVE_VALUE] == 0
    assert result['counts'][zss.NEUTRAL_NO_EVIDENCE] == 1
    for missing in ('multi_odds', 'volume_share', 'bf_pnl'):
        assert missing in row['reason']


def test_evidence_flags_are_unavailable_when_nothing_is_supplied() -> None:
    result = _user_sample(with_multi=False, with_volume=False, with_pnl=False)
    assert result['evidence'] == {
        'multi_odds': 'unavailable',
        'payout': 'unavailable',
        'bf_pnl': 'unavailable',
    }
    row = _row(result, '1-0')
    # 单家路径：kelly_mean = model_p × 市均赔率（用户原文），但没有离散度
    assert row['kelly_mean'] == pytest.approx(SAMPLE_PROBS['1-0'] * SAMPLE_ODDS['1-0'], abs=1e-12)
    assert row['kelly_std'] is None
    assert row['kelly_source'] == 'single_book'


def test_a_single_book_quote_is_not_counted_as_multi_odds_evidence() -> None:
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.20, '2-0': 0.02},
                     multi_odds={'1-0': [8.0]})
    row = _row(result, '1-0')
    assert row['kelly_std'] is None
    assert row['kelly_source'] == 'single_book'
    assert result['evidence']['multi_odds'] == 'unavailable'
    assert row['label'] == zss.NEUTRAL_NO_EVIDENCE


# --------------------------------------------------------------------------- #
# 5. 有证据才命中 DEFENSIVE_VALUE
# --------------------------------------------------------------------------- #
def _tight_books(odd: float) -> list[float]:
    """四家报价围绕 ``odd`` 高度收敛（kelly_std 远低于 0.08×0.5=0.04）。"""
    return [odd * 0.99, odd * 1.00, odd * 1.01, odd * 1.00]


def test_only_multi_odds_with_low_dispersion_hits_defensive_value() -> None:
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.20, '2-0': 0.02},
                     multi_odds={'1-0': _tight_books(8.0), '2-0': _tight_books(12.0)})
    row = _row(result, '1-0')
    assert row['kelly_std'] is not None
    assert row['kelly_std'] < result['params']['low_dispersion_threshold']
    assert row['label'] == zss.DEFENSIVE_VALUE
    assert result['counts'][zss.DEFENSIVE_VALUE] == 1
    assert result['evidence']['multi_odds'] == 'available'
    assert result['evidence']['bf_pnl'] == 'unavailable'


def test_only_negative_bf_pnl_hits_defensive_value() -> None:
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.20, '2-0': 0.02},
                     bf_pnl={'1-0': -12000.0, '2-0': 8000.0})
    assert _row(result, '1-0')['label'] == zss.DEFENSIVE_VALUE
    assert result['evidence']['bf_pnl'] == 'available'
    assert result['evidence']['multi_odds'] == 'unavailable'
    assert result['counts'][zss.DEFENSIVE_VALUE] == 1
    # 2-0 边际是负的：既不是防守价值，也不进「证据不足」
    assert _row(result, '2-0')['label'] == zss.NO_LABEL


def test_evidence_present_but_high_dispersion_and_positive_pnl_is_not_defensive() -> None:
    """证据有、但都不支持防守 → 不打标签（也不回落成「证据不足」）。"""
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.20, '2-0': 0.02},
                     multi_odds={'1-0': [1.5, 40.0]}, bf_pnl={'1-0': 5000.0})
    row = _row(result, '1-0')
    assert row['kelly_std'] > result['params']['high_dispersion_threshold']
    assert row['label'] == zss.NO_LABEL
    assert result['counts'][zss.DEFENSIVE_VALUE] == 0
    assert result['counts'][zss.NEUTRAL_NO_EVIDENCE] == 0


# --------------------------------------------------------------------------- #
# 6. TRAP_HOT 两条路径（用户原文）
# --------------------------------------------------------------------------- #
def test_user_sample_trap_hot_is_triggered_by_payout_pressure_not_dispersion() -> None:
    """用户原文那份样例：三条 ``TRAP_HOT`` 全部走**赔付压力**路径，不是凯利分歧路径。

    实算：``kelly_std`` 五条分别 0.0269 / 0.0443 / 0.0120 / 0.0192 / 0.0224，**全部
    < 0.08**；``est_payout_ratio`` 是 1.054 / 1.088 / 0.715 / 0.575 / 1.020。
    所以 ``1-0`` / ``2-0`` / ``2-1`` 命中只能来自第一条路径——这条断言就是防止把
    两条判据混为一谈（把锚定+分歧那条当作解释，会得出错误的因果）。
    """
    result = _user_sample()
    rows = {r['score']: r for r in result['scores']}

    trap = [s for s, r in rows.items() if r['label'] == zss.TRAP_HOT]
    assert sorted(trap) == ['1-0', '2-0', '2-1']
    for score in trap:
        row = rows[score]
        assert row['est_payout_ratio'] > zss.PAYOUT_CAP_DEFAULT, score
        assert row['kelly_std'] < zss.HIGH_DISPERSION_DEFAULT, score
        assert '赔付压力' in row['reason'], score
        assert '锚定项被高估' not in row['reason'], score

    # 1-0 虽然是锚定项、value_edge 也确实 < −0.12，但离散度不够 → 第二条不成立
    anchor_row = rows['1-0']
    assert anchor_row['is_anchor'] is True
    assert anchor_row['value_edge'] < zss.VALUE_EDGE_TRAP
    assert anchor_row['kelly_std'] < zss.HIGH_DISPERSION_DEFAULT


def test_user_sample_defensive_value_is_triggered_by_negative_bf_pnl() -> None:
    """用户原文那份样例：``DEFENSIVE_VALUE`` 两条都由 ``bf_pnl < 0`` 命中。"""
    result = _user_sample()
    rows = {r['score']: r for r in result['scores']}
    defensive = [s for s, r in rows.items() if r['label'] == zss.DEFENSIVE_VALUE]
    assert sorted(defensive) == ['0-1', '1-1']
    for score in defensive:
        row = rows[score]
        assert row['value_edge'] > zss.VALUE_EDGE_STRONG, score
        assert row['bf_pnl'] is not None and row['bf_pnl'] < 0, score
        assert '盈亏为负' in row['reason'], score


def test_user_sample_has_no_neutral_no_evidence_because_all_evidence_is_present() -> None:
    """三样证据齐全时「证据不足」一条都不该有——这是那条修正只在缺证据时生效的证明。"""
    result = _user_sample()
    assert result['counts'][zss.NEUTRAL_NO_EVIDENCE] == 0
    assert result['evidence'] == {
        'multi_odds': 'available', 'payout': 'available', 'bf_pnl': 'available',
    }


def test_same_user_sample_with_all_evidence_removed_turns_defensive_value_into_neutral() -> None:
    """同五项、只把三样证据撤掉：两条 DEFENSIVE_VALUE 变成「证据不足」，其余不变。"""
    full = _user_sample()
    bare = _user_sample(with_multi=False, with_volume=False, with_pnl=False)
    full_labels = [r['label'] for r in full['scores']]
    bare_labels = [r['label'] for r in bare['scores']]
    assert full_labels == ['TRAP_HOT', 'TRAP_HOT', 'DEFENSIVE_VALUE', 'DEFENSIVE_VALUE', 'TRAP_HOT']
    # 撤掉证据后 TRAP_HOT 只剩锚定+分歧那条（本样例离散度不够）→ 0 条
    assert bare_labels == ['', '', zss.NEUTRAL_NO_EVIDENCE, zss.NEUTRAL_NO_EVIDENCE, '']


def test_trap_hot_via_payout_pressure() -> None:
    """路径一：``est_payout_ratio > 0.96``，对任意比分生效（不限于锚定项）。"""
    result = analyze({'4-2': 8.0, '2-0': 12.0}, {'4-2': 0.05, '2-0': 0.02},
                     volume_share={'4-2': 0.15, '2-0': 0.01})
    row = _row(result, '4-2')
    assert row['est_payout_ratio'] == pytest.approx(1.2)
    assert row['est_payout_ratio'] > zss.PAYOUT_CAP_DEFAULT
    assert row['is_anchor'] is False
    assert row['label'] == zss.TRAP_HOT
    assert result['evidence']['payout'] == 'available'


def test_trap_hot_via_anchor_overpricing_and_kelly_dispersion() -> None:
    """路径二：锚定项 + ``value_edge < −0.12`` + ``kelly_std > 0.08``。"""
    # 1-0：odds 8.0、公允 0.6、model 0.08 → value_edge = 0.08*8−1 = −0.36
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.08, '2-0': 0.70},
                     multi_odds={'1-0': [1.05, 60.0]})
    row = _row(result, '1-0')
    assert row['is_anchor'] is True
    assert row['value_edge'] < zss.VALUE_EDGE_TRAP
    assert row['kelly_std'] > zss.HIGH_DISPERSION_DEFAULT
    assert row['label'] == zss.TRAP_HOT
    assert '锚定项被高估' in row['reason']


def test_anchor_trap_requires_the_anchor_constraint() -> None:
    """非锚定项即便边际很差、离散度很高也不算诱盘（用户原文有 ``score in ANCHOR``）。"""
    result = analyze({'4-2': 8.0, '2-0': 12.0}, {'4-2': 0.08, '2-0': 0.70},
                     multi_odds={'4-2': [1.05, 60.0]})
    row = _row(result, '4-2')
    assert row['is_anchor'] is False
    assert row['value_edge'] < zss.VALUE_EDGE_TRAP
    assert row['kelly_std'] > zss.HIGH_DISPERSION_DEFAULT
    assert row['label'] != zss.TRAP_HOT


def test_anchor_trap_requires_all_three_conditions() -> None:
    # 边际不够差：model 0.30 → value_edge = 1.4（正）
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.30, '2-0': 0.70},
                     multi_odds={'1-0': [1.05, 60.0]})
    assert _row(result, '1-0')['label'] != zss.TRAP_HOT
    # 离散度不够大：紧报价
    result = analyze({'1-0': 8.0, '2-0': 12.0}, {'1-0': 0.08, '2-0': 0.70},
                     multi_odds={'1-0': _tight_books(8.0)})
    assert _row(result, '1-0')['label'] != zss.TRAP_HOT


# --------------------------------------------------------------------------- #
# 7. 聚合特征
# --------------------------------------------------------------------------- #
def test_aggregate_counts_match_the_per_score_labels() -> None:
    odds = {'1-0': 8.0, '2-0': 12.0, '1-1': 6.5, '胜其它': 20.0, '0-0': 10.0}
    probs = {
        '1-0': 0.20,      # 防守价值（低离散度多家）
        '2-0': 0.02,      # 锚定项被高估 + 高离散度 → 诱盘
        '1-1': 0.02,      # 负边际，什么都不是
        '胜其它': 0.13,   # 长尾误价
        '0-0': 0.20,      # 正期望但三样证据全缺 → 证据不足
    }
    result = analyze(
        odds, probs,
        multi_odds={'1-0': _tight_books(8.0), '2-0': [1.05, 60.0]},
    )
    features = aggregate(result)
    by_label: dict[str, int] = {}
    for row in result['scores']:
        by_label[row['label']] = by_label.get(row['label'], 0) + 1
    assert features['zs_trap_hot_n'] == by_label.get(zss.TRAP_HOT, 0)
    assert features['zs_defensive_value_n'] == by_label.get(zss.DEFENSIVE_VALUE, 0)
    assert features['zs_tail_mispricing_n'] == by_label.get(zss.TAIL_MISPRICING, 0)
    assert features['zs_neutral_no_evidence_n'] == by_label.get(zss.NEUTRAL_NO_EVIDENCE, 0)
    assert set(by_label) >= {zss.TRAP_HOT, zss.DEFENSIVE_VALUE,
                             zss.TAIL_MISPRICING, zss.NEUTRAL_NO_EVIDENCE}


def test_aggregate_scalar_fields_are_the_board_aggregates() -> None:
    result = _user_sample()
    features = aggregate(result)
    assert features['zs_overround'] == pytest.approx(result['overround'], abs=1e-9)
    anchor = sum(r['fair_prob'] for r in result['scores'] if r['is_anchor'])
    assert features['zs_anchor_fair_prob_sum'] == pytest.approx(anchor, abs=1e-6)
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
    bare = aggregate(_user_sample(with_multi=False, with_volume=False, with_pnl=False))
    assert (bare['zs_evidence_multi_odds'], bare['zs_evidence_payout'],
            bare['zs_evidence_bf_pnl']) == (0, 0, 0)
    with_multi = aggregate(_user_sample(with_volume=False, with_pnl=False))
    assert with_multi['zs_evidence_multi_odds'] == 1
    assert with_multi['zs_evidence_payout'] == 0
    with_payout = aggregate(_user_sample(with_multi=False, with_pnl=False))
    assert with_payout['zs_evidence_payout'] == 1
    with_pnl = aggregate(_user_sample(with_multi=False, with_volume=False))
    assert with_pnl['zs_evidence_bf_pnl'] == 1
    # 用户原文那份三样齐全
    full = aggregate(_user_sample())
    assert (full['zs_evidence_multi_odds'], full['zs_evidence_payout'],
            full['zs_evidence_bf_pnl']) == (1, 1, 1)


# --------------------------------------------------------------------------- #
# 8. 不 available 时一个 zs_* 都不写
# --------------------------------------------------------------------------- #
def test_unavailable_board_yields_no_zs_keys_at_all() -> None:
    assert aggregate(analyze({}, SAMPLE_PROBS)) == {}
    assert aggregate(analyze(None, None)) == {}
    assert aggregate({'available': False, 'scores': [], 'counts': {}}) == {}
    assert aggregate(None) == {}
    assert aggregate('not a dict') == {}


def test_zero_is_not_used_as_a_placeholder_for_missing_evidence() -> None:
    features = aggregate(_user_sample(with_multi=False, with_volume=False, with_pnl=False))
    assert features['zs_evidence_multi_odds'] == 0
    assert features['zs_overround'] != 0.0
    # 用户原文那份：三样证据都在，开关必须是 1
    full = aggregate(_user_sample())
    assert full['zs_evidence_multi_odds'] == 1


# --------------------------------------------------------------------------- #
# 9. 内嵌与纯函数守卫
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
    stdlib_only = {'__future__', 'typing', 'dataclasses', 'math', 'statistics'}
    assert top_level_modules <= stdlib_only, (
        f'zero_sum_score.py 顶层出现了非标准库依赖: {sorted(top_level_modules - stdlib_only)}'
    )


def test_to_frame_degrades_to_list_of_dicts_without_pandas(monkeypatch) -> None:
    result = _user_sample()
    monkeypatch.setitem(sys.modules, 'pandas', None)
    rows = zss.to_frame(result)
    assert isinstance(rows, list)
    assert rows and isinstance(rows[0], dict)
    assert rows[0]['score'] == result['scores'][0]['score']


def test_analyze_is_pure_and_does_not_mutate_inputs() -> None:
    odds = dict(SAMPLE_ODDS)
    probs = dict(SAMPLE_PROBS)
    multi = {k: list(v) for k, v in SAMPLE_MULTI_ODDS.items()}
    vol = dict(SAMPLE_VOLUME_SHARE)
    pnl = dict(SAMPLE_BF_PNL)
    first = analyze(odds, probs, multi, vol, pnl)
    second = analyze(odds, probs, multi, vol, pnl)
    assert first == second
    assert odds == SAMPLE_ODDS and probs == SAMPLE_PROBS
    assert multi == SAMPLE_MULTI_ODDS
    assert vol == SAMPLE_VOLUME_SHARE and pnl == SAMPLE_BF_PNL


def test_jc31_scores_match_score_matrices() -> None:
    assert zss.JC31_SCORES == sm.THIRTY_ONE_SCORES


# --------------------------------------------------------------------------- #
# 10. app 侧聚合入口
# --------------------------------------------------------------------------- #
def _app():
    return importlib.import_module('app_v84_hermes')


def test_app_helper_writes_zs_features_from_market_and_model_probs() -> None:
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
    app = _app()
    for kwargs in ({}, {'odds_correct_score': {}}, {'odds_correct_score': None, 'jc_score_odds': {}}):
        assert app.build_zero_sum_score_features(**kwargs) == {}
    assert app.build_zero_sum_score_features(odds_correct_score={'1-0': 1.0, '2-0': 'x'}) == {}


def test_app_helper_reports_missing_evidence_truthfully() -> None:
    app = _app()
    features = app.build_zero_sum_score_features(
        odds_correct_score={'1-0': 8.2, '2-0': 11.5, '0-0': 9.4},
        prob_dict={'1-0': 0.55, '2-0': 0.25, '0-0': 0.20},
    )
    assert (features['zs_evidence_multi_odds'],
            features['zs_evidence_payout'],
            features['zs_evidence_bf_pnl']) == (0, 0, 0)
