"""矩阵段的「简洁」守卫：布局简洁（结构层）+ 内容简洁（信息层）。

「简洁」在这里是可判定的，不是「看起来短」：

  1. 段内没有纯装饰行（连续 `─`/`=`/`*` 画的分隔线、空行堆叠）；
  2. 同一比分在同一段里不出现两次；
  3. 段内总行数不超过该段的上限（常量写在本文件，改多了必须显式改这里）；
  4. 标题行不重复段名；
  5. 表格之外最多一行数据解读；
  6. 单位在列头，不在每个格子里重复（`均` 不再逐格出现、`@赔率` 不再逐比分出现）。

## 防「过度删减」

`test_user_named_number_anchors_are_all_present` 逐条断言用户点名的每个数字
仍能从装配后的正文里找到。删多了就红——简洁是去冗余，不是去信息。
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
    pipe = importlib.import_module('blade_deepseek_pipeline')
    tgt = importlib.import_module('tg_goal_table')

DSA = pipe.DeepSeekAnalyzer


def _goal_table_sample() -> dict:
    """一份能出全三页的最小 0球~7+ 表数据（`tg_goal_table` 的真实入参形状）。

    七个键都必须是 `{球数列: 值}` 的 dict（`validate_goal_table_data` 的契约），
    「这一档没有数据」用 `'—'` 而不是空串。
    """

    def col(values: tuple[str, ...]) -> dict[str, str]:
        return dict(zip(tgt.COLS, values))

    return {
        'avg': col(('18.05', '13.70', '13.66', '13.42', '8.10', '9.90', '12.30', '9.12')),
        'win_score': col(('—', '1-0', '2-0', '2-1', '3-1', '3-2', '—', '—')),
        'win_odds': col(('—', '15.07', '25.35', '18.92', '16.23', '99.44', '—', '—')),
        'draw_score': col(('0-0', '—', '1-1', '—', '2-2', '—', '3-3', '—')),
        'draw_odds': col(('17.13', '—', '7.81', '—', '16.49', '—', '51.53', '—')),
        'lose_score': col(('—', '0-1', '0-2', '1-2', '1-3', '2-3', '0-4', '2-5')),
        'lose_odds': col(('—', '9.69', '9.41', '12.12', '33.88', '50.31', '54.92', '171.77')),
    }

MARKET = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07, '5-0': 80.0, '5-1': 70.0, '5-2': 88.0,
    '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}
HOT = ['3-2', '1-1', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3', '负其它']
SHORT = ['1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1', '4-2', '胜其它',
         '0-0', '3-3', '平其它', '0-1', '2-4']

#: 每段的「行数上限」（含标题行与解读行）。改多一行就必须改这个常量，
#: 逼着改动者显式承认「这一段变长了」。
MAX_LINES = {
    '市均***竞彩对比表': 40,        # 标题+队名+口径+列头+31行+市短清单
    # 11 行：原 10 行再加一行口径（分桶相对去水差 / 中性 / 缺赔）。这行是判据，不能删。
    '市短比分矩阵': 11,
    # 10 行：口径一行，再加一行三向均差。均差是判据读数，不能并进口径句。
    '市热·胜平负比分矩阵': 10,
    '市均前15·进球赔率矩阵': 30,     # 两页各 10 行网格 + 汇总/口径
    # 10 行：标题+队名抬头+市热行+市热比分+市短行+市短比分+热而非短+短而非热+候选+解读。
    # 比「最简」多三行，两行是**刻意豁免**（见 CONCISE_EXEMPT_LINES），
    # 一行是用户 2026-11-29 要求的「矩阵上方必须有对战球队名称」。
    '【市热·市短分布｜冷门窗口】': 10,
}

#: 豁免于「冗余/长句」判据的行，每条必须写明为什么不是冗余。
CONCISE_EXEMPT_LINES: dict[str, str] = {
    ' 热而非短：': (
        '本段判据「短而非热项数 > 热而非短项数 ⇒ 优先短而非热」的左操作数；'
        '也是冷门候选的上游集合。省掉它读者无法核对结论，且用户版式里显式给出。'
    ),
    ' 短而非热：': (
        '同一判据的右操作数，同为冷门候选的上游。即使差集恰好等于全集也要打印。'
    ),
}


def _is_exempt(line: str) -> bool:
    return any(line.strip().startswith(label.strip()) for label in CONCISE_EXEMPT_LINES)

#: 纯装饰行：只有分隔符/空白，或连续 3 个以上同类画线字符。
_DECOR = re.compile(r'^\s*([─━═—\-=*_~·])\1{2,}\s*$')


def _pack() -> dict:
    jc = dict(MARKET)
    for i, s in enumerate(HOT):
        jc[s] = round(MARKET[s] - (i + 1) * 0.5, 2)
    for i, s in enumerate(SHORT):
        jc[s] = round(MARKET[s] + (i + 1) * 0.5, 2)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=MARKET,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in MARKET},
    )


SECTIONS = {
    '市均***竞彩对比表': lambda p: DSA.format_market_vs_jingcai_odds_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市短比分矩阵': lambda p: DSA.format_short_score_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市热·胜平负比分矩阵': lambda p: DSA.format_jingcai_hot_wdl_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
    '市均前15·进球赔率矩阵': lambda p: DSA.format_market_goal_top_matrix_tg_lines(
        p, home='曼城', away='阿森纳'),
    '【市热·市短分布｜冷门窗口】': lambda p: DSA.format_hot_short_distribution_tg_lines(
        p, home='曼城', away='阿森纳'),
}


# --------------------------------------------------------------------------- #
# 1. 没有装饰行
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_no_decorative_separator_lines(name: str) -> None:
    lines = SECTIONS[name](_pack())
    for ln in lines:
        assert not _DECOR.match(ln), f'{name}: 纯装饰分隔行 {ln!r}'
        # 三个以上连续横线/等号出现在行首也算装饰。
        assert not re.match(r'^\s*[-=─]{3,}', ln), f'{name}: 装饰线 {ln!r}'


@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_no_consecutive_blank_lines(name: str) -> None:
    lines = SECTIONS[name](_pack())
    for prev, cur in zip(lines, lines[1:]):
        assert not (not prev.strip() and not cur.strip()), f'{name}: 空行堆叠'


# --------------------------------------------------------------------------- #
# 2. 同一比分不重复
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', ['市短比分矩阵', '市热·胜平负比分矩阵', '市均***竞彩对比表'])
def test_no_score_appears_twice(name: str) -> None:
    lines = SECTIONS[name](_pack())
    seen: list[str] = []
    for ln in lines:
        if pipe.GRID_SEP in ln:
            # 网格行里只数比分形态的格（`1-0` / `胜其它`），不数数字。
            for token in re.findall(r'\b\d+-\d+\b|(?:胜|平|负)其它', ln):
                seen.append(token)
    dupes = {s for s in seen if seen.count(s) > 1}
    assert not dupes, f'{name}: 同一比分出现多次 {sorted(dupes)}'


# --------------------------------------------------------------------------- #
# 3. 行数上限
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_section_line_count_within_budget(name: str) -> None:
    lines = [ln for ln in SECTIONS[name](_pack()) if ln.strip()]
    budget = MAX_LINES[name]
    assert len(lines) <= budget, (
        f'{name}: {len(lines)} 行超过预算 {budget}。'
        '要么删冗余，要么显式改本文件的 MAX_LINES 并说明理由。'
    )


# --------------------------------------------------------------------------- #
# 4. 标题不重复段名
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_title_line_does_not_repeat_the_section_name(name: str) -> None:
    lines = SECTIONS[name](_pack())
    title = lines[0]
    assert name in title
    # 标题之后的行不许再把段名复述一遍。
    for ln in lines[1:]:
        assert name not in ln, f'{name}: 正文重述段名 {ln!r}'


# --------------------------------------------------------------------------- #
# 5. 表格之外最多一行解读
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name', sorted(SECTIONS))
def test_at_most_one_reading_line_outside_the_grid(name: str) -> None:
    """表格之外的长散文最多两行：一行汇总/口径 + 一行解读。

    判据不能按「行首是不是空格」过滤——解读行本身就以一个空格缩进，
    那样过滤等于把要守的东西先排除掉（实测过一次：整段加长到四行仍是绿的）。

    `CONCISE_EXEMPT_LINES` 里的行不计入：它们是判据的操作数，不是散文。
    """
    lines = [ln for ln in SECTIONS[name](_pack()) if ln.strip()]
    long_prose = [
        ln for ln in lines
        if pipe.GRID_SEP not in ln and len(ln) > 60 and not _is_exempt(ln)
    ]
    assert len(long_prose) <= 2, f'{name}: 表格外长句过多 {long_prose}'


def test_every_exemption_states_a_reason() -> None:
    """豁免必须写清理由，否则这个机制会被用来架空简洁守卫。"""
    for label, reason in CONCISE_EXEMPT_LINES.items():
        assert len(reason.strip()) >= 30, f'{label} 的豁免理由太短：{reason!r}'


def test_exempt_lines_really_exist_and_are_really_the_difference_sets() -> None:
    """豁免的这两行必须真的在输出里，且内容等于真实集合差。

    这条防的是「豁免机制被反向利用」：把豁免登记了、行却悄悄删掉，
    简洁测试就再也不会因为这两行变红。
    """
    lines = SECTIONS['【市热·市短分布｜冷门窗口】'](_pack())
    present = [ln.strip() for ln in lines if _is_exempt(ln)]
    assert len(present) == 2, present

    rows = DSA._raw_odds_rows(_pack())
    parts = DSA.split_hot_short(rows)
    hot = {str(r['score']) for r in parts['hot']}
    short = {str(r['score']) for r in parts['short']}
    only_hot = next(ln for ln in present if ln.startswith('热而非短：')).split('：', 1)[1]
    only_short = next(ln for ln in present if ln.startswith('短而非热：')).split('：', 1)[1]
    # 比分名单只在两张矩阵里各出现一份。这里留的是项数，删掉或改回比分串都会红。
    assert only_hot == f'{len(hot - short)}项', only_hot
    assert only_short == f'{len(short - hot)}项', only_short


# --------------------------------------------------------------------------- #
# 6. 单位在列头，不在格子里
# --------------------------------------------------------------------------- #
def test_goal_grid_does_not_repeat_the_mean_unit_per_cell() -> None:
    lines = DSA.format_market_goal_top_matrix_tg_lines(_pack(), home='曼城', away='阿森纳')
    mean_row = next(ln for ln in lines if ln.startswith('|   均'))
    assert '均18.05' not in mean_row, mean_row
    assert '18.05' in mean_row


def test_short_and_hot_grids_do_not_repeat_odds_per_score() -> None:
    for renderer in ('format_short_score_matrix_tg_lines',
                     'format_jingcai_hot_wdl_matrix_tg_lines'):
        text = '\n'.join(getattr(DSA, renderer)(_pack(), home='曼城', away='阿森纳'))
        assert '@' not in text, f'{renderer}: 比分后仍带 @赔率（31 项表已给过）'


def test_31_table_units_live_in_the_header_only() -> None:
    lines = DSA.format_market_vs_jingcai_odds_tg_lines(_pack(), home='曼城', away='阿森纳')
    header = next(ln for ln in lines if ln.startswith('| 比分'))
    assert '市均赔率' in header and '竞彩赔率' in header and '市-竞差' in header
    for ln in lines:
        if pipe.GRID_SEP in ln and ln.startswith('|') and not ln.startswith('| 比分'):
            assert '赔率' not in ln, f'格子里重复了单位: {ln!r}'


# --------------------------------------------------------------------------- #
# 7. 防过度删减：用户点名的数字锚一个都不能少
# --------------------------------------------------------------------------- #
def test_user_named_number_anchors_are_all_present() -> None:
    pack = _pack()
    # 0球~7+ 表按调用方传入的形状参与装配（真实链路里由
    # `build_goal_table_messages_text` 产出）。显式传一份，让这条用例证明的是
    # **真实出报的那张表**，而不是靠别的段名里的子串凑出 `均赔`。
    goal_table_lines = tgt.build_goal_table_messages_text(_goal_table_sample())
    body = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack},
        goal_table_tg_lines=goal_table_lines,
        heat_tg_lines=['HEATM'],
        home='曼城', away='阿森纳',
    ))
    # 31 项全表：31 个比分都要在。
    for score in MARKET:
        assert score in body, f'缺比分 {score}'
    # 市短项数与列全：原先这条钉的是 `市均***竞彩对比表` 段尾那句
    # `市短共N项：…`。那一段已按用户要求整段删除（2026-12-06），所以改钉
    # `市短比分矩阵` 的三行网格——它是报告里剩下的市短唯一出处：
    # 每行 `【方向】| n/总数 | 均市-竞 | 比分清单`，项数必须等于清单长度。
    # 边界取**下一段**（`市热·胜平负比分矩阵`），不能再取 `🔥【市热矩阵`——
    # 那一段已按用户要求关闭（2026-12-06），拿它当哨兵会让本块一直吃到报告末尾，
    # 把市热·胜平负那三行也数进来（6 行而不是 3 行）。
    # 市短比分矩阵已停发：项数与网格改在渲染器直调上核对，装配正文不再出现该表。
    assert not any(ln.strip().startswith('市短比分矩阵') for ln in body.splitlines())
    short_lines = DSA.format_short_score_matrix_tg_lines(pack, home='曼城', away='阿森纳')
    short_rows = [
        ln for ln in short_lines
        if re.match(r'^\|【(胜|平|负)】', ln)
    ]
    assert len(short_rows) == 3, short_rows
    counted = 0
    for ln in short_rows:
        cells = [c.strip() for c in ln.strip('|').split('|')]
        listed = [s for s in cells[3].split('/') if s.strip() and s.strip() != '（无）']
        n = int(cells[1].split('/')[0])
        assert n == len(listed), (cells, listed)
        counted += n
    assert counted > 0, '市短比分矩阵一行都没数出比分'
    # 三向计数、均市-竞（**只有这两项测量值**）。
    #
    # 原先这里还钉着 `对次位` / `得分胜` / `对抗`——那是 `decide_market_shape` 与
    # `score_market_pairwise` 两个函数算出的「形态 / 落点 / 两两比对得分 / 对抗」。
    # 用户 2026-12-04 决定只保留研判引擎第五步那套博弈定性标签，这三个
    # token 随那两个函数一起删除，所以它们**不该**再出现在正文里。
    short_text = '\n'.join(short_lines)
    for token in ('/13', '/5', '均市-竞'):
        assert token in short_text, token
    # 用户 2026-12-10 逐字给定的两张目录清单里含「偏中低常规/中高对抗」——
    # 那里的「对抗」是**层级定性**的一个字，不是被删掉的 `score_market_pairwise`
    # 对抗得分字段。所以先剥掉这两行用户原文，再查遗留；不剥就是拿用户点名的
    # 文本去撞禁词，守卫会永远红。
    import score_discrimination_report as _sdr

    body_without_user_catalog = body.replace(_sdr.SHORT_MATRIX_TEXT, '').replace(
        _sdr.HOT_MATRIX_TEXT, '')
    # 「层级」列的值也逐字取自用户原文（`偏中低常规/中高对抗` 等），同样要剥。
    for _tag in _sdr.LAYER_TAGS.values():
        body_without_user_catalog = body_without_user_catalog.replace(_tag, '')
    for gone in ('对次位', '得分胜', '对抗', '形态', '落点'):
        assert gone not in body_without_user_catalog, (
            f'{gone} 应随 decide_market_shape/score_market_pairwise 删除')
    # 少球/多球均值与占比、15 项入选、均赔 —— 这些数字锚原本只由
    # `市均前15·进球赔率矩阵` 那一段提供。该段已按用户 2026-12-06 的要求整段
    # 关闭（4b2 装配点已删），所以它们**不该**再出现在装配后的正文里；
    # 但渲染器本体保留（口径定义），锚点改由它的直调输出守住——数字没被删，
    # 只是不再进报告。
    assert '少球' not in body and '入选' not in body, '这一段应已整段关闭'
    goal_top = '\n'.join(DSA.format_market_goal_top_matrix_tg_lines(
        pack, home='曼城', away='阿森纳'))
    for token in ('少球', '多球', '均赔', '入选'):
        assert token in goal_top, f'渲染器本体丢了用户点名的数字锚: {token}'
