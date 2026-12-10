"""全仓矩阵「等宽网格 + 自动分页」的守卫与反向验证。

用户 2026-11-29 的两条硬要求：

  > 在TG报告中所有矩阵统一采用等宽对齐、自动分页展示

拆成三件可判定的事：

  1. **等宽**：每张矩阵的网格行（`|` 分隔）显示宽度集合恰好一个元素，
     且 `|` 逐行落在同一显示列。判据是 `_display_width`（中文/全角算 2 列），
     **不是 `len`**——按 `len` 算的话 `| 胜其它 |` 与 `| 1-0 |` 被当成差 3 列。
  2. **自动分页**：超长矩阵按**整行**切、每页重挂表头、每页带 `（i/n）`、
     页间与段首段尾各一个 `\\x0c`。短矩阵**不分页**。
  3. **固定两页的表不受影响**：0球~7+ 表与市均前15/16 是版式契约
     （列不同、语义不同），页码仍是 `1/2`、`2/2`，不许改成自动分页。

## 为什么等宽守卫要自己实现宽度函数

上一轮踩过的坑：对齐测试拿被测渲染器的 `_display_width` 当标尺，把它换成
`len` 时两侧一起变，永远绿。所以本文件 `_w()` 是**独立实现**，不 import
渲染器的任何宽度函数。`grid_widths` / `assert_grid_aligned` 是**被守卫的
产品代码**（装配侧也用它），所以测试对它们只能验「输入错时确实抛错」，
不能拿它们当判据本身。

## 每条守卫都配一条反向验证

反向验证的做法与 `test_matrix_conciseness_reverts.py` 一致：把模块源码里
某一处改坏，重新 exec 成一个模块，再在它上面跑同一条守卫，断言**变红**。
「守卫绿」和「守卫有牙」是两件事，这里逐条证明后者。
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util as _ilu
import io
import sys
import types
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    tgt = importlib.import_module('tg_goal_table')

DSA = pipe.DeepSeekAnalyzer
MODULE = ROOT / 'blade_deepseek_pipeline.py'


def _first_meaningful_line(text: str) -> str:
    """第一条非空行。分页符切出来的块可能以换行开头，那不是「第一行」。"""
    for line in text.splitlines():
        if line.strip():
            return line
    return ''


def _w(text: str) -> int:
    """独立实现的显示宽度：CJK 全角 2 列，其余 1 列。**不使用 `len`。**"""
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _pipe_cols(line: str) -> tuple[int, ...]:
    """这一行每个 `|` 所在的显示列。"""
    return tuple(_w(line[:i]) for i, ch in enumerate(line) if ch == '|')


# --------------------------------------------------------------------------- #
# 夹具：一份真实形态的 31 全表（市均与竞彩都给全，市短/市热两侧都有项）
# --------------------------------------------------------------------------- #
MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07, '5-0': 80.0, '5-1': 70.0, '5-2': 88.0,
    '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}
HOT = ['3-2', '1-1', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3', '负其它']
SHORT = ['1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1', '4-2', '胜其它',
         '0-0', '3-3', '平其它', '0-1', '2-4']


def _pack() -> dict:
    jc = dict(MARKET)
    for i, score in enumerate(HOT):
        jc[score] = round(MARKET[score] - (i + 1) * 0.5, 2)
    for i, score in enumerate(SHORT):
        jc[score] = round(MARKET[score] + (i + 1) * 0.5, 2)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=MARKET,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in MARKET},
    )


#: 每一张矩阵段 → 渲染器。键是段标题，值是零参可调用。
#:
#: `市热矩阵` 自 2026-12-06 起不进 TG 报告（用户要求整段关闭，装配点已删），
#: 但渲染器本体保留，这里继续直调它做版式/口径校验；「报告里不得出现」
#: 由 `tests/test_score_book_terminology.py::test_closed_market_hot_matrix_section_renderers_are_unassembled`
#: 单独钉住。
MATRIX_SECTIONS: dict[str, object] = {
    '市均***竞彩对比表': lambda p: DSA.format_market_vs_jingcai_odds_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市短比分矩阵': lambda p: DSA.format_short_score_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市热矩阵': lambda p: DSA.format_mkt_hot_wdl_matrix_tg_lines(p),
    '市热·胜平负比分矩阵': lambda p: DSA.format_jingcai_hot_wdl_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市均前15·进球赔率矩阵': lambda p: DSA.format_market_goal_top_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
}


def _tables(lines: list[str]) -> list[list[str]]:
    """段内每一张网格：**连续的**含 `|` 行（散文行切开）。

    与产品代码 `grid_blocks` 同一判据，但这里是**独立实现**——测试不能靠
    被测函数自己划分表，否则改坏它时两侧一起变。
    """
    out: list[list[str]] = []
    for line in lines:
        if '|' not in line or not line.strip():
            out.append([])
            continue
        if out and out[-1]:
            out[-1].append(line)
        else:
            out.append([line])
    return [table for table in out if table]


def _assert_every_grid_is_aligned(lines: list[str], name: str) -> int:
    """每张表：行宽唯一、`|` 同列、首尾都是分隔符。返回表数。"""
    tables = _tables(lines)
    assert tables, f'{name}: 段内没有任何网格行'
    for index, table in enumerate(tables, 1):
        widths = {_w(line) for line in table}
        assert len(widths) == 1, (
            f'{name} 第 {index} 张表行宽不等 {sorted(widths)}；样本 '
            f'{[ln for ln in table if _w(ln) != min(widths)][:2]}'
        )
        cols = {_pipe_cols(line) for line in table}
        assert len(cols) == 1, f'{name} 第 {index} 张表 `|` 列边界不齐'
        for line in table:
            assert line.startswith('|') and line.endswith('|'), (
                f'{name}: 网格行首尾必须是分隔符 {line!r}'
            )
    return len(tables)


# --------------------------------------------------------------------------- #
# 1. 每张矩阵一条等宽守卫
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(MATRIX_SECTIONS))
def test_every_matrix_is_a_strict_equal_width_grid(name: str) -> None:
    """真实 fixture 渲染，断言每张表显示宽度唯一。"""
    lines = MATRIX_SECTIONS[name](_pack())
    assert _assert_every_grid_is_aligned(lines, name) >= 1


def test_short_and_hot_matrices_are_real_grids_not_space_padded() -> None:
    """这两段原先用 f-string 拼空格：`胜其它`（宽 6）把后面整段推歪。

    判据是「数据行以 `|` 开头、且同一列宽」——空格对齐也能做到「行宽相等」，
    但列边界会随每个字的宽度漂，读者看到的仍然是歪表。

    市热矩阵自 2026-12-06 起不进 TG 报告，但渲染器保留给引擎侧与口径测试直调，
    所以它的版式仍是契约；这里继续验它，不改断言。
    """
    pack = _pack()
    for name, render in (('市短比分矩阵', MATRIX_SECTIONS['市短比分矩阵']),
                         ('市热矩阵', MATRIX_SECTIONS['市热矩阵'])):
        lines = render(pack)
        data_rows = [ln for ln in lines if ln.startswith('|') and '比分' not in ln]
        # 市短比分矩阵是「三向各一行」（胜/平/负），市热矩阵是逐比分一行；
        # 两种形状的数据行数不同，这里只要求「至少三行 + 行宽唯一」。
        assert len(data_rows) >= 3, f'{name}: 网格数据行太少 {len(data_rows)}'
        assert len({_w(ln) for ln in data_rows}) == 1, f'{name}: 数据行宽不等'


def test_missing_values_render_as_the_shared_placeholder() -> None:
    """缺失统一 `—`（`GRID_EMPTY`），不许 `-` 与 `—` 混用。

    `-` 是「这一列没有」的歧义写法；全仓约定只有一个占位符，与 0球表一致。
    """
    lines = DSA.format_mkt_hot_wdl_matrix_tg_lines(
        {'pos_rows': [{'score': '1-1', 'market': None, 'theory': None}]},
        home='曼城', away='阿森纳',
    )
    row = next(ln for ln in lines if ln.startswith('|') and '1-1' in ln)
    assert row.count(pipe.GRID_EMPTY) == 3, row
    assert ' -' not in row and '|-' not in row, row


def test_short_matrix_missing_odds_are_named_not_zeroed() -> None:
    """缺赔的比分不进表体，只在「缺赔」行逐项点名——绝不写成 0 或 0.00。

    夹具用完整 31 表（去水口径下两侧各自归一，行数太少会退化成全边界），
    再把 `2-0` 的市均抹掉模拟缺赔。
    """
    import devig_fixtures

    import blade_deepseek_pipeline as _pipe

    order = list(_pipe.JCZQ_ODDS_ORDER)
    market = {s: round(6.0 + 0.31 * i, 4) for i, s in enumerate(order)}
    full = devig_fixtures.build(
        DSA, order, hot=['1-0'], short=['0-0', '1-1'], market=market)
    pack = {
        'rows': [
            {**row, 'market_odds_raw': None} if row.get('score') == '2-0' else row
            for row in full['rows']
        ],
    }
    lines = DSA.format_short_score_matrix_tg_lines(pack)
    missing_line = next(ln for ln in lines if '缺赔' in ln)
    assert '2-0' in missing_line, missing_line
    body = '\n'.join(ln for ln in lines if ln.startswith('|'))
    assert '2-0' not in body, body
    assert '0.00' not in body, body


# --------------------------------------------------------------------------- #
# 2. 自动分页守卫
# --------------------------------------------------------------------------- #
def _long_matrix(rows: int = 200) -> list[str]:
    """一张足够长的网格段：段标题 + 小标题 + 列头 + N 行 + 表尾。

    `rows=200` 是按**真实列宽**定的（一行约 34 显示列、字符数 34 左右），
    200 行 ≈ 6.8k 字符，必然跨过 3900 阈值分成多页。用它而不是 100 行：
    100 行只有 3.4k，刚好在阈值下面（那正是一条「不该分页」的样本）。
    """
    lines = ['市短比分矩阵', ' 曼城 对 阿森纳', f' 输入=31全表 项数={rows}']
    body = [[f'{i % 10}-{i % 7}', f'{i / 100:.2f}%', f'{i / 50:.2f}%', f'+{i / 1000:.2f}']
            for i in range(rows)]
    lines.extend(pipe.build_grid_lines(
        ['比分', '市均占比', '竞彩占比', '差(pp)'], body,
        aligns=['left', 'right', 'right', 'right'],
    ))
    lines.append('  胜平负: 胜=1(50.00%) 平=1(25.00%) 负=1(25.00%)')
    return lines


def test_long_matrix_paginates_into_multiple_pages() -> None:
    lines = _long_matrix()
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    assert len(pages) >= 2, [len(p) for p in pages]
    for page in pages:
        assert len(page) <= pipe.AUTO_PAGE_CHAR_LIMIT, len(page)


def test_every_page_repeats_the_header_row() -> None:
    lines = _long_matrix()
    header = next(ln for ln in lines if ln.startswith('|'))
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    for index, page in enumerate(pages, 1):
        grid = [ln for ln in page.splitlines() if ln.startswith('|')]
        assert grid[0] == header, f'第 {index} 页没有重挂表头'


def test_every_page_carries_its_page_number() -> None:
    lines = _long_matrix()
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    total = len(pages)
    for index, page in enumerate(pages, 1):
        head = page.splitlines()[0]
        assert f'（{index}/{total}）' in head, head
        assert head.startswith('市短比分矩阵'), head


def test_pages_join_back_to_the_original_content() -> None:
    """拼接后内容无损：去掉页标题与**第 2 页起**重挂的表头，其余逐字等于原文。

    第 1 页的表头是原文里的那一行（它前面还有 `输入=…` 小标题），所以不去。
    """
    lines = _long_matrix()
    header = next(ln for ln in lines if ln.startswith('|'))
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    assert len(pages) >= 2
    rebuilt: list[str] = []
    for index, page in enumerate(pages):
        body = page.splitlines()[1:]  # 去掉页标题
        if index > 0 and body and body[0] == header:
            body = body[1:]            # 第 2 页起重挂的表头
        rebuilt.extend(body)
    assert rebuilt == lines[1:]


def test_no_page_is_blank_and_no_row_is_cut() -> None:
    lines = _long_matrix()
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    original_rows = [ln for ln in lines[1:]]
    seen: list[str] = []
    for page in pages:
        assert page.strip(), '出现空白页'
        for row in page.splitlines()[1:]:
            if row.startswith('市短比分矩阵') or '（' in row[:20] and row.startswith('  输入='):
                continue
            seen.append(row)
    # 每个原始行都完整出现过（表头可能重复，但内容行必须逐字在场）。
    for row in original_rows:
        if row.startswith('|'):
            continue
        assert row in seen, f'行被切断或丢失: {row!r}'


# --------------------------------------------------------------------------- #
# 3. 短矩阵不分页
# --------------------------------------------------------------------------- #
def test_short_matrix_stays_one_page() -> None:
    """正常长度的矩阵仍是 1 页——防「无脑分页」。"""
    lines = MATRIX_SECTIONS['市短比分矩阵'](_pack())
    pages = pipe.paginate_grid_section(lines[0], lines[1:])
    assert len(pages) == 1, [len(p) for p in pages]
    assert '（1/' not in pages[0], '单页矩阵不该带页码'


def test_real_report_sections_stay_unpaginated_at_normal_length() -> None:
    """真实报告装配：正常长度下矩阵段里一个分页符都不该出现。"""
    pack = _pack()
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_pack=pack,
        ds_payload={'theo_mkt_31_pack': pack},
    )
    joined = '\n\n'.join(sections)
    assert '\x0c' not in joined, (
        f'正常长度的报告里出现了 {joined.count(chr(12))} 个分页符'
    )


# --------------------------------------------------------------------------- #
# 4. 固定两页的表不受影响
# --------------------------------------------------------------------------- #
SAMPLE_GOAL = {
    'avg': {'0球': '18.05', '1球': '13.70', '2球': '13.66', '3球': '13.42',
            '4球': '8.10', '5球': '9.90', '6球': '12.30', '7+': '9.12'},
    'win_score': {col: '2-1' for col in tgt.COLS},
    'win_odds': {col: '8.40' for col in tgt.COLS},
    'draw_score': {col: '1-1' for col in tgt.COLS},
    'draw_odds': {col: '6.20' for col in tgt.COLS},
    'lose_score': {col: '0-2' for col in tgt.COLS},
    'lose_odds': {col: '11.30' for col in tgt.COLS},
}


def test_goal_table_is_still_exactly_three_pages() -> None:
    """0球~7+ 表仍是恰好 3 页，页码是 `1/3`、`2/3`、`3/3`（用户 2026-12-06 要求）。"""
    messages = tgt.build_goal_table_messages_text(SAMPLE_GOAL)
    assert len(messages) == 3, [m.splitlines()[0] for m in messages]
    assert '0球~2球（1/3）' in messages[0].splitlines()[0]
    assert '3球~5球（2/3）' in messages[1].splitlines()[0]
    assert '6球~7+（3/3）' in messages[2].splitlines()[0]


def test_market_goal_top_matrix_is_still_two_fixed_pages() -> None:
    """市均前15·进球赔率矩阵仍是「第1页 / 第2页」两页版式契约。

    它和 0球~7+ 均赔/比分表是**两张表**：本轮的 3 页要求只针对 0球表
    （用户原话「均赔/比分表矩阵2页显示不完」）。市均前15 有自己的一份
    `MARKET_GOAL_PAGE_SPECS`，本轮**未改**，仍是 0-3 / 4-7+ 两页。
    """
    text = '\n'.join(DSA.format_market_goal_top_matrix_tg_lines(
        _pack(), home='曼城', away='阿森纳'))
    assert '第1页 0-3球' in text and '第2页 4-7+' in text
    # 自动分页的页码形态不该出现在这张表上。
    assert '（1/2）' not in text and '（2/2）' not in text


# --------------------------------------------------------------------------- #
# 5. 装配侧：多页矩阵的段首段尾各一个 `\x0c`，且切出来的块都平衡
# --------------------------------------------------------------------------- #
def _assemble_long_report() -> str:
    """走真实装配链路产出一份**超长**报告：31 表 200 行，必然分页。

    200 行是按真实行宽算的：一行约 55 字符，200 行 ≈ 11k，跨过 3900 阈值
    至少 3 页。120 行只有 6.6k，虽然也分页，但页数少、第 2 页起更容易刚好
    落在表头边界上，反证不够锐利。
    """
    long31 = ['📈【31项市均×竞彩对比表】',
              '  序   比分      市均          竞彩      Δ对理论  来源',
              '               赔率  占比   赔率   占比               ']
    for i in range(200):
        long31.append(f'  {i % 99:02d}  1-0     14.55 4.60%  15.05 4.19%    -6.72  澳比')
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=long31,
        ds_payload={},
        six_market_fact_tg_lines=['🔎【六盘口事实板】', '  亚盘让球：无数据（原因：结构性不可达）'],
    )
    return '\n\n'.join(sections)


def test_long_matrix_section_is_wrapped_in_page_breaks() -> None:
    """分页的段必须段首段尾各一个 `\\x0c`（#40 实测：只在页间放不够）。

    判据按分页符切报告：段首符 → 第 1 页 → 中缝符 → 第 2 页 → … → 段尾符。
    「段尾那一个」由 `_carry_page_breaks` 交给下一段开头，所以最后一个
    页尾符可能落在下一段的首字符前；两种位置都接受。
    """
    report = _assemble_long_report()
    pieces = report.split('\x0c')
    first = next(i for i, p in enumerate(pieces) if '31项市均×竞彩对比表】（1/' in p)
    # 段首符：第 1 页之前必须有一个分页符（`pieces` 的第 `first` 项之前）。
    assert first > 0, '段首缺分页符（第 1 页前面没有 \\x0c）'
    # 段内有第 2 页 → 中间必然还有一个分页符。
    second = next(i for i, p in enumerate(pieces) if '31项市均×竞彩对比表】（2/' in p)
    assert second == first + 1, f'第 2 页没有紧跟第 1 页：{first} vs {second}'
    # 段尾符：最后一页之后也要有一个分页符（下一段以 `\x0c` 开头或正文结束）。
    last_page = max(i for i, p in enumerate(pieces) if '31项市均×竞彩对比表】（' in p)
    assert last_page < len(pieces) - 1, '段尾缺分页符（最后一页后面没有 \\x0c）'


def test_page_one_carries_the_match_title_before_the_section_title() -> None:
    """抬头跟第 1 页走，不单独成一条——否则会出现只剩一行字的空消息。"""
    report = _assemble_long_report()
    first_page = next(p for p in report.split('\x0c') if '31项市均×竞彩对比表】（1/' in p)
    lines = [ln for ln in first_page.splitlines() if ln.strip()]
    assert lines[0].startswith('[周六001]'), lines[0]
    # 抬头下紧跟每场必有的 API-Football 连通行，再往下才是段标题。
    assert lines[1].startswith('API-Football：'), lines[1]
    assert '31项市均×竞彩对比表】（1/' in lines[2], lines[2]


def test_split_pages_are_balanced_and_non_empty() -> None:
    html = DSA.format_matrix_dual_prejudge_html(_assemble_long_report())
    chunks = pipe.split_tg_html_preserving_pre(html, 4096)
    assert len(chunks) >= 2
    for index, chunk in enumerate(chunks, 1):
        assert chunk.strip(), f'第 {index} 块是空白消息'
        assert '\x0c' not in chunk
        assert len(chunk) <= 4096
        assert chunk.count('<pre>') == chunk.count('</pre>'), f'第 {index} 块 <pre> 不平衡'


def test_second_page_of_a_split_matrix_starts_with_the_header() -> None:
    """第 2 页必须从表头起——列含义丢了读者就不知道那些数字是什么。

    页标题（`📈【…】（2/3）`）带 emoji，宽度不可靠，必须留在等宽块**外**；
    表头两行在块**内**的第一、二行。31 表是空格对齐表，同样在等宽块内
    （判据是「这一段是表格」，不是「这一行含 `|`」）。
    """
    html = DSA.format_matrix_dual_prejudge_html(_assemble_long_report())
    chunks = pipe.split_tg_html_preserving_pre(html, 4096)
    page2 = next((c for c in chunks if '（2/' in c and '31项市均' in c), None)
    assert page2 is not None, [_first_meaningful_line(c)[:40] for c in chunks]
    outside, sep, inside = page2.partition('<pre>')
    assert sep, f'第 2 页的表体不在等宽块里: {page2[:120]!r}'
    first_outside = [ln for ln in outside.splitlines() if ln.strip()]
    assert '（2/' in first_outside[0], first_outside[:3]
    inside_rows = [ln for ln in inside.replace('</pre>', '').splitlines() if ln.strip()]
    assert '序' in inside_rows[0] and '比分' in inside_rows[0], inside_rows[:3]
    assert '赔率' in inside_rows[1] or '占比' in inside_rows[1], inside_rows[:3]


# --------------------------------------------------------------------------- #
# 6. 反向验证：把产品代码改坏，守卫必须变红
# --------------------------------------------------------------------------- #
def _mutated(replacements: list[tuple[str, str]], name: str) -> types.ModuleType:
    source = MODULE.read_text(encoding='utf-8')
    for old, new in replacements:
        assert old in source, f'反证的锚点不存在（测试已过期）: {old!r}'
        assert source.count(old) == 1, f'反证的锚点不唯一: {old!r} × {source.count(old)}'
        source = source.replace(old, new)
    spec = _ilu.spec_from_loader(name, loader=None)
    module = _ilu.module_from_spec(spec)
    module.__file__ = str(MODULE)
    exec(compile(source, str(MODULE), 'exec'), module.__dict__)
    return module


def test_variable_width_column_turns_the_grid_guard_red() -> None:
    """把网格出口改成「每列按自身内容拼」→ 行宽不再唯一 → 守卫必须红。

    改坏点是 `build_grid_lines` 的补位：把 `_cell_fit` 换成原样返回，
    于是 `胜其它`(6) 与 `1-0`(3) 两行宽度岔开。产品守卫
    `assert_grid_aligned` 就在渲染器里，所以守卫变红的形态是**抛 ValueError**。
    """
    module = _mutated(
        [("""        return (
            GRID_SEP
            + GRID_SEP.join(
                _cell_fit(cell, widths[col], align_of[col]) for col, cell in enumerate(cells)
            )
            + GRID_SEP
        )""",
          """        return GRID_SEP + GRID_SEP.join(str(cell) for cell in cells) + GRID_SEP""")],
        'mut_var_width',
    )
    with pytest.raises(ValueError, match='行宽不唯一'):
        module.DeepSeekAnalyzer.format_short_score_matrix_tg_lines(
            _pack(), home='曼城', away='阿森纳'
        )
    # 测试自己的独立判据也要抓住同样的坏表（产品守卫若被绕过，这条仍然红）。
    broken = ['|比分|市均占比|', '|1-0|4.60%|', '|胜其它|1.42%|']
    with pytest.raises(AssertionError):
        _assert_every_grid_is_aligned(broken, 'synthetic')
    # 正品在同样输入上不抛：证明上面那条红来自改坏点，不是夹具本身有问题。
    DSA.format_short_score_matrix_tg_lines(_pack(), home='曼城', away='阿森纳')


def test_cell_padding_removed_turns_the_31_table_guard_red() -> None:
    """31 表的等宽守卫（空格对齐）也要有牙：把 `_cell_fit` 换成原样返回 → 红。"""
    module = _mutated(
        [("""    raw = str(text if text is not None else '')
    pad = width - _display_width(raw)
    if pad < 0:
        raise ValueError(
            f'单元格超宽 显示{_display_width(raw)}>{width}，拒绝截断: {raw!r}'
        )""",
          """    raw = str(text if text is not None else '')
    pad = 0
    if pad < 0:
        raise ValueError('x')""")],
        'mut_cell_fit',
    )
    with pytest.raises(ValueError, match='31 表行宽不唯一'):
        module.DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(_pack())


def test_dropping_the_repeated_header_turns_the_pagination_guard_red() -> None:
    """去掉「每页重挂表头」→ 第 2 页没有列头 → 守卫红。

    改坏的是**第 2 页起**的重挂：首张表的表头由 `header` 统一挂，
    后续网格的表头由循环补。这里把后者关掉，第 2 页就会从数据行开始。
    """
    module = _mutated(
        [("        block_head_of[block[0]] = rest[block[0]]",
          "        pass")],
        'mut_no_rehang',
    )
    # 夹具：一张短表 + 一张长表，长表必然跨页，第 2 页从长表的数据行开始。
    # 两张表**列不同**：表头必须能区分，否则「第 2 页有没有重挂表头」测不出东西。
    lines = ['🔥【两张表】', '  说明一行']
    short_table = pipe.build_grid_lines(
        ['比分', '市均占比'], [['1-0', '4.60%'], ['2-0', '3.66%']], aligns=['left', 'right'])
    body = [[f'{i % 9}-{i % 5}', f'{i / 100:.2f}%', f'+{i / 1000:.2f}'] for i in range(400)]
    long_table = pipe.build_grid_lines(
        ['比分', '市均占比', '差(pp)'], body, aligns=['left', 'right', 'right'])
    lines.extend([*short_table, '  · 定价差', *long_table])
    second_header = long_table[0]
    pages = module.paginate_grid_section(lines[0], lines[1:])
    assert len(pages) >= 2, [len(p) for p in pages]
    second_head = next(ln for ln in pages[1].splitlines()[1:] if ln.startswith('|'))
    assert second_head != second_header, f'第 2 页仍挂着表头，反证无效: {second_head!r}'
    # 正品在同一输入上必须把第二张表的表头补在第 2 页首。
    good = pipe.paginate_grid_section(lines[0], lines[1:])
    assert next(ln for ln in good[1].splitlines()[1:] if ln.startswith('|')) == second_header


def test_page_number_missing_turns_the_page_number_guard_red() -> None:
    """页标题不写页码 → 读者看不出第几页 → 守卫红。"""
    module = _mutated(
        [("PAGE_TITLE_TEMPLATE = '{title}（{i}/{n}）'", "PAGE_TITLE_TEMPLATE = '{title}'")],
        'mut_no_page_no',
    )
    lines = _long_matrix()
    pages = module.paginate_grid_section(lines[0], lines[1:])
    assert len(pages) >= 2
    assert '（1/' not in pages[0].splitlines()[0], pages[0].splitlines()[0][:40]
    good = pipe.paginate_grid_section(lines[0], lines[1:])
    assert '（1/' in good[0].splitlines()[0]


def test_paginating_a_short_matrix_turns_the_single_page_guard_red() -> None:
    """无脑分页（不看长度）→ 短矩阵也带页码 →「单页不带页码」守卫红。"""
    module = _mutated(
        [("""    # 短段：原样一条。抬头跟着它一起回去，免得调用方以为已经处理过。
    if len(full) <= cap or not body:""",
          """    # 短段：原样一条。抬头跟着它一起回去，免得调用方以为已经处理过。
    if not body:""")],
        'mut_always_split',
    )
    lines = _long_matrix(rows=4)
    pages = module.paginate_grid_section(lines[0], lines[1:])
    # 改坏后短矩阵也挂上了 `（1/1）` —— 这正是「无脑分页」的可观测后果。
    assert '（1/1）' in pages[0].splitlines()[0], pages[0].splitlines()[0]
    # 正品：同输入只有一页且**不带**页码。
    good = pipe.paginate_grid_section(lines[0], lines[1:])
    assert len(good) == 1 and '（1/' not in good[0]


def test_cutting_mid_row_turns_the_lossless_guard_red() -> None:
    """按字符数切（切在某行中间）→ 拼接不再逐字等于原文 → 无误性判据红。

    反证的形态：把第一行（表头）劈成两半，于是每一页的「表头」都只是半行，
    `test_pages_join_back_to_the_original_content` 那条「拼回去等于原文」
    的判据必然不复原。这里直接复现该判据，断言它在改坏的模块上**不成立**。
    """
    module = _mutated(
        [("""    chunks: list[list[tuple[str, str | None]]] = []
    current: list[tuple[str, str | None]] = []
    for unit in units:""",
          """    chunks: list[list[tuple[str, str | None]]] = []
    current: list[tuple[str, str | None]] = []
    if units:
        head_unit = units[0]
        units = [(head_unit[0][: len(head_unit[0]) // 2], None),
                 (head_unit[0][len(head_unit[0]) // 2:], None), *units[1:]]
    for unit in units:""")],
        'mut_cut_row',
    )
    lines = _long_matrix()
    header = next(ln for ln in lines if ln.startswith('|'))
    pages = module.paginate_grid_section(lines[0], lines[1:])
    rebuilt: list[str] = []
    for index, page in enumerate(pages):
        body = page.splitlines()[1:]
        if index > 0 and body and body[0] == header:
            body = body[1:]
        rebuilt.extend(body)
    # 正品逐字还原；改坏后还原不出来（半行表头既不是原文也不是重挂的表头）。
    assert rebuilt != lines[1:], '行被切断却仍与原文相同，反证无效'
    good = pipe.paginate_grid_section(lines[0], lines[1:])
    restored: list[str] = []
    for index, page in enumerate(good):
        body = page.splitlines()[1:]
        if index > 0 and body and body[0] == header:
            body = body[1:]
        restored.extend(body)
    assert restored == lines[1:]


def test_grid_guard_itself_has_teeth_on_a_known_bad_table() -> None:
    """`assert_grid_aligned` 的两个必红输入：宽度不一、段内没有网格。"""
    bad = ['|a|b|', '|aaaa|b|']
    with pytest.raises(ValueError):
        pipe.assert_grid_aligned('synthetic', bad)
    with pytest.raises(ValueError):
        pipe.assert_grid_aligned('synthetic', ['一段没有竖线的散文', '第二行'])
    # 正例：等宽表通过，返回宽度。
    assert pipe.assert_grid_aligned('synthetic', ['|a |b |', '|aa|b |']) == _w('|a |b |')


def test_width_judgement_is_display_width_not_len() -> None:
    """同一行按 `len` 与按显示宽度给出的宽度不同——判据必须是后者。"""
    row = '|胜其它|   1.42%|'
    assert len(row) != _w(row)
    assert _w(row) == pipe._display_width(row)


# --------------------------------------------------------------------------- #
# 7. 另外两张「矩阵」也要等宽：比分矩阵 与 两源合并矩阵
# --------------------------------------------------------------------------- #
def _score_matrix_bundle():
    import score_matrices as sm

    market = {score: 10.0 for score in sm.THIRTY_ONE_SCORES}
    market['2-1'] = 5.0
    market['1-1'] = 5.0
    jc = {score: {'odds': 4.0, 'heat_seats': 0} for score in sm.THIRTY_ONE_SCORES}
    jc['2-1'] = {'odds': 4.5, 'heat_seats': 3}
    return sm, sm.build_score_matrices('M1', market, jc)


def test_score_matrices_telegram_tables_are_equal_width() -> None:
    """【比分矩阵】只剩一张表（31 项），仍然逐表验等宽。

    15 战术池那张已按用户要求删除（2026-11-29），最低前 8 均差那张也已按
    用户要求整段删除（2026-12-06），原断言 `checked >= 3` 随之改 1——
    这不是放宽：仍然验「同一张表只有一个行宽」，判据一字未改。

    改前 `f"{score:<5s} … {odds:>7.2f}"` 逐行补空格：`胜其它`（宽 6）与
    `1-0`（3）、`Δ +36.0000` 与 `Δ +0.5000` 把同一张表切成 46/49/52/56
    四种宽度。改为 `build_grid_lines` 后每张表只有一个宽度。
    """
    sm, bundle = _score_matrix_bundle()
    pages = sm.format_matrices_telegram(bundle, max_len=100000)
    text = '\n'.join(pages)
    rows = [ln for ln in text.splitlines() if ln.startswith('|')]
    assert rows, text[:200]
    # 按「段名」切开，逐段验等宽。
    current: list[str] = []
    checked = 0
    for line in text.splitlines():
        if line.startswith('【'):
            if current:
                assert len({_w(r) for r in current}) == 1, (
                    f'{line}: 上一段行宽不唯一 {sorted({_w(r) for r in current})}'
                )
                checked += 1
                current = []
            continue
        if line.startswith('|'):
            current.append(line)
    if current:
        assert len({_w(r) for r in current}) == 1
        checked += 1
    assert checked == 1, f'应当只有 31 项这一张网格，实际验到 {checked} 张'


def test_score_matrices_grid_has_no_pipe_inside_a_header() -> None:
    """网格的列头里不许再出现 `|`：`|Δ|` 那种记号会多切一列，整行宽度立刻不对。

    缺陷形态（本轮实测）：表头写 `|Δ|`，`build_grid_lines` 把它当普通文字，
    但下游按 `|` 切格，于是表头比数据行多一格。判据逐表验——三段是三张
    列数不同的表，混在一起比格数没有意义。
    """
    sm, bundle = _score_matrix_bundle()
    text = '\n'.join(sm.format_matrices_telegram(bundle, max_len=100000))
    table: list[str] = []

    def _check(rows: list[str]) -> None:
        if not rows:
            return
        ncols = rows[0].count('|')
        for row in rows:
            assert row.count('|') == ncols, (
                f'同一张表里格数不一致（表头 {ncols} 个 `|`）: {row!r}'
            )

    for line in text.splitlines():
        if line.startswith(('【', '📊')):
            _check(table)
            table = []
            continue
        if line.startswith('|'):
            table.append(line)
    _check(table)


def test_match_data_matrix_rows_are_equal_width() -> None:
    """【两源合并数据矩阵】改前队名长短把后面每一列推歪（95 / 97 / 90）。"""
    import match_data_matrix as mdm

    matrix = {
        'rows': [
            {'order': '周六001', 'fields': {
                'home': {'value': '曼城'}, 'away': {'value': '阿森纳'},
                'league': {'value': '英超'}, 'handicap_label': {'value': '-1'},
                'asian_handicap': {'value': -0.75}, 'ou_line': {'value': 2.5},
                'odds_1x2': {'value': [1.9, 3.5, 4.1]}}},
            {'order': '周六002', 'fields': {
                'home': {'value': '麦克阿瑟FC'}, 'away': {'value': '西部联'},
                'league': {'value': '澳超'}, 'handicap_label': {'value': '-1'},
                'asian_handicap': {'value': 0.0}, 'ou_line': {'value': 3.0},
                'odds_1x2': {'value': [2.1, 3.3, 3.2]}}},
        ],
    }
    lines = mdm.format_matrix_tg_lines(matrix)
    grid = [ln for ln in lines if ln.startswith('|')]
    assert len(grid) >= 3, lines
    assert len({_w(ln) for ln in grid}) == 1, sorted({_w(ln) for ln in grid})


def test_hot_short_distribution_is_deliberately_not_a_grid() -> None:
    """「市热·市短分布」与「市热超理论专表」**不是矩阵**，不做成网格。

    理由写在这里而不是只写在报告里，因为它是一个**决定**：

      * 分布段的两行是「市热比分：1-0/胜其它/…」这种**列表**，每条的长度由
        比分个数决定（最多 20 多个）。硬做成网格要 20+ 列，Telegram 手机上
        横向必然溢出——那不是「等宽」，是把表撑破。用户要的是可读的等宽表，
        不是把所有段都塞进 `|`。
      * 市热超理论专表只有「条数: N」一行，做成网格是给一行数字配两行表头。

    这条守卫把「不是矩阵」这件事钉成显式断言：哪天有人把它们改成网格，
    这里会红，逼着来人在报告里重新论证版式。
    """
    pack = _pack()
    dist = DSA.format_hot_short_distribution_tg_lines(pack, home='曼城', away='阿森纳')
    assert not any('|' in ln for ln in dist), [ln for ln in dist if '|' in ln]
    over_theo = DSA.format_mkt_over_theo_tg_lines(pack)
    assert not any('|' in ln for ln in over_theo)
    # 两段都仍在报告里（不是被删掉，是刻意不做网格）。
    assert dist[0].startswith('【市热·市短分布')
    assert over_theo[0].startswith('📉【市热超理论专表】')
