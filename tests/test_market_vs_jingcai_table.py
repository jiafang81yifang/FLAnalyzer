"""市均−竞彩（原始赔率差）各段的守卫。

各段全部由同一份 31 全表渲染，但列与口径各不相同：

  📈【市均***竞彩对比表】          31 项逐项 市均 / 竞彩 / 市-竞（原始赔率差）
  市热·胜平负比分矩阵              市热项按三向分列，比分列按 **市均升序**
  市均前15·进球赔率矩阵            市均最低 15 项铺进 0..7+ 八列，等宽对齐

它们与既有的 `📈【31项市均×竞彩对比表】`（概率 + 来源）是**不同的段**。

**`📈【市均***竞彩对比表】` 已按用户要求（2026-12-06）整段从 TG 报告删除。**
渲染器 `format_market_vs_jingcai_odds_tg_lines` 本体保留、装配侧不再挂载：
本文件对它的断言全部是**直调口径校验**（31 行顺序、原始赔率差、市短清单、
缺赔「不适用」、对齐网格），它们是「31 项原始赔率差」这条口径唯一的守卫，
连函数一起删就等于把这条口径的判据一起废掉。装配断言改为反向——报告里
**不许**再出现这一段，同时仍必须含 31 项表、市短比分矩阵与冷热分布段。

旧的 `📊【市短矩阵｜市均隐含 > 竞彩隐含】`（归一化隐含概率差）已按用户要求
整段删除；市短现在只有一处出处：`市短比分矩阵`（赔率差为负，见
`format_short_score_matrix_tg_lines`），守卫在 `tests/test_score_book_terminology.py`。

## 简洁后的形状（本文件按此断言）

* 表格一律走 `build_grid_lines`：严格等宽、`|` 竖直到线；
* 单位只在列头（`市均赔率` / `市-竞差`），格子里只有数字；
* 比分列只列比分（赔率已在本段第一张 31 项表里给过）；
* 表格之外最多一行数据解读。

样本锚（用户给的同一场）：市短 胜8/13 平3/5 负6/13，均市-竞
胜-4.83 / 平-9.29 / 负-3.77，两两比对得分 胜+0/平-2/负+2，
对抗 1/-1/-1，首位对次位比值 1.28，胜负绝对值比值 1.28，落点负。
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
# 同目录的夹具构造器（精确构造市热/市短/边界三组，见 `tests/devig_fixtures.py`）。
_TESTS_DIR = Path(__file__).resolve().parent
if str(_TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(_TESTS_DIR))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    devig_fixtures = importlib.import_module('devig_fixtures')

DSA = pipe.DeepSeekAnalyzer
ALL31 = pipe.JCZQ_ODDS_ORDER
HOME, AWAY = '曼城', '阿森纳'

SAMPLE_MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45, '3-2': 16.82,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '5-0': 80.00, '5-1': 70.00, '5-2': 88.00,
    '胜其它': 47.10,
    '0-0': 18.05, '1-1': 8.05, '2-2': 9.79, '3-3': 21.58, '平其它': 72.49,
    '0-1': 12.84, '0-2': 14.62, '0-3': 21.06, '0-4': 37.63, '0-5': 60.00,
    '1-2': 9.10, '1-3': 13.30, '1-4': 24.29, '1-5': 44.00, '2-3': 14.86, '2-4': 26.95,
    '2-5': 52.00, '负其它': 41.07,
}

SAMPLE_SHORT_DIFF: dict[str, float] = {
    '4-0': -20.77, '4-2': -6.64, '3-0': -5.82, '4-1': -2.54, '1-0': -1.45, '2-0': -0.70,
    '3-1': -0.55, '3-2': -0.18,
    '平其它': -17.51, '0-0': -8.95, '3-3': -1.42,
    '0-4': -12.37, '1-4': -3.71, '2-4': -3.05, '0-3': -1.94, '0-1': -1.16, '0-2': -0.38,
}

SAMPLE_HOT_DIFF: dict[str, float] = {
    '2-1': 0.45, '胜其它': 1.20,
    '1-1': 0.32, '2-2': 0.55,
    '1-2': 0.60, '1-3': 0.85, '2-3': 0.70, '负其它': 1.10,
}


def _jc_from(market: dict[str, float], diffs: dict[str, float]) -> dict[str, float]:
    """旧口径的差值（赔率量纲）→ 竞彩赔率。

    **本文件只用于「31 表原始赔率差」这条展示口径的守卫**（列名 `市-竞差`、
    逐行值 = 市均 − 竞彩、缺赔写「不适用」）。它**不**用来断言市热/市短归属：
    归属已改为去水概率口径（`split_hot_short`），拿原始赔率差的符号去数
    市短就是第二套判据，而且符号正好相反。
    """
    return {score: round(odd - diffs.get(score, 0.0), 2) for score, odd in market.items()}


def _pack(market: dict[str, float], diffs: dict[str, float], **kwargs) -> dict:
    return DSA.build_theo_mkt_31_pack(
        [],
        jc_score_odds=_jc_from(market, diffs),
        extra_market_odds=market,
        lam_home=kwargs.pop('lam_home', 1.45),
        lam_away=kwargs.pop('lam_away', 1.10),
        market_provenance={k: 'desktop_cs' for k in market},
        **kwargs,
    )


def _sample_pack() -> dict:
    return _pack(SAMPLE_MARKET, {**SAMPLE_SHORT_DIFF, **SAMPLE_HOT_DIFF})


def _lines(pack: dict, renderer: str, **kwargs) -> list[str]:
    fn = getattr(DSA, renderer)
    kwargs.setdefault('home', HOME)
    kwargs.setdefault('away', AWAY)
    return list(fn(pack, **kwargs))


def _grid_rows(lines: list[str]) -> list[list[str]]:
    """把网格行拆成 cell（去掉首尾 `|`）。"""
    out = []
    for ln in lines:
        if re.match(r'^\|.*\|$', ln):
            out.append([c.strip() for c in ln.strip('|').split('|')])
    return out


def _cells(lines: list[str], first_col: str) -> list[str]:
    return [row[0] for row in _grid_rows(lines) if row and row[0] == first_col]


# --------------------------------------------------------------------------- #
# 段名与登记
# --------------------------------------------------------------------------- #
def test_new_section_names_are_literal_and_registered() -> None:
    """段名逐字：`***` 是三个半角星号，不是 `×`。

    `市均***竞彩对比表` 的**渲染器**仍在（直调校验口径），但那段本身已按用户
    要求从 TG 报告整段删除。名字**仍留在注册表**里：另一个还没删的段
    （`📊【市均***竞彩对比表】` 市热×竞彩合并表）用的是同一个字面量，
    摘掉登记会把相邻段的边界算到那张合并表里去
    （见 `test_registry_name_kept_only_for_the_live_merged_table`）。

    `市均前15·进球赔率矩阵` 则**已从注册表移除**（用户 2026-12-06 要求整段
    关闭）：它不再出现在正文里，留一个永不出现的段名只会让边界扫描为不存在
    的段切一刀。它原来占的那个边界位置改由 `市热超理论专表` 承担——那才是
    真正切住 `【最终判定】` 的那一刀（实测见 `OPTIONAL_TG_SECTIONS` 注释）。
    """
    assert _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines')[0] == '📈【市均***竞彩对比表】'
    assert _lines(_sample_pack(), 'format_jingcai_hot_wdl_matrix_tg_lines')[0] == '市热·胜平负比分矩阵'
    # 渲染器本体仍在，段名没变（只是不再挂载）。
    assert _lines(_sample_pack(), 'format_market_goal_top_matrix_tg_lines')[0] == '市均前15·进球赔率矩阵'
    assert '市热·胜平负比分矩阵' in DSA.REGISTERED_TG_SECTIONS
    assert '市热·胜平负比分矩阵' not in DSA.REQUIRED_TG_SECTIONS
    assert '市均前15·进球赔率矩阵' not in DSA.REGISTERED_TG_SECTIONS, (
        '整段关闭后不再登记：它永远不会出现在正文里'
    )
    assert '市热超理论专表' in DSA.REGISTERED_TG_SECTIONS, (
        '它接管了 市均前15 原来的边界位置，摘掉会让【最终判定】的判空算错'
    )
    assert '市均***竞彩对比表' not in DSA.REQUIRED_TG_SECTIONS


def test_registry_name_kept_only_for_the_live_merged_table() -> None:
    """登记仍在，是为了**边界**，不是为了那一段：段本身已不输出。

    同名第二段（`📊【市均***竞彩对比表】`，市热×竞彩合并表）仍挂在装配末尾。
    摘掉登记，它就会并进上一段：`市热超理论专表` 明明写「未形成」，却被合并表
    里的数字救成「非空」，缺数据从此不再被认出来。这条反证把那个坏边界钉住。
    """
    assert '市均***竞彩对比表' in DSA.REGISTERED_TG_SECTIONS

    merged = [
        '📊【市均***竞彩对比表】',
        '  比分       市热   竞彩',
        '  1-1    0.126957   5.29',
    ]
    text = '\n'.join([
        '📉【市热超理论专表】', '  未形成（缺市热超理论行）', *merged,
        '🧠【数据分析研判报告】', '  正文',
    ])
    assert DSA._section_is_empty(text, '📉【市热超理论专表】'), (
        '同名合并表没有被当成段边界：摘掉登记就会这样，上一段的「未形成」被吞'
    )

    # 同一个字面量还在别处被按名字定位（不是只有边界判定）：这一段标题本身
    # 就是那段合并表，任何按字面量找段的地方都必须继续找得到它。
    assert '📊【市均***竞彩对比表】' in text


def test_existing_sections_are_untouched() -> None:
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    assert '📈【31项市均×竞彩对比表】' in source
    assert '市均***竞彩对比表' != '市均×竞彩对比表'


def test_asterisks_survive_the_html_renderer() -> None:
    body = '\n'.join(_lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines'))
    out = DSA.format_matrix_dual_prejudge_html(body)
    assert '市均***竞彩对比表' in out, out[:200]
    assert out.count('*') == 3, out.count('*')


# --------------------------------------------------------------------------- #
# 段 1：市均***竞彩对比表
# --------------------------------------------------------------------------- #
def test_31_rows_cover_every_option_in_the_user_order() -> None:
    lines = _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines')
    rows = _grid_rows(lines)
    body = [r[0] for r in rows[1:]]  # 去掉列头
    assert len(body) == 31, len(body)
    assert body == ALL31, body


def test_diff_is_raw_odds_minus_not_implied_probability() -> None:
    """`市-竞差` 列 = 原始赔率差；不是隐含概率差。"""
    lines = _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines')
    rows = _grid_rows(lines)
    header = rows[0]
    assert header == ['比分', '市均赔率', '竞彩赔率', '市-竞差'], header
    row = next(r for r in rows[1:] if r[0] == '1-0')
    market, jc, diff = float(row[1]), float(row[2]), float(row[3])
    assert (market, jc) == (14.55, 16.00)
    assert diff == pytest.approx(market - jc, abs=0.005)
    assert diff == pytest.approx(-1.45, abs=0.005)


def test_short_list_line_has_no_truncation_and_agrees_on_the_count() -> None:
    """列出的项数 == 声称的项数 == `split_hot_short` 的市短项数，且不截断。

    这条**不再**拿「负数行数」当分母：上面的 `市-竞差` 列是**原始赔率差**
    （展示口径），而市短是**去水概率差**（判据口径）。两者符号相反，拿负数
    行数去核市短清单就是用一个口径验另一个口径——那正是要消灭的第二套判据。
    核对对象改为 `split_hot_short(rows)['short']`（全仓唯一判据）。
    """
    pack = _sample_pack()
    lines = _lines(pack, 'format_market_vs_jingcai_odds_tg_lines')
    tail = next(ln for ln in lines if '市短共' in ln)
    claimed = int(re.search(r'市短共(\d+)项', tail).group(1))
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert claimed == len(parts['short']), (claimed, tail)
    assert '名单只在市短比分矩阵' in tail
    assert '...' not in tail and '…' not in tail


GRID_NOT_APPLICABLE = '不适用'


def test_missing_odds_rows_say_delta_not_applicable_and_stay_out_of_short() -> None:
    market = {k: v for k, v in SAMPLE_MARKET.items() if k != '1-0'}
    diffs = {k: v for k, v in {**SAMPLE_SHORT_DIFF, **SAMPLE_HOT_DIFF}.items() if k != '1-0'}
    lines = _lines(_pack(market, diffs), 'format_market_vs_jingcai_odds_tg_lines')
    row = next(r for r in _grid_rows(lines)[1:] if r[0] == '1-0')
    assert GRID_NOT_APPLICABLE in row, row
    assert not any('0.00' == c for c in row[1:]), row
    tail = next(ln for ln in lines if '市短共' in ln)
    assert '1-0' not in tail, tail


def test_whole_table_unformed_when_nothing_is_computable() -> None:
    lines = _lines({}, 'format_market_vs_jingcai_odds_tg_lines')
    assert lines[0] == '📈【市均***竞彩对比表】'
    assert len(lines) == 2 and '未形成' in lines[1], lines


def test_source_and_channel_come_from_the_record_or_dash() -> None:
    lines = _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines')
    caliber = next(ln for ln in lines if ln.startswith(' 口径：'))
    assert '源=—' in caliber and '通道=—' in caliber

    pack = dict(_sample_pack())
    pack['cs_route_used'] = '代理#3'
    pack['correct_score_channel'] = 'okooo_cs'
    caliber = next(ln for ln in _lines(pack, 'format_market_vs_jingcai_odds_tg_lines')
                   if ln.startswith(' 口径：'))
    assert '通道=代理#3' in caliber and '源=okooo_cs' in caliber


def test_team_line_names_both_sides_never_uses_a_placeholder() -> None:
    """队名齐时写 `主队 对 客队`；缺名时写可读标注，**绝不**写「未知 对 未知」。

    用户要求矩阵上方必须能单独看到对战双方，所以这一行不再「缺名就整行省略」：
    缺一半时保留已知那一半，两边都缺时写「队名未形成」，并记日志。
    """
    lines = _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines',
                   home=HOME, away=AWAY)
    assert any(ln.strip() == f'{HOME} 对 {AWAY}' for ln in lines), lines[:4]

    missing = _lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines', home='', away='')
    joined = '\n'.join(missing)
    assert '未知 对 未知' not in joined
    assert '队名未形成' in joined


def test_team_line_never_falls_back_to_the_numeric_match_id() -> None:
    """取不到队名时不得回落成数字赛事号（用户点名的硬约束）。"""
    pack = _sample_pack()
    pack['match_id'] = '1336411'
    lines = _lines(pack, 'format_market_vs_jingcai_odds_tg_lines', home='', away='')
    assert not any('1336411' in ln and ' 对 ' in ln for ln in lines), lines[:4]


def test_numbers_follow_the_record_not_a_constant() -> None:
    """两份不同记录 → 31 行数值必须跟着变。"""
    pack_b = _pack({k: round(v * 1.7, 2) for k, v in SAMPLE_MARKET.items()}, {})
    a = next(r for r in _grid_rows(_lines(_sample_pack(), 'format_market_vs_jingcai_odds_tg_lines'))[1:]
             if r[0] == '2-1')
    b = next(r for r in _grid_rows(_lines(pack_b, 'format_market_vs_jingcai_odds_tg_lines'))[1:]
             if r[0] == '2-1')
    assert a[1] != b[1]
    assert float(b[1]) == pytest.approx(10.11 * 1.7, abs=0.01)


# --------------------------------------------------------------------------- #
# 段 3：市热·胜平负比分矩阵
# --------------------------------------------------------------------------- #
def test_hot_counts_and_rows_match_the_devig_split() -> None:
    """市热矩阵三向计数与成员 = `split_hot_short` 的去水口径切分。"""
    pack = _sample_pack()
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    expected = {'胜': [], '平': [], '负': []}
    for row in parts['hot']:
        expected[row['wdl']].append(row['score'])
    lines = _lines(pack, 'format_jingcai_hot_wdl_matrix_tg_lines')
    counts = {d: len(expected[d]) for d in ('胜', '平', '负')}
    assert f" 计数：胜{counts['胜']} 平{counts['平']} 负{counts['负']}" in '\n'.join(lines)
    by_dir = {r[0]: r for r in _grid_rows(lines)[1:]}
    # 渲染出的三向成员与判据逐项相等（不是另算一份）。
    for group in ('胜', '平', '负'):
        cell = by_dir[f'【{group}】'][2]
        got = set() if cell == '（无）' else set(cell.split(' / '))
        assert got == set(expected[group]), group


def test_hot_score_column_follows_the_shared_score_order() -> None:
    """市热矩阵的比分列按**共用排序规则**（`score_sort_key`）排，不按市均、不按差值。

    原用例钉的是「市均升序」。那是**旧夹具的巧合**：旧市热组（2-1 / 胜其它 /
    1-1 / 2-2 / 1-2 / 1-3 / 2-3 / 负其它）在每个方向内恰好也是市均升序，
    所以两种口径给出同一个序列，用例无法区分它们。

    判据换成去水口径后市热组变成 15 项，那个巧合消失（例如胜向
    `1-0(14.55) / 2-0(18.30) / 3-0(27.18) / 3-1(16.45) / ...` 就不是升序）。
    实现里排序键一直是 `score_sort_key`（另一条守卫
    `test_hot_groups_follow_the_shared_score_order` 也是这么钉的），所以这里
    改成直接核那一条共用规则——**没有放宽**，只是把断言指向真正的判据。
    """
    pack = _sample_pack()
    lines = _lines(pack, 'format_jingcai_hot_wdl_matrix_tg_lines')
    rows = {r['score']: r for r in DSA._raw_odds_rows(pack)}
    for row in _grid_rows(lines)[1:]:
        direction = row[0].strip('【】')
        if row[2] == '（无）':
            assert row[1] == '0'
            continue
        seq = [s.strip() for s in row[2].split('/')]
        assert seq == pipe.sort_scores(seq), (row[0], seq)
        # 组内每一项确实属于该方向。
        assert all(rows[s]['wdl'] == direction for s in seq), (direction, seq)


def test_hot_caliber_line_names_the_devig_definition() -> None:
    """口径行必须写清市热的定义是**去水概率**，且不出现「前15」那种假声明。"""
    text = '\n'.join(_lines(_sample_pack(), 'format_jingcai_hot_wdl_matrix_tg_lines'))
    assert '市均最低前15' not in text, text
    assert '前15' not in text, text
    assert '分桶相对去水差' in text, text
    assert '本档阈值' in text, text
    # 不许再出现旧符号定义（原始赔率差为正）。
    assert '市均−竞彩为正' not in text, text


def test_hot_and_short_are_complementary_and_disjoint() -> None:
    """市热 / 市短 / 边界三者互斥，并集 = 全部有价行（判据是去水概率差）。

    **不拿原始赔率差当分母**：`diff` 是展示口径（原始赔率），判据是 `prob_diff`
    （去水概率差）。两者符号相反，混用就是第二套判据。
    """
    rows = DSA._raw_odds_rows(_sample_pack())
    parts = DSA.split_hot_short(rows)
    short = {r['score'] for r in parts['short']}
    hot = {r['score'] for r in parts['hot']}
    edge = {r['score'] for r in parts['edge']}
    priced = {r['score'] for r in rows if r['prob_diff'] is not None}
    assert not (short & hot)
    assert not (hot & edge) and not (short & edge)
    assert hot | short | edge == priced
    assert len(short) + len(hot) + len(edge) == len(priced)


def test_hot_prints_every_direction_row_even_when_empty() -> None:
    """某个方向一只市热都没有时，那一行照样打印 `0` 与 `（无）`。"""
    hot = ['0-0']
    short = ['1-0', '0-1']
    edge = [o for o in ALL31 if o not in set(hot) | set(short)]
    pack = devig_fixtures.build(
        DSA, ALL31, hot=hot, short=short, edge=edge, market=SAMPLE_MARKET)
    lines = _lines(pack, 'format_jingcai_hot_wdl_matrix_tg_lines')
    assert '未形成' not in '\n'.join(lines), lines
    by_dir = {r[0]: r for r in _grid_rows(lines)[1:]}
    assert by_dir['【胜】'][1] == '0' and by_dir['【胜】'][2] == '（无）', by_dir
    gaps = DSA.hot_matrix_direction_means(pack)
    assert gaps['胜'] is None and gaps['负'] is None and gaps['平'] is not None
    assert gaps['头向'] == '平'
    text = '\n'.join(lines)
    assert '胜—' in text and '负—' in text and '头向【平】' in text


def test_hot_direction_means_use_devig_and_keep_two_decimals() -> None:
    """三向均差等于市热项去水概率差的未舍入均值，报表只留两位，缺向写「—」。"""
    pack = _sample_pack()
    gaps = DSA.hot_matrix_direction_means(pack)
    rows = {row['score']: row for row in DSA._raw_odds_rows(pack)}
    listed = DSA.recognition_lists(pack)['hot']
    for direction in ('胜', '平', '负'):
        values = [
            DSA._row_prob_diff(rows[score]) for score in listed
            if rows[score]['wdl'] == direction and DSA._row_prob_diff(rows[score]) is not None
        ]
        if values:
            assert gaps[direction] == sum(values) / len(values)
        else:
            assert gaps[direction] is None
    text = '\n'.join(_lines(pack, 'format_jingcai_hot_wdl_matrix_tg_lines'))
    for direction in ('胜', '平', '负'):
        value = gaps[direction]
        token = '—' if value is None else f'{value:+.2f}'
        assert f'{direction}{token}' in text
    assert '市均−竞彩' not in text.split('均差：', 1)[1].splitlines()[0]


def test_mean_gap_comparison_uses_the_unrounded_value() -> None:
    """两位小数打成平手时，头向仍跟未舍入原值。"""
    leader, tied = DSA._mean_gap_head({'胜': 0.00449, '平': None, '负': 0.00451})
    assert leader == '负' and tied == []
    line = DSA._hot_matrix_mean_line({'胜': 0.00449, '平': None, '负': 0.00451, '头向': leader, '并列': tied})
    assert '胜+0.00' in line and '负+0.00' in line and '平—' in line
    assert '头向【负】' in line
    tied_leader, tied_dirs = DSA._mean_gap_head({'胜': 0.02, '平': 0.02, '负': None})
    assert tied_leader == '' and tied_dirs == ['胜', '平']


def test_raw_odds_gap_does_not_change_hot_membership_or_means(monkeypatch) -> None:
    """原始赔率差被换成常数时，市热名单和均差都不变。"""
    pack = _sample_pack()
    before_hot = {row['score'] for row in DSA.split_hot_short(DSA._raw_odds_rows(pack))['hot']}
    before = DSA.hot_matrix_direction_means(pack)

    def _raw(row):
        return 9.0

    monkeypatch.setattr(DSA, '_row_diff', staticmethod(_raw))
    after_hot = {row['score'] for row in DSA.split_hot_short(DSA._raw_odds_rows(pack))['hot']}
    after = DSA.hot_matrix_direction_means(pack)
    assert after_hot == before_hot
    assert after['胜'] == before['胜']
    assert after['平'] == before['平']
    assert after['负'] == before['负']
    assert after['头向'] == before['头向']


# --------------------------------------------------------------------------- #
# 段 4：市均前15·进球赔率矩阵
# --------------------------------------------------------------------------- #
def test_goal_grid_cells_match_the_sample_verbatim() -> None:
    text = '\n'.join(_lines(_sample_pack(), 'format_market_goal_top_matrix_tg_lines'))
    for token in ('0-0', '1-0', '2-0', '2-1', '1-1', '0-1', '0-2',
                  '1-2 / 0-3', '9.10/21.06', '18.05', '14.55', '18.30', '10.11', '8.05'):
        assert token in text, (token, text)
    assert '第1页 0-3球' in text and '第2页 4-7+' in text
    for direction in ('胜', '平', '负'):
        rows = [ln for ln in text.splitlines() if ln.lstrip().startswith(f'| 【{direction}】')]
        assert len(rows) == 2, (direction, rows)


def test_goal_mean_row_is_the_true_arithmetic_mean() -> None:
    built = DSA.build_market_goal_top_matrix(_sample_pack())
    means = [page['column_means'] for page in built['pages']]
    assert means[0] == (18.05, 13.70, 13.66, 13.42), means
    assert means[1][:3] == (13.18, 15.84, 21.58), means
    assert means[1][3] is None


def test_goal_mean_row_is_not_mean_divided_by_goal_count() -> None:
    """将来谁把「÷球数」改回来，这条就红。"""
    built = DSA.build_market_goal_top_matrix(_sample_pack())
    means = list(built['pages'][0]['column_means']) + list(built['pages'][1]['column_means'])
    assert means == [18.05, 13.70, 13.66, 13.42, 13.18, 15.84, 21.58, None], means
    divided = [6.02, 13.70, 6.83, 4.47, 3.29, 3.17, 3.60, None]
    assert means != divided, (means, divided)
    assert means[0] == 18.05, means


def test_goal_summary_numbers_match_the_sample() -> None:
    """表格之外那一行必须带齐用户点名的每个数字。"""
    lines = _lines(_sample_pack(), 'format_market_goal_top_matrix_tg_lines')
    summary = next(ln for ln in lines if ln.startswith(' 计数 胜'))
    for token in ('胜5/平4/负6', '入选15', '胜33.33%', '平26.67%', '负40.00%', '最多【负】',
                  '少球6席40.00%', '多球9席60.00%', '主导【多球】',
                  '1-1 8.05', '2球', '少球均赔14.40', '多球均赔14.79'):
        assert token in summary, (token, summary)


def test_goal_low_ball_boundary_is_le_two() -> None:
    assert DSA.MARKET_GOAL_LOW_MAX == 2
    built = DSA.build_market_goal_top_matrix(_sample_pack())
    assert built['low_count'] == 6 and built['high_count'] == 9
    assert built['low_mean'] == pytest.approx(14.40, abs=0.005)
    assert built['high_mean'] == pytest.approx(14.79, abs=0.005)


def test_goal_unpriced_unjudged_items_are_flagged_not_invented() -> None:
    text = '\n'.join(_lines(_sample_pack(), 'format_market_goal_top_matrix_tg_lines'))
    assert '未判定（判据未确认）' in text, text
    for invented in ('胜穿透5', '负穿透3', '大球扎实核9', '少球扎实核5'):
        assert invented not in text, invented


def test_goal_matrix_unformed_without_market_odds() -> None:
    lines = _lines({}, 'format_market_goal_top_matrix_tg_lines')
    assert lines[0] == '市均前15·进球赔率矩阵'
    assert len(lines) == 2 and '未形成' in lines[1]


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
def test_every_section_reaches_the_assembled_report() -> None:
    pack = _sample_pack()
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack},
        heat_tg_lines=['HEATM'],
        home=HOME, away=AWAY,
    ))
    order = [text.find(n) for n in (
        '31项市均×竞彩对比表', '市短比分矩阵',
        '市热·胜平负比分矩阵',
        '【市热·市短分布｜冷门窗口】', 'HEATM',
    )]
    assert all(i >= 0 for i in order), order
    assert order == sorted(order), order
    # 市热矩阵（Δ=市均%−理论%>0）已整段关闭（用户 2026-12-06）：它不在上面这条
    # 顺序里，也不在报告里。上面保留的两段是**另外两段**，不受这次改动影响。
    assert '市热矩阵' not in text
    # 市均前15·进球赔率矩阵同日整段关闭（4b2 装配点已删）：不在序里，也不在报告里。
    # 渲染器本体仍在（下面的直调断言即证），只是不再挂载。
    assert '市均前15·进球赔率矩阵' not in text


def test_removed_section_never_reaches_the_assembled_report() -> None:
    """`📈【市均***竞彩对比表】` 已按用户要求整段删除：报告里一个字都不许有。

    同时钉住三件**不许被连带删掉**的东西：

      * `📈【31项市均×竞彩对比表】` —— 那是另一张表（概率 + 来源）；
      * `市短比分矩阵` 与 `【市热·市短分布｜冷门窗口】` —— 它们与被删段共用
        `split_hot_short` 判据，最容易在「删一段」时被顺手带走；
      * 渲染器直调仍在（上面各条直调断言即证），只是不再挂载。

    反向：把 1b 那一段装配恢复 → 本条的 `not in` 立刻红。
    """
    pack = _sample_pack()
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack},
        heat_tg_lines=['HEATM'],
        home=HOME, away=AWAY,
    ))
    assert '📈【市均***竞彩对比表】' not in text, [
        ln for ln in text.splitlines() if '📈【市均***竞彩对比表】' in ln
    ]
    assert '市均***竞彩对比表' not in text, (
        '这一段是 📈 那张逐项原始赔率表；同名 📊 合并表只在调用方传 '
        'jc_vs_hot_tg_lines 时才出现，本用例没有传'
    )
    assert '31项市均×竞彩对比表' in text, '删错了表：31 项对比表必须保留'
    assert '市短比分矩阵' in text
    assert '【市热·市短分布｜冷门窗口】' in text


def test_removed_section_is_not_rendered_even_when_a_caller_passes_the_lines() -> None:
    """调用方即便还塞 `market_vs_jingcai_tg_lines`，装配也不再读它。

    删段不是「加开关」的另一种写法：入口一并摘掉，旧调用方（或历史 payload
    里的残留键）不可能把这一段重新塞回报告。
    """
    pack = _sample_pack()
    stale = DSA.format_market_vs_jingcai_odds_tg_lines(pack, home=HOME, away=AWAY)
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(pack),
        ds_payload={'theo_mkt_31_pack': pack, 'market_vs_jingcai_tg_lines': stale},
        market_vs_jingcai_tg_lines=stale,
        home=HOME, away=AWAY,
    ))
    assert '📈【市均***竞彩对比表】' not in text
    assert '市均***竞彩对比表' not in text
    assert '市热矩阵' not in text
    assert '市均前15·进球赔率矩阵' not in text


def test_each_new_section_is_its_own_section_boundary() -> None:
    pack = _sample_pack()
    body = '\n'.join(DSA.build_deepseek_only_tg_sections(
        ds_payload={'theo_mkt_31_pack': pack}, home=HOME, away=AWAY,
    ))
    for name in ('市热·胜平负比分矩阵',
                 '【市热·市短分布｜冷门窗口】',
                 '31项市均×竞彩对比表', '市短比分矩阵'):
        assert not DSA._section_is_empty(body, name), name
    # 被删的那一段在正文里不存在，判空必然为真——它不再是「空段」，是「无此段」。
    assert DSA._section_is_empty(body, '市均***竞彩对比表')
    # 市均前15 同样整段关闭：正文里没有它，判空为真；登记项也已换成紧跟在
    # 那个位置上的 `市热超理论专表`（见 OPTIONAL_TG_SECTIONS 的注释）。
    assert DSA._section_is_empty(body, '市均前15·进球赔率矩阵')
    assert '市均前15·进球赔率矩阵' not in DSA.REGISTERED_TG_SECTIONS
