"""候选饥饿守卫：**静态**断言每条链路的候选结构上限 ≥ 3。

## 为什么是静态断言而不是「跑 N 场数存活集」

先前的版本会 import `app_v84_hermes` 再跑 `run_match_analysis_pipeline`。实测这个
导入**会写盘**（app 在导入期重建内嵌块），两次把仓库里的 4 个文件刷掉。守卫不能
以破坏仓库为代价，所以改成 AST 静态审计：读源码、数结构、断言上限。

静态审计能给出**比抽样更强的结论**：不是「60 场里有 0% 达到 3 项」，而是
「这条链路结构上不可能给出第 3 个候选」。

## 门槛的依据

`MIN_SURVIVORS = 3`，三条主规则各自需要什么：

* **W-1 / L-1**：「优先在市热组与市短组中匹配候选」——两组都要可见，同一方向
  至少 2 项；
* **D-2**：胜负接近时把「平」作为并行方向纳入——需要方向外至少 1 项；
* **D-3**：定平后给整组二元组（0-0/1-1 或 2-2/3-3）——需要平局至少 2 项。

1 项无从比较；2 项最多「市热 1 + 市短 1」，连分组都填不满，更给不出第三个可比项。
3 是「能比较」的下限。一条 31 项盘（三向固定 13/5/13）本来就有足够的原始候选，
所以 3 项不是苛求，而是「结构上是否留出了比较空间」这一条底线。

## 当前状态：**这条守卫是红的，而且红是对的**

2026-12-11 实测（`3dda69a`）：

    run_match_analysis_pipeline：登记 1 个判决 → 候选上限 2    ← 红
    analyze_match：登记 15 处（8 个子系统）→ 候选上限 30

根因是**链路结构**，不是候选生成「掐」掉了候选：`run_match_analysis_pipeline`
只注册 `ScoreOddsAnalyzerModule.analyze` 一个判决，而 `analyze` 只交出「压赔最深
的一支 + 同向一支」。

**不要调门槛让它绿。** 要修就修那条链路的判决来源；改完后连同本 docstring 的
实测数字一起更新。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

#: 每条链路至少要有几个候选，规则层才谈得上「比较」。依据见模块 docstring。
MIN_SURVIVORS = 3


def _probe():
    """导入静态探针（`scripts/probe_candidate_starvation.py`），不执行 app。"""
    path = ROOT / 'scripts' / 'probe_candidate_starvation.py'
    assert path.exists(), f'探针脚本不在：{path}'
    spec = importlib.util.spec_from_file_location('_probe_candidate_starvation', path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules['_probe_candidate_starvation'] = module
    spec.loader.exec_module(module)
    return module


def _summary() -> dict:
    return _probe().audit(ROOT)


def test_probe_does_not_import_the_app() -> None:
    """探针必须是纯静态：加载它**不会新增** app 或任何运行时模块到 sys.modules。

    不能直接断言 `'app_v84_hermes' not in sys.modules`——整个 pytest 会话里别的
    测试可能已经导入过它。这里比较「加载探针前后」的模块集合差集，只看探针自己
    引入了什么。
    """
    before = set(sys.modules)
    _probe()
    added = {name for name in set(sys.modules) - before}
    forbidden = {name for name in added
                 if name.split('.')[0] in ('app_v84_hermes', 'score_direction_v3',
                                           'score_attribution_rules',
                                           'blade_deepseek_pipeline',
                                           'streamlit', 'pandas')}
    assert not forbidden, (
        f'探针在导入期引入了运行时模块 {sorted(forbidden)}；'
        'app 的导入期会重建内嵌块并写盘，探针必须保持纯静态')


def test_pipeline_candidate_ceiling_is_enough() -> None:
    """`run_match_analysis_pipeline` 的候选结构上限必须 ≥ `MIN_SURVIVORS`。

    这条现在是红的：该链路只登记 1 个判决、每个判决最多 2 个比分，上限 = 2。
    红即目标（记录在 docstring 里），不是把门槛调低就能过的事。
    """
    summary = _summary()
    pipe = summary['pipeline']
    detail = (f'登记判决 {pipe["n_registered"]} 个 {pipe["registered"]}；'
              f'每判决最多 {summary["scores_per_verdict"]} 个比分；'
              f'候选上限 {pipe["ceiling"]}（要求 ≥ {MIN_SURVIVORS}）')

    assert pipe['found'], '找不到 run_match_analysis_pipeline，结构变了'
    assert pipe['ceiling'] >= MIN_SURVIVORS, (
        '候选饥饿（结构性）：`run_match_analysis_pipeline` 的候选池上限不足，'
        '规则层没有第三个可比项，只能按 app 侧原顺序抄一遍。\n'
        f'{detail}\n'
        '要修的是这条链路的判决来源（它只注册 ScoreOddsAnalyzerModule.analyze '
        '一个判决），不是把门槛调低。'
    )


def test_production_candidate_ceiling_is_enough() -> None:
    """`analyze_match`（生产链路）的候选结构上限同样必须 ≥ `MIN_SURVIVORS`。

    生产链路有 15 处登记、覆盖 8 个子系统，上限 30。这条同时是「两条链路必须分别
    衡量」的证据：pipeline 的上限 2 不能用来推断生产的候选丰度。
    """
    summary = _summary()
    prod = summary['production']
    assert prod['found'], '找不到 analyze_match，结构变了'
    assert prod['n_modules'] >= summary['min_production_verdicts'], (
        f'生产链路只登记 {prod["n_modules"]} 个子系统：{prod["modules"]}；'
        f'低于 {summary["min_production_verdicts"]}，一赛一方案的模块可能被摘掉了')
    assert prod['ceiling'] >= MIN_SURVIVORS, (
        f'生产链路候选上限 {prod["ceiling"]} < {MIN_SURVIVORS}：'
        f'登记判决 {prod["n_registered"]} 个')


def test_the_two_paths_are_measured_separately() -> None:
    """守卫必须分别衡量两条链路——合成一个数会掩盖差异。

    实测 pipeline=2、production=30。若只报一个数，要么把生产的问题掩盖掉，
    要么把 sweep 的夹具局限说成生产缺陷。
    """
    summary = _summary()
    assert summary['pipeline']['ceiling'] != summary['production']['ceiling'], (
        f'两条链路候选上限相同（{summary["pipeline"]["ceiling"]}），'
        '要么结构变了，要么本守卫失去了区分度')
