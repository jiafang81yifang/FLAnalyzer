"""整份 TG 报告不得有任何重复行（通用守卫，不是逐处补丁）。

用户原话：「将所有重复的TG报告输出全部重合」——同一信息在报告里只出现一次。

## 这条测试为什么是「通用」的

它不点名任何一处具体重复。它把**一份完整报告**渲染出来，然后断言：

    任意非表头、非页码、非空行、非「页首小节身份行」的整行文本，
    在整份报告里不得出现两次。

所以以后任何人在装配层、渲染器或模型正文里新增一处重复，这条测试都会红，
而不需要有人想起来给新缺陷补一条专用断言。本次修掉的每一处另有专用断言
（见文件末尾「本次修掉的每一处」一节），通用守卫负责将来。

## 判定口径

* **判据是整份报告**，不是单页。一份报告是发给同一个读者看的：同一句话在
  相邻两页各说一次，与在同一页说两次没有区别。跨页豁免只留给「删掉读者就没有
  定位信息」的三类行（页码、每页重挂的列头、页首的小节身份行），见下。
* **`\x0c` 仍要先切开**：判据需要知道每一行落在哪一页，才能判断「这是不是这一页
  的第一条内容」——跨页合法重复的豁免正是靠这个位置信息。
  这与 `collapse_repeated_judgment_blocks` 的规则同源（它也只合并同一页内的
  同名章节），两处不可能对「什么是跨页合法重复」给出不同答案。
* **剥掉 HTML**：报告在 Telegram 上是 HTML。`<b>[周六001] …</b>` 与
  `<pre>…</pre>` 剥掉标签后才是读者真正看到的文本；`<pre>` 内的表格行同样参与
  判据（同一页里同一行表格出现两次就是重复）。
* **列头行豁免**：分页后每一页都要重挂表头（`| 进球 | 0球 | 1球 |`），读者才知道
  这一页是哪张表的哪几列。判据按**形态**识别「整行只有列名、没有任何读数格」，
  不是按表名——`| 进球 | 0球 | 1球 |` 与 `| 进球 | 4球 | 5球 |` 是两页各自的列头。
* **页码/分页标记豁免**：`[1/6]`、`第1页 0-3球` 这类是**位置标签**，
  每条 Telegram 消息独立可见，必须本页内自洽。

白名单在 `_allowed_repeat_reason()` 里，**每一项都写清为什么合法**——不是
一串正则，而是「这一行为什么可以重复」的可读理由。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    app = importlib.import_module('app_v84_hermes')
    sm = importlib.import_module('score_matrices')
    tgt = importlib.import_module('tg_goal_table')

DSA = pipe.DeepSeekAnalyzer

_TAG_RE = re.compile(r'<[^>]+>')
#: 分页标记：Telegram 的 `[2/6]` 与各段自己的 `第1页 0-3球`。
_PAGE_TAG_RE = re.compile(r'^\[\d+/\d+\]|^第\d+页\b')


def _strip(text: str) -> str:
    """剥掉 HTML 标签并还原实体，得到读者真正看到的文本。"""
    plain = _TAG_RE.sub('', text)
    for entity, char in (('&lt;', '<'), ('&gt;', '>'), ('&amp;', '&'),
                         ('&quot;', '"'), ('&#x27;', "'")):
        plain = plain.replace(entity, char)
    return plain


def _norm(line: str) -> str:
    """判据：只折叠空白。标点/数字一个字都不改（那会把两条真读数读成同一条）。"""
    return re.sub(r'[\s\u3000]+', ' ', line).strip()


# --------------------------------------------------------------------------- #
# 夹具：一份完整报告，走真实装配链路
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
#: 三向比分/赔率逐档不同（真实表的形状）。用同一个值铺满整行会让两张
#: 分页表出现字面相同的行，那是**夹具**的问题，不是报告的重复。
_GOAL_WIN = [('—', '1-0', '2-0', '2-1', '3-1', '3-2', '—', '—')]
_GOAL_DRAW = [('0-0', '—', '1-1', '—', '2-2', '—', '3-3', '—')]
_GOAL_LOSE = [('—', '0-1', '0-2', '1-2', '1-3', '2-3', '0-4', '2-5')]
_GOAL_WIN_ODDS = [('—', '15.07', '25.35', '18.92', '16.23', '99.44', '—', '—')]
_GOAL_DRAW_ODDS = [('17.13', '—', '7.81', '—', '16.49', '—', '51.53', '—')]
_GOAL_LOSE_ODDS = [('—', '9.69', '9.41', '12.12', '33.88', '50.31', '54.92', '171.77')]


def _goal_column(values: list[str]) -> dict[str, str]:
    """8 个球数列各取一个不同的值（真实表的形状）。"""
    return dict(zip(tgt.COLS, values))


GOAL_SAMPLE = {
    'avg': {'0球': '18.05', '1球': '13.70', '2球': '13.66', '3球': '13.42',
            '4球': '8.10', '5球': '9.90', '6球': '12.30', '7+': '9.12'},
    'win_score': _goal_column(_GOAL_WIN[0]),
    'win_odds': _goal_column(_GOAL_WIN_ODDS[0]),
    'draw_score': _goal_column(_GOAL_DRAW[0]),
    'draw_odds': _goal_column(_GOAL_DRAW_ODDS[0]),
    'lose_score': _goal_column(_GOAL_LOSE[0]),
    'lose_odds': _goal_column(_GOAL_LOSE_ODDS[0]),
}
HOME, AWAY = '海牙', '乌德勒支'
TITLE = f'[周日004] {HOME} vs {AWAY} 2026-11-29 21:30'


def _pack() -> dict:
    jc = dict(MARKET)
    for index, score in enumerate(HOT):
        jc[score] = round(MARKET[score] - (index + 1) * 0.5, 2)
    for index, score in enumerate(SHORT):
        jc[score] = round(MARKET[score] + (index + 1) * 0.5, 2)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=MARKET,
        lam_home=1.45, lam_away=1.10,
        market_provenance={score: 'desktop_cs' for score in MARKET},
    )


def _rec() -> dict:
    matrix_jc = {score: {'odds': round(value + 0.5, 2), 'heat_seats': index % 6}
                 for index, (score, value) in enumerate(MARKET.items())}
    return {
        'correct_score_page_avg': dict(MARKET),
        'correct_score_books_avg': dict(MARKET),
        'correct_score_jc_official': {k: {'odds': v + 0.5} for k, v in MARKET.items()},
        'jc_score_odds': matrix_jc,
        'score_market_heat': {
            'ranking': [{'score': s, 'rank': i + 1}
                        for i, s in enumerate(sm.THIRTY_ONE_SCORES)],
        },
        'home': HOME, 'away': AWAY,
    }


def build_full_report() -> str:
    """走真实装配链路：段序、分页符、渲染器全部是生产代码。"""
    pack = _pack()
    rec = _rec()
    sections = DSA.build_deepseek_only_tg_sections(
        title_line=TITLE,
        kickoff='2026-11-29 21:30',
        match_no='周日004',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        goal_table_tg_lines=tgt.build_goal_table_messages_text(GOAL_SAMPLE),
        ds_payload={'theo_mkt_31_pack': pack, 'home': HOME, 'away': AWAY},
        heat_tg_lines=['🔥【市热对照】', '  市热 11 项｜市短 14 项'],
        jc_vs_hot_tg_lines=['📊【市热×竞彩】', '  1-1 市热 8.05｜竞彩 8.55'],
        desc_lines=[DSA.JUDGMENT_SHELL_MARKER, '  一、方向：负。', '  正文一段。'],
        home=HOME, away=AWAY,
    )
    # 三套比分矩阵与市均前16，与 app 的装配位置一致（各自带前置分页符）。
    matrix_pages = sm.format_matrices_tg_messages(dict(rec), match_id='M1')
    if matrix_pages:
        sections.append('\x0c' + '\x0c'.join(matrix_pages))
    for page in sm.format_goal_odds_matrix_messages(dict(rec), mark_id := 'M1'):  # noqa: F841
        sections.append('\x0c' + page)
    body = '\n\n'.join(sections)
    # 缺口横幅：取真实实现产出的那一块，不是手写字符串。
    gap = DSA.data_gap_report(
        boards_missing=['亚盘让球', '大小球'], cs31_missing=[], matrix=None,
    )
    if gap.get('banner'):
        body = gap['banner'] + '\n\n' + body
    body = DSA.pin_match_title_first(body)
    body = DSA.collapse_repeated_judgment_blocks(body)
    return DSA.format_matrix_dual_prejudge_html(body)


# --------------------------------------------------------------------------- #
# 白名单：每一行为什么允许重复
# --------------------------------------------------------------------------- #
def _allowed_repeat_reason(line: str, page_lines: list[str], at: int = 0) -> str:
    """这一行允许重复吗？返回可读理由，空串表示不允许。

    每条都必须能回答「删掉它会损失什么」。回答不上来的，就不该在白名单里。
    """
    text = _norm(line)
    if not text:
        # 空行是段与段之间的分隔。
        return '空行：段间分隔，不承载信息'
    if _PAGE_TAG_RE.match(text):
        # `[2/6]` / `第1页 0-3球`：每页在自己的消息里要能看出是第几页。
        return '页码/分页标记：每条 Telegram 消息独立可见，位置标签必须本页内自洽'
    if _is_blank_grid_row(text):
        # `| | |`：表格里某格没有读数时留的空占位行（例如某方向在该球数档
        # 无报价）。它是**表格结构**的一部分，不是「又说了一遍同一件事」——
        # 删掉它会让上面那一行的比分与下面那一行的赔率错位成一行。
        return '空占位表行：表格结构（该格无读数时的占位），删掉会让相邻两行错位'
    if _is_bare_header(text):
        return '列头行：分页后每页重挂表头，读者才知道这一页是哪张表的哪几列'
    if _is_page_first_anchor(text, page_lines, at):
        return '小节身份行（段名/队名抬头）：分页后它所在页的第一条内容，读者靠它认出这是哪一场哪张表'
    return ''


def _is_blank_grid_row(text: str) -> bool:
    """整行是表格骨架但每一格都空：`| | |` / `|  |  |  |`。

    这种行只出现在表体里给没有读数的格子占位，任何一格有内容就不再是它。
    """
    if '|' not in text and '｜' not in text:
        return False
    body = text.strip().strip('|｜')
    cells = body.split('|' if '|' in text else '｜')
    return bool(cells) and all(not c.strip() for c in cells)


def _is_page_first_anchor(text: str, page_lines: list[str], at: int) -> bool:
    """这一页的**第一条内容行**且是「小节身份行」——重挂表头，不是重复。

    判据两件事同时成立：

      1. 它前面没有任何内容行（只允许页码这类位置标签）；
      2. 它本身就是小节身份：要么是 `主队 对 客队` 抬头，要么带 `【…】` 段名。

    只豁免「这一页的第一条」，不豁免页中间再出现一次——那是同一页里又说了一遍。
    这正是用户要求保留的分页设计：`0球~7+ 表` 与 `市均前16` 的两页各自
    重挂段名，读者翻到第 2 页也知道自己在看哪张表。
    """
    for line in page_lines[:at]:
        stripped = _norm(line)
        if stripped and not _PAGE_TAG_RE.match(stripped):
            return False
    if DSA._TEAM_PAIR_LINE_RE.match(text):
        return True
    if text.startswith('【'):
        return True
    return any(text.startswith(name) for name in DSA.REGISTERED_TG_SECTIONS)


#: 纯列头行的形态：整行全是列名，没有一格是读数。
#: 判据是「没有任何一格像数字/比分」，而不是「这张表是同一张」——两张不同的
#: 表可以有同一组列名（`进球 / 0球 / 1球` 与 `进球 / 4球 / 5球` 在分页后重挂）。
_COLUMN_NAME_RE = re.compile(
    r'^(?:\s*(?:比分|向|方向|市均赔率|竞彩赔率|市-竞差|均差绝对值|Δ|Δ\(pp\)|热|标记|'
    r'名次|相对第1|项数|市短/总项|均市-竞|市均占比|理论占比|进球|均|序|来源|'
    r'\d球|7\+|【?[胜平负]】?|市均|竞彩|赔率|占比|' + '@@' + r')|[|｜\s])+$'
)


def _is_bare_header(text: str) -> bool:
    """一行是否**只有列名**（没有任何读数格）。

    `| 进球 | 0球 | 1球 | 2球 | 3球 |` 是列头；`|   均 | 18.05 | 13.70 | …|`
    有读数，不是列头。判据只看「这一行的每一格是不是列名/空」，不看表。
    """
    if not pipe.is_table_row(text):
        return False
    tokens = [t.strip() for t in text.strip().strip('|｜').split('|' if '|' in text else '｜')]
    if len(tokens) < 2:
        tokens = [t.strip() for t in re.split(r'\s{2,}', text) if t.strip()]
    for token in tokens:
        if not token:
            continue
        if token in {'比分', '向', '方向', '市均赔率', '竞彩赔率', '市-竞差',
                     '均差绝对值', 'Δ', 'Δ(pp)', '热', '标记', '名次', '相对第1',
                     '项数', '市短/总项', '均市-竞', '市均占比', '理论占比',
                     '进球', '均', '序', '来源', '市均', '竞彩', '赔率', '占比',
                     '比分 ', '市热'}:
            continue
        if re.fullmatch(r'\d球|7\+', token):
            continue
        # 只要有一格是「读数」或「比分」，这一行就不是纯列头。
        if re.search(r'\d', token) or token in {'胜其它', '平其它', '负其它'}:
            return False
        if re.fullmatch(r'[【]?[胜平负][】]?', token):
            continue
        return False
    return True


# --------------------------------------------------------------------------- #
# 通用守卫
# --------------------------------------------------------------------------- #
def _duplicate_groups(report: str) -> dict[str, list[tuple[int, int]]]:
    """整份报告里出现两次以上的整行 → [(页号, 行号), ...]。"""
    out: dict[str, list[tuple[int, int]]] = defaultdict(list)
    counts: Counter = Counter()
    entries: list[tuple[str, int, int]] = []
    for page_no, page in enumerate(report.split('\x0c'), 1):
        for line_no, line in enumerate(page.split('\n'), 1):
            text = _norm(_strip(line))
            if not text:
                continue
            counts[text] += 1
            entries.append((text, page_no, line_no))
    for text, page_no, line_no in entries:
        if counts[text] > 1:
            out[text].append((page_no, line_no))
    return out


def test_full_report_has_no_duplicate_line() -> None:
    """通用守卫：整份报告里，任意非表头/非页码/非空行的整行文本不得出现两次。

    判据是**整份报告**，不是单页：一份报告发出去是给同一个读者看的，
    同一句话在相邻两页各说一次，与在同一页说两次没有区别——用户看到的就是
    「说了两遍」。所以跨页豁免只留给「删掉读者就没有定位信息」的三类行：
    页码、每页重挂的列头、以及页首的小节身份行（队名抬头）。
    """
    report = build_full_report()
    assert '\x0c' in report, '夹具必须真的分页，否则跨页豁免的判据没被验证'
    pages = report.split('\x0c')
    offenders: list[str] = []
    for text, places in _duplicate_groups(report).items():
        allowed = all(
            _allowed_repeat_reason(
                text, pages[page_no - 1].split('\n'), line_no - 1,
            )
            for page_no, line_no in places
        )
        if not allowed:
            offenders.append(f'{text!r} × {len(places)} 次（页/行 {places}）')
    assert not offenders, (
        '报告里出现了重复的整行：\n' + '\n'.join(sorted(offenders))
    )


def test_guard_catches_a_planted_duplicate() -> None:
    """反向验证：往报告里塞一行重复，守卫必须红。

    没有这一条，上面那条只是「当前是绿的」——它证明不了自己能抓住新缺陷。
    """
    report = build_full_report()
    marker = '  ⚠️ 这一行是故意重复的哨兵行'
    dup = _duplicate_groups(report + '\n' + marker + '\n' + marker)
    assert _norm(marker) in dup, '守卫看不见塞进去的重复行'
    assert not _allowed_repeat_reason(_norm(marker), [marker])


def test_guard_catches_a_duplicate_across_pages() -> None:
    """反向验证：同一句散文跨两页各说一次，必须红（跨页不是重复的免罪牌）。"""
    report = build_full_report()
    pages = report.split('\x0c')
    marker = '  · 这一句在相邻两页各说了一次'
    pages[0] = pages[0] + '\n' + marker
    pages[1] = marker + '\n' + pages[1]
    dup = _duplicate_groups('\x0c'.join(pages))
    assert _norm(marker) in dup, '跨页重复没有被抓住'


def test_guard_ignores_pagination_headers() -> None:
    """反向验证的另一面：重挂表头/页码/页首队名行**必须**被判为合法。"""
    page_lines = ['[1/2]', '📊 赛事 M1 三套比分矩阵', '【一、31 项比分矩阵】',
                  '| 进球 | 0球 | 1球 |', '| 均 | 18.05 | 13.70 |']
    assert _allowed_repeat_reason('[1/2]', page_lines, 0)
    assert _allowed_repeat_reason('| 进球 | 0球 | 1球 |', page_lines, 3)
    assert _allowed_repeat_reason(f' {HOME} 对 {AWAY}', [f' {HOME} 对 {AWAY}'], 0)
    # 页中间的队名行不豁免（那是同一页里又说了一遍）。
    assert not _allowed_repeat_reason(
        f' {HOME} 对 {AWAY}', ['【段名】', f' {HOME} 对 {AWAY}'], 1,
    )


def test_whitelist_entries_each_carry_a_reason() -> None:
    """白名单里每一项都必须给出可读理由，且不是「随便放行」的空话。"""
    for line in ('[1/2]', '第1页 0-3球', '| 进球 | 0球 | 1球 |', ''):
        reason = _allowed_repeat_reason(line, [], 0)
        assert reason, f'{line!r} 没有理由'
        assert len(reason) > 8, f'{line!r} 的理由太含糊：{reason!r}'
    # 数据行绝不豁免：这是白名单不能变宽的硬边界。
    for line in ('|   均 | 18.05 | 13.70 |', ' 市热(11)：胜1 平2 负8｜头向【负】（8/11）',
                 ' 口径：胜→平→负排序｜市均=澳客手机｜共15项/31'):
        assert not _allowed_repeat_reason(line, [], 0), f'{line!r} 被错误豁免'


# --------------------------------------------------------------------------- #
# 本次修掉的每一处：各一条断言
# --------------------------------------------------------------------------- #
def test_team_pair_line_appears_once_per_page() -> None:
    """① 队名抬头 `主队 对 客队`：修前第 1 页出现 9~10 次（每个矩阵段一次）。"""
    report = build_full_report()
    pages = report.split('\x0c')
    pair = f' {HOME} 对 {AWAY}'
    for index, page in enumerate(pages, 1):
        count = [_norm(_strip(line)) for line in page.split('\n')].count(pair)
        assert count <= 1, f'第 {index} 页的队名抬头出现 {count} 次'


def test_caliber_line_appears_once_per_page() -> None:
    """② 口径行 `口径：胜→平→负排序｜…`：31 表与市均***竞彩表各印一遍，逐字相同。"""
    report = build_full_report()
    for index, page in enumerate(report.split('\x0c'), 1):
        lines = [_norm(_strip(line)) for line in page.split('\n')]
        caliber = [line for line in lines if line.startswith('口径：胜→平→负排序')]
        assert len(caliber) <= 1, f'第 {index} 页的口径行出现 {len(caliber)} 次：{caliber}'


def test_heat_seats_footnote_is_stated_once() -> None:
    """③ `热度席位=…` 脚注：修前三页各挂一次（3×），现在只在末页一次。"""
    report = build_full_report()
    marker = '热度席位=该比分在热度榜的排名位次'
    lines = [_norm(_strip(line)) for line in report.split('\n')]
    hits = [line for line in lines if marker in line]
    assert len(hits) == 1, f'热度席位口径出现 {len(hits)} 次：{hits}'


def test_market_goal_top_matrix_is_not_assembled_twice() -> None:
    """④ `市均前15` 与 `市均前16` 是同一批数字的两种排法：只保留信息量更大的前16。"""
    report = build_full_report()
    plain = _strip(report)
    assert '【市均前16·进球赔率矩阵】' in plain, '前16 必须还在（信息量更大的那一张）'
    assert '市均前15·进球赔率矩阵' not in plain, '前15 已下线，不该再进装配'


def test_missing_odds_list_is_named_once() -> None:
    """⑤ `缺赔` 清单：市短矩阵逐项列全，研判段只留数量，不再重复同一串比分。"""
    report = _strip(build_full_report())
    full_lists = [line for line in report.split('\n')
                  if line.strip().startswith('缺赔') and ' / ' in line]
    assert len(full_lists) <= 1, f'缺赔逐项清单出现了 {len(full_lists)} 次：{full_lists}'


def test_gap_disclosure_is_logged_once() -> None:
    """⑥ 缺口披露：`📉 [缺口披露·…]` 是**唯一**一处打印。

    判据看 `print(` / `f"` 这类**可执行语句行**，不是「这些字出现在源码里」：

      * 多处 docstring 会引用历史两行（`📢 [降级横幅]` / `📉 [缺口进提示词]`）
        来解释「为什么合成一行」，以及说明 `⚠️【本场缺口…】` 那一段已关闭而
        日志必须留下；
      * app 顶部还有一段**内嵌运行时模块的 JSON 载荷**，里面整份模块源码被
        转义成字符串，那些 docstring 的字面量也在其中，但它们不是活代码。

    所以逐行挑「真正会执行的行」（以 `print(` / `f"` / `f'` 起头、或以
    `print` 结尾的参数行），再看那两行旧日志有没有在其中。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    live_lines = [
        line for line in source.split('\n')
        if not line.lstrip().startswith('#')
        and not line.lstrip().startswith(('"', "'", '`'))
        and ('print(' in line or line.lstrip().startswith(('f"', "f'")))
    ]
    live = '\n'.join(live_lines)
    assert '📢 [降级横幅]' not in live, '缺口披露的第二次打印又回来了'
    assert '📉 [缺口进提示词' not in live, '旧的一行又回来了'
    assert '📉 [缺口披露·' in live, '合并后那唯一一行不见了'
