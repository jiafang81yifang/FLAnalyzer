"""旧刷屏路径复跑：手机盈亏、手机亚指/大小、只认手机通道的准入都不得再出现。

这些用例走真实抓取函数，只把 HTTP 换成固定失败响应。旧代码在这条路上会打印
用户点名的四类日志，并请求 exchanges.php / handicap.php / ah.php?type=daxiao。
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
okooo = importlib.import_module('okooo_mobile_cs')
tabs = importlib.import_module('okooo_analysis_tabs')

SPAM = (
    '[手机盈亏] 不可用',
    'reason=okooo_exchange_no_pnl_rows',
    '[手机亚指/大小]',
    '亚指=0 大小球=0 大小球时间线=0',
    '[亚盘盘口] 记录上的值未通过准入，不计入六盘口',
    '[大小球盘口] 记录上的值未通过准入，不计入六盘口',
    '只认手机通道',
)

BLOCKED_URL_MARKERS = ('exchanges.php', 'handicap.php', 'type=daxiao', '/ah/', '/overunder/')


def _assert_no_spam(text: str) -> None:
    for needle in SPAM:
        assert needle not in text, text


@pytest.fixture()
def seen_urls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('OKOOO_CS_PATIENCE', '0')
    monkeypatch.setenv('OKOOO_JCZQ_PATIENCE', '0')
    monkeypatch.setattr(app, '_WATER_FULL_SCRAPE_IDS', set())
    monkeypatch.setattr(app, '_WATER_GAP_LOGGED', set())
    monkeypatch.setattr(app, '_SIX_STAGE_PRINTS', set())
    urls: list[str] = []

    def fake_fetch(url, proxies=None, session=None, retries=1, timeout=15):
        urls.append(str(url))
        return {
            'ok': False, 'url': url, 'status': 405, 'bytes': 2657,
            'title': '405', 'blocked': True, 'origin_blocked': True,
            'error': 'HTTP 405', 'html': '', 'transport_error': '',
            'cache_hit': False,
        }

    monkeypatch.setattr(okooo, '_fetch_detail', fake_fetch)
    monkeypatch.setattr(tabs, '_fetch_detail', fake_fetch)
    monkeypatch.setattr(app, 'scrape_okooo_mobile_lineup', lambda *a, **k: {
        'available': False, 'reason': 'replay_offline',
    })
    monkeypatch.setattr(app, '_attach_mobile_lineup', lambda *a, **k: {
        'available': False, 'reason': 'replay_offline',
    })
    return urls


def test_detail_and_six_paths_do_not_print_the_four_spam_logs(seen_urls, capsys) -> None:
    pack = app.scrape_okooo_detail('1347776')
    rec = {
        'okooo_match_id': '1347776',
        'pipeline_phase': 'stage1',
        'asian_handicap': -2.0,
        'ou_line': 3.5,
        'odds_1x2': {},
    }
    app._ensure_mobile_six(rec, '1347776')
    app.collect_match_matrix_facts(rec)
    app.scrape_betfair_profit_loss({
        'cn_name': '海伦芬 vs 坎布尔',
        'okooo_match_id': '1347776',
        'league': '竞彩赛事',
    })
    out = capsys.readouterr().out
    _assert_no_spam(out)
    assert pack.get('asian_handicap') in (None, '')
    assert pack.get('ou_line') in (None, '')
    assert rec.get('ah_channel') != 'mobile'
    assert rec.get('ou_channel') != 'mobile'
    blocked = [url for url in seen_urls if any(mark in url for mark in BLOCKED_URL_MARKERS)]
    assert blocked == [], blocked


def test_default_analysis_tabs_do_not_request_ah_ou_or_pnl(seen_urls) -> None:
    out = tabs.scrape_okooo_analysis_tabs('1347776')
    assert 'ah' not in out['tabs']
    assert 'ou' not in out['tabs']
    assert 'pnl' not in out['tabs']
    blocked = [url for url in seen_urls if any(mark in url for mark in BLOCKED_URL_MARKERS)]
    assert blocked == [], blocked


def test_deleted_admission_and_fetch_symbols_are_gone() -> None:
    for name in (
        '_admit_mobile_line',
        '_backfill_six_board_lines_from_record',
        '_attach_mobile_exchange_pnl',
        '_attach_mobile_ah_ou_books',
        '_mobile_ou_line',
        '_mobile_ah_line_from_record',
    ):
        assert not hasattr(app, name), name
    for name in (
        'scrape_okooo_mobile_exchange_pnl',
        'scrape_okooo_mobile_ah_ou_books',
        'apply_mobile_books_lines',
        'seed_mobile_ah_ou_books',
        '_mobile_exchange_pnl',
    ):
        assert not hasattr(okooo, name), name
