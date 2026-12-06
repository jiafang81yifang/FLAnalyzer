"""0球~7+ 均赔/比分表：Telegram 与 Streamlit 共用的纯 Python 渲染器。

版式与 `市均前15·进球赔率矩阵` **完全同构**（用户 2026-11-28 要求：
「必须按照市均前15·进球赔率矩阵进行排版，删除旧有的格式及代码」）：

    第1页 0-2球
    |  进球   |    0球     |    1球     |    2球     |
    |   均    |   18.05    |   13.70    |   13.66    |
    | 【胜】  |     —      |    1-0     |    2-0     |
    |         |            |   14.55    |   18.30    |
    ...
    | 球均赔  |    2.91    |    9.83    |   10.24    |

  * 行结构 = `进球` 行头 + `均` 行 + `【胜】/【平】/【负】` 各占**两行**
    （上一行比分、下一行赔率）+ 表尾一行 `球均赔`。旧的「胜 / 胜赔 / 平 /
    平赔 / 负 / 负赔」六行独立标签已删——同一个方向在同一张表里印两遍标签
    是把列当行用。`球均赔` 必须压在整张表**最底部**，它是逐列汇总行，夹在
    比分中间会被当成又一个方向。
  * 列结构 = 每页 3/3/2 列（第1页 0/1/2球，第2页 3/4/5球，第3页 6球/7+），
    表头行是列名（`build_grid_lines(None, grid, ...)`
    与市均前15 同一用法：列名由 grid 首行自己带）。
  * 空格标记 = `—`（U+2014），**上半行写、下半行留空**，与市均前15 一致。
  * 列宽 = 三页**共用一套**（按三页全部格子里最长者算），翻页时 `|` 不跳。
  * 对齐 = 一律走 ``build_grid_lines(..., aligns=..., min_widths=...)``，
    本模块不自己补空格。

契约（签名与返回类型不得改动）：
    COLS、``_fmt_num(val, compact=False)``、
    ``build_telegram_goal_table(data, compact=False, use_html_pre=True)``
    data 的 7 个键固定为 avg / win_score / win_odds / draw_score / draw_odds /
    lose_score / lose_odds，每键 8 列 0球..7+。

保留的既有取舍（逐条对应 tests/test_tg_goal_table.py）：

    D2 compact 只压到 **2 位小数并去掉尾随 0**，不再降到 1 位：22.02/22.39/21.85
       在 compact 下仍是 "22.02"/"22.39"/"21.85"，可逐值比较大小。
    D3 7 个键缺任一个 -> 抛 ``GoalTableDataError``（ValueError 子类），不再静默整
       行变 "-"。单个单元格是 "-"/""/None 仍渲染 "-"，那是「无该比分」。
    D4 Telegram 单条 4096 字符上限：``build_telegram_goal_table`` 保持单条字符串，
       超限抛 ``GoalTableTooLongError``。对外发送改用
       ``build_telegram_goal_table_messages``：**固定三页**（0/1/2 球、3/4/5 球、
       6球/7+），一页一条、每页各自重挂页标题与表头，页内仍超长才按行再拆，
       单行永不劈开。
    D5 本模块不发送任何东西：没有 token 参数、没有 HTTP 客户端导入、没有
       ``send_telegram_html``。发送由调用方现有通道（``_tg_post``/``send_tg``）负责。
    D6 单元格里的 ``|``（半角）与 ``｜``（全角）渲染前换成 ``/``，换行/制表符换成
       空格，所以单元格内容再脏也不会把表格劈成额外的列。

显示宽度**全仓只有一份实现**：``blade_deepseek_pipeline._display_width``。
本模块以前自带 ``display_width``/``_pad_right``，两份实现在「组合符算 0 列」
这类边界上会漂，所以现在直接复用那一份（见 ``display_width`` 的转发定义）。

数据来源（接线见 app_v84_hermes.goal_table_payload）：
    均    = 总进球市场 0球~7+ 的均赔（``tg_avg_odds`` 的 avg_0..avg_7plus）。
    胜/平/负       = 该方向、该总进球档位的真实比分（按赔率升序，空格分隔）。
    （比分对的赔率在下方第二行，与比分按位置一一对应。）
    竞彩「胜其它/平其它/负其它」不是具体比分，但它们是该方向 7 球以上的真实投注
    选项，按本项目既有口径（app 内「其它」按 7 球计）归入 7+ 列。
    某一档没有数据就留 `—`，并由 ``format_goal_table_coverage_note`` 在报告里点名
    缺哪些列——缺数据必须显式可见，绝不能当成功。
"""
from __future__ import annotations

