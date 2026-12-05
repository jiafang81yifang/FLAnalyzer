"""CoreQuant 双轨分级的刻度：一乘 100 就把 3.5 个百分点写成 350。

缺陷（43 场实盘日志里 `⚡ [CoreQuant] 路由=` 每场都是同一个字符串）：

`CoreQuantEngine.evaluate_deviation_tiers` 的入参是**百分点**刻度
（8.5 = 8.5%，见 `run_ventropy_pipeline` 的构造点，那里注释写着
「theory/market 百分比原样传入」），函数里却再乘了一次 100：

    deviation = (market - theory) * 100.0

于是 `theory=8.5, market=12.0`（真实差 3.5 个百分点）得到 `deviation=350.0`，
`deviation > 200.0`（docstring 写「偏差极大」）实际只要求相差 2 个百分点 ——
判据被静默放宽 100 倍。叠加 `ibi >= 2.0`（市场翻倍）后 TIER_1 在真实数据里
几乎不可能命中，`market < theory` 全落 TIER_2，其余全 UNKNOWN。

本文件钉住四件事：

  1. 小数刻度入参直接 `ValueError` 并点名「百分点」（不再静默接受两种刻度）；
  2. 百分点入参得到百分点差：`theory=8.5, market=12.0 → deviation == 3.5`；
  3. TIER_1 在本刻度下**可达**（`dev=4pp, ibi=2.5` → TIER_1_KILL）；
  4. TIER_2 的 `1/(ibi+0.1)` 权重与旧公式同值，且判据未被合并（双写保留）；
  5. 真实 15 池形状下 `route` 不再恒定。

刻意不动的地方（另有测试与用户判据兜底）：`_same_direction_pick` 的同向铁律、
`calculate_bivariate_poisson`、`run_ventropy_pipeline` 的深盘诱饵防护。
"""
from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
okooo = importlib.import_module('okooo_mobile_cs')

FIXTURES = Path(__file__).resolve().parent / 'fixtures'
#: 真实抓包：澳客桌面波胆页，25 项市均 / 27 家公司（同一份 test_gate_teeth 在用）
CS_FIXTURE = FIXTURES / 'okooo_desktop_cs_1347776.html'


def _engine():
    return app.CoreQuantEngine()


def _real_market_pct() -> dict[str, float]:
    """把真实抓包折成「逐比分去水市均占比（百分点）」，与 `_pool15_raw` 同法。"""
    with CS_FIXTURE.open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    odds = {str(k).replace(':', '-'): float(v) for k, v in page['page_avg'].items()}
    total_inv = sum(1.0 / v for v in odds.values() if v > 0)
    return {k: (1.0 / v) / total_inv * 100.0 for k, v in odds.items() if v > 0}


def _real_jc_pct() -> dict[str, float]:
    """另一份真实抓包：500 的竞彩 31 项比分盘（28 项有报价），同样折成百分点占比。"""
    board = importlib.import_module('live500_board')
    with (FIXTURES / 'odds500_trade_jczq_bf_271_20261127.html').open('rb') as fh:
        parsed = board.parse_500_jc31_scores(fh.read(), fid='1430592')
    odds = {
        str(k).replace(':', '-'): float(v)
        for k, v in parsed['odds'].items()
        if float(v) > 0
    }
    total_inv = sum(1.0 / v for v in odds.values())
    return {k: (1.0 / v) / total_inv * 100.0 for k, v in odds.items()}


def _real_pool(lam_h: float, lam_a: float, market_pct: dict[str, float]) -> list[dict]:
    """15 池：theory 来自冻结 λ 的泊松聚合，market 来自真实市均报价。"""
    prob_dict = app.calc_poisson_prob(lam_h, lam_a, max_goals=8)
    ranked = app.build_probability_rankings(prob_dict)
    return [
        {
            'score': score,
            'theory': float(info['prob']) * 100.0,
            'market': market_pct.get(score, 0.0),
        }
        for score, info in ranked[:15]
    ]


# ---------------------------------------------------------------------------
# 1. 刻度守卫：小数刻度 → ValueError，消息点名「百分点」
# ---------------------------------------------------------------------------
def test_decimal_scale_input_raises_and_names_the_unit() -> None:
    """`theory=0.085, market=0.12` 是小数刻度：必须抛，不能静默按 0.035pp 算。

    修前：`(0.12-0.085)*100 = 3.5` 被当成 3.5 个百分点，与真实 0.035 个百分点
    差 100 倍，且调用方完全看不出来。两种刻度都被接受正是本缺陷的成因。
    """
    engine = _engine()
    with pytest.raises(ValueError) as caught:
        engine.evaluate_deviation_tiers([
            {'score': '1-0', 'theory': 0.085, 'market': 0.12},
        ])
    message = str(caught.value)
    assert '百分点' in message, f'守卫没有点名单位: {message!r}'
    assert '小数刻度' in message, f'守卫没有说清收到的是哪种刻度: {message!r}'


