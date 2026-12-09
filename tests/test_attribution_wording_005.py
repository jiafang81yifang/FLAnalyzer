"""复盘批判三条的两个文案缺陷（2026-12-06 现场 005 复算坐实）。

## 缺陷 1：把「首选与仲裁不同」误判成「仲裁覆写」

`_attribution_critical_lines` 原判据：

    elif arb_scores and first_score and arb_scores[0] != first_score:
        step = '错在仲裁覆写这一步：…矩阵给出的比分被后续覆写掉了。'

`build_final_judgement` 的取值优先级是 `critical_matrix['首选波胆']` **在前**、
`arbitration['final_first_score']` 只做回落（`source['primary_score']` 会明写
`critical_matrix`）。实测 `cm={'首选波胆':'0-0'}` +
`arb={'final_first_score':'1-0','scores':['1-0','0-1']}`
→ `primary='0-0' source='critical_matrix'`。所以 `scores[0] != 首选` **不是**
「被覆写」的证据，两格本来就可以不同。

`app_v84_hermes` 的两处 `_arbitration_result['scores'] = [...]` 都紧跟
`writes_first_score = False`，正是让这条判定不误报的开关。

改法：只有 `arbitration['writes_first_score'] is True` 时才算覆写；否则落空，
继续走后面的「错在矩阵首选这一步」。

## 缺陷 2：第 2 条把比较对象说错

原判据比的是「**首选**差 × **实际比分**差」，文案却写「两者差值符号相反」，
读者会理解成「首选 vs 次选」。005 现场：首选 0-0 差 −1.19、次选 0-1 差 −3.38，
两者**同为负**，文案却说符号相反。

改法：文案点名「首选与实际比分」；「首选 vs 次选」另算 `second_att` 的差值，
不与前一个条件复用。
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

with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 005 现场三个读数（复算）：首选 0-0 差 −1.19 / 次选 0-1 差 −3.38 / 实际 1-2 差 +9.72。
DIFF_FIRST = -1.19
DIFF_SECOND = -3.38
DIFF_ACTUAL = 9.72


def _pack(diffs: dict[str, float]) -> dict:
    """按「指定比分给指定差」造 31 全表（其余项同价，差恰为 0 → 边界）。"""
    market: dict[str, float] = {}
    jc: dict[str, float] = {}
    for option in pipe.JCZQ_ODDS_ORDER:
        if '其它' in option:
            continue
        base = 10.0 + len(market)
        market[option] = round(base + diffs.get(option, 0.0), 2)
        jc[option] = base
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )


def _pack_005() -> dict:
    return _pack({'0-0': DIFF_FIRST, '0-1': DIFF_SECOND, '1-2': DIFF_ACTUAL})


def _lines(pack: dict, *, arbitration: dict | None = None,
           actual: str = '1-2', first: str = '0-0', second: str = '0-1') -> list[str]:
    info = {
        'actual_score': actual,
        'predicted_score': first,
        'second_score': second,
        'theo_mkt_31_pack': pack,
    }
    if arbitration is not None:
        info['unified_arbitration'] = arbitration
    return DSA.format_actual_score_attribution_lines(pack, actual, info=info)


def _critical(text: str) -> str:
    """批判复盘那一整段（第 2、3 条只在它里面判定）。"""
    return '\n'.join(ln for ln in text.splitlines() if re.match(r'\s*[123]\)', ln))


# --------------------------------------------------------------------------- #
# 0. 夹具自检：005 的三个读数确实是 −1.19 / −3.38 / +9.72
# --------------------------------------------------------------------------- #
def test_fixture_reproduces_the_005_readings() -> None:
    pack = _pack_005()
    assert DSA.attribute_actual_score(pack, '0-0')['diff'] == DIFF_FIRST
    assert DSA.attribute_actual_score(pack, '0-1')['diff'] == DIFF_SECOND
    assert DSA.attribute_actual_score(pack, '1-2')['diff'] == DIFF_ACTUAL
    # 首选与次选同为负（同一侧）——这正是旧文案说错的地方。
    assert DIFF_FIRST < 0 and DIFF_SECOND < 0


# --------------------------------------------------------------------------- #
# 1. 缺陷 1：方向锁优先于仲裁；`writes_first_score=False` 不许说「覆写」
# --------------------------------------------------------------------------- #
def test_no_arbitration_override_wording_when_writes_first_score_is_false() -> None:
    """`writes_first_score=False` 且 `scores[0] != 首选` → **不得**出现「仲裁覆写」。

    这是本缺陷的主守卫。005 的仲裁 `scores=['1-0','0-1']`、首选 0-0，
    旧代码会写「错在仲裁覆写这一步」，而实际上首选来自矩阵、仲裁没写首选。
    """
    text = '\n'.join(_lines(_pack_005(), arbitration={
        'scores': ['1-0', '0-1'],
        'final_first_score': '1-0',
        'writes_first_score': False,
    }))
    assert '仲裁覆写' not in text, text
    # 应当落到「错在矩阵首选这一步」，并给出方向对比。
    assert '错在矩阵首选这一步' in text, text
    assert '首选 0-0' in text and '实际 1-2' in text, text


def test_missing_writes_first_score_flag_also_never_claims_an_override() -> None:
    """键根本不存在时同样不许说覆写：没有证据就不做结论（默认按「没写」处理）。"""
    text = '\n'.join(_lines(_pack_005(), arbitration={
        'scores': ['1-0', '0-1'],
        'final_first_score': '1-0',
    }))
    assert '仲裁覆写' not in text, text
    assert '错在矩阵首选这一步' in text, text


def test_arbitration_override_is_named_only_when_the_flag_says_it_wrote() -> None:
    """`writes_first_score=True` 时才说覆写，且文案点名这个开关。"""
    text = '\n'.join(_lines(_pack_005(), arbitration={
        'scores': ['1-0', '0-1'],
        'final_first_score': '1-0',
        'writes_first_score': True,
    }))
    assert '错在仲裁覆写这一步' in text, text
    assert 'writes_first_score=True' in text, text
    # 覆写分支里不许再出现「矩阵首选这一步」那条结论。
    assert '错在矩阵首选这一步' not in text, text


def test_truthy_but_not_true_flag_does_not_count_as_written() -> None:
    """判据是 `is True`，不是「真值」：字符串 / 1 都不算「仲裁写了首选」。

    这些值来自落盘的 JSON，口径必须是「声明的就是布尔真」，否则一处拼写
    事故（`'false'`）会把「没写」读成「写了」。
    """
    for flag in ('false', 'False', 1, 'yes', [1], {'a': 1}):
        text = '\n'.join(_lines(_pack_005(), arbitration={
            'scores': ['1-0', '0-1'], 'writes_first_score': flag,
        }))
        assert '仲裁覆写' not in text, (flag, text)


def test_identical_arbitration_score_never_triggers_the_override_branch() -> None:
    """`scores[0] == 首选` 时连覆写分支都不进（即使写的那个开关为真）。"""
    text = '\n'.join(_lines(_pack_005(), arbitration={
        'scores': ['0-0', '0-1'], 'writes_first_score': True,
    }))
    assert '仲裁覆写' not in text, text


def test_direction_lock_still_wins_over_the_arbitration_branch() -> None:
    """方向锁分支的优先级不变：两个条件同时成立时说方向锁。"""
    pack = _pack_005()
    info = {
        'actual_score': '1-2', 'predicted_score': '0-0', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
        'direction_lock': {'locked': True, 'direction': '胜', 'scores': ['1-0']},
        'unified_arbitration': {'scores': ['1-0'], 'writes_first_score': True},
    }
    text = '\n'.join(DSA.format_actual_score_attribution_lines(pack, '1-2', info=info))
    assert '错在方向锁这一步' in text, text
    assert '仲裁覆写' not in text, text


# --------------------------------------------------------------------------- #
# 2. 缺陷 2：第 2 条的比较对象
# --------------------------------------------------------------------------- #
def test_line_two_never_claims_first_vs_second_have_opposite_signs() -> None:
    """005：首选 −1.19 / 次选 −3.38 **同号**，不得输出「首选与次选符号相反」。"""
    crit = _critical('\n'.join(_lines(_pack_005())))
    assert '首选与次选的差符号相反' not in crit, crit
    # 同号这件事必须明说，而不是沉默。
    assert '首选与次选的差同号' in crit, crit
    assert '-1.19 / -3.38' in crit, crit


def test_opposite_signs_are_attributed_to_first_versus_actual_score() -> None:
    """符号相反的对象写清楚是「首选与实际比分」，不是「两者」。

    侧名随判据切换而变：`_pack` 让 `market = base + diff`，所以 `diff = −1.19`
    的 0-0 市均赔率更低 ⇒ **市热**（去水口径）；`diff = +9.72` 的 1-2 市均赔率
    更高 ⇒ **市短**。旧口径下这两侧正好相反。断言对象（「首选与实际比分」、
    点名具体侧）不变，只是侧名跟着判据走。
    """
    crit = _critical('\n'.join(_lines(_pack_005())))
    assert '符号相反' in crit, crit
    assert '与实际比分 1-2' in crit, crit
    assert '把市热侧的首选当成了主证据' in crit, crit
    # 旧的含糊说法必须消失。
    assert '两者差值符号相反' not in crit, crit


def test_first_vs_second_opposite_signs_is_reported_only_when_true() -> None:
    """真的符号相反时才说「分属市热与市短两侧」，且带上两个数。"""
    pack = _pack({'0-0': -1.19, '0-1': 3.38, '1-2': 9.72})
    crit = _critical('\n'.join(_lines(pack)))
    assert '首选与次选的差符号相反' in crit, crit
    assert '-1.19 / +3.38' in crit, crit
    assert '分属市热与市短两侧' in crit, crit


def test_line_two_reports_absolute_value_comparison_against_the_actual_score() -> None:
    """差值绝对值那两句也点名「实际比分」，不让读者误以为是首选 vs 次选。"""
    pack = _pack({'0-0': -5.0, '0-1': -1.0, '1-2': -2.0})
    crit = _critical('\n'.join(_lines(pack)))
    assert '大于实际 1-2 的 2.00' in crit, crit

    pack2 = _pack({'0-0': -1.0, '0-1': -1.0, '1-2': -8.0})
    crit2 = _critical('\n'.join(_lines(pack2)))
    assert '不大于实际 1-2 的 8.00' in crit2, crit2


def test_line_two_omits_the_pair_comparison_without_a_second_score() -> None:
    """没有次选时不许硬凑「首选与次选」那一句。"""
    text = '\n'.join(_lines(_pack_005(), second=''))
    crit = _critical(text)
    assert '首选与次选的差' not in crit, crit


def test_zero_diff_is_boundary_not_opposite_signs() -> None:
    """差恰为 0 是「边界」，既不同号也不是符号相反——不许被算成后者。"""
    pack = _pack({'0-0': 0.0, '0-1': -3.38, '1-2': 9.72})
    crit = _critical('\n'.join(_lines(pack)))
    assert '首选与次选的差符号相反' not in crit, crit
    assert '边界，两边都不算' in crit, crit


# --------------------------------------------------------------------------- #
# 3. 反向验证：把开关删掉，主守卫必须红
# --------------------------------------------------------------------------- #
def test_removing_the_flag_requirement_turns_the_guard_red() -> None:
    """定点改回旧判据（去掉 `arb_wrote_first`），主守卫必须红。

    只断言源码里存在这个判据会假绿（注释里也能有），所以这里真的改一份模块
    再跑那条测试：把 `and arb_wrote_first` 删掉，重跑
    `test_no_arbitration_override_wording_when_writes_first_score_is_false`。
    """
    import importlib.util as ilu

    module_path = ROOT / 'blade_deepseek_pipeline.py'
    source = module_path.read_text(encoding='utf-8')
    anchor = "elif arb_scores and first_score and arb_scores[0] != first_score and arb_wrote_first:"
    assert source.count(anchor) == 1, f'反证锚点不唯一或已过期：{source.count(anchor)} 处'
    mutated = source.replace(
        anchor,
        "elif arb_scores and first_score and arb_scores[0] != first_score:",
    )
    spec = ilu.spec_from_loader('blade_deepseek_pipeline_mutated', loader=None)
    module = ilu.module_from_spec(spec)
    module.__file__ = str(module_path)
    exec(compile(mutated, str(module_path), 'exec'), module.__dict__)  # noqa: S102 - 反证必须执行被改坏的代码

    pack = _pack_005()
    info = {
        'actual_score': '1-2', 'predicted_score': '0-0', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
        'unified_arbitration': {
            'scores': ['1-0', '0-1'], 'final_first_score': '1-0',
            'writes_first_score': False,
        },
    }
    text = '\n'.join(module.DeepSeekAnalyzer.format_actual_score_attribution_lines(
        pack, '1-2', info=info,
    ))
    assert '仲裁覆写' in text, (
        '改回旧判据后「仲裁覆写」没有出现——说明本文件的守卫没能照出这个缺陷'
    )


def test_reverting_the_pair_wording_turns_the_guard_red() -> None:
    """把「首选与实际比分」改回含糊的「两者」，缺陷 2 的守卫必须红。"""
    import importlib.util as ilu

    module_path = ROOT / 'blade_deepseek_pipeline.py'
    source = module_path.read_text(encoding='utf-8')
    anchor = (
        "                    f'首选 {first}（{first_side}）的差 {f_diff:+.2f} 与实际比分 {actual}'\n"
        "                    f'（{actual_side}）的差 {float(diff):+.2f} 符号相反，'"
    )
    assert source.count(anchor) == 1, f'反证锚点不唯一或已过期：{source.count(anchor)} 处'
    mutated = source.replace(
        anchor,
        "                    f'两者差值符号相反，'",
    )
    spec = ilu.spec_from_loader('blade_deepseek_pipeline_mutated2', loader=None)
    module = ilu.module_from_spec(spec)
    module.__file__ = str(module_path)
    exec(compile(mutated, str(module_path), 'exec'), module.__dict__)  # noqa: S102

    pack = _pack_005()
    info = {
        'actual_score': '1-2', 'predicted_score': '0-0', 'second_score': '0-1',
        'theo_mkt_31_pack': pack,
    }
    text = '\n'.join(module.DeepSeekAnalyzer.format_actual_score_attribution_lines(
        pack, '1-2', info=info,
    ))
    assert '两者差值符号相反' in text, '改回旧文案后没有复现——本守卫无效'
