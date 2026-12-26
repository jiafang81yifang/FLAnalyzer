"""分桶相对去水概率差：双边有效才归一、缺项跳过、阈值边界、三桶、全缺。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

dejuice = importlib.import_module('hot_short_dejuice')
Classifier = dejuice.HotShortDejuiceClassifier
RawScoreOdds = dejuice.RawScoreOdds
OddsPair = dejuice.OddsPair
BucketThresholds = dejuice.BucketThresholds


def _classify(rows):
    return Classifier().classify(rows)


def _item(out, score: str):
    return next(item for item in out['items'] if item.score == score)


def _odds_from_probs(probs: dict[str, float], scale: float = 1.0) -> dict[str, float]:
    """去水概率反解赔率：odds ∝ 1/p，再乘同一尺度，归一结果不变。"""
    return {score: scale / prob for score, prob in probs.items()}


def test_only_bilateral_valid_odds_enter_normalization() -> None:
    """仅双方均有有效赔率（> 0）的项进入去水；缺一侧不进名单。"""
    out = _classify([
        RawScoreOdds('1-0', 3.0, 8.0),
        RawScoreOdds('0-0', 8.0, 3.0),
        RawScoreOdds('2-0', None, 9.0),
        RawScoreOdds('0-1', 9.0, None),
        RawScoreOdds('2-1', 0.0, 8.0),
        RawScoreOdds('1-1', 8.0, -1.0),
    ])
    scored = {item.score for item in out['items']}
    skipped = {row['score'] for row in out['skipped']}
    assert scored == {'1-0', '0-0'}
    assert {'2-0', '0-1', '2-1', '1-1'} <= skipped
    assert scored.isdisjoint(skipped)
    total_m = sum(item.market_dejuiced_prob for item in out['items'])
    total_j = sum(item.jc_dejuiced_prob for item in out['items'])
    assert abs(total_m - 1.0) < 1e-12
    assert abs(total_j - 1.0) < 1e-12


def test_missing_item_does_not_change_remaining_dejuiced_probs() -> None:
    """缺项跳过且不改变其余项的去水概率，残差不摊回。"""
    base = _classify([
        RawScoreOdds('1-0', 3.0, 8.0),
        RawScoreOdds('0-0', 8.0, 3.0),
        RawScoreOdds('1-1', 5.0, 5.0),
    ])
    with_missing = _classify([
        RawScoreOdds('1-0', 3.0, 8.0),
        RawScoreOdds('0-0', 8.0, 3.0),
        RawScoreOdds('1-1', 5.0, 5.0),
        RawScoreOdds('胜其它', None, 15.0),
        RawScoreOdds('平其它', 40.0, None),
        OddsPair('负其它', None, None),
    ])
    for score in ('1-0', '0-0', '1-1'):
        left = _item(base, score)
        right = _item(with_missing, score)
        assert abs(left.market_dejuiced_prob - right.market_dejuiced_prob) < 1e-12
        assert abs(left.jc_dejuiced_prob - right.jc_dejuiced_prob) < 1e-12
        assert abs(left.rel_diff - right.rel_diff) < 1e-12
        assert left.label == right.label
    skipped = {row['score'] for row in with_missing['skipped']}
    assert {'胜其它', '平其它', '负其它'} <= skipped
    assert all(item.score not in skipped for item in with_missing['items'])


def test_exact_threshold_is_neutral() -> None:
    """恰好等于阈值算中性，不进市热或市短名单。"""
    thresholds = BucketThresholds()
    for rel, anchor, bucket in (
        (0.08, 0.10, 'main'),
        (-0.08, 0.10, 'main'),
        (0.14, 0.03, 'mid'),
        (-0.14, 0.03, 'mid'),
        (0.25, 0.005, 'tail'),
        (-0.25, 0.005, 'tail'),
    ):
        label, got_bucket, thr = dejuice.label_from_relative(rel, anchor, thresholds)
        assert got_bucket == bucket
        assert label == '中性'
        assert abs(rel) == thr


_FILLERS = (
    '2-0', '2-1', '3-0', '3-1', '0-1', '1-2', '0-2', '2-2', '3-2', '1-3',
)


def _pool_pack(target_anchor: float, rel: float) -> list:
    """构造一项目标比分 + 若干填充项，使目标锚点落在指定桶，且赔率留在 (1, 50)。

    p_anchor = 0.5*(pm+pj)，rel = (pm-pj)/p_anchor，故
    pm = p_anchor*(1+rel/2)，pj = p_anchor*(1-rel/2)。
    填充项平分剩余质量，避免单项赔率顶到 50 被剔除。
    """
    pm = target_anchor * (1.0 + rel / 2.0)
    pj = target_anchor * (1.0 - rel / 2.0)
    assert 0.0 < pm < 0.5 and 0.0 < pj < 0.5
    fillers = list(_FILLERS)
    n = len(fillers)
    market_p = {'1-0': pm, **{score: (1.0 - pm) / n for score in fillers}}
    jc_p = {'1-0': pj, **{score: (1.0 - pj) / n for score in fillers}}
    scale = 2.0
    market = _odds_from_probs(market_p, scale=scale)
    jc = _odds_from_probs(jc_p, scale=scale)
    while min(list(market.values()) + list(jc.values())) <= 1.01:
        scale *= 1.15
        market = _odds_from_probs(market_p, scale=scale)
        jc = _odds_from_probs(jc_p, scale=scale)
    while max(list(market.values()) + list(jc.values())) >= 49.5:
        scale *= 0.9
        market = _odds_from_probs(market_p, scale=scale)
        jc = _odds_from_probs(jc_p, scale=scale)
    assert min(list(market.values()) + list(jc.values())) > 1.0
    assert max(list(market.values()) + list(jc.values())) < 50.0
    rows = [RawScoreOdds('1-0', market['1-0'], jc['1-0'])]
    rows.extend(RawScoreOdds(score, market[score], jc[score]) for score in fillers)
    return rows


def test_three_buckets_each_hit() -> None:
    """主档 / 中档 / 尾档各自能命中市热，阈值随锚点切换。"""
    main = _item(_classify(_pool_pack(0.20, 0.12)), '1-0')
    assert main.bucket == 'main'
    assert main.p_anchor >= 0.05
    assert main.rel_diff > 0.08
    assert main.label == '市热'

    mid = _item(_classify(_pool_pack(0.03, 0.18)), '1-0')
    assert mid.bucket == 'mid'
    assert 0.01 <= mid.p_anchor < 0.05
    assert mid.rel_diff > 0.14
    assert mid.label == '市热'

    tail = _item(_classify(_pool_pack(0.006, 0.30)), '1-0')
    assert tail.bucket == 'tail'
    assert tail.p_anchor < 0.01
    assert tail.rel_diff > 0.25
    assert tail.label == '市热'

    # 同一相对差 0.12：主档过线，中档不过线。
    mid_same = _item(_classify(_pool_pack(0.03, 0.12)), '1-0')
    assert mid_same.bucket == 'mid'
    assert mid_same.rel_diff > 0.08
    assert mid_same.rel_diff < 0.14
    assert mid_same.label == '中性'


def test_all_missing_leaves_empty_rosters() -> None:
    """全缺时名单为空。"""
    out = _classify([
        RawScoreOdds('1-0', None, 8.0),
        RawScoreOdds('0-0', 8.0, None),
        OddsPair('1-1', None, None),
        RawScoreOdds('胜其它', 0.0, 12.0),
    ])
    assert out['items'] == []
    assert out['hot'] == []
    assert out['short'] == []
    assert out['hot_scores'] == []
    assert out['short_scores'] == []
    assert out['neutral_count'] == 0
    hot, short = dejuice.roster_sets(out)
    assert hot == set()
    assert short == set()
    assert len(out['skipped']) == 4


def test_bucket_thresholds_are_configurable() -> None:
    custom = Classifier(thresholds=BucketThresholds(main_rel=0.50, mid_rel=0.50, tail_rel=0.50))
    out = custom.classify(_pool_pack(0.20, 0.12))
    item = _item(out, '1-0')
    assert item.rel_diff > 0.08
    assert item.label == '中性'
    default = _item(_classify(_pool_pack(0.20, 0.12)), '1-0')
    assert default.label == '市热'
