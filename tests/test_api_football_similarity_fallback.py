"""A. 相似度兜底：对照表缺失时「API-Football 仍然必须用得上」。

缺陷现场（用户实测 2026-11-29）：31 张表 100% 澳比、API-Football 零请求——
`knowledge_base/team_name_map.json` 没随安装包分发，`load_team_name_map()` 返回
`{}`，于是 `match_fixture` 必然 `team_not_in_map`，整条市场链路一档都进不来。

修法不是「放宽队名匹配」，而是在**时间 + 联赛 + 主客方向三条硬条件都过**之后
再加一级：按比赛日期拉一次当天赛程，用可复核的拉丁证据（英文缩写 + 意译词根）
判相似度。这里钉住四件事：

  1. 音译对（`埃弗顿`/`Everton`）**不给分**——它们只能靠对照表，靠猜就是错配；
  2. 意译对（`莱斯特城`/`Leicester City`）给分并命中；
  3. 命中时给出**可直接粘贴**的 `team_name_map.json` 条目；
  4. 相似度命中**不写**映射表（写错一次就永久错）。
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

#: 北京时间 20:00 = UTC 12:00（与既有守卫同一组手抄常量）。
KICKOFF_CN = '2026-11-29 20:00'
KICKOFF_UTC = '2026-11-29T12:00:00+00:00'
KICKOFF_EPOCH = 1795953600


class _Resp:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload

    def json(self):
        return self._payload


def _row(fixture_id, home, away, *, epoch=KICKOFF_EPOCH, league='Premier League'):
    return {
        'fixture': {'id': fixture_id, 'date': KICKOFF_UTC, 'timestamp': epoch},
        'league': {'id': 39, 'name': league, 'season': 2026},
        'teams': {'home': {'id': 1, 'name': home}, 'away': {'id': 2, 'name': away}},
    }


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    return tmp_path


@pytest.fixture()
def no_team_map(env, monkeypatch):
    """复刻线上真实现场：`team_name_map.json` 没随安装包分发 → 空表。

    这是缺陷的**成因**，所以守卫必须在这个成因下跑，而不是靠挑一对仓库里恰好
    没收录的队名。`league_map.json` 仍然有（它确实能映射到联赛 id，按联赛过滤
    取赛程这条路是通的）。
    """
    monkeypatch.setattr(af, 'load_team_name_map', lambda *a, **k: {})
    monkeypatch.setattr(
        af, 'load_league_map',
        lambda *a, **k: {'英超': {'id': 39, 'season': 2026}},
    )
    return env


def _fetch(fixtures, calls=None):
    def _f(url, headers=None, timeout=None, params=None, **kwargs):
        if calls is not None:
            calls.append(dict(params or {}))
        return _Resp({'response': fixtures})
    return _f


# --------------------------------------------------------------------------- #
# 1. 相似度只认可复核的拉丁证据
# --------------------------------------------------------------------------- #
def test_transliterated_names_score_zero_instead_of_guessing() -> None:
    """音译对给 0 分：`埃弗顿`/`Everton` 与 `摩雷伦斯`/`Moreirense` 都不许靠字符猜。"""
    assert af.team_name_similarity('埃弗顿', 'Everton') == 0.0
    assert af.team_name_similarity('摩雷伦斯', 'Moreirense') == 0.0
    assert af.team_name_similarity('热刺', 'Tottenham') == 0.0


def test_similar_transliteration_must_not_match_either() -> None:
    """发音接近但写法不同的中文名照样 0 分——这一条防「拼音通道」被偷偷加回来。"""
    assert af.team_name_similarity('莫雷伦塞', 'Moreirense') == 0.0


def test_translated_morpheme_names_score_high() -> None:
    """意译对给高分：`城`→`city`、`联`→`united`、`水晶宫`→Crystal Palace。"""
    assert af.team_name_similarity('莱斯特城', 'Leicester City') >= af.SIMILARITY_THRESHOLD
    assert af.team_name_similarity('纽卡斯尔联', 'Newcastle United') >= af.SIMILARITY_THRESHOLD
    assert af.team_name_similarity('水晶宫', 'Crystal Palace') >= af.SIMILARITY_THRESHOLD


def test_evidence_line_says_why_or_says_no_evidence() -> None:
    """命中要能复核「凭什么」，音译对要明说「无拉丁证据」。"""
    assert '意译词根' in af.similarity_evidence('莱斯特城', 'Leicester City')
    assert af.similarity_evidence('埃弗顿', 'Everton') == '无拉丁证据（音译名，只能靠对照表确认）'


def test_similarity_never_imports_a_fuzzy_library() -> None:
    """全仓不许出现 difflib / pypinyin / jellyfish（既有守卫的同一把尺子）。"""
    source = (ROOT / 'api_football_fixtures.py').read_text(encoding='utf-8')
    for forbidden in ('difflib', 'pypinyin', 'SequenceMatcher', 'Levenshtein', 'jellyfish'):
        assert forbidden not in source, forbidden


# --------------------------------------------------------------------------- #
# 2. 兜底只在「表格缺这一对」时启用，且硬条件一条不松
# --------------------------------------------------------------------------- #
def test_similarity_fallback_reports_already_mapped_when_table_covers_both() -> None:
    """两侧都在对照表里 → 不走相似度（那是 `match_fixture` 的活）。"""
    rec = {'match': '埃弗顿 vs 利物浦', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec, [_row(1, 'Everton', 'Liverpool')],
        team_map={'埃弗顿': ['Everton'], '利物浦': ['Liverpool']},
        league_confirmed=True,
    )
    assert out['matched'] is False
    assert out['reason'] == 'already_mapped'


def test_similarity_fallback_rejects_a_different_match_at_the_same_kickoff() -> None:
    """同一分钟开赛的另一场不许命中（音译名没有拉丁证据 → 不匹配）。"""
    rec = {'match': '埃弗顿 vs 热刺', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec, [_row(1, 'Everton', 'Tottenham')], team_map={}, league_confirmed=True,
    )
    assert out['matched'] is False
    assert out['reason'] == 'similarity_below_threshold'
    # 日志必须点明「时间和联赛对上了，但队名无法核对」，而不是静默缺数据。
    log = af.format_similarity_log(out, '英超')
    assert '时间与联赛对上了' in log and '队名无法核对' in log


def test_similarity_fallback_requires_the_kickoff_window() -> None:
    """时间差 30 分钟 → 连候选都不进（相似度再高也不匹配）。"""
    rec = {'match': '莱斯特城 vs 水晶宫', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec, [_row(1, 'Leicester City', 'Crystal Palace', epoch=KICKOFF_EPOCH + 1800)],
        team_map={}, league_confirmed=True,
    )
    assert out['matched'] is False
    assert out['candidates'] == 0


def test_similarity_fallback_rejects_reversed_home_away() -> None:
    """主客颠倒的候选必须被毙掉：对照表里已知的那一侧要落在同一侧。"""
    rec = {'match': '埃弗顿 vs 莱斯特城', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec,
        # 埃弗顿在表里指向 Everton，但这一场 Everton 是客队 → 方向矛盾。
        [_row(1, 'Leicester City', 'Everton')],
        team_map={'埃弗顿': ['Everton']},
        league_confirmed=True,
    )
    assert out['matched'] is False


def test_similarity_fallback_is_ambiguous_when_two_candidates_tie() -> None:
    """两条候选相似度接近 → 歧义，宁可缺数据。"""
    rec = {'match': '莱斯特城 vs 水晶宫', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec,
        [_row(1, 'Leicester City', 'Crystal Palace'),
         _row(2, 'Leicester City', 'Crystal Palace')],
        team_map={}, league_confirmed=True,
    )
    assert out['matched'] is False
    assert out['reason'] == 'ambiguous'


# --------------------------------------------------------------------------- #
# 3. 命中：给出 fixture id + 可粘贴的建议条目，但不写映射表
# --------------------------------------------------------------------------- #
def test_similarity_hit_returns_fixture_and_pasteable_map_suggestion() -> None:
    rec = {'match': '莱斯特城 vs 水晶宫', 'time': KICKOFF_CN, 'league': '英超'}
    out = af.match_fixture_by_similarity(
        rec, [_row(900110, 'Leicester City', 'Crystal Palace')],
        team_map={}, league_confirmed=True,
    )
    assert out['matched'] is True
    assert out['fixture_id'] == '900110'
    snippet = af.format_map_suggestion(out)
    parsed = json.loads(snippet)
    assert parsed == {'莱斯特城': ['Leicester City'], '水晶宫': ['Crystal Palace']}
    # 建议条目必须是能直接粘进 `team_name_map.json` 的 `teams` 形状。
    assert json.loads(json.dumps({**parsed}, ensure_ascii=False)) == parsed


# --------------------------------------------------------------------------- #
# 4. 第四级挂在 `api_football_fixture_for_auto` 上
# --------------------------------------------------------------------------- #
def test_auto_matcher_falls_back_to_similarity_and_logs_the_suggestion(no_team_map, capsys) -> None:
    """对照表是空表时，自动匹配靠第四级命中，并打印建议条目。"""
    rec = {
        'match': '莱斯特城 vs 水晶宫',
        'home_team': '莱斯特城', 'away_team': '水晶宫',
        'time': KICKOFF_CN, 'league': '英超', 'okooo_match_id': '1349001',
    }
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(
        rec, {}, fetch=_fetch([_row(900110, 'Leicester City', 'Crystal Palace')], calls),
    )
    assert got == '900110'
    out = capsys.readouterr().out
    assert '相似度兜底命中 fixture=900110' in out
    assert '建议补进 team_name_map.json' in out
    # 同一天只拉一次赛程。
    assert len(calls) == 1
    # 相似度命中不写映射表。
    assert not (no_team_map / 'fixture_id_map.json').exists()


def test_auto_matcher_never_writes_a_similarity_mapping(no_team_map) -> None:
    """相似度命中后不留任何映射文件（写错一次就永久错）。"""
    rec = {
        'match': '莱斯特城 vs 水晶宫',
        'home_team': '莱斯特城', 'away_team': '水晶宫',
        'time': KICKOFF_CN, 'league': '英超', 'okooo_match_id': '1349002',
    }
    app.api_football_fixture_for_auto(
        rec, {}, fetch=_fetch([_row(900110, 'Leicester City', 'Crystal Palace')]),
    )
    assert not (no_team_map / 'fixture_id_map.json').exists()


def test_empty_team_map_alone_kills_the_old_path_but_not_the_new_one(no_team_map, capsys) -> None:
    """反证：只跑原来的 `match_fixture`，空表必然 `team_not_in_map`。

    这条保证上面几条守卫不是在「表格本来就没问题」的假现场里绿的。
    """
    rec = {'match': '莱斯特城 vs 水晶宫', 'time': KICKOFF_CN, 'league': '英超'}
    fixtures = [_row(900110, 'Leicester City', 'Crystal Palace')]
    old = af.match_fixture(rec, fixtures)
    assert old['matched'] is False
    assert old['reason'] == 'team_not_in_map'
    got = app.api_football_fixture_for_auto(
        dict(rec, okooo_match_id='1349004'), {}, fetch=_fetch(fixtures),
    )
    assert got == '900110'
    assert '相似度兜底命中' in capsys.readouterr().out


def test_exact_table_hit_still_wins_over_similarity(env, capsys) -> None:
    """对照表能逐字对上时，走第 2 级（建映射并落盘），不进相似度。"""
    rec = {
        'match': '埃弗顿 vs 利物浦',
        'home_team': '埃弗顿', 'away_team': '利物浦',
        'time': KICKOFF_CN, 'league': '英超', 'okooo_match_id': '1349003',
    }
    got = app.api_football_fixture_for_auto(
        rec, {}, fetch=_fetch([_row(1557480, 'Everton', 'Liverpool')]),
    )
    assert got == '1557480'
    out = capsys.readouterr().out
    assert '新建映射' in out
    assert '相似度兜底' not in out
    assert (env / 'fixture_id_map.json').exists()


def test_no_key_means_no_similarity_request_either(monkeypatch) -> None:
    """没有 key 的安装：连相似度兜底也不许发请求（零 API 请求、不报错）。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    calls: list[str] = []

    def _boom(*args, **kwargs):  # pragma: no cover - 不该被调用
        calls.append('called')
        return _Resp({'response': []})

    rec = {'match': '莱斯特城 vs 水晶宫', 'time': KICKOFF_CN, 'league': '英超'}
    assert app.api_football_fixture_for_auto(rec, {}, fetch=_boom) == ''
    assert calls == []
