"""①比分盈利矩阵的两边比分集必须一致，且「超配」字段要名副其实。

这一条修的是一个真 bug，并纠正一份写错的验收标准，两件事必须分开看。

**真 bug（修好了）**：① 比的是「理论方向占比」与「市场方向占比」。
过去理论侧按 `prob_dict` 的**全部**数字比分归一，市场侧只按**有报价**的比分归一。
海伦芬一局实测：理论 51 项归一，市场 25 项归一，两边分母差了 0.9289 / 0.7432。
现在两边都收窄到「既有理论、又有市均报价」的共同比分集再各自归一，
`dir_theory` 与 `dir_market` 因此逐场同集，`dir_gaps` 才是可相减的量。

**被推翻的旧诊断**：审计清单原来写的是「三个其它桶进了市场分母」。实测不成立——
`_dir_market` 的累加循环 `if '-' not in _scs or '其' in _scs: continue` 在累加**之前**
就跳过了桶，随后 `_dir_market_n = _dir_market / sum(_dir_market)` 又把桶的占比除掉，
桶精确抵消。桶占比取 0% / 25.7% / 60%，`dir_market_n` 三组完全一致。
`test_bucket_share_cannot_move_the_market_shares` 把这条钉住，防止后来者再照旧诊断去改。

**另一个被推翻的验收标准**：「主队大热必须判 `bookmaker_max_exposure_dir == home`」。
在 `max(dir_gaps)` 口径下这是算术上不可能的：三向 gap 之和恒为 0，市场比理论更冷的方向
gap 必为负，主胜永远当不了 max。所以本文件断言的是 `abs_hot_dir`（按市场占比水平取最热）
——那是「哪边最热」的正确问法；`rel_overweight_dir` 只断言「是个合法方向」。
"""
from __future__ import annotations

import re

import pytest

import app_v84_hermes as app
from blade_deepseek_pipeline import (
    JCZQ_AWAY_WIN_SCORES,
    JCZQ_DRAW_SCORES,
    JCZQ_HOME_WIN_SCORES,
)

ALL_NUMERIC = JCZQ_HOME_WIN_SCORES + JCZQ_DRAW_SCORES + JCZQ_AWAY_WIN_SCORES
BUCKETS = ['胜其它', '平其它', '负其它']


def _direction(score: str) -> str:
    home, away = (int(part) for part in score.split('-'))
    return 'home' if home > away else ('away' if home < away else 'draw')


def _book(lam_h: float, lam_a: float, market_shares: dict[str, float], *,
          bucket_share: float = 0.2568, n_scores: int = 25):
    """Build a market book whose numeric direction shares are `market_shares`.

    Prices are derived from the theory matrix inside each direction, so the book
    is a coherent (if synthetic) set of odds rather than arbitrary numbers.
    """
    theory = app.calc_poisson_prob(lam_h, lam_a, max_goals=8)
    ranked = sorted((s for s in ALL_NUMERIC if s in theory), key=lambda s: -theory[s])[:n_scores]
    odds: dict[str, float] = {}
    for direction in ('home', 'draw', 'away'):
        in_dir = [s for s in ranked if _direction(s) == direction]
        if not in_dir:
            continue
        total = sum(theory[s] for s in in_dir)
        for score in in_dir:
            implied = theory[score] / total * market_shares[direction] * (1.0 - bucket_share)
            odds[score] = round(1.0 / implied, 2)
    bucket_each = bucket_share / len(BUCKETS)
    for bucket in BUCKETS:
        odds[bucket] = round(1.0 / bucket_each, 2) if bucket_each > 0 else 999.0
    return theory, odds


def _theory_shares(lam_h: float, lam_a: float) -> dict[str, float]:
    theory = app.calc_poisson_prob(lam_h, lam_a, max_goals=8)
    totals = {d: sum(p for s, p in theory.items() if _direction(s) == d)
              for d in ('home', 'draw', 'away')}
    grand = sum(totals.values()) or 1.0
    return {k: v / grand for k, v in totals.items()}


def _run(lam_h, lam_a, market_shares, **kwargs):
    theory, odds = _book(lam_h, lam_a, market_shares, **kwargs)
    return app.run_structured_parsing_order(
        theory, odds, {'Home': 1.35, 'Draw': 5.20, 'Away': 8.20}, -1.25, 3.25, lam_h, lam_a)


