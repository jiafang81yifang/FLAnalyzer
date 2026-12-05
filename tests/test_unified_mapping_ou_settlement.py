"""`UnifiedFootballMappingEngine` 大小球 / 亚盘按真实盘口结算。

旧口径 `over = P(n > line)`、`under = 1 - over`：整数盘的走盘、四分盘的边界球全部
算进小球。用户实机三行 `[UnifiedMapping·OU冲突]` 就是这个偏差：

    蒙扎 vs 科莫        3.0   λ合计 3.159  旧 大38.8%/小61.2%
    弗赖堡 vs 霍芬海姆  3.0   λ合计 3.159  旧 大38.8%/小61.2%
    利兹联 vs 伊普斯    2.75  λ合计 2.866  旧 大54.6%/小45.4%

正确口径是 EV 等价二元概率 `p_over = (1 + EV_over) / 2`：
整数盘 = P(>L) + P(=L)/2，半球盘 = P(>L)，四分盘 = 两个半注 EV 的平均。

总进球分布只取决于 λ 合计（两个独立泊松之和仍是泊松），下面手算用的
P(n) 是 Poisson(λ合计) 的点概率：

    λ=3.159: P0..P5 = .0425 .1342 .2119 .2231 .1762 .1113
             P(n<=2)=.3885  P(n>=4)=.3883  P(n>=5)=.2121
    λ=2.866: P0..P4 = .0569 .1632 .2338 .2234 .1600
             P(n<=2)=.4539  P(n>=3)=.5461  P(n>=4)=.3228
"""
from __future__ import annotations

import inspect

import numpy as np
import pytest

import app_v84_hermes as app

TOL_PP = 0.005  # 0.5pp


def _ou(lam_h, lam_a, line):
    eng = app.UnifiedFootballMappingEngine(max_goals=10)
    return eng.map_over_under(eng.generate_full_matrix(lam_h, lam_a), line)


# ── 用户实机三场 ────────────────────────────────────────────────────────────
#   3.0 @3.159 : EV = P(>=4) - P(<=2) = .3883 - .3885 = -.0002 → 大 49.99 / 小 50.01
#   2.75@2.866 : 半注2.5 EV = .5461 - .4539 = +.0922
#                半注3.0 EV = .3228 - .4539 = -.1311（3 球走盘）
#                EV = -.01945 → 大 49.03 / 小 50.97
#     （3 球时 2.5 那半注赢、3.0 那半注走 = 大球赢一半；
#      若把 3 球当整注走盘剔除，会得到 .3228/(1-.2234)=41.6%，那是 3.0 盘的条件概率，不是 2.75 盘。）
LIVE_CASES = [
    ('蒙扎 vs 科莫', 0.919, 2.240, 3.0, 0.4999),
    ('弗赖堡 vs 霍芬海姆', 1.8148, 1.3442, 3.0, 0.4999),
    ('利兹联 vs 伊普斯', 2.116, 0.750, 2.75, 0.4903),
]


@pytest.mark.parametrize('name,lam_h,lam_a,line,expected_over', LIVE_CASES, ids=[c[0] for c in LIVE_CASES])
def test_live_matches_settle_on_real_line(name, lam_h, lam_a, line, expected_over):
    out = _ou(lam_h, lam_a, line)
    assert abs(out['over_prob'] - expected_over) < TOL_PP, (name, out)
    assert abs(out['under_prob'] - (1.0 - expected_over)) < TOL_PP, (name, out)
    assert abs(out['over_prob'] + out['under_prob'] - 1.0) < 1e-3


def test_leeds_direction_is_under_not_over():
    out = _ou(2.116, 0.750, 2.75)
    assert out['over_prob'] < out['under_prob'], out


# ── 整数盘：λ合计 3.159、3.0 盘 → 50/50 ──────────────────────────────────
def test_whole_line_3_0_is_fair_at_lambda_3_159():
    out = _ou(0.919, 2.240, 3.0)
    assert abs(out['over_prob'] - 0.50) < TOL_PP, out
    assert abs(out['under_prob'] - 0.50) < TOL_PP, out
    assert round(out['over_prob'] * 100) == 50 and round(out['under_prob'] * 100) == 50


# ── 半球盘 / 四分盘手算 ───────────────────────────────────────────────────
#   3.5 @3.159 : 无走盘，P(>=4) = .3883
#   3.25@3.159 : 半注3.0 EV -.0002 + 半注3.5 EV (.3883 - .6117 = -.2234) → EV -.1118 → .4441
#   3.75@3.159 : 半注3.5 EV -.2234 + 半注4.0 EV (.2121 - .6116 = -.3995) → EV -.31145 → .3443
#   2.75@2.866 : 见上，.4903
HAND_CASES = [
    (0.919, 2.240, 3.5, 0.3883),
    (0.919, 2.240, 3.25, 0.4441),
    (0.919, 2.240, 3.75, 0.3443),
    (2.116, 0.750, 2.75, 0.4903),
]


@pytest.mark.parametrize('lam_h,lam_a,line,expected_over', HAND_CASES, ids=[str(c[2]) for c in HAND_CASES])
def test_half_and_quarter_lines_match_hand_calculation(lam_h, lam_a, line, expected_over):
    out = _ou(lam_h, lam_a, line)
    assert abs(out['over_prob'] - expected_over) < 0.0005, out
    assert abs(out['under_prob'] - (1.0 - expected_over)) < 0.0005, out


