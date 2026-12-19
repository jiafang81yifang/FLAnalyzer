"""接口已连通却标「本场未用 API-Football」：队名、联赛、本轮身份要对上。

现场（2026-12-19 在售）：健康检查写已连通，部分场次仍无效。根因是对照表
缺竞彩写法（埃沃斯堡 / SBV精英 / 紐卡斯托 / 维拉 等），以及赛程行上的联赛名
没有接到记录上，占位符「竞彩赛事」挡住真名。对不上的场次仍不得取赔率。
"""
from __future__ import annotations

import importlib
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

af = importlib.import_module('api_football_fixtures')
app = importlib.import_module('app_v84_hermes')
fmap = importlib.import_module('fixture_id_map')

FAKE_KEY = 'a' * 32  # noqa: S105 - 形态合法的假密钥，不是凭据
NOW = datetime(2026, 12, 19, 12, 0)

@pytest.fixture(autouse=True)
def _isolate_learn_files(tmp_path, monkeypatch):
    src = ROOT / 'knowledge_base' / 'team_name_map.json'
    dest = tmp_path / 'team_name_map.json'
    dest.write_text(src.read_text(encoding='utf-8'), encoding='utf-8')
    monkeypatch.setattr(af, 'TEAM_MAP_FILE', dest)
    monkeypatch.setattr(af, '_CACHE', {})
    monkeypatch.setattr(af, 'candidates_path', lambda: tmp_path / 'shadow.json')
    return tmp_path


LIVE_ALIASES = (
    ('埃沃斯堡', 'SV Elversberg'),
    ('SBV精英', 'Excelsior'),
    ('纽卡斯托', 'Newcastle Jets'),
    ('紐卡斯托', 'Newcastle Jets'),
    ('维拉', 'Aston Villa'),
    ('谢菲联', 'Sheffield Utd'),
    ('长崎航海', 'V-varen Nagasaki'),
)


def _row(fixture_id, home, away, epoch, league_id=78):
    return {
        'fixture': {'id': fixture_id, 'timestamp': epoch, 'date': '2026-12-19T14:30:00+00:00'},
        'teams': {'home': {'name': home}, 'away': {'name': away}},
        'league': {'id': league_id, 'name': 'Bundesliga', 'season': 2026},
    }


@pytest.mark.parametrize(('cn', 'api_name'), LIVE_ALIASES)
def test_live_jingcai_spellings_resolve_to_snapshot_names(cn: str, api_name: str) -> None:
    keys = af.team_candidate_keys(cn)
    assert keys, cn
    table = af.load_team_name_map()
    english = []
    for key in keys:
        english.extend(table.get(key) or [])
    assert api_name in english, (cn, keys, english)


def test_traditional_newcastle_folds_before_lookup() -> None:
    assert af.plain_team_name('紐卡斯托') == '纽卡斯托'
    assert af.plain_team_name('维拉 未开售') == '维拉'
    assert af.team_candidate_keys('紐卡斯托') == ['纽卡斯托']


def test_sale_status_glued_to_alias_still_resolves() -> None:
    assert af.team_candidate_keys('埃沃斯堡 已开售') == ['埃沃斯堡']
    home, away = af._split_teams({
        'home_team': '[周六010] 埃沃斯堡',
        'away_team': '汉堡 未开售',
    })
    assert home == '埃沃斯堡'
    assert away == '汉堡'


def test_desktop_row_keeps_saiming_league() -> None:
    html = '''
    <div data-mid="1336440" data-ordercn="周六010" data-hname="埃沃" data-aname="汉堡" data-end="0">
      <a class="saiming aochao">德甲</a>
      <div class="shijian" title="比赛时间 2026-12-19 22:30">22:30</div>
      <div class="zhum">埃沃斯堡</div>
      <div class="zhum">汉堡</div>
    </div>
    '''
    mapped = app.fetch_okooo_jingcai_match_map(html=html)
    item = mapped['周六010']
    assert item['league'] == '德甲'
    assert item['hname'] == '埃沃斯堡'
    assert item['aname'] == '汉堡'
    assert item['kickoff_source'] == 'okooo_match_time'


