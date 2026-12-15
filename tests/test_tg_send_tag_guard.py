"""TG 每条消息自身标签平衡：装配/切分层根修 + `send_tg` 发送前唯一的最后校验。

线上现场（2026-11-29 实机日志 §2，三场 2 / 6 / 2 次）：

    ⚠️ [TG] HTML解析失败(400) … Can't find end tag corresponding to start …
    ⚠️ [TG] HTML解析失败(400) … Unexpected end tag at byte offset 38

两种报错**成对**出现：第 N 条缺 `</pre>`，第 N+1 条是 `[2/8]\\n` 加一两行表体
再跟一个落单的 `</pre>`——byte offset 38/72 就是「页码 6 字节 + 一两行」。
用户机上跑的是被旧兄弟文件顶替的 pipeline（§1），它的分块器按长度切进 `<pre>`。
当前分块器另有三处同类漏洞（长行硬切进标签、跨块平衡器漏补开标签、
`send_tg` 按行过滤丢掉挂着 `<pre>` 的行），这里逐条钉住。

判据用一个**独立于实现**的 Telegram 解析仿真（按 tdlib `parse_html` 的报错
规则、UTF-8 字节偏移），不拿被测函数自证。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    tgt = importlib.import_module('tg_goal_table')

DSA = pipe.DeepSeekAnalyzer
MAX_TG = 4096

# --------------------------------------------------------------------------- #
# Telegram 解析仿真（独立实现）
# --------------------------------------------------------------------------- #
_TG_TAGS = {
    'a', 'b', 'strong', 'i', 'em', 's', 'strike', 'del', 'u', 'ins',
    'tg-spoiler', 'tg-emoji', 'span', 'pre', 'code', 'blockquote',
}


def _telegram_rejects(text: str) -> str | None:
    """Telegram 会不会 400？会就返回它的 description，不会返回 None。"""
    data = text.encode('utf-8')
    i, n = 0, len(data)
    stack: list[str] = []
    while i < n:
        if data[i] != ord('<'):
            i += 1
            continue
        begin = i
        i += 1
        closing = i < n and data[i] == ord('/')
        if closing:
            i += 1
        j = i
        while j < n and (chr(data[j]).isalnum() or data[j] == ord('-')):
            j += 1
        name = data[i:j].decode('utf-8', 'replace').lower()
        end = data.find(b'>', j)
        if end < 0:
            return f'Unclosed tag at byte offset {begin}'
        if closing:
            if not stack:
                return f'Unexpected end tag at byte offset {begin}'
            if stack[-1] != name:
                return f'Unmatched end tag at byte offset {begin}'
            stack.pop()
        else:
            if name not in _TG_TAGS or data[end - 1] == ord('/'):
                return f'Unsupported start tag "{name}" at byte offset {begin}'
            stack.append(name)
        i = end + 1
    if stack:
        return f'Can\'t find end tag corresponding to start tag "{stack[-1]}"'
    return None


def _assert_message_ok(text: str, label: str) -> None:
    assert pipe.tg_open_tag_stack(text) == [], f'{label}: 未闭合 {pipe.tg_open_tag_stack(text)}'
    assert pipe.tg_html_tag_defects(text) == [], f'{label}: {pipe.tg_html_tag_defects(text)}'
    assert _telegram_rejects(text) is None, f'{label}: {_telegram_rejects(text)} | {text[:120]!r}'
    assert len(text) <= MAX_TG, f'{label}: {len(text)} 字符超上限'


# --------------------------------------------------------------------------- #
# 真实报告结构
# --------------------------------------------------------------------------- #
MARKET = {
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
GOAL_SAMPLE = {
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
TITLE = '[周日004] 海牙 vs 乌德勒支 2026-11-29 21:30'
T31 = '📈【31项市均×竞彩对比表】'
#: 研判正文里真实会出现的东西：`<`/`&` 比较式、模型自己写的 `|` 表、一整段不换行的长文。
LONG_PARAGRAPH = '  ' + ''.join(
    f'第{k}条：市均 1-1 赔率 8.05 < 竞彩 9.10 & 市短，方向锁维持【负】；' for k in range(1, 140)
)
DESC = [
    '🧠【数据分析研判报告】',
    '  一、方向：负（市短 14 项、市热 11 项，两市方向错位）。',
    '| 比分 | 市均 | 竞彩 |',
    '| 0-1  | 12.84 | 13.10 |',
    '| 1-2  | 9.10  | 9.60  |',
    LONG_PARAGRAPH,
    '  结论：首选 1-2，次选 0-1。',
]


def _pack() -> dict:
    jc = dict(MARKET)
    for i, s in enumerate(HOT):
        jc[s] = round(MARKET[s] - (i + 1) * 0.5, 2)
    for i, s in enumerate(SHORT):
        jc[s] = round(MARKET[s] + (i + 1) * 0.5, 2)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=MARKET,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in MARKET},
    )


def _wrap_31_in_pre(html: str) -> str:
    """31 表正文包进 `<pre>`（报告口径要求表格在等宽块内）：标题下一行起、到空行止。"""
    lines = html.split('\n')
    start = next(i for i, ln in enumerate(lines) if T31 in ln) + 1
    end = next(i for i in range(start, len(lines)) if not lines[i].strip())
    lines[start] = '<pre>' + lines[start]
    lines[end - 1] = lines[end - 1] + '</pre>'
    return '\n'.join(lines)


def _report_html(pre_31: bool = False) -> str:
    """抬头 + 31 表 + 市均/市短/市热各矩阵 + 0球表两页 + 研判正文，走真装配与真渲染。"""
    pack = _pack()
    sections = DSA.build_deepseek_only_tg_sections(
        title_line=TITLE,
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack},
        goal_table_tg_lines=tgt.build_goal_table_messages_text(GOAL_SAMPLE),
        heat_tg_lines=['🔥【市热对照】', '  市热 11 项｜市短 14 项'],
        desc_lines=DESC,
        home='海牙', away='乌德勒支',
    )
    html = DSA.format_matrix_dual_prejudge_html('\n\n'.join(sections))
    return _wrap_31_in_pre(html) if pre_31 else html


# --------------------------------------------------------------------------- #
# 发送 / 还原
# --------------------------------------------------------------------------- #
def _send(html: str, monkeypatch, capsys) -> tuple[list[dict], str]:
    posts: list[dict] = []

    def _fake_post(url, payload):
        posts.append(dict(payload))
        if payload.get('parse_mode') == 'HTML' and _telegram_rejects(payload['text']):
            return 'PARSE_ERROR'
        return True

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:AAFakeTokenForOfflineTestsOnly')
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')
    monkeypatch.setattr(app.time, 'sleep', lambda *_a: None)
    capsys.readouterr()
    assert app.send_tg(html, parse_mode='HTML') is True
    return posts, capsys.readouterr().out


_MARKER_RE = re.compile(r'\[\d+/\d+\]')


def _unmark(parts: list[str]) -> list[str]:
    """剥掉 `send_tg` 插入的页码 `[i/n]`（块首一行，或抬头行之后一行）。

    正文（去掉前导空行后）以 `<pre>` 起头时，`send_tg` 在页码之后多插一个
    `\\n`（页码与等宽块之间留空行）；这里把那一个也剥掉，其余逐字保留。
    """
    out = []
    n = len(parts)
    for i, part in enumerate(parts, 1):
        marker = f'[{i}/{n}]'
        if part.startswith(marker + '\n'):
            body = part[len(marker) + 1:]
            if body.lstrip('\n').startswith('<pre>'):
                assert body.startswith('\n'), f'第 {i} 条页码后缺空行: {part[:80]!r}'
                body = body[1:]
            out.append(body)
            continue
        first, _sep, rest = part.partition('\n')
        assert rest.startswith(marker), f'第 {i} 条没有页码 {marker}: {part[:80]!r}'
        tail = rest[len(marker):]
        if tail.startswith('\n') and tail[1:].lstrip('\n').startswith('<pre>'):
            assert tail.startswith('\n\n'), f'第 {i} 条页码后缺空行: {part[:80]!r}'
            tail = tail[1:]
        out.append(first + tail)
    return out


# `\Z` 只认字符串绝对末尾。`$` 还会配上末尾换行，于是原文里本来就接在一起的
# `</pre>\n<pre>`（切点刚好落在两段等宽块之间）会被当成切分器补的空标签剥掉。
# 切分器补的闭合标签是追加在切点之后的，落在块的绝对末尾，没有尾随换行。
_EDGE_CLOSE = re.compile(r'</([a-z]+)>\Z')


def _rejoin(parts: list[str]) -> str:
    """拼回原文：只消掉**块边界上**切分器补的 `</x>` + `<x>` 空标签对，其余逐字保留。"""
    parts = list(parts)
    for k in range(len(parts) - 1):
        while True:
            m = _EDGE_CLOSE.search(parts[k])
            if not m or not parts[k + 1].startswith(f'<{m.group(1)}>'):
                break
            parts[k] = parts[k][:m.start()]
            parts[k + 1] = parts[k + 1][len(m.group(1)) + 2:]
    return ''.join(parts)


def _expected_body(html: str) -> str:
    """分块器的无损契约：去掉分页符、丢掉只剩空白的页，其余逐字不变。"""
    return ''.join(page for page in html.split('\x0c') if page.strip())


# --------------------------------------------------------------------------- #
# 1. 真实报告：每条都平衡，且无损
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('pre_31', [False, True], ids=['as-rendered', '31-table-in-pre'])
def test_real_report_every_posted_message_is_balanced(pre_31, monkeypatch, capsys) -> None:
    html = _report_html(pre_31)
    assert _telegram_rejects(html) is None, '整份报告本身就不合法，测的不是分块'
    posts, log = _send(html, monkeypatch, capsys)
    assert len(posts) >= 5, f'只发了 {len(posts)} 条，报告结构不够真实'
    for index, post in enumerate(posts, 1):
        assert post.get('parse_mode') == 'HTML', f'第 {index} 条没走 HTML'
        _assert_message_ok(post['text'], f'第 {index}/{len(posts)} 条')
    assert 'HTML解析失败' not in log, log
    # 修在装配/切分层：最后校验一次都不该被触发。
    assert '[TG标签校验]' not in log, log
    if pre_31:
        holder = [p['text'] for p in posts if T31 in p['text']]
        assert holder and '<pre>' in holder[0] and '</pre>' in holder[0]
    pages = [p['text'] for p in posts if '0球~2球（1/3）' in p['text'] or '3球~5球（2/3）' in p['text']
             or '6球~7+（3/3）' in p['text']]
    assert len(pages) == 3 and len(set(pages)) == 3


@pytest.mark.parametrize('pre_31', [False, True], ids=['as-rendered', '31-table-in-pre'])
def test_real_report_split_is_lossless_char_for_char(pre_31, monkeypatch, capsys) -> None:
    html = _report_html(pre_31)
    posts, _log = _send(html, monkeypatch, capsys)
    rebuilt = _rejoin(_unmark([p['text'] for p in posts]))
    expected = _expected_body(html)
    if rebuilt != expected:
        at = next(i for i, (a, b) in enumerate(zip(rebuilt, expected)) if a != b)
        pytest.fail(f'第 {at} 字起不同：发出 {rebuilt[at - 40:at + 40]!r} ≠ 原文 {expected[at - 40:at + 40]!r}')
    # 内容锚：31 个比分、0球表两页、长段研判的首尾，逐个都在。
    for score in MARKET:
        assert score in rebuilt
    assert '第1条：' in rebuilt and '第139条：' in rebuilt and '首选 1-2' in rebuilt


# --------------------------------------------------------------------------- #
# 2. 极短块（offset 38/72）复现
# --------------------------------------------------------------------------- #
SHORT_PAGE_HTML = (
    f'<b>{TITLE}</b>\n⚽【0球~7+ 均赔/比分表】\n'
    '<pre>| 进球 | 0球 |\n| 均 | 15.00 |\x0c| 胜 | 2-1 |\n| 平 | 1-1 |</pre>\n'
    '研判正文：方向锁【负】。'
)


def test_live_shape_page_break_inside_pre_is_what_telegram_rejected() -> None:
    """复现线上那一对：分页符落进 `<pre>`，第 2 条是 `[2/2]` + 两行 + 落单的 `</pre>`。"""
    page1, page2 = SHORT_PAGE_HTML.split('\x0c')
    assert _telegram_rejects(page1).startswith("Can't find end tag")
    second = '[2/2]\n' + page2
    why = _telegram_rejects(second)
    assert why and why.startswith('Unexpected end tag at byte offset')
    offset = int(why.rsplit(' ', 1)[1])
    assert offset < 80, f'复现的应是 38/72 那种极短块，实得 offset {offset}'
    assert pipe.tg_open_tag_stack(second) == [], '多余的 </pre> 不入栈——只看栈会漏掉这一类'


def test_page_break_inside_pre_is_balanced_by_the_splitter(monkeypatch, capsys) -> None:
    chunks = pipe.split_tg_html_preserving_pre(SHORT_PAGE_HTML, 3900)
    assert len(chunks) == 2
    for index, chunk in enumerate(chunks, 1):
        _assert_message_ok(chunk, f'第 {index} 块')
    assert chunks[1].startswith('<pre>| 胜 | 2-1 |')
    assert _rejoin(chunks) == _expected_body(SHORT_PAGE_HTML)

    posts, log = _send(SHORT_PAGE_HTML, monkeypatch, capsys)
    assert [p.get('parse_mode') for p in posts] == ['HTML', 'HTML']
    for index, post in enumerate(posts, 1):
        _assert_message_ok(post['text'], f'第 {index} 条')
    assert len(posts[1]['text'].encode('utf-8')) < 120
    assert '[TG标签校验]' not in log and 'HTML解析失败' not in log, log


def test_length_cut_inside_pre_gives_short_balanced_blocks() -> None:
    rows = '\n'.join(f'| {k:02d} | {k}-0 | {k * 1.5:5.2f} |' for k in range(1, 13))
    html = f'<b>{TITLE}</b>\n<pre>{rows}</pre>\n尾注'
    chunks = pipe.split_tg_html_preserving_pre(html, 100)
    assert len(chunks) >= 4
    assert any(len(c.encode('utf-8')) < 120 and c.startswith('<pre>') for c in chunks)
    for index, chunk in enumerate(chunks, 1):
        _assert_message_ok(chunk, f'第 {index} 块')
    assert _rejoin(chunks) == html


def test_splitter_cuts_on_an_empty_stack_newline_not_mid_line() -> None:
    """有「栈为空」的换行可切时就切在那里：不劈行，也不把能整张装下的 `<pre>` 表劈开。"""
    prose = '\n'.join(f'  第{k:03d}行：研判正文，方向锁【负】。' for k in range(1, 181))
    rows = '\n'.join(f'| {k:02d} | {k}-1 | {k * 1.25:6.2f} |' for k in range(1, 40))
    html = f'<b>{TITLE}</b>\n{prose}\n<pre>{rows}</pre>\n尾注'
    chunks = pipe.split_tg_html_preserving_pre(html, 3900)
    assert len(chunks) >= 2
    for chunk in chunks[:-1]:
        assert chunk.endswith('\n'), f'块尾劈在行中间: {chunk[-30:]!r}'
    holder = [c for c in chunks if '<pre>' in c]
    assert len(holder) == 1 and holder[0].count('<pre>') == 1, '整张表本可装进一条，却被劈开'
    assert ''.join(chunks) == html


def test_balancer_reopens_even_when_the_next_chunk_starts_with_the_closer() -> None:
    chunks = pipe.balance_tg_html_chunks(['<pre>| 1 |', '</pre>后文'])
    assert chunks == ['<pre>| 1 |</pre>', '<pre></pre>后文']
    for chunk in chunks:
        assert _telegram_rejects(chunk) is None, chunk


_TAGGED_RUN = '&amp;<b>粗</b>'


@pytest.mark.parametrize('shift', range(len(_TAGGED_RUN) + 1))
def test_hard_cut_on_an_overlong_line_never_lands_inside_a_tag_or_entity(shift: int) -> None:
    """一整行比上限还长时只能硬切；切点扫过 `&amp;<b>粗</b>` 的每一个位置。"""
    pad = 3900 - len(_TAGGED_RUN) + shift
    body = f'<b>{TITLE}</b>\n' + '正' * pad + _TAGGED_RUN + '尾' * 300
    chunks = pipe.split_tg_html_preserving_pre(body, 3900)
    for index, chunk in enumerate(chunks, 1):
        _assert_message_ok(chunk, f'shift={shift} 第 {index} 块')
        assert not re.search(r'&[#a-zA-Z0-9]*$', chunk), f'实体被切开: {chunk[-12:]!r}'
    assert _rejoin(chunks) == body


# --------------------------------------------------------------------------- #
# 3. send_tg 的按行过滤不许丢掉半个标签
# --------------------------------------------------------------------------- #
def test_closed_engine_line_filter_keeps_the_pre_tags(monkeypatch, capsys) -> None:
    html = (f'<b>{TITLE}</b>\n<pre>| 泊松融合 | 1 |\n| 行二 | 2 |\n| 泊松融合尾 | 3 |</pre>\n正文')
    posts, log = _send(html, monkeypatch, capsys)
    assert len(posts) == 1 and posts[0]['parse_mode'] == 'HTML'
    text = posts[0]['text']
    _assert_message_ok(text, '过滤后')
    assert '泊松融合' not in text
    assert '<pre>| 行二 | 2 |</pre>' in text
    assert '[TG标签校验]' not in log, log


def test_drop_lines_keeping_tags() -> None:
    keep = pipe.drop_tg_lines_keeping_tags
    lines = ['a', '<pre>| x |', '| y |', '| z |</pre>', 'b']
    assert keep(lines, [False, True, False, True, False]) == ['a', '<pre>| y |</pre>', 'b']
    assert keep(lines, [False, True, True, True, False]) == ['a', 'b']
    assert keep(['<b>t</b>', '<pre>| x |</pre>'], [False, True]) == ['<b>t</b>']
    # 没有标签时与普通按行过滤逐字相同。
    plain = ['一', '二', '三']
    assert keep(plain, [False, True, False]) == ['一', '三']


def test_suppressed_section_strip_is_unchanged_on_plain_text() -> None:
    text = f'{TITLE}\n\n🧠【数据分析研判报告】\n  正文 a < b & c'
    assert DSA.strip_judgment_tg_suppressed_sections(text) == text


# --------------------------------------------------------------------------- #
# 4. 最后校验本身
# --------------------------------------------------------------------------- #
def test_repair_leaves_balanced_html_byte_identical() -> None:
    html = _report_html()
    for chunk in pipe.split_tg_html_preserving_pre(html, 4000):
        fixed, notes = pipe.repair_tg_html_chunk(chunk)
        assert notes == [] and fixed == chunk


@pytest.mark.parametrize(('broken', 'fixed', 'note'), [
    ('<pre>| 1 | 2 |', '<pre>| 1 | 2 |</pre>', '块尾补闭合 </pre>'),
    ('[2/8]\n| 行 |</pre>\n正文', '<pre>[2/8]\n| 行 |</pre>\n正文', '块首补开标签 <pre>'),
    ('<b>粗<i>斜</b>后', '<b>粗<i>斜</i></b><i>后</i>', '交叉闭合 </b> 前先关 </i>'),
    ('市均 8.05 < 竞彩 9.10', '市均 8.05 &lt; 竞彩 9.10', '转义非标签的 "<"'),
    ('<foo>x', '&lt;foo>x', '转义非标签的 "<"'),
])
def test_repair_fixes_every_class_telegram_rejects(broken: str, fixed: str, note: str) -> None:
    assert _telegram_rejects(broken) is not None, broken
    out, notes = pipe.repair_tg_html_chunk(broken)
    assert out == fixed
    assert any(n.startswith(note) for n in notes), notes
    assert _telegram_rejects(out) is None, out
    assert pipe.tg_html_tag_defects(out) == []


def _naive_old_split(text, max_len=3900):
    """旧版分块器的行为：按 `\\x0c` 与长度按行切，**不看标签**。"""
    out: list[str] = []
    for page in str(text).split('\x0c'):
        if not page.strip():
            continue
        cur = ''
        for line in page.split('\n'):
            if cur and len(cur) + 1 + len(line) > max_len:
                out.append(cur)
                cur = line
            else:
                cur = f'{cur}\n{line}' if cur else line
        if cur:
            out.append(cur)
    return out


def test_final_guard_fires_and_names_the_segment_when_a_split_regresses(monkeypatch, capsys) -> None:
    """切分层若再退化，最后校验必须补齐、HTML 照发、日志点名第几段补了什么。"""
    monkeypatch.setattr(pipe, 'split_tg_html_preserving_pre', _naive_old_split)
    posts, log = _send(SHORT_PAGE_HTML, monkeypatch, capsys)
    assert [p.get('parse_mode') for p in posts] == ['HTML', 'HTML']
    for index, post in enumerate(posts, 1):
        _assert_message_ok(post['text'], f'第 {index} 条')
    assert '[TG标签校验] 第1/2段' in log and '块尾补闭合 </pre>' in log, log
    assert '[TG标签校验] 第2/2段' in log and '块首补开标签 <pre>' in log, log
    assert 'HTML解析失败' not in log, log


def test_stale_pipeline_without_the_guard_sends_plain_text_and_names_the_file(
    monkeypatch, capsys,
) -> None:
    """加载到的 pipeline 是旧版（没有校验函数）：点名实际文件，整条按纯文本发，不发 HTML。"""
    stale = types.ModuleType('blade_deepseek_pipeline')
    stale.__file__ = r'C:\DevProjects\blade-quant\blade_deepseek_pipeline.py'
    stale.split_tg_html_preserving_pre = _naive_old_split
    monkeypatch.setitem(sys.modules, 'blade_deepseek_pipeline', stale)
    monkeypatch.setattr(app, '_TG_HTML_GUARD_STALE_LOGGED', False)
    posts, log = _send(SHORT_PAGE_HTML, monkeypatch, capsys)
    assert [p.get('parse_mode') for p in posts] == [None, None]
    assert all('<' not in p['text'] for p in posts), posts
    assert '| 胜 | 2-1 |' in posts[1]['text']
    assert log.count('[TG标签校验]') == 1, log
    assert stale.__file__ in log, log
    assert 'HTML解析失败' not in log, log


# --------------------------------------------------------------------------- #
# 5. tmp 沙箱：只装内嵌 / 有旧兄弟文件
# --------------------------------------------------------------------------- #
_RUNNER = r'''
import contextlib, io, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    import app_v84_hermes as app
mod = sys.modules['blade_deepseek_pipeline']
posts = []
def _fake_post(url, payload):
    posts.append({'mode': payload.get('parse_mode'), 'text': payload['text']})
    return True
app._tg_post = _fake_post
app.SNIPER_BOT_TOKEN = '123456789:AAFakeTokenForOfflineTestsOnly'
app.current_tg_chat_id = lambda: '1'
app.time.sleep = lambda *_a: None
with open(os.path.join(HERE, 'report.html'), encoding='utf-8') as fh:
    html = fh.read()
log = io.StringIO()
with contextlib.redirect_stdout(log):
    ok = app.send_tg(html, parse_mode='HTML')
print(json.dumps({
    'ok': ok, 'file': str(getattr(mod, '__file__', '')),
    'has_guard': callable(getattr(mod, 'repair_tg_html_chunk', None)),
    'posts': posts, 'log': log.getvalue(),
}, ensure_ascii=False))
'''

_STALE_TAIL = '''

# ---- 模拟旧版：没有发送前校验，分块器按长度切、不看标签 ----
del repair_tg_html_chunk, tg_html_tag_defects, drop_tg_lines_keeping_tags


def split_tg_html_preserving_pre(text, max_len=3900):
    out = []
    for page in str(text).split('\\x0c'):
        if not page.strip():
            continue
        cur = ''
        for line in page.split('\\n'):
            if cur and len(cur) + 1 + len(line) > max_len:
                out.append(cur)
                cur = line
            else:
                cur = cur + '\\n' + line if cur else line
        if cur:
            out.append(cur)
    return out
'''


def _stale_renderer_report() -> str:
    """旧渲染器的形状：真实报告里，把一个分页符放进一张 `<pre>` 表的表体中间。"""
    html = _report_html()
    start = html.index('<pre>')
    first_row_end = html.index('\n', start)
    assert html.index('</pre>', start) > first_row_end
    return html[:first_row_end + 1] + '\x0c' + html[first_row_end + 1:]


def _run_sandbox(sandbox: Path) -> dict:
    (sandbox / 'run_send.py').write_text(_RUNNER, encoding='utf-8')
    (sandbox / 'report.html').write_text(_stale_renderer_report(), encoding='utf-8')
    proc = subprocess.run(
        [sys.executable, '-E', '-s', '-P', str(sandbox / 'run_send.py')],
        cwd=sandbox, capture_output=True, text=True, timeout=300, check=False,
        encoding='utf-8',
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _assert_no_bad_html_was_posted(result: dict) -> None:
    assert result['ok'] is True
    assert len(result['posts']) >= 3
    for index, post in enumerate(result['posts'], 1):
        if post['mode'] == 'HTML':
            assert _telegram_rejects(post['text']) is None, f'第 {index} 条: {post["text"][:120]!r}'
    assert 'HTML解析失败' not in result['log'], result['log']


def test_sandbox_embedded_only(tmp_path: Path) -> None:
    (tmp_path / 'app_v84_hermes.py').write_bytes((ROOT / 'app_v84_hermes.py').read_bytes())
    result = _run_sandbox(tmp_path)
    assert result['file'] == '<embedded:blade_deepseek_pipeline>'
    assert result['has_guard'] is True
    _assert_no_bad_html_was_posted(result)
    assert all(post['mode'] == 'HTML' for post in result['posts'])
    assert '[TG标签校验]' not in result['log'], result['log']


def test_sandbox_with_a_stale_sibling_pipeline(tmp_path: Path) -> None:
    (tmp_path / 'app_v84_hermes.py').write_bytes((ROOT / 'app_v84_hermes.py').read_bytes())
    sibling = tmp_path / 'blade_deepseek_pipeline.py'
    sibling.write_text(
        (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8') + _STALE_TAIL,
        encoding='utf-8',
    )
    result = _run_sandbox(tmp_path)
    _assert_no_bad_html_was_posted(result)
    if result['has_guard']:
        # 加载器已把哈希不符的兄弟文件换成内嵌副本：与「只装内嵌」同一结论。
        assert all(post['mode'] == 'HTML' for post in result['posts'])
        assert '[TG标签校验]' not in result['log'], result['log']
    else:
        assert Path(result['file']).resolve() == sibling.resolve()
        assert all(post['mode'] is None for post in result['posts'])
        assert all('<pre>' not in post['text'] for post in result['posts'])
        assert result['log'].count('[TG标签校验]') == 1, result['log']
        assert str(sibling) in result['log'] or result['file'] in result['log'], result['log']
