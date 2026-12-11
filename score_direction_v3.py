"""核心判别逻辑 v3（用户 2026-12-10 14:24 逐字给定实现）。

来源：`internal/2026-12-10-attribution-rules-v3.md` §0。

## 逐字照搬的范围

函数名、公式、常量、`round(..., 4)`、`dataclass` 字段照用户原文。
差异集中在**平局保护**这条线，逐条列在下面「与原文的差异」一节。

## 为什么不许有默认值（实测，不是洁癖）

用原文那个默认值常量跑静态矩阵时，计数固定，实测：

    avg_dev = (3.30 + 5.26 + 5.69) / 3 = 4.75
    胜: 9 + (3.30-4.75)*0.35 + (5-4)*0.15 = 8.6425
    平: 4 + 1.2                            = 5.2000
    负: 9 + (5.69-4.75)*0.35 + (3-6)*0.15 = 8.8790

`max` 恒为「负」；`|胜−负| = 0.2365 ≤ 0.35`，所以 `draw_balance_hint=True`
时恒为「平」。**只传默认值 = 每场恒判同一方向，零判别力。** 任何默认值都是
一个静默的常量退路口，所以整块删除而不是「保留当降级用」。

同理，`short_matrix` / `hot_matrix` 若用静态 31 项目录，`combined_sum` 恒为
胜9/平4/负9：本场真实项数必须由调用方传入（见 `per_match_matrices`）。
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

#: 三个方向，顺序即并列时的输出次序（与用户原文一致）。
DIRECTIONS: tuple[str, str, str] = ("胜", "平", "负")

#: 市短 31 项目录的矩阵视图（**静态基线**，只作结构输出与测试对照）。
#: 生产调用**不得**把它传给 `compare_short_vs_hot_counts`（见 `per_match_matrices`）。
SHORT_SCORES: dict[str, list[str]] = {
    "胜": ["3-1", "4-0", "4-1", "4-2"],
    "平": ["0-0", "1-1"],
    "负": ["0-1", "0-2", "0-3", "0-4", "1-4", "2-4"],
}

#: 市热 31 项目录的矩阵视图（同上，静态基线）。
HOT_SCORES: dict[str, list[str]] = {
    "胜": ["1-0", "2-0", "2-1", "3-0", "3-2"],
    "平": ["2-2", "3-3"],
    "负": ["1-2", "1-3", "2-3"],
}

DRAW_SPECIFIC_SCORES: list[str] = ["0-0", "1-1", "2-2", "3-3"]
DRAW_OTHER_SCORE: str = "平其它"

# --------------------------------------------------------------------------- #
# 本场标定（用户 2026-12-11：参数一律由本场分布现算，不留固定刻度）
# --------------------------------------------------------------------------- #
# 历史：这一段曾是 ALPHA_DRAW_SCARCITY=0.35 / TAU_BALANCE=1.60 /
# BETA_DRAW_PROTECT=8.71 / GAMMA1_ATTACK=0.90 / GAMMA2_DM_DRAW=0.22 /
# LAMBDA_TOTAL_BASELINE=2.60 六个模块级常量；得分里另有 0.35/0.15 固定系数与
# 1.2/0.4 二值项；判侧另有 0.5 与 2 两个绝对刻度。它们全部与场次无关——同一组
# 数在普遍压赔的场次与全盘放水的场次上给出同一个结论。按用户要求**整段删除**，
# 改为下面四个标定函数。共同约定：标不出就 ``available=False`` + 点名缺什么，
# 由上游标 degraded，任何一处都不回落默认值。

#: 两个分位阶，都是**秩位比例**（维度无关），不是赔率/进球/项数刻度。
#: 对场次尺度不敏感：全盘压赔与全盘放水的场次各按自己的排序取同一秩位。
#: * CALIB_QUANTILE（下四分位）：胶着带宽 τ 取本场三臂两两差距里**最紧那一档**。
#: * SIDE_QUANTILE（上四分位）：判侧两轴要**排在最前那一档**才算显著；
#:   取中位会让三向里恰有一半「达标」，判别力最差。
CALIB_QUANTILE = 0.25
SIDE_QUANTILE = 0.75

#: 标定所需的最少样本数（三个方向都要在场）。
MIN_CALIBRATION_SAMPLES = 3

#: 方向得分合成的三轴，与用户 2026-12-10 的综合口径一一对应：
#:
#: * `combined`  —— 该方向「市短项数 + 市热项数」（同向和）；
#: * `deviation` —— 该方向全部有价比分的均 |Δ|；
#: * `struct`    —— 该方向「市热项数 − 市短项数」。
#:
#: ## 三轴**不等权**，权重由本场离散度决定
#:
#: 等权平均会让一根几乎不动的轴拿到与主信号同样的票——`combined` 在 31 项齐全的
#: 场次上三向固定 13/5/13，它的"变化"只是目录形状，不该与偏离度平分权重。
#:
#: 所以每根轴的权重取**本场三向标准差占比**：
#:
#:     w_k = std_k / Σ_j std_j        （std 为本场该轴在三向上的总体标准差）
#:
#: 本场某轴完全不动时 std=0 → w=0，它自然不参与合成；这不是「偷偷剔掉」，
#: 权重与留痕里都写着（`axis_weights` / `combined_std_ratio`）。若三轴全退化，
#: 才是「本场无判别信息」→ available=False。
#:
#: `combined` 的权重因此是**本场量出来的**，不是常量：31 项齐全的场次里它的
#: std 与偏离度的 std 之比会写在 `combined_std_ratio` 里，读者能看见它占了多少。
MODEL_AXES: tuple[str, ...] = ('combined', 'deviation', 'struct')


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _pstdev(values: Sequence[float]) -> float:
    """总体标准差（本场就是全部样本，不做无偏修正）。"""
    if not values:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def _quantile(values: Sequence[float], q: float) -> float:
    """线性插值分位数（与 numpy 默认 method='linear' 同形）。"""
    ordered = sorted(float(v) for v in values)
    if not ordered:
        raise ValueError('empty')
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def _pool_mean_goals(short_matrix: Any, hot_matrix: Any) -> float | None:
    """本场候选池（市短∪市热）比分的平均总进球，供 G_attack 作对数基准。

    用本场自己的比分构成作基准，「λ 相对本场这批比分偏高还是偏低」场次之间
    才可比（固定基准 2.60 做不到）。
    """
    totals: list[float] = []
    for matrix in (short_matrix, hot_matrix):
        if not isinstance(matrix, Mapping):
            continue
        for scores in matrix.values():
            for score in (scores or []):
                parts = str(score or '').replace('：', '-').replace(':', '-').split('-')
                if len(parts) != 2:
                    continue
                try:
                    totals.append(float(int(parts[0]) + int(parts[1])))
                except (TypeError, ValueError):
                    continue
    return _mean(totals) if totals else None


def calibrate_direction_model(comparison: Mapping[str, Mapping[str, Any]],
                              metrics_map: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    """本场三向得分：统计量在**本场三向内部**标准化后取指数。

        z_k(d) = (x_k(d) − 本场三向均值_k) / 本场三向标准差_k
        w_k    = 本场三向标准差_k / Σ_j 本场三向标准差_j      ← 权重随本场变
        S(d)   = exp( Σ_k w_k · z_k(d) ),  k ∈ {combined, deviation, struct}

    得分因此是「本场三向里的相对位置」，中位方向约等于 1、**无量纲**。没有
    「1 分等于多少进球/多少元赔率」的换算——本场之外无意义，这是设计。

    * **恒正**：exp(·) > 0，S_draw,raw 天然为正，乘性补偿 S_raw·C_draw 才有定义。
    * **三轴不等权**：权重 = 本场该轴三向标准差占比，所以几乎不动的那根轴拿不到
      与主信号同样的票。`combined` 在 31 项齐全时三向固定 13/5/13，它的权重因此
      由本场实测的离散度给出，并留痕在 `combined_std_ratio` 里。
    * **退化即无判别力**：某轴本场三向标准差为 0 → 权重 0（留痕 excluded）；
      三轴全退化 → available=False，上游判「未定」。

    B_draw 是结构轴（市热−市短项数差）在平局这一臂的偏移：exp(z)−1。结构轴
    退化时这根轴不进模型，贡献为 0，留痕 struct_excluded 写明（区分「本场没有
    结构信号」与「结构信号恰好为零」）。
    """
    missing: list[str] = []
    raw: dict[str, dict[str, float]] = {'combined': {}, 'deviation': {}, 'struct': {}}
    for d in DIRECTIONS:
        entry = comparison.get(d) if isinstance(comparison.get(d), Mapping) else None
        metric = metrics_map.get(d) if isinstance(metrics_map.get(d), Mapping) else None
        if entry is None or metric is None:
            missing.append(f'{d}.combined_sum/deviation')
            continue
        raw['combined'][d] = float(entry.get('combined_sum') or 0)
        raw['deviation'][d] = float(metric.get('deviation') or 0.0)
        raw['struct'][d] = float(entry.get('hot_minus_short') or 0)
    base = {'available': False, 'missing': missing, 'stats': {}, 'z': {},
            'scores': {d: None for d in DIRECTIONS}, 'excluded': [], 'relative': {},
            'b_draw': None, 'b_draw_missing': missing, 'struct_excluded': False,
            'axes': list(MODEL_AXES),
            'unit': '本场三向相对位置（无量纲，中位方向≈1）',
            'formula': 'S(d)=exp(mean_k z_k)，z_k=(x_k−本场三向均值_k)/本场三向标准差_k'}
    if missing:
        return base

    stats: dict[str, dict[str, Any]] = {}
    excluded: list[str] = []
    for name, values in raw.items():
        mean = _mean(list(values.values()))
        std = _pstdev(list(values.values()))
        stats[name] = {'mean': round(mean, 6), 'std': round(std, 6), 'used': std > 0.0}
        if std <= 0.0:
            excluded.append(name)
    if not any(stats[name]['used'] for name in MODEL_AXES):
        return {**base,
                'missing': ['三向统计量退化(combined/deviation 本场标准差全为 0)'],
                'stats': stats, 'excluded': excluded,
                'b_draw_missing': ['B_draw(本场三向无区分力)'],
                'struct_excluded': 'struct' in excluded}

    z: dict[str, dict[str, float]] = {}
    for d in DIRECTIONS:
        z[d] = {}
        for name, values in raw.items():
            if stats[name]['used']:
                z[d][name] = (values[d] - stats[name]['mean']) / stats[name]['std']

    # 权重 = 本场该轴三向标准差占比；std=0 的轴权重为 0（不是被静默剔除）。
    used_axes = [name for name in MODEL_AXES if stats[name]['used']]
    total_std = sum(stats[name]['std'] for name in used_axes)
    axis_weights = {
        name: (round(stats[name]['std'] / total_std, 6) if total_std > 0 else 0.0)
        for name in MODEL_AXES
    }
    # `combined` 与本场主信号（deviation）的离散度之比：显式写出来，供读者核对
    # 「目录形状那根轴到底占了多少」。
    dev_std = stats['deviation']['std']
    combined_std_ratio = (round(stats['combined']['std'] / dev_std, 6)
                          if dev_std > 0 else None)

    scores: dict[str, float | None] = {}
    relative: dict[str, float | None] = {}
    for d in DIRECTIONS:
        parts = [(z[d][name], axis_weights[name]) for name in used_axes if name in z[d]]
        weight_sum = sum(w for _v, w in parts)
        rel = (round(sum(v * w for v, w in parts) / weight_sum, 6)
               if parts and weight_sum > 0 else None)
        relative[d] = rel
        scores[d] = round(math.exp(rel), 4) if rel is not None else None

    if not stats['struct']['used']:
        b_draw: float | None = 0.0
        b_draw_missing: list[str] = []
    elif relative['平'] is None:
        b_draw = None
        b_draw_missing = ['B_draw(平向相对位置不可算)']
    else:
        b_draw = round(math.exp(z['平']['struct']) - 1, 4)
        b_draw_missing = []

    return {**base,
            'available': all(v is not None for v in scores.values()),
            'missing': missing,
            'stats': stats,
            'z': {d: {k: round(v, 6) for k, v in z[d].items()} for d in z},
            'scores': scores,
            'axis_weights': axis_weights,
            'combined_std_ratio': combined_std_ratio,
            'excluded': excluded,
            'relative': relative,
            'b_draw': b_draw,
            'b_draw_missing': b_draw_missing,
            'struct_excluded': 'struct' in excluded}


def calibrate_side_thresholds(comparison: Mapping[str, Mapping[str, Any]],
                              metrics_map: Mapping[str, Mapping[str, float]]) -> dict[str, Any]:
    """判侧两轴的门槛，**每根轴都用本场自己的分布**。

    历史判据 ``dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2`` 两条都是与场次
    无关的绝对刻度。同一个 +0.5 的「偏离度高出均值」，在普遍压赔的场次上只是
    中位水平，在全盘放水的场次上已是全场最强信号。

    * **偏离度轴**：本方向全部有价比分的 |Δ|，门槛取其**上四分位**
      （`dev_caliber='within_direction'`）。判据是该方向平均 |Δ| 严格大于它
      自己的上四分位——折价整体偏深，不是被个别比分拉着。逐比分 |Δ| 不齐
      （任一方向少于 2 项）时**整场**退成第二档：样本换成三向 deviation
      （每方向一个数），门槛取三者上四分位（`dev_caliber='three_way'`）。
      一档判定只用一个口径。
    * **项数轴**：三向「市短项数 − 市热项数」的上四分位。

    两轴均「严格大于」：分位常等于某方向的值，并列者都不达标（两向并列说明
    本场这两轴分不出侧别，不是「都算显著」）。
    """
    missing: list[str] = []
    deviation: dict[str, float] = {}
    per_direction: dict[str, list[float]] = {}
    count_gap: dict[str, float] = {}
    for d in DIRECTIONS:
        entry = comparison.get(d) if isinstance(comparison.get(d), Mapping) else None
        metric = metrics_map.get(d) if isinstance(metrics_map.get(d), Mapping) else None
        if entry is None or metric is None:
            missing.append(f'{d}.deviation/项数')
            continue
        deviation[d] = float(metric.get('deviation') or 0.0)
        count_gap[d] = (float(entry.get('short_count') or 0)
                        - float(entry.get('hot_count') or 0))
        values = metric.get('abs_deltas')
        if isinstance(values, (list, tuple)):
            cleaned = [float(v) for v in values
                       if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if len(cleaned) >= 2:
                per_direction[d] = cleaned
    if missing:
        return {'available': False, 'missing': missing, 'dev_bar': {}, 'dev_caliber': '',
                'count_gap': {}, 'count_threshold': None, 'quantile': SIDE_QUANTILE}

    if len(per_direction) == len(DIRECTIONS):
        dev_caliber = 'within_direction'
        dev_bar = {d: round(_quantile(per_direction[d], SIDE_QUANTILE), 6)
                   for d in DIRECTIONS}
    else:
        dev_caliber = 'three_way'
        if len(deviation) < MIN_CALIBRATION_SAMPLES:
            dev_bar = {}
            missing.append(f'偏离度轴不可标定（三向样本 {len(deviation)} < {MIN_CALIBRATION_SAMPLES}）')
        elif _pstdev(list(deviation.values())) <= 0:
            dev_bar = {}
            missing.append('偏离度轴不可标定（本场三向偏离度全相等）')
        else:
            bar = round(_quantile(list(deviation.values()), SIDE_QUANTILE), 6)
            dev_bar = {d: bar for d in DIRECTIONS}

    if len(count_gap) < MIN_CALIBRATION_SAMPLES:
        count_threshold = None
        missing.append(f'项数轴不可标定（三向样本 {len(count_gap)} < {MIN_CALIBRATION_SAMPLES}）')
    elif _pstdev(list(count_gap.values())) <= 0:
        count_threshold = None
        missing.append('项数轴不可标定（本场三向短热项数差全相等）')
    else:
        count_threshold = round(_quantile(list(count_gap.values()), SIDE_QUANTILE), 6)

    return {
        'available': bool(dev_bar) or count_threshold is not None,
        'missing': missing,
        'dev_bar': dev_bar,
        'dev_caliber': dev_caliber,
        'deviation': {d: round(v, 6) for d, v in deviation.items()},
        'count_gap': {d: int(v) for d, v in count_gap.items()},
        'count_threshold': count_threshold,
        'quantile': SIDE_QUANTILE,
        'rule': ('偏离度轴=本方向上四分位 |Δ|（逐比分不齐时退到三向 deviation）；'
                 '项数轴=三向短热项数差的上四分位；两轴均「严格大于」'),
    }


def calibrate_draw_params(
    *,
    s_win: Any,
    s_loss: Any,
    s_draw_raw: Any,
    n_draw: Any,
    n_win: Any,
    n_loss: Any,
    b_draw: Any,
    deviation_win: Any,
    deviation_draw: Any,
    deviation_loss: Any,
    sigma_draw_abs: Any,
    struct_spread: Any,
    lambda_total: Any = None,
    pool_mean_goals: Any = None,
) -> dict[str, Any]:
    """平局保护四式与分流式的五个参数，全部由本场分布给出。

    ## α —— 平局折价深度相对本场三向平均的位置

        α = max(0, dev_平 / mean(dev_胜,dev_平,dev_负) − 1)
        C_draw = 1 + α·ln(1 + R)，R = N̄_non-draw / N_draw

    补偿的是「平局只有 4~5 个具体比分」：项数少、均值不稳，需按本场相对位置补
    一次。它无量纲——赔率整体平移/缩放不改变它；但非线性保序变换（|Δ| → |Δ|²，
    次序不变、间距全变）必然改变它。max(0,·) 是补偿的方向约束（只能加不能减），
    触界时留痕 alpha_at_lower_bound。

    ## τ —— 本场三臂两两差距的下四分位

        τ = quantile(|S_胜−S_平|, |S_平−S_负|, |S_胜−S_负| ; 0.25)

    「多紧才算胶着」只能由本场这三臂自己说。取下四分位而非中位：胶着按定义是
    最紧的那一批场次，中位会把一半场次算进保护带。

    ## β —— 满档增益（`Δ_wl = 0` 处的增益），等于本场缺口

    历史实现是固定 β=8.71（语料网格解出的中位）。逐场标定的第一版取
    `β = 缺口 / W(τ)`，语义是「在保护带边界处追平」；但 `W` 随 Δ 单调递减，
    `Δ < τ` 时 `W > W(τ)`，增益因此**超过**缺口、平局越过领先臂。实测 1000 组
    网格上 725 个可判场里 598 场判「平」（82%），与真实平局率 25~27% 严重偏离。

    现在取 **β = 缺口 / W(Δ_wl=0)**。`W(0) = 1`，所以 β 就等于缺口：
    最紧的场次（Δ_wl→0）正好追平领先臂，Δ 越大越低于领先臂，**不越过**。

    分母**必须**是 Δ_wl=0 那个点。除以 `W(Δ=τ)=exp(−1/2)≈0.6065` 会把 β 放大
    1.649 倍（实测缺口 1.057 → β 1.743 而不是 1.057），带内必然过冲、
    方向塌向「平」——那正是先前 82% 判平的那条路。

    缺口 ≤ 0（平局基础分已不低于领先臂）时 β = 0，留痕 `beta_at_lower_bound`。

    ## γ1 / γ2 —— 以**平向逐比分 |Δ|** 的离散度为换算单位

        γ1 = σ_d / ln(1 + E_pool)，γ2 = σ_d / σ_struct
        σ_d = pstdev(平向逐比分 |Δ| 列表)

    σ_d 是平局这批比分自己的折价离散度，E_pool 是本场候选池平均总进球，
    σ_struct 是三向短热项数差的离散度。把同一场每个 |Δ| 乘 k（保序变换）时
    σ_d 乘 k、另两个量不变，于是两个 γ 同乘 k —— 这证明它们由本场分布算出。

    **缺 `abs_deltas` 时不可标定**：早先版本退到「三向 deviation 的标准差」，
    但那是每方向一个均值（3 个点），与「平局这批比分多分散」不是同一个分布。
    契约要求调用方给 `abs_deltas`（`per_match_dir_metrics` 与
    `score_discrimination_report.direction_metrics` 都已产出），给不出就报缺。
    """
    params: dict[str, Any] = {'alpha': None, 'tau': None, 'beta': None,
                              'gamma1': None, 'gamma2': None, 'lambda_baseline': None}
    missing: list[str] = []
    detail: dict[str, Any] = {'alpha_at_lower_bound': False,
                              'beta_at_lower_bound': False}

    win = _finite(s_win)
    loss = _finite(s_loss)
    draw = _finite(s_draw_raw)
    nd = _finite(n_draw)
    nw = _finite(n_win)
    nl = _finite(n_loss)
    dv_w = _finite(deviation_win)
    dv_d = _finite(deviation_draw)
    dv_l = _finite(deviation_loss)

    # ---- α ----
    if nd is None or nw is None or nl is None or nd <= 0:
        missing.append(DRAW_MATH_MISSING['N_draw'] + '（α 的项数比无定义）')
    elif nw <= 0 or nl <= 0:
        missing.append(DRAW_MATH_MISSING['Nbar_non_draw'] + '（α 的项数比无定义）')
    elif None in (dv_w, dv_d, dv_l):
        missing.append('α(三向偏离度缺失，平向相对深度无基准)')
    elif (dv_w + dv_d + dv_l) <= 0:
        missing.append('α(本场三向偏离度之和为 0，相对深度无定义)')
    else:
        mean_dev = (dv_w + dv_d + dv_l) / 3
        ratio = ((nw + nl) / 2) / nd
        log_term = math.log(1 + ratio)
        relative = dv_d / mean_dev - 1
        if not math.isfinite(relative):
            missing.append('α(相对深度非有限)')
        else:
            if relative < 0:
                relative = 0.0
                detail['alpha_at_lower_bound'] = True
            params['alpha'] = round(relative, 6)
            detail['c_draw_from_alpha'] = round(1 + relative * log_term, 6)
            detail['n_ratio'] = round(ratio, 6)
            detail['draw_dev_relative'] = round(dv_d / mean_dev, 6)

    # ---- τ ----
    if None in (win, loss, draw):
        missing.append('τ(三臂得分缺失，胶着带宽无本场尺度)')
    else:
        pairwise = [abs(win - draw), abs(draw - loss), abs(win - loss)]
        detail['pairwise_gaps'] = [round(v, 6) for v in pairwise]
        tau = _quantile(pairwise, CALIB_QUANTILE)
        if tau <= 0:
            missing.append('τ(三臂两两差距为 0，胶着带宽无定义)')
        else:
            params['tau'] = round(tau, 6)

    # ---- β ----
    b = _finite(b_draw)
    if params['alpha'] is None or params['tau'] is None:
        missing.append('β(需 α/τ 同时可标定)')
    elif None in (win, loss, draw):
        missing.append('β(三臂得分缺失)')
    elif b is None:
        missing.append('β(B_draw 不可标定)')
    else:
        gap = max(win, loss) - draw * detail['c_draw_from_alpha'] - b
        detail['gap_at_boundary'] = round(gap, 6)
        if not math.isfinite(gap):
            missing.append('β(缺口非有限)')
        elif gap <= 0:
            params['beta'] = 0.0
            detail['beta_at_lower_bound'] = True
        else:
            # 满档点取 **Δ_wl = 0**：那里 W=1，增益 = β = 缺口，正好追平、不越过。
            #
            # 不能除以 W(Δ=τ)：W 随 Δ 单调递减，除以 W(τ)≈0.6065 会把 β 放大
            # 1.649 倍（实测 gap 1.057 → β 1.743 而非 1.057），带内必然过冲、
            # 方向塌向「平」。分母必须用 W(0)=1 那个点。
            w_at_full = draw_balance_weight(0.0, params['tau'])
            if not w_at_full['available'] or w_at_full['w_balance'] <= 0:
                missing.append('β(W(Δ=0)=0 或不可算，缺口无法折算成增益)')
            else:
                beta = gap / w_at_full['w_balance']
                detail['w_at_full'] = w_at_full['w_balance']
                if not math.isfinite(beta):
                    missing.append('β(非有限)')
                else:
                    params['beta'] = round(beta, 6)

    # ---- γ1 / γ2 ----
    sigma = _finite(sigma_draw_abs)
    e_pool = _finite(pool_mean_goals)
    spread = _finite(struct_spread)
    if sigma is None or sigma <= 0:
        missing.append('γ1/γ2(本场平向逐比分 |Δ| 离散度缺失或为 0)')
    else:
        if e_pool is None or e_pool <= 0:
            missing.append('γ1(本场候选池平均总进球缺失或非正)')
        else:
            params['gamma1'] = round(sigma / math.log(1 + e_pool), 6)
            params['lambda_baseline'] = round(e_pool, 6)
        if spread is None or spread <= 0:
            missing.append('γ2(本场三向短热项数差离散度为 0，折不出赔率单位)')
        else:
            params['gamma2'] = round(sigma / spread, 6)

    lam = _finite(lambda_total)
    if lam is not None and params['lambda_baseline'] is not None:
        detail['g_attack'] = round(math.log(lam / params['lambda_baseline']), 6)

    available = all(params[k] is not None
                    for k in ('alpha', 'tau', 'beta', 'gamma1', 'gamma2'))
    return {**params, 'available': available, 'missing': missing, 'detail': detail}


def choose_direction(candidates: Mapping[str, Any]) -> dict[str, Any]:
    """三向得分 → 唯一方向；**并列时返回 None + 并列者清单**。

    历史实现是 max(DIRECTIONS, key=...)：三向并列时按 DIRECTIONS 的书写次序取
    第一个（胜 > 平 > 负）——「并列就判胜」，一个与场次无关的隐式优先级。现在
    并列显式报出来，由上游判「未定」并在留痕里点名并列者。
    """
    values = {d: _finite(candidates.get(d)) for d in DIRECTIONS}
    usable = {d: v for d, v in values.items() if v is not None}
    if not usable:
        return {'direction': None, 'tied': [], 'values': values, 'top': None,
                'missing': ['三向得分全部不可判']}
    top = max(usable.values())
    tied = [d for d in DIRECTIONS if usable.get(d) is not None and usable[d] == top]
    if len(tied) > 1:
        return {'direction': None, 'tied': tied, 'values': values, 'top': top,
                'missing': []}
    return {'direction': tied[0], 'tied': [], 'values': values, 'top': top,
            'missing': []}


#: 「未定」是方向判定给不出的确定值，不是第四个方向。
#: 调用方必须把它与胜/平/负区分对待：池不收窄、候选交回上层。
DIRECTION_UNDECIDED = "未定"


@dataclass
class DirectionAssessment:
    direction: str
    short_count: int
    hot_count: int
    combined_count: int
    signed_diff: float
    deviation: float
    count_diff_hot_minus_short: int
    direction_profile: str
    score_for_direction: float


@dataclass
class IdentificationResult:
    predicted_direction: str
    direction_reason: str
    likely_matrix: str
    matrix_reason: str
    draw_sub_pool: list[str] | None
    direction_assessments: dict[str, dict]
    matrix_comparison: dict[str, dict]
    # ---- 以下是本模块在原文之外**只增不改**的留痕字段 ----
    #: 是否走了「指标缺失」的降级路径（True 时 `predicted_direction` 必为「未定」）。
    degraded: bool = False
    #: 缺失明细，逐项写成 `'胜.signed_diff'` 这种可定位的形式。
    missing: list[str] | None = None
    #: 平局保护的完整读数（**只有** `draw_protection` 一个键：这是渲染层契约）。
    hints: dict[str, Any] | None = None
    #: 本场标定依据（得分模型 / 判侧阈值）。与 `hints` 分开：`hints` 是渲染层逐场
    #: 回显契约，`calibration` 是「这个结论由哪几个本场统计量算出」的追溯面。
    calibration: dict[str, Any] | None = None


def _finite(value: Any) -> float | None:
    """转成有限 float；None / 非数 / NaN / inf 一律视为「缺失」。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def compare_short_vs_hot_counts(
    short_matrix: Mapping[str, Sequence[str]],
    hot_matrix: Mapping[str, Sequence[str]],
) -> dict[str, dict]:
    """对比市短与市热在胜、平、负各方向的数量及两矩阵同向数量之和。

    与用户原文的差别：两个参数**必填、无默认值**。原文默认取静态 31 项目录，
    那样 `combined_sum` 恒为 胜9/平4/负9、逐场不变（零判别力）。生产调用必须
    传本场实际分组矩阵，见 `per_match_matrices`。
    """
    comparison: dict[str, dict] = {}
    for d in DIRECTIONS:
        s_cnt = len(short_matrix.get(d, []))
        h_cnt = len(hot_matrix.get(d, []))
        comparison[d] = {
            "short_count": s_cnt,
            "hot_count": h_cnt,
            "combined_sum": s_cnt + h_cnt,
            "short_minus_hot": s_cnt - h_cnt,
            "hot_minus_short": h_cnt - s_cnt,
        }
    return comparison


