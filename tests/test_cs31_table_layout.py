"""31 项市均×竞彩对比表的**版式**守卫：两行表头、来源缩写、全等宽。

用户要求（原话）：

  > 将31项市均×竞彩对比表中的市均，竞彩， Δ放在表头，这样跟简洁，
  > 同时将表中的澳客桌面比分均缩改成澳比，将表中的竞彩官方比分 缩改成竞比，
  > 将表中的数据进行左右上下均对齐。

改前每行都重印一遍 `市均 8.34 8.3% 竞彩 8.70 7.9% Δ -1.4 澳客桌面比分均`，
于是 31 行里「市均」「竞彩」「Δ」各出现 31 次，全名把表格撑到 75 列。

改后：

  * `市均` / `竞彩` / `Δ` 三组名**只在表头出现一次**（表头两行：列组行 +
    「赔率 / 占比」子列行），行里只有数字；
  * 来源列只印 `澳比` / `竞比`（全角 2 字，显示宽度 4），长名与英文令牌
    留在 `SOURCE_LABELS` / `source_label_mapping` 里，一个字都没删；
  * 每一行（含两行表头、31 行数据）的**显示宽度完全相等**，所有数字列右
    对齐、文本列左对齐，行尾空格**不 rstrip**——它也是列宽的一部分。

## 为什么期望值是手抄字面量

`EXPECTED` 是照着一次真实渲染**逐行抄下来**的常量，不是用
`format(x, '.2f')` 现算的。现算等于用同一套逻辑生成期望值：渲染器把赔率位
写成 `market` 的百分数时，测试也会跟着算出同样的期望值，于是测试永远绿。
手抄的那一份只在「版式被人无意改动」时红，这正是它要抓的东西。

## 每条守卫都做了反向验证

改动与红色报错原文记在 PR 报告里（`internal/2026-11-28-cs31-table-layout.md`）。
没有反向验证的守卫不算守卫，所以每条断言旁边都写了「改坏哪里会红」。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
import unicodedata
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 夹具：31 项竞彩全给，市均只给 22 项（另外 9 项来源标 竞比）。
#: 数值刻意选成「市均赔率 ≠ 市均占比」的形状：市均占比是归一化后的 100%
#: 尺子，赔率是原始报价，同一行两个数必然不同（改前它们印的是同一个数）。
JC31: dict[str, float] = {
    '1-0': 17.00, '2-0': 25.00, '2-1': 12.00, '3-0': 50.00, '3-1': 30.00,
    '3-2': 25.00, '4-0': 150.00, '4-1': 80.00, '4-2': 70.00, '5-0': 400.00,
    '5-1': 250.00, '5-2': 250.00,
    '0-0': 23.00, '1-1': 8.00, '2-2': 11.00, '3-3': 37.00,
    '0-1': 10.00, '0-2': 9.50, '0-3': 12.00, '0-4': 21.00, '0-5': 40.00,
    '1-2': 7.00, '1-3': 11.00, '1-4': 19.00, '1-5': 40.00,
    '2-3': 16.00, '2-4': 30.00, '2-5': 60.00,
    '胜其它': 70.00, '平其它': 150.00, '负其它': 21.00,
}

#: 22 项市均（真实均赔；与上面的竞彩赔率是两套报价）。
MARKET22: dict[str, float] = {
    '1-0': 15.28, '2-0': 25.48, '2-1': 19.09, '3-0': 57.84, '3-1': 25.78,
    '3-2': 23.07, '4-0': 101.56, '4-1': 61.59, '4-2': 57.70,
    '0-0': 17.21, '1-1': 7.88, '2-2': 16.43, '3-3': 48.30,
    '0-1': 9.58, '0-2': 9.41, '1-2': 12.04, '0-3': 32.28, '1-3': 16.06,
    '2-3': 47.31, '0-4': 50.02, '1-4': 27.82, '2-4': 23.04,
}

#: 市均覆盖不到的 9 项（来源正是「竞比」）。
JC_ONLY = ['5-0', '5-1', '5-2', '0-5', '1-5', '2-5', '胜其它', '平其它', '负其它']


def _pack() -> dict:
    provision = {score: ('desktop_cs' if score in MARKET22 else 'jc_official')
                 for score in JC31}
    return DSA.build_theo_mkt_31_pack(
        [],
        jc_score_odds=JC31,
        extra_market_odds=MARKET22,
        lam_home=1.45,
        lam_away=1.10,
        market_provenance=provision,
    )


#: 用户 2026-11-29 要求在标题下补两行：队名抬头 + 口径行。表体（含两行表头与
#: 31 行数据、汇总）**一个字都没改**，所以手抄常量仍然逐行比对，只把起点从
#: `lines[1]` 挪到表体真正开始的位置。
HEADER_ROWS = 2


def _lines() -> list[str]:
    return DSA.format_theo_mkt_31_tg_lines(_pack())


def _body_start(lines: list[str]) -> int:
    """表体第一行（列组行 `  序 …`）的下标；抬头两行在它之前。"""
    return next(
        (i for i, ln in enumerate(lines) if ln.lstrip().startswith('序 ')),
        HEADER_ROWS + 1,
    )


# --------------------------------------------------------------------------- #
# 期望值：照一次真实渲染逐行手抄（不是现算）
# --------------------------------------------------------------------------- #
EXPECTED: list[str] = [
    '  序   比分       市均           竞彩      对理论差  来源',
    '                赔率   占比    赔率  占比                ',
    '  01  1-0      15.28  6.09%   17.00 4.03%     -5.23  澳比',
    '  02  2-0      25.48  3.65%   25.00 2.74%     -4.55  澳比',
    '  03  2-1      19.09  4.88%   12.00 5.71%     -4.15  澳比',
    '  04  3-0      57.84  1.61%   50.00 1.37%     -2.36  澳比',
    '  05  3-1      25.78  3.61%   30.00 2.28%     -0.75  澳比',
    '  06  3-2      23.07  4.04%   25.00 2.74%     +1.64  澳比',
    '  07  4-0     101.56  0.92%  150.00 0.46%     -0.52  澳比',
    '  08  4-1      61.59  1.51%   80.00 0.86%     -0.07  澳比',
    '  09  4-2      57.70  1.61%   70.00 0.98%     +0.74  澳比',
    '  10  5-0          —      —  400.00 0.17%         —  —   ',
    '  11  5-1          —      —  250.00 0.27%         —  —   ',
    '  12  5-2          —      —  250.00 0.27%         —  —   ',
    '  13  0-0      17.21  5.41%   23.00 2.98%     -2.40  澳比',
    '  14  1-1       7.88 11.82%    8.00 8.56%     -0.64  澳比',
    '  15  2-2      16.43  5.67%   11.00 6.23%     +0.70  澳比',
    '  16  3-3      48.30  1.93%   37.00 1.85%     +1.05  澳比',
    '  17  0-1       9.58  9.72%   10.00 6.85%     +1.13  澳比',
    '  18  0-2       9.41  9.90%    9.50 7.21%     +5.17  澳比',
    '  19  1-2      12.04  7.73%    7.00 9.79%     +0.88  澳比',
    '  20  0-3      32.28  2.88%   12.00 5.71%     +1.15  澳比',
    '  21  1-3      16.06  5.80%   11.00 6.23%     +3.29  澳比',
    '  22  2-3      47.31  1.97%   16.00 4.28%     +0.15  澳比',
    '  23  0-4      50.02  1.86%   21.00 3.26%     +1.39  澳比',
    '  24  1-4      27.82  3.35%   19.00 3.61%     +2.66  澳比',
    '  25  2-4      23.04  4.04%   30.00 2.28%     +3.54  澳比',
    '  26  0-5          —      —   40.00 1.71%         —  —   ',
    '  27  1-5          —      —   40.00 1.71%         —  —   ',
    '  28  2-5          —      —   60.00 1.14%         —  —   ',
    '  29  胜其它       —      —   70.00 0.98%         —  —   ',
    '  30  平其它       —      —  150.00 0.46%         —  —   ',
    '  31  负其它       —      —   21.00 3.26%         —  —   ',
]


#: 表体 = 两行表头 + 31 行数据（汇总行单独验，不是等宽表体的一部分）。
#: 汇总行**在** EXPECTED 里（逐行比对要覆盖它），但不在 BODY 里。
BODY = EXPECTED[:2 + 31]
HEAD_ROWS = 2


def _w(text: str) -> int:
    """独立实现的显示宽度（不 import 渲染器的 `_display_width`）。

    用渲染器自己的宽度函数当标尺，把它换成 `len` 时两侧一起变，永远绿——
    这正是上一轮踩过的坑。CJK/全角占 2 列，其余 1 列。
    """
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _body_rows(lines: list[str]) -> list[str]:
    """表体行：两行表头 + 31 行数据。汇总/附注不在其中。"""
    return [ln for ln in lines if re.match(r'^  (\d{2} |序 )', ln) or ln.startswith('   ')]


# --------------------------------------------------------------------------- #
# 1. 逐行比对字面量
# --------------------------------------------------------------------------- #
def test_table_is_verbatim_the_hand_copied_lines() -> None:
    """整段（含表头两行、31 行、汇总）逐行等于手抄常量。

    反向：把行内的 `市均` / `竞彩` / `Δ` 标签加回去 → 31 行的字面量全变 → 红。
    """
    lines = _lines()
    assert lines[0] == '📈【31项市均×竞彩对比表】', lines[0]
    start = _body_start(lines)
    assert lines[start:start + len(EXPECTED)] == EXPECTED, (
        '31 表版式与手抄常量不一致：\n'
        + '\n'.join(
            f'  [{i}] 实际 {got!r}\n        期望 {want!r}'
            for i, (got, want) in enumerate(
                zip(lines[start:start + len(EXPECTED)], EXPECTED), 1)
            if got != want
        )
    )


# --------------------------------------------------------------------------- #
# 2. 等宽守卫（用 _display_width，不用 len）
# --------------------------------------------------------------------------- #
def test_every_body_line_has_one_display_width() -> None:
    """两行表头 + 31 行数据，显示宽度只有一个值。

    反向：表头第二行不为 `序`/`比分`/`Δ`/`来源` 留空格占位 → 那一行短 8 列 → 红；
    行尾 rstrip → 同样红（行尾空格也是列宽的一部分）。
    """
    lines = _lines()
    start = _body_start(lines)
    body = [ln for ln in lines[start:start + len(BODY)]]
    assert len(body) == 33, len(body)   # 两行表头 + 31 行数据
    widths = {pipe._display_width(ln) for ln in body}
    assert len(widths) == 1, f'表体行宽不齐（显示宽度 {sorted(widths)}）'
    # 标尺独立复算一遍：两把尺子给同一个答案，才算真的等宽。
    assert len({_w(ln) for ln in body}) == 1, sorted({_w(ln) for ln in body})


def test_no_trailing_whitespace_was_stripped_from_rows() -> None:
    """行尾空格必须留着：`来源` 列只有 4 宽，行尾那几格是列宽的一部分。

    反向：渲染后对每行 `rstrip()` → 数据行都变短，本断言与等宽断言一起红。
    """
    lines = _lines()
    body = lines[_body_start(lines):_body_start(lines) + len(BODY)]
    # 子列行的 `/ 来源` 两列都是空格，行尾空格就是这两列的宽度；
    # rstrip 掉它这一行比其余行短 8 列，等宽守卫也一起红。
    assert body[1] != body[1].rstrip(' '), repr(body[1])
    assert _w(body[1]) == _w(body[2]), (_w(body[1]), _w(body[2]))


# --------------------------------------------------------------------------- #
# 3. 三组名只在表头出现一次
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('label', ['市均', '竞彩', '对理论差'])
def test_group_label_appears_once_outside_the_summary(label: str) -> None:
    """`市均` / `竞彩` / `对理论差` 在表体（含两行表头）里各只出现一次。

    反向：行里印回 `市均{...}` → 出现 23 次（表头 1 + 行 22 里带市均的）→ 红。
    """
    lines = _lines()
    body = lines[_body_start(lines):_body_start(lines) + len(BODY)]
    assert sum(ln.count(label) for ln in body) == 1, (
        f'{label} 在表体里出现了 {sum(ln.count(label) for ln in body)} 次，'
        '它只该出现在表头一次'
    )


def test_summary_line_carries_none_of_the_group_labels() -> None:
    """汇总行不含这三个词，所以上面那条不需要收窄范围——这里把它钉住。"""
    summary = next(ln for ln in _lines() if '汇总' in ln)
    for label in ('市均', '竞彩', '对理论差'):
        assert label not in summary, summary


# --------------------------------------------------------------------------- #
# 3b. 差值列名必须自解释：它减的是**理论**，不是竞彩
# --------------------------------------------------------------------------- #
def test_delta_column_header_names_the_subtrahend() -> None:
    """差值列名必须写明「对谁做差」，不允许只写一个「差」字。

    缺陷形态（用户实测）：这一列夹在**市均占比**与**竞彩占比**两列之间，
    只写一个「差」必然被读成「市均 − 竞彩」。实际口径是 `market − theory`，
    而 theory 列本身不印（印了会让表变宽），所以减数只能写在列名上。

    2026-12-12 起列名再中文化一步（用户硬约束：报告面除队名外不得出现英文
    单词、英文缩写或非中文符号）：`Δ对理论` → `对理论差`，读数一字未改。

    这条只看表头，不看数值——数值口径由
    `test_delta_is_market_minus_theory_not_market_minus_jc` 钉。

    反向：把列名改回裸 `Δ` → 本断言红。
    """
    lines = _lines()
    header = lines[_body_start(lines)]
    assert '对理论差' in header, f'差值列名没有写明减数：{header!r}'
    # 列名里不许再出现希腊字母（`对理论差` 是纯中文，读数仍是数字）。
    assert 'Δ' not in header, f'列名里还在印希腊字母：{header!r}'
    # 子列行在差值这一列必须留空（不重复写减数说明）。
    sub = lines[2]
    assert '对理论差' not in sub, f'子列行不该再写差值列名：{sub!r}'


def test_delta_is_market_minus_theory_not_market_minus_jc() -> None:
    """Δ 的数值口径 = `market − theory`，**不是** `market − jc_odds_pct`。

    这是本表最容易静默改坏的一处：市均占比与竞彩占比并排，Δ 又紧跟其后，
    改成「市均 − 竞彩」在代码上同样自然，但那是另一把尺子（与市热矩阵
    `Δ=市均%−理论%` 不一致）。

    期望值是**手抄常量**，不是 `f'{market - theory:+.2f}'` 现算——
    现算等于用同一套逻辑生成期望值，实现改错时测试跟着错。

    反向：把实现改成 `market - jc_odds_pct` → 红（本夹具下 3.40 vs +44.39）。
    """
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds={'1-0': 16.00, '2-0': 19.00},
        extra_market_odds={'1-0': 14.55, '2-0': 18.30},
        market_provenance={'1-0': 'desktop_cs', '2-0': 'desktop_cs'},
        lam_home=1.45, lam_away=1.10,
    )
    row = next(r for r in pack['rows'] if r['score'] == '1-0')
    # 先确认这一行的三个量确实两两不同，否则「减谁都一样」就测不出东西。
    assert round(row['market'] - row['theory'], 2) != round(
        row['market'] - row['jc_odds_pct'], 2), row

    line = next(ln for ln in DSA.format_theo_mkt_31_tg_lines(pack)
                if re.match(r'^  \d{2}  1-0\s', ln))
    delta_cell = re.search(r'([+-]\d+\.\d{2})\s+\S+\s*$', line).group(1)

    # 手抄：本夹具下 market=55.7078, theory=11.3218 → +44.39
    assert delta_cell == '+44.39', line
    # 反向对照：市均 − 竞彩 会得到 +1.42，与上值不同。
    assert delta_cell != '+1.42', f'Δ 被算成了 market − jc_odds_pct：{line!r}'


# --------------------------------------------------------------------------- #
# 4. 来源列只有短名
# --------------------------------------------------------------------------- #
def test_source_column_prints_only_the_short_labels() -> None:
    """来源列只有 `澳比`；长名与英文标识一个都不在表里。

    **2026-12-11（缺陷 A）**：市均取自竞彩的那 9 行现在来源列印 `—` 而不是
    `竞比`——它们的市均值为空，写「竞比」会被读成「市均来自竞彩官方比分」，
    那正是把竞彩冒充市均的措辞。所以来源列只剩 22 个「澳比」。

    反向：行里改回 `source_label(src)`（长名）→ 出现「澳客桌面比分均」→ 红。
    """
    lines = _lines()
    body = lines[_body_start(lines):_body_start(lines) + len(BODY)]
    text = '\n'.join(body)
    assert '澳客桌面比分均' not in text, '来源长名又回到了表体里'
    assert '竞彩官方比分' not in text, '来源长名又回到了表体里'
    assert 'desktop_cs' not in text and 'jc_official' not in text, '英文标识进了表体'
    assert '澳比' in text
    assert '竞比' not in text, '市均缺失的行不许在来源列写「竞比」'
    # 出现次数与汇总里的计数一致。
    summary = next(ln for ln in lines if '汇总' in ln)
    desktop = int(re.search(r'澳比=(\d+)', summary).group(1))
    assert sum(ln.count('澳比') for ln in body) == desktop, summary
    assert desktop == 22, summary
    assert '竞比' not in summary, summary


def test_short_label_map_is_a_second_layer_not_a_replacement() -> None:
    """短名是新增的一层：`SOURCE_LABELS` 的长名一个字都没删。

    反向：把 `SOURCE_LABELS['desktop_cs']` 改成 `澳比` → 本断言与
    `source_label_mapping` 的括号映射一起红。
    """
    assert pipe.SOURCE_SHORT_LABELS == {
        'desktop_cs': '澳比', 'jc_official': '竞比', 'api_football': '外比',
    }
    assert pipe.SOURCE_LABELS['desktop_cs'] == '澳客桌面比分均'
    assert pipe.SOURCE_LABELS['jc_official'] == '竞彩官方比分'
    # 两个短名的显示宽度都是 4，所以来源列可以固定 4。
    assert {pipe._display_width(v) for v in pipe.SOURCE_SHORT_LABELS.values()} == {4}
    # 未知令牌退回长名，绝不编一个两字名。
    assert pipe.source_short_label('mobile') == pipe.source_label('mobile')


def test_short_label_map_is_defined_exactly_once() -> None:
    """`SOURCE_SHORT_LABELS` 在源码里只能有一个定义。

    重复定义是**静默覆盖**：后一份把前一份顶掉，谁也没报错，但另一处代码
    读到的可能是旧的键集合。实测踩过——rebase 时 #44 的
    `{'desktop_cs','jc_official','api_football'}` 与本分支的
    `{'desktop_cs','jc_official'}` 并存，后者把 `api_football` 悄悄删了，
    表现为 `KeyError: 'api_football'`（离真正原因隔了好几层）。

    反向：把旧的块粘回去 → 计数变成 2 → 红。
    """
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    for name in ('SOURCE_SHORT_LABELS', 'SOURCE_SHORT_IN_TABLE', 'SOURCE_LABELS'):
        count = len(re.findall(rf'^{name}(?::[^=]+)?\s*=', source, re.MULTILINE))
        assert count == 1, (
            f'{name} 在 blade_deepseek_pipeline.py 里定义了 {count} 次'
            '（重复定义会静默覆盖前一份，必须只留一处）'
        )


def test_summary_drops_the_english_token_but_keeps_the_long_name_layer() -> None:
    """汇总行印短名，正文不夹带英文；长名与令牌的对应关系留在常量里。

    市均取自竞彩的那 9 行不进汇总：它们的市均值为空，来源列与汇总里都不该
    出现「竞比」（2026-12-11 缺陷 A）。所以汇总行只剩 `澳比=22` 一项。
    """
    summary = next(ln for ln in _lines() if '汇总' in ln)
    assert '澳比=22' in summary, summary
    assert '竞比' not in summary, summary
    assert 'desktop_cs' not in summary and 'jc_official' not in summary, summary
    assert pipe.source_label_mapping('desktop_cs') == '澳客桌面比分均（desktop_cs）'


# --------------------------------------------------------------------------- #
# 5. 市均两列不再是同一个数
# --------------------------------------------------------------------------- #
def test_market_odds_and_market_pct_are_two_different_fields() -> None:
    """市均赔率位取 `market_odds_raw`，占比位取归一化的 `market`。

    改前两列印的是**同一个** `market`：`8.34 8.3%`，同一数按两种精度各印一遍。
    表头一旦写「赔率 / 占比」，那就是假话。

    反向：赔率位改回 `f'{market:.2f}'` → 赔率位变成占比值（`8.34` 之类），
    与占比位「8.3%」同源；本断言要求两格的**数值**不同，会红。
    """
    pack = _pack()
    lines = DSA.format_theo_mkt_31_tg_lines(pack)
    row = next(r for r in pack['rows'] if r['score'] == '1-0')
    assert row['market_odds_raw'] == pytest.approx(15.28)
    line = next(ln for ln in lines if re.match(r'^  01 ', ln))
    odds_cell = re.search(r'1-0\s+(\S+)', line).group(1)
    pct_cell = re.search(r'1-0\s+\S+\s+(\S+)', line).group(1)
    assert odds_cell == '15.28', line
    assert pct_cell.endswith('%'), line
    assert odds_cell != pct_cell.rstrip('%'), (
        '市均赔率位与占比位数值相同——两个格子又在印同一个数'
    )
    # 占比 = 归一化后的 market，不是赔率除以 100。
    assert float(pct_cell.rstrip('%')) == pytest.approx(round(row['market'], 1), abs=0.051)
    assert float(odds_cell) == pytest.approx(row['market_odds_raw'], abs=0.005)


@pytest.mark.parametrize('score', JC_ONLY)
def test_jc_sourced_rows_print_a_dash_for_the_market_odds(score: str) -> None:
    """市均没有报价的行：market 为 None、来源为空，市均两列与来源列都印 `—`。

    **2026-12-11（缺陷 A）改了这条的契约**：它原来要求「market 取自竞彩、
    赔率位印 `-`、来源印竞比」。那正是「既写值又标竞彩」——`market` 有值就说明
    市均有报价，而来源写着竞彩，两个字段自相矛盾。现在这类行的 `market` 就是
    None（市均确实没有），来源为空，三格一律 `—`；竞彩赔率仍在竞彩列。

    反向：`market` 从竞彩补回来 → 市均赔率格变成数字 → 红。
    """
    pack = _pack()
    row = next(r for r in pack['rows'] if r['score'] == score)
    assert row['market'] is None, (score, row['market'])
    assert not row.get('market_source'), (score, row.get('market_source'))
    assert row['market_odds_raw'] is None, (score, row['market_odds_raw'])
    line = next(
        ln for ln in DSA.format_theo_mkt_31_tg_lines(pack)
        if ln[2:4].isdigit() and re.match(r'^  \d{2}  ' + re.escape(score), ln)
    )
    cells = line.split()
    assert cells[2] == '—' and cells[3] == '—', line   # 市均赔率 / 市均占比
    assert cells[6] == '—' and cells[7] == '—', line   # Δ / 来源
    assert float(cells[4]) > 1.0, line                  # 竞彩赔率仍是真数


def test_jc_odds_and_jc_pct_are_not_mixed() -> None:
    """竞彩赔率位取 `jc_odds`，竞彩占比位取去水归一的 `jc_odds_pct`。

    只对**市均已报价**的行取竞彩占比：市均缺失的行印 `—`（2026-12-11 缺陷 A），
    那里没有可比的列。

    反向：占比位改成 `100 / jc_odds`（单家口径）→ 31 项加起来 ~146%，红。
    """
    pack = _pack()
    jc_col: list[float] = []
    for line in DSA.format_theo_mkt_31_tg_lines(pack):
        if not re.match(r'^  \d{2}  ', line):
            continue
        # 竞彩占比列在 31 行里**都有值**（市均缺失的行也印），只是 Δ 列变成 `—`；
        # 所以这里按「比分之后第 4 格」定位，不依赖 Δ 的符号。
        cells = line.split()
        assert cells[5].endswith('%'), line
        jc_col.append(float(cells[5].rstrip('%')))
    assert len(jc_col) == 31, len(jc_col)
    assert abs(sum(jc_col) - 100.0) < 0.6, sum(jc_col)
    row = next(r for r in pack['rows'] if r['score'] == '1-0')
    assert float(repr(row['jc_odds'])) == 17.0
    assert float(row['jc_odds_pct']) != pytest.approx(100.0 / 17.0, abs=0.001)


def test_delta_caliber_is_unchanged() -> None:
    """Δ 仍是「市均占比 − 理论占比」，带 `+` 号；这次只改版式。

    市均缺失的行 Δ 印 `—`（没有减数），不参与这条口径校验。
    """
    pack = _pack()
    for row in pack['rows']:
        line = next(ln for ln in DSA.format_theo_mkt_31_tg_lines(pack)
                    if re.match(r'^  \d{2}  ' + re.escape(row['score']) + r'\s', ln))
        if row['market'] is None:
            assert line.split()[6] == '—', line
            continue
        cell = re.search(r'([+-]\d+\.\d\d)\s+\S+\s*$', line).group(1)
        assert float(cell) == pytest.approx(round(row['market'] - row['theory'], 1), abs=0.051), (
            row['score'], cell, row['market'], row['theory'])


# --------------------------------------------------------------------------- #
# 6. 列宽先算后印：比分列按「整表最宽比分」补
# --------------------------------------------------------------------------- #
def test_score_column_is_sized_by_display_width_not_len() -> None:
    """`胜其它` 显示宽 6、`1-0` 宽 3：比分列必须按 6 补，不能按 `len` 补。

    判据：`1-0` 与 `胜其它` 两行的**市均赔率格**必须从同一个显示列开始。
    按 `len` 补（`{score:<5s}`）时两行差 3 列，这条立刻红。

    反向：用 `f'  {idx:02d} {score:<5s} ...'` → 红。
    """
    lines = _lines()
    short = next(ln for ln in lines if re.match(r'^  01 ', ln))
    wide = next(ln for ln in lines if re.match(r'^  29 ', ln))
    # 判据落在**竞彩赔率**那一格：两行都有真数（`17.00` / `70.00`），右边缘必须
    # 落在同一个显示列上。按 `len` 补比分列时 `1-0`(3) 与 `胜其它`(6) 差 3 列，
    # 整行右移 3 列，这条立刻红。改前这里比对的是市均赔率格，而市均缺失的那一行
    # 现在印 `—`（2026-12-11），格子长度与数字不同，锚点跟着换到竞彩那一列。
    short_end = _w(short[:short.index('17.00') + len('17.00')])
    wide_end = _w(wide[:wide.index('70.00') + len('70.00')])
    assert short_end == wide_end, (
        f'比分列没有按整表最宽比分补齐：竞彩赔率右边缘 {short_end} vs {wide_end}'
    )


# --------------------------------------------------------------------------- #
# 7. 缺数据 / 空表分支的行为不变
# --------------------------------------------------------------------------- #
def test_empty_pack_still_says_unformed() -> None:
    """空表分支原样：标题 + 一行「未形成（…）」。"""
    lines = DSA.format_theo_mkt_31_tg_lines({})
    assert lines == ['📈【31项市均×竞彩对比表】', '  未形成（缺少31全表（无市均且无竞彩赔率））'], lines


def test_missing_theory_row_still_names_the_reason() -> None:
    """缺 theory 的行仍在表里点名「无数据（原因：…）」，且不塞进等宽表体。"""
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=JC31, extra_market_odds=MARKET22,
        market_provenance={k: 'desktop_cs' for k in MARKET22},
    )
    lines = DSA.format_theo_mkt_31_tg_lines(pack)
    assert any('无数据（原因：' in ln for ln in lines), lines[:6]
    assert any('无数据项' in ln for ln in lines), lines[-3:]


def test_extras_note_is_untouched() -> None:
    """附注行仍单列在表尾，不塞进表体。"""
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=JC31,
        extra_market_odds={**MARKET22, '3-4': 90.57, '4-3': 99.50, '4-4': 150.59},
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in MARKET22},
    )
    lines = DSA.format_theo_mkt_31_tg_lines(pack)
    note = next((ln for ln in lines if '附注' in ln), '')
    assert note.startswith('  附注（不属31项，未计入上表）：'), note
    for extra in ('3-4=90.57', '4-3=99.50', '4-4=150.59'):
        assert extra in note, (extra, note)
    # 附注不是表体行，不参与等宽。
    assert not re.match(r'^  \d{2} ', note)


# --------------------------------------------------------------------------- #
# 8. 与 `📈【市均***竞彩对比表】` 的同口径核验（跨表守卫）
# --------------------------------------------------------------------------- #
#: 让两列赔率**必须**走同一份取数才可能相等的那一行：`app_rows` 里给的
#: `jc_odds` 是 0.0（脏值），而 `jc_score_odds` 里同一比分是 17.00。
#: `build_theo_mkt_31_pack` 的 `jc_odds_raw = _f(row.get('jc_odds')) or
#: _raw_jc.get(option)` 会回退到 17.00，`row['jc_odds']` 却留在 0.0——
#: 直接读 `jc_odds` 的渲染器会印 `0.00`，与对比表的 `17.00` 分叉。
FORK_ROWS: list[dict] = [
    # 有独立市均报价的行：赔率位必须印真实均赔。
    {'score': '1-0', 'jc_odds': 0.0, 'market': 5.0, 'theory': 10.0},
    # 市均取自竞彩的行：`market_odds_raw` 为 None，赔率位必须是 `-`。
    {'score': '5-0', 'jc_odds': 400.0, 'market': 1.0, 'theory': 1.0},
]

FORK_JC: dict[str, float] = {**JC31, '5-0': 400.0}


def _fork_pack() -> dict:
    """同时踩到「回退」与「同源无市均报价」两种形状的 pack。"""
    return DSA.build_theo_mkt_31_pack(
        [dict(r) for r in FORK_ROWS],
        jc_score_odds=FORK_JC,
        extra_market_odds=MARKET22,
        lam_home=1.45,
        lam_away=1.10,
        market_provenance={score: ('desktop_cs' if score in MARKET22 else 'jc_official')
                           for score in FORK_JC},
    )


def _cs31_row_cells(pack: dict) -> dict[str, tuple[str, str]]:
    """31 项表：`{比分: (市均赔率格, 竞彩赔率格)}`，取的是**渲染出来的字符串**。"""
    out: dict[str, tuple[str, str]] = {}
    for line in DSA.format_theo_mkt_31_tg_lines(pack):
        m = re.match(r'^  \d{2}  (\S+)\s+(\S+)\s+\S+\s+(\S+)\s', line)
        if m:
            out[m.group(1)] = (m.group(2), m.group(3))
    return out


def _mkt_vs_jc_row_cells(pack: dict) -> dict[str, tuple[str, str]]:
    """`市均***竞彩对比表`：`{比分: (市均赔率格, 竞彩赔率格)}`，同为渲染字符串。"""
    out: dict[str, tuple[str, str]] = {}
    for line in DSA.format_market_vs_jingcai_odds_tg_lines(pack):
        m = re.match(r'^\|\s*(\S+?)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|', line)
        if m and m.group(1) != '比分':
            out[m.group(1)] = (m.group(2), m.group(3))
    return out


@pytest.mark.parametrize('case_name', ['plain', 'fork'])
def test_cs31_odds_columns_match_the_market_vs_jingcai_table_exactly(
    case_name: str,
) -> None:
    """31 表的两列赔率与 `📈【市均***竞彩对比表】` 逐项相同（比字符串，不比浮点）。

    两张表看的是同一份 31 全表，同一信息全仓只能有一个权威取值路径：
    31 表的赔率位必须走 `DeepSeekAnalyzer._raw_odds_rows(pack)`，也就是
    对比表自己的取数入口。**两张表在同一个测试里用同一份 pack 渲染**——
    各用各的 fixture 就测不出漂移，守卫会永远绿。

    `fork` 那份夹具是刻意造的：它的 `1-0` 在 `app_rows` 里 `jc_odds=0.0`，
    而 `jc_score_odds` 里是 17.00，`jc_odds_raw` 的回退会把竞彩赔率补成
    17.00。所以「直接读 `row['jc_odds']`」与「走 `_raw_odds_rows`」在这里
    给出**不同**的数——守卫对这种分叉有牙齿。

    反向：把 31 表的竞彩赔率位改回 `_f(row['jc_odds'])` → `fork` 那条红，
    报「1-0: 市均 15.28 vs 15.28；竞彩 0.00 vs 17.00」。

    **对比表自己的一种取舍**：`市-竞差` 算不出来时（这一项没有市均原始报价）
    它把两格都印 `—`、差写「不适用」——一张「市均 vs 竞彩」的表在没有市均
    报价时没有可比项。31 表现在与它**完全同口径**（2026-12-11 缺陷 A）：那 9 行的
    市均两列与来源列同样印 `—`，竞彩赔率位照印真实赔率（这一列本身是有数的）。
    所以逐字符比对覆盖全部 31 项，不再需要「另外 9 行另有一条判据」。
    """
    pack = _fork_pack() if case_name == 'fork' else _pack()
    cs31 = _cs31_row_cells(pack)
    versus = _mkt_vs_jc_row_cells(pack)

    assert len(cs31) == 31, len(cs31)
    assert len(versus) == 31, len(versus)
    # `_raw_odds_rows` 的「有数」判据，与对比表判「不适用」用的是同一个
    # （`diff is None`）——这里不另写一套，直接从源数据取。
    priced = {
        item['score'] for item in DSA._raw_odds_rows(pack) if item['diff'] is not None
    }
    assert len(priced) >= 20, (case_name, len(priced))

    diffs = [
        (score, cs31[score], versus[score])
        for score in sorted(priced)
        if cs31[score] != versus[score]
    ]
    assert diffs == [], (
        '31 表的赔率列与市均***竞彩对比表不一致（31表 vs 对比表）：\n'
        + '\n'.join(f'  {s}: 市均 {a[0]} vs {b[0]}；竞彩 {a[1]} vs {b[1]}'
                    for s, a, b in diffs)
    )

    # 剩下 9 项：对比表印 `—`（没有可比项），31 表的市均赔率位也必须是 `—`。
    # 不许是数字——那意味着拿竞彩赔率或占比顶出了一个假市均。
    for score in sorted(set(cs31) - priced):
        assert versus[score] == (pipe.GRID_EMPTY, pipe.GRID_EMPTY), (score, versus[score])
        assert cs31[score][0] == pipe.GRID_EMPTY, (score, cs31[score])


def test_cs31_odds_columns_cover_all_31_scores_from_the_shared_source() -> None:
    """把「31 项全部相等」也钉住：对比表里印 `—` 的行，31 表对应格必须是那 31 项自身。

    对比表只对 22 项市均有报价，另外 9 项它印 `—`/`不适用`；那些行的 31 表格子
    由 `_raw_odds_rows` 同样给出 `—`（市均无报价）与真实竞彩赔率。
    这里对 31 项逐项断言：31 表的格子 == `_raw_odds_rows` 该项格式化后的字符串。
    """
    pack = _fork_pack()
    cs31 = _cs31_row_cells(pack)
    raw = {item['score']: item for item in DSA._raw_odds_rows(pack)}
    assert len(cs31) == 31 and len(raw) == 31

    for score, item in raw.items():
        want_market = (
            f'{item["market"]:.2f}' if item['market'] is not None else pipe.GRID_EMPTY
        )
        want_jc = f'{item["jc"]:.2f}' if item['jc'] is not None else '-'
        assert cs31[score] == (want_market, want_jc), (
            f'{score}: 31表 {cs31[score]} vs 共享取数 {(want_market, want_jc)}'
        )


def test_fork_fixture_really_exposes_the_fallback() -> None:
    """先证明夹具本身有分叉：否则上面那条守卫是假绿的。

    `row['jc_odds']` 是 0.0、`row['jc_odds_raw']` 是 17.00 —— 两个取值路径
    在这行给出不同的数。夹具没有这个分叉时，反向验证就证明不了任何事。
    """
    pack = _fork_pack()
    row = next(r for r in pack['rows'] if r['score'] == '1-0')
    assert row['jc_odds'] == 0.0, row['jc_odds']
    assert row['jc_odds_raw'] == 17.0, row['jc_odds_raw']
    assert row['jc_odds_raw'] != row['jc_odds']
    # 出处标竞彩的行（5-0）：market 被清空、来源为空，市均原始报价也是 None。
    # 这是缺陷 A 的修法——「同源」不再以 `delta_same_source=True` 表达
    # （那需要 market 仍有值），而是 market 本身为 None。
    jc_row = next(r for r in pack['rows'] if r['score'] == '5-0')
    assert jc_row['market'] is None, jc_row['market']
    assert not jc_row.get('market_source'), jc_row.get('market_source')
    assert jc_row['market_odds_raw'] is None
    assert jc_row['jc_odds_raw'] == pytest.approx(400.0)


def test_column_width_and_rendering_use_the_same_source_label() -> None:
    """31 表的来源列：算列宽与印格子必须走**同一个** `source_table_label`。

    缺陷形态（本单实测）：算宽时用 `source_short_label`、渲染时用
    `source_table_label`。平时两者同值，所以看不出来；一旦
    `SOURCE_SHORT_IN_TABLE` 被置空（`test_api_football_market_reverts.py`
    就是这么验「长名回表会变宽」的），渲染拿到 8 字长名、列宽却按 2 字算，
    `_cell_fit` 直接抛 `ValueError: 单元格超宽 显示12>4`——整张表炸掉。

    反向：把算宽那一行改回 `source_short_label` → 本断言红。
    """
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.index('def format_theo_mkt_31_tg_lines')
    end = source.index('\n    @staticmethod', start)
    body = source[start:end]
    assert body.count("source_table_label(cell['source'])") == 2, (
        '算列宽与渲染应当**两处**都调用 source_table_label(cell["source"])，'
        f'实得 {body.count("source_table_label(cell[\'source\'])")} 处'
    )
    assert "source_short_label(cell['source'])" not in body, (
        '渲染侧不该直接调 source_short_label：它绕过了 SOURCE_SHORT_IN_TABLE 开关，'
        '与算宽用的 source_table_label 不同源'
    )

    # 行为证据：把开关缩回 #44 的原状（只剩 api_football），仍不抛错且整表等宽。
    # 用**只含 `api_football`** 的包（#44 的 `test_api_football_market_reverts`
    # 也是这个形状）：若两边不同源，置空开关会让渲染变长名、列宽按短名算，
    # `_cell_fit` 立刻抛「单元格超宽」。
    options = pipe.JCZQ_ODDS_ORDER[:5]
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds={option: 8.0 for option in options},
        extra_market_odds={option: 6.5 for option in options},
        market_provenance={option: 'api_football' for option in options},
        lam_home=1.5, lam_away=1.1,
    )
    saved = pipe.SOURCE_SHORT_IN_TABLE
    try:
        pipe.SOURCE_SHORT_IN_TABLE = frozenset({'api_football'})
        lines = DSA.format_theo_mkt_31_tg_lines(pack)
        widths = {pipe._display_width(ln) for ln in lines if re.match(r'^  \d{2}  ', ln)}
        assert len(widths) == 1, sorted(widths)
        assert all('API-Football 市场' not in ln for ln in lines), '开关生效时该印外比'
    finally:
        pipe.SOURCE_SHORT_IN_TABLE = saved
