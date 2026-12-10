"""v3 判别逻辑的 sweep 分布统计（原 D-2 标定脚本的替代）。

## 为什么重写

旧版本量的是 D-2 的单侧 gap 口径，那套已按 v3 整条删除（`D2_GAP_MAX` /
`_parallel_draw` 全仓零命中）。本脚本改为统计 v3 五类分布：

1. `combined_sum` 三向（证明它不是恒定 9/4/9，并说明全 31 有价时恒为 13/5/13）；
2. 判出方向分布（胜/平/负/未定）；
3. `likely_matrix` 分布（市热/市短/未定）；
4. `draw_sub_pool` 分布（高平/低平/None）；
5. hint 触发数，以及「若把 hint 关掉会判成什么」的交叉表。

另保留 `HEAD_FORCE`（头部强制入池）的触发率——那一层仍在生产使用。

## 一个必须写明的口径限制

`sweep_1000` 是**合成用例（λ × OU × 亚盘 × 31 表形状 × 锁态），不带赛后真值**。
因此「hint 触发中实际为平的比例」「实际为平但未触发」这两项**在这批数据上
无法计算**——那需要真实完场比分。本脚本给出的是它能回答的部分：

* hint 触发率；
* hint 触发时，若**关掉 hint** 会判成什么（胜/负各多少）——即 hint 的
  「翻转量」，这是「hint 到底有没有起作用」的直接证据；
* hint 未触发时判成平的有多少。

真实召回/误报需要赛后数据，本脚本不伪造。

用法：
    python scripts/calibrate_thresholds.py [--cases 1000] [--json out.json]
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    sweep = importlib.import_module('sweep_1000_regression')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    v3 = importlib.import_module('score_direction_v3')

DSA = pipe.DeepSeekAnalyzer


def _dist(counter: Counter, total: int) -> dict[str, str]:
    return {
        str(k): (f'{v} ({v / total * 100:.2f}%)' if total else f'{v}')
        for k, v in sorted(counter.items(), key=lambda kv: str(kv[0]))
    }


def _head_force_rates(cases: int) -> dict:
    """HEAD_FORCE 的规则触发率：补池后候选池成员是否真的变了。

    指标不是「`head_force_scores` 返回了不在池里的项」——那个条件在 `all_equal`
    表形下近乎恒真（sweep 网格 25% 是这种表），会把「表形造成的不在池」算成
    「规则在起作用」。
    """
    out = {}
    for n in (3, 4, 6, 8):
        fired = 0
        total = 0
        added_sum = 0
        for index in range(cases):
            case = sweep._pick(index)
            pack = sweep._pack(case)
            rows = DSA._raw_odds_rows(pack)
            if not any(r.get('diff') is not None for r in rows):
                continue
            total += 1
            parts = DSA.split_hot_short(rows)
            hc = DSA.three_way_counts([r['score'] for r in parts['hot']])
            sc = DSA.three_way_counts([r['score'] for r in parts['short']])
            attr = DSA.count_attribution(hc, sc, priced=True)
            direction = DSA.attribution_direction(attr).get('direction') or ''
            pool = {str(r['score']) for r in sorted(
                [r for r in pack['rows'] if r.get('market') is not None],
                key=lambda r: -float(r['market']))[:15]}
            forced = DSA.head_force_scores(
                rows=rows, hot_n=n, short_n=n, direction=direction)
            added = [s for s in forced if s not in pool]
            if added:
                fired += 1
                added_sum += len(added)
        out[n] = {
            'cases': total,
            'fired': fired,
            'rate_pct': round(fired / total * 100, 2) if total else 0,
            'avg_added_when_fired': round(added_sum / fired, 2) if fired else 0,
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='v3 判别逻辑 sweep 分布')
    parser.add_argument('--cases', type=int, default=1000)
    parser.add_argument('--json', type=str, default='')
    args = parser.parse_args(argv)

    combined: Counter = Counter()
    direction: Counter = Counter()
    matrix: Counter = Counter()
    pool: Counter = Counter()
    hint_would_be: Counter = Counter()
    hint_fired = 0
    no_hint_draw = 0
    unformed = 0
    total = 0

    for index in range(args.cases):
        case = sweep._pick(index)
        pack = sweep._pack(case)
        rows = DSA._raw_odds_rows(pack)
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            continue
        dm = v3.per_match_dir_metrics(rows)
        total += 1
        cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
        combined[tuple(cmp[d]['combined_sum'] for d in ('胜', '平', '负'))] += 1

        dh = v3.derive_draw_balance_hint(dm['metrics'])
        hh = v3.derive_high_scoring_hint(case.lam_h, case.lam_a)
        res = v3.identify_direction_and_matrix(
            dir_metrics=dm['metrics'], short_matrix=mats['short'], hot_matrix=mats['hot'],
            draw_balance_hint=bool(dh['value']), high_scoring_hint=bool(hh['value']),
        )
        if res.predicted_direction == v3.DIRECTION_UNDECIDED:
            unformed += 1
            direction['未定(指标缺失)'] += 1
            continue
        direction[res.predicted_direction] += 1
        matrix[res.likely_matrix] += 1
        if res.draw_sub_pool is None:
            pool['None'] += 1
        elif res.draw_sub_pool == ['2-2', '3-3']:
            pool['高平 2-2/3-3'] += 1
        else:
            pool['低平 0-0/1-1'] += 1

        if dh['value']:
            hint_fired += 1
            off = v3.identify_direction_and_matrix(
                dir_metrics=dm['metrics'], short_matrix=mats['short'], hot_matrix=mats['hot'],
                draw_balance_hint=False, high_scoring_hint=bool(hh['value']),
            )
            hint_would_be[off.predicted_direction] += 1
        elif res.predicted_direction == '平':
            no_hint_draw += 1

    print('=' * 78)
    print(f'样本：{args.cases} 组，可用（有价）{total} 组，指标缺失 {unformed} 组')
    print('=' * 78)
    print('1) combined_sum 三向分布（胜/平/负）：')
    for k, v in _dist(combined, total).items():
        print(f'   {k}: {v}')
    print()
    print('2) 判出方向分布：')
    for k, v in _dist(direction, total).items():
        print(f'   {k}: {v}')
    print()
    print('3) likely_matrix 分布：')
    for k, v in _dist(matrix, total).items():
        print(f'   {k}: {v}')
    print()
    print('4) draw_sub_pool 分布：')
    for k, v in _dist(pool, total).items():
        print(f'   {k}: {v}')
    print()
    rate = hint_fired / total * 100 if total else 0
    print('5) draw_balance_hint 触发：')
    print(f'   触发 {hint_fired} / {total} = {rate:.2f}%')
    print('   触发时**关掉 hint** 会判成：')
    for k, v in _dist(hint_would_be, hint_fired).items():
        print(f'     {k}: {v}')
    print(f'   未触发却判成平：{no_hint_draw} 组')
    print()
    print('6) HEAD_FORCE 触发率（补池后池成员真的变了）：')
    for n, stat in _head_force_rates(args.cases).items():
        print(f"   前 {n} 位: {stat['fired']:4}/{stat['cases']} → {stat['rate_pct']:5.2f}%"
              f"（补池时平均补 {stat['avg_added_when_fired']} 项）")
    print()
    print('注：sweep 为合成用例，无赛后真值；「实际为平」类召回/误报无法在本数据上计算。')

    if args.json:
        Path(args.json).write_text(json.dumps({
            'cases': args.cases, 'usable': total, 'unformed': unformed,
            'combined_sum': {str(k): v for k, v in combined.items()},
            'direction': dict(direction), 'likely_matrix': dict(matrix),
            'draw_sub_pool': dict(pool),
            'hint_fired': hint_fired, 'hint_rate_pct': round(rate, 2),
            'hint_would_be': dict(hint_would_be),
            'no_hint_draw': no_hint_draw,
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\n已写入 {args.json}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
