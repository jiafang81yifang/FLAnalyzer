"""【市均前16·进球赔率矩阵】的「截断披露」与 `send_tg` 页码标记版式。

用户 2026-12-05 反馈（曼联 对 考文垂，`[7/8]` 起头的那一条）：

  1. 第 2 页大半是 `—`，读者判断成「数据没抓到」。同场日志是
     `✅ [澳客比分] 市均可用 channel=okooo_cs books=25`——市均 25 项全在，
     矩阵按赔率取前 16 把 9 项丢掉了，**一项都没说出来**（既有 `is_short`
     注只在入围 < 16 时才写）。矩阵本身没算错，缺的是披露。
  2. `[7/8]` 页码紧贴矩阵页，读者以为它是表的一部分。

本文件钉住：

  * 市均项数 > 入围项数 → 表尾逐项点名未入表的比分与赔率（升序、不截断成
    「等 N 项」），且 `市均项数 = 入围项数 + 未入表项数`；
  * 没截断就不写「未入表」，`前 16 不足` 注照旧；
  * `— = 该格无入围项（不是未抓取）` 全表只出现一次；
  * 页码标记单独成行，与后续 `<pre>` 之间至少一个空行（真实 `send_tg` 分段路径）；
  * 两页切开后各自成条，每页首行是自己的标题，不含另一页独有的任何一行。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    sm = importlib.import_module('score_matrices')

DSA = pipe.DeepSeekAnalyzer
LEGEND = '— = 该格无入围项（不是未抓取）'
TITLE_LINE = '[周六001] 曼联 vs 考文垂 2026-12-05 23:00'
GOAL_TITLE = '【市均前16·进球赔率矩阵】 曼联 对 考文垂'

#: 用户那场的形状：市均 25 项（缺 0-3 / 0-4 / 1-4 / 2-4 / 3-3 / 5-2），主队大热。
MARKET_25: dict[str, float] = {
    '1-0': 7.00, '2-0': 6.50, '2-1': 7.20, '3-0': 8.80, '3-1': 9.00, '3-2': 16.00,
    '4-0': 13.00, '4-1': 14.50, '4-2': 21.00, '5-0': 24.00, '5-1': 29.00, '胜其它': 19.00,
    '0-0': 15.60, '1-1': 9.80, '2-2': 17.50, '平其它': 61.00,
    '0-1': 18.50, '0-2': 34.00, '1-2': 20.00, '1-3': 41.00, '2-3': 38.00,
    '0-5': 46.00, '1-5': 56.00, '2-5': 86.00, '负其它': 81.00,
}
#: 手写期望（不是算出来的）：按赔率取前 16 之后剩下的 9 项，赔率升序。
EXCLUDED_25 = [
    ('5-1', '29.00'), ('0-2', '34.00'), ('2-3', '38.00'), ('1-3', '41.00'),
    ('0-5', '46.00'), ('1-5', '56.00'), ('平其它', '61.00'), ('负其它', '81.00'),
    ('2-5', '86.00'),
]
#: 市均只有 15 项：前 16 不足，没有任何截断。
MARKET_15 = {
    s: o for s, o in MARKET_25.items()
    if s not in {'5-0', *(score for score, _odds in EXCLUDED_25)}
}


def _w(text: str) -> int:
    """独立实现的显示宽度（CJK 2 列），不用渲染器的宽度函数。"""
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _pages(market: dict[str, float]) -> list[str]:
    matrix = sm.build_goal_odds_matrix(market, {}, home='曼联', away='考文垂')
    return sm.format_goal_odds_matrix_tg(matrix)


def _tail(page: str) -> list[str]:
    """表尾：最后一行网格行之后的所有行。"""
    lines = page.split('\n')
    last_grid = max(i for i, ln in enumerate(lines) if '|' in ln)
    return lines[last_grid + 1:]


# --------------------------------------------------------------------------- #
# 1. 截断必须逐项点名
# --------------------------------------------------------------------------- #
def test_market_25_tail_names_every_excluded_score_and_odds() -> None:
    assert len(MARKET_25) == 25 and len(EXCLUDED_25) == 9
    pages = _pages(MARKET_25)
    assert len(pages) == 3
    tail = _tail(pages[-1])
    assert tail, f'最后一页表尾什么都没写：{pages[-1][-200:]!r}'
    note = '\n'.join(tail)
    assert '注：市均 25 项，按赔率取前 16；未入表 9 项：' in tail[0], tail[0]
    assert '等 9 项' not in note and '…' not in note and '...' not in note
    # 逐项点名，且顺序 = 赔率升序（与截断前的顺序一致）。
    listed = re.findall(r'(\d-\d|[胜平负]其它) (\d+\.\d{2})', note)
    assert listed == EXCLUDED_25, listed
    # 数对得上：市均项数 = 入围项数 + 未入表项数。
    matrix = sm.build_goal_odds_matrix(MARKET_25, {}, home='曼联', away='考文垂')
    assert matrix.available_market_count == len(matrix.selected) + len(listed) == 25
    assert len(matrix.selected) == sm.GOAL_MATRIX_TOP_N
    # 被截掉的比分一个都不在网格里（否则就是既入表又「未入表」）。
    grid = '\n'.join(ln for page in pages for ln in page.split('\n') if '|' in ln)
    for score, _odds in EXCLUDED_25:
        assert not re.search(rf'(?<![\d-]){re.escape(score)}(?![\d-])', grid), score
    # 披露只写在最后一页。
    assert '未入表' not in pages[0]


def test_truncation_note_wraps_instead_of_truncating_and_stays_out_of_the_grid() -> None:
    pages = _pages(MARKET_25)
    tail = _tail(pages[-1])
    assert len(tail) >= 2, f'9 项一行放不下，必须换行而不是截断：{tail!r}'
    grid_width = {_w(ln) for ln in pages[-1].split('\n') if '|' in ln}
    assert len(grid_width) == 1
    for line in tail:
        assert '|' not in line, f'注释混进了网格分隔符：{line!r}'
        assert not line.endswith(' '), line
        assert _w(line) <= next(iter(grid_width)), f'注释比表宽：{line!r}'


def test_market_15_keeps_the_short_note_and_writes_no_excluded_list() -> None:
    assert len(MARKET_15) == 15
    pages = _pages(MARKET_15)
    tail = _tail(pages[-1])
    assert [ln.strip() for ln in tail[:2]] == [
        '注：真实市均仅 15 项，前 16 不足（已按实际 15 项出表）', LEGEND,
    ], tail
    # 表更窄时口径句折成两行，宽时一行——两种都合法，只要求口径说明完整
    assert ''.join(ln.strip() for ln in tail[2:]) == sm.GOAL_MATRIX_PER_GOAL_LEGEND, tail
    assert '未入表' not in '\n'.join(pages)


def test_exactly_16_writes_neither_short_nor_excluded_note() -> None:
    market = dict(sorted(MARKET_25.items(), key=lambda kv: kv[1])[:16])
    pages = _pages(market)
    text = '\n'.join(pages)
    assert '未入表' not in text and '前 16 不足' not in text
    tail = [ln.strip() for ln in _tail(pages[-1])]
    assert tail[0] == f'注：{LEGEND}', tail
    assert ''.join(tail[1:]) == sm.GOAL_MATRIX_PER_GOAL_LEGEND, tail


# --------------------------------------------------------------------------- #
# 2. `—` 的含义写一次
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('n', [25, 16, 15])
def test_dash_legend_appears_exactly_once_on_the_last_page_tail(n: int) -> None:
    market = MARKET_25 if n == 25 else (
        MARKET_15 if n == 15 else dict(sorted(MARKET_25.items(), key=lambda kv: kv[1])[:16]))
    pages = _pages(market)
    joined = '\n'.join(pages)
    assert joined.count(LEGEND) == 1, joined[-300:]
    assert any(LEGEND in ln for ln in _tail(pages[-1]))
    # 不在每个格子里重复解释：网格行里没有这句的任何片段。
    for line in joined.split('\n'):
        if '|' in line:
            assert '未抓取' not in line and '无入围' not in line, line


# --------------------------------------------------------------------------- #
# 3. 注释在等宽块外、同一条消息里、紧跟表尾
# --------------------------------------------------------------------------- #
def test_note_is_outside_pre_but_in_the_same_message_right_after_the_table() -> None:
    rec = {'correct_score_page_avg': dict(MARKET_25), 'home': '曼联', 'away': '考文垂'}
    msg = sm.format_goal_odds_matrix_messages(rec, 'M25')[0]
    html = DSA.format_matrix_dual_prejudge_html(msg)
    chunks = pipe.split_tg_html_preserving_pre(html, 4000)
    assert len(chunks) == 3
    last = chunks[-1]
    assert last.count('<pre>') == 1 and last.count('</pre>') == 1
    inside = last[last.index('<pre>'):last.index('</pre>')]
    assert '未入表' not in inside and '未抓取' not in inside
    after = last[last.index('</pre>') + len('</pre>'):]
    assert after.startswith('\n  注：市均 25 项'), after[:60]
    assert '未入表' not in chunks[0]


# --------------------------------------------------------------------------- #
# 4. send_tg 页码标记：单独成行，与后续 <pre> 之间至少一个空行
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _isolate_tg_delivery_state():
    """send_tg 的「本轮不可达」是进程级状态，用例之间必须隔离。"""
    app.reset_tg_delivery_state()
    yield
    app.reset_tg_delivery_state()


def _send(html: str, monkeypatch) -> list[str]:
    posts: list[str] = []

    def _fake_post(url, payload):
        posts.append(payload['text'])
        return True

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:AAFakeTokenForOfflineTestsOnly')
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')
    monkeypatch.setattr(app.time, 'sleep', lambda *_a: None)
    with contextlib.redirect_stdout(io.StringIO()):
        assert app.send_tg(html, parse_mode='HTML') is True
    return posts


def _assert_marker_layout(text: str, marker: str) -> None:
    lines = text.split('\n')
    at = [i for i, ln in enumerate(lines) if marker in ln]
    assert len(at) == 1, f'{marker} 出现 {len(at)} 次：{text[:120]!r}'
    idx = at[0]
    assert lines[idx] == marker, f'{marker} 没有单独成行：{lines[idx]!r}'
    nxt = next((i for i in range(idx + 1, len(lines)) if '<pre>' in lines[i]), None)
    if nxt is not None:
        gap = lines[idx + 1:nxt]
        assert any(not ln.strip() for ln in gap), (
            f'{marker} 与后续 <pre> 之间没有空行：{lines[idx:nxt + 1]!r}'
        )


def _report_html() -> str:
    rec = {'correct_score_page_avg': dict(MARKET_25), 'home': '曼联', 'away': '考文垂'}
    sections = [TITLE_LINE, '🧠【DeepSeek 数据分析研判报告】\n  正文一段。']
    sections += ['\x0c' + g for g in sm.format_goal_odds_matrix_messages(rec, 'M25')]
    return DSA.format_matrix_dual_prejudge_html('\n\n'.join(sections))


def test_real_report_every_marker_is_alone_and_separated_from_pre(monkeypatch) -> None:
    # 抬头 + 正文一条，市均前16 三页各一条 = 4 条（页数从 2 变 3 后多一条）。
    posts = _send(_report_html(), monkeypatch)
    assert len(posts) == 4, [p[:40] for p in posts]
    for index, text in enumerate(posts, 1):
        _assert_marker_layout(text, f'[{index}/{len(posts)}]')


def test_chunk_that_starts_with_pre_gets_a_blank_line_after_the_marker(monkeypatch) -> None:
    """页首就是 `<pre>`（矩阵块）：标记之后必须是 `\\n\\n` 而不是 `\\n`。"""
    html = (
        '<pre>| 进球 | 0球 |\n| 均 | 15.00 |</pre>\x0c'
        '<pre>| 胜 | 2-1 |\n| 平 | 1-1 |</pre>\n研判正文：方向锁【负】。'
    )
    posts = _send(html, monkeypatch)
    assert len(posts) == 2
    assert posts[0].startswith('[1/2]\n\n<pre>'), repr(posts[0][:30])
    assert posts[1].startswith('[2/2]\n\n<pre>'), repr(posts[1][:30])
    for index, text in enumerate(posts, 1):
        _assert_marker_layout(text, f'[{index}/2]')


def test_keep_title_branch_leaves_a_blank_line_before_pre(monkeypatch) -> None:
    """抬头行之后插标记；标记之后紧接 `<pre>` 时同样留空行。"""
    html = (
        f'<b>{TITLE_LINE}</b>\n<pre>| 进球 | 0球 |\n| 均 | 15.00 |</pre>\x0c'
        '研判正文：方向锁【负】。'
    )
    posts = _send(html, monkeypatch)
    assert len(posts) == 2
    first = posts[0].split('\n')
    assert first[0] == f'<b>{TITLE_LINE}</b>' and first[1] == '[1/2]', first[:3]
    assert first[2] == '' and first[3].startswith('<pre>'), first[:4]
    for index, text in enumerate(posts, 1):
        _assert_marker_layout(text, f'[{index}/2]')


# --------------------------------------------------------------------------- #
# 5. 三页绝不拼成一条
# --------------------------------------------------------------------------- #
def _strip_marker(text: str) -> list[str]:
    return [ln for ln in text.split('\n') if ln.strip() and not re.fullmatch(r'\[\d+/\d+\]', ln)]


def test_three_matrix_pages_are_three_messages_each_with_its_own_title(monkeypatch) -> None:
    posts = _send(_report_html(), monkeypatch)
    goal_posts = [p for p in posts if GOAL_TITLE in p]
    assert len(goal_posts) == 3, [p[:60] for p in posts]
    pages = [_strip_marker(re.sub(r'</?pre>', '', p)) for p in goal_posts]
    for no, lines in enumerate(pages, 1):
        assert lines[0] == GOAL_TITLE, lines[:2]
        assert lines[1].startswith(f'第{no}页'), lines[:2]
        assert sum(GOAL_TITLE in ln for ln in lines) == 1, '同一条里出现了两个页标题'
    own = [set(lines) for lines in pages]
    # 每一页都不许混进**其它任意一页**的独有行（2 页时只比一对，3 页要比三对）。
    for a in range(len(pages)):
        for b in range(len(pages)):
            if a == b:
                continue
            foreign = own[b] - own[a]
            leaked = [ln for ln in pages[a] if ln in foreign]
            assert not leaked, f'第 {a + 1} 页里混进了第 {b + 1} 页的行：{leaked[:3]}'
    # 用户样例里的「表格行 + 下一页标题」同行形态绝不出现。
    for text in posts:
        for line in text.split('\n'):
            assert not ('|' in line and '【市均前16' in line), line
