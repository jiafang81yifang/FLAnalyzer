"""0球~7+ 均赔/比分表：Telegram 与 Streamlit 共用的纯 Python 渲染器。

版式与 `市均前15·进球赔率矩阵` **完全同构**（用户 2026-11-28 要求：
「必须按照市均前15·进球赔率矩阵进行排版，删除旧有的格式及代码」）：

    第1页 = 本页的 3 列（0/1/2 球）
    |  进球   |  <列名>  |  <列名>  |  <列名>  |
    |   均    |   均赔   |   均赔   |   均赔   |
    | 【胜】  |  比分…   |  比分…   |  比分…   |
    |         |  赔率…   |  赔率…   |  赔率…   |
    ...（【平】/【负】同形，各占两行）
    | 赔率总和 |   分子   |   分子   |   分子   |
    | 除数分母 |   分母   |   分母   |   分母   |
    | 球均赔  | 分子÷分母 |   同左   |   同左   |

  * 行结构 = `进球` 行头 + `均` 行 + `【胜】/【平】/【负】` 各占**两行**
    （上一行比分、下一行赔率）+ 表尾三段逐列汇总 `赔率总和` / `除数分母` /
    `球均赔`。旧的「胜 / 胜赔 / 平 / 平赔 / 负 / 负赔」六行独立标签已删——
    同一个方向在同一张表里印两遍标签是把列当行用。
  * 三个汇总行（2026-12-11 用户给的 0球~7+ 均赔/比分表版式）是**逐列**汇总，
    不是方向，所以压在整张表**最底部**且顺序固定；`球均赔` 永远是最后一行，
    夹在比分中间会被当成又一个方向。分子 `赔率总和` 与分母 `除数分母` 同时
    印出来，读者才能自己复核 `球均赔 = 赔率总和 ÷ 除数分母`。
  * 同一份数据有两种渲染：本模块的等宽表（Telegram/Streamlit）与
    ``render_goals_table_markdown``。两者逐行同源、同一组列宽、同样带三个
    汇总行——一边有 `除数分母` 另一边没有，就是把「同一张表」印成了两张。
  * 列结构 = 每页 3/3/2 列（第1页 0/1/2球，第2页 3/4/5球，第3页 6球/7+），
    表头行是列名（`build_grid_lines(None, grid, ...)`
    与市均前15 同一用法：列名由 grid 首行自己带）。
  * 空格标记 = `—`（U+2014），**上半行写、下半行留空**，与市均前15 一致。
  * 列宽 = 三页**共用一套**（按三页全部格子里最长者算），翻页时 `|` 不跳。
  * 对齐 = 一律走 ``build_grid_lines(..., aligns=..., min_widths=...)``，
    本模块不自己补空格。

这份 docstring 里**不写任何具体比分或示例赔率**：示例数字一旦写进说明文本，
就会被当成「这场的数」长期固化，而它与真实场次无关。已发布的表值由回归断言
钉在 `tests/test_tg_goal_table_buckets.py`，那里才是它们该待的地方。

契约（签名与返回类型不得改动）：
    COLS、``_fmt_num(val, compact=False)``、
    ``build_telegram_goal_table(data, compact=False, use_html_pre=True)``
    data 的 7 个键固定为 avg / win_score / win_odds / draw_score / draw_odds /
    lose_score / lose_odds，每键 8 列 0球..7+。

保留的既有取舍（逐条对应 tests/test_tg_goal_table.py）：

    D2 compact 只压到 **2 位小数并去掉尾随 0**，不再降到 1 位：两位小数的赔率
       在 compact 下仍是两位，相邻两档不会撞成一个数，可逐值比较大小。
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
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from blade_deepseek_pipeline import (
    GRID_EMPTY,
    _display_width,
    _score_wdl,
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

    compact=True 只裁到 **2 位小数并去掉尾随 0**（尾随的 0 去掉、不足两位不补），
    不再把 >=10 的赔率压成 1 位小数——赔率要拿来比大小，压成 1 位会让相邻两档
    撞成同一个数。字符串里的空格分隔多值逐个 token 处理。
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

    一格里有多个比分（同一档有两个以上比分）时，按 `市均前15` 的写法用 ` / `
    分隔；对应赔率用 `/` 分隔。分隔符两侧不留空格，赔率串才放得下。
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
#: 全仓**只有这一份**球均赔文案：`score_matrices` 的市均前16 表尾也渲染它
#: （按那张表的宽度折行，见 ``ball_mean_note_lines``），不再各写一句。
BALL_MEAN_LABEL = "球均赔"
#: 三个逐列汇总行的行标签。顺序固定，`球均赔` 必须在最底部。
ODDS_SUM_LABEL = "赔率总和"
DIVISOR_LABEL = "除数分母"
SUMMARY_LABELS: tuple[str, ...] = (ODDS_SUM_LABEL, DIVISOR_LABEL, BALL_MEAN_LABEL)
BALL_MEAN_NOTE = "球均赔＝该列比分总赔率÷该列总进球数（0球列÷3，7+与其它按7球计）"
#: 同一句按分句切开：表宽不够时在标点处折行，**不截断、不改字**。
_BALL_MEAN_NOTE_SEGMENTS = (
    "球均赔＝该列比分总赔率",
    "÷该列总进球数",
    "（0球列÷3，7+与其它按7球计）",
)
assert "".join(_BALL_MEAN_NOTE_SEGMENTS) == BALL_MEAN_NOTE


def _tokens(raw: Any) -> list[str]:
    """一格里按空白与 `/` 切出有效 token；`-` / `—` / 空串都当「这一格没有」。

    分隔符要认两种：渲染后的多值格用斜杠（无空格）或空格分隔，而**未渲染**
    的数据可能是竖线分隔（已被 ``clean_cell_text`` 换成斜杠）。只按空白切会把
    斜杠连写的两个值当成一个整体，于是两项只算一项、球均赔的分母少一半。
    """
    text = clean_cell_text(_fmt_num(raw))
    if not text or text in _MISSING_TOKENS or text == "-":
        return []
    return [
        tok for tok in re.split(r"[\s/]+", text)
        if tok and tok not in _MISSING_TOKENS and tok != "-"
    ]


def score_goals(token: Any) -> int | None:
    """一个比分 token 的主客进球之和；「其它」按 7 球计，认不出返回 None。

    这是**全仓唯一**的「比分 → 进球数」实现：分母（``column_goals``）、
    列归属（``infer_bucket``）与新表的分组都调它。冒号写法（`1:0`）在切分
    前统一成连字符，市均页给冒号、竞彩给连字符，两种都要认。
    """
    text = clean_cell_text(token).replace("：", "-").replace(":", "-")
    text = re.sub(r"\s*-\s*", "-", text)
    if not text:
        return None
    if text in _OTHER_SCORE_TOKENS:
        return OTHER_GOALS
    match = re.fullmatch(r"(\d+)-(\d+)", text)
    if not match:
        return None
    return int(match.group(1)) + int(match.group(2))


#: 旧名兼容（`scripts/sweep_1000_regression.py` 直调）。**同一份实现**，不是副本。
_score_goals = score_goals


def _odds_token(token: Any) -> float | None:
    """一个赔率 token 的浮点值；非有限、**≤1** 一律 None（缺就是缺，不当 0 累加）。

    > 1 而不是 > 0：与 `GoalBucketScoreOdds.is_valid` 和 `_odd_value` 同一条
    判据——赔率不可能 ≤1，那种值只是「没报价」的占位，把它当赔率累加会把
    「缺」算成「有个真实的价」，分子虚高而分母不变。
    """
    try:
        number = float(str(token).strip())
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 1 else None


def column_goals(column: str, scores: Iterable[Any]) -> int:
    """「球均赔」的分母：该列**有赔率的比分**各自进球数之和。

    用户 2026-12-06 原话的逐条落地，全仓**只有这一套**分母：

      * 普通列（`1球`..`6球`）= 该列每个有价比分各自进球数之**和**，
        不是列号、也不是项数：该列放两项就是两项之和，放三项就是三项之和；
      * `7+` 列里的数字比分按它实际的进球数计，「其它」三项各按
        ``OTHER_GOALS`` 计（所以四个高比分项的分母是四个 7 之和）；
      * `0球` 列固定 ``ZERO_BALL_DIVISOR``（用户指定；该列按实际进球数是 0，
        直接除会崩）。

    这些算例的精确数值写在 `tests/test_tg_goal_table_buckets.py` 里（含已发布表值
    的回归），说明文本不再复制一份具体比分——示例数字留在说明书里只会被当成
    「这场的数」。

    认不出的 token（不是比分、也不是「其它」）不计数——宁可少算一项，
    也不猜一个进球数进分母。
    """
    if column == "0球":
        return ZERO_BALL_DIVISOR
    total = 0
    for score in scores:
        goals = score_goals(score)
        if goals is not None:
            total += goals
    return total


def ball_mean_of(numerator: float, goals: int) -> float | None:
    """球均赔 = 分子 ÷ 分母；没有有效赔率或除数为 0 时返回 None（渲染 `—`）。"""
    if numerator <= 0 or goals <= 0:
        return None
    return numerator / goals


def column_priced_entries(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> list[tuple[str, float]]:
    """该列**所有有赔率的比分**（比分, 赔率），按方向、按格内位置顺序。

    这是分母、分子、汇总行与新表分组的**唯一**取数入口：比分与赔率按**位置**
    一一配对（同一格里第 i 个比分对第 i 个赔率）。
    多出来的赔率没有比分可配，无从知道它几个球，**不计入**——宁可少算一项，
    也不猜一个进球数进分母。
    """
    entries: list[tuple[str, float]] = []
    for _direction, score_key, odds_key in DIRECTIONS:
        scores = _tokens(valid[score_key].get(column))
        odds = _tokens(valid[odds_key].get(column))
        for score_token, odds_token in zip(scores, odds):
            goals = score_goals(score_token)
            value = _odds_token(odds_token)
            if goals is None or value is None:
                continue
            entries.append((score_token, value))
    return entries


def column_ball_mean_parts(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> tuple[float, int]:
    """一列的 `(该列比分总赔率, 该列总进球数)`，球均赔 = 前者 ÷ 后者。

    口径（用户 2026-12-06 原话，逐条）：
      * 分子 = 该列里**所有有赔率的比分**的赔率之和；
      * 分母 = 这些比分各自的主客进球之和的**总和**（``column_goals``）；
      * 缺失 / `—` 的格子既不进分子也不进分母——没有赔率就等于这一格不存在，
        拿它去摊分母会把「没抓到」算成「进球少」；
      * 「其它」三项按 7 球计（见 ``OTHER_GOALS``）；
      * ``0球`` 列除数固定为 ``ZERO_BALL_DIVISOR``（用户指定）。
    """
    entries = column_priced_entries(valid, column)
    return (
        math.fsum(value for _score, value in entries),
        column_goals(column, [score for score, _value in entries]),
    )


def column_summary(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> dict[str, Any]:
    """一列的三段汇总：`赔率总和` / `除数分母` / `球均赔`。

    三个数出自**同一次** `column_priced_entries`：合计、分母、商不是三条独立
    计算路径，所以读者拿前两格做除法必然得到第三格。该列没有任何有赔率的
    比分时三者都是 ``None``（渲染成 `—`），绝不给分母 0、也绝不写 0.00。
    """
    entries = column_priced_entries(valid, column)
    if not entries:
        return {"count": 0, "odds_sum": None, "divisor": None, "ball_mean": None}
    numerator = math.fsum(value for _score, value in entries)
    divisor = column_goals(column, [score for score, _value in entries])
    return {
        "count": len(entries),
        "odds_sum": numerator,
        "divisor": divisor,
        "ball_mean": ball_mean_of(numerator, divisor),
    }


def column_ball_mean(
    valid: Mapping[str, Mapping[Any, Any]], column: str
) -> float | None:
    """一列的球均赔；该列没有任何有效赔率、或除数为 0 时返回 None（显示 `—`）。"""
    numerator, goals = column_ball_mean_parts(valid, column)
    return ball_mean_of(numerator, goals)


def _ball_mean_text(raw: Any, compact: bool = False) -> str:
    """球均赔一格：缺值写 `—`，绝**不**写 0.00（0 会被读成「算出个 0」）。"""
    if raw is None:
        return GRID_EMPTY
    return _fmt_num(raw, compact=compact)


def _split_to_width(text: str, width: int) -> list[str]:
    """把一段文本按显示宽度硬切（只在分句内部用，切点尽量落在标点上）。"""
    pieces: list[str] = []
    current = ""
    for char in text:
        if current and _display_width(current + char) > width:
            pieces.append(current)
            current = char
            continue
        current += char
    if current:
        pieces.append(current)
    return pieces


def ball_mean_note_lines(prefix: str, table_width: int) -> list[str]:
    """``BALL_MEAN_NOTE`` 按**给定表宽**折行；一行放得下就一行。

    折行点优先落在预切好的分句边界上，所以拼回去逐字等于 ``BALL_MEAN_NOTE``
    ——「同一信息全仓只出现一次」在**文本**层面也成立，而不是每张表各写一句
    意思相同的话。表宽由调用方按自己那张表算（市均前16 最窄一页只有 2 列，
    与 0球~7+ 表宽度不同），这里不假设任何宽度。

    折行不等于「这一行可以任意长」：缩进后仍然放不下的分句继续切小，保证
    **每一行都不超过表宽**。表尾比表格右边框长出去，本身就是新的不对齐。
    """
    if _display_width(prefix + BALL_MEAN_NOTE) <= table_width:
        return [prefix + BALL_MEAN_NOTE]
    indent = " " * _display_width(prefix)
    lines: list[str] = []
    current = prefix
    for segment in _BALL_MEAN_NOTE_SEGMENTS:
        if _display_width(current + segment) <= table_width:
            current += segment
            continue
        if current.strip():
            lines.append(current)
        room = max(1, table_width - _display_width(indent))
        chunks = _split_to_width(segment, room)
        lines.extend(indent + chunk for chunk in chunks[:-1])
        current = indent + chunks[-1]
    lines.append(current)
    return lines


# --------------------------------------------------------------------- 渲染
#: 行标签列的最小宽度。与市均前15 保持同一口径（9），所以两段并排看时列边界是
#: 同一组；三个汇总行的标签（`赔率总和`/`除数分母`，显示宽 8）也落在这一列里。
LABEL_MIN_WIDTH = 9
#: 每个球数列的最小宽度：与市均前15 同一口径，窄列也留出呼吸位。
CELL_MIN_WIDTH = 9


def _odds_cell_text(raw: Any, compact: bool = False) -> str:
    """赔率格：逐个 token 按 **2 位小数**渲染；缺格 `—`，多值用 `/` 分隔。

    数据里存的赔率是**未舍入原值**（``goal_table_data_from_items`` 保持原始
    浮点精度），舍入只发生在这一步渲染里。这样同一列参与计算的分子与「读者
    看到的数字」不会互相污染：表上印两位小数，算的时候用的仍是原值。
    """
    text = clean_cell_text(raw)
    if not text or text in _MISSING_TOKENS:
        return GRID_EMPTY
    tokens = text.split()
    if len(tokens) <= 1:
        return _fmt_num(tokens[0], compact=compact) if tokens else GRID_EMPTY
    rendered = [_fmt_num(token, compact=compact) for token in tokens]
    return "/".join(rendered)


def _fmt_sum_odds(raw: Any) -> str:
    """`赔率总和` 一格：2 位小数；缺值写 `—`，**绝不**写 0.00。"""
    if raw is None:
        return GRID_EMPTY
    return f"{float(raw):.2f}"


def _fmt_divisor(raw: Any) -> str:
    """`除数分母` 一格：整数（不带两位小数尾巴）；缺值写 `—`。"""
    if raw is None:
        return GRID_EMPTY
    return str(int(raw))


def _grid_rows(valid: Mapping[str, Mapping[Any, Any]], columns: Iterable[str],
               compact: bool) -> list[list[str]]:
    """一页的网格（未补空格）：`进球` + `均` + 三向各两行 + 三个汇总行。

    上半行（`【胜】` 那一行）放比分，下半行（行标签为空）放与比分**按位置
    一一对应**的赔率。某一格没有数据就在上半行写 `—`、下半行留空——这与
    `市均前15·进球赔率矩阵` 是同一套写法，读者不必在两段里学两种空值语义。

    三个汇总行压在**整张表最底部**，顺序固定 `赔率总和` → `除数分母` →
    `球均赔`：它们是逐列汇总而不是又一个方向，夹在比分中间会被读成
    「第 4 个方向」。`球均赔` 永远是最末一行。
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
            rendered = _odds_cell_text(valid[odds_key].get(col), compact)
            odds.append("" if rendered == GRID_EMPTY else rendered)
        rows.extend([scores, odds])
    summaries = {col: column_summary(valid, col) for col in cols}
    rows.append([ODDS_SUM_LABEL, *[_fmt_sum_odds(summaries[col]["odds_sum"]) for col in cols]])
    rows.append([DIVISOR_LABEL, *[_fmt_divisor(summaries[col]["divisor"]) for col in cols]])
    rows.append(
        [BALL_MEAN_LABEL, *[
            _ball_mean_text(summaries[col]["ball_mean"], compact=compact) for col in cols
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


def _part_title(title_line: str, part_no: int, parts: int) -> str:
    """页内再拆时的分条标题：`…（1/3）` -> `…（1/3·1/2）`。

    没有这一层，一页被拆成几条就都是同一个页标题（实测：`0球~2球（1/3）`
    连着两条），读者与 `[n/m]` 页码对不上；同一页的两条正文还可能逐字相同。
    """
    if parts <= 1:
        return title_line
    return f"{title_line}·{part_no}/{parts}"


def _page_messages(
    page_rows: list[str],
    title_line: str,
    note_lines: list[str],
    limit: int,
    use_html_pre: bool,
) -> list[str]:
    """一页 -> 1..n 条消息：页内仍超长时才按行兜底，每块重挂本页表头与页标题。

    ``note_lines``（出处行 / 缺项说明）**只挂在本页第一条**：一页被拆成多条时
    它们也不会跟着复制，全仓同一信息仍然只出现一次。分条标题带 `·k/n` 后缀，
    所以同一页的两条**不会**顶着同一个页标题。

    两条硬约束（2026-12-11 实机：六页里第 3、4 页逐字相同）：

      * **正文不得重复**：同一页拆出来的各条正文两两不同；逐字相同的分条只留
        一条（它的信息已在前一条里，再发一遍就是纯重复）。
      * **预算按条算**：``note_lines`` 只占第 1 条的抬头预算，后面各条只留页标题
        ——按「最坏情况」给每条都扣掉说明行，会把一条本可装下的页切成许多条。
    """
    header, rows = page_rows[0], page_rows[1:]

    def heads(first: bool, part_no: int = 0, parts: int = 0) -> list[str]:
        title = _part_title(title_line, part_no, parts) if parts > 1 else title_line
        lines = [title, *note_lines] if first else [title]
        return [html.escape(line) if use_html_pre else line for line in lines]

    def rendered(chunk_text: str) -> str:
        return render_page_block(chunk_text, use_html_pre)

    first_head_len = len("\n".join(heads(first=True)))
    later_head_len = len("\n".join(heads(first=False)))

    first_limit = limit - (first_head_len + 1)
    if first_limit <= 0:
        raise GoalTableTooLongError(
            f"0球~7+ 表页标题 {first_head_len} 字符，已占满 {limit} 上限，无法容纳表体"
        )
    later_limit = limit - (later_head_len + 1)
    if later_limit <= 0:
        raise GoalTableTooLongError(
            f"0球~7+ 表页标题 {later_head_len} 字符，已占满 {limit} 上限，无法容纳表体"
        )

    chunks: list[list[str]] = []
    remaining = list(rows)
    while remaining:
        budget = first_limit if not chunks else later_limit
        taken = _chunk_rows(header, remaining, budget, rendered)[0]
        chunks.append(taken)
        remaining = remaining[len(taken):]

    bodies: list[str] = []
    for chunk in chunks:
        body = rendered("\n".join([header, *chunk]))
        if body in bodies:
            # 逐字相同的分条不重复发：同一页同一串读数发两遍是纯重复。
            continue
        bodies.append(body)

    total_parts = len(bodies)
    out: list[str] = []
    for index, body in enumerate(bodies):
        out.append("\n".join([*heads(first=index == 0, part_no=index + 1,
                                     parts=total_parts), body]))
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

    出口自检（2026-12-11 实机：同一页发了两次、页标题一模一样）：任何两条
    消息的正文不得逐字相同，页标题也不得重复。违反就抛
    ``GoalTableTooLongError``——宁可报错，也不发出一份带重复页的报告。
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

    seen_bodies: set[str] = set()
    seen_titles: set[str] = set()
    for message in out:
        body = message.split('\n', 1)[1] if '\n' in message else ''
        headline = message.split('\n', 1)[0]
        if body in seen_bodies:
            raise GoalTableTooLongError(
                "0球~7+ 表出现了逐字相同的两条消息；同一页不许发两遍"
            )
        seen_bodies.add(body)
        if headline in seen_titles:
            raise GoalTableTooLongError(
                f"0球~7+ 表出现了重复页标题：{headline}"
            )
        seen_titles.add(headline)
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
def infer_bucket(total_goals: int) -> str:
    """总进球数 → 分列名（`"0"`..`"6"` / `"7+"`）。负数是数据错误，直接报错。"""
    if total_goals < 0:
        raise ValueError(f"总进球数不能为负: {total_goals}")
    return "7+" if total_goals >= 7 else str(total_goals)


#: 分列名（`"0"`..`"6"` / `"7+"`）→ 表头列名（`COLS` 里的 `0球`..`6球` / `7+`）。
BUCKETS: tuple[str, ...] = ("0", "1", "2", "3", "4", "5", "6", "7+")
BUCKET_COLUMNS: dict[str, str] = dict(zip(BUCKETS, COLS))
assert list(BUCKET_COLUMNS.values()) == COLS


def bucket_column(bucket: str) -> str:
    """分列名 → 表头列名；未登记的桶直接报错，不猜。"""
    try:
        return BUCKET_COLUMNS[bucket]
    except KeyError:
        raise ValueError(f"未登记的分列: {bucket!r}（只有 {BUCKETS}）") from None


def _bucket_of_total(total: int) -> str:
    return bucket_column(infer_bucket(total))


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
    """比分键归一：冒号写法（半角/全角）与带空格的连字符一律归一成连字符。

    `used`（对外报「比分=N项」的那个数）必须按**归一后的键**去重。市均页给
    冒号写法、竞彩给连字符写法，不归一就会被当成两个不同比分，同一份数据里
    同一个比分被数两遍（线上日志里出现过的重复计数就是这么来的）。只统一
    写法，不合并不同比分，也不改任何赔率。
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
        以列名或列序号为键的 dict。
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


# ------------------------------------------------- 0球~7+ 分列聚合（新表结构）
OutcomeSide = Literal["胜", "平", "负"]

#: 方向 → 表里的数据键前缀（`胜` 的两行是 `win_score` / `win_odds`）。
SIDE_PREFIX: dict[str, str] = {"胜": "win", "平": "draw", "负": "lose"}


@dataclass(frozen=True)
class GoalBucketScoreOdds:
    """一个「比分 + 赔率」项及其分列归属。

    这是 ``build_goals_0_to_7plus_table`` 的输入单元（2026-12-11 用户给的
    0球~7+ 均赔/比分表实现）。``side`` / ``total_goals`` / ``bucket`` 由构造
    入口 ``goal_bucket_score_odds`` 用仓库里**已有**的判据推出：
    ``blade_deepseek_pipeline._score_wdl``（方向）与 ``score_goals`` /
    ``infer_bucket``（进球数与分列）。本模块**不另立**任何「比分 → 方向」的
    写死表——那会是第二套方向判据，和管线漂了也没人发现。
    """

    score: str
    side: OutcomeSide
    total_goals: int
    odds: float
    bucket: str

    @property
    def is_valid(self) -> bool:
        """有效项：赔率有限且 > 1、进球数非负。

        > 1 而不是 > 0：赔率不可能 ≤1，那种值只是「没报价」的占位，把它当
        赔率累加会把「缺」算成「有个真实的价」。不合格的项整项跳过，分子
        分母都不进。
        """
        try:
            odds = float(self.odds)
        except (TypeError, ValueError, OverflowError):
            return False
        return math.isfinite(odds) and odds > 1.0 and int(self.total_goals) >= 0


def goal_bucket_score_odds(
    score: Any, odds: Any, side: str | None = None
) -> GoalBucketScoreOdds:
    """按仓库既有判据构造一项：方向走 ``_score_wdl``，分列走 ``score_goals``。

    ``side`` 允许调用方显式传入，但**必须**与 ``_score_wdl`` 的判定一致——
    拿一个自己的方向表去覆盖管线的判据，等于同一场比赛有两套方向。
    """
    text = clean_cell_text(score)
    goals = score_goals(text)
    if goals is None:
        raise GoalTableDataError(f"不是可归列的比分: {score!r}")
    derived = _score_wdl(text)
    if side is not None and derived and str(side) != derived:
        raise GoalTableDataError(
            f"比分 {text!r} 的方向应为 {derived}（管线判据），收到 {side!r}"
        )
    resolved = str(side or derived or "")
    if resolved not in SIDE_PREFIX:
        raise GoalTableDataError(f"比分 {text!r} 无法判定方向（需要显式传入胜/平/负）")
    try:
        value = float(odds)
    except (TypeError, ValueError, OverflowError):
        value = float("nan")
    return GoalBucketScoreOdds(
        score=text,
        side=resolved,  # type: ignore[arg-type]
        total_goals=goals,
        odds=value,
        bucket=infer_bucket(goals),
    )


def _item_column(item: GoalBucketScoreOdds) -> str:
    """一项落在哪一列：以**比分本身**为准，声明与事实不符就报错。

    「其它」三项的进球数按 7 计（``score_goals``），所以它们只能落在 `7+`。
    谁把它声明成 `0` 或 `1` 都会在这里被拦下——列归属不能靠调用方自觉。
    """
    facts = score_goals(item.score)
    if facts is None:
        raise GoalTableDataError(f"不是可归列的比分: {item.score!r}")
    truth = infer_bucket(facts)
    declared = str(item.bucket or "")
    if declared and declared != truth:
        raise GoalTableDataError(
            f"比分 {item.score!r} 属于 {truth} 分列，声明成了 {declared}"
        )
    if int(item.total_goals) != facts:
        raise GoalTableDataError(
            f"比分 {item.score!r} 是 {facts} 球，声明成了 {item.total_goals}"
        )
    if item.side not in SIDE_PREFIX:
        raise GoalTableDataError(f"未知方向: {item.side!r}")
    return bucket_column(truth)


def goal_table_data_from_items(
    items: Iterable[GoalBucketScoreOdds],
    total_goals_avg_odds: Any = None,
) -> dict[str, Any]:
    """把分列项铺成 7 键 data（``build_goal_table_lines`` 的输入）。

    这是「同一份数据的两种渲染」的**唯一**装配点：等宽表与 Markdown 表都从
    这里拿到同样的 7 个键，因此 ``赔率总和`` / ``除数分母`` / ``球均赔`` 三行
    两边必然逐字相同——不存在「一边有汇总行、另一边没有」。
    """
    data: dict[str, dict[str, str]] = {key: {} for key in DATA_KEYS}
    avg_src = total_goals_avg_odds if isinstance(total_goals_avg_odds, Mapping) else {}
    data["avg"] = {col: "-" for col in COLS}
    for raw_key, raw_val in avg_src.items():
        col = _bucket_key(raw_key)
        odd = _odd_value(raw_val)
        if col and odd is not None:
            data["avg"][col] = f"{odd:.2f}"

    grouped: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for item in items:
        if not item.is_valid:
            continue
        column = _item_column(item)
        grouped.setdefault((item.side, column), []).append(
            (float(item.odds), clean_cell_text(item.score))
        )
    for side, prefix in SIDE_PREFIX.items():
        for col in COLS:
            picks = sorted(grouped.get((side, col), []), key=lambda kv: (kv[0], kv[1]))
            if not picks:
                data[f"{prefix}_score"][col] = "-"
                data[f"{prefix}_odds"][col] = "-"
                continue
            data[f"{prefix}_score"][col] = " ".join(label for _odd, label in picks)
            # 赔率按**未舍入原值**存：舍入只发生在渲染（``_odds_cell_text``）。
            # 存成 2 位小数会把「读者看到的数」当成「参与计算的数」，一列几项
            # 累加后就会与表上印的总和对不上。
            data[f"{prefix}_odds"][col] = " ".join(
                f"{odd!r}" for odd, _label in picks
            )
    return data


def _side_cell(
    valid: Mapping[str, Mapping[Any, Any]], prefix: str, column: str
) -> str:
    """一格 `比分(赔率)`：比分与括号里的赔率按位置一一对应；缺就 `—`。

    多值用 ` / ` 分隔（与表格其余部分同一写法），赔率各自保留两位小数。
    """
    scores = _tokens(valid[f"{prefix}_score"].get(column))
    odds = _tokens(valid[f"{prefix}_odds"].get(column))
    pairs = [
        (score, value)
        for score, value in (
            (s, _odds_token(o)) for s, o in zip(scores, odds)
        )
        if value is not None
    ]
    if not pairs:
        return GRID_EMPTY
    return (
        " / ".join(score for score, _value in pairs)
        + " ("
        + " / ".join(f"{value:.2f}" for _score, value in pairs)
        + ")"
    )


def build_goals_0_to_7plus_table(
    items: Iterable[GoalBucketScoreOdds],
) -> dict[str, dict[str, Any]]:
    """0球~7+ 分列聚合：每列的 `赔率总和` / `除数分母` / `球均赔` 与三向文本。

    **分母口径只有一套**（`column_goals`）：该列所有有赔率的比分各自主客进球
    之和的总和；`0球` 固定 ``ZERO_BALL_DIVISOR``；「其它」按 7 计。``球均赔``
    由 ``column_summary`` 现算，和 ``column_ball_mean`` 走的是同一个内部实现，
    不是第二遍除法。

    缺赔的格子既不进分子也不进分母，因此也不会被写成 `0.00`：整列没有有效项
    时三个汇总值都是 ``None``，渲染成 `—`。
    """
    materialized = list(items)
    valid = validate_goal_table_data(goal_table_data_from_items(materialized))
    table: dict[str, dict[str, Any]] = {}
    for bucket in BUCKETS:
        column = bucket_column(bucket)
        summary = column_summary(valid, column)
        table[bucket] = {
            "bucket": bucket,
            "column": column,
            "count": summary["count"],
            "odds_sum": summary["odds_sum"],
            "divisor": summary["divisor"],
            "ball_mean": summary["ball_mean"],
            "win_text": _side_cell(valid, "win", column),
            "draw_text": _side_cell(valid, "draw", column),
            "loss_text": _side_cell(valid, "lose", column),
        }
    return table


#: Markdown 表的行标签（顺序固定；`球均赔` 永远最后一行）。
MARKDOWN_ROW_LABELS: tuple[tuple[str, str], ...] = (
    ("【胜】比分(赔率)", "win_text"),
    ("【平】比分(赔率)", "draw_text"),
    ("【负】比分(赔率)", "loss_text"),
    (ODDS_SUM_LABEL, "odds_sum"),
    (DIVISOR_LABEL, "divisor"),
    (BALL_MEAN_LABEL, "ball_mean"),
)


def _markdown_cell(table: Mapping[str, Mapping[str, Any]], bucket: str, key: str) -> str:
    """Markdown 表的一格：2 位小数；分母是整数；缺值 `—`。"""
    value = table[bucket][key]
    if value is None:
        return GRID_EMPTY
    if key == "ball_mean":
        return f"{float(value):.2f}"
    if key == "odds_sum":
        return f"{float(value):.2f}"
    if key == "divisor":
        return str(int(value))
    return str(value)


def build_goals_table_grid(
    table: Mapping[str, Mapping[str, Any]], bucket_slice: Sequence[str]
) -> list[list[str]]:
    """Markdown 表的**网格**（未补空格）：表头 + 六行，与等宽表同源。

    表头是 `指标 / 方向` + 列名（`7+` 写作 `7+球(按7计)`，与已发布版式一致）。
    """
    buckets = list(bucket_slice)
    for bucket in buckets:
        if bucket not in BUCKETS:
            raise ValueError(f"未登记的分列: {bucket!r}（只有 {BUCKETS}）")
    header = ["指标 / 方向", *[
        "7+球(按7计)" if bucket == "7+" else bucket_column(bucket) for bucket in buckets
    ]]
    rows: list[list[str]] = [header]
    for label, key in MARKDOWN_ROW_LABELS:
        rows.append([label, *[_markdown_cell(table, bucket, key) for bucket in buckets]])
    return rows


def render_goals_table_markdown(
    table: Mapping[str, Mapping[str, Any]], bucket_slice: Sequence[str]
) -> str:
    """把分列聚合渲染成**对齐的** Markdown 表（同一组列宽，靠 `build_grid_lines`）。

    Markdown 表与等宽表是同一份数据的两种渲染，所以：
      * 六行内容与 ``build_goal_table_lines`` 逐字同源（都出自 ``column_summary``）；
      * 列宽由 ``build_grid_lines`` 现算，分隔行按**同一组宽度**补 `-`，
        所以两种渲染的 `|` 落在同一组显示列上；
      * 表内不出现任何拉丁字母（列名 `7+球(按7计)` 的 `7+` 是数字符号）。
    """
    grid = build_goals_table_grid(table, bucket_slice)
    ncols = len(grid[0]) - 1
    longest = max(_display_width(cell) for row in grid for cell in row)
    head_width = max(LABEL_MIN_WIDTH, _display_width("指标 / 方向"))
    col_width = max(CELL_MIN_WIDTH, longest + 2)
    lines = build_grid_lines(
        None, grid,
        aligns=["left"] + ["center"] * ncols,
        min_widths=[head_width, *([col_width] * ncols)],
    )
    widths = [_display_width(segment) for segment in lines[0].split("|")[1:-1]]
    separator = "|" + "|".join("-" * max(3, width) for width in widths) + "|"
    return "\n".join([lines[0], separator, *lines[1:]])


def build_goals_0_to_7plus_markdown(items: Iterable[GoalBucketScoreOdds]) -> str:
    """0球~7+ 全 8 列 Markdown 表（一页装下；要分页用 ``render_goals_table_markdown``）。"""
    return render_goals_table_markdown(build_goals_0_to_7plus_table(items), BUCKETS)


# ------------------------------------------------------------------- 报告段落
def compact_note(data: Any) -> str | None:
    """窄屏压缩说明。示例数字取自**当前数据**里相邻两档的球均赔，不写死。

    为什么不能写死：写死的示例赔率与场次无关，长期留在报告里会被读成「这场的
    数」。这里取本场实际相邻两列中 `球均赔` 最接近的一对——它正是压缩要保护的
    那一对（压成 1 位小数就会撞成同一个数）。

    只挑**两位小数下确实还能区分**的一对：连两位小数都撞在一起时，这句话说
    「仍可区分」就是假的，所以那一对不算。没有任何相邻两列满足条件时返回
    ``None``，调用方据此**不输出这一句**，而不是换成另一组假数字。
    """
    valid = validate_goal_table_data(data)
    means = [
        (column, column_ball_mean(valid, column)) for column in COLS
    ]
    pairs: list[tuple[float, str, float, str, float]] = []
    for index in range(len(means) - 1):
        left_col, left = means[index]
        right_col, right = means[index + 1]
        if left is None or right is None or left == right:
            continue
        if f"{left:.2f}" == f"{right:.2f}":
            # 两位小数下已经撞值：这一对证明不了「压缩后仍可区分」。
            continue
        pairs.append((abs(left - right), left_col, left, right_col, right))
    if not pairs:
        return None
    _diff, left_col, left, right_col, right = min(pairs)
    return (
        "窄屏压缩：赔率保留≤2位小数（相邻"
        f"{left_col}/{right_col} 两档球均赔 {left:.2f} / {right:.2f} 仍可区分）"
    )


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
        # 压缩说明里的示例数字来自本场数据（无数据时不出现），不写死任何比分/赔率。
        note = compact_note(data)
        if note:
            notes.append(note)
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