def test_mobile_card_keeps_liansai_league() -> None:
    html = '''
    <div class="jsContentBar">12-19 周六</div>
    <div class="clearfix center listItem ctrl_eachmatch jsMatchItem" data-mid="1">
      <p class="xuhao">六014</p>
      <time class="timetxt">23:30</time>
      <a class="liansai" href="/saishi/1/">荷甲</a>
      <a href="/match/history.php?MatchID=1336500">析</a>
      <div matchid="1336500"></div>
      <em class="ctrl_homename">SBV精英</em>
      <span class="zVS">VS</span>
      <em class="ctrl_awayname">阿尔克马</em>
      <div class="ctrl_betway_wrap" betway="0">
        <div class="ctrl_betopt"><p class="ctrl_txt">胜</p><p class="ctrl_odds">1.80</p></div>
      </div>
    </div>
    '''
    rows = app.fetch_okooo_mobile_jingcai_board(html=html, now=NOW)
    assert rows[0]['league'] == '荷甲'
    assert rows[0]['home'] == 'SBV精英'


def test_attach_and_align_keep_board_league(monkeypatch: pytest.MonkeyPatch) -> None:
    board = [{
        'okooo_match_id': '1336440',
        'ordercn': '周六010',
        'hname': '埃沃斯堡',
        'aname': '汉堡',
        'home': '埃沃斯堡',
        'away': '汉堡',
        'league': '德甲',
        'sale_status': '已开售',
        'match_time': '2026-12-19 22:30',
        'time': '2026-12-19 22:30',
        'kickoff_time': '2026-12-19 22:30',
        'kickoff_source': 'okooo_match_time',
        'is_today': True,
        'sale_day': '12-19',
    }]
    desk = {
        '周六010': {
            'okooo_match_id': '1336440',
            'ordercn': '周六010',
            'hname': '埃沃斯堡',
            'aname': '汉堡',
            'league': '德甲',
            'match_time': '2026-12-19 22:30',
            'time': '2026-12-19 22:30',
            'kickoff_source': 'okooo_match_time',
            'data_end': '0',
        }
    }
    desk['1336440'] = desk['周六010']
    monkeypatch.setattr(app, 'fetch_okooo_mobile_jingcai_board', lambda *a, **k: board)
    monkeypatch.setattr(app, 'fetch_okooo_jingcai_match_map', lambda *a, **k: desk)
    built = app.attach_okooo_ids_to_matches([])
    assert built[0]['league'] == '德甲'
    aligned = app.align_matches(built)
    assert aligned[0]['league'] == '德甲'
    assert aligned[0]['home'] == '埃沃斯堡'


def test_placeholder_on_record_does_not_hide_board_league() -> None:
    rec = {'league': '竞彩赛事'}
    obj = {'league': '德甲'}
    assert app._api_football_league_spec(rec, obj) == (78, 2026, '德甲')
    rec_real = {'league': '荷甲'}
    obj_placeholder = {'league': '竞彩赛事'}
    assert app._api_football_league_spec(rec_real, obj_placeholder) == (88, 2026, '荷甲')


