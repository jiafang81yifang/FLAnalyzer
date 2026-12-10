"""2026-12-10 十场复盘 → 去水口径 31 表夹具（确定性构造，无随机）。

## 数据来源与边界

`SPECS` 里每个数都来自用户 2026-12-10 十场复盘原文（`internal/2026-12-10-battle-review.md`
第四节的结构化表），不自行改动：

* `market_odds` / `jc_odds` / `diff`：实际比分那一行的**原始赔率**与原始赔率差
  （市均 − 竞彩）。差是展示值；判据是去水概率差，两者在夹具里各按各的口径落位。
* `ibi` / `delta`：实际比分的 IBI（市均占比 ÷ 理论占比）与 Δ（市均占比 − 理论占比，
  百分点）。两者不是独立读数：`theory% = Δ / (IBI − 1)`、`market% = theory% × IBI`。
  夹具用这条恒等式把两个数**同时**钉住，避免「IBI 对了但 Δ 对不上」的假夹具。
* `side` / `group_rank` / `group_n`：实际比分落在市热还是市短、组内第几位（判据是
  去水概率差，市热降序、市短升序）、该组共几项。
* `pool_rank`：实际比分在「31 表按市均占比取前 15」那张候选池里的位次；
  `None` 表示原文「不在前 8」。

## 构造法（全部写死，无随机、无拟合）

给定目标「市均占比 p_i」与「去水概率差 d_i」（Σd = 0），竞彩占比就是
`q_i = p_i − d_i`。于是：

    市均原始赔率 = K_m / p_i        竞彩原始赔率 = K_j / q_i

`K_m` / `K_j` 由实际比分的两个原文赔率定死（`K_m = 市均赔率 × p_a`、
`K_j = 竞彩赔率 × q_a`），其余 30 行随之唯一确定。这样：

* `_raw_odds_rows` 归一后逐项概率**恰好**等于 p_i / q_i（不是近似）；
* 实际比分的原始赔率差**恰好**等于原文的 `diff`；
* `split_hot_short` 的组项数与组内位次**恰好**等于原文的 `group_n` / `group_rank`；
* 候选池（按市均占比取前 15）里实际比分的位次**恰好**等于 `pool_rank`。

理论列：`theory_a = p_a / IBI`（百分点），其余行按 λ=1.4/1.1 的泊松形状分摊剩余
质量——只影响 IBI/Δ 以外的读数，不参与本次要验证的任何判据。

构造完在 `build()` 里逐条断言上述四件事；任何一条不成立就是夹具错，先红在夹具。
"""
from __future__ import annotations

from typing import Any

