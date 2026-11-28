"""报告正文的数值精度：**定点 2 位**，不是「最多 2 位」。

用户口径（2026-11-28 追加）：

  > 所有数值小数点后只保留 2 位

判定标准是「它是不是一次测量」：

  * **是测量**（赔率、占比、差值、概率、权重、均值、极差）→ 定点 2 位，
    整数也补零：`8.0%` → `8.00%`、`50%` → `50.00%`、`0` → `0.00`。
  * **不是测量**（计数、序号、编号、场次）→ 保持整数：`共31项`、`澳比=22`、
    `胜5/平4/负6`、`入选15`。把它们补成 `31.00` 是错的。

本文件扫的是**渲染出来的报告正文**，不是源码里的格式串：格式串写对了但
数字被别处截断/取整，源码扫描看不出来。

## 守卫清单

  1. 任何 `数字%` 的小数位必须恰好 2（`\\d+\\.\\d%` 与 `\\d+\\.\\d{3,}%` 都零命中）；
  2. 任何带小数点的数字，小数位必须恰好 2（`\\d+\\.\\d\\b`、`\\d+\\.\\d{3,}` 零命中）；
  3. 计数类数字必须**不带**小数点（`共31.00项`、`澳比=22.00` 零命中）。

第 2 条比第 1 条严：它同时管住了不含 `%` 的 Δ、赔率、均值。

## 反向验证

把 31 表的 `market_pct` 改回 `.1f`、或把市均前15 汇总行的占比改回 `.1f`，
第 1/2 条都会红（实测报错原文见 PR 报告）。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 一位小数或三位以上小数——两种都不合格。
_ONE_DECIMAL_PCT = re.compile(r'\d+\.\d(?!\d)%')
_THREE_PLUS_DECIMALS_PCT = re.compile(r'\d+\.\d{3,}%')
_ONE_DECIMAL = re.compile(r'\d+\.\d(?!\d)')
_THREE_PLUS_DECIMALS = re.compile(r'\d+\.\d{3,}')

#: 计数类数字被误补小数点（`共31.00项`、`澳比=22.00`、`胜5.00/`、`6.00席`）。
#: 注意：`胜46.67%` 是**占比**不是计数，所以不能写成 `[胜平负]\d+\.\d+%`——
#: 那条会把每一处合法占比都判成「计数被补成小数」。
_COUNT_WITH_DECIMALS = re.compile(
    r'共\d+\.\d+项|澳比=\d+\.\d+|竞比=\d+\.\d+|'
    r'[胜平负]\d+\.\d+/|\d+\.\d+席|入选\d+\.\d+'
)


def _pack() -> dict:
    """一份真实的 31 全表：市均 22 项 + 竞彩 31 项 + 冻结 λ。"""
    market = {
        '1-0': 9.0, '2-0': 15.0, '2-1': 8.0, '3-0': 30.0, '3-1': 20.0, '3-2': 30.0,
        '4-0': 70.0, '4-1': 50.0, '4-2': 80.0, '4-3': 90.0, '3-4': 95.0,
        '0-0': 12.0, '1-1': 7.0, '2-2': 16.0, '3-3': 55.0, '4-4': 120.0,
        '0-1': 12.0, '0-2': 22.0, '1-2': 15.0, '0-3': 50.0, '1-3': 37.0, '2-3': 55.0,
        '0-4': 120.0, '1-4': 90.0, '2-4': 140.0,
    }
    jc = {
        '1-0': 17.0, '2-0': 25.0, '2-1': 12.0, '3-0': 50.0, '3-1': 30.0,
        '3-2': 25.0, '4-0': 150.0, '4-1': 80.0, '4-2': 70.0, '5-0': 400.0,
        '5-1': 250.0, '5-2': 250.0,
        '0-0': 23.0, '1-1': 8.0, '2-2': 11.0, '3-3': 37.0,
        '0-1': 10.0, '0-2': 9.5, '0-3': 12.0, '0-4': 21.0, '0-5': 40.0,
        '1-2': 7.0, '1-3': 11.0, '1-4': 19.0, '1-5': 40.0,
        '2-3': 16.0, '2-4': 30.0, '2-5': 60.0,
        '胜其它': 70.0, '平其它': 150.0, '负其它': 21.0,
    }
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: ('desktop_cs' if k in market else 'jc_official') for k in jc},
    )


def _report_text(pack: dict) -> str:
    """把**本次改动的两段**都渲染出来，拼成一段报告正文。"""
    parts = [
        DSA.format_theo_mkt_31_tg_lines(pack),
        DSA.format_market_goal_top_matrix_tg_lines(pack),
        DSA.format_mkt_short_wdl_matrix_tg_lines(
            DSA.build_mkt_short_matrix_from_pack(pack)),
        DSA.format_mkt_hot_wdl_matrix_tg_lines(pack),
        DSA.format_market_vs_jingcai_odds_tg_lines(pack),
    ]
    return '\n'.join('\n'.join(part) for part in parts)


def _assert_two_decimals(text: str, label: str) -> None:
    assert not _ONE_DECIMAL_PCT.findall(text), (
        f'{label}: 这些百分比只有 1 位小数（全仓要求定点 2 位）：'
        f'{sorted(set(_ONE_DECIMAL_PCT.findall(text)))[:10]}'
    )
    assert not _THREE_PLUS_DECIMALS_PCT.findall(text), (
        f'{label}: 这些百分比超过 2 位小数：'
        f'{sorted(set(_THREE_PLUS_DECIMALS_PCT.findall(text)))[:10]}'
    )


def test_all_report_decimals_are_exactly_two_places() -> None:
    """渲染出来的报告正文里，每一个百分比都是定点 2 位。

    反向：把 31 表的 `market_pct` 改回 `.1f` → `5.5%` 命中 → 红。
    """
    _assert_two_decimals(_report_text(_pack()), '报告正文')


def test_every_decimal_number_anywhere_has_two_places() -> None:
    """比上一条更严：**任何**带小数点的数字，小数位都必须是 2。

    管住不含 `%` 的那些：Δ 列（`-5.78`）、赔率（`15.28`）、均行（`13.42`）。

    反向：把 31 表的 Δ 改回 `{market - theory:+.1f}` → `-5.8` 命中 → 红。
    """
    text = _report_text(_pack())
    assert not _ONE_DECIMAL.findall(text), (
        '这些数字只有 1 位小数：' + str(sorted(set(_ONE_DECIMAL.findall(text)))[:12])
    )
    assert not _THREE_PLUS_DECIMALS.findall(text), (
        '这些数字超过 2 位小数：' + str(sorted(set(_THREE_PLUS_DECIMALS.findall(text)))[:12])
    )


def test_counts_stay_integers_not_two_decimals() -> None:
    """计数不是测量：`共31项` / `澳比=22` / `胜5/平4/负6` / `入选15` 保持整数。

    反向：把汇总行改成 `共{len(rows):.2f}项` → 本断言红。
    """
    text = _report_text(_pack())
    assert not _COUNT_WITH_DECIMALS.findall(text), (
        '这些计数被补成了小数：' + str(sorted(set(_COUNT_WITH_DECIMALS.findall(text)))[:8])
    )
    # 正向：这些计数确实以整数出现（不是「根本没有它们」的假绿）。
    for token in ('共31项', '澳比=22', '竞比=9'):
        assert token in text, (token, text[:600])


def test_pct_cells_are_padded_to_two_places_not_trimmed() -> None:
    """整数百分比也要补零：`9.00%` 存在，不是 `9%` 或 `9.0%`。

    反向：改成 `f'{v:g}%'`（去掉尾随 0）→ `9%` 出现、`9.00%` 消失 → 红。
    """
    text = _report_text(_pack())
    assert re.search(r'\b\d+\.00%', text), f'没有任何「整数补零」的百分比：{text[:600]}'
    assert not re.search(r'(?<![\d.])\d+%', text), (
        '出现了没有小数位的百分比：'
        + str(sorted(set(re.findall(r'(?<![\d.])\d+%', text)))[:10])
    )
