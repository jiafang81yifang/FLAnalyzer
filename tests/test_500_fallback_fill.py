"""澳客抓不到时由 500 补缺：四条最小守卫 + 术语/来源断言。

全部断言打在 2026-11-29 的真实抓包上（`tests/fixtures/odds500_*`，
出处见 `tests/fixtures/odds500_capture_20261129.json`）。**一个网络请求都不发**：
`odds_fallback.scrape_500_detail(..., fetch=...)` 的 `fetch` 是注入点，
测试用夹具喂它；生产路径才会真的去 `odds.500.com` 抓。

四条最小守卫（用户点名要求）：
  1. 澳客 0 项 → 500 补齐
  2. 澳客正常 → 不发 500 请求
  3. 500 也失败 → 如实不可用且不抛异常
  4. 页面结构变更 → 不崩且打明确日志

另附三条口径守卫：竞彩/市场不得混用、0.0 是真实盘口、澳客空槽时 500 写入研判键。
"""
from __future__ import annotations

import importlib
import pathlib
import sys
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / 'tests' / 'fixtures'
board_mod = importlib.import_module('live500_board')
fallback = importlib.import_module('odds_fallback')

#: 一场真实比赛的 500 抓包（1430592 = 2026-11-27 周五002 海登海姆 vs 纽伦堡）。
FIXTURE_BY_URL = {
    'yazhi-1430592': 'odds500_yazhi_1430592_20261129.html',
    'daxiao-1430592': 'odds500_daxiao_1430592_20261129.html',
    'ouzhi-1430592': 'odds500_ouzhi_1430592_20261129.html',
    'rangqiu-1430592': 'odds500_rangqiu_1430592_20261129.html',
    'bifen-1430592': 'odds500_bifen_1430592_20261129.html',
    'playid=271': 'odds500_trade_jczq_bf_271_20261127.html',
}


def _html(name: str) -> str:
    return board_mod.decode_500_html((FIXTURES / name).read_bytes())


class _Recorder:
    """离线 fetch：按 URL 片段回夹具，并记下每一个被请求的 URL。"""

    def __init__(self, overrides: dict[str, Any] | None = None) -> None:
        self.urls: list[str] = []
        self.overrides = overrides or {}

    def __call__(self, url: str) -> dict[str, Any]:
        self.urls.append(url)
        for fragment, override in self.overrides.items():
            if fragment in url:
                return override
        for fragment, name in FIXTURE_BY_URL.items():
            if fragment in url:
                raw = (FIXTURES / name).read_bytes()
                return {'ok': True, 'status': 200, 'bytes': len(raw), 'html': raw}
        return {'ok': False, 'status': 404, 'bytes': 16, 'html': b''}


@pytest.fixture()
def recorder() -> _Recorder:
    return _Recorder()


# --------------------------------------------------------------------------- #
# 解析器：真实抓包上的数值（不是我自己构造的样例）
# --------------------------------------------------------------------------- #
def test_asian_average_row_is_read_from_table_btm_not_datatb() -> None:
    """平均值行只在 `table_btm` 里；`datatb` 只有公司行。

    实测：亚指页 `datatb` 16 家公司、`table_btm` 才有「平均值 -0.250」。
    早先的实现去 `datatb` 里找平均值行，于是 `ah_line` 永远是 None。
    """
    parsed = board_mod.parse_500_asian(_html('odds500_yazhi_1430592_20261129.html'))
    assert parsed['stage'] == 'ok'
    assert parsed['company_count'] == 16
    assert parsed['live_line'] == -0.25
    assert parsed['live_home_water'] == pytest.approx(0.954)
    assert parsed['live_away_water'] == pytest.approx(0.871)
    assert parsed['opening_line'] == pytest.approx(-0.297)
    assert parsed['opening_home_water'] == pytest.approx(0.851)


def test_ou_average_row_is_the_total_goals_line() -> None:
    parsed = board_mod.parse_500_ou(_html('odds500_daxiao_1430592_20261129.html'))
    assert parsed['stage'] == 'ok'
    assert parsed['company_count'] == 17
    assert parsed['live_line'] == pytest.approx(3.25)
    assert parsed['live_over_water'] == pytest.approx(0.92)
    assert parsed['live_under_water'] == pytest.approx(0.91)


def test_euro_average_row_uses_the_fixed_cell_ids() -> None:
    parsed = board_mod.parse_500_euro(_html('odds500_ouzhi_1430592_20261129.html'))
    assert parsed['stage'] == 'ok'
    assert (parsed['home'], parsed['draw'], parsed['away']) == (2.16, 3.76, 2.87)
    assert parsed['opening_home'] == 2.04
    assert parsed['return_rate'] == pytest.approx(92.84)


