"""TG 报告面的两条硬规矩，各有一份**可复算**的实现：

  1. **禁英文**：除队名本身（含拉丁字母的队名，如 `Man City`）与固定抬头里的
     `vs` 之外，报告正文不得出现任何拉丁字母令牌——缩写、字段名、变量名、
     英文小标题、英文括号说明都不行。
  2. **上下左右对齐**：每一行显示宽度相等（中文/全角按 2 列，**组合符按 0 列**），
     每个列分隔符 `|` 落在同一显示列上；表格必须在等宽块内（HTML 走 `<pre>`）。

三条设计约束（都是踩过的坑，不是偏好）：

* **宽度函数在本模块独立实现**，不 import 被测渲染器的 `_display_width`。
  拿被测方的度量当判据，把它换成 `len` 时两侧一起变，守卫永远绿——这是
  `tests/test_matrix_grid_pagination.py` 里已经写过一遍的教训。
* **队名必须先挖掉再扫**，而不是「发现英文就看它是不是队名」。`Man City 主胜`
  要放行、`Man City win` 要判红：逐令牌豁免做不到这件事（`City` 是队名、
  `win` 不是），必须先做最长匹配整段挖除，再在**剩余文本**上抓令牌。
* **对齐判据按「连续同列数的行」分组**。一个 `<pre>` 里可以合法地有多张表，
  但两张列数不同的相邻表必须各自成块——分组按 `|` 个数，不按宽度：用宽度
  定义表，等于用待验证的性质去划分验证范围。
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

#: 队名白名单的唯一出处（中文正名 -> 拉丁别名列表）。
TEAM_MAP_PATH = ROOT / 'knowledge_base' / 'team_name_map.json'

#: 抬头里的固定分隔词（用户 2026-11-28 批准的格式：`[周X 00X] 队名 vs 队名 时间`）。
#: 只在**抬头行**放行，正文其它位置出现仍判红。
TITLE_SEPARATOR = 'vs'

#: 产品名/段标识：历史白名单里只放过 `DeepSeek`，因为段标题曾写作
#: `🧠【DeepSeek 数据分析研判报告】`。2026-12-12 起段标题已按「报告面除队名外
#: 全中文」改成 `🧠【数据分析研判报告】`（`JUDGMENT_SHELL_MARKER` 同步改），
#: 所以白名单**清空**：报告面上再出现任何拉丁令牌（含品牌名）都要判红。
PRODUCT_NAMES: frozenset[str] = frozenset()

#: 抬头形态：`[周五006] 队名 vs 队名 2026-12-11 03:00`。
_TITLE_RE = re.compile(r'^\[周[一二三四五六日天]\s*\d{3}\].+?\svs\s.+?\s\d{4}-\d{2}-\d{2}\s\d{2}:\d{2}\s*$')

#: 拉丁令牌：字母开头，可带数字/下划线/点分（`P_hot`、`S_draw,prot` 的 `prot`、
#: `hot_minus_short` 的 `hot`）。单字母也算——旧写法「候选A / 候选B」里那个
#: 裸字母就是要抓的形态（现已中文化成「候选一／候选二」，见
#: `tests/test_tg_text_guards.py::test_legacy_candidate_letter_suffix_is_flagged`，
#: 那条用例把这里说的坏样张真的喂进去）。
_LATIN_TOKEN_RE = re.compile(r'[A-Za-z][A-Za-z0-9_]*(?:\.[0-9]+)?')

#: HTML 标记（渲染器出口的包装），不是正文。剥离后再扫。
_TAG_RE = re.compile(r'</?(?:pre|b|i|u|s|code|br)\b[^>]*>', re.IGNORECASE)


def display_width(text: Any) -> int:
    """终端显示宽度：CJK 全角 2 列，组合符 **0 列**，其余 1 列。

    **独立实现**：不调用渲染器的宽度函数（见模块 docstring）。
    组合符必须记 0：`N̄`（`N` + U+0304）在终端里只占 `N` 那一列，按 1 列算
    会让整行比同表其它行多 1 列、`|` 全部错位——这正是 r23 实测到的那一处。
    """
    total = 0
    for ch in str(text if text is not None else ''):
        if unicodedata.combining(ch):
            continue
        total += 2 if unicodedata.east_asian_width(ch) in 'WF' else 1
    return total


# --------------------------------------------------------------------------- #
# 队名白名单
# --------------------------------------------------------------------------- #
_TEAM_NAMES: tuple[str, ...] | None = None


def _short_forms(alias: str) -> set[str]:
    """从拉丁队名派生**简称**（`Manchester City` → `Man City`、`Bayern München` → `Bayern`）。

    为什么要派生而不是让人手抄一份简称表：用户明确要求 `Man City` 这种写法必须放行
    （队名本身含英文字母就是白名单），而 `knowledge_base/team_name_map.json` 里只存
    正名 `Manchester City`。人手维护第二份简称表必然漂移；这里按两条**确定性**规则
    从正名生成，规则本身的边界写死在下面：

      * 多词名：首词截到 ≥3 字符 + 其余词原样（`Man City`、`Manch City`）；
      * 多词名的首词本身 ≥5 字符时，整体也放行（`Bayern`、`Manchester`）。

    两条规则都要求「其余词逐字相同」，所以它不会把任意英文词放行：`City win` 里
    `win` 仍然不在白名单里，会被判红（这正是用户要的）。
    """
    text = str(alias or '').strip()
    if not text:
        return set()
    words = text.split()
    out: set[str] = set()
    if len(words) < 2:
        return out
    head, rest = words[0], ' '.join(words[1:])
    for cut in range(3, len(head) + 1):
        out.add(f'{head[:cut]} {rest}')
    if len(head) >= 5:
        out.add(head)
    return out


def team_names() -> tuple[str, ...]:
    """队名白名单：`team_name_map.json` 的中文正名 + 拉丁别名 + 派生简称（长名优先）。"""
    global _TEAM_NAMES
    if _TEAM_NAMES is None:
        data = json.loads(TEAM_MAP_PATH.read_text(encoding='utf-8'))
        names: set[str] = set()
        for chinese, aliases in (data.get('teams') or {}).items():
            if chinese:
                names.add(str(chinese).strip())
            for alias in aliases or []:
                alias = str(alias or '').strip()
                if alias:
                    names.add(alias)
                    names.update(_short_forms(alias))
        _TEAM_NAMES = tuple(sorted((n for n in names if n), key=len, reverse=True))
    return _TEAM_NAMES


def title_names(title_line: Any) -> tuple[str, str]:
    """从抬头行切出两支球队名；不是抬头就返回两个空串。

    `[周五006] Man City vs Real Madrid 2026-12-11 03:00` → `('Man City', 'Real Madrid')`
    """
    text = str(title_line or '').strip()
    if not _TITLE_RE.match(text):
        return '', ''
    body = text.split(']', 1)[1].strip() if ']' in text else text
    body = re.sub(r'\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s*$', '', body).strip()
    parts = re.split(r'\s+vs\s+', body, maxsplit=1)
    if len(parts) != 2:
        return '', ''
    return parts[0].strip(), parts[1].strip()


def _whitelist_for(extra_names: Iterable[Any]) -> tuple[str, ...]:
    names = set(team_names()) | set(PRODUCT_NAMES)
    for name in extra_names:
        text = str(name or '').strip()
        if text:
            names.add(text)
    return tuple(sorted(names, key=len, reverse=True))


def _mask_names(text: str, names: Sequence[str]) -> str:
    """把白名单里的名字整段挖掉（长名优先，拉丁名大小写不敏感）。

    挖掉的字符换成空格：行号与列位置不变，剩余文本仍可按行定位。
    """
    out = text
    for name in names:
        if not name or name not in out and name.lower() not in out.lower():
            continue
        pattern = re.compile(re.escape(name), re.IGNORECASE if name.isascii() else 0)
        out = pattern.sub(' ' * len(name), out)
    return out


def latin_tokens(text: Any, *, extra_names: Iterable[Any] = (),
                 allow_title_separator: bool = True) -> list[tuple[int, str]]:
    """报告文本里**不在白名单**的拉丁令牌，逐条给 `(行号, 令牌)`。

    * `extra_names`：调用方补充的白名单（本场两队名等）；
    * 抬头行额外放行 `vs`（`allow_title_separator`）；
    * 行号 1 起算，按 `\\n` 切。
    """
    names = _whitelist_for(extra_names)
    findings: list[tuple[int, str]] = []
    for line_no, raw in enumerate(str(text if text is not None else '').split('\n'), 1):
        line = _TAG_RE.sub('', raw)
        if allow_title_separator and _TITLE_RE.match(line.strip()):
            line = re.sub(r'\svs\s', '  ', line, count=1)
        # 用户指定的用量行保留产品名，只放行这一句，不放行正文里的其它拉丁词。
        if line.strip() in ('本场已用 API-Football', '本场未用 API-Football，分析无效'):
            line = line.replace('API-Football', ' ' * len('API-Football'))
        masked = _mask_names(line, names)
        for match in _LATIN_TOKEN_RE.finditer(masked):
            findings.append((line_no, match.group(0)))
    return findings


def english_report(text: Any) -> list[str]:
    """`latin_tokens` 的报错文案：每条带行号与令牌，供断言直接打印。"""
    return [f'第 {line} 行: {token}' for line, token in latin_tokens(text)]


def assert_no_english(text: Any, *, label: str = 'TG 报告',
                      extra_names: Iterable[Any] = (),
                      allow_title_separator: bool = True) -> None:
    """非空即失败，打印**令牌与行号**（不打印整份正文）。"""
    findings = latin_tokens(
        text, extra_names=extra_names, allow_title_separator=allow_title_separator,
    )
    if findings:
        detail = '；'.join(f'第 {line} 行: {token}' for line, token in findings)
        raise AssertionError(f'{label} 出现队名以外的拉丁令牌 {len(findings)} 处：{detail}')


# --------------------------------------------------------------------------- #
# 网格对齐
# --------------------------------------------------------------------------- #
GRID_SEP = '|'


def _grid_rows(text: str) -> list[str]:
    """一行算不算网格行：以 `|` 开头且至少 3 个 `|`（≥2 列）。

    **不要求以 `|` 收尾**：以 `|` 开头却没收尾的行是「残行」，它属于这张表，
    必须参与对齐判定（见 `grid_tables`）。
    """
    stripped = text.strip()
    return [stripped] if stripped.startswith(GRID_SEP) and stripped.count(GRID_SEP) >= 3 else []


def grid_tables(text: Any) -> list[list[str]]:
    """把文本切成网格表：**连续**的网格行算一张表（按位置切，不按列数切）。

    为什么**不按列数**分组：列数是一个「待验证的性质」，用它划分验证范围，
    缺一个 `|` 的行就会被切进另一张表、各自「等宽」，守卫反而全绿——这正是
    仓库里 `grid_blocks` 注释记下的那条教训（`tests/test_matrix_grid_pagination.py`）。
    所以这里按位置切：一段连续网格行就是一张表，列数不齐由 `alignment_report`
    报成差异，而不是悄悄另开一张。

    「残行」也算网格行：一行以 `|` 开头却没收尾（被裁短、多打一格），仍然是
    这张表的一行——跳过它就是免检。
    """
    tables: list[list[str]] = []
    current: list[str] = []
    # `<pre>` / `</pre>` 是**块边界**：渲染器把一个 `<pre>` 包一张表，两个相邻的
    # `<pre>` 之间没有任何散文行，若只按「连续网格行」切，两张宽度不同的表会被
    # 并成一张而互相报错。这里把标签本身当换行，边界就回到「位置」上。
    expanded = re.sub(r'</?pre\b[^>]*>', '\n', str(text if text is not None else ''))
    for raw in expanded.split('\n'):
        stripped = raw.strip()
        if not stripped.startswith(GRID_SEP) or stripped.count(GRID_SEP) < 3:
            if current:
                tables.append(current)
            current = []
            continue
        current.append(stripped)
    if current:
        tables.append(current)
    return tables


def pipe_columns(line: str) -> tuple[int, ...]:
    """这一行每个 `|` 所在的显示列。"""
    return tuple(display_width(line[:i]) for i, ch in enumerate(line) if ch == GRID_SEP)


def alignment_report(text: Any) -> dict[str, Any]:
    """逐表量行宽与 `|` 列，返回不齐的表与差异列。

    结构：`{'aligned': bool, 'tables': [{'index', 'rows', 'widths', 'width',
    'pipe_ok', 'mismatches': [{'row', 'delta', 'line'}], 'pipe_mismatches': [...]}]}`
    """
    tables = grid_tables(text)
    out: list[dict[str, Any]] = []
    all_ok = True
    for index, table in enumerate(tables):
        widths = [display_width(line) for line in table]
        base = max(widths) if widths else 0
        mismatches = [
            {'row': row_no, 'delta': width - base, 'line': line}
            for row_no, (line, width) in enumerate(zip(table, widths), 1)
            if width != base
        ]
        # 多数行所在的列位置就是「应该在哪」——差异行的期望值从这里取，
        # 报错才能说清「偏了几列」，而不是只丢一串数字。
        pipe_base = Counter(
            pipe_columns(line) for line in table
        ).most_common(1)[0][0] if table else ()
        pipe_mismatches = [
            {'row': row_no, 'line': line, 'columns': pipe_columns(line)}
            for row_no, line in enumerate(table, 1)
            if pipe_columns(line) != pipe_base
        ]
        ok = not mismatches and not pipe_mismatches
        all_ok = all_ok and ok
        out.append({
            'index': index, 'rows': len(table), 'widths': sorted(set(widths)),
            'width': base, 'pipe_ok': not pipe_mismatches,
            'expected_pipes': pipe_base,
            'mismatches': mismatches, 'pipe_mismatches': pipe_mismatches,
        })
    if not out:
        return {'aligned': False, 'reason': '报告里没有任何网格行', 'tables': []}
    return {'aligned': all_ok, 'tables': out}


def assert_report_aligned(text: Any, *, label: str = 'TG 报告') -> dict[str, Any]:
    """每一张网格表：行宽一个值、`|` 逐行同列。不满足就抛错并**打印差异列**。"""
    report = alignment_report(text)
    if report.get('aligned'):
        return report
    if report.get('reason'):
        raise AssertionError(f'{label} {report["reason"]}')
    lines: list[str] = []
    for table in report['tables']:
        if not table['mismatches'] and not table['pipe_mismatches']:
            continue
        lines.append(
            f'第 {table["index"] + 1} 张表（{table["rows"]} 行）行宽 {table["widths"]}'
            f'，基准 {table["width"]}'
        )
        for item in table['mismatches'][:6]:
            lines.append(f'  第 {item["row"]} 行差 {item["delta"]:+d} 列: {item["line"]}')
        expected = table.get('expected_pipes') or []
        for item in table['pipe_mismatches'][:6]:
            lines.append(
                f'  第 {item["row"]} 行 `|` 落在 {list(item["columns"])}'
                f'（该表多数行是 {list(expected)}）: {item["line"]}'
            )
    raise AssertionError(f'{label} 网格未对齐：\n' + '\n'.join(lines))


# --------------------------------------------------------------------------- #
# 分页：一页装不下就多分几页（列分组），列宽在同组页内共用
# --------------------------------------------------------------------------- #
#: 等宽块在手机上不换行，超过这个显示宽度就会被裁；到线就换页而不是压缩字号。
TG_GRID_WIDTH_BUDGET = 78

#: 页标识，与 `blade_deepseek_pipeline.PAGE_TITLE_TEMPLATE` 同一写法。
PAGE_TITLE_TEMPLATE = '{title}（{i}/{n}）'


def paginate_grid_rows(
    header: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    aligns: Sequence[str] | None = None,
    title: str = '',
    max_rows: int = 0,
    max_width: int = TG_GRID_WIDTH_BUDGET,
) -> list[str]:
    """把一张表按**行**拆成若干页：每页重挂表头，列宽在整组页内共用。

    契约（与 `tg_goal_table` 的三页同一惯例）：

      * 每页都调用 `build_grid_lines` 渲染——**不另写补位函数**；
      * 表头每页都有（`build_grid_lines` 的列名由首行自带）；
      * `min_widths` 取**整表**列宽，翻页时同一列的 `|` 落在同一显示列，
        不因为第二页某列数字变短而跳列；
      * 行一条不丢、不重复：所有页的数据行顺序拼接恰好等于原 `rows`；
      * 页标题用 `PAGE_TITLE_TEMPLATE`（`（i/n）`）；只有一页时不加页码；
      * 单行本身超过 `max_width` → 交给 `build_grid_lines` 抛错（绝不截断、
        绝不缩字号、绝不删数字）。
    """
    from blade_deepseek_pipeline import _grid_widths, build_grid_lines

    head = [str(c) for c in header]
    body = [[str(c) for c in row] for row in rows]
    align_list = list(aligns or [])
    if not body:
        grid = build_grid_lines(head, [], aligns=align_list)
        return ['\n'.join(([title] if title else []) + grid)]

    # 列宽按**整表**算一次，所有页共用：这是「翻页不跳列」的唯一来源。
    widths = _grid_widths(head, body)

    def _page(page_rows: list[list[str]]) -> list[str]:
        return build_grid_lines(
            head, page_rows, aligns=align_list, min_widths=widths,
        )

    # 一行都装不下（超宽或超预算）时先报出来，不要静默分页成一堆只有表头的页。
    single = _page([body[0]])
    widest = max((display_width(line) for line in single), default=0)
    if max_width and widest > max_width:
        raise ValueError(
            f'表宽 {widest} 超过单页预算 {max_width}，拒绝压缩/截断；'
            '需要改版式（删列、拆列）而不是缩字号'
        )

    per_page = int(max_rows or 0)
    if per_page <= 0:
        # 未指定行数上限：整表一页。调用方要分页时显式给 `max_rows`。
        per_page = len(body)

    pages = [body[i:i + per_page] for i in range(0, len(body), per_page)]

    def _assemble(page_no: int, total: int, page_rows: list[list[str]]) -> str:
        head_line = (
            PAGE_TITLE_TEMPLATE.format(title=title, i=page_no, n=total)
            if title and total > 1 else title
        )
        grid = _page(page_rows)
        return '\n'.join(([head_line] if head_line else []) + grid)

    total = len(pages)
    return [_assemble(page_no, total, page_rows)
            for page_no, page_rows in enumerate(pages, 1)]


# --------------------------------------------------------------------------- #
# 小数位：报告面一律 2 位（缺值仍是 `—`／`未定`，绝不 0.00）
# --------------------------------------------------------------------------- #
#: 缺值标记：这些值**不许**被格式化成 `0.00`。
MISSING_MARKS = ('—', '-', '未定', '无', '未形成', '不适用')


def fmt_num(value: Any, *, digits: int = 2, signed: bool = False) -> str:
    """报告面数值：定点 2 位；`None`/非有限值写「未定」，**不写 0.00**。

    只负责**显示**：传入的必须是未舍入的原值，判据比较不得走这里
    （`round` 之后再比会改变判据，`tg_text_guard` 的变异用例就是钉这一点）。
    """
    import math

    if value is None or isinstance(value, bool):
        return '未定'
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return '未定'
    if not math.isfinite(number):
        return '未定'
    pattern = f'{{:+.{digits}f}}' if signed else f'{{:.{digits}f}}'
    return pattern.format(number)


def fmt_pct(value: Any, *, digits: int = 2) -> str:
    """百分比 2 位；缺值写「—」，不写 `0.00%`。"""
    import math

    if value is None:
        return '—'
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return '—'
    if math.isnan(number) or math.isinf(number):
        return '—'
    return f'{number:.{digits}f}%'
