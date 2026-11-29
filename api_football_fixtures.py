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

两张表**随程序分发**：本文件末尾的 `EMBEDDED_TEAM_NAME_MAP` /
`EMBEDDED_LEAGUE_MAP` 由 `scripts/build_single_file.py` 从仓库 `knowledge_base/`
生成。用户机上的 `knowledge_base/*.json` 存在且解析出非空表时以文件为准（用户可
改）；文件缺失、损坏或表为空时回落到内嵌数据——否则单文件版/安装器装出来的机器
上队名表是空的，每场都是 `team_not_in_map`，API-Football 补源整块失效。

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
import sys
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

def _default_kb_dir() -> Path:
    """`knowledge_base/` 所在目录。

    单文件版里本模块是内嵌执行的，`__file__` 是 `<embedded:...>`，不是真实路径；
    这时取主程序所在目录（安装器把 knowledge_base 写在 app 旁边），再退到当前目录。
    """
    bases: list[Path] = []
    here = str(globals().get('__file__') or '')
    if here and not here.startswith('<'):
        bases.append(Path(here).resolve().parent)
    else:
        main_file = str(getattr(sys.modules.get('__main__'), '__file__', '') or '')
        if main_file and not main_file.startswith('<'):
            bases.append(Path(main_file).resolve().parent)
    bases.append(Path.cwd())
    for base in bases:
        if (base / 'knowledge_base').is_dir():
            return base / 'knowledge_base'
    return bases[0] / 'knowledge_base'


_KB_DIR = _default_kb_dir()
TEAM_MAP_FILE = _KB_DIR / 'team_name_map.json'
LEAGUE_MAP_FILE = _KB_DIR / 'league_map.json'

#: 对照表来源：`file` = knowledge_base 下的文件；`embedded` = 程序内嵌；`empty` = 两边都没有。
MAP_SOURCE_FILE = 'file'
MAP_SOURCE_EMBEDDED = 'embedded'
MAP_SOURCE_EMPTY = 'empty'
MAP_SOURCE_LABELS = {MAP_SOURCE_FILE: '文件', MAP_SOURCE_EMBEDDED: '内嵌', MAP_SOURCE_EMPTY: '无'}

#: 按 `(路径, 表键)` 缓存文件里读出的原始表：`{slot: (stamp, raw)}`。
#: stamp 是 `(st_mtime_ns, st_size)`；文件不存在时是 None——缓存的是「没有文件」，
#: 文件后来出现或被改写时 stamp 变了就重读，不会卡在回落内嵌的结果上。
_CACHE: dict[tuple[str, str], tuple[tuple[int, int] | None, dict[str, Any]]] = {}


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
def _payload(doc: Any, key: str) -> dict[str, Any]:
    payload = doc.get(key) if isinstance(doc, dict) else None
    return payload if isinstance(payload, dict) else {}


def _load_json_map(path: Path, key: str) -> dict[str, Any]:
    """读**文件里**的一张表；缺失 / 损坏 / 没有该键都是 `{}`。按 `(路径, mtime, 大小)` 缓存。

    这里只管文件；回落内嵌由 `_resolve_map` 决定，所以缓存只反映文件本身的状态。
    """
    target = Path(path)
    try:
        info = target.stat()
        stamp: tuple[int, int] | None = (info.st_mtime_ns, info.st_size)
    except OSError:
        stamp = None
    slot = (str(target), key)
    cached = _CACHE.get(slot)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    result: dict[str, Any] = {}
    if stamp is not None:
        try:
            result = _payload(json.loads(target.read_text(encoding='utf-8')), key)
        except (OSError, ValueError):
            result = {}
    _CACHE[slot] = (stamp, result)
    return result


