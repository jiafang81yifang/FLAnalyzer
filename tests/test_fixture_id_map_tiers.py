"""三级匹配 + 映射表持久化的守卫（用户 2026-11-29 口径）。

用户原话：「澳客和API-FOOTBALL每场比赛都有ID号，在配时间，队名」——
用 ID 做主键，时间和队名只作建映射时的校验。

三级优先级：
  1. `models/fixture_id_map.json` 命中（零 API 请求）；
  2. 按 时间 + 队名 + 联赛 建映射（成功后立刻落盘）；
  3. 建不成 → 不匹配，绝不猜。

映射表写错一次就永久错，所以只写三重确认过的，且每次命中都轻量复核。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
af = importlib.import_module('api_football_fixtures')
fmap = importlib.import_module('fixture_id_map')

FAKE_KEY = 'a' * 31 + 'b'  # noqa: S105 - offline test fixture

#: 北京时间 20:00 = UTC 12:00（手抄常量，`test_kickoff_timezone_conversion_*` 已钉）。
KICKOFF_CN = '2026-11-29 20:00'
KICKOFF_UTC = '2026-11-29T12:00:00+00:00'
KICKOFF_EPOCH = 1795953600

REC = {
    'match': '埃弗顿 vs 利物浦',
    'home_team': '埃弗顿',
    'away_team': '利物浦',
    'time': KICKOFF_CN,
    'league': '英超',
    'okooo_match_id': '1341682',
}

FIXTURES = [{
    'fixture': {'id': 1557480, 'date': KICKOFF_UTC, 'timestamp': KICKOFF_EPOCH},
    'league': {'id': 39, 'name': 'Premier League', 'season': 2026},
    'teams': {'home': {'id': 45, 'name': 'Everton'}, 'away': {'id': 40, 'name': 'Liverpool'}},
}]

TEAM_MAP = {'埃弗顿': ['Everton'], '利物浦': ['Liverpool']}


class _Resp:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """干净的三级匹配环境：临时映射文件、空缓存、有效 key。"""
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    return tmp_path


def _counting_fetch(calls, fixtures=None):
    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        calls.append(dict(params or {}))
        return _Resp({'response': fixtures if fixtures is not None else FIXTURES})
    return _fetch


# --------------------------------------------------------------------------- #
# 1. 第 1 级命中：零 API 调用
# --------------------------------------------------------------------------- #
def test_map_hit_short_circuits_without_any_api_call(env, monkeypatch, capsys) -> None:
    """映射表命中时，mock 的 fetch 计数为 0。"""
    stored = {
        'okooo:1341682': {
            'fixture_id': '1557480',
            'verified_at': '2026-11-29T00:00:00Z',
            'evidence': 'time+team+league',
            'home': '埃弗顿',
            'away': '利物浦',
            'kickoff': KICKOFF_CN,
            'fixture_home': 'Everton',
            'fixture_away': 'Liverpool',
            'league': '英超',
        },
    }
    fmap.save_map(stored)
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch(calls))
    assert got == '1557480'
    assert calls == [], f'映射命中却打了 {len(calls)} 次接口'
    out = capsys.readouterr().out
    assert '🌍 [市场主源] 映射命中 okooo:1341682 → fixture=1557480（无需 API 调用）' in out


# --------------------------------------------------------------------------- #
# 2. 第 2 级：建映射并落盘
# --------------------------------------------------------------------------- #
def test_map_miss_builds_and_persists_the_mapping(env, capsys) -> None:
    """第 2 级成功后，映射文件里出现该条且带 evidence。"""
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch(calls))
    assert got == '1557480'
    assert calls, '第 2 级应当请求一次赛程'
    saved = json.loads((env / 'fixture_id_map.json').read_text(encoding='utf-8'))
    entry = saved['fixtures']['okooo:1341682']
    assert entry['fixture_id'] == '1557480'
    assert entry['home'] == '埃弗顿' and entry['away'] == '利物浦'
    assert entry['kickoff'] == KICKOFF_CN
    assert entry['fixture_home'] == 'Everton' and entry['fixture_away'] == 'Liverpool'
    assert entry['evidence'].startswith('time+team+league')
    assert entry['verified_at'].endswith('Z')
    out = capsys.readouterr().out
    assert '🌍 [市场主源] 匹配到 fixture okooo:1341682 → fixture=1557480' in out
    assert '💾 [市场主源] 已写入映射表 okooo:1341682 → fixture=1557480' in out


def test_second_lookup_uses_the_map_and_skips_the_network(env) -> None:
    """建映射之后再问一次：走第 1 级，不再请求赛程。"""
    app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch([]))
    app._API_FOOTBALL_FIXTURE_MATCH_CACHE.clear()
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch(calls))
    assert got == '1557480'
    assert calls == []


# --------------------------------------------------------------------------- #
# 3. 命中时轻量复核
# --------------------------------------------------------------------------- #
def test_persisted_mapping_is_revalidated_on_each_hit(env, capsys) -> None:
    """映射表里存的是错队名，记录里的队名与映射不符 → 不采用，退回重建。"""
    stored = {
        'okooo:1341682': {
            'fixture_id': '999999',
            'verified_at': '2026-11-29T00:00:00Z',
            'evidence': 'time+team+league',
            'home': '完全不同队',   # 与记录里的「埃弗顿」不符
            'away': '另一个队',
            'kickoff': KICKOFF_CN,
            'fixture_home': 'X', 'fixture_away': 'Y',
            'league': '英超',
        },
    }
    fmap.save_map(stored)
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch(calls))
    assert got == '1557480', '应当退回第 2 级重建，而不是采用错映射'
    assert calls, '复核不通过后必须重建'
    out = capsys.readouterr().out
    assert '复核不通过' in out and '队名不一致' in out


def test_mapping_with_a_different_kickoff_is_not_used(env) -> None:
    """映射表里的开球时间超出容差 → 不采用（改期后重建）。"""
    stored = {
        'okooo:1341682': {
            'fixture_id': '999999', 'verified_at': '2026-11-29T00:00:00Z',
            'evidence': 'time+team+league',
            'home': '埃弗顿', 'away': '利物浦',
            'kickoff': '2026-11-28 20:00',   # 差 24 小时
            'fixture_home': 'Everton', 'fixture_away': 'Liverpool', 'league': '英超',
        },
    }
    fmap.save_map(stored)
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch([]))
    assert got == '1557480'


# --------------------------------------------------------------------------- #
# 4. 损坏容错
# --------------------------------------------------------------------------- #
def test_corrupt_map_file_degrades_to_empty_not_crash(env, capsys) -> None:
    """文件写坏 → 当空表，不抛异常，照常走第 2 级。"""
    path = env / 'fixture_id_map.json'
    path.write_text('{ 这不是 JSON', encoding='utf-8')
    assert fmap.load_map() == {}
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch(calls))
    assert got == '1557480'
    out = capsys.readouterr().out
    assert '映射表损坏，按空表处理' in out
    # 写回后文件恢复成合法 JSON。
    assert json.loads(path.read_text(encoding='utf-8'))['fixtures']


def test_map_with_wrong_key_shape_is_ignored(env) -> None:
    """键不是 `okooo:<MatchID>` 的条目一律不认（历史误写的 `fid:` 键不生效）。"""
    path = env / 'fixture_id_map.json'
    path.write_text(json.dumps({
        'fixtures': {
            'fid:1337994': {'fixture_id': '1111111'},
            'okooo:1341682': {'fixture_id': '1557480'},
        },
    }), encoding='utf-8')
    loaded = fmap.load_map()
    assert set(loaded) == {'okooo:1341682'}


# --------------------------------------------------------------------------- #
# 5. 歧义从不写映射
# --------------------------------------------------------------------------- #
def test_ambiguous_time_never_writes_a_mapping(env) -> None:
    """同一时间多场且队名都对得上 → 歧义 → 不写映射表。"""
    fixtures = [
        FIXTURES[0],
        dict(FIXTURES[0], fixture={'id': 1557481, 'date': KICKOFF_UTC, 'timestamp': KICKOFF_EPOCH}),
    ]
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch([], fixtures))
    assert got == ''
    path = env / 'fixture_id_map.json'
    assert not path.exists(), '歧义时不许建映射'


def test_unmatched_team_never_writes_a_mapping(env) -> None:
    """队名不在对照表里 → 不匹配，也不写映射。"""
    fixtures = [{
        'fixture': {'id': 900002, 'date': KICKOFF_UTC, 'timestamp': KICKOFF_EPOCH},
        'teams': {'home': {'name': 'Heidenheim'}, 'away': {'name': 'Nurnberg'}},
    }]
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch([], fixtures))
    assert got == ''
    assert not (env / 'fixture_id_map.json').exists()


def test_unmapped_league_never_writes_a_mapping(env, capsys) -> None:
    """联赛映射不到 → 三重确认不成立 → 即使时间队名都对也不写映射表。"""
    rec = dict(REC, league='不存在的联赛')
    got = app.api_football_fixture_for_auto(rec, {}, fetch=_counting_fetch([]))
    # 匹配本身仍然成功（退化为全量），但不落盘。
    assert got == '1557480'
    assert not (env / 'fixture_id_map.json').exists()
    assert '本条不写入映射表' in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# 6. 记录级 ID 优先
# --------------------------------------------------------------------------- #
def test_record_level_api_fixture_id_beats_the_global_map(env) -> None:
    """记录级 `api_fixture_id` 优先于映射表。"""
    fmap.save_map({'okooo:1341682': {'fixture_id': '1557480', 'home': '埃弗顿',
                                     'away': '利物浦', 'kickoff': KICKOFF_CN}})
    rec = dict(REC, api_fixture_id='7777777')
    calls: list[dict] = []
    assert app.api_football_fixture_for(rec, {}) == '7777777'
    assert calls == []


def test_env_map_still_wins_over_the_auto_matcher(env, monkeypatch) -> None:
    """`API_FOOTBALL_FIXTURE_MAP` 手配映射仍然优先于自动匹配。"""
    monkeypatch.setenv('API_FOOTBALL_FIXTURE_MAP', json.dumps({'okooo:1341682': '8888888'}))
    assert app.api_football_fixture_for(REC, {}) == '8888888'


# --------------------------------------------------------------------------- #
# 7. 权威 ID
# --------------------------------------------------------------------------- #
def test_the_map_key_is_the_okooo_match_id_not_a_500_fid() -> None:
    """映射表的键只用 `okooo_match_id`。

    本仓的 `id` 字段是「澳客 MatchID → 500 fid → 赛号」三选一的兜底，拿它当键
    会让同一场比赛按数据源落到不同的行——所以 `fid` 绝不参与建键。
    """
    assert fmap.okooo_key({'okooo_match_id': '1341682', 'id': '1337994'}) == 'okooo:1341682'
    # 只有 fid 时不给键（宁缺不错）。
    assert fmap.okooo_key({'id': '1337994', 'fixture_id_500': '1337994'}) == ''


def test_map_entries_are_written_with_full_evidence(env) -> None:
    """每条映射都写全证据，事后能看出是哪次建的、依据是什么。"""
    app.api_football_fixture_for_auto(REC, {}, fetch=_counting_fetch([]))
    entry = fmap.load_map()['okooo:1341682']
    for field in ('fixture_id', 'verified_at', 'evidence', 'home', 'away',
                  'kickoff', 'fixture_home', 'fixture_away', 'league'):
        assert entry.get(field), field