def _build_direction_profile(
    direction: str,
    short_cnt: int,
    hot_cnt: int,
    signed_diff: float,
    deviation: float,
    avg_deviation: float,
    model: Mapping[str, Any] | None = None,
) -> tuple[str, float | None]:
    """某方向的综合得分，**只来自本场标定**（见 `calibrate_direction_model`）。

    历史：这里曾是 ``combined * 1.0 + dev_delta * 0.35 + (hot_cnt - short_cnt)
    * 0.15``，平局分支另有 ``1.2 / 0.4`` 二值项。前两者是与场次无关的固定系数，
    后者只看 ``dev_delta`` 的符号——同一个「偏离度高出均值」在任何场次上加同样
    的分，平局分支更是两段常数加一次跳变。全部删除。

    ``model`` 缺席或本场无判别信息时返回 ``None``，调用方据此判「未定」。
    """
    combined = short_cnt + hot_cnt

    if not isinstance(model, Mapping) or not model.get('available'):
        return (f'{direction}向：本场标定不可用，得分不可判定', None)
    score = model['scores'].get(direction)
    if score is None:
        return (f'{direction}向：本场标定未给出得分', None)

    if direction == "平":
        profile = (
            f"平局少比分专项(具体4项+{DRAW_OTHER_SCORE})｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
            f"均差{signed_diff:+.2f},偏离度{deviation:.2f}｜本场相对位置"
        )
        return profile, round(float(score), 4)

    dev_delta = deviation - avg_deviation
    if dev_delta < 0:
        tier_desc = "偏离度低于均值(定价相对稳健)"
    elif dev_delta > 0:
        tier_desc = "偏离度高于均值(折让/分歧更强)"
    else:
        tier_desc = "偏离度居中"

    if short_cnt > hot_cnt:
        struct_desc = "市短项数占优"
    elif hot_cnt > short_cnt:
        struct_desc = "市热项数占优"
    else:
        struct_desc = "市短市热项数持平"

    profile = (
        f"{struct_desc}、{tier_desc}｜短{short_cnt}/热{hot_cnt}(和{combined})｜"
        f"均差{signed_diff:+.2f},偏离度{deviation:.2f}｜本场相对位置"
    )
    return profile, round(float(score), 4)


