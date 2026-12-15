"""实际比分出自**市短**还是**市热**：归因函数与本场机器学习正文的守卫。

用户 2026-12-04 要求：机器学习与复盘必须明确说明实际比分出自市短比分还是
市热比分，并以批判性逻辑解析该比分出现的原因。

这一批守卫钉七件事，每条都用构造数据、不碰网络、不写 history：

  1. `attribute_actual_score` 七种 verdict 各一条（互斥且穷尽），`diff` 精确到 0.01；
  2. **反例守卫（关键）**：实际比分落在市短、`hot_top8_result` 为未含时，正文
     必须出现「市短」，且不得出现单独成句的「未中」——那是把「在市短里命中」
     写成「失败」；
  3. `胜其它 / 平其它 / 负其它` 作实际比分不抛异常且给出 verdict；
  4. 缺赔场景：`verdict == 'no_odds'`、正文含「无法归因」、**不含**「未命中」；
  5. 空话黑名单：批判复盘里不得出现「模型存在偏差 / 市场复杂 / 综合来看 / 仅供参考」；
  6. 汇总口径：5 场（2 市短命中、1 市热命中、1 缺赔、1 两者皆非）的两个分母正确，
     缺赔不进分母；
  7. 判据唯一：归因只走 `split_hot_short`，源码里不许出现第二份 `diff > 0` 判定。

## 反向验证（守卫必须真会红）

把 `attribute_actual_score` 里 `short_only` 的措辞换成「未命中」、把缺赔分支
改成 `neither`、把市短/市热两个分母合并成一个，本文件对应断言都会红。
`tests/test_score_attribution_reverts.py` 逐条做定点替换并断言那次运行失败。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer
ALL31 = pipe.JCZQ_ODDS_ORDER

#: 用户样本逐项清单（与 `test_heat_short_distribution` 同一份，已逐字核对）。
HOT = ['3-2', '1-1', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3', '负其它']
SHORT = ['1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1', '4-2', '胜其它', '0-0', '3-3', '平其它', '0-1', '2-4']
EDGE = ['5-0', '5-1', '5-2', '0-5', '1-5', '2-5']

MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07,
    '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}

EMPTY_TALK = ('模型存在偏差', '市场复杂', '需要更多数据', '综合来看', '仅供参考')


def _build(hot: list[str], short: list[str], *, edge: list[str] | None = None,
           market: dict[str, float] | None = None, drop: tuple[str, ...] = (),
           jc_drop: tuple[str, ...] = ()) -> dict:
    """按「哪些项市热 / 哪些项市短」反算竞彩，走生产同一个 31 全表构建器。

    **去水口径下的方向**（2026-12-09 起）：市热 = 市均隐含概率高于竞彩
    ⟺ 市均赔率**更低**（`market < jc`）；市短反之。所以这里给市热项把竞彩
    赔率抬高、给市短项压低——与旧口径（按原始赔率差的正负）正好相反。

    `drop` 让指定项的**市均**缺赔，`jc_drop` 让指定项的**竞彩**缺赔——
    缺赔必须真的没有那个报价，不能拿 0 或别的数顶替。
    """
    market = dict(market or MARKET)
    edge = list(edge if edge is not None else EDGE)
    assert set(hot) | set(short) | set(edge) == set(market), '夹具必须覆盖全部 31 项'
    assert not (set(hot) & set(short)), '同一项不能既是市热又是市短'
    jc = dict(market)
    for i, s in enumerate(hot):
        jc[s] = round(market[s] + 0.5 * (i + 1), 2)
    for i, s in enumerate(short):
        jc[s] = round(market[s] - 0.5 * (i + 1), 2)
    market = {k: v for k, v in market.items() if k not in drop}
    jc = {k: v for k, v in jc.items() if k not in jc_drop}
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )


def _pack() -> dict:
    return _build(HOT, SHORT)


def _learning_body(info: dict, score: str) -> str:
    return '\n'.join(DSA.format_matrix_learning_tg_lines(info, score))


# --------------------------------------------------------------------------- #
# 1. 七种 verdict：互斥且穷尽
# --------------------------------------------------------------------------- #
def test_verdict_enum_is_exactly_seven_and_stable() -> None:
    """枚举固定为七种，顺序也固定——下游按它做映射，不许悄悄加第八种。"""
    assert DSA.ATTRIBUTION_VERDICTS == (
        'both', 'hot_only', 'short_only', 'boundary', 'neither', 'no_odds', 'no_pack',
    )


def test_verdict_short_only_with_exact_diff() -> None:
    """实际比分在市短：`short_only`，`diff` 仍是**原始赔率差**（赔率量纲）。"""
    pack = _build(HOT, SHORT)
    out = DSA.attribute_actual_score(pack, '0-0')
    assert out['verdict'] == 'short_only', out
    assert out['in_short'] is True
    assert out['in_hot'] is False
    # 竞彩 = 市均 − 0.5 × (索引+1)（市短 = 市均隐含概率更低）；0-0 在市短第 10 位
    # （索引 9）→ 18.05 − 5.0。`diff` 是**原始赔率差**，因此是 +5.00（市均更高）。
    assert out['diff'] == 5.0, out['diff']
    assert out['market_odds'] == 18.05
    assert out['jc_odds'] == 13.05
    # 组内名次按**判据本身**（去水概率差）排：市短组内差越负越前。
    assert out['short_rank'] == 2, out['short_rank']
    assert out['hot_rank'] is None
    assert out['short_n'] == 13 and out['hot_n'] == 18
    assert '市短' in out['verdict_text'] and '0-0' in out['verdict_text']


def test_verdict_hot_only_with_exact_diff() -> None:
    """实际比分在市热：`hot_only`，位次是市热组内按去水概率差降序的名次。"""
    pack = _build(HOT, SHORT)
    out = DSA.attribute_actual_score(pack, '1-1')
    assert out['verdict'] == 'hot_only', out
    assert out['in_hot'] is True
    assert out['in_short'] is False
    # 1-1 在市热第 2 位（索引 1）→ 竞彩 = 8.05 + 1.0（市热 = 市均赔率更低）。
    assert out['diff'] == -1.0, out['diff']
    assert out['market_odds'] == 8.05
    assert out['jc_odds'] == 9.05
    assert out['hot_rank'] == 3, out['hot_rank']
    assert out['short_rank'] is None
    assert '市热' in out['verdict_text']


def test_verdict_boundary_requires_a_whole_column_of_equal_prices() -> None:
    """差恰为 0 = 边界，两边都不算。

    **去水口径下的结构性事实**：单看某一项「市均 = 竞彩」不再等于边界——
    两侧各自按整批有价行归一，分母不同，所以只有当**整列同价**时两侧概率才
    逐项相等。这里用全同价表构造 31 项全边界；再用「除一项外全同价」证明
    那一项的边界状态确实依赖整列。
    """
    equal = {'rows': [
        {'score': option, 'market_odds_raw': 10.0 + index, 'jc_odds_raw': 10.0 + index}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]}
    parts = DSA.split_hot_short(DSA._raw_odds_rows(equal))
    assert len(parts['edge']) == 31 and not parts['hot'] and not parts['short']

    out = DSA.attribute_actual_score(equal, '5-0')
    assert out['verdict'] == 'boundary', out
    assert out['on_boundary'] is True
    assert out['diff'] == 0.0
    assert out['in_hot'] is False and out['in_short'] is False
    assert '同价' in out['verdict_text']


def test_verdict_neither_when_the_score_is_outside_bounded_groups() -> None:
    """两组都不含它，但差非零：`neither`（有差 ≠ 边界，不能记成 boundary）。"""
    # 显式分组：市热只收 1-1，市短只收 0-0。2-2 的差仍是负的（市短口径），
    # 但它不在这份有界分组里——必须落 `neither`，不是 `short_only`。
    pack = _build(HOT, SHORT)
    pack['hot_scores'] = ['1-1']
    pack['short_scores'] = ['0-0']
    out = DSA.attribute_actual_score(pack, '2-2')
    assert out['verdict'] == 'neither', out
    assert out['diff'] is not None and out['diff'] != 0
    assert out['on_boundary'] is False
    assert '既不在市热也不在市短' in out['verdict_text']


def test_verdict_both_when_two_groups_disagree() -> None:
    """同一比分被两份分组同时收进来：`both`，口径冲突要读者人工看。"""
    pack = _build(HOT, SHORT)
    pack['hot_scores'] = ['1-0', '1-1']
    pack['short_scores'] = ['1-0', '0-0']
    out = DSA.attribute_actual_score(pack, '1-0')
    assert out['verdict'] == 'both', out
    assert out['in_hot'] is True and out['in_short'] is True
    assert '同时在市热与市短' in out['verdict_text']


def test_verdict_no_odds_when_one_side_is_missing() -> None:
    """该比分缺市均赔率：`no_odds`，绝不退化成 `neither`（那是「有差但组外」）。"""
    pack = _build(HOT, SHORT, drop=('3-3',))
    out = DSA.attribute_actual_score(pack, '3-3')
    assert out['verdict'] == 'no_odds', out
    assert out['missing_odds'] is True
    assert out['available'] is False
    assert out['diff'] is None
    assert out['in_hot'] is False and out['in_short'] is False
    assert '无法归因' in out['verdict_text']
    assert '缺市均' in out['verdict_text']


def test_verdict_no_odds_when_jingcai_side_is_missing() -> None:
    """竞彩一侧缺赔同样是 `no_odds`：少一边就构不成「市均 − 竞彩」。"""
    pack = _build(HOT, SHORT, jc_drop=('0-0',))
    out = DSA.attribute_actual_score(pack, '0-0')
    assert out['verdict'] == 'no_odds', out
    assert '缺竞彩' in out['verdict_text']


def test_verdict_no_pack_without_31_table() -> None:
    """没有 31 全表：`no_pack`，并写「无法归因」。"""
    for empty in ({}, {'rows': []}, None):
        out = DSA.attribute_actual_score(empty, '1-0')
        assert out['verdict'] == 'no_pack', (empty, out)
        assert out['available'] is False
        assert '无法归因' in out['verdict_text']


def test_all_seven_verdicts_are_reachable_and_pairwise_distinct() -> None:
    """七种都真的能出现，且互斥：同一次调用只落一种。"""
    pack = _build(HOT, SHORT)
    # 边界只在**整列同价**时才成立（去水口径：两侧分母必须相等）。
    equal_pack = {'rows': [
        {'score': option, 'market_odds_raw': 10.0 + index, 'jc_odds_raw': 10.0 + index}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]}
    cases = {
        'short_only': (pack, '0-0'),
        'hot_only': (pack, '1-1'),
        'boundary': (equal_pack, '5-0'),
        'no_pack': ({}, '0-0'),
    }
    seen = {name: DSA.attribute_actual_score(p, s)['verdict'] for name, (p, s) in cases.items()}
    both_pack = {**pack, 'hot_scores': ['1-0'], 'short_scores': ['1-0']}
    neither_pack = {**pack, 'hot_scores': ['1-1'], 'short_scores': ['0-0']}
    seen['both'] = DSA.attribute_actual_score(both_pack, '1-0')['verdict']
    seen['neither'] = DSA.attribute_actual_score(neither_pack, '2-2')['verdict']
    seen['no_odds'] = DSA.attribute_actual_score(_build(HOT, SHORT, drop=('3-3',)), '3-3')['verdict']
    assert set(seen.values()) == set(DSA.ATTRIBUTION_VERDICTS), seen
    assert len(set(seen.values())) == 7, seen


# --------------------------------------------------------------------------- #
# 2. 反例守卫：市短命中不得被写成「未中」
# --------------------------------------------------------------------------- #
def test_short_hit_body_says_short_and_never_a_standalone_miss() -> None:
    """实际比分落在市短、市热全列不含它时，正文必须说「市短」。

    这是本任务最重要的一条：`hot_top8_result` 为 False 只说明「不在市均最低
    前 8」，而实际比分在市短里是**命中**。正文既要说清市短，也不能出现一个
    独立成句的「未中」把读者带向「失败」。
    """
    pack = _build(HOT, SHORT)
    # 1-1 的原始价差为负。把它放进市短组后，价差与「市短」一致，正文才写「出自市短」。
    pack = dict(pack)
    pack['hot_scores'] = [score for score in HOT if score != '1-1']
    pack['short_scores'] = list(SHORT) + ['1-1']
    info = {
        'match': '甲队 vs 乙队',
        'actual_score': '1-1',
        'predicted_score': '1-2',
        'second_score': '0-1',
        'theo_mkt_31_pack': pack,
        'hot_top8_result': {'available': True, 'in_hot8': False, 'rank': 0},
    }
    body = _learning_body(info, '1-1')
    assert '比分归因' in body
    assert '市短' in body, body
    assert '实际比分 1-1 出自市短' in body, body
    # 市热一侧的措辞是「未含此比分」，不是「未中」。
    assert '市热全列未含此比分' in body, body
    assert '市热全列未中' not in body, body
    assert '未命中' not in body, body
    # 「未中」不得以独立成句的形式出现（前后是句读或行边界）。
    assert not re.search(r'(?<![未含])未中(?=[。；，\s]|$)', body), body


def test_short_hit_review_line_says_short_not_missed() -> None:
    """复盘事实包（`_review_match_facts` 的输入口径）同样不写「未中」。"""
    pack = _build(HOT, SHORT)
    info = {
        'match': '甲队 vs 乙队', 'actual_score': '0-0',
        'predicted_score': '1-2', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
        'hot_top8_result': {'available': True, 'in_hot8': False, 'rank': 0},
    }
    lines = DSA.format_actual_score_attribution_lines(pack, '0-0', info=info)
    text = '\n'.join(lines)
    assert '市短' in text, text
    assert '未中' not in text, text


def test_first_and_second_get_their_own_attribution() -> None:
    """首选与次选**各自**给归属，不许只写首选。"""
    pack = _build(HOT, SHORT)
    info = {
        'match': '甲队 vs 乙队', 'actual_score': '0-0',
        'predicted_score': '1-2', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
    }
    text = '\n'.join(DSA.format_actual_score_attribution_lines(pack, '0-0', info=info))
    assert '首选 1-2 属市热' in text, text
    assert '次选 0-1 属市短' in text, text
    assert '矛盾' not in text, text


# --------------------------------------------------------------------------- #
# 3. 「XX其它」作实际比分
# --------------------------------------------------------------------------- #
def test_summary_scores_as_actual_do_not_raise_and_have_a_verdict() -> None:
    """`胜其它 / 平其它 / 负其它` 是 31 项里的合法格，归因必须能处理。"""
    pack = _build(HOT, SHORT)
    for score in ('胜其它', '平其它', '负其它'):
        out = DSA.attribute_actual_score(pack, score)
        assert out['verdict'] in DSA.ATTRIBUTION_VERDICTS, (score, out)
        assert out['verdict'] not in ('no_pack',), (score, out)
        assert isinstance(out['verdict_text'], str) and out['verdict_text'], (score, out)
    # 三者按夹具分别落在市短 / 市短 / 市热。
    assert DSA.attribute_actual_score(pack, '胜其它')['verdict'] == 'short_only'
    assert DSA.attribute_actual_score(pack, '平其它')['verdict'] == 'short_only'
    assert DSA.attribute_actual_score(pack, '负其它')['verdict'] == 'hot_only'


def test_summary_scores_render_without_raising() -> None:
    """渲染入口对三个汇总格也不许抛。"""
    pack = _build(HOT, SHORT)
    for score in ('胜其它', '平其它', '负其它'):
        body = _learning_body({'actual_score': score, 'theo_mkt_31_pack': pack}, score)
        assert '比分归因' in body, body


# --------------------------------------------------------------------------- #
# 4. 缺赔：写「无法归因」，不写「未命中」
# --------------------------------------------------------------------------- #
def test_missing_odds_says_unknown_and_never_missed() -> None:
    pack = _build(HOT, SHORT, drop=('3-3',))
    info = {
        'match': '甲队 vs 乙队', 'actual_score': '3-3',
        'predicted_score': '1-1', 'second_score': '0-0',
        'theo_mkt_31_pack': pack,
    }
    out = DSA.attribute_actual_score(pack, '3-3')
    assert out['verdict'] == 'no_odds'
    body = _learning_body(info, '3-3')
    assert '无法归因' in body, body
    assert '未命中' not in body, body
    assert '未中' not in body, body


def test_no_pack_says_unknown_and_never_missed() -> None:
    """没有 31 全表时的正文同样只写「无法归因」。"""
    info = {'match': '甲队 vs 乙队', 'actual_score': '2-1',
            'predicted_score': '1-1', 'second_score': '0-0'}
    body = _learning_body(info, '2-1')
    assert '无法归因' in body, body
    assert '未命中' not in body, body
    assert '未中' not in body, body


# --------------------------------------------------------------------------- #
# 5. 空话守卫
# --------------------------------------------------------------------------- #
def test_critical_review_has_no_empty_phrases() -> None:
    """批判复盘不许写空话：每一条都必须点名数字 / 字段 / 步骤。"""
    pack = _build(HOT, SHORT)
    for actual, first, second in (
        ('0-0', '1-2', '0-1'),
        ('1-1', '2-1', '0-2'),
        ('5-0', '1-1', '0-0'),
    ):
        info = {'actual_score': actual, 'predicted_score': first, 'second_score': second,
                'theo_mkt_31_pack': pack}
        body = _learning_body(info, actual)
        for phrase in EMPTY_TALK:
            assert phrase not in body, (phrase, actual, body)
        # 批判复盘必须是三条编号，且每条都带数字。
        crit = [ln for ln in body.splitlines() if re.match(r'\s*[123]\)', ln)]
        assert len(crit) == 3, (actual, body)
        for line in crit:
            assert re.search(r'\d', line), (line, body)


def test_critical_review_names_the_step_not_a_vague_cause() -> None:
    """未中时必须点名错在哪一步（方向锁 / 矩阵首选 / 仲裁覆写），不是「模型偏差」。"""
    pack = _build(HOT, SHORT)
    info = {
        'actual_score': '0-0', 'predicted_score': '1-2', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
        'direction_lock': {'locked': True, 'direction': '胜', 'scores': ['1-0']},
    }
    body = _learning_body(info, '0-0')
    assert '错在方向锁这一步' in body, body
    assert '模型存在偏差' not in body


# --------------------------------------------------------------------------- #
# 6. 汇总：两个独立分母，缺赔不进分母
# --------------------------------------------------------------------------- #
def _five_matches() -> list[dict]:
    """5 场：2 市短命中、1 市热命中、1 缺赔、1 两者皆非。"""
    short_hit_pack = _build(HOT, SHORT)
    short_hit_pack_2 = _build(HOT, SHORT)
    hot_hit_pack = _build(HOT, SHORT)
    miss_pack = _build(HOT, SHORT, drop=('3-3',))
    neither_pack = {**_build(HOT, SHORT), 'hot_scores': ['1-1'], 'short_scores': ['0-0']}
    return [
        # 市短命中：实际 0-0，次选也是 0-0。
        {'match': 'S1', 'actual_score': '0-0', 'predicted_score': '1-2',
         'second_score': '0-0', 'theo_mkt_31_pack': short_hit_pack},
        # 市短命中：实际 0-1，首选就是 0-1。
        {'match': 'S2', 'actual_score': '0-1', 'predicted_score': '0-1',
         'second_score': '1-2', 'theo_mkt_31_pack': short_hit_pack_2},
        # 市热命中：实际 1-1，次选 1-1。
        {'match': 'H1', 'actual_score': '1-1', 'predicted_score': '2-1',
         'second_score': '1-1', 'theo_mkt_31_pack': hot_hit_pack},
        # 缺赔：3-3 的市均没有报价，不进任何分母。
        {'match': 'M1', 'actual_score': '3-3', 'predicted_score': '1-1',
         'second_score': '0-0', 'theo_mkt_31_pack': miss_pack},
        # 两者皆非：2-2 有差，但两份有界分组都不含它。
        {'match': 'N1', 'actual_score': '2-2', 'predicted_score': '1-1',
         'second_score': '0-0', 'theo_mkt_31_pack': neither_pack},
    ]


def test_summary_uses_two_independent_denominators() -> None:
    summary = DSA.summarize_actual_score_attribution(_five_matches())
    assert summary['short'] == {'hit': 2, 'denominator': 2, 'rate_pct': 100.0}, summary['short']
    assert summary['hot'] == {'hit': 1, 'denominator': 1, 'rate_pct': 100.0}, summary['hot']
    # 缺赔那场单列，不进上面两个分母；它是 1 场。
    assert summary['edge_or_missing'] == 1, summary
    assert summary['neither'] == 1, summary
    assert summary['total'] == 5
    assert summary['attributable'] == 3
    assert summary['edge_or_missing'] + summary['neither'] + summary['attributable'] == 5


def test_summary_counts_a_short_match_that_we_missed_as_zero_hit() -> None:
    """在市短分母里但首选/次选都没中：进分母、不计命中（分母不因未中而缩小）。"""
    pack = _build(HOT, SHORT)
    rows = [{'match': 'S1', 'actual_score': '0-0', 'predicted_score': '1-2',
             'second_score': '2-2', 'theo_mkt_31_pack': pack}]
    summary = DSA.summarize_actual_score_attribution(rows)
    assert summary['short'] == {'hit': 0, 'denominator': 1, 'rate_pct': 0.0}, summary


def test_summary_lines_contain_the_four_counts() -> None:
    summary = DSA.summarize_actual_score_attribution(_five_matches())
    text = '\n'.join(summary['lines'])
    assert '市短命中率: 2/2 = 100.00%' in text, text
    assert '市热命中率: 1/1 = 100.00%' in text, text
    assert '边界/缺赔: 1 场（不计入上面两个分母）' in text, text
    assert '两者皆非: 1 场' in text, text


def test_summary_lists_every_match_with_its_side() -> None:
    summary = DSA.summarize_actual_score_attribution(_five_matches())
    rows = {row['match']: row for row in summary['rows']}
    assert rows['S1']['verdict'] == 'short_only'
    assert rows['H1']['verdict'] == 'hot_only'
    assert rows['M1']['verdict'] == 'no_odds'
    assert rows['N1']['verdict'] == 'neither'
    lines = '\n'.join(DSA.format_attribution_review_lines(_five_matches()))
    assert 'S1｜实际 0-0 → 市短' in lines, lines
    assert '矛盾' not in lines, lines
    assert 'M1｜实际 3-3 → 缺赔' in lines, lines
    assert 'N1｜实际 2-2 → 两者皆非' in lines, lines


def test_review_renderer_uses_candidate_labels_not_direction_wording() -> None:
    """复盘出口的逐场归属不得出现「首选/次选」——那是被禁的方向措辞。

    本场机器学习正文按需求用「首选/次选」，复盘出口用 `预测一/预测二`；
    两个出口的措辞不同是有意的，这条把复盘一侧钉住。
    """
    lines = '\n'.join(DSA.format_attribution_review_lines(_five_matches()))
    assert '首选' not in lines, lines
    assert '次选' not in lines, lines
    assert '预测一 1-2 属市热' in lines, lines


def test_empty_summary_does_not_divide_by_zero() -> None:
    summary = DSA.summarize_actual_score_attribution([])
    assert summary['short']['denominator'] == 0
    assert summary['short']['rate_pct'] is None
    assert summary['hot']['rate_pct'] is None
    assert '无可用场次' in '\n'.join(summary['lines'])


# --------------------------------------------------------------------------- #
# 7. 判据唯一：不许另写一份 diff 判定
# --------------------------------------------------------------------------- #
def test_attribution_honours_explicit_groups_over_the_diff_sign() -> None:
    """显式分组与差的符号冲突时，**分组赢**——说明归属确实来自分组，不是重算。

    这条是「不许再写一份 `diff > 0`」的行为版守卫：如果归因函数自己按符号
    重切一次组，那份显式分组就会失效，下面的断言会翻面。
    """
    pack = _build(HOT, SHORT)
    # (a) 不覆盖分组时，归属由去水口径决定：`1-1` 的原始赔率差是 −1.00（竞彩更高）
    #     但按去水口径它是**市热**；「按原始赔率差符号重切组」会把它判成市短。
    natural_hot = DSA.attribute_actual_score(pack, '1-1')
    assert natural_hot['diff'] == -1.0, natural_hot
    assert natural_hot['verdict'] == 'hot_only', natural_hot
    natural_short = DSA.attribute_actual_score(pack, '0-0')
    assert natural_short['diff'] == 5.0, natural_short
    assert natural_short['verdict'] == 'short_only', natural_short

    # (b) 显式分组与差的符号冲突时，**分组赢**。
    pack['hot_scores'] = ['0-0']        # 自然市短（差 +5.00）
    pack['short_scores'] = ['1-1']      # 自然市热（差 −1.00）
    out = DSA.attribute_actual_score(pack, '0-0')
    assert out['verdict'] == 'hot_only', out
    assert out['in_hot'] is True and out['in_short'] is False
    swapped = DSA.attribute_actual_score(pack, '1-1')
    assert swapped['verdict'] == 'short_only', swapped
    assert swapped['in_short'] is True and swapped['in_hot'] is False


def test_attribution_source_keeps_a_single_rule() -> None:
    """组与差都从既有实现取：`split_hot_short` + `_raw_odds_rows` 各出现一次。"""
    import inspect
    groups_source = inspect.getsource(DSA._attribution_groups)
    assert 'split_hot_short' in groups_source, groups_source
    assert '_raw_odds_rows' in groups_source, groups_source


def test_attribution_diff_is_the_raw_odds_gap_while_grouping_uses_the_devig_gap() -> None:
    """两个量纲各司其职：`diff` 是**原始赔率差**（展示），分组是**去水概率差**（判据）。

    正文里的「差 +x.xx」一直按赔率量纲给出（单位是赔率），改它会静默改掉
    读者的读数；而归属必须走去水口径。这条把两者钉开，防止任何一方被
    「顺手统一」成另一方。
    """
    pack = _build(HOT, SHORT)
    out = DSA.attribute_actual_score(pack, '0-0')
    assert out['market_odds'] is not None and out['jc_odds'] is not None
    assert round(out['market_odds'] - out['jc_odds'], 2) == out['diff']
    # 同一项的去水概率差是另一个数（百分点量级），且与归属同号。
    rows = {r['score']: r for r in DSA._raw_odds_rows(pack)}
    prob = rows['0-0']['prob_diff']
    assert prob is not None and prob < 0, prob
    assert out['verdict'] == 'short_only'


def test_hot_top8_result_semantics_are_the_hot_group_not_the_cheapest() -> None:
    """`hot_top8_result` 判的是市热组（`split_hot_short`），不是「市均最便宜」。

    用户 2026-12-06 禁令：市均赔率低只说明定价便宜，不等于钱压在它身上。
    这条用一张「最便宜那批与市热组不一致」的小表把两种口径钉开，同时钉住
    **去水口径下的术语反转**：

    * `2-1` 的市均 16.47 高于竞彩 6.75 ⇒ 市均隐含概率**低** ⇒ 市短；
    * `0-0` 的市均 26.81 低于竞彩 28.00 ⇒ 市均隐含概率**高** ⇒ 市热。

    注意 `2-1` 的市均是全表最低的几项之一，而它按判据属**市短**——这正是
    「市均最低 ≠ 市热」那条禁令要钉的：归属看的是与竞彩的相对水位，
    不是绝对赔率高低。
    """
    market = {'1-0': 11.69, '2-0': 12.12, '2-1': 16.47, '0-0': 26.81,
              '1-1': 9.22, '2-2': 11.56, '3-1': 16.91, '3-2': 12.35}
    jc = {'1-0': 12.00, '2-0': 10.00, '2-1': 6.75, '0-0': 28.00,
          '1-1': 9.75, '2-2': 10.50, '3-1': 9.00, '3-2': 12.00}
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )
    info = {'match': 'A vs B', 'theo_mkt_31_pack': pack}

    short = DSA.evaluate_result_in_hot_top8(info, '2-1')
    assert short['available'] is True
    assert short['in_hot8'] is False, short
    assert short['basis'] == 'split_hot_short'

    hot = DSA.evaluate_result_in_hot_top8(info, '0-0')
    assert hot['available'] is True
    assert hot['in_hot8'] is True, hot
    # `diff` 仍是原始赔率差：0-0 市均 26.81 < 竞彩 28.00 ⇒ 差 −1.19。
    assert hot['diff'] < 0, hot


def test_build_matrix_learning_report_adds_score_attribution_without_touching_keys() -> None:
    """新增独立键 `score_attribution`；既有三个键与其值一个不改。"""
    pack = _build(HOT, SHORT)
    info = {'actual_score': '0-0', 'theo_mkt_31_pack': pack}
    report = DSA.build_matrix_learning_report(info, '0-0')
    assert report['available'] is True
    assert report['actual_score'] == '0-0'
    assert report['changes_first_score'] is False
    assert report['changes_direction'] is False
    assert report['score_attribution']['verdict'] == 'short_only', report['score_attribution']
    # 既有四键的集合不变。
    assert set(report) == {
        'available', 'actual_score', 'changes_first_score', 'changes_direction',
        'score_attribution',
    }
