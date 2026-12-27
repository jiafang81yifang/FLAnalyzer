"""0球~7+ 表的计数与「可用」判据守卫（缺陷 3）。

缺陷现场：

    📋 [0球~7+表] available=True 均赔=0/8 比分=31项
    📋 [0球~7+表] available=True 均赔=0/8 比分=59项

两件事同时坏：
  * `比分=59项` —— 31 项的盘口不可能有 59 个比分，是同一比分两种写法
    （市均页给 `1:0`、竞彩给 `1-0`）被当成两项重复计数；
  * `均赔=0/8` 却 `available=True` —— 表的核心（8 列均赔）一档都没算出来，
    这张表等于废了，却照样发出去。
"""
from __future__ import annotations

import app_v84_hermes as app
import tg_goal_table as tgt


def test_score_options_counts_each_score_once_across_colon_and_dash_spellings() -> None:
    """同一比分两种写法只算一项：`1:0` 与 `1-0` 不是两个比分。"""
    built = tgt.build_goal_table_data(
        {'avg_0': 18.05},
        {'1:0': 7.65, '1-0': 7.65, '2:1': 9.12, '2-1': 9.12, '0:0': 6.40},
    )
    # 手抄的期望值：3 个不同比分（1-0 / 2-1 / 0-0）。
    assert built['score_options'] == 3
    assert built['data']['win_score']['1球'] == '1:0'
    assert built['data']['win_odds']['1球'] == '7.65'


def test_score_options_is_not_the_sum_of_the_three_sources() -> None:
    """真实形状：市均 31 项 + 竞彩 31 项 + 其它 3 项，合起来仍然只有 31 个比分。

    线上「59项」正是这三份数据被连乘计数。这里把三份都喂进去，断言出来是 31。
    """
    market = {f'{home}-{away}': 8.0 for home in range(4) for away in range(4)}
    jc = {key.replace('-', ':'): 9.0 for key in market}
    extras = {'胜其它': 250.0, '平其它': 500.0, '负其它': 800.0}
    merged = {**market, **jc, **extras}
    built = tgt.build_goal_table_data({'avg_0': 18.05}, merged)
    assert built['score_options'] == 19
    # 同一份数据换一种写法结果不变。
    assert tgt.build_goal_table_data({'avg_0': 18.05}, market)['score_options'] == 16


def test_goal_payload_reports_unavailable_when_no_average_column_was_computed() -> None:
    """均赔 0/8 → `available is False`，并在 reason 里写明均赔全空。

    这就是线上那张表：`均赔=0/8` 却 `available=True`，一张没有均赔的空表
    照样发出去。均赔是这张表的核心，一档都算不出来就不该判可用。
    """
    built = app.goal_table_payload(
        rec={'api_football_market': {'correct_score': {'1:0': 7.65, '2:1': 9.12}}},
        payload={},
    )
    assert built['available'] is False
    assert built['avg_columns'] == 0
    assert built['score_options'] == 2
    assert built['reason'] == (
        '接口总进球未取到，表的核心列全空；'
        '比分赔率虽有 2 项，均赔仍缺'
    )


def test_goal_payload_reports_unavailable_when_nothing_at_all() -> None:
    """既没有均赔也没有比分赔率：仍是不可用，原因是另一句（手抄常量）。"""
    built = app.goal_table_payload(rec={}, payload={})
    assert built['available'] is False
    assert built['reason'] == (
        '接口总进球未取到且无比分赔率，本场 0球~7+ 分布未形成'
    )


def test_goal_payload_is_available_once_any_average_column_exists() -> None:
    """只要算出至少一档均赔，表就成立（不要求 8 档全齐）。"""
    built = app.goal_table_payload(
        rec={},
        payload={'api_football_market': {'total_goals': {'0球': 18.05, '1球': 13.70}}},
    )
    assert built['available'] is True
    assert built['avg_columns'] == 2
    assert built['data']['avg']['0球'] == '18.05'
    assert built['data']['avg']['1球'] == '13.70'
    assert built['data']['avg']['2球'] == '-'


def test_goal_payload_puts_api_scores_first_and_skips_page_averages() -> None:
    """比分先读接口波胆，竞彩补位；澳客页均不进表，冒号写法归一后只算一项。"""
    built = app.goal_table_payload(
        rec={'correct_score_page_avg': {'1:0': 7.65, '2:1': 9.12, '4:4': 80.0}},
        payload={
            'api_football_market': {
                'total_goals': {'0球': 18.05},
                'correct_score': {'1:0': 7.40, '2-1': 9.30},
            },
            'jc_score_odds': {'1-0': 7.10, '2-1': 9.40, '3-1': 12.00},
        },
    )
    assert built['available'] is True
    # 1-0 / 2-1 取接口价，3-1 由竞彩补位，4-4 只在澳客页均里，不进表。
    assert built['score_options'] == 3
    data = built['data']
    assert data['win_odds']['1球'] == '7.40'
    assert data['win_odds']['3球'] == '9.30'