def _judge_matrix_from_direction(
    direction: str,
    short_cnt: int,
    hot_cnt: int,
    signed_diff: float,
    deviation: float,
    avg_deviation: float,
    draw_split: Mapping[str, Any] | None = None,
    side_thresholds: Mapping[str, Any] | None = None,
    split_params: Mapping[str, Any] | None = None,
) -> tuple[str, str, list[str] | None]:
    """方向已定后，判断比分更易出自市热还是市短（**单向**，不改方向与定序）。

    平局返回 `draw_sub_pool` 是整组二元组，绝不缩成单点。

    ## 平局分流

    `P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`，`≥ 0.5` 倾 2-2/3-3，否则倾
    0-0/1-1。γ1/γ2 与 G_attack 的基准由本场标定（`calibrate_draw_params`），
    这里只读 `draw_split` 的结论并转述。

    ## 胜/负判侧

    两轴门槛由 `calibrate_side_thresholds` 按本场分布给出，不再是 `0.5` 与 `2`
    两个刻度。任一侧组内 0 项时回落到另一侧（侧别说的是「更易出自哪一侧」，
    空组给不出比分）；两侧都空或门槛标不出时给「未定」，由调用方标 degraded。
    """
    if direction == "平":
        split = draw_split if isinstance(draw_split, Mapping) else {}
        if not split.get('available'):
            return (
                "未定",
                (f"平局分流失效（{split.get('reason') or '缺少 G_attack 或 ΔM_draw'}），"
                 "不默认低平也不默认高平"),
                None,
            )
        params = split_params if isinstance(split_params, Mapping) else {}
        p_hot = float(split['p_hot_draw'])
        p_short = float(split['p_short_draw'])
        g_attack = float(split['g_attack'])
        d_m = float(split['d_m_draw'])
        coef = (f"γ1={params.get('gamma1')}·{g_attack:+.3f}"
                f"+γ2={params.get('gamma2')}·{d_m:+.1f}")
        if split['high_draw']:
            return (
                "市热",
                (f"P_hot|draw=σ({coef})={p_hot:.3f} ≥ 0.5"
                 f"（P_short|draw={p_short:.3f}），倾市热高平(2-2/3-3)"),
                list(HOT_SCORES["平"]),
            )
        return (
            "市短",
            (f"P_hot|draw=σ({coef})={p_hot:.3f} < 0.5"
             f"（P_short|draw={p_short:.3f}），倾市短低平(0-0/1-1)"),
            list(SHORT_SCORES["平"]),
        )

    thr = side_thresholds if isinstance(side_thresholds, Mapping) else {}
    dev_bar_by_dir = thr.get('dev_bar') if isinstance(thr.get('dev_bar'), Mapping) else {}
    dev_bar = dev_bar_by_dir.get(direction)
    count_threshold = thr.get('count_threshold')
    if dev_bar is None and count_threshold is None:
        return (
            "未定",
            ('判侧阈值不可标定（' + '、'.join(str(m) for m in (thr.get('missing') or []))
             + '）：不按固定刻度判侧，给不出侧别'),
            None,
        )

    by_dev = dev_bar is not None and deviation > float(dev_bar)
    count_gap = short_cnt - hot_cnt
    by_cnt = count_threshold is not None and count_gap > float(count_threshold)
    prefer_short = by_dev or by_cnt
    preferred = CONTRACT_SIDE_SHORT if prefer_short else CONTRACT_SIDE_HOT
    preferred_cnt = short_cnt if prefer_short else hot_cnt
    other = CONTRACT_SIDE_HOT if prefer_short else CONTRACT_SIDE_SHORT
    other_cnt = hot_cnt if prefer_short else short_cnt

    caliber = str(thr.get('dev_caliber') or '')
    caliber_note = ('本方向逐比分 |Δ|' if caliber == 'within_direction'
                    else '三向 deviation' if caliber == 'three_way' else '不可标定')
    dev_note = (f"{direction}向偏离度({deviation:.2f})对{caliber_note}上四分位"
                f"({'不可标定' if dev_bar is None else f'{float(dev_bar):.2f}'})、"
                f"均差{signed_diff:+.2f}")
    cnt_note = f"短项({short_cnt})对热项({hot_cnt})"
    thr_note = (f'本场门槛：{caliber_note}上四分位 {dev_bar}／'
                f'三向项数差上四分位 {count_threshold}')

    if prefer_short:
        if by_dev and by_cnt:
            why = f"偏离度与{cnt_note}两轴都超过本场门槛"
        elif by_dev:
            why = f"偏离度超过本场门槛（{cnt_note}未超过项数门槛）"
        else:
            why = f"{cnt_note}超过本场项数门槛（偏离度未超过）"
        base_reason = f"{dev_note}，{why}，比分更易出自市短（{thr_note}）"
    else:
        base_reason = f"{dev_note}，两轴均未超过本场门槛，比分更易出自市热（{thr_note}）"

    if preferred_cnt > 0:
        return preferred, base_reason, None

    if other_cnt > 0:
        return (
            other,
            (f"{base_reason}；但{preferred}该侧组内 0 项，"
             f"回落到{other}（该侧 {other_cnt} 项）"),
            None,
        )

    return (
        "未定",
        (f"{dev_note}，但{CONTRACT_SIDE_SHORT}与{CONTRACT_SIDE_HOT}两组均 0 项，"
         "无法反推比分出自哪一侧"),
        None,
    )


