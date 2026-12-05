"""竞彩 31 项比分盘的「伪零和」逐比分信号层（用户代码融入 ML 的承接件）。

用户把 31 项比分盘当成一个伪零和系统给了一段 ``ZeroSumScoreAnalyzer``：把每家
报价折成隐含概率、算出总水钱（overround）、去水成公允概率，再按「大众锚定 /
长尾高赔」标注偏差，最后分成 ``TRAP_HOT`` / ``DEFENSIVE_VALUE`` /
``TAIL_MISPRICING`` 三类。本模块是那段代码在本仓的**唯一落点**，逐比分产出信号，
由 ``app_v84_hermes.py`` 聚合成比赛级特征（``zs_*``）送进 ``feature_vector``。

**公式逐条照抄用户原文**，只做三处必要的修正（见下）。任何一处偏移都会让阈值
失去原本的量纲含义，所以这里的算式、常数、判据顺序都按原文，不重新设计。

用户原文的算式（本模块逐字实现）
--------------------------------
::

    implied_prob = 1 / odds
    overround    = Σ(1/odds) − 1
    fair_prob    = implied_prob / Σ(implied_prob)

    bias = 0.0
    if score in ANCHOR_SCORES:              bias += 0.25
    if score in TAIL_SCORES:                bias -= 0.20
    if model_probs and score in model_probs: bias += (fair_prob − model_p) * 3.0

    value_edge = model_p * odds − 1.0        # 每单位本金的期望收益，不是概率差
    est_payout_ratio = volume_share * odds
    kelly = ref_prob * odds                   # 多家逐家算，再取均值/总体标准差

    TRAP_HOT         ⇔ payout_r > payout_cap(0.96)
                       ∨ (score ∈ ANCHOR ∧ value_edge < −0.12
                          ∧ k_std > high_dispersion_threshold(0.08))
    DEFENSIVE_VALUE  ⇔ value_edge > 0.08 ∧ (bf_pnl < 0 ∨ k_std < 0.08*0.5 ∨ 两者都缺)
    TAIL_MISPRICING  ⇔ score ∈ TAIL ∧ model_p > fair_prob * 1.25

两个变量名沿用用户原文、含义容易被误读
--------------------------------------
* ``kelly_mean`` / ``kelly_std``：变量名沿用用户原文，实际算的是 ``ref_prob × 赔率``
  （期望返还倍数），**不是**凯利比例 ``(p·o−1)/(o−1)``。改名会让「与用户原文逐位
  相同」这件事失去可核对性，所以保留原名。
* ``value_edge``：是「每单位本金的期望收益」（``model_p·odds − 1``），**不是**
  「模型概率 − 公允概率」的概率差。同一个 0.08 在这两个量上差一个数量级。

三处必要修正（用户批准的范围，只有这三处）
----------------------------------------
1. **比分名**。用户代码写「其**他**」，全仓 31 项写「其**它**」（
   ``score_matrices.THIRTY_ONE_SCORES``），于是 ``score in TAIL_SCORES`` 对
   ``胜其它/平其它/负其它`` 三个桶恒为 False，长尾规则只剩 6 个数字比分能可能命中。
   本模块的集合一律用「其它」；``normalize_score`` 也把「其他」折成「其它」，
   调用方沿用旧写法时仍能命中。``4-3`` / ``3-4`` 不在竞彩 31 项内，保留在长尾集
   只为覆盖市场盘面（见 ``score_books.MarketBucketPolicy.keep_43_34``），单列在
   ``NON_JC31_TAIL_SCORES`` 说明。
2. **``multi_odds``（多家公司同比分赔率）当前抓取层没有**。
   ``okooo_mobile_cs._parse_cs_datatable`` 在聚合时就把逐家公司原值丢掉了
   （``out['books_avg'][header] = round(sum(values)/len(values), 4)``），只留均值。
   所以 ``multi_odds`` 是**可选输入**：给了就按家算 ``kelly`` 并给出均值/离散度；
   没给时 ``kelly_std`` 是 ``None``（不是 0.0），``evidence['multi_odds']`` 写
   ``'unavailable'``。绝不拿单家值冒充多家离散度。
3. **``DEFENSIVE_VALUE`` 的「两者都缺」那一支是恒真规则**。用户原判据里
   ``(bf_pnl is None and k_std is None)`` 在生产上恒真（逐比分成交量与多家赔率都
   拿不到），照抄会让每一个 ``value_edge > 0.08`` 的项都成「防守价值」。改为
   **要求至少一个真实证据**（``bf_pnl`` 有值 或 ``k_std`` 有值）；两者都缺时给
   ``NEUTRAL_NO_EVIDENCE``，``reason`` 点名缺的是哪几样。

一处判定顺序说明
----------------
用户原文给出三条判据但没有给出它们的先后（真实代码是 ``if/elif``，顺序决定
overlap 时取哪个标签）。本模块的顺序是 ``TRAP_HOT → TAIL_MISPRICING →
DEFENSIVE_VALUE → NEUTRAL_NO_EVIDENCE``，理由：``value_edge = model_p·odds − 1``
在长赔率项上会被赔率放大，一条满足 ``model_p > fair_prob × 1.25`` 的长尾几乎必然
也满足 ``value_edge > 0.08``；若把 ``DEFENSIVE_VALUE`` 排在前面，``TAIL_MISPRICING``
就永远拿不到标签——那正是本单要消灭的「恒不命中规则」。

依赖
----
核心计算是纯 Python（只用标准库），因为本模块会被
``scripts/build_single_file.py`` 内嵌进单文件版：内嵌运行时只保证标准库，
重依赖缺席时不能连累启动（与 ``okooo_api_sniffer`` 对 Playwright 的处理同一条理由）。
只有 ``to_frame`` 这个便利函数惰性导入 pandas，并降级成 ``list[dict]``。
"""
from __future__ import annotations