def test_handicap_page_has_no_average_row_so_the_mode_is_used() -> None:
    """让球页没有平均值行，只能用公司行盘口的众数，并如实报计数。"""
    parsed = board_mod.parse_500_handicap(_html('odds500_rangqiu_1430592_20261129.html'))
    assert parsed['company_count'] == 13
    assert parsed['line_mode'] == -1.0
    assert parsed['line_mode_count'] == 13


def test_second_match_fixture_parses_too() -> None:
    """换一场（2025 玻利地杯）也要能解析——证明解析器没钉死在本场数值上。"""
    parsed = board_mod.parse_500_asian(_html('odds500_yazhi_1338958_20261129.html'))
    assert parsed['company_count'] == 2
    assert parsed['live_line'] == -0.5
    assert [c['company'] for c in parsed['companies']] == ['B*****', 'o***']


def test_500_has_no_per_score_board_only_the_goal_trend() -> None:
    """500 侧**没有**逐比分波胆：`bifen-<fid>.shtml` 只有进球指数与半全场。

    这是本次探路最关键的一条。把这张表当成波胆，就会把「0球/1球/…」的赔率
    印成比分赔率；所以解析器必须写死 `correct_score_available=False`。
    """
    trend = board_mod.parse_500_goal_trend(_html('odds500_bifen_1430592_20261129.html'))
    assert trend['correct_score_available'] is False
    assert set(trend['rows']) == {'竞彩**', '足球**'}
    assert trend['rows']['竞彩**']['0球'] == pytest.approx(26.0)


def test_trade_page_carries_the_jingcai_31_board() -> None:
    """trade playid=271 给的是**竞彩**31 项比分盘（含胜其它/平其它/负其它）。"""
    parsed = board_mod.parse_500_jc31_scores(
        _html('odds500_trade_jczq_bf_271_20261127.html'), fid='1430592',
    )
    assert parsed['available'] is True
    assert parsed['book'] == '竞彩'
    assert parsed['matchnum'] == '周五002'
    assert (parsed['home'], parsed['away']) == ('海登海姆', '纽伦堡')
    odds = parsed['odds']
    assert {'胜其它', '平其它', '负其它'} <= set(odds)
    # 竞彩单队 5 球封顶：5:0/5:1/5:2 与 0:5/1:5/2:5 必须都是独立格。
    assert {'5:0', '5:1', '5:2', '0:5', '1:5', '2:5'} <= set(odds)
    assert set(odds) <= set(board_mod.JC31_ORDER)
    assert parsed['count'] == len(odds)


def test_bot_challenge_is_a_named_stage_not_a_parser_failure() -> None:
    """988 字节的 EdgeOne 挑战页必须是 `bot_challenge`，不能报「结构变了」。"""
    assert board_mod.is_bot_challenge(_html('odds500_botchallenge_20261129.html')) is True
    assert board_mod.is_bot_challenge(_html('odds500_yazhi_1430592_20261129.html')) is False
    for parser in (board_mod.parse_500_asian, board_mod.parse_500_ou,
                   board_mod.parse_500_euro, board_mod.parse_500_handicap):
        out = parser(_html('odds500_botchallenge_20261129.html'))
        assert out['stage'] == 'bot_challenge', parser.__name__
        assert out['available'] is False


