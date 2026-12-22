"""缺口块的两条披露判据必须读真实抓取结果，不能凭「记录里没有」下结论。

用户 r13 实机日志（广岛三箭 vs 神户胜利，okooo mid=1341285）报告顶部：

    · 该分析页本轮未抓取，未发起请求（亚盘客队水位… 等13格｜tab_not_fetched）
    · 该来源里没有这场比赛（主队、客队、主队比分… 等10格｜no_such_match_in_source）

而同一轮阶段1 日志里明明写着 `📱 亚指=8 大小球=8`、`[水位] 六盘口水位已齐`。
两批格子都是**假缺口**，成因是同一处接线缺陷：

`analyze_match` 用一整份 dict 字面量替换 `history[fid]`，而
`collect_match_matrix_facts` 早先写进 `rec` 的 `okooo_analysis_tabs` /
`live500_match` / `live500_detail` 不在那份字面量里 → 发报阶段重建矩阵时读到的
是空结构。`match_data_matrix` 只能按「调用方没交结构」推断原因，于是把
「结果没落进记录」印成「没发请求」/「该来源没有这场比赛」。

本文件钉三件事（全部驱动真实调用点）：

  A  13 格：抓取确实发生过（`亚指=8` 那种形状）时，缺口块**不得**再说「未抓取」；
  B  10 格：盘面抓住了、这一场不在其中，才是「该来源里没有这场比赛」；
     盘面本身没抓到时不许这么说；
  C  反向：**真的**没发的 tab 仍要如实出现在缺口块，且原因码正确；
     同一格不得同时出现在两个原因分组里。

2026-12-06：报告里那段「本场缺口」已整段关闭，上面这些**判据一条没变**，
只是它们的可见出口从「报告顶部横幅」换成了「送进模型的缺失数据块」
（`data_gap_report['prompt_block']`）——`_gap_text` 走的就是这条路径。
`match_data_matrix.format_gap_banner` 本身仍是渲染层，直调它的用例保留。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import pathlib
import sys
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / 'tests' / 'fixtures'

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')

mdm = importlib.import_module('match_data_matrix')
pipe = importlib.import_module('blade_deepseek_pipeline')
okooo = importlib.import_module('okooo_mobile_cs')
board_mod = importlib.import_module('live500_board')
tabs_mod = importlib.import_module('okooo_analysis_tabs')

DA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 真实抓包夹具（与 r13 同形状：亚指/大小球页到手，盈亏页被 405 拦）
# --------------------------------------------------------------------------- #
def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


@pytest.fixture(scope='module')
def tabs_with_data() -> dict[str, Any]:
    """亚指=8 大小球=8：两页真实抓包都在，盈亏/情报页没抓。"""
    return tabs_mod.scrape_okooo_analysis_tabs('1341285', tabs=('ah', 'ou', 'eu', 'rq', 'pnl'), html_by_tab={
        'ah': _fixture('okooo_mobile_ah.html'),
        'ou': _fixture('okooo_mobile_ou.html'),
        'eu': _fixture('okooo_mobile_1x2.html'),
        'rq': _fixture('okooo_mobile_1x2.html'),
        'pnl': _fixture('okooo_mobile_exchanges.html'),
    })


@pytest.fixture(scope='module')
def board() -> dict[str, Any]:
    parsed = board_mod.parse_board(
        okooo.decode_okooo_html(_fixture('live500_board_20261127.html')))
    parsed['report'] = {'url': 'https://live.500.com/', 'status': 200,
                        'bytes': 129069, 'elapsed_ms': 457}
    return parsed


@pytest.fixture(scope='module')
def board_match(board: dict[str, Any]) -> dict[str, Any]:
    return next(m for m in board['matches'] if m['order'] == '5002')


def _gap_text(rec: dict[str, Any]) -> str:
    """走生产路径：`build_match_matrix_once` → `data_gap_report` 的缺口文本。

    报告里的「本场缺口」段已按用户 2026-12-06 的要求整段关闭，缺口清单现在
    只剩**提示词**这一条消费路径，所以这里断言的正是送进模型的那份文本——
    它和原来那段横幅出自同一个 `matrix_line`，措辞与原因码完全一致。
    """
    matrix, err = app.build_match_matrix_once(rec)
    assert err == '', err
    assert matrix is not None
    gap = DA.data_gap_report(boards_missing=[], cs31_missing=[], matrix=matrix)
    return str(gap['prompt_block'])


def _row(rec: dict[str, Any]) -> dict[str, Any]:
    matrix, err = app.build_match_matrix_once(rec)
    assert err == '', err
    return matrix['rows'][0]


# --------------------------------------------------------------------------- #
# A — 13 格：抓取发生过，缺口块不得再说「未抓取」
# --------------------------------------------------------------------------- #
def test_scraped_tabs_are_not_reported_as_not_fetched(
    tabs_with_data: dict[str, Any], board_match: dict[str, Any],
) -> None:
    """用户 r13 的真形状：亚指/大小球/欧指都有数，缺的只有没请求的两页。

    修前：13 格亚盘列被印成「该分析页本轮未抓取，未发起请求」。
    修后：那 13 格必须是有值的（`reason=ok`），横幅里不得再出现 tab_not_fetched。
    """
    rec = {
        'okooo_match_id': '1341285',
        'jc_score_orderid': '5002',
        'fixture_id_500': '1430592',
        'okooo_analysis_tabs': tabs_with_data,
        'live500_match': board_match,
    }
    row = _row(rec)
    for field in ('asian_handicap', 'ah_home_water', 'ah_away_water',
                  'ah_start_line', 'asian_handicap_text', 'ah_companies'):
        cell = row['fields'][field]
        assert cell['reason'] == 'ok', (field, cell)
        assert cell['value'] is not None, (field, cell)
        assert 'm.okooo.com' in cell['url'], (field, cell)

    gap_text = _gap_text(rec)
    assert 'tab_not_fetched' not in gap_text, gap_text
    assert '本轮未抓取' not in gap_text, gap_text


def test_the_record_literal_keeps_the_collected_structures() -> None:
    """接线缺陷本身：阶段1 采集到的两源结构必须活到落盘那一份记录里。

    `analyze_match` 用 dict 字面量整体替换 `history[fid]`，漏列即丢。这条断言
    解析出那份字面量的**键集合**（不是匹配子串——注释里也提到键名），删掉任一个
    键，发报阶段的矩阵就会退回空结构，13 格 / 10 格会再次被印成假缺口。
    """
    import ast
    import inspect

    source = inspect.getsource(app.analyze_match)
    literal = None
    for node in ast.walk(ast.parse(_dedent(source))):
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                and len(node.targets) == 1
                and ast.unparse(node.targets[0]).startswith('history[')):
            literal = node.value
            break
    assert literal is not None, '找不到落盘记录的字面量，测试前提已变'
    keys = {k.value for k in literal.keys if isinstance(k, ast.Constant)}
    for key in ('okooo_analysis_tabs', 'live500_match', 'live500_detail'):
        assert key in keys, (
            f'{key} 不在落盘记录里：阶段1 采集到它，发报阶段读不到，'
            '缺口块会把「结果没落盘」印成「没抓取」/「没有这场比赛」'
        )


def _dedent(source: str) -> str:
    import textwrap
    return textwrap.dedent(source)


def test_collector_records_whether_the_board_was_actually_fetched(
    board: dict[str, Any], board_match: dict[str, Any],
) -> None:
    """「这场不在 500 盘面上」只有在盘面**确实抓到了**时才成立。

    所以采集器必须留下「盘面抓到没有」这一位，发报阶段据此区分
    「真的没这场」与「盘面没抓到，我们不知道」。
    """
    rec: dict[str, Any] = {'jc_score_orderid': '5002', 'fixture_id_500': '1430592'}
    facts = app.collect_match_matrix_facts(rec, board=board)
    assert facts['board_available'] is True

    rec_lost: dict[str, Any] = {'jc_score_orderid': '9999'}
    facts_lost = app.collect_match_matrix_facts(
        rec_lost, board={'available': False, 'matches': [], 'stage': 'fetch_failed'})
    assert facts_lost['board_available'] is False


# --------------------------------------------------------------------------- #
# B — 10 格：两种「500 侧没数」必须说清是哪一种
# --------------------------------------------------------------------------- #
def test_board_fetched_without_this_match_is_reported_as_absent(
    board: dict[str, Any], tabs_with_data: dict[str, Any],
) -> None:
    """盘面抓到了、这一场不在其中 → 这才是「该来源里没有这场比赛」。"""
    rec = {
        'okooo_match_id': '1341285',
        'jc_score_orderid': '9999',          # 盘面上没有这个 order
        'fixture_id_500': '9999999',
        'okooo_analysis_tabs': tabs_with_data,
        'match_matrix_facts': {'board_available': True},
    }
    row = _row(rec)
    assert row['fields']['home']['reason'] == 'no_such_match_in_source', row['fields']['home']
    gap_text = _gap_text(rec)
    assert '该来源里没有这场比赛' in gap_text, gap_text


def test_board_not_fetched_is_never_reported_as_no_such_match(
    tabs_with_data: dict[str, Any],
) -> None:
    """盘面压根没抓到 → 不许说「该来源里没有这场比赛」（我们并不知道）。

    修前这一路径把「没抓」与「没有这场」混成同一个结论，读起来像 500 少了一场
    它其实可能有的比赛。修后是 `source_not_collected`（缺的是采集/落盘）。
    """
    rec = {
        'okooo_match_id': '1341285',
        'jc_score_orderid': '5002',
        'okooo_analysis_tabs': tabs_with_data,
        'match_matrix_facts': {'board_available': False},
    }
    row = _row(rec)
    assert row['fields']['home']['reason'] != 'no_such_match_in_source', row['fields']['home']
    assert row['fields']['home']['reason'] == 'source_not_collected', row['fields']['home']
    gap_text = _gap_text(rec)
    assert '该来源里没有这场比赛' not in gap_text, gap_text


def test_default_call_with_no_structures_is_not_blamed_on_the_request() -> None:
    """两端结构都没交进来时，两个断言都不成立。

    这条挡住「记录被清空」这种接线缺陷再次被印成「没发请求」或「没有这场比赛」：
    两句话都描述了我们没有证据的事实，只能如实说「结果没进披露表」。
    """
    row = mdm.build_match_matrix(order='5002', okooo_match_id='1341285')
    reasons = {g['reason'] for g in row['gaps']}
    assert 'tab_not_fetched' not in reasons, reasons
    assert 'no_such_match_in_source' not in reasons, reasons
    assert reasons == {'source_not_collected'}, reasons


# --------------------------------------------------------------------------- #
# C — 反向：真的没发的 tab 仍要如实出现；同一格不得撞两个原因
# --------------------------------------------------------------------------- #
def test_tabs_that_really_were_not_requested_still_say_so(
    board_match: dict[str, Any],
) -> None:
    """反向用例：`tabs` 存在但里面没有盈亏页 → 盈亏几格必须点「未抓取」。

    这与 A 是两条不同的真话。修 A 不能把这条顶掉。
    """
    partial = tabs_mod.scrape_okooo_analysis_tabs('1341285', html_by_tab={
        'ah': _fixture('okooo_mobile_ah.html'),
        'ou': _fixture('okooo_mobile_ou.html'),
    }, tabs=('ah', 'ou'))
    rec = {
        'okooo_match_id': '1341285',
        'jc_score_orderid': '5002',
        'okooo_analysis_tabs': partial,
        'live500_match': board_match,
    }
    row = _row(rec)
    assert row['fields']['pnl_saved']['reason'] == 'tab_not_fetched', row['fields']['pnl_saved']
    gap_text = _gap_text(rec)
    assert 'tab_not_fetched' in gap_text, gap_text
    assert '本轮未抓取' in gap_text, gap_text
    # 只报字段名不够：必须说清**哪一页**没发请求，读者才知道该补哪一页。
    assert '未发起请求的页：' in gap_text, gap_text
    assert '盈亏' in gap_text, gap_text
    # 真抓到的亚盘列仍然有值，不许被这条兜底连带说成缺。
    assert row['fields']['asian_handicap']['reason'] == 'ok', row['fields']['asian_handicap']


def test_one_cell_never_lands_in_two_reason_groups() -> None:
    """同一格只许出现在一个原因分组里。

    两行描述同一场比赛、同一字段却带着不同原因码时，横幅必须只印一次——
    否则读者数出来的「缺几格」是错的。
    """
    matrix = {'rows': [
        {'fields': {}, 'gaps': [{'field': 'ou_line', 'reason': 'tab_not_fetched'}]},
        {'fields': {}, 'gaps': [{'field': 'ou_line', 'reason': 'no_such_match_in_source'}]},
    ]}
    banner = mdm.format_gap_banner(matrix)
    gap_lines = [ln for ln in banner[1:] if ln.strip().startswith('·')]
    assert len(gap_lines) == 1, gap_lines
    assert 'tab_not_fetched' in gap_lines[0], gap_lines
    assert 'no_such_match_in_source' not in gap_lines[0], gap_lines


def test_real_gap_count_still_reflects_every_distinct_cell() -> None:
    """去重只吃掉重复的那一格，不同格照常各自计数。"""
    matrix = {'rows': [
        {'fields': {}, 'gaps': [
            {'field': 'ou_line', 'reason': 'tab_not_fetched'},
            {'field': 'odds_1x2', 'reason': 'tab_not_fetched'},
        ]},
        {'fields': {}, 'gaps': [
            {'field': 'ou_line', 'reason': 'no_such_match_in_source'},
        ]},
    ]}
    banner = mdm.format_gap_banner(matrix)
    text = '\n'.join(banner)
    assert '大小球盘口线' in text and '欧指（胜平负）' in text, text
    assert 'no_such_match_in_source' not in text, text


def test_reason_text_and_labels_cover_the_new_code() -> None:
    """新原因码必须在两处中文表里都有条目，否则横幅会印「未登记的原因」。"""
    assert 'source_not_collected' in mdm.REASON_CODES
    assert mdm.REASON_TEXT.get('source_not_collected', '').strip()
    assert pipe.REASON_LABELS.get('source_not_collected', '').strip()
    label = mdm.reason_text('source_not_collected')
    assert '未登记的原因' not in label, label
    assert '披露表' in label, label
