"""The sweep's stage-1 control must see a crash in `analyze_match`, and stderr.

Stage 2 is all the sweep used to drive, so `DeepSeekAnalyzer._score_wdl` missing
from the class surface crashed every live match at the final-score landing while
1000/1000 cases stayed green. Pinned here, each with its red side:

* without an API-Football quote the real `analyze_match` lands an invalid record
  (empty scores, `analysis_invalid`) and is clean — that empty score is the rule;
* with a fixture quote the same control still reaches the landing
  (`predicted_score` + `predicted_result` written) and is clean;
* with `_score_wdl` removed from the class, the quoted control still reaches
  the remaining call (direction-lock check) and goes E1 on
  `has no attribute '_score_wdl'`. The landing call that used to raise
  `分析受阻` was removed with the ban on inferring the result from the first
  score; the lock check still swallows its own AttributeError and does not
  rewrite the score;
* `analyze_match` raising, returning `None`, or returning an empty first score
  are each E1 on their own, not only when a log line happens to say so;
* `_swallowed_exception_lines` counts the give-up markers (`分析受阻` / `分析异常`
  / `不可判定` / `未形成` / `degraded`); the offline scrape's all-inputs-missing
  settlement line is exempt only when the case's own record carries all three
  inputs, and every exemption is tallied against the record;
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


def _e1(S, result):
    return [d for inv, d in S._check_stage1(result) if inv == 'E1']


def test_stage1_without_api_football_is_invalid_and_clean(S, tmp_path) -> None:
    """离线、没有外部赛事接口报价时，阶段1 必须落成无效，且不得带出比分。"""
    result = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1'))
    record = result['record']
    assert result['raised'] == ''
    assert record.get('analysis_invalid') is True
    assert not record.get('predicted_score')
    assert not record.get('second_score')
    assert result['returned'] == ''
    assert record.get('api_football_usage', {}).get('used') is not True
    assert '无效' in result['log']
    assert S._check_stage1(result) == []


def test_stage1_with_an_api_football_quote_still_lands(S, tmp_path, monkeypatch) -> None:
    """有报价时融合终裁仍要落盘首选和方向。报价是夹具，不走网络，也不含密钥。"""
    _quote_api_football(S, monkeypatch)
    result = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1-api'))
    record = result['record']
    assert result['raised'] == ''
    assert record.get('analysis_invalid') is not True
    assert record.get('api_football_usage', {}).get('used') is True
    assert record.get('predicted_score'), 'a quoted match must still land a first score'
    assert result['returned'] == record['predicted_score']
    assert record.get('predicted_result') in ('胜', '平', '负'), record.get('predicted_result')
    assert S._check_stage1(result) == []


def _quote_api_football(S, monkeypatch) -> None:
    """Same fixture quote as the landing test. Offline, stage 1 never calls `_score_wdl`."""
    monkeypatch.setattr(S.APP, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(S.APP, 'api_football_announce_liveness', lambda *_a, **_k: {
        'ok': True, 'reason_code': 'ok', 'used': 1, 'limit': 100,
    })
    monkeypatch.setattr(S.APP, 'api_football_fixture_for', lambda *_a, **_k: '900001')

    def _pack(*_a, **_k):
        scores = {'1-0': 6.5, '0-0': 8.0, '0-1': 9.5, '1-1': 7.2, '2-1': 11.0}
        return {
            'available': True,
            'scores': dict(scores),
            'markets': {
                'correct_score': dict(scores),
                'match_winner': {'home': 1.91, 'draw': 3.4, 'away': 4.2},
                'asian_handicap': -0.25,
                'asian_handicap_odds': {'home': 1.92, 'away': 1.96},
                'ou_line': 2.5,
                'ou_over': 1.9,
                'ou_under': 1.9,
                'total_goals': {'0球': 8.0, '1球': 4.2, '2球': 3.3, '3球': 3.8},
            },
            'bookmaker': 'Bet365',
            'status': '200',
            'reason': '',
        }

    monkeypatch.setattr(S.APP, 'fetch_api_football_odds', _pack)


def test_stage1_control_is_red_without_the_class_attribute(S, tmp_path, monkeypatch) -> None:
    """去掉类面 `_score_wdl` 后，有报价且有操作员锁的阶段1必须被控制组看见。

    没有接口报价时阶段1按设计落成无效，走不到方向锁校验。比分落地也不再
    调用 `_score_wdl`。现行唯一调用点在有操作员锁时才执行；缺属性的
    AttributeError 由该处自己接住，日志里留下 `has no attribute`。
    阶段1检查把这句算作代码缺陷，控制组因此仍能变红。
    """
    _quote_api_football(S, monkeypatch)
    monkeypatch.setattr(
        S.APP, 'lookup_direction_lock_payload',
        lambda *_a, **_k: {
            'direction_lock': {'locked': True, 'direction': '负', 'source': 'operator'},
        },
    )
    monkeypatch.delattr(S.PIPE.DeepSeekAnalyzer, '_score_wdl')
    result = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1'))
    details = _e1(S, result)
    assert details, details
    assert any('_score_wdl' in d and 'has no attribute' in d for d in details), details


def test_stage1_raise_is_red(S, tmp_path, monkeypatch) -> None:
    def _boom(*_a, **_k):
        raise RuntimeError('stage-1 forced failure')

    monkeypatch.setattr(S.APP, 'analyze_match', _boom)
    details = _e1(S, S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1')))
    assert 'stage1_raised:RuntimeError' in details, details
    assert any(d.startswith('stage1_first_score_empty:') for d in details), details


def test_stage1_none_return_is_red_without_any_log_line(S, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(S.APP, 'analyze_match', lambda *_a, **_k: None)
    result = S._run_stage1(_stage1_case(S), str(tmp_path / 'stage1'))
    assert result['log'] == ''
    details = _e1(S, result)
    assert 'stage1_returned_none' in details, details


def test_stage1_empty_first_score_is_red(S) -> None:
    details = _e1(S, {'log': '', 'sent': [], 'record': {}, 'returned': '', 'raised': ''})
    assert details == ["stage1_first_score_empty:returned='' record=''"]


def test_stage1_returned_score_must_be_the_stored_one(S) -> None:
    details = _e1(S, {'log': '', 'sent': [], 'returned': '2-1', 'raised': '',
                      'record': {'predicted_score': '1-0', 'predicted_result': '胜'}})
    assert details == ["stage1_return_record_mismatch:'2-1'!='1-0'"]


def test_stage1_flags_a_score_without_a_direction(S) -> None:
    details = _e1(S, {'log': '', 'sent': [], 'returned': '2-1', 'raised': '',
                      'record': {'predicted_score': '2-1', 'predicted_result': ''}})
    assert details == ["stage1_direction_missing:2-1->''"]


def test_stage1_selection_never_meets_the_pack_absent_cadence(S) -> None:
    chosen = [s for s in range(1000) if S._stage1_selected(s)]
    assert len(chosen) == 1000 // S._STAGE1_PERIOD
    assert not [s for s in chosen if s % 20 == 0]


@pytest.mark.parametrize('line', [
    "   ⚠️ 分析受阻: type object 'DeepSeekAnalyzer' has no attribute '_score_wdl'",
    '⚠️【分析异常】主队 vs 客队',
    '   ℹ️ [方向] 本场不可判定（缺三向只数）',
    '   ℹ️ [归因] 首选比分未形成',
    '   [ou] degraded to market median',
    '   ⚠️ [31全表未齐] 理论列未形成',
    '      ⚠️ [六盘口×市均清算v2] 未形成 reason=missing_inputs:ou_line',
])
def test_give_up_markers_count_as_swallowed(S, line: str) -> None:
    assert S._swallowed_exception_lines(line + '\n   ℹ️ 普通信息行\n') == [line.strip()]


OFFLINE = '      ⚠️ [六盘口×市均清算v2] 未形成 reason=missing_inputs:ou_line/asian_handicap/correct_score'


def test_the_offline_settlement_line_alone_is_not_an_exemption(S) -> None:
    assert S._swallowed_exception_lines(OFFLINE) == [OFFLINE.strip()]
    assert S._swallowed_exception_lines(OFFLINE, settlement_inputs_on_record=True) == []


def _settlement_case(S):
    case = S._build_case(20261127 + 1)
    assert S._record_has_settlement_inputs(case) and S._record_fields_present(case)
    return case


def test_offline_line_is_exempt_only_when_the_record_carries_all_three(S) -> None:
    case = _settlement_case(S)
    defects = S._check_report(case, [], OFFLINE)
    assert not [d for _inv, d in defects if d.startswith('swallowed_exception')], defects
    assert case['_offline_settlement'] == 'exempted'


@pytest.mark.parametrize('drop', ['ou_line', 'asian_handicap', 'correct_score'])
def test_offline_line_is_red_when_the_record_lacks_an_input(S, drop: str) -> None:
    case = _settlement_case(S)
    rec = case['rec']
    if drop == 'correct_score':
        for key in ('correct_score_page_avg', 'correct_score_books_avg', 'odds_correct_score'):
            rec.pop(key, None)
    else:
        rec.pop(drop, None)
        if drop == 'asian_handicap':
            rec.pop('ah_line', None)
    assert not S._record_has_settlement_inputs(case)
    defects = S._check_report(case, [], OFFLINE)
    assert ('E1', 'swallowed_exception: ' + OFFLINE.strip()) in defects, defects
    assert case['_offline_settlement'] == 'flagged'


def test_offline_settlement_tally_and_its_consistency_check(S) -> None:
    tally = S.Counter({key: 0 for key in S._OFFLINE_SETTLEMENT_KEYS})
    complete = _settlement_case(S)
    S._check_report(complete, [], OFFLINE)
    lacking = _settlement_case(S)
    lacking['rec'].pop('ou_line')
    S._check_report(lacking, [], OFFLINE)
    for case in (complete, lacking, S._build_case(20261127 + 2)):
        S._tally_offline_settlement(tally, case)
    assert dict(tally) == {'seen': 2, 'exempted': 1, 'rec_complete': 1, 'flagged': 1}
    assert S._offline_settlement_defects(tally) == []
    assert S._offline_settlement_line(tally) == (
        'OFFLINE_SETTLEMENT seen=2 exempted=1 rec_complete=1 flagged=1')
    assert S._offline_settlement_defects({'seen': 1, 'exempted': 1, 'rec_complete': 0, 'flagged': 0})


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
