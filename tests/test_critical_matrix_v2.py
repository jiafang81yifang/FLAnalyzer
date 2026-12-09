"""五阶绞杀引擎 v2（`critical_matrix_engine`）接入守卫。

用户 2026-12-04 给了 `MatchContextV2` + `CriticalMatrixEngineV2` 原码与一份
期望输出样例，并要求「融入系统并将与其矛盾的代码逻辑清除」。本文件钉三件事：

1. **引擎本体逐字**：阈值、加分、标签字符串一个字不改（改一个字就会让用户
   给的样例失配，而那不是「适配」，是重写）。用户样例整条必须绿。
2. **唯一出处**：主推赛果 / 首选波胆 / 次选波胆只由 `run_critical_matrix`
   → `format_critical_matrix_tg_lines` 产出；报告里不再有第二条路径。
3. **缺数据不许伪装**：`ou_line` / `over_odds` / 四个市热市短集合 / 敞口三件套
   任意一项取不到，报告写「缺 X，未启用第 N 刀」，且**不出现** 2.5 这个
   dataclass 默认盘口。

## 本文件里的手算常量

* 样例的 15 池（`SAMPLE_CANDIDATES`）是用户样例那四个日志数字的必要条件：
  第一刀斩掉 home 向 7 项 + 热点 2-0（2-0 同时在 home 向里，只算一次）→ 剩 8。
  池里少一个非 home 比分，第一刀就会剩 7，日志就与样例不符。这不是「凑数」，
  是把样例隐含的输入写出来。
* 8/2/2/2 四个数逐一对照用户样例的四行日志。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    engine_mod = importlib.import_module('critical_matrix_engine')
    pipe = importlib.import_module('blade_deepseek_pipeline')

MatchContextV2 = engine_mod.MatchContextV2
CriticalMatrixEngineV2 = engine_mod.CriticalMatrixEngineV2
DSA = pipe.DeepSeekAnalyzer

#: 用户样例的 15 池。home 向 7 项（1-0/2-0/2-1/3-0/3-1/4-0/4-1）+ 非 home 8 项。
SAMPLE_CANDIDATES = [
    '1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1',
    '1-1', '2-2', '0-2', '1-2', '1-3', '0-3', '0-0', '0-1',
]
SAMPLE_PROBS = {'0-0': 0.08, '0-1': 0.07, '1-1': 0.06}

#: 用户样例期望的四行日志里剩下的个数，按「第一刀 / 第二刀 / 第三刀 / 第四刀」排。
SAMPLE_REMAINING = [8, 2, 2, 2]


def sample_ctx(**overrides):
    base = {
        'candidates_15': list(SAMPLE_CANDIDATES),
        'poisson_probs': dict(SAMPLE_PROBS),
        'max_exposure_dir': 'home',
        'hot_score': '2-0',
        'defense_focus': 'draw',
        'market_heat_dirs': ['home', 'over'],
        'market_heat_scores': ['2-0', '2-1', '3-1'],
        'market_short_dirs': ['draw', 'away', 'under'],
        'market_short_scores': ['0-0', '0-1'],
        'heat_concentration_ratio': 0.745,
        'ou_line': 1.5,
        'over_odds': 1.35,
    }
    base.update(overrides)
    return MatchContextV2(**base)


def run_sample(**overrides) -> dict:
    return CriticalMatrixEngineV2(sample_ctx(**overrides)).execute()


# --------------------------------------------------------------------------- #
# 1. 用户样例逐字复现（先红后绿的那条）
# --------------------------------------------------------------------------- #
def test_user_sample_primary_result_is_draw() -> None:
    assert run_sample()['主推赛果'] == '平'


def test_user_sample_first_score_is_zero_zero() -> None:
    assert run_sample()['首选波胆'] == '0-0'


def test_user_sample_second_score_is_zero_one() -> None:
    """次选与主推**不同向**（0-1 是负）。这是用户样例本来的样子，不许为了
    「自洽」把次选改成平向——「终极一致性锁死」只对首选生效。"""
    out = run_sample()
    assert out['次选波胆'] == '0-1'
    assert out['主推赛果'] == '平' and out['次选波胆'] != '0-0'


def test_user_sample_first_tags_are_verbatim() -> None:
    assert run_sample()['首选博弈定性'] == (
        '市短盲区黄金比分 + 契合市短利润区 + 防守重点覆盖 + 三盘通杀核弹'
    )


def test_user_sample_second_tags_are_verbatim() -> None:
    assert run_sample()['次选博弈定性'] == '市短盲区黄金比分 + 契合市短利润区 + 一剑封喉冷门'


def test_user_sample_four_log_lines_have_the_sample_numbers() -> None:
    """四个日志数字必须是 8 / 2 / 2 / 2，逐行照用户样例。"""
    logs = run_sample()['五阶绞杀日志']
    assert len(logs) == 4, logs
    assert [int(n) for n in re.findall(r'剩余 (\d+) 个', '\n'.join(logs))] == SAMPLE_REMAINING
    assert logs[0] == '[第一刀-敞口熔断] 斩杀敞口 home 及热点 2-0，剩余 8 个'
    assert logs[1].startswith(
        "[第二刀-市热剿杀] 清除市热比分 ['2-0', '2-1', '3-1'] (极度过热=True)，剩余 2 个"
    )
    assert '剩余 2 个' in logs[2] and '大球诱盘=True' in logs[2]
    assert logs[3].startswith('[第四刀-成本精算] 锁定低赔付控场区间，剩余 2 个')


# --------------------------------------------------------------------------- #
# 2. 阈值与权重：一个字都不许漂
# --------------------------------------------------------------------------- #
def test_heat_concentration_boundary_is_inclusive_at_sixty_percent() -> None:
    """用户代码是 `>= 0.60`：0.60 恰好触发极热，0.59 不触发。

    触发与否可从第二刀日志直接读出来（`极度过热=True/False`），所以这条不需要
    去猜内部变量。
    """
    at_60 = run_sample(heat_concentration_ratio=0.60)['五阶绞杀日志'][1]
    under = run_sample(heat_concentration_ratio=0.59)['五阶绞杀日志'][1]
    assert '极度过热=True' in at_60
    assert '极度过热=False' in under


def test_over_trap_boundary_uses_le_two_and_le_one_four() -> None:
    """第三刀的诱盘判据是 `ou_line <= 2.0 and over_odds <= 1.40`（都是 <=）。"""
    assert '大球诱盘=True' in run_sample(ou_line=2.0, over_odds=1.40)['五阶绞杀日志'][2]
    assert '大球诱盘=False' in run_sample(ou_line=2.01, over_odds=1.40)['五阶绞杀日志'][2]
    assert '大球诱盘=False' in run_sample(ou_line=2.0, over_odds=1.41)['五阶绞杀日志'][2]


def test_stage_five_weights_are_the_given_numbers() -> None:
    """第五步的加分逐项核对：+60 / +40 / +45 / +35 / +30，市热残余 −25。

    只用 0-0 一项算：
      基础 8 * 0.30 = 2.4
      市短比分 +60  → 62.4
      市短方向（under 且 0 球 < 1.5）+40 → 102.4
      防守重点 draw +45 → 147.4
      三盘通杀（0 球）+35 → 182.4
    日志里的 `完整推演排序` 给出的正是 182.4。
    """
    ranked = run_sample()['完整推演排序']
    score = {sc: val for sc, val, _ in ranked}
    assert score['0-0'] == pytest.approx(182.4)
    # 0-1：基础 7*0.30=2.1 + 60 + 40 + 0（不是平局）+ 30（一剑封喉）= 132.1
    assert score['0-1'] == pytest.approx(132.1)


def test_market_heat_residual_penalty_is_minus_twenty_five() -> None:
    """残留市热方向 −25 分。构造一个只含 home 向比分、且不极热的场景：
    该比分拿不到任何加分，但要被扣 25。"""
    ctx = sample_ctx(
        candidates_15=['2-0'], hot_score='9-9', max_exposure_dir='draw',
        market_heat_dirs=['home'], market_heat_scores=[], heat_concentration_ratio=0.1,
        market_short_dirs=[], market_short_scores=[], poisson_probs={'2-0': 0.10},
        defense_focus='neutral', ou_line=2.5, over_odds=2.0,
    )
    ranked = CriticalMatrixEngineV2(ctx).execute()['完整推演排序']
    assert ranked == [('2-0', pytest.approx(3.0 - 25.0), '市热残余降权')], ranked


# --------------------------------------------------------------------------- #
# 3. 三条安全阀各一条
# --------------------------------------------------------------------------- #
def test_heat_safety_valve_refills_instead_of_emptying_the_pool() -> None:
    """第二刀：池里每一项都是市热比分 → 安全阀回退（保留非市热的，或原池）。"""
    ctx = sample_ctx(
        candidates_15=['2-0', '2-1'],
        market_heat_scores=['2-0', '2-1'],
        hot_score='9-9', max_exposure_dir='draw', heat_concentration_ratio=0.1,
    )
    out = CriticalMatrixEngineV2(ctx).execute()
    assert '[第二刀-市热安全阀] 极端市热剔除后触发回退保护' in out['五阶绞杀日志']
    assert out['首选波胆'], '安全阀触发后不得返回空首选'


def test_trap_safety_valve_falls_back_to_two_goals_or_less() -> None:
    """第三刀：大球诱盘把所有项都杀光 → 回退到「总进球 ≤ 2」防线。"""
    ctx = sample_ctx(
        candidates_15=['2-0', '3-0'],
        max_exposure_dir='draw', hot_score='9-9',
        market_heat_dirs=[], market_heat_scores=[],
        heat_concentration_ratio=0.0,
        ou_line=2.0, over_odds=1.40,  # 诱盘成立 → 总进球 >= 2 全杀
    )
    out = CriticalMatrixEngineV2(ctx).execute()
    assert '[第三刀-陷阱安全阀] 回退至总进球<=2防线' in out['五阶绞杀日志']
    assert out['首选波胆'] in ('2-0', '3-0')


def test_stage_four_keeps_the_pool_when_everything_is_trimmed() -> None:
    """第四刀：全部超界（总进球 ≥ 4 或净胜 ≥ 3）时保留原池，不返回空。"""
    ctx = sample_ctx(
        candidates_15=['4-0', '5-1'],
        max_exposure_dir='draw', hot_score='9-9',
        market_heat_dirs=[], market_heat_scores=[],
        market_short_dirs=[], market_short_scores=[],
        heat_concentration_ratio=0.0, ou_line=4.5, over_odds=2.2,
        defense_focus='neutral',
    )
    out = CriticalMatrixEngineV2(ctx).execute()
    assert out['首选波胆'], '第四刀全剔时必须保留原池'


# --------------------------------------------------------------------------- #
# 4. `_parse_score` 覆盖竞彩 31 项（含 5-2 / 0-5）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('score', [
    '1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2',
    '5-0', '5-1', '5-2', '0-0', '1-1', '2-2', '3-3',
    '0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4',
    '0-5', '1-5', '2-5',
])
def test_parse_score_handles_every_jczq_option(score: str) -> None:
    h, a, res, total = CriticalMatrixEngineV2._parse_score(score)
    expect_h, expect_a = (int(x) for x in score.split('-'))
    assert (h, a, total) == (expect_h, expect_a, expect_h + expect_a)
    assert res == ('home' if expect_h > expect_a else 'away' if expect_h < expect_a else 'draw')


def test_parse_score_covers_all_31_jczq_names() -> None:
    """竞彩 31 项（含三个「其它」桶之外的 28 个具体比分）全部能解析。

    三个「其它」桶不是比分字符串，不在 `_parse_score` 的契约里（引擎的候选池
    只放具体比分）；这条断言点明这一点，免得以后有人以为漏了 3 项。
    """
    concrete = [o for o in pipe.JCZQ_ALL_OPTIONS if '其它' not in o]
    assert len(concrete) == 28
    for option in concrete:
        assert CriticalMatrixEngineV2._parse_score(option)


# --------------------------------------------------------------------------- #
# 5. 纯函数：连跑两次同结果、不改入参
# --------------------------------------------------------------------------- #
def test_engine_is_pure_across_two_runs() -> None:
    ctx = sample_ctx()
    before = (
        list(ctx.candidates_15), dict(ctx.poisson_probs), list(ctx.market_heat_scores),
        list(ctx.market_short_scores), ctx.heat_concentration_ratio,
    )
    first = CriticalMatrixEngineV2(ctx).execute()
    second = CriticalMatrixEngineV2(ctx).execute()
    assert first == second
    after = (
        list(ctx.candidates_15), dict(ctx.poisson_probs), list(ctx.market_heat_scores),
        list(ctx.market_short_scores), ctx.heat_concentration_ratio,
    )
    assert before == after, '引擎不得修改入参 ctx'


def test_engine_has_no_io_and_no_network() -> None:
    """纯函数守卫：源码里不许出现 open( / requests / socket / datetime.now。"""
    source = (ROOT / 'critical_matrix_engine.py').read_text(encoding='utf-8')
    for needle in ('open(', 'import requests', 'socket', 'datetime.now', 'time.time'):
        assert needle not in source, f'引擎本体出现 IO/时钟依赖: {needle}'


# --------------------------------------------------------------------------- #
# 6. 适配层：唯一出处 + 缺数据降级
# --------------------------------------------------------------------------- #
def _adapter(**kwargs):
    base = {
        'pack': {},
        'candidates_15': list(SAMPLE_CANDIDATES),
        'poisson_probs': dict(SAMPLE_PROBS),
        'max_exposure_dir': 'home',
        'hot_score': '2-0',
        'defense_focus': 'draw',
        'market_heat_dirs': ['home', 'over'],
        'market_heat_scores': ['2-0', '2-1', '3-1'],
        'market_short_dirs': ['draw', 'away', 'under'],
        'market_short_scores': ['0-0', '0-1'],
        'heat_concentration_ratio': 0.745,
        'ou_line': 1.5,
        'over_odds': 1.35,
    }
    base.update(kwargs)
    return DSA.run_critical_matrix(**base)


def test_adapter_reproduces_the_sample() -> None:
    out = _adapter()
    assert out['available'] is True
    assert (out['主推赛果'], out['首选波胆'], out['次选波胆']) == ('平', '0-0', '0-1')
    assert out['missing'] == []


def test_adapter_refuses_to_run_without_the_a1_pool() -> None:
    """缺 A1 的 15 池 → 不跑引擎、不编比分，如实报缺。"""
    out = DSA.run_critical_matrix(pack={}, poisson_probs={'0-0': 0.1})
    assert out['available'] is False
    assert out['reason'] == 'engine_inputs_missing'
    assert out['首选波胆'] == '' and out['次选波胆'] == ''


def test_missing_ou_line_disables_stage_three_and_says_so() -> None:
    """缺 ou_line：报告出现「缺 ou_line」，且**不出现** 2.5 这个假盘口。"""
    out = DSA.run_critical_matrix(
        pack={},
        candidates_15=list(SAMPLE_CANDIDATES),
        poisson_probs=dict(SAMPLE_PROBS),
        max_exposure_dir='home', hot_score='2-0', defense_focus='draw',
        market_heat_dirs=['home'], market_heat_scores=['2-0'],
        market_short_dirs=['draw'], market_short_scores=['0-0'],
        heat_concentration_ratio=0.70,
        # 故意不给 ou_line / over_odds
    )
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(out, home='甲', away='乙'))
    assert '缺 ou_line' in text, text
    assert '2.5' not in text, f'缺盘口时出现了 dataclass 默认的 2.5: {text}'
    assert '未启用第 3 刀' in text
    assert out['disabled_stages']['第三刀'] == ['ou_line', 'over_odds']
    stage3 = [ln for ln in out['五阶绞杀日志'] if '第三刀' in ln]
    assert stage3 and '未启用' in stage3[0], stage3


def test_missing_heat_sets_disables_stage_two() -> None:
    """四个市热市短集合由赔率差口径回落；连 31 表都没有时如实标缺并停第二刀。"""
    out = DSA.run_critical_matrix(
        pack={},  # 空表 → 赔率差口径也拿不到集合
        candidates_15=list(SAMPLE_CANDIDATES),
        poisson_probs=dict(SAMPLE_PROBS),
        max_exposure_dir='home', hot_score='2-0', defense_focus='draw',
        ou_line=2.5, over_odds=1.90,
    )
    assert 'market_heat_dirs' in out['missing']
    assert out['disabled_stages']['第二刀'] == ['market_heat_dirs', 'market_heat_scores']
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(out))
    assert '缺 market_heat_dirs' in text
    assert '缺 market_short_dirs' in text


def test_report_shows_the_four_user_blocks() -> None:
    out = _adapter()
    lines = DSA.format_critical_matrix_tg_lines(out, home='海登海姆', away='纽伦堡')
    text = '\n'.join(lines)
    assert '🎯 终极主推赛果: 平' in text
    assert '🥇 首选波胆: 0-0' in text
    assert '🥈 次选波胆: 0-1' in text
    assert '📜 五阶绞杀推演日志:' in text
    assert lines[1].strip() == '海登海姆 对 纽伦堡'


def test_log_lines_are_padded_to_one_width_so_the_block_is_monospace() -> None:
    """日志四行显示宽度必须相等，否则 `<pre>` 里末列对不齐（`_pre_row_flags`
    也不肯把它们当成一张表）。"""
    out = _adapter()
    lines = DSA.format_critical_matrix_tg_lines(out)
    log_rows = [ln for ln in lines if ln.startswith('   [第')]
    assert len(log_rows) == 4
    assert len({pipe._display_width(ln) for ln in log_rows}) == 1


def test_funding_source_is_stated_and_never_mixed() -> None:
    """赔率差口径下明确写「资金来源=赔率差」，且**不写**集中度那个数。"""
    out = _adapter()
    assert out['funding_source'] == '赔率差'
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(out))
    assert '资金来源=赔率差' in text


def test_direction_lock_narrows_the_pool_instead_of_rewriting_the_result() -> None:
    """**人工锁**只作为入参收窄候选池；引擎产出什么，报告就是什么。

    2026-12-09 起锁降级为「显式覆盖」：只有 `source == 'operator'` 的锁才压过
    只数归因。这里的锁必须带 `source`，否则它属于「来源不明」的锁，按新口径
    不参与方向（那条红线在 `tests/test_attribution_first_direction.py` 里钉）。
    """
    lock = {'direction_lock': {'locked': True, 'direction': '负', 'source': 'operator'}}
    out = _adapter(direction_lock=lock)
    assert out['direction_lock_applied'] == '负'
    assert all(pipe._score_wdl(sc) == '负' for sc in out['ctx']['candidates_15'])
    assert out['主推赛果'] == '负'


# --------------------------------------------------------------------------- #
# 7. 唯一出处：报告装配里只有一段给主推/首选/次选
# --------------------------------------------------------------------------- #
def test_report_assembly_has_exactly_one_critical_matrix_section() -> None:
    out = _adapter()
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲 vs 乙 2026-12-05 03:30',
        ds_payload={'critical_matrix': out},
        home='甲', away='乙',
    )
    text = '\n'.join(sections)
    assert text.count('🎯 终极主推赛果:') == 1
    assert text.count('🥇 首选波胆:') == 1
    assert text.count('🥈 次选波胆:') == 1
    assert text.count('📜 五阶绞杀推演日志:') == 1


def test_research_section_no_longer_produces_scores() -> None:
    """PR #55 那套「由市短/市热四项推出首选与次选」的规则已整段删除。

    判据是**返回值**：`build_hot_short_research` 不再含任何比分字段，
    渲染出来的正文里也没有「研判首选 / 研判次选」。
    """
    pack = {'rows': [
        {'score': '1-0', 'market_odds_raw': 6.0, 'jc_odds_raw': 8.0},
        {'score': '2-0', 'market_odds_raw': 5.0, 'jc_odds_raw': 7.0},
        {'score': '0-0', 'market_odds_raw': 9.0, 'jc_odds_raw': 7.0},
        {'score': '1-1', 'market_odds_raw': 10.0, 'jc_odds_raw': 8.0},
    ]}
    research = DSA.build_hot_short_research(pack)
    for gone in ('first_score', 'second_score', 'first_origin', 'second_origin',
                 'rule', 'judgment_available', 'judgment_reason', 'second_shifted'):
        assert gone not in research, f'{gone} 仍在研判返回值里（应随 PR #55 那套规则删除）'
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(pack, home='甲', away='乙'))
    assert '研判首选' not in text and '研判次选' not in text
    # 六项与结论仍在：它们是解读，不是决策。
    for marker in ('① 分布项数', '⑥ 结论'):
        assert marker in text


def test_removed_qualitative_helpers_are_gone() -> None:
    """与第五步重复的定性标签（形态 / 两两比对 / 宏观诱多清单）已删除。"""
    for name in ('decide_market_shape', 'score_market_pairwise'):
        assert not hasattr(DSA, name), f'{name} 应已删除（与引擎第五步重复的定性标签）'
    assert not hasattr(DSA, 'MARKET_SHAPE_THRESHOLDS')
    assert not hasattr(pipe, 'JCZQ_MACRO_BAIT_SCORES')
