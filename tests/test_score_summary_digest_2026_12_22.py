"""2026-12-22 全场汇总：大小球、概率面、门控比分、赛号。"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
ou = importlib.import_module('ou_tension')


def _goals():
    return {
        '0球': 11.00, '1球': 5.50, '2球': 3.90, '3球': 3.80,
        '4球': 5.00, '5球': 8.00, '6球': 9.50,
    }


def test_summary_ou_row_prints_api_line_not_total_goals() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'api_football_market': {
            'ou_line': 2.5,
            'ou_over': 1.85,
            'ou_under': 2.02,
            'total_goals': _goals(),
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -1.25,
            'asian_handicap_odds': {'home': 1.95, 'away': 1.93},
        },
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert card['ou'] == '大球 盘口 2.50，大 1.85，小 2.02'
    assert card['ah'] == '客赢盘 盘口 -1.25，主 1.95，客 1.93'
    assert '总进球' not in card['ou']
    assert '0球' not in card['ou']
    assert '总进球' in card['others']
    assert '亚盘' not in card['others']


def test_missing_ou_quotes_are_named_and_total_goals_do_not_fill_the_row() -> None:
    rec = {
        'predicted_score': '1-0',
        'api_football_market': {'total_goals': _goals()},
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0')
    assert card['ou'] == '接口大小球未取到'
    assert '总进球' in card['others']


def test_probability_reads_record_pack_without_analyzer_method() -> None:
    pack = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(
        [],
        lam_home=1.55,
        lam_away=1.05,
    )
    built = pipe.build_wdl_pct_from_pack(pack)
    assert built['available'] is True
    rec = {'theo_mkt_31_pack': pack, 'predicted_score': '1-0'}
    saved = app.DeepSeekAnalyzer
    app.DeepSeekAnalyzer = None
    try:
        payload = app._ensure_summary_card_sources({}, rec)
    finally:
        app.DeepSeekAnalyzer = saved
    pct = payload['score_prob_matrix']['wdl_pct']
    assert pct['胜'] == built['wdl_pct']['胜']
    assert 'analyzer_missing' not in str(payload['score_prob_matrix'])


def test_probability_names_the_real_gap_when_theory_is_absent() -> None:
    rec = {
        'predicted_score': '1-0',
        'theo_mkt_31_pack': {'rows': [{'score': '1-0', 'market': 6.0}]},
    }
    card = app._batch_result_card_from_payload(rec, {})
    assert 'analyzer_missing' not in card['prob']
    assert '理论' in card['prob'] or 'λ' in card['prob']


def test_gate_conclusion_replaces_blank_scores() -> None:
    rec = {
        'predicted_score': '1-0',
        'second_score': '2-0',
        'regime': '高波动需校准',
        'score_interval': '1-0、2-0',
        'trap_gate': {'regime': '高波动需校准', 'interval': '1-0、2-0'},
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'ou_line': 2.5, 'ou_over': 1.90, 'ou_under': 1.95,
        },
    }
    card = app._batch_result_card_from_payload(rec, {}, first_score='1-0', second_score='2-0')
    assert card['first'] == '1-0'
    assert card['second'] == '2-0'
    assert card['first'] != card['second']
    assert card.get('risk_note') == '高波动需校准'
    refused = dict(rec)
    refused['regime'] = '拒判观望'
    refused['trap_gate'] = {'regime': '拒判观望'}
    held = app._batch_result_card_from_payload(refused, {}, first_score='1-0', second_score='2-0')
    assert held['first'] == '拒判观望'
    assert held['second'] == '拒判观望'


def test_digest_header_uses_jingcai_code_even_if_analyzer_starts_empty(monkeypatch, tmp_path) -> None:
    history = {
        '2043645': {
            'match': '[竞彩-周二001] 布拉加 vs 维塞乌',
            'time': '2026-12-23 02:45',
            'status': 'pending',
            'pipeline_scrape_done': True,
            'predicted_score': '1-0',
            'second_score': '2-0',
            'api_football_usage': {'used': True},
            'api_football_market': {
                'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
                'ou_line': 2.5, 'ou_over': 1.85, 'ou_under': 2.02,
                'total_goals': _goals(),
                'asian_handicap': -1.25,
            },
        },
    }
    sent = []
    hist_path = tmp_path / 'history.json'
    hist_path.write_text('{"2043645": {}}', encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist_path))
    monkeypatch.setattr(app, 'load_json', lambda _path: history)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda _rec: True)
    monkeypatch.setattr(app, 'send_judgment_report_tg', lambda text, parse_mode=None: sent.append(text))
    monkeypatch.setattr(app, 'DeepSeekAnalyzer', None)
    assert app.emit_batch_prediction_digest() is True
    text = sent[0]
    assert '[周二001]' in text
    assert '赛号缺' not in text
    assert '盘口 2.50' in text
    assert '🔴亚盘' in text
    assert '总进球 0球' not in text.split('其他赛果')[0]
