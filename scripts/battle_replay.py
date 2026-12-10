"""十场复盘重放：用 `tests/battle_fixtures.py` 的 31 表跑 `run_critical_matrix`。

只读、无网络。输出每场的 方向 / 第一候选 / 第二候选 / 大小球 与命中标记，
供改前（r19）与改后逐场对照。

用法：
    python scripts/battle_replay.py            # 当前树
    python scripts/battle_replay.py --json out.json
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    fixtures = importlib.import_module('battle_fixtures')

DSA = pipe.DeepSeekAnalyzer

#: 原文第五节点名的「台账锁定方向」：报告是在**方向锁判定未形成**之后仍按这套
#: 锁方向收窄比分池的。baseline 要复现的是这个行为，所以这里照原文把锁补上；
#: 改后版本只允许 `source == 'operator'` 的锁覆盖归因，同一份输入在那一版里
#: 应当被归因方向压过（这正是 002 的验收点）。
LEDGER_LOCK = {'001': '负', '002': '平', '006': '负', '009': '平', '010': '胜'}


def _total_goals(score: str) -> int | None:
    try:
        home, away = score.split('-', 1)
        return int(home) + int(away)
    except (TypeError, ValueError):
        return None


def run_case(fixture: dict, lock_source: str = 'payload') -> dict:
    spec = fixture['spec']
    pack = fixture['pack']
    kwargs = {
        'pack': pack,
        'poisson_probs': dict(fixture['probs']),
        'ou_line': 2.5,
        'over_odds': 1.90,
        'max_exposure_dir': 'neutral',
        'hot_score': '',
        'defense_focus': 'neutral',
    }
    ledger = LEDGER_LOCK.get(spec['id'])
    if ledger:
        inner = {'locked': True, 'direction': ledger, 'scores': []}
        if lock_source:
            inner['source'] = lock_source
        kwargs['direction_lock'] = {'direction_lock': inner}
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(**kwargs)
    actual = spec['actual']
    primary = str(out.get('首选波胆') or '')
    secondary = str(out.get('次选波胆') or '')
    ou = ''
    goals = _total_goals(primary) if primary else None
    if goals is not None:
        ou = '大球' if goals > 2.5 else '小球'
    actual_goals = _total_goals(actual)
    actual_ou = '' if actual_goals is None else ('大球' if actual_goals > 2.5 else '小球')
    decision = out.get('direction_decision') or {}
    attribution = DSA.attribute_actual_score(pack, actual)
    return {
        'id': spec['id'],
        'actual': actual,
        'actual_direction': spec['direction'],
        'primary': primary,
        'secondary': secondary,
        'direction': str(out.get('主推赛果') or ''),
        'direction_source': str(decision.get('source') or ''),
        'direction_side': str(decision.get('side') or ''),
        'ou': ou,
        'primary_hit': bool(primary) and primary == actual,
        'secondary_hit': bool(secondary) and secondary == actual,
        'direction_hit': str(out.get('主推赛果') or '') == spec['direction'],
        'ou_hit': bool(ou) and ou == actual_ou,
        'candidate_pool': list(out.get('ctx', {}).get('candidates_15') or []),
        'pool_emptied': bool(decision.get('pool_emptied')),
        'actual_verdict': str(attribution.get('verdict') or ''),
        'actual_rank': attribution.get('hot_rank') or attribution.get('short_rank'),
        'pick_basis': str((out.get('market_selection') or {}).get('pick_basis') or ''),
        'lock_applied': str(out.get('direction_lock_applied') or ''),
        'ledger_lock': ledger or '',
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='十场复盘重放')
    parser.add_argument('--json', type=str, default='')
    parser.add_argument('--lock-source', type=str, default='payload',
                        help='台账锁的来源标记；空串 = 不写 source（r17 的读锁契约）')
    args = parser.parse_args(argv)

    rows = [run_case(fixture, args.lock_source) for fixture in fixtures.build_all(pipe)]
    header = ('场次', '实际', '方向', '候选A', '候选B', '大小球', 'A中', 'B中', '方向中', '大小中')
    print('  '.join(header))
    for row in rows:
        print('  '.join([
            row['id'], row['actual'], row['direction'] or '-',
            row['primary'] or '-', row['secondary'] or '-', row['ou'] or '-',
            'Y' if row['primary_hit'] else '.',
            'Y' if row['secondary_hit'] else '.',
            'Y' if row['direction_hit'] else '.',
            'Y' if row['ou_hit'] else '.',
        ]))
    summary = {
        'primary_hits': sum(1 for r in rows if r['primary_hit']),
        'secondary_hits': sum(1 for r in rows if r['secondary_hit']),
        'direction_hits': sum(1 for r in rows if r['direction_hit']),
        'ou_hits': sum(1 for r in rows if r['ou_hit']),
        'either_hits': sum(1 for r in rows if r['primary_hit'] or r['secondary_hit']),
        'emptied': sum(1 for r in rows if r['pool_emptied']),
        'total': len(rows),
    }
    print(json.dumps(summary, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(
            json.dumps({'rows': rows, 'summary': summary}, ensure_ascii=False, indent=2),
            encoding='utf-8',
        )
        print(f'已写入 {args.json}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
