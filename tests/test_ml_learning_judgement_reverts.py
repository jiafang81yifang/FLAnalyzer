"""金标用例的反证：三种坏法都必须让 `tests/test_ml_learning_judgement.py` 变红。

一条测试绿只证明「现在对」，证明不了「改坏了会红」。这里把模块源码做一次定点
替换、编译成独立模块，再跑金标文件里指定的那几条，断言那次运行**失败**。

覆盖的坏法（与用户点名的三种反证一一对应）：

  1. 把 004 强行计入分母（缺赔边界当成就命中/未命中都算）→ 金标分母断言红；
  2. 把全列口径冒充比分口径（比分归因读 `market_heat_column_hit`）→ 红；
  3. 把首选/次选合并成单个「本场方向」字段 → 逐场归属断言红。

每条反证都写明：改哪里 → 哪条必须红。
"""
from __future__ import annotations

import importlib.util as _ilu
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULE = ROOT / 'blade_ml_engine.py'
TESTS = ROOT / 'tests' / 'test_ml_learning_judgement.py'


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
    import inspect

    saved_mod = sys.modules.get('blade_ml_engine')
    saved_test = sys.modules.pop('test_ml_learning_judgement', None)
    sys.modules['blade_ml_engine'] = module
    try:
        spec = _ilu.spec_from_file_location('test_ml_learning_judgement', TESTS)
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert mod.ml is module, '测试没跑在被改坏的模块上，反证无效'
        fn = getattr(mod, test_name)
        # 金标那几条拿 `report` 夹具；反证里直接按被改坏的模块现算一份，
        # 不用 pytest 的夹具注入（这里不是 pytest 上下文）。
        if 'report' in inspect.signature(fn).parameters:
            fn(module.build_learning_judgement(mod.golden_matches()))
        else:
            fn()
    finally:
        sys.modules.pop('test_ml_learning_judgement', None)
        if saved_test is not None:
            sys.modules['test_ml_learning_judgement'] = saved_test
        if saved_mod is not None:
            sys.modules['blade_ml_engine'] = saved_mod


def _expect_red(replacements: list[tuple[str, str]], test_name: str, name: str) -> None:
    module = _mutated(replacements, name)
    try:
        _run(module, test_name)
    except AssertionError:
        return
    raise AssertionError(f'改坏了 {name} 但 {test_name} 仍然绿——守卫没有牙')


# --------------------------------------------------------------------------- #
# 1. 把 004（缺赔边界）强行计入比分分母
# --------------------------------------------------------------------------- #
def test_forcing_the_boundary_match_into_a_denominator_turns_the_golden_red() -> None:
    """缺源场次被算进市热比分分母（当成「未命中」）→ 1/3 会变成 1/4。"""
    anchor = (
        "        elif pool == POOL_OUT:\n"
        "            out_of_pool += 1\n"
        "            bucket = '不在池'\n"
        "        else:\n"
        "            boundary_or_missing += 1\n"
        "            bucket = '缺源不计入'\n"
    )
    replacement = (
        "        elif pool == POOL_OUT:\n"
        "            out_of_pool += 1\n"
        "            bucket = '不在池'\n"
        "        else:\n"
        "            hot_n += 1\n"
        "            hot_hit += 1 if hit else 0\n"
        "            bucket = '市热'\n"
    )
    _expect_red([(anchor, replacement)],
                'test_score_attribution_hot_is_exactly_one_of_three',
                'boundary_into_denominator')


def test_forcing_the_boundary_match_also_breaks_the_boundary_count() -> None:
    """同一处坏法也要让「缺赔边界计入数 = 1」变红（它是 0）。"""
    anchor = (
        "        else:\n"
        "            boundary_or_missing += 1\n"
        "            bucket = '缺源不计入'\n"
    )
    replacement = (
        "        else:\n"
        "            hot_n += 1\n"
        "            hot_hit += 1 if hit else 0\n"
        "            bucket = '市热'\n"
    )
    _expect_red([(anchor, replacement)],
                'test_boundary_or_missing_is_exactly_one',
                'boundary_count_zeroed')


# --------------------------------------------------------------------------- #
# 2. 用全列口径冒充比分归因口径
# --------------------------------------------------------------------------- #
def test_column_caliber_impersonating_the_score_caliber_turns_the_golden_red() -> None:
    """比分归因的分母改读全列口径 → 市热那一格变成 3/4=75.00%。"""
    anchor = (
        "        'score_attribution_hit': {\n"
        "            'hot': {'hit': hot_hit, 'denominator': hot_n, 'pct': hot_pct, 'text': hot_text},\n"
    )
    replacement = (
        "        'score_attribution_hit': {\n"
        "            'hot': {'hit': column_hit, 'denominator': column_n,\n"
        "                    'pct': column_pct, 'text': column_text},\n"
    )
    _expect_red([(anchor, replacement)],
                'test_score_attribution_hot_is_exactly_one_of_three',
                'column_as_score_caliber')


def test_impersonation_also_breaks_the_distinct_denominator_guard() -> None:
    """同一处坏法让「两个口径分母必须不同」那一条也红。"""
    anchor = (
        "            'hot': {'hit': hot_hit, 'denominator': hot_n, 'pct': hot_pct, 'text': hot_text},\n"
    )
    replacement = (
        "            'hot': {'hit': column_hit, 'denominator': column_n,\n"
        "                    'pct': column_pct, 'text': column_text},\n"
    )
    _expect_red([(anchor, replacement)],
                'test_column_and_score_fields_are_distinct_names',
                'column_as_score_caliber_denominator')


