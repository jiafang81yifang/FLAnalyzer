"""第 2 级匹配日志：「匹配到」与「写没写进映射表」分两行，不许自相矛盾。

实机日志里每场成对出现：

    🌍 [市场主源] 新建映射 okooo:1335616 → fixture=1570479（…）
    ℹ️ [市场主源] 联赛名未取到（占位符「竞彩赛事」），本条不写入映射表（未满足三重确认）

前一行说「新建了映射」，后一行说「不写入映射表」。实际是两件事：
时间 + 队名对上了（匹配到 fixture），但联赛那一重不成立，所以没落盘。
成功行只能说「匹配到」，落盘与否单独一行。

「不写入」的原因有两种，措辞必须分开：占位符「竞彩赛事」是**取数**问题
（页面没给联赛名），真名查不到才是**数据缺口**（请补 knowledge_base/league_map.json）。
混在一句「联赛未映射」里，读者会把取数问题读成表缺联赛。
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
fmap = importlib.import_module('fixture_id_map')

FAKE_KEY = 'a' * 31 + 'b'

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

#: 竞彩赛事的联赛名恒不在 league_map.json——实机 45 场全是这条路径。
REC_UNMAPPED_LEAGUE = dict(REC, league='竞彩赛事')
#: 真联赛名，但 `league_map.json` 里确实没有 → 数据缺口，措辞要请人补表。
REC_REAL_LEAGUE_NOT_IN_MAP = dict(REC, league='测试联赛')

FIXTURES = [{
    'fixture': {'id': 1557480, 'date': KICKOFF_UTC, 'timestamp': KICKOFF_EPOCH},
    'league': {'id': 39, 'name': 'Premier League', 'season': 2026},
    'teams': {'home': {'id': 45, 'name': 'Everton'}, 'away': {'id': 40, 'name': 'Liverpool'}},
}]

NO_MATCH_FIXTURES = [{
    'fixture': {'id': 900002, 'date': KICKOFF_UTC, 'timestamp': KICKOFF_EPOCH},
    'teams': {'home': {'name': 'Heidenheim'}, 'away': {'name': 'Nurnberg'}},
}]

MATCHED_LINE = '🌍 [市场主源] 匹配到 fixture okooo:1341682 → fixture=1557480'
WRITTEN_LINE = '💾 [市场主源] 已写入映射表 okooo:1341682 → fixture=1557480'
NOT_WRITTEN_LINE = (
    'ℹ️ [市场主源] 联赛名未取到（占位符「竞彩赛事」），本条不写入映射表'
    '（未满足三重确认：时间 + 队名 + 联赛）'
)
#: 联赛名是真名、但 `league_map.json` 里没有 —— 这是数据缺口，不是取数问题。
NOT_WRITTEN_REAL_NAME_LINE = (
    'ℹ️ [市场主源] 联赛「测试联赛」不在 league_map.json，本条不写入映射表'
    '（未满足三重确认：时间 + 队名 + 联赛）；请补充到 knowledge_base/league_map.json'
)


class _Resp:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


def _fetch(fixtures):
    def _inner(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp({'response': fixtures})
    return _inner


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.setattr(app, '_LEAGUE_UNMAPPED_LOGGED', set())
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    return tmp_path


def test_matched_but_league_placeholder_says_who_is_missing(env, capsys) -> None:
    """匹配成功 + 联赛是占位符：说「匹配到」，说「联赛名未取到」，不说「新建映射」。"""
    got = app.api_football_fixture_for_auto(REC_UNMAPPED_LEAGUE, {}, fetch=_fetch(FIXTURES))
    assert got == '1557480'
    assert not (env / 'fixture_id_map.json').exists()
    out = capsys.readouterr().out
    assert '新建映射' not in out, out
    assert MATCHED_LINE in out, out
    assert NOT_WRITTEN_LINE in out, out
    assert '已写入映射表' not in out, out
    # 占位符不是「表里缺这个联赛」，不许把读者指向 knowledge_base。
    assert '请补充' not in out, out


def test_matched_real_league_missing_from_map_asks_for_the_table(env, capsys) -> None:
    """匹配成功 + 真联赛名但表里没有：措辞点名联赛名，并请人补 knowledge_base。"""
    got = app.api_football_fixture_for_auto(REC_REAL_LEAGUE_NOT_IN_MAP, {}, fetch=_fetch(FIXTURES))
    assert got == '1557480'
    assert not (env / 'fixture_id_map.json').exists()
    out = capsys.readouterr().out
    assert NOT_WRITTEN_REAL_NAME_LINE in out, out
    assert '请补充到 knowledge_base/league_map.json' in out, out
    # 真名不缺，就不许说成「联赛名未取到」。
    assert '联赛名未取到' not in out, out
    assert '已写入映射表' not in out, out


def test_matched_and_league_mapped_says_matched_then_written(env, capsys) -> None:
    """匹配成功 + 联赛已映射：先「匹配到」，再「已写入」，不许出现「不写入」。"""
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_fetch(FIXTURES))
    assert got == '1557480'
    saved = json.loads((env / 'fixture_id_map.json').read_text(encoding='utf-8'))
    assert saved['fixtures']['okooo:1341682']['fixture_id'] == '1557480'
    out = capsys.readouterr().out
    assert MATCHED_LINE in out, out
    assert WRITTEN_LINE in out, out
    assert out.index(MATCHED_LINE) < out.index(WRITTEN_LINE), out
    assert '不写入' not in out, out
    assert '新建映射' not in out, out


def test_match_failure_claims_neither_match_nor_write(env, capsys) -> None:
    """匹配失败：既不说「匹配到 fixture」，也不说「已写入」。"""
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_fetch(NO_MATCH_FIXTURES))
    assert got == ''
    assert not (env / 'fixture_id_map.json').exists()
    out = capsys.readouterr().out
    assert '匹配到 fixture' not in out, out
    assert '已写入' not in out, out
    assert '新建映射' not in out, out


def test_failed_save_does_not_claim_written(env, monkeypatch, capsys) -> None:
    """落盘失败（save_map 返回 False）时不许打「已写入」。"""
    monkeypatch.setattr(fmap, 'save_map', lambda entries, path=None: False)
    got = app.api_football_fixture_for_auto(REC, {}, fetch=_fetch(FIXTURES))
    assert got == '1557480'
    out = capsys.readouterr().out
    assert MATCHED_LINE in out, out
    assert '已写入' not in out, out