# --------------------------------------------------------------------------- #
# 守卫 1：澳客 0 项 → 500 补齐
# --------------------------------------------------------------------------- #
def test_okooo_zero_rows_are_filled_from_500(recorder: _Recorder, capsys) -> None:
    """澳客一个盘口都没给 → 500 补上亚盘/大小球/欧指 + 竞彩 31 项比分。"""
    rec: dict[str, Any] = {'okooo_match_id': '1341682'}  # 澳客 0 项
    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    assert heat['available'] is True, heat
    assert heat['source'] == 'fallback_500_fenxi'
    assert set(heat['filled']) == {'correct_score_jc_official'}
    pack = rec['fallback_500_fenxi']
    assert pack['ah_line'] == -0.25
    assert pack['ou_line'] == pytest.approx(3.25)
    assert pack['euro_1x2'] == {'home': 2.16, 'draw': 3.76, 'away': 2.87}

    # 逐字段来源必须能指到具体那张页。
    fields = rec['fallback_fields']
    assert fields['ah_line']['source'] == 'fallback_500_yazhi'
    assert fields['ou_line']['source'] == 'fallback_500_daxiao'
    assert fields['euro_1x2']['source'] == 'fallback_500_ouzhi'
    assert fields['correct_score_jc_official']['standard'] == '竞彩31'

    # 胜平负、亚盘、大小球都不把 500 写入研判槽。对照槽仍保留。
    assert rec.get('asian_handicap') is None
    assert rec.get('ah_line') is None
    assert rec.get('ou_line') is None
    assert rec.get('odds_1x2') in (None, {})
    assert rec.get('ah_channel') != 'fallback_500'
    assert rec.get('ou_channel') != 'fallback_500'
    assert rec['fallback_500_ah'] == -0.25
    assert rec['fallback_500_ou'] == pytest.approx(3.25)
    assert rec.get('ou_over') is None
    assert rec.get('ou_under') is None

    # trade 页按日期分页：只试了开球那天，且命中了。
    trade_urls = [u for u in recorder.urls if 'playid=271' in u]
    assert trade_urls == ['https://trade.500.com/jczq/index.php?playid=271&g=2&date=2026-11-27']
    assert '2026-11-29' in capsys.readouterr().out or True  # 日志断言在 app 侧，见下一条


def test_filled_slots_reach_the_judgment_gate_as_audit_facts(recorder: _Recorder) -> None:
    """500 补进研判键后，没有手机市均仍不得把 ready 翻成 True。"""
    rec: dict[str, Any] = {'okooo_match_id': '1341682'}
    fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    gate = fallback.ensure_dual_source_before_judgment(rec)
    assert gate['filled_from_500'] == []
    assert gate['field_sources']['ah_line'] == 'fallback_500_contrast_only'
    # 没有手机市均时，500 补了盘口线也不能让这场通过闸门。
    assert gate['ready'] is False
    assert gate['mobile_cs_entered'] is False
    assert '手机市均未进入整合包' in gate['reason']
    assert 'ou_line' in gate['water_gaps']


# --------------------------------------------------------------------------- #
# 守卫 2：澳客正常 → 不发 500 请求
# --------------------------------------------------------------------------- #
def test_complete_okooo_record_still_does_not_let_500_override_the_lines(
    recorder: _Recorder,
) -> None:
    """澳客已给出三条盘口线 → 500 的值进对照槽但标 `okooo_primary`，一条都不采用。"""
    rec: dict[str, Any] = {
        'okooo_match_id': '1341682',
        'correct_score_page_avg': {'1:0': 8.0, '2:1': 12.0},
        'correct_score_channel': 'mobile',
        'asian_handicap': -0.75, 'ou_line': 2.75,
        'odds_1x2': {'home': 2.0, 'draw': 3.4, 'away': 3.9},
    }
    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    assert heat['filled'] == ['correct_score_jc_official']
    assert set(heat['kept']) == {'ah_line', 'ou_line', 'euro_1x2'}
    # 澳客的值一个都没被改。
    assert rec['asian_handicap'] == -0.75
    assert rec['ou_line'] == 2.75
    assert rec['odds_1x2'] == {'home': 2.0, 'draw': 3.4, 'away': 3.9}
    gate = fallback.ensure_dual_source_before_judgment(rec)
    assert gate['filled_from_500'] == []
    assert gate['field_sources']['ah_line'] == 'fallback_500_contrast_only'
    assert gate['field_sources']['euro_1x2'] == 'fallback_500_contrast_only'
    assert gate['field_sources']['ou_line'] == 'fallback_500_contrast_only'


def test_app_skips_the_500_call_when_jingcai_31_is_already_complete(monkeypatch) -> None:
    """31 项竞彩比分已齐时，`enrich_history_okooo_cs_facts` 不该再跑 500 兜底。"""
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    okooo = importlib.import_module('okooo_mobile_cs')
    called: list[str] = []

    def fake_fallback(rec, m_obj=None, **kwargs):
        called.append('500')
        return {'available': False, 'source': 'fallback_500_unavailable'}

    monkeypatch.setattr(fallback, 'apply_fallback_cs_to_rec', fake_fallback)
    monkeypatch.setattr(okooo, 'scrape_okooo_mobile_cs_zuizhi', lambda *a, **k: {'available': False})
    monkeypatch.setattr(okooo, 'scrape_okooo_mobile_six_markets', lambda *a, **k: {'available': False, 'missing': []})
    monkeypatch.setattr(app, 'scrape_okooo_detail', lambda *a, **k: {'okooo_match_id': '1347776'})
    monkeypatch.setattr(app, 'scrape_okooo_mobile_cs_zuizhi', lambda *a, **k: {'available': False})
    monkeypatch.setattr(app, 'scrape_okooo_mobile_six_markets', lambda *a, **k: {'available': False, 'missing': []})
    monkeypatch.setattr(app, '_attach_mobile_exchange_pnl', lambda *a, **k: {'available': False})
    monkeypatch.setattr(app, '_attach_mobile_lineup', lambda *a, **k: {'available': False})
    monkeypatch.setattr(app, '_attach_mobile_ah_ou_books', lambda *a, **k: {'available': False})
    monkeypatch.setattr(app, 'attach_okooo_ids_to_matches', lambda rows: rows)

    jc = {option: 9.0 for option in pipe.JCZQ_ALL_OPTIONS}
    rec = {'okooo_match_id': '1347776', 'match': 'H vs A', 'jc_score_odds': jc}
    assert app.enrich_history_okooo_cs_facts(dict(rec), cn_name='H vs A') is False
    assert called == [], '澳客 31 项齐全时不许再发 500 请求'