import math
from typing import Any

#: 标签常量（逐比分只打一个主标签，优先级见 ``LABEL_PRIORITY``）。
TRAP_HOT = 'TRAP_HOT'
DEFENSIVE_VALUE = 'DEFENSIVE_VALUE'
TAIL_MISPRICING = 'TAIL_MISPRICING'
NEUTRAL_NO_EVIDENCE = 'NEUTRAL_NO_EVIDENCE'
#: 没命中任何规则时的标签（不是「中性」，是「没有规则命中」）。
NO_LABEL = ''

#: 一次判定同时满足多条时取哪个（理由见模块 docstring 的「一处判定顺序说明」）。
LABEL_PRIORITY: tuple[str, ...] = (TRAP_HOT, TAIL_MISPRICING, DEFENSIVE_VALUE, NEUTRAL_NO_EVIDENCE)

#: 竞彩 31 项比分盘全集（与 ``score_matrices.THIRTY_ONE_SCORES`` 同集，顺序一致）。
#: 在这里抄一份是为了让本模块**不依赖** ``score_matrices``（后者会拉起
#: ``blade_deepseek_pipeline``，内嵌环境下多一层耦合）。两者同集由
#: ``tests/test_zero_sum_score.py::test_jc31_scores_match_score_matrices`` 钉住。
JC31_SCORES: tuple[str, ...] = (
    '1-0', '2-0', '2-1', '3-0', '3-1', '3-2',
    '4-0', '4-1', '4-2', '5-0', '5-1', '5-2', '胜其它',
    '0-0', '1-1', '2-2', '3-3', '平其它',
    '0-1', '0-2', '1-2', '0-3', '1-3', '2-3',
    '0-4', '1-4', '2-4', '0-5', '1-5', '2-5', '负其它',
)

#: ``JC31_SCORES`` 的集合视图（判定用）。
JC31_SET: frozenset[str] = frozenset(JC31_SCORES)