import html
import math
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from blade_deepseek_pipeline import (
    GRID_EMPTY,
    _display_width,
    build_grid_lines,
)

COLS = ["0球", "1球", "2球", "3球", "4球", "5球", "6球", "7+"]

# 固定三页，切分点与 score_matrices.GOAL_MATRIX_PAGE_SPECS 一致：
# 第 1 页 0/1/2 球，第 2 页 3/4/5 球，第 3 页 6 球/7+。8 列拆成 3/3/2。
# **不按长度自动决定**——列多到一页放不下时在手机上必然横向溢出，三页是版式
# 契约，不是长度启发式。顺序必须严格 0球→7+ 升序，不许跳列或重排。
PAGE_SPECS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, ("0球", "1球", "2球")),
    (2, ("3球", "4球", "5球")),
    (3, ("6球", "7+")),
)
PAGE_TOTAL = len(PAGE_SPECS)

DEFAULT_TITLE = "⚽【0球~7+ 均赔/比分表】"

DATA_KEYS = (
    "avg",
    "win_score",
    "win_odds",
    "draw_score",
    "draw_odds",
    "lose_score",
    "lose_odds",
)

# (方向, 比分数据键, 赔率数据键)。三个方向各占表里**两行**：
# 上一行是比分、下一行是与之按位置对应的赔率。旧的「胜/胜赔/平/平赔/负/负赔」
# 六行独立标签已删——方向名只在行标签 `【胜】` 上出现一次。
DIRECTIONS: tuple[tuple[str, str, str], ...] = (
    ("胜", "win_score", "win_odds"),
    ("平", "draw_score", "draw_odds"),
    ("负", "lose_score", "lose_odds"),
)

# 报告里点名的 4 个主行；赔率行与对应的比分行同缺同有。
PRIMARY_ROWS: tuple[tuple[str, str, str], ...] = (
    ("均", "avg", ""),
    ("胜", "win_score", "win_odds"),
    ("平", "draw_score", "draw_odds"),
    ("负", "lose_score", "lose_odds"),
)

TELEGRAM_TEXT_LIMIT = 4096
_MISSING_TOKENS = frozenset({"", "-", "—", "--", "None", "none", "nan", "NaN"})


class GoalTableDataError(ValueError):
    """data 结构不完整（7 个键缺项）——必须显式报错，不能整行吞成 "-"。"""


class GoalTableTooLongError(ValueError):
    """单条消息超过 Telegram 4096 上限，且无法再按行切分。"""


# ---------------------------------------------------------------- 显示列宽 (D1)
def display_width(text: Any) -> int:
    """显示列宽：**转发** `blade_deepseek_pipeline._display_width`。

    全仓只留一份实现。本模块以前自带一份（`unicodedata.east_asian_width` 为
    W/F 记 2 列、组合符记 0 列），与 pipeline 那一份在组合符上口径不同；
    两份宽度函数并存，任何一次口径微调都会让「表是等宽的」这句话取决于
    读者用的是哪一份。这个函数名保留是为了既有调用点（含测试）不用改，
    但它不再有第二份逻辑。
    """
    return _display_width(text)


# ---------------------------------------------------------------- 单元格 (D2/D6)
def _fmt_num(val: Any, compact: bool = False) -> str:
    """格式化单个赔率或均赔数值。

    compact=True 只裁到 **2 位小数并去掉尾随 0**（8.70 -> 8.7，22.02 -> 22.02），
    不再把 >=10 的赔率压成 1 位小数——赔率要拿来比大小，22.02/22.39/21.85 必须
    保持可区分。字符串里的空格分隔多值（"9.12 22.02"）逐个 token 处理。
    """
    if val is None or isinstance(val, bool):
        return "-" if val is None else str(val)
    if isinstance(val, (int, float)):
        number = float(val)
        if not math.isfinite(number):
            return "-"
        text = f"{number:.2f}"
        if compact:
            text = text.rstrip("0").rstrip(".") if "." in text else text
        return text or "0"
    text = str(val).strip()
    if text in _MISSING_TOKENS:
        return "-"
    if not compact:
        return text
    trimmed: list[str] = []
    for token in text.split():
        try:
            number = float(token)
        except ValueError:
            trimmed.append(token)
            continue
        if not math.isfinite(number):
            trimmed.append(token)
            continue
        piece = f"{number:.2f}"
        trimmed.append(piece.rstrip("0").rstrip(".") if "." in piece else piece)
    return " ".join(trimmed) or "-"