def test_above_100_is_rejected_as_not_percentage_points() -> None:
    """任一项 > 100 不可能是百分点（概率合计只有 100）。"""
    engine = _engine()
    with pytest.raises(ValueError) as caught:
        engine.evaluate_deviation_tiers([
            {'score': '1-0', 'theory': 8.5, 'market': 120.0},
        ])
    assert '百分点' in str(caught.value)


def test_percentage_point_pool_is_accepted() -> None:
    """正常百分点入参不触发守卫（守卫不能把合法输入也判死）。"""
    engine = _engine()
    rows = engine.evaluate_deviation_tiers([
        {'score': '1-0', 'theory': 8.5, 'market': 12.0},
        {'score': '0-0', 'theory': 9.0, 'market': 5.0},
    ])
    assert [row['option'] for row in rows] == ['0-0'], rows


def test_bucket_pool_with_small_percentage_points_is_not_mistaken_for_fractions() -> None:
    """31 项全 <= 1.0 个百分点、合计 100 是**合法**百分点池，守卫不能误判。

    `build_31pool_enriched_list` 的「其它」桶就可能是 0.x 个百分点；只有
    「最大项 <= 1 且合计 <= 1.5」才是小数刻度。
    """
    pool = [
        {'score': f'{index}-0', 'theory': 0.5, 'market': 0.4}
        for index in range(31)
    ]
    rows = _engine().evaluate_deviation_tiers(pool)
    assert rows, '百分点池被判成小数刻度'
    assert all(row['tier'] == 'TIER_2_DEFENSE' for row in rows)


# ---------------------------------------------------------------------------
# 2. 刻度：deviation 是百分点差，不再乘 100
# ---------------------------------------------------------------------------
def test_deviation_is_percentage_point_gap() -> None:
    """`theory=8.5, market=12.0` 的真实差是 3.5 个百分点 → deviation == 3.5。

    修前这里的读数是 350.0（`(12.0-8.5)*100`）。这条断言直接对着 PR body 里
    「deviation=350 vs deviation=3.5」那份单位证据。
    """
    deviation, ibi = app.CoreQuantEngine.deviation_readings(8.5, 12.0)
    assert deviation == pytest.approx(3.5), f'deviation={deviation!r}，应为 3.5 个百分点'
    assert ibi == pytest.approx(12.0 / 8.5)


def test_classified_rows_carry_percentage_point_deviation() -> None:
    """分级结果里的 `deviation` 也是百分点：-4.0（不是 -400）。"""
    rows = _engine().evaluate_deviation_tiers([
        {'score': '0-0', 'theory': 9.0, 'market': 5.0},
    ])
    assert len(rows) == 1, rows
    assert rows[0]['tier'] == 'TIER_2_DEFENSE'
    assert rows[0]['deviation'] == pytest.approx(-4.0), rows[0]
    assert rows[0]['ibi'] == pytest.approx(5.0 / 9.0, rel=1e-3)


# ---------------------------------------------------------------------------
# 3. TIER_1 在本刻度下可达
# ---------------------------------------------------------------------------
def test_tier_1_is_reachable_at_percentage_point_scale() -> None:
    """`market - theory = 4.0` 个百分点且 `ibi = 2.5` → TIER_1_KILL。

    修前：deviation 被写成 400.0（> 200 通过），但门槛本身是「2 个百分点」，
    与 docstring 的「偏差极大」不符；本测试把「判据 = 3.0 个百分点」钉住：
    3.5pp 且 ibi=2.5 命中，2.5pp 且 ibi=2.5 不命中。
    """
    engine = _engine()
    hit = engine.evaluate_deviation_tiers([{'score': '3-0', 'theory': 4.0, 'market': 8.0}])
    assert [row['tier'] for row in hit] == ['TIER_1_KILL'], hit
    assert hit[0]['deviation'] == pytest.approx(4.0)
    assert hit[0]['ibi'] == pytest.approx(2.0)

    # 同 ibi、差 2.5 个百分点：低于 TIER1_MIN_DEV_PP=3.0，不得进必杀层。
    miss = engine.evaluate_deviation_tiers([{'score': '3-0', 'theory': 4.0, 'market': 6.5}])
    assert [row['tier'] for row in miss] == [], miss


