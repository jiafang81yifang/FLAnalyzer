"""控制台【统一收敛仲裁引擎】方框的补充对齐断言（函数本体与语义见 #69）。

`tests/test_arbitration_direction_vocabulary.py` 已钉住普通 / 高风险两种形态
的闭合与「候选 / 备选 / 说明」措辞。这里只补它没覆盖的形态：`架构解析`
分支、范式覆写行、margin 位数变化，以及「删掉一行补位 → 守卫必须红」的反证。

判据用本文件**独立实现**的显示宽度（CJK/全角/emoji 记 2 列），不拿被测
函数自己的宽度函数当标尺。
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import io
import sys
import textwrap
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')


def _w(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _assert_box_closed(lines: list[str]) -> int:
    assert lines[0].startswith('╔') and lines[0].endswith('╗'), lines[0]
    assert lines[-1].startswith('╚') and lines[-1].endswith('╝'), lines[-1]
    border = _w(lines[0])
    for line in lines:
        assert _w(line) == border, f'行宽 {_w(line)} ≠ 边框 {border}：{line!r}'
        assert line[-1] in '║╗╣╝', f'没有右边框：{line!r}'
        assert line[0] in '║╔╠╚', f'没有左边框：{line!r}'
    return border


def _result(**extra) -> dict:
    base = {
        'final_direction': '胜', 'final_ou': '小', 'lock_type': '',
        'mean_gap_ratio_audit': {}, 'manipulation_stripped': True,
        'logic_consistency': {'direction_unanimous': False, 'direction_margin': 0.13},
    }
    base.update(extra)
    return base


def _box(result: dict, **kw) -> list[str]:
    return app.format_arbitration_box(result, 8, 50.0, '3-1', '0-2', **kw)


def test_lock_speech_branch_is_closed_too() -> None:
    speech = '市短主导·负向锁定，两市错位，研判第五步定性为「一剑封喉冷门」'
    plain = _box(_result())
    lines = _box(_result(lock_type='DEAD_LOCK', lock_speech=speech,
                         mean_gap_ratio_audit={'fuse': '均差比 1.85 熔断'}))
    _assert_box_closed(lines)
    assert len(lines) == len(plain) + 1
    assert any(f'架构解析: {speech}' in ln for ln in lines)
    assert not any('架构解析' in ln for ln in plain)


def test_override_row_is_closed_too() -> None:
    lines = _box(_result(), override=('1-0', '0-0', '3-1', '0-2'))
    _assert_box_closed(lines)
    assert any('↑ 范式覆写: 原1-0/0-0 → 新3-1/0-2' in ln for ln in lines)


@pytest.mark.parametrize('margin', [0.13, 1.00, 0.0])
def test_row_width_does_not_follow_the_digits(margin: float) -> None:
    lines = _box(_result(logic_consistency={'direction_unanimous': True,
                                            'direction_margin': margin}))
    assert _assert_box_closed(lines) == _w(_box(_result())[0])


def test_removing_one_rows_padding_turns_the_guard_red() -> None:
    """反证：把 `审计日志` 那一行的补位删掉 → 守卫必须红。

    补位本体在 `_arbitration_box_lines`（`format_arbitration_box` 只负责决定
    **打印哪些行**，两条分支共用同一个渲框实现）。反证锚点因此跟着搬到那个函数：
    锚点一旦搬家还留在原处，这条守卫就永远绿——它测的是「补位真的在起作用」，
    不是「某个字符串还在某个函数里」。
    """
    source = textwrap.dedent(inspect.getsource(app._arbitration_box_lines))
    anchor = "pad = inner - 1 - display_width(text)"
    assert source.count(anchor) == 1, '反证锚点不存在或不唯一（测试已过期）'
    broken = source.replace(
        anchor, "pad = 0 if text.startswith('审计日志') else inner - 1 - display_width(text)")
    namespace = dict(vars(app))
    exec(compile(broken, app.__file__, 'exec'), namespace)  # noqa: S102  # nosec B102
    original = app._arbitration_box_lines
    try:
        app._arbitration_box_lines = namespace['_arbitration_box_lines']
        bad = app.format_arbitration_box(_result(), 8, 50.0, '3-1', '0-2')
    finally:
        app._arbitration_box_lines = original
    with pytest.raises(AssertionError, match='审计日志'):
        _assert_box_closed(bad)
    _assert_box_closed(_box(_result()))
