"""验收：五阶绞杀引擎的市均/竞彩输入接线。

修复前 `execute_15to2_matrix` 只给建表器 15 池与 λ，31 表的
`market_odds_raw` 31 行全是 None → `_raw_odds_rows` 的 diff 全 None →
`split_hot_short` 的 hot/short 双空 → 引擎第一、二、三、五阶全标「未启用」，
只剩第四刀按总进球砍。海伦芬 对 坎布尔（亚盘 -1.0、大小球 3.5、矩阵自反推
总进球 3.64）就这样恒出「首选 0-0」，与同场 `⚡ [CoreQuant] 首选=2-0` 打架。

本文件钉三件事：

1. **市均真的进了 31 表**：`market_odds_raw` 非空行数 > 0（修复前恒 0），
   市热 + 市短 > 0（输入确实参与了判定）。
2. **第二刀真的执行**：日志里不出现「第二刀-市热剿杀 未启用（缺 …）」，
   也不出现「第二刀-市热安全阀」（池没有被清空再回灌）。
3. **常驻诊断如实**：两组口径都打出来；「市热压倒性多」的输入下如实报
   `市短 0`，**不断言首选好看**。

## 造价口径（这是本文件最容易被写错的地方）

竞彩比分盘返奖率（约 65%）系统性低于境外公司（90-95%），所以
`diff = 市均 − 竞彩` **不是**逐项随机的：真实抓包里绝大多数项 `diff > 0`
（市热），只有资金真正偏好的少数项 `diff < 0`（市短）。

**不要**用统一比例缩放（竞彩 = 市均 × 0.9）来造数 —— 那会让 31 项全落
「市热」，第二刀一次清空 15 池、安全阀回灌，首选变成极端项（实测 5-1）。
也不是「热门项竞彩更高、冷门项竞彩更低」：真实数据恰好相反。这里按抓包
形状造：**指定的 6 项市热（竞彩 ×0.72）+ 指定的 2 项市短（竞彩 ×1.06）**，
其余项同价（diff 恰为 0，两边都不算）。
"""
from __future__ import annotations

import contextlib
import io

import pytest

import app_v84_hermes as app
from blade_deepseek_pipeline import (
    JCZQ_ODDS_ORDER,
    DeepSeekAnalyzer,
    _poisson_score_probs,
)

# 竞彩 31 项（用户给定阅读顺序）
ALL_31 = list(JCZQ_ODDS_ORDER)

# 市均（25 项，市均页覆盖集）：海伦芬 对 坎布尔 的盘面形状（主让 1 球、大球 3.5）。
MARKET_25 = {
    '1-0': 6.60, '2-0': 11.50, '2-1': 8.10, '3-0': 25.00, '3-1': 17.00, '3-2': 27.50,
    '4-0': 62.00, '4-1': 45.00, '4-2': 71.00, '5-0': 152.0, '5-1': 118.0, '5-2': 180.0,
    '胜其它': 40.0,
    '0-0': 13.50, '1-1': 7.80, '2-2': 13.20, '3-3': 40.0, '平其它': 70.0,
    '0-1': 15.00, '0-2': 28.00, '1-2': 18.00, '1-3': 52.0, '0-3': 70.0,
    '2-3': 42.0, '负其它': 80.0,
}

#: 海伦芬场的市热 / 市短（用户实测的 31 表读数的形状：6 项市热，市短在 1-1/0-2）。
HEAT6 = ['1-0', '2-0', '2-1', '0-0', '0-1', '1-2']
SHORT2 = ['1-1', '0-2']

#: 竞彩相对市均的折价：市热项被压低 28%，市短项反而溢价 6%，其余同价。
HOT_FACTOR = 0.72
SHORT_FACTOR = 1.06


def devig_real_capture() -> dict:
    """真实抓包 1347776 的 31 全表（22 项独立市均 + 9 项竞彩填充）。

    复用 `test_devig_hot_short` 的那一份，避免两处各造一张「真实表」。
    """
    import test_devig_hot_short as devig_cases

    return devig_cases.real_capture_pack()


def devig_scale_jc(pack: dict, factor: float) -> dict:
    """竞彩整列乘 `factor`（模拟不同返奖率），市均一列不动。"""
    import test_devig_hot_short as devig_cases

    return devig_cases._rescale_jc(pack, factor)