def _check_metrics(dir_metrics: Any) -> tuple[dict[str, dict[str, float]], list[str]]:
    """逐方向显式校验本场指标；缺什么就记什么，**不猜不补**。

    缺失判定（用户 2026-12-10 硬指令）：缺 `signed_diff` 或 `deviation`、
    非数、NaN / inf、`deviation < 0`、该方向零个有价比分（`counted == 0`）
    一律按缺失处理，写成 `'胜.signed_diff'` 这种可定位的条目。
    """
    metrics: dict[str, dict[str, float]] = {}
    missing: list[str] = []
    source = dir_metrics if isinstance(dir_metrics, Mapping) else {}

    for d in DIRECTIONS:
        entry = source.get(d)
        if not isinstance(entry, Mapping):
            missing.append(f"{d}.signed_diff")
            missing.append(f"{d}.deviation")
            continue
        signed = _finite(entry.get("signed_diff"))
        dev = _finite(entry.get("deviation"))
        counted = _finite(entry.get("counted"))
        if signed is None:
            missing.append(f"{d}.signed_diff")
        if dev is None or dev < 0:
            missing.append(f"{d}.deviation")
        # `counted == 0` = 该方向没有任何有价比分，均值无定义（不是 0）。
        # 调用方没给 `counted` 时不据此判缺（兼容只给两项的最小形状）。
        #
        # **这条分支不可达，别把它当主防线**：真正的拦截在
        # `per_match_dir_metrics` 的 `if not values: continue` —— 该方向零个有价
        # 比分时整个方向不会出现在 `metrics` 里，走不到这里。留着它只是第二道
        # 冗余（万一将来有人把 `counted` 透传进来）。**谁删了 `per_match_dir_metrics`
        # 那行 `continue`，这里并不会兜住**：缺失会变成「方向缺席」，由
        # `_check_metrics` 的 `not isinstance(entry, Mapping)` 分支报 `signed_diff`
        # + `deviation` 双缺失，仍会判「未定」，但不是靠这条。
        if counted is not None and counted <= 0:
            missing.append(f"{d}.counted")
        if signed is not None and dev is not None:
            entry_out: dict[str, Any] = {"signed_diff": signed, "deviation": dev}
            abs_values = entry.get('abs_deltas')
            if isinstance(abs_values, (list, tuple)):
                cleaned = [float(v) for v in abs_values
                           if isinstance(v, (int, float)) and not isinstance(v, bool)]
                if cleaned:
                    entry_out['abs_deltas'] = cleaned
            metrics[d] = entry_out
    return metrics, missing


