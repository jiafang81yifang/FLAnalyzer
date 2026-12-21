"""「同一页发了两次」——用**实盘原文**钉判据与装配链路。

## 现场

2026-12-11 实盘 TG 报告 6 页，第 3 页与第 4 页是同一个页面
（`⚽【0球~7+ 均赔/比分表】0球~2球（1/3）` + 同一张表）。原文逐字节保存在
`tests/fixtures/tg_duplicate_pair_real.txt`（从 Project store
`internal/2026-12-12-duplicate-pair.txt` 照抄），两条的**唯一**差异是：

    第 3 条：「数据缺口（表内显示为 —）：…」行之后**直接**接表头 `|  进球   |`
    第 4 条：「数据缺口（表内显示为 —）：…」行与表头之间**多一个空行**

所以：

* `part.strip()` 判等**抓不到**这对重复（`test_strip_is_not_enough_...` 钉死这点，
  反向证明「用 strip 当判等键」是个假修复）；
* 判等键必须先做**行级归一**（去每行首尾空白 + 空行不参与）才判得出来
  （`test_line_level_key_matches_the_real_pair`）。

## 这份文件的五类断言

1. 判据：真实那对原文在旧判据下不等、在新判据下相等；
2. 发送层：喂这对原文，只发一次，且**不静默**——日志点名、`last_tg_send_state()`
   报出丢掉了几段；
3. 装配链路：在真实数据下**不产生**重复页（这条是「根因是否在装配侧」的直接判据）；
4. 页内拆条：一页超长被拆成 n 条时，各条标题带 `第N段/共M段` 续页标记、
   两两不同；n=1 时标题与 `page_title()` 逐字相同；拆开后的表体拼回来逐行等于
   不拆分时那一页；
5. 边界：拆分出的各条正文不同，发送层**不许**按标题丢（同名 ≠ 同内容）。
"""
from __future__ import annotations

import importlib
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
tgt = importlib.import_module('tg_goal_table')

PAIR_PATH = ROOT / 'tests' / 'fixtures' / 'tg_duplicate_pair_real.txt'
PAGE1_TITLE = '⚽【0球~7+ 均赔/比分表】0球~2球（1/3）'


def _pair() -> tuple[str, str]:
    """从夹具里切出那两条原文（按 `=====` 分隔行，逐字节保留）。"""
    lines = PAIR_PATH.read_text(encoding='utf-8').split('\n')
    seps = [i for i, ln in enumerate(lines) if ln.startswith('=====')]
    assert len(seps) >= 2, f'夹具格式变了：{seps}'
    out = []
    for start in seps[:2]:
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i].startswith('=====')),
            len(lines),
        )
        block = lines[start + 1:end]
        while block and not block[-1].strip():
            block.pop()
        out.append('\n'.join(block))
    first, second = out
    assert first.startswith(PAGE1_TITLE), first[:60]
    assert second.startswith(PAGE1_TITLE), second[:60]
    return first, second


def _line_key(part: str) -> str:
    """行级归一键：去每行首尾空白，空行不参与（与 `send_tg` 里的实现同一口径）。"""
    return '\n'.join(
        stripped for stripped in (ln.strip() for ln in str(part).split('\n')) if stripped
    )


# --------------------------------------------------------------------------- #
# 一、判据：旧判据抓不到，新判据抓得到
# --------------------------------------------------------------------------- #
def test_the_two_real_pages_differ_only_by_one_blank_line() -> None:
    """先把现场钉死：两条原文唯一的差别就是「缺口行与表头之间那个空行」。"""
    first, second = _pair()
    a, b = first.split('\n'), second.split('\n')
    assert len(a) == 14 and len(b) == 15, (len(a), len(b))
    # 第 4 条多出来的那个空行就在「数据缺口…」之后、表头之前。
    blank_at = next(i for i, ln in enumerate(b) if not ln.strip())
    assert b[blank_at - 1].startswith('数据缺口'), b[blank_at - 1]
    assert b[blank_at + 1].startswith('|  进球'), b[blank_at + 1]
    # 去掉那个空行之后，两条逐字节相同。
    b_no_blank = [ln for i, ln in enumerate(b) if i != blank_at]
    assert '\n'.join(b_no_blank) == first


