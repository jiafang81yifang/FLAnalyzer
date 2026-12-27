"""接口数据判定报告：关闭的两路不再进 TG，研判、市短市热、最终判定、机器学习与复盘只按接口数据出明确赛果。"""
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

DSA = pipe.DeepSeekAnalyzer

MARKET = {
    'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
    'asian_handicap': -1.25,
    'asian_handicap_label': '-1.25',
    'asian_handicap_odds': {'home': 1.95, 'away': 1.93},
    'ou_line': 2.50,
    'ou_over': 1.74,
    'ou_under': 2.15,
    'total_goals': {'2球': 3.20, '3球': 3.80},
    'scores': {'1-0': 6.50, '2-0': 8.00, '0-0': 9.50, '1-1': 7.20, '0-1': 11.0},
    'correct_score': {'1-0': 6.50, '2-0': 8.00, '0-0': 9.50, '1-1': 7.20, '0-1': 11.0},
}


def _used_payload(**extra):
    payload = {
        'match': '布拉加 vs 维塞乌',
        'home': '布拉加',
        'away': '维塞乌',
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': dict(MARKET),
        'jc_score_odds': {score: odd + 0.4 for score, odd in MARKET['scores'].items()},
        'analysis_invalid': False,
    }
    payload.update(extra)
    return payload


def _assembled(payload):
    return '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 布拉加 vs 维塞乌 2026-12-20 21:30',
        ds_payload=payload,
        home='布拉加',
        away='维塞乌',
        deepseek_section_lines=pipe.format_data_analysis_api_tg_lines(payload, rec=payload),
    ))


def test_closed_discrimination_paths_do_not_enter_tg() -> None:
    text = _assembled(_used_payload())
    assert '核心判别逻辑｜逐场拆解' not in text
    assert '🔎【核心判别逻辑' not in text
    assert '🧩【逐场拆解】' not in text
    learning = '\n'.join(DSA.format_matrix_learning_tg_lines(_used_payload(), '1-0'))
    assert '核心判别逻辑｜逐场拆解' not in learning
    assert '逐场拆解' not in learning
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    body = source.split('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<', 1)[-1]
    assert 'format_discrimination_lines_for_info' not in body


def test_reports_give_explicit_results_from_api_football() -> None:
    payload = _used_payload()
    text = _assembled(payload)
    assert '本场已用 API-Football' in text
    assert '🧠【数据分析研判报告】' in text
    assert '【市短 / 市热 研判】' in text
    assert '🎯【最终判定】' in text
    for token in ('胜平负：', '亚盘：', '大小球：', '赛果：胜；客赢盘；大球'):
        assert token in text, token
    assert '客赢盘 盘口 -1.25，主 1.95，客 1.93' in text
    assert '大球 盘口 2.50，大 1.74，小 2.15' in text
    assert '总进球：' in text
    assert '波胆：已取到' in text
    analysis = '\n'.join(pipe.format_data_analysis_api_tg_lines(
        payload, rec=payload, model_text='接口胜平负最短赔是胜，亚盘客侧报价更低。',
    ))
    assert '赛果：胜；客赢盘；大球' in analysis
    assert '接口胜平负最短赔是胜' in analysis


def test_missing_api_markets_disclose_gaps_and_do_not_invent() -> None:
    payload = _used_payload(api_football_market={
        'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
    })
    text = '\n'.join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    assert '接口亚盘未取到' in text
    assert '接口大小球未取到' in text
    assert '主赢盘' not in text and '客赢盘' not in text
    assert '大球 盘口' not in text and '小球 盘口' not in text
    research = '\n'.join(DSA.format_hot_short_research_tg_lines(
        {}, home='布拉加', away='维塞乌', payload=payload,
    ))
    assert '接口波胆未取到' in research
    assert '接口亚盘未取到' in research
    final = '\n'.join(pipe.format_final_judgement_section(
        {'api_football_market': payload['api_football_market']},
        payload=payload,
    ))
    assert '接口亚盘未取到' in final
    assert '接口大小球未取到' in final