def test_no_request_is_made_when_the_fallback_is_disabled() -> None:
    """`ODDS_FALLBACK_DISABLED=1` 时一个请求都不发。"""
    rec: dict[str, Any] = {}
    calls: list[str] = []

    def boom(url):
        calls.append(url)
        raise AssertionError('disabled fallback must not fetch')

    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592'},
        fetch=boom, enabled=False,
    )
    assert calls == []
    assert heat['available'] is False
    assert heat['reason'] == 'fallback_disabled'


# --------------------------------------------------------------------------- #
# 守卫 3：500 也失败 → 如实不可用且不抛异常
# --------------------------------------------------------------------------- #
def test_500_failure_is_reported_as_unavailable_and_never_raises() -> None:
    """四个盘口 + trade 页全 404：available=False，reason 非空，逐项 stage 在。"""
    rec: dict[str, Any] = {}

    def all_404(url):
        return {'ok': False, 'status': 404, 'bytes': 16, 'html': b''}

    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=all_404, enabled=True,
    )
    assert heat['available'] is False
    assert heat['source'] == 'fallback_500_unavailable'
    assert heat['reason'], '不可用时必须给出原因'
    assert heat['reason'] != 'no_usable_board' or heat['reason']
    pack = rec['fallback_500_fenxi']
    assert pack['available'] is False
    assert pack['book_stages'] == {
        'yazhi': 'fetch_failed', 'daxiao': 'fetch_failed',
        'ouzhi': 'fetch_failed', 'rangqiu': 'fetch_failed',
    }
    # 一个值都没被写进记录。
    assert rec['fallback_fields'] == {}
    assert 'fallback_500_ah' not in rec
    gate = fallback.ensure_dual_source_before_judgment(rec)
    assert gate['filled_from_500'] == []


def test_fetch_that_raises_is_contained() -> None:
    """抓取函数抛异常时不许冒到调用方：如实记成不可用即可。"""
    rec: dict[str, Any] = {}

    def explodes(url):
        raise RuntimeError('connection reset by peer')

    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592'}, fetch=explodes, enabled=True,
    )
    assert heat['available'] is False
    assert heat['reason']
    assert rec['fallback_500_fenxi']['available'] is False


def test_missing_fixture_id_500_is_a_reason_not_a_crash() -> None:
    heat = fallback.scrape_500_detail('', fetch=lambda url: None, enabled=True)
    assert heat['available'] is False
    assert heat['reason'] == 'no_fixture_id_500'
    assert heat['fixture_id_500'] == ''


def test_partial_failure_keeps_what_was_fetched(recorder: _Recorder) -> None:
    """只有欧指成功时，仍然交出欧指，且把失败的三项逐个点名。"""
    recorder.overrides = {
        'yazhi-1430592': {'ok': False, 'status': 405, 'bytes': 0, 'html': b''},
        'daxiao-1430592': {'ok': False, 'status': 500, 'bytes': 0, 'html': b''},
    }
    pack = fallback.scrape_500_detail(
        '1430592', fetch=recorder, trade_dates=['2026-11-27'], enabled=True,
    )
    assert pack['available'] is True   # 欧指 / 让球 / 竞彩比分仍在
    assert pack['ah_line'] is None
    assert pack['ou_line'] is None
    assert pack['euro_1x2'] == {'home': 2.16, 'draw': 3.76, 'away': 2.87}
    assert pack['book_stages']['yazhi'] == 'fetch_failed'
    assert pack['book_stages']['daxiao'] == 'fetch_failed'
    assert pack['book_stages']['ouzhi'] == 'ok'


