"""每场分析必须用上 API-Football 的数据，报表要写明用没用。

未使用时报告写「本场未用 API-Football，分析无效」，并且不得把首选、次选、
方向、大小球当成有效结论发出。已使用时写「本场已用 API-Football」。

全部离线。密钥只用形态合法的假值，断言里不许出现真凭据。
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
pipe = importlib.import_module('blade_deepseek_pipeline')
guard = importlib.import_module('tests.tg_text_guard')

FAKE_KEY = 'a' * 32  # noqa: S105 - 形态合法的假密钥，不是凭据


def _usage(*, enabled, live_ok=True, fixture='900001', available=True, scores=None, error=''):
    return app.assess_api_football_match_usage(
        enabled=enabled,
        live={'ok': live_ok, 'reason_code': 'ok' if live_ok else 'network'},
        fixture_id=fixture,
        pack={'available': available, 'reason': '' if available else 'no_market_for_fixture',
              'markets': {'correct_score': scores or {}}},
        scores=scores or {},
        boards={'correct_score': scores or {}},
        error=error,
    )


def test_missing_key_is_not_used() -> None:
    verdict = _usage(enabled=False)
    assert verdict['used'] is False
    assert verdict['reason'] == '未配置密钥'
    assert FAKE_KEY not in str(verdict)


def test_fetched_odds_count_as_used() -> None:
    verdict = _usage(enabled=True, scores={'1-0': 6.5})
    assert verdict['used'] is True
    assert verdict['reason'] == ''
    assert verdict['fixture_id'] == '900001'


def test_no_fixture_and_empty_odds_are_not_used() -> None:
    assert _usage(enabled=True, fixture='' )['reason'] == '本场没有匹配到赛事'
    assert _usage(enabled=True, available=False, scores={})['reason'] == '本场没有取到赔率'
    assert _usage(enabled=True, live_ok=False)['reason'] == '网络失败'
    assert _usage(enabled=True, error='RuntimeError')['reason'] == '取数异常'


def test_stamp_marks_the_record_invalid_without_writing_a_key() -> None:
    rec: dict = {}
    app.stamp_api_football_match_usage(rec, _usage(enabled=False))
    assert rec['analysis_invalid'] is True
    assert rec['analysis_invalid_reason'].startswith('未取到外部赛事接口数据')
    assert '未配置密钥' in rec['analysis_invalid_reason']
    assert FAKE_KEY not in str(rec)


def test_report_line_says_used_or_invalid() -> None:
    assert pipe.api_football_match_usage_tg_line(
        {'api_football_usage': {'used': True}}
    ) == '本场已用 API-Football'
    unused = pipe.api_football_match_usage_tg_line(
        {'api_football_usage': {'used': False, 'reason': '未配置密钥'},
         'analysis_invalid': True,
         'analysis_invalid_reason': '未取到外部赛事接口数据：未配置密钥'}
    )
    assert unused == '本场未用 API-Football，分析无效'
    assert pipe.api_football_match_usage_tg_line({}) == ''


def test_invalid_judgement_has_no_score_conclusion() -> None:
    block = pipe.invalid_analysis_judgement('未取到外部赛事接口数据：未配置密钥')
    text = '\n'.join(pipe.format_final_judgement_section(block))
    assert '本场分析无效' in text
    assert '不出首选' in text
    assert block['primary_score'] == ''
    assert block['secondary_score'] == ''
    assert block['direction'] == ''
    assert block['ou'] == ''
    assert block['available'] is False
    for banned in ('1-0', '2-1', '首选比分:', '主推方向: 胜', '大小球: 大'):
        assert banned not in text, text


def test_tg_section_shows_the_usage_line_and_drops_the_pick() -> None:
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload={
            'api_football_usage': {'used': False, 'reason': '本场没有取到赔率'},
            'analysis_invalid': True,
            'analysis_invalid_reason': '未取到外部赛事接口数据：本场没有取到赔率',
            'api_football_status': {'ok': True, 'reason_code': 'ok', 'used': 1, 'limit': 100},
        },
        final_judgement={
            'available': True,
            'primary_score': '2-1',
            'secondary_score': '1-0',
            'direction': '胜',
            'ou': '大',
        },
        deepseek_section_lines=['🧠【数据分析研判报告】', '  首选比分 2-1'],
    )
    text = '\n'.join(sections)
    rows = [ln.strip('\x0c') for ln in text.splitlines() if ln.strip('\x0c').strip()]
    assert rows[0].startswith('[周五002]')
    assert rows[1] == '本场未用 API-Football，分析无效'
    assert '2-1' not in text
    assert '不出首选' in text or '不出结论' in text or '分析无效' in text
    guard.assert_no_english(text, extra_names=('海登海姆', '纽伦堡'))


def test_used_line_keeps_the_judgement_pick() -> None:
    block = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '0-0'},
        2.5,
    )
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload={'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''}},
        final_judgement=block,
    )
    text = '\n'.join(sections)
    assert '本场已用 API-Football' in text
    assert '本场未用 API-Football' not in text
    assert '赛果：' in text
    usage_rows = [ln.strip() for ln in text.splitlines() if ln.strip() == '本场已用 API-Football']
    assert usage_rows == ['本场已用 API-Football']


def _schedule_row(fixture_id, home, away, epoch):
    return {
        'fixture': {'id': fixture_id, 'timestamp': epoch},
        'teams': {'home': {'name': home}, 'away': {'name': away}},
        'league': {'id': 188, 'name': 'A-League', 'season': 2026},
    }


def test_healthcheck_zero_does_not_block_a_matched_fixture(monkeypatch, tmp_path) -> None:
    """已连通（今日 0/7500）只是 /status 的快照。本场能对上时必须取该场赔率。

    实盘报告同时出现「本场未用 API-Football，分析无效」和
    「外部赛事接口：已连通（今日 0/7500）」：健康检查过了，抬头只有
    `[周五002] 队名 vs 队名`，开球时间在 `fixture_date`。对不上就不打 /odds，
    于是被判无效。能对上时报告必须写「本场已用 API-Football」，结论保留。
    """
    fmap = importlib.import_module('fixture_id_map')
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    app.api_football_quota_note(used=0, limit=7500)
    assert app._api_football_quota_exhausted() is False

    epoch = app.api_football_fixtures.shanghai_to_utc_epoch('2026-12-05 20:00')
    assert epoch is not None
    schedule_calls: list[tuple] = []

    def _schedule(day, league_id=None, season=None, fetch=None):
        schedule_calls.append((day, league_id))
        return {
            'available': True,
            'fixtures': [_schedule_row(1593713, 'Sydney', 'Melbourne Victory', epoch)],
            'reason': 'ok',
        }

    odds_calls: list[str] = []

    def _odds(fixture_id, fetch=None, timeout=15):
        odds_calls.append(str(fixture_id))
        app.api_football_quota_note(used=2, limit=7500)
        return {
            'available': True,
            'scores': {'1-0': 6.5, '0-0': 8.0},
            'markets': {
                'correct_score': {'1-0': 6.5, '0-0': 8.0},
                'match_winner': {'Home': 1.9, 'Draw': 3.4, 'Away': 4.1},
            },
            'reason': 'ok',
        }

    monkeypatch.setattr(app, 'api_football_daily_fixtures', _schedule)
    monkeypatch.setattr(app, 'fetch_api_football_odds', _odds)

    # 历史记录上的空字符串不能把本场对象的队名和开球时间盖掉。
    rec = {
        'id': '1347776',
        'home': '',
        'away': '',
        'match_time': '',
        'api_football_status': app.api_football_status_payload({
            'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500, 'checked_at': 1.0,
        }),
    }
    match_obj = {
        'id': '1347776',
        'cn_name': '[周五002] 悉尼FC vs 墨尔本胜利',
        'okooo_match_id': '1347776',
        'league': '竞彩赛事',
        'fixture_date': '2026-12-05T20:00:00',
    }
    live = {'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500}
    offline = bool(app.API_FOOTBALL_ENABLED and not live.get('ok'))
    assert offline is False
    fixture = app.api_football_fixture_for(rec, match_obj)
    assert fixture == '1593713', (fixture, schedule_calls)
    assert schedule_calls, '能对上的场次必须去拉赛程，不能停在健康检查'
    pack = app.fetch_api_football_odds(fixture)
    assert odds_calls == ['1593713']
    usage = app.assess_api_football_match_usage(
        enabled=True, live=live, fixture_id=fixture, pack=pack,
        scores=pack.get('scores'), boards=pack.get('markets'),
    )
    app.stamp_api_football_match_usage(rec, usage)
    app._api_football_sync_status_quota(rec)
    assert usage['used'] is True
    assert rec['analysis_invalid'] is False
    assert rec['api_football_status']['used'] == 2
    assert pipe.api_football_match_usage_tg_line(rec) == '本场已用 API-Football'
    status_line = pipe.DeepSeekAnalyzer.api_football_status_tg_line(rec)
    assert status_line == '外部赛事接口：已连通（今日 2/7500）'
    block = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '0-0'}, 2.5,
    )
    assert block['primary_score'] == '1-0'
    lines = '\n'.join(pipe.format_final_judgement_lines(block))
    assert '接口胜平负未取到' in lines
    assert '1-0' not in lines


def test_connected_but_unmatched_stays_unused(monkeypatch, tmp_path) -> None:
    """接口通着、但这场对不上赛程：仍然写未用，不出结论。"""
    fmap = importlib.import_module('fixture_id_map')
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    epoch = app.api_football_fixtures.shanghai_to_utc_epoch('2026-12-05 20:00')

    def _schedule(day, league_id=None, season=None, fetch=None):
        return {
            'available': True,
            'fixtures': [_schedule_row(1, 'Sydney', 'Melbourne Victory', epoch)],
            'reason': 'ok',
        }

    odds_calls: list[str] = []

    def _odds(fixture_id, fetch=None, timeout=15):
        odds_calls.append(str(fixture_id))
        return {'available': True, 'scores': {'1-0': 6.5}, 'markets': {}, 'reason': 'ok'}

    monkeypatch.setattr(app, 'api_football_daily_fixtures', _schedule)
    monkeypatch.setattr(app, 'fetch_api_football_odds', _odds)
    rec = {'okooo_match_id': 'no-such-match', 'home': '', 'away': ''}
    match_obj = {
        'cn_name': '[周五009] 海登海姆 vs 纽伦堡',
        'fixture_date': '2026-12-05T20:00:00',
        'league': '竞彩赛事',
        'okooo_match_id': 'no-such-match',
    }
    fixture = app.api_football_fixture_for(rec, match_obj)
    assert fixture == ''
    assert odds_calls == []
    live = {'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500}
    usage = app.assess_api_football_match_usage(
        enabled=True, live=live, fixture_id=fixture, pack={}, scores={}, boards={},
    )
    app.stamp_api_football_match_usage(rec, usage)
    rec['api_football_status'] = app.api_football_status_payload({
        'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500, 'checked_at': 1.0,
    })
    assert usage['used'] is False
    assert rec['analysis_invalid'] is True
    assert pipe.api_football_match_usage_tg_line(rec) == '本场未用 API-Football，分析无效'
    block = pipe.invalid_analysis_judgement(rec['analysis_invalid_reason'])
    assert block['primary_score'] == ''
    assert block['direction'] == ''


def test_daily_remaining_header_updates_the_zero_snapshot() -> None:
    """日限额头给的是 remaining，不是 used。0 不能被每分钟的小数字冒充。"""
    app._API_FOOTBALL_QUOTA_STATE.clear()

    class _Resp:
        headers = {
            'x-ratelimit-requests-limit': '7500',
            'x-ratelimit-requests-remaining': '7498',
            'X-RateLimit-Limit': '300',
            'X-RateLimit-Remaining': '299',
        }

    app._api_football_note_quota_from_headers(_Resp())
    assert app._API_FOOTBALL_QUOTA_STATE.get('used') == 2
    assert app._API_FOOTBALL_QUOTA_STATE.get('limit') == 7500
    assert app._api_football_quota_exhausted() is False


def test_usage_reasons_stay_chinese() -> None:
    for code in (
        'missing_key', 'bad_key_shape', 'network', 'unauthorized', 'quota_exhausted',
        'quota_reserved', 'body_errors', 'http_error', 'probe_error', 'no_fixture',
        'no_odds', 'empty', 'fetch_error', 'error:RuntimeError', 'http_503',
    ):
        text = app.api_football_usage_reason_cn(code)
        assert not pipe.has_english_prose(text), text
        guard.assert_no_english(text)
