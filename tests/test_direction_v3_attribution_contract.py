"""`to_attribution_contract` 的形状守卫：v3 结果 → `attribution_direction` 契约。

## 这个接缝为什么必须单独钉

`to_attribution_contract` 是下一个 PR 接线时唯一的转换点。它一旦错，错的方式
**不会**在 v3 内部暴露：v3 的判别照样正确，只是下游拿到一个形状不对的 dict，
于是「方向为空却收窄了池子」或者「方向写着『未定』被当成第四种方向」——
两类都是静默错误，报告上看不出，只有逐场对比才会发现。

所以这里逐条钉死四件事：

1. **未定 → `direction=''`**：`'未定'` 不许漏进 `direction`；
2. **`from_counts` 的语义**：有方向即 True（v3 的方向始终由本场数据算出），
   未定即 False；
3. **`counts` 三键恒在**，且是**该侧**项数，不是 `combined_sum`；
4. **纯函数**：不改入参、不依赖任何全局状态。

`counts` 的取值还有一条容易写错的地方：侧别未定时三键必须全为 0。填
`combined_sum` 会让「没有侧别」凭空长出一个侧别，报告里就会出现
「市热 13/5/13」这种既没侧别又像有侧别的读数。
"""
from __future__ import annotations

import copy
import inspect

import pytest

import score_direction_v3 as v3

#: 非零信息：这条输入在三向都有项数差异，能真的判出方向（不是恒「未定」）。
_METRICS = {
    '胜': {'signed_diff': -9.0, 'deviation': 9.0},
    '平': {'signed_diff': -2.0, 'deviation': 2.0},
    '负': {'signed_diff': -1.0, 'deviation': 1.0},
}
_SHORT = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
_HOT = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}

#: 契约里必须出现的四个键（用户 2026-12-10 逐字给定）。
REQUIRED_KEYS = ('direction', 'from_counts', 'side', 'counts')


def _decided() -> object:
    result = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS, short_matrix=_SHORT, hot_matrix=_HOT,
        lam_home=2.6, lam_away=2.6,
    )
    assert result.predicted_direction in v3.DIRECTIONS, result.predicted_direction
    assert result.degraded is False, result.missing
    return result


def _undecided() -> object:
    result = v3.identify_direction_and_matrix(
        dir_metrics={}, short_matrix={}, hot_matrix={},
        lam_home=None, lam_away=None,
    )
    assert result.predicted_direction == v3.DIRECTION_UNDECIDED, result.predicted_direction
    return result


# --------------------------------------------------------------------------- #
# 1. 形状
# --------------------------------------------------------------------------- #
def test_contract_always_has_the_four_required_keys() -> None:
    """已定 / 未定两条路径都要给出四个必需键，类型也要对。"""
    for result in (_decided(), _undecided()):
        contract = v3.to_attribution_contract(result)
        for key in REQUIRED_KEYS:
            assert key in contract, f'缺少契约键 {key}：{sorted(contract)}'
        assert isinstance(contract['direction'], str)
        assert isinstance(contract['from_counts'], bool)
        assert isinstance(contract['side'], str)
        assert isinstance(contract['counts'], dict)


def test_contract_has_no_keys_beyond_the_specified_contract() -> None:
    """键集**恰好**是那四个，多一个都不行。

    多余键会被下游读走，这个接缝就换不回去了：删掉它要改调用方，留着它就
    成了事实上的第二套契约。判别理由留在 `result.direction_reason`，不经这里。
    """
    for result in (_decided(), _undecided()):
        contract = v3.to_attribution_contract(result)
        assert set(contract) == set(REQUIRED_KEYS), (
            f'契约键集必须是 {sorted(REQUIRED_KEYS)}，实际 {sorted(contract)}'
        )


def test_counts_always_has_exactly_three_direction_keys() -> None:
    """`counts` 三键恒在，且**只有**这三个键（多一个就是新量纲混进来了）。"""
    for result in (_decided(), _undecided()):
        counts = v3.to_attribution_contract(result)['counts']
        assert set(counts) == set(v3.DIRECTIONS), counts
        assert all(isinstance(v, int) for v in counts.values()), counts


# --------------------------------------------------------------------------- #
# 2. 未定 → 空方向
# --------------------------------------------------------------------------- #
def test_undecided_maps_to_empty_direction_and_no_side() -> None:
    """`未定` 不许原样漏出去：`direction=''`、`side=''`、`from_counts=False`。"""
    contract = v3.to_attribution_contract(_undecided())
    assert contract['direction'] == '', contract
    assert contract['direction'] not in v3.DIRECTIONS
    assert contract['from_counts'] is False, '未定却声称由只数定出方向'
    assert contract['side'] == '', '方向未定时不许反推侧别'
    assert contract['counts'] == {'胜': 0, '平': 0, '负': 0}, (
        f'侧别未定时 counts 必须是 0，不能填 combined_sum：{contract["counts"]}'
    )


def test_undecided_direction_is_never_the_literal_undecided() -> None:
    """硬钉一条：契约里的 `direction` 永远不是 `'未定'` 这个字面量。

    下游按 `direction in ('胜','平','负')` 分支，漏进「未定」会被当成
    「有方向但不在三向内」，于是池子被收窄到空 —— 静默的空池。
    """
    contract = v3.to_attribution_contract(_undecided())
    assert contract['direction'] != v3.DIRECTION_UNDECIDED
    assert v3.DIRECTION_UNDECIDED not in (contract['direction'], contract['side'])