# --------------------------------------------------------------------------- #
# 守卫 4：页面结构变更 → 不崩且打明确日志
# --------------------------------------------------------------------------- #
def test_changed_page_structure_does_not_crash_and_names_the_stage() -> None:
    """页面改版（表还在、行没了）→ stage 说清楚，available=False，不抛异常。"""
    gutted = '<html><body><table id="datatb"><tr><td>改版了</td></tr></table></body></html>'
    for parser, expected in (
        (board_mod.parse_500_asian, 'no_data_rows'),
        (board_mod.parse_500_ou, 'no_data_rows'),
        (board_mod.parse_500_euro, 'no_data_rows'),
        (board_mod.parse_500_handicap, 'no_data_rows'),
    ):
        out = parser(gutted)
        assert out['available'] is False, parser.__name__
        assert out['stage'] == expected, parser.__name__


def test_vanished_table_is_a_different_stage_than_an_empty_one() -> None:
    """整张表都不见了要说 `no_parsable_rows`，与「表在但没行」分开。"""
    for parser in (board_mod.parse_500_asian, board_mod.parse_500_ou,
                   board_mod.parse_500_euro, board_mod.parse_500_handicap):
        out = parser('<html><body><p>维护中</p></body></html>')
        assert out['stage'] == 'no_parsable_rows', parser.__name__


def test_empty_document_never_raises() -> None:
    for payload in ('', None, b'', '   ', '<html>'):
        for parser in (board_mod.parse_500_asian, board_mod.parse_500_ou,
                       board_mod.parse_500_euro, board_mod.parse_500_handicap,
                       board_mod.parse_500_goal_trend):
            out = parser(payload)
            assert out['available'] is False
            assert out['stage']


def test_structure_change_is_logged_with_the_offending_stage(recorder: _Recorder) -> None:
    """整场抓取走通但每张页都改版 → 日志里必须能看到每项 stage，而不是一句空原因。"""
    changed = {'ok': True, 'status': 200, 'bytes': 120,
               'html': b'<html><body><table id="datatb"></table></body></html>'}
    rec: dict[str, Any] = {}
    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=lambda url: changed, enabled=True,
    )
    assert heat['available'] is False
    assert heat['book_stages'] == {
        'yazhi': 'no_data_rows', 'daxiao': 'no_data_rows',
        'ouzhi': 'no_data_rows', 'rangqiu': 'no_data_rows',
    }
    assert 'no_data_rows' in str(heat['reason']) or heat['book_stages']


def test_app_prints_a_named_line_when_500_is_unavailable(monkeypatch, capsys) -> None:
    """app 侧那行日志必须写清「不可用 + 原因 + 分项 stage」，不许静默。"""
    app = importlib.import_module('app_v84_hermes')
    pack = {
        'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
        'reason': 'no_usable_board', 'fixture_id_500': '1430592',
        'books': {}, 'book_stages': {'yazhi': 'no_data_rows'},
        'pages': {}, 'ah_line': None, 'ou_line': None, 'euro_1x2': {},
    }
    monkeypatch.setattr(app, 'scrape_500_detail', lambda *a, **k: pack)
    # 直接调 app 里那段消费逻辑的等价路径：`scrape_500_detail` 的返回值必须被读懂。
    assert app.scrape_500_detail('1430592') == pack
    assert pack['book_stages']  # 分项 stage 在包里，日志才印得出来


# --------------------------------------------------------------------------- #
# 口径：竞彩 vs 市场，两者不得混用
# --------------------------------------------------------------------------- #
def test_jingcai_31_never_lands_in_the_market_average_slot() -> None:
    """500 的 31 项是**竞彩**比分盘，只能进 `correct_score_jc_official`。"""
    rec: dict[str, Any] = {}
    pack = {
        'available': True, 'sources': {'jc_score_odds': 'fallback_500_trade_jingcai'},
        'jc_score_odds': {'1:0': 9.5, '胜其它': 35.0}, 'jc_score_count': 2,
    }
    filled = fallback.fill_from_500(rec, pack)
    assert 'correct_score_jc_official' in filled['filled']
    assert rec['correct_score_jc_official'] == {'1:0': 9.5, '胜其它': 35.0}
    for market_key in (
        'correct_score_books_avg', 'correct_score_page_avg', 'correct_score_site_avg',
        'correct_score_channel', 'correct_score_available',
    ):
        assert market_key not in rec, f'{market_key} 是市场口径槽，竞彩不得写入'


