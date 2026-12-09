"""数学与逻辑漏洞审计（2026-12-06）的回归守卫。

本文件钉住**四条已复算坐实**的缺陷，每条都是「写出来了但永远不成立」或
「同一事实两个答案」的形状：

A. **取整后再判符号**：`_raw_odds_rows` 的 `diff` 是 2 位展示值，
   `market − jc = +0.004` 会被取整成 `0.0` 并判成「边界」；而
   `hot_short_diagnostic` 用未取整值，同一张表两处给出不同的市热项数
   （实测 市热 2 vs 市热 0）。修法：判据读 `diff_exact`，分桶只有一个函数。

B. **「算出来是空」被当成「没取到」**：市短名单本来就该是空列表时，
   旧实现把它写进 `missing`，于是整个第五步被停、已经算对的
   `defense_focus` 被抹成 `neutral`。

C. **「其它」只认一种写法**：`胜其他`（「他」）会被 `_score_wdl` 判成空串，
   `_is_other_bucket` 判成「不是汇总格」，于是它挤进候选池、进市热/市短名单。

D. **球均赔的分母是列号而不是总进球数**：`6球` 列放三项时，用户算例是
   `61.53 ÷ 18 = 3.42`，按列号除是 `61.53 ÷ 6 = 10.26`。两张表因此对同一列
   给出两个数。

E. **中文盘口的解析分支不可达**：`_safe_float_line` 先 `return float(val)`
   再写中文解析，`float('受平手/半球')` 抛 ValueError，异常被外层吞掉，
   整场退化成「没有盘口样本」。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    _poisson = pipe._poisson_score_probs

DSA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# A. 判据不读展示值：极小的去水概率差也要有方向，不许被取整成「同价」
# --------------------------------------------------------------------------- #
def _tiny_gap_pack() -> dict:
    """31 项里两项带明确方向，其中一项的差小到 2 位展示读不出。

    `1-0` 的市均比竞彩低 0.004（市均隐含概率略高 ⇒ 市热）；`1-1` 的市均比竞彩
    高 0.20（市短）。其余项同价。

    **去水口径的一个固有性质**：两侧各自归一后，等价的项仍会分到一点补偿性
    偏移（两个总量不再相等），所以这里**不断言「其余 29 项都是边界」**——
    只钉「`1-0` 的差虽小、方向仍为市热」这一件事。
    """
    rows = []
    for index, option in enumerate(pipe.JCZQ_ODDS_ORDER):
        market = 10.0 + index * 0.5
        jc = market
        if option == '1-0':
            market = round(market - 0.004, 3)
        elif option == '1-1':
            market = round(market + 0.20, 3)
        rows.append({'score': option, 'market_odds_raw': market, 'jc_odds_raw': jc})
    return {'rows': rows}


def test_sub_cent_positive_gap_is_hot_not_edge() -> None:
    """差极小但仍大于 0：必须进市热，不能因为展示取整变 0.00 就判成边界。"""
    rows = DSA._raw_odds_rows(_tiny_gap_pack())
    by_score = {r['score']: r for r in rows}
    # 展示值（原始赔率差，2 位）与判据值（去水概率差）是两个字段
    assert by_score['1-0']['diff'] == 0.0
    assert by_score['1-0']['diff_exact'] == pytest.approx(-0.004, abs=1e-9)
    assert by_score['1-0']['prob_diff'] is not None
    assert by_score['1-0']['prob_diff'] > 0, by_score['1-0']['prob_diff']
    parts = DSA.split_hot_short(rows)
    hot = {str(r['score']) for r in parts['hot']}
    short = {str(r['score']) for r in parts['short']}
    assert '1-0' in hot, sorted(hot)
    assert '1-0' not in short
    assert '1-1' in short, sorted(short)


def test_equal_prices_across_the_whole_table_are_all_boundary() -> None:
    """31 项两家完全同价 ⇒ 两侧归一后概率完全相等 ⇒ 31 项全是边界（不是市热）。"""
    rows = [
        {'score': option, 'market_odds_raw': 10.0 + index, 'jc_odds_raw': 10.0 + index}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]
    parts = DSA.split_hot_short(rows)
    assert len(parts['edge']) == len(rows)
    assert parts['hot'] == [] and parts['short'] == []


def test_diagnostic_and_split_agree_on_the_same_pack() -> None:
    """两个口径必须给同一个项数——它们读的是同一张表、同一份差。

    `split_hot_short` 与 `hot_short_diagnostic` 的 `prob` 组读的都是**去水概率差**
    （前者现算 `prob_diff`，后者读 31 表的 `market` / `jc_odds_pct` 两列），
    同一张表上两处项数必须相等。这里用生产构建器造表，让两列都在。
    """
    market, jc = {}, {}
    for index, option in enumerate(pipe.JCZQ_ODDS_ORDER):
        base = 10.0 + index * 0.5
        market[option] = base
        jc[option] = round(base * 0.90, 2) if index % 3 else round(base * 1.08, 2)
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    diag = DSA.hot_short_diagnostic(pack)
    assert diag['prob']['hot'] == len(parts['hot']) > 0
    assert diag['prob']['short'] == len(parts['short']) > 0
    assert diag['prob']['edge'] == len(parts['edge'])
    # 原始赔率差那一组是**另一把尺子**（展示口径），项数与判据不同是正常的。
    assert diag['raw']['hot'] + diag['raw']['short'] == 31


def test_attribution_reads_the_exact_gap_too() -> None:
    """归因的分桶同样读未取整的判据值：极小正差是 hot_only，不是 boundary。"""
    out = DSA.attribute_actual_score(_tiny_gap_pack(), '1-0')
    assert out['in_hot'] is True
    assert out['on_boundary'] is False
    assert out['verdict'] == 'hot_only', out


def test_diff_bucket_is_the_single_splitter() -> None:
    """分桶只有一份实现：`split_hot_short` 与 `hot_short_diagnostic` 都走它。"""
    assert DSA._diff_bucket(0.004) == 'hot'
    assert DSA._diff_bucket(-0.004) == 'short'
    assert DSA._diff_bucket(0.0) == 'edge'
    assert DSA._diff_bucket(None) == 'missing'
    # 容差只吸收浮点噪声（1e-9），不吸收任何人类可读的赔率差。
    assert DSA._diff_bucket(1e-12) == 'edge'
    assert DSA._diff_bucket(-1e-12) == 'edge'
    assert DSA._diff_bucket(1e-6) == 'hot'
    assert DSA._diff_bucket(-1e-6) == 'short'
    # 浮点残差（真正的同价算出来的）必须落边界，不被归到某一侧。
    assert DSA._diff_bucket((1.0 / 3.0) - 0.333333) == 'hot'   # 3.3e-7 是真实差
    assert DSA._diff_bucket(1.10 - 1.10) == 'edge'


# --------------------------------------------------------------------------- #
# B. 算出来是空 ≠ 没取到
# --------------------------------------------------------------------------- #
def _pool(lh: float, la: float) -> dict[str, float]:
    probs = {s: float(v) for s, v in _poisson(lh, la).items() if '-' in s}
    return dict(sorted(probs.items(), key=lambda kv: -kv[1])[:15])


def _all_edge_pack() -> dict:
    """31 项两家完全同价：有价行齐全，但市热与市短**都算得出是空**。

    ## 去水口径下一个必须说清的结构性事实

    去水概率差逐项求和恒为 **0**（两侧各自归一到 100 再相减）。所以「市短 0 项
    而市热 31 项」在新口径下**不可能发生**——那正是旧口径的病根（竞彩整列
    系统性偏低时 1/m − 1/j 恒正）。空名单只有一种来源：**整张表两家同价**，
    此时两侧同时为空、31 项全落边界。

    于是「市短算出来是空、市热非空」这种形状在新口径下不可达；
    「本场无此类比分」的披露仍必须有，用这张全同价表构造。
    """
    return {'rows': [
        {'score': option,
         'market_odds_raw': round(10.0 + index * 0.5, 2),
         'jc_odds_raw': round(10.0 + index * 0.5, 2),
         'market': 100.0 / len(pipe.JCZQ_ODDS_ORDER),
         'jc_odds_pct': 100.0 / len(pipe.JCZQ_ODDS_ORDER),
         'delta': 0.0}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]}


#: 旧口径的「31 项全热」构造，**保留但不再使用**：它在新口径下恒为空表
#: （两侧归一后求和为 0，不可能全热）。留在文件里是为了让「为什么不这么做」
#: 有据可查，由 `test_hot_with_empty_short_is_structurally_impossible` 钉住。
def _all_hot_pack_raw_odds() -> dict:
    return {'rows': [
        {'score': option,
         'market_odds_raw': round(10.0 + index + 0.3, 2),
         'jc_odds_raw': 10.0 + index,
         'market': 100.0 / 31, 'jc_odds_pct': 100.0 / 31, 'delta': 0.0}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]}


def test_hot_with_empty_short_is_structurally_impossible() -> None:
    """新口径下「市热非空而市短为空」不可能出现（差求和恒为 0）。

    这条是本次口径切换最重要的结构性质：它从数学上消灭了「市短恒 0 ⇒ 归因永远
    只能落市热」那个病根，而不是靠调阈值让市短偶尔出现几次。
    """
    for pack in (_all_hot_pack_raw_odds(), _all_edge_pack()):
        rows = DSA._raw_odds_rows(pack)
        parts = DSA.split_hot_short(rows)
        priced = [r for r in rows if r.get('prob_diff') is not None]
        diffs = [r['prob_diff'] for r in priced]
        assert abs(sum(diffs)) < 1e-9, sum(diffs)
        if parts['hot']:
            assert parts['short'], '市热非空但市短为空 —— 去水口径被破坏'
        if parts['short']:
            assert parts['hot'], '市短非空但市热为空 —— 去水口径被破坏'
    # 全同价那张：31 项全落边界，两侧都空。
    parts = DSA.split_hot_short(DSA._raw_odds_rows(_all_edge_pack()))
    assert parts['hot'] == [] and parts['short'] == []
    assert len(parts['edge']) == 31


def test_empty_short_list_does_not_disable_stage_five() -> None:
    """市短名单为空时第五步照常跑：`defense_focus` 不许被抹成 neutral。"""
    pool = _pool(1.4, 1.1)
    out = DSA.run_critical_matrix(
        pack=_all_edge_pack(),
        candidates_15=list(pool),
        poisson_probs=dict(pool),
        max_exposure_dir='home', hot_score='1-0', defense_focus='draw',
        ou_line=2.5, over_odds=1.95,
    )
    assert out['empty_groups'], out
    assert 'market_short_scores' in out['empty_groups'], out['empty_groups']
    assert '第五步' not in out['disabled_stages'], out['disabled_stages']
    assert out['ctx']['defense_focus'] == 'draw', out['ctx']
    # 空列表仍然进了 ctx（引擎要的是空列表，不是「这个键不存在」）
    assert out['ctx']['market_short_scores'] == []


def test_empty_groups_are_disclosed_to_the_reader() -> None:
    """报告必须写「本场无此类比分（已算过）」——读者不能把它读成取数失败。"""
    pool = _pool(1.4, 1.1)
    out = DSA.run_critical_matrix(
        pack=_all_edge_pack(),
        candidates_15=list(pool), poisson_probs=dict(pool),
        max_exposure_dir='home', hot_score='1-0', defense_focus='draw',
        ou_line=2.5, over_odds=1.95,
    )
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(out))
    assert '本场无此类比分' in text, text
    assert '市短比分' in text, text
    # 不许把它写成「缺 market_short_scores」
    assert '缺 market_short_scores' not in text, text


def test_truly_missing_sets_still_disable_and_report() -> None:
    """**整表没有有价行**仍是「没取到」：那时空名单照旧进 missing 并停刀。

    这条是上一条的反向守卫：把「算出来是空」放宽成「什么都不缺」,
    就会让真正缺数据的一场也打绿灯。
    """
    out = DSA.run_critical_matrix(
        pack={},
        candidates_15=list(_pool(1.4, 1.1)), poisson_probs=dict(_pool(1.4, 1.1)),
        max_exposure_dir='home', hot_score='1-0', defense_focus='draw',
        ou_line=2.5, over_odds=1.95,
    )
    assert 'market_heat_dirs' in out['missing'], out['missing']
    assert out['disabled_stages']['第二刀'] == ['market_heat_dirs', 'market_heat_scores']
    assert out['empty_groups'] == []


# --------------------------------------------------------------------------- #
# C. 「其它」两种写法都要认
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('score,expected', [
    ('胜其它', '胜'), ('胜其他', '胜'),
    ('平其它', '平'), ('平其他', '平'),
    ('负其它', '负'), ('负其他', '负'),
])
def test_score_wdl_accepts_both_spellings(score: str, expected: str) -> None:
    assert pipe._score_wdl(score) == expected


@pytest.mark.parametrize('score', ['胜其它', '胜其他', '平其它', '平其他',
                                   '负其它', '负其他'])
def test_other_bucket_accepts_both_spellings(score: str) -> None:
    assert pipe._is_other_bucket(score) is True
    # 三个「其它」都归 7+，两种写法都要能进列
    assert pipe._goal_bucket_of(score) == '7+'


def test_score_wdl_does_not_swallow_a_normal_score() -> None:
    """「其它」判据不能宽到把普通比分也吃掉。"""
    for score, expected in (('1-0', '胜'), ('0-0', '平'), ('0-1', '负')):
        assert pipe._score_wdl(score) == expected
        assert pipe._is_other_bucket(score) is False


def test_other_bucket_never_enters_the_candidate_pool() -> None:
    """「胜其他」必须和「胜其它」一样被候选池排除（这是它挤进池的那条路）。"""
    rows = []
    for index, option in enumerate(pipe.JCZQ_ODDS_ORDER):
        score = '胜其他' if option == '胜其它' else option
        rows.append({
            'score': score,
            'market_odds_raw': 10.0 + index,
            'jc_odds_raw': 10.0 + index,
            'market': 3.0,
            'jc_odds_pct': 3.0,
            'delta': 0.0,
        })
    report = pipe.recognize_cs31_hot_short(rows)
    assert report['valid_rows'] == 31
    assert all(not pipe._is_other_bucket(s) for s in report['candidates_15']), (
        report['candidates_15']
    )


# --------------------------------------------------------------------------- #
# D. 球均赔：分母是「该列总进球数」，两张表必须同值
# --------------------------------------------------------------------------- #
def test_user_sample_denominator_is_total_goals_not_column_index() -> None:
    """用户算例反推：6球 61.53÷18=3.42、7+ 175.66÷28=6.27、1球 15.45÷2=7.72。

    按列号除会得到 10.26 / 25.09 / 15.45——三列全不符。这条把用户算例
    直接写成断言，任何「改回按列号除」的改动都会在这里变红。
    """
    import score_matrices as sm

    assert round((13.00 + 21.58 + 26.95) / sm.column_goals(
        '6球', ['4-2', '3-3', '2-4']), 2) == 3.42
    assert round((15.00 + 47.10 + 72.49 + 41.07) / sm.column_goals(
        '7+', ['5-2', '胜其它', '平其它', '负其它']), 2) == 6.27
    assert round((7.65 + 7.80) / sm.column_goals('1球', ['1-0', '0-1']), 2) == 7.72
    # 0球 是唯一固定值
    assert sm.column_goals('0球', ['0-0']) == 3


def test_column_goals_counts_every_scoring_option() -> None:
    """分母 = 各项进球数之和；「其它」各按 7 计，认不出的不计数。"""
    import score_matrices as sm

    assert sm.column_goals('3球', ['2-1', '3-0', '0-3']) == 9
    assert sm.column_goals('7+', ['胜其它']) == 7
    assert sm.column_goals('7+', ['胜其它', '负其它']) == 14
    # 5-2 本身是 7 球，与「其它」同折算
    assert sm.column_goals('7+', ['5-2']) == 7


# --------------------------------------------------------------------------- #
# E. 中文盘口解析分支必须可达（且 AH 与 OU 的正负号不同）
# --------------------------------------------------------------------------- #
def _app():
    import os
    os.environ.setdefault('BLADE_HEADLESS', '1')
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return importlib.import_module('app_v84_hermes')


def test_chinese_handicap_text_reaches_the_calibration() -> None:
    """`受平手/半球` + `两球半` 必须真的参与 λ 校准，不是静默降级。

    修复前：`_safe_float_line` 里 `return float(val)` 在中文解析之前，
    `float('受平手/半球')` 抛 ValueError，异常被外层的
    `except (KeyError, TypeError, ZeroDivisionError, ValueError)` 接住，
    `avg_ah_line` / `avg_ou_line` 一起变 None → 直接返回历史 λ。
    手算：AH=+0.25、OU=2.5 → implied λ = (1.125, 1.375)；
    深度 0.25 → alpha_market 0.70；历史 λ (1.4, 1.1) →
    fused = 1.125×0.7 + 1.4×0.3 = 1.2075 / 1.375×0.7 + 1.1×0.3 = 1.2925。
    """
    app = _app()
    with contextlib.redirect_stdout(io.StringIO()):
        h, a = app.calibrate_lambdas_by_market(
            1.4, 1.1, [{'ah': {'line': '受平手/半球'}, 'ou': {'line': '两球半'}}],
        )
    assert h == pytest.approx(1.2075, abs=1e-4), (h, a)
    assert a == pytest.approx(1.2925, abs=1e-4), (h, a)
    # 与「本来就是数字」的同一组盘口给出**相同**结果（同一份判据，不是两套）。
    with contextlib.redirect_stdout(io.StringIO()):
        h_num, a_num = app.calibrate_lambdas_by_market(
            1.4, 1.1, [{'ah': {'line': 0.25}, 'ou': {'line': 2.5}}],
        )
    assert (h, a) == (h_num, a_num)


def test_ou_text_is_read_unsigned_not_like_a_handicap() -> None:
    """`两球半` 在大小球上必须是 2.5，不是 -2.5。

    `_500_clean_line` 的口径是「主让为负」，那是亚盘的；同一把尺子读大小球
    会给出 -2.5，再被 `standardize_ou_line`（`<= 0 → None`）拒掉，
    于是「中文盘口可解析」在 OU 上仍然是空。
    """
    app = _app()
    assert app._500_clean_line('两球半') == -2.5      # 亚盘口径（有符号）
    with contextlib.redirect_stdout(io.StringIO()):
        h, a = app.calibrate_lambdas_by_market(
            1.4, 1.1, [{'ah': {'line': 0.25}, 'ou': {'line': '两球半'}}],
        )
    # OU 若被读成 -2.5，avg_ou_line 会是 None，返回值就等于历史 λ。
    assert (h, a) != (1.4, 1.1), (h, a)
    assert a == pytest.approx(1.2925, abs=1e-4), (h, a)


def test_unknown_handicap_text_still_degrades_instead_of_crashing() -> None:
    """认不出的盘口文本不许编 0、也不许把整场打崩：退回历史 λ。"""
    app = _app()
    with contextlib.redirect_stdout(io.StringIO()):
        h, a = app.calibrate_lambdas_by_market(
            1.4, 1.1, [{'ah': {'line': '???'}, 'ou': {'line': '???'}}],
        )
    assert (h, a) == (1.4, 1.1)


# --------------------------------------------------------------------------- #
# G1 已裁定（2026-12-06）：`_market_short_count` 真的数市短
# --------------------------------------------------------------------------- #
def _sample_31_rows() -> tuple[dict, dict]:
    """005 海伦芬 vs 坎布尔那份 31 行真实样例表 → (市均, 竞彩) 两张赔率表。"""
    table = [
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
    ]
    market = {score: mkt for score, mkt, _jc in table}
    jc = {score: jc for score, _mkt, jc in table}
    return market, jc


def test_market_short_count_returns_the_short_side_not_the_hot_side() -> None:
    """数的是**市短**（市均隐含概率低于竞彩），不是市热。

    5 项：市均赔率 5/6/7/9/8，竞彩 6/7/8/8/7。市均赔率更低 ⇒ 市均隐含概率
    更高 ⇒ 按去水口径是**市热**（1-0 / 2-0 / 0-0）；市均赔率更高 ⇒ 市短
    （2-1 / 1-1）。所以本函数必须返回 **2**，返回 3 就是数了市热一侧。

    （旧口径把「市均赔率低」叫市短，与新定义相反——那是本次口径切换前的
    命名，见模块 docstring 的「术语反转」一节。）
    """
    app = _app()
    source = {
        'correct_score_page_avg': {'1-0': 5.0, '2-0': 6.0, '0-0': 7.0,
                                   '1-1': 9.0, '2-1': 8.0},
        'correct_score_jc_official': {'1-0': 6.0, '2-0': 7.0, '0-0': 8.0,
                                      '1-1': 8.0, '2-1': 7.0},
    }
    with contextlib.redirect_stdout(io.StringIO()):
        assert app._market_short_count(source) == 2


def test_market_short_count_equals_split_hot_short_on_the_real_sample() -> None:
    """005 那份 31 行真实样例表：与 `split_hot_short(rows)['short']` 逐例相等（8 项）。

    这条钉住的是「不写第三份分桶」：市短计数只能来自 `split_hot_short`，
    任何一处改回自己比大小，这条就会与 8 对不上。

    读数是 **8**（旧口径下同一张表是 14）。差别不是数错了，而是判据换了：
    旧口径把「市均赔率低于竞彩」叫市短，去水口径把同一件事叫**市热**。
    两个数各自记录在案，互不替代（见 `test_devig_hot_short.py` 的口径表）。
    """
    app = _app()
    market, jc = _sample_31_rows()
    source = {
        'correct_score_page_avg': market,
        'correct_score_jc_official': jc,
    }
    with contextlib.redirect_stdout(io.StringIO()):
        counted = app._market_short_count(source)

    pack = {'rows': [{'score': s, 'market_odds_raw': market[s], 'jc_odds_raw': jc[s]}
                     for s in market]}
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert counted == len(parts['short'])
    assert counted == 8, (counted, [r['score'] for r in parts['short']])
    # 同一张表的市热项数：与市短互补（31 项全有价，无边界）。
    assert len(parts['hot']) == 23, [r['score'] for r in parts['hot']]


def test_market_short_count_ignores_rows_that_only_carry_the_raw_odds_gap() -> None:
    """只有 `mkt_minus_jc` 的行**不可判**，不计入，也不按旧符号硬归一侧。

    去水概率差要按整批有价行归一后相减，单行原始赔率差反算不出来。更重要的
    是**符号会反**：`市均 − 竞彩 < 0`（旧口径的市短）在去水口径下是**市热**。
    所以这里必须返回 0（= 未取到），而不是把 3 条负差行数成市短。

    ⚠️ 该用例已失去「数出 3 项」的判别力——它现在钉的是「不许按旧符号硬数」
    这条新契约，而不是原判据的输出值。
    """
    app = _app()
    payload = {'ds_payload': {'jc_cross_rows': [
        {'score': '1-0', 'mkt_minus_jc': -1.0},
        {'score': '2-0', 'mkt_minus_jc': -1.0},
        {'score': '0-0', 'mkt_minus_jc': -1.0},
        {'score': '1-1', 'mkt_minus_jc': 1.0},
        {'score': '2-1', 'mkt_minus_jc': 1.0},
    ]}}
    with contextlib.redirect_stdout(io.StringIO()) as buf:
        assert app._market_short_count(payload) == 0
    assert '去水口径无法逐行反算' in buf.getvalue()


def test_market_short_count_dedupes_across_both_paths() -> None:
    """同一比分两条路径都出现时只算一次（并集，不是相加）。

    现算路径给的是市均 4.00 / 竞彩 5.00：市均赔率更低 ⇒ 市均隐含概率更高
    ⇒ 按去水口径这两个比分是**市热**，所以市短数为 0；行数据路径那两条
    负差（旧口径市短）不得把它们再数成市短——去重在这里退化成「不许叠加」。
    """
    app = _app()
    source = {
        'correct_score_page_avg': {'1-0': 4.0, '2-0': 4.0},
        'correct_score_jc_official': {'1-0': 5.0, '2-0': 5.0},
        'ds_payload': {'jc_cross_rows': [
            {'score': '1-0', 'mkt_minus_jc': -1.0},
            {'score': '2-0', 'mkt_minus_jc': -1.0},
        ]},
    }
    with contextlib.redirect_stdout(io.StringIO()):
        assert app._market_short_count(source) == 0


def test_market_short_count_dedupes_when_both_paths_name_a_real_short_score() -> None:
    """两条路径都点名同一个**真市短**比分时只算一次（并集，不是相加）。

    32 项里 `1-0` / `2-0` 的市均比竞彩高（市均赔率更高 ⇒ 市短），其余同价。
    行数据路径再给同两条负差，读数必须是 2 而不是 4。

    （只用两行不行：两项各自归一后互为镜像，差恰好相消成边界——去水口径下
    「项数太少」本身就会让差回到 0，所以夹具必须给足整批有价行。）
    """
    app = _app()
    market = {'1-0': 5.0, '2-0': 5.0}
    jc = {'1-0': 4.0, '2-0': 4.0}
    for index, option in enumerate(pipe.JCZQ_ODDS_ORDER):
        market.setdefault(option, 12.0 + index)
        jc.setdefault(option, 12.0 + index)
    source = {
        'correct_score_page_avg': market,
        'correct_score_jc_official': jc,
        'ds_payload': {'jc_cross_rows': [
            {'score': '1-0', 'mkt_minus_jc': -1.0},
            {'score': '2-0', 'mkt_minus_jc': -1.0},
        ]},
    }
    with contextlib.redirect_stdout(io.StringIO()):
        assert app._market_short_count(source) == 2


def test_game_signal_count_records_which_basis_it_used() -> None:
    """落盘时必须能看出这个数是哪种口径：伴随键 `_basis`。

    只加这一个键，不做迁移逻辑；老记录没有它。
    """
    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert 'deepseek_game_signal_count_basis' in src
    assert "_gt_basis = 'model_signals' if _gt_count else 'short'" in src
