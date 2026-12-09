"""行为探针：calibrate_lambdas_by_market 的融合/自偏移行为取证。

不进入主程序，只导入函数并按给定 (implied, history) 直调。
implied 通过 ref_ah/ref_ou 真值盘口构造：λ_h=(OU-AH)/2, λ_a=(OU+AH)/2（互逆）。

每档同时给出：
  * offset / adj / fused —— 按函数自身的规则解析出来（offset=clip(Δ×frac, ±cap)，
    adj=implied−offset，fused=adj×α+history×(1−α)），与函数日志对账；
  * final —— 函数真实返回值（含已有的「总量兜底」与 OU≥3.0 下限两条独立规则）；
  * floor —— final 与 fused 不一致即为触发了兜底/下限，此时 final 不代表融合效果。

前后对照：用 `--app <另一份 app_v84_hermes.py>` 指向 origin/master 的副本即可。

用法：
    python scripts/probe_lambda_fusion_offset.py
    python scripts/probe_lambda_fusion_offset.py --app /tmp/prefix_app_v84_hermes.py
    python scripts/probe_lambda_fusion_offset.py --json
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_calibrate(app_path: Path | None = None):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    os.environ.setdefault('BLADE_HEADLESS', '1')
    target = Path(app_path) if app_path else ROOT / 'app_v84_hermes.py'
    spec = importlib.util.spec_from_file_location('_fl_probe', target)
    mod = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(mod)
    return mod.calibrate_lambdas_by_market


def implied_to_lines(lam_h: float, lam_a: float) -> tuple[float, float]:
    """由 (λ_h, λ_a) 反推 (AH, OU)，与函数内正解互逆。"""
    return lam_a - lam_h, lam_h + lam_a


_NUM = r'[-+]?\d+\.\d+'


def _grab(log: str, pattern: str) -> list[float]:
    m = re.search(pattern, log)
    return [float(x) for x in m.groups()] if m else []


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def run_case(calib, lam_h: float, lam_a: float, hist_h: float, hist_a: float,
             offset_threshold: float = 0.4, offset_frac: float = 0.3,
             offset_cap: float = 0.35, **kwargs) -> dict:
    betfair_missing = bool(kwargs.pop('betfair_missing', False))
    ah, ou = implied_to_lines(lam_h, lam_a)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        fh, fa = calib(hist_h, hist_a, [], ref_ah_line=ah, ref_ou_line=ou,
                       betfair_missing=betfair_missing,
                       offset_threshold=offset_threshold, offset_frac=offset_frac,
                       offset_cap=offset_cap, **kwargs)
    log = buf.getvalue()
    line = next((ln.strip() for ln in log.splitlines() if 'λ偏移补偿' in ln), '')

    # 由日志取函数实际用的 offset / adj / alpha（改前日志是「融合后」，取不到 adj）
    off = _grab(log, rf'offset=\(({_NUM}),({_NUM})\)')
    adj = _grab(log, rf'implied_adj=\(({_NUM}),({_NUM})\)')
    alph = _grab(log, rf'α_market=({_NUM}) α_history=({_NUM})')
    fused_log = _grab(log, rf'fused=\(({_NUM}),({_NUM})\)')

    # 解析期望值：改前改后都用同一套「offset 在融合前」口径算一遍，便于对照
    delta_h = lam_h - hist_h
    delta_a = lam_a - hist_a
    auto = kwargs.get('auto_offset', True)
    exp_off_h = _clip(delta_h * offset_frac, -offset_cap, offset_cap) if (
        auto and abs(kwargs.get('offset_h') or 0.0) < 1e-12 and abs(delta_h) > offset_threshold) else 0.0
    exp_off_a = _clip(delta_a * offset_frac, -offset_cap, offset_cap) if (
        auto and abs(kwargs.get('offset_a') or 0.0) < 1e-12 and abs(delta_a) > offset_threshold) else 0.0

    # 按函数文档里的既有规则独立复算 alpha（改前日志不含 alpha，用它补齐对照列；
    # 改后日志有 alpha 时以日志为准并核对两者一致）。
    depth = abs(ah)
    alpha_rule = 0.90 if depth > 2.0 else 0.85 if depth > 1.5 else 0.78 if depth > 1.0 else 0.70
    if betfair_missing and alpha_rule > 0.5:
        alpha_rule = 0.5

    row = {
        'implied_h': lam_h, 'implied_a': lam_a,
        'history_h': hist_h, 'history_a': hist_a,
        'delta_h': round(delta_h, 6), 'delta_a': round(delta_a, 6),
        'offset_h': off[0] if off else exp_off_h,
        'offset_a': off[1] if off else exp_off_a,
        'alpha_market': alph[0] if alph else alpha_rule,
        'alpha_history': alph[1] if alph else round(1.0 - alpha_rule, 6),
        'adj_h': adj[0] if adj else round(lam_h - exp_off_h, 6),
        'adj_a': adj[1] if adj else round(lam_a - exp_off_a, 6),
        'fused_log_h': fused_log[0] if fused_log else None,
        'fused_log_a': fused_log[1] if fused_log else None,
        'final_h': round(fh, 6), 'final_a': round(fa, 6),
        'floor_touched': '',
        'log': line,
    }
    a_m = row['alpha_market']
    a_h = row['alpha_history']
    # 两种融合口径都算出来（口径本身是本次改动的对象，不由版本推断）：
    #   old: fused = α·I + (1−α)·H          偏移再加到融合结果上
    #   new: fused = α·(I−off) + (1−α)·H    偏移只修 implied
    row['fuse_old_h'] = round(lam_h * a_m + hist_h * a_h, 6)
    row['fuse_old_a'] = round(lam_a * a_m + hist_a * a_h, 6)
    row['post_offset_h'] = round(row['fuse_old_h'] + row['offset_h'], 6)  # 旧口径的 final
    row['post_offset_a'] = round(row['fuse_old_a'] + row['offset_a'], 6)
    row['fuse_new_h'] = round(row['adj_h'] * a_m + hist_h * a_h, 6)
    row['fuse_new_a'] = round(row['adj_a'] * a_m + hist_a * a_h, 6)
    # 融合之后还有两条既有规则会改写总量（0.8×OU 兜底、OU≥3.0 的 EV 下限）。
    # final 与本版本「融合口径」的期望值不一致即说明被这两条接管。
    row['formula'] = 'fuse_after_offset' if '融合前' in line else 'fuse_then_offset'
    expected_h = row['fuse_new_h'] if row['formula'] == 'fuse_after_offset' else row['post_offset_h']
    expected_a = row['fuse_new_a'] if row['formula'] == 'fuse_after_offset' else row['post_offset_a']
    row['floor_touched'] = (
        abs(row['final_h'] - expected_h) > 1e-4 or abs(row['final_a'] - expected_a) > 1e-4
    )
    return row


#: 用户指定档：|Δ| = 0.2 / 0.5 / 1.0 / 2.0。
#: AH 必须落在 0.25 格点上（standardize_ah_line 会取整），所以 |Δ|=0.2 的最近
#: 可复现样本取 0.25（阈下那一档）。
#: 除最后两档外，所有样本的 OU 都 < 3.0 且融合后总量 ≥ 0.8×OU，故意避开
#: 融合之后的两条既有规则（0.8×OU 总量兜底、OU≥3.0 的 EV 下限），使 final
#: 就是融合结果本身；被那两条接管的档用 floor 列标出，并单列融合前值。
CASES = [
    # (标题, implied_h, implied_a, hist_h, hist_a, betfair_missing, kwargs)
    ('|Δ|=0.25 阈下', 1.75, 1.0, 1.50, 1.0, False, {}),
    ('|Δ|=0.5 阈上', 1.75, 1.0, 1.25, 1.0, False, {}),
    ('|Δ|=0.5 阈上·必发缺失', 1.75, 1.0, 1.25, 1.0, True, {}),
    ('|Δ|=1.0 阈上', 1.75, 1.0, 0.75, 1.4, False, {}),
    ('|Δ|=1.0 阈上·必发缺失', 1.75, 1.0, 0.75, 1.4, True, {}),
    ('|Δ|=1.0 关掉 auto_offset', 1.75, 1.0, 0.75, 1.4, False,
     {'auto_offset': False}),
    ('|Δ|=1.25 触 offset_cap', 2.0, 0.75, 0.75, 1.4, False, {}),
    ('|Δ|=1.25 触顶·必发缺失', 2.0, 0.75, 0.75, 1.4, True, {}),
    ('|Δ|=2.0 双向', 2.25, 0.5, 0.25, 2.5, False, {}),
    ('|Δ|=2.0 双向·必发缺失', 2.25, 0.5, 0.25, 2.5, True, {}),
    # 原缺陷复现档（用户给的那组）：implied 2.0 / history 1.0，总量 3.0，
    # 会同时触发 OU≥3.0 的既有 EV 下限，故 floor=YES，final 不代表融合本身。
    ('缺陷复现 2.0/1.0 ← 1.0/1.0', 2.0, 1.0, 1.0, 1.0, False, {}),
    ('缺陷复现·必发缺失', 2.0, 1.0, 1.0, 1.0, True, {}),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--app', default=None, help='另一份 app_v84_hermes.py（用于前后对照）')
    args = ap.parse_args()
    calib = _load_calibrate(Path(args.app) if args.app else None)

    rows = []
    for title, ih, ia, hh, ha, bf_missing, kw in CASES:
        r = run_case(calib, ih, ia, hh, ha, betfair_missing=bf_missing, **kw)
        r['title'] = title
        rows.append(r)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    def f(v):
        return '—' if v is None else f'{v:.4f}'

    print(f"{'case':<24}{'implied':>13}{'history':>11}{'Δ':>7}{'offset':>8}"
          f"{'α_m':>6}{'α_h':>6}{'old_f_h':>9}{'new_f_h':>9}{'final':>15}  floor")
    for r in rows:
        print(f"{r['title']:<24}"
              f"{r['implied_h']:>6.2f}/{r['implied_a']:<6.2f}"
              f"{r['history_h']:>5.2f}/{r['history_a']:<5.2f}"
              f"{r['delta_h']:>+7.2f}"
              f"{f(r['offset_h']):>8}"
              f"{f(r['alpha_market']):>6}"
              f"{f(r['alpha_history']):>6}"
              f"{f(r['post_offset_h']):>9}"
              f"{f(r['fuse_new_h']):>9}"
              f"{r['final_h']:>7.4f}/{r['final_a']:<8.4f}"
              f"  {'YES' if r['floor_touched'] else 'no'}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