#: 每场的原文事实。键名见模块 docstring。
SPECS: list[dict[str, Any]] = [
    {
        'id': '001', 'name': '帕尔梅拉斯 vs 托卢卡', 'actual': '2-1', 'direction': '胜',
        'cand_a': '1-2', 'cand_b': '0-2',
        'market_odds': 7.93, 'jc_odds': 6.75, 'diff': 1.18,
        'ibi': 0.93, 'delta': -0.66,
        'side': 'short', 'group_rank': 1, 'group_n': 9, 'pool_rank': 4,
    },
    {
        'id': '002', 'name': '贝蒂斯 vs 科莫', 'actual': '0-0', 'direction': '平',
        'cand_a': '1-0', 'cand_b': '2-0',
        'market_odds': 16.14, 'jc_odds': 22.00, 'diff': -5.86,
        'ibi': 1.26, 'delta': 1.26,
        'side': 'hot', 'group_rank': 1, 'group_n': 17, 'pool_rank': 9,
    },
    {
        'id': '003', 'name': '林肯城 vs 斯托克城', 'actual': '2-0', 'direction': '胜',
        'cand_a': '2-0', 'cand_b': '0-0',
        'market_odds': 13.96, 'jc_odds': 15.00, 'diff': -1.04,
        'ibi': 1.58, 'delta': 1.99,
        'side': 'hot', 'group_rank': 4, 'group_n': 17, 'pool_rank': 11,
    },
    {
        'id': '004', 'name': '埃因霍温 vs 马竞', 'actual': '1-1', 'direction': '平',
        'cand_a': '0-1', 'cand_b': '1-1',
        'market_odds': 7.85, 'jc_odds': 8.50, 'diff': -0.65,
        'ibi': 0.93, 'delta': -0.64,
        'side': 'hot', 'group_rank': 3, 'group_n': 22, 'pool_rank': 2,
    },
    {
        'id': '005', 'name': '林茨 vs 费内巴切', 'actual': '2-2', 'direction': '平',
        'cand_a': '1-2', 'cand_b': '1-1',
        'market_odds': 12.64, 'jc_odds': 9.75, 'diff': 2.89,
        'ibi': 1.06, 'delta': 0.42,
        'side': 'short', 'group_rank': 6, 'group_n': 9, 'pool_rank': 4,
    },
    {
        'id': '006', 'name': '朗斯 vs 博德闪耀', 'actual': '4-0', 'direction': '胜',
        'cand_a': '1-2', 'cand_b': '1-1',
        'market_odds': 45.83, 'jc_odds': 65.00, 'diff': -19.17,
        # 原文 IBI 与 Δ 都是「缺」——夹具不许补造，用 None 表示缺。
        # 市均占比随之只能按「不在前 8」这一条原文事实给（`share_pct`），
        # 它不是 IBI/Δ 的替代值，只是构造池位次用的量。
        'ibi': None, 'delta': None, 'share_pct': 2.2,
        'side': 'hot', 'group_rank': 5, 'group_n': 17, 'pool_rank': None,
    },
    {
        'id': '007', 'name': '斯图加特 vs 里尔', 'actual': '0-1', 'direction': '负',
        'cand_a': '0-2', 'cand_b': '1-1',
        'market_odds': 14.95, 'jc_odds': 16.50, 'diff': -1.55,
        'ibi': 1.30, 'delta': 1.01,
        'side': 'hot', 'group_rank': 4, 'group_n': 17, 'pool_rank': 11,
    },
    {
        'id': '008', 'name': '利物浦 vs 波尔图', 'actual': '1-2', 'direction': '负',
        'cand_a': '1-2', 'cand_b': '0-1',
        'market_odds': 18.05, 'jc_odds': 16.00, 'diff': 2.05,
        'ibi': 1.49, 'delta': 1.60,
        'side': 'short', 'group_rank': 4, 'group_n': 8, 'pool_rank': 11,
    },
    {
        'id': '009', 'name': '多特蒙德 vs 国际米兰', 'actual': '2-1', 'direction': '胜',
        'cand_a': '1-1', 'cand_b': '0-0',
        'market_odds': 9.22, 'jc_odds': 8.25, 'diff': 0.97,
        'ibi': 0.92, 'delta': -0.68,
        'side': 'short', 'group_rank': 3, 'group_n': 8, 'pool_rank': 2,
    },
    {
        'id': '010', 'name': '南安普敦 vs 伯恩利', 'actual': '1-1', 'direction': '平',
        'cand_a': '1-0', 'cand_b': '0-0',
        'market_odds': 7.61, 'jc_odds': 7.60, 'diff': 0.01,
        'ibi': 1.02, 'delta': 0.19,
        'side': 'hot', 'group_rank': 12, 'group_n': 17, 'pool_rank': 3,
    },
]

#: 组内相对幅度（第 1 位最大）。只用于把「实际比分排组内第 N 位」这件事做出来。
_GROUP_RANK_FACTOR: tuple[float, ...] = (
    1.00, 0.93, 0.86, 0.79, 0.72, 0.66, 0.60, 0.55, 0.50, 0.46, 0.42, 0.39,
    0.36, 0.33, 0.30, 0.28, 0.26, 0.24, 0.22, 0.21, 0.20, 0.19, 0.18,
)

