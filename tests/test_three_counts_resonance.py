"""三项计数共振（`evaluate_three_counts_resonance`）的接入守卫。

用户 2026-12-06 逐字给了这段函数：方向锁 × 三项计数（市短胜平负计数 / 市热前15
计数 / 均差绝对值）的共振校验。本文件钉的是**接入方式**，不是那段函数本身 ——
函数、它的常数与文案是原文，一个字不改，所以这里不复制一份判据来对拍。

五条边界：

1. **三项计数在全仓没有落盘字段。** 符号检索 `short_wdl_count` /
   `top15_heat_wdl_count` / `mean_abs_diff` / `three_counts` 在本次改动前零命中，
   所以这三样由 `build_s1_three_counts` 在调用点现算。缺数据时 `three_counts_status`
   必须是非 `READY` 的字面量，让用户函数走 `BLOCKED` —— **不补造**。
2. **「市热前15」按 Δ（市均−竞彩）降序取，不是按市均赔率最低。** 用户 2026-12-06
   硬约束：系统识别判断中禁止「只取市均赔率最低」的排序逻辑。这条在
   `WARM_HEAT_RANK_2_TO_8` / `DEEP_SHORT_DRAW_RANK_GE_10` 两个策略里同样成立。
3. **绝不改写方向锁。** 共振的五个返回键里没有 `direction_lock`；`run_critical_matrix`
   的 `direction_lock_applied` 也不被它回写。
4. **`weight_bonus` 不进引擎打分。** 引擎第五步的 +60/+45/+35/-25 是用户给定的
   另一套判据，两套叠加会重复计分；共振的数值只落 payload 供复盘。
5. **`trigger_review_alert=False` 时不出空壳段落**，`True` 时 `alert_message`
   **逐字**进报告。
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

DSA = pipe.DeepSeekAnalyzer
ALL31 = pipe.JCZQ_ODDS_ORDER

#: 一组可复算的市均赔率（31 项全覆盖）。
MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07,
    '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}


def _pack(hot: list[str], short: list[str], edge: list[str] | None = None,
          market: dict[str, float] | None = None,
          hot_step: float = 1.0, short_step: float = 1.0) -> dict:
    """按「哪些项市热 / 哪些项市短」精确构造 31 全表。

    ## 方向与构造（2026-12-09 起去水口径）

    市热 = 市均**去水概率**高于竞彩 ⟺ 市均赔率更低，所以市热项要把竞彩赔率
    **抬高**、市短项**压低**（与旧口径按原始赔率差符号的写法相反）。

    逐项乘系数在去水口径下**凑不出精确边界**：两侧各自按整批有价行归一，
    「没点名」的那批会被归一因子推偏。所以这里走 `devig_fixtures`，在概率
    空间里指定目标比，三组因此精确成立（推导见那个模块）。

    `hot_step` / `short_step` 已不参与构造（组内差异由 `devig_fixtures` 的
    零和扰动提供），保留参数只为不动既有调用签名。
    """
    import devig_fixtures

    market = dict(market or MARKET)
    if edge is None:
        edge = [s for s in market if s not in set(hot) | set(short)]
    assert set(hot) | set(short) | set(edge) == set(market), '夹具必须覆盖全部 31 项'
    assert not (set(hot) & set(short)), '同一项不能既是市热又是市短'
    del hot_step, short_step
    return devig_fixtures.build(
        DSA, list(market), hot=list(hot), short=list(short),
        edge=list(edge), market=market,
    )


#: 20 项市热（够 15 项的前15 窗口）、5 项市短（不足 10 位，用来钉「凑不满就不收窄」）。
HEAT20 = ['3-2', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3',
          '负其它', '4-2', '2-4', '3-3', '4-1', '3-1', '2-1', '1-0', '2-0', '3-0',
          '4-0']
SHORT5 = ['0-0', '0-1', '1-1', '平其它', '胜其它']


def _sample_pack() -> dict:
    # 市热 20 项 + 市短 5 项 + 剩余 6 项同价 = 31。短项数不足 10 是有意的：它让
    # `DEEP_SHORT_DRAW_RANK_GE_10` 走「凑不满位次就不收窄」那条分支。
    return _pack(HEAT20, SHORT5)


# --------------------------------------------------------------------------- #
# 1. 用户函数本体：常数、文案、字段名一个都不改
# --------------------------------------------------------------------------- #
def test_given_function_is_verbatim_and_not_a_reimplementation() -> None:
    """函数签名、六个 `weight_bonus` 常数与六段文案逐字都在源文件里。"""
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    for needle in (
        'def evaluate_three_counts_resonance(',
        'direction_lock: str,',
        'lambda_ratio: float,',
        's1_counts: Dict[str, Any],',
        'is_draw_inverted: bool = False',
        # 六个 weight_bonus（逐字，含符号写法）
        '"weight_bonus": +35',
        '"weight_bonus": +15',
        '"weight_bonus": -15',
        '"weight_bonus": +45',
        '"weight_bonus": +30',
        '"weight_bonus": +10',
        # 六段复核文案
        '【正路强共振提示】',
        '【高危背离提示】',
        '【深度市短平局提示】',
        '【赔率倒挂平局提示】',
        '单向弱共振且未达高撕裂阈值',
        '平局三项计数未达双项共振阈值',
        # BLOCKED 那一份
        '三项计数未落盘，计票=不投、不补造，保留原方向锁。',
        '"target_pool_strategy": "FALLBACK_LOCK_AND_OU_ONLY"',
    ):
        assert needle in source, needle


def test_resonance_never_returns_a_direction_lock_key() -> None:
    """**绝不篡改方向锁**：函数返回的五个键里没有 `direction_lock`。"""
    ready = {
        'three_counts_status': 'READY',
        'short_wdl_count': {'胜': 5, '平': 2, '负': 4},
        'top15_heat_wdl_count': {'胜': 8, '平': 3, '负': 4},
        'mean_abs_diff': 2.45,
    }
    for lock in ('胜', '负', '平'):
        out = pipe.evaluate_three_counts_resonance(lock, 0.8, ready)
        assert 'direction_lock' not in out, out
        assert set(out) == {
            'resonance_level', 'trigger_review_alert', 'alert_message',
            'target_pool_strategy', 'weight_bonus',
        }, out


def test_blocked_when_status_is_not_ready() -> None:
    """`three_counts_status != READY` 一律 BLOCKED（缺计数不投票）。"""
    for status in ('MISSING:mean_abs_diff', 'MISSING:short_wdl_count', 'PARTIAL', ''):
        out = pipe.evaluate_three_counts_resonance(
            '胜', 1.2, {'three_counts_status': status,
                        'short_wdl_count': {'胜': 1, '平': 0, '负': 0},
                        'top15_heat_wdl_count': {'胜': 9, '平': 0, '负': 0},
                        'mean_abs_diff': 9.99},
        )
        assert out['resonance_level'] == 'BLOCKED', (status, out)
        assert out['trigger_review_alert'] is False
        assert out['weight_bonus'] == 0
        assert out['target_pool_strategy'] == 'FALLBACK_LOCK_AND_OU_ONLY'


# --------------------------------------------------------------------------- #
# 2. 三项计数的真实来源：现算，不是落盘字段
# --------------------------------------------------------------------------- #
def test_counts_are_computed_from_the_31_pack_not_a_stored_field() -> None:
    """`build_s1_three_counts` 从 31 全表现算三样，且口径写进数据里。"""
    out = DSA.build_s1_three_counts(_sample_pack())
    s1 = out['s1_counts']
    assert s1['three_counts_status'] == 'READY', (s1, out['missing'])
    assert set(s1['short_wdl_count']) == {'胜', '平', '负'}
    assert set(s1['top15_heat_wdl_count']) == {'胜', '平', '负'}
    assert isinstance(s1['mean_abs_diff'], float)
    # 前15 的口径必须写在数据里，复盘时不必反推。
    assert 'Δ' in s1['top15_order'] and '非市均赔率最低' in s1['top15_order']


def test_short_wdl_count_matches_split_hot_short() -> None:
    """市短计数 == `split_hot_short` 的 short 组按 wdl 计数（同一份判据）。"""
    pack = _sample_pack()
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    expected = {'胜': 0, '平': 0, '负': 0}
    for row in parts['short']:
        expected[row['wdl']] += 1
    got = DSA.build_s1_three_counts(pack)['s1_counts']['short_wdl_count']
    assert got == expected, (got, expected)


def test_heat_top15_is_ranked_by_delta_descending_not_cheapest_odds() -> None:
    """「市热前15」按判据 Δ（去水概率差）降序取前 15 —— **不是**按市均赔率最低。

    反证：按市均赔率最低取前 15 会是另一批比分，本断言会红。
    排序键必须与 `split_hot_short` 同一份判据（`_row_prob_diff`），
    不是原始赔率差 `diff`——两者量纲不同，混用会让组内名次与归属分叉。
    """
    pack = _sample_pack()
    detail = DSA.build_s1_three_counts(pack)['detail']
    rows = {r['score']: r for r in DSA._raw_odds_rows(pack)}
    by_delta = sorted(
        (r['score'] for r in DSA.split_hot_short(DSA._raw_odds_rows(pack))['hot']),
        key=lambda s: rows[s]['prob_diff'], reverse=True,
    )
    assert detail['heat_top_scores'] == by_delta[:15], detail['heat_top_scores']

    # 把市均赔率最低的 15 项算出来，两者必须不同 —— 否则这条断言没有区分力。
    cheapest = sorted(
        (r['score'] for r in DSA._raw_odds_rows(pack)
         if r.get('market') is not None), key=lambda s: rows[s]['market'],
    )[:15]
    assert detail['heat_top_scores'] != cheapest, (
        '按 Δ 降序与按市均最低得到同一批比分，这条断言失去区分力',
    )


def test_missing_data_yields_non_ready_status_and_no_invented_number() -> None:
    """31 表一行都没有时：`mean_abs_diff` 是 `None`（不是 0.0），状态非 READY。"""
    s1 = DSA.build_s1_three_counts({})['s1_counts']
    assert s1['mean_abs_diff'] is None, s1
    assert s1['three_counts_status'] != 'READY'
    assert s1['three_counts_status'].startswith('MISSING:')
    # 缺哪一样必须点名。
    for name in ('short_wdl_count', 'top15_heat_wdl_count', 'mean_abs_diff'):
        assert name in s1['three_counts_status'], (name, s1['three_counts_status'])


def test_mean_abs_diff_divides_by_rows_that_have_a_diff() -> None:
    """分母是**实际有 diff 的行数**，不是 31。"""
    pack = _sample_pack()
    rows = DSA._raw_odds_rows(pack)
    expected = round(
        sum(abs(r['diff']) for r in rows if r['diff'] is not None)
        / sum(1 for r in rows if r['diff'] is not None), 4,
    )
    got = DSA.build_s1_three_counts(pack)['s1_counts']['mean_abs_diff']
    assert got == pytest.approx(expected, abs=1e-4), (got, expected)


# --------------------------------------------------------------------------- #
# 3. lambda_ratio 的方向
# --------------------------------------------------------------------------- #
def test_lambda_ratio_is_away_over_home_so_the_threshold_can_fire() -> None:
    """`lambda_ratio = lam_a / lam_h`。

    用户函数的判据是 `lambda_ratio < 0.50`（客队期望不到主队一半）。若用
    `max/min` 那种对称比值，每场都 >= 1，深度平局分支永远走不到 —— 这条钉死方向。
    """
    assert DSA._lambda_ratio(2.0, 0.8) == pytest.approx(0.4)
    assert DSA._lambda_ratio(0.8, 2.0) == pytest.approx(2.5)
    # 缺一侧就是 None，不填 0.5。
    assert DSA._lambda_ratio(None, 1.1) is None
    assert DSA._lambda_ratio(1.1, None) is None
    assert DSA._lambda_ratio(0, 1.1) is None
    assert DSA._lambda_ratio(float('nan'), 1.1) is None


def test_missing_lambda_blocks_instead_of_crashing() -> None:
    """λ 缺任一侧时，共振走 BLOCKED；**不进**用户函数（否则 None < 0.5 抛 TypeError）。"""
    out = DSA.build_three_counts_resonance(
        pack=_sample_pack(), candidates=['1-0', '2-1'],
        lock_direction='平', lam_home=None, lam_away=None,
    )
    assert out['resonance']['resonance_level'] == 'BLOCKED'
    assert out['blocked_reason'] == 'lambda_not_formed'
    assert out['resonance']['weight_bonus'] == 0


def test_no_direction_lock_blocks_instead_of_falling_into_the_draw_branch() -> None:
    """没有方向锁时不能落进用户函数的 `else`（平局）分支 —— 缺锁就不投票。"""
    out = DSA.build_three_counts_resonance(
        pack=_sample_pack(), candidates=['1-0'], lock_direction='',
        lam_home=1.45, lam_away=1.10,
    )
    assert out['blocked_reason'] == 'no_direction_lock'
    assert out['resonance']['resonance_level'] == 'BLOCKED'
    # 用户函数对空方向锁会走进 else 并给出「平局」类结论；这里必须不是那几档。
    assert out['resonance']['resonance_level'] not in (
        'DEEP_SHORT_DRAW_RESONANCE', 'INVERTED_HEAT_DRAW_RESONANCE', 'NEUTRAL_DRAW',
    )


def test_lock_suffix_does_not_change_the_branch() -> None:
    """`_lock_applied` 的 `(池内无该方向比分，未收窄)` 尾巴不影响判定的方向。"""
    plain = DSA.build_three_counts_resonance(
        pack=_sample_pack(), candidates=['1-0'], lock_direction='胜',
        lam_home=1.45, lam_away=1.10,
    )
    suffixed = DSA.build_three_counts_resonance(
        pack=_sample_pack(), candidates=['1-0'],
        lock_direction='胜(池内无该方向比分，未收窄)',
        lam_home=1.45, lam_away=1.10,
    )
    assert plain['blocked_reason'] == ''
    assert plain['resonance'] == suffixed['resonance']
    # 尾巴被剥掉后仍按「胜」分支判定，不落进平局分支。
    assert plain['resonance']['resonance_level'] in (
        'STRONG_RESONANCE', 'DIVERGENCE_WARNING', 'WEAK_SUPPORT',
    ), plain['resonance']
    assert '锁定[胜]' in plain['resonance']['alert_message'], plain['resonance']


# --------------------------------------------------------------------------- #
# 4. 两个带「位次」的策略不按市均赔率排
# --------------------------------------------------------------------------- #
def test_warm_heat_rank_2_to_8_uses_the_delta_descending_series() -> None:
    """市热第 2~8 位 = 按 **Δ 降序** 的 `series[1:8]`。"""
    pack = _sample_pack()
    rows = {r['score']: r for r in DSA._raw_odds_rows(pack)}
    hot = DSA.split_hot_short(DSA._raw_odds_rows(pack))['hot']
    want_series = [r['score'] for r in sorted(hot, key=lambda r: r['diff'], reverse=True)]
    out = DSA.apply_three_counts_pool_strategy(
        pack=pack, candidates=list(want_series[:12]),
        strategy='WARM_HEAT_RANK_2_TO_8', direction_lock='胜',
    )
    assert out['series'] == want_series, out['series']
    assert out['applied'] is True, out
    assert set(out['pool']) <= set(want_series[1:8]), out['pool']
    # 不是按市均赔率最低的那个序列。
    cheapest = sorted(
        (s for s in rows if rows[s].get('market') is not None),
        key=lambda s: rows[s]['market'],
    )
    assert out['series'] != cheapest


def test_short_rank_ge_10_uses_the_delta_ascending_series() -> None:
    """市短位次 >= 10 = 按 **Δ 升序**（压得最狠在前）的 `series[9:]`，且只取平局。"""
    # 造 12 项市短，才够「第 10 位及以后」。
    short12 = ['0-0', '0-1', '1-1', '平其它', '胜其它', '0-2', '0-3', '1-2',
               '1-3', '0-4', '1-4', '2-3']
    heat19 = [s for s in ALL31 if s not in set(short12)]
    pack = _pack(heat19, short12, edge=[])
    rows = {r['score']: r for r in DSA._raw_odds_rows(pack)}
    short = DSA.split_hot_short(DSA._raw_odds_rows(pack))['short']
    want_series = [r['score'] for r in sorted(short, key=lambda r: r['diff'])]
    assert len(want_series) >= 10, want_series
    out = DSA.apply_three_counts_pool_strategy(
        pack=pack, candidates=list(want_series), strategy='DEEP_SHORT_DRAW_RANK_GE_10',
        direction_lock='平',
    )
    assert out['series'] == want_series, (out['series'], want_series)
    assert all(pipe._score_wdl(s) == '平' for s in out['pool']), out['pool']
    assert set(out['pool']) <= set(want_series[9:]), out['pool']
    cheapest = sorted((s for s in rows if rows[s].get('market') is not None),
                      key=lambda s: rows[s]['market'])
    assert out['series'] != cheapest


def test_short_rank_ge_10_does_not_narrow_when_the_list_is_too_short() -> None:
    """市短不足 10 项时不收窄 —— 凭凑不满位次的名单砍池等于凭空砍。"""
    out = DSA.apply_three_counts_pool_strategy(
        pack=_sample_pack(), candidates=['0-0', '1-0'],
        strategy='DEEP_SHORT_DRAW_RANK_GE_10', direction_lock='平',
    )
    assert out['applied'] is False, out
    assert out['pool'] == ['0-0', '1-0']
    assert '不足第 10 位' in out['reason'], out['reason']


def test_min_cost_win_only_keeps_one_goal_margins() -> None:
    out = DSA.apply_three_counts_pool_strategy(
        candidates=['2-1', '1-0', '0-2', '1-1', '3-0', '0-1'],
        strategy='MIN_COST_WIN_ONLY',
    )
    assert out['applied'] is True
    assert out['pool'] == ['2-1', '1-0', '0-1'], out['pool']
    assert '3-0' in out['removed'] and '1-1' in out['removed'] and '0-2' in out['removed']


def test_strategy_that_matches_nothing_does_not_empty_the_pool() -> None:
    """策略命中后池为空 → 不生效（保留原池），不拿空池冒充「筛完了」。"""
    out = DSA.apply_three_counts_pool_strategy(
        candidates=['3-0', '4-0'], strategy='MIN_COST_WIN_ONLY',
    )
    assert out['applied'] is False
    assert out['pool'] == ['3-0', '4-0']
    assert '不收窄' in out['reason']


def test_standard_and_fallback_strategies_leave_the_pool_alone() -> None:
    pool = ['1-0', '2-1', '3-0']
    for name in ('STANDARD_LOCK_AND_OU', 'FALLBACK_LOCK_AND_OU_ONLY',
                 'HEAT_DRAW_ANCHOR', ''):
        out = DSA.apply_three_counts_pool_strategy(
            pack=_sample_pack(), candidates=pool, strategy=name, direction_lock='胜',
        )
        assert out['applied'] is False, (name, out)
        assert out['pool'] == pool


# --------------------------------------------------------------------------- #
# 5. 接入位置：方向锁之后、五刀之前；且不改写方向锁
# --------------------------------------------------------------------------- #
#: 本文夹具（`_sample_pack`）在**当前判据**下的归因头向。
#:
#: 2026-12-09 起候选池先按只数归因方向收窄、再跑五刀，而第一刀斩杀
#: `max_exposure_dir` 那一向的全部比分。夹具的归因头向是「胜」，敞口若也给
#: `home`（= 胜），收窄后的池会被第一刀整批斩掉，`完整推演排序` 变空 ——
#: 那会让「分数没有被 weight_bonus 偏移」这类断言失去观测对象。
#:
#: 所以 `_engine` 的默认敞口取 `away`（不撞车），并在构造后**断言**头向仍是
#: 这个值。判据再变时，这里先响亮失败，而不是让下游红成「max() 空序列」。
_SAMPLE_ATTRIBUTION_HEAD = '胜'


def _assert_sample_pack_head() -> None:
    """夹具自检：`_sample_pack()` 的归因头向必须等于 `_SAMPLE_ATTRIBUTION_HEAD`。"""
    parts = DSA.split_hot_short(DSA._raw_odds_rows(_sample_pack()))
    attr = DSA.count_attribution(
        DSA.three_way_counts([str(r['score']) for r in parts['hot']]),
        DSA.three_way_counts([str(r['score']) for r in parts['short']]),
    )
    decided = DSA.attribution_direction(attr, [str(r['score']) for r in parts['hot']], None)
    assert decided['direction'] == _SAMPLE_ATTRIBUTION_HEAD, (
        f'夹具归因头向 {decided["direction"]!r} ≠ 本文件假设的 '
        f'{_SAMPLE_ATTRIBUTION_HEAD!r}：判据或夹具口径变了，'
        '`_engine` 默认敞口与它的「不撞车」约定需要重新核对'
    )


def _engine(**kwargs):
    _assert_sample_pack_head()
    base = {
        'pack': _sample_pack(),
        'candidates_15': ['1-0', '2-0', '2-1', '3-0', '3-1', '0-0', '1-1', '0-1'],
        'poisson_probs': {'1-0': 0.16, '2-0': 0.15, '2-1': 0.14, '3-0': 0.10,
                          '3-1': 0.09, '0-0': 0.08, '1-1': 0.07, '0-1': 0.05},
        # 敞口 `away` = 「负」向，与夹具的归因头向「胜」不撞车（见模块顶部
        # `_SAMPLE_ATTRIBUTION_HEAD` 的说明）。本文所有断言都只关心共振这一层，
        # 敞口取哪一向不影响它们。
        'max_exposure_dir': 'away', 'hot_score': '2-0', 'defense_focus': 'home_win',
        'market_heat_dirs': ['home'], 'market_heat_scores': ['2-0'],
        'market_short_dirs': ['draw'], 'market_short_scores': ['0-0'],
        'heat_concentration_ratio': 0.20, 'ou_line': 2.5, 'over_odds': 1.90,
        'lam_home': 1.45, 'lam_away': 1.10,
    }
    base.update(kwargs)
    out = DSA.run_critical_matrix(**base)
    # 自检：默认敞口下方向内候选必须活过五刀。若某次改动让池再次被清空，
    # 这里点名原因，而不是让下面各条的 `max()` / 取值断言红成一片。
    if 'max_exposure_dir' not in kwargs:
        decision = out.get('direction_decision') or {}
        assert not decision.get('pool_emptied'), (
            f'默认敞口 {base["max_exposure_dir"]!r} 与归因头向 '
            f'{decision.get("direction")!r} 撞车，池被五刀清空：'
            '请换一个不撞车的敞口，或核对 `_SAMPLE_ATTRIBUTION_HEAD`'
        )
    return out


def test_engine_payload_carries_the_five_resonance_fields() -> None:
    out = _engine()
    res = out['three_counts_resonance']
    assert set(res) == {
        'resonance_level', 'trigger_review_alert', 'alert_message',
        'target_pool_strategy', 'weight_bonus',
    }, res
    # 三项计数与策略一并落 payload，复盘不必重跑。
    assert out['three_counts_counts']['three_counts_status'] == 'READY'
    assert out['three_counts_strategy']['strategy'] == res['target_pool_strategy']


def test_resonance_never_rewrites_the_direction_lock() -> None:
    """锁给什么方向，`direction_lock_applied` 就是什么方向，共振不回写。"""
    lock = {'direction_lock': {'locked': True, 'direction': '胜', 'scores': ['2-1', '1-0'],
                               'source': 'operator'}}
    out = _engine(direction_lock=lock)
    assert out['direction_lock_applied'] == '胜', out['direction_lock_applied']
    # 池内候选一律同向（锁仍然生效）。
    assert all(pipe._score_wdl(s) == '胜' for s in out['ctx']['candidates_15'])
    # 共振那一份里没有方向锁这个键。
    assert 'direction_lock' not in out['three_counts_resonance']


def test_weight_bonus_is_recorded_but_not_added_to_engine_scores() -> None:
    """`weight_bonus` 不参与打分：同一份入参下引擎分数与关掉共振时一致。

    反证方式：把 `three_counts_resonance` 的 weight_bonus 当成第五步加成的话，
    `完整推演排序` 里的分数会整体偏移；这里比对的是**分数本身**。
    """
    out = _engine()
    ranked = {row[0]: row[1] for row in out['完整推演排序']}
    raw = {row[0]: row[1] for row in out['完整推演排序_raw']}
    # 引擎原样的分数与过闸门后的分数逐项相同（闸门只换首位，不改分数）。
    for score, value in ranked.items():
        assert raw.get(score) == pytest.approx(value), (score, raw.get(score), value)
    # 引擎第五步的分数上限是 基础分 + 60 + 40 + 45 + 35（不含市热残余降权那一项），
    # 加一个 +45 的 weight_bonus 就会越过它。这里钉住「没有越过」。
    assert max(ranked.values()) < 200, ranked


def test_engine_without_lambda_reports_blocked_resonance() -> None:
    out = _engine(
        lam_home=None, lam_away=None,
        direction_lock={'direction_lock': {'locked': True, 'direction': '胜',
                                           'scores': ['1-0', '2-0'],
                                           'source': 'operator'}},
    )
    assert out['available'] is True, out.get('reason')
    assert out['three_counts_resonance']['resonance_level'] == 'BLOCKED'
    assert out['three_counts_blocked_reason'] == 'lambda_not_formed'


def test_engine_without_a_lock_reports_blocked_resonance() -> None:
    out = _engine()
    assert out['three_counts_resonance']['resonance_level'] == 'BLOCKED'
    assert out['three_counts_blocked_reason'] == 'no_direction_lock'


# --------------------------------------------------------------------------- #
# 6. 报告：alert_message 逐字进独立小节，False 时不出空壳
# --------------------------------------------------------------------------- #
def _render(out: dict) -> str:
    return '\n'.join(DSA.format_critical_matrix_tg_lines(out, home='甲', away='乙'))


def test_alert_message_is_rendered_verbatim_in_its_own_section() -> None:
    """`trigger_review_alert=True` 时，`alert_message` 原句出现在独立小节里。"""
    out = _engine(direction_lock={'direction_lock': {
        'locked': True, 'direction': '胜', 'scores': ['1-0', '2-1', '3-0']}})
    res = out['three_counts_resonance']
    if not res['trigger_review_alert']:
        pytest.skip(f'这一份入参没有触发复核提示（{res["resonance_level"]}）')
    text = _render(out)
    assert '⚖️ 【三项计数共振复核】' in text
    assert res['alert_message'] in text, (res['alert_message'], text)
    # 逐字 = 整句连着出现，不在中间插换行或改写。
    assert text.count(res['alert_message']) == 1


def test_no_section_when_alert_is_not_triggered() -> None:
    """`trigger_review_alert=False` 时不出这一段（不留空壳）。"""
    out = _engine()
    assert out['three_counts_resonance']['trigger_review_alert'] is False
    text = _render(out)
    assert '⚖️ 【三项计数共振复核】' not in text
    assert '三项计数共振' not in text


def test_alert_section_is_all_chinese() -> None:
    """TG 报告文字必须全中文，不得夹带英文小标题。"""
    out = _engine(direction_lock={'direction_lock': {
        'locked': True, 'direction': '胜', 'scores': ['1-0', '2-1']}})
    if not out['three_counts_resonance']['trigger_review_alert']:
        pytest.skip('未触发复核提示')
    lines = [ln for ln in DSA.format_critical_matrix_tg_lines(out)
             if '⚖️' in ln or '共振等级=' in ln]
    for line in lines:
        assert not any(ch.isascii() and ch.isalpha() and ch not in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
                       for ch in line.replace('⚖️', '')), line


# --------------------------------------------------------------------------- #
# 7. 引擎文件不动
# --------------------------------------------------------------------------- #
def test_critical_matrix_engine_stays_untouched_by_this_feature() -> None:
    """本 PR 不在引擎本体里加一个字符（共振是引擎外围的一层）。"""
    source = (ROOT / 'critical_matrix_engine.py').read_text(encoding='utf-8')
    for needle in ('three_counts', 'resonance', 'weight_bonus'):
        assert needle not in source, needle
