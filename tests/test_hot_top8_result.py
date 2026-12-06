"""市均报价最低前8 核对（`evaluate_result_in_hot_top8`）的守卫。

缺陷现场（用户 Windows 日志，20+ 次）：

    ⚠️ [市均报价最低前8] 核对异常(已保留赛果):
       DeepSeekAnalyzer.evaluate_result_in_hot_top8() takes 1 positional argument
       but 2 were given

根因不是「调用方多传了一个参数」，而是**方法体只有一个桩值**
（`return {'available': False, 'in_hot8': False}`）：四个调用点全部按
`(info, actual_score)` 两个参数调用，TypeError 被 `except Exception` 吞掉，
于是「市均报价最低前8」命中率一次都没算出来，报告里永远是「市均报价最低前8无榜」。

这些守卫盯三件事：
  1. 带榜单调用**不抛 TypeError**，并且真的算出 in/out 与位次；
  2. 没有榜单时是 `available=False`（与「有榜单但没命中」区分开）；
  3. 方法不会退化成一行 return（防「实现又被换回桩」）。
"""
from __future__ import annotations

import inspect
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import blade_deepseek_pipeline as pipe

DSA = pipe.DeepSeekAnalyzer


# 市均赔率最低的 8 个比分，按热度（=1/赔率）从高到低。手抄成常量：
# 这组数字是测试的期望输入，不允许在断言里 format() 现算。
BOARD = {
    'score_market_heat': {
        'available': True,
        'ranking': [
            {'score': '1-0', 'odds': 6.50},
            {'score': '1-1', 'odds': 6.80},
            {'score': '2-1', 'odds': 8.00},
            {'score': '0-1', 'odds': 8.50},
            {'score': '2-0', 'odds': 9.20},
            {'score': '0-0', 'odds': 9.60},
            {'score': '1-2', 'odds': 11.00},
            {'score': '3-1', 'odds': 12.50},
            # 第 9 项之后不进榜：这份榜就是市均赔率最低的前 8 项。
            {'score': '4-4', 'odds': 60.00},
        ],
    },
}


def test_hot_top8_returns_true_when_actual_is_in_the_top8() -> None:
    """赛果在榜内：`in_hot8 is True`，位次是手抄的 3（`2-1` 排第三）。"""
    info = {'match': '甲队 vs 乙队', **BOARD}
    out = DSA.evaluate_result_in_hot_top8(info, '2:1')
    assert out['available'] is True
    assert out['in_hot8'] is True
    assert out['rank'] == 3
    # 归一化后的赛果：冒号写法必须变连字符，否则永远比不上榜里的键。
    assert out['actual_score'] == '2-1'
    assert out['hot8'] == [
        '1-0', '1-1', '2-1', '0-1', '2-0', '0-0', '1-2', '3-1',
    ]
    # 第 9 项不在「前 8」里。
    assert '4-4' not in out['hot8']
    assert out['hot8_count'] == 7 + 1


def test_hot_top8_returns_false_when_actual_is_outside() -> None:
    """赛果不在榜内：`available is True`（榜单存在）且 `in_hot8 is False`。

    「有榜单但没命中」和「压根没有榜单」是两回事：前者要计入命中率分母，
    后者必须排除。这条把两者钉开。
    """
    info = {'match': '甲队 vs 乙队', **BOARD}
    out = DSA.evaluate_result_in_hot_top8(info, '3-3')
    assert out['available'] is True
    assert out['in_hot8'] is False
    assert out['rank'] == 0
    assert out['actual_score'] == '3-3'


def test_hot_top8_without_a_matrix_reports_unavailable() -> None:
    """没有任何榜单：`available is False` 且 `in_hot8 is False`，并给出原因。

    三态里的第一态。`in_hot8` 必须是 `False` 而不是 `None`：调用点会把它
    写进特征向量（`1 if in_hot8 else 0`），None 与 False 在那里不可区分，
    留着三值只会让下游多一个分支。区分靠 `available`。
    """
    out = DSA.evaluate_result_in_hot_top8({'match': '甲队 vs 乙队'}, '1-1')
    assert out['available'] is False
    assert out['in_hot8'] is False
    assert out['hot8'] == []
    assert 'heat' in out['reason']


def test_three_states_are_pairwise_distinguishable() -> None:
    """三态互不相同：没有矩阵 / 有矩阵未命中 / 有矩阵命中。"""
    info = {'match': '甲队 vs 乙队', **BOARD}
    no_matrix = DSA.evaluate_result_in_hot_top8({}, '1-0')
    outside = DSA.evaluate_result_in_hot_top8(info, '3-3')
    inside = DSA.evaluate_result_in_hot_top8(info, '1-0')
    assert (no_matrix['available'], no_matrix['in_hot8']) == (False, False)
    assert (outside['available'], outside['in_hot8']) == (True, False)
    assert (inside['available'], inside['in_hot8']) == (True, True)
    assert len({(r['available'], r['in_hot8']) for r in (no_matrix, outside, inside)}) == 3


def test_hot_top8_without_a_result_does_not_count_but_keeps_the_board() -> None:
    """榜单在、但赛果缺失：不计入命中率，榜单原样带回（便于排障）。"""
    out = DSA.evaluate_result_in_hot_top8({'match': '甲队 vs 乙队', **BOARD})
    assert out['available'] is False
    assert out['in_hot8'] is False
    assert out['hot8_count'] == 8
    assert out['actual_score'] == ''
    assert out['reason'] == '没有可判定的完场比分'


def test_hot_top8_accepts_two_positional_arguments_without_type_error() -> None:
    """回归本体：两个位置参数调用不许抛 TypeError（线上就是死在这一行）。"""
    out = DSA.evaluate_result_in_hot_top8({'match': '甲队 vs 乙队', **BOARD}, '1-1')
    assert out['available'] is True
    assert out['in_hot8'] is True