def _compute_draw_protection(
    comparison: Mapping[str, Mapping[str, Any]],
    assessments: Mapping[str, Any],
    metrics_map: Mapping[str, Mapping[str, float]],
    avg_dev: float,
    lam_home: Any,
    lam_away: Any,
    model: Mapping[str, Any] | None = None,
    pool_mean_goals: Any = None,
) -> dict[str, Any]:
    """平局保护四式 + 分流：**五个参数全部由本场分布标定**。

    `available` 只在保护项（C_draw / W_balance / S_draw,raw / B_draw）与它们的
    参数全部可算时为 True；`split_available` 单独报，缺了只影响定平后给不给
    比分池，不影响方向。任一项标不出 → `missing` / `split_missing` 点名缺什么。
    """
    missing: list[str] = []

    s_win = _finite(assessments['胜'].score_for_direction) if '胜' in assessments else None
    s_loss = _finite(assessments['负'].score_for_direction) if '负' in assessments else None
    s_draw_raw = _finite(assessments['平'].score_for_direction) if '平' in assessments else None
    if s_win is None:
        missing.append(DRAW_MATH_MISSING['S_win'])
    if s_loss is None:
        missing.append(DRAW_MATH_MISSING['S_loss'])
    if s_draw_raw is None:
        missing.append(DRAW_MATH_MISSING['S_draw_raw'])

    # B_draw 由本场标定给出（`calibrate_direction_model`），不再是 0.35/0.15 算式。
    m = model if isinstance(model, Mapping) else {}
    b_draw = _finite(m.get('b_draw'))
    if b_draw is None:
        missing.extend(str(x) for x in (m.get('b_draw_missing')
                                        or [DRAW_MATH_MISSING['B_draw']]))

    devs = [_finite((metrics_map.get(d) or {}).get('deviation')) for d in DIRECTIONS]

    # 平向逐比分 |Δ| 的离散度（γ1/γ2 的换算单位）。
    # 缺 abs_deltas 时**不可标定**——不拿三向 deviation 顶替：那是另一个分布
    # （每方向一个均值），量纲与"平局这批比分自己多分散"不是同一件事。
    draw_abs = (metrics_map.get('平') or {}).get('abs_deltas')
    draw_abs_vals = ([float(v) for v in draw_abs
                      if isinstance(v, (int, float)) and not isinstance(v, bool)]
                     if isinstance(draw_abs, (list, tuple)) else [])
    sigma_draw_abs = _pstdev(draw_abs_vals) if len(draw_abs_vals) >= 2 else None

    structs = [float((comparison.get(d) or {}).get('hot_minus_short') or 0)
               for d in DIRECTIONS]
    struct_spread = (_pstdev(structs)
                     if all(isinstance(comparison.get(d), Mapping) for d in DIRECTIONS)
                     else None)

    lh, la = _finite(lam_home), _finite(lam_away)
    lam_total = (lh + la) if (lh is not None and la is not None and (lh + la) > 0) else None

    params = calibrate_draw_params(
        s_win=s_win,
        s_loss=s_loss,
        s_draw_raw=s_draw_raw,
        n_draw=comparison['平']['combined_sum'],
        n_win=comparison['胜']['combined_sum'],
        n_loss=comparison['负']['combined_sum'],
        b_draw=b_draw,
        deviation_win=devs[0],
        deviation_draw=devs[1],
        deviation_loss=devs[2],
        sigma_draw_abs=sigma_draw_abs,
        struct_spread=struct_spread,
        lambda_total=lam_total,
        pool_mean_goals=pool_mean_goals,
    )
    missing.extend(params['missing'])

    scarcity = draw_scarcity_compensation(
        n_draw=comparison['平']['combined_sum'],
        n_win=comparison['胜']['combined_sum'],
        n_loss=comparison['负']['combined_sum'],
        alpha=params['alpha'],
    )
    if not scarcity['available']:
        missing.append(scarcity['missing'])

    delta_wl = abs(s_win - s_loss) if (s_win is not None and s_loss is not None) else None
    weight = draw_balance_weight(delta_wl, tau=params['tau'])
    if not weight['available']:
        missing.append(weight['missing'])

    protected: dict[str, Any] = {'available': False}
    if (scarcity['available'] and weight['available']
            and s_draw_raw is not None and b_draw is not None
            and params['beta'] is not None):
        protected = protected_draw_score(
            s_draw_raw=s_draw_raw,
            c_draw=scarcity['c_draw'],
            w_balance=weight['w_balance'],
            b_draw=b_draw,
            beta=params['beta'],
        )
        if not protected['available']:
            missing.append(protected['missing'])

    g_attack = derive_g_attack(lam_home, lam_away, baseline=params['lambda_baseline'])
    split = derive_draw_split(
        g_attack['g_attack'] if g_attack['available'] else None,
        comparison['平']['hot_minus_short'],
        gamma1=params['gamma1'],
        gamma2=params['gamma2'],
    )
    split_missing: list[str] = []
    if not g_attack['available']:
        split_missing.append(g_attack['missing'])
    if not split['available'] and not split_missing:
        split_missing.append(split['missing'])

    def _dedupe(items: list[str]) -> list[str]:
        seen: set[str] = set()
        return [x for x in items if not (x in seen or seen.add(x))]

    return {
        'available': bool(protected.get('available', False)),
        'split_available': bool(split.get('available', False)),
        'missing': _dedupe([str(x) for x in missing]),
        'split_missing': _dedupe([str(x) for x in split_missing]),
        'scarcity': scarcity,
        'balance': weight,
        'protected': protected,
        'g_attack': g_attack,
        'split': split,
        'params': {k: params[k] for k in
                   ('alpha', 'tau', 'beta', 'gamma1', 'gamma2', 'lambda_baseline')},
        # 标定口径与中间读数：报告与复核靠它反查「结论由本场哪几个统计量算出」。
        'calibration': {
            'alpha_rule': 'α=max(0, dev_平/三向平均 dev − 1)；C_draw=1+α·ln(1+R)',
            'tau_rule': 'τ=本场三臂两两 |ΔS| 的下四分位（保护带边界）',
            'beta_rule': 'β=缺口/W(Δ_wl=0)=缺口（Δ=0 处满档，W(0)=1）；'
                         'W=exp(−Δ_wl²/(2τ²)) 高斯衰减（规范四式原形）',
            'gamma_rule': 'γ1=σ_d/ln(1+E_pool)，γ2=σ_d/σ_struct',
            'tau_quantile': CALIB_QUANTILE,
            'side_quantile': SIDE_QUANTILE,
            'alpha_at_lower_bound': bool(params['detail'].get('alpha_at_lower_bound')),
            'beta_at_lower_bound': bool(params['detail'].get('beta_at_lower_bound')),
            'c_draw_from_alpha': params['detail'].get('c_draw_from_alpha'),
            'n_ratio': params['detail'].get('n_ratio'),
            'draw_dev_relative': params['detail'].get('draw_dev_relative'),
            'pairwise_gaps': params['detail'].get('pairwise_gaps'),
            'gap_at_boundary': params['detail'].get('gap_at_boundary'),
            'g_attack': params['detail'].get('g_attack'),
            'sigma_draw_abs': None if sigma_draw_abs is None else round(sigma_draw_abs, 6),
            'struct_spread': None if struct_spread is None else round(struct_spread, 6),
            'pool_mean_goals': _finite(pool_mean_goals),
            'lambda_total': None if lam_total is None else round(lam_total, 4),
        },
    }