def test_tier_1_thresholds_are_named_constants_in_percentage_points() -> None:
    """阈值必须是百分点口径的命名常量，且 100pp 的上限下可被真实数据达到。"""
    assert app.CoreQuantEngine.TIER1_MIN_DEV_PP == pytest.approx(3.0)
    assert app.CoreQuantEngine.TIER1_MIN_IBI == pytest.approx(2.0)
    assert app.CoreQuantEngine.TIER1_MAX_IBI == pytest.approx(6.58)
    assert app.CoreQuantEngine.TIER2_MAX_IBI == pytest.approx(1.0)
    # 百分点差的理论上限是 100，旧判据 200.0 在此刻度下恒假——这正是「修前恒空」。
    assert app.CoreQuantEngine.TIER1_MIN_DEV_PP < 100.0


def test_tier_1_needs_the_ibi_band() -> None:
    """偏差够大但 IBI 不在 2.0-6.58 区间时不得进必杀层。"""
    engine = _engine()
    # ibi=1.2（市场只涨 20%）→ 低于 TIER1_MIN_IBI，不能进必杀层；
    # 但仍是 market>theory，也不该落防御层。
    low_ibi = engine.evaluate_deviation_tiers([{'score': '2-0', 'theory': 20.0, 'market': 24.0}])
    assert [row['tier'] for row in low_ibi] == [], low_ibi
    # ibi=4.5 且差 21 个百分点 → 命中（区间内）。
    inside = engine.evaluate_deviation_tiers([{'score': '2-0', 'theory': 6.0, 'market': 27.0}])
    assert [row['tier'] for row in inside] == ['TIER_1_KILL'], inside
    # ibi=7.0 → 超出 TIER1_MAX_IBI 也被 IBI 硬阀剔除。
    outside = engine.evaluate_deviation_tiers([{'score': '2-0', 'theory': 4.0, 'market': 28.0}])
    assert outside == [], outside


# ---------------------------------------------------------------------------
# 4. TIER_2：判据双写保留、权重与旧公式同值
# ---------------------------------------------------------------------------
def test_tier_2_weight_matches_the_old_formula() -> None:
    """`1/(ibi+0.1)` 一个字没改：ibi=0.556 → 1.5254（与修前读数逐位一致）。"""
    rows = _engine().evaluate_deviation_tiers([
        {'score': '0-0', 'theory': 9.0, 'market': 5.0},
    ])
    assert rows[0]['tier'] == 'TIER_2_DEFENSE'
    assert rows[0]['score_weight'] == pytest.approx(round(1.0 / (5.0 / 9.0 + 0.1), 4))
    assert rows[0]['score_weight'] == pytest.approx(1.5254, abs=1e-4)


