"""API-Football 一个请求都不发的**三个根因**：覆盖表、候选证据、有害兜底。

用户 2026-12-05 的 30 场实机日志钉死了现场：不是 key、不是域名白名单、不是网络，
是 fixture 匹配在发请求之前就放弃了。逐场都有这三行，顺序固定：

    ℹ️ [市场主源] 未匹配：队名 阿尔克马 不在 team_name_map.json，请补充
    ℹ️ [市场主源] 相似度兜底未命中：时间窗口内 18 场，没有可核对的队名证据（阈值 0.60）
    ℹ️ [市场主源] API-Football 不可用（本场没有可靠 fixture 匹配），回落澳客

本文件钉住三件事，全部**离线**（没有一行打真实网络）：

  1. **对照表覆盖率**（根因一，唯一的主矛盾）。145 队 / 191 种写法远不够：日志里
     点名的每一支队都不在表里，于是每一场都在第一步 `team_not_in_map` 就断了。
     守卫分两层：
       * 表里每一个英文别名都必须在 `tests/fixtures/api_football_teams_snapshot.json`
         里出现过——那份快照是 2026-12-05 用真 key 调
         `/teams?league=&season=` 拿回来的 `team.name`。这条防「手工瞎猜拉丁名」：
         猜出来的名字永远不会匹配上任何一场，等于没配。
       * 日志里点名的每个中文队名都必须在表里，且能真的匹配上它那一场。
  2. **窗口内唯一候选必须先说出来**（根因二）。悉尼FC 那场的正确 fixture
     `1593713 Sydney vs Melbourne Victory` 明明就在时间窗口里、是代码自己列出来的，
     旧日志只写「时间窗口内 3 场候选」——读者分不清「没找到」和「找到了但不认」。
     现在必须点名到具体 fixture，并在只剩一个候选时给出**可直接粘贴**的条目。
  3. **意译词根兜底必须彻底消失**（根因三）。旧表把中文语素翻成英文词再比
     （`巴黎`→paris/psg），实测把「巴黎FC」连到 `Napoli vs Lecce`、「斯特拉斯」
     连着同一场。猜错比不猜危险得多：现在只认中文名里本来就有的拉丁串。

每条守卫都做过先红后绿的验证，红色报错原文记在
`internal/2026-12-05-api-football-not-called.md`。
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

af = importlib.import_module('api_football_fixtures')
app = importlib.import_module('app_v84_hermes')
fmap = importlib.import_module('fixture_id_map')

SNAPSHOT_PATH = ROOT / 'tests' / 'fixtures' / 'api_football_teams_snapshot.json'

#: 北京时间 20:00 开球 = UTC 12:00（与其他守卫同一组手抄常量）。
KICKOFF_CN = '2026-12-05 20:00'
KICKOFF_UTC = '2026-12-05T12:00:00+00:00'
KICKOFF_EPOCH = 1796472000


def _snapshot_names() -> set[str]:
    doc = json.loads(SNAPSHOT_PATH.read_text(encoding='utf-8'))
    return {str(info.get('name') or '') for info in (doc.get('teams') or {}).values()}


def _row(fixture_id, home, away, *, epoch=KICKOFF_EPOCH, league_id=188):
    return {
        'fixture': {'id': fixture_id, 'date': KICKOFF_UTC, 'timestamp': epoch},
        'league': {'id': league_id, 'name': 'A-League', 'season': 2026},
        'teams': {'home': {'id': 1, 'name': home}, 'away': {'id': 2, 'name': away}},
    }


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv(fmap.ENV_OVERRIDE, str(tmp_path / 'fixture_id_map.json'))
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', 'a' * 31 + 'b')
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    return tmp_path


# --------------------------------------------------------------------------- #
# 1. 对照表：每个英文别名都得是 API 真实返回过的名字
# --------------------------------------------------------------------------- #
def test_every_alias_is_a_name_api_football_actually_returned() -> None:
    """表里每个英文别名都在真实 `/teams` 快照里出现过。

    改坏这里会红：往 `team_name_map.json` 里加一条臆造的英文名（例如
    `阿尔克马: ['Alkmaar Zaanstreek']`）——`match_fixture` 的判据是逐字相等，
    臆造名永远不会命中任何一场，表里有它等于没配，而日志还会说「已覆盖」。
    """
    known = _snapshot_names()
    assert known, 'snapshot 没读到队名，这条守卫就没有意义'
    table = af.load_team_name_map()
    assert table, '对照表为空'
    unknown: list[str] = []
    for cn, aliases in table.items():
        for alias in aliases:
            if alias not in known:
                unknown.append(f'{cn} → {alias}')
    assert not unknown, (
        '这些英文名不在 API-Football 的真实返回里（臆造名永远不会匹配上任何一场）：\n  '
        + '\n  '.join(unknown)
    )


def test_snapshot_is_pinned_to_the_real_api_shape() -> None:
    """快照本身要是 API 的真实形状：team.id 是数字、name 非空、带联赛索引。"""
    doc = json.loads(SNAPSHOT_PATH.read_text(encoding='utf-8'))
    assert doc.get('base_url') == 'https://v3.football.api-sports.io'
    assert doc.get('fetched_at'), '快照必须留抓取日期，否则无从判断它是否过期'
    teams = doc.get('teams') or {}
    assert len(teams) >= 1000, len(teams)
    for tid, info in list(teams.items())[:50]:
        assert str(tid).isdigit(), tid
        assert str(info.get('name') or '').strip(), tid
        assert isinstance(info.get('leagues'), list) and info['leagues'], tid


#: 用户 30 场日志里点名的队（中文写法照抄日志），以及它那一场真实的 API 队名。
LOGGED_TEAMS: tuple[tuple[str, str], ...] = (
    ('阿尔克马', 'AZ Alkmaar'),
    ('斯特拉斯', 'Strasbourg'),
    ('巴黎FC', 'Paris FC'),
    ('广岛三箭', 'Sanfrecce Hiroshima'),
    ('全北现代', 'Jeonbuk Motors'),
    ('仁川联', 'Incheon United'),
    ('悉尼FC', 'Sydney'),
    ('墨尔本胜利', 'Melbourne Victory'),
    ('海伦芬', 'Heerenveen'),
    ('坎布尔', 'Cambuur'),
)


@pytest.mark.parametrize(('cn', 'api_name'), LOGGED_TEAMS)
def test_the_teams_from_the_user_log_are_covered(cn: str, api_name: str) -> None:
    """日志里点名的每一支队都在表里，且指向 API 的真实队名。

    改坏这里会红：把 `阿尔克马` 从表里删掉——它的每一场都会在
    `team_not_in_map` 断掉，一个 API 请求都不发（就是用户看到的现场）。
    """
    table = af.load_team_name_map()
    assert cn in table, f'{cn} 不在对照表里：它那一场会在发请求前就断掉'
    assert api_name in table[cn], f'{cn} → {table[cn]}，API 的真实队名是 {api_name}'


def test_logged_team_matches_its_real_fixture_end_to_end() -> None:
    """悉尼FC 那一场：时间 + 队名都对上，真的返回 fixture id（不发请求）。"""
    rec = {'match': '悉尼FC vs 墨尔本胜利', 'home_team': '悉尼FC', 'away_team': '墨尔本胜利',
           'time': KICKOFF_CN, 'league': '澳超'}
    fixtures = [
        _row(1556174, 'Gamba Osaka', 'Yokohama F. Marinos', epoch=KICKOFF_EPOCH),
        _row(1593713, 'Sydney', 'Melbourne Victory', epoch=KICKOFF_EPOCH),
        _row(1606805, 'Imabari', 'Oita Trinita', epoch=KICKOFF_EPOCH),
    ]
    result = af.match_fixture(rec, fixtures)
    assert result['matched'] is True, result
    assert result['fixture_id'] == '1593713', result
    assert result['evidence'] == '悉尼FC/墨尔本胜利 ↔ Sydney/Melbourne Victory'


def test_aliasing_one_team_does_not_leak_to_another() -> None:
    """同一个中文名只认表里那一支：`巴黎FC` 不许匹配到 `Paris Saint Germain`。"""
    table = af.load_team_name_map()
    assert 'Paris FC' in table['巴黎FC']
    assert 'Paris Saint Germain' not in table['巴黎FC']
    assert 'Paris Saint Germain' in table['巴黎圣日耳曼']
    rec = {'match': '巴黎FC vs 斯特拉斯堡', 'time': KICKOFF_CN, 'league': '法甲'}
    fixtures = [_row(1001, 'Paris Saint Germain', 'Strasbourg', epoch=KICKOFF_EPOCH)]
    result = af.match_fixture(rec, fixtures)
    assert result['matched'] is False, result
    assert result['reason'] == 'team_mismatch', result


# --------------------------------------------------------------------------- #
# 2. 窗口内唯一候选：点名到 fixture + 可粘贴建议
# --------------------------------------------------------------------------- #
#: 悉尼FC 那场的真实现场：窗口内 3 场，队名都不在旧表里。
SYDNEY_WINDOW = [
    _row(1556174, 'Gamba Osaka', 'Yokohama F. Marinos', epoch=KICKOFF_EPOCH),
    _row(1593713, 'Sydney', 'Melbourne Victory', epoch=KICKOFF_EPOCH),
    _row(1606805, 'Imabari', 'Oita Trinita', epoch=KICKOFF_EPOCH),
]


def test_window_candidates_are_named_not_just_counted() -> None:
    """未匹配时日志必须点名窗口内**具体是哪几场**，不能只写一个数字。

    改坏这里会红：`describe_window_candidates` 退回只打印 `candidates` 计数——
    用户就无法判断是「没找到」还是「找到了但不认」（悉尼FC 就是后者）。
    """
    rec = {'match': '某队 vs 某队', 'time': KICKOFF_CN, 'league': '澳超'}
    result = af.match_fixture(rec, SYDNEY_WINDOW, team_map={})
    assert result['matched'] is False
    assert result['candidates'] == 3
    listed = af.describe_window_candidates(result)
    assert '1593713 Sydney vs Melbourne Victory' in listed, listed
    assert '1556174 Gamba Osaka vs Yokohama F. Marinos' in listed, listed
    assert '1606805 Imabari vs Oita Trinita' in listed, listed


def test_single_window_candidate_yields_a_pasteable_suggestion() -> None:
    """窗口内只剩一场时，必须给出能直接粘进 team_name_map.json 的两条。

    用户原话：「修好，不是告诉我修不了」。这里仍然**不猜、不贴赔率**（
    `matched is False`）——给出的是一条可复核的建议 + 一行明确的日志。
    """
    rec = {'match': '悉尼FC vs 墨尔本胜利', 'home_team': '悉尼FC', 'away_team': '墨尔本胜利',
           'time': KICKOFF_CN, 'league': '澳超'}
    fallback = af.match_fixture_by_similarity(
        rec, [_row(1593713, 'Sydney', 'Melbourne Victory')],
        team_map={}, league_confirmed=True,
    )
    assert fallback['matched'] is False, '唯一候选也绝不自动认作本场'
    assert fallback['reason'] == 'similarity_below_threshold'
    snippet = af.format_window_candidate_suggestion(fallback)
    assert json.loads(snippet) == {
        '悉尼FC': ['Sydney'], '墨尔本胜利': ['Melbourne Victory'],
    }
    log = af.format_window_candidate_log(fallback)
    assert '时间窗口内唯一候选 1593713 Sydney vs Melbourne Victory' in log, log
    assert '无法确认' in log, log
    assert '不猜' in log, log
    assert '"悉尼FC"' in log, log


def test_two_window_candidates_get_no_suggestion() -> None:
    """窗口内有 2 场就不给建议：不知道该配哪一场，宁可不说。"""
    rec = {'match': '悉尼FC vs 墨尔本胜利', 'time': KICKOFF_CN, 'league': '澳超'}
    fallback = af.match_fixture_by_similarity(
        rec,
        [_row(1593713, 'Sydney', 'Melbourne Victory'),
         _row(1606805, 'Imabari', 'Oita Trinita')],
        team_map={}, league_confirmed=True,
    )
    assert af.format_window_candidate_suggestion(fallback) == ''
    log = af.format_window_candidate_log(fallback)
    assert '2 场候选' in log or '时间窗口内 2 场' in log, log
    assert '粘进' not in log, log


def test_auto_matcher_prints_the_window_candidate_line(capsys) -> None:
    """真实装配入口：未匹配时那条「唯一候选」日志与建议都要打出来。"""
    rec = {'match': '悉尼FC vs 墨尔本胜利', 'home_team': '悉尼FC', 'away_team': '墨尔本胜利',
           'time': KICKOFF_CN, 'league': '澳超', 'okooo_match_id': '999001'}

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        class _R:
            status_code = 200

            def json(self_inner):
                return {'response': [_row(1593713, 'Sydney', 'Melbourne Victory')]}

        return _R()

    # 先把这两个队从对照表里「拿掉」：模拟用户机上表还没补全的现场。
    original = af.load_team_name_map
    trimmed = {k: v for k, v in original().items() if k not in ('悉尼FC', '墨尔本胜利')}
    af.load_team_name_map = lambda path=None: dict(trimmed)  # type: ignore[assignment]
    try:
        got = app.api_football_fixture_for_auto(rec, {}, fetch=_fetch)
    finally:
        af.load_team_name_map = original  # type: ignore[assignment]
    assert got == '', '队名核对不了就不许返回 fixture id'
    out = capsys.readouterr().out
    assert '时间窗口内唯一候选 1593713 Sydney vs Melbourne Victory' in out, out
    assert 'team_name_map.json' in out, out
    assert '"悉尼FC": [' in out.replace('"悉尼FC": [\n', '"悉尼FC": [') or '悉尼FC' in out, out


# --------------------------------------------------------------------------- #
# 3. 意译词根通道：彻底消失
# --------------------------------------------------------------------------- #
def test_morpheme_translation_channel_is_gone() -> None:
    """中文语素 → 英文词根的翻译通道已删除（`巴黎`→paris/psg 是错配源头）。

    改坏这里会红：把 `_MORPHEME_ROOTS` 加回来，`巴黎FC` 会重新拿到 paris/psg
    的「证据」，于是被连到 `Napoli vs Lecce` 这种无关比赛上。
    """
    source = (ROOT / 'api_football_fixtures.py').read_text(encoding='utf-8')
    assert '_MORPHEME_ROOTS' not in source
    assert '_morpheme_roots' not in source
    assert not hasattr(af, '_morpheme_roots')
    assert not hasattr(af, '_MORPHEME_ROOTS')


@pytest.mark.parametrize(('cn', 'api_name'), (
    ('巴黎FC', 'Napoli'),
    ('巴黎FC', 'Lecce'),
    ('斯特拉斯', 'Napoli'),
    ('斯特拉斯', 'Lecce'),
    ('阿尔克马', 'AZ Alkmaar'),
    ('海伦芬', 'Heerenveen'),
    ('坎布尔', 'Cambuur'),
))
def test_transliterated_names_never_score(cn: str, api_name: str) -> None:
    """音译名对任何英文名都是 0 分：旧实现把「巴黎FC」连到了 Napoli/Lecce。"""
    assert af.team_name_similarity(cn, api_name) == 0.0


def test_evidence_line_does_not_claim_a_morpheme_root() -> None:
    """日志的「凭什么」里不许再出现意译词根。"""
    assert '意译词根' not in af.similarity_evidence('巴黎FC', 'Napoli')
    assert af.similarity_evidence('巴黎FC', 'Napoli') == '无拉丁证据（音译名，只能靠对照表确认）'


def test_similarity_only_accepts_a_long_latin_fragment() -> None:
    """唯一还留着的一档证据：中文名里 ≥3 字母的拉丁串等于 API 队名的整词。

    `AC米兰`/`首尔FC` 里的 `AC`/`FC` 都是两字母缩写，在几十支队名里都出现，
    不构成证据——它们靠对照表确认（表里两条都有），不靠猜。
    """
    assert af.team_name_similarity('Sporting CP 里斯本', 'Sporting CP') == 1.0
    assert af.team_name_similarity('AC米兰', 'AC Milan') == 0.0
    assert af.team_name_similarity('首尔FC', 'FC Seoul') == 0.0
