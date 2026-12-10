"""`MatchContextV2` 入参字段守卫（2026-12-10）。

## 这条挡的是什么

`d1be3ab` 的真实缺陷：`ctx_dict['draw_sub_pool'] = list(_v3_result.draw_sub_pool)`
被 `MatchContextV2(**run_ctx)` 展开成关键字参数，而该 dataclass 没有这个字段，
于是抛 `TypeError`，被 `except TypeError: return _empty('ctx_build_failed:...')`
吞成「引擎不可用」。**凡 v3 判平（给出 `draw_sub_pool`）的场次 100% 崩**。

当时的修法是把那**一个**键挪出 `ctx_dict`——那是补丁。真正的洞是
「**多塞字段会被静默吞掉**」：下次再往 `run_ctx` 加字段，同样的静默崩溃会重演，
报告上仍然只表现为 `ctx_build_failed`，仍然与「本场缺赔」分不清。

所以守卫钉在入口：未知键必须**抛 `ValueError`**，不许降级成 `ctx_build_failed`。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from dataclasses import fields as dc_fields
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    engine = importlib.import_module('critical_matrix_engine')

DSA = pipe.DeepSeekAnalyzer
MatchContextV2 = engine.MatchContextV2


def _valid_ctx() -> dict:
    """一份字段齐全、类型对的 `run_ctx`（取值不重要，只要键都在）。"""
    return {
        'candidates_15': ['1-0', '1-1', '0-1'],
        'poisson_probs': {'1-0': 0.1, '1-1': 0.1, '0-1': 0.1},
        'max_exposure_dir': 'neutral',
        'hot_score': '',
        'defense_focus': 'neutral',
        'market_heat_dirs': [],
        'market_heat_scores': [],
        'market_short_dirs': [],
        'market_short_scores': [],
    }


def test_the_valid_context_passes_the_guard() -> None:
    """正常入参必须通过——否则守卫会把所有场次打崩。"""
    DSA.assert_context_fields_known(_valid_ctx(), MatchContextV2)


def test_an_extra_key_raises_instead_of_degrading_to_ctx_build_failed() -> None:
    """多塞一个字段必须**抛 ValueError**，不许静默变成 `ctx_build_failed`。

    这条直接守住 `draw_sub_pool` 那次事故的形状：把该键塞回 `run_ctx`，
    必须在这里就炸，而不是等到 `MatchContextV2(**run_ctx)` 抛 TypeError 再被
    `except` 吞掉。
    """
    bad = _valid_ctx()
    bad['draw_sub_pool'] = ['0-0', '1-1']
    with pytest.raises(ValueError) as excinfo:
        DSA.assert_context_fields_known(bad, MatchContextV2)
    msg = str(excinfo.value)
    assert 'draw_sub_pool' in msg, f'报错没点名字段：{msg}'
    # 判据是「抛错」而不是「返回一个降级结果」：降级路径的产物是
    # `_empty('ctx_build_failed:...')` 那种 dict，而这里拿到的是异常。
    assert isinstance(excinfo.value, ValueError)


def test_the_guard_is_not_vacuous_for_any_unknown_key() -> None:
    """任意未知键都要被抓，不只 `draw_sub_pool`（防「只特判那一个键」）。"""
    for key in ('draw_sub_pool', 'rule_layer', 'v3_result', 'whatever_new_field'):
        bad = _valid_ctx()
        bad[key] = 'x'
        with pytest.raises(ValueError):
            DSA.assert_context_fields_known(bad, MatchContextV2)


def test_the_allowed_set_really_comes_from_the_dataclass() -> None:
    """允许集必须由 dataclass 字段现算，不是硬编码列表。

    硬编码会在引擎加字段后失配：那时合法字段会被误判成「未知」而全线打崩。
    这条钉住「从 `fields()` 读」这个实现方式。
    """
    allowed = {f.name for f in dc_fields(MatchContextV2)}
    ctx = {name: None for name in allowed}
    DSA.assert_context_fields_known(ctx, MatchContextV2)
    # 少给字段不归这条守卫管（那是 TypeError 的语义，由 dataclass 自己报），
    # 这里只确认「合法全集通过」。
    assert 'draw_sub_pool' not in allowed, (
        'MatchContextV2 现在居然有 draw_sub_pool 字段了——那本条守卫的前提要重新审'
    )


def test_run_critical_matrix_never_reports_ctx_build_failed_for_a_draw_case() -> None:
    """端到端：v3 判平的场次，`run_critical_matrix` 不许报 `ctx_build_failed`。

    这条是那次事故的最终验收：判平 → 有 `draw_sub_pool` → 走真实调用链 →
    引擎必须可用。修之前这里必然红（1000 组里 135 组 ctx_build_failed）。
    """
    sweep = importlib.import_module('sweep_1000_regression')
    seen_draw_pool = 0
    failures = []
    for index in range(60):
        case = sweep._pick(index)
        probs = dict(sweep._raw_probability_vector(case))
        if not probs:
            continue
        with contextlib.redirect_stdout(io.StringIO()):
            out = DSA.run_critical_matrix(
                pack=sweep._pack(case), poisson_probs=probs, ou_line=2.5,
                over_odds=1.90, max_exposure_dir='neutral', hot_score='',
                defense_focus='neutral',
            )
        snap = (out.get('direction_decision') or {}).get('v3') or {}
        if snap.get('draw_sub_pool'):
            seen_draw_pool += 1
        reason = str(out.get('reason') or '')
        if 'ctx_build_failed' in reason:
            failures.append((index, reason))
    assert seen_draw_pool > 0, '样本里没有一组给出 draw_sub_pool——本条测试会假绿'
    assert failures == [], f'仍有场次报 ctx_build_failed：{failures}'
