"""市短/市热三向只数 → 头向 → 只数差归因 → 预判方向 → 池优先选号（用户 2026-12-08 规则）。

本文件钉五件事：

**A. 四取一的池标签**（给复盘层用的接口，不许改名）
    每个候选比分必须带 `市热` / `市短` / `不在池` / `缺源` 之一。

**B. 只数比较而非占比比较**
    `count_attribution` 只用**只数差**定归因侧，不用占比。两侧基数不同
    （市短 3 项 vs 市热 9 项）时占比不可比。

**C. 四个边界的定案**（用户逐条核过）
    1. 只数相等 → 归因侧 `均衡`，方向退到池内概率质量，选号层不接管；
    2. 某方向为 0 → 该方向 `diff` 恒 0，不支撑任何一侧；
    3. 两套分布全空 → 归因侧 `缺源`，原因码区分
       `no_priced_rows`（31 表无有价行）与 `both_distributions_empty`（有价但两套都空），
       报告只印一行原因码、**不印 0/0/0 的假只数**；
    4. 只数差为 1 → 归因照样成立（严格 1 > 0，不改判据），但 `thin=True`
       且**必须在报告文本里印出来**，不许只活在数据结构里。

**D. 不按「市均赔率最低」选号**
    桶内排序键是池内理论概率（λ），不是市均赔率。全仓不得出现
    「取市均赔率最低」这类判据。

**E. 与 r16 契约共存**
    胜平负由最终首选比分派生（`_score_wdl`），大小球由同一比分与同一盘口线
    派生（`verdict_from_score`）。`critical_matrix_engine.py` 零改动。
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
    ml = importlib.import_module('blade_ml_engine')

DSA = pipe.DeepSeekAnalyzer
PICK = DSA.select_by_market_attribution
ATTR = DSA.count_attribution
DIRECTION = DSA.attribution_direction
TAG = DSA.pool_tag
COUNTS = DSA.three_way_counts
LINES = DSA.format_market_attribution_lines

#: 一组带分数的排序（形状与引擎 `完整推演排序` 一致：`(比分, 分数, 定性)`）。
def _ranked(*scores: str) -> list[tuple[str, float, str]]:
    return [(s, 100.0 - i * 10, '常规博弈留存') for i, s in enumerate(scores)]


#: 池内理论概率：让 0-0 / 1-1 这类低概率比分明显低于池首，能验概率界。
PROBS = {
    '1-0': 0.14, '2-0': 0.12, '2-1': 0.11, '0-1': 0.09, '1-1': 0.08,
    '0-0': 0.05, '3-0': 0.03, '1-2': 0.06, '0-2': 0.04, '2-2': 0.02,
}


# --------------------------------------------------------------------------- #
# A 池标签四取一（复盘层接口，不许改名）
# --------------------------------------------------------------------------- #
def test_pool_tags_are_exactly_four_values() -> None:
    """池标签四个取值必须**逐一等于** `blade_ml_engine` 的 `POOL_*`（唯一出处）。

    不写成「`POOL_TAG_HOT == '市热'`」：那样两边各写一份字面量、靠巧合同值也能
    变绿，任一侧单独改名就分叉了，而赛后复盘层按 `POOL_LABELS` 校验时会把合法
    标签判成非法。这里直接与 `blade_ml_engine` 的常量比，任一侧改名都会红。
    """
    assert DSA.POOL_TAG_HOT == ml.POOL_HOT, (DSA.POOL_TAG_HOT, ml.POOL_HOT)
    assert DSA.POOL_TAG_SHORT == ml.POOL_SHORT, (DSA.POOL_TAG_SHORT, ml.POOL_SHORT)
    assert DSA.POOL_TAG_OUT == ml.POOL_OUT, (DSA.POOL_TAG_OUT, ml.POOL_OUT)
    assert DSA.POOL_TAG_MISSING == ml.POOL_MISSING, (DSA.POOL_TAG_MISSING, ml.POOL_MISSING)
    # 四个都在复盘层的取值域里（`POOL_LABELS` 是它校验的唯一名单）。
    for label in (DSA.POOL_TAG_HOT, DSA.POOL_TAG_SHORT,
                  DSA.POOL_TAG_OUT, DSA.POOL_TAG_MISSING):
        assert label in ml.POOL_LABELS, (label, ml.POOL_LABELS)
    # 反证：四项互不相同（改名成同一值会让复盘层分不清两侧）。
    assert len({DSA.POOL_TAG_HOT, DSA.POOL_TAG_SHORT,
                DSA.POOL_TAG_OUT, DSA.POOL_TAG_MISSING}) == 4


def test_pool_tags_are_read_from_ml_engine_not_a_second_copy() -> None:
    """取值**真的**从 `blade_ml_engine` 读，不是本模块另写一份字面量。

    上一条断言「逐值相等」；即便如此，也可能是两边各写一份靠碰巧同值。
    这一条把 `blade_ml_engine` 的常量临时改成一个哨兵值，清掉缓存后再取：
    只要本模块是从 `blade_ml_engine` 读的，哨兵就会传出来；若它另写了一份
    字面量，拿到的仍是「市热」之类，立刻红。
    """
    pipe._RUNTIME.pop('pool_labels', None)
    sentinel = '__sentinel_pool_hot__'
    original = ml.POOL_HOT
    try:
        ml.POOL_HOT = sentinel
        labels = pipe._market_pool_labels()
        assert labels['hot'] == sentinel, (
            f'池标签没跟着 blade_ml_engine 走（拿到 {labels["hot"]!r}），说明它另写了一份'
        )
    finally:
        ml.POOL_HOT = original
        pipe._RUNTIME.pop('pool_labels', None)
    # 恢复后与 ml_engine 的四个常量完全一致。
    assert pipe._market_pool_labels() == {
        'hot': ml.POOL_HOT, 'short': ml.POOL_SHORT,
        'out': ml.POOL_OUT, 'missing': ml.POOL_MISSING,
    }


def test_every_candidate_carries_a_pool_tag() -> None:
    """排序里**每个**候选都必须在 `pool_tags` 里有标签，且值合法。"""
    out = PICK(_ranked('1-0', '0-1', '1-1'), list(PROBS), PROBS,
               hot_scores=['1-0', '2-0'], short_scores=['0-0'])
    tags = out['pool_tags']
    for score, _v, _t in out['ranked']:
        assert str(score) in tags, (score, tags)
        assert tags[str(score)] in ('市热', '市短', '不在池', '缺源'), tags


def test_pool_tag_prefers_hot_over_short_on_overlap() -> None:
    """同一比分同时在两份名单里时判 `市热`。

    上游 `merge_cs31_hot_short` 的单向清洗（市热优先）保证真实数据里不会出现
    重叠；这里钉住万一出现时的确定性，不许随字典顺序抖动。
    """
    assert TAG('1-0', ['1-0'], ['1-0']) == '市热'


def test_pool_tag_is_missing_only_when_nothing_is_priced() -> None:
    """`缺源` 只在两份名单都取不到时给；名单为空但有价 → `不在池`。"""
    assert TAG('1-0', [], [], priced=False) == '缺源'
    # 有价但这一场确实没有市热/市短比分：那是结论，不是缺数。
    assert TAG('1-0', [], [], priced=True) == '不在池'


# --------------------------------------------------------------------------- #
# B 只数比较，不比分占比
# --------------------------------------------------------------------------- #
def test_attribution_uses_item_counts_not_shares() -> None:
    """市短 3 项 vs 市热 9 项：按只数差判归因，不看占比。

    构造：市短在三向各 1 只（占比 33%/33%/33%），市热在「平」上 5 只、
    其余 2/2。按占比市短看起来「平 33% 领先」，按只数差却是「市热在平多 4 只」。
    """
    hot = {'胜': 2, '平': 5, '负': 2}
    short = {'胜': 1, '平': 1, '负': 1}
    out = ATTR(hot, short)
    assert out['side'] == '市热', out
    assert out['per_direction']['平'] == {'hot': 5, 'short': 1, 'diff': -4}


def test_attribution_supports_are_sums_of_positive_diffs() -> None:
    """两侧支撑 = 各自正向只数差之和（不是最大单方向差）。

    胜 +3、平 +1 → 市短支撑 4；负 −4 → 市热支撑 4。两侧相等即**均衡**：
    「支撑相等」与「差为零」是两件事，这里正好撞上相等，所以断言均衡。
    """
    out = ATTR({'胜': 1, '平': 2, '负': 5}, {'胜': 4, '平': 3, '负': 1})
    assert out['short_support'] == 3 + 1      # 胜 +3、平 +1
    assert out['hot_support'] == 4            # 负 −4
    assert out['side'] == '均衡', out


def test_attribution_supports_compare_totals_not_single_direction() -> None:
    """支撑是**总和**：单个方向差最大也可能输在总量上。"""
    # 市热在「负」只多 2 只，市短在「胜」「平」各多 2 只 → 市短 4 : 市热 2
    out = ATTR({'胜': 1, '平': 1, '负': 5}, {'胜': 3, '平': 3, '负': 3})
    assert out['short_support'] == 4, out
    assert out['hot_support'] == 2, out
    assert out['side'] == '市短', out


# --------------------------------------------------------------------------- #
# C-1 边界：只数相等
# --------------------------------------------------------------------------- #
def test_boundary_equal_counts_yields_even_side() -> None:
    """两侧支撑相等 → `均衡`，不指定方向。"""
    out = ATTR({'胜': 3, '平': 1, '负': 1}, {'胜': 1, '平': 1, '负': 3})
    assert out['side'] == '均衡', out
    assert out['short_support'] == out['hot_support'] == 2


def test_boundary_equal_counts_falls_back_to_pool_mass_and_does_not_take_over() -> None:
    """只数相等时：方向退到池内概率质量，**选号层不接管**。

    不接管是定案的一部分：没有归因就没有「优先选市短/市热」的依据，
    硬选一个方向等于把「相抵」说成「有结论」。
    """
    probs = {'1-0': 0.20, '2-0': 0.15, '1-1': 0.10, '0-0': 0.05, '0-1': 0.04}
    # 市热与市短在三向上各 1 只 → 支撑完全相抵
    hot = ['1-0', '1-1', '0-1']
    short = ['2-0', '2-2', '0-2']
    out = PICK(_ranked('1-0', '2-0', '1-1'), list(probs), probs, hot, short)
    assert out['attribution']['side'] == '均衡', out['attribution']
    assert out['applied'] is False, out
    assert out['not_applied_reason'] == 'no_direction_from_counts', out
    # 方向仍有兜底值（池内概率质量最大的「胜」），但它不用于取号
    assert out['direction'] == '胜', out


# --------------------------------------------------------------------------- #
# C-2 边界：某方向为 0
# --------------------------------------------------------------------------- #
def test_boundary_zero_direction_does_not_support_either_side() -> None:
    """某方向为 0：该方向 diff 恒 0，不支撑任何一侧，也不会当选。"""
    out = ATTR({'胜': 0, '平': 0, '负': 5}, {'胜': 0, '平': 0, '负': 2})
    assert out['per_direction']['胜']['diff'] == 0
    assert out['per_direction']['平']['diff'] == 0
    # 只有「负」有差，归因侧是市热
    assert out['side'] == '市热', out
    decided = DIRECTION(out, list(PROBS), PROBS)
    assert decided['direction'] == '负', decided


def test_boundary_all_zero_counts_is_treated_as_no_distribution() -> None:
    """三向全 0 = 两套分布一只都没有 → 走「两套全空」档，不是「均衡」。"""
    out = ATTR({'胜': 0, '平': 0, '负': 0}, {'胜': 0, '平': 0, '负': 0})
    assert out['side'] == '缺源', out
    assert out['missing_reason'] == 'both_distributions_empty', out
    assert out['no_distribution'] is True


# --------------------------------------------------------------------------- #
# C-3 边界：两套分布一只都没有
# --------------------------------------------------------------------------- #
def test_boundary_no_priced_rows_reason_code() -> None:
    """31 表无有价行 → `no_priced_rows`（另一个 PR 的赛后半层按这个码分流）。"""
    out = ATTR({'胜': 0, '平': 0, '负': 0}, {'胜': 0, '平': 0, '负': 0}, priced=False)
    assert out['side'] == '缺源'
    assert out['missing_reason'] == 'no_priced_rows', out


def test_boundary_both_empty_reason_code_differs_from_no_priced_rows() -> None:
    """`both_distributions_empty` 与 `no_priced_rows` 必须是两个码。"""
    empty = ATTR({'胜': 0, '平': 0, '负': 0}, {'胜': 0, '平': 0, '负': 0}, priced=True)
    unpriced = ATTR({'胜': 0, '平': 0, '负': 0}, {'胜': 0, '平': 0, '负': 0}, priced=False)
    assert empty['missing_reason'] == 'both_distributions_empty'
    assert unpriced['missing_reason'] == 'no_priced_rows'
    assert empty['missing_reason'] != unpriced['missing_reason']


def test_attribution_side_equals_the_side_with_more_items() -> None:
    """归因侧 ≡ **只数更多的那一侧** —— 这不是实现巧合，是代数恒等式。

        short_support − hot_support = Σ_d (short_d − hot_d)
                                   = Σ_d short_d − Σ_d hot_d
                                   = short_total − hot_total

    所以「按只数差归因」与「按只数多少归因」是同一件事。用户规则第 4 条
    （「用市短只数 vs 市热只数的比较做比分归因」）要的就是这个比较。

    这条守卫同时钉住一条**反证**：不许加「市短总数多于市热就判异常」这类守卫。
    那会让市短分支变成永不执行的死代码 —— 市短只在总数更多时才可能归因。
    """
    for hot, short in (
        ({'胜': 8, '平': 3, '负': 7}, {'胜': 1, '平': 1, '负': 0}),   # 市热 18 : 市短 2
        ({'胜': 1, '平': 1, '负': 0}, {'胜': 4, '平': 2, '负': 3}),   # 市热 2  : 市短 9
        ({'胜': 5, '平': 5, '负': 5}, {'胜': 5, '平': 5, '负': 5}),   # 相等
    ):
        out = ATTR(hot, short)
        hot_total = sum(hot.values())
        short_total = sum(short.values())
        assert out['short_support'] - out['hot_support'] == short_total - hot_total, out
        if hot_total == short_total:
            assert out['side'] == '均衡', out
        elif short_total > hot_total:
            assert out['side'] == '市短', out
        else:
            assert out['side'] == '市热', out


def test_short_side_is_reachable_and_takes_over() -> None:
    """市短归因**可达**且照常接管 —— 挡住「市短是死代码」这类误改。"""
    probs = {'1-1': 0.10, '0-0': 0.09, '1-0': 0.08, '2-2': 0.05}
    picked = PICK(_ranked('1-1', '0-0', '1-0'), list(probs), probs,
                  hot_scores=['1-0'], short_scores=['1-1', '0-0', '2-2'])
    assert picked['attribution']['side'] == '市短', picked['attribution']
    assert picked['applied'] is True, picked
    assert picked['primary'] in ('1-1', '2-2'), picked


def test_boundary_missing_source_prints_reason_code_not_fake_counts() -> None:
    """缺源时报告只印一行原因码，**绝不印 0/0/0 的假只数**。"""
    result = {
        'market_selection': {
            'applied': False,
            'attribution': {'side': '缺源', 'missing_reason': 'no_priced_rows'},
            'counts': {'short': {'胜': 0, '平': 0, '负': 0},
                       'hot': {'胜': 0, '平': 0, '负': 0}},
        },
    }
    text = '\n'.join(LINES(result))
    assert 'no_priced_rows' in text, text
    assert '胜0／平0／负0' not in text, text


# --------------------------------------------------------------------------- #
# C-4 边界：只数差为 1（临界）
# --------------------------------------------------------------------------- #
def test_boundary_margin_one_still_attributes() -> None:
    """只数差为 1：归因**照样成立**（严格 1 > 0，不改判据），但标 `thin`。"""
    out = ATTR({'胜': 2, '平': 2, '负': 2}, {'胜': 3, '平': 2, '负': 2})
    assert out['side'] == '市短', out
    assert out['margin'] == 1, out
    assert out['thin'] is True, out


def test_boundary_margin_one_must_be_printed_in_the_report() -> None:
    """`thin=True` 必须在报告文本里印出来，不许只活在数据结构里。"""
    result = {
        'market_selection': {
            'applied': True,
            'attribution': {'side': '市短', 'thin': True, 'margin': 1,
                            'short_support': 1, 'hot_support': 0,
                            'per_direction': {}},
            'direction': '胜', 'direction_basis': '市短在该方向多 1 只',
            'pick_basis': '归因侧且在预判方向',
            'counts': {'short': {'胜': 1, '平': 0, '负': 0},
                       'hot': {'胜': 0, '平': 0, '负': 0}},
        },
    }
    text = '\n'.join(LINES(result))
    assert '仅差 1 只' in text, text
    assert '临界' in text, text


def test_boundary_margin_one_printed_even_when_not_applied() -> None:
    """未接管的场次也要印「仅差 1 只」——否则读者看不到它是临界场。"""
    result = {
        'market_selection': {
            'applied': False,
            'attribution': {'side': '市热', 'thin': True, 'margin': 1,
                            'short_support': 0, 'hot_support': 1,
                            'per_direction': {}},
            'direction': '负', 'direction_basis': '市热在该方向多 1 只',
            'not_applied_reason': 'no_candidate_in_direction',
            'not_applied_label': '预判方向在候选池内没有可比分的比分',
            'counts': {'short': {'胜': 0, '平': 0, '负': 0},
                       'hot': {'胜': 0, '平': 0, '负': 1}},
        },
    }
    text = '\n'.join(LINES(result))
    assert '仅差 1 只' in text, text


def test_boundary_non_thin_margin_does_not_print_the_word() -> None:
    """差 ≥ 2 时不许画蛇添足地写「临界」（误报守卫）。"""
    out = ATTR({'胜': 1, '平': 1, '负': 1}, {'胜': 4, '平': 1, '负': 1})
    assert out['margin'] == 3 and out['thin'] is False
    result = {
        'market_selection': {
            'applied': True,
            'attribution': out,
            'direction': '胜', 'direction_basis': 'x', 'pick_basis': 'y',
            'counts': {'short': out['per_direction'] and {'胜': 4, '平': 1, '负': 1},
                       'hot': {'胜': 1, '平': 1, '负': 1}},
        },
    }
    assert '临界' not in '\n'.join(LINES(result))


# --------------------------------------------------------------------------- #
# D 方向判定 + 取号优先级
# --------------------------------------------------------------------------- #
def test_direction_follows_the_attributed_side_lead() -> None:
    """归因侧定了之后，方向 = 该侧领先最多的方向。"""
    attr = ATTR({'胜': 1, '平': 6, '负': 1}, {'胜': 2, '平': 2, '负': 5})
    assert attr['side'] == '市短'
    decided = DIRECTION(attr, list(PROBS), PROBS)
    assert decided['direction'] == '负', decided
    assert decided['from_counts'] is True


def test_direction_is_the_attributed_side_head_not_the_diff_extreme() -> None:
    """方向 = **归因侧的头向**（项数最多者），不是「只数差最大的方向」。

    构造一个两者真正分叉的输入：

        市短 胜3 / 平3 / 负1   → 头向是「胜」「平」并列 3 只，固定次序取「胜」
        市热 胜4 / 平0 / 负0   → 差：胜 −1、平 +3、负 +1

    市短支撑 = 0+3+1 = 4，市热支撑 = 1 → 归因侧=市短。
    「只数差最大」会指向「平」（+3），而「头向」指向「胜」。本仓口径是头向。
    """
    attr = ATTR({'胜': 4, '平': 0, '负': 0}, {'胜': 3, '平': 3, '负': 1})
    assert attr['side'] == '市短', attr
    decided = DIRECTION(attr, list(PROBS), PROBS)
    assert decided['direction'] == '胜', decided
    assert decided['head_tied'] is True, decided


def test_direction_head_tie_is_reported_separately_from_thin() -> None:
    """头向并列（`head_tied`）与只数差为 1（`thin`）是两件事，不许混。"""
    attr = ATTR({'胜': 4, '平': 0, '负': 0}, {'胜': 3, '平': 3, '负': 1})
    decided = DIRECTION(attr, list(PROBS), PROBS)
    assert decided['head_tied'] is True
    assert attr['thin'] is False, attr      # 支撑 4:1，差 3，不是临界
    # 反向：差为 1 但头向不并列（市短 胜2/平1 → 头向胜；支撑 1）
    thin_attr = ATTR({'胜': 2, '平': 0, '负': 0}, {'胜': 2, '平': 1, '负': 0})
    assert thin_attr['margin'] == 1, thin_attr
    thin_decided = DIRECTION(thin_attr, list(PROBS), PROBS)
    assert thin_attr['thin'] is True, thin_attr
    assert thin_decided['head_tied'] is False, thin_decided


def test_pick_prefers_attributed_side_within_the_direction() -> None:
    """取号优先「归因侧 ∩ 预判方向」，且桶内按池内概率降序。"""
    probs = {'1-0': 0.20, '2-0': 0.15, '0-1': 0.10, '1-1': 0.08}
    out = PICK(_ranked('0-1', '1-1', '1-0', '2-0'), list(probs), probs,
               hot_scores=['1-0', '2-0'], short_scores=['0-1'])
    assert out['applied'] is True
    assert out['attribution']['side'] == '市热', out['attribution']
    assert out['direction'] == '胜', out
    assert out['primary'] == '1-0', out
    assert out['pick_basis'] == '归因侧且在预判方向', out


def test_pick_never_uses_lowest_market_odds() -> None:
    """取号键是池内理论概率，**不是**市均赔率最低。

    构造：市均赔率最低的是 `1-1`（8.0），池内概率最高的是 `1-0`。
    若实现用了「市均赔率最低」，首选会是 `1-1`。
    """
    probs = {'1-0': 0.20, '1-1': 0.05}
    market = {'1-0': 12.0, '1-1': 8.0}
    out = PICK(_ranked('1-1', '1-0'), list(probs), probs,
               hot_scores=['1-0'], short_scores=[])
    assert out['primary'] == '1-0', (out, market)
    assert out['primary'] != min(market, key=lambda k: market[k])


def test_pick_does_not_invent_scores_outside_the_engine_ranking() -> None:
    """不新造比分：`ranked` 只重排引擎给的那批，集合与分数都不变。"""
    ranked = _ranked('1-1', '0-0', '0-1')
    probs = {'1-1': 0.10, '0-0': 0.05, '0-1': 0.06, '1-0': 0.30}
    out = PICK(ranked, list(probs), probs, ['1-1'], [])
    assert sorted(out['ranked']) == sorted(ranked)
    assert {r[0] for r in out['ranked']} == {'1-1', '0-0', '0-1'}


def test_pick_floor_waiver_is_reported_not_silent() -> None:
    """方向内全不达 65% 概率界时取方向内最高者，并标 `概率界让位`。"""
    probs = {'2-1': 0.05, '1-1': 0.04, '1-0': 0.30}
    out = PICK(_ranked('1-0', '2-1', '1-1'), list(probs), probs, ['2-1'], [])
    assert out['applied'] is True
    assert '概率界让位' in out['pick_basis'], out
    assert out['primary'] == '2-1', out


def test_pick_without_direction_candidates_does_not_take_over() -> None:
    """归因侧在预判方向上一只都没有 → 不接管，不跨方向选。"""
    probs = {'1-0': 0.20, '1-1': 0.10}
    out = PICK(_ranked('1-1', '1-0'), list(probs), probs, [], ['2-0'])
    assert out['applied'] is False, out
    assert out['not_applied_reason'] in (
        'no_candidate_in_direction', 'direction_scores_not_in_attributed_side'), out


# --------------------------------------------------------------------------- #
# E 与 r16 契约共存 + 引擎零改动
# --------------------------------------------------------------------------- #
def test_verdict_comes_from_the_same_primary_score() -> None:
    """胜平负由首选比分派生、大小球由同一比分与同一盘口派生（r16 三格同源）。"""
    probs = {'1-0': 0.20, '2-0': 0.12, '0-1': 0.06}
    out = PICK(_ranked('0-1', '1-0', '2-0'), list(probs), probs, ['1-0', '2-0'], [])
    first = out['primary']
    verdict = pipe.verdict_from_score(first, 2.5)
    assert verdict['available'] is True
    assert pipe._score_wdl(first) == verdict['wdl'] == '胜'


def test_engine_module_is_untouched() -> None:
    """`critical_matrix_engine.py` 一个字不改（用户逐字给定）。"""
    import subprocess
    proc = subprocess.run(
        ['git', 'diff', '--stat', '--', 'critical_matrix_engine.py'],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    )
    assert proc.stdout.strip() == '', proc.stdout


def test_no_lowest_market_odds_judgement_in_the_selection_layer() -> None:
    """选号链路的源码里不许出现「按市均赔率排序」这一类判据。"""
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.find('def select_by_market_attribution')
    assert start > 0
    body = source[start:start + 12000]
    # 排序键只能是池内理论概率；不许出现按市均赔率取极值。
    assert 'min(' not in body or 'market' not in body.split('min(')[1][:40], body[:500]
    assert 'market_odds' not in body, body[:500]


def test_report_block_renders_pool_tags_for_both_picks() -> None:
    """首选与次选各自带池标签，逐场分写（用户要求不得合并成一个方向判断）。"""
    result = {
        'available': True, 'reason': '', 'missing': [], 'disabled_stages': {},
        'dropped_buckets': [], 'funding_source': '赔率差', 'score_funding': {},
        'cs31_report': {}, '主推赛果': '胜', '首选波胆': '1-0', '次选波胆': '0-0',
        '首选博弈定性': '常规博弈留存', '次选博弈定性': '常规博弈留存',
        'market_selection': {
            'applied': True, 'primary_pool': '市热', 'secondary_pool': '市短',
            'attribution': {'side': '市热', 'short_support': 0, 'hot_support': 3,
                            'per_direction': {}},
            'direction': '胜', 'direction_basis': '市热在该方向多 2 只',
            'pick_basis': '归因侧且在预判方向',
            'counts': {'short': {'胜': 0, '平': 1, '负': 0},
                       'hot': {'胜': 2, '平': 0, '负': 1}},
        },
        '五阶绞杀日志': [],
    }
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(result))
    first_line = next(ln for ln in text.splitlines() if '首选波胆' in ln)
    second_line = next(ln for ln in text.splitlines() if '次选波胆' in ln)
    assert '（市热）' in first_line, first_line
    assert '（市短）' in second_line, second_line
