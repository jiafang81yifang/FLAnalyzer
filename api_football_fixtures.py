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
  * 主表和别名都未命中时才走 `learn_unmapped_fixture`：先按 ±15 分钟
    丢掉窗外场次，联赛已映射时再收窄到同联赛；唯一锁定或双侧交叉印证
    之后才可能写入，并标 `source=auto`。多候选、窗外、有冲突只进候补，
    不进正式库，也不贴这场赔率。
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
import os
import re
import sys
import tempfile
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


def _team_alias_values(names: Any) -> list[str]:
    """一条队名条目里的英文名。

    人工表是 `["Liverpool"]`。自动写入的是 `{"names": ["WSG Wattens"], "source": "auto"}`。
    两种都收成英文名列表，匹配逻辑不用关心来源。
    """
    if isinstance(names, dict):
        nested = names.get('names')
        if not isinstance(nested, list):
            nested = names.get('aliases')
        names = nested if isinstance(nested, list) else []
    values = names if isinstance(names, list) else [names]
    cleaned: list[str] = []
    for name in values:
        if isinstance(name, dict):
            continue
        text = str(name or '').strip()
        if text:
            cleaned.append(text)
    return cleaned


def _clean_team_map(raw: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for cn, names in raw.items():
        key = str(cn or '').strip()
        if not key:
            continue
        cleaned = _team_alias_values(names)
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


def _load_json_doc(path: Path) -> dict[str, Any]:
    """读整份 JSON 文档（保留 note / 额外顶层字段）。缺失或坏掉 → `{}`。"""
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _merge_map_payload(file_payload: dict[str, Any],
                       embedded_payload: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    """内嵌 ∪ 文件：**同名键以内嵌为准**，文件独有键原样保留。

    为什么以内嵌为准：内嵌表每一条英文名都用真实
    `/teams?league=<id>&season=<season>` 的 `team.name` 核对过（见
    `tests/fixtures/api_football_teams_snapshot.json`）。旧版本写进用户文件的
    值可能是错的（r10 的 `全北现代 → Jeonbuk Hyundai Motors`，API 实际返回
    `Jeonbuk Motors`），不覆盖就永远修不掉。

    返回 `(合并结果, 新增键数, 修正键数)`：
      * 新增 = 内嵌有、文件没有的键；
      * 修正 = 两边都有但值不同（键顺序不算差异）。
    """
    merged: dict[str, Any] = {}
    added = 0
    corrected = 0
    for name, spec in embedded_payload.items():
        merged[name] = spec
        if name not in file_payload:
            added += 1
        elif file_payload[name] != spec:
            corrected += 1
    for name, spec in file_payload.items():
        # 文件独有：用户自己加的队，一个都不删。
        if name not in merged:
            merged[name] = spec
    return merged, added, corrected


def _upgrade_note(added: int, corrected: int, unit: str) -> str:
    parts: list[str] = []
    if added:
        parts.append(f'+{added}{unit}')
    if corrected:
        parts.append(f'修正{corrected}条')
    return '/'.join(parts)


def seed_map_files(kb_dir: Path | str) -> list[str]:
    """把内嵌对照表同步进 `kb_dir`（安装器调用）。

    三种情形，逐文件处理：

      1. **文件缺失 / 损坏 / 空表** → 整份用内嵌数据写，结果 `(已补种)`。
      2. **文件能解析** → **合并**：结果 = 内嵌表 ∪ 文件表，同名键以内嵌为准，
         文件独有键（用户自己加的队）原样保留。合并结果与磁盘现有内容完全一致
         时**一个字节都不动**、也不进结果列表；有变化才写，并报出新增/修正条数。
      3. 内嵌表为空 → `(无内置对照表)`，不写。

    第 2 条是本轮修的缺陷：旧实现「文件能解析就跳过」，于是从 r10 升级上来的
    用户永远停在 145 队旧表，`EMBEDDED_TEAM_NAME_MAP` 的 499 队一条都用不上——
    「装上了但没生效」。

    返回每个**动过或没能动**的文件一条说明，全部无需改动时返回空列表。
    """
    target_dir = Path(kb_dir)
    results: list[str] = []
    plan = (
        ('team_name_map.json', 'teams', _clean_team_map, EMBEDDED_TEAM_NAME_MAP, '队'),
        ('league_map.json', 'leagues', _clean_league_map, EMBEDDED_LEAGUE_MAP, '项'),
    )
    for name, key, clean, embedded, unit in plan:
        path = target_dir / name
        embedded_payload = clean(_payload(embedded, key))
        if not embedded_payload:
            results.append(f'{name}(无内置对照表)')
            continue
        disk_doc = _load_json_doc(path)
        disk_payload = clean(_payload(disk_doc, key))
        if not disk_payload:
            # 缺失 / 损坏 / 空表：没有可保留的用户内容，整份写内嵌。
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                path.write_text(format_map_document(embedded, key), encoding='utf-8')
            except OSError as exc:
                results.append(f'{name}(写入失败:{type(exc).__name__})')
                continue
            results.append(f'{name}(已补种)')
            continue

        merged_payload, added, corrected = _merge_map_payload(disk_payload, embedded_payload)
        raw_file = _payload(disk_doc, key)
        if isinstance(raw_file, dict):
            # 文件独有的原始条目原样留着。自动学习写成
            # `{"names": [...], "source": "auto"}`，清洗后会变成列表，
            # 这里把清洗结果换回原文，避免每次安装都把 source 抹掉。
            # 循环变量不能叫 name：外层 name 是文件名，结果行靠它。
            for raw_name, spec in raw_file.items():
                token = str(raw_name or '').strip()
                if token and token not in embedded_payload:
                    merged_payload[token] = spec
        # 顶层字段：schema_version / kind / note 用内嵌的（note 说明文件来源），
        # 用户自己加的其它顶层字段保留。
        merged_doc: dict[str, Any] = dict(embedded)
        for field, value in disk_doc.items():
            if field not in merged_doc:
                merged_doc[field] = value
        merged_doc[key] = merged_payload
        if merged_doc == disk_doc:
            # 合并结果与磁盘完全一致：不写、不报（「一个字节都不动」）。
            continue
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(format_map_document(merged_doc, key), encoding='utf-8')
        except OSError as exc:
            results.append(f'{name}(写入失败:{type(exc).__name__})')
            continue
        detail = _upgrade_note(added, corrected, unit) or '说明已更新'
        results.append(f'{name}(已升级:{detail})')
    return results


def _team_matches_map(cn_name: str, api_name: str, team_map: dict[str, list[str]]) -> bool:
    """队名是否在人工对照表里对上（**唯一**的队名判据）。

    两级：先用 `cn_name` 本身查表；查不到时再走 `resolve_team_alias` 的单向
    前缀解析（竞彩把队名截成短名用）。两级都只认**表里已有的**英文别名，
    绝不跨队猜。
    """
    if not cn_name or not api_name:
        return False
    target = _norm_name(api_name)
    for key in (str(cn_name).strip(), resolve_team_alias(cn_name, team_map)):
        if not key:
            continue
        aliases = team_map.get(key) or []
        if any(_norm_name(alias) == target for alias in aliases):
            return True
    return False


def _norm_name(text: Any) -> str:
    return re.sub(r'\s+', ' ', str(text or '').strip()).lower()


#: 竞彩/澳客列表页把队名截成**最多 3 个汉字**的短名。证据是仓库里两份真实抓包：
#: `tests/fixtures/okooo_jczq_oddsdata.html` 与 `okooo_jczq_list_20261126.html`
#: 的 `em.ctrl_homename` / `em.ctrl_awayname`，68 个短名里**没有任何一个超过
#: 3 个汉字**（`全北现`、`阿尔克`、`鹿岛鹿`、`国际米`、`大阪钢`、`巴黎F`、`AC米`），
#: 且 30 个正是「表内全名的前 3 个字」（`伯恩茅`→`伯恩茅斯`、`海登海`→`海登海姆`）。
#: 4 字不是竞彩的规则（4 字是用户日志里另一种展示面），所以这里按 3 字推。
#:
#: 注意 `AC米` / `巴黎F` 这类：第 3 个字符是拉丁字母，说明截断按**字符数**而不是
#: 「汉字数」，所以索引键一律取 `name[:3]`（不区分汉字或拉丁）。
JC_SHORT_NAME_LEN = 3


def _short_name_candidates(cn_name: str, team_map: dict[str, list[str]]) -> list[str]:
    """`cn_name` 可能是哪个表键的短名：只回**表里已有**的键，且只在该键更长时。

    单向：短名 → 全名。竞彩截到 3 字时，`cn_name` 本身就正好 3 字（`阿尔克`、
    `全北现`），所以长度**不能**按「> 3」过滤——只要求候选键比 `cn_name` 长。
    """
    text = str(cn_name or '').strip()
    if not text:
        return []
    return [
        key for key in team_map
        if len(key) > len(text) and key.startswith(text)
    ]


def _same_team(*names: str, team_map: dict[str, list[str]]) -> bool:
    """几个表键是否指向**同一支** API-Football 球队（共享任一个英文别名）。"""
    alias_sets = [
        {_norm_name(a) for a in (team_map.get(str(n or '').strip()) or [])}
        for n in names
    ]
    alias_sets = [s for s in alias_sets if s]
    if len(alias_sets) < 2:
        return bool(alias_sets)
    first = alias_sets[0]
    return all(s & first for s in alias_sets[1:])


def resolve_team_alias(cn_name: Any, team_map: dict[str, list[str]] | None = None) -> str:
    """竞彩短名 → 表里的全名键；解析不出来返回空串。

    **只在唯一且同队时返回**，三种情况一律返回空串（日志会点名让人确认）：

      1. 名字本身就在表里（不需要解析，调用方直接用原键）；
      2. 前缀命中**多于一个**表键，且它们不是同一支球队（跨队撞车）；
      3. 一个都没命中。

    「多于一个但指向同一支球队」是可以的：`斯特拉斯` 前缀同时命中
    `斯特拉斯`（已在表里）与 `斯特拉斯堡`，两者共享 `Strasbourg`，这是同队。
    """
    table = team_map if isinstance(team_map, dict) else load_team_name_map()
    text = plain_team_name(cn_name)
    if not text or text in table:
        return ''
    candidates = _short_name_candidates(text, table)
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1 and _same_team(*candidates, team_map=table):
        # 同队多写法：取最短的那个（最贴近竞彩展示名）。
        return min(candidates, key=lambda key: (len(key), key))
    return ''


def resolve_team_alias_collisions(team_map: dict[str, list[str]] | None = None,
                                  lengths: tuple[int, ...] = ()) -> dict[str, list[str]]:
    """会被竞彩短名**跨队**撞上的前缀：`{前缀: [表键, …]}`。

    只列出「前缀命中多个表键且不是同一支球队」的那些。调用方用它把
    「解析不了、请人工确认」写进日志，而不是静默猜一个。

    `lengths` 默认同时覆盖 3 字与 4 字两种截断面（实测竞彩写 3 字，
    用户日志里还有一种 4 字展示面；两处都可能撞车）。
    """
    table = team_map if isinstance(team_map, dict) else load_team_name_map()
    cuts = lengths or (JC_SHORT_NAME_LEN, JC_SHORT_NAME_LEN + 1)
    collisions: dict[str, list[str]] = {}
    for cut in cuts:
        buckets: dict[str, list[str]] = {}
        for key in table:
            if len(key) <= cut:
                continue
            prefix = key[:cut]
            # 只收全汉字前缀：`FC安养` 这类拉丁开头不参与，避免把 `FC` 当成队名。
            if not all('\u4e00' <= ch <= '\u9fff' for ch in prefix):
                continue
            buckets.setdefault(prefix, []).append(key)
        for prefix, keys in buckets.items():
            if len(keys) < 2 or _same_team(*keys, team_map=table):
                continue
            collisions[prefix] = sorted(keys)
    return collisions


def _has_team_map_entry(cn_name: str, team_map: dict[str, list[str]]) -> bool:
    """队名能否匹配上：本身在表里，或能唯一解析成表里某支球队的短名。"""
    text = str(cn_name or '').strip()
    if not text:
        return False
    return text in team_map or bool(resolve_team_alias(text, team_map))


# --------------------------------------------------------------------------- #
# 匹配
# --------------------------------------------------------------------------- #
_LOTTERY_TAG = re.compile(r'^(?:\[[^\]]+\]\s*)+')
_LOTTERY_HEADER = re.compile(r'^周[一二三四五六日]\d{3}\s*')
_SALE_STATUS = re.compile(r'(?:未开售|已开售|停售)')
#: 竞彩页偶发繁体队名。只折对照表里会出现的字形，不猜队。
_TRADITIONAL_TEAM_CHARS = str.maketrans({
    '紐': '纽', '聯': '联', '隊': '队', '爾': '尔', '頓': '顿', '維': '维',
    '蘭': '兰', '亞': '亚', '國': '国', '際': '际', '馬': '马', '羅': '罗',
    '貝': '贝', '盧': '卢', '達': '达', '華': '华', '門': '门', '興': '兴',
    '聖': '圣', '熱': '热', '約': '约', '倫': '伦', '賓': '宾', '島': '岛',
    '東': '东', '車': '车', '來': '来', '會': '会', '長': '长', '濱': '滨',
    '橫': '横', '澤': '泽', '戶': '户', '廣': '广', '實': '实',
    '業': '业', '運': '运', '動': '动', '員': '员', '縣': '县', '區': '区',
})


def plain_team_name(name: Any) -> str:
    """去掉竞彩赛号前缀和销售状态，留下队名本身。

    `[周五002] 悉尼FC` 与表里的 `悉尼FC` 是同一支队。赛号抬头里的销售状态
    （`[周四012 未开售]`）和粘在队名上的「未开售 / 已开售 / 停售」也要剥掉：
    `红色小鬼 未开售`、`库普斯 未开售` 对表时用的是 `红色小鬼`、`库普斯`。
    销售状态是场次属性，不是队名的一部分，写入对照表时也不能带这个后缀。
    繁体字形折成简体后再对表：`紐卡斯托` 与 `纽卡斯托` 是同一支队。
    """
    text = _LOTTERY_TAG.sub('', str(name or '').strip())
    text = _LOTTERY_HEADER.sub('', text.strip())
    text = _SALE_STATUS.sub('', text)
    text = text.translate(_TRADITIONAL_TEAM_CHARS)
    return re.sub(r'\s+', ' ', text).strip()


def kickoff_text(record: Any) -> str:
    """开球时间原文。认 time / match_time / kickoff_time / kickoff / fixture_date。

    整理赛事时开球时间写在 `fixture_date`，形状是 `2026-12-05T20:00:00`。
    解析器只认空格，这里把第一个 `T` 换成空格。解析不了的值跳过，不猜当前时间。
    """
    holder = record if isinstance(record, dict) else {}
    for key in ('time', 'match_time', 'kickoff_time', 'kickoff', 'fixture_date'):
        text = str(holder.get(key) or '').strip().replace('T', ' ', 1)
        if shanghai_to_utc_epoch(text) is not None:
            return text
    return ''


_VS_MARK = re.compile(r'(?i)\s*vs\.?\s*')


def _vs_parts(text: Any) -> list[str]:
    """把「A vs B / A VS B / A对阵B」拆成两队。不是正好两段就返回空，不猜。"""
    raw = plain_team_name(text)
    if not raw:
        return []
    normalized = _VS_MARK.sub(' vs ', raw).replace('对阵', ' vs ')
    parts = [part.strip() for part in normalized.split(' vs ') if part.strip()]
    if len(parts) == 2:
        return parts
    return []


def _orthographic_key(name: str, team_map: dict[str, list[str]]) -> str:
    """竞彩把「不莱梅」写成「不来梅」。替换后恰好是表键才认，否则返回空串。"""
    swapped = name.replace('来', '莱')
    if swapped != name and swapped in team_map:
        return swapped
    return ''


def _first_last_key(name: str, team_map: dict[str, list[str]]) -> str:
    """两字缩写：全表只有一支更长的队是「首字 + 末字」（米堡 → 米德尔斯堡）。

    不止一支时返回空串。缩写不是证据，证据仍是后面那条 API 队名。
    """
    if len(name) != 2:
        return ''
    hits = [
        key for key in team_map
        if len(key) >= 4 and key[0] == name[0] and key[-1] == name[-1]
    ]
    if len(hits) == 1:
        return hits[0]
    return ''


def team_candidate_keys(cn_name: Any, team_map: dict[str, list[str]] | None = None) -> list[str]:
    """这个中文名可能对应的表键。空列表是对不上；多于一个是短名撞车。

    单队撞车不在这里挑一支。`match_fixture` 用主客两边一起、再对 API 队名，
    窗口里只剩一场才算对上。
    """
    table = team_map if isinstance(team_map, dict) else load_team_name_map()
    text = plain_team_name(cn_name)
    if not text:
        return []
    if text in table:
        return [text]
    alias = resolve_team_alias(text, table)
    if alias:
        return [alias]
    swapped = _orthographic_key(text, table)
    if swapped:
        return [swapped]
    collisions = resolve_team_alias_collisions(table)
    hit = collisions.get(text)
    if hit:
        return list(hit)
    abbreviated = _first_last_key(text, table)
    if abbreviated:
        return [abbreviated]
    return []


def _split_teams(record: dict[str, Any]) -> tuple[str, str]:
    """取本场主客队中文名：优先记录字段，否则从对阵标题拆。

    抬头常写成 `[周五002] 悉尼FC vs 墨尔本胜利`，竞彩正文里的分隔又是大写
    `VS` 或「对阵」。主客字段有时是整段对阵。不先拆开，队名就对不上对照表，
    本场在发赔率请求之前就被放弃。
    """
    home = plain_team_name(record.get('home_team') or record.get('home') or '')
    away = plain_team_name(record.get('away_team') or record.get('away') or '')
    blob = _vs_parts(home) or _vs_parts(away)
    if blob:
        home, away = blob
    if not home or not away:
        for key in ('match', 'cn_name', 'match_name'):
            parts = _vs_parts(record.get(key))
            if not parts:
                continue
            home = home or parts[0]
            away = away or parts[1]
            if home and away:
                break
    return plain_team_name(home), plain_team_name(away)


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
        'window_candidates': [],
    }

    kickoff_epoch = shanghai_to_utc_epoch(kickoff_text(record))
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
        epoch = fixture_kickoff_epoch(fixture)
        if epoch is None:
            continue
        parsed.append({
            'fixture_id': str(fixture.get('id') or ''),
            'home': str(home_block.get('name') or ''),
            'away': str(away_block.get('name') or ''),
            'epoch': epoch,
        })

    timed = [item for item in parsed if abs(item['epoch'] - kickoff_epoch) <= tolerance]
    out['candidates'] = len(timed)
    # 时间窗口内的候选一律带出去：队名核对不了时，日志要能点名「就是这一场」，
    # 而不是只说「找不到」。这只是**证据**，不是匹配——`matched` 仍为 False。
    out['window_candidates'] = _window_candidate_rows(timed, kickoff_epoch)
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

    # 第 2 步：球队。只查人工对照表。一边可以有多支候选（短名撞车），
    # 但必须主客两边的 API 队名同时落在各自候选上，窗口里只剩一场才算对上。
    # 单看「墨尔本」分不清城和胜利；对上「麦克阿瑟」之后，窗口里那场是谁就定了。
    home_keys = team_candidate_keys(home_cn, team_table)
    away_keys = team_candidate_keys(away_cn, team_table)
    missing = [
        name for name, keys in ((home_cn, home_keys), (away_cn, away_keys))
        if name and not keys
    ]
    if missing:
        out['reason'] = 'team_not_in_map'
        out['unmapped_team'] = missing[0]
        collisions = resolve_team_alias_collisions(team_table)
        label = str(missing[0] or '').strip()
        hit = collisions.get(label) or collisions.get(label[:JC_SHORT_NAME_LEN])
        if hit:
            out['detail'] = (
                f'短名 {label} 同时可能是 {" / ".join(hit)}，'
                f'不是同一支球队——不自动补，请确认本场是哪一支'
            )
        return out

    def _keys_for(keys: list[str], api_name: str) -> list[str]:
        return [key for key in keys if _team_matches_map(key, api_name, team_table)]

    confirmed: list[dict[str, Any]] = []
    chosen: dict[str, tuple[str, str]] = {}
    for item in timed:
        home_hit = _keys_for(home_keys, item['home'])
        away_hit = _keys_for(away_keys, item['away'])
        if not home_hit or not away_hit:
            continue
        confirmed.append(item)
        chosen[item['fixture_id']] = (home_hit[0], away_hit[0])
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
    home_key, away_key = chosen.get(winner['fixture_id'], ('', ''))
    # 抬头写**竞彩原始的写法**，括号里补上它是怎么解析到表里的那一支：
    # `神户胜利(→神户胜利船)`、`墨尔本(→墨尔本胜利)`。
    resolved = {
        name: key
        for name, key in ((home_cn, home_key), (away_cn, away_key))
        if name and key
    }

    def _label(cn: str) -> str:
        key = resolved.get(cn) or cn
        return f'{cn}(→{key})' if key and key != cn else cn
    out.update({
        'fixture_id': winner['fixture_id'],
        'matched': True,
        'reason': 'ok',
        'home': winner['home'],
        'away': winner['away'],
        'epoch': winner['epoch'],
        'kickoff_delta_min': round((winner['epoch'] - kickoff_epoch) / 60.0, 2),
        'evidence': f'{_label(home_cn)}/{_label(away_cn)} ↔ {winner["home"]}/{winner["away"]}',
        'resolved_teams': dict(resolved),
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
#:   字符串相似度恒为 0——任何按字符重合的判据都救不了它。唯一的拉丁证据是
#:   **中文名里直接写着的拉丁串**（`AC米兰` 里的 `AC`、`首尔FC` 里的 `FC`）。
#:
#:   **意译词根通道已在 2026-12-05 删除**。旧表把中文语素翻成英文词再跟队名比
#:   （`巴黎`→paris/psg、`里昂`→lyon……），实测把「巴黎FC」连到
#:   `Napoli vs Lecce`、「斯特拉斯」连着同一场——两个中文名都落在同一支无关球队
#:   上，且每次都稳定命中同一场。猜错比不猜危险得多，所以这条通道整条废掉：
#:   音译名只能靠 `team_name_map.json` 确认。
#:
#:   现在相似度只有两档，都要求**中文名里本来就有的拉丁串**与 API 队名逐词相等：
#:     1. 去掉俱乐部后缀后完全相同 → 1.0（`首尔FC` vs `FC Seoul`）；
#:     2. 中文名里 ≥3 字母的拉丁片段是 API 队名的一个整词 → 1.0
#:        （`AC米兰` 的 `AC` == `Milan` 那支队的 `AC`）。
#:   两个字母的缩写（`FC`/`SC`）**不给分**：它在几十支队名里都出现，不是证据。
#:
#:   因此相似度**不是**「猜队名」。时间窗口 + 联赛 + 主客方向三条硬条件先把候选
#:   压到 1~2 场；相似度过不了闸时**不匹配**，日志照实写「时间与联赛对上了，但
#:   队名无法核对」，并给出**可直接粘贴的建议条目**（`window_candidate` 那条路，
#:   见 `format_window_candidate_suggestion`）。
#:
#:   命中的条目会打印成可直接粘进 `team_name_map.json` 的建议，人工确认后粘贴；
#:   程序**不自动写入**（写错一次就永久错）。
SIMILARITY_THRESHOLD = 0.60

#: 中文队名里这些后缀不参与比较（`足球俱乐部`/`队`）。
_TEAM_NOISE = ('足球俱乐部', '俱乐部', '足球', '队')
#: 拉丁队名的通用后缀：只在「完全相同」那一档里忽略（`X FC` == `X`）。
_LATIN_NOISE = frozenset({'fc', 'cf', 'sc', 'ac', 'afc', 'cd', 'the', 'club'})
#: 拉丁片段做证据的最小长度。两字母（`FC`/`SC`）在几十支球队里都出现，不是证据。
_LATIN_FRAGMENT_MIN = 3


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


def team_name_similarity(cn_name: Any, api_name: Any) -> float:
    """中文队名 ↔ API-Football 队名的相似度（0/1），只认**中文名里自带的拉丁串**。

    两档，都要求拉丁串与 API 队名的某个**整词**相等（不做子串、不做词根翻译）：

      1. 去噪声后整串相同 → 1.0；
      2. 中文名里长度 ≥3 的拉丁片段等于 API 队名的某个整词 → 1.0。

    **音译对不给分**：`摩雷伦斯`/`Moreirense`、`埃弗顿`/`Everton`、
    `阿尔克马`/`AZ Alkmaar` 全是 0。这是故意的——它们只能靠
    `team_name_map.json` 确认，靠字符/拼音/意译词根猜就是错配
    （旧版把「巴黎FC」猜到 `Napoli`、「斯特拉斯」猜到同一场，见文件头）。

    返回 0 时 `match_fixture_by_similarity` **不会**匹配，只会写「队名无法核对」。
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
    for frag in _latin_fragments(cn_text):
        if len(frag) >= _LATIN_FRAGMENT_MIN and frag in api_tokens:
            return 1.0
    return 0.0


def similarity_evidence(cn_name: Any, api_name: Any) -> str:
    """相似度是**凭什么**给的，一行中文（日志与建议条目共用）。"""
    frags = sorted(f for f in _latin_fragments(cn_name) if len(f) >= _LATIN_FRAGMENT_MIN)
    if not frags:
        return '无拉丁证据（音译名，只能靠对照表确认）'
    return '拉丁片段 ' + '/'.join(frags) + f' → {api_name}'


def _direction_matches(cn_home: str, cn_away: str, row_home: str, row_away: str,
                       team_map: dict[str, list[str]]) -> bool:
    """主客方向是否**不矛盾**：对照表里已知的那一侧必须落在同一侧。

    只查已知项：`摩雷伦斯` 在表里指向 Moreirense，那它必须是这一场的 home，
    否则这条候选就不是本场（主客颠倒的赔率不能当本场用）。两侧都不在表里
    时无法判断方向，返回 True（由相似度与时间窗口决定）。
    """
    def _known(cn: str) -> str:
        # 短名先解析成表里的全名键，否则 `神户胜利` 永远拿不到 Vissel Kobe 的方向证据。
        for key in (str(cn or '').strip(), resolve_team_alias(cn, team_map)):
            aliases = team_map.get(key) or []
            if aliases:
                return _norm_name(aliases[0])
        return ''

    known_home = _known(cn_home)
    known_away = _known(cn_away)
    home_ok = not known_home or known_home == _norm_name(row_home)
    away_ok = not known_away or known_away == _norm_name(row_away)
    return home_ok and away_ok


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
        'window_candidates': [], 'cn_home': '', 'cn_away': '',
    }
    kickoff_epoch = shanghai_to_utc_epoch(kickoff_text(record))
    if kickoff_epoch is None:
        out['reason'] = 'no_kickoff'
        return out
    home_cn, away_cn = _split_teams(record)
    out['cn_home'] = home_cn
    out['cn_away'] = away_cn
    # 对照表已经能逐字对上的，就不该走相似度（那是 `match_fixture` 的活）。
    if _has_team_map_entry(home_cn, team_table) and _has_team_map_entry(away_cn, team_table):
        out['reason'] = 'already_mapped'
        return out

    league = str(record.get('league') or record.get('league_name') or '').strip()
    tolerance = max(0, int(tolerance_minutes)) * 60
    scored: list[dict[str, Any]] = []
    timed_rows: list[dict[str, Any]] = []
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
        row_home = str(home_block.get('name') or '')
        row_away = str(away_block.get('name') or '')
        timed_rows.append({
            'fixture_id': str(fixture.get('id') or ''),
            'home': row_home, 'away': row_away, 'epoch': epoch,
        })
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
    timed_count = len(timed_rows)
    out['candidates'] = timed_count
    out['window_candidates'] = _window_candidate_rows(timed_rows, kickoff_epoch)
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
        'epoch': winner['epoch'],
        'kickoff_delta_min': round((winner['epoch'] - kickoff_epoch) / 60.0, 2),
        'similarity': winner['similarity'],
        'evidence': (
            f'{home_cn}/{away_cn} ≈ {winner["home"]}/{winner["away"]}'
            f'（相似度 {winner["sim_home"]:.2f}/{winner["sim_away"]:.2f}：'
            f'{similarity_evidence(home_cn, winner["home"])}；'
            f'{similarity_evidence(away_cn, winner["away"])}）'
        ),
        'map_suggestion': {
            (resolve_team_alias(home_cn, team_table) or home_cn): [winner['home']],
            (resolve_team_alias(away_cn, team_table) or away_cn): [winner['away']],
        },
    })
    return out


def format_similarity_log(match: dict[str, Any], league: str = '') -> str:
    """相似度兜底的一行日志：命中写相似度与可粘贴的建议条目，未命中写原因。

    未命中时**必须点名窗口内到底是哪几场**（`format_window_candidate_log`）：
    旧日志只写「时间窗口内 N 场」，读者分不清「没找到」和「找到了但不认」——
    用户 2026-12-05 的现场就是后者（悉尼FC 的正确 fixture 明明被列出来了）。
    """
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
        head = (
            f"ℹ️ [市场主源] 相似度兜底未命中：时间窗口内 {info.get('candidates') or 0} 场，"
            f'没有可核对的队名证据（阈值 {SIMILARITY_THRESHOLD:.2f}）'
            + (f'；{detail}' if detail else '')
        )
        named = format_window_candidate_log(info)
        return head + (f'\n      {named}' if named else '')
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


def _window_candidate_rows(timed: list[dict[str, Any]], kickoff_epoch: int) -> list[dict[str, Any]]:
    """时间窗口内的候选，带上 fixture id / 队名 / 时间差（日志与建议条目共用）。"""
    rows: list[dict[str, Any]] = []
    for item in timed:
        rows.append({
            'fixture_id': str(item.get('fixture_id') or ''),
            'home': str(item.get('home') or ''),
            'away': str(item.get('away') or ''),
            'kickoff_delta_min': round((int(item['epoch']) - kickoff_epoch) / 60.0, 2),
        })
    rows.sort(key=lambda row: abs(float(row.get('kickoff_delta_min') or 0.0)))
    return rows


def describe_window_candidates(info: dict[str, Any], limit: int = 3) -> str:
    """窗口候选的一行文字：`1593713 Sydney vs Melbourne Victory（时间差 0 分钟）`。

    用户在日志里必须看到**具体是哪一场**——旧日志只写「时间窗口内 3 场候选」，
    读者无法判断到底是「没找到」还是「找到了但不认」。
    """
    holder = info if isinstance(info, dict) else {}
    rows = [r for r in (holder.get('window_candidates') or []) if isinstance(r, dict)]
    if not rows:
        return ''
    parts = [
        f"{row.get('fixture_id') or '-'} {row.get('home') or '?'} vs {row.get('away') or '?'}"
        f"（时间差 {row.get('kickoff_delta_min')} 分钟）"
        for row in rows[:limit]
    ]
    more = f'…还有 {len(rows) - limit} 场' if len(rows) > limit else ''
    return '；'.join(parts) + more


def format_window_candidate_suggestion(info: dict[str, Any]) -> str:
    """队名核对不了、但窗口内恰好只剩一个候选时，给**可粘贴**的建议条目。

    这是用户 2026-12-05 的明确要求：

      > 窗口内唯一候选 1593713 Sydney vs Melbourne Victory，因队名不在对照表无法
      > 确认 —— 要能直接粘进 `team_name_map.json`，不是只告诉我修不了。

    只在「时间窗口内只剩 1 场」时给建议。2 场以上就不知道该配哪一场，宁可不说。
    建议**只打印、绝不写入**：写错一次就永久错，人工确认仍然必要。
    """
    holder = info if isinstance(info, dict) else {}
    if holder.get('matched'):
        return ''
    rows = [r for r in (holder.get('window_candidates') or []) if isinstance(r, dict)]
    if len(rows) != 1:
        return ''
    row = rows[0]
    home_cn = str(holder.get('cn_home') or '').strip()
    away_cn = str(holder.get('cn_away') or '').strip()
    if not (home_cn and away_cn):
        return ''
    suggestion = {home_cn: [row.get('home') or ''], away_cn: [row.get('away') or '']}
    if not all(suggestion[cn][0] for cn in suggestion):
        return ''
    return json.dumps(suggestion, ensure_ascii=False, indent=2)


def format_window_candidate_log(info: dict[str, Any]) -> str:
    """窗口内候选的一行日志 + （唯一候选时）可粘贴的建议条目。

    返回空串表示这条日志不该打印（已匹配 / 窗口内没有候选）。
    """
    holder = info if isinstance(info, dict) else {}
    if holder.get('matched'):
        return ''
    rows = [r for r in (holder.get('window_candidates') or []) if isinstance(r, dict)]
    if not rows:
        return ''
    listed = describe_window_candidates(holder)
    if len(rows) == 1:
        head = (
            f"ℹ️ [市场主源] 时间窗口内唯一候选 {listed}，"
            f"但队名不在 team_name_map.json，无法确认（不猜、不贴这场赔率）"
        )
    else:
        head = f"ℹ️ [市场主源] 时间窗口内 {len(rows)} 场候选：{listed}"
    suggestion = format_window_candidate_suggestion(holder)
    if suggestion:
        body = '\n'.join('         ' + line for line in suggestion.splitlines())
        return (
            head
            + '\n      📝 [市场主源] 确认这是本场后，把下面两条粘进 team_name_map.json 的 "teams" 里：\n'
            + body
        )
    return head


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


#: 2000-01-01 .. 2100-01-01。这个区间外的整数不是开球时间。
_FIXTURE_EPOCH_MIN = 946684800
_FIXTURE_EPOCH_MAX = 4102444800


def _coerce_unix_seconds(value: Any) -> int | None:
    """把 API 的 timestamp 收成秒。0、缺失、毫秒、明显不是开球的数都不当时间。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number == 0:
        return None
    if abs(number) >= 10 ** 12:
        number = int(number / 1000)
    if number < _FIXTURE_EPOCH_MIN or number > _FIXTURE_EPOCH_MAX:
        return None
    return number


def _date_has_clock(moment: datetime | None) -> bool:
    if moment is None:
        return False
    return bool(moment.hour or moment.minute or moment.second or moment.microsecond)


def fixture_kickoff_epoch(fixture: Any) -> int | None:
    """一场 API-Football 赛程的开球 epoch。

    `fixture.date` 带钟点、且与 `timestamp` 相差超过 90 秒时，以 date 为准。
    实盘里同一批赛程的 timestamp 会被收成同一个值（或 0、或毫秒），date 上的
    ISO 钟点才是各场真正的开球。timestamp 缺失、为 0、或是毫秒时同样回退到 date。
    两边都没有可用时间就返回 None——**不用本场开球时间顶上**，否则时间差会全变成 0.0。
    """
    block = fixture if isinstance(fixture, dict) else {}
    stamped = _coerce_unix_seconds(block.get('timestamp'))
    parsed = _parse_api_date(block.get('date'))
    dated = int(parsed.timestamp()) if parsed is not None else None
    if dated is not None and _date_has_clock(parsed) and (
        stamped is None or abs(dated - stamped) > 90
    ):
        return dated
    if stamped is not None:
        return stamped
    return dated


def format_match_log(match: dict[str, Any], league: str = '') -> str:
    """一行日志，逐字符钉住（测试比对这几句）。

    用户要靠它确认工作状态，所以四类失败各自点名：
      成功、时间未命中（带最近一场）、队名不在对照表（请补充）、其它。
    """
    info = match if isinstance(match, dict) else {}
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
        detail = str(info.get('detail') or '').strip()
        return (
            f"ℹ️ [市场主源] 未匹配：队名 {info.get('unmapped_team') or '-'} "
            f"不在 team_name_map.json，请补充"
            + (f'｜{detail}' if detail else '')
        )
    if reason == 'team_mismatch':
        listed = describe_window_candidates(info) or str(info.get('detail') or '-')
        return (
            f"ℹ️ [市场主源] 未匹配：时间窗口内 {info.get('candidates') or 0} 场候选，"
            f"队名均不在对照表（{listed}）"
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


# --------------------------------------------------------------------------- #
# 主表和别名都未命中：时间窗 → 唯一锁定 → 候补 → 安全写入
# --------------------------------------------------------------------------- #
#: 全球一套门槛，不按联赛放宽。文件 `knowledge_base/team_learn_policy.json`
#: 存在且字段合法时覆盖这里；缺文件、坏文件都用这一份。
GLOBAL_TEAM_LEARN: dict[str, Any] = {
    'kickoff_window_minutes': 15,
    'min_seen_to_promote': 2,
    'allow_single_high_conf': True,
    'lock_sources': ['okooo', 'betfair', 'other_side'],
}

#: 候补库是运行期产物，跟 fixture 映射一样放 `models/`，不进随版本分发的主表。
CANDIDATES_ENV = 'TEAM_NAME_CANDIDATES_PATH'
DEFAULT_CANDIDATES_PATH = Path('models') / 'team_name_candidates.json'
_PENDING_CAP = 200


def candidates_path() -> Path:
    override = str(os.environ.get(CANDIDATES_ENV) or '').strip()
    return Path(override) if override else DEFAULT_CANDIDATES_PATH


def load_team_learn_policy(path: Path | None = None) -> dict[str, Any]:
    """全球队名学习门槛。只认三个字段，别的键忽略，不把文件内容打进日志。"""
    policy = dict(GLOBAL_TEAM_LEARN)
    target = Path(path) if path is not None else (_default_kb_dir() / 'team_learn_policy.json')
    try:
        doc = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return policy
    if not isinstance(doc, dict):
        return policy
    window = doc.get('kickoff_window_minutes')
    if isinstance(window, int) and not isinstance(window, bool) and 1 <= window <= 60:
        policy['kickoff_window_minutes'] = window
    seen = doc.get('min_seen_to_promote')
    if isinstance(seen, int) and not isinstance(seen, bool) and 1 <= seen <= 10:
        policy['min_seen_to_promote'] = seen
    flag = doc.get('allow_single_high_conf')
    if isinstance(flag, bool):
        policy['allow_single_high_conf'] = flag
    return policy


def _learn_result(**kwargs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        'action': '',
        'reason': '',
        'promoted': False,
        'wrote': False,
        'high_conf': False,
        'blocked_picks': True,
        'fixture_id': '',
        'candidates': [],
        'discarded': [],
        'league_rejected': [],
        'written': [],
        'detail': '',
        'match': None,
        'seen': {},
        'conflict': False,
        'window_minutes': GLOBAL_TEAM_LEARN['kickoff_window_minutes'],
    }
    out.update(kwargs)
    out['blocked_picks'] = not bool(out.get('promoted'))
    return out


def _parse_schedule_rows(fixtures: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in fixtures if isinstance(fixtures, list) else []:
        if not isinstance(row, dict):
            continue
        fixture = row.get('fixture') if isinstance(row.get('fixture'), dict) else {}
        teams = row.get('teams') if isinstance(row.get('teams'), dict) else {}
        home_block = teams.get('home') if isinstance(teams.get('home'), dict) else {}
        away_block = teams.get('away') if isinstance(teams.get('away'), dict) else {}
        league = row.get('league') if isinstance(row.get('league'), dict) else {}
        epoch = fixture_kickoff_epoch(fixture)
        if epoch is None:
            continue
        league_id = league.get('id')
        try:
            league_id = int(league_id) if league_id is not None else None
        except (TypeError, ValueError):
            league_id = None
        rows.append({
            'fixture_id': str(fixture.get('id') or '').strip(),
            'home': str(home_block.get('name') or ''),
            'away': str(away_block.get('name') or ''),
            'epoch': epoch,
            'league_id': league_id,
        })
    return rows


def _row_brief(row: dict[str, Any], kickoff_epoch: int) -> dict[str, Any]:
    return {
        'fixture_id': row.get('fixture_id') or '',
        'home': row.get('home') or '',
        'away': row.get('away') or '',
        'league_id': row.get('league_id'),
        'kickoff_delta_min': round((int(row['epoch']) - kickoff_epoch) / 60.0, 2),
    }


def _filter_learn_rows(rows: list[dict[str, Any]], kickoff_epoch: int,
                       league_id: Any, window_minutes: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """±window 分钟硬过滤。联赛已映射且窗口里有该联赛的场时，只留同联赛。

    同联赛一场都没有就不改用空集：赛程往往已经按联赛请求过，行上的 league id
    对不上时仍把时间窗留下，交给后面的唯一性门槛，不在这里把唯一候选丢掉。
    """
    limit = max(0, int(window_minutes)) * 60
    kept: list[dict[str, Any]] = []
    discarded: list[dict[str, Any]] = []
    for row in rows:
        if abs(int(row['epoch']) - kickoff_epoch) <= limit:
            kept.append(row)
        else:
            discarded.append(row)
    league_rejected: list[dict[str, Any]] = []
    if league_id is not None:
        try:
            wanted = int(league_id)
        except (TypeError, ValueError):
            wanted = None
        if wanted is not None:
            same = [row for row in kept if row.get('league_id') == wanted]
            if same:
                league_rejected = [row for row in kept if row.get('league_id') != wanted]
                kept = same
    return kept, discarded, league_rejected


def _external_lock_ids(record: dict[str, Any], explicit: Any) -> dict[str, str]:
    """澳客 / 必发给出的 API-Football fixture id。没有就不猜。

    `okooo_match_id` 是澳客自己的比赛号，不是 fixture id，不能拿来锁定。
    """
    found: dict[str, str] = {}
    holder = record if isinstance(record, dict) else {}
    merged: dict[str, Any] = {}
    raw = holder.get('external_locks')
    if isinstance(raw, dict):
        merged.update(raw)
    if isinstance(explicit, dict):
        merged.update(explicit)
    for source, keys in (
        ('okooo', ('okooo_fixture_id', 'api_fixture_id_okooo')),
        ('betfair', ('betfair_fixture_id', 'api_fixture_id_betfair')),
    ):
        value = str(merged.get(source) or merged.get(f'{source}_fixture_id') or '').strip()
        if not value:
            for key in keys:
                value = str(holder.get(key) or '').strip()
                if value:
                    break
        if not value:
            nested = holder.get(source)
            if isinstance(nested, dict):
                value = str(nested.get('fixture_id') or '').strip()
        if value:
            found[source] = value
    return found


def _votes_in_window(filtered: list[dict[str, Any]], locks: dict[str, str]) -> dict[str, str]:
    counts: dict[str, int] = {}
    for row in filtered:
        fid = str(row.get('fixture_id') or '')
        if fid:
            counts[fid] = counts.get(fid, 0) + 1
    votes: dict[str, str] = {}
    for source, fid in locks.items():
        if counts.get(fid) == 1:
            votes[source] = fid
    return votes


def _known_side_matches(keys: list[str], api_name: str, team_map: dict[str, list[str]]) -> bool:
    return any(_team_matches_map(key, api_name, team_map) for key in keys)


def _structural_rows(filtered: list[dict[str, Any]], home_keys: list[str], away_keys: list[str],
                     team_map: dict[str, list[str]]) -> list[dict[str, Any]]:
    """已知的那一侧必须落在同一侧。两侧都不认识时，这里给不出交叉证据。"""
    picked: list[dict[str, Any]] = []
    if not home_keys and not away_keys:
        return picked
    for row in filtered:
        home_ok = not home_keys or _known_side_matches(home_keys, str(row.get('home') or ''), team_map)
        away_ok = not away_keys or _known_side_matches(away_keys, str(row.get('away') or ''), team_map)
        if home_ok and away_ok:
            picked.append(row)
    return picked


def _row_contradicts_known(row: dict[str, Any], home_keys: list[str], away_keys: list[str],
                           team_map: dict[str, list[str]]) -> bool:
    home_bad = bool(home_keys) and not _known_side_matches(
        home_keys, str(row.get('home') or ''), team_map,
    )
    away_bad = bool(away_keys) and not _known_side_matches(
        away_keys, str(row.get('away') or ''), team_map,
    )
    return home_bad or away_bad


def _api_name_owners(api_name: str, team_map: dict[str, list[str]]) -> list[str]:
    target = _norm_name(api_name)
    if not target:
        return []
    return [
        key for key, aliases in team_map.items()
        if any(_norm_name(alias) == target for alias in aliases)
    ]


def _shadow_disagrees(team: dict[str, Any], api_name: str) -> bool:
    proposals = team.get('proposals') if isinstance(team.get('proposals'), dict) else {}
    target = _norm_name(api_name)
    for name, spec in proposals.items():
        if _norm_name(name) == target:
            continue
        seen = spec.get('seen_count') if isinstance(spec, dict) else 0
        try:
            seen = int(seen)
        except (TypeError, ValueError):
            seen = 0
        if seen > 0:
            return True
    return False


def _empty_shadow() -> dict[str, Any]:
    return {
        'schema_version': 1,
        'kind': 'team_name_candidates',
        'note': '未映射中文队名的候补。seen_count 累加。未过门槛的不进入 team_name_map.json。',
        'teams': {},
        'pending': [],
    }


def _load_shadow(path: Path) -> dict[str, Any]:
    doc = _empty_shadow()
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return doc
    if not isinstance(raw, dict):
        return doc
    teams = raw.get('teams') if isinstance(raw.get('teams'), dict) else {}
    pending = raw.get('pending') if isinstance(raw.get('pending'), list) else []
    doc['teams'] = teams
    doc['pending'] = [item for item in pending if isinstance(item, dict)]
    return doc


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix='.team-name-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _save_shadow(path: Path, doc: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(doc, ensure_ascii=False, indent=2) + '\n')


def _bump_shadow(doc: dict[str, Any], cn: str, api_name: str = '', fixture_id: str = '') -> dict[str, Any]:
    teams = doc.setdefault('teams', {})
    if not isinstance(teams, dict):
        teams = {}
        doc['teams'] = teams
    team = teams.get(cn)
    if not isinstance(team, dict):
        team = {'seen_count': 0, 'proposals': {}}
        teams[cn] = team
    try:
        team['seen_count'] = int(team.get('seen_count') or 0) + 1
    except (TypeError, ValueError):
        team['seen_count'] = 1
    proposals = team.get('proposals')
    if not isinstance(proposals, dict):
        proposals = {}
        team['proposals'] = proposals
    if api_name:
        prop = proposals.get(api_name)
        if not isinstance(prop, dict):
            prop = {'seen_count': 0, 'fixture_ids': []}
            proposals[api_name] = prop
        try:
            prop['seen_count'] = int(prop.get('seen_count') or 0) + 1
        except (TypeError, ValueError):
            prop['seen_count'] = 1
        fids = prop.get('fixture_ids')
        if not isinstance(fids, list):
            fids = []
            prop['fixture_ids'] = fids
        if fixture_id and fixture_id not in fids:
            fids.append(fixture_id)
    return team


def _proposal_seen(doc: dict[str, Any], cn: str, api_name: str) -> int:
    team = doc.get('teams', {}).get(cn) if isinstance(doc.get('teams'), dict) else None
    if not isinstance(team, dict):
        return 0
    proposals = team.get('proposals') if isinstance(team.get('proposals'), dict) else {}
    prop = proposals.get(api_name)
    if not isinstance(prop, dict):
        return 0
    try:
        return int(prop.get('seen_count') or 0)
    except (TypeError, ValueError):
        return 0


def _remember_pending(doc: dict[str, Any], entry: dict[str, Any]) -> None:
    pending = doc.get('pending')
    if not isinstance(pending, list):
        pending = []
        doc['pending'] = pending
    signature = (
        entry.get('cn_home'), entry.get('cn_away'), entry.get('kickoff'),
        tuple(row.get('fixture_id') for row in entry.get('candidates') or []),
    )
    for old in pending:
        old_sig = (
            old.get('cn_home'), old.get('cn_away'), old.get('kickoff'),
            tuple(row.get('fixture_id') for row in old.get('candidates') or []),
        )
        if old_sig == signature:
            return
    pending.append(entry)
    if len(pending) > _PENDING_CAP:
        del pending[:-_PENDING_CAP]


def _drop_map_cache(path: Path) -> None:
    _CACHE.pop((str(Path(path)), 'teams'), None)


def _append_auto_teams(entries: list[tuple[str, str]], path: Path,
                       team_map: dict[str, list[str]]) -> bool:
    """把自动学到的中文队名追加进正式表，并标 `source=auto`。

    新文件必须带上现有全表。只写新队的话，加载器会把这份非空文件当成全表，
    内嵌的几百支队就全部看不见了。
    """
    if not entries:
        return False
    disk = _load_json_doc(path)
    raw_teams = _payload(disk, 'teams')
    if not _clean_team_map(raw_teams):
        disk = {
            'schema_version': EMBEDDED_TEAM_NAME_MAP.get('schema_version', 1),
            'kind': EMBEDDED_TEAM_NAME_MAP.get('kind', 'team_name_map'),
            'note': EMBEDDED_TEAM_NAME_MAP.get('note', ''),
            'teams': {key: list(value) for key, value in _clean_team_map(
                _payload(EMBEDDED_TEAM_NAME_MAP, 'teams')).items()},
        }
        raw_teams = disk['teams']
    teams = dict(raw_teams)
    sources = disk.get('sources') if isinstance(disk.get('sources'), dict) else {}
    sources = dict(sources)
    cleaned = _clean_team_map(teams) or dict(team_map)
    for cn, api_name in entries:
        owners = [owner for owner in _api_name_owners(api_name, cleaned) if owner != cn]
        if owners:
            return False
        current = _team_alias_values(teams.get(cn))
        if current and _norm_name(api_name) not in {_norm_name(name) for name in current}:
            return False
        if _norm_name(api_name) not in {_norm_name(name) for name in current}:
            current = [*current, api_name]
        teams[cn] = {'names': current, 'source': 'auto'}
        sources[cn] = 'auto'
        cleaned[cn] = list(current)
    disk['teams'] = teams
    disk['sources'] = sources
    try:
        _atomic_write_text(path, format_map_document(disk, 'teams'))
    except OSError:
        return False
    _drop_map_cache(path)
    return True


def _seen_map(doc: dict[str, Any], names: list[str]) -> dict[str, int]:
    teams = doc.get('teams') if isinstance(doc.get('teams'), dict) else {}
    out: dict[str, int] = {}
    for name in names:
        team = teams.get(name)
        if not isinstance(team, dict):
            continue
        try:
            out[name] = int(team.get('seen_count') or 0)
        except (TypeError, ValueError):
            out[name] = 0
    return out


def _describe_learn_rows(rows: list[dict[str, Any]]) -> str:
    parts = [
        f"{row.get('fixture_id') or '-'} {row.get('home') or '?'} vs {row.get('away') or '?'}"
        f"（时间差 {row.get('kickoff_delta_min')} 分钟）"
        for row in rows[:3]
        if isinstance(row, dict)
    ]
    if len(rows) > 3:
        parts.append(f'…还有 {len(rows) - 3} 场')
    return '；'.join(parts)


def learn_unmapped_fixture(rec: Any, fixtures: Any, *,
                           team_map: dict[str, list[str]] | None = None,
                           league_id: Any = None,
                           league_name: str = '',
                           external_locks: dict[str, Any] | None = None,
                           team_map_path: Path | None = None,
                           shadow_path: Path | None = None,
                           policy: dict[str, Any] | None = None,
                           persist: bool = True) -> dict[str, Any]:
    """主表和别名都未命中之后的兜底。不猜。

    顺序固定：
      1. 开赛时间差超出门槛的场次丢掉。联赛已经映射成功、且窗口里有该联赛的场时只留同联赛。
      2. 窗口里只剩一场，且已知的另一侧队名对得上主客；或澳客、必发、
         另一侧已确认队名能唯一锁定同一个 fixture_id → 高置信。
      3. 每个未映射队名写入候补并累加 seen_count。
      4. 时间在门槛内，且候选唯一或双侧交叉印证，并且累计命中达到门槛，
         或这一次就是高置信且没有冲突 → 追加正式表，`source` 为 `auto`。
      5. 同日多场锁不住 → 待确认，不写正式表。调用方不得贴赔率，
         也不得给出首选、次选、方向、大小球。
    """
    rules = dict(GLOBAL_TEAM_LEARN)
    if isinstance(policy, dict):
        rules.update(policy)
    else:
        rules = load_team_learn_policy()
    window = int(rules.get('kickoff_window_minutes') or 15)
    min_seen = int(rules.get('min_seen_to_promote') or 2)
    allow_single = bool(rules.get('allow_single_high_conf'))
    record = rec if isinstance(rec, dict) else {}
    table = team_map if isinstance(team_map, dict) else load_team_name_map(team_map_path)
    home_cn, away_cn = _split_teams(record)
    home_keys = team_candidate_keys(home_cn, table) if home_cn else []
    away_keys = team_candidate_keys(away_cn, table) if away_cn else []
    if home_cn and away_cn and home_keys and away_keys:
        return _learn_result(
            action='alias_first', reason='alias_first', window_minutes=window,
            detail='主表或别名已经能对上两侧队名，不改写',
        )

    unmapped = [name for name, keys in ((home_cn, home_keys), (away_cn, away_keys)) if name and not keys]
    kickoff_epoch = shanghai_to_utc_epoch(kickoff_text(record))
    shadow_file = Path(shadow_path) if shadow_path is not None else candidates_path()
    map_file = Path(team_map_path) if team_map_path is not None else TEAM_MAP_FILE
    shadow = _load_shadow(shadow_file) if persist else _empty_shadow()

    def _finish(result: dict[str, Any], *, proposals: list[tuple[str, str]] | None = None,
                pending: dict[str, Any] | None = None) -> dict[str, Any]:
        if persist and unmapped:
            for name in unmapped:
                paired = next((api for cn, api in (proposals or []) if cn == name), '')
                fid = str(result.get('fixture_id') or '') if paired else ''
                _bump_shadow(shadow, name, paired, fid if paired else '')
            if pending:
                _remember_pending(shadow, pending)
            try:
                _save_shadow(shadow_file, shadow)
            except OSError:
                result['detail'] = (result.get('detail') or '') + '；候补库写入失败'
                result['promoted'] = False
                result['wrote'] = False
                result['blocked_picks'] = True
                result['match'] = None
                result['seen'] = _seen_map(shadow, unmapped)
                return result
        result['seen'] = _seen_map(shadow, unmapped) if persist else result.get('seen') or {}
        if not (result.get('promoted') and proposals):
            return result
        seen_ready = all(_proposal_seen(shadow, cn, api) >= min_seen for cn, api in proposals)
        high_conf = bool(result.get('high_conf'))
        if not (seen_ready or (high_conf and allow_single)):
            result['promoted'] = False
            result['action'] = 'shadow'
            result['reason'] = 'below_seen'
            result['blocked_picks'] = True
            result['match'] = None
            result['fixture_id'] = ''
            result['detail'] = f'累计命中未到 {min_seen}，只记候补'
            return result
        wrote = _append_auto_teams(proposals, map_file, table) if persist else True
        if not wrote:
            result['promoted'] = False
            result['wrote'] = False
            result['action'] = 'conflict'
            result['reason'] = 'write_rejected'
            result['conflict'] = True
            result['blocked_picks'] = True
            result['match'] = None
            result['fixture_id'] = ''
            result['detail'] = result.get('detail') or '正式表拒绝写入'
            return result
        result['wrote'] = True
        result['written'] = [
            {'cn': cn, 'api_name': api, 'source': 'auto'} for cn, api in proposals
        ]
        return result

    if kickoff_epoch is None:
        return _learn_result(
            action='no_kickoff', reason='no_kickoff', window_minutes=window,
            detail='记录里没有开球时间',
        )

    parsed = _parse_schedule_rows(fixtures)
    filtered, discarded, league_rejected = _filter_learn_rows(parsed, kickoff_epoch, league_id, window)
    candidate_rows = [_row_brief(row, kickoff_epoch) for row in filtered]
    discarded_rows = [_row_brief(row, kickoff_epoch) for row in discarded]
    rejected_rows = [_row_brief(row, kickoff_epoch) for row in league_rejected]
    base_lists = {
        'candidates': candidate_rows,
        'discarded': discarded_rows,
        'league_rejected': rejected_rows,
        'window_minutes': window,
    }

    if not filtered:
        if league_id is not None and rejected_rows and not candidate_rows:
            reason = 'league_empty'
            detail = f'联赛已映射，同联赛 ±{window} 分钟内没有候选'
        elif discarded_rows:
            reason = 'outside_window'
            detail = f'候选都在 ±{window} 分钟以外，已丢弃'
        else:
            reason = 'no_candidates'
            detail = '时间窗内没有场次'
        return _finish(_learn_result(
            action='discarded', reason=reason, detail=detail, **base_lists,
        ))

    structural = _structural_rows(filtered, home_keys, away_keys, table)
    locks = _external_lock_ids(record, external_locks)
    votes = _votes_in_window(filtered, locks)
    vote_ids = set(votes.values())
    vote_conflict = len(vote_ids) > 1
    structural_id = structural[0]['fixture_id'] if len(structural) == 1 else ''
    vote_vs_side = bool(structural_id and vote_ids and structural_id not in vote_ids)
    sole = filtered[0] if len(filtered) == 1 else None
    sole_contradicts = bool(sole and _row_contradicts_known(sole, home_keys, away_keys, table))

    locked: dict[str, Any] | None = None
    high_conf = False
    action = ''
    reason = ''
    detail = ''
    conflict = False
    if vote_conflict or vote_vs_side or sole_contradicts:
        action = 'conflict'
        reason = 'lock_disagrees' if (vote_conflict or vote_vs_side) else 'role_mismatch'
        conflict = True
        detail = '澳客、必发或已确认的一侧队名锁到了不同场次' if reason == 'lock_disagrees' else '已知一侧队名对不上这场，不写入'
    elif len(structural) == 1 and (not vote_ids or structural_id in vote_ids):
        locked = structural[0]
        high_conf = True
        reason = 'other_side' if not vote_ids else 'cross_lock'
    elif len(vote_ids) == 1:
        wanted = next(iter(vote_ids))
        matches = [row for row in filtered if row.get('fixture_id') == wanted]
        if len(matches) == 1 and not _row_contradicts_known(matches[0], home_keys, away_keys, table):
            locked = matches[0]
            high_conf = True
            reason = 'external_lock'
        else:
            action = 'conflict'
            reason = 'role_mismatch'
            conflict = True
            detail = '外部 fixture id 对不上已知一侧的主客'
    elif len(structural) > 1 or len(filtered) > 1:
        action = 'pending'
        reason = 'ambiguous'
        detail = f'时间窗内 {len(filtered)} 场，锁不住唯一 fixture'
    elif sole is not None and not home_keys and not away_keys:
        locked = sole
        high_conf = False
        reason = 'unique_window'
    else:
        action = 'pending'
        reason = 'ambiguous'
        detail = '锁不住唯一 fixture'

    if locked is None:
        pending_entry = None
        if action == 'pending':
            pending_entry = {
                'cn_home': home_cn,
                'cn_away': away_cn,
                'league_id': league_id,
                'league': league_name,
                'kickoff': kickoff_text(record),
                'reason': 'ambiguous',
                'candidates': candidate_rows,
            }
        return _finish(_learn_result(
            action=action or 'pending',
            reason=reason or 'ambiguous',
            conflict=conflict,
            detail=detail,
            high_conf=False,
            **base_lists,
        ), pending=pending_entry)

    if not str(locked.get('fixture_id') or '').strip():
        return _finish(_learn_result(
            action='pending', reason='missing_fixture_id', detail='候选没有 fixture id',
            **base_lists,
        ), pending={
            'cn_home': home_cn, 'cn_away': away_cn, 'league_id': league_id,
            'kickoff': kickoff_text(record), 'reason': 'ambiguous', 'candidates': candidate_rows,
        })

    proposals: list[tuple[str, str]] = []
    if home_cn and not home_keys and str(locked.get('home') or '').strip():
        proposals.append((home_cn, str(locked.get('home') or '').strip()))
    if away_cn and not away_keys and str(locked.get('away') or '').strip():
        proposals.append((away_cn, str(locked.get('away') or '').strip()))
    conflict_bits: list[str] = []
    for cn, api_name in proposals:
        owners = [owner for owner in _api_name_owners(api_name, table) if owner != cn]
        if owners:
            conflict_bits.append(f'{api_name} 已是 {"/".join(owners)} 的英文名')
        existing = shadow.get('teams', {}).get(cn) if isinstance(shadow.get('teams'), dict) else None
        if isinstance(existing, dict) and _shadow_disagrees(existing, api_name):
            conflict_bits.append(f'{cn} 的候补里已有不同英文名')
    if conflict_bits or not proposals:
        # 正式表不写（英文名已属于别的中文键，或没有可写的一侧）。
        # 窗口已经唯一锁定时，这场仍然用这个 fixture：不写表不等于放弃本场。
        fid = str(locked.get('fixture_id') or '')
        use_match = bool(high_conf and fid)
        locked_match = None
        if use_match:
            delta = round((int(locked['epoch']) - kickoff_epoch) / 60.0, 2)
            locked_match = {
                'fixture_id': fid,
                'matched': True,
                'reason': 'ok',
                'candidates': len(filtered),
                'home': locked.get('home') or '',
                'away': locked.get('away') or '',
                'epoch': locked.get('epoch'),
                'kickoff_delta_min': delta,
                'nearest': '',
                'unmapped_team': '',
                'detail': '唯一锁定，正式映射有冲突，本场使用、不写入',
                'evidence': (
                    f'{home_cn}/{away_cn} ↔ {locked.get("home")}/{locked.get("away")}'
                ),
                'learn_promoted': False,
                'high_conf': high_conf,
                'map_write_skipped': True,
                'window_candidates': candidate_rows,
            }
        return _finish(_learn_result(
            action='conflict',
            reason='name_conflict' if conflict_bits else 'no_unmapped_side',
            conflict=bool(conflict_bits),
            detail='；'.join(conflict_bits) or '没有可写入的未映射一侧',
            fixture_id=fid,
            high_conf=high_conf,
            use_match=use_match,
            match=locked_match,
            **base_lists,
        ))

    delta = round((int(locked['epoch']) - kickoff_epoch) / 60.0, 2)
    fid = str(locked.get('fixture_id') or '')
    match = {
        'fixture_id': fid,
        'matched': True,
        'reason': 'ok',
        'candidates': len(filtered),
        'home': locked.get('home') or '',
        'away': locked.get('away') or '',
        'epoch': locked.get('epoch'),
        'kickoff_delta_min': delta,
        'nearest': '',
        'unmapped_team': '',
        'detail': '',
        'evidence': (
            f'{home_cn}/{away_cn} ↔ {locked.get("home")}/{locked.get("away")}'
            f'（source=auto）'
        ),
        'learn_promoted': True,
        'high_conf': high_conf,
        'window_candidates': candidate_rows,
    }
    kind = '高置信' if high_conf else '候选唯一'
    return _finish(_learn_result(
        action='promoted',
        reason=reason or kind,
        promoted=True,
        high_conf=high_conf,
        fixture_id=fid,
        match=match,
        detail=f'{kind}，准备写入正式表',
        **base_lists,
    ), proposals=proposals)


def format_learn_log(info: dict[str, Any]) -> str:
    """队名自动学习的一行排查日志。不含密钥。"""
    holder = info if isinstance(info, dict) else {}
    action = str(holder.get('action') or '')
    window = holder.get('window_minutes') or GLOBAL_TEAM_LEARN['kickoff_window_minutes']
    if action == 'promoted':
        pairs = '、'.join(
            f"{item.get('cn')} → {item.get('api_name')}"
            for item in (holder.get('written') or [])
            if isinstance(item, dict)
        )
        kind = '高置信' if holder.get('high_conf') else '累计命中'
        return (
            f'📝 [市场主源] 队名自动写入 team_name_map.json：{pairs}'
            f'（source=auto，{kind}，无冲突）'
        )
    if action == 'pending':
        rows = [row for row in (holder.get('candidates') or []) if isinstance(row, dict)]
        listed = _describe_learn_rows(rows)
        return (
            f'ℹ️ [市场主源] 队名锁不住：±{window} 分钟内 {len(rows)} 场，'
            '已进入待确认，不贴赔率，不出首选、次选、方向、大小球'
            + (f'。候选：{listed}' if listed else '')
        )
    if action == 'discarded':
        return (
            f'ℹ️ [市场主源] 队名候选在 ±{window} 分钟窗外，或同联赛没有可锁定的场，'
            '已丢弃，不写入正式库'
        )
    if action == 'conflict':
        detail = str(holder.get('detail') or '有冲突')
        return f'ℹ️ [市场主源] 队名冲突，不写入正式库：{detail}'
    if action == 'shadow':
        seen = holder.get('seen') if isinstance(holder.get('seen'), dict) else {}
        shown = '、'.join(f'{name} seen={count}' for name, count in seen.items())
        return (
            'ℹ️ [市场主源] 队名已记入候补，未达自动写入门槛'
            + (f'（{shown}）' if shown else '')
            + '，不贴赔率'
        )
    return ''


# >>> FLANALYZER_EMBEDDED_FIXTURE_MAPS >>>
# Generated from knowledge_base/team_name_map.json + league_map.json by
# scripts/build_single_file.py. Do not hand-edit.
EMBEDDED_TEAM_NAME_MAP: dict[str, Any] = {
    "schema_version": 1,
    "kind": "team_name_map",
    "note": "澳客/500 竞彩中文队名 → API-Football 官方队名。这是**唯一**的队名匹配依据（不做拼音/编辑距离相似度）。表里没有的队名一律不匹配，日志会点名「请补充」。本轮（2026-12-05）每条英文名都取自 API-Football 真实返回：`/teams?league=<id>&season=<season>` 的 `team.name`，逐条核对后才落表；核对用的原始快照在 tests/fixtures/api_football_teams_snapshot.json，测试会断言本表里的每个英文名都出现在那份快照里（不臆造拉丁名）。team id 也一并记录在 note 之外的快照里，便于复核「这个中文名指的是哪一支球队」。 旧表里三条英文名（深圳新鹏城=Shenzhen Peng City、沧州雄狮=Cangzhou Mighty Lions、西部联=Western United）在 2026-12-05 的联赛名单里查不到（这三支队当季不在对应顶级/次级联赛的 `/teams?league=` 返回里），所以本轮不落表：它们不会出现在任何一场 API-Football 赛程里，留着只会让人以为已覆盖。等它们回到名单里再补。",
    "teams": {
        "AC米兰": ["AC Milan"],
        "FC安养": ["FC Anyang"],
        "FC达拉斯": ["FC Dallas"],
        "SBV精英": ["Excelsior"],
        "上海海港": ["SHANGHAI SIPG"],
        "上海申花": ["Shanghai Shenhua"],
        "不伦瑞克": ["Eintracht Braunschweig"],
        "不莱梅": ["Werder Bremen"],
        "东京FC": ["FC Tokyo"],
        "东京绿茵": ["Tokyo Verdy"],
        "东莞莞联": ["Dongguan United"],
        "中央海岸水手": ["Central Coast Mariners"],
        "乌得勒支": ["Utrecht"],
        "乌迪内斯": ["Udinese"],
        "云南玉昆": ["Yunnan Yukun"],
        "云达不莱梅": ["Werder Bremen"],
        "亚特兰大": ["Atalanta"],
        "亚特兰大联": ["Atlanta United FC"],
        "亨克": ["Genk"],
        "京都不死鸟": ["Kyoto Sanga"],
        "什鲁斯伯里": ["Shrewsbury"],
        "仁川联": ["Incheon United"],
        "仙台维加泰": ["Vegalta Sendai"],
        "伊普斯维奇": ["Ipswich"],
        "休斯顿迪纳摩": ["Houston Dynamo"],
        "伯恩利": ["Burnley"],
        "伯恩茅斯": ["Bournemouth"],
        "伯明翰": ["Birmingham"],
        "佛罗伦萨": ["Fiorentina"],
        "光州FC": ["Gwangju FC"],
        "克莱蒙": ["Clermont Foot"],
        "克雷塔罗": ["Club Queretaro"],
        "克雷莫纳": ["Cremonese"],
        "克鲁": ["Crewe"],
        "克鲁塞罗": ["Cruzeiro"],
        "全北现代": ["Jeonbuk Motors"],
        "全南天龙": ["Jeonnam Dragons"],
        "八户云雀": ["Vanraure Hachinohe"],
        "兰斯": ["Reims"],
        "兹沃勒": ["PEC Zwolle"],
        "内卡萨": ["Necaxa"],
        "冈山绿雉": ["Fagiano Okayama"],
        "凯尔特人": ["Celtic"],
        "凯泽斯劳滕": ["1. FC Kaiserslautern"],
        "切塞纳": ["Cesena"],
        "切尔西": ["Chelsea"],
        "利兹联": ["Leeds"],
        "利物浦": ["Liverpool"],
        "前进之鹰": ["GO Ahead Eagles"],
        "剑桥联": ["Cambridge United"],
        "加拉塔萨雷": ["Galatasaray"],
        "加济安泰普": ["Gaziantep FK"],
        "加的夫城": ["Cardiff"],
        "加的斯": ["Cadiz"],
        "勒沃库森": ["Bayer Leverkusen"],
        "勒芒": ["Le Mans"],
        "勒阿弗尔": ["Le Havre"],
        "北京国安": ["Beijing Guoan"],
        "北安普顿": ["Northampton"],
        "千叶市原": ["JEF United Chiba"],
        "华盛顿联": ["DC United"],
        "南京城市": ["Nanjing City"],
        "南安普顿": ["Southampton"],
        "南特": ["Nantes"],
        "南通支云": ["Nantong Zhiyun"],
        "南锡": ["Nancy"],
        "博卡青年": ["Boca Juniors"],
        "博塔弗戈": ["Botafogo"],
        "博尔顿": ["Bolton"],
        "博洛尼亚": ["Bologna"],
        "卡利亚里": ["Cagliari"],
        "卡坦扎罗": ["Catanzaro"],
        "卡尔斯鲁厄": ["Karlsruher SC"],
        "卡斯帕萨": ["Kasımpaşa"],
        "卡斯特利翁": ["Castellón"],
        "卡萨皮亚": ["Casa Pia"],
        "卡迪夫城": ["Cardiff"],
        "卢顿": ["Luton"],
        "吉尔维森特": ["GIL Vicente"],
        "吉林汉姆": ["Gillingham"],
        "吉马良斯": ["Vitória SC"],
        "名古屋鲸八": ["Nagoya Grampus"],
        "哈德斯菲尔德": ["Huddersfield"],
        "哈茨": ["Heart Of Midlothian"],
        "哥伦布机员": ["Columbus Crew"],
        "哥兹特佩": ["Göztepe"],
        "四川九牛": ["Sichuan Jiuniu"],
        "国民": ["Nacional"],
        "国米": ["Inter"],
        "国际米兰": ["Inter"],
        "图卢兹": ["Toulouse"],
        "圣何塞地震": ["San Jose Earthquakes"],
        "圣保利": ["FC St. Pauli"],
        "圣保罗": ["Sao Paulo"],
        "圣克拉拉": ["Santa Clara"],
        "圣吉尔联": ["Union St. Gilloise"],
        "圣图尔登": ["St. Truiden"],
        "圣埃蒂安": ["Saint Etienne"],
        "圣洛伦索": ["San Lorenzo"],
        "圣米伦": ["ST Mirren"],
        "圣约翰斯通": ["ST Johnstone"],
        "圣菲联合": ["Union Santa Fe"],
        "圣路易斯城": ["St. Louis City"],
        "圣路易斯竞技": ["Atletico San Luis"],
        "圣迭戈FC": ["San Diego"],
        "坎布尔": ["Cambuur"],
        "埃克塞尔西奥": ["Excelsior"],
        "埃克塞特": ["Exeter City"],
        "埃因霍温": ["PSV Eindhoven"],
        "埃因霍温FC": ["FC Eindhoven"],
        "埃尔切": ["Elche"],
        "埃尔弗斯贝格": ["SV Elversberg"],
        "埃弗顿": ["Everton"],
        "埃沃斯堡": ["SV Elversberg"],
        "埃斯托里尔": ["Estoril"],
        "埃瓦尔": ["Eibar"],
        "埃门": ["Emmen"],
        "城南FC": ["Seongnam FC"],
        "基尔": ["Holstein Kiel"],
        "基尔马诺克": ["Kilmarnock"],
        "堪萨斯城竞技": ["Sporting Kansas City"],
        "塞尔塔": ["Celta Vigo"],
        "塞维利亚": ["Sevilla"],
        "墨尔本城": ["Melbourne City"],
        "墨尔本胜利": ["Melbourne Victory"],
        "墨西哥美洲": ["Club America"],
        "夏洛特FC": ["Charlotte"],
        "多伦多FC": ["Toronto FC"],
        "多德雷赫特": ["Dordrecht"],
        "多特": ["Borussia Dortmund"],
        "多特蒙德": ["Borussia Dortmund"],
        "大分三神": ["Oita Trinita"],
        "大宫松鼠": ["Omiya Ardija"],
        "大巴黎": ["Paris Saint Germain"],
        "大田市民": ["Daejeon Citizen"],
        "大连英博": ["Dalian Zhixing"],
        "大邱FC": ["Daegu FC"],
        "大阪樱花": ["Cerezo Osaka"],
        "大阪钢巴": ["Gamba Osaka"],
        "天津津门虎": ["Tianjin Teda"],
        "奈梅亨": ["NEC Nijmegen"],
        "奥克兰FC": ["Auckland"],
        "奥兰多城": ["Orlando City SC"],
        "奥德赫弗利": ["OH Leuven"],
        "奥斯": ["FC OSS"],
        "奥斯汀FC": ["Austin"],
        "奥斯纳布吕克": ["VfL Osnabrück"],
        "奥格斯堡": ["FC Augsburg"],
        "奥维耶多": ["Oviedo"],
        "奥萨苏纳": ["Osasuna"],
        "女王公园": ["QPR"],
        "威尼斯": ["Venezia"],
        "威廉二世": ["Willem II"],
        "威科姆": ["Wycombe"],
        "安养": ["FC Anyang"],
        "安德莱赫特": ["Anderlecht"],
        "安特卫普": ["Antwerp"],
        "安道尔": ["FC Andorra"],
        "富勒姆": ["Fulham"],
        "富山胜利": ["Kataller Toyama"],
        "富川FC": ["Bucheon FC 1995"],
        "尤文": ["Juventus"],
        "尤文图斯": ["Juventus"],
        "尼斯": ["Nice"],
        "山东泰山": ["Shandong Luneng"],
        "山形山神": ["Montedio Yamagata"],
        "川崎前锋": ["Kawasaki Frontale"],
        "巴伊亚": ["Bahia"],
        "巴列卡诺": ["Rayo Vallecano"],
        "巴利亚多利德": ["Valladolid"],
        "巴勒莫": ["Palermo"],
        "巴塞罗那": ["Barcelona"],
        "巴恩斯利": ["Barnsley"],
        "巴拉纳竞技": ["Atletico Paranaense"],
        "巴萨": ["Barcelona"],
        "巴萨克赛尔": ["Başakşehir"],
        "巴西国际": ["Internacional"],
        "巴黎": ["Paris Saint Germain"],
        "巴黎FC": ["Paris FC"],
        "巴黎圣日耳曼": ["Paris Saint Germain"],
        "布伦特福德": ["Brentford"],
        "布尔戈斯": ["Burgos"],
        "布拉加": ["SC Braga"],
        "布拉甘蒂诺": ["RB Bragantino"],
        "布洛涅": ["Boulogne"],
        "布莱克本": ["Blackburn"],
        "布莱克浦": ["Blackpool"],
        "布莱顿": ["Brighton"],
        "布里斯托城": ["Bristol City"],
        "布里斯班狮吼": ["Brisbane Roar"],
        "布雷斯特": ["Stade Brestois 29"],
        "布雷达": ["NAC Breda"],
        "布鲁日": ["Club Brugge KV"],
        "希伯尼安": ["Hibernian"],
        "希洪竞技": ["Sporting Gijon"],
        "帕丘卡": ["CF Pachuca"],
        "帕尔梅拉斯": ["Palmeiras"],
        "帕尔马": ["Parma"],
        "帕德博恩": ["SC Paderborn 07"],
        "广岛三箭": ["Sanfrecce Hiroshima"],
        "广西恒宸": ["Guangxi Hengchen"],
        "庆南FC": ["Gyeongnam FC"],
        "延边龙鼎": ["Yanbian Longding"],
        "弗拉门戈": ["Flamengo"],
        "弗洛西诺内": ["Frosinone"],
        "弗赖堡": ["SC Freiburg"],
        "弗鲁米嫩塞": ["Fluminense"],
        "彼得堡": ["Peterborough"],
        "德岛漩涡": ["Tokushima Vortis"],
        "德比郡": ["Derby"],
        "德累斯顿": ["Dynamo Dresden"],
        "恩波利": ["Empoli"],
        "悉尼FC": ["Sydney"],
        "惠灵顿凤凰": ["Wellington Phoenix"],
        "成都蓉城": ["Chengdu Better City"],
        "托卢卡": ["Toluca"],
        "拉努斯": ["Lanus"],
        "拉斯帕尔马斯": ["Las Palmas"],
        "拉普拉塔体操": ["Gimnasia L.P."],
        "拉普拉塔大学生": ["Estudiantes L.P."],
        "拉瓦勒": ["Laval"],
        "拉科鲁尼亚": ["Deportivo La Coruna"],
        "拉齐奥": ["Lazio"],
        "拜仁": ["Bayern München"],
        "拜仁慕尼黑": ["Bayern München"],
        "提格雷": ["Tigre"],
        "摩德纳": ["Modena"],
        "摩纳哥": ["Monaco"],
        "摩雷伦斯": ["Moreirense"],
        "敦刻尔克": ["Dunkerque"],
        "斯图加特": ["VfB Stuttgart"],
        "斯托克城": ["Stoke City"],
        "斯旺西": ["Swansea"],
        "斯温登": ["Swindon Town"],
        "斯特拉斯": ["Strasbourg"],
        "斯特拉斯堡": ["Strasbourg"],
        "新潟天鹅": ["Albirex Niigata"],
        "新英格兰革命": ["New England Revolution"],
        "无锡吴钩": ["Wuxi Wugou"],
        "昂热": ["Angers"],
        "明尼苏达联": ["Minnesota United FC"],
        "普利茅斯": ["Plymouth"],
        "普埃布拉": ["Puebla"],
        "普雷斯顿": ["Preston"],
        "曼城": ["Manchester City"],
        "曼联": ["Manchester United"],
        "朗斯": ["Lens"],
        "本菲卡": ["Benfica"],
        "札幌冈萨多": ["Consadole Sapporo"],
        "朴茨茅斯": ["Portsmouth"],
        "林肯城": ["Lincoln"],
        "柏太阳神": ["Kashiwa Reysol"],
        "柏林联合": ["Union Berlin"],
        "柏林赫塔": ["Hertha BSC"],
        "查尔顿": ["Charlton"],
        "标准列日": ["Standard Liege"],
        "根特": ["Gent"],
        "格勒诺布尔": ["Grenoble"],
        "格拉夫夏普": ["De Graafschap"],
        "格拉斯哥流浪者": ["Rangers"],
        "格拉纳达": ["Granada CF"],
        "格林斯比": ["Grimsby"],
        "格罗宁根": ["Groningen"],
        "格雷米奥": ["Gremio"],
        "桑坦德竞技": ["Racing Santander"],
        "桑德兰": ["Sunderland"],
        "桑托斯": ["Santos"],
        "桑托斯拉古纳": ["Santos Laguna"],
        "桑普多利亚": ["Sampdoria"],
        "梅州客家": ["Meizhou Kejia"],
        "梅斯": ["Metz"],
        "梅赫伦": ["KV Mechelen"],
        "横滨FC": ["Yokohama FC"],
        "横滨水手": ["Yokohama F. Marinos"],
        "欧塞尔": ["Auxerre"],
        "武汉三镇": ["Wuhan Three Towns"],
        "比利亚雷亚尔": ["Villarreal"],
        "比勒菲尔德": ["Arminia Bielefeld"],
        "比萨": ["Pisa"],
        "毕尔巴鄂": ["Athletic Club"],
        "毕尔巴鄂竞技": ["Athletic Club"],
        "水原FC": ["Suwon City FC"],
        "水原三星": ["Suwon Bluewings"],
        "水户蜀葵": ["Mito Hollyhock"],
        "水晶宫": ["Crystal Palace"],
        "汉堡": ["Hamburger SV"],
        "汉诺威": ["Hannover 96"],
        "汉诺威96": ["Hannover 96"],
        "江原FC": ["Gangwon FC"],
        "沃伦丹": ["FC Volendam"],
        "沃尔夫斯堡": ["VfL Wolfsburg"],
        "沃尔索尔": ["Walsall"],
        "沃特福德": ["Watford"],
        "沈阳城市": ["Shenyang Urban"],
        "沙佩科恩斯": ["Chapecoense-sc"],
        "沙勒罗瓦": ["Charleroi"],
        "沙尔克04": ["FC Schalke 04"],
        "河南队": ["Henan Jianye"],
        "河床": ["River Plate"],
        "法兰克福": ["Eintracht Frankfurt"],
        "法马利康": ["Famalicao"],
        "波城": ["PAU"],
        "波尔图": ["FC Porto"],
        "波特兰伐木者": ["Portland Timbers"],
        "波鸿": ["VfL Bochum"],
        "洛杉矶FC": ["Los Angeles FC"],
        "洛杉矶银河": ["Los Angeles Galaxy"],
        "洛里昂": ["Lorient"],
        "流浪者": ["Rangers"],
        "济州联": ["Jeju United FC"],
        "浙江队": ["Hangzhou Greentown"],
        "浦和红钻": ["Urawa"],
        "浦项制铁": ["Pohang Steelers"],
        "海伦芬": ["Heerenveen"],
        "海牙": ["ADO Den Haag"],
        "海登海姆": ["1. FC Heidenheim"],
        "清水心跳": ["Shimizu S-pulse"],
        "温哥华白帽": ["Vancouver Whitecaps"],
        "湘南比马": ["Shonan Bellmare"],
        "热刺": ["Tottenham"],
        "热那亚": ["Genoa"],
        "牛津联": ["Oxford United"],
        "特兰米尔": ["Tranmere"],
        "特内里费": ["Tenerife"],
        "特尔斯达": ["Telstar"],
        "特拉布宗": ["Trabzonspor"],
        "特温特": ["Twente"],
        "特鲁瓦": ["Estac Troyes"],
        "独立队": ["Independiente"],
        "狼队": ["Wolves"],
        "珀斯光荣": ["Perth Glory"],
        "班菲尔德": ["Banfield"],
        "瓜达拉哈拉": ["Guadalajara Chivas"],
        "瓦伦西亚": ["Valencia"],
        "瓦尔韦克": ["Waalwijk"],
        "瓦斯科达伽马": ["Vasco DA Gama"],
        "甘冈": ["Guingamp"],
        "甲府风林": ["Ventforet Kofu"],
        "町田泽维亚": ["Machida Zelvia"],
        "登博斯": ["Den Bosch"],
        "皇家奥维耶多": ["Oviedo"],
        "皇家盐湖城": ["Real Salt Lake"],
        "皇家社会": ["Real Sociedad"],
        "皇家贝蒂斯": ["Real Betis"],
        "皇家马德里": ["Real Madrid"],
        "皇马": ["Real Madrid"],
        "磐田喜悦": ["Jubilo Iwata"],
        "神户胜利船": ["Vissel Kobe"],
        "福冈黄蜂": ["Avispa Fukuoka"],
        "福尔柯克": ["Falkirk"],
        "秋田蓝色闪电": ["Blaublitz Akita"],
        "科尔多瓦": ["Cordoba"],
        "科尔多瓦塔列雷斯": ["Talleres Cordoba"],
        "科尼亚体育": ["Konyaspor"],
        "科林蒂安": ["Corinthians"],
        "科特布斯": ["Energie Cottbus"],
        "科特赖克": ["Kortrijk"],
        "科罗拉多急流": ["Colorado Rapids"],
        "科莫": ["Como"],
        "科贾埃利": ["Kocaelispor"],
        "科里蒂巴": ["Coritiba"],
        "科隆": ["1. FC Köln"],
        "竞技俱乐部": ["Racing Club"],
        "第戎": ["Dijon"],
        "米兰": ["AC Milan"],
        "米内罗竞技": ["Atletico-MG"],
        "米尔沃尔": ["Millwall"],
        "米德尔斯堡": ["Middlesbrough"],
        "米拉索尔": ["Mirassol"],
        "索肖": ["Sochaux"],
        "纳什维尔": ["Nashville SC"],
        "纽伦堡": ["1. FC Nürnberg"],
        "纽卡斯尔": ["Newcastle"],
        "纽卡斯尔喷气机": ["Newcastle Jets"],
        "纽卡斯托": ["Newcastle Jets"],
        "纽波特": ["Newport County"],
        "纽约城": ["New York City FC"],
        "纽约红牛": ["New York Red Bulls"],
        "纽维尔老男孩": ["Newells Old Boys"],
        "维冈": ["Wigan"],
        "维多利亚": ["Vitoria"],
        "维尔港": ["Port Vale"],
        "维拉": ["Aston Villa"],
        "维特斯": ["Vitesse"],
        "维罗纳": ["Hellas Verona"],
        "罗德兹": ["Rodez"],
        "罗瑟汉姆": ["Rotherham"],
        "罗萨里奥中央": ["Rosario Central"],
        "罗达": ["Roda"],
        "罗马": ["AS Roma"],
        "美因茨": ["FSV Mainz 05"],
        "考文垂": ["Coventry"],
        "聚尔特瓦雷赫姆": ["Zulte Waregem"],
        "色格拉布鲁日": ["Cercle Brugge"],
        "芝加哥火焰": ["Chicago Fire"],
        "芬洛": ["VVV Venlo"],
        "苏州东吴": ["Suzhou Dongwu"],
        "莱万特": ["Levante"],
        "莱切": ["Lecce"],
        "莱加内斯": ["Leganes"],
        "莱斯特城": ["Leicester"],
        "莱昂": ["Leon"],
        "莱比锡": ["RB Leipzig"],
        "莱比锡红牛": ["RB Leipzig"],
        "菲尔特": ["SpVgg Greuther Fürth"],
        "萨姆松体育": ["Samsunspor"],
        "萨斯菲尔德": ["Velez Sarsfield"],
        "萨索洛": ["Sassuolo"],
        "葡萄牙国民": ["Nacional"],
        "葡萄牙体育": ["Sporting CP"],
        "蒂华纳": ["Club Tijuana"],
        "蒙彼利埃": ["Montpellier"],
        "蒙扎": ["Monza"],
        "蒙特利尔": ["CF Montreal"],
        "蒙特雷": ["Monterrey"],
        "蓝十字": ["Cruz Azul"],
        "蔚山现代": ["Ulsan Hyundai FC"],
        "藤枝MYFC": ["Fujieda MYFC"],
        "西布朗": ["West Brom"],
        "西悉尼流浪者": ["Western Sydney Wanderers"],
        "西汉姆": ["West Ham"],
        "西汉姆联": ["West Ham"],
        "西班牙人": ["Espanyol"],
        "西雅图海湾人": ["Seattle Sounders"],
        "诺丁汉森林": ["Nottingham Forest"],
        "诺维奇": ["Norwich"],
        "谢周三": ["Sheffield Wednesday"],
        "谢菲尔德联": ["Sheffield Utd"],
        "谢菲联": ["Sheffield Utd"],
        "贝内文托": ["Benevento"],
        "贝弗伦": ["SK Beveren"],
        "贝蒂斯": ["Real Betis"],
        "贝西克塔斯": ["Beşiktaş"],
        "贵州筑城": ["Guizhou Zhucheng"],
        "费内巴切": ["Fenerbahçe"],
        "费城联合": ["Philadelphia Union"],
        "费耶诺德": ["Feyenoord"],
        "赫塔费": ["Getafe"],
        "赫尔城": ["Hull City"],
        "赫尔蒙德": ["Helmond Sport"],
        "赫拉克勒斯": ["Heracles"],
        "赫罗纳": ["Girona"],
        "辛辛那提FC": ["FC Cincinnati"],
        "达姆施塔特": ["SV Darmstadt 98"],
        "迈阿密国际": ["Inter Miami"],
        "邓迪": ["Dundee"],
        "邓迪联": ["Dundee Utd"],
        "那不勒斯": ["Napoli"],
        "都灵": ["Torino"],
        "里奥阿维": ["Rio Ave"],
        "里尔": ["Lille"],
        "里斯本竞技": ["Sporting CP"],
        "里昂": ["Lyon"],
        "里泽体育": ["Rizespor"],
        "重庆铜梁龙": ["Chongqing Tongliang Long"],
        "金泉尚武": ["Gimcheon Sangmu FC"],
        "釜山偶像": ["Busan I Park"],
        "锡塔德幸运": ["Fortuna Sittard"],
        "长崎成功丸": ["V-varen Nagasaki"],
        "长崎航海": ["V-varen Nagasaki"],
        "长春亚泰": ["Changchun Yatai"],
        "门兴": ["Borussia Mönchengladbach"],
        "门兴格拉德巴赫": ["Borussia Mönchengladbach"],
        "阿伯丁": ["Aberdeen"],
        "阿尔克马": ["AZ Alkmaar"],
        "阿尔克马尔": ["AZ Alkmaar"],
        "阿尔梅勒城": ["Almere City FC"],
        "阿尔梅里亚": ["Almeria"],
        "阿尔瓦塞特": ["Albacete"],
        "阿尔韦卡": ["Alverca"],
        "阿德莱德联": ["Adelaide United"],
        "阿拉尼亚体育": ["Alanyaspor"],
        "阿拉维斯": ["Alaves"],
        "阿斯顿维拉": ["Aston Villa"],
        "阿根廷青年人": ["Argentinos JRS"],
        "阿森纳": ["Arsenal"],
        "阿特拉斯": ["Atlas"],
        "阿纳西": ["Annecy"],
        "阿罗卡": ["Arouca"],
        "阿贾克斯": ["Ajax"],
        "阿马多拉": ["Estrela"],
        "陕西联合": ["Shaanxi Union"],
        "雷丁": ["Reading"],
        "雷克瑟姆": ["Wrexham"],
        "雷克斯汉姆": ["Wrexham"],
        "雷恩": ["Rennes"],
        "雷莫": ["Remo"],
        "霍芬海姆": ["1899 Hoffenheim"],
        "青岛海牛": ["Qingdao Jonoon"],
        "青岛西海岸": ["Qingdao Youth Island"],
        "韦斯特洛": ["KVC Westerlo"],
        "飓风": ["Huracan"],
        "首尔": ["FC Seoul"],
        "首尔FC": ["FC Seoul"],
        "马德里竞技": ["Atletico Madrid"],
        "马拉加": ["Malaga"],
        "马斯特里赫特": ["MVV"],
        "马格德堡": ["1. FC Magdeburg"],
        "马瑟韦尔": ["Motherwell"],
        "马略卡": ["Mallorca"],
        "马竞": ["Atletico Madrid"],
        "马赛": ["Marseille"],
        "马里迪莫": ["Maritimo"],
        "鸟栖沙岩": ["Sagan Tosu"],
        "鹿岛鹿角": ["Kashima"],
        "鹿特丹斯巴达": ["Sparta Rotterdam"],
        "麦克阿瑟": ["Macarthur"],
        "黑龙江冰城": ["Heilongjiang Lava Spring"],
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
        "J联赛": {"id": 98, "season": 2026},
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