def test_boundary_goal_only_matrix_settles_per_leg():
    """全部质量压在边界球上，直接读出每种盘口的结算规则。"""
    eng = app.UnifiedFootballMappingEngine(max_goals=10)
    m = np.zeros((10, 10))
    m[2, 1] = 1.0  # 总进球恰好 3
    assert eng.map_over_under(m, 3.0)['over_prob'] == pytest.approx(0.5)   # 走盘
    assert eng.map_over_under(m, 3.25)['over_prob'] == pytest.approx(0.25)  # 3.0 走 + 3.5 输 → 输一半
    assert eng.map_over_under(m, 2.75)['over_prob'] == pytest.approx(0.75)  # 2.5 赢 + 3.0 走 → 赢一半
    assert eng.map_over_under(m, 3.5)['over_prob'] == pytest.approx(0.0)
    assert eng.map_over_under(m, 2.5)['over_prob'] == pytest.approx(1.0)


@pytest.mark.parametrize('line', [2.0, 2.25, 2.5, 2.75, 3.0, 3.25, 3.5, 3.75])
@pytest.mark.parametrize('lam_h,lam_a', [(0.919, 2.240), (2.116, 0.750), (1.4, 1.1)])
def test_unified_base_agrees_with_independent_ou_engine(lam_h, lam_a, line):
    """修完后统一基座与「独立计算」(OverUnderEngine) 同一口径，不该再互相打架。"""
    unified = _ou(lam_h, lam_a, line)
    independent = app.OverUnderEngine.calculate_theoretical_ou_prob(lam_h, lam_a, line)
    assert abs(unified['over_prob'] - independent['over_prob']) < 0.001, (unified, independent)


def test_map_over_under_uses_the_single_settlement_function():
    """大小球结算只有 ou_over_under_shares 一份（#66），统一基座不另写一份。"""
    src = inspect.getsource(app.UnifiedFootballMappingEngine.map_over_under)
    assert 'ou_over_under_shares' in src
    assert '> line' not in src
    assert not hasattr(app, 'settle_ou_total_goal_probs')


# ── 亚盘 ─────────────────────────────────────────────────────────────────
def test_asian_whole_line_push_is_not_counted_as_away_cover():
    eng = app.UnifiedFootballMappingEngine(max_goals=10)
    m = np.zeros((10, 10))
    m[1, 0] = 0.5
    m[3, 2] = 0.5  # 主让 1 球，只有 h + handicap == a 的格子
    out = eng.map_asian_handicap(m, -1.0)
    assert out['home_cover_prob'] == pytest.approx(0.5, abs=1e-4), out
    assert out['away_cover_prob'] == pytest.approx(0.5, abs=1e-4), out


def test_asian_quarter_line_splits_stake():
    eng = app.UnifiedFootballMappingEngine(max_goals=10)
    m = np.zeros((10, 10))
    m[1, 0] = 1.0
    # 主让 0.75 = 半注 -0.5（赢）+ 半注 -1.0（走）→ 赢一半 → EV +0.5
    assert eng.map_asian_handicap(m, -0.75)['home_cover_prob'] == pytest.approx(0.75)
    # 主让 1.25 = 半注 -1.0（走）+ 半注 -1.5（输）→ 输一半 → EV -0.5
    assert eng.map_asian_handicap(m, -1.25)['home_cover_prob'] == pytest.approx(0.25)
    # 半球盘不受影响
    assert eng.map_asian_handicap(m, -0.5)['home_cover_prob'] == pytest.approx(1.0)
    assert eng.map_asian_handicap(m, -1.5)['home_cover_prob'] == pytest.approx(0.0)


def test_execute_all_mappings_keys_unchanged():
    out = app.UnifiedFootballMappingEngine(max_goals=10).execute_all_mappings(
        1.5, 1.2, ou_line=2.75, ah_line=-0.25, jingcai_handicap=-1)
    assert {'available', '1x2', 'matrix', 'lambda_home', 'lambda_away',
            'over_under', 'asian_handicap', 'cai_piao_let'} <= set(out)
    assert {'line', 'over_prob', 'under_prob'} <= set(out['over_under'])
    assert {'handicap', 'home_cover_prob', 'away_cover_prob'} <= set(out['asian_handicap'])
    assert {'fixed_handicap', 'let_win', 'let_draw', 'let_loss'} <= set(out['cai_piao_let'])


# ── [UnifiedMapping·OU冲突] 文案 ──────────────────────────────────────────
@pytest.mark.parametrize('um_over,um_under,independent', [
    (0.388, 0.612, '大球'),   # 蒙扎旧读数：差 22.4pp
    (0.546, 0.454, '小球'),   # 利兹联旧读数：差 9.2pp
])
def test_conflict_line_says_opposite_direction(um_over, um_under, independent):
    line = app.unified_ou_conflict_line(um_over, um_under, independent)
    assert line is not None
    assert '[UnifiedMapping·OU冲突]' in line
    assert '方向相反' in line
    assert '差距过小' not in line


def test_conflict_line_silent_when_gap_below_2pp_or_same_direction():
    assert app.unified_ou_conflict_line(0.4999, 0.5001, '大球') is None
    assert app.unified_ou_conflict_line(0.509, 0.491, '小球') is None
    assert app.unified_ou_conflict_line(0.60, 0.40, '大球') is None


def test_conflict_line_without_independent_direction_is_not_called_opposite():
    line = app.unified_ou_conflict_line(0.60, 0.40, '未知')
    assert line is not None
    assert '方向相反' not in line and '差距过小' not in line


def test_old_misleading_wording_is_gone():
    src = inspect.getsource(app)
    assert '差距过小或对打' not in src
