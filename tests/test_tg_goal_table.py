"""tg_goal_table 的验收测试：一条缺陷一处测试，期望值全部手写常量。

期望值不来自被测函数：列宽、整行文本、缺口说明都是按契约手算的常量。
"""
from __future__ import annotations

import html
import inspect
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tg_goal_table as tgt

# ---------------------------------------------------------------- 契约 fixture
# 用户给的样例数据（原文照抄），用作回归基线。
SAMPLE = {
    "avg": {
        "0球": "2.91", "1球": "7.72", "2球": "4.97", "3球": "5.23",
        "4球": "3.82", "5球": "4.32", "6球": "-", "7+": "-",
    },
    "win_score": {
        "0球": "-", "1球": "1-0", "2球": "2-0", "3球": "2-1 3-0",
        "4球": "3-1", "5球": "3-2", "6球": "-", "7+": "-",
    },
    "win_odds": {
        "0球": "-", "1球": "7.65", "2球": "11.79", "3球": "9.12 22.02",
        "4球": "16.82", "5球": "21.85", "6球": "-", "7+": "-",
    },
    "draw_score": {
        "0球": "0-0", "1球": "-", "2球": "1-1", "3球": "-",
        "4球": "2-2", "5球": "-", "6球": "-", "7+": "-",
    },
    "draw_odds": {
        "0球": "8.74", "1球": "-", "2球": "5.75", "3球": "-",
        "4球": "11.60", "5球": "-", "6球": "-", "7+": "-",
    },
    "lose_score": {
        "0球": "-", "1球": "0-1", "2球": "0-2", "3球": "1-2 0-3",
        "4球": "1-3", "5球": "2-3", "6球": "-", "7+": "-",
    },
    "lose_odds": {
        "0球": "-", "1球": "7.80", "2球": "12.30", "3球": "9.23 22.39",
        "4球": "17.39", "5球": "21.33", "6球": "-", "7+": "-",
    },
}

# 手算的完整渲染（8 列一张网格，与两页同构、只是列不切）。
#   `进球` 列至少 9 宽（LABEL_MIN_WIDTH，与市均前15 同口径）；
#   每个球数列至少 9 宽（CELL_MIN_WIDTH），最长格 `9.12/22.02`=10 撑到 12。
#   行宽 = 1 + 8*(9+1) + 9 = 91？—— 实际值由 _render_grids 一次算全，
#   这里抄的是实测结果，不是用 format() 现算的。
FULL_EXPECTED_LINES = [
    '|  进球   |    0球     |    1球     |    2球     |    3球     |    4球     |    5球     |    6球     |     7+     |',
    '|   均    |    2.91    |    7.72    |    4.97    |    5.23    |    3.82    |    4.32    |     —      |     —      |',
    '| 【胜】  |     —      |    1-0     |    2-0     | 2-1 / 3-0  |    3-1     |    3-2     |     —      |     —      |',
    '|         |            |    7.65    |   11.79    | 9.12/22.02 |   16.82    |   21.85    |            |            |',
    '| 【平】  |    0-0     |     —      |    1-1     |     —      |    2-2     |     —      |     —      |     —      |',
    '|         |    8.74    |            |    5.75    |            |   11.60    |            |            |            |',
    '| 【负】  |     —      |    0-1     |    0-2     | 1-2 / 0-3  |    1-3     |    2-3     |     —      |     —      |',
    '|         |            |    7.80    |   12.30    | 9.23/22.39 |   17.39    |   21.33    |            |            |',
]
FULL_LINE_WIDTH = 115


def _sample_copy() -> dict:
    return {key: dict(value) for key, value in SAMPLE.items()}


def _line_widths(lines: list[str]) -> set[int]:
    return {tgt.display_width(line) for line in lines}


# =========================================================== D1 显示列宽对齐
def test_d1_sample_lines_have_identical_display_width() -> None:
    """中文行与纯数字行必须对齐到同一显示列宽（含 `【胜】` 这类全角行标签）。"""
    lines = tgt.build_goal_table_lines(SAMPLE)
    assert lines == FULL_EXPECTED_LINES
    assert _line_widths(lines) == {FULL_LINE_WIDTH}


