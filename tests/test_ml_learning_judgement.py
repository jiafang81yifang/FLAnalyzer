"""「学习研判」三条口径在机器学习模块里的守卫（用户 2026-12-08 原文【1b】5 场）。

金标用例取自用户研判原文【1b】那 5 场，断言**精确等于**：

  * 市热全列 `3/4=75.00%`（全列口径：赛果是否落在该场市热组·市均−竞彩>0；
    004 的 6-1 不在竞彩 31 项里，缺赔不计入分母）；
  * 市热比分归因 `1/3=33.33%`；市短比分归因 `0/1=0.00%`；
  * 缺赔边界计入数 `1`（004 被排除出**两个**比分分母）；
  * 逐场归属：001 市热/市热、002 市热/市短、003 市短/市热、
    004 市热/市短（缺赔边界）、005 市短/市短。

三条口径各有一组断言：

  1. 两个分母**永久分栏**：`market_heat_column_hit` 与 `score_attribution_hit`
     同时出现、各自带 `(分子/分母=百分比)`；分母为 0 印 `0/0=—`；
  2. **缺源不补造**：缺 31 全表 / 缺赔边界 / 竞彩缺失各落一个 `missing_source`
     原因码，只记「缺源不计入」，不出名次、不出差值、不出命中结论；
  3. **首选/次选逐场分写**：`pick[0].pool` 与 `pick[1].pool` 是两个独立字段，
     取值只在 `市热/市短/不在池/缺源` 里；采纳/丢弃带步号 + 步名 + 原因。

反证见 `tests/test_ml_learning_judgement_reverts.py`：把 004 强行计入分母、
用全列口径冒充比分口径、把首选次选合并成单字段，三种做法都必须让本文件变红。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ml = importlib.import_module('blade_ml_engine')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07,
    '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}


def _pack(hot: Any = (), short: Any = (), *, market: Any = None) -> dict:
    """按「哪些项市热 / 哪些项市短」精确构造 31 全表。

    ## 方向（2026-12-09 起去水口径）

    市热 = 市均**去水概率**高于竞彩 ⟺ 市均赔率更低。所以市热项把竞彩赔率**抬高**、
    市短项**压低**——与旧口径（按原始赔率差的正负）正好相反。

    ## 为什么用 `devig_fixtures` 而不是逐项乘系数

    去水判据两侧各自按整批有价行归一。逐项乘系数会让「没点名」的那批项在归一后
    整体偏向一侧，凑不出干净的边界组。`devig_fixtures.build` 在概率空间里指定
    目标比，`hot` / `short` / 其余（边界）三组因此精确成立。

    金标数字（市热全列 3/4、市热归因 1/3、市短归因 0/1）是**用户研判原文的历史
    记录，一个字不改**；这里只是把夹具按新口径重算，让那组数字在新判据下仍然复现。
    """
    import devig_fixtures

    market = dict(market or MARKET)
    hot, short = list(hot), list(short)
    assert not (set(hot) & set(short)), '同一项不能既是市热又是市短'
    options = list(market)
    edge = [o for o in options if o not in set(hot) | set(short)]
    built = devig_fixtures.build(
        DSA, options, hot=hot, short=short, edge=edge, market=market)
    return built


# --------------------------------------------------------------------------- #
# 金标夹具：用户研判原文【1b】的 5 场，逐场一份 31 全表
# --------------------------------------------------------------------------- #
def golden_matches() -> list[dict]:
    """001~005。每场的市热/市短按**该场自己的**赔率表切，与原文逐项对齐。"""
    return [
        # 周一001 威尼斯 对 萨索洛：实际 2-1 市热；首选 0-0 市热、次选 1-0 市热。
        {'match': '周一001 威尼斯 对 萨索洛', 'actual_score': '2-1', 'result_source': 'api_football',
         'predicted_score': '0-0', 'second_score': '1-0',
         'theo_mkt_31_pack': _pack(['2-1', '0-0', '1-0', '1-1', '2-2'],
                                   ['3-1', '3-0', '0-1', '1-2'])},
        # 周一002 佛罗伦萨 对 卡利亚里：实际 3-1 市热；首选 1-1 市热、次选 0-0 市短。
        {'match': '周一002 佛罗伦萨 对 卡利亚里', 'actual_score': '3-1', 'result_source': 'api_football',
         'predicted_score': '1-1', 'second_score': '0-0',
         'theo_mkt_31_pack': _pack(['3-1', '1-1', '2-1'], ['0-0', '1-0', '0-1'])},
        # 周一003 罗德兹 对 兰斯：实际 0-1 市热；首选 0-0 市短、次选 0-1 市热（次选一致）。
        {'match': '周一003 罗德兹 对 兰斯', 'actual_score': '0-1', 'result_source': 'api_football',
         'predicted_score': '0-0', 'second_score': '0-1',
         'theo_mkt_31_pack': _pack(['0-1', '1-1', '2-1'], ['0-0', '1-0', '2-0'])},
        # 周一004 塞维利亚 对 马拉加：实际 6-1 是缺赔边界（不在竞彩 31 项里）。
        {'match': '周一004 塞维利亚 对 马拉加', 'actual_score': '6-1', 'result_source': 'api_football',
         'predicted_score': '0-0', 'second_score': '0-1',
         'theo_mkt_31_pack': _pack(['0-0', '1-1'], ['0-1', '1-0'])},
        # 周一005 艾华卡 对 摩雷伦斯：实际 4-2 市短；首选 0-0 市短、次选 0-2 市短。
        {'match': '周一005 艾华卡 对 摩雷伦斯', 'actual_score': '4-2', 'result_source': 'api_football',
         'predicted_score': '0-0', 'second_score': '0-2',
         'theo_mkt_31_pack': _pack(['1-1', '2-2'], ['4-2', '0-0', '0-2', '1-0'])},
    ]


@pytest.fixture()
def report() -> dict:
    return ml.build_learning_judgement(golden_matches())


# --------------------------------------------------------------------------- #
# 口径 1：两个分母永久分栏，各自带 (分子/分母=百分比)
# --------------------------------------------------------------------------- #
def test_column_caliber_is_exactly_three_of_four(report) -> None:
    """市热全列 = 3/4=75.00%：001/002/003 落在市热组，005 落在市短组，004 缺赔。"""
    column = report['market_heat_column_hit']
    assert column['hit'] == 3, column
    assert column['denominator'] == 4, column
    assert column['pct'] == pytest.approx(75.0)
    assert column['text'] == '3/4=75.00%', column['text']


def test_score_attribution_hot_is_exactly_one_of_three(report) -> None:
    """市热比分归因 = 1/3=33.33%：只有 003 的次选 0-1 落到实际比分。"""
    hot = report['score_attribution_hit']['hot']
    assert (hot['hit'], hot['denominator']) == (1, 3), hot
    assert hot['text'] == '1/3=33.33%', hot['text']


def test_score_attribution_short_is_exactly_zero_of_one(report) -> None:
    """市短比分归因 = 0/1=0.00%：只有 005 落在市短，首选与次选都没中。"""
    short = report['score_attribution_hit']['short']
    assert (short['hit'], short['denominator']) == (0, 1), short
    assert short['text'] == '0/1=0.00%', short['text']


def test_boundary_or_missing_is_exactly_one(report) -> None:
    """缺赔边界计入数 = 1：004 既不在市热分母、也不在市短分母。"""
    assert report['boundary_or_missing'] == 1, report
    assert report['score_attribution_hit']['hot']['denominator'] == 3
    assert report['score_attribution_hit']['short']['denominator'] == 1
    # 3 + 1 + 1 = 5：两个比分分母 + 缺赔边界 = 全部场次，没有场次凭空多算。
    assert (report['score_attribution_hit']['hot']['denominator']
            + report['score_attribution_hit']['short']['denominator']
            + report['boundary_or_missing']) == 5


def test_both_calibers_appear_in_the_rendered_lines(report) -> None:
    """两条口径在同一段正文里**同时**出现，各带自己的 (分子/分母=百分比)。"""
    text = '\n'.join(report['lines'])
    assert '全列命中：3/4=75.00%' in text, text
    assert '比分归因：市热 1/3=33.33%｜市短 0/1=0.00%' in text, text
    assert '项数兑现：' in text, text
    # 一行版同样同时带各栏（供日志/推文复用），分母不写成同一个命中率。
    one_line = ml.dual_caliber_line(golden_matches())
    assert one_line.startswith('全列命中：3/4=75.00%｜比分归因：市热 1/3=33.33%｜市短 0/1=0.00%｜项数兑现：'), one_line


def test_column_and_score_fields_are_distinct_names(report) -> None:
    """两个口径是**两个字段**，不许同名字段、不许一条顶替另一条。"""
    assert 'market_heat_column_hit' in report
    assert 'score_attribution_hit' in report
    assert report['market_heat_column_hit'] is not report['score_attribution_hit']
    # 全列 75.00% 是分母 4 的口径，比分归因是分母 3 与 1 的口径，数字必须不同。
    assert report['market_heat_column_hit']['denominator'] != (
        report['score_attribution_hit']['hot']['denominator'])


def test_zero_denominator_prints_dash_not_zero_percent() -> None:
    """分母为 0 印 `0/0=—`，不许印 `0.00%`。"""
    empty = ml.build_learning_judgement([])
    assert empty['market_heat_column_hit']['text'] == '0/0=—'
    assert empty['score_attribution_hit']['hot']['text'] == '0/0=—'
    assert empty['score_attribution_hit']['short']['text'] == '0/0=—'
    assert '0.00%' not in '\n'.join(empty['lines']), empty['lines']
    assert ml.ratio_text(0, 0) == '0/0=—'
    assert ml.ratio_text(None, None) == '0/0=—'


# --------------------------------------------------------------------------- #
# 口径 3：首选/次选逐场分写（pick[0].pool / pick[1].pool）
# --------------------------------------------------------------------------- #
GOLDEN_POOLS = {
    '周一001 威尼斯 对 萨索洛': ('市热', '市热'),
    '周一002 佛罗伦萨 对 卡利亚里': ('市热', '市短'),
    '周一003 罗德兹 对 兰斯': ('市短', '市热'),
    '周一004 塞维利亚 对 马拉加': ('市热', '市短'),
    '周一005 艾华卡 对 摩雷伦斯': ('市短', '市短'),
}


def test_every_match_writes_two_independent_pool_fields(report) -> None:
    """逐场两个独立字段，取值与研判原文逐项一致。"""
    rows = {row['match']: row for row in report['rows']}
    assert set(rows) == set(GOLDEN_POOLS), rows
    for match, expected in GOLDEN_POOLS.items():
        picks = rows[match]['pick']
        assert isinstance(picks, list) and len(picks) == 2, picks
        assert (picks[0]['pool'], picks[1]['pool']) == expected, (match, picks)


def test_pool_values_stay_inside_the_four_labels(report) -> None:
    """`pick[N].pool` 只在 市热/市短/不在池/缺源 里，没有「本场方向」这种合并值。"""
    for row in report['rows']:
        for pick in row['pick']:
            assert pick['pool'] in ml.POOL_LABELS, pick
    assert set(ml.POOL_LABELS) == {'市热', '市短', '不在池', '缺源'}
    # 记录里没有「本场方向」合并字段。
    for row in report['rows']:
        assert 'direction' not in row and '本场方向' not in row


def test_steps_name_the_step_and_the_reason(report) -> None:
    """采纳/丢弃必须能定位到 步号 + 步名 + 原因。003 的次选被采纳。"""
    rows = {row['match']: row for row in report['rows']}
    third = rows['周一003 罗德兹 对 兰斯']
    adopt = third['steps'][1]
    assert adopt['step_no'] == 2, adopt
    assert adopt['step_name'], adopt
    assert adopt['action'] == '采纳', adopt
    assert '0-1' in adopt['reason'], adopt
    # 每条步骤三个字段都在，且原因非空。
    for row in report['rows']:
        for step in row['steps']:
            assert step['step_no'] in (1, 2), step
            assert str(step['step_name']).strip(), step
            assert str(step['action']).strip(), step
            assert str(step['reason']).strip(), step


def test_candidate_supplied_pool_label_wins_over_self_classification() -> None:
    """另一路 worker 给的 `pick[N].pool` 存在则以它为准（交接口径）。"""
    rec = dict(golden_matches()[0])
    rec['pick'] = [{'pool': '市短', 'step_no': 3, 'step_name': '只数比较'},
                   {'pool': '不在池'}]
    out = ml.build_learning_judgement([rec])
    picks = out['rows'][0]['pick']
    assert picks[0]['pool'] == '市短', picks
    assert picks[1]['pool'] == '不在池', picks
    assert out['rows'][0]['steps'][0]['step_no'] == 3
    assert out['rows'][0]['steps'][0]['step_name'] == '只数比较'


# --------------------------------------------------------------------------- #
# 口径 2：缺源不补造
# --------------------------------------------------------------------------- #
def test_missing_pack_yields_a_reason_code_and_no_verdict() -> None:
    """没有 31 全表：落 `no_31_pack`，只记缺源不计入，不出名次/差值/命中。"""
    out = ml.classify_score_pool('2-1')
    assert out['pool'] == '缺源', out
    assert out['missing_source'] == ml.MISSING_NO_PACK, out
    assert out['basis'] == 'missing'
    assert out.get('rank') is None and out.get('diff') is None


def test_boundary_score_not_in_31_gets_the_boundary_reason_code() -> None:
    """6-1 不在竞彩 31 项里：`missing_boundary_odds`，不是「不在池」。"""
    pack = _pack(['0-0'], ['0-1'])
    out = ml.classify_score_pool('6-1', pack=pack)
    assert out['pool'] == '缺源', out
    assert out['missing_source'] == ml.MISSING_BOUNDARY_ODDS, out


def test_missing_jingcai_side_gets_its_own_reason_code() -> None:
    """竞彩一侧缺赔：`missing_jingcai`，与「市均缺」不是同一个码。"""
    pack = _pack(['0-0', '1-1'], ['0-1'])
    for row in pack['rows']:
        if row.get('score') == '1-1':
            row['jc_odds_raw'] = None
    out = ml.classify_score_pool('1-1', pack=pack)
    assert out['pool'] == '缺源', out
    assert out['missing_source'] == ml.MISSING_JINGCAI, out


def test_missing_match_is_excluded_and_never_written_as_a_miss(report) -> None:
    """004 的缺源只记原因码：不出组内名次、不出差值、不出命中结论。"""
    rows = {row['match']: row for row in report['rows']}
    missing = rows['周一004 塞维利亚 对 马拉加']
    assert missing['bucket'] == '缺源不计入', missing
    assert missing['missing_source'] == ml.MISSING_BOUNDARY_ODDS, missing
    assert missing['hit'] is False
    text = '\n'.join(ml.format_learning_judgement_lines(golden_matches()))
    line = next(ln for ln in text.splitlines() if '周一004' in ln)
    assert '不在三十一项' in line, line
    assert '缺赔' not in line and '抓取失败' not in line, line
    assert '未中实际比分' not in line, line
    # 缺源场次不印组内第几位、不印差值、不印命中结论。
    assert '组内第' not in line and '市热第' not in line and '市短第' not in line, line
    assert '差 +' not in line and '差 -' not in line and '差+' not in line, line
    assert '命中实际比分' not in line, line


def test_missing_source_counts_are_reported_per_code(report) -> None:
    """原因码逐码计数，不许合成一个「缺数据」。"""
    counts = report['missing_source_counts']
    assert counts.get(ml.MISSING_BOUNDARY_ODDS) == 1, counts
    assert all(code in ml.MISSING_REASON_TEXT for code in counts), counts


def test_zero_fill_never_used_for_a_missing_score() -> None:
    """缺赔的比分绝不拿 0 或默认值顶替：赔率字段如实为 None。"""
    pack = _pack(['0-0'], ['0-1'])
    for row in pack['rows']:
        if row.get('score') == '3-3':
            row['market_odds_raw'] = None
    out = ml.classify_score_pool('3-3', pack=pack)
    assert out['market_odds'] is None, out
    assert out['jc_odds'] is not None, out
    assert out['missing_source'] == ml.MISSING_BOUNDARY_ODDS, out


# --------------------------------------------------------------------------- #
# 边界：同值处理会直接改变分母
# --------------------------------------------------------------------------- #
def test_both_pools_empty_counts_as_missing_source_not_a_direction() -> None:
    """两套分布全空（全部同价）：走「缺源不计入」，不落进任一方向。"""
    flat = _pack([])
    out = ml.classify_score_pool('0-0', pack=flat)
    assert out['pool'] == '缺源', out
    assert out['missing_source'] == ml.MISSING_EMPTY_POOLS, out
    report = ml.build_learning_judgement([
        {'match': 'E1', 'actual_score': '0-0', 'result_source': 'api_football', 'predicted_score': '0-0',
         'second_score': '1-0', 'theo_mkt_31_pack': flat},
    ])
    assert report['boundary_or_missing'] == 1, report
    assert report['score_attribution_hit']['hot']['denominator'] == 0
    assert report['score_attribution_hit']['short']['denominator'] == 0
    # 全价 31 表仍在，所以全列口径这一场是「可判定但未命中」，不是缺源。
    assert report['market_heat_column_hit']['denominator'] == 1
    assert report['market_heat_column_hit']['hit'] == 0


def test_equal_pool_sizes_keep_the_item_in_its_own_group() -> None:
    """市短只数 == 市热只数（2:2）：归属仍按各项自己的差，不靠只数裁决。"""
    pack = _pack(['1-1', '2-2'], ['0-0', '1-0'])
    hot = ml.classify_score_pool('1-1', pack=pack)
    short = ml.classify_score_pool('0-0', pack=pack)
    assert hot['pool'] == '市热', hot
    assert short['pool'] == '市短', short
    assert hot['rank'] is not None and short['rank'] is not None


def test_boundary_items_stay_out_of_both_pools() -> None:
    """边界项仍落「不在池」：它既不在市热也不在市短。

    原用例构造「只有市热、市短为空」。去水口径下**一侧为空时不可能有精确边界**
    （见 `tests/devig_fixtures.py` 的推导：需要 α·P_市热 = β·P_市短），所以改成
    两侧各给一项；断言对象（边界项落「不在池」）不变。
    """
    pack = _pack(['1-1', '2-2'], ['0-1'])
    assert ml.classify_score_pool('1-1', pack=pack)['pool'] == '市热'
    assert ml.classify_score_pool('0-1', pack=pack)['pool'] == '市短'
    assert ml.classify_score_pool('0-0', pack=pack)['pool'] == '不在池'


def test_size_difference_of_one_does_not_reassign_an_item() -> None:
    """只数差为 1（3 热 / 2 短）：边界项（差恰 0）仍然两边都不进。"""
    pack = _pack(['1-1', '2-2', '2-1'], ['0-0', '1-0'])
    for score in ('3-3', '5-0'):
        out = ml.classify_score_pool(score, pack=pack)
        assert out['pool'] == '不在池', (score, out)


def test_summary_scores_are_classified_without_raising() -> None:
    """`胜其它 / 平其它 / 负其它` 是合法格：分类不抛。

    这三个汇总格进球数按 99 计，分类器把它们剔出市热和市短，所以落在「不在池」，
    不能再按夹具里写下的那一侧去要求市热或市短。
    """
    pack = _pack(['1-1', '0-0'], ['1-0', '0-1'])
    for score in ('胜其它', '平其它', '负其它'):
        out = ml.classify_score_pool(score, pack=pack)
        assert out['pool'] in ml.POOL_LABELS, (score, out)
        assert out['pool'] == '不在池', (score, out)


# --------------------------------------------------------------------------- #
# 纯函数与禁令
# --------------------------------------------------------------------------- #
def test_classifier_is_pure_and_additive() -> None:
    """分类与聚合都是纯函数：不写文件、不改入参、不写预测字段。"""
    matches = golden_matches()
    snapshot = [(rec.get('predicted_score'), rec.get('second_score')) for rec in matches]
    packs = [rec['theo_mkt_31_pack'] for rec in matches]
    rows_before = [list(pack['rows']) for pack in packs]
    ml.build_learning_judgement(matches)
    ml.format_learning_judgement_lines(matches)
    for rec, before, pack, pack_before, rows in zip(matches, snapshot, packs, packs, rows_before):
        assert (rec.get('predicted_score'), rec.get('second_score')) == before
        assert rec['theo_mkt_31_pack'] is pack_before
        # 31 表本身不被改写（行内容逐项相同）。
        assert rec['theo_mkt_31_pack']['rows'] == rows


def test_no_cheapest_odds_ordering_in_the_classifier() -> None:
    """禁令：归属判据里不许出现「只取市均赔率最低」这类排序逻辑。"""
    source = (ROOT / 'blade_ml_engine.py').read_text(encoding='utf-8')
    start = source.index('def classify_score_pool(')
    end = source.index('def learn_match_after_result(')
    body = source[start:end]
    for banned in ('市均赔率最低', 'market_odds_min', 'sort(key=lambda r: r["market"',
                   "sort(key=lambda r: r['market'"):
        assert banned not in body, banned
    assert 'split_hot_short' not in body or 'attribute_actual_score' in body


def test_classifier_delegates_to_the_single_attribution_entry() -> None:
    """判据唯一：分类不重写 `diff > 0`，只问 `attribute_actual_score`。"""
    source = (ROOT / 'blade_ml_engine.py').read_text(encoding='utf-8')
    start = source.index('def classify_score_pool(')
    end = source.index('def _match_pack(')
    body = source[start:end]
    assert 'attribute_actual_score' in body, body
    assert 'diff > 0' not in body and 'diff < 0' not in body, body
    assert 'diff_exact' not in body, body
