"""【市均前16】市均分母只认市场出处：竞彩官方补位的格子不进分母、不排名、不点名。

用户 2026-12-05 报的缺陷（`[7/8]` 那条 TG 消息，海伦芬 对 坎布尔）：

    表尾：市均 31 项 …… 未入表 15 项：5-0 50.00 / 1-5 350.00 / 0-5 500.00
    清算行：cs市均=25/cs合并=31

两条自相矛盾，而 500.00 / 350.00 / 300.00 这种整数赔率就是竞彩官方价，不是
澳客市均（市均给的是 100.00 这一类的公司均价）。混进来的正是竞彩官方补的
6 个 5 球格。

根因：``_jc_filled_scores`` 先信 ``cs31_provenance`` 并 return。可那个表记的是
``odds_correct_score``（市场主源合并结果，本场 28 项全 ``api_football``），
而矩阵读的是 ``correct_score_page_avg``（澳客 25 + 竞彩 6 = 31）。两个向量范围
不同，用 A 表的出处去删 B 表的行，必然一条 jc_official 都找不到，于是 31 键
全部被当成市均。

修后的判据（唯一入口 ``score_matrices._market_evidenced_scores``）：
  1. ``correct_score_books_avg`` 非空 → 它的键（赔率 > 1）就是市均覆盖集；
  2. books 缺失、``cs31_provenance`` 非空 → 按出处判，标竞彩的算填充；
  3. 两者都缺 → 按「全部有市均」处理（老记录，行为不变）。

本文件钉住用户给的逐字对照：修前 31 项/15 项，修后 25 项/9 项，两份的差别
**只有**那 6 个 5 球格，其余 9 项逐字相同、顺序相同。
"""
from __future__ import annotations

import contextlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blade_deepseek_pipeline as pipe
import score_matrices as sm

DSA = pipe.DeepSeekAnalyzer

LEGEND = '— = 该格无入围项（不是未抓取）'
TITLE = '【市均前16·进球赔率矩阵】 海伦芬 对 坎布尔'

#: 竞彩官方补进 page_avg 的 6 个 5 球格（整数赔率就是竞彩价）。
JC_ONLY_SIX: dict[str, float] = {
    '5-0': 50.00, '5-1': 36.00, '5-2': 65.00,
    '0-5': 500.00, '1-5': 350.00, '2-5': 300.00,
}

#: 澳客市均真实报价的 25 项（books_avg 的键）。16 项入围 + 9 项未入表。
MARKET_25: dict[str, float] = {
    '1-0': 7.50, '2-0': 6.20, '2-1': 7.00, '3-0': 10.50, '3-1': 10.00, '3-2': 21.00,
    '4-0': 22.00, '4-1': 23.00, '胜其它': 19.50,
    '0-0': 15.00, '1-1': 9.40, '2-2': 26.00, '3-3': 28.00,
    '0-1': 17.00, '1-2': 18.00, '2-3': 24.00,
    '0-2': 29.34, '4-2': 38.55, '负其它': 50.00, '2-4': 54.18, '1-3': 54.54,
    '0-3': 55.71, '1-4': 63.64, '平其它': 100.00, '0-4': 106.46,
}

#: 手写期望：修后表尾（逐字取自用户本机 31 键原样跑出来的对照）。
#: 末三行是「球均」行的口径句：2026-12-11 起它**就是**
#: `tg_goal_table.BALL_MEAN_NOTE`（全仓唯一那一句），按本页表宽折行。
TAIL_AFTER_FIX = [
    '  注：市均 25 项，按赔率取前 16；未入表 9 项：',
    '      0-2 29.34 / 4-2 38.55 /',
    '      负其它 50.00 / 2-4 54.18 /',
    '      1-3 54.54 / 0-3 55.71 /',
    '      1-4 63.64 / 平其它 100.00 /',
    '      0-4 106.46',
    '      ' + LEGEND,
    '      球均赔＝该列比分总赔率',
    '      ÷该列总进球数',
    '      （0球列÷3，7+与其它按7球计）',
]
"""表尾手写期望（三页版式）。

**为什么换行点变了**：表尾注按**最后一页的表格宽度**折行。0球表改成三页后，
市均前16 也跟着同一份 `GOAL_MATRIX_PAGE_SPECS` 分成 0-2 / 3-5 / 6-7+，
最后一页只剩 2 列，可用宽度变窄，同一条注因此多折了一行。逐项点名的
**内容与顺序完全没变**（9 项、赔率升序），变的只是折行位置。

口径句由两行变三行是同一件事的延伸：它现在渲染的是全仓唯一那一句
`tg_goal_table.BALL_MEAN_NOTE`（比旧的第二份文案长），在本页 35 列宽下
按分句折成三行，每一行都不超过表宽。拼回去逐字等于那一个常量。
"""

