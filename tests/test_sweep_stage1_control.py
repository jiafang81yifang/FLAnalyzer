"""The sweep's stage-1 control must see a crash in `analyze_match`, and stderr.

Stage 2 is all the sweep used to drive, so `DeepSeekAnalyzer._score_wdl` missing
from the class surface crashed every live match at the final-score landing while
1000/1000 cases stayed green. Pinned here, each with its red side:

* the stage-1 control runs the real `analyze_match` on a case's own odds, reaches
  the landing (`predicted_score` + `predicted_result` written), and is clean;
* with `_score_wdl` removed from the class, the same control goes E1 on the
  outer handler's `分析受阻`, the traceback and the TG `【分析异常】` body, and
  writes no score;
* `_swallowed_exception_lines` counts `分析受阻` / `分析异常` lines;
* `_run_once` returns what stage 2 printed to stderr, not only stdout.
"""
from __future__ import annotations

import contextlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def S():
    scripts = str(ROOT / 'scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import sweep_100k_e2e
    return sweep_100k_e2e


def _stage1_case(S):
    seed = next(s for s in range(100) if S._stage1_selected(s))
    return S._build_case(20261127 + seed)


def test_stage1_control_reaches_the_landing_and_is_clean(S, tmp_path) -> None:
    log, sent, record = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1'))
    assert record.get('predicted_score'), 'stage-1 control never reached the final-score landing'
    assert record.get('predicted_result') in ('胜', '平', '负'), record.get('predicted_result')
    assert S._check_stage1(log, sent, record) == []


def test_stage1_control_is_red_without_the_class_attribute(S, tmp_path, monkeypatch) -> None:
    monkeypatch.delattr(S.PIPE.DeepSeekAnalyzer, '_score_wdl')
    log, sent, record = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1'))
    details = [d for inv, d in S._check_stage1(log, sent, record) if inv == 'E1']
    assert any('分析受阻' in d and '_score_wdl' in d for d in details), details
    assert any('Traceback' in d for d in details), details
    assert any(d.startswith('stage1_tg:') and '分析异常' in d for d in details), details
    assert not record.get('predicted_score')


def test_stage1_flags_a_score_without_a_direction(S) -> None:
    details = S._check_stage1('', [], {'predicted_score': '2-1', 'predicted_result': ''})
    assert details == [('E1', "stage1_direction_missing:2-1->''")]


def test_stage1_selection_never_meets_the_pack_absent_cadence(S) -> None:
    chosen = [s for s in range(1000) if S._stage1_selected(s)]
    assert len(chosen) == 1000 // S._STAGE1_PERIOD
    assert not [s for s in chosen if s % 20 == 0]


def test_outer_handler_lines_count_as_swallowed(S) -> None:
    lines = S._swallowed_exception_lines(
        "   ⚠️ 分析受阻: type object 'DeepSeekAnalyzer' has no attribute '_score_wdl'\n"
        '⚠️【分析异常】主队 vs 客队\n'
        '   ℹ️ 普通信息行\n')
    assert len(lines) == 2


def test_run_once_returns_stage2_stderr(S, tmp_path, monkeypatch) -> None:
    case = S._build_case(20261127 + 1)
    real_emit = S.APP.emit_pipeline_deepseek_tg_report

    def _emit(*args, **kwargs):
        print('Traceback (most recent call last): stderr-only marker', file=sys.stderr)
        return real_emit(*args, **kwargs)

    monkeypatch.setattr(S.APP, 'emit_pipeline_deepseek_tg_report', _emit)
    _sent, text = S._run_once(case, str(tmp_path / 'h.json'))
    assert 'stderr-only marker' in text
    assert any('stderr-only marker' in ln for ln in S._swallowed_exception_lines(text))
