"""2026-12-05 实机日志「描述了一件没发生的事」五连的守卫。

四条原始缺陷 + 追加的第 5 条，性质相同：日志在陈述一个代码并没有做、
或没有做到的动作。修的是**日志与状态写法**，判定阈值、比分产出、
`critical_matrix_engine.py` 一律不动。

覆盖：
  * 1 `[进球期望校准]` 从不写 `globals()`，也不再谎称「动态校准生效」；
    样本数如实带出，并且明说「仅记录，不参与判定」。
  * 2 手机阵容失败而桌面侧还没抓时，不许下「两侧均不可用」的结论。
  * 3 `最大降幅=` 在键存在但值为空串时不许留空。
  * 4 `[DPS禁入] 汇总` 同场同内容只打一次，读数变了才允许再打。
  * 5 `[A.R.T.分类]` 池来源停用时如实说「未执行」，不再谎称「本场无可分类项」。
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def _run(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn(*args, **kwargs)
    return out, buf.getvalue()


def _history(samples):
    """构造 GoalExpectationCalibrator 认得的完成场次记录（actual_score - weighted_goals）。"""
    out = {}
    for idx, (actual, weighted) in enumerate(samples):
        out[str(idx)] = {
            'status': 'completed',
            'actual_score': actual,
            'result_source': 'api_football',
            'weighted_goals': weighted,
        }
    return out


# --------------------------------------------------------------------------- #
# 1 — 进球期望校准：不写 globals()，日志不谎称「生效」
# --------------------------------------------------------------------------- #
def test_calibration_never_writes_the_global_bias() -> None:
    """`globals()['OU_CALIBRATION_BIAS'] = …` 是死旋钮：没有任何读取点。

    它同时是跨场累积的（第二场读第一场写下的值再叠加残差）。
    """
    assert "globals()['OU_CALIBRATION_BIAS']" not in APP_SOURCE
    assert 'globals()["OU_CALIBRATION_BIAS"]' not in APP_SOURCE


def test_calibration_log_says_it_does_not_participate() -> None:
    """新日志行：算出什么、样本多少、参不参与判定，三者都要说清。"""
    assert '不参与判定' in APP_SOURCE
    # 「已生效」只允许出现在说明历史的那句注释里，不许再作为日志文案。
    printed = [ln for ln in APP_SOURCE.splitlines()
               if 'print(' in ln and '进球期望校准' in ln]
    assert printed, '进球期望校准的打印行不见了'
    joined = '\n'.join(printed)
    assert '动态校准已生效' not in joined and '动态校准生效' not in joined, joined


def test_dynamic_ou_bias_still_returns_value_and_source_and_samples() -> None:
    """`locals()` 出口不能断：`collect_report_analysis_facts` 读这两个名字。

    样本数要一起带出来（以前只回值，日志只能写「生效」，写不出样本量）。
    """
    hist = _history([('2-1', 2.0), ('1-1', 2.4), ('3-0', 2.2), ('0-0', 2.1), ('2-2', 2.3)])
    got = app.GoalExpectationCalibrator.get_dynamic_ou_bias(hist, static_bias=0.15)
    assert isinstance(got, tuple) and len(got) == 3, got
    bias, source, samples = got
    assert isinstance(bias, float)
    assert source in ('dynamic', 'static', 'static_fallback')
    assert isinstance(samples, int) and samples >= app.GoalExpectationCalibrator.MIN_SAMPLES


def test_dynamic_ou_bias_reports_sample_count_of_zero_for_empty_history() -> None:
    """样本不足时样本数如实为 0，不许编一个「7 场」。"""
    bias, source, samples = app.GoalExpectationCalibrator.get_dynamic_ou_bias({}, static_bias=0.15)
    assert bias == pytest.approx(0.15)
    assert source == 'static'
    assert samples == 0


def test_calibration_line_reports_bias_samples_and_scope() -> None:
    """真正跑一遍那段日志：形如
    `ℹ️ [进球期望校准] 历史偏差=-0.500（实际总进球−冻结预期，样本 7 场）｜仅记录，不参与判定`
    """
    hist = _history([('2-1', 2.0), ('1-1', 2.4), ('3-0', 2.2), ('0-0', 2.1), ('2-2', 2.3)])
    line, _ = _run(app._goal_expectation_calibration_line, hist, 0.15)
    assert line is not None
    assert '不参与判定' in line
    assert '生效' not in line
    assert '样本' in line and '场' in line
    assert re.search(r'样本\s*\d+\s*场', line), line


def test_calibration_line_is_silent_when_samples_are_insufficient() -> None:
    """样本不足就没有「历史偏差」可报，不要打一行空读数。"""
    line, _ = _run(app._goal_expectation_calibration_line, {}, 0.15)
    assert line is None


# --------------------------------------------------------------------------- #
# 2 — 阵容：手机侧失败 ≠ 两侧均失败
# --------------------------------------------------------------------------- #
def test_mobile_lineup_failure_does_not_claim_both_sides(monkeypatch, capsys) -> None:
    """桌面侧还没抓时，日志只能说「手机侧不可用，桌面待抓」。"""
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False, 'channel': 'mobile',
                         'block_reason': 'external_okooo_formation_fetch_failed'},
    )
    rec = {'okooo_match_id': '1341285'}
    app._attach_mobile_lineup(rec, '1341285')
    out = capsys.readouterr().out
    assert '两侧均不可用' not in out, out
    assert '桌面阵容待抓' in out, out
    assert 'external_okooo_formation_fetch_failed' in out, out


def test_lineup_unavailable_wording_survives_a_second_call_once(monkeypatch, capsys) -> None:
    """同场同阶段仍然只打一次（这是原有约束，不许为了改文案丢掉）。"""
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False, 'channel': 'mobile',
                         'block_reason': 'external_okooo_formation_fetch_failed'},
    )
    rec = {'okooo_match_id': '1341285'}
    app._attach_mobile_lineup(rec, '1341285')
    app._attach_mobile_lineup(rec, '1341285')
    out = capsys.readouterr().out
    hits = [ln for ln in out.splitlines() if '[阵容]' in ln and '手机侧不可用' in ln]
    assert len(hits) == 1, hits


def test_desktop_failure_after_mobile_failure_is_reported_as_both_sides(monkeypatch, capsys) -> None:
    """桌面侧真的失败了，才允许说「两侧」。"""
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False, 'channel': 'mobile',
                         'block_reason': 'external_okooo_formation_fetch_failed'},
    )
    rec = {'okooo_match_id': '1341285'}
    app._attach_mobile_lineup(rec, '1341285')
    capsys.readouterr()
    app._note_desktop_lineup_failure(rec, '1341285', {'reason': 'okooo_formation_parse_empty'})
    out = capsys.readouterr().out
    assert '两侧均不可用' in out, out
    assert 'okooo_formation_parse_empty' in out, out


# --------------------------------------------------------------------------- #
# 3 — 最大降幅= 后面空着
# --------------------------------------------------------------------------- #
def test_max_drop_score_empty_string_renders_as_wu() -> None:
    """`.get(key, '无')` 救不了「键存在但值是空串」。"""
    movement = {
        'available': True, 'odds_down': [], 'odds_up': [],
        'volatility_index': 0.0, 'max_drop_score': '',
    }
    line, _ = _run(app._odds_movement_console_line, movement)
    assert line is not None
    assert line.rstrip().endswith('最大降幅=无'), line


def test_odds_movement_console_line_fills_all_four_empty_reads() -> None:
    """同一行另外三个读数同样不许留下空串或 None。"""
    movement = {
        'available': True, 'odds_down': [], 'odds_up': [],
        'volatility_index': 0.0, 'max_drop_score': '',
    }
    line, _ = _run(app._odds_movement_console_line, movement)
    assert '下降0个' in line
    assert '上升0个' in line
    assert '波动指数=0.0000' in line
    assert '最大降幅=无' in line


def test_odds_movement_console_line_keeps_a_real_score() -> None:
    """有真实读数时照原样印（不是一律写「无」）。"""
    movement = {
        'available': True, 'odds_down': [('1-0', 6.0, 5.0, -1.0, -16.7)], 'odds_up': [],
        'volatility_index': 0.1234, 'max_drop_score': '1-0',
    }
    line, _ = _run(app._odds_movement_console_line, movement)
    assert '下降1个' in line
    assert '波动指数=0.1234' in line
    assert line.rstrip().endswith('最大降幅=1-0'), line


# --------------------------------------------------------------------------- #
# 4 — DPS 禁入汇总同场打两遍
# --------------------------------------------------------------------------- #
@pytest.fixture(autouse=True)
def _reset_dps_summary_cache():
    app._DPS_BAN_SUMMARY_SEEN.clear()
    yield
    app._DPS_BAN_SUMMARY_SEEN.clear()


def _dps_raw(prices):
    """构造一行「理论>1%、市场>0、偏差≠0」以外的禁入样本：理<=1%。"""
    return [{'score': f'{i}-0', 'theory_p': 0.001, 'market_p': 0.5, 'ibi': 1.0} for i in range(prices)]


def test_dps_ban_summary_is_printed_once_for_identical_numbers() -> None:
    raw = _dps_raw(11)
    _, out1 = _run(app.DynamicPoolSelector.process_and_filter, raw)
    _, out2 = _run(app.DynamicPoolSelector.process_and_filter, raw)
    assert out1.count('[DPS禁入] 汇总') == 1, out1
    assert out2.count('[DPS禁入] 汇总') == 0, out2


def test_dps_ban_summary_is_printed_again_when_the_numbers_change() -> None:
    _, first = _run(app.DynamicPoolSelector.process_and_filter, _dps_raw(11))
    _, second = _run(app.DynamicPoolSelector.process_and_filter, _dps_raw(12))
    assert '[DPS禁入] 汇总' in first
    assert '[DPS禁入] 汇总' in second, second


def test_dps_ban_summary_cache_does_not_grow_without_bound() -> None:
    """按「场次 + 行文本」判重，且缓存有界——不做一个无界增长的去重表。"""
    for n in range(1, 40):
        app.DynamicPoolSelector.process_and_filter(_dps_raw(n))
    assert len(app._DPS_BAN_SUMMARY_SEEN) <= app._DPS_BAN_SUMMARY_MAX


# --------------------------------------------------------------------------- #
# 5 — A.R.T. 分类：池来源停用 ≠ 本场无可分类项
# --------------------------------------------------------------------------- #
def test_art_classify_pool_reports_the_disabled_source(capsys) -> None:
    """空池要说「来源已停用」，不许说「本场无可分类项」。"""
    out = app._art_classify_pool([])
    assert out == []
    printed = capsys.readouterr().out
    assert '来源已停用' in printed, printed
    assert '本场无可分类项' not in printed, printed


def test_art_classify_pool_prints_a_summary_for_a_real_pool(capsys) -> None:
    """注入非空池 → 正常分类并印计数，且不打新文案。"""
    pool = [
        ('1-0', {'prob': 0.12, 'prob_pct': 12.0, 'direction': 'home'}),
        ('2-1', {'prob': 0.10, 'prob_pct': 10.0, 'direction': 'home'}),
        ('1-1', {'prob': 0.09, 'prob_pct': 9.0, 'direction': 'draw'}),
    ]
    out = app._art_classify_pool(pool)
    assert len(out) == 3
    printed = capsys.readouterr().out
    assert '[A.R.T.分类]' in printed
    assert '来源已停用' not in printed, printed
    assert '本场无可分类项' not in printed, printed


def test_art_classify_pool_says_no_items_only_when_pool_had_items(capsys) -> None:
    """池非空但分类结果为空，才允许说「本场无可分类项」。"""
    out = app._art_classify_pool([('bad-row', 'not-a-dict')])
    printed = capsys.readouterr().out
    # 非 dict 的 info 按 0 处理，仍会分类出一行 —— 所以这里应当有计数而不是「无可分类项」。
    assert out and len(out) == 1
    assert '本场无可分类项' not in printed, printed
    assert '来源已停用' not in printed, printed


def test_ranked_scores_v15_is_written_once_and_read_nowhere_else() -> None:
    """`ranked_scores_v15` 恒空：全仓只在一处被赋成 `[]`，没有别的写点。

    `inspect.getsource` 数出来的 5 处字面引用是：1 处写入 + 2 处直接遍历
    （A.R.T. 的市场概率构建与分类主循环，无 fallback）+ 2 处带 `else
    ranked_scores[:15]` 的 fallback（偏差分层、市场序防线）。
    """
    source = inspect.getsource(app.analyze_match)
    assert source.count('ranked_scores_v15 = []') == 1
    # 没有第二种写点（+= / .append / 元组解包赋值）。
    writers = [ln for ln in source.splitlines()
               if 'ranked_scores_v15' in ln and '=' in ln.split('ranked_scores_v15', 1)[1][:2]]
    assert writers == ['        ranked_scores_v15 = []'], writers
    assert 'ranked_scores_v15.append' not in source
    # 两处直接遍历（无 fallback）：都在 A.R.T. 段，且都不在 fallback 表达式里。
    direct = [ln for ln in source.splitlines()
              if 'in ranked_scores_v15' in ln and 'ranked_scores[:15]' not in ln]
    assert direct == [], direct
    # 两处 fallback 仍然保留（偏差分层 / 市场序防线）。
    assert source.count('else ranked_scores[:15]') == 2


def test_art_section_uses_the_disabled_name_not_the_fallback_one() -> None:
    """A.R.T. 段必须继续遍历那个恒空的来源，并在日志里说明它被停用。

    这条钉的是「不是本场刚好没有，而是来源停用」：如果哪天有人把它悄悄换成
    `ranked_scores[:15]`，新文案就成了假话，这里会红。
    """
    source = inspect.getsource(app._art_classify_pool)
    assert 'classify_score_logic' in source
    art_call = APP_SOURCE.index('_art_classify_pool(')
    window = APP_SOURCE[art_call: art_call + 400]
    assert 'ranked_scores_v15' in window
    assert 'ranked_scores[:15]' not in window


def test_no_items_wording_appears_exactly_once_as_a_print() -> None:
    """「本场无可分类项」只作为**一个** print 的文案存在（注释里的提及不算）。"""
    print_lines = [ln for ln in APP_SOURCE.splitlines()
                   if 'print(' in ln and '本场无可分类项' in ln]
    assert len(print_lines) == 1, print_lines


# --------------------------------------------------------------------------- #
# 6 — 高风险大比分：没有 Hard Risk Gate 终审
# --------------------------------------------------------------------------- #
def test_hard_risk_gate_is_still_called_nowhere() -> None:
    """`apply_hard_risk_gate` 只有定义、没有调用点。

    这条是文案的**证据**：日志说「待 Hard Risk Gate 终审」时那个函数从未执行。
    以后有人真把它接上，这条会红，逼他同步改文案与 `pending_hard_risk_review` 的语义。
    """
    assert APP_SOURCE.count('apply_hard_risk_gate(') == 1, (
        'apply_hard_risk_gate 出现了调用点——那段仲裁文案必须同步改')


def test_arbitration_high_risk_line_does_not_promise_a_final_review() -> None:
    assert '待 Hard Risk Gate 终审' not in APP_SOURCE
    index = APP_SOURCE.index('属高风险大比分')
    # 只检查那条 print：方框文案「候选（高风险，待终审）」是另一处、且有测试盯它。
    line_start = APP_SOURCE.rindex('print(', 0, index)
    log_stmt = APP_SOURCE[line_start: APP_SOURCE.index('\n', APP_SOURCE.index('apply_hard_risk_gate 无调用点'))]
    assert '只作候选记录' in log_stmt
    assert 'apply_hard_risk_gate 无调用点' in log_stmt
    assert '终审' not in log_stmt
    assert '待 ' not in log_stmt


def test_pending_hard_risk_flag_still_drives_the_box_wording() -> None:
    """方框文案那条路不能断：flag 仍被置真，仍把「候选」改成「候选（高风险…）」。"""
    assert "'pending_hard_risk_review'] = True" in APP_SOURCE
    lines = app.format_arbitration_box(
        {'pending_hard_risk_review': True, 'final_direction': '主胜', 'final_ou': '大球',
         'lock_type': '', 'lock_speech': '', 'logic_consistency': {}, 'mean_gap_ratio_audit': {}},
        8, 50.0, '4-1', '3-2',
    )
    text = '\n'.join(lines)
    assert '候选（高风险，待终审）' in text


# --------------------------------------------------------------------------- #
# 7 — 合成软输出：没有 KNN/MoE 消费者
# --------------------------------------------------------------------------- #
def test_synthetic_soft_output_log_has_no_knn_or_moe_claim() -> None:
    """日志不许再声称「仅供 KNN/MoE 参照」——那两个消费者都不存在。

    只查那条日志语句本身，不查注释/文档（注释里说明「已删除」是必要的）。
    """
    assert '仅供KNN/MoE参照' not in APP_SOURCE
    start = APP_SOURCE.index('ℹ️ [合成软输出]')
    stmt_start = APP_SOURCE.rindex('print(', 0, start)
    stmt = APP_SOURCE[stmt_start: APP_SOURCE.index('（仅入事实包，无下游消费者）', start) + 20]
    assert 'KNN' not in stmt and 'MoE' not in stmt, stmt
    assert '仅入事实包，无下游消费者' in stmt


def test_synthetic_soft_output_goes_into_the_fact_pack() -> None:
    """日志说结果进了事实包，事实包里就必须真的读得到 Top3。"""
    assert "anomaly_payload_out['synthetic_soft_output']" in APP_SOURCE
    soft = app.build_synthetic_soft_output(
        pool15_enriched=[
            {'score': '1-0', 'theory': 12.0},
            {'score': '2-1', 'theory': 10.0},
            {'score': '1-1', 'theory': 9.0},
        ],
        prob_dict={'1-0': 0.12, '2-1': 0.10, '1-1': 0.09},
    )
    assert soft.get('available') is True
    top3 = (soft.get('ranked_scores') or [])[:3]
    assert len(top3) == 3


def test_synthetic_soft_output_prints_only_from_the_call_site(capsys) -> None:
    """builder 自己不再打印，避免同场两遍同样的读数。"""
    app.build_synthetic_soft_output(
        pool15_enriched=[{'score': '1-0', 'theory': 12.0}],
        prob_dict={'1-0': 0.12},
    )
    printed = capsys.readouterr().out
    assert '[合成软输出' not in printed, printed


# --------------------------------------------------------------------------- #
# 8 — 市场序防线：adjusted_selection 没有消费者
# --------------------------------------------------------------------------- #
def test_market_defense_line_says_not_consumed() -> None:
    index = APP_SOURCE.index('🛡️ [市场序防线]')
    window = APP_SOURCE[max(0, index - 300): index + 700]
    assert '仅记录，主比分出口未消费' in window
    assert "anomaly_payload_out['market_defense']" in window


def test_market_defense_docstring_no_longer_promises_a_convergence() -> None:
    index = APP_SOURCE.index('class MarketDefenseInsightAnalyzer')
    window = APP_SOURCE[index: index + 1100]
    assert '没有决策消费者' in window
    # 旧承诺必须被明确否定，而不是原样留着。
    assert '从未读过它' in window or '不成立的承诺' in window


def test_adjusted_selection_is_still_written_into_the_payload() -> None:
    """别把它删了——r13 可能要接。"""
    analyzer = app.MarketDefenseInsightAnalyzer()
    result = analyzer.evaluate_trap_risk(
        handicap_val=0.0, max_kelly=0.0, market_hot_list=[], theoretical_ranks={},
        market_ranks={}, profit_loss_data={},
    )
    assert 'adjusted_selection' in result
    assert set(result['adjusted_selection']) == {'primary', 'secondary'}


# --------------------------------------------------------------------------- #
# 9 — 赔率波动：快照键集不重合是第三种情况
# --------------------------------------------------------------------------- #
def test_odds_movement_no_common_keys_has_its_own_wording() -> None:
    result = app.analyze_odds_movement(
        {'1-0': 6.0, '2-0': 8.0},
        {'3-0': 9.0, '4-0': 15.0},
    )
    assert result.get('available') is False
    assert result.get('empty_reason') == 'no_common_keys'
    line = app._odds_movement_skip_line(result)
    assert '快照键集不重合' in line
    assert 'prev 2 项 / curr 2 项' in line
    assert '下降0个' not in line


def test_odds_movement_no_snapshot_keeps_the_first_collection_wording() -> None:
    result = app.analyze_odds_movement({}, {'1-0': 6.0})
    assert result.get('empty_reason') == 'no_snapshot'
    assert '首次采集' in app._odds_movement_skip_line(result)
    assert '快照键集不重合' not in app._odds_movement_skip_line(result)


def test_odds_movement_with_common_keys_prints_readings() -> None:
    result = app.analyze_odds_movement({'1-0': 6.0}, {'1-0': 5.0})
    assert result.get('available') is True
    line = app._odds_movement_console_line(result)
    assert '下降1个' in line
    assert line.rstrip().endswith('最大降幅=1-0'), line


# --------------------------------------------------------------------------- #
# 10 — 方向组基础先验：ah_signal 分支未启用
# --------------------------------------------------------------------------- #
def test_direction_prior_branch_is_documented_as_unused() -> None:
    """只留注释，不改调用点（接上 ah_signal 会改变先验与排名）。"""
    index = APP_SOURCE.index("if _ah_dir in ('home_strengthen', 'home'):")
    window = APP_SOURCE[max(0, index - 800): index]
    assert '未启用' in window


def test_direction_prior_stays_uniform_when_no_signal_is_passed() -> None:
    prior = app.compute_full_dimension_smoothness([])['direction_prior']
    assert prior == {'home': 0.3333, 'draw': 0.3333, 'away': 0.3333}
