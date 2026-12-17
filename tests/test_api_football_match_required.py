"""每场分析必须用上 API-Football 的数据，报表要写明用没用。

未使用时报告写「本场未用 API-Football，分析无效」，并且不得把首选、次选、
方向、大小球当成有效结论发出。已使用时写「本场已用 API-Football」。

全部离线。密钥只用形态合法的假值，断言里不许出现真凭据。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
guard = importlib.import_module('tests.tg_text_guard')

FAKE_KEY = 'a' * 32  # noqa: S105 - 形态合法的假密钥，不是凭据


def _usage(*, enabled, live_ok=True, fixture='900001', available=True, scores=None, error=''):
    return app.assess_api_football_match_usage(
        enabled=enabled,
        live={'ok': live_ok, 'reason_code': 'ok' if live_ok else 'network'},
        fixture_id=fixture,
        pack={'available': available, 'reason': '' if available else 'no_market_for_fixture',
              'markets': {'correct_score': scores or {}}},
        scores=scores or {},
        boards={'correct_score': scores or {}},
        error=error,
    )


def test_missing_key_is_not_used() -> None:
    verdict = _usage(enabled=False)
    assert verdict['used'] is False
    assert verdict['reason'] == '未配置密钥'
    assert FAKE_KEY not in str(verdict)


def test_fetched_odds_count_as_used() -> None:
    verdict = _usage(enabled=True, scores={'1-0': 6.5})
    assert verdict['used'] is True
    assert verdict['reason'] == ''
    assert verdict['fixture_id'] == '900001'


def test_no_fixture_and_empty_odds_are_not_used() -> None:
    assert _usage(enabled=True, fixture='' )['reason'] == '本场没有匹配到赛事'
    assert _usage(enabled=True, available=False, scores={})['reason'] == '本场没有取到赔率'
    assert _usage(enabled=True, live_ok=False)['reason'] == '网络失败'
    assert _usage(enabled=True, error='RuntimeError')['reason'] == '取数异常'


def test_stamp_marks_the_record_invalid_without_writing_a_key() -> None:
    rec: dict = {}
    app.stamp_api_football_match_usage(rec, _usage(enabled=False))
    assert rec['analysis_invalid'] is True
    assert rec['analysis_invalid_reason'].startswith('未取到外部赛事接口数据')
    assert '未配置密钥' in rec['analysis_invalid_reason']
    assert FAKE_KEY not in str(rec)


def test_report_line_says_used_or_invalid() -> None:
    assert pipe.api_football_match_usage_tg_line(
        {'api_football_usage': {'used': True}}
    ) == '本场已用 API-Football'
    unused = pipe.api_football_match_usage_tg_line(
        {'api_football_usage': {'used': False, 'reason': '未配置密钥'},
         'analysis_invalid': True,
         'analysis_invalid_reason': '未取到外部赛事接口数据：未配置密钥'}
    )
    assert unused == '本场未用 API-Football，分析无效'
    assert pipe.api_football_match_usage_tg_line({}) == ''


def test_invalid_judgement_has_no_score_conclusion() -> None:
    block = pipe.invalid_analysis_judgement('未取到外部赛事接口数据：未配置密钥')
    text = '\n'.join(pipe.format_final_judgement_section(block))
    assert '本场分析无效' in text
    assert '不出首选比分' in text
    assert block['primary_score'] == ''
    assert block['secondary_score'] == ''
    assert block['direction'] == ''
    assert block['ou'] == ''
    assert block['available'] is False
    for banned in ('1-0', '2-1', '首选比分:', '主推方向: 胜', '大小球: 大'):
        assert banned not in text, text


def test_tg_section_shows_the_usage_line_and_drops_the_pick() -> None:
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload={
            'api_football_usage': {'used': False, 'reason': '本场没有取到赔率'},
            'analysis_invalid': True,
            'analysis_invalid_reason': '未取到外部赛事接口数据：本场没有取到赔率',
            'api_football_status': {'ok': True, 'reason_code': 'ok', 'used': 1, 'limit': 100},
        },
        final_judgement={
            'available': True,
            'primary_score': '2-1',
            'secondary_score': '1-0',
            'direction': '胜',
            'ou': '大',
        },
        deepseek_section_lines=['🧠【数据分析研判报告】', '  首选比分 2-1'],
    )
    text = '\n'.join(sections)
    rows = [ln.strip('\x0c') for ln in text.splitlines() if ln.strip('\x0c').strip()]
    assert rows[0].startswith('[周五002]')
    assert rows[1] == '本场未用 API-Football，分析无效'
    assert '2-1' not in text
    assert '不出首选比分' in text or '不出归属结论' in text or '不出结论' in text
    guard.assert_no_english(text, extra_names=('海登海姆', '纽伦堡'))


def test_used_line_keeps_the_judgement_pick() -> None:
    block = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '0-0'},
        2.5,
    )
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload={'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''}},
        final_judgement=block,
    )
    text = '\n'.join(sections)
    assert '本场已用 API-Football' in text
    assert '本场未用 API-Football' not in text
    assert '1-0' in text
    usage_rows = [ln.strip() for ln in text.splitlines() if '本场已用 API-Football' in ln]
    assert usage_rows == ['本场已用 API-Football']


def test_usage_reasons_stay_chinese() -> None:
    for code in (
        'missing_key', 'bad_key_shape', 'network', 'unauthorized', 'quota_exhausted',
        'quota_reserved', 'body_errors', 'http_error', 'probe_error', 'no_fixture',
        'no_odds', 'empty', 'fetch_error', 'error:RuntimeError', 'http_503',
    ):
        text = app.api_football_usage_reason_cn(code)
        assert not pipe.has_english_prose(text), text
        guard.assert_no_english(text)