# --------------------------------------------------------------------------- #
# 3. 已定 → 方向 / 侧别 / 该侧项数
# --------------------------------------------------------------------------- #
def test_decided_direction_matches_the_result_and_sets_from_counts() -> None:
    """已定场次：`direction` 与 `predicted_direction` 一致，`from_counts=True`。"""
    result = _decided()
    contract = v3.to_attribution_contract(result)
    assert contract['direction'] == result.predicted_direction
    assert contract['direction'] in v3.DIRECTIONS
    assert contract['from_counts'] is True, (
        'v3 的方向由本场数据算出，不是池内概率兜底，from_counts 必须为 True'
    )


def test_side_is_restricted_to_the_two_market_literals() -> None:
    """`side` 只允许「市热 / 市短 / 空」——不可能是「均衡」「缺源」「未定」。"""
    contract = v3.to_attribution_contract(_decided())
    assert contract['side'] in (v3.CONTRACT_SIDE_HOT, v3.CONTRACT_SIDE_SHORT, ''), (
        f'side={contract["side"]!r} 不在允许集合内'
    )


@pytest.mark.parametrize('side_key', ['市热', '市短'])
def test_counts_are_the_chosen_side_not_the_combined_sum(side_key: str) -> None:
    """`counts` 取侧别那一列（`hot_count` / `short_count`），不是 `combined_sum`。

    这条是唯一能抓住「量纲弄错」的断言：`combined_sum = short + hot` 在真实
    31 表上恒为 13/5/13，填进去会让「市热 13 只」这种读数凭空出现。
    """
    # 直接构造一个方向已定、侧别明确的结果，比依赖判别恰好落在某侧更稳。
    result = v3.IdentificationResult(
        predicted_direction='胜',
        direction_reason='测试构造',
        likely_matrix=side_key,
        matrix_reason='测试构造',
        draw_sub_pool=None,
        direction_assessments={},
        matrix_comparison={
            '胜': {'short_count': 4, 'hot_count': 7, 'combined_sum': 11},
            '平': {'short_count': 2, 'hot_count': 3, 'combined_sum': 5},
            '负': {'short_count': 6, 'hot_count': 1, 'combined_sum': 7},
        },
    )
    counts = v3.to_attribution_contract(result)['counts']
    expected_key = 'hot_count' if side_key == v3.CONTRACT_SIDE_HOT else 'short_count'
    expected = {d: result.matrix_comparison[d][expected_key] for d in v3.DIRECTIONS}
    assert counts == expected, f'counts 取错了列：{counts} ≠ {expected}'
    assert counts != {d: result.matrix_comparison[d]['combined_sum'] for d in v3.DIRECTIONS}


def test_counts_are_zero_when_the_matrix_comparison_is_empty() -> None:
    """方向已定但比较表为空（理论上不该有）→ 三键为 0，不猜、不补。"""
    result = v3.IdentificationResult(
        predicted_direction='平',
        direction_reason='测试构造',
        likely_matrix='市短',
        matrix_reason='测试构造',
        draw_sub_pool=None,
        direction_assessments={},
        matrix_comparison={},
    )
    contract = v3.to_attribution_contract(result)
    assert contract['direction'] == '平'
    assert contract['counts'] == {'胜': 0, '平': 0, '负': 0}


# --------------------------------------------------------------------------- #
# 4. 纯函数
# --------------------------------------------------------------------------- #
def test_mapping_does_not_mutate_the_result() -> None:
    """深拷贝前后逐字段相等：映射只读不写。"""
    result = _decided()
    before = copy.deepcopy(result.__dict__)
    v3.to_attribution_contract(result)
    assert result.__dict__ == before


def test_mapping_rejects_non_result_objects() -> None:
    """传错类型要当场报，不许悄悄返回一个空契约。

    静默的 `{'direction': '', ...}` 会伪装成「本场未定」，那种失败最难查。
    """
    with pytest.raises(TypeError):
        v3.to_attribution_contract({'predicted_direction': '胜'})  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        v3.to_attribution_contract(None)  # type: ignore[arg-type]


def test_mapping_takes_no_extra_state_and_is_repeatable() -> None:
    """同一结果连调两次必须完全相等，且签名只有 `result` 一个参数。

    多一个参数（比如 `side=`）就等于把「猜侧别」的入口交给了调用方。
    """
    result = _decided()
    first = v3.to_attribution_contract(result)
    second = v3.to_attribution_contract(result)
    assert first == second
    params = list(inspect.signature(v3.to_attribution_contract).parameters)
    assert params == ['result'], params


def test_contract_does_not_invent_head_count_fields() -> None:
    """不合成 `head_count` / `head_tied`。

    `attribution_direction` 里那两个字段属于「归因侧头向」那条**旧路径**
    （C-1）。v3 没有这个概念：它的 `counts` 是「已选侧别的三向项数」。
    硬塞一个 `head_count=0` 会让报告写出「市热头向 0 只」，读者只会认为
    归因坏了。要判断头向的调用方自己从 `counts` 取最大项即可。
    """
    contract = v3.to_attribution_contract(_decided())
    assert 'head_count' not in contract
    assert 'head_tied' not in contract
