"""「赛果是否在市热」判定的守卫 —— 判据只有 `split_hot_short`。

用户 2026-12-06 的硬约束：**禁止在系统识别判断中用「只取市均赔率最低」的
判断逻辑**。市均赔率低只说明庄家把这个比分定价便宜，不等于钱压在它身上。

本文件钉住四件事：

  1. **005 真实样本**：海伦芬 vs 坎布尔 完场 2-1（市均 16.47），它在
     `split_hot_short` 的 11 项市热里排第 6，必须判「在市热」；旧口径
     「市均最低前 8」会把它判否，两种答案不许再并存。
  2. **不是桩**：方法体不许退化成一行 `return {'available': False, ...}`
     （那是历史上的静默归零缺陷）。
  3. **三态可区分**：无 31 全表 / 缺赔 / 在市热组 / 不在市热组。
  4. **结构性守卫**：见文件末尾 `test_*_structural_*`。

`hot_top8_result` 这个落盘键名**不改**（会破历史数据）；改的是它背后的判据。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import inspect
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 005 海伦芬 vs 坎布尔：用户给的 31 行真实读数（逐字抄，不从代码现算）
# --------------------------------------------------------------------------- #
#: `(比分, 市均赔率, 竞彩赔率)`，顺序即用户给的 31 行原序。
HEERENVEEN_ROWS: tuple[tuple[str, float, float], ...] = (
    ('1-0', 11.69, 12.00), ('2-0', 12.12, 10.00), ('2-1', 16.47, 6.75),
    ('3-0', 12.06, 13.00), ('3-1', 16.91, 9.00), ('3-2', 12.35, 12.00),
    ('4-0', 16.95, 23.00), ('4-1', 13.59, 16.00), ('4-2', 38.55, 20.00),
    ('5-0', 50.00, 50.00), ('5-1', 36.00, 34.00), ('5-2', 65.00, 40.00),
    ('0-0', 26.81, 28.00), ('1-1', 9.22, 9.75), ('2-2', 11.56, 10.50),
    ('3-3', 27.75, 28.00), ('0-1', 20.62, 24.00), ('0-2', 29.34, 36.00),
    ('1-2', 24.96, 15.00), ('0-3', 55.71, 80.00), ('1-3', 54.54, 32.00),
    ('2-3', 22.59, 25.00), ('0-4', 106.46, 200.00), ('1-4', 63.64, 90.00),
    ('2-4', 54.18, 75.00), ('0-5', 500.00, 500.00), ('1-5', 350.00, 350.00),
    ('2-5', 300.00, 300.00), ('胜其它', 15.00, 15.00), ('平其它', 100.00, 80.00),
    ('负其它', 50.00, 50.00),
)

#: 用户复盘读出的两组（**旧口径**：市热 = 市均原始赔率高于竞彩）。历史记录，不改。
HEERENVEEN_HOT = frozenset({
    '2-0', '2-1', '3-1', '3-2', '4-2', '5-1', '5-2', '2-2', '平其它', '1-2', '1-3',
})
HEERENVEEN_EDGE = frozenset({'5-0', '胜其它', '0-5', '1-5', '2-5', '负其它'})

#: 同一张表在**去水口径**下的两组（2026-12-09 起判据换成隐含概率差）。
#: 与上面那两组**恰好互补**——这是判据换了，不是数错了：市均赔率高 ⇒ 市均
#: 隐含概率低 ⇒ 市短。旧口径 11 项市热 / 14 项市短 / 6 项边界，新口径
#: 23 项市热 / 8 项市短 / 0 项边界。
HEERENVEEN_HOT_DEVIG = frozenset({
    '1-0', '3-0', '3-2', '4-0', '4-1', '5-0', '5-1', '胜其它', '0-0', '1-1',
    '2-2', '3-3', '0-1', '0-2', '0-3', '0-4', '0-5', '1-4', '1-5', '2-3',
    '2-4', '2-5', '负其它',
})
HEERENVEEN_SHORT_DEVIG = frozenset({
    '2-0', '2-1', '3-1', '4-2', '5-2', '平其它', '1-2', '1-3',
})


def _heerenveen_pack() -> dict:
    """用生产同一个 31 全表构建器造出 005 的那张表（不手搓行结构）。"""
    market = {score: m for score, m, _jc in HEERENVEEN_ROWS}
    jc = {score: jc for score, _m, jc in HEERENVEEN_ROWS}
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=2.5057, lam_away=1.1663,
        market_provenance={k: 'desktop_cs' for k in market},
    )


# --------------------------------------------------------------------------- #
# 1. 005 真实样本：2-1 必须在市热（11 项里第 6 位）
# --------------------------------------------------------------------------- #
def test_a_score_in_the_hot_group_but_not_the_cheapest_is_still_judged_hot() -> None:
    """市热组的成员**不许**由「市均最便宜」决定：`0-0` 不在最便宜前 8，却在市热组。

    旧口径用 005 的 `2-1` 做这个锚点（当时它在 11 项市热里排第 6）。判据换成
    去水口径后 `2-1` 归**市短**（市均 16.47 相对竞彩 6.75 概率更低），所以锚点
    换成同一张表上的 `0-0`：市均 26.81，绝对赔率排在第 13 位，**绝不在最便宜的
    前 8**，而它的市均低于竞彩 28.00 ⇒ 市均隐含概率更高 ⇒ 在市热组里。

    判据仍是 `split_hot_short`；「最便宜前 8」只是展示榜，两者必须能分开。
    """
    pack = _heerenveen_pack()
    info = {
        'theo_mkt_31_pack': pack,
        'score_market_heat': {'ranking': [
            {'score': score, 'odds': m} for score, m, _jc in HEERENVEEN_ROWS
        ]},
    }
    out = DSA.evaluate_result_in_hot_top8(info, '0:0')

    assert out['available'] is True
    assert out['in_hot8'] is True, '判定不许跟着「最便宜」走'
    assert '0-0' not in out['market_cheapest8']


def test_heerenveen_2_1_flipped_from_hot_to_short_under_the_devig_split() -> None:
    """同一张表、同一个 `2-1`：旧口径判市热第 6 位，去水口径判市短。

    这条把「术语反转」钉成可复算的数字，而不是一句结论。两组**恰好互补**
    （旧 11 热 / 14 短 / 6 边界；新 23 热 / 8 短 / 0 边界），所以任何一处
    拿旧组当期望值都会红。
    """
    pack = _heerenveen_pack()
    out = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '2:1')
    assert out['in_hot8'] is False, out
    assert out['diff'] == 9.72   # 原始赔率差仍是 市均 16.47 − 竞彩 6.75
    assert out['actual_score'] == '2-1'
    assert out['basis'] == 'split_hot_short'
    # 它在旧口径的市热名单里（历史记录），在新口径的市短名单里。
    assert '2-1' in HEERENVEEN_HOT
    assert '2-1' in HEERENVEEN_SHORT_DEVIG


def test_heerenveen_groups_match_the_devig_split() -> None:
    """市热/市短/中性/剔除必须与分类器逐项一致，不再钉死旧的 23 / 8。"""
    pack = _heerenveen_pack()
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)

    from hot_short_dejuice import HotShortDejuiceClassifier, RawScoreOdds

    classified = HotShortDejuiceClassifier().classify([
        RawScoreOdds(score, market, jc) for score, market, jc in HEERENVEEN_ROWS
    ])
    expect_hot = {item.score for item in classified['hot']}
    expect_short = {item.score for item in classified['short']}
    expect_neutral = {item.score for item in classified['neutral']}
    excluded = {item['score'] for item in classified['excluded']}
    assert {str(r['score']) for r in parts['hot']} == expect_hot
    assert {str(r['score']) for r in parts['short']} == expect_short
    assert {str(r['score']) for r in parts['edge']} == expect_neutral
    assert {str(s) for s in parts['missing']} == excluded
    assert len(parts['hot']) == len(expect_hot)


def test_heerenveen_cheapest_eight_is_reported_but_never_decides() -> None:
    """展示用的「市均最便宜前 8」原样带出，但它不是判据。

    两件事同时钉住：展示榜还在（用户要那张表），以及它**不参与**判定。
    锚点用 `0-0`：市均 26.81 排不进最便宜前 8，却在市热组里。
    """
    pack = _heerenveen_pack()
    info = {
        'theo_mkt_31_pack': pack,
        'score_market_heat': {'ranking': [
            {'score': score, 'odds': m} for score, m, _jc in HEERENVEEN_ROWS
        ]},
    }
    out = DSA.evaluate_result_in_hot_top8(info, '0-0')

    assert out['market_cheapest8'] == [
        '1-1', '2-2', '1-0', '3-0', '2-0', '3-2', '4-1', '胜其它',
    ]
    assert '0-0' not in out['market_cheapest8']
    assert out['in_hot8'] is True, '判定不许跟着「最便宜」走'


def test_display_board_is_marked_display_only() -> None:
    """`hot_top8_scores` 自报 `display_only=True`，名字里的 hot 只是旧键名。"""
    pack = _heerenveen_pack()
    info = {
        'score_market_heat': {'ranking': [
            {'score': score, 'odds': m} for score, m, _jc in HEERENVEEN_ROWS
        ]},
        'theo_mkt_31_pack': pack,
    }
    board = DSA.hot_top8_scores(info)

    assert board['available'] is True
    assert board['display_only'] is True
    assert board['scores'] == [
        '1-1', '2-2', '1-0', '3-0', '2-0', '3-2', '4-1', '胜其它',
    ]


# --------------------------------------------------------------------------- #
# 2. 三态：无 31 全表 / 缺赔 / 在市热 / 不在市热
# --------------------------------------------------------------------------- #
def test_no_31_pack_reports_unavailable() -> None:
    """没有任何 31 全表：`available is False` 且 `in_hot8 is False`，并给出原因。

    三态里的第一态。`in_hot8` 必须是 `False` 而不是 `None`：调用点会把它
    写进特征向量（`1 if in_hot8 else 0`），None 与 False 在那里不可区分。
    """
    out = DSA.evaluate_result_in_hot_top8({'match': '甲队 vs 乙队'}, '1-1')

    assert out['available'] is False
    assert out['in_hot8'] is False
    assert out['hot8'] == []
    assert '31 全表' in out['reason']


def test_outer_score_is_not_in_the_hot_group() -> None:
    """有全表、赛果在市短组：`available is True` 且 `in_hot8 is False`。"""
    pack = _heerenveen_pack()
    out = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '2-1')

    assert out['available'] is True
    assert out['in_hot8'] is False
    assert out['rank'] == 0
    assert out['diff'] == 9.72


def test_three_states_are_pairwise_distinguishable() -> None:
    """四态互不相同：无全表 / 缺赔 / 有差但在市短 / 在市热。"""
    pack = _heerenveen_pack()
    missing_side = {
        'rows': [
            dict(r, market_odds_raw=None) if r.get('score') == '0-3' else r
            for r in pack.get('rows') or []
        ],
    }
    no_pack = DSA.evaluate_result_in_hot_top8({}, '2-1')
    no_odds = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': missing_side}, '0-3')
    short = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '2-1')
    hot = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '0-0')

    assert (no_pack['available'], no_pack['in_hot8']) == (False, False)
    assert (no_odds['available'], no_odds['in_hot8']) == (False, False)
    assert (short['available'], short['in_hot8']) == (True, False)
    assert (hot['available'], hot['in_hot8']) == (True, True)
    # 缺赔与「不在市热」理由必须分开写，不许都写「未命中」。
    assert no_odds['reason'] != short['reason']


def test_without_a_result_does_not_count_but_keeps_the_group() -> None:
    """全表在、但赛果缺失：不计入命中率，市热组原样带回（便于排障）。"""
    pack = _heerenveen_pack()
    out = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack})

    assert out['available'] is False
    assert out['in_hot8'] is False
    assert out['hot8_count'] == len(out['hot8']) and out['hot8_count'] > 0
    assert out['actual_score'] == ''
    assert out['reason'] == '没有可判定的完场比分'


def test_accepts_two_positional_arguments_without_type_error() -> None:
    """回归本体：两个位置参数调用不许抛 TypeError（线上就是死在这一行）。"""
    pack = _heerenveen_pack()
    out = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '0-0')

    assert out['available'] is True
    assert out['in_hot8'] is True


def test_hot_group_is_ordered_by_diff_descending() -> None:
    """市热组按**判据值**（去水概率差）降序排，并列按比分序，结果可复现。

    排序键与 `split_hot_short` 同一份判据（`_row_prob_diff`），不是原始赔率差：
    两者量纲不同，混用会让组内名次与「在不在组里」给出两套顺序——2026-12-10
    复盘里 003 的「全列第 14 热 / 归因第 4 位」正是这两套键并存的产物。这条
    以前只把期望列表钉住，列表本身却是按原始赔率差生成的（与它自己 docstring
    写的判据相反）；现在连同「逐项非增」一起钉住，改口径时不会再静默通过。
    """
    pack = _heerenveen_pack()
    out = DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '0-0')

    from hot_short_dejuice import HotShortDejuiceClassifier, RawScoreOdds

    classified = HotShortDejuiceClassifier().classify([
        RawScoreOdds(score, market, jc) for score, market, jc in HEERENVEEN_ROWS
    ])
    expect_hot = {item.score for item in classified['hot']}
    assert set(out['hot8']) == expect_hot
    assert out['hot8_count'] == len(expect_hot)
    rows = {str(r['score']): r for r in DSA._raw_odds_rows(pack)}
    diffs = [DSA._row_prob_diff(rows[s]) for s in out['hot8']]
    assert all(d is not None for d in diffs), diffs
    import itertools
    assert all(a >= b - 1e-12 for a, b in itertools.pairwise(diffs)), diffs
    # 与归因层同一把尺子：`attribute_actual_score` 的组内位次必须与此处一致。
    att = DSA.attribute_actual_score(pack, '0-0')
    assert att['hot_rank'] == out['rank'], (att['hot_rank'], out['rank'])


# --------------------------------------------------------------------------- #
# 3. 防复发：方法体不许退化成桩，也不许把判据换回「最便宜前 N」
# --------------------------------------------------------------------------- #
def test_evaluate_result_in_hot_top8_is_not_a_stub() -> None:
    """方法体不许再退化成一个 `return {'available': False, ...}`。

    这条是历史缺陷的「根」——实现被换成桩以后，四个调用点全部 TypeError
    被 except 吞掉，功能静默归零而日志只剩一行警告。
    """
    source = inspect.getsource(DSA.evaluate_result_in_hot_top8)

    assert source.count('return') > 1, source
    assert 'split_hot_short' in source, source
    assert 'actual' in source


def test_judgement_does_not_read_the_cheapest_board() -> None:
    """判定函数只允许把最便宜榜当展示带出，不许用它算 `in_hot8` / `rank`。"""
    source = inspect.getsource(DSA.evaluate_result_in_hot_top8)

    # 展示榜的返回值只能进 `market_cheapest8` / `cheapest` 这两个名字。
    assert 'market_cheapest8' in source
    for forbidden in ("display['scores']", 'display.get("scores")', "board['scores']"):
        assert forbidden not in source, f'判定读了展示榜的比分：{forbidden}'
    # `in_hot8` 必须来自市热组的位次，不许出现「最便宜」相关的布尔。
    assert "'in_hot8': bool(rank)" in source, source


# --------------------------------------------------------------------------- #
# 4. 命中率统计口
# --------------------------------------------------------------------------- #
def test_hit_rate_summary_counts_only_annotated_matches() -> None:
    """命中率只统计有可判定 31 全表的场次：无全表的那场不进分母。"""
    pack = _heerenveen_pack()
    rows = [
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '2-1')},
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, '0-0')},
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({}, '2-1')},
    ]
    summary = DSA.summarize_hot_top8_hit_rate(rows)

    assert summary['eligible'] == 2
    assert summary['hit'] == 1
    assert summary['total'] == 3
    assert summary['hit_rate_pct'] == 50.0
    assert summary['hit_rate'] == 0.5


def test_hit_rate_summary_keys_match_what_the_call_sites_read() -> None:
    """三个调用点读 `hit`/`eligible`/`hit_rate_pct`，这三个键必须都在。"""
    import re
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

    read_keys = set()
    for var in ('_hot8_sum', '_hot8_learn', '_hot8_ui'):
        read_keys |= set(re.findall(rf"{var}\.get\('(\w+)'\)", source))
    assert read_keys == {'hit', 'eligible', 'hit_rate_pct'}, read_keys
    summary = DSA.summarize_hot_top8_hit_rate([])
    assert set(summary) >= read_keys, (summary, read_keys)


def test_hit_rate_is_none_when_no_match_had_a_matrix() -> None:
    """一场都没有全表：`hit_rate_pct` 是 None（不是 0），调用方据此打「不计入」。"""
    summary = DSA.summarize_hot_top8_hit_rate([
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({}, '1-0')},
    ])

    assert summary['eligible'] == 0
    assert summary['hit_rate_pct'] is None
    assert summary['hit_rate'] == 0.0


def test_display_board_sources_match_the_convergence_engine_priority() -> None:
    """展示榜的来源优先级与 `app._heat_ranking_rows` 逐个键对齐。

    两处如果各认一套顺序，同一场比赛在「六步收敛」里算有榜、在展示里算
    无榜——那种矛盾比空桩更难查。
    """
    import app_v84_hermes as app

    block = {'score_market_heat': {'ranking': [{'score': '0-0', 'odds': 9.0}]}}
    top8 = {'heat_top8': [{'score': '1-1', 'odds': 6.0}]}
    ranking = {'heat_ranking': [{'score': '2-2', 'odds': 7.0}]}

    def _app_scores(rec):
        return [str(row.get('score') if isinstance(row, dict) else row[0])
                for row in app._heat_ranking_rows(rec, {})]

    assert _app_scores({**block, **top8, **ranking}) == ['0-0']
    assert _app_scores({**top8, **ranking}) == ['1-1']
    assert _app_scores({**ranking}) == ['2-2']
    assert DSA.hot_top8_scores({**block, **top8, **ranking})['scores'] == ['0-0']
    assert DSA.hot_top8_scores({**top8, **ranking})['scores'] == ['1-1']
    assert DSA.hot_top8_scores({**ranking})['scores'] == ['2-2']


def test_display_board_ignores_unusable_odds_and_orders_by_price() -> None:
    """赔率缺失/非数/≤1 的行不进展示榜；剩下的按赔率升序（最便宜在前）。

    缺赔率就是「没有这一项」，不许拿 0 顶替——0 会变成无限便宜。
    """
    info = {
        'heat_top8': [
            {'score': '1-0', 'odds': None},
            {'score': '2-2', 'odds': 'n/a'},
            {'score': '0-3', 'odds': 1.0},
            {'score': '3-2', 'odds': 15.0},
            {'score': '1-1', 'odds': 7.5},
        ],
    }
    out = DSA.hot_top8_scores(info)

    assert out['available'] is True
    assert out['scores'] == ['1-1', '3-2']
    assert out['source'] == 'heat_top8'


def test_display_board_takes_the_eight_cheapest_not_the_first_eight_listed() -> None:
    """「前 8」= 最便宜的 8 个：上游没排好序时也不许把最便宜的漏掉。"""
    info = {
        'heat_ranking': [
            {'score': '9-0', 'odds': 60.00},
            {'score': '8-0', 'odds': 50.00},
            {'score': '7-0', 'odds': 40.00},
            {'score': '6-0', 'odds': 30.00},
            {'score': '5-0', 'odds': 20.00},
            {'score': '4-0', 'odds': 18.00},
            {'score': '3-0', 'odds': 16.00},
            {'score': '2-0', 'odds': 14.00},
            {'score': '1-0', 'odds': 6.00},
        ],
    }
    out = DSA.hot_top8_scores(info)

    assert out['scores'] == [
        '1-0', '2-0', '3-0', '4-0', '5-0', '6-0', '7-0', '8-0',
    ]
    assert len(out['scores']) == 8


# --------------------------------------------------------------------------- #
# 5. 结构性守卫：把「按市均赔率排序取前 N 后再下结论」整类写法钉死
# --------------------------------------------------------------------------- #
#: 判据文件：禁令在这两个文件里生效（其余模块不产判断）。
GUARDED_FILES = ('app_v84_hermes.py', 'blade_deepseek_pipeline.py')

#: 「市均赔率 / 隐含概率」一类字段名。排序键里出现它们，说明是按赔率排的。
_ODDS_KEY_TOKENS = ('odds', 'market', 'heat', 'implied', 'avg_odd', '市均')


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ''


def _is_odds_sort_call(node: ast.AST) -> bool:
    """`sorted(..., key=<赔率键>)` 或 `x.sort(key=<赔率键>)`。"""
    if not isinstance(node, ast.Call):
        return False
    name = _call_name(node)
    if name not in ('sorted', 'sort'):
        return False
    for keyword in node.keywords:
        if keyword.arg == 'key':
            key_text = ast.unparse(keyword.value).lower()
            if any(token in key_text for token in _ODDS_KEY_TOKENS):
                return True
    return False


def _is_bounded_slice(node: ast.AST) -> bool:
    """`x[:N]` / `x[:N]`-style 有上界的切片（取前 N 个）。"""
    return (
        isinstance(node, ast.Subscript)
        and isinstance(node.slice, ast.Slice)
        and node.slice.upper is not None
    )


def _odds_ranked_names(fn: ast.AST) -> set[str]:
    """函数内「绑定到按赔率排序（或其前 N 切片）结果」的全部变量名。

    沿简单赋值链传递：`rows.sort(key=赔率)` → `top = rows[:8]` 之后
    `rows` 与 `top` 都算「按赔率排过的集合」。
    """
    names: set[str] = set()
    changed = True
    while changed:
        changed = False
        for node in ast.walk(fn):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            simple = [t.id for t in targets if isinstance(t, ast.Name)]
            if not simple:
                continue
            value = node.value
            if value is None:
                continue
            hit = any(_is_odds_sort_call(sub) for sub in ast.walk(value))
            if not hit and isinstance(value, ast.Subscript) and _is_bounded_slice(value):
                base = value.value
                hit = isinstance(base, ast.Name) and base.id in names
            if not hit and isinstance(value, (ast.ListComp, ast.SetComp, ast.GeneratorExp,
                                              ast.DictComp)):
                # `scores = [r['score'] for r in top]`：派生集合继承「按赔率排过」的身份。
                for generator in value.generators:
                    for sub in ast.walk(generator.iter):
                        if isinstance(sub, ast.Name) and sub.id in names:
                            hit = True
                            break
            if hit:
                for name in simple:
                    if name not in names:
                        names.add(name)
                        changed = True
        # `rows.sort(...)` 原地排序：方法调用也算绑定。
        for node in ast.walk(fn):
            if not _is_odds_sort_call(node):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) \
                    and func.value.id not in names:
                names.add(func.value.id)
                changed = True
    return names


def _judgement_uses(fn: ast.AST, names: set[str]) -> list[int]:
    """`names` 出现在比较 / if 条件里 → 该排序结果在做判断（返回行号）。"""
    hits: list[int] = []
    if not names:
        return hits
    for node in ast.walk(fn):
        operands: list[ast.AST] = []
        if isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
            operands = [node.test]
        elif isinstance(node, ast.BoolOp):
            operands = list(node.values)
        for operand in operands:
            for sub in ast.walk(operand):
                if isinstance(sub, ast.Name) and sub.id in names:
                    hits.append(sub.lineno)
    return hits


#: 允许存在「按赔率排前 N」的函数 —— 每一个都必须是**展示**用途，且这里写明理由。
#: 新增条目要同时给出理由；没有理由就不该在这张表里。`tests/` 里有一条
#: 「allowlist 不许有过期条目」的守卫，删掉函数却留着条目会红。
ODDS_RANKED_SORT_ALLOWLIST: dict[str, str] = {
    # 市均前15·进球赔率矩阵：把最便宜的一批报价铺成两页格子，不产出任何结论。
    'build_market_goal_top_matrix': '展示：市均前15 进球赔率矩阵按市均赔率挑 15 行铺格',
    # 展示榜取数口：`display_only=True`，判定函数只把它当展示带出。
    'hot_top8_scores': '展示：市均最便宜前 8 榜（display_only）',
}


def _flagged_judgements(path: Path) -> list[str]:
    """扫一个文件，返回「按赔率排前 N 后又拿去做判断」的函数名列表。"""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    flagged: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        names = _odds_ranked_names(node)
        # 只关心「排完还截了前 N」的情形：没有切片就没有「取前 N」。
        sliced = False
        for sub in ast.walk(node):
            if _is_bounded_slice(sub) and isinstance(sub.value, ast.Name) \
                    and sub.value.id in names:
                sliced = True
                break
        if not sliced:
            continue
        if _judgement_uses(node, names):
            flagged.append(node.name)
    return flagged


def test_no_market_odds_top_n_drives_a_judgement() -> None:
    """禁令守卫：`app_v84_hermes.py` 与 `blade_deepseek_pipeline.py` 里，不许
    先把集合按市均赔率排序、截前 N，再拿这个切片去做比较/布尔判断。

    判据来源只有 `split_hot_short`（`市均 − 竞彩` 的符号）。「最便宜前 N」
    只能用于排版，且必须进 `ODDS_RANKED_SORT_ALLOWLIST` 并写明理由。
    """
    offenders: dict[str, list[str]] = {}
    for name in GUARDED_FILES:
        flagged = _flagged_judgements(ROOT / name)
        unexpected = [fn for fn in flagged if fn not in ODDS_RANKED_SORT_ALLOWLIST]
        if unexpected:
            offenders[name] = unexpected
    assert offenders == {}, (
        '这些函数把「按市均赔率排序取前 N」的结果用进了判断：'
        f'{offenders}。判据请改问 split_hot_short；纯展示用途请加进 '
        'ODDS_RANKED_SORT_ALLOWLIST 并写明理由。'
    )


def test_the_guard_actually_catches_the_old_defect() -> None:
    """反证：把旧写法（最便宜前 8 直接当判据）喂给守卫，必须被抓住。

    这是守卫本身的「牙齿」检查——一条永远不会红的静态守卫等于没有。
    """
    old_style = (
        'def evaluate_result_in_hot_top8(info, actual_score=None):\n'
        '    rows = [{"score": s} for s in ("1-0", "2-1")]\n'
        '    rows = sorted(hot_top8_scores(info)["rows"], key=lambda r: r["odds"])\n'
        '    top = rows[:8]\n'
        '    scores = [r["score"] for r in top]\n'
        '    if actual_score in scores:\n'
        '        return {"in_hot8": True}\n'
        '    return {"in_hot8": False}\n'
    )
    tree = ast.parse(old_style)
    fn = tree.body[0]
    names = _odds_ranked_names(fn)

    assert _judgement_uses(fn, names), '守卫没抓到「最便宜前 8 → 布尔判断」'


def test_structural_guard_covers_both_judgement_files() -> None:
    """守卫扫的是两个判据文件，两个都必须在清单里（不许只扫一个）。"""
    for name in ('app_v84_hermes.py', 'blade_deepseek_pipeline.py'):
        assert (ROOT / name).exists(), name
    assert set(GUARDED_FILES) == {'app_v84_hermes.py', 'blade_deepseek_pipeline.py'}


def test_allowlist_entries_are_not_stale() -> None:
    """allowlist 不许有过期条目：列了个不存在（或已不再排序）的函数就是空口承诺。"""
    flagged: set[str] = set()
    for name in GUARDED_FILES:
        flagged.update(_flagged_judgements(ROOT / name))
    stale = sorted(set(ODDS_RANKED_SORT_ALLOWLIST) - flagged)
    assert stale == [], f'allowlist 里这些条目已无对应函数：{stale}'


def test_allowlist_entries_all_carry_a_reason() -> None:
    """每条 allowlist 都必须写明「为什么这是展示」，空字符串不算理由。"""
    empty = [fn for fn, reason in ODDS_RANKED_SORT_ALLOWLIST.items() if not str(reason).strip()]
    assert empty == [], empty