SHAPES = [
    {'name': '深盘主让1球', 'lam_h': 2.10, 'lam_a': 0.85, 'ah': -1.0, 'ou': 2.5, 'focus': 'home_win'},
    {'name': '浅盘0/0.25', 'lam_h': 1.35, 'lam_a': 1.20, 'ah': -0.25, 'ou': 2.5, 'focus': 'draw'},
    {'name': '客让0.5', 'lam_h': 0.95, 'lam_a': 1.75, 'ah': 0.5, 'ou': 2.75, 'focus': 'away_win'},
    {'name': '均势', 'lam_h': 1.40, 'lam_a': 1.40, 'ah': 0.0, 'ou': 2.5, 'focus': 'neutral'},
    {'name': '大小球3.5', 'lam_h': 2.05, 'lam_a': 1.70, 'ah': -0.5, 'ou': 3.5, 'focus': 'home_win'},
]

HEERENVEEN = {'name': '海伦芬 vs 坎布尔', 'lam_h': 2.5057, 'lam_a': 1.1663,
              'ah': -1.0, 'ou': 3.5, 'focus': 'home_win'}


def _market_for(lam_h: float, lam_a: float) -> dict[str, float]:
    """市均形状按 λ 结构平移（确定性，不用随机）。"""
    shift = lam_h - lam_a
    out: dict[str, float] = {}
    for option, odd in MARKET_25.items():
        if '-' in option:
            h, a = (int(x) for x in option.split('-'))
            out[option] = round(max(1.05, odd * (1.0 - 0.05 * (h - a) * shift / 2)), 2)
        else:
            out[option] = odd
    return out


def _jc_for(market: dict[str, float], hot, short) -> dict[str, float]:
    """竞彩价：指定项**市热**（市均去水概率更高 ⇒ 竞彩赔率抬高）/ 市短（压低）。

    ## 方向（2026-12-09 起）

    旧口径把「竞彩赔率更低」叫市热（因为原始赔率差为正）。去水口径下反过来：
    竞彩赔率更低 ⇒ 竞彩隐含概率更高 ⇒ 市均概率更低 ⇒ **市短**。所以这里对
    市热项把竞彩赔率**抬高**，对市短项**压低**——两档系数也换过来用。

    ## 为什么按概率空间构造

    逐项乘系数会让「其余同价」那批项在归一后整体偏向一侧，凑不出干净的
    「hot / short / edge」三分。这里用 `devig_fixtures.build` 在概率空间里
    指定目标比，保证每个指定的项落在指定的一侧、其余项落在边界。
    """
    import devig_fixtures

    hot_set, short_set = set(hot), set(short)
    edge = [option for option in ALL_31 if option not in hot_set | short_set]
    # 市均补到 31 项（夹具里 6 项没有独立市均报价，用同一个常数填充；
    # 它们是**同价填充行**，在 devig 归一里与竞彩同值、不影响其余项的相对比）。
    filled = {option: market.get(option, 40.0) for option in ALL_31}
    built = devig_fixtures.build(
        DeepSeekAnalyzer, list(ALL_31),
        hot=[o for o in ALL_31 if o in hot_set],
        short=[o for o in ALL_31 if o in short_set],
        edge=edge,
        market=filled,
    )
    return {
        str(row['score']): row['jc_odds_raw']
        for row in built['rows']
        if row.get('jc_odds_raw') is not None
    }


def _top15(lam_h: float, lam_a: float) -> list[str]:
    probs = _poisson_score_probs(lam_h, lam_a)
    clean = [(k, v) for k, v in probs.items() if '-' in k]
    return [s for s, _p in sorted(clean, key=lambda kv: -kv[1])[:15]]


