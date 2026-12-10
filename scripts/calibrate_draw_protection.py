"""平局专项保护五个参数的标定证据（α / τ / β / γ1 / γ2）。

## 这个脚本回答什么、不回答什么

规范 C 节要求「五个参数全部要标定：直方图 + 分位数 + 落点理由」。本脚本把
**能算的分布**全部算出来，并**明确标出哪些参数在本语料上无法唯一确定**。

这一点必须说清，否则「给了五个数」会被误当成「五个数都标定过」：

* **τ（胶着带宽）**：`Δ_wl = |S_win − S_loss|` 有真实分散，可以从分位数直接落点。
* **β（保护增益）**：可以反解「平局要在多大 Δ_wl 下反超，需要多大的 β」，
  按 Δ_wl 分档给出中位门槛，落点有据。
* **α（稀疏度补偿）**：`N̄_non-draw / N_draw` 在本语料上**几乎是常量**（31 项目录
  平 5 项 vs 胜负各 13 项 → 比值恒 2.6），分布退化，**无法据此区分 α 的取值**。
  只能给出「α 在 [0.25,0.50] 内产生的 C_draw 量程」，落点是区间内取中，不是拟合结果。
* **γ1 / γ2**：两个参数共同决定一个输出分布 `P_hot|draw`，**从单一分布不可唯一识别**
  （无穷多组 (γ1,γ2) 给相近的 z 分布）。只能给「选定值下的 P_hot 分布与高低平比例」，
  不能声称它是最优拟合。

口径：sweep 1000 是**合成用例**，λ 是网格取样（中位 3.15，高于真实 2.5~2.8），
所以 `G_attack` 与真实分布有系统偏移。真实数据上五个参数都需重标。

用法：
    python scripts/calibrate_draw_protection.py [--cases 1000] [--json out.json]
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import math
import sys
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


def _q(values: list[float], p: float) -> float:
    s = sorted(values)
    k = (len(s) - 1) * p
    f = int(k)
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def _qs(values: list[float], ps=(.05, .10, .25, .50, .75, .90, .95)) -> dict:
    return {f'p{int(p * 100)}': round(_q(values, p), 4) for p in ps}


def _hist(values: list[float], edges: list[float]) -> list[dict]:
    out = []
    for lo, hi in zip(edges, edges[1:]):
        n = sum(1 for v in values if lo <= v < hi)
        out.append({'range': f'[{lo:g},{hi:g})', 'n': n,
                    'pct': round(n / len(values) * 100, 2) if values else 0})
    return out


def collect(cases: int) -> dict:
    """逐场收集标定所需原始量；零信息场次单列，不进标定样本。"""
    ratio, dwl, g_attack, d_m_draw = [], [], [], []
    beta_req_rows = []       # (delta_wl, beta_required)
    zero_info = 0
    skipped_missing = 0
    for i in range(cases):
        case = sweep._pick(i)
        rows = DSA._raw_odds_rows(sweep._pack(case))
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            skipped_missing += 1
            continue
        dm = v3.per_match_dir_metrics(rows)
        if not all(d in dm['metrics'] for d in ('胜', '平', '负')):
            skipped_missing += 1
            continue
        cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
        nd = {d: cmp[d]['combined_sum'] for d in ('胜', '平', '负')}
        is_zero = all(
            nd[d] == 0 and dm['metrics'][d]['signed_diff'] == 0.0
            and dm['metrics'][d]['deviation'] == 0.0 for d in ('胜', '平', '负')
        )
        if is_zero:
            zero_info += 1
            continue
        if min(nd.values()) <= 0:
            skipped_missing += 1
            continue

        avg = sum(dm['metrics'][d]['deviation'] for d in ('胜', '平', '负')) / 3
        s_win = v3._build_direction_profile(
            direction='胜', short_cnt=cmp['胜']['short_count'], hot_cnt=cmp['胜']['hot_count'],
            signed_diff=dm['metrics']['胜']['signed_diff'],
            deviation=dm['metrics']['胜']['deviation'], avg_deviation=avg)[1]
        s_loss = v3._build_direction_profile(
            direction='负', short_cnt=cmp['负']['short_count'], hot_cnt=cmp['负']['hot_count'],
            signed_diff=dm['metrics']['负']['signed_diff'],
            deviation=dm['metrics']['负']['deviation'], avg_deviation=avg)[1]
        s_draw_raw = v3._build_direction_profile(
            direction='平', short_cnt=cmp['平']['short_count'], hot_cnt=cmp['平']['hot_count'],
            signed_diff=dm['metrics']['平']['signed_diff'],
            deviation=dm['metrics']['平']['deviation'], avg_deviation=avg)[1]

        n_bar = (nd['胜'] + nd['负']) / 2
        ratio.append(n_bar / nd['平'])

        d = abs(s_win - s_loss)
        dwl.append(d)

        b_draw = (dm['metrics']['平']['deviation'] - avg) * 0.35 + cmp['平']['hot_minus_short'] * 0.15
        c_draw = 1 + v3.ALPHA_DRAW_SCARCITY * math.log(1 + n_bar / nd['平'])
        w = math.exp(-(d ** 2) / (2 * v3.TAU_BALANCE ** 2))
        comp = max(s_win, s_loss)
        if w > 1e-9:
            beta_req_rows.append((d, (comp - s_draw_raw * c_draw - b_draw) / w))

        ga = v3.derive_g_attack(case.lam_h, case.lam_a)
        if ga['available']:
            g_attack.append(ga['g_attack'])
        d_m_draw.append(cmp['平']['hot_minus_short'])

    return {
        'cases': cases,
        'zero_info_excluded': zero_info,
        'skipped_missing': skipped_missing,
        'n_calibration': len(ratio),
        'ratio': ratio, 'dwl': dwl, 'g_attack': g_attack,
        'd_m_draw': d_m_draw, 'beta_req_rows': beta_req_rows,
    }


def report(data: dict) -> dict:
    ratio, dwl = data['ratio'], data['dwl']
    out: dict = {'sample': {
        'cases': data['cases'],
        'calibration_n': data['n_calibration'],
        'zero_info_excluded': data['zero_info_excluded'],
        'skipped_missing': data['skipped_missing'],
    }}

    print('=' * 78)
    print(f"样本 {data['cases']} 组：可标定 {data['n_calibration']} 组；"
          f"剔除零信息 {data['zero_info_excluded']} 组；缺项 {data['skipped_missing']} 组")
    print('=' * 78)

    # ---------------- α ----------------
    print('\n[α] N̄_non-draw / N_draw 分布')
    qr = _qs(ratio)
    print(f"  分位: {qr}")
    uniq = sorted(set(round(r, 3) for r in ratio))
    print(f"  不同取值个数 = {len(uniq)}（前 8 个: {uniq[:8]}）")
    alpha_tbl = []
    for a in (0.25, 0.30, 0.35, 0.40, 0.50):
        cs = [1 + a * math.log(1 + r) for r in ratio]
        row = {'alpha': a, 'c_draw': _qs(cs, (.05, .50, .95))}
        alpha_tbl.append(row)
        print(f"  α={a:.2f} → C_draw p5={row['c_draw']['p5']:.3f} "
              f"p50={row['c_draw']['p50']:.3f} p95={row['c_draw']['p95']:.3f}")
    degenerate = (qr['p25'] == qr['p50'] == qr['p75'])
    print(f"  => 不同取值 {len(uniq)} 个，但 p25=p50=p75="
          f"{'相同（分布实质退化）' if degenerate else '不同'}"
          f"，α {'不可从本语料唯一确定，只能给区间内可检验的上界' if degenerate else '可按分位落点'}")
    out['alpha'] = {'ratio_quantiles': qr, 'distinct_values': len(uniq),
                    'degenerate': degenerate, 'table': alpha_tbl,
                    'selected': v3.ALPHA_DRAW_SCARCITY}

    # ---------------- τ ----------------
    print('\n[τ] Δ_wl = |S_win − S_loss| 分布')
    qd = _qs(dwl, (.10, .25, .50, .75, .90))
    print(f"  分位: {qd}")
    print('  直方图:')
    for h in _hist(dwl, [0, 0.5, 1.0, 1.5, 2.5, 3.5, 5.0, 99.0]):
        print(f"    {h['range']:<12} {h['n']:5d}  {h['pct']:6.2f}%  {'#' * int(h['pct'] / 2)}")
    tau_tbl = []
    for t in (0.50, 1.00, 1.60, 2.50, 3.50):
        ws = [math.exp(-(d ** 2) / (2 * t ** 2)) for d in dwl]
        row = {'tau': t, 'w': _qs(ws, (.10, .25, .50, .75, .90))}
        tau_tbl.append(row)
        print(f"  τ={t:.2f} → **W 分布**的 p10/p25/p50/p75/p90 = "
              f"{row['w']['p10']:.3f}/{row['w']['p25']:.3f}/{row['w']['p50']:.3f}/"
              f"{row['w']['p75']:.3f}/{row['w']['p90']:.3f}"
              f"（W 随 Δ 单调递减，故 W 的 p10 对应 Δ 的 p90）")
    print(f"  => 选定 τ={v3.TAU_BALANCE}：Δ_wl 的 p25 落在 W≈"
          f"{math.exp(-(_q(dwl, .25) ** 2) / (2 * v3.TAU_BALANCE ** 2)):.3f}，"
          '即「最紧四分之一」档 W 仍接近 1，p50 档明显衰减')
    out['tau'] = {'delta_wl_quantiles': qd,
                  'hist': _hist(dwl, [0, 0.5, 1.0, 1.5, 2.5, 3.5, 5.0, 99.0]),
                  'table': tau_tbl, 'selected': v3.TAU_BALANCE}

    # ---------------- β ----------------
    print('\n[β] 反超所需 β_req = (max(S胜,S负) − S_draw,raw·C_draw − B_draw) / W_balance')
    beta_tbl = []
    bands = [(0, 0.5), (0.5, 1.0), (1.0, 1.5), (1.5, 2.5), (2.5, 3.5), (3.5, 99)]
    for lo, hi in bands:
        grp = [b for d, b in data['beta_req_rows'] if lo <= d < hi]
        if not grp:
            continue
        row = {'delta_wl_band': f'[{lo:g},{hi:g})', 'n': len(grp),
               'beta_req': _qs(grp, (.10, .50, .90))}
        beta_tbl.append(row)
        print(f"  Δ_wl {row['delta_wl_band']:<11} n={row['n']:4d}  "
              f"β_req p10={row['beta_req']['p10']:7.2f} p50={row['beta_req']['p50']:7.2f} "
              f"p90={row['beta_req']['p90']:8.2f}")
    tight = [r['beta_req']['p50'] for r in beta_tbl
             if r['delta_wl_band'] in ('[0,0.5)', '[0.5,1)', '[1,1.5)')]
    loose = [r['beta_req']['p50'] for r in beta_tbl
             if r['delta_wl_band'] in ('[1.5,2.5)', '[2.5,3.5)', '[3.5,99)')]
    print(f"  => 选定 β={v3.BETA_DRAW_PROTECT}：胶着档(Δ_wl<1.5)中位门槛 "
          f"{[round(x, 2) for x in tight]}；非胶着档(Δ_wl≥1.5) "
          f"{[round(x, 2) for x in loose]}")
    if tight and loose:
        can = sum(1 for x in tight if v3.BETA_DRAW_PROTECT >= x)
        print(f"     β 越过 {can}/{len(tight)} 个胶着档门槛，"
              f"未越过 {sum(1 for x in loose if v3.BETA_DRAW_PROTECT < x)}/{len(loose)} 个非胶着档门槛")
    out['beta'] = {'table': beta_tbl, 'selected': v3.BETA_DRAW_PROTECT}

    # ---------------- γ1 / γ2 ----------------
    print('\n[γ1,γ2] P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)')
    print(f"  G_attack 分位: {_qs(data['g_attack'])}")
    print(f"  ΔM_draw  分位: {_qs([float(x) for x in data['d_m_draw']])}")
    ph, highs = [], 0
    for g, dm in zip(data['g_attack'], data['d_m_draw']):
        z = v3.GAMMA1_ATTACK * g + v3.GAMMA2_DM_DRAW * dm
        p = 1 / (1 + math.exp(-z))
        ph.append(p)
        if p >= 0.5:
            highs += 1
    n = len(ph) or 1
    print(f"  P_hot|draw 分位: {_qs(ph, (.05, .10, .25, .50, .75, .90, .95))}")
    print(f"  高平(P_hot≥0.5) {highs}/{len(ph)} = {highs / n * 100:.2f}%；"
          f"低平 {len(ph) - highs}/{len(ph)} = {(len(ph) - highs) / n * 100:.2f}%")
    print('  直方图:')
    for h in _hist(ph, [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01]):
        print(f"    {h['range']:<12} {h['n']:5d}  {h['pct']:6.2f}%  {'#' * int(h['pct'] / 2)}")
    print('  => γ1/γ2 共同决定一个输出分布，从单一分布**不可唯一识别**；'
          '选定值只保证 z 落在 Sigmoid 非饱和区（约 ±1.6）')
    out['gamma'] = {
        'g_attack_quantiles': _qs(data['g_attack']),
        'd_m_draw_quantiles': _qs([float(x) for x in data['d_m_draw']]),
        'p_hot_quantiles': _qs(ph),
        'p_hot_hist': _hist(ph, [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01]),
        'high_ratio_pct': round(highs / n * 100, 2),
        'low_ratio_pct': round((len(ph) - highs) / n * 100, 2),
        'identifiable': False,
        'selected': {'gamma1': v3.GAMMA1_ATTACK, 'gamma2': v3.GAMMA2_DM_DRAW},
    }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='平局专项保护五参数标定证据')
    parser.add_argument('--cases', type=int, default=1000)
    parser.add_argument('--json', type=str, default='')
    args = parser.parse_args(argv)

    data = collect(args.cases)
    summary = report(data)
    print('\n注：sweep 为合成网格（λ 中位 3.15，高于真实 2.5~2.8），真实数据需重标。')
    if args.json:
        Path(args.json).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'已写入 {args.json}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
