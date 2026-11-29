"""API-Football 比赛匹配：**球队 + 开赛时间都对上**才算匹配。

用户口径（2026-11-29 原话）：「API-Football 提供的是球队、开赛日期时间和澳客
提供的球队、开赛时间必须对上。」两步都必须通过，缺一不可。

为什么只能靠人工对照表
----------------------
API-Football **不支持中文队名**（`/teams?search=摩雷伦斯` 直接返回
`errors.search: The Search field may only contain alpha-numeric characters`，
`Accept-Language: zh-CN` 也无效，回的仍是 `Liverpool`）。所以中英对应只能在本仓
解决：
  * `knowledge_base/team_name_map.json` —— 人工确认过的中文↔英文队名。
    **匹配只查这张表**，不做拼音/编辑距离相似度：`摩雷伦斯` 是意译
    （Moreirense），音译相似度会把没对上的判成对上，违背「球队必须对上」。
  * 表里没有的队 → 不匹配，日志点名「请补充」。
  * `knowledge_base/league_map.json` —— 澳客联赛名 → API-Football `league.id`。
    映射不到时退化为「按日期取全量 + 时间 + 队名都要求」，且日志说明退化了。

时间
----
澳客给的是北京时间（`Asia/Shanghai`，无时区）。换算只有一个入口
（`shanghai_to_utc_epoch`），全仓不许再散落 `timedelta(hours=8)`。与
API-Football 的 `fixture.timestamp` 比，容差见 `KICKOFF_TOLERANCE_MINUTES`。

本模块不联网：请求由调用方注入（`fetch`），因此完全可离线测试。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

#: 开赛时间容差（分钟）。
#:
#: 选 5 分钟的理由：两侧的 `date`/`timestamp` 都是**官方开球时刻**，正常应当分秒
#: 一致；这个容差只用来吃掉「澳客页面只写到分钟」的录入误差。再放宽会开始命中
#: 同一联赛里相隔 15 分钟的相邻场次（英超常见 14:05 / 14:05 / 16:30 这种排班），
#: 而收紧到 0 又会被「页面写 20:00、实际 20:00:00」之外的整分钟误差打回。
KICKOFF_TOLERANCE_MINUTES = 5

#: 北京时间 → UTC 的固定偏移。全仓只有这一处定义（`shanghai_to_utc_epoch`）。
SHANGHAI_TZ = timezone(timedelta(hours=8))

_KB_DIR = Path(__file__).resolve().parent / 'knowledge_base'
TEAM_MAP_FILE = _KB_DIR / 'team_name_map.json'
LEAGUE_MAP_FILE = _KB_DIR / 'league_map.json'

_CACHE: dict[str, Any] = {'team': None, 'league': None, 'team_mtime': None, 'league_mtime': None}


# --------------------------------------------------------------------------- #
# 时间：北京时间 → UTC epoch
# --------------------------------------------------------------------------- #
def parse_shanghai_datetime(value: Any) -> datetime | None:
    """把澳客的开球时间（北京时间，无时区）解析成带 `+08:00` 的 datetime。

    支持 `2026-11-29 23:00` / `2026-11-29 23:00:00` / `2026/11/29 23:00` /
    `11-29 23:00`。解析不了返回 None——**绝不猜成当前时间**。
    """
    text = str(value or '').strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y/%m/%d %H:%M', '%m-%d %H:%M'):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt == '%m-%d %H:%M':
            parsed = parsed.replace(year=datetime.now(SHANGHAI_TZ).year)
        return parsed.replace(tzinfo=SHANGHAI_TZ)
    return None


def shanghai_to_utc_epoch(value: Any) -> int | None:
    """澳客开球时间（北京时间）→ UTC epoch 秒。解析不了返回 None。

    这是**唯一**一处时区换算：`2026-11-29 23:00`（北京）→ `1795964400`
    （= 2026-11-29T15:00:00Z）。
    """
    parsed = parse_shanghai_datetime(value)
    if parsed is None:
        return None
    return int(parsed.timestamp())


def utc_epoch_to_text(epoch: Any) -> str:
    """epoch 秒 → `YYYY-MM-DDTHH:MMZ`（日志用，统一 UTC 表述）。"""
    try:
        moment = datetime.fromtimestamp(int(epoch), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return ''
    return moment.strftime('%Y-%m-%dT%H:%MZ')


# --------------------------------------------------------------------------- #
# 两张人工对照表
# --------------------------------------------------------------------------- #
def _load_json_map(path: Path, key: str) -> dict[str, Any]:
    """读一张表；读不到就是空表（不因此让链路失败）。按 mtime 缓存。"""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    slot = f'{key}_mtime'
    if _CACHE.get(slot) == mtime and isinstance(_CACHE.get(key), dict):
        return _CACHE[key]
    data: Any = {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    payload = data.get(key) if isinstance(data, dict) else None
    result = payload if isinstance(payload, dict) else {}
    _CACHE[key] = result
    _CACHE[slot] = mtime
    return result


def load_team_name_map(path: Path = TEAM_MAP_FILE) -> dict[str, list[str]]:
    """`{'摩雷伦斯': ['Moreirense'], ...}`（中文名 → API-Football 队名列表）。"""
    raw = _load_json_map(path, 'teams')
    out: dict[str, list[str]] = {}
    for cn, names in raw.items():
        key = str(cn or '').strip()
        if not key:
            continue
        values = names if isinstance(names, list) else [names]
        cleaned = [str(name).strip() for name in values if str(name or '').strip()]
        if cleaned:
            out[key] = cleaned
    return out


def load_league_map(path: Path = LEAGUE_MAP_FILE) -> dict[str, dict[str, Any]]:
    """`{'英超': {'id': 39, 'season': 2026}, ...}`（澳客联赛名 → API-Football 联赛）。"""
    raw = _load_json_map(path, 'leagues')
    out: dict[str, dict[str, Any]] = {}
    for name, spec in raw.items():
        key = str(name or '').strip()
        if not key or not isinstance(spec, dict):
            continue
        league_id = spec.get('id')
        try:
            league_id = int(league_id)
        except (TypeError, ValueError):
            continue
        season = spec.get('season')
        try:
            season = int(season) if season is not None else None
        except (TypeError, ValueError):
            season = None
        out[key] = {'id': league_id, 'season': season}
    return out


def _team_matches_map(cn_name: str, api_name: str, team_map: dict[str, list[str]]) -> bool:
    """队名是否在人工对照表里对上（**唯一**的队名判据）。"""
    if not cn_name or not api_name:
        return False
    aliases = team_map.get(cn_name) or []
    target = _norm_name(api_name)
    return any(_norm_name(alias) == target for alias in aliases)


def _norm_name(text: Any) -> str:
    return re.sub(r'\s+', ' ', str(text or '').strip()).lower()


def _has_team_map_entry(cn_name: str, team_map: dict[str, list[str]]) -> bool:
    return bool(cn_name) and cn_name in team_map


# --------------------------------------------------------------------------- #
# 匹配
# --------------------------------------------------------------------------- #
def _split_teams(record: dict[str, Any]) -> tuple[str, str]:
    """取本场主客队中文名：优先记录字段，否则从「A vs B」拆。"""
    home = str(record.get('home_team') or record.get('home') or '').strip()
    away = str(record.get('away_team') or record.get('away') or '').strip()
    if not home or not away:
        name = str(record.get('match') or record.get('cn_name') or '')
        if ' vs ' in name:
            parts = name.split(' vs ', 1)
            home = home or parts[0].strip()
            away = away or parts[1].strip()
    return home, away


def match_fixture(rec: Any, fixtures: Any, *,
                  team_map: dict[str, list[str]] | None = None,
                  tolerance_minutes: int = KICKOFF_TOLERANCE_MINUTES) -> dict[str, Any]:
    """在 fixtures 里找本场：**时间 + 球队两步都必须通过**。

    返回：
        {
          'fixture_id': str, 'matched': bool, 'reason': str,
          'candidates': int,            # 时间窗口内的场次数
          'home': str, 'away': str,     # 命中那条的 API-Football 队名
          'kickoff_delta_min': float | None,
          'nearest': str,               # 时间未命中时最近的场次（日志用）
          'unmapped_team': str,         # 队名不在对照表时的那个中文队名
          'detail': str,
        }

    `reason` 取值：
      * `no_kickoff`         —— 记录里没有开球时间
      * `no_candidates`      —— 时间窗口内零场（`nearest` 说明最近一场）
      * `team_not_in_map`    —— 队名不在 `team_name_map.json`（`unmapped_team`）
      * `team_mismatch`      —— 队名在表里，但窗口内的候选都不是它
      * `ambiguous`          —— 窗口内多场都对上队名（宁可缺数据）
      * `ok`                 —— 匹配成功
    """
    record = rec if isinstance(rec, dict) else {}
    rows = fixtures if isinstance(fixtures, list) else []
    team_table = team_map if isinstance(team_map, dict) else load_team_name_map()
    out: dict[str, Any] = {
        'fixture_id': '', 'matched': False, 'reason': '', 'candidates': 0,
        'home': '', 'away': '', 'kickoff_delta_min': None, 'nearest': '',
        'unmapped_team': '', 'detail': '', 'evidence': '',
    }

    kickoff_epoch = shanghai_to_utc_epoch(
        record.get('time') or record.get('match_time') or record.get('kickoff_time')
        or record.get('kickoff')
    )
    if kickoff_epoch is None:
        out['reason'] = 'no_kickoff'
        return out
    home_cn, away_cn = _split_teams(record)

    tolerance = max(0, int(tolerance_minutes)) * 60
    parsed: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        fixture = row.get('fixture') if isinstance(row.get('fixture'), dict) else {}
        teams = row.get('teams') if isinstance(row.get('teams'), dict) else {}
        home_block = teams.get('home') if isinstance(teams.get('home'), dict) else {}
        away_block = teams.get('away') if isinstance(teams.get('away'), dict) else {}
        epoch = fixture.get('timestamp')
        if epoch is None:
            # 没有 timestamp 时用 `date` 兜底（同样按 UTC 解析）。
            parsed_date = _parse_api_date(fixture.get('date'))
            epoch = int(parsed_date.timestamp()) if parsed_date else None
        try:
            epoch = int(epoch)
        except (TypeError, ValueError):
            continue
        parsed.append({
            'fixture_id': str(fixture.get('id') or ''),
            'home': str(home_block.get('name') or ''),
            'away': str(away_block.get('name') or ''),
            'epoch': epoch,
        })

    timed = [item for item in parsed if abs(item['epoch'] - kickoff_epoch) <= tolerance]
    out['candidates'] = len(timed)
    if not timed:
        if parsed:
            nearest = min(parsed, key=lambda item: abs(item['epoch'] - kickoff_epoch))
            delta_min = (nearest['epoch'] - kickoff_epoch) / 60.0
            out['nearest'] = (
                f"{nearest['home']} vs {nearest['away']} @ {utc_epoch_to_text(nearest['epoch'])}"
                f"（差 {delta_min:+.0f} 分钟）"
            )
        out['reason'] = 'no_candidates'
        return out

    # 第 2 步：球队。**只查人工对照表**，不做任何相似度推断。
    unmapped = [
        name for name in (home_cn, away_cn)
        if name and not _has_team_map_entry(name, team_table)
    ]
    if unmapped:
        out['reason'] = 'team_not_in_map'
        out['unmapped_team'] = unmapped[0]
        return out

    confirmed = [
        item for item in timed
        if _team_matches_map(home_cn, item['home'], team_table)
        and _team_matches_map(away_cn, item['away'], team_table)
    ]
    if not confirmed:
        out['reason'] = 'team_mismatch'
        out['detail'] = '；'.join(
            f"{item['fixture_id']} {item['home']} vs {item['away']}" for item in timed[:3]
        )
        return out
    if len(confirmed) > 1:
        out['reason'] = 'ambiguous'
        out['detail'] = '；'.join(
            f"{item['fixture_id']} {item['home']} vs {item['away']}" for item in confirmed[:3]
        )
        return out
    winner = confirmed[0]
    out.update({
        'fixture_id': winner['fixture_id'],
        'matched': True,
        'reason': 'ok',
        'home': winner['home'],
        'away': winner['away'],
        'kickoff_delta_min': round((winner['epoch'] - kickoff_epoch) / 60.0, 2),
        'evidence': f'{home_cn}/{away_cn} ↔ {winner["home"]}/{winner["away"]}',
    })
    return out


def _parse_api_date(value: Any) -> datetime | None:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_match_log(match: dict[str, Any], league: str = '') -> str:
    """一行日志，逐字符钉住（测试比对这几句）。

    用户要靠它确认工作状态，所以四类失败各自点名：
      成功、时间未命中（带最近一场）、队名不在对照表（请补充）、其它。
    """
    info = match if isinstance(match, dict) else {}
    prefix = f'league={league} ' if league else ''
    if info.get('matched'):
        return (
            f"🌍 [市场主源] 匹配 fixture={info.get('fixture_id')} "
            f"{info.get('home')} vs {info.get('away')} @ "
            f"{utc_epoch_to_text(int(info.get('epoch') or 0)) if info.get('epoch') else _epoch_from_delta(info)}"
            f"（时间差 {info.get('kickoff_delta_min')} 分钟，队名 {info.get('evidence')}）"
        )
    reason = str(info.get('reason') or 'unknown')
    if reason == 'no_kickoff':
        return f'ℹ️ [市场主源] 未匹配：记录里没有开球时间'
    if reason == 'no_candidates':
        nearest = str(info.get('nearest') or '')
        return (
            'ℹ️ [市场主源] 未匹配：时间窗口内 0 场候选'
            + (f'，最近一场是 {nearest}' if nearest else '')
        )
    if reason == 'team_not_in_map':
        return (
            f"ℹ️ [市场主源] 未匹配：队名 {info.get('unmapped_team') or '-'} "
            f"不在 team_name_map.json，请补充"
        )
    if reason == 'team_mismatch':
        return (
            f"ℹ️ [市场主源] 未匹配：时间窗口内 {info.get('candidates') or 0} 场候选，"
            f"队名均不在对照表（{info.get('detail') or '-'}）"
        )
    if reason == 'ambiguous':
        return (
            f"ℹ️ [市场主源] 未匹配：时间窗口内 {info.get('candidates') or 0} 场候选，"
            f"多场队名都对上（宁可缺数据）｜{info.get('detail') or '-'}"
        )
    return f'ℹ️ [市场主源] 未匹配：{reason}'


def _epoch_from_delta(info: dict[str, Any]) -> str:
    return ''


class FixtureScheduleFetcher:
    """当天赛程缓存：按 `(date, league_id)` 缓存，**一天一次**。

    为什么必须按联赛过滤：一天全球 857 场，同一分钟开赛的很多；拉全量再比，
    时间和队名都会撞。按联赛+赛季过滤后英超当天只有 6 场。
    """

    def __init__(self, fetch: Callable[..., Any] | None = None,
                 base_url: str = '', headers: dict[str, str] | None = None,
                 timeout: int = 20) -> None:
        self._fetch = fetch
        self._base_url = base_url
        self._headers = dict(headers or {})
        self._timeout = timeout
        self._cache: dict[tuple[str, Any], dict[str, Any]] = {}
        self.calls = 0

    def for_date(self, date_text: str, league_id: Any = None,
                 season: Any = None) -> dict[str, Any]:
        key = (str(date_text or '').strip(), league_id)
        if not key[0]:
            return {'available': False, 'fixtures': [], 'reason': 'no_date'}
        cached = self._cache.get(key)
        if isinstance(cached, dict):
            return dict(cached)
        out = self._request(key[0], league_id, season)
        self._cache[key] = dict(out)
        return out

    def _request(self, date_text: str, league_id: Any, season: Any) -> dict[str, Any]:
        fetch = self._fetch
        if not callable(fetch):
            return {'available': False, 'fixtures': [], 'reason': 'no_fetch'}
        params: dict[str, Any] = {'date': date_text}
        if league_id is not None:
            params['league'] = int(league_id)
        if season is not None:
            params['season'] = int(season)
        self.calls += 1
        try:
            resp = fetch(f'{self._base_url}/fixtures', headers=self._headers,
                         timeout=self._timeout, params=params)
        except TypeError:
            resp = fetch(f'{self._base_url}/fixtures')
        except Exception as exc:  # noqa: BLE001 - 赛程拿不到只是少一源
            return {'available': False, 'fixtures': [], 'reason': f'error:{type(exc).__name__}'}
        if resp is None:
            return {'available': False, 'fixtures': [], 'reason': 'network'}
        status = int(getattr(resp, 'status_code', 0) or 0)
        if status != 200:
            return {'available': False, 'fixtures': [], 'reason': f'http_{status}'}
        try:
            payload = resp.json() or {}
        except (ValueError, TypeError):
            payload = {}
        rows = payload.get('response') if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return {'available': False, 'fixtures': [], 'reason': 'bad_body'}
        return {'available': True, 'fixtures': rows, 'reason': 'ok'}