def identify_direction_and_matrix(
    dir_metrics: Mapping[str, Mapping[str, float]],
    short_matrix: Mapping[str, Sequence[str]],
    hot_matrix: Mapping[str, Sequence[str]],
    lam_home: Any,
    lam_away: Any,
) -> IdentificationResult:
    """综合规则（用户原文 §0 的 `identify_direction_and_matrix`）。

    1. 对比市短与市热在胜、平、负数量及同向数量之和；
    2. 结合各方向数量与均差/偏离度识别方向特征（含平局少比分专项规则）；
    3. 判定胜/平/负方向后，依据该方向均差与偏离度判断比分更易出自市热还是市短。

    ## 与 v3 原文的差异（五处收紧 + 一次取代）

    * 参数**全部必填、无默认值**：原文的 `dir_metrics=None` 会回落到那个默认值
      常量（已整块删除，全仓零命中），`short_matrix=SHORT_SCORES` 等会让
      `combined_sum` 恒为 9/4/9；
    * 指标缺失时**不猜不补**：直接返回 `predicted_direction='未定'` +
      `degraded=True` + `missing=[...]`，绝不回落到任何默认值；
    * **零信息短路（规范 B 节，必须在保护计算之前）**：三向 `combined_sum` 全为 0
      且三向 `signed_diff` / `deviation` 全为 0.0 时判【未定】+ `degraded=True`。
      零信息下 C_draw=1、W_balance=1，`S_draw,prot` 只剩 β，而胜负得分均为 0
      —— β 会独自决定方向，那是「常量兜底」换了个入口；
    * **平局保护改为连续数学，取代布尔 hint**：`draw_balance_hint` /
      `high_scoring_hint` 两个 bool 参数已删除，改由
      `C_draw` / `W_balance` / `S_draw,prot` / `P_hot|draw` 四条公式决定，
      入参换成 `lam_home` / `lam_away`（`G_attack` 的来源）；
    * `_build_direction_profile` 的平局分支**保留** v3 原文的 `1.2 / 0.4` 二值项，
      即 `S_draw,raw = 同向和 + (1.2 或 0.4)`。被规范取代的是「用这对常量
      **直接定方向**」的布尔兜底，不是常量本身（规范 A 节把 `S_draw,raw`
      定义为「v3 产出的平局基础得分（未加保护前）」，原文含此项）；
    * 平局保护/分流所需变量缺失时，**只把平局这一臂标为不可评估**
      （`s_draw_prot = -inf` 不参与三向比较）+ `degraded=True` + `missing` 点名，
      方向仍由胜/负两臂定出。**这不是规范 A 表「→ 未定」的字面实现**，
      偏离理由见 `identify_direction_and_matrix` 里那段注释：
      按字面「缺任一项就整场未定」会让 3 条既有测试红
      （`even_counts` / `both_distributions_empty` / `case_002`），
      而那 3 条要的正是「缺 λ 也要能定方向」。
    """
    metrics_map, missing = _check_metrics(dir_metrics)
    if missing:
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=(
                "本场方向级指标缺失，不猜不补：缺少 " + '、'.join(missing)
                + "；如需判定请补齐该方向全部有价比分的 Δ 与 |Δ|"
            ),
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={},
            matrix_comparison={},
            degraded=True,
            missing=missing,
            hints={"draw_protection": {'available': False, 'missing': missing}},
        )

    comparison = compare_short_vs_hot_counts(
        short_matrix=short_matrix, hot_matrix=hot_matrix,
    )
    avg_dev = sum(metrics_map[d]["deviation"] for d in DIRECTIONS) / len(DIRECTIONS)

    # 零信息短路（规范 B 节：**必须在保护计算之前**）。
    #
    # 整张 31 项表全落在 edge（市均 == 竞彩，diff 全零）时，`short`/`hot` 双向全空，
    # 三向计数为 0、`signed_diff` 与 `deviation` 全为 0.0 —— 本场没有任何判别信息。
    #
    # 为什么必须挡在保护计算之前（规范原文理由）：零信息下 N_non-draw = 0 使
    # C_draw = 1、Δ_wl = 0 使 W_balance = 1，于是 S_draw,prot = β，而胜负得分均为 0
    # —— β 会独自决定方向。那正是 spec §3.0 要消灭的「常量兜底、零判别力」，
    # 只是换了个入口又回来。实测未拦时 107/1000 组全落「平」，就是这条路径。
    zero_info = all(
        comparison[d]["combined_sum"] == 0
        and metrics_map[d]["signed_diff"] == 0.0
        and metrics_map[d]["deviation"] == 0.0
        for d in DIRECTIONS
    )
    if zero_info:
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=(
                "本场 31 项全部落在 edge（市均 == 竞彩，diff 全零）："
                "市短/市热双向计数全为 0，三向均差与偏离度全为 0.0，"
                "无任何判别信息；按规范 B 节在保护计算之前短路，判【未定】"
            ),
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={},
            matrix_comparison={},
            degraded=True,
            missing=[
                "胜.counted=0", "平.counted=0", "负.counted=0",
                "全部31项落edge(市均==竞彩,diff全零)",
            ],
            hints={"draw_protection": {'available': False, 'missing': ['零信息短路']}},
        )

    # ---- 本场标定：三向得分（统计量在本场三向内部标准化）------------------
    model = calibrate_direction_model(comparison, metrics_map)
    if not model.get('available'):
        miss = [str(x) for x in (model.get('missing') or ['三向统计量退化'])]
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=('本场三向得分不可标定：' + '、'.join(miss)
                              + '；不按固定系数合成得分，判【未定】'),
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={},
            matrix_comparison=comparison,
            degraded=True,
            missing=miss,
            hints={"draw_protection": {'available': False, 'missing': miss}},
            calibration={"model": model},
        )

    assessments: dict[str, DirectionAssessment] = {}
    for d in DIRECTIONS:
        s_cnt = comparison[d]["short_count"]
        h_cnt = comparison[d]["hot_count"]
        c_sum = comparison[d]["combined_sum"]
        s_diff = metrics_map[d]["signed_diff"]
        dev = metrics_map[d]["deviation"]

        profile, d_score = _build_direction_profile(
            direction=d,
            short_cnt=s_cnt,
            hot_cnt=h_cnt,
            signed_diff=s_diff,
            deviation=dev,
            avg_deviation=avg_dev,
            model=model,
        )
        assessments[d] = DirectionAssessment(
            direction=d,
            short_count=s_cnt,
            hot_count=h_cnt,
            combined_count=c_sum,
            signed_diff=s_diff,
            deviation=dev,
            count_diff_hot_minus_short=h_cnt - s_cnt,
            direction_profile=profile,
            score_for_direction=d_score,
        )

    # ------------------------------------------------------------------ #
    # 平局专项保护（五个参数全部本场标定，取代所有固定常数）
    #
    # 顺序严格按规范 D 节：数量与偏离 → 规则一 → 规则二 → 定方向 →
    # **平局保护** → 定平后分流。零信息已在上面短路，不进入这里。
    # ------------------------------------------------------------------ #
    pool_mean_goals = _pool_mean_goals(short_matrix, hot_matrix)
    draw_calc = _compute_draw_protection(
        comparison=comparison,
        assessments=assessments,
        metrics_map=metrics_map,
        avg_dev=avg_dev,
        lam_home=lam_home,
        lam_away=lam_away,
        model=model,
        pool_mean_goals=pool_mean_goals,
    )
    # 平局保护只决定「平」这一臂能不能参与三向比较，**不是**整场的准入闸门：
    # λ 只影响定平后的分流，不该否决由胜负两臂已经定出的方向。
    draw_arm_available = bool(draw_calc.get('available'))
    draw_arm_missing = list(draw_calc.get('missing') or [])

    s_win = assessments["胜"].score_for_direction
    s_loss = assessments["负"].score_for_direction
    s_draw_prot = (float(draw_calc['protected']['s_draw_prot'])
                   if draw_arm_available else None)
    competing = (max(s_win, s_loss)
                 if (s_win is not None and s_loss is not None) else None)

    chosen = choose_direction({"胜": s_win, "平": s_draw_prot, "负": s_loss})
    chosen_dir = chosen['direction']

    if chosen_dir is None:
        # 并列或全不可判：显式报出并列者，**不按 DIRECTIONS 次序取第一个**。
        if chosen['tied']:
            reason = (f"三向得分并列（{'、'.join(chosen['tied'])} 同为 {chosen['top']}）："
                      "并列即不唯一，不按方向书写次序取第一个，判【未定】")
            miss_out = [f"三向得分并列：{'、'.join(chosen['tied'])}"]
        else:
            reason = ('三向得分全部不可判（' + '、'.join(chosen['missing']) + '），判【未定】')
            miss_out = list(chosen['missing'])
        return IdentificationResult(
            predicted_direction=DIRECTION_UNDECIDED,
            direction_reason=reason,
            likely_matrix="未定",
            matrix_reason="方向未定，不做侧别反推",
            draw_sub_pool=None,
            direction_assessments={k: asdict(v) for k, v in assessments.items()},
            matrix_comparison=comparison,
            degraded=True,
            missing=miss_out,
            hints={"draw_protection": draw_calc},
            calibration={"model": model},
        )

    if chosen_dir == "平":
        dir_reason = (
            f"平局受保护得分 {s_draw_prot:.4f}"
            f"（raw {draw_calc['protected']['s_draw_raw']:.4f}"
            f"×C_draw {draw_calc['scarcity']['c_draw']:.4f}"
            f" + β {draw_calc['params']['beta']}×W_balance"
            f" {draw_calc['protected']['gain_term']:.4f}"
            f" + B_draw {draw_calc['protected']['b_draw']:.4f}）"
            f"超过竞争方向 {competing:.4f}（胜 {s_win:.4f} / 负 {s_loss:.4f}），判【平】"
        )
    else:
        best = assessments[chosen_dir]
        if draw_arm_available:
            draw_note = f"（平局受保护得分 {s_draw_prot:.4f} 未超过 {competing:.4f}）"
        else:
            draw_note = (
                f"（平局这一臂不可评估：{'、'.join(draw_arm_missing) or '缺项'}；"
                "按规范 D 节不参与比较，方向由胜/负两臂定出）"
            )
        dir_reason = (
            f"本场标定得分最高者为【{chosen_dir}】"
            f"（同向和 {best.combined_count}、短/热 {best.short_count}/{best.hot_count}、"
            f"均差 {best.signed_diff:+.2f}、偏离度 {best.deviation:.2f}）" + draw_note
        )

    # ---- 判侧门槛同样由本场分布标定（旧 0.5 / 2 两个刻度已删）--------------
    side_thresholds = calibrate_side_thresholds(comparison, metrics_map)
    chosen_ass = assessments[chosen_dir]
    likely_matrix, matrix_reason, draw_pool = _judge_matrix_from_direction(
        direction=chosen_dir,
        short_cnt=chosen_ass.short_count,
        hot_cnt=chosen_ass.hot_count,
        signed_diff=chosen_ass.signed_diff,
        deviation=chosen_ass.deviation,
        avg_deviation=avg_dev,
        draw_split=draw_calc.get('split'),
        side_thresholds=side_thresholds,
        split_params=draw_calc.get('params'),
    )

    calib = {"model": model, "side_thresholds": side_thresholds}

    # 方向已定为「平」，但**分流不可用** → 给不出比分池。方向是定得的，
    # 只是给不出比分池，如实标 degraded + 点名缺什么。
    if chosen_dir == "平" and not (draw_calc.get('split') or {}).get('available'):
        return IdentificationResult(
            predicted_direction=chosen_dir,
            direction_reason=dir_reason,
            likely_matrix="未定",
            matrix_reason=matrix_reason,
            draw_sub_pool=None,
            direction_assessments={k: asdict(v) for k, v in assessments.items()},
            matrix_comparison=comparison,
            degraded=True,
            missing=list(draw_calc.get('split_missing') or []) or ['平局分流缺项'],
            hints={"draw_protection": draw_calc},
            calibration=calib,
        )

    # 方向由胜/负两臂定出，但平局这一臂没能参与比较 → 如实标 degraded。
    # 不把方向改成「未定」：胜负证据是齐的，废掉它等于用缺失的平局项否决
    # 已有的本场数据。`missing` 点名缺的是什么。
    side_undecided = likely_matrix == "未定" and chosen_dir != "平"
    degraded = (not draw_arm_available) or side_undecided
    missing_out: list[str] = []
    if not draw_arm_available:
        missing_out.extend(draw_arm_missing)
    if side_undecided:
        detail = '、'.join(str(x) for x in (side_thresholds.get('missing') or []))
        missing_out.append(f"{chosen_dir}向侧别不可判（{detail or '两轴门槛均标不出'}）")

    return IdentificationResult(
        predicted_direction=chosen_dir,
        direction_reason=dir_reason,
        likely_matrix=likely_matrix,
        matrix_reason=matrix_reason,
        draw_sub_pool=draw_pool,
        direction_assessments={k: asdict(v) for k, v in assessments.items()},
        matrix_comparison=comparison,
        degraded=degraded,
        missing=missing_out,
        hints={"draw_protection": draw_calc},
        calibration=calib,
    )


# --------------------------------------------------------------------------- #
# 本场分组矩阵与方向级指标（v3 §3 / C-3：不许用静态 9/4/9）
# --------------------------------------------------------------------------- #
def per_match_matrices(rows: Any) -> dict[str, Any]:
    """从本场 31 表算出**本场实际**分组矩阵（不是静态 31 项目录）。

    * 分组判据是去水隐含概率差（`split_hot_short`），**不改**；
    * `short` / `hot` 各自按方向分组，得到 `{'胜': [...], '平': [...], '负': [...]}`；
    * 拿不到有价行时返回 `available=False`，调用方必须据此走「未定」，**不得**
      回落到 `SHORT_SCORES` / `HOT_SCORES`（那会让 `combined_sum` 恒为 9/4/9）。

    返回 `{available, short, hot, priced_rows, missing_rows, static_baseline}`。
    """
    import blade_deepseek_pipeline as _pipe  # 惰性：避免循环导入

    analyzer = _pipe.DeepSeekAnalyzer
    clean = [r for r in (rows or []) if isinstance(r, dict) and r.get('score')]
    if not clean:
        return {
            'available': False,
            'short': {d: [] for d in DIRECTIONS},
            'hot': {d: [] for d in DIRECTIONS},
            'priced_rows': 0,
            'missing_rows': 0,
            'reason': 'no_rows',
            'static_baseline': compare_short_vs_hot_counts(SHORT_SCORES, HOT_SCORES),
        }

    parts = analyzer.split_hot_short(clean)

    def _group(items: Any) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {d: [] for d in DIRECTIONS}
        for row in items:
            direction = str(row.get('wdl') or _pipe._score_wdl(row.get('score')))
            if direction in out:
                out[direction].append(str(row.get('score')))
        return out

    priced = sum(1 for r in clean if r.get('market') is not None and r.get('jc') is not None)
    return {
        'available': priced > 0,
        'short': _group(parts['short']),
        'hot': _group(parts['hot']),
        'priced_rows': priced,
        'missing_rows': len(parts['missing']),
        'reason': '' if priced > 0 else 'no_priced_rows',
        'static_baseline': compare_short_vs_hot_counts(SHORT_SCORES, HOT_SCORES),
    }


