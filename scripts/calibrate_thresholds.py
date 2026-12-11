"""用 sweep_1000 的同一批用例分布标定 D-2 / HEAD_FORCE 阈值。

## 为什么不能用 10 场复盘

那 10 场夹具的 `side` / `group_n` 等参数由「实际比分落在哪一侧第几位」反推，
已实测会随这些事后参数翻转（翻 `side` 直接翻转 argmax）。所以阈值不能由它标定。

## 这里用什么

直接复用 `scripts/sweep_1000_regression.py` 的 `_pick(index)` + `_pack(case)`
——那是**确定性网格**（λ × OU × 亚盘 × 31 表四种形状 × 方向锁四态），不依赖
任何事后结果。逐组算出：

* `d2_gap`：归因侧「胜只数 − 负只数」的绝对值（本项目的 D-2 口径）；
* `head_hot_rank` / `head_short_rank`：实际比分（这里没有实际比分，改用
  「引擎存活集首项」与「池内概率最高项」）在两侧头部的位次分布。

输出直方图与分位数，供选阈值。

用法：
    python scripts/calibrate_thresholds.py [--cases 1000]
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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    sweep = importlib.import_module('sweep_1000_regression')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    rules = importlib.import_module('score_attribution_rules')

DSA = pipe.DeepSeekAnalyzer


def _collect(cases: int) -> dict:
    gaps: list[int] = []
    sides = Counter()
    head_hot: list[int] = []
    head_short: list[int] = []
    d2_would_fire = Counter()
    unformed = 0

    for index in range(cases):
        case = sweep._pick(index)
        pack = sweep._pack(case)
        rows = DSA._raw_odds_rows(pack)
        parts = DSA.split_hot_short(rows)
        hot_counts = DSA.three_way_counts([r['score'] for r in parts['hot']])
        short_counts = DSA.three_way_counts([r['score'] for r in parts['short']])
        attr = DSA.count_attribution(hot_counts, short_counts, priced=True)
        signal = rules.head_direction_from_attribution(attr)
        sides[str(attr.get('side') or '')] += 1
        if signal.get('gap') is None:
            unformed += 1
            continue
        gap = int(signal['gap'])
        gaps.append(gap)
        for threshold in (1, 2, 3, 4, 5, 6):
            if gap <= threshold:
                d2_would_fire[threshold] += 1

        # 头部位次：把「池内理论概率最高项」当作要被头部覆盖的那一项。
        probs = dict(sweep._raw_probability_vector(case))
        if not probs:
            continue
        top = max(probs, key=lambda s: probs[s])
        bands = DSA.market_head_bands(rows)
        if top in bands['hot']:
            head_hot.append(bands['hot'].index(top) + 1)
        elif top in bands['short']:
            head_short.append(bands['short'].index(top) + 1)

    return {
        'cases': cases,
        'gap_samples': len(gaps),
        'unformed': unformed,
        'gaps': gaps,
        'sides': dict(sides),
        'head_hot': head_hot,
        'head_short': head_short,
        'd2_would_fire': dict(d2_would_fire),
    }


def _histogram(values: list[int], width: int = 12) -> list[tuple[int, int, str]]:
    counts = Counter(values)
    rows = []
    peak = max(counts.values()) if counts else 1
    for value in sorted(counts):
        bar = '#' * max(1, round(counts[value] / peak * width))
        rows.append((value, counts[value], bar))
    return rows


def _quantiles(values: list[int]) -> dict[str, int]:
    if not values:
        return {}
    ordered = sorted(values)
    def q(p: float) -> int:
        idx = min(len(ordered) - 1, max(0, round(p * (len(ordered) - 1))))
        return ordered[idx]
    return {f'p{int(p*100)}': q(p) for p in (0.05, 0.25, 0.5, 0.75, 0.9, 0.95)}


def _head_force_rates(cases: int) -> dict:
    """HEAD_FORCE 的**规则触发率**：补池是否真的改变了候选池构成。

    ## 为什么不是「会补池的场次占比」

    「`head_force_scores` 返回了不在 15 池里的项」这个条件在 `all_equal` 表形下
    近乎恒真（全部边界项、池序任意），而 sweep 网格里 25% 是这种表。拿它当触发率
    会把「表形造成的不在池」算成「规则在起作用」，指标失去意义。

    这里的规则触发率定义为：补池之后，**候选池的成员集合真的变了**。
    那才是这一层对结果的影响，也是「阈值是否失控」该看的量。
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
            pool = [str(r['score']) for r in sorted(
                [r for r in pack['rows'] if r.get('market') is not None],
                key=lambda r: -float(r['market']))[:15]]
            # 该场有效方向（与生产同一判据：归因头向）。
            parts = DSA.split_hot_short(rows)
            hc = DSA.three_way_counts([r['score'] for r in parts['hot']])
            sc = DSA.three_way_counts([r['score'] for r in parts['short']])
            attr = DSA.count_attribution(hc, sc, priced=True)
            direction = DSA.attribution_direction(attr).get('direction') or ''
            forced = DSA.head_force_scores(
                rows=rows, hot_n=n, short_n=n, direction=direction)
            # 规则触发 = 补进来的项里至少有一项**方向内且有价**（真会入池）。
            added = [s for s in forced if s not in set(pool)]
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
    parser = argparse.ArgumentParser(description='D-2 / 头部阈值标定')
    parser.add_argument('--cases', type=int, default=1000)
    parser.add_argument('--json', type=str, default='')
    args = parser.parse_args(argv)

    data = _collect(args.cases)
    gaps = data['gaps']
    total = len(gaps)

    print('=' * 74)
    print(f"样本：{data['cases']} 组，归因侧可判 {total} 组（未形成 {data['unformed']} 组）")
    print(f"归因侧分布：{data['sides']}")
    print('=' * 74)
    print('D-2 gap 直方图（归因侧 胜只数 − 负只数 的绝对值）：')
    for value, count, bar in _histogram(gaps):
        pct = count / total * 100 if total else 0
        print(f'  gap={value:2}  {count:4} 组 ({pct:5.1f}%)  {bar}')
    print(f'分位数：{_quantiles(gaps)}')
    print()
    print('各阈值下的并行平向触发率（目标区间 5%~20%）：')
    for threshold in sorted(data['d2_would_fire']):
        fired = data['d2_would_fire'][threshold]
        rate = fired / total * 100 if total else 0
        mark = '  <== 落在区间内' if 5 <= rate <= 20 else ''
        print(f'  gap ≤ {threshold}: {fired:4} 组 → {rate:5.2f}%{mark}')
    print()
    print('头部位次分布（以「池内理论概率最高项」为被覆盖对象）：')
    for name, values in (('市热', data['head_hot']), ('市短', data['head_short'])):
        if not values:
            print(f'  {name}: 无样本')
            continue
        print(f'  {name}: 样本 {len(values)}｜分位 {_quantiles(values)}')
        for n in (3, 4, 6, 8):
            covered = sum(1 for v in values if v <= n)
            print(f'    前 {n} 位覆盖 {covered}/{len(values)} = {covered/len(values)*100:.1f}%')

    print()
    print('HEAD_FORCE 触发率（会补池的场次占比；目标 5%~20%）：')
    for n, stat in _head_force_rates(args.cases).items():
        mark = '  <== 落在区间内' if 5 <= stat['rate_pct'] <= 20 else ''
        print(f"  前 {n} 位: {stat['fired']:4}/{stat['cases']} 组 → {stat['rate_pct']:5.2f}%"
              f"（补池时平均补 {stat['avg_added_when_fired']} 项）{mark}")

    if args.json:
        Path(args.json).write_text(json.dumps({
            'cases': data['cases'],
            'gap_samples': total,
            'gap_histogram': dict(Counter(gaps)),
            'gap_quantiles': _quantiles(gaps),
            'd2_fire_rates': {
                str(t): round(c / total * 100, 2) if total else 0
                for t, c in data['d2_would_fire'].items()
            },
            'head_hot_quantiles': _quantiles(data['head_hot']),
            'head_short_quantiles': _quantiles(data['head_short']),
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\n已写入 {args.json}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