#: 大众锚定比分（用户原文，勿改）。
ANCHOR_SCORES: frozenset[str] = frozenset({
    '1-0', '2-0', '2-1', '3-0', '3-1', '0-0', '1-1', '2-2',
})

#: 长尾比分（用户原文的书写形式统一成「其它」）。``3-2/4-2/2-3/2-4`` 在竞彩 31 项内；
#: ``4-3/3-4`` 不在 31 项内，保留只为市场盘面口径。
TAIL_SCORES: frozenset[str] = frozenset({
    '胜其它', '平其它', '负其它',
    '3-2', '4-2', '2-3', '2-4',
    '4-3', '3-4',
})

#: 只作说明、不属于竞彩 31 项的比分（保留在 ``TAIL_SCORES`` 里但不能指望出现）。
NON_JC31_TAIL_SCORES: frozenset[str] = frozenset({'4-3', '3-4'})

#: 「其他」→「其它」的统一写法（``score_books`` 也承认两种写法，这里按 31 项口径归一）。
_OTHER_ALIASES: dict[str, str] = {
    '胜其他': '胜其它', '主胜其他': '胜其它', '主队其他': '胜其它', '主队其它': '胜其它',
    '平其他': '平其它', '平局其他': '平其它', '平局其它': '平其它',
    '负其他': '负其它', '客胜其他': '负其它', '客队其他': '负其它', '客队其它': '负其它',
}

#: 判定阈值（用户原文的三个数字；低离散度由高离散度 × 0.5 派生，不另立常数）。
PAYOUT_CAP_DEFAULT = 0.96           # payout_cap
HIGH_DISPERSION_DEFAULT = 0.08      # high_dispersion_threshold
LOW_DISPERSION_FACTOR = 0.5         # 用户原文：k_std < high_dispersion_threshold * 0.5
VALUE_EDGE_STRONG = 0.08            # DEFENSIVE_VALUE 的正期望门槛
VALUE_EDGE_TRAP = -0.12             # 锚定项被高估到这个程度才算诱盘
TAIL_MULTIPLE_DEFAULT = 1.25        # 长尾：模型概率达到公允价的 1.25 倍
ANCHOR_BIAS_DELTA = 0.25            # bias += 0.25（锚定项）
TAIL_BIAS_DELTA = -0.20             # bias -= 0.20（长尾项）
MODEL_DIVERGENCE_WEIGHT = 3.0       # bias += (fair_p − model_p) * 3.0