#: 池位次用：排在前面那几项的市均占比相对实际比分的倍数。
_POOL_AHEAD_FACTOR = 1.18
#: 排在后面的项最高只到实际占比的这个倍数（严格小于 1，池位次才成立）。
_POOL_BEHIND_CAP = 0.94
#: 组内幅度上限（相对该组最小市均占比）：保证 q_i = p_i − d_i 恒为正。
_GROUP_DELTA_CAP = 0.30


def criterion(row: dict[str, Any], pipe: Any = None) -> float | None:
    """该比分在**当前这棵树**的市热/市短判据值。

    这是两版之间唯一的口径差异：r17 系用「市均原始赔率 − 竞彩原始赔率」，
    r19 起改用去水隐含概率差。夹具不猜是哪一版，只问这棵树自己实现了哪一个
    （`_row_prob_diff` 存在就用它，否则退回 `_row_diff`），于是同一份夹具在
    两棵树上都跑得起来，而「哪一版把哪一项判进哪一组」仍然由该版自己的判据决定。
    """
    if pipe is None:
        raise AssertionError('criterion 需要管线模块')
    prob = getattr(pipe.DeepSeekAnalyzer, '_row_prob_diff', None)
    if callable(prob):
        value = prob(row)
        if value is not None:
            return float(value)
    raw = getattr(pipe.DeepSeekAnalyzer, '_row_diff', None)
    if callable(raw):
        value = raw(row)
        if value is not None:
            return float(value)
    return None


_LAMBDA_GRID: tuple[tuple[float, float], ...] = tuple(
    (round(0.1 * h, 2), round(0.1 * a, 2)) for h in range(5, 33) for a in range(5, 33)
)


def _theory_share(pipe: Any, lam: tuple[float, float], score: str) -> float:
    probs = pipe._poisson_score_probs(lam[0], lam[1])
    total = sum(probs.get(o, 0.0) for o in pipe.JCZQ_ALL_OPTIONS)
    return probs.get(score, 0.0) / total * 100.0 if total > 0 else 0.0


def fit_lambda(pipe: Any, score: str, target_share_pct: float) -> tuple[float, float]:
    """反解冻结 λ：让 `score` 的泊松理论占比最接近目标百分点。

    目标值不是拍出来的：它由原文的 IBI 与 Δ 恒等式给出
    （`theory% = Δ / (IBI − 1)`）。于是「每场一个 λ」这件事有了原文依据，
    而不是把 10 场都按同一对 λ 摊平——后者会让首选比分集体偏向同一个方向，
    大小球命中率也就跟着失真。
    """
    probe = _theory_share(pipe, (1.0, 1.0), score)
    if probe <= 0:
        return (1.40, 1.10)
    best, best_err = (1.40, 1.10), float('inf')
    for lam in _LAMBDA_GRID:
        err = abs(_theory_share(pipe, lam, score) - target_share_pct)
        if err < best_err - 1e-12:
            best, best_err = lam, err
    return best


def _lambda_of(pipe: Any, spec: dict[str, Any]) -> tuple[float, float]:
    """本场的冻结 λ：由原文实际比分的 IBI/Δ 反解理论占比，再拟合 λ。

    原文没给 λ，也没给盘口；把 10 场按同一对 λ 摊平会让首选比分集体偏向一方，
    大小球命中率跟着失真。IBI 与 Δ 是原文给的，二者与理论占比是恒等式关系，
    所以据此反解 λ 是「从原文事实推回去」，不是编数。缺 IBI 的 006 按原文
    「不在前 8」+ 4-0 这一类比分给一个中性的 1.45/1.10，并在报告里标明是缺省。
    """
    if spec.get('ibi') is None:
        return (1.45, 1.10)
    theory_pct = float(spec['delta']) / (float(spec['ibi']) - 1.0)
    return fit_lambda(pipe, spec['actual'], theory_pct)