def clean_cell_text(text: Any) -> str:
    """把单元格内容压成不会破坏表格结构的一行（D6）。"""
    out = str(text if text is not None else "")
    out = out.replace("|", "/").replace("｜", "/")
    return re.sub(r"[\r\n\t]+", " ", out).strip()


# ------------------------------------------------------------------ 结构校验 (D3)
def validate_goal_table_data(data: Any) -> dict[str, Mapping[Any, Any]]:
    """校验 7 个键齐全并返回浅拷贝；缺项或整行为 None 都抛 GoalTableDataError。

    值为 None 等于「这一行悄悄全变 -」，正是要被拦下的情况。真要表达「这一档
    没有数据」请传 ``{}``，缺口会由 ``format_goal_table_coverage_note`` 点名。
    """
    if not isinstance(data, Mapping):
        raise GoalTableDataError(f"0球~7+ 表数据必须是 dict，收到 {type(data).__name__}")
    missing = [key for key in DATA_KEYS if key not in data]
    if missing:
        raise GoalTableDataError(
            "0球~7+ 表缺数据键: "
            + ", ".join(missing)
            + f"（必须齐 {len(DATA_KEYS)} 个键；缺整行数据不能用 '-' 冒充）"
        )
    out: dict[str, Mapping[Any, Any]] = {}
    for key in DATA_KEYS:
        value = data[key]
        if value is None:
            raise GoalTableDataError(
                f"0球~7+ 表的 {key} 是 None（整行数据缺失）；空行请显式传 {{}}"
            )
        if not isinstance(value, Mapping):
            raise GoalTableDataError(
                f"0球~7+ 表的 {key} 必须是 dict，收到 {type(value).__name__}"
            )
        out[key] = dict(value)
    return out


def _cell_text(raw: Any, compact: bool = False) -> str:
    """一格：缺值一律 `—`（与市均前15 同一标记），否则给压平后的文本。

    `_fmt_num` 对缺值给的是半角 `-`；这里统一换成 `GRID_EMPTY`（U+2014），
    因为一张表里两种空值写法并存时，读者分不清「没有这一档」和「这一档的值是
    负号」。全表的空值标记只认 `—`。

    一格里有多个比分（同一档 2-1 与 3-0）时，按 `市均前15` 的写法用 ` / ` 分隔；
    对应赔率用 `/` 分隔。分隔符两侧不留空格，赔率串才能在 9 列宽里放下。
    """
    cleaned = clean_cell_text(_fmt_num(raw, compact=compact))
    if not cleaned or cleaned == "-":
        return GRID_EMPTY
    tokens = cleaned.split()
    if len(tokens) <= 1:
        return cleaned
    separator = "/" if all(_looks_numeric(tok) for tok in tokens) else " / "
    return separator.join(tokens)


def _looks_numeric(token: str) -> bool:
    try:
        float(token)
    except (TypeError, ValueError):
        return False
    return True


# --------------------------------------------------------------- 球均赔 (D7)
#: 「其它」三项没有主客进球数，按本项目既有口径（`score_matrices.OTHER_SCORES`
#: 的注释）**一律按 7 球计**。7+ 列里每出现一个「其它」，分母就 +7。
OTHER_GOALS = 7

#: 认得的「其它」写法（「其它」「其他」两种都要认，数据源两种都给过）。
_OTHER_SCORE_TOKENS = frozenset({
    "胜其它", "胜其他", "平其它", "平其他", "负其它", "负其他",
})

#: 0 球列的除数：用户 2026-12-06 明确「0球列按该列比分总赔率 ÷3」。
ZERO_BALL_DIVISOR = 3

#: 球均赔的公式解释。只挂在第 1 页的 notes 上，第 2/3 页不重复。
BALL_MEAN_LABEL = "球均赔"
BALL_MEAN_NOTE = "球均赔＝该列比分总赔率÷该列总进球数（0球列÷3）"


def _tokens(raw: Any) -> list[str]:
    """一格里按空白与 `/` 切出有效 token；`-` / `—` / 空串都当「这一格没有」。

    分隔符要认两种：渲染后的多值格是 `9.12/22.02`（斜杠，无空格）或
    `2-1 / 3-0`（空格分隔），而未渲染的数据可能是 `2-1|3-0`（已被
    `clean_cell_text` 换成斜杠）。只按空白切会把 `2-1/3-0` 当成一个整体，
    于是两个比分只算一个、球均赔的分母少一半。
    """
    text = clean_cell_text(_fmt_num(raw))
    if not text or text in _MISSING_TOKENS or text == "-":
        return []
    return [
        tok for tok in re.split(r"[\s/]+", text)
        if tok and tok not in _MISSING_TOKENS and tok != "-"
    ]


