"""`S_draw,raw` 与 β 的守卫：**由本场分布产出、且真的承重**。

## 这一份为什么被重写

原文件钉的是 `S_draw,raw = combined + (1.2 if dev_delta >= 0 else 0.4)` 这条
**逐字公式**，以及 `BETA_DRAW_PROTECT == 8.71` 这个**定值常量**。用户
2026-12-11 第 4、5 条把二值项与五个标定常数一并判为固化形态，要求改为本场
分布——被测对象本身不存在了，所以整份重写。

保留下来的是两条**当时的实测教训**，换成对新实现的等价断言：

1. 「参数改了但没接线」要红 —— 现在钉成「标定出的参数必须真的进得分」，用
   定向变异（把本场 β 换成 0）证明它承重。
2. 零信息场次不许被保护项救成「平」 —— 这条不依赖任何常量，原样保留。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3


def _model(dev_win: float = 1.0, dev_draw: float = 2.0, dev_loss: float = 3.0) -> dict:
    comparison = v3.compare_short_vs_hot_counts(
        {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']},
        {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
    )
    metrics = {'胜': {'signed_diff': -dev_win, 'deviation': dev_win},
               '平': {'signed_diff': -dev_draw, 'deviation': dev_draw},
               '负': {'signed_diff': -dev_loss, 'deviation': dev_loss}}
    model = v3.calibrate_direction_model(comparison, metrics)
    assert model['available'] is True, model
    return model


def _draw_raw(*, combined: int, dev_delta_above_mean: bool, model: dict) -> float | None:
    deviation = 10.0 if dev_delta_above_mean else 0.0
    avg_deviation = 0.0 if dev_delta_above_mean else 10.0
    _profile, score = v3._build_direction_profile(
        direction='平', short_cnt=combined, hot_cnt=0, signed_diff=0.0,
        deviation=deviation, avg_deviation=avg_deviation, model=model,
    )
    return score


@pytest.mark.parametrize('combined', [0, 1, 5, 13])
def test_draw_raw_score_is_continuous_in_the_matches_own_statistics(combined: int) -> None:
    """`S_draw,raw` 是**连续量**：同形状下偏离度差从负到正不给台阶。

    历史实现是 `combined + (1.2 if dev_delta >= 0 else 0.4)`：同一条曲线在
    `dev_delta = 0` 处跳 0.8，两侧各是常数。现在得分 = `exp(mean z)`，z 来自
    本场三向标准化，符号变化只带来连续的位置移动。

    Revert tested：把 `1.2 / 0.4` 加回平局分支 → 第二条断言红。
    """
    model = _model()
    above = _draw_raw(combined=combined, dev_delta_above_mean=True, model=model)
    below = _draw_raw(combined=combined, dev_delta_above_mean=False, model=model)
    assert above is not None and below is not None, (above, below)
    assert above == below, (
        f'combined={combined}: 偏离度差只影响符号时得分不该分叉（{above} vs {below}）'
        f'——分叉就是二值项的指纹')
    for value in (above, below):
        for bonus in (0.4, 1.2):
            assert value != round(combined + bonus, 4), (
                f'S_draw,raw={value} 恰好等于 combined+{bonus}：二值项回来了')


def test_draw_raw_score_follows_the_matches_deviation_tilt() -> None:
    """偏离度在本场三向里排得更靠上时，平局基础分必须更高。"""
    comparison = v3.compare_short_vs_hot_counts(
        {'胜': ['3-1'], '平': ['0-0', '1-1'], '负': ['0-1']},
        {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
    )

    def _score(draw_deviation: float) -> float | None:
        metrics = {'胜': {'signed_diff': -1.0, 'deviation': 1.0},
                   '平': {'signed_diff': -1.0, 'deviation': draw_deviation},
                   '负': {'signed_diff': -3.0, 'deviation': 3.0}}
        model = v3.calibrate_direction_model(comparison, metrics)
        return v3._build_direction_profile(
            direction='平', short_cnt=2, hot_cnt=1, signed_diff=0.0,
            deviation=draw_deviation, avg_deviation=2.0, model=model,
        )[1]

    low = _score(1.5)
    high = _score(6.0)
    assert low is not None and high is not None
    assert high > low, (low, high)


def test_win_and_loss_scores_come_from_the_same_model() -> None:
    """胜/负两向与平局**同源**：三向得分都等于 `calibrate_direction_model` 的输出。

    Revert tested：给胜/负分支写回 `dev_delta*0.35 + 组差*0.15` → 本条红。
    """
    model = _model()
    for direction in ('胜', '平', '负'):
        _p, score = v3._build_direction_profile(
            direction=direction, short_cnt=2, hot_cnt=3, signed_diff=-1.0,
            deviation=1.0, avg_deviation=2.0, model=model,
        )
        assert score == model['scores'][direction], (direction, score)


def test_unavailable_model_makes_every_direction_undecidable() -> None:
    """模型不可用时三向得分一律 `None`，不补任何默认分。

    Revert tested：把 `if not model.get('available')` 分支改成返回 0.0 → 本条红。
    """
    for direction in ('胜', '平', '负'):
        _p, score = v3._build_direction_profile(
            direction=direction, short_cnt=2, hot_cnt=3, signed_diff=-1.0,
            deviation=1.0, avg_deviation=2.0, model={'available': False},
        )
        assert score is None, (direction, score)


def test_the_draw_arm_cannot_decide_a_zero_information_match() -> None:
    """零信息场次里保护项**没有机会**独自定方向。

    三向计数全 0、三向 Δ/偏离度全 0 时，`identify_direction_and_matrix` 在
    保护计算之前就返回「未定」，`direction_assessments` 为空（没算过得分）。
    三种 λ 都试，避免「换个 λ 就被救成平」。
    """
    metrics = {d: {'signed_diff': 0.0, 'deviation': 0.0, 'counted': 0}
               for d in v3.DIRECTIONS}
    empty = {d: [] for d in v3.DIRECTIONS}
    for lam_h, lam_a in ((2.6, 2.6), (5.2, 2.6), (1.3, 0.1)):
        res = v3.identify_direction_and_matrix(
            dir_metrics=metrics, short_matrix=empty, hot_matrix=empty,
            lam_home=lam_h, lam_away=lam_a,
        )
        assert res.predicted_direction == v3.DIRECTION_UNDECIDED, (
            f'λ={lam_h}/{lam_a}: 零信息仍判出 {res.predicted_direction!r}')
        assert res.degraded is True
        assert res.direction_assessments == {}, res.direction_assessments


# --------------------------------------------------------------------------- #
# β：由本场反解、必须真的进决策（原文件「β 改了但没接线」教训的延续）
# --------------------------------------------------------------------------- #
def test_beta_scales_with_the_gap_it_has_to_close() -> None:
    """β 是本场缺口反解出来的量：缺口越大 β 越大，缺口 ≤ 0 时 β = 0。

    Revert tested：把 β 换回固定常量（例如 8.71）→ 第一对断言红。
    """

    def _beta(win: float, draw: float, loss: float) -> dict:
        return v3.calibrate_draw_params(
            s_win=win, s_loss=loss, s_draw_raw=draw,
            n_draw=4, n_win=9, n_loss=9,
            b_draw=0.0,
            deviation_win=3.0, deviation_draw=4.0, deviation_loss=3.0,
            sigma_draw_abs=1.0, struct_spread=1.0,
            lambda_total=2.7, pool_mean_goals=2.5,
        )

    small = _beta(6.0, 4.0, 5.0)
    big = _beta(12.0, 4.0, 5.0)
    assert small['beta'] is not None and big['beta'] is not None, (small, big)
    assert big['beta'] > small['beta'], (small['beta'], big['beta'])

    # 平局基础分已经追平/超过领先臂 → 本场不需要增益，β = 0（不是负值）。
    surplus = _beta(3.0, 9.0, 3.0)
    assert surplus['beta'] == 0.0, surplus
    assert surplus['detail'].get('beta_at_lower_bound') is True, surplus


def test_beta_actually_enters_the_protected_score() -> None:
    """β 必须真的乘进 `gain_term`——「参数改了但没接线」也要红。"""
    out = v3.protected_draw_score(
        s_draw_raw=5.0, c_draw=1.45, w_balance=0.8, b_draw=1.0, beta=3.5,
    )
    assert out['beta'] == 3.5, out
    assert out['gain_term'] == round(3.5 * 0.8, 4), out
    assert out['s_draw_prot'] == round(5.0 * 1.45 + 3.5 * 0.8 + 1.0, 4), out
    assert v3.protected_draw_score(5.0, 1.45, 0.8, 1.0)['available'] is False


#: 一组「β 承重」的输入：平局基础项 + B_draw 已接近但**不足以**越过领先臂，
#: 差额由 β·W_balance 补上。
_BETA_BEARING = {
    'metrics': {
        '胜': {'signed_diff': -5.0, 'deviation': 5.0, 'abs_deltas': [5.0, 5.0]},
        '平': {'signed_diff': -1.0, 'deviation': 1.0, 'abs_deltas': [1.0, 1.0]},
        '负': {'signed_diff': -4.6, 'deviation': 4.6, 'abs_deltas': [4.6, 4.6]},
    },
    'short': {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']},
    'hot': {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
}


def _run_beta_bearing():
    return v3.identify_direction_and_matrix(
        dir_metrics=_BETA_BEARING['metrics'],
        short_matrix=_BETA_BEARING['short'],
        hot_matrix=_BETA_BEARING['hot'],
        lam_home=2.6, lam_away=2.4,
    )


def test_beta_is_load_bearing_for_the_direction(monkeypatch) -> None:
    """把本场标定出的 β 换成 0，方向必须翻走——证明它不是装饰。

    做法：包一层 `calibrate_draw_params`，只把 `beta` 置 0，其余参数原样透传。
    比直接改常量更严格：它证明的是「**这一场的** β 在承重」。

    Revert tested：把 β 从 `S_draw,prot` 里去掉（`gain_term = 0`）→ 本条红。
    """
    with_beta = _run_beta_bearing()
    assert with_beta.predicted_direction == '平', with_beta.predicted_direction
    calc = with_beta.hints['draw_protection']
    assert calc['available'] is True, calc
    prot = calc['protected']
    base = prot['base_term'] + prot['b_draw']
    gain = prot['gain_term']
    comp = max(with_beta.direction_assessments['胜']['score_for_direction'],
               with_beta.direction_assessments['负']['score_for_direction'])
    assert base < comp <= base + gain, (base, comp, gain)

    real = v3.calibrate_draw_params

    def _no_beta(**kwargs):
        out = real(**kwargs)
        if out.get('beta') is not None:
            out = dict(out, beta=0.0)
        return out

    monkeypatch.setattr(v3, 'calibrate_draw_params', _no_beta)
    without_beta = _run_beta_bearing()
    assert without_beta.predicted_direction != '平', (
        f'β 置 0 后仍判平（dir={without_beta.predicted_direction!r}）；'
        f'说明这个场次的 β 不承重（base={base:.3f} comp={comp:.3f} gain={gain:.3f}）')
