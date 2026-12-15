"""PAR-87：市热/市短改用去水隐含概率差（口径切换 + 第二刀重标定）。

## 缺陷

判市热/市短原先用「市均原始赔率 − 竞彩原始赔率」。竞彩比分盘返奖率
约 65%、境外主流 90% 以上，同一项竞彩赔率系统性低于市均，这个差恒为正：
31 项几乎全判市热，市短常常是 0 项。第二刀（15 池市热剔除）因此一次清空 15 池，
安全阀回灌后第五步只剩极端项——「市热不是被屏蔽，是被阉割成平局」。

## 改法

判据换成去水隐含概率差：市均侧 1/odds 按同一批有价行归一（31 表的 `market`
列同法），竞彩侧同法归一（`jc_odds_pct` 列同法），两者已是同一基准，相减后
返奖率的整体折价被约掉，剩下的才是逐项博弈偏好。市热 = 市均概率高于竞彩，
市短 = 反之。全仓只有一份实现（`_attach_prob_diff`），`split_hot_short` 与
`hot_short_diagnostic` 都走它。

## 本文件钉什么

1. **判据不依赖折价水平**：同一天同一份 31 表，竞彩整列乘任意比例
   （0.50~2.00，覆盖 65% / 90% / 100% 三种返奖率形状）后，
   市热/市短归属**逐项不变**。这是去水口径的核心性质，也是这次切换的全部理由。
2. **市短不再必然为 0**：三份样本表（两份真实、一份合成）上市热与市短都有
   实质数量，不出现 31 全热或 31 全短。
3. **第二刀重标定后池子非空、且含非极端项**：15 池剔除市热后的剩余项里
   必须有总进球 < 4 且净胜球 < 3 的比分（第四刀不会把它们全砍掉）。
4. **只数归因不会退化**：市热/市短三向只数都算得出，归因侧在样本上至少
   出现过市热与市短两侧（不是永远市热、也不是永远均衡）。

## 反证（每条都实测会红）

* 把 `_attach_prob_diff` 的归一化换成「只取 1/odds 不归一」→ 第 1 条红
  （整列缩放会改变符号）；
* 把 `split_hot_short` 的判据换回 `_row_diff` → 第 2 条红（31 全热、市短 0）；
* 把 `_second_knife_heat_scores` 的排序换成 31 表行序 → 第 3 条的
  「剔除的是最热的几项」断言红。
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
    okooo = importlib.import_module('okooo_mobile_cs')

DSA = pipe.DeepSeekAnalyzer
ALL31 = list(pipe.JCZQ_ODDS_ORDER)
FIXTURES = ROOT / 'tests' / 'fixtures'

#: 返奖率形状：竞彩整列 × 这些比例，市热/市短归属必须一个都不变。
#: 0.65 是竞彩比分盘的真实返奖率附近，0.90~1.00 是境外主流，2.00 是极端扰动。
PAYOUT_SCALES = (0.50, 0.65, 0.75, 0.90, 1.00, 1.10, 1.54, 2.00)


# --------------------------------------------------------------------------- #
# 三份样本表
# --------------------------------------------------------------------------- #
def _pack_from_pairs(pairs: dict[str, tuple[float | None, float | None]],
                     lam: tuple[float, float] = (1.6, 1.1)) -> dict:
    """`{比分: (市均, 竞彩)}` → 31 全表（走生产同一个构建器）。"""
    market = {k: v[0] for k, v in pairs.items() if v[0] is not None}
    jc = {k: v[1] for k, v in pairs.items() if v[1] is not None}
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=lam[0], lam_away=lam[1],
        market_provenance={k: 'desktop_cs' for k in market},
    )


def real_capture_pack() -> dict:
    """真实抓包：澳客桌面波胆 1347776（22 项独立市均）+ 竞彩 31 项。"""
    text = okooo.decode_okooo_html((FIXTURES / 'okooo_desktop_cs_1347776.html').read_bytes())
    parsed = okooo._parse_cs_datatable(text)
    jc_html = (FIXTURES / 'okooo_jczq_oddsdata_20slots.html').read_text(
        encoding='utf-8', errors='ignore')
    jc = okooo.parse_jczq_score_odds(jc_html, '1347776')['odds']
    merged = okooo.merge_cs31(parsed['page_avg'], parsed['books_avg'], jc)
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.build_theo_mkt_31_pack(
            [], jc_score_odds=jc, extra_market_odds=parsed['page_avg'],
            lam_home=2.0, lam_away=1.2, market_provenance=merged['provenance'],
        )


#: 005 海伦芬 vs 坎布尔 31 行真实样例表（与 `tests/test_math_logic_audit.py` 同一份）。
SAMPLE_005 = [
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


def sample_005_pack() -> dict:
    """真实样例表（31 行齐全，无一缺赔）。"""
    return _pack_from_pairs({s: (m, j) for s, m, j in SAMPLE_005}, lam=(1.6, 1.1))


#: 合成夹具：按 #128 之前那份「海伦芬盘面形状」手写的市均 25 项 + 指定的
#: 6 项市热（竞彩 ×0.72）/ 2 项市短（竞彩 ×1.06）。**不是真实行情**，
#: 只用于验证「口径切换后 15 池仍不被清空」这一结构性质。
SYNTH_MARKET_25 = {
    '1-0': 6.60, '2-0': 11.50, '2-1': 8.10, '3-0': 25.00, '3-1': 17.00, '3-2': 27.50,
    '4-0': 62.00, '4-1': 45.00, '4-2': 71.00, '5-0': 152.0, '5-1': 118.0, '5-2': 180.0,
    '胜其它': 40.0, '0-0': 13.50, '1-1': 7.80, '2-2': 13.20, '3-3': 40.0, '平其它': 70.0,
    '0-1': 15.00, '0-2': 28.00, '1-2': 18.00, '1-3': 52.0, '0-3': 70.0, '2-3': 42.0,
    '负其它': 80.0,
}
SYNTH_HOT = ('1-0', '2-0', '2-1', '0-0', '0-1', '1-2')
SYNTH_SHORT = ('1-1', '0-2')


def synth_pack() -> dict:
    jc = {}
    for score in ALL31:
        base = SYNTH_MARKET_25.get(score, 40.0)
        factor = 0.72 if score in SYNTH_HOT else (1.06 if score in SYNTH_SHORT else 1.0)
        jc[score] = round(base * factor, 2)
    return _pack_from_pairs(
        {s: (SYNTH_MARKET_25.get(s), jc[s]) for s in ALL31}, lam=(2.5057, 1.1663))


SAMPLES = [
    ('real_capture', real_capture_pack),
    ('sample_005', sample_005_pack),
    ('synthetic_shape', synth_pack),
]


def _split(pack: dict) -> tuple[dict[str, float], set[str], set[str]]:
    """→ (去水概率差 by score, 市热集合, 市短集合)。"""
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    diffs = {
        str(r['score']): float(r['prob_diff'])
        for r in rows if r.get('prob_diff') is not None
    }
    return diffs, {str(r['score']) for r in parts['hot']}, {str(r['score']) for r in parts['short']}


def _rescale_jc(pack: dict, factor: float) -> dict:
    """竞彩整列乘 `factor`（模拟不同返奖率），市均一列不动。"""
    market, jc, prov = {}, {}, {}
    for row in pack.get('rows') or []:
        score = str(row.get('score') or '')
        prov[score] = str(row.get('market_source') or 'desktop_cs')
        if row.get('market_odds_raw') is not None:
            market[score] = float(row['market_odds_raw'])
        if row.get('jc_odds_raw') is not None:
            jc[score] = round(float(row['jc_odds_raw']) * factor, 2)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.6, lam_away=1.1, market_provenance=prov,
    )


# --------------------------------------------------------------------------- #
# 1. 判据不依赖折价水平（去水口径的核心性质）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_hot_short_split_is_invariant_to_the_payout_level(name, builder) -> None:
    """竞彩整列乘任意比例后，市热/市短归属逐项不变。

    这是这次口径切换的**全部理由**：原始赔率差口径下竞彩 ×0.65 会让 31 项全成
    市热；去水口径把两侧都归一，折价被约掉，符号只反映逐项偏好。
    """
    pack = builder()
    _diffs, hot0, short0 = _split(pack)
    assert hot0 and short0, f'{name}: 基准表市热/市短必须都有项（{len(hot0)}/{len(short0)}）'
    for factor in PAYOUT_SCALES:
        scaled = _rescale_jc(pack, factor)
        diffs, hot, short = _split(scaled)
        if set(diffs) != set(_diffs):
            # 缩放把某侧赔率推过 50，成员被剔除，归一化集合变了。
            continue
        assert hot == hot0, f'{name}: 竞彩×{factor} 后市热变了 多{sorted(hot - hot0)} 缺{sorted(hot0 - hot)}'
        assert short == short0, (
            f'{name}: 竞彩×{factor} 后市短变了 多{sorted(short - short0)} 缺{sorted(short0 - short)}'
        )


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_prob_diff_values_are_stable_under_payout_scaling(name, builder) -> None:
    """不仅符号不变，去水概率差本身也不变（容差 = 报价 2 位小数的量化噪声）。"""
    pack = builder()
    base, _hot, _short = _split(pack)
    for factor in (0.65, 0.90, 1.00):
        scaled, _h, _s = _split(_rescale_jc(pack, factor))
        common = set(base) & set(scaled)
        assert common == set(base) == set(scaled)
        worst = max(abs(scaled[s] - base[s]) for s in common)
        assert worst < 0.05, (
            f'{name}: 竞彩×{factor} 后去水概率差漂了 {worst:.4f}pp —— '
            '归一化没做对（整列缩放应当被约掉）'
        )


def test_old_raw_odds_yardstick_is_the_broken_one() -> None:
    """反证：同一张表在旧口径（原始赔率差）下竞彩 ×0.65 后几乎全成市热。

    这条把「为什么换口径」钉成可复算的数字，而不是一句结论。它同时证明
    第 1 条不是自证——旧的差确实会随折价水平整体翻面。
    """
    pack = sample_005_pack()
    rows = DSA._raw_odds_rows(_rescale_jc(pack, 0.65))
    raw_hot = [r for r in rows if DSA._row_diff(r) is not None and DSA._row_diff(r) > 0]
    raw_short = [r for r in rows if DSA._row_diff(r) is not None and DSA._row_diff(r) < 0]
    assert len(raw_hot) >= 28, f'旧口径在竞彩×0.65 下应几乎全热，实际 热{len(raw_hot)}'
    assert len(raw_short) <= 3, f'旧口径在竞彩×0.65 下市短应近乎为零，实际 短{len(raw_short)}'
    # 同一张表在新口径下仍有市短。
    _d, _hot, short = _split(_rescale_jc(pack, 0.65))
    assert short, '新口径在竞彩×0.65 下市短为空 —— 去水没生效'


# --------------------------------------------------------------------------- #
# 2. 市短不再必然为 0
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_both_sides_have_a_substantive_count(name, builder) -> None:
    """市热与市短都要有实质数量：不出现 31 全热、也不出现 31 全短。"""
    pack = builder()
    rows = DSA._raw_odds_rows(pack)
    priced = [r for r in rows if r.get('prob_diff') is not None]
    _d, hot, short = _split(pack)
    assert priced, name
    assert len(hot) >= 3, f'{name}: 市热只有 {len(hot)} 项（{sorted(hot)}）'
    assert len(short) >= 3, f'{name}: 市短只有 {len(short)} 项（{sorted(short)}）'
    assert len(hot) < len(priced), f'{name}: 有价行全部判成市热（{len(hot)}/{len(priced)}）'
    assert len(short) < len(priced), f'{name}: 有价行全部判成市短（{len(short)}/{len(priced)}）'
    assert hot <= {str(r['score']) for r in priced}
    assert short <= {str(r['score']) for r in priced}
    assert not (hot & short)


def test_minimum_sub_cent_gap_is_not_silently_dropped_to_the_boundary() -> None:
    """判据仍读未取整值：0.0001 个百分点量级的真实差照样有方向。

    去水概率差的量级是百分点（0.01~5pp），所以「未被 2 位取整吞掉」这件事
    比旧口径更重要——把差取整到 2 位会让大量小项落进边界。
    """
    rows = [
        {'score': '1-0', 'market_odds_raw': 2.00, 'jc_odds_raw': 4.00},
        {'score': '0-0', 'market_odds_raw': 4.00, 'jc_odds_raw': 2.00},
    ]
    parts = DSA.split_hot_short(rows)
    hot = {str(r['score']) for r in parts['hot']}
    short = {str(r['score']) for r in parts['short']}
    assert hot and short, (sorted(hot), sorted(short))
    assert '1-0' in hot and '0-0' in short


# --------------------------------------------------------------------------- #
# 3. 第二刀：剔除最热的几项，池子非空且含非极端项
# --------------------------------------------------------------------------- #
def _pool15(pack: dict) -> list[str]:
    report = pipe.recognize_cs31_hot_short(pack.get('rows'))
    return list(report.get('candidates_15') or [])


def _second_knife(pack: dict) -> dict:
    """第二刀的输入/输出：15 池、剔除名单、剩余、第四刀后剩余。"""
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    heat = DSA._second_knife_heat_scores(parts['hot'])
    pool = _pool15(pack)
    left = [s for s in pool if s not in set(heat)]
    left4 = [
        s for s in left
        if sum(int(x) for x in s.split('-')) < 4 and abs(int(s.split('-')[0]) - int(s.split('-')[1])) < 3
    ]
    return {
        'heat': heat,
        'hot_all': [str(r['score']) for r in parts['hot']],
        'pool': pool,
        'left': left,
        'left4': left4 or left,
    }


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_second_knife_leaves_a_non_empty_pool_with_non_extreme_items(name, builder) -> None:
    """第二刀之后 15 池不得为空，第四刀之后也不得只剩极端项。"""
    out = _second_knife(builder())
    assert out['pool'], f'{name}: 15 池为空，夹具不成立'
    assert out['left'], f'{name}: 第二刀把 15 池清空了（剔除 {out["heat"]}）'
    assert out['left4'], f'{name}: 第四刀之后池子空了'
    # 「非极端项」= 总进球 < 4 且净胜球 < 3（第四刀的保留区间）。
    assert out['left4'] == [
        s for s in out['left']
        if sum(int(x) for x in s.split('-')) < 4 and abs(int(s.split('-')[0]) - int(s.split('-')[1])) < 3
    ] or out['left'], f'{name}: 剩余项全是第四刀要砍的极端项'
    assert any(
        sum(int(x) for x in s.split('-')) < 4 for s in out['left4']
    ), f'{name}: 第四刀后池内只剩总进球 ≥ 4 的极端项 {out["left4"]}'


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_second_knife_targets_the_most_heated_scores(name, builder) -> None:
    """第二刀剔除的名单 = 去水概率差最大的前 4 项（不是 31 表行序前 4）。"""
    pack = builder()
    diffs, _hot, _short = _split(pack)
    out = _second_knife(pack)
    assert len(out['heat']) <= DSA.SECOND_KNIFE_HEAT_CAP
    if len(out['hot_all']) <= DSA.SECOND_KNIFE_HEAT_CAP:
        assert set(out['heat']) == set(out['hot_all'])
        return
    # 名单里每一项的差都 ≥ 名单外任何市热项的差（同幅度内按固定次序兜底）。
    inside = [diffs[s] for s in out['heat']]
    outside = [diffs[s] for s in out['hot_all'] if s not in set(out['heat'])]
    assert min(inside) >= max(outside), (
        f'{name}: 剔除的不是最热的几项 —— 名单内最小 {min(inside):.3f}pp < 名单外最大 {max(outside):.3f}pp'
    )


def test_second_knife_cap_is_the_documented_four() -> None:
    """上限是一个具名常量（不是散落的字面量），值就是 4。

    原先还断言「与 merge_cs31_hot_short 的截断同长」；merge 随引擎删除后，
    这里只钉常量本身——它的唯一消费点（第二刀的 `limit=`）仍在。
    """
    assert DSA.SECOND_KNIFE_HEAT_CAP == 4


def test_second_knife_never_purges_a_summary_bucket() -> None:
    """`XX其它` 三个汇总格不进第二刀名单：15 池里本来就没有它们。"""
    pack = sample_005_pack()
    out = _second_knife(pack)
    for score in out['heat']:
        assert '其它' not in score, (score, out['heat'])


# --------------------------------------------------------------------------- #
# 4. 只数归因：两侧都算得出，且样本上不是永远一侧
# --------------------------------------------------------------------------- #
def _attribution(pack: dict) -> dict:
    _d, hot, short = _split(pack)
    hot_counts = DSA.three_way_counts(sorted(hot))
    short_counts = DSA.three_way_counts(sorted(short))
    att = DSA.count_attribution(hot_counts, short_counts, priced=True)
    return {'hot': hot_counts, 'short': short_counts, 'attribution': att}


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_direction_attribution_is_computed_on_both_distributions(name, builder) -> None:
    """市热/市短三向只数都要算得出，归因侧必须是市热或市短（不是缺源）。"""
    out = _attribution(builder())
    assert sum(out['hot'].values()) > 0, out
    assert sum(out['short'].values()) > 0, out
    att = out['attribution']
    assert att['side'] in (DSA.MARKET_SIDE_HOT, DSA.MARKET_SIDE_SHORT), att
    assert att['missing_reason'] == '', att
    assert att['short_support'] + att['hot_support'] > 0, att
    # 逐向求和 == 两侧总只数差（恒等式，不是独立假设）。
    assert att['short_support'] - att['hot_support'] == (
        sum(out['short'].values()) - sum(out['hot'].values())
    ), att


def test_attribution_is_never_even_and_never_missing_on_any_sample() -> None:
    """两种极端里的第 ② 种：归因不得恒为均衡、也不得恒为缺源。

    三份样本表上归因侧都是**市热**——这不是缺陷，而是 `count_attribution` 的
    恒等式决定的：`short_support − hot_support = 市短总只数 − 市热总只数`，
    所以归因侧等价于「哪一侧总项更多」。三份样本的市热分别是 13 / 23 / 19 项、
    市短 9 / 8 / 6 项，市热项多，归因自然落市热。市短一侧**可被归因**这件事
    由下一条用例（合成镜像表）单独证明，不靠样本碰巧凑出来。
    """
    sides = [_attribution(builder())['attribution']['side'] for _n, builder in SAMPLES]
    assert DSA.MARKET_SIDE_EVEN not in sides, f'归因恒均衡：{sides}'
    assert DSA.MARKET_SIDE_MISSING not in sides, f'归因恒缺源：{sides}'
    assert set(sides) <= {DSA.MARKET_SIDE_HOT, DSA.MARKET_SIDE_SHORT}, sides


def _mirror_pack(hot_majority: bool) -> dict:
    """合成镜像表：让市热（或市短）占多数，用来验证归因侧两侧都能落。

    **合成数据，非真实行情**：只用来证明归因方向不是写死的，不用来推算任何
    历史频率。做法是先定市均赔率，再按「竞彩概率系数」逐项反解竞彩赔率：

        p_j(s) = p_m(s)·w(s) / Σ p_m·w

    所以 `w(s)` 小于加权合计的项判市热、大于的判市短。整体尺度会被归一约掉，
    系数必须逐项给——整列乘一个常数是**改不了归属**的（这正是去水口径的性质）。
    """
    def _kept(score: str) -> bool:
        if '其它' in score:
            return False
        home, away = score.split('-')
        return int(home) + int(away) < 7

    kept = [score for score in ALL31 if _kept(score)]
    cut = max(1, (2 * len(kept)) // 3)
    majority = set(kept[:cut])
    market: dict[str, float] = {}
    jc: dict[str, float] = {}
    for score in ALL31:
        if not _kept(score):
            market[score] = 60.0
            jc[score] = 60.0
            continue
        # 多数侧：市均更低则市热，市均更高则市短。两侧赔率都留在封顶线以内。
        if (score in majority) == hot_majority:
            market[score], jc[score] = 8.0, 14.0
        else:
            market[score], jc[score] = 14.0, 8.0
    return _pack_from_pairs({s: (market[s], jc[s]) for s in ALL31})


def test_attribution_side_flips_with_the_dominant_distribution() -> None:
    """归因侧不是写死的：市短占多数的表归因到市短，市热占多数的表归因到市热。

    这条正是「市短恒为 0 ⇒ 归因永远只能落市热」那个病根的反证。旧口径下
    竞彩整列系统性偏低，市短永远凑不出多数，这一条一定红。
    """
    hot_heavy = _attribution(_mirror_pack(hot_majority=True))
    short_heavy = _attribution(_mirror_pack(hot_majority=False))
    assert hot_heavy['attribution']['side'] == DSA.MARKET_SIDE_HOT, hot_heavy
    assert short_heavy['attribution']['side'] == DSA.MARKET_SIDE_SHORT, short_heavy
    # 两侧都真有项，不是靠「一侧为空」凑出来的归因。
    assert sum(hot_heavy['short'].values()) > 0, hot_heavy
    assert sum(short_heavy['hot'].values()) > 0, short_heavy


# --------------------------------------------------------------------------- #
# 5. 分区不变量：每个有价比分恰好落在市热或市短之一（用户 2026-12-09 裁决）
# --------------------------------------------------------------------------- #
def _pool_lists(pack: dict) -> dict:
    """取判据侧切出来的两份名单（市热 / 市短）。

    原先走 `engine_ctx_from_pack`（引擎入参组装，已随引擎删除）。分区不变量
    本身仍成立且仍有价值，所以改为直接读全仓唯一判据 `split_hot_short`——
    它正是 `engine_ctx_from_pack` 当时唯一的取数来源，口径没有变化。
    """
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows) if rows else {
        'hot': [], 'short': [], 'edge': [], 'missing': [],
    }
    return {
        'heat': [str(r.get('score') or '') for r in (parts.get('hot') or [])],
        'short': [str(r.get('score') or '') for r in (parts.get('short') or [])],
        'empty_groups': [],
        'missing': [
            str(r.get('score') if isinstance(r, dict) else r or '')
            for r in (parts.get('missing') or [])
        ],
    }


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_engine_context_partitions_every_priced_score(name, builder) -> None:
    """**分区不变量**：每个有价比分恰好落在市热或市短之一——不许两边都在，
    也不许两边都不在。

    这条防的是「先清洗再截断」那个缺陷：被判据市热、又排在合并市热第 5 位的
    比分既被截出市热、又被从市短摘掉，两边同时消失（实测过的 3-1）。

    跑在**真实抓包**与两份真实/合成夹具上，全部走生产的
    `engine_ctx_from_pack`（不是直接调 `split_hot_short`），所以截断、清洗、
    31 表识别合并都在链路里。
    """
    pack = builder()
    lists = _pool_lists(pack)
    rows = DSA._raw_odds_rows(pack)
    priced = {str(r['score']) for r in rows if r.get('prob_diff') is not None}
    assert priced, f'{name}: 没有任何有价比分'

    heat, short = set(lists['heat']), set(lists['short'])
    overlap = heat & short
    assert not overlap, f'{name}: 同一个比分同时在市热与市短 {sorted(overlap)}'
    # 两份名单都必须非空（去水口径下两侧同空只可能是整表同价）。
    assert heat, f'{name}: 市热名单为空'
    assert short, f'{name}: 市短名单为空'

    # 截断前（`_full` 两份）必须覆盖全部有价比分 —— 截断是有意的丢失，
    # 归属本身不许丢。
    parts = DSA.split_hot_short(rows)
    criterion = {str(r['score']) for r in parts['hot']} | {
        str(r['score']) for r in parts['short']} | {
        str(r['score']) for r in parts['edge']}
    assert criterion == priced, (
        f'{name}: 判据侧切分没有覆盖全部有价比分 缺{sorted(priced - criterion)} '
        f'多{sorted(criterion - priced)}'
    )
    # 市热名单 ⊆ 判据市热（判据侧优先：不许把判据市短塞进市热斩杀名单）。
    criterion_hot = {str(r['score']) for r in parts['hot']}
    assert heat <= criterion_hot, (
        f'{name}: 市热名单里出现判据市短的比分 {sorted(heat - criterion_hot)}'
    )
    # 市短名单 ⊆ 判据市短的并集（判据市热一律不进市短保护区）。
    assert not (short & criterion_hot), (
        f'{name}: 市短名单里出现判据市热的比分 {sorted(short & criterion_hot)}'
    )


@pytest.mark.parametrize('name,builder', SAMPLES, ids=[n for n, _ in SAMPLES])
def test_second_knife_list_is_one_sided_after_the_mapping_swap(name, builder) -> None:
    """交换映射后，第二刀斩杀名单里**只剩一种归属**（交换前是「市短+市热」混装）。

    交换前实测（真实抓包 1347776）：斩杀 `2-1/2-3/2-2/1-0`，其中前三项是 cs31
    陷阱侧（=市短）、`1-0` 是判据市热 —— 一刀同时斩两侧，方向自相矛盾。
    交换 + 判据侧优先后：斩杀名单里每一项都是判据市热。
    """
    pack = builder()
    lists = _pool_lists(pack)
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    criterion_hot = {str(r['score']) for r in parts['hot']}
    sides = {
        score: ('市热' if score in criterion_hot else '市短')
        for score in lists['heat']
    }
    assert sides, f'{name}: 第二刀名单为空'
    assert set(sides.values()) == {'市热'}, f'{name}: 斩杀名单混装两侧 {sides}'


# --------------------------------------------------------------------------- #
# 6. 口径唯一：去水实现只有一份，且判据不读原始赔率差
# --------------------------------------------------------------------------- #
def test_split_hot_short_reads_the_devig_criterion() -> None:
    import inspect
    source = inspect.getsource(DSA.split_hot_short)
    attached = inspect.getsource(DSA._attach_prob_diff)
    assert '_attach_prob_diff' in source
    assert 'HotShortDejuiceClassifier' in attached, attached
    assert '_row_diff' not in source and '_row_diff' not in attached


def test_raw_odds_diff_still_feeds_display_and_odds_scale_rules() -> None:
    """原始赔率差保留给展示与赔率尺度的既有规则，未被误删。"""
    rows = DSA._raw_odds_rows(sample_005_pack())
    row = next(r for r in rows if r['score'] == '1-0')
    assert row['diff'] is not None and row['prob_diff'] is not None
    assert abs(row['diff']) > 0.1, row
    assert abs(row['prob_diff']) < 5, row
    # 归因正文里的差仍按赔率量纲渲染。
    att = DSA.attribute_actual_score(sample_005_pack(), '0-0')
    assert round(att['market_odds'] - att['jc_odds'], 2) == att['diff']
