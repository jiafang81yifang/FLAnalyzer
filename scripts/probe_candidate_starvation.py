#!/usr/bin/env python3
"""候选饥饿：**纯静态**结构审计（不导入 app、不导入任何运行时模块）。

## 为什么是静态

先前版本 import `app_v84_hermes` 并跑 `run_match_analysis_pipeline`，而 app 在
导入期会重建内嵌块——每次跑都会把仓库里的 4 个文件刷掉。本版只做 AST 静态审计：
读源码、数结构、给结论，一个字都不执行，也不写 checkout。

## 这条脚本量的是三件事（静态可得，无需跑任何一场）

1. **每条链路把几个模块判决交给仲裁** —— 数 `collector.register(...)` 与
   `_note_subsystem(name, verdict)` 的处数；
2. **每个判决最多带几个候选比分** —— `ModuleVerdict` 只有 `first_score` /
   `second_score` 两个字段，所以每个判决上限是 2；
3. **候选池结构上限** = 登记判决数 × 2（去重后只会更少）。

## 实测结论（2026-12-11，`3dda69a`）

| 链路 | 登记判决数 | 候选结构上限 |
|---|---|---|
| `run_match_analysis_pipeline`（sweep / 探针走的这条） | **1** | **2** |
| `analyze_match`（生产每场走的这条） | **15**（8 个子系统） | **30** |

`run_match_analysis_pipeline` 只登记 `ScoreOddsAnalyzerModule.analyze` **一个**判决，
而 `analyze` 只交出「压赔最深的一支 + 同向一支」。所以这条链路上候选池上限恒为
2，规则层没有第三个可比项——不是候选生成「掐」掉了候选，是这条链路**结构上**
只有一个判决来源。

生产 `analyze_match` 有 15 处 `_note_subsystem(...)` 登记，覆盖 8 个子系统（名单过滤 /
V-Entropy / 拓扑 / Betfair / 泊松 / DPS / 动能雷达 / 比分博弈与压赔矩阵），
候选上限 30。**两条链路的候选丰度不是同一个量**；用 sweep 那条链路的低候选数
去推断生产链路，会得出错误结论。

## 用法

    python3 scripts/probe_candidate_starvation.py
    python3 scripts/probe_candidate_starvation.py --repo /path/to/checkout
    python3 scripts/probe_candidate_starvation.py --json /tmp/out.json

退出码：0 = 两条链路都数清了；1 = 结构变了（找不到函数或一处登记都没数到）。
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

#: 每个 `ModuleVerdict` 最多携带的候选比分个数（`first_score` / `second_score`）。
SCORES_PER_VERDICT = 2

#: 生产链路期望登记的最少子系统数。低于它说明「一赛一方案」的模块被摘掉了。
MIN_PRODUCTION_VERDICTS = 3


def _find_function(tree: ast.AST, name: str) -> ast.AST | None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _registered_in_pipeline(fn: ast.AST) -> list[str]:
    """`run_match_analysis_pipeline` 里 `collector.register(x)` 的对象名。"""
    out: list[str] = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        attr = node.func
        if (isinstance(attr, ast.Attribute) and attr.attr == 'register'
                and isinstance(attr.value, ast.Name) and attr.value.id == 'collector'):
            arg = node.args[0] if node.args else None
            out.append(arg.id if isinstance(arg, ast.Name) else '<expr>')
    return out


def _registered_in_analyze_match(fn: ast.AST) -> list[tuple[str, str]]:
    """`analyze_match` 里 `_note_subsystem('<模块名>', <verdict>)` 的 (模块, 判决变量)。

    `_note_subsystem(name, None, err)` 是「登记失败」分支，不算一次登记。
    """
    out: list[tuple[str, str]] = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == '_note_subsystem'):
            continue
        if len(node.args) < 2:
            continue
        name_arg, verdict_arg = node.args[0], node.args[1]
        module = (name_arg.value if isinstance(name_arg, ast.Constant)
                  and isinstance(name_arg.value, str) else '<dynamic>')
        verdict = verdict_arg.id if isinstance(verdict_arg, ast.Name) else '<expr>'
        if verdict == 'None':
            continue
        out.append((module, verdict))
    return out


def audit(repo: Path) -> dict:
    app_path = repo / 'app_v84_hermes.py'
    if not app_path.exists():
        raise SystemExit(f'找不到 {app_path}')
    tree = ast.parse(app_path.read_text(encoding='utf-8'))

    pipeline_fn = _find_function(tree, 'run_match_analysis_pipeline')
    analyze_fn = _find_function(tree, 'analyze_match')
    pipeline_regs = _registered_in_pipeline(pipeline_fn) if pipeline_fn else []
    production_regs = _registered_in_analyze_match(analyze_fn) if analyze_fn else []
    production_modules = sorted({m for m, _v in production_regs})

    return {
        'repo': str(repo),
        'app': str(app_path),
        'scores_per_verdict': SCORES_PER_VERDICT,
        'pipeline': {
            'found': pipeline_fn is not None,
            'registered': pipeline_regs,
            'n_registered': len(pipeline_regs),
            'ceiling': len(pipeline_regs) * SCORES_PER_VERDICT,
        },
        'production': {
            'found': analyze_fn is not None,
            'registered': [list(x) for x in production_regs],
            'n_registered': len(production_regs),
            'modules': production_modules,
            'n_modules': len(production_modules),
            'ceiling': len(production_regs) * SCORES_PER_VERDICT,
        },
        'min_production_verdicts': MIN_PRODUCTION_VERDICTS,
    }


def _print_report(summary: dict) -> None:
    pipe = summary['pipeline']
    prod = summary['production']
    print(f'repo = {summary["repo"]}')
    print(f'每个 ModuleVerdict 最多携带 {summary["scores_per_verdict"]} 个候选比分')
    print()
    print('【run_match_analysis_pipeline】(sweep / 探针走的这条)')
    print(f'  登记判决 {pipe["n_registered"]} 个：{pipe["registered"]}')
    print(f'  → 候选池结构上限 {pipe["ceiling"]}')
    if pipe['ceiling'] < 3:
        print('  → 该链路**结构上**不可能给出第 3 个候选：只有一个判决来源。')
        print('    规则层在此路径上无法比较，settle_arbitration 只能 applied=False。')
    print()
    print('【analyze_match】(生产每场走的这条)')
    print(f'  登记判决 {prod["n_registered"]} 个，覆盖 {prod["n_modules"]} 个子系统：')
    for name in prod['modules']:
        print(f'    - {name}')
    print(f'  → 候选池结构上限 {prod["ceiling"]}')
    print()
    print(f'结论：两条链路的候选丰度不是同一个量。'
          f'pipeline={pipe["ceiling"]}，production={prod["ceiling"]}。')


def main(argv=None) -> int:
    default_repo = Path(__file__).resolve().parents[1]
    ap = argparse.ArgumentParser(description='候选饥饿静态审计')
    ap.add_argument('--repo', default=str(default_repo))
    ap.add_argument('--json', dest='json_out', default=None)
    args = ap.parse_args(argv)

    summary = audit(Path(args.repo).resolve())
    _print_report(summary)
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'\n已写 {args.json_out}')
    if not summary['pipeline']['found'] or not summary['production']['found']:
        print('\n结构变了：找不到 run_match_analysis_pipeline 或 analyze_match',
              file=sys.stderr)
        return 1
    if not summary['pipeline']['n_registered'] or not summary['production']['n_registered']:
        print('\n结构变了：某条链路一处登记都没数到', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
