"""`attribute_actual_score` 的反向验证：改坏一处，对应守卫必须红。

一条测试通过只证明「现在对」，证明不了「改坏了会红」。这里把源码做一次
定点替换、编译成独立模块、再跑 `tests/test_score_attribution.py` 里的目标
测试，断言那次运行**失败**。

每条反证都写明：改哪里 → 哪条必须红。

覆盖的坏法（与本任务的核心禁令一一对应）：

  1. 市短口径写成「未命中」→ 反例守卫必须红；
  2. 缺赔分支退化成 `neither`（把「不知道」说成「有差但组外」）→ 红；
  3. 市短与市热合并成一个分母 → 汇总守卫红；
  4. 「市热全列未含此比分」改回「市热全列未中」→ 反例守卫红；
  5. 批判复盘三条被压成一句空话 → 空话/三条编号守卫红；
  6. 归因自己写一份 `diff < 0` 切组（不再走 `split_hot_short`）→ 判据唯一守卫红。
"""
from __future__ import annotations

import importlib.util as _ilu
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULE = ROOT / 'blade_deepseek_pipeline.py'
TESTS = ROOT / 'tests' / 'test_score_attribution.py'


def _mutated(replacements: list[tuple[str, str]], name: str) -> types.ModuleType:
    source = MODULE.read_text(encoding='utf-8')
    for old, new in replacements:
        assert old in source, f'反证的锚点不存在（测试已过期）: {old!r}'
        assert source.count(old) == 1, f'反证的锚点不唯一: {old!r} × {source.count(old)}'
        source = source.replace(old, new)
    spec = _ilu.spec_from_loader(name, loader=None)
    module = _ilu.module_from_spec(spec)
    module.__file__ = str(MODULE)
    exec(compile(source, str(MODULE), 'exec'), module.__dict__)  # noqa: S102 - 反证必须执行被改坏的代码
    return module


def _run(module: types.ModuleType, test_name: str) -> None:
    saved_mod = sys.modules.get('blade_deepseek_pipeline')
    saved_test = sys.modules.pop('test_score_attribution', None)
    sys.modules['blade_deepseek_pipeline'] = module
    try:
        spec = _ilu.spec_from_file_location('test_score_attribution', TESTS)
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert mod.pipe is module, '测试没跑在被改坏的模块上，反证无效'
        getattr(mod, test_name)()
    finally:
        sys.modules.pop('test_score_attribution', None)
        if saved_test is not None:
            sys.modules['test_score_attribution'] = saved_test
        if saved_mod is not None:
            sys.modules['blade_deepseek_pipeline'] = saved_mod


def _expect_red(replacements: list[tuple[str, str]], test_name: str, name: str) -> None:
    module = _mutated(replacements, name)
    try:
        _run(module, test_name)
    except AssertionError:
        return
    raise AssertionError(f'改坏了 {name} 但 {test_name} 仍然绿——守卫没有牙')


# --------------------------------------------------------------------------- #
# 1. 市短口径写成「未命中」
# --------------------------------------------------------------------------- #
def test_writing_short_hit_as_a_miss_turns_the_guard_red() -> None:
    old = (
        "f'实际比分 {actual} 出自市短（市均 {float(market):.2f} 低于竞彩 {float(jc):.2f}，'\n"
        "                f'差 {diff:+.2f}，市短第 {out[\"short_rank\"] or 0} 位）'"
    )
    new = (
        "f'实际比分 {actual} 未命中（市均 {float(market):.2f} 低于竞彩 {float(jc):.2f}，'\n"
        "                f'差 {diff:+.2f}，市短第 {out[\"short_rank\"] or 0} 位）'"
    )
    _expect_red(
        [(old, new)],
        'test_short_hit_body_says_short_and_never_a_standalone_miss',
        'short_as_miss',
    )


# --------------------------------------------------------------------------- #
# 2. 缺赔退化成 neither
# --------------------------------------------------------------------------- #
def test_degrading_missing_odds_to_neither_turns_the_guard_red() -> None:
    _expect_red(
        [("            out['verdict'] = 'no_odds'\n            out['reason'] = 'missing_side_odds'",
          "            out['verdict'] = 'neither'\n            out['reason'] = 'missing_side_odds'")],
        'test_verdict_no_odds_when_one_side_is_missing',
        'no_odds_to_neither',
    )


# --------------------------------------------------------------------------- #
# 3. 两个分母合并
# --------------------------------------------------------------------------- #
def test_merging_the_two_denominators_turns_the_summary_guard_red() -> None:
    """市短与市热共用一个分母（`short_n + hot_n`）→ 两个分母的断言必须红。"""
    _expect_red(
        [("            'short': {'hit': short_hit, 'denominator': short_n, 'rate_pct': short_rate},",
          "            'short': {'hit': short_hit, 'denominator': short_n + hot_n,"
          + " 'rate_pct': short_rate},")],
        'test_summary_uses_two_independent_denominators',
        'merged_denominators',
    )


# --------------------------------------------------------------------------- #
# 4. 市短命中时把「未含此比分」改回「未中」
# --------------------------------------------------------------------------- #
def test_reverting_the_short_branch_wording_turns_the_guard_red() -> None:
    _expect_red(
        [("            out[-1] += '｜市热全列未含此比分（实际比分落在市短，不计为失败）'",
          "            out[-1] += '｜市热全列未中'")],
        'test_short_hit_body_says_short_and_never_a_standalone_miss',
        'short_branch_wording',
    )


# --------------------------------------------------------------------------- #
# 5. 批判复盘三条压成一句空话
# --------------------------------------------------------------------------- #
def test_collapsing_the_critical_review_turns_the_guard_red() -> None:
    _expect_red(
        [("        if verdict in ('no_pack', 'no_odds'):\n            missing = '31 全表'",
          "        if False:\n            missing = '31 全表'"),
         ("        return [line1, line2, f'3) {step}']",
          "        return ['1) 模型存在偏差，市场复杂。']")],
        'test_critical_review_has_no_empty_phrases',
        'collapsed_critical',
    )


# --------------------------------------------------------------------------- #
# 6. 归因自己写一份切组判定
# --------------------------------------------------------------------------- #
def test_a_second_diff_rule_in_the_attributor_turns_the_guard_red() -> None:
    """按差的符号重切组（覆盖显式分组）→ 行为守卫必须红。"""
    _expect_red(
        # `diff` 现在是展示值、判据值叫 `exact`（未取整）。坏法不变：
        # 按符号重切组，覆盖包里给的显式分组。
        [("        diff = float(exact)\n        out['available'] = True",
          "        diff = float(exact)\n        out['in_hot'] = diff > 0\n"
          + "        out['in_short'] = diff < 0\n        out['available'] = True")],
        'test_attribution_honours_explicit_groups_over_the_diff_sign',
        'second_diff_rule',
    )