def test_strip_is_not_enough_because_of_the_extra_blank_line() -> None:
    """反向：`part.strip()` 判等**抓不到**这对重复——所以拿它当去重键是假修复。"""
    first, second = _pair()
    assert first.strip() != second.strip(), '两条被判定为逐字相同，现场已失真'
    # 差异确实只在空行：行数差 1，且那一条多出来的行是空行。
    assert len(second.split('\n')) == len(first.split('\n')) + 1
    blanks_first = sum(1 for ln in first.split('\n') if not ln.strip())
    blanks_second = sum(1 for ln in second.split('\n') if not ln.strip())
    assert blanks_second == blanks_first + 1


def test_line_level_key_matches_the_real_pair() -> None:
    """行级归一键（空行不参与）把这对原文判成同一段。"""
    first, second = _pair()
    assert _line_key(first) == _line_key(second)
    # 归一后仍是完整的一页：标题 + 4 行说明 + 9 行表体。
    key_lines = _line_key(first).split('\n')
    assert key_lines[0] == PAGE1_TITLE
    assert len(key_lines) == 14, key_lines
    assert key_lines[-1].startswith('| 球均赔')


# --------------------------------------------------------------------------- #
# 二、发送层：不重发，且**不静默**
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _isolate_tg_delivery_state():
    app.reset_tg_delivery_state()
    yield
    app.reset_tg_delivery_state()


def test_send_tg_drops_the_real_duplicate_page_and_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """喂真实那对原文：只发一次，日志点名，`last_tg_send_state()` 报出丢了 1 段。

    判据是**行级归一等**，不是 `strip()` 等——这正是现场那两条的形态。
    同时断言「不静默」：日志里必须有一行说清「哪一段与哪一段重复、报告不完整」，
    并且 `last_tg_send_state()` 把 `dropped` 报出来供调用方核对。
    """
    first, second = _pair()
    third = f'⚽【0球~7+ 均赔/比分表】3球~5球（2/3）\n<pre>| 3球 | 4球 |\n| 7.21 | 8.48 |</pre>'

    posted: list[str] = []

    def _fake_post(url, payload):
        posted.append(str(payload.get('text') or ''))
        return True

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')
    monkeypatch.setattr(app.time, 'sleep', lambda *_a: None)

    report = '\x0c'.join([first, second, third])
    ok = app.send_tg(report, parse_mode=None)

    assert ok is True
    # 现场是「同一页发了两次」：第 2 段被判定为第 1 段的重复，只发 2 条。
    assert len(posted) == 2, [p[:40] for p in posted]
    assert sum(PAGE1_TITLE in text for text in posted) == 1
    # 不静默：状态里报出丢掉 1 段，日志里点名「重复 / 报告不完整」。
    state = app.last_tg_send_state()
    assert state == {'total': 2, 'sent': 2, 'dropped': 1}, state
    log = capsys.readouterr().out
    assert '行级归一后完全相同' in log, log[:800]
    assert '报告不完整' in log, log[:800]


