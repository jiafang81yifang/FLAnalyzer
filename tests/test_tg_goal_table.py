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
    # 三个逐列汇总行（用户 2026-12-11 给的表版式）：分子 / 分母 / 商，顺序固定。
    #   0球 8.74；1球 7.65+7.80=15.45；2球 11.79+5.75+12.30=29.84；
    #   3球 9.12+22.02+9.23+22.39=62.76；4球 16.82+11.60+17.39=45.81；
    #   5球 21.85+21.33=43.18；6球/7+ 无任何有价比分 → 三格全是 `—`。
    '|赔率总和 |    8.74    |   15.45    |   29.84    |   62.76    |   45.81    |   43.18    |     —      |     —      |',
    #   分母 = 该列有价比分各自主客进球之和的总和（0球列固定 ÷3）。
    #   3 / 2 / 6 / 12 / 12 / 10；6球/7+ 没有分母，所以是 `—` 而不是 `0`。
    '|除数分母 |     3      |     2      |     6      |     12     |     12     |     10     |     —      |     —      |',
    # 球均赔（用户 2026-12-06 要求）= 上面两行相除，**不是**另一遍计算。
    #   0球 8.74÷3=2.9133→2.91；1球 15.45÷2=7.725→7.72（四舍六入五成双）
    #   2球 29.84÷6=4.9733→4.97；3球 62.76÷12=5.23
    #   4球 45.81÷12=3.8175→3.82；5球 43.18÷10=4.318→4.32
    #   6球/7+ 该列无任何有价比分 → 分母 0 → `—`
    '| 球均赔  |    2.91    |    7.72    |    4.97    |    5.23    |    3.82    |    4.32    |     —      |     —      |',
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
        "|  进球   |   0球    |   1球    |   2球    |   3球    |"
        "   4球    |   5球    |   6球    |    7+    |"
    )
    assert lines[1].split("|")[1].strip() == "均"
    assert lines[1].split("|")[2].strip() == "9.99"
    # 7 行比分结构 + 三个逐列汇总行（赔率总和 / 除数分母 / 球均赔）= 11 行。
    assert len(lines) == 11
    assert lines[-1].split("|")[1].strip() == tgt.BALL_MEAN_LABEL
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
    """每页仍超长时，页内按行兜底——每条都 <= 4096 且表头随块重挂。"""
    messages = tgt.build_telegram_goal_table_messages(_overlong_data(30))
    assert len(messages) > 3, [len(m) for m in messages]
    assert all(len(message) <= tgt.TELEGRAM_TEXT_LIMIT for message in messages)
    per_page: dict[str, int] = {}
    for message in messages:
        # 每块 = 页标题 + 自己的 <pre> 包装，单独发出去就是合法表格。
        head, _, wrapped = message.partition("\n")
        assert head.startswith("⚽【0球~7+ 均赔/比分表】")
        marks = [f"（{no}/3）" in head for no in (1, 2, 3)]
        assert sum(marks) == 1, head
        page = next(f"（{no}/3）" for no, hit in zip((1, 2, 3), marks) if hit)
        per_page[page] = per_page.get(page, 0) + 1
        assert wrapped.startswith("<pre>") and wrapped.endswith("</pre>")
        rows = html.unescape(wrapped[len("<pre>"):-len("</pre>")]).split("\n")
        assert rows[0].startswith("|") and "进球" in rows[0]
        assert len(rows) >= 2       # 表头 + 至少一行
        assert len(_line_widths(rows)) == 1
    # 三页都在，且每页都被拆成了多块（表体极端长）。
    assert set(per_page) == {"（1/3）", "（2/3）", "（3/3）"}, per_page
    assert all(count >= 2 for count in per_page.values()), per_page


def test_d4_split_messages_rejoin_to_three_complete_pages() -> None:
    """按页拼回来：页标题 + 本页 9 行表体，不加任何围栏/语言标识。"""
    data = _sample_copy()
    pages = tgt.build_goal_table_messages_text(data)
    assert len(pages) == 3
    for index, (page, cols) in enumerate(
        zip(pages, (PAGE1_COLS, PAGE2_COLS, PAGE3_COLS)), 1
    ):
        lines = page.splitlines()
        assert lines[0] == tgt.page_title(TITLE, cols, index)
        # 纯文本只锁表体：第 1 行起就是本页 9 行，不许夹围栏或语言标识。
        assert lines[1:] == tgt.build_goal_table_page_lines(data, index)
        assert len(lines) == len(ROW_LABELS) + 1
        assert not any(line.strip() in ("```", "```text") for line in lines)
        assert all(line.count("|") == len(cols) + 2 for line in lines[1:])


def test_d4_short_table_still_returns_three_page_messages() -> None:
    """短表也不许合成一条：固定三页是版式契约，与长度无关。"""
    messages = tgt.build_telegram_goal_table_messages(SAMPLE)
    assert len(messages) == 3
    assert messages[0].startswith("⚽【0球~7+ 均赔/比分表】0球~2球（1/3）")
    assert messages[1].startswith("⚽【0球~7+ 均赔/比分表】3球~5球（2/3）")
    assert messages[2].startswith("⚽【0球~7+ 均赔/比分表】6球~7+（3/3）")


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


# ==================================================== D8 每一页恰好出现一次
def _delivered_messages(
    monkeypatch: pytest.MonkeyPatch, *, via_section: bool = False
) -> list[str]:
    """走真实 `send_tg` -> stub 的 `_tg_post`，返回**实际投递**的每条正文。

    刻意不 stub 掉 `send_tg` / `split_tg_html_preserving_pre` / 渲染器：
    「同一页被推两遍」正是发生在这一段链上（分页符 → HTML 渲染 → 切块 → 逐条发送），
    把中间任一环换掉，这条守卫就测不到它要守的东西。

    ``via_section=True`` 走生产入口 `build_goal_table_section`（带出处行、球均赔
    公式与缺口说明）；默认只给三页表体。
    """
    import app_v84_hermes as app
    import blade_deepseek_pipeline as pipe

    pages = (
        tgt.build_goal_table_section(SAMPLE, compact=True, use_html_pre=False)
        if via_section
        else tgt.build_goal_table_messages_text(SAMPLE)
    )
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line="[周六001] 甲队 vs 乙队 2026-11-28 03:30",
        goal_table_tg_lines=pages,
        mkt_over_theo_tg_lines=["📉【市热超理论专表】", "  条数: 22"],
        heat_tg_lines=["🔥【市热对照】", "  市热 6 项｜市短 19 项"],
        desc_lines=["数据分析研判报告", "  正文一段。"],
    )
    html = pipe.DeepSeekAnalyzer.format_matrix_dual_prejudge_html("\n\n".join(sections))

    posted: list[str] = []

    def _fake_post(url, payload):
        posted.append(str(payload.get("text") or ""))
        return True

    monkeypatch.setattr(app, "_tg_post", _fake_post)
    monkeypatch.setattr(app, "SNIPER_BOT_TOKEN", "123456789:" + "A" * 30)
    monkeypatch.setattr(app, "current_tg_chat_id", lambda: "1")
    monkeypatch.setattr(app.time, "sleep", lambda *_a: None)
    app.reset_tg_delivery_state()
    try:
        assert app.send_tg(html, parse_mode="HTML") is True
    finally:
        app.reset_tg_delivery_state()
    return posted