def test_unused_api_marks_analysis_invalid() -> None:
    payload = {
        'api_football_usage': {'used': False, 'reason_code': 'no_key', 'reason': '未配置'},
        'analysis_invalid': True,
        'analysis_invalid_reason': '未配置',
        'api_football_market': dict(MARKET),
    }
    analysis = '\n'.join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    assert '本场未用 API-Football，分析无效' in analysis
    assert '赛果：胜' not in analysis
    research = '\n'.join(DSA.format_hot_short_research_tg_lines(
        {}, home='布拉加', away='维塞乌', payload=payload,
    ))
    assert '分析无效' in research
    assert '胜；客赢盘；大球' not in research


def test_okooo_and_500_quotes_do_not_fill_missing_api_markets() -> None:
    payload = _used_payload(api_football_market={'match_winner': MARKET['match_winner']})
    payload['six_market_mobile'] = {
        'asian_handicap': -0.5,
        'ou_line': 2.75,
        'odds_1x2': {'home': 1.2, 'draw': 5.0, 'away': 9.0},
    }
    payload['odds_1x2'] = {'Home': 1.2, 'Draw': 5.0, 'Away': 9.0}
    payload['asian_handicap'] = -0.5
    payload['ou_line'] = 2.75
    text = '\n'.join(pipe.format_data_analysis_api_tg_lines(payload, rec=payload))
    assert '接口亚盘未取到' in text
    assert '接口大小球未取到' in text
    assert '-0.50' not in text and '2.75' not in text


def test_machine_learning_features_and_review_use_only_api_football() -> None:
    used = {
        'api_football_usage': {'used': True},
        'api_football_market': dict(MARKET),
    }
    fv = app.build_feature_vector(
        used,
        {'ah_avg_home_water': 1.11, 'ou_avg_over': 1.22, 'ah_avg_line': -0.5},
        {'instant_1x2': {'home': 9.9, 'draw': 9.9, 'away': 9.9}, 'ou_line': 3.5, 'asian_handicap': 1.5},
    )
    assert fv['asian_handicap_instant'] == -1.25
    assert fv['ou_line_instant'] == 2.50
    assert fv['asian_home_water_instant'] == 1.95
    assert fv['ou_over_water_instant'] == 1.74
    bare = app.build_feature_vector(
        {},
        {'ah_avg_home_water': 1.11, 'ou_avg_line': 2.5},
        {'instant_1x2': {'home': 1.9, 'draw': 3.5, 'away': 4.0}, 'ou_line': 2.5, 'asian_handicap': -0.5},
    )
    assert bare['asian_handicap_instant'] is None
    assert bare['ou_line_instant'] is None
    assert bare['market_prob_home_instant'] is None

    facts = app._review_match_facts(_used_payload(actual_score='2-1', predicted_score='1-0'))
    assert '本场已用 API-Football' in facts
    assert '赛果：胜；客赢盘；大球' in facts
    missing = app._review_match_facts({
        'match': '甲 vs 乙',
        'actual_score': '1-0',
        'predicted_score': '1-0',
        'predicted_result': '胜',
        'big_small': '大球',
        'api_football_usage': {'used': False},
    })
    assert '分析无效' in missing
    assert '方向预测: 无' in missing
    assert '大小球预测: 无' in missing
    assert '首选:' not in missing
    assert '市热全列' not in facts


def test_judgement_prompt_carries_api_football_facts(monkeypatch) -> None:
    captured = {}

    def _spy(messages=None, *args, **kwargs):
        captured['messages'] = messages
        captured['model'] = kwargs.get('model')
        return '接口数据研判：胜，客赢盘，大球。'

    monkeypatch.setattr(pipe, 'deepseek_chat_completion', _spy)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    payload = _used_payload()
    payload['api_football_market']['bookmaker'] = '接口公司'
    payload['api_football_market']['fixture_id'] = 'fx-991'
    payload['api_football_market']['ou_quotes'] = {'2.50': {'over': 1.74, 'under': 2.15}}
    payload['api_football_market']['fallback_filled'] = ['3-1']
    payload['api_football_ou'] = {
        'ou_line': 2.50, 'ou_over': 1.74, 'ou_under': 2.15, 'source': 'api_football',
    }
    payload['six_market_mobile'] = {
        'asian_handicap': -0.5,
        'api_football_boards': {
            'bookmaker': '接口公司',
            'ou_25_over': 1.74,
            'ou_35_under': 1.88,
        },
    }
    payload['slot_label'] = {'bucket': '中盘', 'source': 'api_football'}
    result = DSA.analyze_match_judgment(payload, model=app.AI_MODEL_NAME)
    assert result.get('available') is True
    blob = str(captured.get('messages'))
    assert '接口数据' in blob
    assert '客赢盘' in blob or '-1.25' in blob
    assert captured.get('model') == 'deepseek-flash'
    assert app.AI_MODEL_NAME == 'deepseek-flash'
    assert 'V4.1-Flash-1214' not in blob
    assert 'six_market_mobile' not in blob
    assert '本场判定' not in blob
    assert '接口原始盘' in blob
    assert '接口公司' in blob
    assert 'fx-991' in blob
    assert '接口大小球盘' in blob
    assert '接口盘口板' in blob
    assert '接口槽位' in blob
    assert 'fallback_filled' not in blob
    assert '3-1' not in blob
    assert '-0.5' not in blob and '-0.50' not in blob


