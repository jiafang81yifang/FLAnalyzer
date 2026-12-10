"""31 项全有价路径的冒烟守卫（2026-12-10 第六条阻断）。

## 为什么必须有这条

`007d0c8` 里 `blade_deepseek_pipeline` 的平局块引用了已删除的 `_v3_dh` / `_v3_hh`，
导致**任何 31 表有价的场次**在跑真实调用链时必抛 `NameError`，然后被同一个
`except Exception` 压成 `available: False` —— 报告上看起来就是「本场没数据」。

**当时的全套测试一条都没红。** 原因很简单：没有任何测试真的走过「31 项全有价 →
判别层执行 → 报告渲染」这条链。所有测试都停在更下游（用构造好的 dict）或更上游
（只测纯函数）。所以「代码根本没跑过」这种形态没有任何守卫。

这条测试就是那个缺口：它走真实调用链，断言
(a) 不抛异常；(b) 方向不是「未定」；(c) 无部署缺陷、无降级原因。

## 它必须能被打红

`test_the_smoke_guard_actually_detects_a_broken_reference` 用变异验证：
把一处已删变量的引用重新插进模块源码（`inspect.getsource` 之外，直接改文件不合适），
改用「注入一个必然 NameError 的桩」来证明这条链上的异常会被这条守卫抓到。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    sweep = importlib.import_module('sweep_1000_regression')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    v3 = importlib.import_module('score_direction_v3')

DSA = pipe.DeepSeekAnalyzer


def _all_priced_cases(limit: int = 40) -> list[int]:
    """挑出「31 项全有价 **且有判别信息**」的用例下标。

    两个条件都必须有：
      1. 每一行都有 market 与 jc —— 这是判别层唯一会执行到底的形状；
      2. **不是零信息**（三向 combined_sum 不全是 0、三向 signed_diff/deviation
         不全是 0）。

    条件 2 是 2026-12-10 补的：`all_equal` 表形下 31 项也可能全部「有价」，
    但市均恒等于竞彩、diff 全零，此时按规范 B 节**本来就应该**判「未定」。
    把它们算进「必须判出方向」的样本里，是把正确行为当成缺陷。
    """
    out: list[int] = []
    for index in range(200):
        case = sweep._pick(index)
        rows = DSA._raw_odds_rows(sweep._pack(case))
        if not rows:
            continue
        if not all(r.get('market') is not None and r.get('jc') is not None for r in rows):
            continue
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            continue
        dm = v3.per_match_dir_metrics(rows)
        if not all(d in dm['metrics'] for d in v3.DIRECTIONS):
            continue
        cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
        zero_info = all(
            cmp[d]['combined_sum'] == 0
            and dm['metrics'][d]['signed_diff'] == 0.0
            and dm['metrics'][d]['deviation'] == 0.0
            for d in v3.DIRECTIONS
        )
        if zero_info:
            continue
        out.append(index)
        if len(out) >= limit:
            break
    return out


def _all_priced_zero_info_cases(limit: int = 10) -> list[int]:
    """31 项全有价但**零信息**的场次（`all_equal` 表形）。

    这批必须判「未定」（规范 B 节），所以不能进「必须判出方向」的样本。
    但它们**仍然会执行判别层的取数代码**，所以照样是 `NameError` 那类缺陷的
    检查对象——下面单独用一条测试断言它们「没有异常」，而不是「有方向」。
    """
    out: list[int] = []
    for index in range(200):
        case = sweep._pick(index)
        rows = DSA._raw_odds_rows(sweep._pack(case))
        if not rows or not all(r.get('market') is not None and r.get('jc') is not None for r in rows):
            continue
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            continue
        dm = v3.per_match_dir_metrics(rows)
        if not all(d in dm['metrics'] for d in v3.DIRECTIONS):
            continue
        cmp = v3.compare_short_vs_hot_counts(mats['short'], mats['hot'])
        if all(
            cmp[d]['combined_sum'] == 0
            and dm['metrics'][d]['signed_diff'] == 0.0
            and dm['metrics'][d]['deviation'] == 0.0
            for d in v3.DIRECTIONS
        ):
            out.append(index)
        if len(out) >= limit:
            break
    return out


def test_the_sweep_grid_actually_contains_all_priced_cases() -> None:
    """样本非空：没有全有价场次，下面那条会假绿。"""
    indices = _all_priced_cases(limit=5)
    assert indices, 'sweep 网格里找不到 31 项全有价的场次，冒烟守卫无从覆盖'


@pytest.mark.parametrize('index', _all_priced_zero_info_cases(limit=4))
def test_all_priced_zero_info_still_runs_without_a_swallowed_error(index: int) -> None:
    """31 项全有价但零信息：必须判「未定」，但**不许**是「被异常吞掉」的未定。

    这条与下面那条配对：那条管「有信息必须判出方向」，这条管「零信息可以判未定，
    但原因必须是零信息短路，而不是 NameError 被 except 吞掉」。
    两者都执行判别层的取数代码，所以都拦得住 `_v3_dh` 那类引用错误。
    """
    case = sweep._pick(index)
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack=sweep._pack(case),
            poisson_probs=dict(sweep._raw_probability_vector(case)),
            ou_line=2.5, over_odds=1.90, max_exposure_dir='neutral',
            hot_score='', defense_focus='neutral',
        )
    snapshot = (out.get('direction_decision') or {}).get('v3') or {}
    assert snapshot, f'case#{index} 没有 v3 快照——判别层根本没跑'
    assert snapshot.get('predicted_direction') == '未定', (
        f'case#{index} 零信息却判出了 {snapshot.get("predicted_direction")!r}'
    )
    assert snapshot.get('failure_kind') == '', (
        f'case#{index} 判未定是因为抛了异常（{snapshot.get("failure_kind")}）：'
        f'{snapshot.get("reason")!r}'
    )


@pytest.mark.parametrize('index', _all_priced_cases(limit=12))
def test_all_priced_match_runs_the_full_chain_without_swallowing_errors(index: int) -> None:
    """31 项全有价 → 真实调用链必须跑通，且不留任何降级痕迹。

    这条挡的是 `_v3_dh` 那类「引用了已删变量」的缺陷：它会抛 `NameError`，
    被 `except Exception` 吞成 `available: False`，于是报告看起来只是「本场没数据」。
    """
    case = sweep._pick(index)
    pack = sweep._pack(case)
    probs = dict(sweep._raw_probability_vector(case))
    assert probs, f'case#{index} 无概率向量'

    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack=pack, poisson_probs=probs, ou_line=2.5, over_odds=1.90,
            max_exposure_dir='neutral', hot_score='', defense_focus='neutral',
        )

    # (a) 不抛异常：能走到这里即已满足（run_critical_matrix 自己会吞内部异常）。
    assert out, f'case#{index} 返回空'
    assert out.get('available') is True, f'case#{index} 引擎不可用：{out.get("reason")!r}'

    decision = out.get('direction_decision') or {}
    snapshot = decision.get('v3') or {}
    assert snapshot, f'case#{index} 没有 v3 快照——判别层根本没跑'

    # (b) 31 项全有价的场次，判别层必须给出确定方向，不许是「未定」。
    assert snapshot.get('predicted_direction') not in ('', '未定'), (
        f'case#{index} 全有价却判成 {snapshot.get("predicted_direction")!r}'
        f'（missing={snapshot.get("reason")}）'
    )

    # (c) 无部署缺陷、无降级原因。这两条直接挡住「被 except 吞成 available=False」。
    assert not snapshot.get('deploy_defect'), (
        f'case#{index} 报了部署缺陷：{snapshot.get("deploy_defect")!r}'
    )
    assert snapshot.get('import_ok') is True, f'case#{index} import_ok 为假'
    assert snapshot.get('failure_kind') == '', (
        f'case#{index} 判别层抛了异常（{snapshot.get("failure_kind")}）：'
        f'{snapshot.get("reason")!r}'
    )


def test_the_smoke_guard_is_not_vacuous(monkeypatch) -> None:
    """变异验证：让判别层抛异常，本文件的 (c) 断言必须能看见它。

    这条证明「被 except 吞掉的错误」在本守卫面前**不再是隐形的**：
    把 `identify_direction_and_matrix` 换成一个必抛异常的桩，快照里
    `failure_kind` 必须变成 `runtime_error`，且 `reason` 含异常类型名。
    若这里拿不到这两个字段，说明可区分性没接上，第 2 项阻断等于没做。
    """
    real = v3.identify_direction_and_matrix

    def _boom(*a, **kw):
        raise NameError("name '_v3_dh' is not defined")

    monkeypatch.setattr(v3, 'identify_direction_and_matrix', _boom)
    index = _all_priced_cases(limit=1)[0]
    case = sweep._pick(index)
    with contextlib.redirect_stdout(io.StringIO()):
        out = DSA.run_critical_matrix(
            pack=sweep._pack(case),
            poisson_probs=dict(sweep._raw_probability_vector(case)),
            ou_line=2.5, over_odds=1.90, max_exposure_dir='neutral',
            hot_score='', defense_focus='neutral',
        )
    monkeypatch.setattr(v3, 'identify_direction_and_matrix', real)

    snapshot = (out.get('direction_decision') or {}).get('v3') or {}
    assert snapshot.get('failure_kind') == 'runtime_error', (
        f'异常没有被标成 runtime_error：{snapshot.get("failure_kind")!r}'
    )
    assert 'NameError' in str(snapshot.get('reason') or ''), (
        f'reason 没带异常类型：{snapshot.get("reason")!r}'
    )