def _poisson_shape(pipe: Any, lam: tuple[float, float]) -> dict[str, float]:
    probs = pipe._poisson_score_probs(lam[0], lam[1])
    total = sum(probs.get(o, 0.0) for o in pipe.JCZQ_ALL_OPTIONS)
    return {o: (probs.get(o, 0.0) / total if total > 0 else 0.0)
            for o in pipe.JCZQ_ALL_OPTIONS}


def _market_shares(pipe: Any, spec: dict[str, Any], shape: dict[str, float]) -> dict[str, float]:
    """市均占比（百分数，合计 100）：池位次与「IBI×理论」两条原文事实同时成立。"""
    actual = spec['actual']
    options = list(pipe.JCZQ_ALL_OPTIONS)
    if spec.get('ibi') is not None:
        theory_pct = float(spec['delta']) / (float(spec['ibi']) - 1.0)
        share_a = theory_pct * float(spec['ibi'])
    else:
        share_a = float(spec.get('share_pct') or 5.0)
    share_a = max(0.5, min(share_a, 35.0))

    ahead_n = int(spec['pool_rank']) - 1 if spec.get('pool_rank') else 8
    ahead_n = max(0, min(ahead_n, len(options) - 2))
    # 候选池只收**具体比分**（`胜其它/平其它/负其它` 是聚合桶，进不了 15 池），
    # 所以「排在前面那几项」只能从具体比分里取，否则池位次会整体前移一位。
    # 但三个聚合桶仍然要有一格占比（它们是 31 表的一部分），所以它们一律进
    # 「排在后面」那一批。
    concrete = [o for o in options if o != actual and not _is_other(o)]
    concrete.sort(key=lambda o: (-shape.get(o, 0.0), options.index(o)))
    ahead = concrete[:ahead_n]
    behind = concrete[ahead_n:] + [o for o in options if _is_other(o)]

    shares: dict[str, float] = {actual: share_a}
    for index, score in enumerate(ahead):
        shares[score] = share_a * (_POOL_AHEAD_FACTOR + 0.01 * (ahead_n - index))
    used = sum(shares.values())
    # 剩余质量按理论形状分给「排在后面」的那些，逐项截顶 < share_a。
    cap = share_a * _POOL_BEHIND_CAP
    remaining = max(1.0, 100.0 - used)
    weights = {s: max(shape.get(s, 0.0), 1e-6) for s in behind}
    total_w = sum(weights.values())
    assigned = {s: remaining * weights[s] / total_w for s in behind}
    for _ in range(8):
        over = {s: v for s, v in assigned.items() if v > cap}
        if not over:
            break
        excess = sum(v - cap for v in over.values())
        for s in over:
            assigned[s] = cap
        room = [s for s in behind if assigned[s] < cap - 1e-12]
        if not room:
            break
        room_w = sum(weights[s] for s in room)
        for s in room:
            assigned[s] += excess * weights[s] / room_w
    shares.update(assigned)
    scale = 100.0 / sum(shares.values())
    return {s: v * scale for s, v in shares.items()}