def per_match_dir_metrics(rows: Any) -> dict[str, Any]:
    """从本场 31 表算出**本场实际**方向级指标（v3 §3.2）。

    * `signed_diff[d]` = 该方向全部有价比分的 `Δ` 均值，`Δ = 市均赔率 − 竞彩官方赔率`；
    * `deviation[d]` = 该方向全部有价比分的 `|Δ|` 均值；
    * `abs_deltas[d]` = 该方向全部有价比分的 `|Δ|` **分布**（判侧门槛与平局
      标定要的是分布，均值不够用）；
    * 缺赔项不计入，且返回 `counted`（计入 N 项）与 `missing`（缺 M 项）明细，
      分母不含糊；
    * 某个方向零个有价比分时该方向**不出现**在 `metrics` 里（由
      `identify_direction_and_matrix` 判成缺失），不拿 0 顶替。

    注意量纲（C-5 / C-6）：这里用的是**原始赔率差**，与分组判据（去水隐含概率差）
    是两个不同的量，不得互换。
    """
    import blade_deepseek_pipeline as _pipe

    analyzer = _pipe.DeepSeekAnalyzer
    clean = [r for r in (rows or []) if isinstance(r, dict) and r.get('score')]
    buckets: dict[str, list[float]] = {d: [] for d in DIRECTIONS}
    missing_by_dir: dict[str, int] = {d: 0 for d in DIRECTIONS}

    for row in clean:
        direction = str(row.get('wdl') or _pipe._score_wdl(row.get('score')))
        if direction not in buckets:
            continue
        diff = analyzer._row_diff(row)
        if diff is None:
            missing_by_dir[direction] += 1
            continue
        buckets[direction].append(float(diff))

    metrics: dict[str, dict[str, Any]] = {}
    for d in DIRECTIONS:
        values = buckets[d]
        if not values:
            # **主防线**：零个有价比分 -> 该方向不出现 -> 上游 `_check_metrics`
            # 按「方向缺席」判成缺失 -> `identify_direction_and_matrix` 判【未定】。
            # 不要删这行（`_check_metrics` 里那条 `counted <= 0` 是冗余第二道，
            # 删了这行它兜不住同样的语义）。
            continue
        metrics[d] = {
            'signed_diff': sum(values) / len(values),
            'deviation': sum(abs(v) for v in values) / len(values),
            'counted': len(values),
            'missing': missing_by_dir[d],
            'abs_deltas': [abs(v) for v in values],
        }
    return {
        'metrics': metrics,
        'counted_total': sum(len(v) for v in buckets.values()),
        'missing_total': sum(missing_by_dir.values()),
        'missing_by_dir': missing_by_dir,
    }


# --------------------------------------------------------------------------- #
# 平局专项保护的连续数学（用户 2026-12-10 逐字定义）
# --------------------------------------------------------------------------- #
#: 平局保护计算的失败原因（`missing` 用语），供报告与测试共用。
DRAW_MATH_MISSING = {
    'N_draw': '平.N_draw',
    'Nbar_non_draw': 'N̄_non_draw(胜/负有效比分数任一为0)',
    'S_win': '胜.score_for_direction',
    'S_loss': '负.score_for_direction',
    'S_draw_raw': '平.S_draw,raw',
    'B_draw': '平.B_draw',
    'G_attack': 'G_attack(无有效总进球报价)',
    'dM_draw': '平.hot_minus_short',
}


def draw_scarcity_compensation(
    n_draw: Any, n_win: Any, n_loss: Any, alpha: Any = None,
) -> dict[str, Any]:
    """稀疏度补偿 `C_draw = 1 + α · ln(1 + N̄_non-draw / N_draw)`。

    α 由本场标定（`calibrate_draw_params`），**必填**：历史实现读模块级常量
    `ALPHA_DRAW_SCARCITY`，于是每个场次都拿到同一个补偿系数。

    缺项处理：α 缺、`N_draw <= 0` 或胜/负任一为 0 → `available=False`，**不补
    默认值**——补了会让 C_draw 变成常量 1，正是要消灭的兜底。
    """
    nd = _finite(n_draw)
    nw = _finite(n_win)
    nl = _finite(n_loss)
    a = _finite(alpha)
    if a is None:
        return {'available': False, 'missing': 'α(本场未标定)',
                'reason': 'α 未由本场分布标定，C_draw 不计算'}
    if nd is None or nw is None or nl is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['N_draw'],
                'reason': 'N_draw / N_win / N_loss 缺项，C_draw 不计算'}
    if nd <= 0:
        return {'available': False, 'missing': DRAW_MATH_MISSING['N_draw'],
                'reason': f'N_draw={nd:g} ≤ 0（平向零个有效具体比分），C_draw 无定义'}
    if nw <= 0 or nl <= 0:
        return {'available': False,
                'missing': DRAW_MATH_MISSING['Nbar_non_draw'],
                'reason': f'N_win={nw:g} / N_loss={nl:g} 有 0，N̄_non-draw 无定义'}
    n_bar = (nw + nl) / 2
    ratio = n_bar / nd
    c_draw = 1 + a * math.log(1 + ratio)
    if c_draw <= 0:
        return {'available': False, 'missing': f'C_draw({c_draw:.4f} ≤ 0)',
                'reason': '本场标定的 α 使 C_draw 非正，乘法补偿无定义'}
    return {'available': True, 'n_draw': nd, 'n_bar_non_draw': n_bar,
            'ratio': round(ratio, 4), 'c_draw': round(c_draw, 4), 'alpha': a}


def draw_balance_weight(delta_wl: Any, tau: Any = None) -> dict[str, Any]:
    """保护带内的渐隐因子 `W_balance = max(0, 1 − Δ_wl/τ)` ∈ [0, 1]。

    ## 形状沿用规范的高斯式，β 改成「Δ=0 处的满档增益」

    形状 `exp(−Δ_wl²/(2τ²))` 是规范给的四式之一，不动。变的是 β 的定义：
    历史标定取 `β = 缺口/W(τ)`（在边界处追平），于是 `Δ_wl < τ` 时 `W > W(τ)`，
    增益必然**大于**缺口——实测 1000 组网格上 725 个可判场里 598 场判成「平」（82%）。

    现在取 `β = 缺口`，即 `Δ_wl = 0` 处增益正好等于缺口、只追平不越过；Δ 越大
    `W` 越小、增益相应衰减。这样 `β·W ≤ 缺口` 对任何 Δ 成立。

    τ 由本场标定（`calibrate_draw_params`），**必填**。`Δ_wl` 缺失 →
    `available=False`，不拿 0 顶替。
    """
    t = _finite(tau)
    if t is None:
        return {'available': False, 'missing': 'τ(本场未标定)',
                'reason': 'τ 未由本场分布标定，W_balance 不计算'}
    if t <= 0:
        return {'available': False, 'missing': 'τ', 'reason': f'τ={tau!r} 非正，W 无定义'}
    d = _finite(delta_wl)
    if d is None:
        return {'available': False, 'missing': 'Δ_wl',
                'reason': 'Δ_wl 缺失，W_balance 不计算'}
    w = math.exp(-(d ** 2) / (2 * t ** 2))
    return {'available': True, 'delta_wl': round(d, 4), 'tau': t,
            'w_balance': round(w, 6)}


def protected_draw_score(
    s_draw_raw: Any, c_draw: Any, w_balance: Any, b_draw: Any, beta: Any = None,
) -> dict[str, Any]:
    """平局受保护得分 `S_draw,prot = S_draw,raw · C_draw + β · W_balance + B_draw`。

    β 是**满档增益**（`Δ_wl=0` 处的增益，由本场缺口给出），`W_balance` 是规范的
    高斯衰减 `exp(−Δ_wl²/(2τ²))`。两者相乘后 `β·W ≤ 缺口` 恒成立：Δ_wl=0 时
    正好追平领先臂，Δ 越大越低于领先臂，**不会越过**。

    五项缺任一 → 不可计算。`B_draw` **不许补 0**。
    """
    raw = _finite(s_draw_raw)
    c = _finite(c_draw)
    w = _finite(w_balance)
    b = _finite(b_draw)
    be = _finite(beta)
    if raw is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['S_draw_raw'],
                'reason': 'S_draw,raw 缺失'}
    if c is None:
        return {'available': False, 'missing': 'C_draw', 'reason': 'C_draw 缺失'}
    if w is None:
        return {'available': False, 'missing': 'W_balance', 'reason': 'W_balance 缺失'}
    if b is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['B_draw'],
                'reason': 'B_draw 缺失（规范要求不补 0）'}
    if be is None:
        return {'available': False, 'missing': 'β(本场未标定)',
                'reason': 'β 未由本场分布标定，S_draw,prot 不计算'}
    base = raw * c
    gain = be * w
    return {
        'available': True,
        's_draw_raw': round(raw, 4),
        'c_draw': round(c, 4),
        'base_term': round(base, 4),
        'beta': be,
        'w_balance': round(w, 6),
        'gain_term': round(gain, 4),
        'b_draw': round(b, 4),
        's_draw_prot': round(base + gain + b, 4),
    }


def derive_g_attack(lam_home: Any, lam_away: Any, baseline: Any = None) -> dict[str, Any]:
    """`G_attack = ln(λ_total / baseline)`，baseline 由本场标定（候选池平均总进球）。

    λ 缺任一侧、λ_total ≤ 0 或 baseline 未标定 → `available=False`；这个 False
    只让**分流**算不出来，不等于整场未定。
    """
    h = _finite(lam_home)
    a = _finite(lam_away)
    base = _finite(baseline)
    if h is None or a is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': 'λ 缺任一侧，G_attack 不计算'}
    total = h + a
    if total <= 0:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': f'λ_total={total:g} 非正，对数无定义'}
    if base is None or base <= 0:
        return {'available': False, 'missing': 'G_attack(本场对数基准未标定)',
                'reason': '本场候选池平均总进球缺失，G_attack 无基准'}
    return {'available': True, 'lambda_total': round(total, 4), 'baseline': base,
            'g_attack': round(math.log(total / base), 4)}


def derive_draw_split(g_attack: Any, d_m_draw: Any,
                      gamma1: Any = None, gamma2: Any = None) -> dict[str, Any]:
    """`P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`，`P_short|draw = 1 − P_hot|draw`。

    γ1/γ2 由本场标定，**必填**（历史读 `GAMMA1_ATTACK` / `GAMMA2_DM_DRAW`）。
    `P_hot|draw ≥ 0.5` → 倾 2-2/3-3（市热高平），否则倾 0-0/1-1（市短低平）。
    缺项 → `available=False`，**不默认低平**。
    """
    g = _finite(g_attack)
    dm = _finite(d_m_draw)
    g1 = _finite(gamma1)
    g2 = _finite(gamma2)
    if g is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['G_attack'],
                'reason': 'G_attack 缺失，分流失效'}
    if dm is None:
        return {'available': False, 'missing': DRAW_MATH_MISSING['dM_draw'],
                'reason': 'ΔM_draw 缺失，分流失效'}
    if g1 is None or g2 is None:
        return {'available': False, 'missing': 'γ1/γ2(本场未标定)',
                'reason': 'γ1/γ2 未由本场分布标定，分流失效'}
    z = g1 * g + g2 * dm
    p_hot = 1 / (1 + math.exp(-z))
    p_short = 1 - p_hot
    high = p_hot >= 0.5
    return {
        'available': True,
        'g_attack': round(g, 4),
        'd_m_draw': round(dm, 4),
        'gamma1': g1,
        'gamma2': g2,
        'z': round(z, 4),
        'p_hot_draw': round(p_hot, 6),
        'p_short_draw': round(p_short, 6),
        'prefer': '市热高平(2-2/3-3)' if high else '市短低平(0-0/1-1)',
        'high_draw': high,
    }