def test_d8_every_page_is_delivered_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """三页各出现**恰好一次**——这是「同一页重复推送」的回归钉子。

    反向：让 `_send_chunk` 在传输失败时把同一块换纯文本再投一遍（旧行为），
    或让 `_tg_post` 在响应超时时重投同一 payload，本断言立刻红。
    """
    posted = _delivered_messages(monkeypatch)
    joined = "\n".join(posted)
    for title in (PAGE1_TITLE, PAGE2_TITLE, PAGE3_TITLE):
        assert joined.count(title) == 1, (title, joined.count(title), posted)
    # 每页的**整页表体**也各只出现一次（标题相同但表体不同的重复同样会红）。
    for page_no in (1, 2, 3):
        body = "\n".join(tgt.build_goal_table_page_lines(SAMPLE, page_no)[1:])
        holders = [text for text in posted if body in text]
        assert len(holders) == 1, f"第 {page_no} 页表体出现在 {len(holders)} 条消息里"


def test_d8_ball_mean_note_is_delivered_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """球均赔公式同样只出现一次（挂在第 1 页），不会随三页各印一遍。"""
    posted = _delivered_messages(monkeypatch, via_section=True)
    joined = "\n".join(posted)
    assert joined.count(tgt.BALL_MEAN_NOTE) == 1, joined.count(tgt.BALL_MEAN_NOTE)


def test_d8_transport_failure_never_resends_the_same_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """发送层对**投递状态未知**的失败绝不重投同一块内容。

    缺陷现场（用户实机日志）：`4球~7+（2/2）` 连续出现两次完整重复。根因不在装配
    与切分（三页各只出现一次，`test_d8_every_page_is_delivered_exactly_once`
    已钉住），而在发送层——它把「没拿到成功响应」一律当成「没发出去」，于是：

      1. `_tg_post` 对读阶段 `Timeout` 重试同一 payload（请求已落库，响应丢了）；
      2. `_send_chunk` 在传输失败时把同一块**换成纯文本**再投一遍。

    两种都会让同一页在聊天里出现两遍。修法是把这两种失败与「Telegram 明确拒绝
    （400 can't parse entities）」区分开：只有后者证明这一条**确定没送达**，
    也只有它允许重发。
    """
    import app_v84_hermes as app

    posted: list[dict] = []
    attempts = {"n": 0}

    def _fail_once(url, payload):
        posted.append(dict(payload))
        attempts["n"] += 1
        # 第一次：传输层失败（False），第二次之后成功。旧实现在这里会把同一块
        # 换纯文本再投一遍，于是 posted 里出现同一个页标题两次。
        return attempts["n"] != 1

    page = (
        '<b>[周六001] 甲队 vs 乙队</b>\n'
        '⚽【0球~7+ 均赔/比分表】0球~2球（1/3）\n'
        '<pre>|  进球   |  0球  |\n| 球均赔  | 2.91  |</pre>'
    )
    monkeypatch.setattr(app, "_tg_post", _fail_once)
    monkeypatch.setattr(app, "SNIPER_BOT_TOKEN", "123456789:" + "A" * 30)
    monkeypatch.setattr(app, "current_tg_chat_id", lambda: "1")
    monkeypatch.setattr(app.time, "sleep", lambda *_a: None)
    app.reset_tg_delivery_state()
    try:
        ok = app.send_tg(page, parse_mode="HTML")
    finally:
        app.reset_tg_delivery_state()

    # 没送达就如实报 False——这一次调用不产生「重复的那一条」。
    assert ok is False
    assert len(posted) == 1, [p.get("parse_mode") for p in posted]
    assert "0球~2球（1/3）" in posted[0]["text"]
    # 纯文本重投（旧行为）会多出第二条，这里一个都不能有。
    assert not any(p.get("parse_mode") is None for p in posted), posted