def test_hot_top8_ignores_unusable_odds_and_keeps_order() -> None:
    """赔率缺失/非数/≤1 的行不进榜；剩下的按热度从高到低。

    缺赔率就是「没有这一项」，不许拿 0 顶替——0 会被算成最高热度。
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
    # 7.5 比 15.0 热，所以 1-1 在前。
    assert out['scores'] == ['1-1', '3-2']
    assert out['source'] == 'heat_top8'


def test_hot_top8_takes_the_eight_hottest_not_the_first_eight_listed() -> None:
    """「前 8」= 最热的 8 个：上游没排好序时也不许把最热的那个漏掉。"""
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
            # 最热的排在第 9 位：必须进榜，并排到第一位。
            {'score': '1-0', 'odds': 6.00},
        ],
    }
    out = DSA.hot_top8_scores(info)
    assert out['scores'] == [
        '1-0', '2-0', '3-0', '4-0', '5-0', '6-0', '7-0', '8-0',
    ]
    assert out['scores'][0] == '1-0'
    assert len(out['scores']) == 8


def test_evaluate_result_in_hot_top8_is_not_a_stub() -> None:
    """防复发：方法体不许再退化成一个 `return {'available': False, ...}`。

    这条是本次缺陷的「根」——实现被换成桩以后，四个调用点全部 TypeError
    被 except 吞掉，功能静默归零而日志只剩一行警告。所以除了行为断言，
    还要断言它真的在取榜、真的在用赛果。
    """
    source = inspect.getsource(DSA.evaluate_result_in_hot_top8)
    assert source.count('return') > 1, source
    assert 'hot_top8_scores' in source
    assert 'actual' in source
    # 榜单取数口本身也必须真的在算，而不是一行空表。
    board_source = inspect.getsource(DSA.hot_top8_scores)
    assert 'ranking' in board_source
    assert "in_hot8" not in inspect.getsource(DSA.hot_top8_scores)


def test_hit_rate_summary_counts_only_annotated_matches() -> None:
    """命中率只统计有榜单的场次：无榜单的那场不进分母。

    `summarize_hot_top8_hit_rate` 是复盘报告、学习报告、Streamlit 指标三处
    共用的唯一统计口。它读的是记录上的 `hot_top8_result`（`update_match_result`
    与复盘循环都把 `evaluate_result_in_hot_top8` 的结果写在这里）。
    """
    board = BOARD['score_market_heat']
    rows = [
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({'score_market_heat': board}, '1-0')},
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({'score_market_heat': board}, '3-3')},
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({}, '1-0')},
    ]
    summary = DSA.summarize_hot_top8_hit_rate(rows)
    # 三个场次里两场有矩阵，其中一场命中。
    assert summary['eligible'] == 2
    assert summary['hit'] == 1
    assert summary['total'] == 3
    # 百分数是 50.0（手抄常量），小数是 0.5；两套键都在。
    assert summary['hit_rate_pct'] == 50.0
    assert summary['hit_rate'] == 0.5


def test_hit_rate_summary_keys_match_what_the_call_sites_read() -> None:
    """三个调用点读 `hit`/`eligible`/`hit_rate_pct`，这三个键必须都在。

    这是第二个静默失败：以前这里只返回 `hits`/`total`/`hit_rate`，三个调用点
    全部 `get('hit')` 到 None、`eligible` 为 0，报告永远打
    「无可用市均前8榜，不计入」——命中率一次都没印出来。
    """
    import re
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    # 只有 `summarize_hot_top8_hit_rate` 的返回值被这些变量名接着（`_hot8_sum`
    # / `_hot8_learn` / `_hot8_ui`）。`_hot8_ann` 是 evaluate_* 的返回值，键不
    # 一样，不在这条口径里。
    read_keys = set()
    for var in ('_hot8_sum', '_hot8_learn', '_hot8_ui'):
        read_keys |= set(re.findall(rf"{var}\.get\('(\w+)'\)", source))
    assert read_keys == {'hit', 'eligible', 'hit_rate_pct'}, read_keys
    summary = DSA.summarize_hot_top8_hit_rate([])
    assert set(summary) >= read_keys, (summary, read_keys)


def test_hit_rate_is_none_when_no_match_had_a_matrix() -> None:
    """一场都没有矩阵：`hit_rate_pct` 是 None（不是 0），调用方据此打「不计入」。"""
    summary = DSA.summarize_hot_top8_hit_rate([
        {'hot_top8_result': DSA.evaluate_result_in_hot_top8({}, '1-0')},
    ])
    assert summary['eligible'] == 0
    assert summary['hit_rate_pct'] is None
    assert summary['hit_rate'] == 0.0


def test_board_sources_match_the_convergence_engine_priority() -> None:
    """名单来源的优先级与 `app._heat_ranking_rows` 逐个键对齐。

    两处如果各认一套顺序，同一场比赛在「六步收敛」里算有市热榜、在命中率里
    算无矩阵——那种矛盾比空桩更难查。

    注意两处的**行形状**不同：`_heat_ranking_rows` 原样交回上游行（可能是
    `('1-1', 6.0)` 这种 tuple），`hot_top8_scores` 统一成 `{'score', ...}`。
    这里只比「取到哪一份榜」，不比行形状。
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
    # 同样的输入，市均报价最低前8 取到的是同一个来源。
    assert DSA.hot_top8_scores({**block, **top8, **ranking})['scores'] == ['0-0']
    assert DSA.hot_top8_scores({**top8, **ranking})['scores'] == ['1-1']
    assert DSA.hot_top8_scores({**ranking})['scores'] == ['2-2']
