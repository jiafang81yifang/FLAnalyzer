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
from datetime import datetime, timezone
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
    # date 与 timestamp 描述同一开球。只改 epoch、留下默认 date，会让「date 与
    # timestamp 不一致时信 date」的解析把这场判到错误的钟点上。
    iso = datetime.fromtimestamp(int(epoch), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')
    return {
        'fixture': {'id': fixture_id, 'date': iso, 'timestamp': epoch},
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


# --------------------------------------------------------------------------- #
# 4. 竞彩截断队名：长名必须能靠「短名 → 表里全名」的单向解析匹配上
# --------------------------------------------------------------------------- #
#: 竞彩/澳客列表页把队名截成短名。规则**不是假设出来的**，是从仓库里两份真实
#: 抓包推出来的：`tests/fixtures/okooo_jczq_oddsdata.html` 与
#: `okooo_jczq_list_20261126.html` 的 `em.ctrl_homename` / `em.ctrl_awayname`
#: 一共 68 个短名，**没有一个超过 3 个汉字**，其中 30 个正是表内全名的前 3 个字：
#:
#:     伯恩茅 → 伯恩茅斯    海登海 → 海登海姆    全北现 → 全北现代
#:     阿尔克 → 阿尔克马    鹿岛鹿 → 鹿岛鹿角    国际米 → 国际米兰
#:     大阪钢 → 大阪钢巴    巴黎F  → 巴黎FC      AC米  → AC米兰
#:
#: `AC米` / `巴黎F` 说明截断按**字符数**而不是汉字数（第 3 个字符是拉丁字母）。
#: 用户实机日志里另有一批 4 字写法（`神户胜利`），所以解析同时认 3 字与 4 字两面。
TRUNCATION_FIXTURES = (
    ('神户胜利', '神户胜利船'),
    ('中央海岸', '中央海岸水手'),
    ('云达不莱', '云达不莱梅'),
    ('京都不死', '京都不死鸟'),
    ('伊普斯维', '伊普斯维奇'),
    ('加拉塔萨', '加拉塔萨雷'),
    ('全北现', '全北现代'),
    ('阿尔克', '阿尔克马'),
    ('鹿岛鹿', '鹿岛鹿角'),
    ('国际米', '国际米兰'),
    ('大阪钢', '大阪钢巴'),
    ('巴黎F', '巴黎FC'),
    ('AC米', 'AC米兰'),
    ('伯恩茅', '伯恩茅斯'),
    ('海登海', '海登海姆'),
    ('勒沃库', '勒沃库森'),
)


@pytest.mark.parametrize(('short', 'full'), TRUNCATION_FIXTURES)
def test_short_name_resolves_to_the_table_key(short: str, full: str) -> None:
    """竞彩短名必须解析到表里那一条全名（单向：短名 → 全名）。"""
    table = af.load_team_name_map()
    assert af.resolve_team_alias(short, table) == full, af.resolve_team_alias(short, table)
    assert af._has_team_map_entry(short, table) is True


def test_short_name_reaches_the_real_fixture() -> None:
    """端到端：`广岛三箭 vs 神户胜利`（4 字截断）真的能匹配上 Vissel Kobe 那场。"""
    rec = {'match': '广岛三箭 vs 神户胜利', 'home_team': '广岛三箭', 'away_team': '神户胜利',
           'time': '2026-05-06 14:00'}
    fixtures = [
        _row(1504794, 'Sanfrecce Hiroshima', 'Vissel Kobe', epoch=1778047200, league_id=98),
    ]
    out = af.match_fixture(rec, fixtures)
    assert out['matched'] is True, out
    assert out['fixture_id'] == '1504794'
    assert out['resolved_teams']['神户胜利'] == '神户胜利船'
    # 抬头要点名「是怎么解析到这一支的」，否则会以为是表里真有一条「神户胜利」。
    assert '神户胜利(→神户胜利船)' in af.format_match_log(out)


def test_replay_of_the_seven_logged_matches_all_match() -> None:
    """实机日志里那七场逐场 `matched=True`（fixture_id / API 队名都是真值）。

    队名混用了竞彩短名（`神户胜利` / `斯特拉斯` / `阿尔克马`）与全名，
    覆盖 3 字截断、4 字截断、以及「表键本身就是短名」三种情形。
    """
    cases = (
        ('广岛三箭 vs 神户胜利', 1504794, 'Sanfrecce Hiroshima', 'Vissel Kobe', 98),
        ('全北现代 vs 仁川联', 1507049, 'Jeonbuk Motors', 'Incheon United', 292),
        ('悉尼FC vs 墨尔本胜利', 1630344, 'Sydney', 'Melbourne Victory', 874),
        ('巴黎FC vs 勒芒', 603048, 'Paris FC', 'Le Mans', 667),
        ('斯特拉斯 vs 洛里昂', 1387971, 'Strasbourg', 'Lorient', 61),
        ('阿尔克马 vs 埃因霍温', 1599182, 'AZ Alkmaar', 'PSV Eindhoven', 543),
        ('海伦芬 vs 坎布尔', 872421, 'Heerenveen', 'Cambuur', 88),
    )
    for text, fid, home_en, away_en, league_id in cases:
        home_cn, away_cn = [p.strip() for p in text.split(' vs ', 1)]
        rec = {'match': text, 'home_team': home_cn, 'away_team': away_cn,
               'time': '2026-05-06 14:00'}
        fixtures = [{'fixture': {'id': fid, 'date': '2026-05-06T06:00:00+00:00',
                                 'timestamp': 1778047200},
                     'league': {'id': league_id, 'name': 'x', 'season': 2026},
                     'teams': {'home': {'id': 1, 'name': home_en},
                               'away': {'id': 2, 'name': away_en}}}]
        out = af.match_fixture(rec, fixtures)
        assert out['matched'] is True, (text, out)
        assert out['fixture_id'] == str(fid), (text, out)


def test_every_long_name_has_a_matchable_truncated_form() -> None:
    """**守卫**：表里每个长名要么自己有可匹配的截断形，要么在已知碰撞白名单里。

    改坏这里会红：从表里删掉 `神户胜利船`，`神户胜利` 就再也没有可解析的全名；
    或者把 `resolve_team_alias` 改回「只认 > 3 字」，3 字截断面整批失效。
    """
    table = af.load_team_name_map()
    collisions = af.resolve_team_alias_collisions(table)
    bad: list[str] = []
    for key in table:
        if len(key) <= 4:
            continue
        forms = {key[:3], key[:4]} | {key}
        if any(af._has_team_map_entry(form, table) for form in forms):
            continue
        if any(form in collisions for form in forms):
            continue
        bad.append(key)
    assert not bad, f'这些长名没有任何可匹配的截断形，也不在碰撞白名单里：{bad}'


def test_colliding_prefixes_are_never_auto_filled() -> None:
    """**守卫**：跨队撞车的短名一个都不许自动解析（防将来为了指标好看硬塞）。

    两组用户点名的（4 字面）与全部 3 字面撞车都必须在列，且都解析为空。
    """
    table = af.load_team_name_map()
    collisions = af.resolve_team_alias_collisions(table)
    # 用户点名的两组 4 字撞车。
    assert collisions.get('圣路易斯') == ['圣路易斯城', '圣路易斯竞技'], collisions.get('圣路易斯')
    assert collisions.get('拉普拉塔') == ['拉普拉塔体操', '拉普拉塔大学生'], collisions.get('拉普拉塔')
    # 3 字面里 `墨尔本`（城/胜利）是最容易被"补上"的那一组。
    assert collisions.get('墨尔本') == ['墨尔本城', '墨尔本胜利'], collisions.get('墨尔本')
    for prefix in ('圣路易斯', '拉普拉塔', '墨尔本', '亚特兰', '埃因霍', '纽卡斯', '洛杉矶'):
        assert af.resolve_team_alias(prefix, table) == '', prefix
        assert af._has_team_map_entry(prefix, table) is False, prefix


def test_pair_picks_the_one_collision_candidate_the_fixture_names() -> None:
    """短名「圣路易斯」单独分不清两支，但对上客队之后窗口里只剩城队那场。"""
    rec = {'match': '圣路易斯 vs 波特兰伐木者', 'time': KICKOFF_CN, 'league': '美职'}
    out = af.match_fixture(rec, [_row(1, 'St. Louis City', 'Portland Timbers', league_id=253)])
    assert out['matched'] is True, out
    assert out['fixture_id'] == '1'
    assert out['resolved_teams']['圣路易斯'] == '圣路易斯城'
    assert '圣路易斯(→圣路易斯城)' in out['evidence']
    assert af.resolve_team_alias('圣路易斯') == ''


def test_two_collision_fixtures_stay_unpicked() -> None:
    """窗口里城队和竞技队都在，短名仍然分不清，不挑一场。"""
    rec = {'match': '圣路易斯 vs 波特兰伐木者', 'time': KICKOFF_CN, 'league': '美职'}
    fixtures = [
        _row(1, 'St. Louis City', 'Portland Timbers', league_id=253),
        _row(2, 'Atletico San Luis', 'Portland Timbers', league_id=253),
    ]
    out = af.match_fixture(rec, fixtures)
    assert out['matched'] is False
    assert out['reason'] == 'ambiguous', out


def test_collision_without_either_club_stays_unmatched() -> None:
    """窗口里没有这两支，短名不自动补成别的队。"""
    rec = {'cn_name': '[周五002] 圣路易斯 VS 波特兰伐木者', 'time': KICKOFF_CN}
    out = af.match_fixture(rec, [_row(9, 'Benfica', 'Porto', league_id=94)])
    assert out['matched'] is False
    assert out['reason'] == 'team_mismatch', out
    assert out['fixture_id'] == ''


def test_melbourne_short_name_follows_the_other_team() -> None:
    """「墨尔本」同时是城和胜利。客队是麦克阿瑟时，只认胜利那场。"""
    rec = {
        'cn_name': '[周四013] 麦克阿 VS 墨尔本',
        'home': '麦克阿',
        'away': '墨尔本',
        'fixture_date': '2026-12-05T20:00:00',
    }
    fixtures = [
        _row(1593713, 'Sydney', 'Melbourne Victory'),
        _row(1593800, 'Macarthur', 'Melbourne Victory'),
        _row(1593801, 'Macarthur', 'Melbourne City'),
    ]
    # 城和胜利都对得上麦克阿瑟，两场都在窗口里，不能挑。
    both = af.match_fixture(rec, fixtures)
    assert both['matched'] is False
    assert both['reason'] == 'ambiguous', both
    only = af.match_fixture(rec, fixtures[:2])
    assert only['matched'] is True, only
    assert only['fixture_id'] == '1593800'
    assert only['resolved_teams']['墨尔本'] == '墨尔本胜利'
    assert only['resolved_teams']['麦克阿'] == '麦克阿瑟'


def test_jingcai_spelling_and_abbreviation_still_hit_the_table() -> None:
    """竞彩写「不来梅」「米堡」，表里是「不莱梅」「米德尔斯堡」。"""
    bremen = af.match_fixture(
        {'match': '不来梅 vs 门兴', 'time': KICKOFF_CN},
        [_row(40, 'Werder Bremen', 'Borussia Mönchengladbach', league_id=78)],
    )
    assert bremen['matched'] is True, bremen
    assert bremen['resolved_teams']['不来梅'] == '不莱梅'
    boro = af.match_fixture(
        {'home_team': '米堡', 'away_team': '桑德兰', 'time': KICKOFF_CN},
        [_row(41, 'Middlesbrough', 'Sunderland', league_id=40)],
    )
    assert boro['matched'] is True, boro
    assert boro['resolved_teams']['米堡'] == '米德尔斯堡'


def test_a_name_absent_from_the_table_stays_unmatched() -> None:
    """表里没有的队仍然不编一场。"""
    out = af.match_fixture(
        {'match': '淡滨尼 vs 上海申', 'time': KICKOFF_CN},
        [_row(42, 'Tampines Rovers', 'Shanghai Shenhua', league_id=368)],
    )
    assert out['matched'] is False
    assert out['reason'] == 'team_not_in_map'
    assert out['unmapped_team'] == '淡滨尼'


def test_resolution_is_one_way_and_never_shadows_an_existing_key() -> None:
    """表里已有的键绝不被「解析」改写：`斯特拉斯`/`阿尔克马` 本身就是表键。"""
    table = af.load_team_name_map()
    for key in ('斯特拉斯', '阿尔克马', '阿尔克马尔', '海伦芬', '巴黎FC', '勒芒'):
        assert key in table, key
        assert af.resolve_team_alias(key, table) == '', key