def test_current_board_identity_beats_stale_record(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    epoch = af.shanghai_to_utc_epoch('2026-12-19 22:30')
    seen = {}

    def _schedule(day, league_id=None, season=None, fetch=None):
        seen['day'] = day
        seen['league_id'] = league_id
        return {
            'available': True,
            'fixtures': [_row(1555001, 'SV Elversberg', 'Hamburger SV', epoch)],
            'reason': 'ok',
        }

    monkeypatch.setattr(app, 'api_football_daily_fixtures', _schedule)
    rec = {
        'okooo_match_id': '1336440',
        'home': '埃沃',
        'away': '汉堡',
        'match_time': '2026-12-18 22:30',
        'league': '竞彩赛事',
    }
    match_obj = {
        'okooo_match_id': '1336440',
        'home': '埃沃斯堡',
        'away': '汉堡',
        'match_time': '2026-12-19 22:30',
        'league': '德甲',
        'cn_name': '[周六010] 埃沃斯堡 vs 汉堡',
    }
    fixture = app.api_football_fixture_for(rec, match_obj)
    assert fixture == '1555001'
    assert seen['league_id'] == 78
    assert seen['day'] == '2026-12-19'


def test_matched_alias_requests_odds_even_when_healthcheck_used_is_zero(
    monkeypatch, tmp_path,
) -> None:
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
    epoch = af.shanghai_to_utc_epoch('2026-12-19 22:30')

    def _schedule(day, league_id=None, season=None, fetch=None):
        return {
            'available': True,
            'fixtures': [_row(1555001, 'SV Elversberg', 'Hamburger SV', epoch)],
            'reason': 'ok',
        }

    odds_calls: list[str] = []

    def _odds(fixture_id, fetch=None, timeout=15):
        odds_calls.append(str(fixture_id))
        return {
            'available': True,
            'scores': {'1-0': 6.5},
            'markets': {'correct_score': {'1-0': 6.5}},
            'reason': 'ok',
        }

    monkeypatch.setattr(app, 'api_football_daily_fixtures', _schedule)
    monkeypatch.setattr(app, 'fetch_api_football_odds', _odds)
    rec = {'okooo_match_id': '1336440', 'league': '竞彩赛事'}
    match_obj = {
        'okooo_match_id': '1336440',
        'home': '埃沃斯堡',
        'away': '汉堡',
        'match_time': '2026-12-19 22:30',
        'league': '德甲',
    }
    live = {'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500}
    fixture = app.api_football_fixture_for(rec, match_obj)
    assert fixture == '1555001'
    pack = app.fetch_api_football_odds(fixture)
    assert odds_calls == ['1555001']
    usage = app.assess_api_football_match_usage(
        enabled=True, live=live, fixture_id=fixture, pack=pack,
        scores=pack.get('scores'), boards=pack.get('markets'),
    )
    assert usage['used'] is True


def test_unmapped_name_still_does_not_fetch_odds(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    epoch = af.shanghai_to_utc_epoch('2026-12-19 22:30')

    def _schedule(day, league_id=None, season=None, fetch=None):
        return {
            'available': True,
            'fixtures': [
                _row(1, 'SV Elversberg', 'Hamburger SV', epoch),
                _row(2, 'Bayern Munich', 'Hamburger SV', epoch),
            ],
            'reason': 'ok',
        }

    odds_calls: list[str] = []

    def _odds(fixture_id, fetch=None, timeout=15):
        odds_calls.append(str(fixture_id))
        return {'available': True, 'scores': {'1-0': 6.5}, 'markets': {}, 'reason': 'ok'}

    monkeypatch.setattr(app, 'api_football_daily_fixtures', _schedule)
    monkeypatch.setattr(app, 'fetch_api_football_odds', _odds)
    rec = {'okooo_match_id': 'no-map'}
    match_obj = {
        'okooo_match_id': 'no-map',
        'home': '完全不存在的队',
        'away': '另一支不存在的队',
        'match_time': '2026-12-19 22:30',
        'league': '德甲',
    }
    fixture = app.api_football_fixture_for(rec, match_obj)
    assert fixture == ''
    assert odds_calls == []
    usage = app.assess_api_football_match_usage(
        enabled=True,
        live={'ok': True, 'reason_code': 'ok', 'used': 0, 'limit': 7500},
        fixture_id=fixture, pack={}, scores={}, boards={},
    )
    rec_out: dict = {}
    app.stamp_api_football_match_usage(rec_out, usage)
    assert usage['used'] is False
    assert rec_out['analysis_invalid'] is True
