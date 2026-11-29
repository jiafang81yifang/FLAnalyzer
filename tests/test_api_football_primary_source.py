"""API-Football 主源切换 + fixture 自动匹配的守卫。

用户口径（2026-11-29 原话）：「我需要API-Football当成主数据源，当成澳客用」。
准确范围只有四项：**市均波胆 / 1x2 / 亚盘 / 大小球**。竞彩 31 项盘、六盘口水位
明细、必发盈亏、阵容伤停仍然走澳客/竞彩——API-Football 没有这些。

同时钉住两个真缺陷：
  * `api_football_fixture_for` 只有 `api_fixture_id` 与手配映射两条路，
    fixture id 永远为空 → API-Football 一行数据都进不来；
  * 抓取循环里那段 `if odds_res.get('response') ...` 是死代码（`odds_res` 从未
    被赋过真实响应），1x2/AH/OU 从未进入系统。

全部离线：所有 HTTP 出口用构造响应替代，不打真实网络。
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

# 形态合法的假 key（不是真凭据，只为让形态守卫放行）。
FAKE_KEY = 'a' * 31 + 'b'  # noqa: S105 - offline test fixture


class _Resp:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = dict(headers or {})

    def json(self):
        return self._payload


# --------------------------------------------------------------------------- #
# 构造的 API-Football 响应（格式照官方文档：`response[0].bookmakers[*].bets[*]`）
# --------------------------------------------------------------------------- #
def _odds_payload(bets, bookmaker='Pinnacle'):
    return {
        'get': 'odds',
        'parameters': {'fixture': '1200001'},
        'errors': [],
        'results': 1,
        'paging': {'current': 1, 'total': 1},
        'response': [{
            'fixture': {'id': 1200001, 'date': '2026-11-29T12:00:00+00:00'},
            'bookmakers': [{'id': 3, 'name': bookmaker, 'bets': bets}],
        }],
    }


def _fixture_row(fixture_id, date_utc, home, away, league='Premier League'):
    return {
        'fixture': {'id': fixture_id, 'date': date_utc, 'status': {'short': 'NS'}},
        'league': {'id': 39, 'name': league},
        'teams': {'home': {'id': 1, 'name': home}, 'away': {'id': 2, 'name': away}},
    }


#: 北京时间 20:00 开球 = UTC 12:00。
KICKOFF_CN = '2026-11-29 20:00:00'
KICKOFF_UTC = '2026-11-29T12:00:00+00:00'

#: 与 knowledge_base 别名表对得上的一对队名。
REC_UNAMBIGUOUS = {
    'match': '摩雷伦斯 vs 圣克拉拉',
    'time': KICKOFF_CN,
    'league': '葡超',
    'okooo_match_id': '1347776',
}
FIXTURES_UNAMBIGUOUS = [
    _fixture_row(900001, KICKOFF_UTC, 'Moreirense', 'Santa Clara'),
]


# =========================================================== 1. fixture 自动匹配
@pytest.fixture(autouse=True)
def _isolate_fixture_map(tmp_path, monkeypatch):
    """每个测试都用**临时**映射文件，绝不写仓库里的 `models/fixture_id_map.json`。

    映射表是持久化的：一个测试建的条目会让下一个测试走第 1 级、跳过接口，
    断言 fetch 计数的守卫就会莫名其妙地失败（实测过）。
    """
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    return tmp_path


#: 只在测试里用到的对照表（与仓库里的 team_name_map.json 独立，避免测试依赖文件内容）。
TEAM_MAP = {
    '摩雷伦斯': ['Moreirense'],
    '圣克拉拉': ['Santa Clara'],
    '埃弗顿': ['Everton'],
    '利物浦': ['Liverpool'],
    '富勒姆': ['Fulham'],
    '伯恩茅斯': ['Bournemouth'],
    '布莱顿': ['Brighton'],
    '纽卡斯尔': ['Newcastle United'],
}


def test_kickoff_timezone_conversion_is_shanghai_to_utc() -> None:
    """北京 23:00 → UTC 15:00，epoch 是手抄常量。

    这条是整条匹配链的地基：换算错一小时，时间窗口就永远命中不了。
    """
    assert af.shanghai_to_utc_epoch('2026-11-29 23:00') == 1795964400
    assert af.shanghai_to_utc_epoch('2026-11-29 23:00:00') == 1795964400
    assert af.utc_epoch_to_text(1795964400) == '2026-11-29T15:00Z'
    # 北京开球时间本身带 +08:00，不是 naive。
    parsed = af.parse_shanghai_datetime('2026-11-29 23:00')
    assert parsed.tzinfo is not None
    assert parsed.utcoffset().total_seconds() == 8 * 3600
    assert af.shanghai_to_utc_epoch('') is None
    assert af.shanghai_to_utc_epoch('不是时间') is None


def test_matching_requires_both_time_and_team() -> None:
    """时间对上但队名不在表里 → 不匹配。"""
    fixtures = [_fixture_row(900002, KICKOFF_UTC, 'Heidenheim', 'Nurnberg')]
    rec = {'match': '摩雷伦斯 vs 圣克拉拉', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is False
    assert result['fixture_id'] == ''
    # 时间窗口内确实有一场（时间过了），卡在队名。
    assert result['candidates'] == 1
    assert result['reason'] == 'team_mismatch'


def test_matching_requires_both_time_and_team_reverse() -> None:
    """队名在表里但时间差 30 分钟 → 不匹配。"""
    fixtures = [_fixture_row(900007, '2026-11-29T12:30:00+00:00', 'Moreirense', 'Santa Clara')]
    rec = {'match': '摩雷伦斯 vs 圣克拉拉', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is False
    assert result['reason'] == 'no_candidates'
    # 最近一场要能说出来（用户据此判断是时区问题还是日期问题）。
    assert 'Moreirense vs Santa Clara' in result['nearest']
    assert '+30 分钟' in result['nearest']


def test_same_time_multiple_candidates_use_team_to_disambiguate() -> None:
    """同一时间 3 场，队名唯一命中一场 → 匹配那一场。"""
    fixtures = [
        _fixture_row(900101, KICKOFF_UTC, 'Fulham', 'Bournemouth'),
        _fixture_row(900102, KICKOFF_UTC, 'Brighton', 'Newcastle United'),
        _fixture_row(900103, KICKOFF_UTC, 'Everton', 'Liverpool'),
    ]
    rec = {'match': '埃弗顿 vs 利物浦', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is True
    assert result['fixture_id'] == '900103'
    assert result['candidates'] == 3
    assert result['evidence'] == '埃弗顿/利物浦 ↔ Everton/Liverpool'


def test_same_time_ambiguous_without_team_evidence_refuses() -> None:
    """同一时间多场且队名都无法确认 → 不匹配（宁可缺数据）。"""
    fixtures = [
        _fixture_row(900201, KICKOFF_UTC, 'Everton', 'Liverpool'),
        # 构造：同一对球队在同一时刻出现两条（数据侧的重复渲染），不能挑一条。
        _fixture_row(900202, KICKOFF_UTC, 'Everton', 'Liverpool'),
    ]
    rec = {'match': '埃弗顿 vs 利物浦', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is False
    assert result['reason'] == 'ambiguous'
    assert result['candidates'] == 2


def test_matching_rejects_a_different_match_at_the_same_time() -> None:
    """时间相同但明显是另一场 → 不匹配（防错配，本条最重要）。

    实现若退化成「只按时间匹配」，这一条立刻变红。
    """
    fixtures = [
        _fixture_row(900005, KICKOFF_UTC, 'Benfica', 'Porto'),
        _fixture_row(900006, KICKOFF_UTC, 'Braga', 'Casa Pia'),
    ]
    rec = {'match': '摩雷伦斯 vs 圣克拉拉', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is False
    assert result['fixture_id'] == ''
    assert result['candidates'] == 2
    assert result['reason'] == 'team_mismatch'


def test_team_name_map_is_the_only_source_of_name_matching() -> None:
    """匹配只查 team_name_map；不做拼音/编辑距离相似度。

    构造一个「拼音很像、但表里没有」的队名：如果实现偷偷用相似度，它会匹配上。
    """
    fixtures = [_fixture_row(900301, KICKOFF_UTC, 'Moreirense', 'Santa Clara')]
    # 这个中文名拼音上接近 Moreirense，但**不在**表里。
    rec = {'match': '莫雷伦塞 vs 圣克拉拉', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert result['matched'] is False
    assert result['reason'] == 'team_not_in_map'
    assert result['unmapped_team'] == '莫雷伦塞'
    # 源码里不许出现相似度/拼音库的调用。
    source = (ROOT / 'api_football_fixtures.py').read_text(encoding='utf-8')
    for forbidden in ('difflib', 'pypinyin', 'SequenceMatcher', 'Levenshtein', 'jellyfish'):
        assert forbidden not in source, forbidden


def test_unmatched_team_is_reported_not_guessed() -> None:
    """日志点名缺哪个队名 + 「请补充」，逐字符比对。"""
    fixtures = [_fixture_row(900301, KICKOFF_UTC, 'Moreirense', 'Santa Clara')]
    rec = {'match': '莫雷伦塞 vs 圣克拉拉', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    assert af.format_match_log(result) == (
        'ℹ️ [市场主源] 未匹配：队名 莫雷伦塞 不在 team_name_map.json，请补充'
    )


def test_match_log_success_line_pins_every_field() -> None:
    """成功日志逐字符比对：fixture、队名、UTC 时刻、时间差、队名对照。"""
    fixtures = [_fixture_row(1557480, KICKOFF_UTC, 'Everton', 'Liverpool')]
    rec = {'match': '埃弗顿 vs 利物浦', 'time': KICKOFF_CN}
    result = af.match_fixture(rec, fixtures, team_map=TEAM_MAP)
    result['epoch'] = 1795953600
    assert af.format_match_log(result) == (
        '🌍 [市场主源] 匹配 fixture=1557480 Everton vs Liverpool '
        '@ 2026-11-29T12:00Z（时间差 0.0 分钟，队名 埃弗顿/利物浦 ↔ Everton/Liverpool）'
    )


def test_schedule_is_cached_per_date_and_league(monkeypatch) -> None:
    """赛程按 (date, league_id) 缓存：同一天同一联赛只拉一次。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    calls: list[tuple[str, Any]] = []

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        params = params or {}
        calls.append((str(params.get('date') or ''), params.get('league')))
        return _Resp(200, {'response': FIXTURES_UNAMBIGUOUS})

    app.api_football_daily_fixtures('2026-11-29', league_id=39, season=2026, fetch=_fetch)
    app.api_football_daily_fixtures('2026-11-29', league_id=39, season=2026, fetch=_fetch)
    assert calls == [('2026-11-29', 39)], calls
    # 另一个联赛是另一份缓存。
    app.api_football_daily_fixtures('2026-11-29', league_id=140, season=2026, fetch=_fetch)
    assert calls == [('2026-11-29', 39), ('2026-11-29', 140)], calls