def test_judgement_tg_carries_api_football_model_result(monkeypatch) -> None:
    def _spy(messages=None, *args, **kwargs):
        return '接口研判结论：胜，客赢盘，大球。'

    monkeypatch.setattr(pipe, 'deepseek_chat_completion', _spy)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    payload = _used_payload()
    judged = DSA.analyze_match_judgment(payload, model=app.AI_MODEL_NAME)
    assert judged.get('model') == 'deepseek-flash'
    analysis = pipe.format_data_analysis_api_tg_lines(
        payload, rec=payload, model_text=judged.get('content') or '',
    )
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 布拉加 vs 维塞乌 2026-12-20 21:30',
        ds_payload=payload,
        home='布拉加',
        away='维塞乌',
        deepseek_section_lines=analysis,
    ))
    assert '接口研判结论：胜，客赢盘，大球。' in text
    assert '赛果：胜；客赢盘；大球' in text
    assert '本场已用 API-Football' in text


def test_review_batch_facts_are_api_football_only() -> None:
    used = _used_payload(actual_score='2-1')
    unused = {
        'match': '甲 vs 乙',
        'actual_score': '1-0',
        'predicted_score': '2-1',
        'api_football_usage': {'used': False},
    }
    facts = app._review_batch_facts({'a': used, 'b': unused})
    assert '赛果：胜；客赢盘；大球' in facts
    assert '分析无效' in facts
    assert '方向锁台账' not in facts
    # 2026-12-27 起复盘必须逐项比对实际比分与预测；未用接口的场次仍不给出预测。
    assert '比对·首选比分：预测 未预测｜实际 —｜未预测' in facts
    assert '预测 2-1' not in facts
    assert '🟢' not in facts
    task = app._model_performance_task()
    assert '接口数据' in task
    assert '方向锁全场数据报告' not in task


def test_learning_report_states_api_results() -> None:
    body = '\n'.join(DSA.format_matrix_learning_tg_lines(_used_payload(), '2-1'))
    assert '本场已用 API-Football' in body
    assert '赛果：胜；客赢盘；大球' in body


_OLD_REVIEW_TOKENS = (
    '候选一命中率',
    '候选二命中率',
    '市热全列命中率',
    '方向锁台账',
    '方向锁全场数据报告',
    '大小球命中率',
    '泊松模型增量学习',
    '实际比分阵营',
    '【学习研判',
    '四块诊断',
)


def _completed_api_match(**extra):
    import datetime
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    row = _used_payload(
        status='completed',
        time=f'{today} 20:00',
        match_time=f'{today} 20:00',
        actual_score='4-0',
        predicted_score='1-0',
        second_score='2-0',
        predicted_result='胜',
        big_small='大球',
        direction_lock={'locked': True, 'direction': '胜'},
    )
    row['api_football_market'] = dict(MARKET)
    row['api_football_market']['ou_over'] = 2.20
    row['api_football_market']['ou_under'] = 1.70
    row.update(extra)
    return row


