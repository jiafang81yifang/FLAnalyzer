"""分析分区渲染不得再因未定义的 `info` 抛 NameError。

分区「分析」在分歧点为空时走到统一研判的 Streamlit 渲染。那里曾经调用
`_ur_no_divergence_text(info)`，而这个函数的参数只有已经建好的 `report`，
`info` 从未赋值，整页被外层收成「分区「分析」渲染失败：NameError: name 'info'
is not defined」。

可比项数在建报告时已经写进分歧段的 `stats`。渲染只读这一份，不另造比赛记录，
也不用竞彩赔率去填市均。
"""
from __future__ import annotations

import ast
import importlib
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')


class _Column:
    def metric(self, *args, **kwargs) -> None:
        return None


class _Streamlit:
    def __init__(self) -> None:
        self.captions: list[str] = []

    def markdown(self, *args, **kwargs) -> None:
        return None

    def success(self, *args, **kwargs) -> None:
        return None

    def info(self, *args, **kwargs) -> None:
        return None

    def warning(self, *args, **kwargs) -> None:
        return None

    def error(self, *args, **kwargs) -> None:
        return None

    def dataframe(self, *args, **kwargs) -> None:
        return None

    def caption(self, text, *args, **kwargs) -> None:
        self.captions.append(str(text))

    def columns(self, spec):
        count = spec if isinstance(spec, int) else len(spec)
        return [_Column() for _ in range(count)]


def _aligned_record() -> dict:
    """模型胜平负与欧赔去水隐含完全一致，分歧项为空，但可比项数是 3。

    记录里另放一组不同的竞彩比分赔，渲染不得拿它去填市均或改写这句差额。
    """
    return {
        'match': '主队 vs 客队',
        'no': '周一001',
        'time': '2026-12-14 20:00',
        'predicted_score': '1-0',
        'second_score': '2-0',
        'predicted_result': '胜',
        'odds_1x2': {'Home': 2.0, 'Draw': 3.0, 'Away': 6.0},
        'derived_markets': {
            '1x2': {'home': 0.5, 'draw': 1.0 / 3.0, 'away': 1.0 / 6.0},
        },
        'jingcai_score_odds': {'1-0': 8.5, '0-1': 9.0},
    }


def test_renderer_source_does_not_load_undefined_info() -> None:
    """渲染函数里不许再出现对名字 `info` 的读取。"""
    source = inspect.getsource(app.render_unified_report_streamlit)
    tree = ast.parse(source)
    loads = [
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == 'info' and isinstance(node.ctx, ast.Load)
    ]
    assert loads == []


def test_empty_divergence_uses_report_stats_without_nameerror(monkeypatch) -> None:
    """分歧项为空时读报告里已有的 stats，不抛 NameError，也不改成竞彩口径。"""
    record = _aligned_record()
    report = app.build_unified_analysis_report(record, source='streamlit')
    divergence = app._ur_section(report, 'divergence')
    assert divergence.get('items') == []
    stats = divergence.get('stats') or {}
    assert stats.get('compared') == 3
    assert float(stats.get('max_gap_pp') or 0.0) < 0.01

    fake = _Streamlit()
    monkeypatch.setattr(app, 'st', fake)
    app.render_unified_report_streamlit(report)

    caption = next(text for text in fake.captions if '可比' in text or '无可比项' in text)
    assert caption == app._ur_no_divergence_text(stats=stats)
    assert '本场可比 3 项' in caption
    assert '最大差 0.00 个百分点' in caption
    assert '竞彩' not in caption
    assert 'NameError' not in caption


def test_missing_divergence_stats_does_not_raise_nameerror(monkeypatch) -> None:
    """报告没带 stats 时如实写无可比项，仍然不得抛 NameError。"""
    report = {
        'sections': [
            {'key': 'verdict', 'confidence': '低', 'confidence_score': 0, 'verdict': '尚未形成结论'},
            {'key': 'key_data', 'metrics': []},
            {'key': 'divergence', 'items': []},
            {'key': 'risk', 'items': []},
            {'key': 'evidence', 'items': []},
            {'key': 'lessons', 'items': []},
        ],
    }
    fake = _Streamlit()
    monkeypatch.setattr(app, 'st', fake)
    app.render_unified_report_streamlit(report)
    assert any('本场无可比项' in text for text in fake.captions)
    assert all('NameError' not in text for text in fake.captions)