def test_auto_lookup_passes_the_mapped_league_id(monkeypatch) -> None:
    """自动匹配会把联赛映射成 league_id 传给赛程接口。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    seen: list[dict] = []

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        seen.append(dict(params or {}))
        return _Resp(200, {'response': FIXTURES_UNAMBIGUOUS})

    rec = dict(REC_UNAMBIGUOUS, league='葡超')
    got = app.api_football_fixture_for_auto(rec, {}, fetch=_fetch)
    assert got == '900001'
    assert seen and seen[0].get('league') == 94, seen
    assert seen[0].get('date') == '2026-11-29'


def test_no_key_means_no_schedule_request(monkeypatch) -> None:
    """没有 key 时连赛程都不拉。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    calls: list[str] = []

    def _fetch(*args, **kwargs):  # pragma: no cover - 不该被调用
        calls.append('called')
        return _Resp(200, {'response': []})

    out = app.api_football_daily_fixtures('2026-11-29', league_id=39, fetch=_fetch)
    assert out['available'] is False
    assert out['reason'] == 'no_key'
    assert calls == []


def test_quota_reserve_stops_the_schedule_request(monkeypatch) -> None:
    """当日配额进保留区后，赛程也不再拉。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.setattr(app, 'API_FOOTBALL_QUOTA_RESERVE', 200)
    app.api_football_quota_note(used=7490, limit=7500)
    calls: list[str] = []

    def _fetch(*args, **kwargs):  # pragma: no cover
        calls.append('called')
        return _Resp(200, {'response': []})

    out = app.api_football_daily_fixtures('2026-11-29', league_id=39, fetch=_fetch)
    assert out['reason'] == 'quota_reserved'
    assert calls == []


def test_league_map_covers_the_leagues_the_log_shows() -> None:
    """日志里出现过的联赛写法都要能映射（否则会退化成全量比对）。"""
    table = af.load_league_map()
    for name in ('英超', '西甲', '德甲', '意甲', '法甲', '葡超', 'J2联赛', 'K联赛', '中超', '澳超'):
        assert name in table, name
        assert isinstance(table[name].get('id'), int)
    assert table['英超']['id'] == 39
    assert table['西甲']['id'] == 140


# =========================================================== 2. 统一市场解析
def test_one_parser_covers_all_four_markets() -> None:
    """波胆 / 1x2 / 亚盘 / 大小球由**同一份**解析给出。"""
    payload = _odds_payload([
        {'id': 1, 'name': 'Match Winner', 'values': [
            {'value': 'Home', 'odd': '2.10'},
            {'value': 'Draw', 'odd': '3.40'},
            {'value': 'Away', 'odd': '3.60'},
        ]},
        {'id': 2, 'name': 'Goals Over/Under', 'values': [
            {'value': 'Over 3.0', 'odd': '1.95'},
            {'value': 'Under 3.0', 'odd': '1.85'},
        ]},
        {'id': 3, 'name': 'Asian Handicap', 'values': [
            {'value': '-0.25', 'odd': '1.90'},
            {'value': '-0.25', 'odd': '1.90'},
        ]},
        {'id': 4, 'name': 'Exact Score', 'values': [
            {'value': '1:0', 'odd': '7.50'},
            {'value': '0:0', 'odd': '9.00'},
        ]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['correct_score'] == {'1-0': 7.5, '0-0': 9.0}
    assert markets['match_winner'] == {'Home': 2.1, 'Draw': 3.4, 'Away': 3.6}
    assert markets['asian_handicap'] == -0.25
    assert markets['asian_handicap_label'] == '-0.25'
    assert markets['ou_line'] == 3.0
    assert markets['ou_over'] == 1.95
    assert markets['ou_under'] == 1.85
    assert markets['bookmaker'] == 'Pinnacle'


def test_parser_never_invents_missing_markets() -> None:
    """只给了 1x2 时，其它三项是「没有」，不是 0。"""
    payload = _odds_payload([
        {'id': 1, 'name': 'Match Winner', 'values': [{'value': 'Home', 'odd': '2.10'}]},
    ])
    markets = app.parse_api_football_markets(payload)
    assert markets['match_winner'] == {'Home': 2.1}
    assert markets['correct_score'] == {}
    assert markets['asian_handicap'] is None
    assert markets['ou_line'] is None
    assert markets['ou_over'] is None


def test_fetch_returns_markets_and_keeps_scores_compatible(monkeypatch) -> None:
    """`fetch_api_football_odds` 同时给 `scores`（旧调用点）与 `markets`（新）。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    payload = _odds_payload([
        {'id': 1, 'name': 'Match Winner', 'values': [{'value': 'Home', 'odd': '2.10'}]},
    ])

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp(200, payload)

    out = app.fetch_api_football_odds('1200001', fetch=_fetch)
    assert out['available'] is True
    assert out['scores'] == {}
    assert out['markets']['match_winner'] == {'Home': 2.1}