def test_review_facts_keep_fetched_api_fields_and_aux() -> None:
    info = _completed_api_match()
    info['api_football_aux'] = {
        'standings': {'home': 12},
        'injuries': [{'player': '甲'}],
    }
    info['injuries'] = [{'player': '五零零伤停'}]
    facts = app._review_match_facts(info)
    assert '赛果：胜；客赢盘；小球' in facts
    assert '大球 盘口' not in facts
    assert '1-0 6.50' in facts
    assert '积分：已取到' in facts
    assert '伤停：已取到' in facts
    assert '五零零伤停' not in facts
    assert '阵容：已取到' not in facts
    missing_ou = _completed_api_match()
    missing_ou['api_football_market'] = {
        key: value for key, value in MARKET.items()
        if key not in ('ou_line', 'ou_over', 'ou_under')
    }
    gap = app._review_match_facts(missing_ou)
    assert '接口大小球未取到' in gap
    assert '大小球：大球' not in gap and '大小球：小球' not in gap
    assert '赛果：' in gap
    assert '大球；' not in gap and '；大球' not in gap and '；小球' not in gap


def test_battle_review_and_daily_learning_drop_old_ledgers(monkeypatch) -> None:
    import datetime
    from unittest import mock

    # 复盘窗口按北京时间；机器钟是 UTC 时，16 点后本地日已经落后一天。
    now = app._review_now()
    today = now.strftime('%Y-%m-%d')
    yesterday = (now - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    review_row = _completed_api_match()
    learn_row = _completed_api_match(time=f'{yesterday} 20:00', match_time=f'{yesterday} 20:00')
    sent: list[str] = []

    def _send(text, *args, **kwargs):
        sent.append(str(text))
        return True

    with mock.patch.object(app, 'load_json', return_value={'m1': review_row}), \
         mock.patch.object(app, 'send_tg', side_effect=_send), \
         mock.patch.object(app, '_ds_flash_takeover', return_value=''):
        app.post_match_review()
    review_body = '\n'.join(sent)
    assert '今日战役复盘' in review_body
    assert '赛果：胜；客赢盘；小球' in review_body
    assert 'deepseek-flash' not in review_body
    for token in _OLD_REVIEW_TOKENS:
        assert token not in review_body, token
    assert '总进球大于等于' not in review_body
    assert today in review_body or '4-0' in review_body

    sent.clear()
    with mock.patch.object(app, 'load_json', return_value={'m1': learn_row}), \
         mock.patch.object(app, 'send_tg', side_effect=_send), \
         mock.patch.object(app, 'train_daily_poisson', return_value=(True, 'local_poisson', 1, 1)), \
         mock.patch.object(app, '_dl_fetch_yesterday_results', return_value={
             'updated': 0, 'skipped': 0, 'failed': 0, 'details': [],
         }), \
         mock.patch.object(app, 'os') as fake_os:
        fake_os.path.exists.return_value = True
        text = app.daily_result_learning_report()
    daily_body = text + '\n' + '\n'.join(sent)
    assert '只根据接口数据写出' in daily_body
    assert '赛果：胜；客赢盘；小球' in daily_body
    for token in _OLD_REVIEW_TOKENS:
        assert token not in daily_body, token


def test_learning_prompts_ask_only_for_api_results_and_gaps() -> None:
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def deepseek_flash_synthesize_learning')
    end = source.index('\ndef deepseek_flash_run_learning_report')
    prompt = source[start:end]
    assert '市热全列命中率' not in prompt or '不要写市热全列命中率' in prompt
    assert '市短命中率' not in prompt or '不要写市短命中率' in prompt
    assert '只根据底稿里各场已取到的接口数据' in prompt
    assert '缺的写缺口' in prompt
    tune = source[source.index('def deepseek_flash_auto_tune'):source.index('def deepseek_flash_hit_trend_analysis')]
    assert '不要写市热全列命中率' in tune
    assert '不要写市短命中率' in tune


def test_judgement_prompt_carries_fetched_aux_only(monkeypatch) -> None:
    captured = {}

    def _spy(messages=None, *args, **kwargs):
        captured['messages'] = messages
        return '接口数据研判：胜，客赢盘，大球。'

    monkeypatch.setattr(pipe, 'deepseek_chat_completion', _spy)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    payload = _used_payload()
    payload['api_football_aux'] = {'lineups': {'home': ['甲']}}
    payload['injuries'] = [{'player': '五零零伤停'}]
    DSA.analyze_match_judgment(payload, model=app.AI_MODEL_NAME)
    blob = str(captured.get('messages'))
    assert '接口辅助事实' in blob
    assert 'lineups' in blob
    assert '五零零伤停' not in blob
    assert '竞彩波胆' not in blob