def test_a_report_without_duplicates_reports_zero_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正常报告（三页各不相同）不许误伤：`dropped` 必须是 0。"""
    posts: list[str] = []
    monkeypatch.setattr(
        app, '_tg_post', lambda url, payload: posts.append(str(payload.get('text') or '')) or True,
    )
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')
    monkeypatch.setattr(app.time, 'sleep', lambda *_a: None)
    pages = [
        f'{PAGE1_TITLE}\n<pre>| 0球 | 1球 |\n| 3.40 | 5.70 |</pre>',
        '⚽【0球~7+ 均赔/比分表】3球~5球（2/3）\n<pre>| 3球 | 4球 |\n| 7.21 | 8.48 |</pre>',
        '⚽【0球~7+ 均赔/比分表】6球~7+（3/3）\n<pre>| 6球 | 7+ |\n| 12.30 | 9.12 |</pre>',
    ]
    assert app.send_tg('\x0c'.join(pages), parse_mode=None) is True
    assert app.last_tg_send_state() == {'total': 3, 'sent': 3, 'dropped': 0}
    assert len(posts) == 3


# --------------------------------------------------------------------------- #
# 三、装配链路：真实数据下不产生重复页（根因在不在装配侧的判据）
# --------------------------------------------------------------------------- #
def _real_goal_payload() -> dict:
    """证据第一场：市均不可用（cs_n=0），31 项全部来自竞彩官方。"""
    jc = {
        '1-0': 11.00, '2-0': 21.00, '2-1': 9.60, '3-0': 27.00, '3-1': 16.40,
        '3-2': 16.80, '4-0': 54.00, '4-1': 32.00, '4-2': 33.40, '5-0': 80.00,
        '5-1': 70.00, '5-2': 88.00, '0-0': 10.50, '1-1': 5.70, '2-2': 9.70,
        '3-3': 21.50, '0-1': 6.00, '0-2': 7.50, '1-2': 9.10, '0-3': 21.00,
        '1-3': 13.30, '2-3': 14.90, '0-4': 37.60, '1-4': 24.30, '2-4': 26.90,
        '0-5': 60.00, '1-5': 44.00, '2-5': 52.00, '胜其它': 47.10,
        '平其它': 72.40, '负其它': 41.00,
    }
    rec = {
        'cn_name': '清水鼓动 vs 神户胜利',
        'jc_score_odds': {k: {'odds': v} for k, v in jc.items()},
        'correct_score_jc_official': dict(jc),
        'api_football_market': {
            'total_goals': {f'{i}球' if i < 7 else '7+': round(3.5 + i, 2) for i in range(8)},
        },
        'six_market_mobile': {
            'total_goals_odds': {str(i): round(9.5 + i, 2) for i in range(8)},
        },
    }
    return app.goal_table_payload(rec, {})


def test_the_real_assembly_chain_produces_no_duplicate_page() -> None:
    """真实数据走完整装配链路：0球~7+ 表的每一页在最终正文里只出现一次。

    这条是「重复页的产生路径在不在装配侧」的直接判据。当前实测：不在
    （每一步之后页 1 标题都只出现 1 次），所以发送层那道去重只是兜底，
    不是根因修复——真找到路径后应当把兜底降级为断言。
    """
    built = _real_goal_payload()
    assert built.get('available') is True, built.get('reason')
    pages = app.build_goal_table_tg_messages(built)
    assert len(pages) == 3, [p.splitlines()[0] for p in pages]
    assert len(set(pages)) == 3, '三页正文有重复'

    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 清水鼓动 vs 神户胜利',
        goal_table_tg_lines=pages,
        heat_tg_lines=['🔥【市热对照】', '  市热 0 项｜市短 0 项'],
        desc_lines=['🧠【数据分析研判报告】', '  ①比分 2-1 ②比分 0-3'],
        ds_payload={},
    )
    report = '\n\n'.join(sections)
    analyzer = pipe.DeepSeekAnalyzer
    # 逐道后处理都要查一遍：哪一步开始变成两份，就是哪一步的问题。
    stages = [
        ('装配', report),
        ('pin_match_title_first', analyzer.pin_match_title_first(report)),
        ('collapse_repeated_judgment_blocks',
         analyzer.collapse_repeated_judgment_blocks(report)),
        ('strip_judgment_tg_suppressed_sections',
         analyzer.strip_judgment_tg_suppressed_sections(report)),
    ]
    for name, text in stages:
        count = str(text).count(PAGE1_TITLE)
        assert count == 1, f'「{name}」之后页 1 出现 {count} 次'

    html = analyzer.format_matrix_dual_prejudge_html(stages[-1][1])
    assert html.count(PAGE1_TITLE) == 1, 'HTML 渲染把页 1 渲染了两遍'
    chunks = pipe.split_tg_html_preserving_pre(html, 4000)
    holders = [c for c in chunks if PAGE1_TITLE in c]
    assert len(holders) == 1, f'页 1 落进了 {len(holders)} 个 chunk'


# --------------------------------------------------------------------------- #
# 四、页标题重复：渲染器**会**重复，发送层**不会**丢掉（两种形状不同）
# --------------------------------------------------------------------------- #
def _wide_overflow_pages() -> list[str]:
    """把 0/1/2 球那一页顶过 4096 的真实宽带比分形状（一档里多个比分）。

    澳客一档常有多项比分（`2-1 / 3-0`），一档塞满 16 项时该页自身就超单条上限，
    `_page_messages` 必须按行再拆——`391b952` 的原实现里拆出来的**每条都重挂
    同一个页标题**。
    """
    scores = '/'.join(['2-1', '3-0', '1-0', '0-1'] * 4)
    odds = '/'.join(['9.75', '27.00', '11.00', '6.00'] * 4)
    data = {
        key: {col: ('1' if key == 'avg' else scores if key.endswith('_score') else odds)
              for col in tgt.COLS}
        for key in tgt.DATA_KEYS
    }
    return tgt.build_goal_table_section(
        data, compact=True, use_html_pre=False, source_note='出处' * 600,
    )


def test_renderer_marks_every_split_part_with_its_own_title() -> None:
    """一页超长被按行拆开时，**每条标题都带续页标记**，且两两不同。

    缺陷现场（用户 2026-12-11 亲测）：一页被拆成 8 条，8 条顶着同一个页标题
    `⚽【0球~7+ 均赔/比分表】0球~2球（1/3）` 发给读者——读者无法分辨是第几段，
    也无法知道表在哪里断。

    修法在渲染层：拆分时标题追加 `第N段/共M段`（中文，无拉丁字符）。
    本用例用真实宽带比分形状把该页顶过 4096，断言标记齐全、段落数自洽。
    """
    pages = _wide_overflow_pages()
    titles = [page.splitlines()[0] for page in pages]
    page1_titles = [t for t in titles if t.startswith(PAGE1_TITLE)]
    assert len(page1_titles) >= 2, titles
    # 每条都带「第N段/共M段」，且 N 从 1 递增、M 等于该页实际段数。
    total = len(page1_titles)
    for index, title in enumerate(page1_titles, 1):
        assert title == f'{PAGE1_TITLE}第{index}段/共{total}段', title
    # 整份输出里页标题两两不同（续页标记让它们互不相同）。
    assert len(titles) == len(set(titles)), f'页标题仍重复：{titles}'
    # 标记必须是中文，不许夹拉丁字符。
    assert not re.search(r'[A-Za-z]', ''.join(page1_titles).replace(PAGE1_TITLE, ''))
    # 没被拆的那两页标题一字不动。
    assert titles[-2] == '⚽【0球~7+ 均赔/比分表】3球~5球（2/3）'
    assert titles[-1] == '⚽【0球~7+ 均赔/比分表】6球~7+（3/3）'


def test_no_page_title_repeats_in_one_rendered_output() -> None:
    """同一份渲染输出里页标题不得重复（一页被拆成 n 条时各条带自己的续页标记）。

    修复前（`391b952`）实测红：

        pages = 4 [3858, 859, 3101, 2113]
          [1] ⚽【0球~7+ 均赔/比分表】0球~2球（1/3）
          [2] ⚽【0球~7+ 均赔/比分表】0球~2球（1/3）   ← 与第 1 条同名
        重复页标题数 = 1
        E   assert 4 == 3

    修复后：第 1、2 条分别带 `第1段/共2段`、`第2段/共2段`，标题两两不同。
    """
    pages = _wide_overflow_pages()
    titles = [page.splitlines()[0] for page in pages]
    assert len(titles) == len(set(titles)), f'页标题重复：{titles}'
    # 每条消息本身仍不超 Telegram 上限（续页标记只加了标题，表体没变胖）。
    assert all(len(page) <= tgt.TELEGRAM_TEXT_LIMIT for page in pages), [
        len(page) for page in pages
    ]


def test_split_parts_rejoin_to_exactly_the_unsplit_page() -> None:
    """拆分后各段表体拼起来**逐行等于**不拆分时那一页：信息不丢、不重。

    「不拆分时的那一页」由 `build_goal_table_pages_lines` 直接给出（它不做长度切分），
    所以这是拿两个独立出口互相对拍，不是自证。各段都重挂表头，拼接时去掉每段第一行。
    """
    pages = _wide_overflow_pages()
    page1_parts = [page for page in pages if page.splitlines()[0].startswith(PAGE1_TITLE)]
    assert len(page1_parts) >= 2, [p.splitlines()[0] for p in pages]

    def grid_rows(message: str) -> list[str]:
        return [ln for ln in message.split('\n') if ln.startswith('|')]

    rejoined: list[str] = []
    for part in page1_parts:
        rows = grid_rows(part)
        assert rows and '进球' in rows[0], rows[:1]      # 每段都重挂表头
        rejoined.extend(rows[1:])                        # 去掉重挂的表头

    scores = '/'.join(['2-1', '3-0', '1-0', '0-1'] * 4)
    odds = '/'.join(['9.75', '27.00', '11.00', '6.00'] * 4)
    data = {
        key: {col: ('1' if key == 'avg' else scores if key.endswith('_score') else odds)
              for col in tgt.COLS}
        for key in tgt.DATA_KEYS
    }
    unsplit = tgt.build_goal_table_pages_lines(data, compact=True)[0][1:]
    assert rejoined == unsplit, (
        f'拼接后与不拆分时不一致：拼接 {len(rejoined)} 行 / 原 {len(unsplit)} 行'
    )


def test_send_layer_does_not_drop_split_parts_because_their_bodies_differ(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """页内拆分出来的两条**正文不同**，发送层不许丢——丢了就是丢数据。

    这一条划清两种形状的边界，避免把「同一页被拆开」误当成「同一页发两遍」：

      * 实盘那对重复页（夹具 `tg_duplicate_pair_real.txt`）：**同一页**发两遍，
        行级归一后正文完全相同 → 发送层丢第二条（信息无损失），见上文用例；
      * 页内拆分（本用例）：同一页被切成两段，**正文是这一页的不同行**
        → 发送层必须原样发出两段，`dropped` 必须是 0。

    拆分后两段的页标题由渲染层加上续页标记（`第1段/共2段` / `第2段/共2段`），
    所以标题也不再相同；但**判据是正文**，与标题无关——即便有人把标题改回同名，
    发送层也不能因此丢段（`dropped` 仍须为 0）。
    """
    pages = _wide_overflow_pages()
    posted: list[str] = []
    monkeypatch.setattr(
        app, '_tg_post',
        lambda url, payload: posted.append(str(payload.get('text') or '')) or True,
    )
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')
    monkeypatch.setattr(app.time, 'sleep', lambda *_a: None)

    assert app.send_tg('\x0c'.join(pages), parse_mode=None) is True
    assert len(posted) == 4, [p[:40] for p in posted]
    state = app.last_tg_send_state()
    assert state == {'total': 4, 'sent': 4, 'dropped': 0}, state

    def first_line(text: str) -> str:
        return next(
            ln for ln in text.split('\n')
            if ln.strip() and not ln.strip().startswith('[')
        )

    # 前两条都是第 1 页的两段：标题带各自的续页标记，正文不同。
    assert first_line(posted[0]) == f'{PAGE1_TITLE}第1段/共2段', first_line(posted[0])
    assert first_line(posted[1]) == f'{PAGE1_TITLE}第2段/共2段', first_line(posted[1])
    assert posted[0] != posted[1], '两段内容相同，夹具已失真'