def test_dead_odds_res_parsing_block_is_gone() -> None:
    """那段 `odds_res.get('response')` 死代码已删除（不许两份解析并存）。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert "if odds_res.get('response') and odds_res['response'][0].get('bookmakers'):" not in source
    # 解析只剩一份实现。
    assert source.count('def parse_api_football_markets(') == 1
    assert source.count('def parse_api_football_correct_score(') == 1
    # 波胆解析是统一解析的薄封装，不再自己再走一遍 bets。
    body = source.split('def parse_api_football_correct_score(', 1)[1].split('\ndef ', 1)[0]
    assert 'parse_api_football_markets(' in body


# =========================================================== 3. 主源优先级
def test_api_football_is_the_primary_market_source() -> None:
    """两边都给同一项时，用 API-Football 的值，出处是 api_football。"""
    merged, provenance, fallback_filled = app.api_football_merge_market_primary(
        {'1-0': 6.60, '2-1': 9.50},
        {'1-0': 6.20, '2-1': 9.10},
    )
    assert merged == {'1-0': 6.6, '2-1': 9.5}
    assert provenance == {'1-0': 'api_football', '2-1': 'api_football'}
    assert fallback_filled == []


def test_okooo_fills_only_the_items_api_football_missed() -> None:
    """API-Football 缺的项用澳客值，出处 desktop_cs。"""
    merged, provenance, fallback_filled = app.api_football_merge_market_primary(
        {'1-0': 6.60},
        {'1-0': 6.20, '0-0': 8.40, '5-0': 51.0},
        fallback_provenance={'0-0': 'desktop_cs', '5-0': 'jc_official'},
    )
    assert merged == {'1-0': 6.6, '0-0': 8.4, '5-0': 51.0}
    assert provenance['1-0'] == 'api_football'
    assert provenance['0-0'] == 'desktop_cs'
    # 顺序是 31 项的官方顺序（5-0 在第 10 位，0-0 在第 13 位）。
    assert fallback_filled == ['5-0', '0-0']


def test_jc_official_provenance_survives_the_priority_swap() -> None:
    """原本 jc_official 的项，两边都没给时仍标 jc_official。

    这条最容易在换主源时被改坏：澳客那张 31 键表里本来就 9 项是竞彩官方补的，
    换主源不许把它们改标成澳比。
    """
    merged, provenance, fallback_filled = app.api_football_merge_market_primary(
        {'1-0': 6.60},
        {'5-0': 51.0, '5-1': 61.0, '5-2': 81.0, '胜其它': 21.0},
        fallback_provenance={
            '5-0': 'jc_official', '5-1': 'jc_official', '5-2': 'jc_official',
            '胜其它': 'jc_official',
        },
    )
    for option in ('5-0', '5-1', '5-2', '胜其它'):
        assert provenance[option] == 'jc_official', (option, provenance)
    assert provenance['1-0'] == 'api_football'
    assert sorted(fallback_filled) == ['5-0', '5-1', '5-2', '胜其它']


def test_items_missing_from_both_sources_stay_missing() -> None:
    """两边都没有的项不出现在结果里：不补 0、不估价。"""
    merged, provenance, _ = app.api_football_merge_market_primary(
        {'1-0': 6.60},
        {'0-0': 8.40},
    )
    assert set(merged) == {'1-0', '0-0'}
    assert '2-1' not in merged and '2-1' not in provenance
    assert all(value > 1.0 for value in merged.values())


def test_primary_merge_never_mutates_its_inputs() -> None:
    """合并不改入参（调用点还要用澳客原值做别的对照）。"""
    primary = {'1-0': 6.60}
    fallback = {'1-0': 6.20, '0-0': 8.40}
    app.api_football_merge_market_primary(primary, fallback)
    assert primary == {'1-0': 6.60}
    assert fallback == {'1-0': 6.20, '0-0': 8.40}


def test_six_market_and_jingcai_paths_are_untouched_by_the_swap() -> None:
    """六盘口 / 竞彩 31 盘的抓取路径不因为换主源而改变。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    # 六盘口仍走澳客手机。
    assert 'scrape_okooo_mobile_six_markets' in source
    assert 'scrape_okooo_detail(' in source
    # 竞彩 31 盘仍是竞彩官方 / merge_cs31，不被 API-Football 顶掉。
    assert 'merge_cs31(' in source
    assert 'jc_score_odds' in source
    # 阵容仍走澳客。
    assert 'scrape_okooo_mobile_lineup' in source
    # 主源合并只处理市场波胆字典，不碰上面三条路径的函数调用。
    merge_call = source.split('api_football_merge_market_primary(', 1)[1].split(')', 1)[0]
    for untouched in ('merge_cs31', 'scrape_okooo_detail', 'scrape_okooo_mobile_lineup'):
        assert untouched not in merge_call


def test_primary_source_is_recorded_on_the_match() -> None:
    """记录里能区分主源与补充源：`market_primary_source`。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert "rec['market_primary_source'] = 'api_football'" in source
    # 主源生效/不可用各有一行可 grep 的日志。
    assert '🌍 [市场主源] API-Football 波胆' in source
    assert 'ℹ️ [市场主源] API-Football 不可用' in source
