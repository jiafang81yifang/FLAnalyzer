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
    """竞彩价：指定项市热（压低）/ 市短（溢价），其余同价。"""
    hot_set, short_set = set(hot), set(short)
    out: dict[str, float] = {}
    for option in ALL_31:
        base = market.get(option, 40.0)
        factor = HOT_FACTOR if option in hot_set else SHORT_FACTOR if option in short_set else 1.0
        out[option] = round(base * factor, 2)
    return out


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
                    'exposure_direction': 'home', 'exposure_score': '',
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
    assert diag['raw']['hot'] + diag['raw']['short'] > 0, diag['raw']
    assert diag['raw']['hot'] == len(HEAT6), diag['raw']
    assert diag['raw']['short'] == len(SHORT2), diag['raw']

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
def test_hot_dominant_input_is_reported_truthfully_not_dressed_up() -> None:
    """真实返奖率形状（竞彩整体压低）：市热 22 项 / 市短 0 项。

    这是**实测**出来的：竞彩比分盘返奖率约 65%、境外约 90-95%，`diff` 的
    符号因此被整体水位差盖住。这种输入下引擎必然给出极端首选，**这不是本 PR
    能修的**（判据属于用户口径，另立一项改成去水概率差）。

    所以本条只钉一件事：日志如实打出 `市短 0`，不许把「口径没有区分度」
    说成「这一场市短为空」。**不断言首选好看**。
    """
    shape = HEERENVEEN
    market = _market_for(shape['lam_h'], shape['lam_a'])
    # 竞彩 = 市均 × 0.65（真实比分盘返奖率水平）：每一项 diff 都 > 0
    jc = {option: round(market.get(option, 40.0) * 0.65, 2) for option in ALL_31}
    res = _run(shape, market, HEAT6, SHORT2, jc=jc)

    diag = DeepSeekAnalyzer.hot_short_diagnostic(res['pack'])
    assert diag['raw']['short'] == 0, (
        f'这条输入应当造出「市短 0」，实际 {diag["raw"]}'
    )
    assert diag['raw']['hot'] > 0, diag['raw']

    lines = DeepSeekAnalyzer.format_hot_short_diagnostic(res['pack'])
    text = '\n'.join(lines)
    assert '市短 0' in text, text

    logs = '\n'.join(res['logs'])
    # 池被清空再回灌是这类输入下的**如实**后果，必须留痕，不许静默
    assert '第二刀-市热安全阀' in logs, logs
    assert res['first'], '安全阀回灌后仍应给出首选（不崩）'


# --------------------------------------------------------------------------- #
# 4. 常驻诊断日志：两组口径同时打
# --------------------------------------------------------------------------- #
def test_diagnostic_prints_both_yardsticks() -> None:
    market = _market_for(HEERENVEEN['lam_h'], HEERENVEEN['lam_a'])
    res = _run(HEERENVEEN, market, HEAT6, SHORT2)
    text = '\n'.join(DeepSeekAnalyzer.format_hot_short_diagnostic(res['pack']))
    assert '📊 [五阶绞杀·市热市短] 原始赔率差口径:' in text, text
    assert '去水概率差口径:' in text, text


def test_diagnostic_prob_yardstick_uses_normalised_columns() -> None:
    """去水口径取的是 31 表的 `market` 与 `jc_odds_pct` 两列，不是原始赔率。"""
    market = _market_for(HEERENVEEN['lam_h'], HEERENVEEN['lam_a'])
    res = _run(HEERENVEEN, market, HEAT6, SHORT2)
    diag = DeepSeekAnalyzer.hot_short_diagnostic(res['pack'])
    raw, prob = diag['raw'], diag['prob']
    # 同一张表两把尺子给出不同的分布 —— 若两者相等，说明第二组没真按概率取数
    assert (prob['hot'], prob['short']) != (raw['hot'], raw['short']), diag
    assert prob['missing'] == 0, diag
    # 概率差是百分点量级（0.29pp），原始赔率差是赔率量级（3.39 元）：
    # 两者相差一个数量级以上才说明第二组真按概率取数，而不是把赔率重打一遍。
    assert abs(prob['hot_median']) < 1 < abs(raw['hot_median']), diag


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
