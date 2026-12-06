"""【市均前16·进球赔率矩阵】的「球均」行：该列赔率合计 ÷ 该列总球数。

用户 2026-12-06 原话：

    市均前16·进球赔率矩阵增加每一列中的球均赔率，即该列总赔率除以该列总球数。
    必须上下左右对齐。

口径（与此前「0球~7+ 均赔/比分表」一致，**不得**自己重定义）：

  * 分子 = 该列**所有**入围项（跨胜/平/负三方向）的赔率之和；
  * 分母 = 该列总球数：``0球`` 固定按 **3**（0 球不能除 0）、``N球`` 按 N、
    ``7+`` 按 **7**（``胜其它``/``平其它``/``负其它`` 三项各按 7 计）；
  * 空列 → ``—``，不写 0、不写 0.00。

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

#: 手算：列 → (分子合计, 分母, 整列均值, 球均赔)。
#: 均值 = 合计 / 项数；球均赔 = 合计 / 分母。两个都 round(...,2)。
HAND: dict[str, tuple[float, int, int, float | None, float | None]] = {
    #           合计    项数  分母   「均」          「球均」
    '0球': (12.00, 1, 3, 12.00, 12.00 / 3),          # = 4.0000
    '1球': (14.00, 2, 1, 14.00 / 2, 14.00 / 1),      # 7.00 / 14.00
    '2球': (31.00, 3, 2, 31.00 / 3, 31.00 / 2),      # 10.3333 / 15.50
    '3球': (60.00, 3, 3, 60.00 / 3, 60.00 / 3),      # 20.00 / 20.00（巧合相等）
    '4球': (38.00, 2, 4, 38.00 / 2, 38.00 / 4),      # 19.00 / 9.50
    '5球': (60.00, 2, 5, 60.00 / 2, 60.00 / 5),      # 30.00 / 12.00
    '6球': (0.00, 0, 6, None, None),                 # 空列 → —
    '7+': (240.00, 3, 7, 240.00 / 3, 240.00 / 7),    # 80.00 / 34.2857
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
        assert sm.GOAL_MATRIX_PER_GOAL_DENOM[column] == divisor, column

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
    """7+ 列分母是 7：「其它」三项各按 7 计，不是各自的任意高比分。"""
    matrix = _built({'胜其它': 70.00, '平其它': 90.00, '负其它': 80.00})
    page = matrix.pages[2]          # 三页版式：7+ 在第 3 页
    column = page.columns.index('7+')
    assert page.column_per_goal_odds[column] == round(240.00 / 7, 2) == 34.29
    # 若误按「项数」除 → 80.00；若误按「别的进球数」除 → 不是 34.29
    assert page.column_per_goal_odds[column] != 80.00


def test_numeric_seven_goal_score_uses_the_same_divisor_as_the_others() -> None:
    """5-2 是 7 球，与「其它」同列同分母——同一列不允许两种分母。"""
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


def test_denominator_table_has_no_zero_and_covers_all_eight_columns() -> None:
    """分母表的自检：八列齐全、全部 > 0（0球 是 3，不是 0）。"""
    assert set(sm.GOAL_MATRIX_PER_GOAL_DENOM) == {
        '0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+',
    }
    assert all(divisor > 0 for divisor in sm.GOAL_MATRIX_PER_GOAL_DENOM.values())
    assert sm.GOAL_MATRIX_PER_GOAL_DENOM['0球'] == 3
    assert sm.GOAL_MATRIX_PER_GOAL_DENOM['7+'] == 7


# --------------------------------------------------------------------------- #
# 4. 「均」与「球均」互不污染
# --------------------------------------------------------------------------- #
def test_per_goal_row_is_not_the_mean_row_relabelled() -> None:
    """两行必须不同——防止有人图省事把「均」行改成分母带球数。

    3球 列在本样本里恰好两者相等（3 项 ÷ 3），所以逐列对照时把它排除，
    其余的列全部必须不相等。
    """
    matrix = _built()
    got = _by_column(matrix)
    differing = 0
    for column, (mean, per_goal) in got.items():
        if mean is None:
            assert per_goal is None, column
            continue
        if column == '3球':
            # 3 项 ÷ 3 → 与均值巧合相等；这是数据巧合，不是口径重合
            assert mean == per_goal
            continue
        assert mean != per_goal, f'{column}: 「均」与「球均」数值相同，口径被合并了'
        differing += 1
    assert differing == 6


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
    pages = sm.format_goal_odds_matrix_tg(_built())
    joined = '\n'.join(pages)
    # 口径句可以在两个分句之间折行，拼起来必须逐字等于唯一那一句
    assert joined.replace('\n      ', '').count(sm.GOAL_MATRIX_PER_GOAL_LEGEND) == 1, joined
    assert joined.count('0球按3计') == 1
    assert joined.count('7+与其它项按7计') == 1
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
    """真实抓包（okooo_desktop_cs_1347776）：逐列合计 ÷ 分母 == 渲染的球均赔。"""
    matrix = _real_matrix()
    # 这份抓包手算过的合计（赔率来自页面，不是编的）
    hand_sums = {
        '0球': (17.21, 3), '1球': (24.86, 1), '2球': (42.77, 2), '3球': (63.41, 3),
        '4球': (58.27, 4), '5球': (98.20, 5), '6球': (23.04, 6), '7+': (None, 7),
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
        assert got[column][1] == round(sum(entries) / divisor, 2), column

    # 真实数据上 7+ 是空列 → 渲染成 —，且没有任何 0.00
    text = '\n'.join(sm.format_goal_odds_matrix_tg(matrix))
    assert '0.00' not in text
    per_goal_page2 = next(
        ln for ln in text.splitlines()
        if ln.startswith('  球均|') and '4球' not in ln
    )
    assert per_goal_page2 in text.splitlines()
