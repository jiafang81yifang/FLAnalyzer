"""主表和别名都未命中时的队名自动学习。

不猜。时间窗、同联赛、唯一锁定、候补计数、无冲突，四道都过才写入正式表。
多候选、时间窗外、已有别名、冲突，都不进 `team_name_map.json`。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

af = importlib.import_module('api_football_fixtures')
app = importlib.import_module('app_v84_hermes')
fmap = importlib.import_module('fixture_id_map')
pipe = importlib.import_module('blade_deepseek_pipeline')

FAKE_KEY = 'a' * 32  # 形态合法的假密钥，不是凭据
KICKOFF = '2026-11-29 20:00'


def _epoch() -> int:
    value = af.shanghai_to_utc_epoch(KICKOFF)
    assert value is not None
    return value


def _row(fixture_id, home, away, *, epoch=None, league_id=218):
    return {
        'fixture': {'id': fixture_id, 'timestamp': _epoch() if epoch is None else epoch},
        'league': {'id': league_id, 'name': 'League', 'season': 2026},
        'teams': {'home': {'name': home}, 'away': {'name': away}},
    }


def _learn(rec, fixtures, tmp_path: Path, **kwargs):
    kwargs.setdefault('team_map_path', tmp_path / 'team_name_map.json')
    kwargs.setdefault('shadow_path', tmp_path / 'shadow.json')
    return af.learn_unmapped_fixture(rec, fixtures, **kwargs)


def _saved_teams(tmp_path: Path) -> dict:
    path = tmp_path / 'team_name_map.json'
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding='utf-8')).get('teams') or {}


def test_policy_file_matches_the_global_defaults() -> None:
    """全球门槛只有一份：文件和代码常量是同一组数。"""
    doc = json.loads((ROOT / 'knowledge_base' / 'team_learn_policy.json').read_text(encoding='utf-8'))
    loaded = af.load_team_learn_policy()
    assert loaded['kickoff_window_minutes'] == 15
    assert loaded['min_seen_to_promote'] == 2
    assert loaded['allow_single_high_conf'] is True
    assert doc['kickoff_window_minutes'] == af.GLOBAL_TEAM_LEARN['kickoff_window_minutes']
    assert doc['min_seen_to_promote'] == af.GLOBAL_TEAM_LEARN['min_seen_to_promote']
    assert doc['allow_single_high_conf'] is True
    assert 'okooo' in doc['lock_sources'] and 'betfair' in doc['lock_sources']


def test_unique_cross_lock_promotes_on_first_sight(tmp_path: Path) -> None:
    """窗口里只剩一场，且已知的客队对得上 → 高置信，立刻写入。"""
    out = _learn(
        {'match': '瓦腾斯 vs 利物浦', 'time': KICKOFF, 'league': '奥甲'},
        [_row(9001, 'WSG Wattens', 'Liverpool')],
        tmp_path,
        league_id=218,
    )
    assert out['promoted'] is True, out
    assert out['wrote'] is True
    assert out['high_conf'] is True
    assert out['fixture_id'] == '9001'
    assert out['blocked_picks'] is False
    assert out['match']['matched'] is True
    entry = _saved_teams(tmp_path)['瓦腾斯']
    assert entry == {'names': ['WSG Wattens'], 'source': 'auto'}
    raw = json.loads((tmp_path / 'team_name_map.json').read_text(encoding='utf-8'))
    assert raw['sources']['瓦腾斯'] == 'auto'
    assert raw['teams']['利物浦'] == ['Liverpool']
    assert af.load_team_name_map(tmp_path / 'team_name_map.json')['瓦腾斯'] == ['WSG Wattens']
    shadow = json.loads((tmp_path / 'shadow.json').read_text(encoding='utf-8'))
    assert shadow['teams']['瓦腾斯']['seen_count'] == 1
    assert FAKE_KEY not in (tmp_path / 'team_name_map.json').read_text(encoding='utf-8')


def test_multiple_candidates_do_not_write_the_official_map(tmp_path: Path) -> None:
    """同联赛两场都对得上已知一侧：不挑，不写正式库，候选进待确认。"""
    out = _learn(
        {'match': '瓦腾斯 vs 利物浦', 'time': KICKOFF, 'league': '奥甲'},
        [
            _row(1, 'WSG Wattens', 'Liverpool'),
            _row(2, 'SCR Altach', 'Liverpool'),
        ],
        tmp_path,
        league_id=218,
    )
    assert out['action'] == 'pending', out
    assert out['promoted'] is False
    assert out['wrote'] is False
    assert out['blocked_picks'] is True
    assert out['fixture_id'] == ''
    assert len(out['candidates']) == 2
    assert not (tmp_path / 'team_name_map.json').exists()
    shadow = json.loads((tmp_path / 'shadow.json').read_text(encoding='utf-8'))
    assert shadow['teams']['瓦腾斯']['seen_count'] == 1
    assert shadow['teams']['瓦腾斯']['proposals'] == {}
    assert shadow['pending'] and len(shadow['pending'][0]['candidates']) == 2
    log = af.format_learn_log(out)
    assert '不贴赔率' in log
    assert '不出首选、次选、方向、大小球' in log
    assert 'source=auto' not in log


def test_outside_window_is_discarded(tmp_path: Path) -> None:
    """差 16 分钟的场次不进候选，也不进正式库。"""
    far = _epoch() + 16 * 60
    out = _learn(
        {'match': '瓦腾斯 vs 利物浦', 'time': KICKOFF, 'league': '奥甲'},
        [_row(9, 'WSG Wattens', 'Liverpool', epoch=far)],
        tmp_path,
        league_id=218,
    )
    assert out['action'] == 'discarded', out
    assert out['reason'] == 'outside_window'
    assert out['candidates'] == []
    assert out['wrote'] is False
    assert out['blocked_picks'] is True
    assert out['discarded'][0]['fixture_id'] == '9'
    assert not (tmp_path / 'team_name_map.json').exists()
    shadow = json.loads((tmp_path / 'shadow.json').read_text(encoding='utf-8'))
    assert shadow['teams']['瓦腾斯']['proposals'] == {}
    assert '9' not in json.dumps(shadow['teams'], ensure_ascii=False)


def test_existing_alias_still_wins(tmp_path: Path) -> None:
    """不来梅已经是不莱梅的别名。即使窗口里有另一套英文名，也不改写。"""
    out = _learn(
        {'match': '不来梅 vs 门兴', 'time': KICKOFF},
        [_row(40, 'Not Bremen', 'Borussia Mönchengladbach', league_id=78)],
        tmp_path,
        league_id=78,
    )
    assert out['action'] == 'alias_first', out
    assert out['wrote'] is False
    assert out['promoted'] is False
    assert not (tmp_path / 'team_name_map.json').exists()
    assert not (tmp_path / 'shadow.json').exists()
    matched = af.match_fixture(
        {'match': '不来梅 vs 门兴', 'time': KICKOFF},
        [_row(40, 'Werder Bremen', 'Borussia Mönchengladbach', league_id=78)],
    )
    assert matched['matched'] is True, matched
    assert matched['resolved_teams']['不来梅'] == '不莱梅'
    assert matched['resolved_teams']['门兴'] == '门兴'


def test_single_high_confidence_without_conflict_writes(tmp_path: Path) -> None:
    """两侧都不在表里，但澳客给出的 fixture id 唯一落在窗口内：一次就写。"""
    out = _learn(
        {
            'match': '瓦腾斯 vs 阿尔特阿赫',
            'time': KICKOFF,
            'league': '奥甲',
            'okooo_fixture_id': '900110',
        },
        [_row(900110, 'WSG Wattens', 'SCR Altach')],
        tmp_path,
        league_id=218,
    )
    assert out['promoted'] is True, out
    assert out['high_conf'] is True
    assert out['wrote'] is True
    assert out['seen']['瓦腾斯'] == 1
    teams = _saved_teams(tmp_path)
    assert teams['瓦腾斯']['source'] == 'auto'
    assert teams['瓦腾斯']['names'] == ['WSG Wattens']
    assert teams['阿尔特阿赫'] == {'names': ['SCR Altach'], 'source': 'auto'}
    assert 'source=auto' in af.format_learn_log(out)


def test_conflict_does_not_write(tmp_path: Path) -> None:
    """高置信也不能把 Liverpool 再安到另一支中文队上。"""
    out = _learn(
        {
            'match': '红军 vs 曼城',
            'time': KICKOFF,
            'league': '英超',
            'okooo_fixture_id': '77',
        },
        [_row(77, 'Liverpool', 'Manchester City', league_id=39)],
        tmp_path,
        league_id=39,
    )
    assert out['action'] == 'conflict', out
    assert out['conflict'] is True
    assert out['wrote'] is False
    assert out['promoted'] is False
    assert out['blocked_picks'] is True
    assert '红军' not in _saved_teams(tmp_path)
    assert '不写入' in af.format_learn_log(out)


def test_second_unique_sight_promotes_when_not_high_conf(tmp_path: Path) -> None:
    """没有交叉印证时，窗口里唯一的一场要看到第二次才写。"""
    rec = {'match': '瓦腾斯 vs 阿尔特阿赫', 'time': KICKOFF, 'league': '奥甲'}
    fixtures = [_row(900110, 'WSG Wattens', 'SCR Altach')]
    first = _learn(rec, fixtures, tmp_path, league_id=218)
    assert first['action'] == 'shadow', first
    assert first['wrote'] is False
    assert first['promoted'] is False
    assert first['blocked_picks'] is True
    assert not (tmp_path / 'team_name_map.json').exists()
    second = _learn(rec, fixtures, tmp_path, league_id=218)
    assert second['promoted'] is True, second
    assert second['high_conf'] is False
    assert second['wrote'] is True
    assert second['seen']['瓦腾斯'] == 2
    assert _saved_teams(tmp_path)['瓦腾斯']['source'] == 'auto'


def test_same_league_narrows_before_the_lock(tmp_path: Path) -> None:
    """两场都在时间窗里、客队都是利物浦。只在已映射的联赛里锁定。"""
    rec = {'match': '瓦腾斯 vs 利物浦', 'time': KICKOFF, 'league': '奥甲'}
    fixtures = [
        _row(1, 'WSG Wattens', 'Liverpool', league_id=218),
        _row(2, 'SCR Altach', 'Liverpool', league_id=39),
    ]
    narrowed = _learn(rec, fixtures, tmp_path, league_id=218)
    assert narrowed['promoted'] is True, narrowed
    assert narrowed['fixture_id'] == '1'
    assert [row['fixture_id'] for row in narrowed['candidates']] == ['1']

    wide_dir = tmp_path / 'wide'
    wide_dir.mkdir()
    wide = af.learn_unmapped_fixture(
        rec, fixtures, league_id=None,
        team_map_path=wide_dir / 'team_name_map.json',
        shadow_path=wide_dir / 'shadow.json',
    )
    assert wide['action'] == 'pending', wide
    assert wide['wrote'] is False
    assert not (wide_dir / 'team_name_map.json').exists()


def test_okooo_and_betfair_must_agree(tmp_path: Path) -> None:
    """澳客和必发各锁一场：冲突，不写。"""
    out = _learn(
        {'match': '瓦腾斯 vs 阿尔特阿赫', 'time': KICKOFF},
        [
            _row(1, 'WSG Wattens', 'SCR Altach'),
            _row(2, 'Other FC', 'Other Town'),
        ],
        tmp_path,
        external_locks={'okooo': '1', 'betfair': '2'},
    )
    assert out['action'] == 'conflict', out
    assert out['wrote'] is False
    assert not (tmp_path / 'team_name_map.json').exists()


def test_shadow_disagreement_blocks_a_later_write(tmp_path: Path) -> None:
    """同一中文名先后对上两个英文名：第二次不写入。"""
    rec = {'match': '瓦腾斯 vs 阿尔特阿赫', 'time': KICKOFF, 'league': '奥甲'}
    first = _learn(rec, [_row(1, 'WSG Wattens', 'SCR Altach')], tmp_path, league_id=218)
    assert first['action'] == 'shadow', first
    assert first['wrote'] is False
    second = _learn(rec, [_row(2, 'Other Home', 'Other Town')], tmp_path, league_id=218)
    assert second['action'] == 'conflict', second
    assert second['wrote'] is False
    assert second['promoted'] is False
    assert not (tmp_path / 'team_name_map.json').exists()


def test_seed_keeps_an_auto_source_on_a_file_only_team(tmp_path: Path) -> None:
    """安装升级不能把自动条目的 source 洗掉，也不能把它从文件里删掉。"""
    kb = tmp_path / 'knowledge_base'
    kb.mkdir()
    doc = json.loads(json.dumps(af.EMBEDDED_TEAM_NAME_MAP))
    doc['teams']['瓦腾斯'] = {'names': ['WSG Wattens'], 'source': 'auto'}
    doc['sources'] = {'瓦腾斯': 'auto'}
    (kb / 'team_name_map.json').write_text(
        af.format_map_document(doc, 'teams'), encoding='utf-8',
    )
    (kb / 'league_map.json').write_text(
        af.format_map_document(af.EMBEDDED_LEAGUE_MAP, 'leagues'), encoding='utf-8',
    )
    af.seed_map_files(kb)
    saved = json.loads((kb / 'team_name_map.json').read_text(encoding='utf-8'))
    assert saved['teams']['瓦腾斯']['source'] == 'auto'
    assert saved['teams']['瓦腾斯']['names'] == ['WSG Wattens']
    assert saved['sources']['瓦腾斯'] == 'auto'
    assert af.load_team_name_map(kb / 'team_name_map.json')['瓦腾斯'] == ['WSG Wattens']


def _reset_app(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(af, 'TEAM_MAP_FILE', tmp_path / 'team_name_map.json')
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})


class _Resp:
    def __init__(self, fixtures):
        self.status_code = 200
        self._fixtures = fixtures

    def json(self):
        return {'response': self._fixtures}


def test_app_promotes_a_cross_lock_and_returns_the_fixture(monkeypatch, tmp_path, capsys) -> None:
    """装配入口：交叉锁定成功就返回 fixture，正式表带来源，日志里没有密钥。"""
    _reset_app(monkeypatch, tmp_path)
    fixtures = [_row(9001, 'WSG Wattens', 'Liverpool')]

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp(fixtures)

    got = app.api_football_fixture_for_auto(
        {
            'match': '瓦腾斯 vs 利物浦',
            'home_team': '瓦腾斯',
            'away_team': '利物浦',
            'time': KICKOFF,
            'league': '奥甲',
            'okooo_match_id': '555001',
        },
        {},
        fetch=_fetch,
    )
    assert got == '9001'
    entry = _saved_teams(tmp_path)['瓦腾斯']
    assert entry['source'] == 'auto'
    out = capsys.readouterr().out
    assert 'source=auto' in out
    assert FAKE_KEY not in out
    assert 'x-apisports-key' not in out
    text = (tmp_path / 'team_name_map.json').read_text(encoding='utf-8')
    assert FAKE_KEY not in text
    assert 'x-apisports-key' not in text


def test_app_ambiguous_stays_unmatched_and_has_no_picks(monkeypatch, tmp_path, capsys) -> None:
    """锁不住就整场熔断：不返回 fixture，不出首选、次选、方向、大小球。"""
    _reset_app(monkeypatch, tmp_path)
    fixtures = [
        _row(1, 'WSG Wattens', 'Liverpool'),
        _row(2, 'SCR Altach', 'Liverpool'),
    ]

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp(fixtures)

    got = app.api_football_fixture_for_auto(
        {
            'match': '瓦腾斯 vs 利物浦',
            'home_team': '瓦腾斯',
            'away_team': '利物浦',
            'time': KICKOFF,
            'league': '奥甲',
            'okooo_match_id': '555002',
        },
        {},
        fetch=_fetch,
    )
    assert got == ''
    assert '红军' not in _saved_teams(tmp_path)
    assert '瓦腾斯' not in _saved_teams(tmp_path)
    out = capsys.readouterr().out
    assert '不贴赔率' in out
    assert FAKE_KEY not in out
    usage = app.assess_api_football_match_usage(
        enabled=True,
        live={'ok': True, 'reason_code': 'ok'},
        fixture_id=got,
        pack={'available': False, 'reason': 'no_market_for_fixture', 'markets': {}},
        scores={},
        boards={},
    )
    assert usage['used'] is False
    block = pipe.invalid_analysis_judgement('未取到外部赛事接口数据：本场没有匹配到赛事')
    assert block['primary_score'] == ''
    assert block['secondary_score'] == ''
    assert block['direction'] == ''
    assert block['ou'] == ''


def test_app_alias_still_matches_ahead_of_learning(monkeypatch, tmp_path, capsys) -> None:
    """不来梅 / 门兴走原来的别名匹配，不打上 source=auto。"""
    _reset_app(monkeypatch, tmp_path)
    # 别名在内嵌表里。把正式表指到空路径，加载会回落到内嵌，不应写出自动条目。
    fixtures = [_row(40, 'Werder Bremen', 'Borussia Mönchengladbach', league_id=78)]

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp(fixtures)

    got = app.api_football_fixture_for_auto(
        {
            'match': '不来梅 vs 门兴',
            'home_team': '不来梅',
            'away_team': '门兴',
            'time': KICKOFF,
            'league': '德甲',
            'okooo_match_id': '555003',
        },
        {},
        fetch=_fetch,
    )
    out = capsys.readouterr().out
    assert got == '40', out
    assert 'source=auto' not in out
    assert not (tmp_path / 'team_name_map.json').exists()
