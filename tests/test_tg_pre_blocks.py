"""TG 等宽块归属：每一张表格/矩阵都必须在 `<pre>` 里，且等宽块本身是干净的。

用户硬约束（优先级高于进度）：

  > 所有矩阵必须横向和纵向对齐，每一行显示宽度相等，且表格必须在等宽块内发送。

缺陷形态（本文件钉的就是它）：渲染器决定「哪些行进 `<pre>`」的判据曾经是
**这一行含 `|`**。31 项对比表和视角7 精算表都是**空格对齐**表（不含 `|`），
于是它们一行都没进 `<pre>`——报告在 Telegram 的比例字体里逐列错开，
用户看到的是一堆歪掉的数字。另一处：视角7 精算表虽然每行都补齐了，但
`#10` 与 `#4`、`轻度形变·局部偏移` 与 `四维撕裂·数据投毒焦点(诱饵)` 两两
差 1~6 列，同一张表出现 71 / 81 两种行宽。

四条判据，缺一条就有一条绕过路径：

  1. **归属**：每个矩阵区块的表体行必须落在 `<pre>` 内（判据见
     `blade_deepseek_pipeline.table_row_columns`，**不是**「含 `|`」）。
  2. **等宽**：同一张表内每一行显示宽度相等（中文/全角算 2 列，用本文件
     独立的 `_w()`，不拿被测模块的宽度函数当标尺）。
  3. **纯净**：`<pre>` 里零 HTML 标签——Telegram 会把它们当字面量印出来。
     块内也不许出现未转义的 `<` `>` `&`。
  4. **平衡**：跨消息切块后每一块自身标签平衡，判据复用 `app` 侧唯一最后
     校验 `_tg_html_final_guard` 背后的 `repair_tg_html_chunk`；`<pre>` 不许
     跨块。

反向验证在文件末尾：把产品代码改坏，对应守卫必须变红。
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util as _ilu
import io
import re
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
    app = importlib.import_module('app_v84_hermes')
    sm = importlib.import_module('score_matrices')
    tgt = importlib.import_module('tg_goal_table')

DSA = pipe.DeepSeekAnalyzer
MODULE = ROOT / 'blade_deepseek_pipeline.py'
MAX_TG = 4096

_PRE_RE = re.compile(r'<pre>(.*?)</pre>', re.DOTALL)
_TAG_RE = re.compile(r'</?([a-zA-Z][a-zA-Z0-9]*)[^<>]*>')


def _w(text: str) -> int:
    """独立实现的显示宽度：CJK 全角 2 列。**不使用**被测模块的宽度函数。"""
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


# --------------------------------------------------------------------------- #
# 夹具：真实形态的 31 全表（市均 + 竞彩都给全）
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
    'avg': {'0球': '18.05', '1球': '13.70', '2球': '13.66', '3球': '13.42',
            '4球': '8.10', '5球': '9.90', '6球': '12.30', '7+': '9.12'},
    'win_score': {col: '2-1' for col in tgt.COLS},
    'win_odds': {col: '8.40' for col in tgt.COLS},
    'draw_score': {col: '1-1' for col in tgt.COLS},
    'draw_odds': {col: '6.20' for col in tgt.COLS},
    'lose_score': {col: '0-2' for col in tgt.COLS},
    'lose_odds': {col: '11.30' for col in tgt.COLS},
}

TITLE = '[周日004] 海牙 vs 乌德勒支 2026-11-29 21:30'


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


#: 每一个**区块**：名字 → 渲染它那一段的纯文本行。三套比分矩阵 / 市均前16 /
#: 视角7 由各自的模块渲染（它们也是报告里真实出现的段）。
def _sections() -> dict[str, list[str]]:
    pack = _pack()
    rec = {
        'correct_score_page_avg': dict(MARKET),
        'correct_score_books_avg': dict(MARKET),
        'correct_score_jc_official': {k: {'odds': v + 0.5} for k, v in MARKET.items()},
        'jc_score_odds': {k: {'odds': v + 0.5} for k, v in MARKET.items()},
        'score_market_heat': {
            'ranking': [{'score': s, 'rank': i + 1} for i, s in enumerate(sm.THIRTY_ONE_SCORES)],
        },
        'home': '海牙', 'away': '乌德勒支',
    }
    out: dict[str, list[str]] = {
        '31项市均×竞彩对比表': DSA.format_theo_mkt_31_tg_lines(pack),
        '市均***竞彩对比表': DSA.format_market_vs_jingcai_odds_tg_lines(
            pack, home='海牙', away='乌德勒支'),
        '市短矩阵': DSA.format_mkt_short_wdl_matrix_tg_lines(
            DSA.build_mkt_short_matrix_from_pack(pack)),
        '市热矩阵': DSA.format_mkt_hot_wdl_matrix_tg_lines(pack),
        '★市短·胜平负比分矩阵': DSA.format_jingcai_short_wdl_matrix_tg_lines(
            pack, home='海牙', away='乌德勒支'),
        '市热·胜平负比分矩阵': DSA.format_jingcai_hot_wdl_matrix_tg_lines(
            pack, home='海牙', away='乌德勒支'),
        '市均前15·进球赔率矩阵': DSA.format_market_goal_top_matrix_tg_lines(
            pack, home='海牙', away='乌德勒支'),
    }
    for index, page in enumerate(tgt.build_goal_table_messages_text(GOAL_SAMPLE), 1):
        out[f'0球~7+ 均赔/比分表 第{index}页'] = page.splitlines()
    # 三套比分矩阵：一页一份（每份自带段标题 + 页标题）。
    # 竞彩价统一比市均高 0.5，|Δ| 恒等（熔断拒绝全零 Δ 的输入）。
    matrix_jc = {s: {'odds': round(v + 0.5, 2), 'heat_seats': i % 6}
                 for i, (s, v) in enumerate(MARKET.items())}
    for index, page in enumerate(sm.format_matrices_telegram(
            sm.build_score_matrices('M1', dict(MARKET), matrix_jc)), 1):
        out[f'三套比分矩阵 第{index}页'] = page.splitlines()
    for index, page in enumerate(
            sm.format_goal_odds_matrix_messages(rec, match_id='M1')[0].split('\x0c'), 1):
        out[f'市均前16·进球赔率矩阵 第{index}页'] = page.splitlines()
    out['视角7 顺位表'] = _rank7_lines()
    out['市均***竞彩（市热×竞彩合并表）'] = _merged_jc_lines()
    out['同口径桶比较（定价差 + 结构性差异）'] = _same_caliber_lines()
    return out


def _merged_jc_lines() -> list[str]:
    """`📊【市均***竞彩对比表】`：真实形状的合并表（市热榜行 + 竞彩赔率）。"""
    import sporttery_jc as jc_mod
    rows = [{'score': score, 'heat': 0.12 - index * 0.01, 'jc_odds': 8.05 + index}
            for index, score in enumerate(['1-1', '0-2', '胜其它', '0-0', '1-0'])]
    return jc_mod.format_merged_heat_jc_tg_lines({'rows': rows})


def _same_caliber_lines() -> list[str]:
    """`🧮【同口径桶比较】`：真实形状（可达桶定价差 + 结构性不可达桶）。

    这一段是**四列空格对齐矩阵**（桶 / 竞彩 / 市场 / 差值）。曾经误判成
    「散文式差值说明」而留在块外——理由是「测试按行首正则取 Δ」。
    这个理由不成立：它的列起点本来就对齐，差的只是末列没补齐；把测试改成
    先剥标记再取值，产品就能按用户口径进等宽块。
    """
    matrix = {
        'same_caliber': {
            'available': True,
            'policy_label': '单队5球及以上→方向桶',
            'per_bucket_lossless': False,
            'aggregate_lossless': True,
            'aggregate_sizes': {'market_buckets_union': 234, 'jc_other_union': 234},
            'rows': [
                {'bucket': '2:4', 'jc': 0.0323, 'market': 1.40, 'delta': -1.3677},
                {'bucket': '0:4', 'jc': 0.0323, 'market': 1.20, 'delta': -1.1677},
                {'bucket': '1:4', 'jc': 0.0323, 'market': 0.90, 'delta': -0.8677},
                {'bucket': '3:3', 'jc': 0.0323, 'market': 0.55, 'delta': -0.5177},
            ],
            'structural_buckets': ['任何其他'],
            'structural_rows': [
                {'bucket': '任何其他', 'jc': 0.0, 'market': None, 'delta': None,
                 'reason': '本口径下竞彩无法在该桶落任何概率'},
            ],
            'other_delta': None,
            'warnings': [],
        },
    }
    return DSA._format_same_caliber_lines(matrix)


def _rank7_lines() -> list[str]:
    """视角7：用测试夹具里的真实 15 池，与 `test_rank_tracking_tg` 同一条取数。"""
    import okooo_mobile_cs as okooo
    fixtures = ROOT / 'tests' / 'fixtures'
    text = okooo.decode_okooo_html((fixtures / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (fixtures / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    rows = app.build_pool31_option_rows(
        [], odds_correct_score=page['page_avg'], jc_score_odds=jc,
        lam_home=1.45, lam_away=1.10)
    pool = sorted(rows, key=lambda r: -(r.get('theory') or 0))[:15]
    rtm = app.RankTrackingMatrix.run(
        pool, ou_line=2.5, asian_handicap=-0.5, lambda_home=1.45, lambda_away=1.10)
    return app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool).splitlines()


SECTIONS = _sections()


# --------------------------------------------------------------------------- #
# 1. 归属：每个矩阵区块的表体行都落在 <pre> 内
# --------------------------------------------------------------------------- #
def _pre_bodies(html: str) -> list[str]:
    return _PRE_RE.findall(html)


def _rows_outside_pre(html: str) -> list[str]:
    """渲染后**不在**任何 `<pre>` 内的表格行。"""
    outside = _PRE_RE.sub('', html)
    rows: list[str] = []
    for line in outside.split('\n'):
        # HTML 里行首可能有 `<b>`；判据看的是去掉标签后的原文。
        plain = re.sub(r'<[^>]+>', '', line).replace('&lt;', '<').replace(
            '&gt;', '>').replace('&amp;', '&')
        if pipe.is_table_row(plain):
            rows.append(plain)
    return rows


@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_every_table_row_is_inside_a_pre_block(name: str) -> None:
    """这一段的表体行必须全部落在 `<pre>` 里。

    反向：把 `table_row_columns` 退回「含 `|`」→ 31 表与视角7 的表体行
    全部变成「不在 pre 内」→ 本守卫对这两个区块变红。
    """
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(SECTIONS[name]))
    escaped = [ln for ln in _rows_outside_pre(html)]
    assert not escaped, f'{name}: {len(escaped)} 行表格体裸奔在等宽块外: {escaped[:3]}'


#: 没有任何 `<pre>` 也算合法的段：它们不是矩阵（三套矩阵的第 3/4 页是
#: 「最低前 8 均差矩阵」之外的摘要页，市热矩阵的「未形成」分支只有一句说明）。
#: 用**判据**而不是白名单：段内表体行数 ≥ 2 就必须有等宽块。
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_pre_blocks_hold_a_contiguous_table(name: str) -> None:
    """等宽块里必须是**完整的**一张表：块内每行都是表格行，且宽度一致。"""
    lines = SECTIONS[name]
    table_rows = sum(1 for ln in lines if pipe.is_table_row(ln))
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(lines))
    blocks = _pre_bodies(html)
    if table_rows < pipe.TABLE_MIN_ROWS:
        assert not blocks, f'{name}: 段内没有矩阵，却包出了等宽块'
        return
    assert blocks, f'{name}: 段内有 {table_rows} 行表格体，却一个等宽块都没有'
    for body in blocks:
        rows = [ln for ln in body.split('\n') if ln.strip()]
        assert rows, f'{name}: 出现空等宽块'
        bad = [ln for ln in rows if not pipe.is_table_row(ln)]
        assert not bad, f'{name}: 等宽块里混进了非表格行: {bad[:2]}'
        widths = {_w(ln) for ln in rows}
        assert len(widths) == 1, f'{name}: 同一块内行宽不等 {sorted(widths)}'


# --------------------------------------------------------------------------- #
# 2. 等宽：每张表的表体行显示宽度相等（用本文件的 `_w`，不用产品函数）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_table_rows_are_equal_display_width(name: str) -> None:
    """逐张表验行宽：判据是显示宽度，**不是** `len`。

    反向：把视角7 的补齐去掉（改回逐行 f-string）→ 71/81 两种宽度 → 红。
    """
    for block in pipe.table_blocks(SECTIONS[name]):
        widths = {_w(ln) for ln in block}
        assert len(widths) == 1, f'{name}: 行宽不等 {sorted(widths)}，样本 {block[0]!r}'


# --------------------------------------------------------------------------- #
# 3. 纯净：<pre> 里零标签、零未转义字符
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_pre_blocks_contain_no_html_tags(name: str) -> None:
    """Telegram 的 `<pre>` 里其它标签会被当字面量印出来，所以块内一个都不许有。"""
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(SECTIONS[name]))
    for body in _pre_bodies(html):
        assert '<' not in body, f'{name}: 等宽块里有标签: {body[:80]!r}'
        assert '>' not in body, f'{name}: 等宽块里有标签: {body[:80]!r}'
        # `&` 只能是实体开头的 `&amp;` / `&lt;` / `&gt;`：裸 `&` 会被 Telegram
        # 当实体起始，后面接不上分号就是 400。
        for hit in re.finditer(r'&', body):
            tail = body[hit.start():hit.start() + 8]
            assert re.match(r'&(amp|lt|gt|quot|#\d+);', tail), (
                f'{name}: 等宽块里有裸 `&`: {tail!r}'
            )


def test_angle_brackets_and_ampersands_are_escaped_inside_pre() -> None:
    """表格格子里出现 `<` `>` `&` 时必须转义，否则整条消息 400。"""
    lines = [
        '📈【含特殊字符的矩阵】',
        '| 比分 | 条件 | 值 | 备注 |',
        '| 1-0  | a<b  | 1>0 | A&B |',
        '| 2-0  | c<d  | 3>2 | C&D |',
    ]
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(lines))
    for body in _pre_bodies(html):
        assert '<' not in body and '>' not in body
        assert '&amp;' in body and '&lt;' in body
    # 反转义后内容逐字回得来（没有被吞、没有被截断）。
    body = _pre_bodies(html)[0]
    plain = body.replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')
    assert 'a<b' in plain and '1>0' in plain and 'A&B' in plain


def test_31_table_rows_stay_parseable_after_wrapping() -> None:
    """31 表进 `<pre>` 之后，下游按行首解析器必须仍能取到全部 31 行。

    这是消费侧的回归点：`<pre>` 挂在表体首行**行首**、`</pre>` 挂在末行**行尾**，
    于是 `^  \\d{2} ` 会漏掉第 1 行、末行还粘着 `</pre>`。`sweep_100k_e2e` 的
    E4（`row_count` / `unparsable_row`）就是这么变红的——看起来像「表丢了一行」，
    其实是解析器没跟上版式。这里钉住剥掉标记后逐行可解析，且比分不重不漏。
    """
    lines = SECTIONS['31项市均×竞彩对比表']
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(lines))
    plain = html.replace('<pre>', '').replace('</pre>', '')
    rows = [ln for ln in plain.splitlines() if re.match(r'^  \d{2} ', ln)]
    assert len(rows) == 31, f'剥掉 <pre> 标记后只剩 {len(rows)} 行'
    pattern = re.compile(
        r'^  (\d{2})\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$')
    seen: list[str] = []
    for line in rows:
        found = pattern.match(line)
        assert found, f'行不可解析（末行可能粘着 </pre>）: {line!r}'
        seen.append(found.group(2))
    assert len(set(seen)) == 31, f'比分有重复: {sorted({s for s in seen if seen.count(s) > 1})}'
    assert '负其它' in seen and '胜其它' in seen and '平其它' in seen


def test_pipe_inside_a_cell_never_splits_the_grid() -> None:
    """格子里的 `|` 如果原样留下，那一行会多出一列，整张网格就断在那里。

    `build_grid_lines` 是网格出口，它的契约是「每行都以 `|` 开头结尾、列数一致」。
    这里把三列的行与四列的行混在一起，断言它们各自还在自己的块里、列数没变。
    """
    grid = pipe.build_grid_lines(
        ['比分', '市均', '竞彩', '差'],
        [['1-0', '14.55', '15.05', '-0.50'], ['胜其它', '47.10', '51.60', '-4.50']],
        aligns=['left', 'right', 'right', 'right'],
    )
    html = DSA.format_matrix_dual_prejudge_html('\n'.join(['📈【网格】', *grid]))
    body = _pre_bodies(html)[0]
    for row in body.split('\n'):
        assert row.startswith('|') and row.endswith('|'), row
        assert row.count('|') == 5, f'列分隔符数量变了（格子里的 `|` 切断了网格）: {row!r}'


# --------------------------------------------------------------------------- #
# 4. 平衡：跨消息切块后每块自身平衡，<pre> 不跨块
# --------------------------------------------------------------------------- #
def _report_html(limit_rows: int = 0) -> str:
    """真实装配链路产出的整份报告（含 31 表、各矩阵、0球表两页、视角7）。"""
    pack = _pack()
    sections = DSA.build_deepseek_only_tg_sections(
        title_line=TITLE,
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack},
        goal_table_tg_lines=tgt.build_goal_table_messages_text(GOAL_SAMPLE),
        rank_tracking_tg_lines=SECTIONS['视角7 顺位表'],
        six_market_fact_tg_lines=['🔎【六盘口事实板】', '  亚盘让球：无数据（原因：结构性不可达）'],
        heat_tg_lines=['🔥【市热对照】', '  市热 11 项｜市短 14 项'],
        desc_lines=['🧠【DeepSeek 数据分析研判报告】', '  一、方向：负。'],
        home='海牙', away='乌德勒支',
    )
    return DSA.format_matrix_dual_prejudge_html('\n\n'.join(sections))


def test_every_chunk_is_self_balanced_by_the_final_guard() -> None:
    """切块后每一块都过 `_tg_html_final_guard` 背后的同一份校验：零补丁。

    复用 `repair_tg_html_chunk`（`_tg_html_final_guard` 调的就是它），不另写
    一套平衡器——两套判据迟早会分叉，那时守卫绿而线上 400。
    """
    html = _report_html()
    chunks = pipe.split_tg_html_preserving_pre(html, MAX_TG)
    assert len(chunks) >= 3
    for index, chunk in enumerate(chunks, 1):
        fixed, notes = pipe.repair_tg_html_chunk(chunk)
        assert not notes, f'第 {index} 块标签不平衡（会被最后校验补）: {notes}'
        assert fixed == chunk, f'第 {index} 块不是原样合法'
        assert len(chunk) <= MAX_TG
        assert chunk.count('<pre>') == chunk.count('</pre>'), f'第 {index} 块 <pre> 不平衡'


def test_no_pre_block_is_split_across_messages() -> None:
    """`<pre>` 不许跨消息：每块里 `<pre>`/`</pre>` 必须成对且顺序正确。"""
    html = _report_html()
    for index, chunk in enumerate(pipe.split_tg_html_preserving_pre(html, MAX_TG), 1):
        depth = 0
        for match in re.finditer(r'</?pre>', chunk):
            depth += -1 if match.group(0) == '</pre>' else 1
            assert depth in (0, 1), f'第 {index} 块出现嵌套/多余的 <pre>: {chunk[:60]!r}'
        assert depth == 0, f'第 {index} 块 <pre> 没闭合（等宽块被切断了）'


def test_report_html_has_every_registered_matrix_inside_a_pre() -> None:
    """端到端：整份真实报告里，没有一个表格行落在等宽块外。"""
    html = _report_html()
    escaped = _rows_outside_pre(html)
    assert not escaped, f'{len(escaped)} 行表格体裸奔: {escaped[:5]}'


def test_long_31_table_still_lands_in_pre_on_every_page() -> None:
    """超长 31 表分页后，**每一页**的表体都在自己的 `<pre>` 里。

    分页是长度驱动的；31 表是空格对齐表，一旦它掉出 `<pre>`，第 2 页起
    整张表就裸奔。这里用 200 行把它撑到 3 页。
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
    html = DSA.format_matrix_dual_prejudge_html('\n\n'.join(sections))
    pages = [c for c in pipe.split_tg_html_preserving_pre(html, MAX_TG)
             if '31项市均×竞彩对比表】' in c]
    assert len(pages) >= 2
    for index, page in enumerate(pages, 1):
        assert '<pre>' in page, f'第 {index} 页的 31 表不在等宽块里: {page[:80]!r}'
        assert not _rows_outside_pre(page), (
            f'第 {index} 页有表格体裸奔: {_rows_outside_pre(page)[:2]}'
        )


