"""统一收敛仲裁的方向词表与方框文案。

缺陷一（用户实机日志 2026-12-05，45 场）：`UnifiedConvergenceArbitrator.arbitrate`
的 `final_direction` 是中文 `胜/平/负`，方向锁分支却把它改写成英文 `home/...`，
下游动态交叉验证只认英文，于是没有方向锁的每一场都静默回落到 `pred_dir_str`
（`[竞彩-周六006] 桑坦德竞技 vs 拉科`：方框 `方向: 胜`，交叉验证 `平局 (来源=主链路pred_dir_str)`）。
修法：`final_direction` 保持中文；新增 `direction_code`（`home/draw/away`）由唯一
映射表转换；下游先读 `direction_code`，两路都认不出时必须打 ⚠️，不许静默回退。

缺陷二：方框写着 `首选: 3-1 | 次选: 0-2`，可仲裁结果 `writes_first_score=False`，
终裁在后面的 `第三步矩阵结果: 首选=…`。方框改成 `候选/备选` 并写明不写终裁。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')

SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
WARN = '⚠️ [宏观方向] 仲裁方向词表无法识别'


def _arbitrate(direction: str, payload: dict | None = None) -> dict:
    collector = app.OneMatchOnePlanCollector(match_name='桑坦德竞技 vs 拉科', fixture_id='T006')
    if payload:
        collector.direction_lock_payload = payload
    first, second = {'home': ('2-1', '1-0'), 'draw': ('1-1', '0-0'), 'away': ('0-1', '1-2')}[direction]
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        collector.register(app.ModuleVerdict(
            '名单过滤模块', direction=direction, first_score=first,
            second_score=second, confidence=0.8,
        ))
        winner = {
            'home': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'draw': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
            'away': {'Home': 3.80, 'Draw': 3.40, 'Away': 1.85},
        }[direction]
        ctx = {
            'api_football_market': {
                'match_winner': winner,
                'total_goals': {'2球': 3.20},
                'asian_handicap': -0.25,
            },
        }
        if payload:
            ctx['direction_lock_payload'] = payload
        return app.UnifiedConvergenceArbitrator.arbitrate(collector, ctx)


def _macro(arb) -> tuple[str, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        label = app.arbitration_macro_direction(arb)
    return label, out.getvalue()


def _dscv_block() -> str:
    start = SOURCE.index("_dscv_dir_map = {'胜': '主胜', '平': '平局', '负': '客胜'}")
    end = SOURCE.index('🧭 [动态交叉验证·宏观方向]', start)
    return SOURCE[start:end]


# ── 缺陷一：没有方向锁 ──────────────────────────────────────────────────────

def test_no_lock_result_keeps_chinese_final_direction_and_adds_direction_code() -> None:
    result = _arbitrate('home')
    assert result['final_direction'] == '胜'
    assert result['direction_code'] == 'home'


@pytest.mark.parametrize(('direction', 'cn', 'label'), [
    ('home', '胜', '主胜'), ('draw', '平', '平局'), ('away', '负', '客胜'),
])
def test_dscv_takes_the_arbitration_direction_instead_of_falling_back(
        direction: str, cn: str, label: str) -> None:
    result = _arbitrate(direction)
    assert result['final_direction'] == cn
    got, printed = _macro(result)
    assert got == label
    assert WARN not in printed


def test_dscv_call_site_reads_through_the_single_resolver() -> None:
    block = _dscv_block()
    assert 'arbitration_macro_direction(_dscv_arb)' in block
    assert "_dscv_arb.get('final_direction'" not in block
    assert '_dscv_eng_dir_map' not in block


def test_fallback_result_carries_an_empty_direction_code() -> None:
    fallback = app.UnifiedConvergenceArbitrator._fallback_result('无模块判决输入')
    assert fallback['direction_code'] == ''


# ── 缺陷一：有方向锁 ────────────────────────────────────────────────────────

def test_lock_branch_writes_chinese_final_direction_and_english_code() -> None:
    payload = {'direction_lock': {'locked': True, 'direction': '负', 'scores': ['0-1', '1-2']}}
    lock = app.DeepSeekAnalyzer.matrix_direction_lock(payload)
    assert lock['direction'] == '负'
    result = _arbitrate('home', payload)
    # 锁说「负」，API 胜平负最短赔是主胜。方向只读 API，锁不回写。
    assert result['final_direction'] == '胜'
    assert result['direction_code'] == 'home'
    assert _macro(result) == ('主胜', '')
    box = '\n'.join(app.format_arbitration_box(result, 1, 50.0, '0-1', '1-2'))
    assert '方向: 胜' in box and 'home' not in box


def test_lock_branch_no_longer_overwrites_final_direction_with_english() -> None:
    """锁分支不得把英文方向直接写进 `final_direction`，必须走 `apply_arbitration_direction`。

    2026-12-10：方向来源由「台账锁」改成「operator 人工锁」（
    `operator_locked_direction`）。这条守卫的**意图**不变——仍然只许经
    `apply_arbitration_direction` 这一个入口改写，仍然不许直接赋英文值——
    但形参从 `_arb_lock.get('direction')` 换成了 `_arb_dir`，因为台账锁
    已经不允许参与方向。
    """
    assert "_arbitration_result['final_direction'] = _arb_dir" not in SOURCE
    assert 'apply_arbitration_direction(_arbitration_result, _arb_dir)' not in SOURCE
    assert "apply_arbitration_direction(_arbitration_result, _arb_lock.get(" not in SOURCE
    assert '方向锁不回写胜平负' in SOURCE


def test_non_operator_lock_does_not_move_the_arbitration_direction() -> None:
    """台账锁（非 operator 来源）不得改写仲裁方向：`_arb_dir` 恒为空。"""
    for source in (None, 'seeded', 'payload'):
        inner = {'locked': True, 'direction': '负', 'scores': ['0-1', '1-2']}
        if source is not None:
            inner['source'] = source
        assert app.operator_locked_direction({'direction_lock': inner})[0] == '', source

    operator = {'direction_lock': {'locked': True, 'direction': '负',
                                   'scores': ['0-1', '1-2'], 'source': 'operator'}}
    assert app.operator_locked_direction(operator)[0] == '负'


def test_apply_ignores_an_unknown_lock_direction() -> None:
    result = {'final_direction': '胜', 'direction_code': 'home'}
    assert app.apply_arbitration_direction(result, '') is False
    assert result == {'final_direction': '胜', 'direction_code': 'home'}


def test_anti_consensus_detector_reads_the_english_code() -> None:
    assert "_voted_dir = _arbitration_result.get('direction_code', '')" in SOURCE


# ── 缺陷一：词表认不出必须出声 ──────────────────────────────────────────────

@pytest.mark.parametrize(('arb', 'label'), [
    ({'direction_code': 'away', 'final_direction': '负'}, '客胜'),
    ({'final_direction': '平'}, '平局'),
    ({'final_direction': 'home'}, '主胜'),
    ({'final_direction': ' Draw '}, '平局'),
])
def test_legacy_shapes_still_resolve(arb: dict, label: str) -> None:
    assert _macro(arb) == (label, '')


@pytest.mark.parametrize('arb', [
    {'final_direction': '主队不败'},
    {'final_direction': ''},
    {'final_direction': '胜胜', 'direction_code': 'homer'},
    {},
])
def test_unrecognised_vocabulary_is_announced_not_silently_skipped(arb: dict) -> None:
    label, printed = _macro(arb)
    assert label == ''
    assert WARN in printed
    raw = str(arb.get('final_direction') or '')
    if raw:
        assert raw in printed


def test_no_arbitration_result_is_not_a_vocabulary_problem() -> None:
    assert _macro(None) == ('', '')


# ── 缺陷二：方框是候选，不是终裁 ────────────────────────────────────────────

def _w(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _box_result(**extra) -> dict:
    base = {
        'final_direction': '胜', 'direction_code': 'home', 'final_ou': '小',
        'lock_type': '', 'mean_gap_ratio_audit': {}, 'manipulation_stripped': True,
        'logic_consistency': {'direction_unanimous': False, 'direction_margin': 0.13},
        'writes_first_score': False,
    }
    base.update(extra)
    return base


def _assert_closed(lines: list[str]) -> None:
    border = _w(lines[0])
    for line in lines:
        assert _w(line) == border, f'行宽 {_w(line)} ≠ 边框 {border}：{line!r}'
        assert line[0] in '║╔╠╚' and line[-1] in '║╗╣╝', line


def test_box_says_candidate_not_first_choice() -> None:
    lines = app.format_arbitration_box(_box_result(), 8, 50.0, '3-1', '0-2')
    text = '\n'.join(lines)
    assert '候选: 3-1 | 备选: 0-2' in text
    assert '首选:' not in text and '次选:' not in text
    assert '说明: 本框为候选，终裁以第三步矩阵结果为准' in text
    _assert_closed(lines)


def test_high_risk_box_says_pending_review() -> None:
    lines = app.format_arbitration_box(
        _box_result(pending_hard_risk_review=True), 8, 50.0, '4-1', '3-2')
    text = '\n'.join(lines)
    assert '候选（高风险，待终审）: 4-1 | 备选: 3-2' in text
    assert '首选:' not in text and '次选:' not in text
    assert '说明: 本框为候选，终裁以第三步矩阵结果为准' in text
    _assert_closed(lines)


def test_box_print_site_uses_the_pure_function_and_final_verdict_wording_survives() -> None:
    assert 'for _box_line in format_arbitration_box(' in SOURCE
    assert not re.search(r"║ 首选: \{_arb_first\}", SOURCE)
    assert '🎯 第三步矩阵结果: 首选={first_score}, 次选={second_score}' in SOURCE
