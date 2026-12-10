"""方向字面量守卫：喂给引擎的方向必须与引擎自己的字面量同口径。

## 缺陷（2026-12-06 现场复算坐实）

`engine_ctx_from_pack` 写进 ctx 的 `market_heat_dirs` / `market_short_dirs`
取自赔率差口径，那里的值是 `_score_wdl` 的产出 **胜 / 平 / 负**：

    ['胜', '胜', '胜', '平', '平', '负', '负', ...]

而 `critical_matrix_engine._parse_score` 返回的是

    'home' if h > a else ('away' if h < a else 'draw')

于是 `res in self.ctx.market_heat_dirs` 的**交集恒为空集**，引擎里三处方向分支
从未生效：

* 第二刀 `if res in self.ctx.market_heat_dirs:`　极度过热方向封杀（`:95`）
* 第五步 `if res in self.ctx.market_short_dirs:`　+40「契合市短利润区」（`:173`）
* 第五步 `if res in self.ctx.market_heat_dirs:`　−25「市热残余降权」（`:203`）

## 本文件钉的东西

1. `engine_direction_set` 把 胜/平/负 转成 home/draw/away，且**幂等**；
   `over` / `under` / `neutral` 与非法值原样保留。
2. 反向映射**由 `_DIR_TO_WDL` 反推**，不是另写一份字面量表：改 `_DIR_TO_WDL`
   一处，两向同时变（本条用真实赋值再改回来，验证的是「同一份数据源」）。
3. `engine_ctx_from_pack` 交出的两个方向集合全是引擎字面量；**比分集合不动**
   （`1-0` 这类比分串不是方向）。
4. 资金口径（`market_heat_shortfall`，`item.key` 本来就是 home/draw/away）
   经过同一条路时不被破坏——转换幂等。
5. 报告渲染侧仍写 胜/平/负：`format_hot_short_distribution_tg_lines` 的方向读数
   照旧中文；资金口径段（`format_fund_hot_short_tg_lines`）的键是它自己的原始
   `item.key`，本修复不改写它，只钉「逐字透传」。

## 为什么改这些测试而不是改引擎

引擎是用户逐字给定、由 `tests/test_final_judgement_two_scores.py` 的
`test_critical_matrix_engine_is_untouched` 与 git 全文守卫钉死。修法只能在
适配层做口径统一，因此守卫也钉在适配层。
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

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    engine_mod = importlib.import_module('critical_matrix_engine')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    fund_mod = importlib.import_module('market_heat_shortfall')

DSA = pipe.DeepSeekAnalyzer
ENGINE_DIRS = {'home', 'draw', 'away', 'over', 'under', 'neutral'}

#: 005（海伦芬 对 坎布尔，λ=2.5057/1.1663，ou=3.5）的 31 行样例：
#: (比分, 市均原始赔率, 竞彩原始赔率)。整表内嵌，不读网络、不读文件。
ROWS_005 = [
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
LAM_H, LAM_A, OU_LINE = 2.5057, 1.1663, 3.5


def _pack_005() -> dict:
    market = {s: m for s, m, _j in ROWS_005}
    jc = {s: j for s, _m, j in ROWS_005}
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=LAM_H, lam_away=LAM_A,
        market_provenance={s: 'desktop_cs' for s in market},
    )


def _top15_005() -> tuple[list[str], dict[str, float]]:
    probs = pipe._poisson_score_probs(LAM_H, LAM_A)
    numeric = {k: v for k, v in probs.items() if '-' in k}
    return [s for s, _p in sorted(numeric.items(), key=lambda kv: -kv[1])[:15]], numeric


def _run_005() -> dict:
    """直接驱动引擎，不经过 `run_critical_matrix` 的**方向收窄**。

    2026-12-09 起 `run_critical_matrix` 先由只数归因定方向、再按方向收窄候选池，
    所以它交给引擎的池已不是完整 15 池。本文件钉的是**方向字面量接线**
    （胜/平/负 ↔ home/draw/away 是否同口径），不是收窄规则本身：用完整池直接
    驱动引擎，才能验「三条方向分支真的会走」。收窄规则由
    `tests/test_attribution_first_direction.py` 覆盖。
    """
    candidates, probs = _top15_005()
    built = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        ou_line=OU_LINE, over_odds=1.90,
    )
    ctx = engine_mod.MatchContextV2(**built['ctx'])
    return engine_mod.CriticalMatrixEngineV2(ctx).execute()


# --------------------------------------------------------------------------- #
# 1. `engine_direction_set` 本身
# --------------------------------------------------------------------------- #
def test_wdl_literals_are_translated_to_engine_literals() -> None:
    """胜/平/负 → home/draw/away；重复项按首次出现去重。"""
    assert DSA.engine_direction_set(['胜', '平', '负']) == ['home', 'draw', 'away']
    assert DSA.engine_direction_set(['胜', '胜', '平', '平']) == ['home', 'draw']


def test_translation_is_idempotent_and_passes_through_market_axes() -> None:
    """资金口径本来给的就是引擎字面量：再转一遍不变（幂等）。

    `over` / `under` / `neutral` 是引擎认识的另外三个值，不在胜平负映射里，
    必须原样透传；空串与空白项丢掉。
    """
    once = DSA.engine_direction_set(['胜', '平', '负', 'over', 'under', 'neutral'])
    assert once == ['home', 'draw', 'away', 'over', 'under', 'neutral']
    assert DSA.engine_direction_set(once) == once, '转换不幂等，资金口径会被破坏'
    assert DSA.engine_direction_set(['home', '', '  ', None, 'draw']) == ['home', 'draw']


def test_reverse_map_is_derived_from_the_forward_map_not_a_second_table() -> None:
    """反向映射必须**由 `_DIR_TO_WDL` 反推**，不是第二份字面量表。

    两处各写一份，迟早在某一处漏改：本缺陷就是这么来的（报告侧写 胜/平/负，
    引擎侧读 home/draw/away，谁也不觉得该改）。这里按「改一处、两向同时变」
    验证数据源唯一，然后把 `_DIR_TO_WDL` 改回去。
    """
    original = dict(DSA._DIR_TO_WDL)
    try:
        DSA._DIR_TO_WDL = {'home': '主', 'draw': '和', 'away': '客'}
        DSA._WDL_TO_DIR = {wdl: direction for direction, wdl in DSA._DIR_TO_WDL.items()}
        assert DSA.engine_direction_set(['主', '和', '客']) == ['home', 'draw', 'away']
        # 旧字面量跟着一起失效——证明它确实只是从同一份数据源派生的。
        assert DSA.engine_direction_set(['胜']) == ['胜']
    finally:
        DSA._DIR_TO_WDL = original
        DSA._WDL_TO_DIR = {wdl: direction for direction, wdl in original.items()}
    assert DSA._WDL_TO_DIR == {'胜': 'home', '平': 'draw', '负': 'away'}


def test_reverse_map_is_complete_and_injective() -> None:
    """正反向必须一一对应（三个方向一个不落、没有两个方向映射到同一个值）。"""
    assert set(DSA._WDL_TO_DIR) == {'胜', '平', '负'}
    assert DSA._WDL_TO_DIR == {'胜': 'home', '平': 'draw', '负': 'away'}
    assert {v: k for k, v in DSA._WDL_TO_DIR.items()} == DSA._DIR_TO_WDL


# --------------------------------------------------------------------------- #
# 2. `engine_ctx_from_pack` 交出来的 ctx
# --------------------------------------------------------------------------- #
def test_ctx_direction_sets_hold_engine_literals_only() -> None:
    """赔率差口径（`split_hot_short` → `_score_wdl`）必须被换成引擎字面量。"""
    candidates, probs = _top15_005()
    built = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        ou_line=OU_LINE, over_odds=1.90,
    )
    ctx = built['ctx']
    for key in ('market_heat_dirs', 'market_short_dirs'):
        values = ctx[key]
        assert values, f'{key} 为空，这条断言失去意义'
        assert set(values) <= ENGINE_DIRS, f'{key} 里有引擎不认识的字面量：{values}'
        assert not ({'胜', '平', '负'} & set(values)), f'{key} 里还有报告口径：{values}'
    # 赔率差口径的原始输入确实是报告口径，否则这条守卫是空转。
    parts = DSA.split_hot_short(DSA._raw_odds_rows(_pack_005()))
    assert {pipe._score_wdl(r['score']) for r in parts['hot']} == {'胜', '平', '负'}


def test_ctx_score_sets_are_left_untouched() -> None:
    """比分集合不是方向集合：转换只碰 `*_dirs`，比分串一个字不动。

    2026-12-06 起 `market_heat_scores` / `market_short_scores` 不再等于
    `split_hot_short` 的原样输出：#103 的 31 项识别层会把识别出的陷阱/真筹
    名单并进来并**各截 4**（`merge_cs31_hot_short`）。所以这条用例改钉三件事：

      1. 每个仍留在 ctx 里的比分都是合法比分串（没有被方向转换污染成
         `home`/`draw`/`away`）；
      2. ctx 的市热比分与市短比分**互斥**（市热优先清洗，单向）；
      3. 两者都取自 `split_hot_short` ∪ 识别层名单，不出现凭空造出的比分。
    """
    candidates, probs = _top15_005()
    built = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        ou_line=OU_LINE, over_odds=1.90,
    )
    ctx = built['ctx']
    parts = DSA.split_hot_short(DSA._raw_odds_rows(_pack_005()))
    heat = ctx['market_heat_scores']
    short = ctx['market_short_scores']
    for score in list(heat) + list(short):
        assert re.fullmatch(r'\d+-\d+', score), f'{score!r} 不是比分串'
    assert not (set(heat) & set(short)), (heat, short)
    known = {str(r['score']) for r in parts['hot']} | {str(r['score']) for r in parts['short']}
    known |= set(built.get('cs31_report', {}).get('cs31_heat_scores') or [])
    known |= set(built.get('cs31_report', {}).get('cs31_short_scores') or [])
    assert set(heat) <= known, set(heat) - known
    assert set(short) <= known, set(short) - known


def _fund_sample() -> dict:
    """资金口径样本：主队成交超配且亏钱 → 市热；平局与客胜成交萎缩且赚钱 → 市短。"""
    return fund_mod.extract_market_heat_and_shortfall(
        [
            fund_mod.OutcomeMarketData('home', 0.48, 0.71, 85000, 12000, -42000),
            fund_mod.OutcomeMarketData('draw', 0.28, 0.14, 5000, 22000, 28000),
            fund_mod.OutcomeMarketData('away', 0.24, 0.15, 6000, 19000, 25000),
        ],
        [],
    )


def test_fund_reading_is_kept_as_a_separate_readout_not_a_direction_source() -> None:
    """资金口径只提供**读数**，不定义方向层（2026-12-10 用户硬要求）。

    旧行为是「资金口径取得到就用资金口径」定方向层 —— 那会让同一场出现两个
    方向：方向层来自成交量盈亏、比分层来自比分归因。现在方向层唯一来源是
    `split_hot_short`，资金读数另起 `fund_heat_dirs` / `fund_short_dirs`。
    """
    fund = _fund_sample()
    assert fund['market_heat_dirs'] == ['home']
    assert fund['market_short_dirs'] == ['draw', 'away']

    candidates, probs = _top15_005()
    built = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        funding_source='成交量盈亏', fund_extract=fund,
        ou_line=OU_LINE, over_odds=1.90,
    )
    # 资金读数原样带出（引擎字面量），但它不是方向层。
    assert built['has_fund_reading'] is True
    assert built['fund_heat_dirs'] == ['home']
    assert built['fund_short_dirs'] == ['draw', 'away']
    ctx = built['ctx']
    # 方向层逐项等于 `split_hot_short` 的比分归因，与资金口径无关。
    parts = DSA.split_hot_short(DSA._raw_odds_rows(_pack_005()))
    assert set(ctx['market_heat_dirs']) == {
        DSA._WDL_TO_DIR[pipe._score_wdl(str(r['score']))] for r in parts['hot']
    }, ctx['market_heat_dirs']
    assert set(ctx['market_short_dirs']) == {
        DSA._WDL_TO_DIR[pipe._score_wdl(str(r['score']))] for r in parts['short']
    }, ctx['market_short_dirs']


def test_direction_layer_ignores_the_fund_reading_when_odds_exist() -> None:
    """有资金读数、有赔率：方向层仍逐项等于 `split_hot_short`（不被资金改写）。

    反证：把资金读数换成另一组方向（故意与比分归因相反），方向层必须**不变**。
    """
    flipped = {
        'market_heat_dirs': ['away'],
        'market_short_dirs': ['home', 'draw'],
        'heat_concentration_ratio': 0.9,
    }
    candidates, probs = _top15_005()
    base = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        ou_line=OU_LINE, over_odds=1.90,
    )
    with_fund = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        funding_source='成交量盈亏', fund_extract=flipped,
        ou_line=OU_LINE, over_odds=1.90,
    )
    assert with_fund['ctx']['market_heat_dirs'] == base['ctx']['market_heat_dirs']
    assert with_fund['ctx']['market_short_dirs'] == base['ctx']['market_short_dirs']
    # 集中度照旧由资金口径给（它唯一的合法用途），且不反过来改方向。
    assert with_fund['ctx']['heat_concentration_ratio'] == 0.9
    assert with_fund['fund_heat_dirs'] == ['away']


# --------------------------------------------------------------------------- #
# 3. 引擎三条方向分支现在真的会走
# --------------------------------------------------------------------------- #
def _tags(out: dict) -> str:
    return '\n'.join(str(tag) for _s, _v, tag in (out.get('完整推演排序') or []))


def test_five_stage_short_branch_scores_the_matching_direction() -> None:
    """第五步 `契合市短利润区` 必须出现（修复前三处方向分支命中数全为 0）。"""
    candidates, probs = _top15_005()
    ctx = DSA.engine_ctx_from_pack(
        _pack_005(), candidates_15=candidates, poisson_probs=probs,
        max_exposure_dir='home', hot_score='2-1', defense_focus='draw',
        ou_line=OU_LINE, over_odds=1.90,
    )['ctx']
    assert 'draw' in ctx['market_short_dirs'], ctx['market_short_dirs']
    out = _run_005()
    # 005 的市短含 draw：平向比分（1-1 / 0-0）必须拿到 +40。
    assert '契合市短利润区' in _tags(out), out.get('完整推演排序')


def test_five_stage_residual_heat_penalty_applies() -> None:
    """第五步 `市热残余降权` 必须出现：残余池里的比分方向在市热集合里。"""
    out = _run_005()
    assert '市热残余降权' in _tags(out), out.get('完整推演排序')


def test_stage_two_extreme_heat_direction_lock_actually_kills() -> None:
    """第二刀的「极度过热方向封杀」只有在方向字面量同口径时才会命中。

    构造：只有 home 向比分进池、集中度 0.75（≥0.60 触发极热）、市热方向 home。
    修复前 `'home' in ['胜', ...]` 恒假，第二刀一个都不杀（日志里剩余＝输入数）；
    修复后 home 向全被斩杀，安全阀回灌也只是「非市热比分」，池里仍会出现该项。
    """
    ctx = engine_mod.MatchContextV2(
        candidates_15=['1-0', '2-0'],
        poisson_probs={'1-0': 0.2, '2-0': 0.1},
        max_exposure_dir='draw', hot_score='9-9', defense_focus='neutral',
        market_heat_dirs=DSA.engine_direction_set(['胜']),
        market_heat_scores=[], heat_concentration_ratio=0.75,
        market_short_dirs=[], market_short_scores=[],
        ou_line=2.5, over_odds=2.0,
    )
    result = engine_mod.CriticalMatrixEngineV2(ctx).execute()
    log = '\n'.join(result['五阶绞杀日志'])
    assert '第二刀-市热安全阀' in log, log
    # 反证：用报告口径喂进去，第二刀一项都不杀（这正是修复前的行为）。
    old_ctx = engine_mod.MatchContextV2(
        candidates_15=['1-0', '2-0'],
        poisson_probs={'1-0': 0.2, '2-0': 0.1},
        max_exposure_dir='draw', hot_score='9-9', defense_focus='neutral',
        market_heat_dirs=['胜'],
        market_heat_scores=[], heat_concentration_ratio=0.75,
        market_short_dirs=[], market_short_scores=[],
        ou_line=2.5, over_odds=2.0,
    )
    old_log = '\n'.join(engine_mod.CriticalMatrixEngineV2(old_ctx).execute()['五阶绞杀日志'])
    assert '第二刀-市热安全阀' not in old_log, old_log


# --------------------------------------------------------------------------- #
# 4. 报告渲染侧仍是 胜/平/负
# --------------------------------------------------------------------------- #
def test_report_side_keeps_rendering_wdl_not_engine_literals() -> None:
    """报告面照旧写 胜/平/负；转换只发生在喂给引擎的那一份副本里。

    `format_hot_short_distribution_tg_lines` 的方向读数是 胜/平/负（由
    `leading_direction` / `_score_wdl` 给出）。本修复把 ctx 里的两个方向集合
    换成引擎字面量，报告面必须**一点没变**：这里既断言中文方向仍在，
    也断言没有任何引擎字面量漏进来。
    """
    market = {
        '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
        '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
        '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
        '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
        '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
        '负其它': 41.07,
        '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
    }
    jc = dict(market)
    for i, score in enumerate(['3-2', '1-1', '2-2', '0-2', '0-3']):
        jc[score] = round(market[score] - 0.5 * (i + 1), 2)
    for i, score in enumerate(['1-0', '2-0', '2-1', '3-0', '3-1']):
        jc[score] = round(market[score] + 0.5 * (i + 1), 2)
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )
    text = '\n'.join(DSA.format_hot_short_distribution_tg_lines(pack, home='甲', away='乙'))
    assert '头向【' in text, text
    assert any(d in text for d in ('胜', '平', '负')), text
    for literal in ('home', 'draw', 'away'):
        assert literal not in text, f'报告面出现了引擎字面量 {literal!r}：\n{text}'


def test_fund_keys_are_passed_through_verbatim() -> None:
    """资金口径的原始键（home/draw/away）不被转换层改写。

    用户的要求是「不许把报告文字改成 home/draw/away」。这一段原本靠
    `format_fund_hot_short_tg_lines` 的渲染行来钉「逐字透传」，但那个渲染器
    已在 2026-12-06 按用户要求整段删除（#106），所以判据改钉**数据层**：
    `extract_market_heat_and_shortfall` 的输出仍是 `item.key` 的原样，
    转换只在喂引擎的那份副本上做（`engine_direction_set`），不回写这份 dict。
    """
    fund = fund_mod.extract_market_heat_and_shortfall(
        [
            fund_mod.OutcomeMarketData('home', 0.48, 0.71, 85000, 12000, -42000),
            fund_mod.OutcomeMarketData('draw', 0.28, 0.14, 5000, 22000, 28000),
        ],
        [fund_mod.OutcomeMarketData('2-0', 0.11, 0.24, 18000, 2000, -19500)],
    )
    fund['available'] = True
    # 原始键是引擎口径（home/draw/away），因为抓取层给的就是它。
    assert set(fund['market_heat_dirs']) <= {'home', 'draw', 'away'}, fund['market_heat_dirs']
    assert set(fund['market_short_dirs']) <= {'home', 'draw', 'away'}, fund['market_short_dirs']
    # 转换是幂等的：对已经是引擎口径的值跑一遍，结果不变。
    assert DSA.engine_direction_set(fund['market_heat_dirs']) == fund['market_heat_dirs']
    assert DSA.engine_direction_set(fund['market_short_dirs']) == fund['market_short_dirs']
    # 并且不回写：转完这份 dict 里还是原样。
    snapshot = (list(fund['market_heat_dirs']), list(fund['market_short_dirs']))
    DSA.engine_direction_set(fund['market_heat_dirs'])
    assert (fund['market_heat_dirs'], fund['market_short_dirs']) == snapshot


# --------------------------------------------------------------------------- #
# 5. 005 排序：修复前后的方向分支命中数
# --------------------------------------------------------------------------- #
def test_005_sample_shows_the_three_direction_branches_now_fire() -> None:
    """005（λ=2.5057/1.1663，ou=3.5）：三个方向分支的命中数由 0 变为非 0。

    修复前实测：契合市短利润区=0 / 市热残余降权=0（方向集合交集为空，
    `res in market_short_dirs` 恒假）。

    ## 承重断言换了承载比分（2026-12-09 去水口径）

    原断言钉 `1-1` 拿 122.23（基础 2.229 + 市短比分 60 → 市短方向 40 →
    防守重点 45 → 市热残余 −25）。判据换成去水口径后 `1-1` 归**市热**，
    第二刀把它斩掉，于是它不再出现在排序里。

    但这条守卫的**目的**（三个方向分支真的命中、不再恒 0）完全成立：现在由
    `1-2` 承担同一组分支——`市短盲区黄金比分 + 契合市短利润区 + 市热残余降权`，
    即同一比分同时吃到 +60 / +40 / −25。断言精确分数与三条定性仍逐项核，
    强度未降；只是承载比分随判据迁移。
    """
    out = _run_005()
    ranked = out['完整推演排序']
    score = {sc: val for sc, val, _tag in ranked}
    assert score['1-2'] == pytest.approx(76.3, abs=0.01), ranked[:5]
    tags = _tags(out)
    assert '契合市短利润区' in tags
    assert '市热残余降权' in tags
    # 同一比分同时拿到「市短方向 +40」与「市热残余 −25」——这正是修复前恒为 0
    # 的那两条分支同时命中的证据。
    top_tag = ranked[0][2]
    assert '契合市短利润区' in top_tag and '市热残余降权' in top_tag, top_tag
