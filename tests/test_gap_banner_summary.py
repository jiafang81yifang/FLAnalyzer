"""降级横幅摘要：「数据源有缺口」只在矩阵真有缺口行时出现。

用户 2026-12-05 实机日志（桑坦德竞技 vs 拉科）：

    📢 [降级横幅] … ｜数据源有缺口
    📉 [缺口进提示词] … 缺六盘口 0 块，31 表缺项 0 组

两行读起来互相打架。判据钉在 `compose_gap_banner` 的 `matrix_has_gap` 上
（只数 `  · ` 缺口行，赛前状态行不算），`data_gap_report` 透传，摘要读它；
`📉` 那行同时写出数据源缺口的项数，不再只报两组 0。

2026-12-06：报告里的「本场缺口」段已整段关闭，`data_gap_report` 不再产
`banner`。这份判据仍原样需要——它现在是**日志与提示词**的唯一依据。
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util as _ilu
import io
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer
MODULE = ROOT / 'blade_deepseek_pipeline.py'

#: 赛前：比分格都是 not_started，没有任何真实缺口。
STATUS_ONLY = {'rows': [{'fields': {
    'home_score': {'reason': 'not_started'}, 'away_score': {'reason': 'not_started'},
}, 'gaps': []}]}
#: 真缺口：亚盘让球没取到。
REAL_GAP = {'rows': [{'fields': {}, 'gaps': [
    {'field': 'asian_handicap', 'reason': 'source_empty'},
]}]}
BOTH = {'rows': [{'fields': {'home_score': {'reason': 'not_started'}}, 'gaps': [
    {'field': 'asian_handicap', 'reason': 'source_empty'},
]}]}


def _report(analyzer, matrix) -> dict:
    return analyzer.data_gap_report(boards_missing=[], cs31_missing=[], matrix=matrix)


def test_status_only_says_status_disclosed_not_data_gap() -> None:
    gap = _report(DSA, STATUS_ONLY)
    assert '数据源有缺口' not in gap['summary'], gap['summary']
    assert '赛前状态已披露' in gap['summary'], gap['summary']
    assert gap['matrix_has_gap'] is False and gap['matrix_gap_count'] == 0
    assert gap['prompt_block'] == '', '赛前状态不是缺口，不该进提示词的缺失数据块'


def test_real_gap_says_data_gap() -> None:
    gap = _report(DSA, REAL_GAP)
    assert '数据源有缺口' in gap['summary'], gap['summary']
    assert '赛前状态已披露' not in gap['summary'], gap['summary']
    assert gap['matrix_has_gap'] is True and gap['matrix_gap_count'] == 1
    assert '数据源缺口' in gap['prompt_block']


def test_real_gap_plus_status_reports_both_facts() -> None:
    gap = _report(DSA, BOTH)
    assert gap['summary'] == '数据源有缺口、赛前状态已披露', gap['summary']
    assert gap['matrix_gap_count'] == 1


def test_compose_gap_banner_exposes_the_flag() -> None:
    assert DSA.compose_gap_banner(matrix=STATUS_ONLY)['matrix_has_gap'] is False
    assert DSA.compose_gap_banner(matrix=REAL_GAP)['matrix_has_gap'] is True


def test_prompt_log_line_names_the_data_source_gap_count() -> None:
    """缺口披露那一行只在真有缺口时打印，且必须写出数据源缺口的项数。

    2026-12-06 之前这里是**两行**（`📉 [缺口进提示词]` + `📢 [降级横幅]`），
    说的却是同一份 `_gap`。用户要求同一信息只出现一次，两行合成了一行
    `📉 [缺口披露·进提示词/进横幅]`；这里的断言跟着改到那唯一一行上。

    同日 `⚠️【本场缺口（先说清楚，不影响出报）】` 这一**报告段**也被关闭，
    但那是渲染层的事：缺口清单仍进提示词、仍在日志里，所以 `📉` 这行必须留下。
    这条用例守的正是「段关了，日志还在」——别把两者一起删。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    # 切片锚点要落在**日志调用点**上，不是文档里第一次提到这个 emoji 的位置：
    # 现在多处 docstring 会引用这行日志解释消费点，按首次出现切会把文档切进来。
    # 实际写法是 `print(\n            f"   📉 [缺口披露·{_gap_where}] …"`（跨行）。
    at = source.index('f"   📉 [缺口披露·')
    window = source[at:at + 1200]
    assert "数据源缺口 {_gap.get('matrix_gap_count') or 0} 项" in window, window
    # 旧的第二处披露不许回来：只查真正的打印语句，注释里提到它是为了说明历史。
    assert 'print(f"   📢 [降级横幅]' not in source, '缺口披露又有第二行了'
    assert "print(f\"   📉 [缺口进提示词]" not in source, '旧的一行又回来了'


def _mutated(old: str, new: str, name: str) -> types.ModuleType:
    source = MODULE.read_text(encoding='utf-8')
    assert source.count(old) == 1, f'反证锚点不存在或不唯一（测试已过期）: {old!r}'
    spec = _ilu.spec_from_loader(name, loader=None)
    module = _ilu.module_from_spec(spec)
    module.__file__ = str(MODULE)
    with contextlib.redirect_stdout(io.StringIO()):
        exec(compile(source.replace(old, new), str(MODULE), 'exec'), module.__dict__)  # noqa: S102  # nosec B102
    return module


def test_judging_by_any_matrix_line_turns_the_status_only_guard_red() -> None:
    """反证：判据退回「矩阵层有任何一行非 ok 说明就算缺口」→ 赛前场次被报成有缺口。"""
    module = _mutated(
        "'matrix_has_gap': bool(gap_rows),",
        "'matrix_has_gap': bool(matrix_body),",
        'mut_gap_any_line',
    )
    gap = _report(module.DeepSeekAnalyzer, STATUS_ONLY)
    assert '数据源有缺口' in gap['summary'], '改坏后仍不报缺口，反证无效'
    assert '数据源有缺口' not in _report(DSA, STATUS_ONLY)['summary']
