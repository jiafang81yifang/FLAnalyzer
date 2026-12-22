"""清算v2 的成功行必须自己写明覆盖面：只覆盖三项，其余见提示词的缺口清单。

背景：同一份 TG 报告里，「六盘口×市均清算v2 status=可用」与「本场缺口：六盘口缺…」
会同时出现。两者判的本来就不是一个东西——

  * 缺口清单：读 payload，判六盘口**六项**齐不齐；它进提示词与控制台日志，
    不再作为报告段输出（用户 2026-12-06 要求关闭「本场缺口」那一段）；
  * 清算v2：读记录 `rec`，只判 ou / ah / 比分盘**三项**。

三项是六项的真子集，容器也不同，所以两句话同时成立是对的。唯一的瑕疵是
成功行没说清自己只管三项，读者会把「可用」读成「六盘口全齐」。

本文件的守卫只管文案，不碰判据：

  1. 真跑一遍抓取路径，从 stdout 里取那一行，断言它点名了三项并指向缺口清单；
  2. 反证：把覆盖面说明去掉，第 1 条必须变红（说明不是摆设）；
  3. 说明全仓只有一处字面量、两个调用点都复用它（否则迟早各写一份、互相漂移）；
  4. `status=可用` 这个取值不许跟着改（下游与测试都认它）。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

#: 说明里必须点名的三项，逐字取自 v2 的判据字段：
#: ou_line（大小球）/ asian_handicap（亚盘）/ 比分盘。写死中文名而不是字段名，
#: 是因为读者看的是这一行，不是记录里的键。
SCOPE_ITEMS = ('大小球', '亚盘', '比分盘')

#: 用户那场真实日志的形状：市均报 25 项，竞彩补位 6 项后合并成 31 项。
#: 两个数刻意不相等——相等的话「口径分开写」这件事根本测不出来。
CS_BOOKS_KEYS = tuple(f'{i}-{i % 3}' for i in range(25))
CS_MERGED_KEYS = tuple(f'{i}-{i % 3}' for i in range(31))


def _stub_scrape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """把抓取全部短路成「三项都在」，只留下真实的分支与打印。

    这里给的是**合并后**（`correct_score_page_avg`，31 键）与**原始市均**
    （`correct_score_books_avg`，25 键）两套键集，形状与用户那场一致。
    """
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_cs_zuizhi',
        lambda *a, **k: {
            'available': True,
            'correct_score_channel': 'okooo_cs',
            # merge_cs31 的产物：市均 25 + 竞彩补位 6。
            'correct_score_page_avg': {k: 8.0 for k in CS_MERGED_KEYS},
            # 原始市均键集，只覆盖 25 项。
            'correct_score_books_avg': {k: 8.0 for k in CS_BOOKS_KEYS},
        },
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_six_markets',
        lambda *a, **k: {
            'available': True, 'channel': 'mobile',
            'asian_handicap': -0.5, 'ou_line': 2.5,
            'odds_1x2': {'home': 2.0, 'draw': 3.0, 'away': 4.0},
            'boards_hit': {'亚盘让球': True, '大小球': True, '胜平负': True},
            'missing': [], 'source_report': {},
        },
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False},
    )
    monkeypatch.setattr(app, '_WATER_FULL_SCRAPE_IDS', set())
    monkeypatch.setattr(app, '_WATER_GAP_LOGGED', set())
    # 抓取阶段不再从澳客写入亚盘/大小球。成功行文案仍用接口已取到的线来钉。
    import odds_index_math
    _real_settle = odds_index_math.apply_six_cs_settlement_v2_to_rec

    def _settle_with_api_lines(rec):
        if isinstance(rec, dict):
            rec.setdefault('ou_line', 2.5)
            rec.setdefault('asian_handicap', -0.5)
        return _real_settle(rec)

    monkeypatch.setattr(odds_index_math, 'apply_six_cs_settlement_v2_to_rec', _settle_with_api_lines)


def _success_line(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                  capsys: pytest.CaptureFixture[str]) -> str:
    """真跑 `scrape_okooo_detail`，返回清算v2 的那条成功行。

    不用「在源码里找字符串」代替：源码里出现说明 ≠ 打印出来的那一行带着说明，
    中间还隔着分支与 f-string。断言打在真实输出上才有意义。
    """
    _stub_scrape(monkeypatch, tmp_path)
    app.scrape_okooo_detail('1347776')
    out = capsys.readouterr().out
    hits = [ln for ln in out.splitlines() if '六盘口×市均清算v2' in ln and 'status=可用' in ln]
    assert len(hits) == 1, f'成功行应当恰好一行，实际 {len(hits)} 行：{hits}'
    return hits[0]


def _assert_line_names_scope(line: str) -> None:
    """这一行的文案契约：点名三项 + 指向缺口清单 + 不碰 status 取值。"""
    assert 'status=可用' in line, f'status 取值被改了：{line}'
    for item in SCOPE_ITEMS:
        assert item in line, f'成功行没点名「{item}」：{line}'
    assert '三项' in line, f'成功行没说只覆盖三项：{line}'
    assert '缺口清单' in line, f'成功行没指向缺口清单：{line}'
    # 一行的要求：不许换行成两行（splitlines 已保证），也别长到读不下去。
    # 140 是「说明 + 三个读数」都在最长形态（ah=-0.75 等）下的上限，不是随手取的值。
    assert len(line) <= 140, f'成功行过长（{len(line)} 字），已经读不成一行：{line}'


def _assert_line_separates_cs_gauges(line: str) -> None:
    """`cs` 必须两个口径分开写：市均值与合并值，各自带不同标签。

    只判 `cs=` 存在是不够的——旧行本来就有 `cs=31`，那正是被投诉的那一行。
    这里要求两个标签同时在场、且各自后面跟着自己的数。
    """
    assert 'cs市均=' in line, f'成功行没写市均口径：{line}'
    assert 'cs合并=' in line, f'成功行没写合并口径：{line}'
    assert 'cs市均=' + str(len(CS_BOOKS_KEYS)) in line, (
        f'市均口径不是原始市均键数 {len(CS_BOOKS_KEYS)}：{line}'
    )
    assert 'cs合并=' + str(len(CS_MERGED_KEYS)) in line, (
        f'合并口径不是 cs_market_count {len(CS_MERGED_KEYS)}：{line}'
    )
    # 一个数糊弄两个口径：`cs=31` 这种裸写法不许回来。
    assert 'cs=31' not in line and ' cs=' not in line, f'成功行又把两个口径揉成一个数：{line}'
    # 恒为占位的假读数。
    assert 'cos=' not in line, f'`cos=` 恒为占位（无写入点），不该留在成功行：{line}'


def test_success_line_says_it_only_covers_three_items(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """成功行必须自己写明覆盖面：大小球/亚盘/比分盘三项，其余见缺口清单。"""
    _assert_line_names_scope(_success_line(monkeypatch, tmp_path, capsys))


def test_success_line_separates_the_two_cs_gauges(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """同一场「市均 25 / 合并 31」必须写清两个口径，读者才不会以为市均覆盖 31 项。"""
    _assert_line_separates_cs_gauges(_success_line(monkeypatch, tmp_path, capsys))


def test_merging_the_two_cs_gauges_turns_the_guard_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """反证：把这个渲染点退回「只打合并数」，上面那条必须红。

    退法就是改打印层（`_settlement_v2_cs_text` 换成旧写法），判据与
    `cs_market_count` 一个字不动——证明这条守卫钉的是口径可见性，不是别的。
    """
    monkeypatch.setattr(
        app, '_settlement_v2_cs_text',
        lambda rec, board=None: f"cs={(board or {}).get('cs_market_count')}",
        raising=False,
    )
    line = _success_line(monkeypatch, tmp_path, capsys)
    assert 'status=可用' in line
    with pytest.raises(AssertionError):
        _assert_line_separates_cs_gauges(line)


def test_missing_raw_books_are_not_papered_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """市均原始键集没落盘时写「未落盘」，绝不拿合并数顶替市均值。"""
    _stub_scrape(monkeypatch, tmp_path)
    text = app._settlement_v2_cs_text(
        {'correct_score_page_avg': {k: 8.0 for k in CS_MERGED_KEYS}},
        {'cs_market_count': len(CS_MERGED_KEYS)},
    )
    assert 'cs市均=未落盘' in text, text
    assert 'cs合并=31' in text, text
    # 反证：把「未落盘」当成一个键数去糊弄，读起来就成了市均 31 项。
    assert 'cs市均=31' not in text, text


def test_market_count_definition_is_untouched() -> None:
    """`cs_market_count` 的定义不许跟着文案一起改（下游按 len(cs_books) 钉着）。"""
    import odds_index_math
    rec = {
        'ou_line': 2.5, 'asian_handicap': -0.5,
        'correct_score_page_avg': {k: 8.0 for k in CS_MERGED_KEYS},
        'correct_score_books_avg': {k: 8.0 for k in CS_BOOKS_KEYS},
    }
    board = odds_index_math.apply_six_cs_settlement_v2_to_rec(rec)
    assert board['cs_market_count'] == len(CS_MERGED_KEYS) == 31
    # 打印层用的是另一份键集，两者互不覆盖。
    assert app._settlement_v2_cs_text(rec, board) == 'cs市均=25/cs合并=31'


def test_removing_the_scope_note_turns_the_guard_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """反证：把说明去掉，上面那条断言必须失败——否则它测的不是文案。

    去掉的方式是把这个唯一常量置空，而不是改测试：打印路径原样跑，
    只是不再带说明，于是「点名三项」那条断言必须红。
    """
    # `raising=False`：修前连这个常量都不存在，那时同样应当是「说明缺失 → 断言红」，
    # 而不是 AttributeError 把反证变成另一个错误类型。
    monkeypatch.setattr(app, 'SETTLEMENT_V2_SCOPE_NOTE', '', raising=False)
    line = _success_line(monkeypatch, tmp_path, capsys)
    assert 'status=可用' in line  # 取值没被动过，红的原因只能是说明没了
    with pytest.raises(AssertionError):
        _assert_line_names_scope(line)


def test_scope_note_has_one_literal_and_two_call_sites() -> None:
    """说明只写一处，三个调用点都复用它；字面量不许在别处再抄一份。"""
    note = app.SETTLEMENT_V2_SCOPE_NOTE
    assert note.strip(), '说明常量是空的'
    assert APP_SOURCE.count(repr(note)) == 1, '说明字面量出现了不止一处（会漂移）'
    assert APP_SOURCE.count('status=可用{SETTLEMENT_V2_SCOPE_NOTE}') == 3, (
        '三个清算v2 成功行（抓取末 / 补盘后 / 分析段落盘）都该带上同一份说明'
    )
    # 未形成分支不该蹭这份说明：它写的是缺哪几项，不需要覆盖面。
    index = APP_SOURCE.index("⚠️ [六盘口×市均清算v2] 未形成")
    window = APP_SOURCE[max(0, index - 200): index + 400]
    assert 'SETTLEMENT_V2_SCOPE_NOTE' not in window
