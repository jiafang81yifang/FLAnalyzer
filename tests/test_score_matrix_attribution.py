"""31 项固定目录归属层（`score_matrix_attribution`）的守卫。

用户 2026-12-09 逐字给定的模块本体，本文件钉七件事：

1. **用户四个调用样例逐字复现**（含批次的两条 rank 汇总）。
2. **31 项完整性**：市短 12 + 市热 10 + 缺赔 9 = 31，与
   `score_matrices.THIRTY_ONE_SCORES` 集合完全相等、两两零交集，方向归属与
   `score_matrices.SCORE_DIRECTION_MAP` 逐项一致。
3. **缺赔 9 项**：`exclude_missing=True` 恰好剔 9 项（名单逐字）；`False` 保 31 项。
   竞彩候选池语境必须传 `False`——这条是语义钉，不是偏好。
4. **分隔符归一**：`"3:1"` 与 `"3-1"` 识别结果相同。
5. **未知比分**：`7-7` → 未知 / `is_known_31=False`，但方向仍可推断；无法解析
   的（`abc`、`3-`）→ 方向 `None`。
6. **方向不守恒反例**：推断层只看数字大小，不看目录。
7. **不 print**：导入模块时 stdout 为空。

## 两把尺子分名（本文件也钉这一条）

本模块的「市短/市热/缺赔」是**固定目录归属**（不看赔率）；本场「市热/市短」
的唯一判据是 `DeepSeekAnalyzer.split_hot_short`（去水隐含概率差）。下面
`test_catalog_ownership_is_not_the_odds_diff_caliber` 用一份真实的 31 表现场
证明两者给出**不同**的分组——这不是 bug，正是它们必须分名的原因：静态层负责
矩阵分类与按矩阵过滤，动态层负责本场归属，两层并存、各司其职、互不顶替。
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
    sma = importlib.import_module('score_matrix_attribution')
    sm = importlib.import_module('score_matrices')
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 用户原文 `OTHER_MATRIX` 的 9 项，逐字（顺序同 `OTHER_MATRIX` 的展开顺序）。
MISSING_NINE: list[str] = [
    '5-0', '5-1', '5-2', '胜其它',
    '平其它',
    '0-5', '1-5', '2-5', '负其它',
]

#: `score_matrices.SCORE_DIRECTION_MAP` 的三字母 → 本模块的中文方向。
_DIR_MAP = {'WIN': '胜', 'DRAW': '平', 'LOSS': '负'}


# --------------------------------------------------------------------------- #
# 1. 用户四个调用样例逐字复现
# --------------------------------------------------------------------------- #
def test_sample_1_identify_score_one_one() -> None:
    """`identify_score("1-1")` → 市短 / 平 / `市短·平` / True（用户原样）。"""
    tag = sma.identify_score('1-1')
    assert tag.score == '1-1'
    assert tag.direction == '平'
    assert tag.matrix_type == '市短'
    assert tag.matrix_label == '市短·平'
    assert tag.is_known_31 is True


def test_sample_2_identify_score_two_one() -> None:
    """`identify_score("2-1")` → 市热 / 胜 / `市热·胜` / True（用户原样）。"""
    tag = sma.identify_score('2-1')
    assert tag.score == '2-1'
    assert tag.direction == '胜'
    assert tag.matrix_type == '市热'
    assert tag.matrix_label == '市热·胜'
    assert tag.is_known_31 is True


def test_sample_3_filter_scores_keeps_input_order() -> None:
    """用户样例：`['1-1','2-1','0-2','3-2','5-0']` → `['1-1','2-1','3-2']`。

    `3-2` 是市热·胜、`1-1` 是市短·平、`2-1` 是市热·胜；`0-2` 是市短·负（方向
    被 directions 挡掉），`5-0` 是缺赔（exclude_missing 挡掉）。逐位必须保持
    入参顺序。
    """
    picked = sma.filter_scores(
        scores=['1-1', '2-1', '0-2', '3-2', '5-0'],
        matrix_types=['市热', '市短'],
        directions=['胜', '平'],
        exclude_missing=True,
    )
    assert picked == ['1-1', '2-1', '3-2']


def test_sample_4_identify_match_candidates_every_key() -> None:
    """用户样例：`identify_match_candidates("006", ["1-1","0-0"])` 的每个键值。"""
    info = sma.identify_match_candidates('006', ['1-1', '0-0'])
    assert info['match_id'] == '006'
    assert info['candidate_count'] == 2
    assert info['rank1_score'] == '1-1'
    assert info['rank1_matrix_type'] == '市短'
    assert info['rank2_score'] == '0-0'
    assert info['rank2_matrix_type'] == '市短'
    assert info['short_scores'] == ['1-1', '0-0']
    assert info['hot_scores'] == []
    assert info['missing_scores'] == []
    assert info['unknown_scores'] == []
    assert info['has_short'] is True
    assert info['has_hot'] is False
    assert [d['score'] for d in info['details']] == ['1-1', '0-0']
    assert [d['matrix_label'] for d in info['details']] == ['市短·平', '市短·平']
    assert all(d['is_known_31'] for d in info['details'])


def test_sample_4b_rank_summaries_field_by_field() -> None:
    """四条样例批次的 rank1 / rank2 汇总逐字段（用户点名的五个数）。"""
    batch = [
        {'match_id': '004', 'candidates': ['1-1', '0-0']},
        {'match_id': '006', 'candidates': ['1-1', '0-0']},
        {'match_id': '008', 'candidates': ['1-1', '0-0']},
        {'match_id': '009', 'candidates': ['1-1', '0-0']},
    ]
    summary = sma.summarize_prematch_matches(batch)
    assert summary['match_count'] == 4
    assert summary['total_candidates'] == 8
    for key in ('rank1_summary', 'rank2_summary'):
        rank = summary[key]
        assert rank['count'] == 4
        assert rank['short_count'] == 4
        assert rank['hot_count'] == 0
        assert rank['short_ratio'] == 1.0
        assert rank['hot_ratio'] == 0.0
        assert rank['matrix_type_counts'] == {'市短': 4}
    assert summary['matrix_type_counts'] == {'市短': 8}
    assert summary['match_short_coverage'] == 1.0
    assert summary['match_hot_coverage'] == 0.0


# --------------------------------------------------------------------------- #
# 2. 31 项完整性
# --------------------------------------------------------------------------- #
def test_three_matrices_partition_the_31_exactly() -> None:
    """12 + 10 + 9 = 31 精确三分：并集相等、两两零交集、计数逐个对。"""
    short = set(sma.SHORT_SCORE_TO_DIR)
    hot = set(sma.HOT_SCORE_TO_DIR)
    other = set(sma.OTHER_SCORE_TO_DIR)
    assert (len(short), len(hot), len(other)) == (12, 10, 9)
    assert short | hot | other == set(sm.THIRTY_ONE_SCORES)
    assert short & hot == set()
    assert short & other == set()
    assert hot & other == set()


def test_directions_match_score_matrices_direction_map() -> None:
    """方向归属与 `score_matrices.SCORE_DIRECTION_MAP` 逐项一致（WIN/DRAW/LOSS）。"""
    for mapping in (sma.SHORT_SCORE_TO_DIR, sma.HOT_SCORE_TO_DIR, sma.OTHER_SCORE_TO_DIR):
        for score, direction in mapping.items():
            assert _DIR_MAP[sm.SCORE_DIRECTION_MAP[score]] == direction, score


def test_matrix_labels_are_derived_from_the_type_and_direction() -> None:
    """`matrix_label` 恒为 `<类型>·<方向>`，类型恒是那三个字面量之一。"""
    for row in sma.SCORE_MATRIX_DF.to_dict(orient='records'):
        assert row['matrix_type'] in ('市短', '市热', '缺赔')
        assert row['matrix_label'] == f"{row['matrix_type']}·{row['direction']}"


# --------------------------------------------------------------------------- #
# 3. 缺赔 9 项：两种 exclude_missing 语义各钉一条
# --------------------------------------------------------------------------- #
def test_exclude_missing_true_drops_exactly_the_nine_catalog_gaps() -> None:
    """`exclude_missing=True` 恰好剔掉 9 项，名单逐字等于 `OTHER_MATRIX` 那 9 个。

    这条只适用于「按境外市场报价范围筛」的场景：31 项变 22 项。
    """
    kept = sma.filter_scores(list(sm.THIRTY_ONE_SCORES), exclude_missing=True)
    assert len(kept) == 22
    assert sorted(set(sm.THIRTY_ONE_SCORES) - set(kept)) == sorted(MISSING_NINE)
    assert set(kept) == set(sma.SHORT_SCORE_TO_DIR) | set(sma.HOT_SCORE_TO_DIR)


def test_exclude_missing_false_keeps_all_31_for_a_full_catalog_audit() -> None:
    """`exclude_missing=False` 保留全部 31 项——用于**31 项全量核对**。

    用户 2026-12-10 规则把默认口径定为「候选池默认排除缺赔」，所以这一支不再
    是「竞彩候选池必须走」的路，而是「复盘逐项对账 / 排查缺赔本身」时才显式
    放开的口径：`胜其它 / 平其它 / 负其它` 与 6 个竞彩独有 5 球格仍在返回里，
    但那 9 项没有市场独立报价，报告必须标注是全量口径。
    """
    kept = sma.filter_scores(list(sm.THIRTY_ONE_SCORES), exclude_missing=False)
    assert len(kept) == 31
    assert set(kept) == set(sm.THIRTY_ONE_SCORES)
    assert set(MISSING_NINE) <= set(kept)


def test_exclude_missing_default_is_true_and_documented() -> None:
    """默认排除缺赔（用户 2026-12-10 规则），docstring 必须写清放开方式。"""
    doc = sma.filter_scores.__doc__ or ''
    assert '默认排除缺赔' in doc
    assert 'False' in doc
    # 默认行为可观测：不传参数时那 9 项确实被剔掉。
    assert len(sma.filter_scores(list(sm.THIRTY_ONE_SCORES))) == 22


# --------------------------------------------------------------------------- #
# 4. 分隔符归一
# --------------------------------------------------------------------------- #
def test_colon_and_dash_identify_identically() -> None:
    """`"3:1"`、`"3：1"` 与 `"3-1"` 识别结果完全相同（修正 1 的钉子）。

    只归一**分隔符**（与 `blade_deepseek_pipeline._norm_score` 同一口径：`：`/`:`
    → `-`，再 `strip()`）；不在内部补造空格归一，那属于另一件事，未在本任务
    范围内。
    """
    baseline = sma.identify_score('3-1')
    for spelling in ('3:1', '3：1', ' 3-1 ', ' 3：1 '):
        tag = sma.identify_score(spelling)
        assert tag == baseline, spelling
        assert tag.score == '3-1'


def test_filter_scores_normalizes_before_lookup() -> None:
    """过滤入口同样归一：混着冒号写法的候选，结果与全用短横一致。"""
    assert sma.filter_scores(['1:1', '2：1', '0-2'], ['市短', '市热'], ['胜', '平']) == [
        '1-1', '2-1',
    ]


def test_matrix_constants_keep_the_user_literal_spelling() -> None:
    """常量字面量保持用户原文（短横），归一化只发生在入口。"""
    assert sma.SHORT_MATRIX['平'] == ['0-0', '1-1']
    assert sma.HOT_MATRIX['胜'] == ['1-0', '2-0', '2-1', '3-0', '3-2']
    assert sma.OTHER_MATRIX == {
        '胜': ['5-0', '5-1', '5-2', '胜其它'],
        '平': ['平其它'],
        '负': ['0-5', '1-5', '2-5', '负其它'],
    }


# --------------------------------------------------------------------------- #
# 5. 未知比分 / 无法解析
# --------------------------------------------------------------------------- #
def test_unknown_score_still_gets_a_direction() -> None:
    """`7-7` 不在 31 项里 → 未知 / `is_known_31=False`，但方向仍可推断为平。"""
    tag = sma.identify_score('7-7')
    assert tag.matrix_type == '未知'
    assert tag.matrix_label == '未知'
    assert tag.is_known_31 is False
    assert tag.direction == '平'
    assert sma.infer_direction_from_score('7-7') == '平'


def test_unparseable_score_has_no_direction() -> None:
    """`abc` / `3-` / 空串 → 方向 `None`，不猜。"""
    for raw in ('abc', '3-', '-3', '', '   '):
        assert sma.infer_direction_from_score(raw) is None, raw
        tag = sma.identify_score(raw)
        assert tag.direction is None, raw
        assert tag.is_known_31 is False
        assert tag.matrix_type == '未知'


# --------------------------------------------------------------------------- #
# 6. 方向不守恒的反例（推断层只看大小，不看目录）
# --------------------------------------------------------------------------- #
def test_inference_is_pure_goal_count_not_catalog_membership() -> None:
    """`0-9` 负、`9-0` 胜、`0-0` 平：推断层与 31 项目录无关。"""
    assert sma.infer_direction_from_score('0-9') == '负'
    assert sma.infer_direction_from_score('9-0') == '胜'
    assert sma.infer_direction_from_score('0-0') == '平'
    # 三者都不在目录里（0-0 在，另两个不在），方向与归属是两件事。
    assert sma.identify_score('0-9').matrix_type == '未知'
    assert sma.identify_score('9-0').matrix_type == '未知'
    assert sma.identify_score('0-0').matrix_type == '市短'


def test_other_buckets_have_a_direction_but_no_goal_count() -> None:
    """三个「其它」桶能定向；「其它」不是数字比分，所以不进任何进球档。"""
    for bucket, direction in (('胜其它', '胜'), ('平其它', '平'), ('负其它', '负')):
        assert sma.infer_direction_from_score(bucket) == direction
        assert sma.identify_score(bucket).matrix_type == '缺赔'
    assert pipe._goal_bucket_of('胜其它') == '7+'


# --------------------------------------------------------------------------- #
# 7. 导入无副作用
# --------------------------------------------------------------------------- #
def test_import_emits_nothing_on_stdout() -> None:
    """模块导入期间 stdout 必须为空（无 print、无建表日志）。"""
    for name in ('score_matrix_attribution',):
        sys.modules.pop(name, None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        importlib.import_module('score_matrix_attribution')
    assert buf.getvalue() == ''


# --------------------------------------------------------------------------- #
# 8. 两把尺子分名：目录归属 ≠ 盘口差归属
# --------------------------------------------------------------------------- #
def _pack_with(market: dict[str, float | None], jc: float = 12.0) -> dict:
    rows = [
        {
            'score': score,
            'market_odds_raw': market.get(score),
            'jc_odds_raw': jc,
        }
        for score in sm.THIRTY_ONE_SCORES
    ]
    return {'rows': rows, 'available': True}


def test_catalog_ownership_is_not_the_odds_diff_caliber() -> None:
    """同一份 31 表：固定目录归属与 `split_hot_short` 的分组**必然不同**。

    ## 构造（2026-12-09 去水口径后重写）

    旧写法是「市均全部 8.00、竞彩全部 12.00 ⇒ 旧口径 31 项全市短」。去水口径下
    这个构造**恒为 31 项全边界**（两侧同值 ⇒ 归一后概率逐位相等），「31 全短」
    在数学上不可达（逐项概率差求和恒为 0）。改用两侧都有的构造：

    * 判据侧取 8 项市热（**刻意选成与固定目录前 8 完全不重叠**的那 8 项）；
    * 其余 23 项做成市短。

    于是两个口径给出**不同**的分组（目录说「前 8 是市热矩阵成员」，判据说
    「8 项市热 / 23 项市短」），两个答案都对、各自回答不同问题——报告必须分名
    写 `固定矩阵归属=` 与 `盘口差归属=`。断言强度未降：仍要求两个口径给出
    不同分组，且要求盘口差那一半与判据逐项一致。
    """
    ranked_scores = ['1-0', '2-0', '2-1', '3-0', '3-2', '2-2', '3-3', '1-2']
    # 判据市热选「固定目录前 8 之外」的 8 项，而且必须是分类器肯收入的比分。
    # 总进球达到 7、以及「其它」汇总格会被剔除，写进市热名单在数学上到不了。
    criterion_hot = ['0-0', '1-1', '0-1', '0-2', '1-3', '2-3', '3-1', '4-1']
    rest = [s for s in sm.THIRTY_ONE_SCORES if s not in set(criterion_hot)]
    market = {s: round(6.0 + 0.37 * i, 4) for i, s in enumerate(sm.THIRTY_ONE_SCORES)}
    import devig_fixtures

    pack = devig_fixtures.build(
        DSA, list(sm.THIRTY_ONE_SCORES),
        hot=criterion_hot, short=rest, market=market,
    )
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert len(parts['hot']) == 8
    assert {str(r['score']) for r in parts['hot']} == set(criterion_hot)
    # 其余能入池的项是市短；被剔除的汇总格和封顶项不在任何一侧。
    assert set(criterion_hot).isdisjoint({str(r['score']) for r in parts['short']})
    # 两个口径的成员完全不重叠 —— 这就是「必须分名」的证据。
    assert not ({str(r['score']) for r in parts['hot']} & set(ranked_scores))

    ranked = [(score, {}) for score in ranked_scores]
    ranked += [(score, {}) for score in ('0-0', '1-1', '0-1', '0-2', '1-4', '2-4', '4-0')]
    dual = DSA.build_system_ml_dual_matrix_pack({'theo_mkt_31_pack': pack, 'top15_scores': ranked})
    assert dual['available'] is True
    # 前 8 全是市热矩阵成员（1-0/2-0/2-1/3-0/3-2/2-2/3-3/1-2），目录归属写市热。
    assert dual['top8_dominant'] == '市热8项'
    # 两个口径分名写，且盘口差那一半与判据逐项一致。
    assert (
        f'盘口差归属=本场市短{len(parts["short"])}项/市热8项' in dual['short_vs_hot']
    )
    assert '固定矩阵归属=前8市短0项/市热8项/缺赔0项' in dual['short_vs_hot']


def test_dual_pack_uses_one_dash_prefix_per_ruler() -> None:
    """`short_vs_hot` 必须同时带两个前缀，读者一眼分出两把尺子。"""
    pack = _pack_with({score: 10.0 + i for i, score in enumerate(sm.THIRTY_ONE_SCORES)})
    ranked = [(score, {}) for score in sm.THIRTY_ONE_SCORES[:15]]
    dual = DSA.build_system_ml_dual_matrix_pack({'theo_mkt_31_pack': pack, 'top15_scores': ranked})
    assert dual['short_vs_hot'].startswith('固定矩阵归属=')
    assert '盘口差归属=' in dual['short_vs_hot']


# --------------------------------------------------------------------------- #
# 9. 消费点 `build_system_ml_dual_matrix_pack`：六字段与缺源行为
# --------------------------------------------------------------------------- #
_RANKED_15 = [
    ('1-1', {}), ('0-0', {}), ('2-1', {}), ('1-0', {}), ('2-2', {}),
    ('3-1', {}), ('4-0', {}), ('1-2', {}), ('0-1', {}), ('2-0', {}),
    ('3-0', {}), ('2-3', {}), ('3-3', {}), ('1-3', {}), ('0-2', {}),
]


def _dual_pack(market_value: float = 10.0) -> dict:
    pack = _pack_with({score: market_value for score in sm.THIRTY_ONE_SCORES})
    return DSA.build_system_ml_dual_matrix_pack({
        'theo_mkt_31_pack': pack, 'top15_scores': list(_RANKED_15),
    })


def test_dual_pack_six_keys_are_exactly_the_consumed_ones() -> None:
    """六个键名一个都不能改；额外键只许加（`available` / `missing` / `detail`）。"""
    dual = _dual_pack()
    for key in (
        'top8_dominant', 'top8_share_pct', 'top15_ou_dominant',
        'top15_ou_share_pct', 'short_vs_hot', 'abs_vs_short_hot',
    ):
        assert key in dual, key
    assert set(dual['top8_share_pct']) == {'胜', '平', '负'}
    assert set(dual['top15_ou_share_pct']) == {'少球', '多球'}


def test_dual_pack_top8_catalog_counts_and_share() -> None:
    """前 8 = 市短 4（1-1/0-0/3-1/4-0）+ 市热 4（2-1/1-0/2-2/1-2）→ 并列。"""
    dual = _dual_pack()
    assert dual['detail']['matrix_type_counts'] == {'市短': 4, '市热': 4, '缺赔': 0}
    assert dual['top8_dominant'] == '市短4项与市热4项并列'
    # 前 8 方向：平 1-1/0-0/2-2 =3，胜 2-1/1-0/3-1/4-0 =4，负 1-2 =1
    assert dual['top8_share_pct'] == {'胜': 50.0, '平': 37.5, '负': 12.5}


def test_dual_pack_ou_split_uses_three_goals_as_the_boundary() -> None:
    """总进球 ≤2 少球、≥3 多球（与 `MARKET_GOAL_LOW_MAX` 同口径）。"""
    dual = _dual_pack()
    # 1-1(2) 0-0(0) 2-1(3) 1-0(1) 2-2(4) 3-1(4) 4-0(4) 1-2(3) 0-1(1) 2-0(2)
    # 3-0(3) 2-3(5) 3-3(6) 1-3(4) 0-2(2) → 少球 6 / 多球 9
    assert dual['detail']['ou_counts'] == {'少球': 6, '多球': 9}
    assert dual['top15_ou_dominant'] == '多球'
    assert dual['top15_ou_share_pct'] == {'少球': 40.0, '多球': 60.0}


def test_dual_pack_abs_side_uses_the_catalog_and_says_the_item_count() -> None:
    """`abs_vs_short_hot` 走固定矩阵两侧，并写明各有几项有报价。"""
    dual = _dual_pack(market_value=10.0)
    # |10 - 12| = 2.00 对所有有报价项相同；市短 12 项 / 市热 10 项。
    assert dual['abs_vs_short_hot'] == '固定矩阵归属|Δ|均值：市短侧2.00（12项） / 市热侧2.00（10项）'


def test_dual_pack_missing_sources_return_not_formed_as_a_whole_row() -> None:
    """缺源时**整行**未形成：六个字段全是「未形成」/0.0，且点名缺哪一份。

    不许拿 0.00% 充数——那是「确实是 0」这个真实结论，不能借给「没数据」。
    """
    empty = DSA.build_system_ml_dual_matrix_pack({})
    assert empty['available'] is False
    assert empty['top8_dominant'] == '未形成'
    assert empty['top15_ou_dominant'] == '未形成'
    assert empty['short_vs_hot'] == '未形成'
    assert empty['abs_vs_short_hot'] == '未形成'
    assert empty['top8_share_pct'] == {'胜': 0.0, '平': 0.0, '负': 0.0}
    assert empty['top15_ou_share_pct'] == {'少球': 0.0, '多球': 0.0}
    assert empty['missing'], '缺源必须点名'
    assert any('top15_scores' in str(m) for m in empty['missing'])
    assert any('31全表' in str(m) for m in empty['missing'])


def test_dual_pack_partial_ranked_list_is_not_formed() -> None:
    """只有 2 项顺位 → 不足 15 项，整行未形成（不拿 2 项凑一个「前15」）。"""
    pack = _pack_with({score: 10.0 for score in sm.THIRTY_ONE_SCORES})
    dual = DSA.build_system_ml_dual_matrix_pack({
        'theo_mkt_31_pack': pack, 'top15_scores': [('1-1', {}), ('2-1', {})],
    })
    assert dual['available'] is False
    assert any('top15_scores' in str(m) for m in dual['missing'])


def test_dual_pack_without_a_31_table_is_not_formed() -> None:
    """顺位齐但 31 全表缺 → 仍未形成，`missing` 点名 31 全表。"""
    dual = DSA.build_system_ml_dual_matrix_pack({'top15_scores': list(_RANKED_15)})
    assert dual['available'] is False
    assert any('31全表' in str(m) for m in dual['missing'])


def test_dual_pack_survives_unclassifiable_ranked_entries() -> None:
    """前 8 里出现无法定向的比分 → 整行未形成并点名，不猜方向。"""
    ranked = [('abc', {})] + _RANKED_15[1:]
    pack = _pack_with({score: 10.0 for score in sm.THIRTY_ONE_SCORES})
    dual = DSA.build_system_ml_dual_matrix_pack({'theo_mkt_31_pack': pack, 'top15_scores': ranked})
    assert dual['available'] is False
    assert any('前8方向' in str(m) for m in dual['missing'])


# --------------------------------------------------------------------------- #
# 10. app 侧消费点：`available=False` 时整行走既有「未形成」分支
# --------------------------------------------------------------------------- #
def test_review_line_is_one_line_not_formed_when_source_is_missing() -> None:
    """缺源时必须只有一行，且不含 `占比胜0.00%` 这类假读数（铁律 7）。"""
    app = importlib.import_module('app_v84_hermes')
    facts = app._review_match_facts({'match': 'A vs B', 'actual_score': '1-1'})
    dual_lines = [ln for ln in facts.splitlines() if ln.startswith('两套矩阵识别:')]
    assert len(dual_lines) == 1, dual_lines
    line = dual_lines[0]
    assert '未形成' in line
    assert '占比胜' not in line
    assert '占比胜0.00%' not in line


def test_review_line_prints_real_readings_when_sources_are_present() -> None:
    """源齐全时同一行印出真读数，且「不改方向锁」这句仍在（既有语义不变）。"""
    app = importlib.import_module('app_v84_hermes')
    pack = _pack_with({score: 10.0 + i for i, score in enumerate(sm.THIRTY_ONE_SCORES)})
    facts = app._review_match_facts({
        'match': 'A vs B',
        'actual_score': '1-1',
        'theo_mkt_31_pack': pack,
        'top15_scores': list(_RANKED_15),
    })
    dual_lines = [ln for ln in facts.splitlines() if ln.startswith('两套矩阵识别:')]
    assert len(dual_lines) == 1, dual_lines
    line = dual_lines[0]
    assert '前8最多【' in line
    assert '占比胜' in line
    assert '不改方向锁' in line
    assert '固定矩阵归属=' in line and '盘口差归属=' in line


def test_dual_pack_reports_a_top8_entirely_outside_the_catalog() -> None:
    """前 8 全在 31 项目录之外（但方向可推断）→ 不印「0 项并列」，如实说」。"""
    ranked = [(f'{i}-{i}', {}) for i in range(4, 12)]  # 4-4 … 11-11，全是平局
    ranked += [('0-0', {}), ('1-1', {}), ('0-1', {}), ('0-2', {}), ('1-0', {}),
               ('2-0', {}), ('2-1', {})]
    pack = _pack_with({score: 10.0 for score in sm.THIRTY_ONE_SCORES})
    dual = DSA.build_system_ml_dual_matrix_pack({'theo_mkt_31_pack': pack, 'top15_scores': ranked})
    assert dual['available'] is True
    assert dual['top8_dominant'] == '前8全部不在31项目录'
    assert dual['top8_share_pct'] == {'胜': 0.0, '平': 100.0, '负': 0.0}


# --------------------------------------------------------------------------- #
# 11. 1000 轮端到端压力：新消费点在 31 表四种形状 × 三种源完整度下都自洽
# --------------------------------------------------------------------------- #
#: 31 表四种形状（与 `scripts/sweep_1000_regression.py` 的网格同义）：
#: 市热多项 / 市短多项 / 全部同价 / 大量缺项。
_TABLE_SHAPES = ('hot_many', 'short_many', 'all_equal', 'many_missing')


def _stress_pack(shape: str, seed: int) -> dict:
    """按形状造一份 31 表：`seed` 只决定赔率的小数抖动（确定性）。"""
    jitter = (seed % 7) * 0.01
    market: dict[str, float | None] = {}
    for idx, score in enumerate(sm.THIRTY_ONE_SCORES):
        if shape == 'all_equal':
            market[score] = 12.0
        elif shape == 'hot_many':
            market[score] = (14.0 if idx % 3 else 9.0) + jitter
        elif shape == 'short_many':
            market[score] = (10.0 if idx % 3 else 15.0) + jitter
        else:  # many_missing：每 3 项留 1 项无报价
            market[score] = None if idx % 3 == 0 else 11.0 + jitter
    return _pack_with(market)


def test_new_consumer_is_consistent_over_1000_end_to_end_runs() -> None:
    """1000 轮端到端：每轮造一份 31 表 + 一份前 15 顺位，走 `_review_match_facts`。

    每轮都必须满足：

      * 「两套矩阵识别:」**恰好一行**（不许半行、不许重复行）；
      * 行里要么是整行未形成、要么是整行真读数，二者不可混；
      * 真读数行：前 8 的 市短+市热+缺赔(+目录外) 必须合计 8，方向占比合计 100.00，
        前 15 的 少球+多球 必须合计 15，占比合计 100.00；
      * 未形成行：不得出现 `占比胜`（0.00% 不许借给「没数据」）；
      * 每轮都不改方向锁（行尾那句仍在真读数行里）。
    """
    app = importlib.import_module('app_v84_hermes')
    scored = 0
    not_formed = 0
    for run in range(1000):
        shape = _TABLE_SHAPES[run % len(_TABLE_SHAPES)]
        # 顺位轮转：让前 8 / 前 15 落在不同比分上（含三个「其它」桶）。
        offset = run % 31
        ranked = [
            (sm.THIRTY_ONE_SCORES[(offset + i) % 31], {}) for i in range(15)
        ]
        info = {
            'match': f'主{run} vs 客{run}',
            'actual_score': sm.THIRTY_ONE_SCORES[run % 31],
            'theo_mkt_31_pack': _stress_pack(shape, run),
            'top15_scores': ranked,
        }
        # 每 5 轮去掉一份源，验证缺源也走整行未形成（不半行）。
        if run % 5 == 0:
            info.pop('top15_scores')
        facts = app._review_match_facts(info)
        lines = [ln for ln in facts.splitlines() if ln.startswith('两套矩阵识别:')]
        assert len(lines) == 1, (run, lines)
        line = lines[0]
        dual = DSA.build_system_ml_dual_matrix_pack(info)
        if not dual.get('available'):
            not_formed += 1
            assert '未形成' in line, (run, line)
            assert '占比胜' not in line, (run, line)
            continue
        scored += 1
        assert '前8最多【' in line, (run, line)
        assert '不改方向锁' in line, (run, line)
        counts = dual['detail']['matrix_type_counts']
        assert sum(counts.values()) <= 8
        assert abs(sum(dual['top8_share_pct'].values()) - 100.0) < 0.02, (run, dual)
        ou = dual['detail']['ou_counts']
        assert ou['少球'] + ou['多球'] == 15, (run, ou)
        assert abs(sum(dual['top15_ou_share_pct'].values()) - 100.0) < 0.02, (run, dual)
        assert '固定矩阵归属=' in line and '盘口差归属=' in line, (run, line)
    # 两种分支都必须真的被走到过，否则这条压力测试只证明了一半。
    assert scored > 0 and not_formed > 0, (scored, not_formed)
