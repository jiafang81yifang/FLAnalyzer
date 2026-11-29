"""方向自检的容差与 2 位小数守卫（缺陷 6）。

缺陷现场：

    ⚠️ [衍生盘口·方向自检] 大盘3.00但反推小球(50.0%)>大球(50.0%)，疑似上游λ总量低估;

两个 50.0% 相等却报「小球 > 大球」。两个原因叠在一起：
  * 比较用裸 `>`，没有容差，50.0000001% 也算「大于」；
  * 日志按 `:.1%` 只印 1 位小数，把 50.04% 与 49.96% 都印成 50.0%，
    读者看到的字面就是「50.0% > 50.0%」。

用户要求数值统一 2 位小数（`50.00%`），并且相等（容差内）不触发告警。
"""
from __future__ import annotations

import pytest

import app_v84_hermes as app


def _ou_result(over: float, under: float, line: float = 3.0) -> dict:
    """走真实入口：盘口 3.0 + 总进球恰好 3 的两种赛果 → 大球/小球各 50%。"""
    return app.derive_markets_from_matrix(
        _tie_prob_dict(),
        asian_handicap=None,
        ou_line=line,
        lam_h=None,
        lam_a=None,
    )


def _tie_prob_dict():
    """总进球 3 的两种赛果各 0.5 → 大球 50%、小球 50%（不是整数盘口，无走水）。"""
    return {'3-0': 0.5, '1-2': 0.5}


def test_equal_over_and_under_does_not_raise_the_direction_warning() -> None:
    """两边相等（容差内）不触发「小球 > 大球」告警。"""
    result = _ou_result(0.5, 0.5)
    assert result['ou']['over'] == pytest.approx(0.5)
    assert result['ou']['under'] == pytest.approx(0.5)
    assert result['direction_sanity']['ou_conflict'] is False
    assert result['direction_sanity']['note'] == ''


def test_a_hairline_difference_inside_tolerance_is_still_not_a_conflict() -> None:
    """浮点误差级别的差异（1e-9）不算「大于」。"""
    result = app.derive_markets_from_matrix(
        {'3-0': 0.5 - 1e-9, '1-2': 0.5 + 1e-9},
        asian_handicap=None,
        ou_line=3.0,
        lam_h=None,
        lam_a=None,
    )
    assert result['direction_sanity']['ou_conflict'] is False


def test_a_real_difference_still_raises_the_warning_with_two_decimals() -> None:
    """真的小球更多时必须报，并且概率印成 2 位小数。"""
    result = app.derive_markets_from_matrix(
        {'0-1': 0.30, '0-2': 0.25, '3-0': 0.20, '4-0': 0.25},
        asian_handicap=None,
        ou_line=3.0,
        lam_h=None,
        lam_a=None,
    )
    sanity = result['direction_sanity']
    assert sanity['ou_conflict'] is True
    # 手抄的期望片段：盘口 3.00；总进球 1/2 球合计 0.55 归小球，4 球 0.25 归大球，
    # 恰好 3 球的那 0.20 走水对半分摊 → 小球 0.65、大球 0.35。
    assert '大盘3.00但反推小球(65.00%)>大球(35.00%)' in sanity['note']
    assert '疑似上游λ总量低估' in sanity['note']
    # 不许再出现 1 位小数的写法。
    assert '(65.0%)' not in sanity['note']


def test_note_never_prints_the_same_number_on_both_sides() -> None:
    """任何告警里左右两侧的字面值都不许相同——那正是缺陷的字面形态。"""
    result = app.derive_markets_from_matrix(
        {'0-1': 0.30, '0-2': 0.25, '3-0': 0.20, '4-0': 0.25},
        asian_handicap=None,
        ou_line=3.0,
        lam_h=None,
        lam_a=None,
    )
    note = result['direction_sanity']['note']
    left = note.split('反推小球(')[1].split(')')[0]
    right = note.split('>大球(')[1].split(')')[0]
    assert left != right, note
    # 两侧都是 2 位小数百分比。
    assert left.endswith('00%') or left.endswith('50%')
    assert left.count('.') == 1 and right.count('.') == 1
