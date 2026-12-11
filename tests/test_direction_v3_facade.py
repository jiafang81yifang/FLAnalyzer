"""`evaluate_match_direction`（唯一门面）的最小但有牙覆盖。

## 为什么这个文件必须存在

`evaluate_match_direction` 在本分支原先 **0 条测试**，而它正是 docstring 里写的
「仲裁层 / 报告层唯一需要调用的入口」。一个零覆盖的门面等于没人知道它坏了 ——
它一旦返回错形状，下游（契约映射、报告层）会静默拿到空方向而不报错。

四条覆盖，每条都对应一个具体的失效方式：

| 测试 | 抓什么 |
|---|---|
| `test_priced_rows_yield_a_direction` | 正常路径根本不工作（恒「未定」/ 形状错） |
| `test_no_priced_rows_is_unavailable_not_a_guess` | 无有价表时编一个方向 |
| `test_missing_lambda_keeps_the_direction_but_drops_the_pool` | λ 缺席被当成「定不了方向」 |
| `test_undecided_maps_to_empty_contract` | 「未定」漏进契约的 `direction` |

每条都用**行为断言**（不是「函数被调用过」），实现被改坏时会红 ——
第 3 条尤其如此：它同时断言「方向与 λ 有值时相同」和「池为空 + degraded」，
任一侧被改都会红。
"""
from __future__ import annotations

import pytest

import score_direction_v3 as v3


def _row(score: str, direction: str, market: float, jc: float, prob_diff: float) -> dict:
    """最小 31 表行（与 `_raw_odds_rows` 同形状）。"""
    return {
        'score': score, 'wdl': direction, 'market': market, 'jc': jc,
        'diff': round(market - jc, 2), 'diff_exact': market - jc,
        'prob_diff': prob_diff, 'missing': False,
    }


#: 一组能真的判出方向的行集（胜向明显占优）。
#: `prob_diff` 的符号决定市热/市短分组，`market-jc` 决定 `signed_diff`/`deviation`。
_ROWS = [
    _row('1-0', '胜', 6.0, 9.0, 3.0),
    _row('2-0', '胜', 8.0, 11.0, 2.4),
    _row('0-0', '平', 11.0, 12.0, 1.2),
    _row('1-1', '平', 9.5, 10.6, 1.0),
    _row('0-1', '负', 13.0, 12.0, -1.5),
]

#: 平局臂真的能赢的一组行（平向三项在价、组内项数与偏离度都占优）。
#: 「缺 λ 只影响分流」这条只有在方向**是平**时才可观察——方向是胜/负时
#: λ 与本结论无关，degraded 也就不该被点亮。
_DRAW_ROWS = [
    _row('1-0', '胜', 6.0, 9.0, 1.0),
    _row('2-0', '胜', 8.0, 11.0, 0.8),
    _row('0-0', '平', 11.0, 9.0, 3.0),
    _row('1-1', '平', 9.0, 7.0, 2.6),
    _row('2-2', '平', 16.0, 13.0, 2.2),
    _row('0-1', '负', 13.0, 12.0, -1.5),
]


# --------------------------------------------------------------------------- #
# 1. 正常路径
# --------------------------------------------------------------------------- #
def test_priced_rows_yield_a_direction() -> None:
    """有价 31 表 + λ → `available=True`、给出方向、不标 degraded。"""
    out = v3.evaluate_match_direction(_ROWS, lam_home=2.6, lam_away=2.0)
    assert out['available'] is True, out.get('reason')
    assert out['degraded'] is False, out.get('missing')
    assert out['predicted_direction'] in v3.DIRECTIONS, out['predicted_direction']
    # 形状：门面承诺的键必须都在（少一个下游就 `.get()` 到 None 而不报错）
    for key in ('predicted_direction', 'direction_reason', 'likely_matrix',
                'matrix_reason', 'draw_sub_pool', 'direction_assessments',
                'matrix_comparison', 'dir_metrics'):
        assert key in out, f'门面缺键 {key}'
    # 三向得分必须真的算过（不是空 dict 冒充）
    assert set(out['direction_assessments']) == set(v3.DIRECTIONS), out['direction_assessments']


