"""fixture 映射的持久化层：`models/fixture_id_map.json`。

为什么放 `models/`
------------------
`knowledge_base/` 是**随仓库分发的知识库**（队名/联赛对照表），内容是人工维护、
随版本走。映射表是**运行期积累**：每跑一场可能多一条，写错要能单独修，不该
混进随仓库分发的知识库里被安装器覆盖。`models/` 已经是运行期产物的既定位置
（`feature_store.db`、`blentropy_team_parameters.json` 都在那儿）。

键
--
`okooo:<澳客 MatchID>`。澳客稳定 ID 是 `okooo_match_id`（澳客 MatchID，
日志里的 `mid=`），**不是** `fid`：`fid` 是本仓记录的 `id` 字段，可能是澳客
MatchID、也可能是 500 的 `fixture_id_500`（`app` 里
`"id": str(raw.get('okooo_match_id') or raw.get('fixture_id_500') or raw.get('no'))`
——它是三选一的兜底）。用 `fid` 当键，同一场比赛在不同数据源下会落到不同的行。
所以这里只认 `okooo_match_id`；没有它的场次不建映射（宁缺不错）。

安全要求
--------
映射表写错一次就永久错，所以：
  1. 只写三重确认过的（时间 + 队名 + 联赛）；
  2. 每条记录带 `verified_at` / `evidence` / 当时的队名与开球时间，事后能追；
  3. 命中时**轻量复核**（`revalidate`）：队名仍在对照表里指向同一英文名、开球
     时间仍在容差内。不一致就打警告并不采用，退回重建；
  4. 文件损坏/格式不对时当空表处理，不崩。
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

#: 默认路径。`models/` 是运行期产物目录（与 feature_store.db 同级）。
DEFAULT_MAP_PATH = Path('models') / 'fixture_id_map.json'

#: 环境变量覆盖（测试与跑批用；与 `OKOOO_STORE_PATH` 同一套约定）。
ENV_OVERRIDE = 'API_FOOTBALL_FIXTURE_MAP_PATH'


def map_path() -> Path:
    override = str(os.environ.get(ENV_OVERRIDE) or '').strip()
    return Path(override) if override else DEFAULT_MAP_PATH


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def load_map(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """读映射表。文件缺失/损坏/结构不对 → 空表（并返回空表，不抛异常）。"""
    target = path if path is not None else map_path()
    try:
        raw = target.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        # 写坏的文件不能当权威：退回空表，让第 2 级重建覆盖。
        print(f'      ⚠️ [市场主源] 映射表损坏，按空表处理: {target}')
        return {}
    entries = data.get('fixtures') if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in entries.items():
        token = str(key or '').strip()
        if not token.startswith('okooo:') or not isinstance(value, dict):
            # 键不是澳客 MatchID 的条目一律不认（历史误写的 `fid:` 键不该生效）。
            continue
        fixture_id = str(value.get('fixture_id') or '').strip()
        if not fixture_id.isdigit():
            continue
        out[token] = dict(value)
    return out


def save_map(entries: dict[str, dict[str, Any]], path: Path | None = None) -> bool:
    """原子写回（先写临时文件再替换）。失败只打日志，不抛。"""
    target = path if path is not None else map_path()
    payload = {
        'schema_version': 1,
        'kind': 'fixture_id_map',
        'note': (
            '澳客 MatchID → API-Football fixture.id。只写三重确认过的条目'
            '（时间 + 队名 + 联赛），每条带 evidence 与 verified_at。'
            '命中时会轻量复核，不一致会自动退回重建。'
        ),
        'updated_at': _now_iso(),
        'fixtures': entries,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix='.fixture_id_map_', dir=str(target.parent))
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
        os.replace(tmp_name, target)
        return True
    except OSError as exc:
        print(f'      ⚠️ [市场主源] 映射表写入失败（不影响本场研判）: {type(exc).__name__}: {exc}')
        return False


def okooo_key(rec: Any) -> str:
    """本场映射表的键：`okooo:<澳客 MatchID>`；没有澳客 ID 时返回空串。

    只用 `okooo_match_id`。`id` 可能是 500 的 fid（见模块文档），拿它当键会
    让同一场比赛按数据源落到不同的行。
    """
    holder = rec if isinstance(rec, dict) else {}
    mid = str(holder.get('okooo_match_id') or '').strip()
    return f'okooo:{mid}' if mid else ''


def build_entry(*, fixture_id: str, home_cn: str, away_cn: str, kickoff: str,
                fixture_home: str, fixture_away: str, evidence: str,
                league: str = '') -> dict[str, Any]:
    """一条映射记录：把「凭什么这么配」写全，将来错了能看出是哪次建的。"""
    return {
        'fixture_id': str(fixture_id),
        'verified_at': _now_iso(),
        'evidence': evidence,
        'home': str(home_cn),
        'away': str(away_cn),
        'kickoff': str(kickoff),
        'fixture_home': str(fixture_home),
        'fixture_away': str(fixture_away),
        'league': str(league or ''),
    }


def revalidate(entry: Any, rec: Any, *, verify_kickoff) -> dict[str, Any]:
    """命中时的轻量复核：返回 `{'ok': bool, 'reason': str}`。

    只查两件**便宜且确定**的事，不做任何推断：
      1. 记录里的队名与映射表里存的中文队名一致（记录队名在、且不同 → 不采用）；
      2. 记录里的开球时间与映射表里存的开球时间都在容差内（由调用方给
         `verify_kickoff(stored, current)` 判定，它自己会用 `KICKOFF_TOLERANCE_MINUTES`）。

    误判风险：只有当同一 `okooo_match_id` 被复用给了另一场（数据源侧串号）时，
    这两条才会不一致；那种情况下重建映射正是我们想要的。反过来，只是「澳客改了
    开球时间（改期）」而超出容差时，会丢弃一条本来正确的映射——这条日志会写清
    「时间不一致」，重建会重新确认，代价是一次赛程请求，**不会错配**。
    """
    info = entry if isinstance(entry, dict) else {}
    holder = rec if isinstance(rec, dict) else {}
    if not info:
        return {'ok': False, 'reason': '映射条目为空'}
    stored_home = str(info.get('home') or '')
    stored_away = str(info.get('away') or '')
    cur_home = str(holder.get('home_team') or holder.get('home') or '')
    cur_away = str(holder.get('away_team') or holder.get('away') or '')
    if not (cur_home and cur_away):
        name = str(holder.get('match') or holder.get('cn_name') or '')
        if ' vs ' in name:
            parts = name.split(' vs ', 1)
            cur_home, cur_away = parts[0].strip(), parts[1].strip()
    if cur_home and stored_home and cur_home != stored_home:
        return {'ok': False, 'reason': f'队名不一致（映射 {stored_home} / 记录 {cur_home}）'}
    if cur_away and stored_away and cur_away != stored_away:
        return {'ok': False, 'reason': f'队名不一致（映射 {stored_away} / 记录 {cur_away}）'}
    stored_kickoff = str(info.get('kickoff') or '')
    cur_kickoff = str(
        holder.get('time') or holder.get('match_time') or holder.get('kickoff_time')
        or holder.get('kickoff') or ''
    )
    if stored_kickoff and cur_kickoff:
        verdict = verify_kickoff(stored_kickoff, cur_kickoff)
        if not verdict:
            return {'ok': False, 'reason': f'开球时间不一致（映射 {stored_kickoff} / 记录 {cur_kickoff}）'}
    return {'ok': True, 'reason': ''}