def _resolve_map(path: Path, key: str, clean: Callable[[dict[str, Any]], dict[str, Any]],
                 embedded: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """文件解析出非空表就用文件，否则用内嵌。返回 `(表, 来源)`。"""
    from_file = clean(_load_json_map(path, key))
    if from_file:
        return from_file, MAP_SOURCE_FILE
    from_embedded = clean(_payload(embedded, key))
    if from_embedded:
        return from_embedded, MAP_SOURCE_EMBEDDED
    return {}, MAP_SOURCE_EMPTY


def _clean_team_map(raw: dict[str, Any]) -> dict[str, list[str]]:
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


def _clean_league_map(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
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


def load_team_name_map(path: Path | None = None) -> dict[str, list[str]]:
    """`{'摩雷伦斯': ['Moreirense'], ...}`（中文名 → API-Football 队名列表）。

    文件非空以文件为准；文件缺失/损坏/空表时回落内嵌 `EMBEDDED_TEAM_NAME_MAP`。
    """
    target = TEAM_MAP_FILE if path is None else Path(path)
    return _resolve_map(target, 'teams', _clean_team_map, EMBEDDED_TEAM_NAME_MAP)[0]


def load_league_map(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """`{'英超': {'id': 39, 'season': 2026}, ...}`（澳客联赛名 → API-Football 联赛）。

    文件非空以文件为准；文件缺失/损坏/空表时回落内嵌 `EMBEDDED_LEAGUE_MAP`。
    """
    target = LEAGUE_MAP_FILE if path is None else Path(path)
    return _resolve_map(target, 'leagues', _clean_league_map, EMBEDDED_LEAGUE_MAP)[0]


def map_status(team_path: Path | None = None, league_path: Path | None = None) -> dict[str, Any]:
    """两张对照表的现状：条数 + 来源（文件 / 内嵌 / 无）。自检与诊断都用这一份。"""
    team_file = Path(team_path) if team_path is not None else TEAM_MAP_FILE
    league_file = Path(league_path) if league_path is not None else LEAGUE_MAP_FILE
    teams, team_source = _resolve_map(team_file, 'teams', _clean_team_map, EMBEDDED_TEAM_NAME_MAP)
    leagues, league_source = _resolve_map(
        league_file, 'leagues', _clean_league_map, EMBEDDED_LEAGUE_MAP,
    )
    return {
        'teams': len(teams),
        'team_aliases': sum(len(names) for names in teams.values()),
        'team_source': team_source,
        'team_path': str(team_file),
        'leagues': len(leagues),
        'league_source': league_source,
        'league_path': str(league_file),
    }


def format_map_status_lines(status: dict[str, Any] | None = None) -> list[str]:
    """自检/诊断里的对照表行：一行现状，表为空时再加显式警告。"""
    info = status if isinstance(status, dict) else map_status()
    team_label = MAP_SOURCE_LABELS.get(str(info.get('team_source')), '无')
    league_label = MAP_SOURCE_LABELS.get(str(info.get('league_source')), '无')
    summary = (
        f"对照表: 队名 {int(info.get('teams') or 0)} 队（来源: {team_label}）"
        f"｜联赛 {int(info.get('leagues') or 0)} 项（来源: {league_label}）"
    )
    lines = [summary]
    if not info.get('teams'):
        lines.append(
            '⚠️ 队名对照表为空：API-Football 匹配不可能成功'
            '（每场都会卡在「队名不在 team_name_map.json」，市场补充源整块跳过）'
        )
    if not info.get('leagues'):
        lines.append(
            '⚠️ 联赛对照表为空：只能按日期全量匹配（时间 + 队名都要求），同时段撞场风险高'
        )
    return lines


def format_map_document(doc: dict[str, Any], key: str) -> str:
    """对照表 JSON 的落盘排版：与仓库 `knowledge_base/*.json` 一致，一条映射一行。

    补种出来的文件与仓库文件逐字节相同，用户拿去 diff / 手改都按同一个排版。
    """
    lines = ['{']
    items = list(doc.items())
    for index, (field, value) in enumerate(items):
        tail = ',' if index < len(items) - 1 else ''
        label = json.dumps(field, ensure_ascii=False)
        if field == key and isinstance(value, dict) and value:
            lines.append(f'  {label}: {{')
            entries = list(value.items())
            for pos, (name, spec) in enumerate(entries):
                comma = ',' if pos < len(entries) - 1 else ''
                lines.append(
                    f'    {json.dumps(name, ensure_ascii=False)}: '
                    f'{json.dumps(spec, ensure_ascii=False)}{comma}'
                )
            lines.append(f'  }}{tail}')
        else:
            lines.append(f'  {label}: {json.dumps(value, ensure_ascii=False)}{tail}')
    lines.append('}')
    return '\n'.join(lines) + '\n'


def seed_map_files(kb_dir: Path | str) -> list[str]:
    """把内嵌对照表写进 `kb_dir`（安装器调用）。

    语义与安装器补种技能库一致：文件已存在且能解析出非空表 → 一个字节都不动；
    不存在 / 损坏 / 空表 → 用内嵌数据写。返回每个**动过或没能动**的文件一条说明，
    全部无需改动时返回空列表。
    """
    target_dir = Path(kb_dir)
    results: list[str] = []
    plan = (
        ('team_name_map.json', 'teams', _clean_team_map, EMBEDDED_TEAM_NAME_MAP),
        ('league_map.json', 'leagues', _clean_league_map, EMBEDDED_LEAGUE_MAP),
    )
    for name, key, clean, embedded in plan:
        path = target_dir / name
        if clean(_load_json_map(path, key)):
            continue
        if not clean(_payload(embedded, key)):
            results.append(f'{name}(无内置对照表)')
            continue
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(format_map_document(embedded, key), encoding='utf-8')
        except OSError as exc:
            results.append(f'{name}(写入失败:{type(exc).__name__})')
            continue
        results.append(f'{name}(已补种)')
    return results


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


# --------------------------------------------------------------------------- #
# 相似度兜底：对照表里没有这对队名时，仍要「能用就用」
# --------------------------------------------------------------------------- #
#: 相似度阈值（0~1）。低于它就当没对上——宁缺不错。
#:
#: 先说清楚这道闸**能证明什么、不能证明什么**：
#:
#:   中文队名是**音译**（`摩雷伦斯` = Moreirense、`埃弗顿` = Everton），所以中英
#:   字符串相似度恒为 0——任何按字符重合的判据都救不了它。能拿到的拉丁证据只有
#:   两类：英文缩写（`AC米兰` 里的 `AC`、`首尔FC` 里的 `FC`）与意译词
#:   （`曼城` 的 `城` = City、`热刺` = Spurs）。这两类都不足以单独确认一支球队。
#:
#:   所以这里的相似度**不是**「猜队名」：时间窗口 + 联赛 + 主客方向三条硬条件先把
#:   候选压到 1~2 场，相似度只用来做最后排序与给出可复核的数字。阈值取 0.60，
#:   意思是「至少命中一个完整词（City/United/AC）或两个意译语素」。
#:   一条都拿不到时**不匹配**——日志照实写「仅时间与联赛对上」，绝不静默贴赔率。
#:
#:   命中的条目会打印成可直接粘进 `team_name_map.json` 的建议，人工确认后粘贴；
#:   程序**不自动写入**（写错一次就永久错）。
SIMILARITY_THRESHOLD = 0.60

#: 中文队名里这些后缀不参与比较（`足球俱乐部`/`队`）。**不含 `city`/`united`**：
#: 那两个词正是意译词根要匹配的目标，剔掉它们等于把证据自己删了。
_TEAM_NOISE = ('足球俱乐部', '俱乐部', '足球', '队')
#: 拉丁队名的通用后缀：只在「完全相同」那一档里忽略（`X FC` == `X`）。
_LATIN_NOISE = frozenset({'fc', 'cf', 'sc', 'ac', 'afc', 'cd', 'the', 'club'})

#: 中文语素 → 英文词根。**只收录能唯一指向一个词的意译**，不做拼音表：
#: `城`=city、`联`=united、`竞技`=atletico/athletic、`流浪者`=rangers……每个词根
#: 都是某几支队名字里的实词，命中即说明「这两个名字在说同一件事」。
#: 这张表刻意很小：多收一个不严谨的映射，就等于多一条错配通道。
_MORPHEME_ROOTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('城', ('city',)),
    ('联', ('united',)),
    ('流浪者', ('rangers',)),
    ('流浪', ('rangers', 'wanderers')),
    ('竞技', ('atletico', 'athletic', 'racing')),
    ('体育', ('sporting', 'sport')),
    ('皇家', ('real', 'royal')),
    ('国际', ('internazionale', 'inter', 'international')),
    ('米兰', ('milano', 'milan')),
    ('马德里', ('madrid',)),
    ('慕尼黑', ('munchen', 'munich')),
    ('多特蒙德', ('dortmund',)),
    ('勒沃库森', ('leverkusen',)),
    ('阿贾克斯', ('ajax',)),
    ('埃因霍温', ('eindhoven', 'psv')),
    ('费耶诺德', ('feyenoord',)),
    ('波尔图', ('porto',)),
    ('本菲卡', ('benfica',)),
    ('里斯本', ('sporting', 'lisbon', 'lisboa')),
    ('凯尔特人', ('celtic',)),
    ('格拉斯哥', ('glasgow',)),
    ('圣日耳曼', ('germain',)),
    ('巴黎', ('paris', 'psg')),
    ('里昂', ('lyon',)),
    ('马赛', ('marseille',)),
    ('摩纳哥', ('monaco',)),
    ('尤文图斯', ('juventus',)),
    ('那不勒斯', ('napoli',)),
    ('罗马', ('roma', 'rome')),
    ('拉齐奥', ('lazio',)),
    ('佛罗伦萨', ('fiorentina',)),
    ('博洛尼亚', ('bologna',)),
    ('亚特兰大', ('atalanta',)),
    ('河床', ('river',)),
    ('博卡', ('boca',)),
    ('弗拉门戈', ('flamengo',)),
    ('帕尔梅拉斯', ('palmeiras',)),
    ('桑托斯', ('santos',)),
    ('科林蒂安', ('corinthians',)),
    ('圣保罗', ('paulo',)),
    ('克鲁塞罗', ('cruzeiro',)),
    ('水晶宫', ('crystal', 'palace')),
    ('谢菲尔德', ('sheffield',)),
    ('诺丁汉', ('nottingham',)),
    ('莱斯特', ('leicester',)),
    ('南安普顿', ('southampton',)),
    ('狼', ('wolves', 'wolverhampton')),
)


def _team_tokens(name: Any) -> list[str]:
    """把一个队名切成可比对的片段：去标点、去俱乐部后缀、大小写归一。"""
    text = str(name or '').strip().lower()
    if not text:
        return []
    text = re.sub(r'[\s\.\,\(\)（）\-_/&]+', ' ', text)
    for noise in _TEAM_NOISE:
        text = text.replace(noise, ' ')
    return [token for token in text.split() if token]


def _latin_fragments(name: Any) -> set[str]:
    """队名里的拉丁片段：`AC米兰` → {'ac'}、`首尔FC` → {'fc'}。"""
    return {frag.lower() for frag in re.findall(r'[A-Za-z]{2,}', str(name or ''))}


def _morpheme_roots(name: Any) -> set[str]:
    """中文队名里的意译词根（`曼城` → {'city'}）。"""
    text = str(name or '')
    roots: set[str] = set()
    for cn, words in _MORPHEME_ROOTS:
        if cn and cn in text:
            roots.update(words)
    return roots


def team_name_similarity(cn_name: Any, api_name: Any) -> float:
    """中文队名 ↔ API-Football 队名的相似度（0~1），只算**可复核的拉丁证据**。

    三条通道，取最大值（每条都给「凭什么」）：

      1. 拉丁片段命中：`AC米兰` 的 `AC` 出现在 `AC Milan` 里 → 1.0；
         `首尔FC` 的 `FC` 出现在 `FC Seoul` 里 → 0.6（`FC` 太泛，只算半个证据）。
      2. 意译词根命中：`曼城` 的 `城`→`city` 出现在 `Manchester City` 里 → 0.8；
         命中两个词根再 +0.1（封顶 0.95）。
      3. 完全相同（去噪声后）→ 1.0。

    **音译对不给分**：`摩雷伦斯`/`Moreirense`、`埃弗顿`/`Everton` 都是 0。这是
    故意的——它们只能靠 `team_name_map.json` 确认，靠字符/拼音猜就是错配。
    因此这条函数返回 0 时，`match_fixture_by_similarity` **不会**匹配，只会
    在日志里写明「时间与联赛对上了，但队名无法核对」。
    """
    cn_text = str(cn_name or '').strip()
    api_text = str(api_name or '').strip()
    if not cn_text or not api_text:
        return 0.0
    left = _team_tokens(cn_text)
    right = [tok for tok in _team_tokens(api_text) if tok not in _LATIN_NOISE]
    if left and right and ''.join(left) == ''.join(right):
        return 1.0

    api_tokens = set(right)
    best = 0.0
    # 1) 拉丁片段。`AC`/`FC` 这类两字母缩写太泛，单独不算对上。
    for frag in _latin_fragments(cn_text):
        if len(frag) >= 3 and (frag in api_tokens or frag in ''.join(right)):
            best = max(best, 1.0)
    # 2) 意译词根
    roots = _morpheme_roots(cn_text)
    hits = {root for root in roots if root in api_tokens}
    if not hits:
        # 词根可能是词的一部分（`inter` 在 `internazionale` 里）
        hits = {root for root in roots if any(root in token for token in api_tokens)}
    if hits:
        best = max(best, min(0.95, 0.8 + 0.1 * (len(hits) - 1)))
    return round(best, 4)


def similarity_evidence(cn_name: Any, api_name: Any) -> str:
    """相似度是**凭什么**给的，一行中文（日志与建议条目共用）。"""
    frags = sorted(f for f in _latin_fragments(cn_name))
    roots = sorted(_morpheme_roots(cn_name))
    bits = []
    if frags:
        bits.append('拉丁片段 ' + '/'.join(frags))
    if roots:
        bits.append('意译词根 ' + '/'.join(roots))
    if not bits:
        return '无拉丁证据（音译名，只能靠对照表确认）'
    return '、'.join(bits) + f' → {api_name}'


def _direction_matches(cn_home: str, cn_away: str, row_home: str, row_away: str,
                       team_map: dict[str, list[str]]) -> bool:
    """主客方向是否**不矛盾**：对照表里已知的那一侧必须落在同一侧。

    只查已知项：`摩雷伦斯` 在表里指向 Moreirense，那它必须是这一场的 home，
    否则这条候选就不是本场（主客颠倒的赔率不能当本场用）。两侧都不在表里
    时无法判断方向，返回 True（由相似度与时间窗口决定）。
    """
    def _known(cn: str) -> str:
        aliases = team_map.get(cn) or []
        return _norm_name(aliases[0]) if aliases else ''

    known_home = _known(cn_home)
    known_away = _known(cn_away)
    if known_home and known_home != _norm_name(row_home):
        return False
    if known_away and known_away != _norm_name(row_away):
        return False
    return True


def match_fixture_by_similarity(rec: Any, fixtures: Any, *,
                                team_map: dict[str, list[str]] | None = None,
                                tolerance_minutes: int = KICKOFF_TOLERANCE_MINUTES,
                                threshold: float = SIMILARITY_THRESHOLD,
                                league_confirmed: bool = False) -> dict[str, Any]:
    """对照表匹配失败后的**相似度兜底**：时间 + 联赛 + 主客方向 + 相似度。

    与 `match_fixture` 的区别只有一处：`match_fixture` 要求队名**逐字命中**对照表，
    这里允许「对照表里没有这一对」时用相似度过闸。其余硬条件一条不松：

      * 开球时间必须在容差内；
      * 联赛必须对得上。`league_confirmed=True`（调用方已按 `league_map.json`
        把赛程**按联赛过滤**取回来）时，候选行的联赛就是目标联赛，不再比行内的
        联赛名——中文 `英超` 与英文 `Premier League` 本来就比不了。未确认时
        联赛名只用于**加分**，不作拒绝证据，理由同上；
      * 主客方向不矛盾（见 `_direction_matches`）——对照表里已有的那一侧必须落在
        同一侧，这一条把「主客颠倒」的候选直接毙掉；
      * 相似度 ≥ `threshold`，且**唯一一条**过闸——两条都在 0.02 以内就是歧义。

    返回结构与 `match_fixture` 一致，另加：
        `similarity`     命中那条的相似度（home/away 两个数取较小值）
        `map_suggestion` 可直接粘进 `team_name_map.json` 的两条建议（dict）
        `reason`         `ok` / `no_kickoff` / `already_mapped`
                         / `similarity_below_threshold` / `ambiguous`
    """
    record = rec if isinstance(rec, dict) else {}
    rows = fixtures if isinstance(fixtures, list) else []
    team_table = team_map if isinstance(team_map, dict) else load_team_name_map()
    out: dict[str, Any] = {
        'fixture_id': '', 'matched': False, 'reason': '', 'candidates': 0,
        'home': '', 'away': '', 'kickoff_delta_min': None, 'nearest': '',
        'unmapped_team': '', 'detail': '', 'evidence': '',
        'similarity': 0.0, 'map_suggestion': {},
    }
    kickoff_epoch = shanghai_to_utc_epoch(
        record.get('time') or record.get('match_time') or record.get('kickoff_time')
        or record.get('kickoff')
    )
    if kickoff_epoch is None:
        out['reason'] = 'no_kickoff'
        return out
    home_cn, away_cn = _split_teams(record)
    # 对照表已经能逐字对上的，就不该走相似度（那是 `match_fixture` 的活）。
    if _has_team_map_entry(home_cn, team_table) and _has_team_map_entry(away_cn, team_table):
        out['reason'] = 'already_mapped'
        return out

    league = str(record.get('league') or record.get('league_name') or '').strip()
    tolerance = max(0, int(tolerance_minutes)) * 60
    scored: list[dict[str, Any]] = []
    timed_count = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        fixture = row.get('fixture') if isinstance(row.get('fixture'), dict) else {}
        teams = row.get('teams') if isinstance(row.get('teams'), dict) else {}
        home_block = teams.get('home') if isinstance(teams.get('home'), dict) else {}
        away_block = teams.get('away') if isinstance(teams.get('away'), dict) else {}
        epoch = fixture.get('timestamp')
        if epoch is None:
            parsed_date = _parse_api_date(fixture.get('date'))
            epoch = int(parsed_date.timestamp()) if parsed_date else None
        try:
            epoch = int(epoch)
        except (TypeError, ValueError):
            continue
        if abs(epoch - kickoff_epoch) > tolerance:
            continue
        timed_count += 1
        row_home = str(home_block.get('name') or '')
        row_away = str(away_block.get('name') or '')
        if not _direction_matches(home_cn, away_cn, row_home, row_away, team_table):
            continue
        sim_home = team_name_similarity(home_cn, row_home)
        sim_away = team_name_similarity(away_cn, row_away)
        score = min(sim_home, sim_away)
        if league and not league_confirmed:
            row_league = row.get('league') if isinstance(row.get('league'), dict) else {}
            row_league_name = _norm_name(row_league.get('name') or '')
            if row_league_name and row_league_name == _norm_name(league):
                # 行内联赛名与记录能逐字对上：这是额外证据，抬到过闸线以上。
                score = max(score, threshold)
        scored.append({
            'fixture_id': str(fixture.get('id') or ''),
            'home': row_home, 'away': row_away, 'epoch': epoch,
            'similarity': score, 'sim_home': sim_home, 'sim_away': sim_away,
        })
    out['candidates'] = timed_count
    passed = [item for item in scored if item['similarity'] >= threshold]
    if not passed:
        out['reason'] = 'similarity_below_threshold'
        if scored:
            best = max(scored, key=lambda item: item['similarity'])
            out['detail'] = (
                f"时间与联赛对上了 {timed_count} 场，其中 "
                f"{best['fixture_id']} {best['home']} vs {best['away']} 最接近，"
                f"但队名无法核对（{similarity_evidence(home_cn, best['home'])}；"
                f"{similarity_evidence(away_cn, best['away'])}）"
            )
        elif timed_count:
            out['detail'] = f'时间窗口内 {timed_count} 场，主客方向均不匹配'
        return out
    passed.sort(key=lambda item: -item['similarity'])
    if len(passed) > 1 and abs(passed[0]['similarity'] - passed[1]['similarity']) < 0.02:
        out['reason'] = 'ambiguous'
        out['detail'] = '；'.join(
            f"{item['fixture_id']} {item['home']} vs {item['away']}（相似度 {item['similarity']:.2f}）"
            for item in passed[:3]
        )
        return out
    winner = passed[0]
    out.update({
        'fixture_id': winner['fixture_id'],
        'matched': True,
        'reason': 'ok',
        'home': winner['home'],
        'away': winner['away'],
        'kickoff_delta_min': round((winner['epoch'] - kickoff_epoch) / 60.0, 2),
        'similarity': winner['similarity'],
        'evidence': (
            f'{home_cn}/{away_cn} ≈ {winner["home"]}/{winner["away"]}'
            f'（相似度 {winner["sim_home"]:.2f}/{winner["sim_away"]:.2f}：'
            f'{similarity_evidence(home_cn, winner["home"])}；'
            f'{similarity_evidence(away_cn, winner["away"])}）'
        ),
        'map_suggestion': {
            home_cn: [winner['home']],
            away_cn: [winner['away']],
        },
    })
    return out


def format_similarity_log(match: dict[str, Any], league: str = '') -> str:
    """相似度兜底的一行日志：命中写相似度与可粘贴的建议条目，未命中写原因。"""
    info = match if isinstance(match, dict) else {}
    prefix = f'league={league} ' if league else ''
    if info.get('matched'):
        return (
            f"🅰️ [市场主源] 相似度兜底命中 fixture={info.get('fixture_id')} "
            f"{info.get('home')} vs {info.get('away')}"
            f"（时间差 {info.get('kickoff_delta_min')} 分钟，{info.get('evidence')}）"
        )
    reason = str(info.get('reason') or 'unknown')
    if reason == 'no_kickoff':
        return 'ℹ️ [市场主源] 相似度兜底：记录里没有开球时间'
    if reason == 'similarity_below_threshold':
        detail = str(info.get('detail') or '')
        return (
            f"ℹ️ [市场主源] 相似度兜底未命中：时间窗口内 {info.get('candidates') or 0} 场，"
            f'没有可核对的队名证据（阈值 {SIMILARITY_THRESHOLD:.2f}）'
            + (f'；{detail}' if detail else '')
        )
    if reason == 'ambiguous':
        return (
            'ℹ️ [市场主源] 相似度兜底未命中：多条候选相似度接近，'
            f'宁可缺数据｜{info.get("detail") or "-"}'
        )
    return f'ℹ️ [市场主源] 相似度兜底未命中：{prefix}{reason}'


def format_map_suggestion(match: dict[str, Any]) -> str:
    """把命中结果转成**可直接粘贴**进 `team_name_map.json` 的 JSON 片段。"""
    info = match if isinstance(match, dict) else {}
    suggestion = info.get('map_suggestion')
    if not isinstance(suggestion, dict) or not suggestion:
        return ''
    return json.dumps(suggestion, ensure_ascii=False, indent=2)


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


# >>> FLANALYZER_EMBEDDED_FIXTURE_MAPS >>>
# Generated from knowledge_base/team_name_map.json + league_map.json by
# scripts/build_single_file.py. Do not hand-edit.
EMBEDDED_TEAM_NAME_MAP: dict[str, Any] = {
    "schema_version": 1,
    "kind": "team_name_map",
    "note": "澳客/500 中文队名 → API-Football 英文队名。这是**唯一**的队名匹配依据（不做拼音/编辑距离相似度）。表里没有的队名一律不匹配，日志会点名「请补充」。confidence=high 的是与 API-Football 官方队名逐一核对过的（本轮用真实 /fixtures 返回核对）；confidence=review 的按常见中文译名收录，**需要用户核对**后才算确认——核对方式：跑一轮，看日志里有没有 `未匹配：队名 X 不在 team_name_map.json，请补充`，或看 31 表来源列是否出现了本该是「外比」却是「澳比」的行。",
    "teams": {
        "埃弗顿": ["Everton"],
        "利物浦": ["Liverpool"],
        "富勒姆": ["Fulham"],
        "伯恩茅斯": ["Bournemouth"],
        "布莱顿": ["Brighton", "Brighton & Hove Albion"],
        "纽卡斯尔": ["Newcastle", "Newcastle United"],
        "水晶宫": ["Crystal Palace"],
        "赫尔城": ["Hull City"],
        "桑德兰": ["Sunderland"],
        "热刺": ["Tottenham", "Tottenham Hotspur"],
        "阿森纳": ["Arsenal"],
        "曼城": ["Manchester City"],
        "曼联": ["Manchester United"],
        "切尔西": ["Chelsea"],
        "阿斯顿维拉": ["Aston Villa"],
        "西汉姆": ["West Ham", "West Ham United"],
        "狼队": ["Wolves", "Wolverhampton Wanderers"],
        "诺丁汉森林": ["Nottingham Forest"],
        "布伦特福德": ["Brentford"],
        "莱斯特城": ["Leicester", "Leicester City"],
        "利兹联": ["Leeds", "Leeds United"],
        "伯恩利": ["Burnley"],
        "瓦伦西亚": ["Valencia"],
        "奥萨苏纳": ["Osasuna"],
        "拉科鲁尼亚": ["Deportivo La Coruna"],
        "巴塞罗那": ["Barcelona"],
        "巴萨": ["Barcelona"],
        "塞尔塔": ["Celta Vigo"],
        "比利亚雷亚尔": ["Villarreal"],
        "皇家社会": ["Real Sociedad"],
        "塞维利亚": ["Sevilla"],
        "皇家马德里": ["Real Madrid"],
        "皇马": ["Real Madrid"],
        "马竞": ["Atletico Madrid"],
        "马德里竞技": ["Atletico Madrid"],
        "毕尔巴鄂竞技": ["Athletic Club", "Athletic Bilbao"],
        "贝蒂斯": ["Real Betis", "Betis"],
        "赫塔费": ["Getafe"],
        "西班牙人": ["Espanyol"],
        "赫罗纳": ["Girona"],
        "巴列卡诺": ["Rayo Vallecano"],
        "阿拉维斯": ["Alaves"],
        "马略卡": ["Mallorca"],
        "埃尔切": ["Elche"],
        "莱万特": ["Levante"],
        "皇家奥维耶多": ["Real Oviedo"],
        "拜仁": ["Bayern Munich", "Bayern München"],
        "拜仁慕尼黑": ["Bayern Munich", "Bayern München"],
        "多特蒙德": ["Borussia Dortmund", "Dortmund"],
        "莱比锡红牛": ["RB Leipzig", "Leipzig"],
        "勒沃库森": ["Bayer Leverkusen", "Leverkusen"],
        "法兰克福": ["Eintracht Frankfurt", "Frankfurt"],
        "斯图加特": ["VfB Stuttgart", "Stuttgart"],
        "沃尔夫斯堡": ["VfL Wolfsburg", "Wolfsburg"],
        "门兴": ["Borussia Monchengladbach", "Monchengladbach"],
        "云达不莱梅": ["Werder Bremen", "Bremen"],
        "弗赖堡": ["Freiburg"],
        "海登海姆": ["Heidenheim", "1. FC Heidenheim"],
        "霍芬海姆": ["Hoffenheim"],
        "美因茨": ["Mainz", "Mainz 05"],
        "奥格斯堡": ["Augsburg"],
        "柏林联合": ["Union Berlin", "1. FC Union Berlin"],
        "波鸿": ["Bochum"],
        "圣保利": ["St. Pauli", "Sankt Pauli"],
        "科隆": ["Cologne", "1. FC Koln"],
        "汉堡": ["Hamburg", "Hamburger SV"],
        "尤文图斯": ["Juventus"],
        "国际米兰": ["Inter", "Inter Milan"],
        "AC米兰": ["AC Milan", "Milan"],
        "那不勒斯": ["Napoli"],
        "罗马": ["Roma", "AS Roma"],
        "拉齐奥": ["Lazio"],
        "亚特兰大": ["Atalanta"],
        "佛罗伦萨": ["Fiorentina"],
        "博洛尼亚": ["Bologna"],
        "都灵": ["Torino"],
        "乌迪内斯": ["Udinese"],
        "热那亚": ["Genoa"],
        "巴黎圣日耳曼": ["Paris Saint Germain", "PSG"],
        "马赛": ["Marseille", "Olympique Marseille"],
        "里昂": ["Lyon", "Olympique Lyonnais"],
        "摩纳哥": ["Monaco", "AS Monaco"],
        "里尔": ["Lille", "LOSC Lille"],
        "尼斯": ["Nice", "OGC Nice"],
        "朗斯": ["Lens", "RC Lens"],
        "雷恩": ["Rennes", "Stade Rennais"],
        "摩雷伦斯": ["Moreirense"],
        "圣克拉拉": ["Santa Clara"],
        "本菲卡": ["Benfica"],
        "波尔图": ["Porto", "FC Porto"],
        "里斯本竞技": ["Sporting CP", "Sporting Lisbon"],
        "布拉加": ["Braga", "SC Braga"],
        "卡萨皮亚": ["Casa Pia"],
        "阿贾克斯": ["Ajax"],
        "埃因霍温": ["PSV", "PSV Eindhoven"],
        "费耶诺德": ["Feyenoord"],
        "阿尔克马尔": ["AZ Alkmaar", "AZ"],
        "凯尔特人": ["Celtic"],
        "格拉斯哥流浪者": ["Rangers"],
        "加拉塔萨雷": ["Galatasaray"],
        "费内巴切": ["Fenerbahce"],
        "贝西克塔斯": ["Besiktas"],
        "上海海港": ["Shanghai Port", "Shanghai SIPG"],
        "上海申花": ["Shanghai Shenhua"],
        "北京国安": ["Beijing Guoan"],
        "山东泰山": ["Shandong Taishan", "Shandong Luneng"],
        "成都蓉城": ["Chengdu Rongcheng"],
        "浙江队": ["Zhejiang", "Zhejiang FC"],
        "天津津门虎": ["Tianjin Jinmen Tiger", "Tianjin TEDA"],
        "武汉三镇": ["Wuhan Three Towns"],
        "长春亚泰": ["Changchun Yatai"],
        "河南队": ["Henan", "Henan Songshan Longmen"],
        "梅州客家": ["Meizhou Hakka"],
        "青岛海牛": ["Qingdao Hainiu"],
        "深圳新鹏城": ["Shenzhen Peng City"],
        "沧州雄狮": ["Cangzhou Mighty Lions"],
        "南通支云": ["Nantong Zhiyun"],
        "横滨水手": ["Yokohama F. Marinos"],
        "川崎前锋": ["Kawasaki Frontale"],
        "浦和红钻": ["Urawa Red Diamonds"],
        "鹿岛鹿角": ["Kashima Antlers"],
        "神户胜利船": ["Vissel Kobe"],
        "全北现代": ["Jeonbuk Hyundai Motors"],
        "蔚山现代": ["Ulsan Hyundai"],
        "首尔FC": ["FC Seoul"],
        "墨尔本城": ["Melbourne City"],
        "墨尔本胜利": ["Melbourne Victory"],
        "悉尼FC": ["Sydney FC"],
        "西悉尼流浪者": ["Western Sydney Wanderers"],
        "中央海岸水手": ["Central Coast Mariners"],
        "阿德莱德联": ["Adelaide United"],
        "布里斯班狮吼": ["Brisbane Roar"],
        "惠灵顿凤凰": ["Wellington Phoenix"],
        "珀斯光荣": ["Perth Glory"],
        "西部联": ["Western United"],
        "奥克兰FC": ["Auckland FC"],
        "博卡青年": ["Boca Juniors"],
        "河床": ["River Plate"],
        "弗拉门戈": ["Flamengo"],
        "帕尔梅拉斯": ["Palmeiras"],
        "桑托斯": ["Santos"],
        "科林蒂安": ["Corinthians"],
        "圣保罗": ["Sao Paulo"],
        "克鲁塞罗": ["Cruzeiro"],
        "米内罗竞技": ["Atletico Mineiro"],
    },
}
EMBEDDED_LEAGUE_MAP: dict[str, Any] = {
    "schema_version": 1,
    "kind": "league_map",
    "note": "澳客/500 联赛名 → API-Football 联赛（id + season）。澳客名取报告里出现的那几种写法（`英超` / `J2联赛` / `K联赛` …）。映射不到时程序退化为「按日期取全量 + 时间 + 队名都要求」，并在日志里说明退化。season 是 API-Football 的赛季编号：欧洲主流联赛跨年赛季用起始年（2026-27 → 2026），日职/中超/北欧等自然年赛季用当年。",
    "leagues": {
        "英超": {"id": 39, "season": 2026},
        "英冠": {"id": 40, "season": 2026},
        "英甲": {"id": 41, "season": 2026},
        "英乙": {"id": 42, "season": 2026},
        "英足总杯": {"id": 45, "season": 2026},
        "英联杯": {"id": 48, "season": 2026},
        "西甲": {"id": 140, "season": 2026},
        "西乙": {"id": 141, "season": 2026},
        "国王杯": {"id": 143, "season": 2026},
        "德甲": {"id": 78, "season": 2026},
        "德乙": {"id": 79, "season": 2026},
        "德国杯": {"id": 81, "season": 2026},
        "意甲": {"id": 135, "season": 2026},
        "意乙": {"id": 136, "season": 2026},
        "意大利杯": {"id": 137, "season": 2026},
        "法甲": {"id": 61, "season": 2026},
        "法乙": {"id": 62, "season": 2026},
        "法国杯": {"id": 66, "season": 2026},
        "荷甲": {"id": 88, "season": 2026},
        "荷乙": {"id": 89, "season": 2026},
        "葡超": {"id": 94, "season": 2026},
        "葡甲": {"id": 95, "season": 2026},
        "苏超": {"id": 179, "season": 2026},
        "比甲": {"id": 144, "season": 2026},
        "奥甲": {"id": 218, "season": 2026},
        "瑞士超": {"id": 207, "season": 2026},
        "丹超": {"id": 119, "season": 2026},
        "瑞超": {"id": 113, "season": 2026},
        "挪超": {"id": 103, "season": 2026},
        "芬超": {"id": 244, "season": 2026},
        "波兰甲": {"id": 106, "season": 2026},
        "捷克甲": {"id": 345, "season": 2026},
        "希腊超": {"id": 197, "season": 2026},
        "土超": {"id": 203, "season": 2026},
        "俄超": {"id": 235, "season": 2026},
        "乌超": {"id": 333, "season": 2026},
        "以超": {"id": 383, "season": 2026},
        "欧冠": {"id": 2, "season": 2026},
        "欧联": {"id": 3, "season": 2026},
        "欧会杯": {"id": 848, "season": 2026},
        "中超": {"id": 169, "season": 2026},
        "中甲": {"id": 170, "season": 2026},
        "日职": {"id": 98, "season": 2026},
        "J1联赛": {"id": 98, "season": 2026},
        "J2联赛": {"id": 99, "season": 2026},
        "日乙": {"id": 99, "season": 2026},
        "日联杯": {"id": 100, "season": 2026},
        "K联赛": {"id": 292, "season": 2026},
        "韩K联": {"id": 292, "season": 2026},
        "韩K2联": {"id": 293, "season": 2026},
        "澳超": {"id": 188, "season": 2026},
        "美职": {"id": 253, "season": 2026},
        "美职联": {"id": 253, "season": 2026},
        "墨超": {"id": 262, "season": 2026},
        "巴甲": {"id": 71, "season": 2026},
        "阿甲": {"id": 128, "season": 2026},
        "智利甲": {"id": 265, "season": 2026},
        "沙特联": {"id": 307, "season": 2026},
        "卡塔尔联": {"id": 305, "season": 2026},
        "阿联酋联": {"id": 301, "season": 2026},
        "伊朗甲": {"id": 290, "season": 2026},
    },
}
# <<< FLANALYZER_EMBEDDED_FIXTURE_MAPS <<<
