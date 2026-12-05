"""大小球四分盘结算（r11 实机日志）。

缺陷现场（r11，app_sha256=c4f00039aa8f）：

    📐 [λ下限·盘口对齐] OU=3.25 下限=3.672(系数1.130) > 合计3.330，按攻防比抬到 1.141/2.531
    ⚠️ [衍生盘口·方向自检] 大盘3.25但反推小球(50.25%)>大球(49.75%)，疑似上游λ总量低估;

三处叠在一起：
  * λ 下限、矩阵汇总、λ 解析路径都只做 `n > line` / `n < line` / `n == line`，
    3.25 盘被当成 3.5 盘结算（n==3 记全输，真实是半输）；
  * 于是 3.25 盘的 λ 下限抬到了 3.5 盘的 3.672，真实公平总量只有 3.4175；
  * `analyze_match` 的静默占位调用不供下游消费，却照样把方向自检告警打给用户。

大小球份额按 EV 等价映射：p_over = (1 + EV_over) / 2，EV 用结算乘数
（全赢 +1、半赢 +0.5、走盘 0、半输 -0.5、全输 -1）。整数盘与半球盘在这套映射下
与旧口径逐位相同，下面的回归值是改动前实测的。
"""
from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

import app_v84_hermes as app

LAM_H = 1.1413
LAM_A = 2.5307
APP_PATH = Path(app.__file__)


def _poisson(lam: float, n: int) -> float:
    return math.exp(-lam) * lam ** n / math.factorial(n)


def _reference_over_share(lam_total: float, line: float) -> float:
    """独立参考实现：四分盘拆成两个半注，逐档算大球 EV，再映射成份额。"""
    def _single(n: int, sub_line: float) -> float:
        if n > sub_line:
            return 1.0
        if n < sub_line:
            return -1.0
        return 0.0

    quarters = round(line * 4)
    ev = 0.0
    for n in range(60):
        if quarters % 2:
            mult = (_single(n, line - 0.25) + _single(n, line + 0.25)) / 2.0
        else:
            mult = _single(n, line)
        ev += _poisson(lam_total, n) * mult
    return (1.0 + ev) / 2.0


def _analytic(line: float, lam_h: float = LAM_H, lam_a: float = LAM_A) -> dict:
    return app.derive_markets_from_matrix(
        app.calc_poisson_prob(lam_h, lam_a), asian_handicap=None, ou_line=line,
        lam_h=lam_h, lam_a=lam_a,
    )


# ── 结算函数本身 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(('line', 'total', 'over_share'), [
    (3.0, 4, 1.0), (3.0, 3, 0.5), (3.0, 2, 0.0),
    (3.5, 4, 1.0), (3.5, 3, 0.0),
    (3.25, 4, 1.0), (3.25, 3, 0.25), (3.25, 2, 0.0),
    (3.75, 5, 1.0), (3.75, 4, 0.75), (3.75, 3, 0.0),
    (2.75, 3, 0.75), (2.25, 2, 0.25),
])
def test_ou_shares_follow_the_split_stake_settlement(line, total, over_share) -> None:
    over, under = app.ou_over_under_shares(total, line)
    assert over == over_share
    assert under == 1.0 - over_share


# ── 解析路径（权威调用）───────────────────────────────────────────────────

def test_quarter_325_at_r11_lambda_is_over_leaning_not_fifty_fifty() -> None:
    """r11 冻结 λ（合计 3.672）下，3.25 盘的大球份额是 55.24%，不是 50.00%。"""
    result = _analytic(3.25)
    expected = _reference_over_share(LAM_H + LAM_A, 3.25)
    assert expected == pytest.approx(0.5524, abs=5e-4)
    assert result['ou']['over'] == pytest.approx(expected, abs=1e-9)
    assert result['ou']['under'] == pytest.approx(1.0 - expected, abs=1e-9)
    assert result['ou']['over'] - result['ou']['under'] > 0.1
    assert result['direction_sanity']['ou_conflict'] is False


def test_quarter_375_at_its_own_floor_does_not_raise_the_direction_warning() -> None:
    """3.75 盘按自己的下限抬 λ 后，衍生盘口大小球各半，不报「小球>大球」。"""
    lam_h, lam_a = app.calibrate_lambda_with_market_line(LAM_H, LAM_A, 3.75)
    assert lam_h + lam_a == pytest.approx(3.9102, abs=0.01)
    assert lam_h / lam_a == pytest.approx(LAM_H / LAM_A, rel=1e-9)
    result = _analytic(3.75, lam_h, lam_a)
    assert result['ou']['over'] == pytest.approx(0.5, abs=1e-3)
    assert result['direction_sanity']['ou_conflict'] is False
    assert result['direction_sanity']['note'] == ''