# ── 真 bug：两边必须同集 ──────────────────────────────────────────────

def test_dir_theory_and_dir_market_share_the_same_score_set() -> None:
    """理论侧与市场侧归一化的比分集必须相同（这是本次修的那个 bug）。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    cs = result['cs_matrix']
    denom = cs['denominator']
    assert denom['scope'] == 'common_scores'
    # 两边合计都只覆盖共同集，因此都 < 1（未被报价的比分不进任何一边）
    assert denom['theory_total'] == pytest.approx(denom['market_total'], abs=0.30)
    assert denom['common_scores'] > 10
    # 两边各自归一到 1，才有可比性
    assert sum(cs['dir_theory'].values()) == pytest.approx(1.0, abs=5e-3)
    assert sum(cs['dir_market'].values()) == pytest.approx(1.0, abs=5e-3)


def test_dir_gaps_sum_to_zero_and_cover_exactly_three_directions() -> None:
    """三向 gap 必须和为 0，且只有 home/draw/away 三个键。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    gaps = result['cs_matrix']['dir_gaps']
    assert set(gaps) == {'home', 'draw', 'away'}
    assert sum(gaps.values()) == pytest.approx(0.0, abs=5e-3)


def test_bucket_share_cannot_move_the_market_shares() -> None:
    """三个其它桶被精确抵消：桶占比 0% / 25.7% / 40% 时市场方向占比必须一致。

    这是推翻旧诊断的那条读数。若将来有人把桶重新塞进 `_dir_market` 的分子
    （而不是分母后又被约掉），这条会红。
    """
    shares = {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130}
    seen = []
    for bucket_share in (0.0, 0.2568, 0.40):
        result = _run(2.5057, 1.1663, shares, bucket_share=bucket_share)
        seen.append(result['cs_matrix']['dir_market'])
    for other in seen[1:]:
        for direction in ('home', 'draw', 'away'):
            assert other[direction] == pytest.approx(seen[0][direction], abs=5e-3)


# ── 绝对口径：哪边最热 ────────────────────────────────────────────────

def test_home_hot_match_reports_home_as_the_absolute_hot_direction() -> None:
    """主队大热场：市场占比最高的是主胜。"""
    result = _run(2.2, 0.9, {'home': 0.62, 'draw': 0.21, 'away': 0.17})
    cs = result['cs_matrix']
    assert cs['abs_hot_dir'] == 'home'
    assert cs['dir_market'][cs['abs_hot_dir']] == max(cs['dir_market'].values())
    # 相对口径不断言方向：三向 gap 和为 0，主胜当不了 max 是算术必然而非缺陷
    assert cs['rel_overweight_dir'] in {'home', 'draw', 'away'}
    assert cs['rel_underweight_dir'] in {'home', 'draw', 'away'}


def test_away_hot_match_reports_away_as_the_absolute_hot_direction() -> None:
    """客队大热场：市场占比最高的是客胜。"""
    result = _run(0.9, 2.2, {'home': 0.17, 'draw': 0.21, 'away': 0.62})
    cs = result['cs_matrix']
    assert cs['abs_hot_dir'] == 'away'
    assert cs['dir_market'][cs['abs_hot_dir']] == max(cs['dir_market'].values())


def test_balanced_match_does_not_pin_one_direction() -> None:
    """均势场：最热与最冷不同向，且两者占比接近（没有一边压倒性）。"""
    result = _run(1.3, 1.3, {'home': 0.36, 'draw': 0.28, 'away': 0.36})
    cs = result['cs_matrix']
    assert cs['abs_hot_dir'] != cs['abs_cold_dir']
    assert abs(cs['dir_market'][cs['abs_hot_dir']] - cs['dir_market'][cs['abs_cold_dir']]) < 0.10


def test_abs_direction_follows_the_market_level_not_the_gap() -> None:
    """绝对口径只看市场占比水平：把主胜占比抬到最高，abs_hot 就是 home。"""
    result = _run(1.3, 1.3, {'home': 0.46, 'draw': 0.28, 'away': 0.26})
    cs = result['cs_matrix']
    assert cs['abs_hot_dir'] == 'home'


# ── 记账与向后兼容 ────────────────────────────────────────────────────

