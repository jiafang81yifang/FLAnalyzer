"""Telegram HTML 分块的标签平衡守卫（缺陷 2）。

缺陷现场（每份报告 6 次）：

    ⚠️ [TG] HTML解析失败(400)，将回退纯文本: ... "can't parse entities:
        Can't find end tag corresponding to start
    ⚠️ [TG] HTML解析失败(400)，将回退纯文本: ... "Unexpected end tag at byte offset 430"

同一份报告里 `byte offset 430 / 1242 / 38 / 75` 各不相同 → **多个分块各自都是坏的**。
根因：装配侧把 `\\x0c`（强制分页符）挂在每个段首，而 0球~7+ 表的表体是连续的
`|` 行，整段表体被收进同一个 `<pre>`，于是分页符落在 `<pre>` **内部**。
下游 `split_tg_html_preserving_pre` 先按 `\\x0c` 切、再递归，切出来的两块
一块缺开头、一块缺结尾，Telegram 逐条解析就 400。

这里不用构造的最小样例，而是用**真实装配链路**产出的报告：
`build_deepseek_only_tg_sections`（真段序、真分页符）+ `tg_goal_table`
（真两页表）+ `format_matrix_dual_prejudge_html`（真渲染器）。
"""
from __future__ import annotations

import re

import blade_deepseek_pipeline as pipe
import tg_goal_table as tgt

MAX_TG = 4096
_TAG_RE = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9]*)[^<>]*>')


def _label_stack_ok(text: str) -> tuple[bool, str]:
    """极小的标签栈校验器（不引新依赖）：每块自己必须平衡。

    只认报告里真正会用到的成对标签。顺序也校验：`</b>` 先于 `<pre>` 闭合
    就是坏结构，Telegram 同样报 400。
    """
    stack: list[str] = []
    for match in _TAG_RE.finditer(text):
        closing, name = match.group(1) == '/', match.group(2).lower()
        if name not in ('pre', 'b', 'i', 'code', 'u', 's'):
            continue
        if closing:
            if not stack or stack[-1] != name:
                return False, f'unexpected </{name}> with stack={stack}'
            stack.pop()
        else:
            stack.append(name)
    if stack:
        return False, f'unclosed {stack}'
    return True, ''


# 真实两页表数据：8 列都有均赔、三向都有比分，与线上表的形状一致。
SAMPLE = {
    'avg': {
        '0球': '18.05', '1球': '13.70', '2球': '13.66', '3球': '13.42',
        '4球': '8.10', '5球': '9.90', '6球': '12.30', '7+': '9.12',
    },
    'win_score': {col: '2-1' for col in tgt.COLS},
    'win_odds': {col: '8.40' for col in tgt.COLS},
    'draw_score': {col: '1-1' for col in tgt.COLS},
    'draw_odds': {col: '6.20' for col in tgt.COLS},
    'lose_score': {col: '0-2' for col in tgt.COLS},
    'lose_odds': {col: '11.30' for col in tgt.COLS},
}


def _real_report_html() -> str:
    """走真实装配链路产出一份 `use_html_pre=True` 的报告。"""
    pages = tgt.build_goal_table_messages_text(SAMPLE)
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[竞彩-周六014] 摩雷伦斯 vs 圣克拉拉 2026-11-28 23:00',
        goal_table_tg_lines=pages,
        rank_tracking_tg_lines=[
            '🧭【视角7：顺位追踪矩阵与拓扑过滤器】',
            '| 顺位 | 比分 | 位移 |',
            '|  1   | 1-1  |  +2  |',
            '|  2   | 2-1  |  -1  |',
        ],
        mkt_over_theo_tg_lines=['📉【市热超理论专表】', '  条数: 22'],
        six_market_fact_tg_lines=['🔎【六盘口事实板】', '  亚盘让球：无数据（原因：结构性不可达）'],
        heat_tg_lines=['🔥【市热对照】', '  市热 6 项｜市短 19 项'],
        desc_lines=['DeepSeek 数据分析研判报告', '  正文一段。'],
    )
    report = '\n\n'.join(sections)
    return pipe.DeepSeekAnalyzer.format_matrix_dual_prejudge_html(report)


