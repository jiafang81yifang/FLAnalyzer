"""【市均前16·进球赔率矩阵】的「球均」行：该列赔率合计 ÷ 该列总球数。

用户 2026-12-06 原话：

    市均前16·进球赔率矩阵增加每一列中的球均赔率，即该列总赔率除以该列总球数。
    必须上下左右对齐。

口径（与此前「0球~7+ 均赔/比分表」一致，**不得**自己重定义）：

  * 分子 = 该列**所有**入围项（跨胜/平/负三方向）的赔率之和；
  * 分母 = **该列总进球数**，即该列入围项各自进球数之和（``0球`` 是唯一
    固定值，按 **3**；``7+`` 里的 ``胜其它``/``平其它``/``负其它`` 各按 7 计）。
    **不是列号**：`6球` 列放三项就是 6+6+6=18。用户算例反推见
    `internal/2026-12-06-goal-table-3pages.md` §1（6球 61.53÷18=3.42、
    7+ 175.66÷28=6.27、1球 15.45÷2=7.72；按列号除是 10.26/25.09/15.45，全不符）。
  * 空列 → ``—``，不写 0、不写 0.00。

与 `tg_goal_table.column_ball_mean_parts` **必须逐位相等**：同一列在两段报告里
是两个数，就是把「分母」算了两遍。`test_两个表_同一列给出同一个球均赔` 钉住它。

它和「均」行是**两把尺子**：``column_means`` 是「这一列平均每个**投注选项**
多少钱」，``column_per_goal_odds`` 是「这一列平均每**一个进球**多少钱」。
同一列里进球多的比分更多，分子同、分母不同，数值就该不同——本文件用
:func:`test_per_goal_row_is_not_the_mean_row_relabelled` 把这两行钉死不许合并。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import score_matrices as sm

#: 恰好 16 项（= GOAL_MATRIX_TOP_N，全部入围，没有「未入表」尾巴），
#: 且 ``6球`` 故意留空——一份数据同时覆盖：普通 N 球列 / 0 球列 / 7+ 列（含三个
#: 「其它」）/ 空列。赔率全是手挑的整数，手算过程见 HAND_* 注释。
MARKET_16: dict[str, float] = {
    # 0球：只有 0-0，分母按 3
    '0-0': 12.00,
    # 1球：2 项，分母 1
    '1-0': 6.00, '0-1': 8.00,
    # 2球：3 项，分母 2
    '2-0': 9.00, '1-1': 7.00, '0-2': 15.00,
    # 3球：3 项，分母 3 —— 只有这里「均」与「球均」会巧合相等（3 项 ÷3）
    '2-1': 10.00, '3-0': 20.00, '0-3': 30.00,
    # 4球：2 项，分母 4
    '3-1': 22.00, '2-2': 16.00,
    # 5球：2 项，分母 5
    '3-2': 25.00, '2-3': 35.00,
    # 6球：故意一项都没有 → 该列球均赔必须是 —
    # 7+：三个「其它」各按 7 计，分母 7
    '胜其它': 70.00, '平其它': 90.00, '负其它': 80.00,
}

#: 手算：列 → (分子合计, 项数, **该列总进球数**, 整列均值, 球均赔)。
#: 均值 = 合计 / 项数；球均赔 = 合计 / 总进球数（`0球` 固定按 3）。
#:
#: 分母不是列号：用户算例反推（`internal/2026-12-06-goal-table-3pages.md` §1）
#: 给出 `6球` 61.53÷18=3.42、`7+` 175.66÷28=6.27、`1球` 15.45÷2=7.72，
#: 按列号除会得到 10.26 / 25.09 / 15.45——三列全不符。同一套算法由
#: `tg_goal_table.column_ball_mean_parts` 实现，两张表必须给出同一个球均赔。
HAND: dict[str, tuple[float, int, int, float | None, float | None]] = {
    #           合计    项数  分母(总进球数) 「均」          「球均」
    '0球': (12.00, 1, 3, 12.00, 12.00 / 3),          # = 4.0000（0 球除零，固定按 3）
    '1球': (14.00, 2, 2, 14.00 / 2, 14.00 / 2),      # 7.00 / 7.00（1-0 与 0-1 各 1 球）
    '2球': (31.00, 3, 6, 31.00 / 3, 31.00 / 6),      # 10.3333 / 5.1667（2+2+2）
    '3球': (60.00, 3, 9, 60.00 / 3, 60.00 / 9),      # 20.00 / 6.6667（3+3+3）
    '4球': (38.00, 2, 8, 38.00 / 2, 38.00 / 8),      # 19.00 / 4.75（4+4）
    '5球': (60.00, 2, 10, 60.00 / 2, 60.00 / 10),    # 30.00 / 6.00（5+5）
    '6球': (0.00, 0, 0, None, None),                 # 空列 → —
    '7+': (240.00, 3, 21, 240.00 / 3, 240.00 / 21),  # 80.00 / 11.43（三个「其它」各按 7 计，合计 21）
}


def _built(market: dict[str, float] | None = None):
    return sm.build_goal_odds_matrix(
        MARKET_16 if market is None else market, {}, home='主队', away='客队',
    )


def _by_column(matrix) -> dict[str, tuple]:
    out = {}
    for page in matrix.pages:
        for index, column in enumerate(page.columns):
            out[column] = (page.column_means[index], page.column_per_goal_odds[index])
    return out


def _grid_lines(page: str) -> list[str]:
    return [ln for ln in page.splitlines() if '|' in ln]


def _pipe_columns(line: str) -> tuple[int, ...]:
    """一行里每个 ``|`` 的**显示**列号（CJK 算 2 列，不能用 len）。"""
    return tuple(
        sm._display_width(line[:index]) for index, ch in enumerate(line) if ch == '|'
    )


# --------------------------------------------------------------------------- #
# 1. 算例钉死：逐列手算
# --------------------------------------------------------------------------- #
def test_per_goal_odds_hand_computed_for_every_column() -> None:
    """16 项已知赔率，逐列手算球均赔并断言——含 0球 ÷3、7+ ÷7、空列 —。"""
    matrix = _built()
    assert len(matrix.selected) == sm.GOAL_MATRIX_TOP_N == 16
    assert matrix.is_short is False

    got = _by_column(matrix)
    for column, (_sum, count, divisor, mean, per_goal) in HAND.items():
        # 先验分子与分母本身，避免「算式写错了但恰好凑对」
        entries = [
            odd for score, odd in matrix.selected
            if sm.goal_bucket_of(score) == column
        ]
        assert len(entries) == count, column
        assert sum(entries) == pytest.approx(_sum), column
        scores = [s for s, _o in matrix.selected if sm.goal_bucket_of(s) == column]
        # 分母必须由 `column_goals` 现算出来（不是查列号表）：空列没有分母。
        assert (sm.column_goals(column, scores) if scores else 0) == divisor, column
        if divisor:
            # 0球 固定值；其余列必须等于「该列实际总进球数」，与列号无关。
            assert sm.column_goals(column, scores) == sum(
                sm.score_goals(s) or 0 for s in scores
            ) if column != '0球' else True

        got_mean, got_per_goal = got[column]
        assert got_mean == (None if mean is None else round(mean, 2)), column
        assert got_per_goal == (None if per_goal is None else round(per_goal, 2)), column


def test_zero_goal_column_divides_by_three_not_by_one_or_zero() -> None:
    """0 球列分母恒为 3：只有 0-0 一项 12.00 → 球均赔 4.00，不是 12.00、不是 0。"""
    matrix = _built({'0-0': 12.00, '1-0': 6.00})
    page = matrix.pages[0]
    column = page.columns.index('0球')
    assert page.column_per_goal_odds[column] == 4.00
    # 对照：同一列的「均」按项数（1 项）= 12.00，两把尺子确实不同
    assert page.column_means[column] == 12.00


def test_seven_plus_column_counts_all_other_scores_as_seven_goals() -> None:
    """7+ 列分母是 7 × 项数：「其它」三项各按 7 计，合计 21。

    用户算例（`internal/2026-12-06-goal-table-3pages.md` §1）里 7+ 列放了
    5-2 与三个「其它」共四项，合计 175.66 ÷ 28 = 6.27；28 = 7×4 说明分母是
    「各项进球数之和」，不是固定 7。这里三项「其它」→ 分母 21、240÷21。
    """
    matrix = _built({'胜其它': 70.00, '平其它': 90.00, '负其它': 80.00})
    page = matrix.pages[2]          # 三页版式：7+ 在第 3 页
    column = page.columns.index('7+')
    assert sm.column_goals('7+', ['胜其它', '平其它', '负其它']) == 21
    assert page.column_per_goal_odds[column] == round(240.00 / 21, 2)
    # 若误按「项数」除 → 80.00；若误按固定 7 → 34.29
    assert page.column_per_goal_odds[column] not in (80.00, 34.29)


def test_numeric_seven_goal_score_uses_the_same_divisor_as_the_others() -> None:
    """5-2 是 7 球，与「其它」同列同口径——同一列不允许两种折算。"""
    with_numeric = _built({'5-2': 70.00})
    with_other = _built({'胜其它': 70.00})
    col = with_numeric.pages[2].columns.index('7+')
    assert with_numeric.pages[2].column_per_goal_odds[col] == 70.00 / 7
    assert with_other.pages[2].column_per_goal_odds[col] == 70.00 / 7


# --------------------------------------------------------------------------- #
# 2. 对齐：`|` 落在同一显示列，新增行一起被断言
# --------------------------------------------------------------------------- #
def test_every_grid_line_shares_the_same_pipe_columns() -> None:
    """表头/均/球均/胜负负的全部行，`|` 显示列完全一致（含新加的「球均」行）。"""
    pages = sm.format_goal_odds_matrix_tg(_built())
    assert len(pages) == 3          # 三页版式（3/3/2）
    for page_text in pages:
        rows = _grid_lines(page_text)
        assert len(rows) == 9, rows      # 表头 + 均 + 球均 + 3×(比分, 赔率)
        columns = {_pipe_columns(ln) for ln in rows}
        assert len(columns) == 1, columns
        # 行显示宽度也必须相等，否则右边框会参差
        assert len({sm._display_width(ln) for ln in rows}) == 1

    # 新行真的在里面，且真的被上面的判据覆盖到（不是空跑）
    page1 = _grid_lines(pages[0])
    per_goal_row = next(ln for ln in page1 if ln.startswith('  球均|'))
    assert per_goal_row in page1
    assert _pipe_columns(per_goal_row) == _pipe_columns(page1[0])


def test_per_goal_row_sits_immediately_below_the_mean_row() -> None:
    """版式契约：「球均」紧贴「均」下方，标签右对齐到同一个 6 列前缀。"""
    for page_text in sm.format_goal_odds_matrix_tg(_built()):
        lines = page_text.splitlines()
        mean_index = next(i for i, ln in enumerate(lines) if ln.startswith('    均|'))
        assert lines[mean_index + 1].startswith('  球均|'), lines[mean_index:mean_index + 2]
        # 两个标签的显示宽度相等，竖线才会在同一列
        assert (
            sm._display_width('    均') == sm._display_width('  球均') == 6
        )


def test_per_goal_cells_are_centered_by_the_shared_column_width() -> None:
    """新行的格子必须由 ``_goal_column_width`` 统一居中，不另补空格。"""
    matrix = _built()
    width = sm._goal_column_width(matrix)
    page_text = sm.format_goal_odds_matrix_tg(matrix)[0]
    row = next(ln for ln in page_text.splitlines() if ln.startswith('  球均|'))
    cells = row.split('|')[1:-1]
    assert len(cells) == 3          # 第 1 页 0/1/2 球三列
    for cell in cells:
        assert sm._display_width(cell) == width, cell


def test_a_wide_per_goal_value_widens_the_column_instead_of_fusing() -> None:
    """球均赔比任何比分格都宽时，列宽由 ``_goal_column_width`` 撑开——不截断、不错列。

    反向：把球均赔从宽度计算里摘掉 → ``_fit`` 抛「单元格超宽」熔断，
    而不是悄悄截断或让 ``|`` 错位。

    **2026-12-06 调整取值与判据**：这条用例原来用 ``3703.68``（球均赔
    ``1234.56``，7 个字符）来撑宽。那个数字之所以能撑到 13 列，靠的是
    「均」行每格印成 ``均1234.56``（11 字符）——而单位印进每一格正是
    2026-12-06 修掉的缺陷（用户 2026-11-28：单位提到表头，不逐格重复；
    同一行在 ``市均前15`` 里本来就是纯数字）。单位收口后 ``_goal_column_width``
    的候选宽度里不再有 ``均{value:.2f}``，7 字符 + 2 刚好等于
    ``_GOAL_COL_MIN_WIDTH``，于是「更宽就撑开」这条判据在 7 字符上不再成立
    ——那是**判据的阈值**变了，不是撑宽的逻辑坏了。

    所以改用 ``123456.78``（9 字符 + 2 = 11 > 9），断言仍然是原来那条：
    球均赔本身比任何比分格都宽时，列宽必须由它撑开。
    """
    matrix = _built({'0-0': 3703680.00, '1-0': 6.00})   # 0球 球均赔 = 1234560.00
    assert matrix.pages[0].column_per_goal_odds[0] == 1234560.0
    width = sm._goal_column_width(matrix)
    assert width > sm._GOAL_COL_MIN_WIDTH
    page_text = sm.format_goal_odds_matrix_tg(matrix)[0]
    rows = _grid_lines(page_text)
    assert len({_pipe_columns(ln) for ln in rows}) == 1
    row = next(ln for ln in rows if ln.startswith('  球均|'))
    assert '1234560.00' in row
    for cell in row.split('|')[1:-1]:
        assert sm._display_width(cell) == width, cell


# --------------------------------------------------------------------------- #
# 3. 除零不崩
# --------------------------------------------------------------------------- #
def test_column_with_only_the_zero_goal_cell_does_not_divide_by_zero() -> None:
    """某列只有 0 球格：0球 分母恒为 3，不是 0，也不能崩。"""
    matrix = _built({'0-0': 15.00})
    page = matrix.pages[0]
    column = page.columns.index('0球')
    assert page.column_per_goal_odds[column] == 5.00
    text = sm.format_goal_odds_matrix_tg(matrix)[0]
    assert '5.00' in text
    # 其余三列没有入围项 → 球均赔是 — 而不是 0.00
    for other, value in zip(page.columns, page.column_per_goal_odds):
        if other != '0球':
            assert value is None, other
    assert '0.00' not in text


def test_denominator_is_computed_live_for_every_column_and_never_zero() -> None:
    """分母是**现算**的：八列都能算出正数，`0球` 固定 3，`7+` 按各项进球数累加。

    以前这里钉的是一张 `GOAL_MATRIX_PER_GOAL_DENOM` 查表（八列 → 3/1/2/3/…/7）。
    那张表是**第二份分母口径**：算路径不读它，测试却在为它背书，于是「按列号
    除」的实现可以靠它对上号。表已删，判据改成对 `column_goals` 本身：
    同一列放两项，分母必须随项的进球数累加，而不是恒等于列号。
    """
    import tg_goal_table as tgt

    for column in sm.GOAL_MATRIX_PAGE_SPECS[0][1] + sm.GOAL_MATRIX_PAGE_SPECS[1][1] + (
        sm.GOAL_MATRIX_PAGE_SPECS[2][1]
    ):
        scores = [
            s for s, _o in _built().selected if sm.goal_bucket_of(s) == column
        ]
        if not scores:
            continue
        assert sm.column_goals(column, scores) > 0, column
    assert sm.column_goals('0球', ['0-0']) == 3
    # 同一列两项：分母累加（1+1=2），不是列号 1。
    assert sm.column_goals('1球', ['1-0', '0-1']) == 2
    assert sm.column_goals('7+', ['5-2', '胜其它']) == 14
    # 分母与「项数」是两个量：`5球` 放两项是 10，不是 2、也不是 5。
    assert sm.column_goals('5球', ['3-2', '2-3']) == 10
    # 口径常量全仓只留一份：score_matrices 不再自带第二份常量（删掉的
    # GOAL_MATRIX_ZERO_BALL_DIVISOR / GOAL_MATRIX_OTHER_GOALS 零命中）。
    assert not hasattr(sm, 'GOAL_MATRIX_ZERO_BALL_DIVISOR')
    assert not hasattr(sm, 'GOAL_MATRIX_OTHER_GOALS')
    assert not hasattr(sm, 'GOAL_MATRIX_PER_GOAL_DENOM')
    assert tgt.ZERO_BALL_DIVISOR == 3
    assert tgt.OTHER_GOALS == 7


# --------------------------------------------------------------------------- #
# 4. 「均」与「球均」互不污染
# --------------------------------------------------------------------------- #
def test_per_goal_row_is_not_the_mean_row_relabelled() -> None:
    """两行是两把尺子：`均` 除以**项数**，`球均` 除以**该列总进球数**。

    它们只在「该列总进球数 == 项数」时才恰好相等——这正是 `1球` 列：
    放 1-0 与 0-1 两项、总进球数 2、项数 2，两种除数相同，数值就必须相等。
    那是算术事实，不是口径被合并。

    所以这条判据改成**算法级**的：逐列核对两个除数确实不同源，
    并要求「两者相等的列恰好是那些总进球数 == 项数的列」。
    """
    matrix = _built()
    coincident: list[str] = []
    for page in matrix.pages:
        for index, column in enumerate(page.columns):
            entries = [
                (s, o) for s, o in matrix.selected
                if sm.goal_bucket_of(s) == column
            ]
            if not entries:
                assert page.column_per_goal_odds[index] is None, column
                continue
            scores = [s for s, _o in entries]
            goals = sm.column_goals(column, scores)
            total = sum(o for _s, o in entries)
            # 两个除数必须是两个不同的量（除了 0球 的固定值）。
            assert page.column_means[index] == round(total / len(entries), 2), column
            assert page.column_per_goal_odds[index] == round(total / goals, 2), column
            if goals == len(entries):
                # 只有这种情况下两把尺子同值——列出来，供读者核对不是巧合漏判。
                coincident.append(column)
                assert page.column_means[index] == page.column_per_goal_odds[index], column
    assert coincident == ['1球'], coincident


def test_mean_row_still_means_the_plain_average_over_the_column() -> None:
    """「均」行语义不许变：仍是整列跨三方向的赔率算术均值（除以**项数**）。"""
    matrix = _built()
    for page in matrix.pages:
        for index, column in enumerate(page.columns):
            entries = [
                odd for score, odd in matrix.selected
                if sm.goal_bucket_of(score) == column
            ]
            expected = round(sum(entries) / len(entries), 2) if entries else None
            assert page.column_means[index] == expected, column


# --------------------------------------------------------------------------- #
# 5. 缺赔率：空列写 `—`，不写 0 / 0.00
# --------------------------------------------------------------------------- #
def test_empty_column_renders_dash_not_zero() -> None:
    matrix = _built()
    last = sm.format_goal_odds_matrix_tg(matrix)[-1]
    row = next(ln for ln in last.splitlines() if ln.startswith('  球均|'))
    cells = row.split('|')[1:-1]
    # 6球 是第 3 页的第 1 格（三页版式末页 = 6球/7+）
    assert cells[0].strip() == sm.GOAL_MATRIX_EMPTY
    assert '0.00' not in row and '0' not in cells[0].strip()


def test_all_columns_empty_but_one_does_not_write_zeros() -> None:
    text = '\n'.join(sm.format_goal_odds_matrix_tg(_built({'1-0': 6.00})))
    per_goal_rows = [ln for ln in text.splitlines() if ln.startswith('  球均|')]
    assert len(per_goal_rows) == 3          # 三页各一行
    assert '0.00' not in text
    # 1球 是第 2 格：6.00 / 1 = 6.00，其余六格是 —
    assert per_goal_rows[0].split('|')[2].strip() == '6.00'


# --------------------------------------------------------------------------- #
# 6. 表尾口径句：只写一次，不逐格重复
# --------------------------------------------------------------------------- #
def test_per_goal_definition_is_written_once_and_stays_out_of_the_grid() -> None:
    """球均赔口径句全仓只有**一句**（`tg_goal_table.BALL_MEAN_NOTE`），只印一次。

    以前这里为「球均赔=该列赔率合计÷总球数（0球按3计，7+与其它项按7计）」背书
    ——那是**第二份文案**：意思与 0球~7+ 表那一句相同，却是另一个字符串，
    于是同一份报告里两张表的同一个量有了两种说法。现在判据是「同一个常量」：
      * `sm.GOAL_MATRIX_PER_GOAL_LEGEND is tg_goal_table.BALL_MEAN_NOTE`；
      * 折行后拼回去逐字等于它，且只出现一次；
      * 旧文案的两个特征短语在整段里零命中（它真的被删了，不只是改了变量名）。
    """
    import tg_goal_table as tgt

    assert sm.GOAL_MATRIX_PER_GOAL_LEGEND is tgt.BALL_MEAN_NOTE
    pages = sm.format_goal_odds_matrix_tg(_built())
    joined = '\n'.join(pages)
    # 口径句可以在分句边界折行，拼起来必须逐字等于唯一那一句
    unfolded = joined.replace('\n      ', '')
    assert unfolded.count(tgt.BALL_MEAN_NOTE) == 1, joined
    # 旧的第二份文案已经不存在
    assert '球均赔=该列赔率合计÷总球数' not in joined
    assert '0球按3计' not in joined
    assert '7+与其它项按7计' not in joined
    # 唯一那一句自己带着两个口径要点（0球列 ÷3、「其它」按 7 球）
    assert '0球列÷3' in tgt.BALL_MEAN_NOTE
    assert '7+与其它按7球计' in tgt.BALL_MEAN_NOTE
    # 口径说明在网格之外：含 `|` 的行里不许出现公式
    for line in joined.splitlines():
        if '|' in line:
            assert '÷' not in line and '球均赔' not in line, line


def test_per_goal_legend_folds_instead_of_overflowing_the_table() -> None:
    """表宽只有 47 时口径句放不下一行 → 折行，且每行都不比表宽长。"""
    pages = sm.format_goal_odds_matrix_tg(_built())
    # 三页版式下最窄的一页是末页（6球/7+，只有 2 列，表宽 35）——口径句必须
    # 也在这张表上不越界，所以逐页都验，不能只验第一页。
    for page in pages:
        grid_widths = {sm._display_width(ln) for ln in page.splitlines() if '|' in ln}
        assert len(grid_widths) == 1
        table_width = next(iter(grid_widths))
        tail = page.split('\n')[max(
            i for i, ln in enumerate(page.split('\n')) if '|' in ln) + 1:]
        legend = [ln for ln in tail if '球均赔' in ln or '按7计' in ln]
        if not legend:
            continue          # 注文只挂在最后一页
        for line in legend:
            assert '|' not in line, line
            assert not line.endswith(' '), line
            assert sm._display_width(line) <= table_width, (line, table_width)


# --------------------------------------------------------------------------- #
# 7. 真实抓包：球均赔与手算逐列一致
# --------------------------------------------------------------------------- #
def _real_matrix():
    import okooo_mobile_cs as okooo

    fixtures = ROOT / 'tests' / 'fixtures'
    text = okooo.decode_okooo_html(
        (fixtures / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (fixtures / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    merged = okooo.merge_cs31(page['page_avg'], page['books_avg'], jc)
    rec = {
        'correct_score_page_avg': merged['scores'],
        'correct_score_books_avg': page['books_avg'],
        'correct_score_jc_official': jc,
        'jc_score_odds': jc,
        'cs31_provenance': merged['provenance'],
    }
    real_market = {
        s: v for s, v in merged['scores'].items()
        if s not in sm._jc_filled_scores(rec)
    }
    return sm.build_goal_odds_matrix(real_market, {}, match_id='1347776',
                                     home='主队X', away='客队Y')


def test_real_capture_per_goal_odds_matches_hand_division() -> None:
    """真实抓包（okooo_desktop_cs_1347776）：逐列合计 ÷ **该列总进球数** == 球均赔。

    分母是「该列入围项各自进球数之和」，不是列号：`1球` 列放 1-0 与 0-1 两项，
    分母是 1+1=2，不是 1。按列号除会得到 24.86（= 合计本身），那是把「两项
    各一球」当成「只有一项一球」——用户算例已反推过这一点（见
    `sm.GOAL_MATRIX_ZERO_BALL_DIVISOR` 的注释）。`0球` 仍固定按 3。
    """
    matrix = _real_matrix()
    # 这份抓包手算过的合计（赔率来自页面，不是编的）+ 该列实际总进球数
    hand_sums = {
        '0球': (17.21, 3), '1球': (24.86, 2), '2球': (42.77, 6), '3球': (63.41, 9),
        '4球': (58.27, 12), '5球': (98.20, 15), '6球': (23.04, 6), '7+': (None, 0),
    }
    got = _by_column(matrix)
    for column, (total, divisor) in hand_sums.items():
        entries = [
            odd for score, odd in matrix.selected
            if sm.goal_bucket_of(score) == column
        ]
        if total is None:
            assert entries == [], column
            assert got[column][1] is None, column
            continue
        assert round(sum(entries), 2) == total, column
        # 分母自证：与 `column_goals` 现算的完全相等（不是拿列号顶）。
        scores = [s for s, _o in matrix.selected if sm.goal_bucket_of(s) == column]
        assert sm.column_goals(column, scores) == divisor, column
        assert got[column][1] == round(sum(entries) / divisor, 2), column

    # 真实数据上 7+ 是空列 → 渲染成 —，且没有任何 0.00
    text = '\n'.join(sm.format_goal_odds_matrix_tg(matrix))
    assert '0.00' not in text
    per_goal_page2 = next(
        ln for ln in text.splitlines()
        if ln.startswith('  球均|') and '4球' not in ln
    )
    assert per_goal_page2 in text.splitlines()


# --------------------------------------------------------------------------- #
# 8. 两张表同一列必须是同一个球均赔（分母口径只许有一份）
# --------------------------------------------------------------------------- #
def test_both_goal_tables_agree_on_every_shared_column() -> None:
    """`市均前16` 与 `0球~7+ 均赔/比分表` 在**同一组数据**上逐列给出同一个球均赔。

    这是本次修复的核心不变量。修复前同一组数据下 `6球` 列：
      * `score_matrices`（按列号除 6）→ 10.26
      * `tg_goal_table`（按各项进球数之和除 18）→ 3.42
    同一场比赛同一列出现两个数，读者无法判断哪个是本场的「每个进球多少钱」。
    用户算例证明 3.42 才是口径，所以 `score_matrices` 改用同一套分母。

    这条用**两段各自的真实入口**算：`build_goal_odds_matrix` 与
    `tg_goal_table.column_ball_mean`，不是拿一个去算再断言另一个等于自己。
    """
    import tg_goal_table as tgt

    market = {
        '0-0': 12.0, '1-0': 6.0, '0-1': 8.0,
        '2-0': 9.0, '1-1': 7.0, '0-2': 15.0,
        '2-1': 10.0, '3-0': 20.0, '0-3': 30.0,
        '3-1': 22.0, '2-2': 16.0, '3-2': 25.0, '2-3': 35.0,
        '胜其它': 70.0, '平其它': 90.0, '负其它': 80.0,
    }
    matrix = sm.build_goal_odds_matrix(market, {})
    matrix_per_goal: dict[str, float | None] = {}
    for page in matrix.pages:
        for index, column in enumerate(page.columns):
            matrix_per_goal[column] = page.column_per_goal_odds[index]

    # 同一批数据按 0球~7+ 表的形状铺开（该表按方向分行、每档可放多项）。
    table: dict[str, dict[str, str]] = {key: {} for key in tgt.DATA_KEYS}
    grouped: dict[tuple[str, str], list[tuple[str, float]]] = {}
    for score, odd in sorted(market.items()):
        if score in ('胜其它', '平其它', '负其它'):
            wdl = {'胜其它': 'win', '平其它': 'draw', '负其它': 'lose'}[score]
            column = '7+'
        else:
            h, a = (int(x) for x in score.split('-'))
            wdl = 'win' if h > a else ('lose' if h < a else 'draw')
            total_goals = h + a
            column = '7+' if total_goals >= 7 else f'{total_goals}球'
        grouped.setdefault((wdl, column), []).append((score, odd))
    for (wdl, column), items in grouped.items():
        table[f'{wdl}_score'][column] = ' '.join(s for s, _o in items)
        table[f'{wdl}_odds'][column] = ' '.join(f'{o:.2f}' for _s, o in items)

    mismatches: list[tuple[str, object, object]] = []
    for column in tgt.COLS:
        other = tgt.column_ball_mean(table, column)
        other = None if other is None else round(other, 2)
        mine = matrix_per_goal.get(column)
        if mine != other:
            mismatches.append((column, mine, other))
    assert mismatches == [], (
        '两张表在同一列给出了不同的球均赔（分母口径分叉）：'
        + '；'.join(f'{c}: 市均前16={a} vs 0球~7+={b}' for c, a, b in mismatches)
    )