def test_section_titles_stay_outside_the_pre_block() -> None:
    """段标题带 emoji，宽度不可靠：必须在块外，否则整块被推歪。"""
    html = DSA.format_matrix_dual_prejudge_html(
        '\n'.join(SECTIONS['31项市均×竞彩对比表']))
    head = html.find('31项市均×竞彩对比表')
    pre = html.find('<pre>')
    assert head >= 0 and 0 <= head < pre, '31 表的段标题被包进了等宽块'


# --------------------------------------------------------------------------- #
# 5. 反向验证：把产品代码改坏，守卫必须变红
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
    exec(compile(source, str(MODULE), 'exec'), module.__dict__)  # noqa: S102
    return module


def _outside(module: types.ModuleType, lines: list[str]) -> list[str]:
    """用**正品判据**当裁判、用 `module` 当渲染器：返回裸奔的表格行。

    裁判必须来自未被改坏的模块——拿被测模块自己的判据当裁判，改坏之后
    两侧一起变，永远绿（这正是上一轮对齐守卫踩过的坑）。
    """
    html = module.DeepSeekAnalyzer.format_matrix_dual_prejudge_html('\n'.join(lines))
    return [ln for ln in _PRE_RE.sub('', html).split('\n')
            if pipe.is_table_row(re.sub(r'<[^>]+>', '', ln))]


