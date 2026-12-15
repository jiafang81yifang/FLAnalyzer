"""反向验证：把每条被断言的行为故意改坏，对应测试必须变红。

这不是一条普通单测，而是**证据生成器**：它把 `blade_deepseek_pipeline.py`
的源码做一次定点替换、编译成内存模块、再跑指定的测试函数，断言那次运行失败。

存在的理由：一条测试通过只能证明「现在是对的」，不能证明「改坏了会红」。
上一轮的假绿正是「测试写了但抓不住缺陷」——比如把 31 项表的行数断言写成
`len(rows) <= 31`，表只剩 3 行它也是绿的。这里把每一种坏法都真的跑一遍。

每条反证都写明：改哪里 → 哪条测试该红。
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULE = ROOT / 'blade_deepseek_pipeline.py'
TESTS = ROOT / 'tests' / 'test_market_vs_jingcai_table.py'


def _mutated_module(replacements: list[tuple[str, str]], name: str) -> types.ModuleType:
    """把源码按 (old, new) 逐条替换，编译成一个独立模块对象。"""
    source = MODULE.read_text(encoding='utf-8')
    for old, new in replacements:
        assert old in source, f'反证的锚点不存在（测试已过期）: {old!r}'
        assert source.count(old) == 1, f'反证的锚点不唯一: {old!r} 出现 {source.count(old)} 次'
        source = source.replace(old, new)
    spec = importlib.util.spec_from_loader(name, loader=None)
    module = importlib.util.module_from_spec(spec)
    module.__file__ = str(MODULE)
    exec(compile(source, str(MODULE), 'exec'), module.__dict__)
    return module


def _run_test_in(module: types.ModuleType, test_module: str, test_name: str) -> None:
    """在被改坏的模块上跑 `tests/<test_module>.py` 里的某条测试。"""
    import importlib.util as _ilu2

    path = ROOT / 'tests' / f'{test_module}.py'
    saved_mod = sys.modules.get('blade_deepseek_pipeline')
    saved_test = sys.modules.pop(test_module, None)
    sys.modules['blade_deepseek_pipeline'] = module
    try:
        spec = _ilu2.spec_from_file_location(test_module, path)
        mod = _ilu2.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert mod.pipe is module, '测试没跑在被改坏的模块上，反证无效'
        getattr(mod, test_name)()
    finally:
        sys.modules.pop(test_module, None)
        if saved_test is not None:
            sys.modules[test_module] = saved_test
        if saved_mod is not None:
            sys.modules['blade_deepseek_pipeline'] = saved_mod


def _run_test(module: types.ModuleType, test_name: str,
              test_module: str = 'test_market_vs_jingcai_table') -> None:
    """在被改坏的模块上跑一条测试；测试从 `tests/` 里取，只换掉 pipeline。

    任何异常都算「这条测试没有通过」——包括 `IndexError`：判据被反过来之后
    段落的**行数**都变了，测试在取值时先崩掉，同样证明它抓得住这种改坏。

    `test_module` 默认钉在**本文件对应的那条测试**（31 项原始赔率差表）上；
    市短/市热判据类反证改挂 `tests/test_hot_short_research.py`——那是新口径的
    守卫所在，反证必须打在新守卫上才有意义。
    """
    import importlib.util as _ilu

    saved = sys.modules.get('blade_deepseek_pipeline')
    saved_test = sys.modules.pop(test_module, None)
    sys.modules['blade_deepseek_pipeline'] = module
    try:
        spec = _ilu.spec_from_file_location(test_module, ROOT / 'tests' / f'{test_module}.py')
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        assert mod.pipe is module, '测试没跑在被改坏的模块上，反证无效'
        getattr(mod, test_name)()
    finally:
        sys.modules.pop(test_module, None)
        if saved_test is not None:
            sys.modules[test_module] = saved_test
        if saved is not None:
            sys.modules['blade_deepseek_pipeline'] = saved


# --------------------------------------------------------------------------- #
# 1. 段名换成 ×（不是三个半角星号）
# --------------------------------------------------------------------------- #
def test_wrong_star_section_name_turns_the_guard_red() -> None:
    """`***` → `×` 必须红。"""
    module = _mutated_module(
        [("head = '📈【市均***竞彩对比表】'", "head = '📈【市均×竞彩对比表】'")],
        'mut_star_name',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_new_section_names_are_literal_and_registered')


# --------------------------------------------------------------------------- #
# 2. 市短清单被截断（写死「只列 12 项」）
# --------------------------------------------------------------------------- #
def test_truncated_short_list_turns_the_count_guard_red() -> None:
    """`市短共N项` 只列前 12 项 → 项数三方不一致，必须红。"""
    module = _mutated_module(
        [("f' 市短共{len(short_items)}项（名单只在市短比分矩阵，此处不重复）'",
          "f' 市短共12项（名单只在市短比分矩阵，此处不重复）'")],
        'mut_truncate',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_short_list_line_has_no_truncation_and_agrees_on_the_count')


# --------------------------------------------------------------------------- #
# 3. 市短判据反过来（>0 当成市短）
# --------------------------------------------------------------------------- #
def test_flipped_short_predicate_turns_the_guards_red() -> None:
    """共用判据里 `diff < 0` → `diff > 0`：市短变成市热，计数与样本锚全红。"""
    module = _mutated_module(
        # 判据已收口到 `_diff_bucket`（`split_hot_short` 不再自己写 `diff < 0`），
        # 所以反证改成「把 short 分桶换成 hot 分桶」——坏法与原来等价：市短项
        # 被塞进市热，计数与样本锚必须红。
        [("            elif label == '市短':\n                short.append(row)",
          "            elif label == '市短':\n                hot.append(row)")],
        'mut_short_pred',
    )
    # 判据反过来后市短变空、市热变两组，结论与首选出处都会跟着翻。
    with pytest.raises(AssertionError):
        _run_test(module, 'test_verdict_is_one_of_three_and_follows_the_data',
                  'test_hot_short_research')


def test_flipped_hot_predicate_turns_the_guards_red() -> None:
    """把分桶里的 hot 分支改成往 short 里塞：市热组变空，三向计数断言必须红。

    判据换成去水概率后，分桶调用的是 `_diff_bucket(_row_prob_diff(row))`；
    这里改的是**分桶的落点**（hot → short），与判据本身无关，所以坏法不变。
    """
    module = _mutated_module(
        [("            if label == '市热':\n                hot.append(row)",
          "            if label == '市热':\n                short.append(row)")],
        'mut_hot_pred',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_hot_counts_and_rows_match_the_devig_split')


# --------------------------------------------------------------------------- #
# 4. 两两比对规则反过来（大者 +1）
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 5. 市短比分矩阵的比分列改成按差值排序
# --------------------------------------------------------------------------- #
def test_wrong_short_sort_turns_the_order_guard_red() -> None:
    """把市短比分矩阵的组内排序换成「按差值」→ 顺序守卫必须红。"""
    module = _mutated_module(
        [("            items = sorted(by_dir[d], key=lambda r: score_sort_key(r['score']))\n"
          "            if not items:\n"
          "                grid_rows.append([f'【{d}】', f'0/{totals[d]}', GRID_EMPTY, '（无）'])",
          "            items = sorted(by_dir[d], key=lambda r: r['diff'])\n"
          "            if not items:\n"
          "                grid_rows.append([f'【{d}】', f'0/{totals[d]}', GRID_EMPTY, '（无）'])")],
        'mut_short_sort',
    )
    with pytest.raises(Exception):
        _run_test(module, 'test_short_score_column_follows_the_shared_order')


# --------------------------------------------------------------------------- #
# 6. 市热 比分列改成按市均降序
# --------------------------------------------------------------------------- #
def test_wrong_hot_sort_turns_the_order_guard_red() -> None:
    """把 市热 的组内排序换成「按市均」→ 顺序守卫必须红。

    市均序与总进球序在正常数据上常常一致（越冷门的比分市均越高、总进球也越大），
    所以守卫不能只在「市均恰好递增」的夹具上成立。这条反证本身就证明了
    改动会被抓到：`test_hot_groups_follow_the_shared_score_order` 直接比
    `pipe.sort_scores`，任何换比较器的行为都会与它不一致。
    """
    module = _mutated_module(
        [("            items = sorted(by_dir[d], key=lambda r: score_sort_key(r['score']))\n"
          "            if not items:\n"
          "                grid_rows.append([f'【{d}】', '0', '（无）'])",
          "            items = sorted(by_dir[d], key=lambda r: -(r['market'] or 0))\n"
          "            if not items:\n"
          "                grid_rows.append([f'【{d}】', '0', '（无）'])")],
        'mut_hot_sort',
    )
    with pytest.raises(Exception):
        _run_test(module, 'test_hot_score_column_order_is_market_ascending')


# --------------------------------------------------------------------------- #
# 7. 市-竞 换成隐含概率差
# --------------------------------------------------------------------------- #
def test_probability_difference_turns_the_raw_odds_guard_red() -> None:
    module = _mutated_module(
        # `diff` 已是展示值、判据值是 `diff_exact`；两处都换成隐含概率差，
        # 否则判据仍读原始赔率差、守卫抓不住。
        [("exact = market - jc if market is not None and jc is not None else None",
          "exact = (100.0 / market - 100.0 / jc) "
          "if market is not None and jc is not None else None")],
        'mut_prob_diff',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_diff_is_raw_odds_minus_not_implied_probability')


# --------------------------------------------------------------------------- #
# 8. 少球边界改成 ≤1
# --------------------------------------------------------------------------- #
def test_low_ball_boundary_change_turns_the_guards_red() -> None:
    module = _mutated_module(
        [("MARKET_GOAL_LOW_MAX: ClassVar[int] = 2", "MARKET_GOAL_LOW_MAX: ClassVar[int] = 1"),
         ("low = [r for r in selected if (_goal_bucket_of(r['score']) or '6球') in ('0球', '1球', '2球')]",
          "low = [r for r in selected if (_goal_bucket_of(r['score']) or '6球') in ('0球', '1球')]")],
        'mut_low_boundary',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_goal_low_ball_boundary_is_le_two')


# --------------------------------------------------------------------------- #
# 9. 均行改成「均值 ÷ 球数」
# --------------------------------------------------------------------------- #
def test_divided_mean_turns_the_guard_red() -> None:
    """把用户样本那个「÷球数」的算法改回来，必须红。"""
    module = _mutated_module(
        [("round(sum(r['market'] for r in entries) / len(entries), 2) if entries else None",
          "(round(sum(r['market'] for r in entries) / len(entries), 2)"
          " / max(1, int(column[0]) if column[0].isdigit() else 3)) if entries else None")],
        'mut_divided_mean',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_goal_mean_row_is_not_mean_divided_by_goal_count')


# --------------------------------------------------------------------------- #
# 10. 列宽算法改成 len（不区分中英宽度）
# --------------------------------------------------------------------------- #
def test_len_based_width_turns_the_alignment_guard_red() -> None:
    """把 `_display_width` 换成 `len`（不区分中英宽度）→ 对齐必须红。

    对齐断言现在住在 `tests/test_matrix_alignment.py`，用**独立实现**的宽度，
    所以换成 `len` 会真的把行宽算错、断言红。
    """
    module = _mutated_module(
        [("    total = 0\n"
          "    for ch in str(text if text is not None else ''):\n"
          "        if unicodedata.combining(ch):\n"
          "            continue\n"
          "        total += 2 if unicodedata.east_asian_width(ch) in 'WF' else 1\n"
          "    return total",
          "    return len(str(text or ''))")],
        'mut_len_width',
    )
    with pytest.raises(AssertionError):
        _run_test_in(module, 'test_matrix_alignment', 'test_31_table_rows_are_equal_width')


# --------------------------------------------------------------------------- #
# 11. 形态编号写死成 3
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 12. 把「市均最低前15」那句加回来
# --------------------------------------------------------------------------- #
def test_restored_top15_claim_turns_the_guard_red() -> None:
    module = _mutated_module(
        [("        lines.append(' 计数：' + ' '.join(f'{d}{len(by_dir[d])}' for d in ('胜', '平', '负')))",
          "        lines.append(' 计数：' + ' '.join(f'{d}{len(by_dir[d])}' for d in ('胜', '平', '负'))"
          " + '｜市均最低前15')")],
        'mut_top15_claim',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_hot_caliber_line_names_the_devig_definition')


# --------------------------------------------------------------------------- #
# 13. 渲染函数偷偷改方向锁
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 14. 队名缺失时写「未知 对 未知」
# --------------------------------------------------------------------------- #
def test_placeholder_team_line_turns_the_guard_red() -> None:
    module = _mutated_module(
        [("        return [f' {TEAM_PAIR_NOT_FORMED}']",
          "        return [' 未知 对 未知']")],
        'mut_team_fallback',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_team_line_names_both_sides_never_uses_a_placeholder')


# --------------------------------------------------------------------------- #
# 15. 通道取不到时编一个值
# --------------------------------------------------------------------------- #
def test_invented_channel_turns_the_guard_red() -> None:
    module = _mutated_module(
        [("return (source or '—'), (channel or '—')",
          "return (source or '—'), (channel or '直连')")],
        'mut_channel',
    )
    with pytest.raises(AssertionError):
        _run_test(module, 'test_source_and_channel_come_from_the_record_or_dash')
