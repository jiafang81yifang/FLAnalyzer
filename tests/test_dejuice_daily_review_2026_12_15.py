"""去水归属、31 表解析、每日复盘的口径锁。

阵营分母只计市热、市短、中性。剔除和缺赛果不进分母。
三种命中率不写进这一段。用户可见正文不得出现英文单词。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    dejuice = importlib.import_module('hot_short_dejuice')
    review = importlib.import_module('daily_dejuice_review')
    guard = importlib.import_module('tests.tg_text_guard')

DSA = pipe.DeepSeekAnalyzer
RawScoreOdds = dejuice.RawScoreOdds
Classifier = dejuice.HotShortDejuiceClassifier
MAIN_REL = 0.08

SAMPLE_TABLE = """
序  比分  市均赔率  占比  竞彩赔率  占比
  01  1-0       9.18 7.77%    9.00  7.61%    -0.38  澳比
  02  0-0       8.00 6.00%    6.00  7.00%     2.00  澳比
  10  5-0          - 1.75%   35.00  1.96%    -0.84  竞比
  29  胜其它       - 4.09%   15.00  4.57%    -1.15  竞比
附注：3-4、4-3、4-4 不进主表  12  3-4  20.00  18.00
"""


def _pair(left_market: float, right_market: float,
          left_jc: float = 2.0, right_jc: float = 2.0):
    return Classifier().classify([
        RawScoreOdds('1-0', left_market, left_jc),
        RawScoreOdds('0-0', right_market, right_jc),
    ])


def _item(out, score: str):
    return next(item for item in out['items'] if item.score == score)


def test_equal_odds_are_neutral_and_stay_off_both_rosters() -> None:
    out = _pair(2.0, 2.0)
    assert {item.label for item in out['items']} == {'中性'}
    assert out['summary']['hot']['count'] == 0
    assert out['summary']['short']['count'] == 0
    assert out['summary']['neutral_count'] == 2


def test_rel_boundary_uses_unrounded_delta() -> None:
    """未舍入相对差刚过阈值是市热；四舍五入后贴着阈值仍不得改判。"""
    # 两项池：锚点约 0.5，主档阈值 0.08。把相对差推到刚过 0.08。
    hot = None
    for step in range(1, 4000):
        gap = 1.0 + step / 20000
        item = _item(_pair(2.0, 2.0 * gap), '1-0')
        if item.rel_diff > MAIN_REL:
            hot = item
            break
    assert hot is not None
    assert hot.rel_diff > MAIN_REL
    assert hot.label == '市热'

    short = None
    for step in range(1, 4000):
        gap = 1.0 + step / 20000
        item = _item(_pair(2.0 * gap, 2.0), '1-0')
        if item.rel_diff < -MAIN_REL:
            short = item
            break
    assert short is not None
    assert short.rel_diff < -MAIN_REL
    assert short.label == '市短'


def test_exact_rel_threshold_stays_neutral() -> None:
    """恰好等于本档阈值的两边都是中性，不进名单。"""
    from hot_short_dejuice import BucketThresholds, label_from_relative

    label, bucket, thr = label_from_relative(0.08, 0.10, BucketThresholds())
    assert bucket == 'main' and thr == 0.08
    assert label == '中性'
    label, _bucket, _thr = label_from_relative(-0.08, 0.10, BucketThresholds())
    assert label == '中性'
    # 两项同价：相对差为 0，不进名单。
    out = _pair(2.0, 2.0)
    assert all(item.label == '中性' for item in out['items'])
    assert out['hot'] == [] and out['short'] == []


def test_excluded_score_does_not_enter_the_normalization() -> None:
    base = _pair(3.0, 8.0, 8.0, 3.0)
    left = _item(base, '1-0')
    with_noise = Classifier().classify([
        RawScoreOdds('1-0', 3.0, 8.0),
        RawScoreOdds('0-0', 8.0, 3.0),
        RawScoreOdds('4-3', 60.0, 9.0),
        RawScoreOdds('胜其它', 12.0, 11.0),
    ])
    again = _item(with_noise, '1-0')
    assert again.label == left.label == '市热'
    assert abs(again.delta_prob - left.delta_prob) < 1e-12
    excluded = {row['score'] for row in with_noise['excluded']}
    assert {'4-3', '胜其它'} <= excluded
    assert all(item.score not in excluded for item in with_noise['items'])


def test_explosive_flag_covers_either_side_from_15_to_25() -> None:
    out = Classifier().classify([
        RawScoreOdds('1-0', 15.0, 4.0),
        RawScoreOdds('0-1', 4.0, 25.0),
        RawScoreOdds('2-0', 14.99, 4.0),
        RawScoreOdds('0-2', 4.0, 25.01),
    ])
    flags = {item.score: item.is_explosive for item in out['items']}
    assert flags['1-0'] is True
    assert flags['0-1'] is True
    assert flags['2-0'] is False
    assert flags['0-2'] is False


def test_parser_keeps_column_order_and_drops_missing_and_footnotes() -> None:
    parsed = dejuice.parse_31_table_to_raw_odds(SAMPLE_TABLE)
    by_score = {row.score: row for row in parsed}
    assert by_score['1-0'].market_odds == 9.18
    assert by_score['1-0'].jc_odds == 9.00
    assert by_score['5-0'].market_odds is None
    assert by_score['5-0'].jc_odds == 35.0
    assert by_score['胜其它'].market_odds is None
    assert '3-4' not in by_score
    classified = dejuice.analyze_31_table_text(SAMPLE_TABLE)['classification']
    labels = {item.score: item.label for item in classified['items']}
    assert set(labels.values()) <= {'市热', '市短', '中性'}
    assert '1-0' in labels and '0-0' in labels
    excluded = {row['score'] for row in classified['excluded']}
    assert {'5-0', '胜其它'} <= excluded
    assert excluded.isdisjoint(labels)


def test_jingcai_much_lower_says_higher_implied_probability() -> None:
    """竞彩显著低于市均：归属和文字都是竞彩隐含概率更高。"""
    pack = {'rows': [
        {'score': '1-0', 'market_odds_raw': 8.0, 'jc_odds_raw': 3.0},
        {'score': '0-0', 'market_odds_raw': 3.0, 'jc_odds_raw': 8.0},
    ]}
    out = DSA.attribute_actual_score(pack, '1-0')
    assert out['verdict'] == 'short_only', out
    assert '竞彩隐含概率更高' in out['verdict_text']
    assert '低于竞彩' not in out['verdict_text']
    assert '市均隐含' not in out['verdict_text']


def test_one_roster_matches_recognition() -> None:
    pack = {'rows': [
        {'score': '1-0', 'market_odds_raw': 3.0, 'jc_odds_raw': 8.0},
        {'score': '0-0', 'market_odds_raw': 8.0, 'jc_odds_raw': 3.0},
        {'score': '1-1', 'market_odds_raw': 5.0, 'jc_odds_raw': 5.0},
    ]}
    lists = DSA.recognition_lists(pack)
    short_lines = DSA.format_short_score_matrix_tg_lines(pack, home='甲队', away='乙队')
    hot_lines = DSA.format_jingcai_hot_wdl_matrix_tg_lines(pack, home='甲队', away='乙队')
    dist_lines = DSA.format_hot_short_distribution_tg_lines(pack, home='甲队', away='乙队')
    short_text = '\n'.join(short_lines)
    hot_text = '\n'.join(hot_lines)
    dist_text = '\n'.join(dist_lines)
    assert lists['short'] == ['0-0'], lists
    assert lists['hot'] == ['1-0'], lists
    assert '0-0' in short_text and '0-0' not in hot_text
    assert '1-0' in hot_text and '1-0' not in short_text
    assert '市短比分：' not in dist_text and '市热比分：' not in dist_text
    assert short_text.count('0-0') == 1
    assert hot_text.count('1-0') == 1
    body = '\n'.join(short_lines + hot_lines + dist_lines)
    assert guard.latin_tokens(body, extra_names=('甲队', '乙队')) == []


def _review_rows():
    return [
        review.SettledMatchReviewInput(
            '热', '热场', '1:0',
            [RawScoreOdds('1-0', 3.0, 8.0), RawScoreOdds('0-0', 8.0, 3.0)],
            pred_primary='1-0', pred_secondary='0-0',
        ),
        review.SettledMatchReviewInput(
            '短', '短场', '0-0',
            [RawScoreOdds('1-0', 3.0, 8.0), RawScoreOdds('0-0', 8.0, 3.0)],
            pred_primary='1-0',
        ),
        review.SettledMatchReviewInput(
            '中', '中场', '2-2',
            [RawScoreOdds('2-2', 4.0, 4.0), RawScoreOdds('1-1', 4.0, 4.0)],
        ),
        review.SettledMatchReviewInput(
            '缺', '缺场', None,
            [RawScoreOdds('1-0', 3.0, 8.0), RawScoreOdds('0-0', 8.0, 3.0)],
        ),
        review.SettledMatchReviewInput(
            '剔', '剔除场', '5-0',
            [RawScoreOdds('5-0', None, 35.0), RawScoreOdds('1-0', 3.0, 8.0)],
        ),
    ]


def test_daily_camp_denominator_excludes_missing_and_filtered() -> None:
    built = review.build_daily_dejuice_review(_review_rows())
    stats = built['stats_summary']
    assert stats['total_records'] == 5
    assert stats['valid_settled_count'] == 3
    assert stats['excluded_or_missing_count'] == 2
    assert stats['hot_count'] == 1
    assert stats['short_count'] == 1
    assert stats['neutral_count'] == 1
    assert stats['hot_share_pct'] == 33.33
    assert stats['short_share_pct'] == 33.33
    assert stats['neutral_share_pct'] == 33.33
    text = '\n'.join(built['report_lines'])
    assert '落在市热: 1/3 (33.33%)' in text
    assert '落在市短: 1/3 (33.33%)' in text
    assert '落在中性: 1/3 (33.33%)' in text
    assert '剔除/缺赛果 2 场，不计入阵营分母' in text
    assert '命中率' not in text
    assert '首选' not in text and '次选' not in text
    sides = {row['match_name']: row['actual_side_cn'] for row in built['per_match']}
    assert sides['热场'] == '市热'
    assert sides['短场'] == '市短'
    assert sides['中场'] == '中性'
    assert sides['缺场'] == '缺实际赛果'
    assert '缺赔' in sides['剔除场']
    assert 'missing_odds' not in sides['剔除场']
    assert guard.latin_tokens(text) == []


def test_missing_average_renders_as_dash() -> None:
    built = review.build_daily_dejuice_review([
        review.SettledMatchReviewInput(
            '热', '热场', '1-0',
            [RawScoreOdds('1-0', 3.0, 8.0), RawScoreOdds('0-0', 8.0, 3.0)],
        ),
    ])
    stats = built['stats_summary']
    assert stats['hot_avg_delta_prob'] is not None
    assert stats['short_avg_delta_prob'] is None
    text = '\n'.join(built['report_lines'])
    assert '市短去水概率差均值: —' in text
    assert '市热去水概率差均值: —' not in text
    assert '命中率' not in text
    # 命中计数字段仍在汇总里，但不写进阵营正文。
    assert 'primary_hit_pct' in stats
    assert f"{stats['primary_hit_pct']}" not in text or stats['primary_hit_pct'] == 0.0