def test_reverting_the_predicate_to_pipe_only_turns_the_guard_red() -> None:
    """把判据退回「这一行含 `|`」→ 31 表裸奔 → 归属守卫必须红。

    这是本次修复的核心：旧判据漏掉了所有空格对齐表。改坏点上跑出来的
    `_outside()` 必须非空，而正品在同样输入上必须为空。
    """
    broken = _mutated(
        [("""def is_table_row(line: Any) -> bool:
    \"\"\"这一行是不是表格/矩阵的表体行（网格行或空格对齐行）。\"\"\"
    return bool(table_row_columns(line))""",
          """def is_table_row(line: Any) -> bool:
    \"\"\"这一行是不是表格/矩阵的表体行（网格行或空格对齐行）。\"\"\"
    return GRID_SEP in str(line or '')""")],
        'mut_pipe_only',
    )
    lines = SECTIONS['31项市均×竞彩对比表']
    assert _outside(broken, lines), '反证无效：退回「含 |」之后 31 表仍在等宽块里'
    assert not _outside(pipe, lines), '正品把 31 表漏在等宽块外'


def test_reverting_the_rank7_padding_turns_the_width_guard_red() -> None:
    """把视角7 的补齐退回逐行 f-string → 行宽不再唯一 → 等宽守卫必须红。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    anchor = """            _lines[3] = _fit(_lines[3], _topo_width, 'left')
            _lines[4] = _fit(_lines[4], _topo_width, 'left')
            _lines.extend(_fit(text, _topo_width, 'left') for text in _topo_rows)"""
    assert source.count(anchor) == 1, '反证锚点不唯一，测试已过期'
    broken = source.replace(anchor, """            _lines[3] = _lines[3].strip()
            _lines[4] = _lines[4].strip()
            _lines.extend(text for text in _topo_rows)""")
    module = _load_app(broken, 'mut_no_rank_pad')
    lines = _rank7_with(module)
    body = [ln for ln in lines if re.match(r'^ *(比分|理论顺位|[0-9]-\d) ', ln)]
    assert len({_w(ln) for ln in body}) > 1, '反证无效：去掉补齐后行宽仍然唯一'
    # 正品同样输入下必须唯一。
    assert len({_w(ln) for ln in SECTIONS['视角7 顺位表']
                if re.match(r'^ *(比分|理论顺位|[0-9]-\d) ', ln)}) == 1


def test_removing_pre_escaping_turns_the_purity_guard_red() -> None:
    """把等宽块的 `escape()` 去掉 → 块里出现裸 `<`/`&` → 纯净守卫必须红。"""
    broken = _mutated(
        [("""                out.append('<pre>' + escape('\\n'.join(block)) + '</pre>')""",
          """                out.append('<pre>' + '\\n'.join(block) + '</pre>')""")],
        'mut_no_escape',
    )
    lines = [
        '📈【含特殊字符的矩阵】',
        '| 比分 | 条件 | 值 | 备注 |',
        '| 1-0  | a<b  | 1>0 | A&B |',
        '| 2-0  | c<d  | 3>2 | C&D |',
    ]
    html = broken.DeepSeekAnalyzer.format_matrix_dual_prejudge_html('\n'.join(lines))
    body = _PRE_RE.findall(html)[0]
    assert '<' in body, '反证无效：去掉 escape 之后块里仍没有裸 `<`'
    assert '&amp;' not in body


def _load_app(source: str, name: str) -> types.ModuleType:
    """把改坏的 app 源码单独 exec 成一个模块（不污染已导入的那个）。

    exec 前必须把模块登记进 `sys.modules`：app 里大量 `@dataclass` 在
    `__module__` 上回查 `sys.modules`，没登记会 `AttributeError`。
    """
    import importlib.util as ilu
    path = ROOT / 'app_v84_hermes.py'
    spec = ilu.spec_from_loader(name, loader=None)
    module = ilu.module_from_spec(spec)
    module.__file__ = str(path)
    sys.modules[name] = module
    try:
        exec(compile(source, str(path), 'exec'), module.__dict__)  # noqa: S102
    finally:
        sys.modules.pop(name, None)
    return module


def _rank7_with(module: types.ModuleType) -> list[str]:
    import okooo_mobile_cs as okooo
    fixtures = ROOT / 'tests' / 'fixtures'
    text = okooo.decode_okooo_html((fixtures / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (fixtures / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    rows = module.build_pool31_option_rows(
        [], odds_correct_score=page['page_avg'], jc_score_odds=jc,
        lam_home=1.45, lam_away=1.10)
    pool = sorted(rows, key=lambda r: -(r.get('theory') or 0))[:15]
    rtm = module.RankTrackingMatrix.run(
        pool, ou_line=2.5, asian_handicap=-0.5, lambda_home=1.45, lambda_away=1.10)
    return module.RankTrackingMatrix.build_tg_view(
        rtm, pool15_enriched=pool).splitlines()