def test_excluded_buckets_are_recorded_and_never_enter_the_gaps() -> None:
    """三个其它桶如实记账，且不进 dir_gaps。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    cs = result['cs_matrix']
    assert cs['excluded_buckets'] == BUCKETS
    assert set(cs['dir_gaps']) == {'home', 'draw', 'away'}
    for bucket in BUCKETS:
        assert bucket not in cs['dir_gaps']
        assert bucket not in cs['dir_theory']
        assert bucket not in cs['dir_market']


def test_legacy_field_names_are_kept_as_aliases() -> None:
    """旧字段名必须还在、且等于新字段，下游 `_shield_dir` / matrix_support 才不用改。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    cs = result['cs_matrix']
    assert cs['bookmaker_max_exposure_dir'] == cs['rel_overweight_dir']
    assert cs['bookmaker_profit_cushion_dir'] == cs['rel_underweight_dir']
    assert cs['rel_overweight_dir'] == max(cs['dir_gaps'], key=lambda k: cs['dir_gaps'][k])
    assert cs['rel_underweight_dir'] == min(cs['dir_gaps'], key=lambda k: cs['dir_gaps'][k])


def test_report_line_says_relative_not_absolute_exposure() -> None:
    """报告那句必须声明口径，且不再把「最大风险敲口」贴在这个口径上。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    text = '\n'.join(result['report_lines'])
    assert '相对理论' in text
    assert '绝对敞口' in text
    assert '口径=相对分配，不是绝对敞口' in text
    assert '庄家最大风险敲口' not in text
    for bucket in BUCKETS:
        assert bucket in text


def test_report_line_pp_numbers_are_the_gaps_times_one_hundred() -> None:
    """那行印出来的 pp 数字必须等于 dir_gaps×100。

    这条替换掉「只检查字面存在」的弱断言：`run_structured_parsing_order` 里这段
    pp 渲染是唯一出口（没有第二个函数渲染同一份 dir_gaps，故登记在
    `tests/test_renderer_parity.py` 的 EXEMPT），所以单位与数值必须在
    这里被真正对上，而不是只断言文案里有几个字。
    """
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    cs = result['cs_matrix']
    gaps = cs['dir_gaps']
    line = next(l for l in result['report_lines'] if '相对理论' in l)

    printed = [float(v) for v in re.findall(r'([+-]\d+\.\d+)pp', line)]
    assert len(printed) == 2, f'该行应只印两个 pp 数字（多分配/少分配），实际：{line}'
    assert printed[0] == pytest.approx(gaps[cs['rel_overweight_dir']] * 100, abs=0.01)
    assert printed[1] == pytest.approx(gaps[cs['rel_underweight_dir']] * 100, abs=0.01)

    # 百分比（不是 pp）：绝对口径那两格
    pcts = [float(v) for v in re.findall(r'\((\d+\.\d+)%\)', line)]
    assert len(pcts) == 2
    assert pcts[0] == pytest.approx(cs['dir_market'][cs['abs_hot_dir']] * 100, abs=0.01)
    assert pcts[1] == pytest.approx(cs['dir_market'][cs['abs_cold_dir']] * 100, abs=0.01)


def test_return_structure_keeps_every_original_key() -> None:
    """回归：返回结构原有键一个不少，正常输入仍 available。"""
    result = _run(2.5057, 1.1663, {'home': 0.5628, 'draw': 0.2242, 'away': 0.2130})
    assert set(result) >= {'available', 'order', 'cs_matrix', 'wdl', 'ah', 'ou',
                           'cover_flags', 'report_lines', 'summary'}
    assert result['available'] is True
    assert result['order'] == ['比分盈利矩阵', '胜平负', '亚盘', '大小球盘']
    assert set(result['cs_matrix']) >= {
        'available', 'dir_theory', 'dir_market', 'dir_gaps',
        'bookmaker_max_exposure_dir', 'bookmaker_profit_cushion_dir',
        'risk_knock_scores', 'bookmaker_profit_rows',
    }


def test_no_market_odds_still_degrades_cleanly() -> None:
    """波胆赔率缺失时如实降级，且仍记账排除项。"""
    theory = app.calc_poisson_prob(2.2, 0.9, max_goals=8)
    result = app.run_structured_parsing_order(
        theory, {}, {'Home': 1.4, 'Draw': 3.8, 'Away': 6.5}, -1.25, 3.25, 2.2, 0.9)
    assert result['available'] is True
    assert result['cs_matrix']['available'] is False
    assert result['cs_matrix']['excluded_buckets'] == []
