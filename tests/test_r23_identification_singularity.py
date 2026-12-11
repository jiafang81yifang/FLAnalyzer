"""识别判断的单一性与分散性守卫（用户 2026-12-11 总纲）。

总纲要求：识别判断不得固化、不得同质化、每场只允许一个结论。本文件把它拆成
四组可执行判据，全部驱动真实链路（`score_direction_v3` → `score_arbitration` →
`scoreline_arbitration`）：

* **U 组（单场唯一性）**：同一场跑两次结论完全一致（确定性）；同一场不存在两个
  互斥结论（首选/次选/方向/大小球各只有一个出处）。
* **S 组（跨场分散性）**：≥30 场 fixture 上首选去重值、方向分布、门控两态都必须
  实际出现；任何一态 100% 即同质化。
* **T 组（敏感性）**：把某场赔率整体平移后结论必须变；不变说明该步没吃这份数据。
* **A 组（归因可达性）**：抽 3 场把结论反查到具体统计量（Q3/中位/Q1、折价率、
  得分三向）。

每条守卫的「变异必须变红」在 `scripts/guard_mutations.py` 的 `U1/S1/T1/A1` 里实测。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blade_deepseek_pipeline as pipe  # noqa: E402
import score_attribution_rules as sar  # noqa: E402
import score_direction_v3 as v3  # noqa: E402
import scoreline_arbitration as sa  # noqa: E402

DSA = pipe.DeepSeekAnalyzer

STORE = Path('/cursor/stores/bc-07f01d0b-00bc-46ff-a886-c9ccf03aa31c')
#: 优先用 Project store 里那份 35 例真实抓包夹具（含 10 场复盘原文 + 4 例澳客抓包）；
#: 那台路径不在时回落到仓库内的确定性网格（`sweep_1000_regression` 的
#: `_pick`），保证本文件在任何 checkout 上都能跑 30 场以上。
FIXTURES = STORE / 'internal/score-homogeneity-raw/score_homogeneity_fixtures.json'


def _cases() -> list[dict]:
    if FIXTURES.exists():
        return json.loads(FIXTURES.read_text(encoding='utf-8'))['cases']
    import scripts.sweep_1000_regression as sweep

    out = []
    for index in range(34):
        case = sweep._pick(index)
        out.append({
            'id': f'G{index:03d}',
            'label': f'{case.home} vs {case.away}',
            'market': dict(case.market),
            'jc': dict(case.jc),
            'lam_home': case.lam_h,
            'lam_away': case.lam_a,
        })
    return out


def _pack_of(case: dict) -> dict:
    return DSA.build_theo_mkt_31_pack(
        [],
        jc_score_odds={k: float(v) for k, v in (case.get('jc') or {}).items()},
        extra_market_odds=dict(case.get('market') or {}),
        lam_home=case.get('lam_home'), lam_away=case.get('lam_away'),
    )


def _items_of(case: dict) -> list[sa.ScorelineOdds]:
    jc = case.get('jc') or {}
    return [sa.ScorelineOdds(str(k), float(v), float(jc[k]))
            for k, v in (case.get('market') or {}).items()
            if k in jc and float(v) > 1.0 and float(jc[k]) > 1.0]


def analyse(case: dict) -> dict:
    """跑一次完整识别链，返回这一场的**全部**识别结论（唯一一份）。"""
    rows = DSA._raw_odds_rows(_pack_of(case))
    res = v3.evaluate_match_direction(
        rows, lam_home=case.get('lam_home'), lam_away=case.get('lam_away'))
    dp = res.get('draw_protection') or {}
    scores = {d: (res.get('direction_assessments') or {}).get(d, {}).get('score_for_direction')
              for d in ('胜', '平', '负')}
    parts = DSA.split_hot_short(rows)
    hot = [str(r['score']) for r in parts['hot']]
    short = [str(r['score']) for r in parts['short']]
    priced = any(r.get('market') is not None for r in rows)
    attr = DSA.count_attribution(
        DSA.three_way_counts(hot), DSA.three_way_counts(short), priced=priced)
    head = sar.head_direction_from_attribution(attr).get('head') or None

    sdp = (dp.get('protected') or {}).get('s_draw_prot')
    items = _items_of(case)
    out = sa.arbitrate_match_prediction(
        items,
        s_draw_prot=float(sdp) if isinstance(sdp, (int, float)) else float('-inf'),
        s_win=float(scores['胜']) if isinstance(scores['胜'], (int, float)) else 0.0,
        s_loss=float(scores['负']) if isinstance(scores['负'], (int, float)) else 0.0,
        model_top_direction=head,
        ou_line=2.5,
    )
    return {
        'id': case['id'],
        'primary': out['primary_score'],
        'secondary': out['secondary_score'],
        'direction': out['main_direction'],
        'source': out['direction_source'],
        'gate': out['draw_gate']['allow_draw_override'],
        'ou': out['ou_call'],
        'calibration': out['draw_gate'].get('calibration') or {},
        'core': out['draw_gate'].get('core_discounts') or {},
        'head': head,
        'scores': scores,
        's_draw_prot': sdp,
        'top5': out['top5_discounted'],
        'missing': list(out.get('missing') or []),
    }


# --------------------------------------------------------------------------- #
# U 组：单场唯一性 / 确定性
# --------------------------------------------------------------------------- #
def test_U1_same_match_twice_is_identical() -> None:
    """同一场跑两次结论必须逐字一致（禁用任何随机/哈希/时间因素）。

    变异（`U1`）：在 `arbitrate_match_prediction` 里加 `random.random() < 0.5`
    的分支 —— 本守卫红。
    """
    for case in _cases()[:12]:
        assert analyse(case) == analyse(case), case['id']


def test_U2_single_source_no_second_verdict() -> None:
    """一首选只出现一次：顶层 `primary_score` 必须等于它自己在候选序里的首项。

    变异（`U2`）：在 `arbitrate_match_prediction` 返回里另加一个
    `fallback_primary`（第二套首选）—— 本守卫红。
    """
    case = _cases()[0]
    out = sa.arbitrate_match_prediction(
        _items_of(case), s_draw_prot=12.0, s_win=10.0, s_loss=9.0,
        model_top_direction='胜', ou_line=2.5)
    keys = set(out)
    assert keys == {'main_direction', 'direction_source', 'primary_score',
                    'secondary_score', 'ou_call', 'top5_discounted', 'draw_gate',
                    'missing'}
    assert out['primary_score']
    assert out['secondary_score'] != out['primary_score']


def test_U3_direction_has_one_source() -> None:
    """主推方向只有两个可能来源：门控放行 → 平；否则归因头向（或标 degraded 的回退）。

    变异（`U3`）：让静态表 `static_matrix_type` 参与定方向（在任何地方用它改写
    `main_direction`）—— 本守卫红。
    """
    for case in _cases():
        out = analyse(case)
        source = str(out['source'])
        if out['gate'] is True:
            assert out['direction'] == '平' and '门控放行' in source, case['id']
        elif sa.DIRECTION_SOURCE_DEGRADED_MARK in source:
            assert out['direction'] in ('胜', '负'), case['id']
        else:
            assert out['direction'] == out['head'], case['id']


# --------------------------------------------------------------------------- #
# S 组：跨场分散性
# --------------------------------------------------------------------------- #
def test_S1_cross_match_dispersion_is_real() -> None:
    """≥30 场：首选去重值、方向分布、门控两态都必须实际出现。

    变异（`S1`）：把首选改成固定对（`3-0`/`2-0`）—— 去重值与两态同时塌掉，本守卫红。
    """
    outs = [analyse(c) for c in _cases()]
    assert len(outs) >= 30

    primaries = [o['primary'] for o in outs if o['primary']]
    assert len(set(primaries)) >= 5, f'首选去重值只有 {len(set(primaries))} 个'

    directions = {o['direction'] for o in outs if o['direction']}
    assert len(directions) >= 2, f'方向只有 {directions}'

    gates = {o['gate'] for o in outs}
    assert True in gates and False in gates, f'门控只出现 {gates}'

    # 任何单一首选占比不得超过半数（同质化的直接读数）
    from collections import Counter
    top_share = Counter(primaries).most_common(1)[0][1] / max(len(primaries), 1)
    assert top_share <= 0.5, f'单一首选占 {top_share:.0%}，已同质化'


def test_S2_degraded_fallback_is_a_minority_and_named() -> None:
    """回退场次必须是少数，且逐场能说出缺什么。

    变异（`S2`）：永远传 `model_top_direction=None` —— 占比 100%，本守卫红。
    """
    outs = [analyse(c) for c in _cases()]
    degraded = [o for o in outs if sa.DIRECTION_SOURCE_DEGRADED_MARK in str(o['source'])]
    assert len(degraded) < len(outs) / 2
    for o in degraded:
        # 回退的唯一原因：本场归因头向没产出。要么头向为空，要么 v3 未定。
        assert o['head'] in (None, ''), f"{o['id']} 有头向 {o['head']} 却走了回退"


# --------------------------------------------------------------------------- #
# T 组：敏感性
# --------------------------------------------------------------------------- #
def _shift(items, delta):
    out = []
    for x in items:
        target = x.discount_rate + delta
        jc = x.market_odds * (1.0 - target)
        out.append(sa.ScorelineOdds(x.score, x.market_odds, max(jc, 1.0001)))
    return out


def test_T1_price_shift_changes_the_verdict() -> None:
    """赔率变化必须改变结论——但**只有能改变相对次序的变动**才算数。

    这里必须把数学说清楚，不能用一个恒不成立的要求充数：

    * 折价率 `(M−J)/M` 的**次序**对「整体同比例平移」是**不变量**。把每一场的
      所有比分同时加 30 个百分点，排序一模一样，首选当然不变。要求它变等于要求
      排序去读一个它按定义不看的量——那是伪装成守卫的错误断言。
    * 真正该钉的是：**只要某一场的相对次序变了，结论就必须跟着变**。所以变异
      注入的是「把单个比分的折价率抬到全场最高」，它改变次序。

    变异（`T1`）：首选改成按比分名字典序取第一个 —— 相对次序怎么变都不影响它，
    本守卫红。门控侧的「整体平移改变结论」由 G3 钉（那一步必须带代数零点锚才
    对平移敏感，理由见 `DrawGateConfig` 的 docstring）。
    """
    changed = 0
    checked = 0
    for case in _cases():
        items = _items_of(case)
        if len(items) < 8:
            continue
        out = analyse(case)
        if not out['primary']:
            continue
        base = sa.arbitrate_match_prediction(
            items, s_draw_prot=float(out['s_draw_prot'] or 0.0),
            s_win=float(out['scores']['胜'] or 0.0),
            s_loss=float(out['scores']['负'] or 0.0),
            model_top_direction=out['head'], ou_line=2.5)
        # 把「不是首选」的那一项的折价率抬到全场最高：相对次序被改写。
        # 单纯把 jc 压低到 1.01 不够——折价率 `1−J/M` 对**大赔率**天然接近 1，
        # 一场里若已有 M=647 的项，1.01/15.28 只到 0.93 仍然输给它。所以同时把市均
        # 抬到全场最高值的两倍，确保这一项成为本场折价最深的项。
        target = next((x for x in items if x.score != base['primary_score']), None)
        if target is None:
            continue
        ceiling = max(x.market_odds for x in items) * 2.0
        boosted = [
            sa.ScorelineOdds(x.score, x.market_odds, x.jc_odds)
            if x.score != target.score
            else sa.ScorelineOdds(x.score, max(x.market_odds, ceiling), 1.01)
            for x in items
        ]
        moved = sa.arbitrate_match_prediction(
            boosted, s_draw_prot=float(out['s_draw_prot'] or 0.0),
            s_win=float(out['scores']['胜'] or 0.0),
            s_loss=float(out['scores']['负'] or 0.0),
            model_top_direction=out['head'], ou_line=2.5)
        checked += 1
        if moved['top5_discounted'] and moved['top5_discounted'][0]['score'] == target.score:
            changed += 1
    assert checked >= 20
    assert changed == checked, f'只有 {changed}/{checked} 场响应了相对次序改写'


def test_T1b_uniform_shift_is_order_preserving_by_definition() -> None:
    """整体同比例平移 **不改变** 折价率的次序——这条是数学事实，必须如实断言。

    变异（`T1b`）：把排序键换成绝对赔率差 `(M−J)` 之类会随平移改变顺序的量 ——
    本守卫红（那说明首选读的不是「本场相对折价深度」）。
    """
    items = _items_of(_cases()[0])
    base = sa.get_top_discounted_scores(items, top_n=5, only_positive_discount=False)
    shifted = _shift(items, -0.05)
    moved = sa.get_top_discounted_scores(shifted, top_n=5, only_positive_discount=False)
    assert [x['score'] for x in base] == [x['score'] for x in moved]


def test_T2_ou_has_no_default_line() -> None:
    """缺盘口线时 `final_ou` / `ou_call` 必须是空串或待定，不许落 2.5。

    变异（`T2`）：把 `infer_ou_call` 的 `ou_line` 默认值改回 `2.50` —— 本守卫红。
    """
    import convergence_arbitrator as arb

    assert sa.infer_ou_call('2-1', None) == '待定'
    assert sa.infer_ou_call('2-1') == '待定'
    assert arb.ou_from_scores('2-1', '1-0', line=None) == ''
    assert sa.compare_total_to_line(3, None) == '待定'
    import inspect
    sig = inspect.signature(sa.infer_ou_call)
    assert sig.parameters['ou_line'].default is None
    sig_arb = inspect.signature(sa.arbitrate_match_prediction)
    assert sig_arb.parameters['ou_line'].default is None


# --------------------------------------------------------------------------- #
# A 组：归因可达性（抽 3 场反查统计量）
# --------------------------------------------------------------------------- #
def test_A1_three_matches_trace_back_to_statistics() -> None:
    """抽 3 场，每条结论都能反查到具体统计量。

    * 门控结论 → 本场 Q3 / 中位 / Q1 与核心平局折价率；
    * 主推方向 → 归因头向（或回退标记）；
    * 首选   → 主推方向内折价率最高的一项；**首选为空时 `missing` 必须点名**。

    变异（`A1`）：把 `calibration` 从门控结果里去掉 —— 本守卫红（无法反查）。
    """
    candidates = [c for c in _cases() if len(_items_of(c)) >= 20]
    picked = candidates[:3]
    assert len(picked) == 3
    for case in picked:
        out = analyse(case)
        cal = out['calibration']
        assert cal.get('available') is True, case['id']
        assert isinstance(cal.get('core_defense_floor'), float)
        assert isinstance(cal.get('backup_floor'), float)
        assert isinstance(cal.get('dump_ceiling'), float)
        assert cal['valid_sample_size'] >= sa.MIN_VALID_SAMPLE_FOR_GATE
        # 核心平局折价与门槛可比（同一把尺子：赔率比值）
        assert out['core'], case['id']
        for score, rate in out['core'].items():
            assert -1.0 < float(rate) < 1.0
        if out['primary']:
            # 首选必须是**主推方向内**折价率最高的一项（可逐项复核）
            same_side = sorted(
                [x for x in _items_of(case)
                 if sa._side_of(x.score) == out['direction']],
                key=lambda x: x.discount_rate, reverse=True)
            assert out['primary'] == same_side[0].score, case['id']
        else:
            assert out['missing'], f"{case['id']} 首选为空却没有点名缺什么"


def test_A2_undetermined_direction_returns_no_direction() -> None:
    """入参全缺时**不许**返回任何具体方向，必须空方向 + 逐条点名。

    这条钉的是一个具体的历史缺陷：`arbitrate_match_prediction` 曾经有一条降级
    路径「取本场折价最深的那一项，再拿它反推方向」。折价率 `(M−J)/M` 随赔率
    单调增大，所以那条路径必然偏向长尾高赔比分、方向必然偏向某一侧；实测把
    1000 场门禁的 A3 最大方向占比从 67% 推到 98.7%。

    正确行为：`main_direction is None`、`primary_score is None`，
    `missing` 逐条点名缺什么，`draw_gate.allow_draw_override is None`。

    变异（`A2`）：把降级路径（取折价最深比分 + 反推方向）加回去 —— 本守卫红。
    """
    items = [sa.ScorelineOdds('1-1', 6.0, 5.5), sa.ScorelineOdds('2-2', 14.0, 13.0),
             sa.ScorelineOdds('0-0', 8.0, 7.6), sa.ScorelineOdds('4-2', 60.0, 20.0)]
    out = sa.arbitrate_match_prediction(
        items, s_draw_prot=None, s_win=None, s_loss=None,
        model_top_direction=None, ou_line=None)
    assert out['main_direction'] in (None, ''), out['main_direction']
    assert out['primary_score'] is None, out['primary_score']
    assert out['secondary_score'] is None
    assert out['missing'], '缺项必须逐条点名'
    assert any('不可判定' in m or '未定' in m for m in out['missing'])
    assert out['draw_gate']['allow_draw_override'] is None
    assert out['ou_call'] == '待定'
    # 哪怕场里有极端高赔比分（4-2 @60），也不许拿它反推方向
    assert 'degraded' not in str(out['direction_source'])


def test_A3_no_priced_score_at_all_gives_no_primary() -> None:
    """一项正折价都没有时，首选必须为空并点名——不编比分。

    变异（`A3`）：把 deepest 列表的 `> 0` 条件去掉 —— 本守卫红。
    """
    items = [sa.ScorelineOdds('1-1', 6.0, 6.6), sa.ScorelineOdds('0-0', 8.0, 9.0)]
    out = sa.arbitrate_match_prediction(
        items, s_draw_prot=None, s_win=None, s_loss=None,
        model_top_direction=None, ou_line=None)
    assert out['primary_score'] is None
    assert out['missing']