#: 手写期望：修前表尾（同一场，31 键全当市均时的渲染）。
TAIL_BEFORE_FIX = [
    '  注：市均 31 项，按赔率取前 16；未入表 15 项：0-2 29.34 /',
    '      5-1 36.00 / 4-2 38.55 / 5-0 50.00 / 负其它 50.00 /',
    '      2-4 54.18 / 1-3 54.54 / 0-3 55.71 / 1-4 63.64 /',
    '      5-2 65.00 / 平其它 100.00 / 0-4 106.46 / 2-5 300.00 /',
    '      1-5 350.00 / 0-5 500.00',
]


def _page_avg_31() -> dict[str, float]:
    page = dict(MARKET_25)
    page.update(JC_ONLY_SIX)
    return page


def _jc_31() -> dict[str, float]:
    return {s: 2.0 + i * 0.1 for i, s in enumerate(sm.THIRTY_ONE_SCORES)}


def _this_match_rec() -> dict:
    """海伦芬 对 坎布尔 的记录形状：page_avg 31 键 / books 25 键 / 出处 28 条。

    出处表只覆盖市场主源给的那 28 项（全部 ``api_football``）——这**如实**反映
    生产，不是错标；错的是拿它去判 page_avg。
    """
    rec = {
        'id': 'HLF-CAM',
        'home': '海伦芬',
        'away': '坎布尔',
        'correct_score_page_avg': _page_avg_31(),
        'correct_score_books_avg': dict(MARKET_25),
        'correct_score_jc_official': _jc_31(),
        'jc_score_odds': _jc_31(),
    }
    rec['cs31_provenance'] = {
        s: 'api_football' for s in list(MARKET_25) + ['5-0', '5-1', '5-2']
    }
    assert len(rec['cs31_provenance']) == 28
    return rec


def _tail(page: str) -> list[str]:
    lines = page.split('\n')
    last_grid = max(i for i, ln in enumerate(lines) if '|' in ln)
    return lines[last_grid + 1:]