def test_real_report_html_has_no_form_feed_inside_any_tag() -> None:
    """根因守卫：装配出的 HTML 里，`\\x0c` 一个都不许落在标签内部。"""
    html = _real_report_html()
    for match in _TAG_RE.finditer(html):
        assert '\x0c' not in match.group(0), f'分页符落在标签内: {match.group(0)!r}'
    # 分页符本身仍然在（段与段之间必须能切条）。
    assert '\x0c' in html


def test_real_report_splits_into_balanced_html_chunks() -> None:
    """报告切成 N 块后，**每一块**的标签都平衡。"""
    html = _real_report_html()
    chunks = pipe.split_tg_html_preserving_pre(html, MAX_TG)
    assert len(chunks) > 1
    for index, chunk in enumerate(chunks):
        ok, why = _label_stack_ok(chunk)
        assert ok, f'第 {index + 1} 块标签不平衡（{why}）: {chunk[:120]!r}'
        assert len(chunk) <= MAX_TG, f'第 {index + 1} 块 {len(chunk)} 字符超上限'
        assert '\x0c' not in chunk, f'第 {index + 1} 块里还留着分页符'
        assert chunk.strip(), f'第 {index + 1} 块是空白消息'


def test_two_goal_table_pages_stay_in_separate_balanced_chunks() -> None:
    """0球~7+ 表的两页必须各自成条，且各自是完整 HTML。"""
    html = _real_report_html()
    chunks = pipe.split_tg_html_preserving_pre(html, MAX_TG)
    page1 = [c for c in chunks if '0球~3球（1/2）' in c]
    page2 = [c for c in chunks if '4球~7+（2/2）' in c]
    assert len(page1) == 1 and len(page2) == 1
    for chunk in (page1[0], page2[0]):
        ok, why = _label_stack_ok(chunk)
        assert ok, why
        # 每页的表体都必须在自己的 <pre> 里（否则表格对齐会散）。
        assert '<pre>' in chunk and '</pre>' in chunk
    assert '0球~3球（1/2）' not in page2[0]
    assert '4球~7+（2/2）' not in page1[0]


def test_balancer_repairs_a_chunk_that_starts_inside_a_tag() -> None:
    """兜底：即使某块从标签内部开始，补平之后也是完整 HTML。

    正常路径上分页符不会落进标签（第一条守卫钉住这一点）；这条守的是
    「万一仍然发生」时的第二道闸。
    """
    chunks = pipe.balance_tg_html_chunks([
        '<pre>| 1 | 2 |',
        '| 3 | 4 |</pre>',
    ])
    assert chunks[0] == '<pre>| 1 | 2 |</pre>'
    assert chunks[1] == '<pre>| 3 | 4 |</pre>'
    for chunk in chunks:
        ok, why = _label_stack_ok(chunk)
        assert ok, why


def test_balancer_leaves_balanced_chunks_untouched() -> None:
    """已经平衡的块不许被改动一个字符（否则表头会被重复插入）。"""
    chunks = ['<b>标题</b>\n正文', '<pre>| a | b |</pre>']
    assert pipe.balance_tg_html_chunks(list(chunks)) == chunks


def test_balancer_keeps_nested_tags_in_order() -> None:
    """嵌套标签按栈闭合，不许出现 `</pre></b>` 这种交叉闭合。"""
    balanced = pipe.balance_tg_html_chunks(['<b><pre>| a |'])
    assert balanced == ['<b><pre>| a |</pre></b>']
    ok, why = _label_stack_ok(balanced[0])
    assert ok, why


def test_splitter_moves_half_a_tag_to_the_next_chunk() -> None:
    """长度切分落在标签中间时，半个标签整个让给下一块。"""
    body = 'x' * 240 + '<pre>' + 'y' * 600 + '</pre>'
    chunks = pipe.split_tg_html_preserving_pre(body, 260)
    for chunk in chunks:
        assert not re.search(r'<[^<>]*$', chunk), f'块尾有半个标签: {chunk[-30:]!r}'
        ok, why = _label_stack_ok(chunk)
        assert ok, why