# --------------------------------------------------------------------------- #
# 2. 无有价表 → available=False，不猜方向
# --------------------------------------------------------------------------- #
def test_no_priced_rows_is_unavailable_not_a_guess() -> None:
    """空行集 → `available=False` + 未定 + degraded，且**不给**任何方向。"""
    out = v3.evaluate_match_direction([], lam_home=2.6, lam_away=2.0)
    assert out['available'] is False
    assert out['degraded'] is True
    assert out['predicted_direction'] == v3.DIRECTION_UNDECIDED, out['predicted_direction']
    assert out['draw_sub_pool'] is None
    assert out['reason'], '不可用时必须给原因'

    # 只有缺赔行（score 在、market/jc 都 None）同样算「无有价」
    missing_only = [
        {'score': '1-0', 'wdl': '胜', 'market': None, 'jc': None,
         'diff': None, 'diff_exact': None, 'prob_diff': None, 'missing': True},
    ]
    out2 = v3.evaluate_match_direction(missing_only, lam_home=2.6, lam_away=2.0)
    assert out2['available'] is False, out2
    assert out2['predicted_direction'] == v3.DIRECTION_UNDECIDED


# --------------------------------------------------------------------------- #
# 3. 缺 λ → 方向照出、池为空、degraded（用户裁决的新口径）
# --------------------------------------------------------------------------- #
def test_missing_lambda_keeps_the_direction_but_drops_the_pool() -> None:
    """λ 缺席**不得**改变方向，只让「定平后的分流」给不出比分池。

    三个断言缺一不可：
    * 方向与「λ 有值」时**相同** —— 抓「λ 缺席导致方向变了」；
    * `draw_sub_pool is None` —— 抓「没分流却编一个池」；
    * `degraded=True` 且 `missing` 点名 `G_attack` —— 抓「静默降级」。
    """
    with_lam = v3.evaluate_match_direction(_DRAW_ROWS, lam_home=2.6, lam_away=2.0)
    without = v3.evaluate_match_direction(_DRAW_ROWS, lam_home=None, lam_away=None)
    assert with_lam['predicted_direction'] == '平', with_lam['predicted_direction']
    assert with_lam['degraded'] is False, with_lam.get('missing')

    assert without['predicted_direction'] == with_lam['predicted_direction'], (
        f'λ 缺失把方向从 {with_lam["predicted_direction"]!r} 改成了 '
        f'{without["predicted_direction"]!r} —— 方向由同向和 + 均差/偏离度定，'
        'λ 只影响定平后的分流'
    )
    assert without['predicted_direction'] in v3.DIRECTIONS, without['predicted_direction']
    assert without['draw_sub_pool'] is None, without['draw_sub_pool']
    assert without['degraded'] is True, '分流缺失却没标 degraded'
    assert 'G_attack' in ' '.join(without['missing'] or []), without['missing']


# --------------------------------------------------------------------------- #
# 4. 未定 → 契约空串
# --------------------------------------------------------------------------- #
def test_undecided_maps_to_empty_contract() -> None:
    """门面给「未定」时，契约的 `direction` 必须是空串，不是「未定」。"""
    out = v3.evaluate_match_direction([], lam_home=None, lam_away=None)
    assert out['predicted_direction'] == v3.DIRECTION_UNDECIDED

    # 用一个「未定」的 IdentificationResult 走映射（门面返回 dict，
    # 这里要的是契约那条接缝本身）
    undecided = v3.IdentificationResult(
        predicted_direction=v3.DIRECTION_UNDECIDED,
        direction_reason='测试构造',
        likely_matrix='未定',
        matrix_reason='测试构造',
        draw_sub_pool=None,
        direction_assessments={},
        matrix_comparison={},
    )
    contract = v3.to_attribution_contract(undecided)
    assert contract['direction'] == '', contract
    assert contract['from_counts'] is False
    assert contract['side'] == ''
    assert contract['counts'] == {'胜': 0, '平': 0, '负': 0}


@pytest.mark.parametrize('rows,expect_available', [
    ([], False),
    (_ROWS, True),
])
def test_available_flag_tracks_priced_rows(rows, expect_available) -> None:
    """`available` 只跟「有没有有价行」走，别被指标缺失顺手改掉。"""
    out = v3.evaluate_match_direction(rows, lam_home=2.6, lam_away=2.0)
    assert out['available'] is expect_available, out.get('reason')
