"""API-Football 槽位采集契约：覆盖、缓存、配额、空值和两张表。"""
from __future__ import annotations

import importlib
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('api_football_slot_pipeline')
tags = importlib.import_module('handicap_bucket_tags')
app = importlib.import_module('app_v84_hermes')

FAKE_KEY = 'feedface' + '0' * 8 + '1' * 8 + 'cafebabe'

LEAGUE_NO_ODDS = {
    'response': [{
        'league': {'id': 999, 'name': 'Youth Cup'},
        'seasons': [{
            'year': 2026,
            'coverage': {
                'fixtures': {'events': False, 'lineups': False, 'statistics_fixtures': False},
                'standings': False,
                'injuries': False,
                'predictions': False,
                'odds': False,
            },
        }],
    }],
}

MARKETS = {
    'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
    'asian_handicap': -0.25,
    'asian_handicap_odds': {'home': 2.01, 'away': 1.86},
    'ou_25_over': 1.39,
    'ou_35_under': 1.74,
    'total_goals': {'0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.33, '4球': 4.33, '5球': 6.0, '6球': 5.0},
    'correct_score': {'1-0': 8.5, '2-1': 7.2, '1-1': 7.8, '2-2': 9.4, '1-2': 10.0, '0-1': 11.0},
    'bookmaker': 'Pinnacle',
}


def _db(tmp_path: Path) -> sqlite3.Connection:
    return pipe.connect_slot_db(str(tmp_path / 'feature_store.db'))


def test_parse_odd_keeps_null_and_rejects_zero() -> None:
    assert pipe.parse_odd(None) is None
    assert pipe.parse_odd('') is None
    assert pipe.parse_odd(0) is None
    assert pipe.parse_odd(0.0) is None
    assert pipe.parse_odd(1.0) is None
    assert pipe.parse_odd('2.25') == 2.25


def test_parse_ft_score_does_not_default() -> None:
    assert pipe.parse_ft_score(None, 0) is None
    assert pipe.parse_ft_score(1, None) is None
    assert pipe.parse_ft_score('', '') is None
    assert pipe.parse_ft_score(2, 1) == '2-1'


def test_unsupported_coverage_skips_odds_without_retry(tmp_path, monkeypatch) -> None:
    coverage = pipe.parse_league_coverage(LEAGUE_NO_ODDS)
    assert coverage['odds'] is False
    skipped = pipe.skip_unsupported_market(coverage, 'cs')
    assert skipped is not None
    assert skipped['reason'] == 'source_not_collected'
    assert skipped['retry'] is False
    calls = {'n': 0}

    def _fetch(_fixture):
        calls['n'] += 1
        raise AssertionError('unsupported odds must not fetch')

    conn = _db(tmp_path)
    rows = pipe.collect_batch(
        [{'fixture_id': 'fx-1', 'coverage': coverage, 'kickoff': 1_800_000_000}],
        fetch_odds=_fetch,
        now=1_800_000_000 - 3600,
        conn=conn,
    )
    assert calls['n'] == 0
    assert rows[0]['skipped_unsupported'] is True
    assert rows[0]['label']['action_tier'] == 'hold_missing'
    stored = conn.execute('SELECT source_not_collected, fetch_err_code FROM raw_odds_snapshots').fetchone()
    assert stored['source_not_collected'] == 1


def test_snapshot_windows_and_meta_cache() -> None:
    kick = 1_800_000_000
    assert pipe.due_snapshot_window(kick, kick - 20 * 3600) == 'T-24h'
    assert pipe.due_snapshot_window(kick, kick - 5 * 3600) == 'T-6h'
    assert pipe.due_snapshot_window(kick, kick - 50 * 60) == 'T-1h'
    assert pipe.due_snapshot_window(kick, kick - 10 * 60) == 'T-15m'
    calls = {'n': 0}

    def _load():
        calls['n'] += 1
        return {'ok': True}

    pipe.reset_runtime_state()
    first = pipe.fetch_cached_meta('leagues', '39:2026', _load, now_ts=1000)
    second = pipe.fetch_cached_meta('leagues', '39:2026', _load, now_ts=1100)
    assert first == second == {'ok': True}
    assert calls['n'] == 1


def test_quota_headers_throttle() -> None:
    pipe.reset_runtime_state()
    pipe.note_rate_headers({
        'x-ratelimit-requests-remaining': '10',
        'x-ratelimit-requests-limit': '7500',
        'X-RateLimit-Remaining': '20',
    })
    assert pipe.should_throttle() == 'quota_reserved'
    pipe.reset_runtime_state()
    pipe.note_rate_headers({
        'x-ratelimit-requests-remaining': '4000',
        'X-RateLimit-Remaining': '1',
    })
    assert pipe.should_throttle() == 'minute_reserved'


def test_null_markets_do_not_become_zero_or_one_nil(tmp_path) -> None:
    row = pipe.snapshot_from_markets(
        fixture_id='fx-null',
        markets={
            'match_winner': {'Home': None, 'Draw': None, 'Away': None},
            'asian_handicap': None,
            'ou_25_over': None,
            'correct_score': {},
        },
    )
    assert row['handicap'] is None
    assert row['odds_1x2_json'] is None
    assert row['ou_25_over'] is None
    assert row['cs_json'] is None
    label = pipe.build_label_from_snapshot(row)
    assert label['action_tier'] == 'hold_missing'
    assert label['is_proxy_bucket'] is False
    conn = _db(tmp_path)
    snap_id = pipe.persist_raw_snapshot(row, conn)
    stored = conn.execute(
        'SELECT handicap, ou_25_over, odds_1x2_json FROM raw_odds_snapshots WHERE snapshot_id=?',
        (snap_id,),
    ).fetchone()
    assert stored['handicap'] is None
    assert stored['ou_25_over'] is None
    assert stored['odds_1x2_json'] is None


def test_missing_ah_writes_gap_without_proxy(tmp_path) -> None:
    markets = dict(MARKETS)
    markets['asian_handicap'] = None
    markets['asian_handicap_odds'] = {}
    row = pipe.snapshot_from_markets(fixture_id='fx-ah', markets=markets)
    label = pipe.build_label_from_snapshot(row)
    assert label['is_proxy_bucket'] is False
    assert '接口亚盘未取到' in (label.get('label_text_cn') or '')
    assert 'proxy_bucket' not in (label.get('tags') or [])
    source = (ROOT / 'api_football_slot_pipeline.py').read_text(encoding='utf-8')
    assert 'proxy_bucket' not in source or 'is_proxy_bucket' in source
    assert 'tags.append("proxy_bucket")' not in source


def test_odds_snapshot_feeds_build_full_label(tmp_path) -> None:
    conn = _db(tmp_path)
    ingested = pipe.ingest_odds_pack(
        fixture_id='fx-ok',
        pack={'available': True, 'bookmaker': 'Pinnacle', 'markets': MARKETS, 'reason': 'ok'},
        kickoff=1_800_000_000,
        now=1_800_000_000 - 20 * 60,
        conn=conn,
        aux={'injuries': [{'player': 'A'}], 'standings': {'home': 1}},
    )
    direct = tags.build_full_label(
        handicap=-0.25,
        fav_side_odds=(2.01, 1.86),
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.74,
        goal_odds={0: 15.0, 1: 8.5, 2: 4.6, 3: 4.33, 4: 4.33, 5: 6.0, 6: 5.0},
        cs_odds=MARKETS['correct_score'],
        has_7_plus_market=False,
    )
    assert ingested['label']['bucket'] == direct.bucket
    assert ingested['label']['snapshot_hash'] == pipe.odds_tags_hash(ingested['snapshot'])
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'raw_odds_snapshots' in tables
    assert 'match_feature_labels' in tables
    label_row = conn.execute(
        'SELECT is_proxy_bucket, bucket, actual_ft_score FROM match_feature_labels'
    ).fetchone()
    assert label_row['is_proxy_bucket'] == 0
    assert label_row['bucket'] == 'T1'
    assert pipe.backfill_actual_ft_score('fx-ok', 2, 1, conn) == '2-1'
    filled = conn.execute('SELECT actual_ft_score FROM match_feature_labels').fetchone()
    assert filled['actual_ft_score'] == '2-1'
    assert pipe.backfill_actual_ft_score('fx-ok', None, 1, conn) is None


def test_aux_and_jingcai_do_not_change_tags_hash(tmp_path) -> None:
    row = pipe.snapshot_from_markets(fixture_id='fx-aux', markets=MARKETS)
    before = pipe.odds_tags_hash(row)
    notes = pipe.aux_review_notes({'injuries': [1], 'events': [1], 'standings': {}, 'lineups': {}})
    assert '缺阵触发复核提示' in notes
    conn = _db(tmp_path)
    pipe.persist_jingcai_offshore_compare('fx-aux', {'1-0': 7.0}, {'1-0': 8.0}, conn)
    compare = conn.execute('SELECT jingcai_json FROM jingcai_offshore_compare').fetchone()
    assert compare is not None
    after = pipe.odds_tags_hash(row)
    assert before == after
    label = pipe.build_label_from_snapshot(row)
    assert label['bucket'] == 'T1'


def test_coverage_false_blocks_fetch_api_football_odds(monkeypatch) -> None:
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    pipe.reset_runtime_state()
    calls = {'n': 0}

    def _fetch(*args, **kwargs):
        calls['n'] += 1
        raise AssertionError('must not request odds')

    out = app.fetch_api_football_odds(
        'fx-skip',
        fetch=_fetch,
        coverage=pipe.parse_league_coverage(LEAGUE_NO_ODDS),
    )
    assert calls['n'] == 0
    assert out['available'] is False
    assert out['source_not_collected'] is True
    assert out['reason'] == 'source_not_collected'


def test_feature_store_creates_contract_tables(tmp_path, monkeypatch) -> None:
    db = tmp_path / 'feature_store.db'
    monkeypatch.setenv('FEATURE_DB_PATH', str(db))
    app.ensure_feature_store_table()
    with sqlite3.connect(db) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'raw_odds_snapshots' in names
    assert 'match_feature_labels' in names
    assert 'jingcai_offshore_compare' in names


def test_secret_not_in_pipeline_source() -> None:
    source = (ROOT / 'api_football_slot_pipeline.py').read_text(encoding='utf-8')
    assert 'API_FOOTBALL_KEY' not in source
    assert 'x-apisports-key' not in source
