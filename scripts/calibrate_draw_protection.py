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
import itertools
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
    pipe = importlib.import_module('blade_deepseek_pipeline')
    v3 = importlib.import_module('score_direction_v3')
    try:
        sweep = importlib.import_module('sweep_1000_regression')
        _SWEEP_ERROR = ''
    except ImportError as _exc:
        # 本脚本只需要 `_pick` / `_pack` 这两个纯函数（都在 `sweep_1000_regression`
        # 里），但那个模块在**模块级**就 `import critical_matrix_engine`。引擎一旦
        # 删除，`sweep_1000_regression` 整体不可导入，本脚本也就取不到样本网格。
        #
        # 这里如实报错并给出去处，而不是让一句 traceback 把人引到
        # `critical_matrix_engine` 上（那会让人以为本脚本依赖引擎——它不依赖）。
        sweep = None
        _SWEEP_ERROR = f'{type(_exc).__name__}: {_exc}'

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
    for lo, hi in itertools.pairwise(edges):
        n = sum(1 for v in values if lo <= v < hi)
        out.append({'range': f'[{lo:g},{hi:g})', 'n': n,
                    'pct': round(n / len(values) * 100, 2) if values else 0})
    return out


def collect(cases: int) -> dict:
    """逐场收集标定所需原始量；零信息场次单列，不进标定样本。

    ## 样本网格的出处（以及它为什么是唯一的硬依赖）

    样本来自 `sweep_1000_regression._pick/_pack`：那是全仓**唯一**一份确定性
    1000 组网格。本脚本只借它的两个纯函数，不复刻一份网格——复刻出来的样本
    与 `score_direction_v3` 常量注释里记录的分位数对不上，标定结果就不可比。

    那个模块在模块级 import 引擎，所以引擎删除后它整体不可导入。这里**显式**
    报错并说明去处，不用 traceback 把人引到「本脚本依赖引擎」这个错误结论上
    ——本脚本对引擎零依赖，是样本提供方依赖它。
    """
    if sweep is None:
        raise RuntimeError(
            '样本网格不可用：`sweep_1000_regression` 导入失败（'
            f'{_SWEEP_ERROR}）。\n'
            '本脚本只借该模块的 `_pick` / `_pack` 两个纯函数，本身对引擎零依赖；\n'
            '失败的原因是 `sweep_1000_regression` 在模块级 import 了引擎。\n'
            '处理顺序：先让该网格模块去掉引擎导入（删除分支收尾的一部分），\n'
            '再重跑本脚本。已标定的五参数取值与分位数证据记录在\n'
            '`score_direction_v3` 的 ALPHA_DRAW_SCARCITY / TAU_BALANCE /\n'
            'BETA_DRAW_PROTECT / GAMMA1_ATTACK / GAMMA2_DM_DRAW 注释里，\n'
            '本脚本只负责重算与复核，不是取值的唯一载体。'
        )
    ratio, dwl, g_attack, d_m_draw = [], [], [], []
    beta_req_rows = []       # (delta_wl, beta_required)
    rows_for_beta: list[dict] = []   # β 验收用（d/W/base/comp）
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
        # 逐场保留 β 验收所需的最小量：Δ_wl、W、base(=raw·C+B)、竞争方向得分
        rows_for_beta.append({'d': d, 'W': w, 'base': s_draw_raw * c_draw + b_draw,
                              'comp': comp})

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
        'rows_for_beta': rows_for_beta,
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
    uniq = sorted({round(r, 3) for r in ratio})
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
    # C_draw 的实际离散度（用户 2026-12-10 点名要 min/p50/max 与极差）
    cs_sel = [1 + v3.ALPHA_DRAW_SCARCITY * math.log(1 + r) for r in ratio]
    c_min, c_max = min(cs_sel), max(cs_sel)
    c_p50 = _q(cs_sel, .50)
    c_mean = sum(cs_sel) / len(cs_sel)
    c_sd = (sum((c - c_mean) ** 2 for c in cs_sel) / len(cs_sel)) ** 0.5
    print(f"\n  C_draw(α={v3.ALPHA_DRAW_SCARCITY})：min={c_min:.4f} max={c_max:.4f} "
          f"p50={c_p50:.4f} mean={c_mean:.4f} std={c_sd:.4f}")
    print(f"  变异系数 std/mean = {c_sd / c_mean * 100:.2f}%  极差/均值 = "
          f"{(c_max - c_min) / c_mean * 100:.2f}%")
    print(f"  用固定 {c_p50:.4f} 替代：平均偏差 "
          f"{sum(abs(c - c_p50) / c_p50 for c in cs_sel) / len(cs_sel) * 100:.2f}%，"
          f"最大 {max(abs(c - c_p50) / c_p50 for c in cs_sel) * 100:.2f}%")
    print(f'  **定性结论**：C_draw 实质是约 {c_p50:.2f} 倍的**固定放大系数**，'
          '不是逐场自适应的稀缺度补偿——比值几乎恒为 2.6'
          '（31 项目录平 5 项 vs 胜负各 13 项的算术结果）。')
    print('  因此「平局能否被判出」几乎全靠 β·W_balance 这一项，C_draw 只是整体抬高基线。')
    out['alpha'] = {'ratio_quantiles': qr, 'distinct_values': len(uniq),
                    'degenerate': degenerate, 'table': alpha_tbl,
                    'selected': v3.ALPHA_DRAW_SCARCITY,
                    'c_draw': {'min': round(c_min, 4), 'p50': round(c_p50, 4),
                               'max': round(c_max, 4), 'mean': round(c_mean, 4),
                               'std': round(c_sd, 4),
                               'range': round(c_max - c_min, 4),
                               'cv_pct': round(c_sd / c_mean * 100, 2),
                               'range_over_mean_pct': round((c_max - c_min) / c_mean * 100, 2)}}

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
    print('\n[β] 标定口径：β = β_req(Δ_wl = τ)，**不是**「越过若干档」')
    print('  β_req = (max(S胜,S负) − S_draw,raw·C_draw − B_draw) / W_balance(Δ_wl)')
    print('  因 W 随 Δ 单调递减，β_req 必然随 Δ 单调递增 → 「越过三档」无定义：')
    print('  越过最宽那档就等于允许不胶着的场次也判平（过度保护）。')
    print()
    beta_tbl = []
    bands = [(0, 0.5), (0.5, 1.0), (1.0, 1.6), (1.6, 2.5), (2.5, 3.5), (3.5, 99)]
    for lo, hi in bands:
        grp = [b for d, b in data['beta_req_rows'] if lo <= d < hi]
        if not grp:
            continue
        row = {'delta_wl_band': f'[{lo:g},{hi:g})', 'n': len(grp),
               'beta_req': _qs(grp, (.25, .50, .75))}
        beta_tbl.append(row)
        print(f"  Δ_wl {row['delta_wl_band']:<11} n={row['n']:4d}  "
              f"β_req p25={row['beta_req']['p25']:7.2f} p50={row['beta_req']['p50']:7.2f} "
              f"p75={row['beta_req']['p75']:7.2f}")

    tau = v3.TAU_BALANCE
    near = [b for d, b in data['beta_req_rows'] if abs(d - tau) <= 0.15]
    beta_at_tau = _q(near, .50) if near else float('nan')
    print(f"\n  τ={tau} 处窄带 |Δ−τ|≤0.15（n={len(near)}）→ β_req 中位 = {beta_at_tau:.2f}")
    print(f"  => **选定 β = {v3.BETA_DRAW_PROTECT}**（= β_req(Δ=τ)）")
    print('     语义：带内(Δ<τ)平局有机会反超；出带后随 W 衰减自然输给胜负')

    # 逐档反超率 + 平局率（这是验收判据）
    print(f"\n[β 验收] 逐档「平局反超率」与总体平局率（同语料 N={data['n_calibration']}）")
    rows_all = data['rows_for_beta']
    beta = v3.BETA_DRAW_PROTECT
    draws = 0
    in_n = in_hit = out_n = out_hit = 0
    band_stat = []
    for r in rows_all:
        prot = r['base'] + beta * r['W']
        hit = prot > r['comp']
        if hit:
            draws += 1
        if r['d'] < tau:
            in_n += 1
            in_hit += 1 if hit else 0
        else:
            out_n += 1
            out_hit += 1 if hit else 0
    print(f"  带内(Δ<τ) n={in_n}  反超率 = {in_hit / in_n * 100 if in_n else 0:.1f}%"
          f"（占全样本 {in_n / len(rows_all) * 100 if rows_all else 0:.2f}%）")
    print(f"  带外(Δ≥τ) n={out_n}  反超率 = {out_hit / out_n * 100 if out_n else 0:.1f}%")
    print(f"  平局合计 = {draws} / {len(rows_all)} = "
          f"{draws / len(rows_all) * 100 if rows_all else 0:.2f}%")
    print('  基准：修前 135 组(13.5%)=零信息107+真hint28 ；撤兜底后 28 组(2.8%)；'
          '真实足球平局约 25~27%')
    for lo, hi in bands:
        grp = [r for r in rows_all if lo <= r['d'] < hi]
        if not grp:
            continue
        hit = sum(1 for r in grp if r['base'] + beta * r['W'] > r['comp'])
        band_stat.append({'band': f'[{lo:g},{hi:g})', 'n': len(grp),
                          'hit': hit, 'rate_pct': round(hit / len(grp) * 100, 2)})
        print(f"    Δ_wl [{lo:g},{hi:g}) n={len(grp):4d}  反超 {hit:4d} = {hit / len(grp) * 100:6.2f}%")
    out['beta'] = {'table': beta_tbl, 'beta_at_tau': round(beta_at_tau, 2),
                   'selected': beta, 'band_hit_rates': band_stat,
                   'in_band_n': in_n, 'in_band_rate_pct': round(in_hit / in_n * 100, 2) if in_n else 0,
                   'out_band_n': out_n, 'out_band_rate_pct': round(out_hit / out_n * 100, 2) if out_n else 0,
                   'draws': draws,
                   'draw_pct': round(draws / len(rows_all) * 100, 2) if rows_all else 0}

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