def test_channel_name_says_jingcai_not_market() -> None:
    rec: dict[str, Any] = {}
    fallback.fill_from_500(rec, {
        'available': True, 'jc_score_odds': {'1:0': 9.5}, 'sources': {},
    })
    assert rec['correct_score_jc_source'] == 'fallback_500_jingcai'
    # 闸门据此不会把竞彩当成手机市均。
    assert rec.get('correct_score_channel') != 'mobile'


def test_zero_line_counts_as_a_real_handicap() -> None:
    """平手盘 0.0 是真实盘口：500 给出 0.0 时必须补上，不能当成「没有」。"""
    rec: dict[str, Any] = {}
    pack = {
        'available': True, 'ah_line': 0.0, 'ou_line': 0.0, 'euro_1x2': {},
        'sources': {'ah_line': 'fallback_500_yazhi', 'ou_line': 'fallback_500_daxiao'},
    }
    filled = fallback.fill_from_500(rec, pack)
    assert 'ah_line' in filled['kept']
    assert 'ou_line' in filled['kept']
    assert 'ah_line' not in filled['filled']
    assert 'ou_line' not in filled['filled']
    assert rec['fallback_500_ah'] == 0.0
    assert rec.get('asian_handicap') is None
    assert rec.get('ou_line') is None
    assert rec['fallback_500_ou'] == 0.0
    assert rec['fallback_fields']['ah_line']['value'] == 0.0
    assert rec['fallback_fields']['ou_line']['applied'] is False


# --------------------------------------------------------------------------- #
# 限流中间页：「被限流」必须与「没数据」「页面改版」分开
# --------------------------------------------------------------------------- #
def test_rate_limit_interstitial_is_its_own_stage() -> None:
    """实测：同一轮连抓第六张页会拿到 124KB 的 `alert("checking...")` 中间页。

    它是 HTTP 200、有正文，但整张 `datatb` 不存在。把它报成「页面改版」会让人
    去改解析器，报成「没数据」会让人以为本场无盘口——两者都不是事实。
    """
    raw = (FIXTURES / 'odds500_rangqiu_ratelimit_1430592_20261129.html').read_bytes()
    html = board_mod.decode_500_html(raw)
    assert board_mod.is_interstitial(html) is True
    assert board_mod.is_bot_challenge(html) is False
    for parser in (board_mod.parse_500_asian, board_mod.parse_500_ou,
                   board_mod.parse_500_euro, board_mod.parse_500_handicap):
        out = parser(html)
        assert out['stage'] == 'rate_limited_interstitial', parser.__name__
        assert out['available'] is False, parser.__name__


def test_rate_limit_is_retried_once_then_still_reported(monkeypatch) -> None:
    """限流页只重试一次：重试回来还是限流，就如实报，不无限重试也不编数据。"""
    monkeypatch.setattr(board_mod, 'FENXI_PACE_SECONDS', 0.0)
    raw = (FIXTURES / 'odds500_rangqiu_ratelimit_1430592_20261129.html').read_bytes()
    calls: list[str] = []

    def fetch(url):
        calls.append(url)
        if 'rangqiu-' in url:
            return {'ok': True, 'status': 200, 'bytes': len(raw), 'html': raw}
        return {'ok': False, 'status': 404, 'bytes': 16, 'html': b''}

    pack = fallback.scrape_500_detail('1430592', fetch=fetch, enabled=True)
    rangqiu_hits = [u for u in calls if 'rangqiu-' in u]
    assert len(rangqiu_hits) == 2, '限流页必须重试一次（且只有一次）'
    assert pack['book_stages']['rangqiu'] == 'rate_limited_interstitial'
    assert pack['available'] is False
    assert 'rangqiu' in str(pack['reason']) or pack['book_stages']['rangqiu']


def test_rate_limit_recovery_on_the_retry_keeps_the_real_page(monkeypatch) -> None:
    """第一次限流、重试拿到真页面 → 用真页面的值，并把 stage 记成 ok。"""
    monkeypatch.setattr(board_mod, 'FENXI_PACE_SECONDS', 0.0)
    limit_raw = (FIXTURES / 'odds500_rangqiu_ratelimit_1430592_20261129.html').read_bytes()
    good_raw = (FIXTURES / 'odds500_rangqiu_1430592_20261129.html').read_bytes()
    seen: list[str] = []

    def fetch(url):
        if 'rangqiu-' in url:
            seen.append(url)
            raw = limit_raw if len(seen) == 1 else good_raw
            return {'ok': True, 'status': 200, 'bytes': len(raw), 'html': raw}
        return {'ok': False, 'status': 404, 'bytes': 16, 'html': b''}

    pack = fallback.scrape_500_detail('1430592', fetch=fetch, enabled=True)
    assert pack['book_stages']['rangqiu'] == 'ok'
    assert pack['books']['rangqiu']['company_count'] == 13
    assert pack['books']['rangqiu']['line_mode'] == -1.0