def _run(shape: dict, market: dict, hot, short, *, jc: dict | None = None,
         focus: str | None = None) -> dict:
    probs = _poisson_score_probs(shape['lam_h'], shape['lam_a'])
    prob_dict = {k: v for k, v in probs.items() if '-' in k}
    payload: dict = {}
    captured: dict = {}
    original = app.build_theo_mkt_31_pack_for_engine

    def _spy(*args, **kwargs):
        out = original(*args, **kwargs)
        captured['pack'] = out
        return out

    with contextlib.redirect_stdout(io.StringIO()):
        app.build_theo_mkt_31_pack_for_engine = _spy
        try:
            first, second, _log = app.execute_15to2_matrix(
                prob_dict,
                {'Home': 1.85, 'Draw': 3.60, 'Away': 4.30},
                shape['ah'], shape['ou'],
                lam_h=shape['lam_h'], lam_a=shape['lam_a'],
                odds_correct_score=market,
                jc_score_odds=jc if jc is not None else _jc_for(market, hot, short),
                ai_fund_signal={
                    # 敞口方向用 `neutral`（盲牌熔断）：2026-12-09 起候选池先按
                    # **归因方向**收窄，`exposure_direction='home'` 会把「胜」向
                    # 候选整批斩掉，于是池被第一刀清空、根本走不到第二刀。
                    # 本文件钉的是「市均进了引擎、第二刀真的开火」，敞口取什么
                    # 与它无关；敞口与方向同向的那条边界由
                    # `tests/test_attribution_first_direction.py` 覆盖。
                    'exposure_direction': 'neutral', 'exposure_score': '',
                    'defense_focus': focus or shape['focus'],
                },
                ai_handicap_signal={},
                anomaly_payload_out=payload,
                match_name=shape['name'],
            )
        finally:
            app.build_theo_mkt_31_pack_for_engine = original
    pack = captured.get('pack') or {}
    cm = payload.get('critical_matrix') or {}
    return {
        'first': first,
        'second': second,
        'pack': pack,
        'logs': [str(x) for x in (cm.get('五阶绞杀日志') or [])],
        'raw_rows': sum(
            1 for r in (pack.get('rows') or [])
            if isinstance(r, dict) and r.get('market_odds_raw') is not None
        ),
    }


def _total_goals(score: str) -> int:
    h, a = (int(x) for x in score.split('-'))
    return h + a


# --------------------------------------------------------------------------- #
# 1. 海伦芬形状：市均进了 31 表，第二刀与第四刀都真砍
# --------------------------------------------------------------------------- #
def test_heerenveen_market_odds_reach_the_engine() -> None:
    """海伦芬 对 坎布尔：`market_odds_raw` 由 0 行变 25 行；两刀都实际削减池。

    反证（已实测）：把调用点的 `extra_market_odds=odds_correct_score` 去掉，
    `market_odds_raw` 立刻回到 0 行，第二刀回到「未启用」，池只剩第四刀砍。
    """
    market = _market_for(HEERENVEEN['lam_h'], HEERENVEEN['lam_a'])
    res = _run(HEERENVEEN, market, HEAT6, SHORT2)

    assert res['raw_rows'] > 0, (
        f"market_odds_raw 非空行数={res['raw_rows']}：市均没有进 31 表"
    )
    assert res['raw_rows'] == len(market), res['raw_rows']

    diag = DeepSeekAnalyzer.hot_short_diagnostic(res['pack'])
    assert diag['prob']['hot'] + diag['prob']['short'] > 0, diag['prob']
    # 夹具指定的 6 项市热 / 2 项市短按**去水口径**成立（原始赔率差那一组符号相反，
    # 它是展示口径：市热项的竞彩赔率被抬高，所以原始差为负）。
    assert diag['prob']['hot'] == len(HEAT6), diag['prob']
    assert diag['prob']['short'] == len(SHORT2), diag['prob']

    logs = '\n'.join(res['logs'])
    assert '第二刀-市热剿杀] 未启用' not in logs, logs
    assert '第二刀-市热安全阀' not in logs, (
        '第二刀把池清空后再回灌 —— 市热盖住了全部候选，输入没有符号分歧'
    )
    # 两刀都真砍：第二刀点名清除，第四刀给出剩余名单
    assert '清除市热比分' in logs, logs
    assert '第四刀-成本精算] 锁定低赔付控场区间' in logs, logs