def _render(rec: dict) -> tuple[list[str], str]:
    """渲染并把 stdout 里的日志一起收回来（日志也是交付物的一部分）。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        msg = sm.format_goal_odds_matrix_messages(rec, rec['id'])[0]
    return msg.split('\x0c'), buf.getvalue()


def _matrix_of(rec: dict) -> sm.GoalOddsMatrix:
    market = sm.market_odds_from_rec(rec)
    unpriced = set(sm._jc_filled_scores(rec))
    real = {s: v for s, v in market.items() if s not in unpriced}
    return sm.build_goal_odds_matrix(
        real, rec['correct_score_jc_official'],
        match_id=rec['id'], home=rec['home'], away=rec['away'],
        jc_only=sm._jc_only_scores(rec, market),
        denominator_note=sm._market_denominator_note(rec, list(real)),
    )


# --------------------------------------------------------------------------- #
# 1 / 5 / 7. 本场原样：分母 25，不是 28 也不是 31
# --------------------------------------------------------------------------- #
def test_this_match_denominator_is_25_not_28_and_not_31() -> None:
    """回归红线：books 25 + page_avg 31 + provenance 28 全 api_football → 分母 25。

    旧代码在这里给出 31（先信 provenance → 一条 jc_official 都没有 → 全算市均）。
    """
    rec = _this_match_rec()
    assert len(rec['correct_score_page_avg']) == 31
    assert len(rec['correct_score_books_avg']) == 25
    assert len(rec['cs31_provenance']) == 28
    assert set(rec['cs31_provenance'].values()) == {'api_football'}

    assert sm._market_evidenced_scores(rec) == set(MARKET_25)
    assert len(sm._market_evidenced_scores(rec)) == 25

    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 25
    assert len(matrix.selected) == 16
    assert len(matrix.excluded) == 9


def test_this_match_tail_is_verbatim_the_user_reference() -> None:
    """表尾逐字等于用户本机 31 键原样跑出来的对照（含 `—` 图例）。"""
    pages, _log = _render(_this_match_rec())
    assert len(pages) == 3
    assert _tail(pages[-1]) == TAIL_AFTER_FIX, _tail(pages[-1])
    assert pages[-1].splitlines()[0] == TITLE


def test_last_page_with_two_columns_still_wraps_every_row_in_pre() -> None:
    """三页版式里最后一页只有 2 个球数列：它的**每一行**都必须包进 `<pre>`。

    缺陷形态（三页版式暴露出来的）：`市均前16` 的数据行前半段是「6 宽空白
    行标签 + `|`」，`table_row_columns` 曾用 `line.strip('|')` 切格，把这格
    空白标签吃掉，只剩 2 格 → 低于 `GRID_MIN_COLUMNS=3` → 判成「不是表格」
    → 那些行裸奔在 `<pre>` 外，整页列宽散掉。判据本身是"这一行有几格"，
    行标签是空格也是**一格**。
    """
    rec = {'correct_score_page_avg': dict(MARKET_25), 'home': '曼联', 'away': '考文垂'}
    msg = sm.format_goal_odds_matrix_messages(rec, 'M25')[0]
    last_page = msg.split('\x0c')[-1]
    grid_rows = [ln for ln in last_page.split('\n') if '|' in ln]
    assert len(grid_rows) == 9, grid_rows          # 表头 + 均 + 球均 + 三向各两行
    # 两列页（6球/7+）的每一行都必须是表格行——**包括**行标签为空白的那几行。
    assert all(pipe.is_table_row(ln) for ln in grid_rows), [
        ln for ln in grid_rows if not pipe.is_table_row(ln)
    ]
    html = DSA.format_matrix_dual_prejudge_html(last_page)
    body = html.partition('<pre>')[2]
    assert body, f'整页没有一个 <pre>：{html[:120]!r}'
    inside = body.partition('</pre>')[0]
    for row in grid_rows:
        assert row in inside, f'网格行落在 <pre> 之外：{row!r}'


def test_tail_row_count_equals_available_market_count() -> None:
    rec = _this_match_rec()
    matrix = _matrix_of(rec)
    pages, _log = _render(rec)
    tail = _tail(pages[-1])
    assert f'市均 {matrix.available_market_count} 项' in tail[0]
    listed = re.findall(r'(\d-\d|[胜平负]其它) (\d+\.\d{2})', '\n'.join(tail))
    assert matrix.available_market_count == len(matrix.selected) + len(listed) == 25
    assert [f'{s} {o}' for s, o in listed] == [
        f'{s} {o:.2f}' for s, o in matrix.excluded
    ]


def test_jc_only_six_never_appear_in_selected_or_excluded_or_the_tail() -> None:
    """那 6 个 5 球格不出现在入围名单、不出现在「未入表」名单、不进表尾。"""
    rec = _this_match_rec()
    matrix = _matrix_of(rec)
    pages, _log = _render(rec)
    tail_text = '\n'.join(_tail(pages[-1]))
    grid = '\n'.join(
        ln for page in pages for ln in page.splitlines() if '|' in ln
    )
    selected = {s for s, _o in matrix.selected}
    excluded = {s for s, _o in matrix.excluded}
    assert not (set(JC_ONLY_SIX) & selected)
    assert not (set(JC_ONLY_SIX) & excluded)
    for score, odd in JC_ONLY_SIX.items():
        assert score not in tail_text, score
        assert score not in grid, score
        # 赔率值可以合法重合（5-0 50.00 与 负其它 50.00 同赔），所以按
        # 「比分 + 赔率」的组合查，不能只查赔率数字。
        assert f'{score} {odd:.2f}' not in tail_text, (score, odd)


def test_jc_only_six_are_named_in_one_log_line_not_in_the_tail() -> None:
    _pages, log = _render(_this_match_rec())
    lines = [ln for ln in log.splitlines() if '竞彩独有' in ln]
    assert len(lines) == 1, log
    assert lines[0] == '📉 [市均前16] 竞彩独有 6 格不计入市均: 5-0/5-1/5-2/0-5/1-5/2-5'


def test_the_six_are_the_only_difference_between_before_and_after() -> None:
    """修前 31/15 与修后 25/9 的差集，逐个等于那 6 格；其余 9 项逐字相同、顺序相同。"""
    before = {
        f'{s} {o}' for s, o in re.findall(
            r'(\d-\d|[胜平负]其它) (\d+\.\d{2})', '\n'.join(TAIL_BEFORE_FIX)
        )
    }
    after = {
        f'{s} {o}' for s, o in re.findall(
            r'(\d-\d|[胜平负]其它) (\d+\.\d{2})', '\n'.join(TAIL_AFTER_FIX)
        )
    }
    assert before - after == {f'{s} {o:.2f}' for s, o in JC_ONLY_SIX.items()}
    assert after < before
    # 顺序：两份表尾里公共项的相对次序完全一致（都是赔率升序 + 31 项二级键）
    common_before = [t for t in re.findall(r'(\d-\d|[胜平负]其它) \d+\.\d{2}',
                                           '\n'.join(TAIL_BEFORE_FIX)) if
                     f'{t}' not in JC_ONLY_SIX]
    common_after = re.findall(r'(\d-\d|[胜平负]其它) \d+\.\d{2}', '\n'.join(TAIL_AFTER_FIX))
    assert common_before == common_after


# --------------------------------------------------------------------------- #
# 2 / 6. 老澳客形状：25 条 desktop_cs + 6 条 jc_official
# --------------------------------------------------------------------------- #
def _old_okooo_rec() -> dict:
    """老的澳客形状：books 25 键全在 31 项内，出处 25 desktop_cs + 6 jc_official。"""
    page = _page_avg_31()
    prov = {s: 'desktop_cs' for s in MARKET_25}
    prov.update({s: 'jc_official' for s in JC_ONLY_SIX})
    assert len(prov) == 31
    rec = _this_match_rec()
    rec['correct_score_page_avg'] = page
    rec['correct_score_books_avg'] = dict(MARKET_25)
    rec['cs31_provenance'] = prov
    return rec


def test_old_okooo_shape_still_yields_25_and_9() -> None:
    """25 条 desktop_cs + 6 条 jc_official：市均 25 项 / 未入表 9 项，尾注逐字不变。"""
    rec = _old_okooo_rec()
    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 25
    assert len(matrix.selected) == 16
    assert len(matrix.excluded) == 9
    pages, _log = _render(rec)
    assert _tail(pages[-1]) == TAIL_AFTER_FIX, _tail(pages[-1])


def test_provenance_missing_books_only_25_keys_still_yields_25() -> None:
    """出处全缺、books 只有 25 键：分母按 25，page_avg 多出的 6 格不计入。"""
    rec = _this_match_rec()
    rec.pop('cs31_provenance')
    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 25
    assert len(matrix.excluded) == 9
    assert sm._jc_only_scores(rec, rec['correct_score_page_avg']) == list(JC_ONLY_SIX)
    pages, _log = _render(rec)
    assert _tail(pages[-1]) == TAIL_AFTER_FIX


# --------------------------------------------------------------------------- #
# 3. 出处与 books 都缺：行为不变（全部按有市均，不新增熔断）
# --------------------------------------------------------------------------- #
def test_no_provenance_and_no_books_treats_every_key_as_market() -> None:
    """两者都缺：无从判断，按「全部有市均」处理——不猜、不丢项、不新增熔断。"""
    rec = _this_match_rec()
    rec.pop('correct_score_provenance', None)
    rec.pop('cs31_provenance')
    rec.pop('correct_score_books_avg')
    assert sm._market_evidenced_scores(rec) is None
    assert sm._jc_filled_scores(rec) == []
    assert sm._jc_only_scores(rec, rec['correct_score_page_avg']) == []
    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 31
    pages, log = _render(rec)
    assert '未入表 15 项' in _tail(pages[-1])[0]
    assert '竞彩独有' not in log


def test_no_books_but_provenance_falls_back_to_labels() -> None:
    """books 缺失、provenance 在：按出处判，只有标竞彩的算填充。"""
    rec = _this_match_rec()
    rec.pop('correct_score_books_avg')
    rec['cs31_provenance'] = {
        s: ('jc_official' if s in JC_ONLY_SIX else 'desktop_cs')
        for s in sm.THIRTY_ONE_SCORES
    }
    assert set(sm._jc_filled_scores(rec)) == set(JC_ONLY_SIX)
    assert _matrix_of(rec).available_market_count == 25


# --------------------------------------------------------------------------- #
# 4. 竞彩填充项赔率再低也不许挤进前 16
# --------------------------------------------------------------------------- #
def test_low_odds_jc_fill_cannot_enter_top16() -> None:
    """构造一个竞彩填充格赔率 5.00（比所有市均都低）：它仍然不能进表。"""
    page = dict(MARKET_25)
    page['5-0'] = 5.00  # 竞彩填充，且是全场最低赔率
    rec = _this_match_rec()
    rec['correct_score_page_avg'] = page
    rec['cs31_provenance'] = {s: 'api_football' for s in MARKET_25}
    matrix = _matrix_of(rec)
    selected = {s for s, _o in matrix.selected}
    excluded = {s for s, _o in matrix.excluded}
    assert '5-0' not in selected
    assert '5-0' not in excluded
    assert matrix.available_market_count == 25
    pages, _log = _render(rec)
    assert '5-0 5.00' not in '\n'.join(_tail(pages[-1]))
    # 表里出现竞彩价就是错：入围 16 项全部来自 books 25 键
    assert selected <= set(MARKET_25)


def test_low_odds_jc_fill_with_books_and_provenance_still_excluded() -> None:
    """books 在、provenance 又把 5-0 标成 api_football：books 赢——它仍不入表。"""
    page = dict(MARKET_25)
    page['5-0'] = 5.00
    rec = _this_match_rec()
    rec['correct_score_page_avg'] = page
    rec['cs31_provenance'] = {s: 'api_football' for s in list(MARKET_25) + ['5-0']}
    matrix = _matrix_of(rec)
    assert '5-0' not in {s for s, _o in matrix.selected}
    assert matrix.available_market_count == 25


# --------------------------------------------------------------------------- #
# 8. 分母与 books 键数不同时，表尾一行说清分母由什么组成
# --------------------------------------------------------------------------- #
def test_denominator_note_explains_books_outside_the_31_pool() -> None:
    """books 有 3 个键不在竞彩 31 项内（3-4/4-3/4-4）：表尾一行说清口径。"""
    rec = _this_match_rec()
    rec['correct_score_books_avg'] = {
        **{s: v for s, v in MARKET_25.items()},
        '3-4': 60.00, '4-3': 70.00, '4-4': 120.00,
    }
    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 25
    assert matrix.denominator_note == (
        '  注：分母 25 项 = 澳客 books 28 键内 25 项'
        '（澳客另 3 键不在竞彩31项内，不计入）'
    )
    pages, _log = _render(rec)
    assert matrix.denominator_note in _tail(pages[-1])


def test_denominator_note_counts_external_items() -> None:
    """分母里混进 books 之外的外源项：表尾点名「外源几项」，与 books 分开数。"""
    rec = _this_match_rec()
    note = sm._market_denominator_note(rec, [*MARKET_25, '3-4'])
    assert '分母 26 项' in note and '键内 25 项' in note and '外源 1 项' in note, note
    # 外源项不是竞彩 31 项里的键时，分母本身不会包含它，所以只做口径单测
    matrix = _matrix_of(rec)
    assert matrix.available_market_count == 25


def test_no_denominator_note_when_counts_match() -> None:
    matrix = _matrix_of(_this_match_rec())
    assert matrix.denominator_note == ''
    pages, _log = _render(_this_match_rec())
    assert not any('分母' in ln for ln in _tail(pages[-1]))