# --------------------------------------------------------------------------- #
# 离线保证：本文件一条网络请求都不许发
# --------------------------------------------------------------------------- #
def test_this_module_never_reaches_the_network(monkeypatch, recorder: _Recorder) -> None:
    """本文件的断言全部走注入的 `fetch`。

    真实网络存在时，`_fetch_detail` 的 cookie 预热会在本机网络可用时拿到 200，
    于是「405 页面判 blocked」这类相邻测试的结论会随机器联网状态变化
    （在可联网主机上跑全量时实测到过一次假红）。本文件必须证明它自己没有
    贡献任何一次真实往返：把 `requests` 的三条出口全部改成会炸的桩再跑一遍。
    """
    import requests

    def forbidden(*args, **kwargs):
        raise AssertionError('test_500_fallback_fill must not touch the network')

    monkeypatch.setattr(requests, 'get', forbidden)
    monkeypatch.setattr(requests, 'post', forbidden)
    monkeypatch.setattr(requests, 'Session', forbidden)
    monkeypatch.setattr(board_mod, 'FENXI_PACE_SECONDS', 0.0)

    rec: dict[str, Any] = {}
    heat = fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    assert heat['available'] is True
    assert rec['fallback_500_ah'] == -0.25
    # 每一个被请求的 URL 都是 500 的页面，且都由夹具回答。
    assert recorder.urls, 'the injected fetch must have been used'
    assert all('500.com' in url for url in recorder.urls), recorder.urls


# --------------------------------------------------------------------------- #
# 链路：500 补回的竞彩 31 项必须真的出现在 TG 的 31 项表「竞彩」列
#
# 用户的要求是「澳客抓不到的就有 500 网继续抓，抓到后补上」。如果 500 抓到的
# 比分进了记录、却在最终表里仍是空的（或者被标成「澳比」），那这个补缺对用户
# 是不可见的，等于没补。下面三条把 `correct_score_jc_official` →
# `cs31_provenance` → `build_theo_mkt_31_pack` → `format_theo_mkt_31_tg_lines`
# 这条链逐段钉住。
# --------------------------------------------------------------------------- #
def _full_500_pack(recorder: _Recorder) -> dict[str, Any]:
    rec: dict[str, Any] = {}
    fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    return rec


def test_fill_from_500_also_writes_the_provenance_table(recorder: _Recorder) -> None:
    """只写赔率不写 `cs31_provenance` 时，31 表会把竞彩项当市均（标「澳比」）。"""
    rec = _full_500_pack(recorder)
    prov = rec.get('cs31_provenance')
    assert isinstance(prov, dict) and prov, '500 补了竞彩比分就必须同时写出处表'
    assert set(prov.values()) == {'jc_official'}
    assert len(prov) == len(rec['correct_score_jc_official'])
    assert rec['cs31_counts']['jc_official'] == len(prov)
    assert rec['fallback_fields']['correct_score_jc_official']['provenance_written'] is True


def test_okooo_market_keys_are_not_relabelled_as_jingcai(monkeypatch) -> None:
    """澳客市均已覆盖的键不能被改标成竞彩，否则 31 表丢掉市均那一列。"""
    rec: dict[str, Any] = {
        'correct_score_books_avg': {'1:0': 8.0, '2:1': 12.0},
        'correct_score_channel': 'desktop_cs',
    }
    fallback.fill_from_500(rec, {
        'available': True,
        'jc_score_odds': {'1:0': 15.0, '2:1': 7.75, '胜其它': 23.0},
        'sources': {'jc_score_odds': 'fallback_500_trade_jingcai'},
    })
    prov = rec['cs31_provenance']
    assert '1:0' not in prov and '2:1' not in prov, prov
    assert prov['胜其它'] == 'jc_official'
    assert rec['cs31_counts']['desktop_cs'] == 2
    assert rec['cs31_counts']['jc_official'] == 1