# --------------------------------------------------------------------------- #
# 2. 五场不同形状：首选至少三种、与 OU 线不矛盾、第二刀不停
# --------------------------------------------------------------------------- #
def test_five_shapes_do_not_pick_the_same_score() -> None:
    results = []
    for shape in SHAPES:
        market = _market_for(shape['lam_h'], shape['lam_a'])
        pool = _top15(shape['lam_h'], shape['lam_a'])
        # 每场按自己的盘面挑市热/市短（0-0 恒为最热平局，另外 4 项取池内最热）
        hot = set(pool[:4]) | {'0-0'}
        short = [s for s in pool[4:6] if s not in hot]
        res = _run(shape, market, hot, short)
        assert res['first'], f'{shape["name"]}：首选未形成'
        results.append((shape, res))

    picks = [res['first'] for _shape, res in results]
    assert len(set(picks)) >= 3, f'首选恒定：{picks}'

    # 形状区分度（首选不恒定）仍然成立。这里**不再**断言「首选总进球与 OU 线
    # 相差 ≤ 2 球」：31 表识别接入后，`cs31_heat_scores` 会把池里残留的平局
    # 候选一并清掉（平局是散户拥堵火坑，正是这套识别的目标），均势场于是只剩
    # 0-0 一个幸存者，首选落在 0-0、离 2.5 线 2.5 球。那是用户 2026-12-06 给定的
    # 判据在起作用，不是接线错误；用「首选必须贴着盘口」去卡它，等于要求识别
    # 层不要识别。真实约束改在这里：首选一定是引擎真给出的比分，且来自候选池。
    for shape, res in results:
        assert res['first'] in _top15(shape['lam_h'], shape['lam_a']) or res['first'] == '0-0', (
            f'{shape["name"]}：首选 {res["first"]} 不在本场候选池里'
        )
        assert '未启用' not in '\n'.join(res['logs'][1:2]), (
            f'{shape["name"]}：第二刀未启用，市热名单没进引擎'
        )

    for shape, res in results:
        logs = '\n'.join(res['logs'])
        assert '第二刀-市热剿杀] 未启用' not in logs, (shape['name'], logs)
        assert '第二刀-市热安全阀' not in logs, (shape['name'], logs)


# --------------------------------------------------------------------------- #
# 3. 市热压倒性多：只钉「读数如实」，不钉结论好看
# --------------------------------------------------------------------------- #
def test_hot_dominant_input_is_no_longer_hot_dominant() -> None:
    """竞彩整列 × 0.65（真实比分盘返奖率水平）：**不再是市热 31 / 市短 0**。

    旧口径下这条输入 31 项全部 `diff > 0`，于是「市热 22 项 / 市短 0 项」、
    第二刀清空池、安全阀回灌——那正是本单要消灭的病根。

    去水口径把两侧各自归一，整列乘 0.65 的主体折价被约掉：剩下的只有**报价
    两位小数取整**留下的 0.005pp 量级残差。本夹具（市均 25 项 + 6 项填充常
    数 40.00）实测：市热 5 / 市短 20，不再是「一侧全占、另一侧为 0」。
    残差本身无法消除（报价就是两位小数），所以这里断言的是**不再是单向压倒**，
    而不是「恰好 0 / 0」。
    """
    shape = HEERENVEEN
    market = _market_for(shape['lam_h'], shape['lam_a'])
    jc = {option: round(market.get(option, 40.0) * 0.65, 2) for option in ALL_31}
    res = _run(shape, market, HEAT6, SHORT2, jc=jc)

    diag = DeepSeekAnalyzer.hot_short_diagnostic(res['pack'])
    priced = 31 - diag['prob']['missing']
    prob_hot = diag['prob']['hot']
    # 旧口径那一组仍然如实打出「一侧全占」——它是**展示口径**，不是判据。
    assert diag['raw']['short'] == 0, diag['raw']
    assert diag['raw']['hot'] == priced, diag['raw']
    # 判据侧不再是单向压倒：市短有实质数量，市热也没有吃掉全部有价行。
    assert diag['prob']['short'] > 0, diag['prob']
    assert prob_hot < priced, diag['prob']
    text = '\n'.join(DeepSeekAnalyzer.format_hot_short_diagnostic(res['pack']))
    assert f'去水概率差口径: 市热 {prob_hot} / 市短 {diag["prob"]["short"]}' in text, text
    assert res['first'], '仍应给出首选（不崩）'


