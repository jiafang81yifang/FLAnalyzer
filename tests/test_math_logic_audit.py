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
# A. 判据不读展示值：+0.004 是市热，不是「两家同价」
# --------------------------------------------------------------------------- #
def _tiny_gap_pack() -> dict:
    """两行：市均比竞彩高 0.004（展示为 0.00），另有一项真实的市短。"""
    return {'rows': [
        {'score': '1-0', 'market_odds_raw': 2.004, 'jc_odds_raw': 2.00},
        {'score': '2-0', 'market_odds_raw': 3.604, 'jc_odds_raw': 3.60},
        {'score': '1-1', 'market_odds_raw': 3.00, 'jc_odds_raw': 3.20},
    ]}


def test_sub_cent_positive_gap_is_hot_not_edge() -> None:
    """`+0.004` 有方向：必须进市热，不能因为 2 位取整变 0 就判成边界。"""
    rows = DSA._raw_odds_rows(_tiny_gap_pack())
    by_score = {r['score']: r for r in rows}
    # 展示值与判据值是两个字段，且都如实给
    assert by_score['1-0']['diff'] == 0.0
    assert by_score['1-0']['diff_exact'] == pytest.approx(0.004)
    parts = DSA.split_hot_short(rows)
    assert {r['score'] for r in parts['hot']} == {'1-0', '2-0'}
    assert {r['score'] for r in parts['edge']} == set()
    assert {r['score'] for r in parts['short']} == {'1-1'}


def test_diagnostic_and_split_agree_on_the_same_pack() -> None:
    """两个口径必须给同一个项数——它们读的是同一张表、同一份差。

    修复前：`split_hot_short` 报 市热 0（读了取整后的 0.0），
    `hot_short_diagnostic` 报 市热 2（读了未取整值）。同一张表两个答案。
    """
    pack = _tiny_gap_pack()
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    diag = DSA.hot_short_diagnostic(pack)
    assert diag['raw']['hot'] == len(parts['hot']) == 2
    assert diag['raw']['short'] == len(parts['short']) == 1
    assert diag['raw']['edge'] == len(parts['edge']) == 0


def test_attribution_reads_the_exact_gap_too() -> None:
    """归因的 `boundary` 判据同样读未取整值：+0.004 是 hot_only，不是 boundary。"""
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


def _all_hot_pack() -> dict:
    """31 项市均全部高于竞彩：有价行齐全，但**市短名单必然为空**。

    这是「算出来是空」的构造：每一行都取到了市均与竞彩，`split_hot_short`
    切出的 `short` 就是空列表——不是缺数据。
    """
    options = list(pipe.JCZQ_ODDS_ORDER)
    rows = []
    for index, option in enumerate(options):
        base = 10.0 + index
        rows.append({
            'score': option,
            'market_odds_raw': round(base + 0.3, 2),
            'jc_odds_raw': base,
            'market': 100.0 / len(options),
            'jc_odds_pct': 100.0 / len(options),
            'delta': 0.0,
        })
    return {'rows': rows}


def test_empty_short_list_does_not_disable_stage_five() -> None:
    """市短名单为空时第五步照常跑：`defense_focus` 不许被抹成 neutral。"""
    pool = _pool(1.4, 1.1)
    out = DSA.run_critical_matrix(
        pack=_all_hot_pack(),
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
        pack=_all_hot_pack(),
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
    """3 项市短（市均 < 竞彩）+ 2 项市热 → 返回 **3**。

    这就是用户裁定要的那个验收读数：同一张表在旧实现（数 `市均−竞彩 > 0`）下
    返回 2，改成语义为市短之后必须返回 3。
    """
    app = _app()
    source = {
        'correct_score_page_avg': {'1-0': 5.0, '2-0': 6.0, '0-0': 7.0,
                                   '1-1': 9.0, '2-1': 8.0},
        'correct_score_jc_official': {'1-0': 6.0, '2-0': 7.0, '0-0': 8.0,
                                      '1-1': 8.0, '2-1': 7.0},
    }
    with contextlib.redirect_stdout(io.StringIO()):
        assert app._market_short_count(source) == 3


def test_market_short_count_equals_split_hot_short_on_the_real_sample() -> None:
    """005 那份 31 行真实样例表：与 `split_hot_short(rows)['short']` 逐例相等（14 项）。

    这条钉住的是「不写第三份分桶」：现算路径走 `split_hot_short`，
    行路径走它内部用的 `_diff_bucket`，两条都落在同一份判据上。
    任何一处改回自己比大小，这条就会与 14 对不上。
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
    assert counted == 14, (counted, [r['score'] for r in parts['short']])


def test_market_short_count_row_path_agrees_with_the_diff_bucket() -> None:
    """行数据路径（只有 `mkt_minus_jc`）也数市短，而不是市热。

    行的差是 `市均 − 竞彩`：负值才是市短。3 负 2 正 → 3。
    """
    app = _app()
    payload = {'ds_payload': {'jc_cross_rows': [
        {'score': '1-0', 'mkt_minus_jc': -1.0},
        {'score': '2-0', 'mkt_minus_jc': -1.0},
        {'score': '0-0', 'mkt_minus_jc': -1.0},
        {'score': '1-1', 'mkt_minus_jc': 1.0},
        {'score': '2-1', 'mkt_minus_jc': 1.0},
    ]}}
    with contextlib.redirect_stdout(io.StringIO()):
        assert app._market_short_count(payload) == 3


def test_market_short_count_dedupes_across_both_paths() -> None:
    """两条路径命中同一个比分时只算一次（并集，不是相加）。"""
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
        assert app._market_short_count(source) == 2


def test_game_signal_count_records_which_basis_it_used() -> None:
    """落盘时必须能看出这个数是哪种口径：伴随键 `_basis`。

    只加这一个键，不做迁移逻辑；老记录没有它。
    """
    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert 'deepseek_game_signal_count_basis' in src
    assert "_gt_basis = 'model_signals' if _gt_count else 'short'" in src