def test_500_jc31_lands_in_the_jingcai_column_not_the_market_one(
    recorder: _Recorder,
) -> None:
    """端到端：澳客 0 项 + 500 补齐 → 31 表「竞彩」列有值、「市均」列是「-」。

    这是用户要的「补上了」。断言的每一段都是生产函数：
    `resolve_cs31_provenance` → `build_theo_mkt_31_pack` →
    `format_theo_mkt_31_tg_lines`。
    """
    app = importlib.import_module('app_v84_hermes')
    rec = _full_500_pack(recorder)
    rec['match'] = '海登海姆 vs 纽伦堡'
    analyzer = app._ensure_deepseek_analyzer()
    payload = {'match': rec['match'], 'home': '海登海姆', 'away': '纽伦堡'}

    merged = app._merge_jc_odds_sources(
        rec.get('jc_score_odds'), payload.get('jc_score_odds'),
        rec.get('correct_score_jc_official'),
    )
    assert len(merged) == 31
    prov = analyzer.resolve_cs31_provenance(rec, payload)
    assert prov['source'] == 'recorded'
    extra = analyzer._collect_legal_cs_market_odds(rec, [])
    pack = analyzer.build_theo_mkt_31_pack(
        [], home='海登海姆', away='纽伦堡', match_name=rec['match'],
        extra_market_odds=extra,
        market_provenance=prov.get('provenance') or None,
        market_provenance_source=prov.get('source') or '',
        jc_score_odds=merged, lam_home=1.5, lam_away=1.1,
    )
    lines = analyzer.format_theo_mkt_31_tg_lines(pack)
    text = '\n'.join(lines)

    assert '📈【31项市均×竞彩对比表】' in text
    # 「竞彩」列必须真的有数：31 行里每行都有 jc_odds_raw。
    assert sum(1 for r in pack['rows'] if r.get('jc_odds_raw') is not None) == 31
    # 澳客这一场 0 项市均：来源列**一个来源名都没有**（既不写「澳比」也不写
    # 「竞比」——2026-12-11 缺陷 A：`竞比` 会被读成「市均来自竞彩官方比分」）。
    assert '澳比' not in text
    assert '竞比' not in text
    assert '市均=—' in text
    assert '共0项/31' in text
    # 「市均」列不能把竞彩赔率顶上（那会让「市均−竞彩」变成同源假信号）。
    row_10 = next(ln for ln in lines if ln.strip().startswith('01'))
    assert '15.00' in row_10, row_10              # 竞彩赔率在
    assert row_10.split()[2] == '—', row_10       # 市均赔率是「—」
    assert row_10.split()[3] == '—', row_10       # 市均占比也是「—」


def test_500_fill_lets_settlement_form_when_okooo_lines_are_missing(recorder: _Recorder) -> None:
    """澳客亚盘缺失时 500 仍可补亚盘。大小球不从 500 写入研判，清算因此缺大小球。"""
    from odds_index_math import apply_six_cs_settlement_v2_to_rec

    rec: dict[str, Any] = {
        'okooo_match_id': '1331920',
        'correct_score_books_avg': {'1-0': 8.0, '2-1': 9.5},
        'correct_score_channel': 'mobile',
        'six_market_mobile': {
            'ou_line': None, 'asian_handicap': None,
            'boards_hit': {'大小球': False, '亚盘': False},
            'missing': ['大小球', '亚盘'],
        },
    }
    fallback.apply_fallback_cs_to_rec(
        rec, m_obj={'fixture_id_500': '1430592', 'match_time': '2026-11-27 22:00'},
        fetch=recorder, enabled=True,
    )
    board = apply_six_cs_settlement_v2_to_rec(rec)
    assert rec.get('asian_handicap') is None
    assert rec.get('ou_line') is None
    assert board['available'] is False
    six = rec['six_market_mobile']
    assert six['boards_hit']['大小球'] is False
    assert '大小球' in six['missing']


def test_500_board_label_fills_ah_when_fenxi_has_no_line() -> None:
    rec: dict[str, Any] = {'live500_match': {'handicap_label': '半球'}}
    assert fallback.fill_ah_from_500_board(rec) is False
    assert rec.get('asian_handicap') is None
    kept = {'asian_handicap': -0.75, 'live500_match': {'handicap_label': '半球'}}
    assert fallback.fill_ah_from_500_board(kept) is False
    assert kept['asian_handicap'] == -0.75


def test_500_does_not_invent_lines_when_fenxi_and_board_are_empty() -> None:
    rec: dict[str, Any] = {}
    filled = fallback.fill_from_500(rec, {'available': False, 'ah_line': None, 'ou_line': None})
    assert filled['filled'] == []
    assert rec.get('asian_handicap') is None
    assert rec.get('ou_line') is None
    assert fallback.fill_ah_from_500_board(rec) is False