def _score_goals(token: Any) -> int | None:
    """一个比分 token 的主客进球之和；「其它」按 7 球计，认不出返回 None。"""
    text = clean_cell_text(token)
    if not text:
        return None
    if text in _OTHER_SCORE_TOKENS:
        return OTHER_GOALS
    match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", text)
    if not match:
        return None
    return int(match.group(1)) + int(match.group(2))


def _odds_token(token: Any) -> float | None:
    """一个赔率 token 的浮点值；非有限、≤0 一律 None（缺就是缺，不当 0 累加）。"""
    try:
        number = float(str(token).strip())
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def column_ball_mean_parts(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> tuple[float, int]:
    """一列的 `(该列比分总赔率, 该列总进球数)`，球均赔 = 前者 ÷ 后者。

    口径（用户 2026-12-06 原话，逐条）：
      * 分子 = 该列里**所有有赔率的比分**的赔率之和；
      * 分母 = 这些比分各自的主客进球之和的**总和**；
      * 缺失 / `—` 的格子既不进分子也不进分母——没有赔率就等于这一格不存在，
        拿它去摊分母会把「没抓到」算成「进球少」；
      * 「其它」三项按 7 球计（见 ``OTHER_GOALS``）；
      * ``0球`` 列除数固定为 ``ZERO_BALL_DIVISOR``（用户指定）。

    比分与赔率按**位置**配对（``win_score`` 的 `2-1 3-0` 对 ``win_odds`` 的
    `9.12 22.02`）。多出来的赔率没有比分可配，无从知道它几个球，**不计入**——
    宁可少算一项，也不猜一个进球数进分母。
    """
    numerator = 0.0
    goals = 0
    for _direction, score_key, odds_key in DIRECTIONS:
        scores = _tokens(valid[score_key].get(column))
        odds = _tokens(valid[odds_key].get(column))
        for score_token, odds_token in zip(scores, odds):
            score_goals = _score_goals(score_token)
            value = _odds_token(odds_token)
            if score_goals is None or value is None:
                continue
            numerator += value
            goals += score_goals
    if column == "0球":
        goals = ZERO_BALL_DIVISOR
    return numerator, goals


def column_ball_mean(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> float | None:
    """一列的球均赔；该列没有任何有效赔率、或除数为 0 时返回 None（显示 `—`）。"""
    numerator, goals = column_ball_mean_parts(valid, column)
    if numerator <= 0 or goals <= 0:
        return None
    return numerator / goals


def _ball_mean_text(raw: Any, compact: bool = False) -> str:
    """球均赔一格：缺值写 `—`，绝**不**写 0.00（0 会被读成「算出个 0」）。"""
    if raw is None:
        return GRID_EMPTY
    return _fmt_num(raw, compact=compact)


# --------------------------------------------------------------------- 渲染
#: 行标签列的最小宽度。`进球`/`均`/`【胜】` 里最宽的是 `【胜】`（显示宽 6），
#: 但这一列与市均前15 保持同一口径（9），所以两段并排看时列边界是同一组。
LABEL_MIN_WIDTH = 9
#: 每个球数列的最小宽度：与市均前15 同一口径，窄列也留出呼吸位。
CELL_MIN_WIDTH = 9


def _grid_rows(valid: Mapping[str, Mapping[Any, Any]], columns: Iterable[str],
               compact: bool) -> list[list[str]]:
    """一页的网格（未补空格）：`进球` 行头 + `均` + 三向各两行 + 表尾 `球均赔`。

    上半行（`【胜】` 那一行）放比分，下半行（行标签为空）放与比分**按位置
    一一对应**的赔率。某一格没有数据就在上半行写 `—`、下半行留空——这与
    `市均前15·进球赔率矩阵` 是同一套写法，读者不必在两段里学两种空值语义。

    `球均赔` 行压在**整张表最底部**（7 行之后），它是逐列汇总而不是又一个
    方向；夹在比分中间会被读成「第 4 个方向」。
    """
    cols = list(columns)
    rows: list[list[str]] = [
        ["进球", *cols],
        ["均", *[_cell_text(valid["avg"].get(col), compact) for col in cols]],
    ]
    for direction, score_key, odds_key in DIRECTIONS:
        scores: list[str] = [f"【{direction}】"]
        odds: list[str] = [""]
        for col in cols:
            scores.append(_cell_text(valid[score_key].get(col), compact))
            odds.append(_cell_text(valid[odds_key].get(col), compact=False)
                        if _cell_text(valid[odds_key].get(col), compact) != GRID_EMPTY
                        else "")
        rows.extend([scores, odds])
    rows.append(
        [BALL_MEAN_LABEL, *[
            _ball_mean_text(column_ball_mean(valid, col), compact=compact) for col in cols
        ]]
    )
    return rows


def _render_grids(grids: list[list[list[str]]]) -> list[list[str]]:
    """把它们渲染成等宽网格，**共用一套列宽**。

    列宽按传入的**全部** grid 里最长的格子算（不是每页各算一份）：这样三页的
    `|` 落在同一组显示列上，翻页/滚动时列不会跳。这也是
    `市均前15·进球赔率矩阵` 的做法，两段并排看时列边界仍是同一组。
    """
    if not grids:
        return []
    ncols = len(grids[0][0]) - 1
    longest = 0
    for grid in grids:
        for row in grid:
            for cell in row:
                longest = max(longest, _display_width(cell))
    head_width = max(LABEL_MIN_WIDTH, _display_width("进球"), _display_width("均"))
    col_width = max(CELL_MIN_WIDTH, longest + 2)
    return [
        build_grid_lines(
            None, grid,
            aligns=["center"] * (ncols + 1),
            min_widths=[head_width, *([col_width] * ncols)],
        )
        for grid in grids
    ]


def build_goal_table_lines(data: Any, compact: bool = False) -> list[str]:
    """渲染为**完整 8 列**一张网格（表头 + `均` + 三向各两行 + `球均赔`）。

    这是 `build_telegram_goal_table` 的单条消息形态（8 列一条，超 4096 抛
    ``GoalTableTooLongError``）。版式与三页那几张**同构**，只是列不切。
    """
    valid = validate_goal_table_data(data)
    return _render_grids([_grid_rows(valid, COLS, compact)])[0]


def build_goal_table_pages_lines(data: Any, compact: bool = False) -> list[list[str]]:
    """三页的行列表，一页一项；顺序固定 0/1/2 球 → 3/4/5 球 → 6球/7+。

    三页**共用一套列宽**（`_render_grids` 按传入全部 grid 的最长格算一次），
    所以翻页时每个 `|` 都落在同一组显示列上。
    """
    valid = validate_goal_table_data(data)
    return _render_grids(
        [_grid_rows(valid, cols, compact) for _no, cols in PAGE_SPECS]
    )


def build_goal_table_page_lines(
    data: Any, page_no: int, compact: bool = False
) -> list[str]:
    """渲染**某一页**（3/3/2 列）。列宽与另两页共用，所以翻页时列不跳。

    `page_no` 取 1、2 或 3。
    """
    spec = {no: cols for no, cols in PAGE_SPECS}.get(int(page_no))
    if spec is None:
        raise ValueError(f"0球~7+ 表只有 {PAGE_TOTAL} 页，收到 page_no={page_no!r}")
    return build_goal_table_pages_lines(data, compact=compact)[int(page_no) - 1]


def build_goal_table_text(data: Any, compact: bool = False) -> str:
    """纯文本表格（无任何标记），供 Streamlit 等宽块直接展示。"""
    return "\n".join(build_goal_table_lines(data, compact=compact))


def _wrap_table_text(table_text: str, use_html_pre: bool) -> str:
    """包表格。HTML 模式用 `<pre>`；纯文本模式**不加代码围栏**。

    原来的纯文本分支写成 ` ```text ` 围栏：`text` 是英文语言标识，会原样发到
    Telegram 正文里（用户明确要求正文不得夹带英文短语）。等宽对齐靠的是
    全角/半角列宽补齐，不依赖围栏；去掉围栏后表格仍逐列对齐，且不再有
    英文标识。HTML 模式（生产默认）本来就没有语言标识。
    """
    if use_html_pre:
        return f"<pre>{html.escape(table_text)}</pre>"
    return table_text


def build_telegram_goal_table(
    data: dict, compact: bool = False, use_html_pre: bool = True
) -> str:
    """渲染成**单条 8 列** Telegram 消息（HTML ``<pre>`` 或 ```text 围栏）。

    返回值永远是单条字符串。渲染后的最终文本超过 Telegram 4096 上限时抛
    ``GoalTableTooLongError``——本函数不会静默截断，也不返回半张表。要发
    固定三页请改用 ``build_telegram_goal_table_messages``（一页一条）。
    """
    message = _wrap_table_text(build_goal_table_text(data, compact=compact), use_html_pre)
    if len(message) > TELEGRAM_TEXT_LIMIT:
        raise GoalTableTooLongError(
            f"0球~7+ 表单条 {len(message)} 字符，超过 Telegram {TELEGRAM_TEXT_LIMIT} 上限；"
            "请用 build_telegram_goal_table_messages 按页发送"
        )
    return message


def _chunk_rows(
    header: str, rows: list[str], limit: int, renderer: Callable[[str], str]
) -> list[list[str]]:
    """按行把 rows 切成若干块（表头另挂），单行装不下就抛错，绝不劈开一行。

    ``renderer`` 把「表体纯文本」变成最终形态（HTML ``<pre>`` 或原样），
    长度闸门按**渲染后**的长度算，所以两种形态共用这一份切分逻辑。
    """

    def rendered_len(chunk: list[str]) -> int:
        return len(renderer("\n".join([header, *chunk])))

    if rendered_len(rows) <= limit:
        return [rows]

    chunks: list[list[str]] = []
    current: list[str] = []
    for row in rows:
        if not current:
            if rendered_len([row]) > limit:
                raise GoalTableTooLongError(
                    f"0球~7+ 表单行 {rendered_len([row])} 字符，超过 {limit} 上限，无法按行拆条"
                )
            current = [row]
            continue
        if rendered_len([*current, row]) > limit:
            chunks.append(current)
            current = [row]
        else:
            current.append(row)
    if current:
        chunks.append(current)
    return chunks


def page_title(title: str, columns: Iterable[str], page_no: int) -> str:
    """页码标题：原表名后只加「列范围 + 页码」，不改表名本身。"""
    cols = list(columns)
    return f"{title}{cols[0]}~{cols[-1]}（{page_no}/{PAGE_TOTAL}）"


def render_page_block(body: str, use_html_pre: bool) -> str:
    """页内表体：HTML 模式包 ``<pre>``，纯文本模式**直接给表体**。

    纯文本不带任何围栏/语言标识——页与页之间只靠各自的页标题分隔，
    所以本模块的纯文本输出不依赖围栏写法（``_wrap_table_text`` 的
    纯文本分支另有在途改动，这里不去耦合它）。
    """
    if use_html_pre:
        return f"<pre>{html.escape(body)}</pre>"
    return body


def _page_messages(
    page_rows: list[str],
    title_line: str,
    note_lines: list[str],
    limit: int,
    use_html_pre: bool,
) -> list[str]:
    """一页 -> 1..n 条消息：页内仍超长时才按行兜底，每块重挂本页表头与页标题。

    ``note_lines``（出处行 / 缺项说明）**只挂在本页第一条**：一页被拆成多条时
    它们也不会跟着复制，全仓同一信息仍然只出现一次。
    """
    header, rows = page_rows[0], page_rows[1:]

    def heads(first: bool) -> list[str]:
        lines = [title_line, *note_lines] if first else [title_line]
        return [html.escape(line) if use_html_pre else line for line in lines]

    def rendered(chunk_text: str) -> str:
        return render_page_block(chunk_text, use_html_pre)

    max_head_len = max(
        len("\n".join(heads(first=True))), len("\n".join(heads(first=False)))
    )
    inner_limit = limit - (max_head_len + 1)
    if inner_limit <= 0:
        raise GoalTableTooLongError(
            f"0球~7+ 表页标题 {max_head_len} 字符，已占满 {limit} 上限，无法容纳表体"
        )
    out: list[str] = []
    for index, chunk in enumerate(_chunk_rows(header, rows, inner_limit, rendered)):
        table = rendered("\n".join([header, *chunk]))
        out.append("\n".join([*heads(first=index == 0), table]))
    return out


def _all_page_messages(
    data: Any,
    compact: bool,
    max_len: int,
    title: str,
    notes: Iterable[str],
    use_html_pre: bool,
) -> list[str]:
    """三页 -> 消息列表的**唯一**装配路径（Telegram 与纯文本共用）。

    每页先出自己的页码标题（`1/3`、`2/3`、`3/3`）；``notes`` 只随第 1 页走，
    所以「出处行/缺项说明/球均赔公式」全仓只出现一次，由这一处保证，两条出口
    不可能各写一份而漂移。
    """
    limit = int(max_len or TELEGRAM_TEXT_LIMIT)
    pages = build_goal_table_pages_lines(data, compact=compact)
    note_lines = [str(note) for note in notes if str(note).strip()]
    out: list[str] = []
    for index, ((page_no, columns), rows) in enumerate(zip(PAGE_SPECS, pages)):
        out.extend(
            _page_messages(
                rows,
                page_title(title, columns, page_no),
                note_lines if index == 0 else [],
                limit,
                use_html_pre,
            )
        )
    return out


def build_telegram_goal_table_messages(
    data: dict,
    compact: bool = False,
    use_html_pre: bool = True,
    max_len: int = TELEGRAM_TEXT_LIMIT,
    title: str = DEFAULT_TITLE,
    notes: Iterable[str] = (),
) -> list[str]:
    """渲染成**固定三页**的 Telegram 消息，一页一条。

    第 1 页 0/1/2 球、第 2 页 3/4/5 球、第 3 页 6球/7+（切分点与
    ``score_matrices`` 一致）；每页各自重挂表头与 7 个行标签、共用一套列宽。
    ``notes``（出处行 / 缺项说明）只挂在第 1 页，第 2/3 页不重复。

    正常情况下返回长度恰为 3 的列表；某页仍超过 ``max_len`` 时该页按行再拆，
    单行本身装不下时抛 ``GoalTableTooLongError``——宁可报错，也不把一行劈成
    两半破坏对齐。
    """
    return _all_page_messages(data, compact, max_len, title, notes, use_html_pre)


def build_goal_table_messages_text(
    data: Any,
    compact: bool = False,
    max_len: int = TELEGRAM_TEXT_LIMIT,
    title: str = DEFAULT_TITLE,
    notes: Iterable[str] = (),
) -> list[str]:
    """纯文本（无围栏）的**固定三页**结果，供 Streamlit/日志按页展示。"""
    return _all_page_messages(data, compact, max_len, title, notes, False)


# ------------------------------------------------------------ 数据缺口可见化
def format_goal_table_coverage_note(data: Any) -> str:
    """一行说明哪些列没有数据（`—` 必须在报告里点名，不能当成功）。"""
    valid = validate_goal_table_data(data)
    gaps: list[str] = []
    for label, key, odds_key in PRIMARY_ROWS:
        src = valid[key]
        empty = [col for col in COLS if _fmt_num(src.get(col, "-")) == "-"]
        if odds_key:
            odds_empty = [
                col for col in COLS if _fmt_num(valid[odds_key].get(col, "-")) == "-"
            ]
            extra = [col for col in odds_empty if col not in empty]
            if extra:
                gaps.append(f"{label}赔另缺 {'、'.join(extra)}")
        if len(empty) == len(COLS):
            gaps.append(f"{label} 整行无数据")
        elif empty:
            gaps.append(f"{label} {'、'.join(empty)}")
    if not gaps:
        return "数据覆盖：均/胜/平/负 4 行 × 8 列 均有数据"
    return f"数据缺口（表内显示为 {GRID_EMPTY}）：" + "；".join(gaps)


# ------------------------------------------------------------------- 数据装配
def _bucket_of_total(total: int) -> str:
    return "7+" if total >= 7 else f"{total}球"


def _bucket_key(raw: Any) -> str | None:
    """把 avg_0 / avg_7plus / 0 / '7+' / '3球' 统一成 COLS 里的列名。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        number = int(raw)
        return _bucket_of_total(number) if number >= 0 else None
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("avg_"):
        text = text[len("avg_"):]
    elif text.startswith("prob_"):
        text = text[len("prob_"):]
    text = text.strip()
    if text in COLS:
        return text
    if text.endswith("球"):
        text = text[:-1].strip()
        if text in COLS:
            return text
    if text in ("7+", "7plus", "7+plus", "7"):
        return "7+"
    try:
        number = int(text)
    except ValueError:
        return None
    return _bucket_of_total(number) if number >= 0 else None


_OTHER_OPTIONS = (
    ("胜其它", "胜"),
    ("胜其他", "胜"),
    ("平其它", "平"),
    ("平其他", "平"),
    ("负其它", "负"),
    ("负其他", "负"),
)


def _split_option(raw: Any) -> tuple[str, str] | None:
    """返回 (方向, 列名)；识别不了返回 None。"""
    text = clean_cell_text(str(raw or "").replace("：", "-").replace(":", "-"))
    for option, direction in _OTHER_OPTIONS:
        if text == option:
            return direction, "7+"
    match = re.match(r"^(\d+)\s*-\s*(\d+)$", text)
    if not match:
        return None
    home, away = int(match.group(1)), int(match.group(2))
    direction = "胜" if home > away else ("平" if home == away else "负")
    return direction, _bucket_of_total(home + away)


def _odd_value(raw: Any) -> float | None:
    if isinstance(raw, Mapping):
        for key in ("odds", "avg", "value"):
            if raw.get(key) is not None:
                raw = raw.get(key)
                break
        else:
            return None
    try:
        number = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 1 else None


def _score_key(raw: Any) -> str:
    """比分键归一：`1:0` / `1：0` / `1 - 0` 一律成 `1-0`。

    `used`（对外报「比分=N项」的那个数）必须按**归一后的键**去重。市均页给
    冒号写法、竞彩给连字符写法，不归一就会被当成两个不同比分，同一份数据里
    同一个比分被数两遍。线上日志「比分=59项」就是这种重复计数——31 项的盘口
    不可能有 59 个比分。只统一写法，不合并不同比分，也不改任何赔率。
    """
    text = str(raw if raw is not None else "")
    text = text.replace("：", "-").replace(":", "-")
    return re.sub(r"\s*-\s*", "-", text).strip()


def build_goal_table_data(
    total_goals_avg_odds: Any = None,
    correct_score_odds: Any = None,
) -> dict[str, Any]:
    """用真实的总进球均赔与比分赔率装配 7 键 data（不填充、不兜底、不编造）。

    total_goals_avg_odds：``tg_avg_odds`` 原样（avg_0..avg_7plus），也接受
        {'0球': 2.91} 或 {0: 2.91}。
    correct_score_odds：比分 -> 赔率（或 {'odds': x}）。竞彩其它选项按 7+ 归集。

    返回 {'data': 7 键 dict, 'missing': [...], 'avg_columns': n,
          'score_options': n}；missing 逐项列出没有数据的「行 列」。
    """
    avg_src = total_goals_avg_odds if isinstance(total_goals_avg_odds, Mapping) else {}
    score_src = correct_score_odds if isinstance(correct_score_odds, Mapping) else {}

    avg: dict[str, str] = {col: "-" for col in COLS}
    for raw_key, raw_val in avg_src.items():
        col = _bucket_key(raw_key)
        odd = _odd_value(raw_val)
        if col and odd is not None:
            avg[col] = f"{odd:.2f}"

    buckets: dict[str, dict[str, list[tuple[float, str]]]] = {
        "胜": {col: [] for col in COLS},
        "平": {col: [] for col in COLS},
        "负": {col: [] for col in COLS},
    }
    used = 0
    seen_keys: set[str] = set()
    for raw_score, raw_odd in score_src.items():
        split = _split_option(raw_score)
        odd = _odd_value(raw_odd)
        if split is None or odd is None:
            continue
        key = _score_key(raw_score)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        direction, col = split
        buckets[direction][col].append((odd, clean_cell_text(raw_score)))
        used += 1

    data: dict[str, dict[str, str]] = {key: {} for key in DATA_KEYS}
    data["avg"] = avg
    for direction, prefix in (("胜", "win"), ("平", "draw"), ("负", "lose")):
        for col in COLS:
            items = sorted(buckets[direction][col], key=lambda item: (item[0], item[1]))
            if not items:
                data[f"{prefix}_score"][col] = "-"
                data[f"{prefix}_odds"][col] = "-"
                continue
            data[f"{prefix}_score"][col] = " ".join(label for _, label in items)
            data[f"{prefix}_odds"][col] = " ".join(f"{odd:.2f}" for odd, _ in items)

    return {
        "data": data,
        "missing": [
            f"{key} {col}"
            for key in DATA_KEYS
            for col in COLS
            if _fmt_num(data[key].get(col)) == "-"
        ],
        "avg_columns": sum(1 for col in COLS if avg[col] != "-"),
        "score_options": used,
    }


# ------------------------------------------------------------------- 报告段落
def build_goal_table_section(
    data: Any,
    compact: bool = False,
    use_html_pre: bool = True,
    title: str = "⚽【0球~7+ 均赔/比分表】",
    source_note: str = "",
    max_len: int = TELEGRAM_TEXT_LIMIT,
) -> list[str]:
    """组装成可直接发给 Telegram 的**固定三页**段落（一页一条）。

    标题、压缩说明、出处行、球均赔公式与缺口说明全部只挂在第 1 页；第 2/3 页
    只有自己的页码标题和表体，所以「同一信息全仓只出现一次」。缺口说明永远在，
    缺数据不可能被当成「整表正常」。

    球均赔公式（``BALL_MEAN_NOTE``）放在这里而不是每页表尾：它是**一次**口径
    说明，三页各印一遍就是同一句话出现三次。
    """
    notes: list[str] = []
    if compact:
        notes.append("窄屏压缩：赔率保留≤2位小数（22.02/22.39/21.85 仍可区分）")
    if source_note:
        notes.append(source_note)
    notes.append(BALL_MEAN_NOTE)
    notes.append(format_goal_table_coverage_note(data))
    return build_telegram_goal_table_messages(
        data,
        compact=compact,
        use_html_pre=use_html_pre,
        max_len=int(max_len or TELEGRAM_TEXT_LIMIT),
        title=title,
        notes=notes,
    )
