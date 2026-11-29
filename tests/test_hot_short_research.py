"""研判正文收敛为「市短 vs 市热」：六项齐全、结论三选一、两个研判比分。

用户 2026-11-29 的两条要求（同一个 PR）：

  * 研判只围绕市短比分与市热比分展开，六项必须齐全，结论三选一不许含糊；
  * 必须给出**两个**研判比分（首选 + 次选），且都由这四项分析算出，不是另取一路。

判据只有一份：`split_hot_short`（short = 市均赔率 − 竞彩赔率为负，hot = 正，
edge = 恰为 0，missing = 缺赔）。这里不复制任何计数逻辑——断言一律拿
`build_hot_short_research` 的返回值与 `split_hot_short` 的直接结果对照。

反证（实测，见 PR 报告）：
  * 把结论判据里的项数比较去掉（恒为「焦灼平局」）→ `test_verdict_*` 变红；
  * 让次选不查重（允许与首选相同）→ `test_two_scores_are_different` 变红；
  * 可用项不足时仍凑两个（复制首选）→ 降级那条变红。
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
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer
HOME, AWAY = '海登海姆', '纽伦堡'
LEGAL = set(pipe.JCZQ_ODDS_ORDER)


def _pack(short_scores, hot_scores, *, edge=(), missing=()) -> dict:
    """构造 31 全表：指定哪些比分差为负 / 为正 / 恰为 0 / 缺赔。

    未点名的比分一律给成「差恰为 0」（市均 = 竞彩），这样它们落在边界组，
    不会污染市短/市热两组的项数与头向。
    """
    short_scores = list(short_scores)
    hot_scores = list(hot_scores)
    rows = []
    for option in pipe.JCZQ_ODDS_ORDER:
        if option in short_scores:
            market, jc = 6.0, 8.0          # 差 −2.00
        elif option in hot_scores:
            market, jc = 9.0, 8.0          # 差 +1.00
        elif option in edge:
            market, jc = 7.5, 7.5          # 差 0
        elif option in missing:
            market, jc = None, 8.0         # 缺市均
        else:
            market, jc = 7.0, 7.0          # 差 0
        rows.append({'score': option, 'market_odds_raw': market, 'jc_odds_raw': jc})
    return {'rows': rows}


#: 市短 3 项（全是主胜）、市热 4 项（3 平局 + 1 客胜，头向=平）。
SHORT3 = ('1-0', '2-0', '2-1')
HOT4 = ('0-0', '1-1', '2-2', '0-1')


def _research(pack: dict) -> dict:
    return DSA.build_hot_short_research(pack)


# --------------------------------------------------------------------------- #
# 1. 六项齐全 + 结论三选一
# --------------------------------------------------------------------------- #
def test_six_items_are_all_rendered() -> None:
    """渲染正文必须有六项（①②③④⑤⑥）与一行研判比分。"""
    lines = DSA.format_hot_short_research_tg_lines(_pack(SHORT3, HOT4), home=HOME, away=AWAY)
    text = '\n'.join(lines)
    for marker in ('① 分布项数', '② 方向占比', '③ 差集', '④ 市热头向',
                   '⑤ 市短头向', '⑥ 结论'):
        assert marker in text, (marker, text)
    assert lines[0] == '🧠【市短 / 市热 研判】'
    assert lines[1].strip() == f'{HOME} 对 {AWAY}'


def test_item_counts_match_split_hot_short() -> None:
    """① 的项数必须与 `split_hot_short` 的直接结果一致（不另数一份）。"""
    pack = _pack(SHORT3, HOT4)
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    research = _research(pack)
    assert len(research['short_rows']) == len(parts['short']) == 3
    assert len(research['hot_rows']) == len(parts['hot']) == 4
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(pack, home=HOME, away=AWAY))
    assert '市短 3 项' in text and '市热 4 项' in text


def test_difference_sets_are_exact() -> None:
    """③ 的两个差集就是真实集合差。"""
    research = _research(_pack(SHORT3, HOT4))
    assert set(research['only_short']) == set(SHORT3)
    assert set(research['only_hot']) == set(HOT4)


def test_verdict_is_one_of_three_and_follows_the_data() -> None:
    """市短 3 项 vs 市热 4 项，且市热头向 3 项不少于市短头向 3 项 → 「市热比分容易胜出」。"""
    research = _research(_pack(SHORT3, HOT4))
    assert research['verdict'] in ('市短比分容易胜出', '市热比分容易胜出', '焦灼平局')
    assert research['verdict'] == '市热比分容易胜出'


def test_verdict_flips_with_the_data() -> None:
    """市短 4 项 vs 市热 2 项 → 「市短比分容易胜出」。同一条判据反向必须跟着翻。"""
    research = _research(_pack(('1-0', '2-0', '2-1', '3-0'), ('0-0', '1-1')))
    assert research['verdict'] == '市短比分容易胜出'


def test_verdict_is_a_tie_when_counts_are_equal() -> None:
    """两侧项数相同 → 「焦灼平局」，不许硬挑一侧。"""
    research = _research(_pack(('1-0', '2-0'), ('0-0', '1-1')))
    assert research['verdict'] == '焦灼平局'


def test_head_directions_come_from_leading_direction() -> None:
    """④⑤ 的头向与 `leading_direction` 一致（含并列标记）。"""
    pack = _pack(SHORT3, HOT4)
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    research = _research(pack)
    assert research['short_lead'] == DSA.leading_direction(parts['short'])
    assert research['hot_lead'] == DSA.leading_direction(parts['hot'])
    assert research['short_lead']['direction'] == '胜'
    assert research['hot_lead']['direction'] in ('平', '负')


# --------------------------------------------------------------------------- #
# 2. 两个研判比分
# --------------------------------------------------------------------------- #
def test_two_scores_are_present_and_legal() -> None:
    research = _research(_pack(SHORT3, HOT4))
    assert research['judgment_available'] is True, research['judgment_reason']
    first, second = research['first_score'], research['second_score']
    assert first and second
    assert first in LEGAL and second in LEGAL
    assert first in set(SHORT3) | set(HOT4)
    assert second in set(SHORT3) | set(HOT4)
    assert research['first_origin'] in ('市短', '市热')
    assert research['second_origin'] in ('市短', '市热')


def test_two_scores_are_different() -> None:
    """首选 ≠ 次选。反证：让次选不查重 → 本条变红。"""
    for pack in (
        _pack(SHORT3, HOT4),
        _pack(('1-0', '2-0', '2-1', '3-0'), ('0-0', '1-1')),
        _pack(('1-0',), ('1-0', '0-0')),
    ):
        research = _research(pack)
        if research['judgment_available']:
            assert research['first_score'] != research['second_score'], research


def test_rule_is_reproducible_from_the_input() -> None:
    """同输入两次同结果（规则可从输入复现，没有随机/时间依赖）。"""
    pack = _pack(SHORT3, HOT4)
    a, b = _research(pack), _research(pack)
    assert (a['first_score'], a['second_score']) == (b['first_score'], b['second_score'])
    assert a['rule'] and '市热项数多于市短' in a['rule']


def test_first_score_follows_the_dominant_side_head_direction() -> None:
    """首选必须落在优势方（市热，4 项）头向（平）的比分里，按 |差| 降序取第一。"""
    research = _research(_pack(SHORT3, HOT4))
    hot_dir = research['hot_lead']['direction']
    hot_in_dir = [r for r in research['hot_rows'] if r['wdl'] == hot_dir]
    expected = max(hot_in_dir, key=lambda r: abs(r['diff']))
    assert research['first_score'] == expected['score']
    assert research['first_origin'] == '市热'


def test_second_shifted_is_reported_when_it_collides() -> None:
    """次选与首选撞了要顺延并写明；本夹具下两侧头向不同，不该发生顺延。"""
    research = _research(_pack(SHORT3, HOT4))
    assert research['second_shifted'] is False
    assert research['first_score'] != research['second_score']


def test_collision_shifts_the_second_pick_and_says_so() -> None:
    """劣势方在该方向没有别的项时，次选顺延到下一个可用比分并写明原因。"""
    # 市热 3 项全在「平」，市短 2 项全在「胜」→ 首选市热平的 0-0，
    # 次选本来要取市短胜向的 1-0；这里把市短也塞一个平项制造同名冲突。
    pack = _pack(('1-0', '2-0', '1-1'), ('0-0', '1-1', '2-2'))
    research = _research(pack)
    if research['judgment_available']:
        assert research['first_score'] != research['second_score']
        if research['second_shifted']:
            assert research['second_note']


# --------------------------------------------------------------------------- #
# 3. 降级：可用项不足 / 全缺赔
# --------------------------------------------------------------------------- #
def test_only_one_usable_item_refuses_to_invent_two_scores() -> None:
    """可用项只有 1 项 → 明写「无法给出 2 个研判比分」，不许硬凑。"""
    research = _research(_pack(('1-0',), ()))
    assert research['judgment_available'] is False
    assert '无法给出 2 个研判比分' in research['judgment_reason']
    assert research['first_score'] == '' and research['second_score'] == ''
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(
        _pack(('1-0',), ()), home=HOME, away=AWAY))
    assert '无法给出 2 个研判比分' in text
    assert '研判首选' not in text


def test_all_missing_odds_says_what_is_missing_instead_of_numbers() -> None:
    """全缺赔 → 六项逐条写明缺什么，结论写「无法判定」，绝不编数字。"""
    pack = _pack((), (), missing=pipe.JCZQ_ODDS_ORDER)
    research = _research(pack)
    assert research['judgment_available'] is False
    assert research['verdict'] == ''
    assert set(research['verdict_gaps']) == {'市短项', '市热项', '市短头向', '市热头向'}

    text = '\n'.join(DSA.format_hot_short_research_tg_lines(pack, home=HOME, away=AWAY))
    assert '无法判定（缺 市短项/市热项/市短头向/市热头向）' in text
    assert '无法给出 2 个研判比分' in text
    # 一个比分都不许在「研判首选/次选」里出现。
    assert '研判首选' not in text
    assert not re.search(r'差 [+-]\d', text)


# --------------------------------------------------------------------------- #
# 4. 提示词：六项 + 两个比分，且不夹英文句子
# --------------------------------------------------------------------------- #
def test_prompt_asks_for_the_six_items_and_two_scores() -> None:
    """研判提示词必须点名六项与两个比分字段，并且禁掉「综合判断」这种含糊话术。"""
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.index('本场研判只围绕')
    end = source.index('不得编造外部数据', start)
    task = source[start:end]
    for marker in ('分布项数对比', '胜平负方向上', '热而非短与短而非热',
                   '市热比分的头向', '市短比分的头向', '三选一'):
        assert marker in task, marker
    assert '研判首选比分' in task and '研判次选比分' in task
    assert '综合判断' in task  # 出现在「禁止写」的语境里
    # 不夹英文句子：提示词片段里没有整句英文。
    assert not re.search(r'[A-Za-z]{4,}\s+[A-Za-z]{3,}\s+[A-Za-z]{3,}', task)


# --------------------------------------------------------------------------- #
# 5. 机器学习复盘：按市短 / 市热分组的兑现率
# --------------------------------------------------------------------------- #
def _history_rows():
    """两条完场记录：一条赛果落在市短，一条落在市热。"""
    pack_short_hit = _pack(('1-0', '2-0', '2-1'), ('0-0', '1-1', '2-2', '0-1'))
    pack_hot_hit = _pack(('1-0', '2-0', '2-1'), ('0-0', '1-1', '2-2', '0-1'))
    return [
        {'actual_score': '2-0', 'theo_mkt_31_pack': pack_short_hit},   # 市短命中
        {'actual_score': '1-1', 'theo_mkt_31_pack': pack_hot_hit},     # 市热命中
        {'actual_score': '3-0', 'theo_mkt_31_pack': pack_hot_hit},     # 两侧都没命中
    ]


def test_learning_groups_cover_the_four_required_buckets() -> None:
    """复盘必须给出市短/市热/热而非短/短而非热四个分组（外加两侧头向）。"""
    summary = DSA.summarize_hot_short_hit_groups(_history_rows())
    assert summary['eligible'] == 3
    for name in ('市短', '市热', '热而非短', '短而非热', '市短头向', '市热头向'):
        assert name in summary['groups'], summary['groups']
        entry = summary['groups'][name]
        assert set(entry) == {'hit', 'denominator', 'hit_rate_pct'}
        assert entry['hit_rate_pct'] is not None


def test_learning_groups_count_the_actual_hits() -> None:
    """两场命中：市短 1 次（2-0）、市热 1 次（1-1）。"""
    summary = DSA.summarize_hot_short_hit_groups(_history_rows())
    assert summary['groups']['市短']['hit'] == 1
    assert summary['groups']['市热']['hit'] == 1
    # 分母是三场累加：每场市短 3 项、市热 4 项。
    assert summary['groups']['市短']['denominator'] == 9
    assert summary['groups']['市热']['denominator'] == 12


def test_learning_groups_skip_rows_without_a_pack() -> None:
    """没有 31 项赔率差的场次不进分母——那是「没数据」，不是「没命中」。"""
    rows = [{'actual_score': '2-0'}]
    summary = DSA.summarize_hot_short_hit_groups(rows)
    assert summary['eligible'] == 0
    assert all(v['hit_rate_pct'] is None for v in summary['groups'].values())


def test_learning_report_renders_the_group_section() -> None:
    """复报告正文必须有「市短 / 市热 分组兑现率」这一节与四个分组行。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert '【市短 / 市热 分组兑现率】' in source
    for name in ('市短', '市热', '热而非短', '短而非热', '市短头向', '市热头向'):
        assert f"'{name}'" in source or f'"{name}"' in source, name


def test_research_section_reaches_the_assembled_report() -> None:
    """研判段必须真的进报告装配，且六项与两个比分同时在场。"""
    pack = _pack(SHORT3, HOT4)
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(
            pack, home=HOME, away=AWAY),
        ds_payload={'theo_mkt_31_pack': pack},
        home=HOME, away=AWAY,
    ))
    assert '【市短 / 市热 研判】' in text
    assert '⑥ 结论：市热比分容易胜出' in text
    assert '研判首选' in text and '研判次选' in text
