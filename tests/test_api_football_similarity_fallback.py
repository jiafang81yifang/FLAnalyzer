"""A. 相似度兜底：对照表**没有这个队**时「API-Football 仍然必须用得上」。

缺陷现场（用户实测 2026-11-29）：31 张表 100% 澳比、API-Football 零请求——
`knowledge_base/team_name_map.json` 没随安装包分发，`load_team_name_map()` 返回
`{}`，于是 `match_fixture` 必然 `team_not_in_map`，整条市场链路一档都进不来。

**#50 之后触发条件变了**：对照表随程序分发（内嵌 `EMBEDDED_TEAM_NAME_MAP`，
文件缺失/损坏/空表一律回落内嵌），`load_team_name_map()` 再也不会返回空表。
所以兜底的触发条件写成「**表里没有这个队**」（`team_not_in_map` /
`team_mismatch`），而不是「表为空」——空表这条路在 #50 里已经被堵死，守卫
不能再靠它构造现场。下面用 `NO_TABLE_TEAMS`（确实不在 145 队对照表里的队名）
构造真实现场，并额外有一条断言把「表永不为空」这件事本身钉住。

修法不是「放宽队名匹配」，而是在**时间 + 联赛 + 主客方向三条硬条件都过**之后
再加一级：按比赛日期拉一次当天赛程，只认**中文名里本来就有的拉丁串**。

**2026-12-05 起意译词根通道整条删除**：旧表把中文语素翻成英文词再比
（`巴黎`→paris/psg、`里昂`→lyon……），实测把「巴黎FC」连到 `Napoli vs Lecce`、
「斯特拉斯」也连到同一场。猜错比不猜危险得多，所以现在只有一档证据，见
`test_api_football_fixture_coverage.py`。本文件继续钉住兜底的四条边界：

  1. 音译对（`埃弗顿`/`Everton`）**不给分**——它们只能靠对照表，靠猜就是错配；
  2. 硬条件（时间窗口 / 主客方向 / 两侧都在表里）一条不松；
  3. 命中时给出**可直接粘贴**的 `team_name_map.json` 条目；
  4. 命中**不写**映射表（写错一次就永久错）。
"""
from __future__ import annotations

import importlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
af = importlib.import_module('api_football_fixtures')
fmap = importlib.import_module('fixture_id_map')