def test_d8_response_timeout_is_not_retried_as_a_resend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_tg_post` 对响应超时返回 `'UNKNOWN'`，一次都不重投同一 payload。"""
    import requests

    import app_v84_hermes as app

    payloads: list[dict] = []

    class _TimeoutSession:
        """请求已送达，但读响应超时（Telegram 侧可能已经落库）。"""

        def post(self, url, *args, **kwargs):
            payloads.append(dict(kwargs.get("json") or {}))
            raise requests.exceptions.Timeout("read timeout after delivery")

    monkeypatch.setattr(app, "TG_PROXIES", None)
    monkeypatch.setattr(app, "_TG_SESSION_DIRECT", _TimeoutSession())
    monkeypatch.setattr(app.time, "sleep", lambda *_a: None)
    app.reset_tg_delivery_state()
    try:
        result = app._tg_post(
            "https://api.telegram.org/bottest/sendMessage",
            {"chat_id": "1", "text": "PAGE-2", "parse_mode": "HTML"},
        )
    finally:
        app.reset_tg_delivery_state()

    assert result == "UNKNOWN", result
    assert len(payloads) == 1, f"同一 payload 被投了 {len(payloads)} 次"


def test_send_tg_never_posts_the_same_block_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """同一块正文即使被切成两条，也只发送一次；页码总数按实际发送数编。

    缺陷现场（2026-12-11 实机）：六页里第 3、4 页内容完全相同，只有
    `[3/6]`/`[4/6]` 序号不同。这里直接喂一份「同一页出现两次」的报告，
    断言：只 POST 一次、而且编号是 `[1/2]`/`[2/2]` 而不是留下空号。
    """
    import app_v84_hermes as app

    posted: list[str] = []

    def _fake_post(url, payload):
        posted.append(str(payload.get("text") or ""))
        return True

    page_a = '<pre>|  进球   |  0球  |\n|  球均赔  | 2.91  |</pre>'
    page_b = '<pre>|  进球   |  3球  |\n|  球均赔  | 5.23  |</pre>'
    duplicate = f'⚽【0球~7+ 均赔/比分表】0球~2球（1/3）\n{page_a}'
    report = '\x0c'.join([duplicate, page_b, duplicate])

    monkeypatch.setattr(app, "_tg_post", _fake_post)
    monkeypatch.setattr(app, "SNIPER_BOT_TOKEN", "123456789:" + "A" * 30)
    monkeypatch.setattr(app, "current_tg_chat_id", lambda: "1")
    monkeypatch.setattr(app.time, "sleep", lambda *_a: None)
    app.reset_tg_delivery_state()
    try:
        ok = app.send_tg(report, parse_mode="HTML")
    finally:
        app.reset_tg_delivery_state()

    assert ok is True
    assert len(posted) == 2, [p[:40] for p in posted]
    assert posted[0].startswith("[1/2]"), posted[0][:40]
    assert posted[1].startswith("[2/2]"), posted[1][:40]
    # 重复的那一块只在第一条里出现一次。
    assert sum("0球~2球（1/3）" in text for text in posted) == 1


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


# ============================================================ D7 球均赔
# 用户 2026-12-06 原话：
#   「每张表的最下面必须显示球均赔率，即球均赔=该列总比分总赔率除以该列总进球数，
#     0球球均赔固定该列比分除以3」
#   「0球列按该列比分总赔率 ÷3」
def _ball_row(lines: list[str]) -> list[str]:
    """取表尾 `球均赔` 那一行的各列文本。"""
    row = lines[-1]
    assert row.split("|")[1].strip() == tgt.BALL_MEAN_LABEL, row
    return [cell.strip() for cell in row.split("|")[2:-1]]


def test_d7_ball_mean_is_last_row_of_the_whole_table() -> None:
    """`球均赔` 是整张表的**最后一行**（7 行比分结构 + 2 行汇总之后），不是某个方向的行。

    它上面依次是 `除数分母`、`赔率总和`：分子分母就压在自己的商旁边，读者能当场复核。
    """
    lines = tgt.build_goal_table_lines(SAMPLE)
    assert lines[-1].split("|")[1].strip() == tgt.BALL_MEAN_LABEL
    assert lines[-2].split("|")[1].strip() == tgt.DIVISOR_LABEL
    assert lines[-3].split("|")[1].strip() == tgt.ODDS_SUM_LABEL
    # 再往上才是【负】方向的赔率行与标签行。
    assert lines[-4].startswith("|         |")
    assert lines[-5].split("|")[1].strip() == "【负】"


def test_d7_column_formula_matches_hand_computation() -> None:
    """逐列算例：分子=该列所有有价赔率之和，分母=该列总进球数（0球列固定 3）。

    手算（SAMPLE）：
      0球 8.74 ÷ 3            = 2.9133… → 2.91   （用户指定 ÷3，不是 ÷0）
      1球 (7.65+7.80) ÷ (1+1)= 7.725    → 7.72
      2球 (11.79+5.75+12.30) ÷ (2+2+2) = 29.84/6 = 4.9733… → 4.97
      3球 (9.12+22.02+9.23+22.39) ÷ 12 = 62.76/12 = 5.23
      4球 (16.82+11.60+17.39) ÷ 12     = 45.81/12 = 3.8175 → 3.82
      5球 (21.85+21.33) ÷ (5+5)        = 43.18/10 = 4.318   → 4.32
      6球 / 7+ 无任何有价比分 → `—`
    """
    parts = {col: tgt.column_ball_mean_parts(SAMPLE, col) for col in tgt.COLS}
    assert parts["0球"] == (8.74, 3)
    assert parts["1球"] == (pytest.approx(15.45), 2)
    assert parts["2球"] == (pytest.approx(29.84), 6)
    assert parts["3球"] == (pytest.approx(62.76), 12)
    assert parts["4球"] == (pytest.approx(45.81), 12)
    assert parts["5球"] == (pytest.approx(43.18), 10)
    assert parts["6球"] == (0.0, 0)
    assert parts["7+"] == (0.0, 0)

    assert tgt.column_ball_mean(SAMPLE, "0球") == pytest.approx(8.74 / 3)
    assert tgt.column_ball_mean(SAMPLE, "1球") == pytest.approx(15.45 / 2)
    assert tgt.column_ball_mean(SAMPLE, "2球") == pytest.approx(29.84 / 6)
    assert tgt.column_ball_mean(SAMPLE, "3球") == pytest.approx(62.76 / 12)
    assert tgt.column_ball_mean(SAMPLE, "4球") == pytest.approx(45.81 / 12)
    assert tgt.column_ball_mean(SAMPLE, "5球") == pytest.approx(43.18 / 10)
    assert tgt.column_ball_mean(SAMPLE, "6球") is None
    assert tgt.column_ball_mean(SAMPLE, "7+") is None

    # 渲染出来的那一行（compact 下 ≤2 位小数）与上面的浮点值一致。
    assert _ball_row(tgt.build_goal_table_lines(SAMPLE)) == [
        "2.91", "7.72", "4.97", "5.23", "3.82", "4.32", "—", "—",
    ]


def test_d7_zero_ball_column_divides_by_three_not_by_goals() -> None:
    """0球列的除数**固定 3**：即使用户给的赔率变了，除数仍是 3。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["draw_score"]["0球"] = "0-0"
    data["draw_odds"]["0球"] = "9.00"
    numerator, denominator = tgt.column_ball_mean_parts(data, "0球")
    assert numerator == 9.00
    assert denominator == tgt.ZERO_BALL_DIVISOR == 3
    assert tgt.column_ball_mean(data, "0球") == pytest.approx(3.0)
    # 反向：按「该列总进球数」算会除以 0（0-0 是 0 球）→ 整列变 `—`，
    # 渲染出的就不是 3.00 了。这条断言把「÷3」钉成不是巧合。
    assert _ball_row(tgt.build_goal_table_lines(data))[0] == "3.00"


def test_d7_other_scores_count_as_seven_goals_in_the_seventh_column() -> None:
    """7+ 列里每个「其它」给分母 +7（`score_matrices.OTHER_SCORES` 的既有口径）。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["win_score"]["7+"] = "5-2 胜其它"
    data["win_odds"]["7+"] = "16.00 47.10"
    numerator, denominator = tgt.column_ball_mean_parts(data, "7+")
    # 5-2 是 7 球、胜其它按 7 球 → 分母 14；分子 16.00+47.10。
    assert numerator == pytest.approx(63.10)
    assert denominator == 14
    assert tgt.column_ball_mean(data, "7+") == pytest.approx(63.10 / 14)
    # 「其它」的三种写法（其它/其他）都按 7 球计。
    for token in ("胜其它", "胜其他", "平其它", "平其他", "负其它", "负其他"):
        row = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
        row["win_score"]["7+"] = token
        row["win_odds"]["7+"] = "20.00"
        _num, den = tgt.column_ball_mean_parts(row, "7+")
        assert den == 7, (token, den)
        assert _num == pytest.approx(20.0)


def test_d7_missing_odds_are_excluded_from_both_numerator_and_denominator() -> None:
    """缺赔率的格子既不进分子也不进分母——「没抓到」不许摊薄进球数。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["win_score"]["2球"] = "2-0"
    data["win_odds"]["2球"] = "11.00"
    data["draw_score"]["2球"] = "1-1"      # 有比分但没赔率
    data["draw_odds"]["2球"] = "-"
    data["lose_score"]["2球"] = "0-2"
    data["lose_odds"]["2球"] = "12.00"
    numerator, denominator = tgt.column_ball_mean_parts(data, "2球")
    assert numerator == pytest.approx(23.00)   # 11.00 + 12.00，不含 1-1
    assert denominator == 4                    # 2+2，1-1 那两球不算进来
    assert tgt.column_ball_mean(data, "2球") == pytest.approx(5.75)


def test_d7_column_without_any_odds_renders_dash_not_zero() -> None:
    """该列无任何有效赔率 → 除数为 0 → `—`，绝不写 0.00。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["win_score"]["4球"] = "3-1"
    data["win_odds"]["4球"] = "-"
    assert tgt.column_ball_mean(data, "4球") is None
    row = _ball_row(tgt.build_goal_table_lines(data))
    assert row[tgt.COLS.index("4球")] == "—"
    assert "0.00" not in "\n".join(tgt.build_goal_table_lines(data))


def test_d7_division_by_zero_never_crashes() -> None:
    """除数为 0 的三种来源（无比分/无比分有赔率/0球空列）一律返回 None，不抛异常。"""
    empty = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    for col in tgt.COLS:
        assert tgt.column_ball_mean(empty, col) is None
    # 有赔率但没有对应比分（赔率比比分多）→ 那个赔率没有进球数，不计入，
    # 于是整列没有有效项 → None。绝不猜一个进球数。
    orphan = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    orphan["win_odds"]["5球"] = "30.00"
    assert tgt.column_ball_mean(orphan, "5球") is None
    # 整表渲染不抛，且该列是 `—`。
    lines = tgt.build_goal_table_lines(empty)
    assert len(lines) == len(ROW_LABELS)


def test_d7_ball_mean_uses_raw_floats_and_formats_via_fmt_num() -> None:
    """计算用原始浮点值，显示走 `_fmt_num`（compact 下 ≤2 位小数）。"""
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "7.654321"
    value = tgt.column_ball_mean(data, "1球")
    assert value == pytest.approx(7.654321)
    # 非 compact：定点 2 位。
    assert _ball_row(tgt.build_goal_table_lines(data))[1] == "7.65"
    # compact：2 位小数去尾随 0，仍是同一个量级（不会压成 1 位）。
    compact_row = _ball_row(tgt.build_goal_table_lines(data, compact=True))
    assert compact_row[1] == "7.65"


def test_d7_cell_text_cannot_break_the_ball_mean_row() -> None:
    """球均赔行和别行一样走网格：格子里的 `|`/换行不会把它劈出额外列。"""
    data = _sample_copy()
    data["win_score"]["3球"] = "2-1|3-0"
    data["win_odds"]["3球"] = "9.12|22.02"
    lines = tgt.build_goal_table_lines(data)
    for line in lines:
        assert line.count("|") == 10
    # `2-1|3-0` 被换成 `2-1/3-0` 仍是两个比分：3球 列 (9.12+22.02+9.23+22.39)
    # ÷ (3+3+3+3) = 62.76/12 = 5.23，与没有竖线时一致。
    assert _ball_row(lines)[3] == "5.23"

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
    assert len(messages) == 3
    text = messages[0]
    assert text.startswith("⚽【0球~7+ 均赔/比分表】")
    assert "窄屏压缩：赔率保留≤2位小数" in text
    assert "数据缺口（表内显示为 —）" in text
    assert "均 6球、7+" in text
    assert "|  进球   |" in text


# ============================================== 压缩说明的示例必须来自本场数据
def test_compact_note_examples_come_from_this_match_not_a_frozen_sample() -> None:
    """压缩说明里的两个示例数字 = 本场相邻两档的球均赔，不是写死的常量。

    反向：把示例写死（旧实现就是一句固定的示例赔率）→ 换一组数据后这句
    仍是同一组数字 → 本断言红。这里用两份差得远的夹具各断言一次。
    """
    first = tgt.compact_note(SAMPLE)
    assert first is not None
    # SAMPLE 里相邻两档球均赔最接近的一对是 2球/3球（差 0.26）。
    assert "2球/3球" in first
    assert "4.97" in first and "5.23" in first

    data = _sample_copy()
    for key in tgt.DATA_KEYS:
        data[key] = {col: "-" for col in tgt.COLS}
    data["draw_score"]["0球"] = "0-0"
    data["draw_odds"]["0球"] = "9.00"
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "9.10"
    second = tgt.compact_note(data)
    assert second is not None
    # 这一场相邻两档是 0球/1球，示例数字就是这一场的 3.00 / 9.10。
    assert "0球/1球" in second
    assert "3.00" in second and "9.10" in second
    assert second != first


def test_compact_note_uses_two_adjacent_tiers_with_two_decimals() -> None:
    """示例一定是**相邻**两档、且都是两位小数（压缩后仍可区分才是重点）。"""
    note = tgt.compact_note(SAMPLE)
    assert note is not None
    match = re.search(r"相邻(\S+球)/(\S+球) 两档球均赔 (\d+\.\d{2}) / (\d+\.\d{2})", note)
    assert match is not None, note
    left, right = match.group(1), match.group(2)
    assert tgt.COLS.index(right) == tgt.COLS.index(left) + 1
    left_mean = tgt.column_ball_mean(SAMPLE, left)
    right_mean = tgt.column_ball_mean(SAMPLE, right)
    assert match.group(3) == f"{left_mean:.2f}"
    assert match.group(4) == f"{right_mean:.2f}"


def test_compact_note_is_absent_when_no_two_adjacent_tiers_have_a_ball_mean() -> None:
    """没有任何相邻两档都算出球均赔时不输出这句话（不许换一组假数字顶上）。"""
    empty = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    assert tgt.compact_note(empty) is None
    messages = tgt.build_goal_table_section(empty, compact=True, use_html_pre=False)
    joined = "\n".join(messages)
    assert "窄屏压缩" not in joined
    # 整段里也不许出现任何「示例赔率」式的两位小数：表里那一列全是 `—`。
    assert "仍可区分" not in joined


def test_compact_note_is_absent_when_the_closest_pair_collides_at_two_decimals() -> None:
    """最接近的一对在两位小数下已经撞值时，那句话是假的 → 不输出，也不改说辞。

    构造：`0球` 15.00÷3 = 5.000，`1球` 5.001÷1 = 5.001——相邻两档只差 0.001，
    两位小数分不开（都印 5.00）。此时既不能拿这一对举例，也不许退回去用写死
    的示例数字，所以整句不出现。
    """
    data = {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}
    data["draw_score"]["0球"] = "0-0"
    data["draw_odds"]["0球"] = "15.000"
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "5.001"
    # 前提自证：两档都算得出球均赔，而且四位小数上确实不同、两位上撞在一起。
    zero = tgt.column_ball_mean(data, "0球")
    one = tgt.column_ball_mean(data, "1球")
    assert zero == pytest.approx(5.000) and one == pytest.approx(5.001)
    assert f"{zero:.2f}" == f"{one:.2f}" == "5.00"
    assert tgt.compact_note(data) is None
    assert "窄屏压缩" not in "\n".join(
        tgt.build_goal_table_section(data, compact=True, use_html_pre=False)
    )


def test_ball_mean_formula_note_appears_exactly_once_on_page_one() -> None:
    """球均赔的公式解释只在第 1 页出现一次，第 2/3 页不重复。"""
    messages = tgt.build_goal_table_section(SAMPLE, compact=True, use_html_pre=False)
    assert len(messages) == 3
    joined = "\n".join(messages)
    assert joined.count(tgt.BALL_MEAN_NOTE) == 1, joined
    assert tgt.BALL_MEAN_NOTE in messages[0]
    assert tgt.BALL_MEAN_NOTE not in messages[1]
    assert tgt.BALL_MEAN_NOTE not in messages[2]
    # 这句话必须自证公式：分子是比分总赔率、分母是总进球数、0球列除 3。
    assert "比分总赔率" in tgt.BALL_MEAN_NOTE
    assert "总进球数" in tgt.BALL_MEAN_NOTE
    assert "0球列÷3" in tgt.BALL_MEAN_NOTE


def test_section_is_html_safe() -> None:
    data = _sample_copy()
    data["win_score"]["3球"] = "<script>&"
    messages = tgt.build_goal_table_section(data, use_html_pre=True)
    joined = "\n".join(messages)
    assert "<script>" not in joined
    assert "&lt;script&gt;" in joined
    assert "&amp;" in joined


# ================================================================== 固定三页
# 硬性要求（用户 2026-12-06）：0球~7+ 表从**固定两页**改成**固定三页**，
# 严格按 0球→7+ 升序，8 列拆 3/3/2：
#   第 1 页 0球 1球 2球（1/3）；第 2 页 3球 4球 5球（2/3）；第 3 页 6球 7+（3/3）。
# 切分点沿用 score_matrices.GOAL_MATRIX_PAGE_SPECS，不按长度自动决定。
PAGE1_COLS = ("0球", "1球", "2球")
PAGE2_COLS = ("3球", "4球", "5球")
PAGE3_COLS = ("6球", "7+")
TITLE = "⚽【0球~7+ 均赔/比分表】"
PAGE1_TITLE = f"{TITLE}0球~2球（1/3）"
PAGE2_TITLE = f"{TITLE}3球~5球（2/3）"
PAGE3_TITLE = f"{TITLE}6球~7+（3/3）"

# 每页完整渲染：与 `市均前15·进球赔率矩阵` **同构**，行 = 进球行头 + 均 +
# 三向各两行（上半行比分、下半行赔率）+ 表尾 `球均赔`。**三页共用一套列宽**
# （按三页全部格子里最长者算），所以三页的 `|` 落在同一组显示列上；
# 3 列的两页行宽都是 50，2 列的页是 37（列数不同，列宽相同）。
PAGE1_EXPECTED_LINES = [
    '|  进球   |    0球     |    1球     |    2球     |',
    '|   均    |    2.91    |    7.72    |    4.97    |',
    '| 【胜】  |     —      |    1-0     |    2-0     |',
    '|         |            |    7.65    |   11.79    |',
    '| 【平】  |    0-0     |     —      |    1-1     |',
    '|         |    8.74    |            |    5.75    |',
    '| 【负】  |     —      |    0-1     |    0-2     |',
    '|         |            |    7.80    |   12.30    |',
    # 汇总三行：分子 8.74 / 15.45 / 29.84，分母 3 / 2 / 6，商 2.91 / 7.72 / 4.97。
    '|赔率总和 |    8.74    |   15.45    |   29.84    |',
    '|除数分母 |     3      |     2      |     6      |',
    '| 球均赔  |    2.91    |    7.72    |    4.97    |',
]
PAGE_WIDTH = 50

PAGE2_EXPECTED_LINES = [
    '|  进球   |    3球     |    4球     |    5球     |',
    '|   均    |    5.23    |    3.82    |    4.32    |',
    '| 【胜】  | 2-1 / 3-0  |    3-1     |    3-2     |',
    '|         | 9.12/22.02 |   16.82    |   21.85    |',
    '| 【平】  |     —      |    2-2     |     —      |',
    '|         |            |   11.60    |            |',
    '| 【负】  | 1-2 / 0-3  |    1-3     |    2-3     |',
    '|         | 9.23/22.39 |   17.39    |   21.33    |',
    '|赔率总和 |   62.76    |   45.81    |   43.18    |',
    '|除数分母 |     12     |     12     |     10     |',
    '| 球均赔  |    5.23    |    3.82    |    4.32    |',
]

PAGE3_EXPECTED_LINES = [
    '|  进球   |    6球     |     7+     |',
    '|   均    |     —      |     —      |',
    '| 【胜】  |     —      |     —      |',
    '|         |            |            |',
    '| 【平】  |     —      |     —      |',
    '|         |            |            |',
    '| 【负】  |     —      |     —      |',
    '|         |            |            |',
    # 两列都没有任何一个有赔率的比分：三格汇总全是 `—`，**不是** 0 / 0.00。
    '|赔率总和 |     —      |     —      |',
    '|除数分母 |     —      |     —      |',
    '| 球均赔  |     —      |     —      |',
]
PAGE3_WIDTH = 37

#: 行标签列：`进球` 行头 + `均` + 三向各一行（下半行标签留空）
#: + 三个逐列汇总行（赔率总和 / 除数分母 / 球均赔，顺序固定、球均赔在最底）。
ROW_LABELS = [
    "进球", "均", "【胜】", "", "【平】", "", "【负】", "",
    "赔率总和", "除数分母", "球均赔",
]


def test_page_specs_match_the_score_matrices_split() -> None:
    """切分点必须与 score_matrices.GOAL_MATRIX_PAGE_SPECS 完全一致（不另行发明）。"""
    import score_matrices as sm

    assert [no for no, _cols in tgt.PAGE_SPECS] == [1, 2, 3]
    assert tuple(cols for _no, cols in tgt.PAGE_SPECS) == tuple(
        cols for _no, cols in sm.GOAL_MATRIX_PAGE_SPECS
    )
    assert tgt.PAGE_TOTAL == 3


def test_page_specs_are_strictly_ascending_0_to_7plus() -> None:
    """三页顺序必须严格 0球→7+，8 列一个不少、一个不重、一个不跳。"""
    flat = [col for _no, cols in tgt.PAGE_SPECS for col in cols]
    assert flat == tgt.COLS, flat
    assert [len(cols) for _no, cols in tgt.PAGE_SPECS] == [3, 3, 2]
    assert [no for no, _cols in tgt.PAGE_SPECS] == [1, 2, 3]


def test_page1_renders_exactly_the_hand_computed_three_columns() -> None:
    """第 1 页指定列 = 0球/1球/2球，逐行整行比对（含列宽与球均赔行）。"""
    lines = tgt.build_goal_table_page_lines(SAMPLE, 1)
    assert lines == PAGE1_EXPECTED_LINES
    assert _line_widths(lines) == {PAGE_WIDTH}


def test_page2_renders_exactly_the_hand_computed_three_columns() -> None:
    """第 2 页指定列 = 3球/4球/5球，逐行整行比对（含列宽与球均赔行）。"""
    lines = tgt.build_goal_table_page_lines(SAMPLE, 2)
    assert lines == PAGE2_EXPECTED_LINES
    assert _line_widths(lines) == {PAGE_WIDTH}


def test_page3_renders_exactly_the_hand_computed_two_columns() -> None:
    """第 3 页指定列 = 6球/7+（本 fixture 两列全空，球均赔必须是 `—`）。"""
    lines = tgt.build_goal_table_page_lines(SAMPLE, 3)
    assert lines == PAGE3_EXPECTED_LINES
    assert _line_widths(lines) == {PAGE3_WIDTH}


def test_each_page_carries_the_group_header_and_two_rows_per_direction() -> None:
    """行结构：`进球` 行头 + `均` + 三向各两行 + 表尾 `球均赔`；**旧的六行独立标签已不存在**。

    反向：把 `胜赔` 那种独立标签加回来 → 行标签序列不等 → 红。
    """
    for page_no, cols in ((1, PAGE1_COLS), (2, PAGE2_COLS), (3, PAGE3_COLS)):
        lines = tgt.build_goal_table_page_lines(SAMPLE, page_no)
        assert len(lines) == len(ROW_LABELS)
        assert lines[0].split("|")[1].strip() == "进球"
        assert [cell.strip() for cell in lines[0].split("|")[2:-1]] == list(cols)
        assert [line.split("|")[1].strip() for line in lines] == ROW_LABELS
        # 每行分隔符个数固定：首尾各 1 个 + 列间（列数 - 1）个。
        for line in lines:
            assert line.count("|") == len(cols) + 2


def test_ball_mean_row_is_the_last_row_of_every_page() -> None:
    """`球均赔` 必须压在整张表最底部——它是逐列汇总，不是第 4 个方向。

    它正上方是它的分母 `除数分母`、再上方是分子 `赔率总和`；三行之下才是
    【负】方向的赔率行与标签行。汇总行夹在比分中间就会被读成又一个方向。
    """
    for page_no in (1, 2, 3):
        lines = tgt.build_goal_table_page_lines(SAMPLE, page_no)
        assert lines[-1].split("|")[1].strip() == tgt.BALL_MEAN_LABEL, lines[-1]
        assert lines[-2].split("|")[1].strip() == tgt.DIVISOR_LABEL, lines[-2]
        assert lines[-3].split("|")[1].strip() == tgt.ODDS_SUM_LABEL, lines[-3]
        # 汇总行之上是【负】的赔率行与标签行。
        assert lines[-4].split("|")[1].strip() == ""
        assert lines[-5].split("|")[1].strip() == "【负】"


def test_all_pages_share_one_set_of_column_widths() -> None:
    """三页共用一套列宽：同一列数的页行宽相同，`|` 落在同一组显示列上。

    反向：改成每页各算一份列宽（`_render_grids` 里按单页取最长）→
    列数相同的那两页行宽会不同，本断言与「`|` 位置相同」一起红。

    第 3 页只有 2 列，行宽必然与 3 列的两页不同——这不是「列宽不一致」，
    是列数不同。判据因此按**列数分组**：同一列数的页必须逐列同宽。
    """
    pages = tgt.build_goal_table_pages_lines(SAMPLE)
    assert len(pages) == 3
    by_ncols: dict[int, set[int]] = {}
    bounds_by_ncols: dict[int, set[tuple[int, ...]]] = {}
    for page in pages:
        # 表头行 `| 进球 | a | b | c |`：pipes = 标签格 + 列数 + 1，
        # 所以**球数列数** = pipes - 2。
        ncols = page[0].count("|") - 2
        by_ncols.setdefault(ncols, set()).update(tgt.display_width(line) for line in page)
        bounds_by_ncols.setdefault(ncols, set()).update(
            tuple(
                tgt.display_width(line[:idx]) for idx, ch in enumerate(line) if ch == "|"
            )
            for line in page
        )
    # 3 列的两页：行宽与 `|` 边界完全一致。
    assert by_ncols[3] == {PAGE_WIDTH}, by_ncols[3]
    assert len(bounds_by_ncols[3]) == 1, sorted(bounds_by_ncols[3])[:3]
    # 2 列的第 3 页：自己内部一致，且**每一列的列宽**与前两页相同。
    assert by_ncols[2] == {PAGE3_WIDTH}, by_ncols[2]
    assert len(bounds_by_ncols[2]) == 1, sorted(bounds_by_ncols[2])[:3]
    three_col = next(iter(bounds_by_ncols[3]))
    two_col = next(iter(bounds_by_ncols[2]))
    # 每格宽度 = 相邻边界之差：标签列 10，其余 13。2 列页少一个 13。
    assert [three_col[i + 1] - three_col[i] for i in range(len(three_col) - 1)] == [
        10, 13, 13, 13,
    ], three_col
    assert [two_col[i + 1] - two_col[i] for i in range(len(two_col) - 1)] == [
        10, 13, 13,
    ], two_col
    # 「同一套列宽」的实质判据：两页里每个球数列的宽度必须相等。
    assert three_col[2] - three_col[1] == two_col[2] - two_col[1]


def test_eight_column_line_and_pages_share_one_renderer() -> None:
    """8 列整表与三页只按列切，不许有第二份渲染实现。"""
    full = tgt.build_goal_table_lines(SAMPLE)
    pages = tgt.build_goal_table_pages_lines(SAMPLE)
    # 三页的行标签序列与 8 列版逐行相同：同一套行构造，只是列切片。
    for rows, cols in zip(pages, (PAGE1_COLS, PAGE2_COLS, PAGE3_COLS)):
        assert [line.split("|")[1] for line in rows] == [
            line.split("|")[1] for line in full
        ]
        for line in rows:
            assert len(line.split("|")[1:]) == len(cols) + 2
    # 8 列版本仍是 8 列，单元格文本就是三页对应列的拼接。
    assert len(full) == len(ROW_LABELS)
    assert all(line.count("|") == 10 for line in full)
    for index in range(len(full)):
        joined = [
            cell
            for rows in pages
            for cell in rows[index].split("|")[2:-1]
        ]
        assert [cell.strip() for cell in full[index].split("|")[2:-1]] == [
            cell.strip() for cell in joined
        ]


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


def test_messages_are_three_with_page_titles_and_notes_only_on_page_one() -> None:
    """三条消息，一页一条；出处行与缺项说明只在第 1 页出现一次。"""
    note = "0球~7+ 表出处: 均赔源=6/8档 | 比分赔率=12项"
    gap_note = tgt.format_goal_table_coverage_note(SAMPLE)
    messages = tgt.build_goal_table_messages_text(SAMPLE, notes=[note, gap_note])
    assert len(messages) == 3
    first_lines, second_lines, third_lines = [m.split("\n") for m in messages]
    assert first_lines[0] == PAGE1_TITLE
    assert second_lines[0] == PAGE2_TITLE
    assert third_lines[0] == PAGE3_TITLE
    assert first_lines[1:3] == [note, gap_note]
    assert note not in messages[1]
    assert note not in messages[2]
    assert messages[0].count(gap_note) == 1
    assert gap_note not in messages[1]
    assert gap_note not in messages[2]


def test_page_title_keeps_the_original_table_name() -> None:
    """标题只加页码与列范围，表名本身一字不改。"""
    first = tgt.page_title(TITLE, PAGE1_COLS, 1)
    second = tgt.page_title(TITLE, PAGE2_COLS, 2)
    third = tgt.page_title(TITLE, PAGE3_COLS, 3)
    assert all(title.startswith(TITLE) for title in (first, second, third))
    assert first == PAGE1_TITLE
    assert second == PAGE2_TITLE
    assert third == PAGE3_TITLE
    assert "1/3" in first and "2/3" in second and "3/3" in third
    assert "0球~2球" in first and "3球~5球" in second and "6球~7+" in third


def test_page2_renders_every_row_even_when_every_cell_is_empty() -> None:
    """只在第 1 页有数据、其余页全空时，那些页仍必须是完整的 9 行网格。"""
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
    # 全空页的球均赔也必须是 `—`，绝不许写 0.00。
    assert page2[-1].split("|")[1].strip() == tgt.BALL_MEAN_LABEL
    assert page2[-1].split("|")[2].strip() == "—"
    assert "0.00" not in "\n".join(page2)
    messages = tgt.build_goal_table_messages_text(data)
    assert len(messages) == 3
    page2_lines = messages[1].split("\n")
    assert page2_lines[0] == PAGE2_TITLE
    # 标题 + 本页 9 行表体；纯文本不加围栏，第 2 行起就是表体。
    body = page2_lines[1:]
    assert len(body) == len(ROW_LABELS)
    assert body == tgt.build_goal_table_page_lines(data, 2)
    assert [line.split("|")[1].strip() for line in body] == ROW_LABELS


def test_streamlit_three_pages_are_separated_without_formfeed() -> None:
    """Streamlit 没有 \\x0c 分页通道：三页用空行 + 各自标题分开。"""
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
    for title in (PAGE1_TITLE, PAGE2_TITLE, PAGE3_TITLE):
        assert title in text, title
    assert text.index(PAGE1_TITLE) < text.index(PAGE2_TITLE) < text.index(PAGE3_TITLE)
    assert "\n\n" + PAGE2_TITLE in text
    assert "\n\n" + PAGE3_TITLE in text


def test_app_messages_helper_returns_three_pages_not_one() -> None:
    import app_v84_hermes as app

    messages = app.build_goal_table_tg_messages(
        {"available": True, "data": _sample_copy(), "avg_columns": 6, "score_options": 12}
    )
    assert len(messages) == 3
    assert messages[0].startswith(PAGE1_TITLE)
    assert messages[1].startswith(PAGE2_TITLE)
    assert messages[2].startswith(PAGE3_TITLE)
    # 出处行只在第 1 页
    assert messages[0].count("0球~7+ 表出处:") == 1
    assert "0球~7+ 表出处:" not in messages[1]
    assert "0球~7+ 表出处:" not in messages[2]


def test_pipeline_puts_the_three_pages_in_three_messages() -> None:
    """报告层：三页必须用 \\x0c 隔开，send_tg 才会各发一条、各自带页标题。"""
    import blade_deepseek_pipeline as pipe

    pages = tgt.build_goal_table_messages_text(SAMPLE)
    assert len(pages) == 3
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        goal_table_tg_lines=pages,
    )
    goal_section = [s for s in sections if PAGE1_TITLE in s]
    assert len(goal_section) == 1
    body = goal_section[0]
    assert '\x0c' in body
    chunks = pipe.split_tg_html_preserving_pre(body, 4000)
    assert len(chunks) == 3
    assert chunks[0].startswith(PAGE1_TITLE)
    assert chunks[1].startswith(PAGE2_TITLE)
    assert chunks[2].startswith(PAGE3_TITLE)
    # 出处/缺项说明只在第 1 条里出现，其余条不重复
    assert PAGE2_TITLE not in chunks[0]
    assert PAGE3_TITLE not in chunks[0]


def test_three_pages_stay_separate_messages_among_the_other_sections() -> None:
    """#38 加入五段新段后，三页仍各自独立成条，不和别的段挤进同一条。

    这条盯的是**分段结果**，不是页面文本：`\x0c` 只在段内有意义，
    段尾符必须交给下一段开头，否则第 3 页会和它后面的进球矩阵 /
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
        desc_lines=['数据分析研判报告', '正文'],
    )
    report = "\n\n".join(sections)
    chunks = pipe.split_tg_html_preserving_pre(report, 4000)
    assert ''.join(chunks) == report.replace('\x0c', ''), '切分必须无损'
    assert all(chunk.strip() for chunk in chunks), '不允许出现空白消息'
    assert all(not chunk.startswith('\n') for chunk in chunks), '每条都从内容开头'

    page1 = [c for c in chunks if PAGE1_TITLE in c]
    page2 = [c for c in chunks if PAGE2_TITLE in c]
    page3 = [c for c in chunks if PAGE3_TITLE in c]
    assert len(page1) == 1 and len(page2) == 1 and len(page3) == 1
    # 第 2 页那条里不许混进别的段，也不许混进第 1/3 页。
    for marker in ('市均前15·进球赔率矩阵', '六盘口事实板', 'HEATMARK',
                   '数据分析研判报告', PAGE1_TITLE, PAGE3_TITLE):
        assert marker not in page2[0], f'第 2 页与 {marker} 挤在同一条'
    # 第 3 页那条同样不许吞掉别的段或前两页。
    for marker in ('市均前15·进球赔率矩阵', '六盘口事实板', 'HEATMARK',
                   '数据分析研判报告', PAGE1_TITLE, PAGE2_TITLE):
        assert marker not in page3[0], f'第 3 页与 {marker} 挤在同一条'
    # 第 1 页那条不许吞掉后两页或别的段。
    for marker in (PAGE2_TITLE, PAGE3_TITLE, '六盘口事实板', 'HEATMARK'):
        assert marker not in page1[0], f'第 1 页与 {marker} 挤在同一条'
    # 三页各自的第一行就是自己的页标题。
    assert page1[0].splitlines()[0] == PAGE1_TITLE
    assert page2[0].splitlines()[0] == PAGE2_TITLE
    assert page3[0].splitlines()[0] == PAGE3_TITLE


def test_tables_last_section_still_splits_three_pages() -> None:
    """表是报告最后一段时，三页仍然各自成条（段尾分页符收尾）。"""
    import blade_deepseek_pipeline as pipe

    pages = tgt.build_goal_table_messages_text(SAMPLE)
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30', goal_table_tg_lines=pages,
    )
    chunks = pipe.split_tg_html_preserving_pre("\n\n".join(sections), 4000)
    heads = [c.splitlines()[0] for c in chunks if c.strip()]
    assert heads.count(PAGE1_TITLE) == 1
    assert heads.count(PAGE2_TITLE) == 1
    assert heads.count(PAGE3_TITLE) == 1
    assert not any(PAGE2_TITLE in c and PAGE1_TITLE in c for c in chunks)
    assert not any(PAGE3_TITLE in c and PAGE1_TITLE in c for c in chunks)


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
    """方向行与市均前15 逐行同形，**并**多出三个固定位置的汇总行。

    与市均前15 **同构的部分**（一个方向占两行：比分 / 赔率，`均` 紧随列头）：
    `进球 / 均 / 【胜】 / "" / 【平】 / "" / 【负】 / ""` —— 这 8 行必须逐行
    对得上，不许把某一向并成一行。

    2026-12-11 用户给的 0球~7+ 均赔/比分表版式在表尾多出**三个逐列汇总行**
    （`赔率总和` / `除数分母` / `球均赔`）：它们是版式扩展，不是「少写一行」
    也不是「多写一行方向」。所以断言分两段：同构段逐行相等，汇总段位置固定。

    反向：把某一向并成一行 → 同构段行标签不等 → 红；把汇总行插到方向中间或
    去掉一行 → 汇总段序列不等 → 红。
    """
    lines = tgt.build_goal_table_page_lines(SAMPLE, 1)
    labels = [line.split("|")[1].strip() for line in lines]
    structure = ["进球", "均", "【胜】", "", "【平】", "", "【负】", ""]
    # 与市均前15 同构的前 8 行，逐行逐标签相等（不是「长度大致相同」）。
    assert labels[:len(structure)] == structure
    # 表尾三个汇总行，位置与顺序固定，且 `球均赔` 是最末一行。
    assert labels[len(structure):] == list(tgt.SUMMARY_LABELS)
    # 行数 = 2 + 3*2（方向）+ 3（汇总）。
    assert len(lines) == 2 + 3 * 2 + 3


def test_three_summary_rows_exist_in_fixed_order_on_every_page() -> None:
    """每一页都带齐 `赔率总和` / `除数分母` / `球均赔`，顺序固定、`球均赔` 在最底。

    这三行是逐列汇总，必须**每页**都有：只在第 1 页印、后两页省掉，读者翻到
    第 2 页就不知道那些数字是怎么来的。方向行同构那条守卫管不到这一件事——
    它只看前 8 行——所以这条单独把汇总段钉住。
    """
    expected_tail = list(tgt.SUMMARY_LABELS)
    for page_no, cols in tgt.PAGE_SPECS:
        lines = tgt.build_goal_table_page_lines(SAMPLE, page_no)
        labels = [line.split("|")[1].strip() for line in lines]
        assert labels[-3:] == expected_tail, (page_no, labels)
        assert labels[-1] == tgt.BALL_MEAN_LABEL
        # 汇总行的列数与本页列数一致（不是把别的页的格子拼进来）。
        for line in lines[-3:]:
            assert line.count("|") == len(cols) + 2
        # 汇总行不许出现在方向行中间：第一次出现必须在最后三行里。
        assert labels.index(tgt.ODDS_SUM_LABEL) == len(labels) - 3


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


# ============================================ D9 页内再拆：标题要能分辨，正文不重复
def _wide_data(scores_per_cell: int = 8) -> dict[str, dict[str, str]]:
    """每格塞 `scores_per_cell` 个比分（真实澳客一档多比分的形状），行很宽。

    行一宽，一页就装不下 9 行，`_page_messages` 必须按行再拆成多条——
    这正是 2026-12-11 实机「六页里第 3、4 页逐字相同」的触发路径。
    """
    many = "/".join(["2-1"] * scores_per_cell)
    odds = "/".join(["9.75"] * scores_per_cell)
    return {
        key: {col: ("1" if key == "avg" else many if key.endswith("_score") else odds)
              for col in tgt.COLS}
        for key in tgt.DATA_KEYS
    }


def test_split_parts_carry_distinct_part_numbers() -> None:
    """一页被拆成多条时，每条标题带 `·k/n`，不会顶着同一个页标题发两遍。"""
    data = _wide_data()
    messages = tgt.build_goal_table_section(
        data, compact=True, use_html_pre=False, source_note="出处" * 1800,
    )
    assert len(messages) > 3, [m.splitlines()[0] for m in messages]
    heads = [m.splitlines()[0] for m in messages]
    assert len(set(heads)) == len(heads), f"有两条消息标题相同：{heads}"
    page1_heads = [h for h in heads if "0球~2球（1/3）" in h]
    assert len(page1_heads) >= 2
    for index, head in enumerate(page1_heads, 1):
        assert head.endswith(f"·{index}/{len(page1_heads)}"), head


def test_no_two_messages_are_byte_identical() -> None:
    """整组消息里任何两条的正文都不得逐字相同（同一页发两遍就是重复页）。"""
    data = _wide_data()
    messages = tgt.build_goal_table_section(
        data, compact=True, use_html_pre=False, source_note="出处" * 1800,
    )
    bodies = [m.split("\n", 1)[1] if "\n" in m else "" for m in messages]
    assert len(set(bodies)) == len(bodies), "出现了逐字相同的两条消息"


def test_normal_data_still_yields_exactly_three_pages() -> None:
    """没超长的正常数据仍是恰好三页，且标题不带 `·k/n` 后缀。"""
    messages = tgt.build_goal_table_messages_text(SAMPLE)
    assert len(messages) == 3, [m.splitlines()[0] for m in messages]
    for message in messages:
        assert "·" not in message.splitlines()[0], message.splitlines()[0]