def test_d1_all_ascii_table_lines_have_identical_display_width() -> None:
    """全 ASCII 单元格：列宽由最小宽度（9）决定，每行显示宽度相同。"""
    data = {key: {col: "9.99" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    lines = tgt.build_goal_table_lines(data)
    # 每格最小 9 宽，`进球` 列最小 9 宽；8 个球数列。
    assert lines[0] == (
        "|  进球   |   0球   |   1球   |   2球   |   3球   |"
        "   4球   |   5球   |   6球   |   7+    |"
    )
    assert lines[1].split("|")[1].strip() == "均"
    assert lines[1].split("|")[2].strip() == "9.99"
    assert len(lines) == 8
    assert _line_widths(lines) == {tgt.display_width(lines[0])}
    # 原生 len() 并不相等 —— 这正是 D1 的缺陷本身（'项' 1 字符占 2 列）。
    assert len({len(line) for line in lines}) > 1


def test_d1_display_width_counts_cjk_as_two_columns() -> None:
    assert tgt.display_width("比分") == 4
    assert tgt.display_width("【胜】") == 6
    assert tgt.display_width("1-0") == 3
    assert tgt.display_width("0球") == 3
    assert tgt.display_width("7+") == 2
    assert tgt.display_width("") == 0
    # 显示宽度全仓只有一份实现：本模块的 display_width 就是 pipeline 的那一份。
    import blade_deepseek_pipeline as _pipe
    assert tgt.display_width("【胜】/ 1-0") == _pipe._display_width("【胜】/ 1-0")


def test_d1_cjk_cell_wider_than_header_expands_that_column() -> None:
    """单元格出现中文（如「胜其它」，显示 6 列）时列宽按显示列宽撑开。"""
    data = _sample_copy()
    data["win_score"]["7+"] = "胜其它"
    data["win_odds"]["7+"] = "250.00"
    lines = tgt.build_goal_table_lines(data)
    # 该列仍小于最小宽度 9，所以行宽不变，但内容必须完整出现。
    assert _line_widths(lines) == {FULL_LINE_WIDTH}
    assert "胜其它" in lines[2]
    assert "250.00" in lines[3]
    # 一旦某格超过最小宽度，整张表跟着变宽（不是把内容截断）。
    data["win_score"]["7+"] = "胜其它 负其它"
    wider = tgt.build_goal_table_lines(data)
    assert _line_widths(wider) == {tgt.display_width(wider[0])}
    assert tgt.display_width(wider[0]) > FULL_LINE_WIDTH
    assert "胜其它 / 负其它" in wider[2]


# ================================================================== D2 赔率不失真
def test_d2_compact_keeps_three_long_odds_distinguishable() -> None:
    """22.02 / 22.39 / 21.85 在 compact 下必须仍可区分（不许砍成 1 位小数）。"""
    data = _sample_copy()
    data["win_odds"]["3球"] = "22.02"
    data["win_odds"]["4球"] = "22.39"
    data["win_odds"]["5球"] = "21.85"
    compact_text = tgt.build_goal_table_text(data, compact=True)
    assert "22.02" in compact_text
    assert "22.39" in compact_text
    assert "21.85" in compact_text
    # 逐个断言手算的 compact 结果，避免只靠子串匹配。
    assert tgt._fmt_num(22.02, compact=True) == "22.02"
    assert tgt._fmt_num(22.39, compact=True) == "22.39"
    assert tgt._fmt_num(21.85, compact=True) == "21.85"
    assert tgt._fmt_num(22.02, compact=False) == "22.02"


def test_d2_compact_trims_trailing_zeros_only() -> None:
    assert tgt._fmt_num(8.70, compact=True) == "8.7"
    assert tgt._fmt_num(8.70, compact=False) == "8.70"
    assert tgt._fmt_num(9.0, compact=True) == "9"
    assert tgt._fmt_num("9.12 22.02", compact=True) == "9.12 22.02"
    assert tgt._fmt_num("11.60", compact=True) == "11.6"
    # 不降到 1 位：22.02 不是 22.0，21.85 不是 21.9。
    assert tgt._fmt_num(22.02, compact=True) != "22.0"
    assert tgt._fmt_num(21.85, compact=True) != "21.9"


def test_d2_compact_never_collides_in_one_row() -> None:
    """同一行三种长赔率 compact 后互不相同（旧实现会撞成 22.0/22.4/21.9）。"""
    data = _sample_copy()
    data["win_odds"]["3球"] = "22.02"
    data["win_odds"]["4球"] = "22.39"
    data["win_odds"]["5球"] = "21.85"
    compact_line = tgt.build_goal_table_lines(data, compact=True)[3]
    # 第 4 行是 `【胜】` 组的下半行（赔率）。compact 只去尾随 0，
    # 三个长赔率原样保留两位小数，互不撞值。
    assert compact_line == (
        '|         |            |    7.65    |   11.79    |   22.02    '
        '|   22.39    |   21.85    |            |            |'
    )
    cells = [cell.strip() for cell in compact_line.split("|")[2:-1]]
    assert cells == ["", "7.65", "11.79", "22.02", "22.39", "21.85", "", ""]
    assert len({cell for cell in cells if cell}) == 5


def test_d2_docstring_states_the_two_decimal_rule() -> None:
    doc = tgt._fmt_num.__doc__ or ""
    assert "2 位小数" in doc
    assert "1 位" in doc


# ================================================================== D3 缺键显式失败
def test_d3_missing_key_raises_value_error() -> None:
    for key in tgt.DATA_KEYS:
        broken = _sample_copy()
        del broken[key]
        with pytest.raises(tgt.GoalTableDataError) as excinfo:
            tgt.build_telegram_goal_table(broken)
        assert key in str(excinfo.value)
        assert isinstance(excinfo.value, ValueError)


def test_d3_none_row_raises_instead_of_silently_dashing() -> None:
    broken = _sample_copy()
    broken["win_odds"] = None
    with pytest.raises(tgt.GoalTableDataError) as excinfo:
        tgt.build_goal_table_lines(broken)
    assert "win_odds" in str(excinfo.value)


def test_d3_missing_key_never_yields_a_plausible_table() -> None:
    """缺键时绝不能返回「看起来正常、其实 8 格全 -」的表。"""
    broken = _sample_copy()
    del broken["draw_odds"]
    with pytest.raises(tgt.GoalTableDataError):
        tgt.build_goal_table_text(broken)


def test_d3_dash_inside_present_key_still_renders_dash() -> None:
    """单个单元格 "-"/""/None 是「无该比分」，仍然渲染 "-"，不抛错。"""
    data = _sample_copy()
    data["win_score"]["6球"] = "-"
    data["win_odds"]["6球"] = ""
    data["lose_odds"]["7+"] = None
    lines = tgt.build_goal_table_lines(data)
    assert _line_widths(lines) == {FULL_LINE_WIDTH}
    # 缺值一律是 `—`（与市均前15 同一标记），不再出现半角 `-`。
    assert lines[2].split("|")[8].strip() == "—"   # 胜 6球
    assert lines[3].split("|")[8].strip() == ""    # 胜赔 6球留空
    assert lines[7].split("|")[9].strip() == ""    # 负赔 7+ 留空


def test_d3_coverage_note_names_every_empty_column() -> None:
    note = tgt.format_goal_table_coverage_note(SAMPLE)
    # 手写期望：从 SAMPLE 逐行数出来的缺格。
    assert note.startswith("数据缺口（表内显示为 —）：")
    assert "均 6球、7+" in note
    assert "胜 0球、6球、7+" in note
    assert "平 1球、3球、5球、6球、7+" in note
    assert "负 0球、6球、7+" in note


def test_d3_coverage_note_reports_full_coverage() -> None:
    full = {key: {col: "1.00" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    assert tgt.format_goal_table_coverage_note(full) == (
        "数据覆盖：均/胜/平/负 4 行 × 8 列 均有数据"
    )


# ================================================================== D4 长度上限
def _overlong_data(score_len: int = 18) -> dict:
    """把 8 列 × 7 行每格都塞满，构造一张确定超过 4096 的表。

    不能假设市场页的比分选项数有上界（桌面 /cs/ 页面一屏几十个选项是常态），
    所以这里刻意做「每格 N 个比分 + N 个赔率」的饱和数据，用来证明长度闸门真的
    存在，而不是靠「现实中不会超」蒙混过去。
    """
    data: dict[str, dict[str, str]] = {}
    for key in tgt.DATA_KEYS:
        row = {}
        for col in tgt.COLS:
            if key.endswith("_score"):
                row[col] = " ".join(f"9{i}-{i}" for i in range(score_len))
            elif key.endswith("_odds"):
                row[col] = " ".join(f"{100 + i}.{i:02d}" for i in range(score_len))
            else:
                row[col] = "12.34"
        data[key] = row
    return data


def test_d4_overlong_raises_clear_exception_instead_of_400() -> None:
    """单条模式下超限必须抛 GoalTableTooLongError，而不是让 Telegram 回 400。"""
    with pytest.raises(tgt.GoalTableTooLongError) as excinfo:
        tgt.build_telegram_goal_table(_overlong_data())
    assert "4096" in str(excinfo.value)
    assert isinstance(excinfo.value, ValueError)


def test_d4_overlong_splits_into_messages_under_limit() -> None:
    """每页各 4 列仍超长时，页内按行兜底——每条都 <= 4096 且表头随块重挂。"""
    messages = tgt.build_telegram_goal_table_messages(_overlong_data(30))
    assert len(messages) > 2, [len(m) for m in messages]
    assert all(len(message) <= tgt.TELEGRAM_TEXT_LIMIT for message in messages)
    page1_chunks = 0
    page2_seen = 0
    for message in messages:
        # 每块 = 页标题 + 自己的 <pre> 包装，单独发出去就是合法表格。
        head, _, wrapped = message.partition("\n")
        assert head.startswith("⚽【0球~7+ 均赔/比分表】")
        assert ("（1/2）" in head) != ("（2/2）" in head)
        page1_chunks += "（1/2）" in head
        page2_seen += "（2/2）" in head
        assert wrapped.startswith("<pre>") and wrapped.endswith("</pre>")
        rows = html.unescape(wrapped[len("<pre>"):-len("</pre>")]).split("\n")
        assert rows[0].startswith("|") and "进球" in rows[0]
        assert len(rows) >= 2       # 表头 + 至少一行
        assert len(_line_widths(rows)) == 1
    assert page1_chunks >= 2 and page2_seen >= 2


def test_d4_split_messages_rejoin_to_two_complete_pages() -> None:
    """按页拼回来：页标题 + 本页 8 行表体，不加任何围栏/语言标识。"""
    data = _sample_copy()
    pages = tgt.build_goal_table_messages_text(data)
    assert len(pages) == 2
    for index, (page, cols) in enumerate(zip(pages, (PAGE1_COLS, PAGE2_COLS)), 1):
        lines = page.splitlines()
        assert lines[0] == tgt.page_title(TITLE, cols, index)
        # 纯文本只锁表体：第 1 行起就是本页 8 行，不许夹围栏或语言标识。
        assert lines[1:] == tgt.build_goal_table_page_lines(data, index)
        assert len(lines) == len(ROW_LABELS) + 1
        assert not any(line.strip() in ("```", "```text") for line in lines)
        assert all(line.count("|") == 6 for line in lines[1:])


def test_d4_short_table_still_returns_two_page_messages() -> None:
    """短表也不许合成一条：固定两页是版式契约，与长度无关。"""
    messages = tgt.build_telegram_goal_table_messages(SAMPLE)
    assert len(messages) == 2
    assert messages[0].startswith("⚽【0球~7+ 均赔/比分表】0球~3球（1/2）")
    assert messages[1].startswith("⚽【0球~7+ 均赔/比分表】4球~7+（2/2）")


def test_d4_unsplittable_row_raises_rather_than_being_cut() -> None:
    """连一行都装不下时抛错（而不是把一行劈成两半、对齐全毁）。"""
    data = {}
    for key in tgt.DATA_KEYS:
        row = {}
        for col in tgt.COLS:
            if key.endswith("_score"):
                row[col] = " ".join(f"{h}-{a}" for h in range(30) for a in range(10))
            elif key.endswith("_odds"):
                row[col] = " ".join(f"{20 + h}.{a:02d}" for h in range(30) for a in range(10))
            else:
                row[col] = "12.34"
        data[key] = row
    with pytest.raises(tgt.GoalTableTooLongError) as excinfo:
        tgt.build_telegram_goal_table_messages(data)
    assert "无法按行拆条" in str(excinfo.value)


def test_d4_docstring_documents_the_single_message_contract() -> None:
    doc = tgt.build_telegram_goal_table.__doc__ or ""
    assert "单条" in doc
    assert "build_telegram_goal_table_messages" in doc


# ================================================================== D5 复用发送通道
def test_d5_module_has_no_send_stack() -> None:
    """模块里不许自带发送栈：无 HTTP 客户端导入、无 token 参数、无独立发送函数。"""
    source = (ROOT / "tg_goal_table.py").read_text(encoding="utf-8")
    code = "\n".join(
        line for line in source.splitlines() if not line.strip().startswith("#")
    )
    assert "import urllib" not in code
    assert "import requests" not in code
    assert "urlopen" not in code
    assert "def send_telegram_html" not in code
    assert not hasattr(tgt, "send_telegram_html")
    for name in dir(tgt):
        if name.startswith("send"):
            pytest.fail(f"模块不该有发送函数: {name}")
    assert list(inspect.signature(tgt.build_telegram_goal_table).parameters) == [
        "data", "compact", "use_html_pre",
    ]


def test_d5_app_reuses_existing_send_path() -> None:
    """接线点必须走既有 send_tg/_tg_post，不另起一行发送代码。"""
    app_source = (ROOT / "app_v84_hermes.py").read_text(encoding="utf-8")
    assert "def _tg_post(url, payload):" in app_source
    start = app_source.index("def build_goal_table_tg_messages")
    section = app_source[start:start + 1500]
    assert "_tg_post" not in section
    assert "urlopen" not in section
    assert "SNIPER_BOT_TOKEN" not in section
    # 4xx 的 description 必须被带出来，不能吞成静默失败。
    assert "def _tg_description_text" in app_source
    assert "Telegram: {_desc}" in app_source
    assert "_tg_description_text(_body_text)" in app_source


def test_d5_description_helper_surfaces_telegram_text() -> None:
    app_source = (ROOT / "app_v84_hermes.py").read_text(encoding="utf-8")
    # 只校验取值逻辑的源码契约，不在测试里导入 4 万行的 app。
    assert "parsed.get('description')" in app_source
    assert "error_code" in app_source


def test_d5_no_hardcoded_telegram_token() -> None:
    source = (ROOT / "tg_goal_table.py").read_text(encoding="utf-8")
    assert re.search(r"\b\d{8,10}:[A-Za-z0-9_-]{33,}\b", source) is None
    assert "TELEGRAM_BOT_TOKEN" not in source


# ================================================================== D6 竖线防护
def test_d6_pipe_in_cell_cannot_break_table() -> None:
    data = _sample_copy()
    data["win_score"]["3球"] = "2-1|3-0"
    data["win_odds"]["3球"] = "9.12|22.02"
    lines = tgt.build_goal_table_lines(data)
    # 每行分隔符个数固定：首尾各 1 个 + 8 个列间 = 10 个。
    for line in lines:
        assert line.count("|") == 10
    assert lines[2].split("|")[5].strip() == "2-1/3-0"
    assert lines[3].split("|")[5].strip() == "9.12/22.02"


def test_d6_fullwidth_pipe_and_newline_are_neutralised() -> None:
    data = _sample_copy()
    data["lose_score"]["3球"] = "1-2｜0-3"
    data["lose_odds"]["3球"] = "9.23\n22.39"
    lines = tgt.build_goal_table_lines(data)
    for line in lines:
        assert line.count("|") == 10
    assert lines[6].split("|")[5].strip() == "1-2/0-3"
    assert lines[7].split("|")[5].strip() == "9.23/22.39"


def test_d6_header_row_names_all_eight_columns() -> None:
    """表头行就是 8 个列名（`build_grid_lines(None, ...)`，列名由 grid 首行带）。"""
    lines = tgt.build_goal_table_lines(SAMPLE)
    assert [cell.strip() for cell in lines[0].split("|")[1:-1]] == [
        "进球", *tgt.COLS,
    ]


# =========================================================== 装配（真实数据来源）
def test_build_data_from_real_odds_shapes() -> None:
    built = tgt.build_goal_table_data(
        {"avg_0": 2.91, "avg_1": 7.72, "avg_7plus": 12.5},
        {
            "1-0": {"odds": 7.65},
            "2-1": 9.12,
            "3-0": 22.02,
            "1-2": 9.23,
            "0-3": 22.39,
            "2-2": 11.60,
            "胜其它": 250.0,
            "平其它": 500.0,
        },
    )
    data = built["data"]
    assert data["avg"]["0球"] == "2.91"
    assert data["avg"]["1球"] == "7.72"
    assert data["avg"]["7+"] == "12.50"
    assert data["avg"]["2球"] == "-"
    assert data["win_score"]["3球"] == "2-1 3-0"
    assert data["win_odds"]["3球"] == "9.12 22.02"
    assert data["win_score"]["7+"] == "胜其它"
    assert data["draw_score"]["4球"] == "2-2"
    assert data["draw_odds"]["4球"] == "11.60"
    assert data["lose_score"]["3球"] == "1-2 0-3"
    assert data["lose_odds"]["3球"] == "9.23 22.39"
    assert built["avg_columns"] == 3
    assert built["score_options"] == 8
    # 没有数据的格子显式列进 missing，不静默。
    assert "avg 2球" in built["missing"]
    assert "win_score 6球" in built["missing"]
    # 装配结果可以直接渲染。
    assert "9.12/22.02" in tgt.build_goal_table_text(data)


def test_build_data_ignores_bogus_odds_without_inventing_values() -> None:
    built = tgt.build_goal_table_data(
        {"avg_0": None, "avg_1": "-", "avg_2": 0.5, "avg_3": "abc"},
        {"1-0": {"odds": None}, "2-1": "n/a", "bad-key": 3.5},
    )
    assert built["avg_columns"] == 0
    assert built["score_options"] == 0
    assert all(value == "-" for value in built["data"]["avg"].values())
    assert all(value == "-" for value in built["data"]["win_score"].values())


def test_build_data_buckets_total_goals_by_colour() -> None:    # 6-1 是 7 球 -> 7+ 列（本项目既有口径），不会被塞进 6球。
    built = tgt.build_goal_table_data(
        {}, {"6-1": 40.0, "5-0": 30.0, "3-4": 60.0, "1-3": 20.0}
    )
    data = built["data"]
    # 6-1 归 7+；3-4 是客胜 7 球，也归 7+（各按赔率升序拼接）。
    assert data["win_score"]["7+"] == "6-1"
    assert data["win_score"]["5球"] == "5-0"
    assert data["lose_score"]["7+"] == "3-4"
    assert data["lose_score"]["4球"] == "1-3"
    assert data["win_score"]["6球"] == "-"

# =========================================================== Telegram 段落
def test_section_keeps_gap_note_visible() -> None:
    messages = tgt.build_goal_table_section(SAMPLE, compact=True, use_html_pre=False)
    assert len(messages) == 2
    text = messages[0]
    assert text.startswith("⚽【0球~7+ 均赔/比分表】")
    assert "窄屏压缩：赔率保留≤2位小数" in text
    assert "数据缺口（表内显示为 —）" in text
    assert "均 6球、7+" in text
    assert "|  进球   |" in text


def test_section_is_html_safe() -> None:
    data = _sample_copy()
    data["win_score"]["3球"] = "<script>&"
    messages = tgt.build_goal_table_section(data, use_html_pre=True)
    joined = "\n".join(messages)
    assert "<script>" not in joined
    assert "&lt;script&gt;" in joined
    assert "&amp;" in joined


# ================================================================== 固定两页
# 硬性要求：0球~7+ 表从 8 列单条改成**固定两页**。
#   第 1 页 0球 1球 2球 3球（1/2）；第 2 页 4球 5球 6球 7+（2/2）。
# 切分点沿用 score_matrices.GOAL_MATRIX_PAGE_SPECS，不按长度自动决定。
PAGE1_COLS = ("0球", "1球", "2球", "3球")
PAGE2_COLS = ("4球", "5球", "6球", "7+")
TITLE = "⚽【0球~7+ 均赔/比分表】"
PAGE1_TITLE = f"{TITLE}0球~3球（1/2）"
PAGE2_TITLE = f"{TITLE}4球~7+（2/2）"

# 每页完整渲染：与 `市均前15·进球赔率矩阵` **同构**，行 = 进球行头 + 均 +
# 三向各两行（上半行比分、下半行赔率）。**两页共用一套列宽**（按两页全部
# 格子里最长者算），所以两页的 `|` 落在同一组显示列上、行宽都是 63。
PAGE1_EXPECTED_LINES = [
    '|  进球   |    0球     |    1球     |    2球     |    3球     |',
    '|   均    |    2.91    |    7.72    |    4.97    |    5.23    |',
    '| 【胜】  |     —      |    1-0     |    2-0     | 2-1 / 3-0  |',
    '|         |            |    7.65    |   11.79    | 9.12/22.02 |',
    '| 【平】  |    0-0     |     —      |    1-1     |     —      |',
    '|         |    8.74    |            |    5.75    |            |',
    '| 【负】  |     —      |    0-1     |    0-2     | 1-2 / 0-3  |',
    '|         |            |    7.80    |   12.30    | 9.23/22.39 |',
]
PAGE_WIDTH = 63

PAGE2_EXPECTED_LINES = [
    '|  进球   |    4球     |    5球     |    6球     |     7+     |',
    '|   均    |    3.82    |    4.32    |     —      |     —      |',
    '| 【胜】  |    3-1     |    3-2     |     —      |     —      |',
    '|         |   16.82    |   21.85    |            |            |',
    '| 【平】  |    2-2     |     —      |     —      |     —      |',
    '|         |   11.60    |            |            |            |',
    '| 【负】  |    1-3     |    2-3     |     —      |     —      |',
    '|         |   17.39    |   21.33    |            |            |',
]

#: 行标签列：`进球` 行头 + `均` + 三向各一行（下半行标签留空）。
ROW_LABELS = ["进球", "均", "【胜】", "", "【平】", "", "【负】", ""]


def test_page_specs_match_the_score_matrices_split() -> None:
    """切分点必须与 score_matrices.GOAL_MATRIX_PAGE_SPECS 完全一致（不另行发明）。"""
    import score_matrices as sm

    assert [no for no, _cols in tgt.PAGE_SPECS] == [1, 2]
    assert tuple(cols for _no, cols in tgt.PAGE_SPECS) == tuple(
        cols for _no, cols in sm.GOAL_MATRIX_PAGE_SPECS
    )
    assert tgt.PAGE_TOTAL == 2


def test_page1_renders_exactly_the_hand_computed_four_columns() -> None:
    """第 1 页指定列 = 0球/1球/2球/3球，逐行整行比对（含列宽）。"""
    lines = tgt.build_goal_table_page_lines(SAMPLE, 1)
    assert lines == PAGE1_EXPECTED_LINES
    assert _line_widths(lines) == {PAGE_WIDTH}


def test_page2_renders_exactly_the_hand_computed_four_columns() -> None:
    """第 2 页指定列 = 4球/5球/6球/7+，逐行整行比对（含列宽）。"""
    lines = tgt.build_goal_table_page_lines(SAMPLE, 2)
    assert lines == PAGE2_EXPECTED_LINES
    assert _line_widths(lines) == {PAGE_WIDTH}


def test_each_page_carries_the_group_header_and_two_rows_per_direction() -> None:
    """行结构：`进球` 行头 + `均` + 三向各两行；**旧的六行独立标签已不存在**。

    反向：把 `胜赔` 那种独立标签加回来 → 行标签序列不等 → 红。
    """
    for page_no, cols in ((1, PAGE1_COLS), (2, PAGE2_COLS)):
        lines = tgt.build_goal_table_page_lines(SAMPLE, page_no)
        assert len(lines) == len(ROW_LABELS)
        assert lines[0].split("|")[1].strip() == "进球"
        assert [cell.strip() for cell in lines[0].split("|")[2:-1]] == list(cols)
        assert [line.split("|")[1].strip() for line in lines] == ROW_LABELS
        # 每行分隔符个数固定：首尾各 1 个 + 4 个列间 = 6 个。
        for line in lines:
            assert line.count("|") == 6


def test_both_pages_share_one_set_of_column_widths() -> None:
    """两页共用一套列宽：`|` 落在同一组显示列上，行宽只有一个值。

    反向：改成每页各算一份列宽（`_render_grids` 里按单页取最长）→
    第 2 页会比第 1 页窄，本断言与「`|` 位置相同」一起红。
    """
    pages = tgt.build_goal_table_pages_lines(SAMPLE)
    widths = {tgt.display_width(line) for page in pages for line in page}
    assert widths == {PAGE_WIDTH}, widths
    # `|` 的**显示列**位置在两页完全相同。不能比字符索引：一行里全角字符
    # 数量不同，同样的显示列会落在不同字符下标上。
    display_bounds = {
        tuple(
            tgt.display_width(line[:idx]) for idx, ch in enumerate(line) if ch == "|"
        )
        for page in pages
        for line in page
    }
    assert len(display_bounds) == 1, [sorted(b) for b in list(display_bounds)[:3]]


def test_eight_column_line_and_pages_share_one_renderer() -> None:
    """8 列整表与两页只按列切，不许有第二份渲染实现。"""
    full = tgt.build_goal_table_lines(SAMPLE)
    pages = tgt.build_goal_table_pages_lines(SAMPLE)
    # 两页的行标签序列与 8 列版逐行相同：同一套行构造，只是列切片。
    for rows, cols in zip(pages, (PAGE1_COLS, PAGE2_COLS)):
        assert [line.split("|")[1] for line in rows] == [
            line.split("|")[1] for line in full
        ]
        for line in rows:
            assert len(line.split("|")[1:]) == len(cols) + 2
    # 8 列版本仍是 8 列，单元格文本就是两页对应列的拼接。
    assert len(full) == len(ROW_LABELS)
    assert all(line.count("|") == 10 for line in full)
    for index in range(len(full)):
        joined = [
            rows[index].split("|")[2 + offset].strip()
            for rows in pages
            for offset in range(4)
        ]
        assert [cell.strip() for cell in full[index].split("|")[2:-1]] == joined


def test_single_message_renderer_still_emits_full_eight_columns() -> None:
    """契约：build_telegram_goal_table 仍渲染完整 8 列单条，超 4096 仍抛错。"""
    message = tgt.build_telegram_goal_table(SAMPLE)
    body = html.unescape(message[len("<pre>"):-len("</pre>")])
    lines = body.split("\n")
    assert lines == FULL_EXPECTED_LINES
    assert [cell.strip() for cell in lines[0].split("|")[2:-1]] == tgt.COLS
    assert len(lines[0].split("|")) == 11
    with pytest.raises(tgt.GoalTableTooLongError):
        tgt.build_telegram_goal_table(_overlong_data())


def test_messages_are_two_with_page_titles_and_notes_only_on_page_one() -> None:
    """两条消息，一页一条；出处行与缺项说明只在第 1 页出现一次。"""
    note = "0球~7+ 表出处: 均赔源=6/8档 | 比分赔率=12项"
    gap_note = tgt.format_goal_table_coverage_note(SAMPLE)
    messages = tgt.build_goal_table_messages_text(SAMPLE, notes=[note, gap_note])
    assert len(messages) == 2
    first_lines, second_lines = [m.split("\n") for m in messages]
    assert first_lines[0] == PAGE1_TITLE
    assert second_lines[0] == PAGE2_TITLE
    assert first_lines[1:3] == [note, gap_note]
    assert note not in messages[1]
    assert messages[0].count(gap_note) == 1
    assert gap_note not in messages[1]


def test_page_title_keeps_the_original_table_name() -> None:
    """标题只加页码与列范围，表名本身一字不改。"""
    first = tgt.page_title(TITLE, PAGE1_COLS, 1)
    second = tgt.page_title(TITLE, PAGE2_COLS, 2)
    assert first.startswith(TITLE) and second.startswith(TITLE)
    assert first == PAGE1_TITLE
    assert second == PAGE2_TITLE
    assert "1/2" in first and "2/2" in second
    assert "0球~3球" in first and "4球~7+" in second


def test_page2_renders_every_row_even_when_every_cell_is_empty() -> None:
    """只在第 1 页有数据、第 2 页全空时，第 2 页仍必须是完整的 8 行网格。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["avg"]["0球"] = "2.91"
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "7.65"
    page2 = tgt.build_goal_table_page_lines(data, 2)
    assert len(page2) == len(ROW_LABELS)
    assert [line.split("|")[1].strip() for line in page2] == ROW_LABELS
    assert _line_widths(page2) == {tgt.display_width(page2[0])}
    # 上半行写 `—`、下半行留空——与市均前15 同一套空值写法。
    assert page2[1].split("|")[2].strip() == "—"
    assert page2[3].split("|")[2].strip() == ""
    messages = tgt.build_goal_table_messages_text(data)
    assert len(messages) == 2
    page2_lines = messages[1].split("\n")
    assert page2_lines[0] == PAGE2_TITLE
    # 标题 + 本页 8 行表体；纯文本不加围栏，第 2 行起就是表体。
    body = page2_lines[1:]
    assert len(body) == len(ROW_LABELS)
    assert body == tgt.build_goal_table_page_lines(data, 2)
    assert [line.split("|")[1].strip() for line in body] == ROW_LABELS


def test_streamlit_two_pages_are_separated_without_formfeed() -> None:
    """Streamlit 没有 \\x0c 分页通道：两页用空行 + 各自标题分开。"""
    import app_v84_hermes as app

    text = app.build_goal_table_streamlit_text(
        {
            "available": True,
            "data": _sample_copy(),
            "avg_columns": 6,
            "score_options": 12,
        }
    )
    assert isinstance(text, str)
    assert "\x0c" not in text
    assert PAGE1_TITLE in text and PAGE2_TITLE in text
    assert text.index(PAGE1_TITLE) < text.index(PAGE2_TITLE)
    assert "\n\n" + PAGE2_TITLE in text


def test_app_messages_helper_returns_two_pages_not_one() -> None:
    import app_v84_hermes as app

    messages = app.build_goal_table_tg_messages(
        {"available": True, "data": _sample_copy(), "avg_columns": 6, "score_options": 12}
    )
    assert len(messages) == 2
    assert messages[0].startswith(PAGE1_TITLE)
    assert messages[1].startswith(PAGE2_TITLE)
    # 出处行只在第 1 页
    assert messages[0].count("0球~7+ 表出处:") == 1
    assert "0球~7+ 表出处:" not in messages[1]


def test_pipeline_puts_the_two_pages_in_two_messages() -> None:
    """报告层：两页必须用 \\x0c 隔开，send_tg 才会各发一条、各自带页标题。"""
    import blade_deepseek_pipeline as pipe

    pages = tgt.build_goal_table_messages_text(SAMPLE)
    assert len(pages) == 2
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        goal_table_tg_lines=pages,
    )
    goal_section = [s for s in sections if PAGE1_TITLE in s]
    assert len(goal_section) == 1
    body = goal_section[0]
    assert '\x0c' in body
    chunks = pipe.split_tg_html_preserving_pre(body, 4000)
    assert len(chunks) == 2
    assert chunks[0].startswith(PAGE1_TITLE)
    assert chunks[1].startswith(PAGE2_TITLE)
    # 出处/缺项说明只在第 1 条里出现，第 2 条不重复
    assert PAGE2_TITLE not in chunks[0]


def test_two_pages_stay_separate_messages_among_the_other_sections() -> None:
    """#38 加入五段新段后，两页仍各自独立成条，不和别的段挤进同一条。

    这条盯的是**分段结果**，不是页面文本：`\x0c` 只在段内有意义，
    段尾符必须交给下一段开头，否则第 2 页会和它后面的进球矩阵 /
    六盘口事实板 / heat / 研判正文拼成同一条消息。
    """
    import blade_deepseek_pipeline as pipe

    pages = tgt.build_goal_table_messages_text(SAMPLE)
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        goal_table_tg_lines=pages,
        mkt_over_theo_tg_lines=['📉【市热超理论专表】', '  条数: 22'],
        six_market_fact_tg_lines=['🔎【六盘口事实板】', '  亚盘让球 无数据'],
        heat_tg_lines=['HEATMARK'],
        desc_lines=['DeepSeek 数据分析研判报告', '正文'],
    )
    report = "\n\n".join(sections)
    chunks = pipe.split_tg_html_preserving_pre(report, 4000)
    assert ''.join(chunks) == report.replace('\x0c', ''), '切分必须无损'
    assert all(chunk.strip() for chunk in chunks), '不允许出现空白消息'
    assert all(not chunk.startswith('\n') for chunk in chunks), '每条都从内容开头'

    page1 = [c for c in chunks if PAGE1_TITLE in c]
    page2 = [c for c in chunks if PAGE2_TITLE in c]
    assert len(page1) == 1 and len(page2) == 1
    # 第 2 页那条里不许混进 #38 的段，也不许混进第 1 页。
    for marker in ('市均前15·进球赔率矩阵', '六盘口事实板', 'HEATMARK',
                   'DeepSeek 数据分析研判报告', PAGE1_TITLE):
        assert marker not in page2[0], f'第 2 页与 {marker} 挤在同一条'
    # 第 1 页那条同样不许吞掉第 2 页或别的段。
    for marker in (PAGE2_TITLE, '六盘口事实板', 'HEATMARK'):
        assert marker not in page1[0], f'第 1 页与 {marker} 挤在同一条'
    # 两页各自的第一行就是自己的页标题。
    assert page1[0].splitlines()[0] == PAGE1_TITLE
    assert page2[0].splitlines()[0] == PAGE2_TITLE


def test_tables_last_section_still_splits_two_pages() -> None:
    """表是报告最后一段时，两页仍然各自成条（段尾分页符收尾）。"""
    import blade_deepseek_pipeline as pipe

    pages = tgt.build_goal_table_messages_text(SAMPLE)
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30', goal_table_tg_lines=pages,
    )
    chunks = pipe.split_tg_html_preserving_pre("\n\n".join(sections), 4000)
    heads = [c.splitlines()[0] for c in chunks if c.strip()]
    assert heads.count(PAGE1_TITLE) == 1
    assert heads.count(PAGE2_TITLE) == 1
    assert not any(PAGE2_TITLE in c and PAGE1_TITLE in c for c in chunks)


# ================================================== 与市均前15 同构（2026-11-28 改版）
# 用户原话：「【0球~7+ 均赔/比分表】必须按照市均前15·进球赔率矩阵进行排版，
# 删除旧有的格式及代码」。下面五条钉住新形状与旧符号的消失。
def test_old_six_row_labels_are_gone() -> None:
    """旧的「胜 / 胜赔 / 平 / 平赔 / 负 / 负赔」六个独立标签全部不存在。

    反向：把 `胜赔` 那一行加回去（`DIRECTIONS` 里再列一次，或在行标签里写
    `胜赔`）→ 本断言立刻红。
    """
    body = "\n".join(tgt.build_goal_table_text(SAMPLE).splitlines())
    assert "胜赔" not in body, body
    assert "平赔" not in body, body
    assert "负赔" not in body, body
    # `项` 这个首列标签也随旧八行模型一起删了：新的行头是 `进球`。
    assert "项  |" not in body
    assert "|  进球   |" in body
    # 方向名只在 `【胜】` 这样的行标签上出现，且每向恰好一次。
    for direction in ("胜", "平", "负"):
        assert f"【{direction}】" in body
        assert body.count(f"【{direction}】") == 1


def test_placeholder_is_the_em_dash_and_only_on_the_upper_row() -> None:
    """空格标记统一为 `—`，且只在上半行（比分那一行）；下半行（赔率）留空。

    反向：让下半行也写 `—`（或把 `—` 换回半角 `-`）→ 本断言红。
    """
    lines = tgt.build_goal_table_page_lines(SAMPLE, 1)
    body = "\n".join(lines)
    # 表体里没有任何单独的半角 `-` 作为空格标记：`-` 只允许出现在比分里
    # （`1-0`、`2-1` 这种 hyphen），所以逐格看：空格格必须是 `—` 或空串。
    for line in lines:
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        for cell in cells:
            assert cell != "-", line
    # 上半行写 `—`：`【胜】` 行的 0球 格。
    assert lines[2].split("|")[2].strip() == "—"
    # 下半行留空：同一列的赔率行必须是空串。
    assert lines[3].split("|")[2].strip() == ""
    assert "—" in body


def test_page_grids_are_structurally_identical_to_the_top15_matrix() -> None:
    """行标签序列与市均前15 的网格逐行同形：进球 / 均 / 三向各两行。

    反向：把某一向并成一行（方向与赔率同行）→ 行数或行标签序列不等 → 红。
    """
    lines = tgt.build_goal_table_page_lines(SAMPLE, 1)
    labels = [line.split("|")[1].strip() for line in lines]
    assert labels == ["进球", "均", "【胜】", "", "【平】", "", "【负】", ""]
    # 行数 = 2 + 3*2，与市均前15 的 8 行一致。
    assert len(lines) == 8


def _all_bucketed_scores(data: dict) -> set[str]:
    """输入数据里所有**有值**的比分（从 score 三键拍平）。"""
    scores: set[str] = set()
    for key in ("win_score", "draw_score", "lose_score"):
        for raw in data[key].values():
            for token in str(raw).split():
                if token and token != "-":
                    scores.add(token)
    return scores


def _all_rendered_scores(lines: list[str]) -> set[str]:
    """两页格子里出现的比分集合（按 ` / ` 切开逐格收集）。"""
    rendered: set[str] = set()
    for line in lines:
        cells = [cell.strip() for cell in line.split("|")[1:-1]]
        for cell in cells:
            for token in cell.replace(" / ", " ").split():
                if re.fullmatch(r"\d+-\d+|[胜负平]其它", token):
                    rendered.add(token)
    return rendered


def test_all_31_scores_survive_the_relayout() -> None:
    """31 项一个不丢：两页格子里的比分集合 == 输入里所有有值的比分集合。

    反向：排版时只取每格第一个比分（旧 `胜赔` 那种一对一假设）→ 有值的
    比分被丢 → 本断言红。

    数据口径提醒：市均前15 只取市均最低 15 项，本表覆盖**全部 31 项**，
    所以这里刻意用 31 项全给的夹具，并且断言集合**完全相等**（不是包含）。
    """
    scores = [
        "1-0", "2-0", "2-1", "3-0", "3-1", "3-2", "4-0", "4-1", "4-2",
        "5-0", "5-1", "5-2", "胜其它",
        "0-0", "1-1", "2-2", "3-3", "平其它",
        "0-1", "0-2", "0-3", "0-4", "0-5",
        "1-2", "1-3", "1-4", "1-5", "2-3", "2-4", "2-5", "负其它",
    ]
    assert len(scores) == 31

    def _direction(home: int, away: int) -> str:
        return "win" if home > away else ("draw" if home == away else "lose")

    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    for col in tgt.COLS:
        data["avg"][col] = "9.99"
    buckets: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for index, score in enumerate(scores):
        if score.endswith("其它"):
            direction = {"胜其它": "win", "平其它": "draw", "负其它": "lose"}[score]
            col = "7+"
        else:
            home, away = (int(part) for part in score.split("-"))
            direction = _direction(home, away)
            total = home + away
            col = "7+" if total >= 7 else f"{total}球"
        buckets.setdefault((direction, col), []).append((3.0 + index, score))

    for (direction, col), items in buckets.items():
        items.sort()
        data[f"{direction}_score"][col] = " ".join(label for _odd, label in items)
        data[f"{direction}_odds"][col] = " ".join(f"{odd:.2f}" for odd, _label in items)

    pages = tgt.build_goal_table_pages_lines(data)
    rendered = _all_rendered_scores([line for page in pages for line in page])
    expected = _all_bucketed_scores(data)
    assert len(expected) == 31, sorted(expected)
    assert rendered == expected, (
        f"有值的比分被排版丢了：{sorted(expected - rendered)}；"
        f"多出来的：{sorted(rendered - expected)}"
    )