def test_column_line_dropping_its_own_ratio_turns_the_render_guard_red() -> None:
    """让全列那一行不印自己的 (分子/分母=百分比) → 「两条口径同时出现」必须红。"""
    anchor = (
        "            f'全列命中：{column_text}'"
    )
    replacement = (
        "            '全列命中：见比分归因'"
    )
    _expect_red([(anchor, replacement)],
                'test_both_calibers_appear_in_the_rendered_lines',
                'column_line_without_ratio')


# --------------------------------------------------------------------------- #
# 3. 把首选/次选合并成一个「本场方向」字段
# --------------------------------------------------------------------------- #
def test_merging_the_two_picks_into_one_direction_turns_the_golden_red() -> None:
    """两个独立字段被压成一个（两条相同）→ 逐场归属断言必须红。"""
    anchor = (
        "            'pick': [\n"
        "                {'pool': first_rec['pool'], 'score': first,\n"
        "                 'diff': first_rec.get('diff'),\n"
        "                 'missing_source': first_rec.get('missing_source') or ''},\n"
        "                {'pool': second_rec['pool'], 'score': second,\n"
        "                 'diff': second_rec.get('diff'),\n"
        "                 'missing_source': second_rec.get('missing_source') or ''},\n"
        "            ],\n"
    )
    replacement = (
        "            'pick': [\n"
        "                {'pool': first_rec['pool'], 'score': first,\n"
        "                 'missing_source': first_rec.get('missing_source') or ''},\n"
        "                {'pool': first_rec['pool'], 'score': second,\n"
        "                 'missing_source': first_rec.get('missing_source') or ''},\n"
        "            ],\n"
    )
    _expect_red([(anchor, replacement)],
                'test_every_match_writes_two_independent_pool_fields',
                'merged_picks')


def test_replacing_the_pair_with_a_single_direction_field_turns_the_guard_red() -> None:
    """彻底换成单个「本场方向」字段（不再是两个 `pick[N].pool`）→ 红。"""
    anchor = (
        "            'pick': [\n"
        "                {'pool': first_rec['pool'], 'score': first,\n"
        "                 'diff': first_rec.get('diff'),\n"
        "                 'missing_source': first_rec.get('missing_source') or ''},\n"
        "                {'pool': second_rec['pool'], 'score': second,\n"
        "                 'diff': second_rec.get('diff'),\n"
        "                 'missing_source': second_rec.get('missing_source') or ''},\n"
        "            ],\n"
    )
    replacement = (
        "            'direction': actual_rec['pool'],\n"
        "            'pick': [],\n"
    )
    _expect_red([(anchor, replacement)],
                'test_every_match_writes_two_independent_pool_fields',
                'single_direction_field')


def test_single_direction_field_also_breaks_the_no_merged_value_guard() -> None:
    """单个「本场方向」字段也必须让「不许合并值」那一条红。"""
    anchor = (
        "            'pick': [\n"
        "                {'pool': first_rec['pool'], 'score': first,\n"
        "                 'diff': first_rec.get('diff'),\n"
        "                 'missing_source': first_rec.get('missing_source') or ''},\n"
        "                {'pool': second_rec['pool'], 'score': second,\n"
        "                 'diff': second_rec.get('diff'),\n"
        "                 'missing_source': second_rec.get('missing_source') or ''},\n"
        "            ],\n"
    )
    replacement = (
        "            'direction': actual_rec['pool'],\n"
        "            'pick': [{'pool': first_rec['pool'], 'score': first},\n"
        "                     {'pool': second_rec['pool'], 'score': second}],\n"
    )
    _expect_red([(anchor, replacement)],
                'test_pool_values_stay_inside_the_four_labels',
                'merged_value_field')


# --------------------------------------------------------------------------- #
# 4. 缺源补造：拿 0 或默认值补齐后照常归因
# --------------------------------------------------------------------------- #
def test_zero_filling_a_missing_side_turns_the_missing_guard_red() -> None:
    """缺赔时用 0 顶替赔率（于是它变成一个「有差」的项）→ 缺源断言必须红。"""
    anchor = (
        "    if verdict == 'no_odds':\n"
        "        if market_odds is None and jc_odds is not None:\n"
        "            return POOL_MISSING, MISSING_BOUNDARY_ODDS\n"
    )
    replacement = (
        "    if verdict == 'no_odds':\n"
        "        if market_odds is None and jc_odds is not None:\n"
        "            return POOL_OUT, ''\n"
    )
    _expect_red([(anchor, replacement)],
                'test_zero_fill_never_used_for_a_missing_score',
                'missing_treated_as_out_of_pool')


def test_missing_pack_being_reported_as_out_of_pool_turns_the_guard_red() -> None:
    """无 31 全表被写成「不在池」→ 缺源原因码那一条必须红。"""
    anchor = (
        "    if not p.get('rows'):\n"
        "        out['missing_source'] = MISSING_NO_PACK\n"
        "        return out\n"
    )
    replacement = (
        "    if not p.get('rows'):\n"
        "        out['pool'] = POOL_OUT\n"
        "        out['basis'] = 'split_hot_short'\n"
        "        return out\n"
    )
    _expect_red([(anchor, replacement)],
                'test_missing_pack_yields_a_reason_code_and_no_verdict',
                'no_pack_as_out_of_pool')


# --------------------------------------------------------------------------- #
# 5. 空分母印 0.00%
# --------------------------------------------------------------------------- #
def test_zero_denominator_printing_zero_percent_turns_the_guard_red() -> None:
    """分母为 0 时印 `0/0=0.00%` → 「不许印 0.00%」那一条必须红。"""
    anchor = (
        "    if d <= 0:\n"
        "        return '0/0=—'\n"
    )
    replacement = (
        "    if d <= 0:\n"
        "        return '0/0=0.00%'\n"
    )
    _expect_red([(anchor, replacement)],
                'test_zero_denominator_prints_dash_not_zero_percent',
                'zero_denominator_as_zero_percent')
