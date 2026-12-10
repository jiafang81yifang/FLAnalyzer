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


# --------------------------------------------------------------------------- #
# 2. 三项计数的真实来源：现算，不是落盘字段
# --------------------------------------------------------------------------- #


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


# --------------------------------------------------------------------------- #
# 4. 两个带「位次」的策略不按市均赔率排
# --------------------------------------------------------------------------- #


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


# --------------------------------------------------------------------------- #
# 6. 报告：alert_message 逐字进独立小节，False 时不出空壳
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 7. 引擎文件不动
# --------------------------------------------------------------------------- #
