"""缺大小球或亚盘时，清算 v2 不得再刷 missing_inputs 日志。

旧路径在澳客抓取末、水位重抓、接口补盘后、分析段落盘四处打印
「[六盘口×市均清算v2] 未形成 reason=missing_inputs:…」。
比分盘在、大小球和亚盘不在时，理由正好是用户点名的
`missing_inputs:ou_line/asian_handicap`。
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
math_mod = importlib.import_module('odds_index_math')
ou = importlib.import_module('ou_tension')

SPAM = (
    '[六盘口×市均清算v2] 未形成',
    'reason=missing_inputs:ou_line/asian_handicap',
    'missing_inputs:ou_line/asian_handicap',
)

APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
MATH_SOURCE = (ROOT / 'odds_index_math.py').read_text(encoding='utf-8')


def _assert_no_spam(text: str) -> None:
    for needle in SPAM:
        assert needle not in text, text


@pytest.fixture()
def offline_scrape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('OKOOO_CS_PATIENCE', '0')
    monkeypatch.setenv('OKOOO_JCZQ_PATIENCE', '0')
    monkeypatch.setattr(app, '_WATER_FULL_SCRAPE_IDS', set())
    monkeypatch.setattr(app, '_WATER_GAP_LOGGED', set())
    if hasattr(app, '_SIX_STAGE_PRINTS'):
        monkeypatch.setattr(app, '_SIX_STAGE_PRINTS', set())

    def fake_fetch(url, proxies=None, session=None, retries=1, timeout=15, **_k):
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
    # 比分盘在、大小球和亚盘不在：旧代码会打出用户点名的那一句。
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_cs_zuizhi',
        lambda *a, **k: {
            'available': True,
            'correct_score_channel': 'okooo_cs',
            'correct_score_page_avg': {'1-0': 8.0, '2-1': 9.0},
            'correct_score_books_avg': {'1-0': 8.0, '2-1': 9.0},
        },
    )


def test_production_sources_no_longer_print_the_missing_line() -> None:
    assert '[六盘口×市均清算v2] 未形成' not in APP_SOURCE
    assert "reason={(_set_v2 or {}).get('block_reason')" not in APP_SOURCE
    assert "reason={(_set_filled or {}).get('block_reason')" not in APP_SOURCE
    assert "reason={(_sv2 or {}).get('block_reason')" not in APP_SOURCE
    # 内部 block_reason 仍可点名缺口，只是不再打印。
    assert "missing_inputs:" in MATH_SOURCE


def test_scrape_and_water_retry_do_not_spam_missing_ou_ah(offline_scrape, capsys) -> None:
    pack = app.scrape_okooo_detail('1347776')
    out = capsys.readouterr().out
    _assert_no_spam(out)
    assert out.count('[六盘口×市均清算v2] 未形成') == 0
    assert pack.get('ou_line') in (None, '')
    assert pack.get('asian_handicap') in (None, '')
    # 水位重抓仍会发生；重抓不得把缺盘日志再打出来。
    assert '[水位重抓]' in out


def test_missing_api_quotes_stay_silent_and_disclose_the_gap(capsys) -> None:
    rec = {
        'correct_score_page_avg': {'1-0': 8.0},
        'correct_score_books_avg': {'1-0': 8.0},
        'total_goals': {'0球': 8.0, '1球': 4.2, '2球': 3.3},
        'ou_line': 2.5,
        'ou_channel': 'mobile',
        'asian_handicap': -0.5,
        'ah_channel': 'mobile',
        'six_market_mobile': {
            'ou_line': 2.5,
            'asian_handicap': -0.5,
        },
        'fallback_500_ou': 2.94,
        'fallback_500_ah': -0.5,
    }
    # 研判槽只认接口。澳客、500、总进球都不能把大小球或亚盘补回来。
    ou_line, asian_handicap, _one, filled = app.apply_api_football_analysis_lines(
        2.5, -0.5, {}, {'total_goals': rec['total_goals']}, rec,
    )
    assert ou_line is None and asian_handicap is None
    assert filled == ['总进球']
    assert rec.get('ou_line') is None
    assert rec.get('asian_handicap') is None

    board = None
    for _ in range(3):
        board = app._print_settlement_v2_if_available(rec)
    out = capsys.readouterr().out
    _assert_no_spam(out)
    assert 'status=可用' not in out
    assert board['available'] is False
    assert board['block_reason'] == 'missing_inputs:ou_line/asian_handicap'

    ou_pack = ou.read_api_football_ou(rec, rec)
    ah_pack = ou.read_api_football_ah(rec, rec)
    assert ou_pack['missing_reason'] == '接口大小球未取到'
    assert ah_pack['missing_reason'] == '接口亚盘未取到'
    assert ou.judgement_ou_text(ou_pack) == '接口大小球未取到'
    assert ou.judgement_ah_text(ah_pack) == '接口亚盘未取到'


def test_api_football_quotes_still_form_settlement_without_other_sources(capsys) -> None:
    rec = {
        'correct_score_page_avg': {'1-0': 8.0},
        'ou_line': 9.9,
        'ou_channel': 'fallback_500',
        'asian_handicap': 1.5,
        'ah_channel': 'mobile',
    }
    ou_line, asian_handicap, _one, filled = app.apply_api_football_analysis_lines(
        9.9, 1.5, {},
        {
            'ou_line': 2.5, 'ou_over': 1.74, 'ou_under': 2.15,
            'asian_handicap': -1.25,
            'asian_handicap_odds': {'home': 1.95, 'away': 1.93},
        },
        rec,
    )
    assert ou_line == 2.5 and asian_handicap == -1.25
    assert '大小球' in filled and '亚盘' in filled
    board = app._print_settlement_v2_if_available(rec)
    out = capsys.readouterr().out
    _assert_no_spam(out)
    assert board['available'] is True
    assert board['ou_line'] == 2.5
    assert board['asian_handicap'] == -1.25
    assert 'status=可用' in out
    assert out.count('status=可用') == 1


def test_total_goals_do_not_fill_over_under() -> None:
    rec = {
        'correct_score_page_avg': {'1-0': 8.0},
        'api_football_market': {
            'total_goals': {'0球': 7.5, '1球': 4.1, '2球': 3.4},
        },
    }
    app.apply_api_football_analysis_lines(
        None, None, {},
        {'total_goals': {'0球': 7.5, '1球': 4.1, '2球': 3.4}},
        rec,
    )
    board = math_mod.apply_six_cs_settlement_v2_to_rec(rec)
    assert board['available'] is False
    assert 'ou_line' in board['block_reason']
    assert rec.get('ou_line') is None
    assert ou.read_api_football_ou(rec, rec)['label'] == '接口大小球未取到'
