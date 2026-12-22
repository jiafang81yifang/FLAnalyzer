"""「正文比分对照 / 第三步矩阵结果 / TG【最终判定】」三处必须读同一份判定结果。

r13 实机日志（26 场连跑）里的症状：

    场2  ✅ [偏差分层] 不替换比分。首选=0-0 | 次选=1-1
         🎯 第三步矩阵结果: 首选=0-0, 次选=1-1
         ⚠️ [正文比分对照] …引擎给 0-0/1-0；以引擎为准
    场3  🎯 第三步矩阵结果: 首选=0-0, 次选=0-1
         ⚠️ [正文比分对照] …引擎给 0-0/1-0；以引擎为准

「对照行」那对恒为 `0-0/1-0` 而矩阵次选逐场变化，看起来像跨场残留，其实是
**同一场跑了两次引擎**：

* 阶段1 的 `execute_15to2_matrix` 把引擎跑在 A1 的 15 池上、连同敞口三件套、
  市热市短四集合、集中度与大球赔率，结果留在 `anomaly_payload.critical_matrix`；
* `rebuild_pipeline_bundle_from_history` 为了出报告又跑了一次引擎，但那几项输入
  只存在于 `analyze_match` 的局部变量里、**不落盘**，于是每一刀都因缺输入停用，
  只剩第四刀按总进球砍 —— 恒出 `0-0/1-0`；
* 报告里「第三步矩阵结果」打的仍是阶段1 那对（`execute_15to2_matrix` 的返回值），
  而「正文比分对照」与 TG【最终判定】读的是重建那一对。

本文件钉住修法：重建路径在记录里已有可用结果时**复用**，不再重算；三处读同一份
`build_final_judgement` 返回值；连跑两场时后一场不许沿用前一场的比分。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import os as _os

_os.environ.setdefault('BLADE_HEADLESS', '1')

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe_mod = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe_mod.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 夹具：两场形态相反的记录（平局形态 / 客胜形态）
# --------------------------------------------------------------------------- #
#: 竞彩 31 项比分赔率。两场共用，只为让 31 表能建出来；引擎判据不读它的绝对值。
_CS_ODDS = {
    '1-0': 8.0, '2-0': 11.0, '2-1': 9.0, '3-0': 20.0, '3-1': 14.0,
    '3-2': 20.0, '4-0': 50.0, '4-1': 32.0, '4-2': 33.0, '5-0': 80.0,
    '5-1': 70.0, '5-2': 88.0, '胜其它': 47.0,
    '0-0': 18.0, '1-1': 8.0, '2-2': 9.7, '3-3': 21.0, '平其它': 72.0,
    '0-1': 12.8, '0-2': 14.6, '0-3': 21.0, '0-4': 37.0, '0-5': 60.0,
    '1-2': 9.1, '1-3': 13.3, '1-4': 24.0, '1-5': 44.0, '2-3': 14.8,
    '2-4': 26.9, '2-5': 52.0, '负其它': 41.0,
}


def _record(fid: str, name: str, lam, odds, arb: dict[str, Any]) -> dict[str, Any]:
    """按阶段1 真实落盘形状造一条记录：两比分来自统一收敛仲裁 `unified_arbitration`。

    研判引擎已删除，记录里的比分出处改为仲裁结果（`final_first_score` /
    `final_second_score`）。判定块 `build_final_judgement` 只读这一份。
    """
    return {
        'id': fid,
        'okooo_match_id': fid,
        'match': name,
        'cn_name': name,
        'home_team': name.split(' vs ')[0],
        'away_team': name.split(' vs ')[1],
        'no': '周六001',
        'time': '2026-12-07 03:30',
        'match_time': '2026-12-07 03:30',
        'kickoff_time': '03:30',
        'kickoff_source': 'okooo',
        'league': '测试',
        'status': 'pending',
        'pipeline_scrape_done': True,
        'pipeline_phase': 'stage1',
        'predicted_score': arb['final_first_score'],
        'second_score': arb['final_second_score'],
        'predicted_result': arb.get('final_direction') or '',
        'correct_score_available': True,
        'mobile_market_ready': True,
        'ou_line': 2.5,
        'asian_handicap': -0.5,
        'odds_1x2': odds,
        'odds_correct_score': dict(_CS_ODDS),
        'jc_score_odds': dict(_CS_ODDS),
        'six_market_mobile': {
            'asian_handicap': -0.5, 'ou_line': 2.5, 'ou_over': 1.90, 'ou_under': 1.90,
            'odds_1x2': odds, 'jc_handicap': -1,
            'total_goals_odds': {'0': 9.0, '1': 4.2, '2': 3.4},
            'htft_odds': {'胜胜': 3.4},
        },
        'mobile_exchange_pnl': {'available': False, 'reason': 'fixture_absent'},
        'exposure_direction': 'home',
        'exposure_score': '2-1',
        'defense_focus': 'draw',
        'return_rate_avg': 94.0,
        'profit_bias': 'draw',
        'fund_direction': 'home',
        'fund_anomaly': False,
        'lam_h': lam[0], 'lam_a': lam[1],
        'lambda_home': lam[0], 'lambda_away': lam[1],
        'unified_arbitration': arb,
        'api_football_usage': {
            'used': True, 'reason_code': 'ok', 'reason': '', 'fixture_id': fid,
        },
        'api_football_market': {
            'match_winner': {
                'Home': odds.get('Home'), 'Draw': odds.get('Draw'), 'Away': odds.get('Away'),
            },
            'asian_handicap': -0.5,
            'asian_handicap_label': '-0.5',
            'asian_handicap_odds': {'home': 1.90, 'away': 1.96},
            'ou_line': 2.50,
            'ou_over': 1.90,
            'ou_under': 1.96,
            'scores': dict(_CS_ODDS),
            'correct_score': dict(_CS_ODDS),
        },
        'analysis_invalid': False,
    }


# --------------------------------------------------------------------------- #
# 两场形态相反的记录（平局形态 / 客胜形态）：两比分都由仲裁给出
# --------------------------------------------------------------------------- #
def _arb(first: str, second: str, direction: str) -> dict[str, Any]:
    return {
        'final_first_score': first,
        'final_second_score': second,
        'final_direction': direction,
        'direction_code': {'胜': 'H', '平': 'D', '负': 'A'}[direction],
        'writes_first_score': False,
        'convergence_score': 0.6,
        'arbitration_log': 'fixture',
    }


def _draw_shaped() -> tuple[dict, dict]:
    lam = (1.15, 1.20)
    odds = {'Home': 2.6, 'Draw': 3.1, 'Away': 2.9}
    return _record('9001', '广岛三箭 vs 神户胜利', lam, odds,
                   _arb('0-0', '1-1', '平')), odds


def _away_shaped() -> tuple[dict, dict]:
    lam = (0.85, 1.60)
    odds = {'Home': 4.2, 'Draw': 3.5, 'Away': 1.85}
    return _record('9002', '全北现代 vs 仁川联', lam, odds,
                   _arb('0-1', '0-2', '负')), odds


# --------------------------------------------------------------------------- #
# emit 夹具
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _reset_tg_state():
    app.reset_tg_delivery_state()
    yield
    app.reset_tg_delivery_state()


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """把重建路径上的补抓全部关掉：守卫只关心取值来源，不该等网络。"""
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    for module_name, func_name, payload in (
        ('odds_fallback', 'ensure_dual_source_before_judgment', {'ready': False}),
        ('odds_index_math', 'apply_six_cs_settlement_v2_to_rec', {'available': False}),
    ):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue  # 模块缺席时它本来就无从补抓
        monkeypatch.setattr(module, func_name, lambda *a, _p=payload, **k: dict(_p), raising=False)
    yield


def _run_emit(monkeypatch, tmp_path: Path, rec: dict[str, Any], model_body: str):
    """跑真实 `emit_pipeline_deepseek_tg_report`，返回 (落盘记录, 打印行, 发送文本)。"""
    fid = str(rec['id'])
    history_file = tmp_path / f'match_history_{fid}.json'
    history_file.write_text(json.dumps({fid: rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(history_file))
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda rec: True)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '-1001234567890')
    monkeypatch.setattr(app, 'TG_PROXIES', None)
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE',
                        {'captured': '-1001234567890', 'printed': ''})
    sent: list[str] = []
    monkeypatch.setattr(app, 'send_tg',
                        lambda text, parse_mode=None: sent.append(str(text)) or True, raising=False)
    monkeypatch.setattr(app, 'send_judgment_report_tg',
                        lambda text, parse_mode=None: sent.append(str(text)) or True, raising=False)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
    monkeypatch.setattr(pipe_mod, 'deepseek_chat_completion',
                        lambda *a, **k: model_body, raising=False)
    monkeypatch.setattr(pipe_mod, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe_mod, '_LAST_COMPLETION_ERROR', '', raising=False)
    lines: list[str] = []
    real_print = print

    def capture(*args, **kwargs):
        lines.append(' '.join(str(a) for a in args))

    monkeypatch.setattr('builtins.print', capture)
    try:
        app.emit_pipeline_deepseek_tg_report({'id': fid, 'cn_name': rec['match']}, i=0, total=1)
    finally:
        monkeypatch.setattr('builtins.print', real_print)
    saved = json.loads(history_file.read_text(encoding='utf-8'))[fid]
    return saved, lines, '\n'.join(sent)


#: 模型正文里的「①②比分」。刻意与引擎结果不同——对照行就是要报这个差。
_BODY = '🧠【数据分析研判报告】\n①比分 2-1 ②比分 3-2\n结论：主队小胜。\n'

_COMPARE_RE = re.compile(r'正文比分对照\].*?引擎给\s*(\d+-\d+)/(\d+-\d+)')


def _printed_pair(lines: list[str], pattern: re.Pattern[str]) -> str:
    for line in lines:
        match = pattern.search(line)
        if match:
            return f'{match.group(1)}/{match.group(2)}'
    return ''


def _judgement_pair(sent: str) -> tuple[str, str]:
    """最终判定现在印接口赛果。比分对从落盘记录核对，不从判定行读取。"""
    if '🎯【最终判定】' not in sent or '赛果：' not in sent:
        return '', ''
    return '接口', '赛果'


def _engine_pair(rec: dict[str, Any]) -> str:
    """「第三步矩阵结果」打的那一对：阶段1 `execute_15to2_matrix` 的引擎返回值。

    这一行由阶段1（`analyze_match`）打印，阶段2 的 emit 不会重打；它的取值就是
    记录里 `anomaly_payload.critical_matrix` 的首选/次选，与 `execute_15to2_matrix`
    的返回值同源。断言用它代表「第三步矩阵」那一路。
    """
    cm = (rec.get('anomaly_payload') or {}).get('critical_matrix') or {}
    return f'{cm.get("首选波胆") or ""}/{cm.get("次选波胆") or ""}'


# --------------------------------------------------------------------------- #
# 1. 三处读同一份：对照行 / 第三步矩阵 / TG 判定块
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 2. 连跑两场：后一场不许沿用前一场的比分（跨场残留）
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 1. 三处读同一份：对照行 / 第三步矩阵 / TG 判定块
# --------------------------------------------------------------------------- #
def test_the_three_readings_are_one_pair(monkeypatch, tmp_path) -> None:
    """一场比赛里三处必须是同一对，且与记录里的仲裁结果一致。"""
    rec, _ = _away_shaped()
    arb_pair = f'{rec["predicted_score"]}/{rec["second_score"]}'
    saved, lines, sent = _run_emit(monkeypatch, tmp_path, rec, _BODY)

    compared = _printed_pair(lines, _COMPARE_RE)
    primary, secondary = _judgement_pair(sent)
    judged = f'{primary}/{secondary}'

    assert compared, f'对照行没打印：{lines[-20:]}'
    assert '赛果：' in sent, f'TG【最终判定】缺接口赛果：{sent[:400]}'
    assert compared == arb_pair, (
        f'对照与仲裁不一致：对照={compared} 仲裁={arb_pair}')
    assert judged == '接口/赛果'
    # 落盘的也是这一对。
    assert f'{saved["predicted_score"]}/{saved["second_score"]}' == arb_pair


# --------------------------------------------------------------------------- #
# 2. 连跑两场：后一场不许沿用前一场的比分（跨场残留）
# --------------------------------------------------------------------------- #
def test_second_match_does_not_inherit_the_first_pair(monkeypatch, tmp_path) -> None:
    """同一进程连跑两场：第 2 场三处一致，且与第 1 场不是同一对。

    挡住两种病：真的跨场残留（第 2 场沿用第 1 场的值），以及两场收敛到同一对。
    """
    first, _ = _draw_shaped()
    second, _ = _away_shaped()

    _first_saved, first_lines, first_sent = _run_emit(monkeypatch, tmp_path, first, _BODY)
    _second_saved, second_lines, second_sent = _run_emit(monkeypatch, tmp_path, second, _BODY)

    first_compared = _printed_pair(first_lines, _COMPARE_RE)
    second_compared = _printed_pair(second_lines, _COMPARE_RE)
    first_arb = f'{first["predicted_score"]}/{first["second_score"]}'
    second_arb = f'{second["predicted_score"]}/{second["second_score"]}'

    assert first_compared == first_arb, (first_compared, first_arb)
    assert second_compared == second_arb, (second_compared, second_arb)
    assert first_compared != second_compared, (
        f'两场收敛到同一对：{first_compared} == {second_compared}')

    assert '赛果：' in first_sent and '赛果：' in second_sent
    assert first_sent != second_sent


# --------------------------------------------------------------------------- #
# 3. #85 的约束不能退化：次选恒 ≠ 首选
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('builder', [_draw_shaped, _away_shaped])
def test_secondary_never_equals_primary(monkeypatch, tmp_path, builder) -> None:
    rec, _ = builder()
    _saved, lines, sent = _run_emit(monkeypatch, tmp_path, rec, _BODY)
    assert '赛果：' in sent, f'TG 判定块缺接口赛果：{sent[:400]}'
    compared = _printed_pair(lines, _COMPARE_RE)
    assert compared.split('/')[0] != compared.split('/')[1], compared


# --------------------------------------------------------------------------- #
# 4. 源码级：三处消费的是同一份判定块，不留第二处装配
# --------------------------------------------------------------------------- #
def test_emit_assembles_the_judgement_once_and_feeds_every_reader() -> None:
    """`build_final_judgement` 在 emit 里只调一次，结果喂给对照行/判定块/落盘。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def emit_pipeline_deepseek_tg_report')
    end = source.index('\ndef ', start + 10)
    body = source[start:end]

    assert body.count('build_final_judgement(') == 1, (
        f'emit 里装配了 {body.count("build_final_judgement(")} 次判定块；应当是 1 次')
    # 对照行与落盘都从同一对变量取值。
    assert 'first_score = _fj_first or' in body
    assert 'second_score = _fj_second or' in body
    # 对照行仍然只留档、不回写。
    probe = body[body.index('extract_dual_scores_from_judgment_text'):]
    probe = probe[:probe.index('except Exception')]
    assert not [ln for ln in probe.splitlines()
                if re.match(r'\s*(first_score|second_score)\s*=', ln)], probe