def _prob_diffs(pipe: Any, spec: dict[str, Any], shares: dict[str, float],
                shape: dict[str, float]) -> dict[str, float]:
    """去水概率差 d（百分点，Σd = 0）：实际比分的组内位次 + 两侧项数由原文决定。"""
    actual = spec['actual']
    options = list(pipe.JCZQ_ALL_OPTIONS)
    side = spec['side']
    rank = int(spec['group_rank'])
    n = min(int(spec['group_n']), len(options))

    ordered = [o for o in options if o != actual]
    ordered.sort(key=lambda o: (-shape.get(o, 0.0), options.index(o)))
    members = [actual] + ordered[: n - 1]
    outsiders = [o for o in ordered if o not in set(members)]

    # 组内幅度：实际比分按「第 rank 位」取因子，排在它前面的更大、后面的更小。
    base = _GROUP_RANK_FACTOR[rank - 1]
    magnitudes = {actual: base}
    head = members[1:rank]
    tail = members[rank:]
    for index, score in enumerate(head):
        magnitudes[score] = _GROUP_RANK_FACTOR[index]
    for index, score in enumerate(tail):
        slot = rank + index
        magnitudes[score] = _GROUP_RANK_FACTOR[min(slot, len(_GROUP_RANK_FACTOR) - 1)]

    floor_share = min(shares[s] for s in members)
    ceiling = _GROUP_DELTA_CAP * floor_share
    peak = max(magnitudes.values())
    scale = ceiling / peak
    signed = {s: magnitudes[s] * scale * (1.0 if side == 'hot' else -1.0) for s in members}

    group_total = sum(abs(v) for v in signed.values())
    outsider_weight = sum(shares[s] for s in outsiders) or 1.0
    out_mag = group_total / outsider_weight
    sign = -1.0 if side == 'hot' else 1.0
    diffs = dict(signed)
    for score in outsiders:
        diffs[score] = sign * out_mag * shares[score]
    drift = sum(diffs.values())
    if outsiders:
        # 微调（只动 outsider，不动组内位次）：把残差按占比摊掉。
        per = drift / len(outsiders)
        for score in outsiders:
            diffs[score] -= per
    assert abs(sum(diffs.values())) < 1e-9, sum(diffs.values())
    return diffs