def test_quarter_325_at_r11_lambda_needs_no_lift() -> None:
    """r11 的合计 3.672 已高于 3.25 盘公平总量 3.4175，下限不再改 λ。"""
    lam_h, lam_a = app.calibrate_lambda_with_market_line(LAM_H, LAM_A, 3.25)
    assert (lam_h, lam_a) == (LAM_H, LAM_A)


@pytest.mark.parametrize(('line', 'over_before'), [
    (3.0, 0.6048925552656015),
    (3.5, 0.4999872543178804),
])
def test_whole_and_half_lines_keep_their_pre_change_probabilities(line, over_before) -> None:
    """整数盘、半球盘的解析结果与改动前实测值一致。"""
    result = _analytic(line)
    assert result['ou']['over'] == pytest.approx(over_before, rel=1e-12)
    assert result['ou']['under'] == pytest.approx(1.0 - over_before, rel=1e-12)


# ── 矩阵汇总路径 ──────────────────────────────────────────────────────────

THREE_AND_FOUR = {'1-2': 0.4, '2-2': 0.6}


@pytest.mark.parametrize(('line', 'over', 'under'), [
    # 3.25：n==3 半输（0.4 × 0.25 记大球），n==4 全赢
    (3.25, 0.4 * 0.25 + 0.6, 0.4 * 0.75),
    # 3.75：n==3 全输，n==4 半赢（0.6 × 0.75 记大球）
    (3.75, 0.6 * 0.75, 0.4 + 0.6 * 0.25),
    # 改动前实测：整数盘 n==3 走盘对半，半球盘 n==3 全输
    (3.0, 0.8, 0.2),
    (3.5, 0.6, 0.4),
])
def test_matrix_path_settles_three_goals_by_the_real_line(line, over, under) -> None:
    result = app.derive_markets_from_matrix(THREE_AND_FOUR, None, line)
    assert result['ou']['lambda_source'] == 'matrix_implied'
    assert result['ou']['over'] == pytest.approx(over, abs=1e-12)
    assert result['ou']['under'] == pytest.approx(under, abs=1e-12)


# ── λ 下限 ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(('line', 'floor'), [
    (3.0, 3.1594), (3.25, 3.4175), (3.5, 3.6721), (3.75, 3.9102),
    (4.0, 4.1612), (4.25, 4.4174), (4.5, 4.6709), (5.0, 5.1623),
])
def test_lambda_floor_is_the_fair_total_of_the_real_line(line, floor) -> None:
    assert app._ou_line_lambda_floor(line) == pytest.approx(floor, abs=0.01)


@pytest.mark.parametrize(('line', 'floor_before'), [
    (3.0, 3.1594232363442405),
    (3.5, 3.672060748850914),
    (4.0, 4.161212163906873),
    (4.5, 4.670908882795999),
    (5.0, 5.16229496107082),
])
def test_lambda_floor_of_whole_and_half_lines_is_unchanged(line, floor_before) -> None:
    """整数盘与半球盘的下限与改动前实测值逐位一致。"""
    assert app._ou_line_lambda_floor(line) == floor_before


def test_lambda_floor_of_quarter_lines_sits_between_its_neighbours() -> None:
    floor = app._ou_line_lambda_floor
    assert floor(3.0) < floor(3.25) < floor(3.5) < floor(3.75) < floor(4.0)


# ── 占位调用不打告警 ──────────────────────────────────────────────────────

def test_silenced_call_keeps_the_sanity_record_but_prints_nothing(capsys) -> None:
    result = app.derive_markets_from_matrix({'1-1': 1.0}, None, 3.0, emit_warnings=False)
    assert result['direction_sanity']['ou_conflict'] is True
    assert '大盘3.00' in result['direction_sanity']['note']
    assert '衍生盘口·方向自检' not in capsys.readouterr().out


def test_default_call_still_prints_the_direction_warning(capsys) -> None:
    app.derive_markets_from_matrix({'1-1': 1.0}, None, 3.0)
    assert '衍生盘口·方向自检' in capsys.readouterr().out


def test_analyze_match_placeholder_call_is_silenced() -> None:
    """`analyze_match` 里静默λ占位那次调用必须传 emit_warnings=False。"""
    tree = ast.parse(APP_PATH.read_text(encoding='utf-8'))
    placeholder_calls = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'derive_markets_from_matrix'
                and any(isinstance(arg, ast.Name) and arg.id == '_silent_ou' for arg in node.args)):
            placeholder_calls.append(node)
    assert len(placeholder_calls) == 1
    keywords = {kw.arg: kw.value for kw in placeholder_calls[0].keywords}
    assert isinstance(keywords.get('emit_warnings'), ast.Constant)
    assert keywords['emit_warnings'].value is False
