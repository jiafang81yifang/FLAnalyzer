"""v3 判别逻辑 + 平局专项保护的 sweep 分布统计。

## 口径

`sweep_1000` 是**合成用例**（λ × OU × 亚盘 × 31 表形状 × 锁态），不带赛后真值。
因此「hint 触发中实际为平的比例」「实际为平但未触发」这两类真实召回/误报
**在这批数据上无法计算**。本脚本只给它能回答的：

1. `combined_sum` 三向分布（并单独点出零信息组）；
2. 判出方向分布（胜/平/负/未定，未定再分零信息与指标缺失）；
3. `likely_matrix` 分布；
4. `draw_sub_pool` 分布（高平/低平/None）；
5. 平局专项保护的读数分布：`C_draw` / `W_balance` / `S_draw,prot` / 反超竞争方向的比例；
6. `P_hot|draw` 分布与高低平分流比例；
7. `HEAD_FORCE` 触发率。

**旧布尔 hint 的对照不在这里做**：那要跑 `d1be3ab` 那棵树（本脚本没有旧实现）。
同语料、同确定性网格下两侧各跑一次，才是可比的对照。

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


def _q(values: list[float], p: float) -> float:
    s = sorted(values)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def _qs(values: list[float], ps=(.05, .25, .50, .75, .95)) -> dict:
    return {f'p{int(p * 100)}': round(_q(values, p), 4) for p in ps} if values else {}


def _head_force_rates(cases: int) -> dict:
    """HEAD_FORCE 的规则触发率：补池后候选池成员是否真的变了。"""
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
    parser = argparse.ArgumentParser(description='v3 判别逻辑 + 平局保护 sweep 分布')
    parser.add_argument('--cases', type=int, default=1000)
    parser.add_argument('--json', type=str, default='')
    args = parser.parse_args(argv)

    combined: Counter = Counter()
    direction: Counter = Counter()
    matrix: Counter = Counter()
    pool: Counter = Counter()
    zero_info_would_be: Counter = Counter()
    unformed = 0
    total = 0
    zero_info = 0
    missing_metrics = 0

    c_draws: list[float] = []
    w_bals: list[float] = []
    s_prots: list[float] = []
    s_competing: list[float] = []
    beat_competing = 0
    p_hots: list[float] = []
    high_draw = 0
    low_draw = 0
    draw_total = 0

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

        _zero = (
            all(d in dm['metrics'] for d in ('胜', '平', '负'))
            and all(
                cmp[d]['combined_sum'] == 0
                and dm['metrics'][d]['signed_diff'] == 0.0
                and dm['metrics'][d]['deviation'] == 0.0
                for d in ('胜', '平', '负')
            )
        )
        if _zero:
            zero_info += 1
            # 复现「零信息若不短路」的行为：三向默认分取最大（被删的 1.2/0.4 决定）。
            _avg = sum(dm['metrics'][d]['deviation'] for d in ('胜', '平', '负')) / 3
            _scores = {
                d: v3._build_direction_profile(
                    direction=d,
                    short_cnt=cmp[d]['short_count'], hot_cnt=cmp[d]['hot_count'],
                    signed_diff=dm['metrics'][d]['signed_diff'],
                    deviation=dm['metrics'][d]['deviation'],
                    avg_deviation=_avg,
                )[1]
                for d in ('胜', '平', '负')
            }
            zero_info_would_be[max(_scores, key=lambda d: _scores[d])] += 1

        res = v3.evaluate_match_direction(
            rows, lam_home=case.lam_h, lam_away=case.lam_a)

        dp = res.get('draw_protection') or {}
        if dp.get('available'):
            sc = dp.get('scarcity') or {}
            bal = dp.get('balance') or {}
            prot = dp.get('protected') or {}
            sp = dp.get('split') or {}
            if sc.get('c_draw') is not None:
                c_draws.append(float(sc['c_draw']))
            if bal.get('w_balance') is not None:
                w_bals.append(float(bal['w_balance']))
            if prot.get('s_draw_prot') is not None:
                s_prots.append(float(prot['s_draw_prot']))
            if sp.get('p_hot_draw') is not None:
                p_hots.append(float(sp['p_hot_draw']))
            scores = {
                d: float((res.get('direction_assessments') or {}).get(d, {})
                         .get('score_for_direction', 0.0) or 0.0)
                for d in ('胜', '负')
            }
            if scores:
                comp = max(scores.values())
                s_competing.append(comp)
                if prot.get('s_draw_prot') is not None and float(prot['s_draw_prot']) > comp:
                    beat_competing += 1

        if res['predicted_direction'] == v3.DIRECTION_UNDECIDED:
            unformed += 1
            if _zero:
                direction['未定(零信息)'] += 1
            else:
                missing_metrics += 1
                direction['未定(指标缺失)'] += 1
            continue
        direction[res['predicted_direction']] += 1
        matrix[res['likely_matrix']] += 1
        if res['draw_sub_pool'] is None:
            pool['None'] += 1
        elif res['draw_sub_pool'] == ['2-2', '3-3']:
            pool['高平 2-2/3-3'] += 1
        else:
            pool['低平 0-0/1-1'] += 1

        if res['predicted_direction'] == '平':
            draw_total += 1
            if res['draw_sub_pool'] == ['2-2', '3-3']:
                high_draw += 1
            elif res['draw_sub_pool'] == ['0-0', '1-1']:
                low_draw += 1

    print('=' * 78)
    print(f'样本：{args.cases} 组，可用（有价）{total} 组，判「未定」{unformed} 组'
          f'（零信息 {zero_info} / 指标缺失 {missing_metrics}）')
    print('=' * 78)
    print('1) combined_sum 三向分布（胜/平/负）：')
    for k, v in _dist(combined, total).items():
        print(f'   {k}: {v}')
    print('   注：恒等式 `同向之和 = 目录项数 − 缺赔/同价项数` 只在**有信息**子集成立；'
          '零信息组的 (0,0,0) 是 31 项全落 edge，不是同一回事。')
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
    print('5) 平局专项保护读数：')
    print(f'   C_draw   分位: {_qs(c_draws)}')
    print(f'   W_balance分位: {_qs(w_bals)}')
    print(f'   S_draw,prot 分位: {_qs(s_prots)}')
    print(f'   竞争方向得分 分位: {_qs(s_competing)}')
    n_dp = len(s_prots)
    print(f'   S_draw,prot > 竞争方向得分（可反超）: {beat_competing}/{n_dp} = '
          f'{beat_competing / n_dp * 100:.2f}%' if n_dp else '   无可算样本')
    print()
    print('6) 平局分流（P_hot|draw）：')
    print(f'   P_hot|draw 分位: {_qs(p_hots)}')
    print(f'   高平(≥0.5) {high_draw} / 低平 {low_draw} / 判平合计 {draw_total}')
    if draw_total:
        print(f'   高平占比 {high_draw / draw_total * 100:.2f}%，'
              f'低平占比 {low_draw / draw_total * 100:.2f}%')
    print()
    print('7) 零信息场次（规范 B 节短路命中）：')
    _zi_pct = f'{zero_info / total * 100:.2f}%' if total else 'n/a'
    print(f'   {zero_info} / {total} 组（{_zi_pct}）')
    print('   若不短路、让已删的 `1.2/0.4` 常量决定，这批会判成：')
    for k, v in _dist(zero_info_would_be, zero_info).items():
        print(f'     {k}: {v}')
    print()
    print('8) HEAD_FORCE 触发率（补池后池成员真的变了）：')
    for n, stat in _head_force_rates(args.cases).items():
        print(f"   前 {n} 位: {stat['fired']:4}/{stat['cases']} → {stat['rate_pct']:5.2f}%"
              f"（补池时平均补 {stat['avg_added_when_fired']} 项）")
    print()
    print('注：sweep 为合成用例，无赛后真值；「实际为平」类召回/误报无法在本数据上计算。')

    if args.json:
        Path(args.json).write_text(json.dumps({
            'cases': args.cases, 'usable': total, 'unformed': unformed,
            'zero_info': zero_info, 'missing_metrics': missing_metrics,
            'combined_sum': {str(k): v for k, v in combined.items()},
            'direction': dict(direction), 'likely_matrix': dict(matrix),
            'draw_sub_pool': dict(pool),
            'c_draw_quantiles': _qs(c_draws),
            'w_balance_quantiles': _qs(w_bals),
            's_draw_prot_quantiles': _qs(s_prots),
            'competing_quantiles': _qs(s_competing),
            'beat_competing': beat_competing, 'draw_protection_n': n_dp,
            'p_hot_quantiles': _qs(p_hots),
            'high_draw': high_draw, 'low_draw': low_draw, 'draw_total': draw_total,
            'zero_info_would_be': dict(zero_info_would_be),
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\n已写入 {args.json}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