def test_tier_2_criterion_keeps_both_conditions_written_out() -> None:
    """`deviation < 0` 与 `ibi < 1.0` 在 theory>0 时等价，但**两个都留着**。

    这是用户给定的判据原文（模块 docstring：「替代旧版人工阈值树」）。合并成一条
    会让判据与文档不再逐字一致，所以本测试钉「两处都在源码里」，而不是钉结果。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def evaluate_deviation_tiers')
    body = source[start:start + 4000]
    assert 'deviation < 0.0' in body, 'TIER_2 的 deviation<0 条件被删了'
    assert 'ibi < CoreQuantEngine.TIER2_MAX_IBI' in body, 'TIER_2 的 ibi<1.0 条件被删了'
    assert '等价' in body, 'TIER_2 的双写冗余必须在注释里写明'


def test_tier_2_never_reaches_above_the_ibi_cap() -> None:
    """IBI > 6.58 硬阀仍然优先于所有分级。"""
    rows = _engine().evaluate_deviation_tiers([
        {'score': '5-0', 'theory': 1.0, 'market': 6.58},
        {'score': '5-1', 'theory': 1.0, 'market': 6.59},
    ])
    assert [row['option'] for row in rows] == ['5-0'], rows


# ---------------------------------------------------------------------------
# 5. 回归：真实 15 池形状下 route 不再恒定
# ---------------------------------------------------------------------------
def _route_of(pool: list[dict], ranked: list[tuple[str, dict]]) -> str:
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        result = app.run_ventropy_pipeline(ranked, pool, '英超', {})
    assert result is not None, 'ventropy returned None on a valid pool'
    return str(result['route'])


def _gap_ladder_pool(gap_pp: float, ibi: float = 2.5) -> list[dict]:
    """一场 15 池：一条正偏差项（gap 与 ibi 可控），其余是市场低于理论的行。

    `market = theory * ibi` 且 `market - theory = gap_pp` ⇒ `theory = gap_pp/(ibi-1)`。
    """
    theory_hot = gap_pp / (ibi - 1.0)
    pool = [{'score': '2-0', 'theory': theory_hot, 'market': theory_hot * ibi}]
    for index, score in enumerate(('1-0', '1-1', '0-0', '0-1', '2-1', '3-0')):
        theory = 6.0 - index * 0.5
        pool.append({'score': score, 'theory': theory, 'market': theory * 0.9})
    return pool


def test_tier_1_threshold_is_not_secretly_two_percentage_points() -> None:
    """5 场 gap 阶梯（1.0 / 2.0 / 2.5 / 3.5 / 4.0 个百分点，IBI 恒 2.5）。

    修前：`deviation` 被乘 100，`deviation > 200` 等价于「差 > 2 个百分点」，
    于是 2.5pp 那场就进必杀层——判据被静默放宽 100 倍。修后只有 > 3.0pp 命中。

    这条同时钉住「route 不是恒定字符串」：阶梯两端分别是防御层与必杀层。
    """
    routes = {}
    for gap_pp in (1.0, 2.0, 2.5, 3.5, 4.0):
        pool = _gap_ladder_pool(gap_pp)
        ranked = [(row['score'], {'prob': row['theory'] / 100.0}) for row in pool]
        routes[gap_pp] = _route_of(pool, ranked)

    assert len(set(routes.values())) >= 2, f'route 仍是恒定字符串: {routes}'
    for gap_pp in (1.0, 2.0, 2.5):
        assert not routes[gap_pp].startswith('TIER_1_KILL'), (
            f'{gap_pp}pp 的正偏差不该进必杀层（阈值是 3.0pp）: {routes}'
        )
    for gap_pp in (3.5, 4.0):
        assert routes[gap_pp].startswith('TIER_1_KILL'), (
            f'{gap_pp}pp 的正偏差应当进必杀层: {routes}'
        )


def test_route_does_not_collapse_to_defence_on_a_markets_agree_pool() -> None:
    """市场与模型基本一致的场次**应当**留在防御层——不是所有场次都该进必杀层。

    这条与上一条成对：上一条证明 TIER_1 可达，这条证明可达性不是靠把阈值调到
    任何场次都命中。竞彩 28 项真实报价配 λ=1.95/1.70（该表反解出来的 λ）时，
    最大正 gap 只有 +1.01 个百分点，低于 TIER1_MIN_DEV_PP=3.0。
    """
    market_pct = _real_jc_pct()
    pool = _real_pool(1.95, 1.70, market_pct)
    gaps = [row['market'] - row['theory'] for row in pool]
    assert max(gaps) < app.CoreQuantEngine.TIER1_MIN_DEV_PP, (
        f'这份报价的最大正 gap {max(gaps):.2f}pp 已越过阈值，本测试前提不成立'
    )
    prob_dict = app.calc_poisson_prob(1.95, 1.70, max_goals=8)
    route = _route_of(pool, app.build_probability_rankings(prob_dict))
    assert route.startswith('TIER_2_DEFENSE'), route


def test_fixed_engine_produces_tier_1_on_a_real_pool() -> None:
    """至少一场真实池形状能产出 TIER_1（不是靠人造输入）。"""
    market_pct = _real_market_pct()
    pool = _real_pool(2.5057, 1.1663, market_pct)
    rows = _engine().evaluate_deviation_tiers(pool)
    tier_1 = [row for row in rows if row['tier'] == 'TIER_1_KILL']
    assert tier_1, [row['tier'] for row in rows]
    assert tier_1[0]['deviation'] == pytest.approx(6.68, abs=0.01), tier_1[0]
    assert 2.0 <= tier_1[0]['ibi'] <= 6.58, tier_1[0]


def test_tier_2_pick_keeps_the_old_score_weight_ordering() -> None:
    """TIER_2 内部的排序口径没变：`1/(ibi+0.1)` 仍随 ibi 单调下降。"""
    rows = _engine().evaluate_deviation_tiers([
        {'score': '0-0', 'theory': 9.0, 'market': 5.0},   # ibi 0.556
        {'score': '1-0', 'theory': 9.0, 'market': 8.0},   # ibi 0.889
    ])
    weights = [row['score_weight'] for row in rows]
    assert weights == sorted(weights, reverse=True), rows
    assert all(math.isfinite(w) for w in weights)
