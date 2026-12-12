"""r14 实机日志的两条「自相打脸」：六盘口判据口径，与市场来源计数。

用户 r14 连跑 22 场，每场都同时出现：

    📱 [澳客手机·六盘口矛盾] 未抓到六盘口，未做矛盾检测（原因 okooo_six_market_incomplete）
         ｜三根标量水位线在场（来自竞彩/桌面页），手机六盘口公司行包不可用，两者判据不同
    📱 [手机亚指/大小球] 亚指=8 大小球=8 大小球时间线=0
    🔁 [水位] mid=1335615 六盘口水位已齐

    ✅ [澳客比分] 市均可用 channel=okooo_cs books=25 jc=31 route=直连
    🌍 [市场主源] API-Football 波胆 28 项 ｜澳客补 0 项
    🧾 [市场来源] 外比 28 项 / 澳比 0 项 / 竞比 0 项

两处都是**同一份数据被两套判据分别读**，不是两份数据打架：

A. 六盘口：`[澳客手机·六盘口矛盾]` 读的是**公司行包**
   （`six_market_mobile.block_reason`，即三页公司行有没有抓齐）；
   `[水位]` 读的是**三根标量线**（`asian_handicap` / `ou_line` / `odds_1x2`，
   可由竞彩 oddsData / 桌面页 / 手机公司盘众数补齐）。包不可用 + 标量线齐
   是合法组合，但两句并列就被读成「未抓到」与「已齐」自相否定。

B. 市场来源：`[澳客比分] books=25 jc=31` 读的是**抓取结果**，
   `[市场来源]` 读的是 `rec['cs31_counts']`——那三个键只有
   API-Football 合并**成功**那条分支写，没合并时 `.get(..., 0)` 把「没记录」
   印成「0 项」。同一场另一条路径 `jc` 读 `correct_score_jc_official`、
   自愈条件读 `jc_score_odds`，于是 `jc=31` 与 `jc=0` 交替出现。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
okooo = importlib.import_module('okooo_mobile_cs')
pipe = importlib.import_module('blade_deepseek_pipeline')

DA = pipe.DeepSeekAnalyzer
FIXTURES = ROOT / 'tests' / 'fixtures'


def _merged_fixture() -> tuple[dict, dict, dict]:
    """真实抓包：澳客市均 25 项 + 竞彩官方 31 项。"""
    text = okooo.decode_okooo_html((FIXTURES / 'okooo_desktop_cs_1347776.html').read_bytes())
    parsed = okooo._parse_cs_datatable(text)
    jc_html = (FIXTURES / 'okooo_jczq_oddsdata_20slots.html').read_text(
        encoding='utf-8', errors='ignore')
    jc = okooo.parse_jczq_score_odds(jc_html, '1347776')['odds']
    assert len(jc) == 31, len(jc)
    return parsed, jc, okooo.merge_cs31(parsed['page_avg'], parsed['books_avg'], jc)


def _okooo_only_record() -> dict:
    """没有 API-Football 合并时的记录形状（r14 里 `澳客补 0 项` 的那一场）。"""
    parsed, jc, merged = _merged_fixture()
    return {
        'correct_score_page_avg': merged['scores'],
        'correct_score_books_avg': parsed['books_avg'],
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
        'cs31_provenance': merged['provenance'],
        'cs31_counts': merged['counts'],
        'odds_correct_score': merged['scores'],
    }


# --------------------------------------------------------------------------- #
# A. 公司行包不可用 + 三根标量水位线齐：两行不许互相否定
# --------------------------------------------------------------------------- #
def _unavailable_board_record() -> dict:
    """r14 现场形状：公司行包 block_reason，三根标量线分别由竞彩/桌面页补齐。"""
    return {
        'asian_handicap': -0.75,
        'ou_line': 2.25,
        'odds_1x2': {'Home': 2.05, 'Draw': 3.40, 'Away': 3.60},
        'six_market_mobile': {
            'available': False,
            'channel': 'mobile',
            'block_reason': 'okooo_six_market_incomplete',
            'missing': ['asian_handicap', 'ou_line', 'odds_1x2'],
        },
    }


def test_case_a_first_line_never_denies_the_waters_it_reports() -> None:
    """用例 A 前半：不可用那行只说公司行包，不再写「未抓到六盘口」。"""
    rec = _unavailable_board_record()
    status = app._six_market_contradiction_status(rec, [])
    assert status['detected'] is False and status['waters_present'] is True
    line = app._six_market_contradiction_line(status)

    assert '公司行包不可用' in line, line
    assert '仅有标量水位' in line, line
    assert '不做矛盾检测' in line, line
    assert 'okooo_six_market_incomplete' in line, line
    # 这两句正是互相否定的来源，必须消失。
    assert '未抓到六盘口' not in line, line
    assert '0条' not in line, line


def test_case_a_water_line_names_which_layer_is_ready() -> None:
    """用例 A 后半：`[水位]` 齐了就照实说齐，但点名「公司行包未取到」。"""
    rec = _unavailable_board_record()
    line = app._water_ready_line(rec, '1335615')
    assert '三根标量水位线已齐' in line, line
    assert '公司行包未取到' in line, line
    # 旧文案「六盘口水位已齐」在公司行包不可用时会把整个六盘口说成齐了。
    assert '六盘口水位已齐' not in line, line


def test_case_a_two_lines_together_do_not_negate_each_other() -> None:
    """把两行放在一起看：一行说包不可用，一行说标量线齐——两句各自成立。"""
    rec = _unavailable_board_record()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print(app._six_market_contradiction_line(app._six_market_contradiction_status(rec, [])))
        print(app._water_ready_line(rec, '1335615'))
    out = buf.getvalue()
    assert '未抓到六盘口' not in out, out
    assert '公司行包不可用' in out and '三根标量水位线已齐' in out, out


def test_case_a_healthy_board_still_says_the_old_ready_wording() -> None:
    """反向：公司行包真齐时 `[水位]` 仍是原来那一句（修法不许改掉正常路径）。"""
    rec = {
        'asian_handicap': -0.75, 'ou_line': 2.25, 'odds_1x2': {'Home': 1.9},
        'six_market_mobile': {
            'available': True,
            'asian_handicap': -0.75, 'ou_line': 2.25,
            'odds_1x2': {'Home': 1.9}, 'jc_handicap': -1,
            'total_goals_odds': {'2': 3.4}, 'htft_odds': {'胜胜': 3.2},
        },
    }
    assert app._water_ready_line(rec, '1') == '      [水位] mid=1 六盘口水位已齐'


def test_case_a_waters_absent_does_not_claim_a_layer_is_ready() -> None:
    """三根线也缺时不能说「仅有标量水位」。"""
    rec = {'six_market_mobile': {'available': False, 'block_reason': 'x'}}
    line = app._six_market_contradiction_line(
        app._six_market_contradiction_status(rec, []))
    assert '标量水位同样不足' in line, line
    assert '仅有标量水位' not in line, line


# --------------------------------------------------------------------------- #
# B. 澳客 25 项市均 + 竞彩 31 项进包：澳比/竞比不许为 0
# --------------------------------------------------------------------------- #
def test_case_b_counts_read_the_real_bag_not_a_missing_key() -> None:
    """用例 B：真实抓包里澳客 22 项进了 31 表，那 9 项竞彩**不进市均来源**。

    2026-12-11（缺陷 A）之后：`竞比` 不再出现在来源计数里——它曾经表示
    「这一行的 market 取自竞彩」，而那正是「既写值又标竞彩」，已取消。
    市均覆盖 22 项，另 9 项在 31 表里市均两列是 `—`。
    """
    rec = _okooo_only_record()
    counts = app._cs31_report_counts(rec)
    assert counts['desktop_cs'] == 22, counts
    assert counts['jc_official'] == 0, counts
    assert counts['api_football'] == 0, counts
    assert sum(counts.values()) == 22, counts

    line = app._market_source_line(rec)
    assert '澳比 22 项' in line, line
    assert '澳比 0 项' not in line, line
    # 零项来源不再印：`竞比 0 项` 会被读成「竞彩一项都没抓到」。
    assert '竞比' not in line, line


def test_case_b_missing_counts_key_does_not_become_zero_items() -> None:
    """`cs31_counts` 没被写过（没走 API-Football 合并）时按出处表现算，不印 0。"""
    rec = _okooo_only_record()
    rec.pop('cs31_counts')
    line = app._market_source_line(rec)
    assert '澳比 22 项' in line, line


def test_case_b_no_provenance_says_unrecorded_instead_of_zero() -> None:
    """两者都缺时只能说「未记录」——绝不补三个 0。"""
    line = app._market_source_line({})
    assert '未记录' in line, line
    for bogus in ('外比 0 项', '澳比 0 项', '竞比 0 项'):
        assert bogus not in line, line


def test_case_b_matches_the_rendered_31_table_summary() -> None:
    """日志这一行必须与 31 表汇总行同源：两处各写一份迟早给出两个答案。"""
    parsed, jc, merged = _merged_fixture()
    api = {k: 9.9 for k in pipe.JCZQ_ALL_OPTIONS if '其它' not in k}
    market, prov, _filled = app.api_football_merge_market_primary(
        api, merged['scores'], bookmaker='B', fallback_provenance=merged['provenance'])
    rec = {
        'odds_correct_score': market,
        'cs31_provenance': prov,
        'correct_score_page_avg': merged['scores'],
        'correct_score_books_avg': parsed['books_avg'],
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
    }
    pack = DA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        market_provenance=prov, lam_home=1.5, lam_away=1.1,
    )
    summary = next(ln for ln in DA.format_theo_mkt_31_tg_lines(pack) if '汇总' in ln)
    line = app._market_source_line(rec)
    # 两处同源：**真有**的来源，日志那一行写「外比 N 项」，31 表汇总写「外比=N」。
    # 2026-12-11（缺陷 A）之后 `竞比` 不再出现在这两个面（market 不再由竞彩补），
    # 所以这里只比真实存在的来源，不要求印「某比 0 项」。
    for label, key in (('外比', 'api_football'), ('澳比', 'desktop_cs')):
        count = pack['cs31_counts'].get(key, 0)
        if count:
            assert f'{label} {count} 项' in line, (line, summary)
            assert f'{label}={count}' in summary, summary
        else:
            assert f'{label} 0 项' not in line, (line, summary)
    assert '竞比' not in line, line
    assert '竞比' not in summary, summary


# --------------------------------------------------------------------------- #
# C. jc 计数在两条路径上一致
# --------------------------------------------------------------------------- #
def test_case_c_jc_count_is_one_reading_across_both_landings() -> None:
    """两个落点只有一份有值时，`jc=` 也必须报那一份，不许一个 31、一个 0。"""
    jc31 = {o: 8.0 for o in pipe.JCZQ_ALL_OPTIONS}
    # 成功路径写整份 31 项，闸门只写 jc_score_odds 的一部分
    assert app._jc31_count({'correct_score_jc_official': dict(jc31)}) == 31
    assert app._jc31_count({'jc_score_odds': {'1-0': 5.0, '2-1': 7.0}}) == 2
    # 两个落点同值时不会翻倍：它们是同一批赔率。
    assert app._jc31_count(
        {'correct_score_jc_official': dict(jc31), 'jc_score_odds': dict(jc31)}) == 31
    assert app._jc31_count({}) == 0


def test_case_c_the_success_log_and_the_self_heal_condition_agree() -> None:
    """真实抓包：`[澳客比分] jc=` 与自愈判据读同一个数。"""
    _parsed, jc, _merged = _merged_fixture()
    rec = {'correct_score_jc_official': dict(jc), 'jc_score_odds': dict(jc)}
    assert app._jc31_count(rec) == 31
    # 自愈条件写的是 `_jc31_count(rec) < 31`，31 项齐时不得进入。
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert '_jc_now = _jc31_count(rec)' in source
    assert "len(rec.get('jc_score_odds') or {})" not in source
    # `[澳客比分]` 那行也走同一个计数器。
    assert 'f"jc={_jc31_count(result)} "' in source


def test_case_c_jc_count_ignores_non_dict_landings() -> None:
    """非 dict（旧记录/空串）按「没有」处理，不抛异常也不编数。"""
    assert app._jc31_count({'correct_score_jc_official': None}) == 0
    assert app._jc31_count({'correct_score_jc_official': ''}) == 0
    assert app._jc31_count({'jc_score_odds': []}) == 0


# --------------------------------------------------------------------------- #
# D. 遍历顺序与建表器同一个常量；日志侧的计数器不允许留第二套
# --------------------------------------------------------------------------- #
def test_case_d_report_counts_use_the_table_body_order() -> None:
    """`_cs31_report_counts` 遍历的顺序必须**逐项等于**建表器那一份 31 项。

    顺序不同时 `labels` 的覆盖顺序与 31 表的行序不一致，来源列迟早错位。
    三个「其它」桶在末尾这一点也要钉住（它们在 `labels` 里最容易落错位）。
    """
    order = tuple(app._cs31_option_order())
    assert order == tuple(pipe.JCZQ_ALL_OPTIONS), (
        '报告侧 31 项顺序与建表器不同：'
        f'{order} != {tuple(pipe.JCZQ_ALL_OPTIONS)}'
    )
    assert order[-3:] == ('胜其它', '平其它', '负其它'), order[-3:]
    assert len(order) == 31 and len(set(order)) == 31, order


def test_case_d_report_counts_labels_follow_that_order() -> None:
    """真跑一次：每一项按建表顺序被判出处，计数落在正确的标签名下。"""
    _parsed, _jc, merged = _merged_fixture()
    rec = _okooo_only_record()
    counts = app._cs31_report_counts(rec)

    # 2026-12-11（缺陷 A）：market 不再由竞彩补，所以报告来源计数只数**市均
    # 真有报价**的 22 项；那 9 项在 31 表里市均两列是 `—`，不属任何来源。
    # （`merged['counts']` 仍是抓取层的合并事实 22+9，两者故意不同：一个是
    # 「抓取时谁给了这几项」，一个是「报告里 market 列真有值的有几项」。）
    assert counts['desktop_cs'] == merged['counts']['desktop_cs'] == 22, counts
    assert counts['jc_official'] == 0, counts
    assert sum(counts.values()) == 22, counts

    # 逐项判出处：竞彩补位的 9 项就是市均向量里没有的那 9 项，两者互补、不重叠。
    jc_src = {o for o, src in merged['provenance'].items() if src == 'jc_official'}
    assert len(jc_src) == 9, jc_src
    assert not (jc_src & set(rec['correct_score_books_avg'])), (
        '竞彩补位项不该同时出现在市均 25 键里', jc_src & set(rec['correct_score_books_avg'])
    )
    # 遍历顺序 = 建表顺序：补位项按表序出现，最后三项正是三个「其它」桶。
    jc_in_table_order = [o for o in pipe.JCZQ_ALL_OPTIONS if o in jc_src]
    assert set(jc_in_table_order) == jc_src, (jc_in_table_order, jc_src)
    assert jc_in_table_order[-3:] == ['胜其它', '平其它', '负其它'], jc_in_table_order


def test_case_d_no_second_log_side_counter_is_left_dead() -> None:
    """日志侧的来源计数只许有一个入口：不许再留一套零调用点的「数法」。

    这一轮修的就是「同一份数据多个读法」。`_cs31_source_counts` 是被调用的
    底层；`_cs31_report_counts` 是唯一读记录的那一份。再出现一个同层函数
    （例如按 `cs31_counts` 直接读的那种）就是第四条口径。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert 'def _cs31_counts_from_record' not in source
    assert source.count('def _cs31_report_counts') == 1
    assert source.count('def _cs31_source_counts') == 1
    # 文档里指向的那个函数必须真的存在（注释不许指向不存在的名字）。
    assert '_cs31_counts_from_record' not in source