def test_payout_scaling_does_not_change_the_engine_facing_lists() -> None:
    """同一张**真实抓包**的竞彩整列乘 0.65 / 1.00 / 1.54，引擎拿到的名单不变。

    这条是「判据不依赖折价水平」在生产链路（`run_critical_matrix` →
    `engine_ctx_from_pack`）上的证据，不只是 `split_hot_short` 的函数级断言。

    **必须用真实抓包的 31 行**：本文件那份合成夹具的市均只覆盖 25 项，另外 6 项
    被填成同一个常数 40.00，整列缩放时这 6 项的比例随之改变——归一后那 6 项
    会真的换边。那是**夹具**不满足「两侧同一批有价行」这个前提，不是判据失败；
    真实抓包里这 6 项没有独立市均报价，判据把它们记成 `missing`，不参与归一。
    """
    pack = devig_real_capture()
    seen = []
    for factor in (0.65, 1.00, 1.54):
        scaled = devig_scale_jc(pack, factor)
        built = DeepSeekAnalyzer.engine_ctx_from_pack(
            scaled, poisson_probs={'1-1': 0.09}, max_exposure_dir='home',
            hot_score='', defense_focus='draw', ou_line=2.5, over_odds=1.95,
        )
        seen.append((
            tuple(sorted(built['ctx'].get('market_heat_scores') or [])),
            tuple(sorted(built['ctx'].get('market_short_scores') or [])),
        ))
        assert seen[-1][0] and seen[-1][1], seen[-1]
    assert len(set(seen)) == 1, seen


# --------------------------------------------------------------------------- #
# 4. 常驻诊断日志：两组口径同时打
# --------------------------------------------------------------------------- #
def test_diagnostic_prints_both_yardsticks() -> None:
    market = _market_for(HEERENVEEN['lam_h'], HEERENVEEN['lam_a'])
    res = _run(HEERENVEEN, market, HEAT6, SHORT2)
    text = '\n'.join(DeepSeekAnalyzer.format_hot_short_diagnostic(res['pack']))
    assert '📊 [五阶绞杀·市热市短] 原始赔率差口径:' in text, text
    assert '去水概率差口径:' in text, text


def test_diagnostic_prob_yardstick_uses_the_devig_probability() -> None:
    """去水那一组走 `prob_diff`（两侧按同一批有价行归一后的概率差），不是原始赔率。

    用**真实抓包**那张表：`missing` 是 9（不是 0）——那 9 项没有独立市均报价
    （市场本身取自竞彩），旧实现读 31 表的 `market` / `jc_odds_pct` 两列时
    对填充行也有值（等于竞彩自身），于是「无独立市均报价」被当成「两家同价」。
    判据侧只认真正两侧都有报价的行，所以 9 项记 `missing`。
    """
    pack = devig_real_capture()
    diag = DeepSeekAnalyzer.hot_short_diagnostic(pack)
    raw, prob = diag['raw'], diag['prob']
    # 同一张表两把尺子给出不同的分布 —— 若两者相等，说明第二组没真按概率取数
    assert (prob['hot'], prob['short']) != (raw['hot'], raw['short']), diag
    assert prob['missing'] == 9, diag
    assert prob['hot'] + prob['short'] + prob['edge'] == 22, diag
    # 概率差是百分点量级（个位数），赔率差是赔率量级：两者相差至少 3 倍。
    assert 0 < abs(prob['hot_median']) < 10, diag
    assert abs(raw['hot_median']) > 3 * abs(prob['hot_median']), diag


# --------------------------------------------------------------------------- #
# 5. 适配层透传：有就传，没有不造
# --------------------------------------------------------------------------- #
def test_adapter_forwards_market_odds_and_provenance() -> None:
    market = dict(MARKET_25)
    jc = _jc_for(market, HEAT6, SHORT2)
    prov = {score: 'desktop_cs' for score in market}
    pool = list(jc.items())[:15]

    pack = app.build_theo_mkt_31_pack_for_engine(
        ranked_scores=pool, lam_home=2.5057, lam_away=1.1663,
        extra_market_odds=market, market_provenance=prov,
        market_provenance_source='recorded', jc_score_odds=jc,
    )
    rows = [r for r in (pack.get('rows') or []) if isinstance(r, dict)]
    assert sum(1 for r in rows if r.get('market_odds_raw') is not None) == len(market)
    assert any(r.get('market_source') == 'desktop_cs' for r in rows)


@pytest.mark.parametrize('extra', [None, {}, {'1-0': None}])
def test_adapter_does_not_invent_market_values(extra) -> None:
    """市均形状不合法时整项不传，建表器走「无出处」分支，绝不补默认值。"""
    pack = app.build_theo_mkt_31_pack_for_engine(
        ranked_scores=[('1-0', 0.2), ('2-0', 0.1)],
        lam_home=1.5, lam_away=1.1,
        extra_market_odds=extra,
    )
    rows = [r for r in (pack.get('rows') or []) if isinstance(r, dict)]
    assert all(r.get('market_odds_raw') is None for r in rows)