def _to_float(value: Any) -> float | None:
    """安全转 float：非数值/非有限值一律 None（不填 0 冒充缺失）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number


def normalize_score(score: Any) -> str:
    """比分键归一：``1:0`` / ``1：0`` / ``1 - 0`` → ``1-0``；「其他」→「其它」。"""
    text = str(score or '').strip()
    if not text:
        return ''
    if text in _OTHER_ALIASES:
        return _OTHER_ALIASES[text]
    return text.replace('：', '-').replace(':', '-').replace(' ', '')


def is_anchor(score: Any) -> bool:
    return normalize_score(score) in ANCHOR_SCORES


def is_tail(score: Any) -> bool:
    return normalize_score(score) in TAIL_SCORES


def is_jc31(score: Any) -> bool:
    return normalize_score(score) in JC31_SET


def population_std(values: list[float]) -> float | None:
    """总体标准差（ddof=0）；样本不足 2 个返回 None（单个报价没有「离散度」）。

    与 ``market_heat_shortfall._population_std`` 同一口径（ddof=0、不取整），
    也与 ``numpy.std`` 默认值同值。少于 2 个样本时**不能**返回 0.0：那会把
    「只有一家报价」说成「各家完全一致」，正好是这条信号最不该有的假象。
    """
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return float(variance ** 0.5)


def _bias_of(score: str, fair_prob: float, model_p: float | None) -> float:
    """用户原文三项：锚定 +0.25、长尾 −0.20、市场与模型的背离 ×3.0。

    第三项 ``(fair_p − model_p) * 3.0`` 是这段代码里唯一把「市场与模型背离」折进
    bias 的地方：市价高于模型（fair_p > model_p）说明该项被市场压得偏热。
    ``model_p`` 缺失时该项不加（用户原文条件是 ``if model_probs and score in model_probs``）。
    """
    bias = 0.0
    if score in ANCHOR_SCORES:
        bias += ANCHOR_BIAS_DELTA
    if score in TAIL_SCORES:
        bias += TAIL_BIAS_DELTA
    if model_p is not None:
        bias += (fair_prob - model_p) * MODEL_DIVERGENCE_WEIGHT
    return bias


def _per_book_odds(multi_odds_for_score: Any) -> list[float]:
    """把一家比分的多家报价拆成 ``[odds, ...]``（认 list/tuple 与 dict 两种形状）。"""
    if isinstance(multi_odds_for_score, dict):
        raw_items = list(multi_odds_for_score.values())
    elif isinstance(multi_odds_for_score, (list, tuple)):
        raw_items = list(multi_odds_for_score)
    else:
        return []
    odds: list[float] = []
    for item in raw_items:
        if isinstance(item, dict):
            item = item.get('odds', item.get('avg', item.get('value')))
        value = _to_float(item)
        if value is not None and value > 1.0:
            odds.append(value)
    return odds


def _unavailable(reason: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        'available': False,
        'reason': reason,
        'overround': None,
        'implied_sum': None,
        'scores': [],
        'counts': {},
        'evidence': {
            'multi_odds': 'unavailable',
            'payout': 'unavailable',
            'bf_pnl': 'unavailable',
        },
    }
    out.update(extra)
    return out


def analyze_zero_sum_scores(
    market_odds: Any = None,
    model_probs: Any = None,
    multi_odds: Any = None,
    volume_share: Any = None,
    bf_pnl: Any = None,
    *,
    payout_cap: float = PAYOUT_CAP_DEFAULT,
    high_dispersion_threshold: float = HIGH_DISPERSION_DEFAULT,
    value_edge_strong: float = VALUE_EDGE_STRONG,
    value_edge_trap: float = VALUE_EDGE_TRAP,
    tail_multiple: float = TAIL_MULTIPLE_DEFAULT,
    ref_prob_source: str = 'model',
) -> dict[str, Any]:
    """逐比分算零和信号 + 三类标签（公式照用户原文，见模块 docstring）。

    参数（后三个在生产链路上恒缺，如实标缺，不造数）::

        market_odds   {'1-0': 8.5, ...}        竞彩/市场比分赔率（唯一必需输入）
        model_probs   {'1-0': 0.12, ...}       模型（冻结 λ 泊松）逐比分概率
        multi_odds    {'1-0': [8.4, 8.6, ...]} 多家公司同比分赔率（当前抓取层没有）
        volume_share  {'1-0': 0.04, ...}       逐比分成交占比（全仓无来源）
        bf_pnl        {'1-0': -12000.0, ...}   逐比分必发盈亏（只有三向）

    ``ref_prob_source``：``kelly = ref_prob × odds`` 里的 ``ref_prob`` 取谁。
    ``'model'``（默认）= ``model_p``；``'fair'`` = ``fair_prob``。用户原文的赋值行
    不在本仓可见范围内，两种取法都能跑；``'fair'`` 会让 kelly 恒等于
    ``1/implied_sum``（常数），离散度只剩赔率本身的分歧，故默认取模型概率。

    返回::

        {
          'available': bool, 'reason': str,
          'overround': float, 'implied_sum': float,
          'scores': [ {score, odds, implied_prob, fair_prob, bias, model_p, value_edge,
                       est_payout_ratio, bf_pnl, kelly_mean, kelly_std, is_anchor,
                       is_tail, in_jc31, label, reason, evidence_missing}, ... ],
          'counts': {'TRAP_HOT': n, ...},
          'evidence': {'multi_odds': 'available'|'unavailable', ...},
          'params': {...},
        }

    零和恒等式：``fair_prob`` 在**输入的报价集合**上恒和为 1（1e-9），
    ``overround == Σ(1/odds) − 1``。市场赔率为空/全非法时 ``available=False``。
    """
    odds_in = market_odds if isinstance(market_odds, dict) else {}
    probs_in = model_probs if isinstance(model_probs, dict) else {}
    multi_in = multi_odds if isinstance(multi_odds, dict) else {}
    volume_in = volume_share if isinstance(volume_share, dict) else {}
    pnl_in = bf_pnl if isinstance(bf_pnl, dict) else {}

    # 四张按比分索引的输入都归一到同一套比分名，否则「胜其他 / 胜其它」这种写法
    # 差异会让证据明明在、却查不到。
    probs_by_score = {normalize_score(k): v for k, v in probs_in.items()}
    multi_by_score = {normalize_score(k): v for k, v in multi_in.items()}
    volume_by_score = {normalize_score(k): v for k, v in volume_in.items()}
    pnl_by_score = {normalize_score(k): v for k, v in pnl_in.items()}

    odds_by_score: dict[str, float] = {}
    for key, raw in odds_in.items():
        score = normalize_score(key)
        if not score:
            continue
        value = _to_float(raw)
        if value is None or value <= 1.0:
            continue
        odds_by_score.setdefault(score, value)
    if not odds_by_score:
        return _unavailable('no_usable_market_odds')

    implied = {score: 1.0 / odd for score, odd in odds_by_score.items()}
    implied_sum = sum(implied.values())
    if implied_sum <= 0:
        return _unavailable('implied_sum_not_positive')
    fair = {score: value / implied_sum for score, value in implied.items()}
    overround = implied_sum - 1.0

    low_dispersion = float(high_dispersion_threshold) * LOW_DISPERSION_FACTOR
    params = {
        'payout_cap': float(payout_cap),
        'high_dispersion_threshold': float(high_dispersion_threshold),
        'low_dispersion_threshold': low_dispersion,
        'value_edge_strong': float(value_edge_strong),
        'value_edge_trap': float(value_edge_trap),
        'tail_multiple': float(tail_multiple),
        'ref_prob_source': str(ref_prob_source),
    }

    rows: list[dict[str, Any]] = []
    counts = {TRAP_HOT: 0, DEFENSIVE_VALUE: 0, TAIL_MISPRICING: 0, NEUTRAL_NO_EVIDENCE: 0}
    any_multi = False
    any_payout = False
    any_pnl = False

    for score, odd in odds_by_score.items():
        fair_prob = fair[score]
        model_p = _to_float(probs_by_score.get(score))
        # 用户原文：value_edge = model_p * odds − 1.0（每单位本金的期望收益）
        value_edge = (model_p * odd - 1.0) if model_p is not None else None
        bias = _bias_of(score, fair_prob, model_p)
        ref_prob = fair_prob if ref_prob_source == 'fair' else model_p

        # ——— kelly：用户原文是 ref_prob × odds（期望返还倍数），多家逐家算 ———
        per_book = _per_book_odds(multi_by_score.get(score))
        kelly_values = [
            ref_prob * book_odd for book_odd in per_book
            if ref_prob is not None
        ]
        # 一家报价算不出「各家分歧」：样本 < 2 时既不算 multi 证据，也不给 0.0。
        kelly_std = population_std(kelly_values)
        if kelly_values:
            kelly_mean = sum(kelly_values) / len(kelly_values)
            kelly_source = 'multi_odds' if kelly_std is not None else 'single_book'
        else:
            kelly_mean = (ref_prob * odd) if ref_prob is not None else None
            kelly_source = 'single_book' if kelly_mean is not None else 'unavailable'
        if kelly_std is not None:
            any_multi = True

        # ——— 逐比分赔付压力：est_payout_ratio = volume_share × odds ———
        share = _to_float(volume_by_score.get(score))
        est_payout_ratio = (share * odd) if share is not None else None
        if est_payout_ratio is not None:
            any_payout = True

        score_pnl = _to_float(pnl_by_score.get(score))
        if score_pnl is not None:
            any_pnl = True

        anchor = score in ANCHOR_SCORES
        tail = score in TAIL_SCORES
        missing: list[str] = []
        if kelly_std is None:
            missing.append('multi_odds')
        if est_payout_ratio is None:
            missing.append('volume_share')
        if score_pnl is None:
            missing.append('bf_pnl')

        label = NO_LABEL
        reason = ''
        # 1) TRAP_HOT：用户原文两条路径
        if est_payout_ratio is not None and est_payout_ratio > payout_cap:
            label = TRAP_HOT
            reason = f'赔付压力 {est_payout_ratio:.4f} > payout_cap {payout_cap}'
        elif (
            anchor
            and value_edge is not None
            and value_edge < value_edge_trap
            and kelly_std is not None
            and kelly_std > high_dispersion_threshold
        ):
            label = TRAP_HOT
            reason = (
                f'锚定项被高估：value_edge {value_edge:+.4f} < {value_edge_trap} 且 '
                f'凯利离散度 {kelly_std:.4f} > {high_dispersion_threshold}'
            )
        # 2) TAIL_MISPRICING：用户原文 model_p > fair_prob × 1.25
        elif tail and model_p is not None and model_p > fair_prob * tail_multiple:
            label = TAIL_MISPRICING
            reason = (
                f'长尾误价：模型概率 {model_p:.4f} > 公允概率 {fair_prob:.4f} × {tail_multiple}'
            )
        # 3) DEFENSIVE_VALUE：value_edge > 0.08 且至少一个真实证据
        elif value_edge is not None and value_edge > value_edge_strong:
            if score_pnl is not None and score_pnl < 0:
                label = DEFENSIVE_VALUE
                reason = f'模型正期望 {value_edge:+.4f} 且庄家在该项盈亏为负（{score_pnl:.2f}）'
            elif kelly_std is not None and kelly_std < low_dispersion:
                label = DEFENSIVE_VALUE
                reason = (
                    f'模型正期望 {value_edge:+.4f} 且凯利离散度低'
                    f'（{kelly_std:.4f} < {low_dispersion:.4f}）'
                )
            elif kelly_std is None and score_pnl is None:
                # 用户原逻辑的第三支 `(bf_pnl 缺 ∧ k_std 缺)` 恒真 → 恒判防守价值。
                label = NEUTRAL_NO_EVIDENCE
                reason = (
                    '模型正期望 {edge:+.4f}，但三样证据全缺（{missing}），'
                    '按原逻辑会无条件判 DEFENSIVE_VALUE；本模块判证据不足'
                ).format(edge=value_edge, missing='、'.join(missing))
            # 证据有、但都不支持防守（盈亏不为负且离散度不低）→ 不打标签

        if label:
            counts[label] += 1
        rows.append({
            'score': score,
            'odds': odd,
            'implied_prob': 1.0 / odd,
            'fair_prob': fair_prob,
            'bias': bias,
            'model_p': model_p,
            'value_edge': value_edge,
            'est_payout_ratio': est_payout_ratio,
            'bf_pnl': score_pnl,
            'kelly_mean': kelly_mean,
            'kelly_std': kelly_std,
            'kelly_source': kelly_source,
            'is_anchor': anchor,
            'is_tail': tail,
            'in_jc31': score in JC31_SET,
            'label': label,
            'reason': reason,
            'evidence_missing': missing,
        })

    return {
        'available': True,
        'reason': '',
        'overround': overround,
        'implied_sum': implied_sum,
        'scores': rows,
        'counts': counts,
        'evidence': {
            'multi_odds': 'available' if any_multi else 'unavailable',
            'payout': 'available' if any_payout else 'unavailable',
            'bf_pnl': 'available' if any_pnl else 'unavailable',
        },
        'params': params,
    }


def aggregate_match_features(result: Any) -> dict[str, float | int]:
    """把逐比分信号聚合成比赛级特征（前缀 ``zs_``）。

    逐比分行**不能**直接进梯度模型：``blade_ml_engine`` 的训练/预测是**比赛级 λ
    回归**（``_extract_training_rows`` 只收 ``lam_h/lam_a/ou_line/ah_line →
    home_goals/away_goals``，``_predict_lambdas_from_bundle`` 也只吃那四列），
    混进比分维度会与既有特征矩阵冲突。所以这里只产出**比赛级标量**，
    由 app 写进 ``feature_vector``（落 SQLite ``match_features``，与 ``fund_*``
    同一条通道），本轮不进模型训练矩阵。

    ``available`` 为假时返回空 dict：一个 ``zs_*`` 键都不写。调用方不得把
    缺失写成 0——``ensure_feature_columns`` 会按需扩列，写 0 等于把「没抓到」
    训练成「overround 真的是 0」。
    """
    if not isinstance(result, dict) or not result.get('available'):
        return {}
    rows = [row for row in (result.get('scores') or []) if isinstance(row, dict)]
    counts = result.get('counts') or {}
    evidence = result.get('evidence') or {}

    biases = [row['bias'] for row in rows if row.get('bias') is not None]
    edges = [row['value_edge'] for row in rows if row.get('value_edge') is not None]
    anchor_fair_sum = sum(
        row['fair_prob'] for row in rows
        if row.get('is_anchor') and row.get('fair_prob') is not None
    )
    tail_fair_sum = sum(
        row['fair_prob'] for row in rows
        if row.get('is_tail') and row.get('fair_prob') is not None
    )

    features: dict[str, float | int] = {
        'zs_overround': round(float(result['overround']), 9),
        'zs_trap_hot_n': int(counts.get(TRAP_HOT, 0) or 0),
        'zs_defensive_value_n': int(counts.get(DEFENSIVE_VALUE, 0) or 0),
        'zs_tail_mispricing_n': int(counts.get(TAIL_MISPRICING, 0) or 0),
        'zs_neutral_no_evidence_n': int(counts.get(NEUTRAL_NO_EVIDENCE, 0) or 0),
        'zs_anchor_fair_prob_sum': round(anchor_fair_sum, 9),
        'zs_tail_fair_prob_sum': round(tail_fair_sum, 9),
        'zs_evidence_multi_odds': 1 if evidence.get('multi_odds') == 'available' else 0,
        'zs_evidence_payout': 1 if evidence.get('payout') == 'available' else 0,
        'zs_evidence_bf_pnl': 1 if evidence.get('bf_pnl') == 'available' else 0,
    }
    if biases:
        features['zs_bias_mean'] = round(sum(biases) / len(biases), 6)
        features['zs_bias_max'] = round(max(biases), 6)
        features['zs_bias_min'] = round(min(biases), 6)
    if edges:
        # 「最大正期望」：全为负时如实给最大的那个（负值），不夹到 0 假装有边际。
        features['zs_top_value_edge'] = round(max(edges), 6)
    return features


def to_frame(result: Any) -> Any:
    """逐比分行 → ``pandas.DataFrame``；pandas 缺席时降级成 ``list[dict]``。

    只有这个便利函数碰 pandas，且是函数内惰性导入：内嵌运行时没装 pandas 时
    依旧能算、能聚合，只是拿不到 DataFrame。
    """
    rows = list((result or {}).get('scores') or []) if isinstance(result, dict) else []
    try:
        import pandas as pd
    except Exception:  # noqa: BLE001 - 降级而不是让调用方跟着崩
        return rows
    return pd.DataFrame(rows)