FAKE_KEY = 'a' * 31 + 'b'  # offline test fixture, not a credential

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
    iso = datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')
    return {
        'fixture': {'id': fixture_id, 'date': iso, 'timestamp': epoch},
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


#: 确实**不在**仓库对照表（499 队）里的中文队名（奥甲的 WSG Wattens / SCR Altach，
#: 竞彩中文写法与 API 英文名都比不上）。用它们构造「表里没有这一对」的真实现场；
#: 不要用「把表 monkeypatch 成空表」——#50 之后空表会回落内嵌，那样构造出来的
#: 现场在真实链路上不存在，守卫会变成假绿。
NO_TABLE_TEAMS = {
    'home': '瓦腾斯',
    'away': '阿尔特阿赫',
    'home_en': 'WSG Wattens',
    'away_en': 'SCR Altach',
}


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


def test_translated_names_no_longer_score_through_morpheme_roots() -> None:
    """**反向**：`城`→city / `联`→united 这类意译词根通道已删除，一律 0 分。

    这正是 2026-12-05 修掉的有害通道：它让「巴黎FC」拿到 paris/psg 的
    「证据」并被连到 `Napoli vs Lecce`。音译名只能靠对照表确认。
    """
    for cn in ('莱斯特城', '纽卡斯尔联', '水晶宫'):
        assert af.team_name_similarity(cn, 'Leicester City') == 0.0
        assert af.team_name_similarity(cn, 'Newcastle United') == 0.0
        assert af.team_name_similarity(cn, 'Crystal Palace') == 0.0
    assert '意译词根' not in af.similarity_evidence('莱斯特城', 'Leicester City')


def test_evidence_line_says_why_or_says_no_evidence() -> None:
    """命中要能复核「凭什么」，音译对要明说「无拉丁证据」。"""
    assert af.similarity_evidence('Sporting CP 里斯本', 'Sporting CP') == '拉丁片段 sporting → Sporting CP'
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


def test_similarity_fallback_never_guesses_between_two_candidates() -> None:
    """两条候选都不给分 → 一条都不许过闸（宁可缺数据）。

    旧实现靠意译词根把两条候选都推到 0.8、再判「歧义」；现在两条都是 0 分，
    连过闸都进不去。结论不变（不匹配），但依据从「猜到了但分不清」变成
    「根本没有可核对的队名证据」——后者才是实情。
    """
    rec = {'match': '瓦腾斯 vs 阿尔特阿赫', 'time': KICKOFF_CN, 'league': '奥甲'}
    out = af.match_fixture_by_similarity(
        rec,
        [_row(1, 'Leicester City', 'Crystal Palace'),
         _row(2, 'Leicester City', 'Crystal Palace')],
        team_map={}, league_confirmed=True,
    )
    assert out['matched'] is False
    assert out['reason'] == 'similarity_below_threshold'


# --------------------------------------------------------------------------- #
# 3. 命中：给出 fixture id + 可粘贴的建议条目，但不写映射表
# --------------------------------------------------------------------------- #
def test_similarity_hit_returns_fixture_and_pasteable_map_suggestion() -> None:
    """唯一一档证据：中文名里的 ≥3 字母拉丁串等于 API 队名的整词。

    取分是 `min(home, away)`——**两侧都要有**可核对的拉丁串才算命中。
    只有一侧对得上时（`Sporting CP 里斯本 vs 摩雷伦斯`）仍然不匹配，
    那种情况走的是「窗口内唯一候选 + 可粘贴建议」那条路。
    """
    rec = {'match': 'Sporting CP vs FC Porto', 'time': KICKOFF_CN, 'league': '葡超'}
    out = af.match_fixture_by_similarity(
        rec, [_row(900110, 'Sporting CP', 'FC Porto')],
        team_map={}, league_confirmed=True,
    )
    assert out['matched'] is True, out
    assert out['fixture_id'] == '900110'
    snippet = af.format_map_suggestion(out)
    parsed = json.loads(snippet)
    assert parsed == {'Sporting CP': ['Sporting CP'], 'FC Porto': ['FC Porto']}
    # 建议条目必须是能直接粘进 `team_name_map.json` 的 `teams` 形状。
    assert json.loads(json.dumps({**parsed}, ensure_ascii=False)) == parsed


# --------------------------------------------------------------------------- #
# 4. 第四级挂在 `api_football_fixture_for_auto` 上
# --------------------------------------------------------------------------- #
def test_team_name_map_can_never_be_empty_after_the_shipping_change() -> None:
    """#50 之后 `load_team_name_map()` 不再有「空表」这一态：缺失也回落内嵌。

    兜底的触发条件因此必须是「**表里没这个队**」，不能再写成「表为空」。
    这条把那个前提本身钉住，上面几条守卫才不是建在不存在的现场上。
    """
    table = af.load_team_name_map()
    assert len(table) >= 400, len(table)
    status = af.map_status()
    assert status['teams'] >= 400
    assert status['team_source'] in ('file', 'embedded')
    for cn in (NO_TABLE_TEAMS['home'], NO_TABLE_TEAMS['away']):
        assert cn not in table, cn


def test_auto_matcher_uses_latin_evidence_and_logs_the_suggestion(env, capsys) -> None:
    """表里没有这一对时，自动匹配靠两侧都有的拉丁串命中，并打印建议条目。"""
    rec = {
        'match': 'Sporting CP vs FC Porto',
        'home_team': 'Sporting CP', 'away_team': 'FC Porto',
        'time': KICKOFF_CN, 'league': '葡超', 'okooo_match_id': '1349001',
    }
    fixtures = [_row(900110, 'Sporting CP', 'FC Porto')]
    calls: list[dict] = []
    got = app.api_football_fixture_for_auto(rec, {}, fetch=_fetch(fixtures, calls))
    assert got == '900110'
    out = capsys.readouterr().out
    assert '相似度兜底命中 fixture=900110' in out
    assert '建议补进 team_name_map.json' in out
    # 同一天只拉一次赛程。
    assert len(calls) == 1
    # 相似度命中不写映射表。
    assert not (env / 'fixture_id_map.json').exists()


def test_auto_matcher_never_writes_a_similarity_mapping(env) -> None:
    """相似度命中后不留任何映射文件（写错一次就永久错）。"""
    rec = {
        'match': 'Sporting CP vs FC Porto',
        'home_team': 'Sporting CP', 'away_team': 'FC Porto',
        'time': KICKOFF_CN, 'league': '葡超', 'okooo_match_id': '1349002',
    }
    app.api_football_fixture_for_auto(
        rec, {}, fetch=_fetch([_row(900110, 'Sporting CP', 'FC Porto')]),
    )
    assert not (env / 'fixture_id_map.json').exists()


def test_team_missing_from_table_alone_kills_the_old_path_but_not_the_new_one(env, capsys) -> None:
    """反证：表里没这一对时，`match_fixture` 必然 `team_not_in_map`。

    这条保证上面几条守卫不是在「表格本来就没问题」的假现场里绿的。
    新实现同样**不认**这一场（音译名没有可核对证据），只是日志会点名窗口内
    唯一候选并给出可粘贴建议——见 `test_api_football_fixture_coverage.py`。
    """
    rec = {
        'match': f"{NO_TABLE_TEAMS['home']} vs {NO_TABLE_TEAMS['away']}",
        'time': KICKOFF_CN, 'league': '奥甲',
    }
    fixtures = [_row(900110, NO_TABLE_TEAMS['home_en'], NO_TABLE_TEAMS['away_en'])]
    old = af.match_fixture(rec, fixtures)
    assert old['matched'] is False
    assert old['reason'] == 'team_not_in_map'
    assert old['unmapped_team'] == NO_TABLE_TEAMS['home']
    got = app.api_football_fixture_for_auto(
        dict(rec, okooo_match_id='1349004'), {}, fetch=_fetch(fixtures),
    )
    assert got == '', '音译名没有可核对的拉丁证据，不许自动认作本场'
    assert '时间窗口内唯一候选 900110' in capsys.readouterr().out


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
    assert '🌍 [市场主源] 匹配到 fixture okooo:1349003 → fixture=1557480' in out
    assert '💾 [市场主源] 已写入映射表 okooo:1349003 → fixture=1557480' in out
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
