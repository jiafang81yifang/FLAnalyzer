"""0球~7+ 均赔/比分表：分列聚合、两种渲染同源、以及分母口径的守卫。

用户 2026-12-11 给了一份「0球~7+ 均赔/比分表」实现，要求并入系统并把与之矛盾
的逻辑模块删掉。协调端已裁定的口径（与已发布表值一致，只有这一套）：

  * `球均赔` 分母 = 该列**所有有赔率的比分**各自主客进球之和的总和；
  * 缺失 / `—` 的格子既不进分子也不进分母；
  * 「其它」三项每项按 7 球计（`OTHER_GOALS`）；
  * `0球` 列除数固定 `ZERO_BALL_DIVISOR = 3`。

**不采用**「除数为列序号、0 档按 1 防除零」那套：它改变每一列的数值，并与已
发布的表值（2.91 / 9.83 / 10.24 与 3.42 / 6.27）矛盾。本文件的回归断言就是
这五个数；任何改动让它们算不出来都必须是红。

文件分四段：
  1. 回归：docstring 已发布表的第 1 页（2.91 / 9.83 / 10.24）与 2026-12-06
     已发布第 3 页（3.42 / 6.27）逐格复现，并给出分母反推；
  2. 新结构：`GoalBucketScoreOdds` / `infer_bucket` / `build_goals_0_to_7plus_table`
     / Markdown 渲染的字段与判据；
  3. 两种渲染同源：等宽表与 Markdown 表逐行同值（一边有 `除数分母` 另一边没有
     就是两张表），且分页后跨页不丢不重、`|` 不跳列；
  4. 守卫：0 球列 ÷1、其它当 0/1 球、缺赔当 0 累加，三种回退各自必须有牙。
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tg_goal_table as tgt

#: 已发布表（`tg_goal_table.py` 顶部 docstring）第 1 页的 `球均赔` 行。
PUBLISHED_PAGE1_BALL_MEAN = ["2.91", "9.83", "10.24"]
#: 2026-12-06 已发布第 3 页的 `球均赔` 行（`internal/2026-12-06-goal-table-3pages.md` §1）。
PUBLISHED_PAGE3_BALL_MEAN = ["3.42", "6.27"]


def _blank() -> dict[str, dict[str, str]]:
    return {key: {col: "-" for col in tgt.COLS} for key in tgt.DATA_KEYS}


def _published_page1() -> dict[str, dict[str, str]]:
    """反推出 docstring 里 2.91 / 9.83 / 10.24 的那组赔率。

    分母由已发布值反推：0球 固定 3；1球 必须 19.66/2=9.83；2球 必须
    61.44/6=10.24。分子的三个加数在下面逐项标注，全部是有价的真实比分格。
    """
    data = _blank()
    data["draw_score"]["0球"] = "0-0"
    data["draw_odds"]["0球"] = "8.74"      # 8.74 ÷ 3 = 2.9133 → 2.91
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "7.68"       # 7.68 + 11.98 = 19.66 ÷ 2 = 9.83
    data["lose_score"]["1球"] = "0-1"
    data["lose_odds"]["1球"] = "11.98"
    data["win_score"]["2球"] = "2-0"
    data["win_odds"]["2球"] = "18.30"      # 18.30 + 15.84 + 27.30 = 61.44 ÷ 6 = 10.24
    data["draw_score"]["2球"] = "1-1"
    data["draw_odds"]["2球"] = "15.84"
    data["lose_score"]["2球"] = "0-2"
    data["lose_odds"]["2球"] = "27.30"
    return data


def _published_page3() -> dict[str, dict[str, str]]:
    """2026-12-06 已发布第 3 页：6球 61.53÷18=3.42、7+ 175.66÷28=6.27。"""
    data = _blank()
    data["win_score"]["6球"] = "4-2"
    data["win_odds"]["6球"] = "13.00"
    data["draw_score"]["6球"] = "3-3"
    data["draw_odds"]["6球"] = "21.58"
    data["lose_score"]["6球"] = "2-4"
    data["lose_odds"]["6球"] = "26.95"
    data["win_score"]["7+"] = "5-2 胜其它"
    data["win_odds"]["7+"] = "15.00 47.10"
    data["draw_score"]["7+"] = "平其它"
    data["draw_odds"]["7+"] = "72.49"
    data["lose_score"]["7+"] = "负其它"
    data["lose_odds"]["7+"] = "41.07"
    return data


def _ball_row(lines: list[str]) -> list[str]:
    row = lines[-1]
    assert row.split("|")[1].strip() == tgt.BALL_MEAN_LABEL, row
    return [cell.strip() for cell in row.split("|")[2:-1]]


def _row_named(lines: list[str], label: str) -> list[str]:
    for line in lines:
        if line.split("|")[1].strip() == label:
            return [cell.strip() for cell in line.split("|")[2:-1]]
    raise AssertionError(f"表里没有 {label!r} 行: {lines}")


# ================================================== 1. 已发布表值的回归
def test_published_page1_ball_mean_row_reproduces_2_91_9_83_10_24() -> None:
    """docstring 里已发布的 `球均赔` 行必须仍能算出来（2.91 / 9.83 / 10.24）。"""
    data = _published_page1()
    assert _ball_row(tgt.build_goal_table_lines(data))[:3] == PUBLISHED_PAGE1_BALL_MEAN
    assert _ball_row(tgt.build_goal_table_page_lines(data, 1)) == PUBLISHED_PAGE1_BALL_MEAN


def test_published_page1_denominators_are_three_two_six() -> None:
    """三个已发布值的分母反推：3（0球固定）、2（1球两项各 1 球）、6（2球三项各 2 球）。"""
    data = _published_page1()
    assert tgt.column_ball_mean_parts(data, "0球") == pytest.approx((8.74, 3))
    assert tgt.column_ball_mean_parts(data, "1球") == pytest.approx((19.66, 2))
    assert tgt.column_ball_mean_parts(data, "2球") == pytest.approx((61.44, 6))
    # 逐列算例（未舍入原值参与比较，舍入只在渲染时做）。
    assert tgt.column_ball_mean(data, "0球") == pytest.approx(8.74 / 3)
    assert tgt.column_ball_mean(data, "1球") == pytest.approx(19.66 / 2)
    assert tgt.column_ball_mean(data, "2球") == pytest.approx(61.44 / 6)


def test_published_page3_ball_mean_row_reproduces_3_42_and_6_27() -> None:
    """2026-12-06 已发布第 3 页：6球 3.42、7+ 6.27（含 5-2 与三个「其它」）。"""
    data = _published_page3()
    assert _ball_row(tgt.build_goal_table_page_lines(data, 3)) == PUBLISHED_PAGE3_BALL_MEAN
    assert tgt.column_ball_mean_parts(data, "6球") == pytest.approx((61.53, 18))
    assert tgt.column_ball_mean_parts(data, "7+") == pytest.approx((175.66, 28))


def test_rejected_column_index_divisor_would_contradict_published_values() -> None:
    """被否决的「除数为列序号、0 档按 1」在同一数据上给出 8.74 / 10.26 / 25.09。

    这条把否决理由写成断言：那套口径**算不出**已发布的 2.91 / 3.42 / 6.27。
    将来谁把 `column_goals` 改回按列号除，它会在同一处变红。
    """
    page1 = _published_page1()
    page3 = _published_page3()
    assert page1["draw_odds"]["0球"] == "8.74"
    assert 8.74 / 1 != pytest.approx(2.91)          # 0 档按 1 → 8.74，不是 2.91
    assert 61.53 / 6 != pytest.approx(3.42)         # 6球按列号 6 → 10.26
    assert 175.66 / 7 != pytest.approx(6.27)        # 7+ 按 7 → 25.09
    assert tgt.column_ball_mean(page3, "6球") == pytest.approx(3.42, abs=0.005)
    assert tgt.column_ball_mean(page3, "7+") == pytest.approx(6.27, abs=0.005)


# ================================================== 2. 新结构
def test_infer_bucket_maps_zero_to_six_then_seven_plus() -> None:
    """`infer_bucket`：0..6 → "0".."6"，>=7 → "7+"，负数是错误。"""
    assert [tgt.infer_bucket(n) for n in range(7)] == ["0", "1", "2", "3", "4", "5", "6"]
    assert tgt.infer_bucket(7) == "7+"
    assert tgt.infer_bucket(11) == "7+"
    with pytest.raises(ValueError):
        tgt.infer_bucket(-1)


def test_goal_bucket_score_odds_validity_requires_finite_odds_above_one() -> None:
    """`is_valid`：赔率有限且 > 1.0、进球数非负。1.00 是「没报价」，不算有效。"""
    good = tgt.GoalBucketScoreOdds("1-0", "胜", 1, 7.65, "1")
    assert good.is_valid is True
    assert tgt.GoalBucketScoreOdds("1-0", "胜", 1, 1.0, "1").is_valid is False
    assert tgt.GoalBucketScoreOdds("1-0", "胜", 1, 0.5, "1").is_valid is False
    assert tgt.GoalBucketScoreOdds("1-0", "胜", 1, math.inf, "1").is_valid is False
    assert tgt.GoalBucketScoreOdds("1-0", "胜", 1, math.nan, "1").is_valid is False
    assert tgt.GoalBucketScoreOdds("1-0", "胜", -1, 7.65, "1").is_valid is False


def test_side_is_derived_from_the_pipeline_not_a_second_lookup_table() -> None:
    """`side` 走 `blade_deepseek_pipeline._score_wdl`；显式传入与它不符就报错。

    反向：本模块自建一张「比分 → 方向」的写死表 → 与管线判定分叉时这里不报错。
    """
    import blade_deepseek_pipeline as pipe

    for score in ("1-0", "0-1", "1-1", "胜其它", "平其他", "负其它"):
        item = tgt.goal_bucket_score_odds(score, 9.9)
        assert item.side == pipe._score_wdl(score), score
    # 显式传入但方向错了：必须报错，不许静默采信。
    with pytest.raises(tgt.GoalTableDataError):
        tgt.goal_bucket_score_odds("1-0", 9.9, side="负")
    # 显式传入且正确：接受。
    assert tgt.goal_bucket_score_odds("1-0", 9.9, side="胜").side == "胜"


def test_other_scores_are_bucketed_into_seven_plus_by_their_own_goals() -> None:
    """三个「其它」由 `score_goals` 判成 7 球 → 只能落在 `7+` 分列。"""
    for score in ("胜其它", "平其它", "负其它", "胜其他", "负其他"):
        item = tgt.goal_bucket_score_odds(score, 40.0)
        assert item.total_goals == tgt.OTHER_GOALS == 7, score
        assert item.bucket == "7+", score


def test_declared_bucket_that_contradicts_the_score_is_rejected() -> None:
    """声明成 `0` 或 `1` 的「其它」项会被拦下（列归属不能靠调用方自觉）。"""
    lying = tgt.GoalBucketScoreOdds("胜其它", "胜", 1, 40.0, "1")
    with pytest.raises(tgt.GoalTableDataError):
        tgt.build_goals_0_to_7plus_table([lying])
    zeroed = tgt.GoalBucketScoreOdds("胜其它", "胜", 0, 40.0, "0")
    with pytest.raises(tgt.GoalTableDataError):
        tgt.build_goals_0_to_7plus_table([zeroed])


def test_bucket_table_reports_sum_divisor_and_mean_for_every_bucket() -> None:
    """`build_goals_0_to_7plus_table` 八列齐全，三向文本与三段汇总同源。"""
    items = [
        tgt.goal_bucket_score_odds("0-0", 8.74),
        tgt.goal_bucket_score_odds("1-0", 7.68),
        tgt.goal_bucket_score_odds("0-1", 11.98),
        tgt.goal_bucket_score_odds("2-0", 18.30),
        tgt.goal_bucket_score_odds("1-1", 15.84),
        tgt.goal_bucket_score_odds("0-2", 27.30),
    ]
    table = tgt.build_goals_0_to_7plus_table(items)
    assert list(table) == list(tgt.BUCKETS)
    assert table["0"]["win_text"] == "—"
    assert table["0"]["draw_text"] == "0-0 (8.74)"
    assert table["1"]["win_text"] == "1-0 (7.68)"
    assert table["2"]["loss_text"] == "0-2 (27.30)"
    assert table["0"]["odds_sum"] == pytest.approx(8.74)
    assert table["0"]["divisor"] == 3
    assert table["2"]["divisor"] == 6
    assert table["2"]["ball_mean"] == pytest.approx(61.44 / 6)
    # 空列：三个汇总值都是 None（渲染 `—`），不是 0 / 0.00。
    for empty in ("3", "4", "5", "6", "7+"):
        assert table[empty]["odds_sum"] is None, empty
        assert table[empty]["divisor"] is None, empty
        assert table[empty]["ball_mean"] is None, empty
        assert table[empty]["win_text"] == "—"
        assert table[empty]["count"] == 0


def test_bucket_table_is_the_same_numbers_as_the_wide_table() -> None:
    """同一批项：分列聚合的汇总与等宽表的三个汇总行逐格相等。"""
    items = [
        tgt.goal_bucket_score_odds("0-0", 8.74),
        tgt.goal_bucket_score_odds("1-0", 7.68),
        tgt.goal_bucket_score_odds("0-1", 11.98),
        tgt.goal_bucket_score_odds("2-0", 18.30),
        tgt.goal_bucket_score_odds("1-1", 15.84),
        tgt.goal_bucket_score_odds("0-2", 27.30),
    ]
    table = tgt.build_goals_0_to_7plus_table(items)
    data = tgt.goal_table_data_from_items(items)
    lines = tgt.build_goal_table_lines(data)
    sums = _row_named(lines, tgt.ODDS_SUM_LABEL)
    divisors = _row_named(lines, tgt.DIVISOR_LABEL)
    means = _row_named(lines, tgt.BALL_MEAN_LABEL)
    for index, bucket in enumerate(tgt.BUCKETS):
        expected = table[bucket]
        if expected["odds_sum"] is None:
            assert sums[index] == divisors[index] == means[index] == "—", bucket
            continue
        assert sums[index] == f"{expected['odds_sum']:.2f}", bucket
        assert divisors[index] == str(expected["divisor"]), bucket
        assert means[index] == f"{expected['ball_mean']:.2f}", bucket


def test_markdown_header_and_row_labels_match_the_given_spec() -> None:
    """表头 `指标 / 方向` + 列名；六行标签逐字照用户给的写法。"""
    items = [tgt.goal_bucket_score_odds("0-0", 8.07)]
    table = tgt.build_goals_0_to_7plus_table(items)
    markdown = tgt.render_goals_table_markdown(table, ["0", "1", "7+"])
    header = markdown.splitlines()[0]
    assert [c.strip() for c in header.split("|")[1:-1]] == [
        "指标 / 方向", "0球", "1球", "7+球(按7计)",
    ]
    labels = [line.split("|")[1].strip() for line in markdown.splitlines()[2:]]
    assert labels == [
        "【胜】比分(赔率)", "【平】比分(赔率)", "【负】比分(赔率)",
        "赔率总和", "除数分母", "球均赔",
    ]


def test_markdown_and_wide_table_carry_the_same_three_summary_rows() -> None:
    """Markdown 表与等宽表**逐行同源**：一边有 `除数分母` 另一边也必须有。"""
    items = [
        tgt.goal_bucket_score_odds("0-0", 8.74),
        tgt.goal_bucket_score_odds("1-0", 7.68),
        tgt.goal_bucket_score_odds("2-0", 18.30),
        tgt.goal_bucket_score_odds("2-1", 9.12),
        tgt.goal_bucket_score_odds("胜其它", 47.10),
    ]
    table = tgt.build_goals_0_to_7plus_table(items)
    data = tgt.goal_table_data_from_items(items)
    for bucket_slice, page_no in ((["0", "1", "2"], 1), (["3", "4", "5"], 2), (["6", "7+"], 3)):
        markdown = tgt.render_goals_table_markdown(table, bucket_slice).splitlines()
        page = tgt.build_goal_table_page_lines(data, page_no)
        for label, md_label in (
            (tgt.ODDS_SUM_LABEL, tgt.ODDS_SUM_LABEL),
            (tgt.DIVISOR_LABEL, tgt.DIVISOR_LABEL),
            (tgt.BALL_MEAN_LABEL, tgt.BALL_MEAN_LABEL),
        ):
            assert _row_named(page, label) == _row_named(markdown, md_label), (page_no, label)


def test_markdown_is_aligned_and_has_no_latin_letters() -> None:
    """Markdown 表逐行同宽（分隔行按同一组列宽补 `-`），且表内零拉丁字母。"""
    items = [
        tgt.goal_bucket_score_odds("0-0", 8.74),
        tgt.goal_bucket_score_odds("2-1", 9.12),
        tgt.goal_bucket_score_odds("3-0", 22.02),
        tgt.goal_bucket_score_odds("胜其它", 47.10),
    ]
    table = tgt.build_goals_0_to_7plus_table(items)
    lines = tgt.render_goals_table_markdown(table, list(tgt.BUCKETS)).splitlines()
    # 数据行逐行同宽：`|` 落在同一组显示列上（含表头）。
    data_lines = [lines[0], *lines[2:]]
    assert {tgt.display_width(line) for line in data_lines} == {
        tgt.display_width(data_lines[0])
    }
    # 分隔行的每个格子宽度与数据行逐列相等。
    separator = lines[1]
    assert [tgt.display_width(seg) for seg in separator.split("|")[1:-1]] == [
        tgt.display_width(seg) for seg in data_lines[0].split("|")[1:-1]
    ]
    for line in lines:
        body = line.replace("|", "").replace(" ", "")
        assert re.search(r"[A-Za-z]", body) is None, line


def test_rendered_values_keep_two_decimals_and_integer_divisors() -> None:
    """数值只保留 2 位小数（`赔率总和`/`球均赔`），`除数分母` 是整数不写 `3.00`。"""
    items = [tgt.goal_bucket_score_odds("0-0", 8.7449)]
    table = tgt.build_goals_0_to_7plus_table(items)
    lines = tgt.render_goals_table_markdown(table, ["0"]).splitlines()
    assert _row_named(lines, tgt.ODDS_SUM_LABEL) == ["8.74"]
    assert _row_named(lines, tgt.DIVISOR_LABEL) == ["3"]
    assert _row_named(lines, tgt.BALL_MEAN_LABEL) == ["2.91"]
    assert "3.00" not in "\n".join(lines)


def test_rendering_rounds_but_comparison_uses_raw_values() -> None:
    """舍入只在渲染：两笔相差 0.001 的赔率在表里同值是 7.65，但聚合值仍不相等。"""
    low = tgt.build_goals_0_to_7plus_table([tgt.goal_bucket_score_odds("1-0", 7.652)])
    high = tgt.build_goals_0_to_7plus_table([tgt.goal_bucket_score_odds("1-0", 7.653)])
    assert low["1"]["odds_sum"] != high["1"]["odds_sum"]
    assert f"{low['1']['odds_sum']:.2f}" == f"{high['1']['odds_sum']:.2f}" == "7.65"
    assert low["1"]["ball_mean"] != high["1"]["ball_mean"]


def test_empty_column_never_renders_zero_point_zero_zero() -> None:
    """整列无有效赔率：三格都是 `—`，整段零个 `0.00`。"""
    table = tgt.build_goals_0_to_7plus_table([])
    rendered = tgt.render_goals_table_markdown(table, list(tgt.BUCKETS))
    assert "0.00" not in rendered
    assert _row_named(rendered.splitlines(), tgt.BALL_MEAN_LABEL) == ["—"] * len(tgt.COLS)


# ================================================== 3. 两种渲染 / 分页不变量
def test_wide_table_pages_lose_and_duplicate_nothing() -> None:
    """分页后：每页带表头、跨页列分隔符同列、跨页行集合等于原表行集合。"""
    items = [
        tgt.goal_bucket_score_odds("0-0", 8.74),
        tgt.goal_bucket_score_odds("1-0", 7.68),
        tgt.goal_bucket_score_odds("2-1", 9.12),
        tgt.goal_bucket_score_odds("3-0", 22.02),
        tgt.goal_bucket_score_odds("4-2", 33.36),
        tgt.goal_bucket_score_odds("5-2", 15.00),
        tgt.goal_bucket_score_odds("胜其它", 47.10),
    ]
    data = tgt.goal_table_data_from_items(items)
    pages = tgt.build_goal_table_pages_lines(data)
    assert len(pages) == tgt.PAGE_TOTAL
    # 每页每行显示宽度一致。
    for page in pages:
        assert len({tgt.display_width(line) for line in page}) == 1
    # 每页都带表头，且列名就是本页那几列。
    flat: list[str] = []
    for (_no, cols), page in zip(tgt.PAGE_SPECS, pages):
        assert [c.strip() for c in page[0].split("|")[1:-1]] == ["进球", *cols]
        flat.extend(c.strip() for c in page[0].split("|")[2:-1])
    # 跨页不丢不重：拍平后恰好是 8 列。
    assert flat == tgt.COLS
    # 跨页列分隔符位置一致（列数相同的两页逐列同宽）。
    widths = [
        [tgt.display_width(seg) for seg in page[0].split("|")[1:-1]] for page in pages
    ]
    assert widths[0] == widths[1]
    assert widths[2] == widths[0][:1] + widths[0][1:3]
    # 行集合：每页的行标签序列相同（同一套行构造，只是列切片）。
    label_sets = {tuple(line.split("|")[1].strip() for line in page) for page in pages}
    assert len(label_sets) == 1, label_sets
    # 与原 8 列整表逐列拼接后完全相等（不丢不重）。
    full = tgt.build_goal_table_lines(data)
    for index in range(len(full)):
        joined = [cell for page in pages for cell in page[index].split("|")[2:-1]]
        assert [c.strip() for c in full[index].split("|")[2:-1]] == [c.strip() for c in joined]


def test_page1_wide_table_reproduces_the_published_numbers() -> None:
    """三页版式下第 1 页的 `球均赔` 仍是已发布的 2.91 / 9.83 / 10.24。"""
    data = _published_page1()
    assert _row_named(tgt.build_goal_table_page_lines(data, 1), tgt.BALL_MEAN_LABEL) == (
        PUBLISHED_PAGE1_BALL_MEAN
    )
    assert _row_named(tgt.build_goal_table_page_lines(data, 1), tgt.DIVISOR_LABEL) == [
        "3", "2", "6",
    ]


# ================================================== 4. 守卫（回退必须变红）
def test_guard_zero_ball_column_is_not_divided_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """0 球列改成 ÷1 → 已发布值 2.91 变 8.74，本守卫红。

    这不是「大概会变」：断言换成被否决口径的确切结果，所以实现若被改回
    ÷1，第一个断言仍绿（它就是 ÷1 的值）、第二个断言立刻红——红线落在
    「已发布值算不出来」这句上。
    """
    data = _published_page1()
    assert _ball_row(tgt.build_goal_table_lines(data))[0] == "2.91"
    monkeypatch.setattr(tgt, "ZERO_BALL_DIVISOR", 1)
    assert _ball_row(tgt.build_goal_table_lines(data))[0] == "8.74"
    assert _ball_row(tgt.build_goal_table_lines(data))[0] != "2.91"


def test_guard_other_scores_are_not_counted_as_zero_or_one_goal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """「其它」被当成 0 球或 1 球 → 7+ 分母从 28 掉到 7/10，6.27 复现不了。

    两种回退各断言一次：0 球（只剩 5-2 的 7 球）、1 球（7 + 1+1+1 = 10）。
    分母一旦不是 28，`175.66 ÷ 分母` 就不再是已发布的 6.27。
    """
    data = _published_page3()
    assert tgt.column_ball_mean_parts(data, "7+")[1] == 28
    monkeypatch.setattr(tgt, "OTHER_GOALS", 0)
    assert tgt.column_ball_mean_parts(data, "7+")[1] == 7
    monkeypatch.setattr(tgt, "OTHER_GOALS", 1)
    assert tgt.column_ball_mean_parts(data, "7+")[1] == 10
    monkeypatch.setattr(tgt, "OTHER_GOALS", 7)
    assert tgt.column_ball_mean_parts(data, "7+")[1] == 28
    assert tgt.column_ball_mean(data, "7+") == pytest.approx(175.66 / 28)


def test_guard_missing_odds_are_not_summed_as_zero() -> None:
    """缺赔的格子既不加分子也不加分母：2球 只有两项有价 → (23.00, 4)，不是 6。

    反向：把缺赔当 0 累加进分母 → 分母变 6、商变 3.83，本断言红。
    """
    data = _blank()
    data["win_score"]["2球"] = "2-0"
    data["win_odds"]["2球"] = "11.00"
    data["draw_score"]["2球"] = "1-1"
    data["draw_odds"]["2球"] = "-"          # 有比分、没赔率
    data["lose_score"]["2球"] = "0-2"
    data["lose_odds"]["2球"] = "12.00"
    assert tgt.column_ball_mean_parts(data, "2球") == pytest.approx((23.00, 4))
    assert tgt.column_ball_mean(data, "2球") == pytest.approx(23.00 / 4)
    # 若把缺赔当 0 累加，分母会是 6（2+2+2），商 3.83 —— 与 5.75 不同。
    assert abs(tgt.column_ball_mean(data, "2球") - 23.00 / 6) > 1.0


def test_guard_one_odds_value_is_not_a_valid_quote() -> None:
    """赔率 1.00 是「没报价」：不进分子，也不进分母。"""
    data = _blank()
    data["win_score"]["1球"] = "1-0"
    data["win_odds"]["1球"] = "1.00"
    assert tgt.column_ball_mean_parts(data, "1球") == pytest.approx((0.0, 0))
    assert tgt.column_ball_mean(data, "1球") is None
    assert _ball_row(tgt.build_goal_table_lines(data))[1] == "—"