# --------------------------------------------------------------------------- #
# 独立门面：本模块对外的两个接缝（判读入口 + 归因契约映射）
# --------------------------------------------------------------------------- #
#: 本模块对 `blade_deepseek_pipeline` 的**全部依赖**，逐项列出以便核对。
#:
#: 这四项都是**纯函数 / 静态方法**，不读任何运行时状态、不产出任何引擎产物：
#:
#:   * `DeepSeekAnalyzer.split_hot_short(rows)` —— 分组判据（去水隐含概率差）
#:   * `DeepSeekAnalyzer._raw_odds_rows(pack)`  —— 31 表行（调用方传入，本模块不调）
#:   * `DeepSeekAnalyzer._row_diff(row)`        —— `Δ = 市均赔率 − 竞彩赔率`
#:   * `_score_wdl(score)`                      —— 比分 → 胜/平/负（模块级纯函数）
#:
#: 导入是**惰性**的（只在 `per_match_matrices` / `per_match_dir_metrics` 里），
#: 所以本模块在只做公式计算时连 pipeline 都不需要。独立性由
#: `tests/test_direction_v3_engine_independence.py` 用 AST + 运行时双保险钉住。
V3_PIPELINE_DEPENDENCIES: tuple[str, ...] = (
    'DeepSeekAnalyzer.split_hot_short',
    'DeepSeekAnalyzer._raw_odds_rows',
    'DeepSeekAnalyzer._row_diff',
    '_score_wdl',
)


def evaluate_match_direction(
    rows: Any,
    *,
    lam_home: Any = None,
    lam_away: Any = None,
) -> dict[str, Any]:
    """**引擎无关**的方向判别门面：31 表行 → 方向 + 侧别 + 平局分组 + 全部读数。

    这是仲裁层 / 报告层唯一需要调用的入口。它只依赖本模块自己的计算，加上
    pipeline 里那四个纯函数（见 `V3_PIPELINE_DEPENDENCIES`），不依赖任何
    引擎产物：输入只要本场 31 表行（`_raw_odds_rows` 的产物或其上游），
    加上可选的 λ。

    返回 `{available, degraded, reason, predicted_direction, direction_reason,
    likely_matrix, matrix_reason, draw_sub_pool, direction_assessments,
    matrix_comparison, dir_metrics, static_baseline}`；方向已判出时另带
    `missing` 与 `draw_protection`（`_compute_draw_protection` 的全量读数）。

    缺数据的三种情形分别如实标注，**不回落**任何默认指标、静态 9/4/9 或默认
    平局比分：

    * 无有价 31 表 → `available=False` + `predicted_direction='未定'`；
    * 方向级指标缺向 → `predicted_direction='未定'` + `degraded=True`；
    * **λ 缺** → 只影响「定平后的分流」，**不影响方向**：方向照常给出，
      若定的是「平」则 `draw_sub_pool=None` + `likely_matrix='未定'` +
      `degraded=True` + `missing` 点名 `G_attack`；若定的是胜/负，λ 与本结论
      无关，不标 degraded。
    """
    mats = per_match_matrices(rows)
    dm = per_match_dir_metrics(rows)

    base: dict[str, Any] = {
        'dir_metrics': dm,
        'static_baseline': mats.get('static_baseline') or {},
        'matrix_comparison': {},
        'direction_assessments': {},
    }

    if not mats['available']:
        return {
            **base,
            'available': False,
            'degraded': True,
            'reason': f'本场没有有价 31 表（{mats.get("reason") or "no_priced_rows"}）',
            'predicted_direction': DIRECTION_UNDECIDED,
            'direction_reason': '无本场分组矩阵，不猜方向',
            'likely_matrix': '未定',
            'matrix_reason': '方向未定，不做侧别反推',
            'draw_sub_pool': None,
        }

    result = identify_direction_and_matrix(
        dir_metrics=dm['metrics'],
        short_matrix=mats['short'],
        hot_matrix=mats['hot'],
        lam_home=lam_home,
        lam_away=lam_away,
    )
    return {
        **base,
        'available': True,
        'degraded': bool(result.degraded),
        'reason': '' if not result.degraded else '；'.join(result.missing or []),
        'predicted_direction': result.predicted_direction,
        'direction_reason': result.direction_reason,
        'likely_matrix': result.likely_matrix,
        'matrix_reason': result.matrix_reason,
        'draw_sub_pool': list(result.draw_sub_pool) if result.draw_sub_pool else None,
        'direction_assessments': result.direction_assessments,
        'matrix_comparison': result.matrix_comparison,
        'missing': list(result.missing or []),
        'draw_protection': (result.hints or {}).get('draw_protection') or {},
        'calibration': dict(result.calibration or {}),
    }


# --------------------------------------------------------------------------- #
# 归因契约映射（纯函数，只做形状转换，不含任何判定逻辑）
# --------------------------------------------------------------------------- #
#: `attribution_direction` 契约里 `side` 的两个合法侧别字面量。
#:
#: 与 `_judge_matrix_from_direction` 的 `likely_matrix` 取值同一套：
#: 那边只产出「市热 / 市短 / 未定」三个值，这里只认前两个。
CONTRACT_SIDE_HOT = '市热'
CONTRACT_SIDE_SHORT = '市短'


def to_attribution_contract(result: IdentificationResult) -> dict[str, Any]:
    """把 v3 `IdentificationResult` 映射成 `attribution_direction` 的返回形状。

    **只产出契约里的四个键，不多不少**（形状取自指定的输出契约）：

        {'direction': '胜'|'平'|'负'|'',
         'from_counts': bool,
         'side': '市热'|'市短'|'',
         'counts': {'胜': n, '平': n, '负': n}}   # 三键恒在

    多一个键就是在定义新契约：调用方一旦读它，这个接缝就再也换不回去了。
    判别过程的可读理由留在 `result.direction_reason`，需要的人直接读
    `IdentificationResult`，不经这条契约。

    ## 为什么四键各自是这个取值（逐项给依据，不靠约定俗成）

    * `direction`：**只有** `胜/平/负` 算方向。`DIRECTION_UNDECIDED`（「未定」）
      与任何非三向取值一律映射成空串 —— 契约里空串就是「没有方向」，下游
      据此不收窄池子。把「未定」原样漏进 `direction` 会让下游把它当一个方向用。
    * `from_counts`：`direction` 非空时为 True。v3 的方向**永远**由本场数据
      算出（同向数量之和 + 偏离度 + 平局保护的连续数学），**不存在**「退回
      池内理论概率质量」那条兜底链，所以「有方向」等价于「归因侧给出了方向」。
      未定时为 False —— 没有方向，就谈不上「由只数定出」。这条与
      `attribution_direction` 的语义一致：`from_counts` 区分的是「归因定出」
      与「兜底猜出」，不是「用了乘法还是用了比较」。
    * `side`：取 `likely_matrix` 的 `市热` / `市短`。方向未定时 v3 把
      `likely_matrix` 写成「未定」（不做侧别反推），这里映射成空串，与
      `attribution_direction` 拿不到侧别时的空值同义。**不猜侧别**。
      注意这与 `attribution_direction` 的 `side`（只数归因落在哪一侧）不是
      同一个概念：v3 的侧别是「比分更易出自哪一侧」的反推读数。两者能对齐，
      是因为 `counts` 必须与 `side` 同源 —— 见下一条。
    * `counts`：**该侧**在三向上的项数，即 `matrix_comparison[d]['hot_count']`
      或 `['short_count']`，与 `side` 取同一列。这保持了
      `attribution_direction` 里 `counts` 的原义（归因侧各方向有多少只），
      不是 `combined_sum`（那是两侧之和，换了量纲会让人把 13/5/13 读成
      「一侧 13 只」）。侧别未定时三键为 0：没有侧别就没有「该侧项数」，
      填 combined_sum 会凭空造出一个侧别。

    ## 两个「方向已定但侧别为空」的取值组合（不是缺陷，是如实映射）

    1. `平` 且平局分流不可用（`G_attack` 缺）—— `_judge_matrix_from_direction`
       返回「未定」。此时 `direction='平'`、`from_counts=True`、`side=''`、
       `counts` 三键全 0。
    2. 胜/负，但该方向上**市短与市热两组都 0 项** —— 侧别反推不出，同样
       `side=''`、`counts` 三键全 0，且 `IdentificationResult.degraded=True`
       并在 `missing` 里点名「{方向}向侧别不可判」。

    两种都不把 `combined_sum` 顶上来：那会凭空造出一个侧别。

    ## 不做的事

    * 不读、不写任何全局状态，不 import pipeline，**不改** `result`；
    * 不把 `direction_assessments` / `matrix_comparison` / `draw_protection`
      折进返回值 —— 那些是 v3 的完整留痕，调用方要就该直接读 `result`。
    """
    if not isinstance(result, IdentificationResult):
        raise TypeError(
            f'to_attribution_contract 需要 IdentificationResult，收到 {type(result).__name__}'
        )

    direction = result.predicted_direction
    decided = direction in DIRECTIONS
    direction_out = direction if decided else ''

    side_raw = result.likely_matrix
    side = side_raw if side_raw in (CONTRACT_SIDE_HOT, CONTRACT_SIDE_SHORT) else ''

    counts = {d: 0 for d in DIRECTIONS}
    comparison = result.matrix_comparison if isinstance(result.matrix_comparison, Mapping) else {}
    if side:
        key = 'hot_count' if side == CONTRACT_SIDE_HOT else 'short_count'
        for d in DIRECTIONS:
            entry = comparison.get(d)
            if isinstance(entry, Mapping):
                counts[d] = int(entry.get(key) or 0)

    return {
        'direction': direction_out,
        'from_counts': bool(direction_out),
        'side': side,
        'counts': counts,
    }
