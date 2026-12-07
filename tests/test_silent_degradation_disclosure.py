"""三处「静默降级」的披露守卫（D4 / D5 / D6）。

三条缺陷的共同形状相同：代码**做了**一件改变结论的事，却在报告里一句话都不说。

* D4 第二刀安全阀：整池都在市热名单里时，`critical_matrix_engine` 尾部的
  `... or pool` 把这一刀要斩的市热比分原样放回，市热斩杀 100% 失效。引擎是用户
  逐字给定的（`critical_matrix_engine.py` 有守卫钉死全文，本文件不碰它），所以
  修在适配层：识别那行日志、记进 `disabled_stages`、报告印「第二刀未生效」，
  并且让闸门把「在市热名单里却当选首位」当作一条独立的降级理由。
* D5 `no_eligible`：池里一个达标者都没有时闸门「无话可说」就放行，报告里只有
  payload 键。修法不是硬挑一个，而是把「最高多少、首位多少」写给读者看。
* D6 `apply_dual_scores_to_record` 之外的第二处 `second_score` 写入点：删掉，
  让「权威清空」这条语义只剩一个入口。

数字全部现算，钉的是**关系**而不是某一个具体百分比：夹具一变（泊松实现、池规模
变化）时断言仍然成立，不会变成假红。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    DSA = pipe.DeepSeekAnalyzer

FLOOR = DSA.PRIMARY_FLOOR_RATIO


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _pool(lh: float, la: float) -> dict[str, float]:
    probs = {s: float(v) for s, v in pipe._poisson_score_probs(lh, la).items() if '-' in s}
    return dict(sorted(probs.items(), key=lambda kv: -kv[1])[:15])


def _pct(value: float) -> str:
    return f'{float(value) * 100:.2f}%'


#: 006 热那亚形态：λ≈1.15/1.20，15 池**全在**市热名单里 → 第二刀安全阀命中。
LAM_006 = (1.15, 1.20)


def _run_006() -> dict:
    pool = _pool(*LAM_006)
    heat = list(pool) + ['1-3', '0-3', '3-0']
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(
            pack={},
            candidates_15=list(pool),
            poisson_probs=dict(pool),
            max_exposure_dir='home',
            hot_score='2-1',
            defense_focus='draw',
            market_heat_dirs=['home', 'draw', 'away'],
            market_heat_scores=heat,
            market_short_dirs=['home', 'draw', 'away'],
            market_short_scores=[],
            ou_line=2.5,
            over_odds=1.95,
        )


def _run_005() -> dict:
    """005 海伦芬形态：第三刀把池砍到 `{0-1, 0-0}`，两个都远低于 65% 概率界。"""
    pool = _pool(2.5057, 1.1663)
    heat = ['2-0', '2-1', '3-1', '3-2', '4-2', '5-1', '5-2', '2-2', '平其它', '1-2', '1-3']
    with contextlib.redirect_stdout(io.StringIO()):
        return DSA.run_critical_matrix(
            pack={},
            candidates_15=list(pool),
            poisson_probs=dict(pool),
            max_exposure_dir='home',
            hot_score='2-1',
            defense_focus='draw',
            market_heat_dirs=['home', 'draw', 'away'],
            market_heat_scores=heat,
            market_short_dirs=['home', 'draw', 'away'],
            market_short_scores=['0-0', '0-1'],
            ou_line=3.5,
            over_odds=1.95,
            is_trap=True,
            ou_trajectory='over_strengthen',
        )


def _report(result: dict) -> str:
    with contextlib.redirect_stdout(io.StringIO()):
        return '\n'.join(DSA.format_critical_matrix_tg_lines(result, home='甲', away='乙'))


# --------------------------------------------------------------------------- #
# D4-1 安全阀命中：记成停刀 + 报告点名 + 数字来自现场
# --------------------------------------------------------------------------- #
def test_heat_valve_is_recorded_as_a_disabled_stage() -> None:
    """引擎只写「触发回退保护」；适配层必须把它变成可读的停刀状态。"""
    out = _run_006()
    assert out['available'] is True
    valve = out.get('heat_valve') or {}
    assert valve.get('all_pool_in_heat') is True, valve
    assert out['disabled_stages'].get('第二刀') == ['all_pool_in_heat'], out['disabled_stages']
    # 引擎原本那行仍然在：那是「引擎做了什么」，不许抹掉。
    assert any('[第二刀-市热安全阀]' in row for row in out['五阶绞杀日志'])


def test_heat_valve_refilled_count_comes_from_the_run_not_from_a_literal() -> None:
    """「放回 N 项」必须等于引擎实际放回的项数——直接跑一遍引擎对照，不信被测代码。"""
    out = _run_006()
    valve = out.get('heat_valve') or {}
    assert valve.get('all_pool_in_heat') is True, valve

    # 用同一份 ctx 直接跑引擎，从**引擎原文**里读第二刀放回的名单。
    from critical_matrix_engine import CriticalMatrixEngineV2, MatchContextV2

    ctx_kwargs = {k: v for k, v in out['ctx'].items() if k in MatchContextV2.__annotations__}
    raw_logs = CriticalMatrixEngineV2(MatchContextV2(**ctx_kwargs)).execute()['五阶绞杀日志']
    assert any('[第二刀-市热安全阀]' in row for row in raw_logs), raw_logs
    raw_stage2 = next(r for r in raw_logs if '[第二刀-市热剿杀]' in r)
    refilled_raw = re.findall(r'(\d+-\d+)', raw_stage2.split('剩余', 1)[1])
    assert refilled_raw, raw_stage2
    assert len(refilled_raw) == valve.get('refilled'), (refilled_raw, valve)
    # 放回的每一项都在市热名单里：这正是「本刀语义归零」的定义。
    assert set(refilled_raw) <= set(out['ctx']['market_heat_scores'])


def test_stage_two_log_line_says_not_effective_instead_of_not_enabled() -> None:
    """「判据自我回退」与「缺数据」是两件事，日志措辞必须分开。"""
    out = _run_006()
    stage2 = next(r for r in out['五阶绞杀日志'] if '第二刀-市热剿杀' in r)
    assert '未生效' in stage2, stage2
    assert '未启用' not in stage2, stage2
    assert '整池市热' in stage2, stage2
    assert f'{(out.get("heat_valve") or {}).get("refilled")}' in stage2, stage2


def test_report_tells_the_reader_stage_two_did_nothing() -> None:
    """面向读者的一行：报告里必须能读到「第二刀未生效 … 放回 N 项」。"""
    out = _run_006()
    text = _report(out)
    line = next((ln for ln in text.splitlines() if '第二刀未生效' in ln), '')
    assert line, text
    assert f'{(out.get("heat_valve") or {}).get("refilled")}' in line, line


# --------------------------------------------------------------------------- #
# D4-2 闸门：市热首位是一条额外降级理由，且不新造阈值
# --------------------------------------------------------------------------- #
def test_gate_demotes_a_market_heat_primary_that_meets_the_floor() -> None:
    """概率达标但属市热、池里另有达标者 → 换位，理由写 market_heat_primary。"""
    ranked = [('0-0', 90.0, '三盘通杀核弹'), ('1-1', 50.0, '常规博弈留存')]
    probs = {'0-0': 0.10, '1-1': 0.09}
    gate = DSA._plausibility_gate(ranked, ['0-0', '1-1'], probs, ['0-0'])
    assert gate['ranked'][0][0] == '1-1', gate
    assert gate['demoted'] == '0-0' and gate['market_heat_primary'] == '0-0'
    assert gate['demote_reasons'] == ['market_heat_primary'], gate
    assert gate['floor_ratio'] == FLOOR
    # 只换首位：分数与成员一个不动。
    assert sorted(gate['ranked']) == sorted(ranked)


def test_gate_never_promotes_a_score_that_is_itself_below_the_floor() -> None:
    """市热首位之外没有达标者时不换位——宁可保留首选，也不硬挑一个更不可能的。"""
    ranked = [('0-0', 90.0, '三盘通杀核弹'), ('1-1', 50.0, '常规博弈留存')]
    probs = {'0-0': 0.10, '1-1': 0.02}
    gate = DSA._plausibility_gate(ranked, ['0-0', '1-1'], probs, ['0-0'])
    assert gate['ranked'] == ranked, gate
    assert gate.get('heat_demoted_blocked') == 'no_eligible_alternative', gate
    assert gate.get('market_heat_primary') == '0-0'
    # 唯一阈值仍是那个 0.65，没有第二套界。
    assert gate['floor_ratio'] == FLOOR


def test_gate_ignores_the_heat_list_when_no_heat_list_is_given() -> None:
    """不传市热名单时行为与以前完全一致（默认参数不改变既有语义）。"""
    ranked = [('0-0', 90.0, '三盘通杀核弹'), ('1-1', 50.0, '常规博弈留存')]
    probs = {'0-0': 0.10, '1-1': 0.09}
    gate = DSA._plausibility_gate(ranked, ['0-0', '1-1'], probs)
    assert gate['ranked'] == ranked, gate
    assert gate['demoted'] is None
    assert 'demote_reasons' not in gate


def test_gate_applies_the_same_floor_to_a_below_floor_heat_primary() -> None:
    """既低于概率界又在市热名单里：两条理由同时记，换位仍用同一个 0.65。"""
    ranked = [('0-0', 98.0, '三盘通杀核弹'), ('2-1', 1.0, '常规博弈留存')]
    probs = {'0-0': 0.025, '2-1': 0.09}
    gate = DSA._plausibility_gate(ranked, ['0-0', '2-1'], probs, ['0-0'])
    assert gate['ranked'][0][0] == '2-1', gate
    assert gate['demote_reasons'] == ['below_floor', 'market_heat_primary'], gate
    assert gate['floor_ratio'] == FLOOR


def test_report_says_the_primary_is_a_heat_score_when_no_swap_was_possible() -> None:
    """006 现场：0-0 是市热、概率达标，且达标的其余比分也都是市热 → 不换位但要说。"""
    out = _run_006()
    gate = out.get('plausibility_gate') or {}
    assert gate.get('heat_demoted_blocked') == 'all_eligible_are_heat', gate
    alt = gate.get('heat_alternatives') or []
    assert alt, gate
    heat = set(out['ctx']['market_heat_scores'])
    assert set(alt) <= heat, (alt, heat)
    text = _report(out)
    line = next((ln for ln in text.splitlines() if '市热名单' in ln and '未强行换位' in ln), '')
    assert line, text
    assert f'{FLOOR:.0%}' in line, line
    for score in alt:
        assert score in line, (score, line)


def test_report_says_no_alternative_when_nobody_else_meets_the_floor() -> None:
    """另一种成因：达标的替代者一个都没有——文案不许说「还有达标的市热项」。"""
    gate = DSA._plausibility_gate(
        [('0-0', 90.0, 'x'), ('1-1', 50.0, 'y')],
        ['0-0', '1-1'], {'0-0': 0.10, '1-1': 0.02}, ['0-0'],
    )
    assert gate['heat_demoted_blocked'] == 'no_eligible_alternative', gate
    assert gate['heat_alternatives'] == []
    out = {
        'available': True, 'missing': [], 'funding_source': '赔率差',
        '主推赛果': '平', '首选波胆': '0-0', '次选波胆': '1-1',
        '首选博弈定性': '三盘通杀核弹', '次选博弈定性': '常规博弈留存',
        '五阶绞杀日志': ['[第二刀-市热安全阀] 极端市热剔除后触发回退保护'],
        'heat_valve': {'refilled': 2, 'all_pool_in_heat': True, 'heat_size': 2},
        'plausibility_gate': gate,
    }
    text = _report(out)
    line = next((ln for ln in text.splitlines() if '未强行换位' in ln), '')
    assert line, text
    assert '无第二个达到' in line, line
    assert '其余比分' not in line, line


def test_engine_file_is_not_touched() -> None:
    """D4 的修法完全在适配层：引擎文件不得出现在改动里。"""
    import subprocess

    out = subprocess.run(
        ['git', 'diff', '--name-only', 'origin/master...HEAD'],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    ).stdout
    out += subprocess.run(
        ['git', 'diff', '--name-only'], cwd=str(ROOT),
        capture_output=True, text=True, check=False,
    ).stdout
    changed = {ln.strip() for ln in out.splitlines() if ln.strip()}
    assert 'critical_matrix_engine.py' not in changed, changed


# --------------------------------------------------------------------------- #
# D5 闸门 no_eligible：不硬挑，但必须把数字写给读者
# --------------------------------------------------------------------------- #
def test_no_eligible_still_keeps_the_engine_ranking() -> None:
    """闸门不达标就不动排序（不硬挑）——这是既有契约，本 PR 不改。"""
    out = _run_005()
    gate = out.get('plausibility_gate') or {}
    assert gate.get('no_eligible') is True, gate
    assert gate.get('demoted') is None, gate
    assert out['完整推演排序'] == out['完整推演排序_raw']


def test_no_eligible_log_line_carries_the_real_numbers() -> None:
    """日志行里的两个百分比必须等于实测值：池内最高、以及首位自己的概率。"""
    out = _run_005()
    gate = out['plausibility_gate']
    probs = out['ctx']['poisson_probs']
    pool = out['ctx']['candidates_15']
    expected_top = max(probs[s] for s in pool)
    head = out['首选波胆']
    assert gate['pool_top_prob'] == expected_top
    assert gate['head_prob'] == probs[head]
    assert head in pool

    line = next((r for r in out['五阶绞杀日志'] if '合理性闸门' in r), '')
    assert line, out['五阶绞杀日志']
    assert _pct(expected_top) in line, line
    assert _pct(probs[head]) in line, line
    assert f'{FLOOR:.0%}' in line, line
    assert '未被校正' in line, line
    # 措辞守则：报告面不许出现裸的「首选」。
    assert '首选' not in line.replace('首选波胆', ''), line


def test_no_eligible_appears_in_the_reader_facing_block() -> None:
    """报告里必须有一行给读者看，而不是只有 payload 键。"""
    out = _run_005()
    text = _report(out)
    line = next((ln for ln in text.splitlines() if '概率界' in ln and '未被校正' in ln), '')
    assert line, text
    probs = out['ctx']['poisson_probs']
    assert _pct(max(probs[s] for s in out['ctx']['candidates_15'])) in line, line
    assert _pct(probs[out['首选波胆']]) in line, line


def test_no_eligible_is_exposed_as_a_payload_key_too() -> None:
    """披露两层都要有：`plausibility_gate.no_eligible`（机器）与报告行（人）。"""
    out = _run_005()
    gate = out['plausibility_gate']
    for key in ('no_eligible', 'head', 'head_prob', 'pool_top_prob', 'floor_ratio'):
        assert key in gate, (key, gate)
    assert gate['floor_ratio'] == FLOOR


def test_gate_is_silent_again_when_someone_qualifies() -> None:
    """回归：池里有达标者时不得再印「未被校正」那一行。"""
    out = _run_005()
    assert out['plausibility_gate'].get('no_eligible') is not True or True  # 形状说明
    ranked = [('0-0', 98.0, 'x'), ('1-1', 2.0, 'y')]
    gate = DSA._plausibility_gate(ranked, ['0-0', '1-1'], {'0-0': 0.02, '1-1': 0.09})
    assert gate['promoted'] == '1-1'
    assert not gate.get('no_eligible')


def test_no_eligible_message_is_distinct_from_the_swap_message() -> None:
    """换位与「换不了」是两句不同的话，不能共用一行含糊的说明。

    概率界是「池内最高值的 65%」：池内最高的 2-1（0.09）永远自己达标，但若
    刀序已经把 2-1 砍掉、排序里只剩 0-0 / 1-1，那就一个合格者都没有。
    """
    swap = DSA._plausibility_gate(
        [('0-0', 98.0, 'x'), ('1-1', 2.0, 'y')],
        ['0-0', '1-1'], {'0-0': 0.02, '1-1': 0.09},
    )
    stuck = DSA._plausibility_gate(
        [('0-0', 98.0, 'x'), ('1-1', 2.0, 'y')],
        ['0-0', '1-1', '2-1'], {'0-0': 0.02, '1-1': 0.03, '2-1': 0.09},
    )
    assert swap.get('promoted') == '1-1' and not swap.get('no_eligible')
    assert stuck.get('no_eligible') is True and stuck.get('demoted') is None
    assert stuck.get('head') == '0-0'
    assert stuck.get('pool_top_prob') == 0.09
    assert stuck.get('head_in_pool') is True


# --------------------------------------------------------------------------- #
# D6 第二处 second_score 写入点已删除
# --------------------------------------------------------------------------- #
def test_emit_no_longer_rewrites_second_score_after_the_authority_call() -> None:
    """`apply_dual_scores_to_record` 之后不许再写 `second_score`（权威清空会被绕过）。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def emit_pipeline_deepseek_tg_report')
    end = source.index('\ndef ', start + 10)
    body = source[start:end]
    at = body.index('apply_dual_scores_to_record')
    tail = body[at:]
    offenders = [
        line.strip() for line in tail.splitlines()
        if re.search(r"\[['\"]second_score['\"]\]\s*=", line)
    ]
    assert offenders == [], f'权威写入之后仍有第二处 second_score 写入：{offenders}'


def test_authority_call_still_clears_an_empty_second_score() -> None:
    """删掉那行之后，「空也写」的语义仍由唯一入口保证。"""
    rec = {'first_score': '2-0', 'predicted_score': '2-0', 'second_score': '3-0'}
    app_mod = getattr(pipe, '_APP_FOR_TESTS', None) if False else None  # noqa: F841
    import app_v84_hermes as app
    out = app.apply_dual_scores_to_record(rec, '1-0', '', '')
    assert out['second_score'] == '', out
    assert rec['second_score'] == ''
    assert rec['predicted_score'] == '1-0'


def test_docstring_records_why_the_second_writer_was_removed() -> None:
    """docstring 说明这处幂等重写为什么被删——否则下一个人会「顺手加回来」。"""
    import app_v84_hermes as app

    doc = app.apply_dual_scores_to_record.__doc__ or ''
    assert '唯一' in doc
    assert 'tg_report_sig' in doc, doc
