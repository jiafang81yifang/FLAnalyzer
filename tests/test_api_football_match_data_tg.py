"""本场已经取到的 API-Football 报价必须出现在 TG 报告里。

只渲染这场记录上的原值。缺的格子是「—」，没取到的盘整段不写。
渲染两位，不改原值。正文除用量行里的产品名外不出现拉丁字母。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
guard = importlib.import_module('tests.tg_text_guard')

FAKE_KEY = 'a' * 32

MARKET = {
    'available': True,
    'fixture_id': '1593713',
    'bookmaker': 'Bet365',
    'secret': FAKE_KEY,
    'match_winner': {'Home': 1.906, 'Draw': 3.4},
    'asian_handicap': -0.25,
    'asian_handicap_label': '-0.25',
    'asian_handicap_odds': {'home': 1.88},
    'ou_line': 2.5,
    'ou_over': 1.95,
    'total_goals': {'0球': 15.0, '1球': 6.5, '7+': 17.0},
    'scores': {'1-0': 6.5, '0-0': 7.25},
}


def _used_payload(**extra):
    payload = {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': MARKET,
    }
    payload.update(extra)
    return payload


def _pipe_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if '|' in line:
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def test_used_report_lists_only_the_quotes_this_match_got() -> None:
    source = dict(MARKET)
    lines = pipe.format_api_football_match_data_tg_lines(_used_payload())
    text = '\n'.join(lines)
    assert lines[0] == '【本场已取数据】'
    assert '胜平负' in text
    assert '1.91' in text
    assert '3.40' in text
    assert '亚盘' in text
    assert '-0.25' in text
    assert '1.88' in text
    assert '大小球' in text
    assert '2.50' in text
    assert '1.95' in text
    assert '总进球' in text
    assert '15.00' in text
    assert '17.00' in text
    assert '波胆·胜' in text
    assert '波胆·平' in text
    assert '1-0' in text
    assert '6.50' in text
    assert '0-0' in text
    assert '7.25' in text
    # 没取到的盘口不编一列数；同一盘缺的一侧是「—」。
    assert '波胆·负' not in text
    assert '2-0' not in text

    def _cells(line: str) -> list[str]:
        return [part.strip() for part in line.split('|')[1:-1]]

    def _value_row(label: str) -> list[str]:
        index = lines.index(label)
        return _cells(lines[index + 2])

    assert _value_row('胜平负') == ['1.91', '3.40', '—']
    assert _value_row('亚盘') == ['-0.25', '1.88', '—']
    assert _value_row('大小球') == ['2.50', '1.95', '—']
    goal_index = lines.index('总进球')
    assert _cells(lines[goal_index + 1]) == ['0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+']
    assert _cells(lines[goal_index + 2]) == [
        '15.00', '6.50', '—', '—', '—', '—', '—', '17.00',
    ]
    # 原值不因渲染被改掉，判据仍用未舍入的数。
    assert source['match_winner']['Home'] == 1.906
    assert MARKET['match_winner']['Home'] == 1.906
    assert 'Bet365' not in text
    assert FAKE_KEY not in text
    assert 'Home' not in text
    guard.assert_no_english(text)


def test_tables_share_one_display_width_per_block() -> None:
    lines = pipe.format_api_football_match_data_tg_lines(_used_payload())
    blocks = _pipe_blocks(lines)
    assert len(blocks) >= 4
    for block in blocks:
        widths = {guard.display_width(line) for line in block}
        assert widths == {next(iter(widths))}, block
        assert len(block) >= 2
        columns = [line.count('|') for line in block]
        assert columns == [columns[0]] * len(block)


def test_a_market_that_was_not_fetched_is_omitted() -> None:
    payload = _used_payload()
    market = dict(payload['api_football_market'])
    market.pop('asian_handicap')
    market.pop('asian_handicap_label')
    market.pop('asian_handicap_odds')
    market.pop('ou_line')
    market.pop('ou_over')
    market.pop('total_goals')
    market['scores'] = {}
    payload['api_football_market'] = market
    lines = pipe.format_api_football_match_data_tg_lines(payload)
    text = '\n'.join(lines)
    assert '胜平负' in text
    assert '亚盘' not in text
    assert '大小球' not in text
    assert '总进球' not in text
    assert '波胆' not in text


def test_unused_match_does_not_pretend_the_quotes_exist() -> None:
    payload = {
        'api_football_usage': {'used': False, 'reason': '本场没有取到赔率'},
        'analysis_invalid': True,
        'analysis_invalid_reason': '未取到外部赛事接口数据：本场没有取到赔率',
        'api_football_market': MARKET,
    }
    assert pipe.format_api_football_match_data_tg_lines(payload) == []
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload=payload,
        final_judgement={
            'available': True,
            'primary_score': '2-1',
            'secondary_score': '1-0',
            'direction': '胜',
            'ou': '大',
        },
    )
    text = '\n'.join(sections)
    assert '本场未用 API-Football，分析无效' in text
    assert '【本场已取数据】' not in text
    assert '1.91' not in text
    assert 'Bet365' not in text
    assert FAKE_KEY not in text
    assert '2-1' not in text


def test_used_section_keeps_the_pick_and_lists_the_data() -> None:
    block = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '0-0'},
        2.5,
    )
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡',
        kickoff='2026-11-28 03:30',
        match_no='周五002',
        ds_payload=_used_payload(),
        final_judgement=block,
    )
    text = '\n'.join(sections)
    rows = [ln.strip('\x0c') for ln in text.splitlines() if ln.strip('\x0c').strip()]
    assert rows[0].startswith('[周五002]')
    assert rows[1] == '本场已用 API-Football'
    assert '【本场已取数据】' in text
    assert '1.91' in text
    assert '1-0' in text
    assert '本场未用 API-Football' not in text
    assert 'Bet365' not in text
    assert FAKE_KEY not in text
    data = '\n'.join(
        ln for ln in text.splitlines()
        if ln.startswith('【本场已取数据】') or ln.startswith('胜平负')
        or ln.startswith('亚盘') or ln.startswith('大小球')
        or ln.startswith('总进球') or ln.startswith('波胆') or ln.startswith('|')
    )
    guard.assert_no_english(data)


def test_record_keeps_the_asian_handicap_prices() -> None:
    body = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert body.count("'asian_handicap_odds': dict(_af_boards.get('asian_handicap_odds') or {})") == 2


def test_deleted_fact_board_stays_deleted() -> None:
    assert not hasattr(pipe.DeepSeekAnalyzer, 'format_six_market_fact_lines')
    assert not hasattr(pipe.DeepSeekAnalyzer, '_format_api_football_board_lines')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