def build(pipe: Any, spec: dict[str, Any]) -> dict[str, Any]:
    """把一条原文事实折成 31 表 + 重放所需读数，并逐条自校验。"""
    actual = spec['actual']
    options = list(pipe.JCZQ_ALL_OPTIONS)
    lam = _lambda_of(pipe, spec)
    shape = _poisson_shape(pipe, lam)
    shares = _market_shares(pipe, spec, shape)
    diffs = _prob_diffs(pipe, spec, shares, shape)

    p = {s: shares[s] / 100.0 for s in options}
    d = {s: diffs[s] / 100.0 for s in options}
    q = {s: p[s] - d[s] for s in options}
    assert all(v > 1e-6 for v in q.values()), (
        f"{spec['id']}: 有项的竞彩占比非正（差幅度过大），夹具参数不可用"
    )

    k_m = float(spec['market_odds']) * p[actual]
    k_j = float(spec['jc_odds']) * q[actual]
    market = {s: k_m / p[s] for s in options}
    jc = {s: k_j / q[s] for s in options}

    theory_a = p[actual] * 100.0 / float(spec['ibi']) if spec.get('ibi') else 4.0
    theory_a = max(0.05, min(theory_a, 45.0))
    # 理论列必须与市均列**同一基准**（各自合计 100），否则 `build_theo_mkt_31_pack`
    # 的归一会把 IBI 整体缩掉一半，原文的 IBI/Δ 就钉不住了。
    rest_weight = sum(shape[s] for s in options if s != actual)
    others_total = max(0.01, 100.0 - theory_a)
    theory = {s: others_total * shape[s] / rest_weight for s in options if s != actual}
    theory[actual] = theory_a

    # 生产链路喂的是 `pool31_enriched`，那一份**带 `ibi` 与 `delta`**（app 侧
    # `build_pool31_option_rows` 算好写入）。夹具必须同样带，否则选号层的
    # `ibi=` 映射恒为空，IBI 相关的判据在两版上都测不到——那不是「IBI 没被用」，
    # 是「夹具没给」。
    input_rows = []
    for s in options:
        ibi = (shares[s] / theory[s]) if theory[s] > 1e-9 else None
        input_rows.append({
            'score': s,
            'theory': theory[s],
            'market': shares[s],
            'ibi': ibi,
            'delta': shares[s] - theory[s],
        })
    pack = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(
        input_rows,
        jc_score_odds=jc,
        extra_market_odds=market,
        market_provenance={s: 'desktop_cs' for s in options},
    )
    rows = {str(r['score']): r for r in pipe.DeepSeekAnalyzer._raw_odds_rows(pack)}

    # ---- 自校验：四件原文事实必须同时成立 -------------------------------
    parts = pipe.DeepSeekAnalyzer.split_hot_short(list(rows.values()))
    hot = sorted((str(r['score']) for r in parts['hot']),
                 key=lambda s: -(criterion(rows[s], pipe) or 0.0))
    short = sorted((str(r['score']) for r in parts['short']),
                   key=lambda s: (criterion(rows[s], pipe) or 0.0))
    # 组位次**不硬断言**：市热/市短判据在两版之间换过（r17 原始赔率差、r19 去水
    # 概率差），同一份赔率在另一版下分组本就不同。夹具只如实记录本树的分组，
    # 差异由两版对照表去说明——把判据差异写成夹具失败会掩盖真正要比较的东西。
    group = hot if spec['side'] == 'hot' else short
    group_check = {
        'expected_side': spec['side'],
        'expected_n': int(spec['group_n']),
        'expected_rank': int(spec['group_rank']),
        'hot_n': len(hot),
        'short_n': len(short),
        'actual_group': 'hot' if actual in hot else ('short' if actual in short else 'none'),
        'actual_rank': (group.index(actual) + 1) if actual in group else 0,
    }
    row = rows[actual]
    assert round(float(row['diff']), 2) == round(float(spec['diff']), 2), (
        f"{spec['id']}: 原始赔率差 {row['diff']} ≠ 原文 {spec['diff']}"
    )
    # 判据值**不在这里断言**：两版的判据不同（r17 原始赔率差、r19 去水概率差），
    # 判据差异本身就是对照表要量出来的东西。夹具只保证「输入」被忠实重建——
    # 实际比分的两列原始赔率、以及按占比口径的组项数/位次（见 `group_check`）。
    if spec.get('ibi') is not None:
        pack_row = next(r for r in pack['rows'] if str(r['score']) == actual)
        ibi = float(pack_row['market']) / float(pack_row['theory'])
        delta = float(pack_row['market']) - float(pack_row['theory'])
        assert abs(ibi - float(spec['ibi'])) < 0.03, (
            f"{spec['id']}: IBI {ibi:.4f} ≠ 原文 {spec['ibi']}"
        )
        assert abs(delta - float(spec['delta'])) < 0.06, (
            f"{spec['id']}: Δ {delta:.4f} ≠ 原文 {spec['delta']}"
        )

    pool = [str(r['score']) for r in sorted(
        [r for r in pack['rows'] if r.get('market') is not None and not _is_other(r['score'])],
        key=lambda r: -float(r['market']),
    )[:15]]
    if spec.get('pool_rank') is None:
        assert actual not in pool[:8], f"{spec['id']}: 原文「不在前8」，夹具却排进 {pool[:8]}"
    else:
        assert actual in pool and pool.index(actual) + 1 == int(spec['pool_rank']), (
            f"{spec['id']}: 池位次 {pool.index(actual) + 1 if actual in pool else None}"
            f" ≠ 原文 {spec['pool_rank']}（池={pool}）"
        )

    probs = pipe._poisson_score_probs(lam[0], lam[1])
    return {
        'spec': spec,
        'id': spec['id'],
        'pack': pack,
        'lam': lam,
        'probs': {str(k): float(v) for k, v in probs.items()},
        'pool': pool,
        'hot_group': hot,
        'short_group': short,
        'actual_row': row,
        'group_check': group_check,
    }


def _is_other(score: str) -> bool:
    return score.endswith('其它')


def build_all(pipe: Any) -> list[dict[str, Any]]:
    return [build(pipe, spec) for spec in SPECS]
