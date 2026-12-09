"""构造**去水口径下精确可控**的 31 全表：给定哪些项市热 / 市短 / 边界。

## 为什么需要这个模块

市热/市短的判据是**去水隐含概率差**（`split_hot_short` → `_row_prob_diff`）：
两侧各自按**同一批有价行**把 1/odds 归一成 100，再相减。于是

* 判据不依赖返奖率水平（整列缩放被约掉）；
* 但「市热项竞彩 ×0.9、其余不动」这种造法**凑不出边界**——只要有一项被扰动，
  两个归一总量就不相等，那些「不动」的项会整体偏向同一侧。

所以夹具必须在**概率空间**里指定目标比：设市均侧概率 `p`、竞彩侧概率 `q`，
令 `q_i = p_i · w_i / Z`，其中 `Z = Σ p_i·w_i`。于是 `w_i` 小于 `Z` 的项判市热、
大于的判市短、**恰好等于** `Z` 的项两侧概率逐位相等 ⇒ 边界。`Z` 由

    Σ(p·g) = 1 + δ·(P_short − P_hot)

其中 `g` 是逐项概率系数（市热 `1−δ`、市短 `1+δ`、边界 `1`）。三组的符号对任何
分布恒成立，`δ>0` 即可——详见 `build()` 里的推导。

## 用法

    from devig_fixtures import pack_from_buckets
    pack = pack_from_buckets(hot=[...], short=[...], edge=[...], market=MARKET)

`market` 只提供**市均赔率**（形状决定各比分的基础概率），竞彩列由上面的
概率比反解。返回的是 `DeepSeekAnalyzer.build_theo_mkt_31_pack` 的产物，
与生产链路同一份构建器。
"""
from __future__ import annotations

from typing import Any

DEFAULT_LAMBDAS = (1.45, 1.10)


def build(
    analyse: Any,
    options: list[str],
    *,
    hot: list[str] | None = None,
    short: list[str] | None = None,
    edge: list[str] | None = None,
    market: dict[str, float] | None = None,
    hot_delta: float = 0.04,
    short_delta: float = 0.04,
    step: float = 0.001,
    lam: tuple[float, float] = DEFAULT_LAMBDAS,
) -> dict:
    """按「市热 / 市短 / 边界」三组精确构造 31 全表。

    未在 `hot` / `short` / `edge` 中点名的项：给了 `edge` 就一律当边界
    （最常用的形状）；没给 `edge` 则默认全部当边界。
    """
    market = dict(market or {option: 10.0 + index for index, option in enumerate(options)})
    hot = list(hot or [])
    short = list(short or [])
    if edge is None:
        edge = [option for option in options if option not in set(hot) | set(short)]
    else:
        edge = list(edge)
    assert set(hot) | set(short) | set(edge) == set(options), (
        f'夹具必须覆盖全部 {len(options)} 项；缺 '
        f'{sorted(set(options) - (set(hot) | set(short) | set(edge)))}'
    )
    assert not (set(hot) & set(short)) and not (set(hot) & set(edge)) and not (set(short) & set(edge))
    assert set(market) >= set(options), f'market 缺 {sorted(set(options) - set(market))}'

    p = {option: 1.0 / market[option] for option in options}
    total = sum(p.values())
    p = {option: value / total for option, value in p.items()}

    #: ## 精确三分要求什么（推导，不是猜）
    #:
    #: 归一化后 `q_i = p_i·g_i / Σ(p·g)`。边界项要**逐位**相等（`p_i = q_i`），
    #: 就必须 `g_i = Σ(p·g)`；三条边界的 g 都等于同一个 Σ，于是
    #:
    #:     Σ(p·g) = Σ(p·g)   ⇒   1 − P_edge = (1−α)·P_hot + (1+β)·P_short
    #:
    #: 而 `P_edge = 1 − P_hot − P_short`，代入化简得
    #:
    #:     **α·P_hot = β·P_short**
    #:
    #: 这是必要条件，不是可选的调参。它有两个直接后果：
    #:
    #: 1. **一侧为空 ⇒ 不可能有精确边界**。若 `P_short = 0` 而 `P_hot > 0`，
    #:    上式要求 α = 0，即市热一侧零信号。所以「市热 2 项 + 其余 29 项边界」
    #:    这种夹具在去水口径下**数学上不存在**（旧口径下它 trivially 成立，
    #:    因为 `jc = market` 就够）。需要单侧夹具的用例必须两侧都给项，
    #:    或改用「整列同价」造边界。
    #: 2. **组内差异不能破坏上式**。排序类断言要组内幅度不同，所以扰动必须
    #:    按概率质量做**零和**调整：`Σ p_i·α_i = α·P_hot`（市短同理）。
    #:
    #: 下面按这个构造：先取 `k = δ·min(P_hot, P_short)`，再令
    #: `α = k/P_hot`、`β = k/P_short`，两者都 ≤ δ 且都 > 0。
    if not hot and not short:
        # 两侧都空 = 整列同价（31 项全边界）。这是去水口径下**唯一**合法的
        # 「两套分布全空」构造，对应「这一场两家报价形状完全相同」。
        return analyse.build_theo_mkt_31_pack(
            [], jc_score_odds=dict(market), extra_market_odds=market,
            lam_home=lam[0], lam_away=lam[1],
            market_provenance={k: 'desktop_cs' for k in market},
        )
    if not hot or not short:
        raise ValueError(
            '去水口径下精确三分要求两侧都有项（α·P_市热 = β·P_市短）。'
            f'本调用给出的市热 {len(hot)} 项 / 市短 {len(short)} 项。'
            '只要一侧为空，其余项就不可能同时精确落在边界上——'
            '请给两侧各至少一项，或用「整列同价」构造全边界表。'
        )
    mass_hot = sum(p[score] for score in hot)
    mass_short = sum(p[score] for score in short)
    k = min(hot_delta, short_delta) * min(mass_hot, mass_short)
    alpha = k / mass_hot
    beta = k / mass_short

    def _split_delta(scores: list[str], total_delta: float) -> dict[str, float]:
        """把 `total_delta` 按概率质量拆给组内各项，且 `Σ p_i·δ_i = total_delta`。"""
        weights_raw = {s: 1.0 + step * (index - (len(scores) - 1) / 2.0)
                       for index, s in enumerate(scores)}
        denom = sum(p[s] * weights_raw[s] for s in scores)
        return {
            s: total_delta * weights_raw[s] / denom
            for s in scores
        }

    delta_hot = _split_delta(hot, alpha * mass_hot)
    delta_short = _split_delta(short, beta * mass_short)

    weights: dict[str, float] = {}
    for score in hot:
        weights[score] = 1.0 - delta_hot[score]
    for score in short:
        weights[score] = 1.0 + delta_short[score]
    for score in edge:
        weights[score] = 1.0

    raw = {score: p[score] * weights[score] for score in options}
    raw_total = sum(raw.values())
    # 校验：Σ(p·g) 必须精确为 1（边界项才可能逐位相等）。
    assert abs(raw_total - 1.0) < 1e-12, raw_total
    # **不取整**：边界项要求两侧归一概率逐位相等，取整会留下越过 `_DIFF_EPS`
    # （1e-9）的残差，把边界项判成有方向。
    jc = {score: 1.0 / raw[score] for score in options}
    return analyse.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=lam[0], lam_away=lam[1],
        market_provenance={k: 'desktop_cs' for k in market},
    )
