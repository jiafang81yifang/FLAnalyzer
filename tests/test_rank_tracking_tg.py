"""视角7「顺位追踪矩阵与拓扑过滤器」接回 TG 的守卫。

缺陷形态（本次修的就是它）：`RankTrackingMatrix.build_tg_view` 渲染得很好，
但 `analyze_match` 里那份文本写了 5 次、只被 `if not _rank_tracking_text` 判空
读过一次，注释写着「改为独立层发送」，发送那半句从来没写。于是这一段
一次都没有出现在 TG 报告里。

四条契约，逐条钉住：

  1. **26 行逐行比对字面量。** 排名 `#N`、位移极差、`π=0.xxx`、Fisher 权重与
     加权最稳序都会随数据变，期望值必须是**手抄的常量**。测试里现算
     （`format(x, '.2f')` 之类）等于用同一套逻辑生成期望值，渲染器改错时
     测试跟着一起错——那是自证，不是守卫。
  2. **15 池必须由 `build_pool31_option_rows` 构造。** `theo_mkt_31_pack` 的行键
     没有 `ibi`，从 pack 反推出来的池会静默改动铁锚/诱饵判定（实测铁锚
     3 个→1 个、诱饵 7 个→10 个）。`test_pack_rows_cannot_rebuild_the_pool`
     把这个反证也钉住，免得哪天有人「顺手」改回反推。
  3. **自成一条消息。** 段前缀 `\\x0c`，与三套比分矩阵、市均前16 同款。
     分页逻辑只有 `_carry_page_breaks` 一份，本段不另写。
  4. **死代码 `RankTrackingMatrix.build_prompt_section` 已删。** 注意
     `tests/test_purged_symbols.py` 的 `PURGED` 里那条同名条目指的是**早已删除的
     模块级同名符号**，与这个类方法同名不同物；那条条目本单一个字都没动。
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app_v84_hermes as app
import blade_deepseek_pipeline as pipe

FIXTURES = ROOT / 'tests' / 'fixtures'
PIPE_PATH = ROOT / 'blade_deepseek_pipeline.py'
APP_PATH = ROOT / 'app_v84_hermes.py'

HOME_LAMBDA = 1.45
AWAY_LAMBDA = 1.10
OU_LINE = 2.5
ASIAN_HANDICAP = -0.5

#: 期望渲染全文，26 行，逐字手抄（不是 `format()` 现算）。
EXPECTED = """🧭【视角7：顺位追踪矩阵与拓扑过滤器】
  (四维顺位越一致=位移极差越小；铁锚=真实通道；诱饵=投毒焦点；奇点=物理极值)
📊【15池多维顺位与位移极差精算表】
  比分   维度一    维度二    维度三    维度四    最大位移差  拓扑相空间特征与判定
         理论顺位  市场顺位  偏差顺位  IBI顺位   (位移极差)
  1-1     #1       #1       #1       #1       0       四维收敛·稳定引力通道(铁锚)
  0-1     #4       #3       #1       #1       3       四维收敛·稳定引力通道(铁锚)
  1-0     #2       #5       #1       #1       4       四维收敛·稳定引力通道(铁锚)
  1-2     #7       #4       #1       #1       6       轻度形变·局部偏移
  0-0     #6       #8       #1       #1       7       轻度形变·局部偏移
  2-2     #8       #7       #1       #1       7       轻度形变·局部偏移
  2-1     #3       #9       #1       #1       8       轻度形变·局部偏移
  0-2     #9       #2       #1       #1       8       轻度形变·局部偏移
  2-0     #5       #11      #1       #1       10      四维撕裂·数据投毒焦点(诱饵)
  3-1     #10      #12      #1       #1       11      四维撕裂·数据投毒焦点(诱饵)
  1-3     #12      #6       #1       #1       11      四维撕裂·数据投毒焦点(诱饵)
  3-2     #13      #10      #1       #1       12      四维撕裂·数据投毒焦点(诱饵)
  2-3     #14      #14      #1       #1       13      四维撕裂·数据投毒焦点(诱饵)
  3-0     #11      #15      #1       #1       14      四维撕裂·数据投毒焦点(诱饵)
  0-3     #15      #13      #1       #1       14      四维撕裂·数据投毒焦点(诱饵)
  平均位移极差=8.53 | 铁锚3个 | 诱饵7个 | 奇点0个
  铁锚: 1-1@0, 1-0@4, 0-1@3｜诱饵: 3-0@14, 0-3@14, 2-3@13, 3-2@12, 3-1@11, 1-3@11, 2-0@10
  【马尔可夫转移拓扑】相邻比分转移矩阵稳态分析:
    吸收态(高稳态概率≈铁锚引力阱): 1-1(π=0.463), 0-1(π=0.160), 1-0(π=0.138)
    瞬态(低稳态概率≈诱饵流动): 0-3(π=0.001), 3-0(π=0.001), 2-3(π=0.001), 3-2(π=0.001), 1-3(π=0.002)
  Fisher权重: 理论50.00%/市场50.00%/偏差0.00%/IBI0.00%｜加权最稳序: 1-1 0-1 1-0"""

#: 15 池顺序（theory 降序，取自真实夹具跑出来的结果，手抄）。
EXPECTED_POOL15 = [
    '1-1', '1-0', '2-1', '0-1', '2-0', '0-0', '1-2', '2-2',
    '0-2', '3-1', '3-0', '1-3', '3-2', '2-3', '0-3',
]

#: 铁锚 / 诱饵名单与顺序（同样手抄，不由 run() 结果反推）。
EXPECTED_ANCHORS = ['1-1', '1-0', '0-1']
EXPECTED_BAITS = ['3-0', '0-3', '2-3', '3-2', '3-1', '1-3', '2-0']


def _fixture_odds() -> tuple[dict[str, Any], dict[str, float]]:
    """真实抓包：市均 25 键 + 竞彩 31 项。与 test_score_matrices 同一条取数路径。"""
    import okooo_mobile_cs as okooo

    text = okooo.decode_okooo_html((FIXTURES / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (FIXTURES / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    return page, jc


@pytest.fixture(scope='module')
def pool15() -> list[dict[str, Any]]:
    """生产同构的 15 池：`build_pool31_option_rows` 造 31 行，按 theory 降序取 15。"""
    page, jc = _fixture_odds()
    rows = app.build_pool31_option_rows(
        [],
        odds_correct_score=page['page_avg'],
        jc_score_odds=jc,
        lam_home=HOME_LAMBDA,
        lam_away=AWAY_LAMBDA,
    )
    return sorted(rows, key=lambda r: -(r.get('theory') or 0))[:15]


@pytest.fixture(scope='module')
def rtm(pool15: list[dict[str, Any]]) -> dict[str, Any]:
    return app.RankTrackingMatrix.run(
        pool15,
        ou_line=OU_LINE,
        asian_handicap=ASIAN_HANDICAP,
        lambda_home=HOME_LAMBDA,
        lambda_away=AWAY_LAMBDA,
    )


# --------------------------------------------------------------------------- #
# 1. 26 行逐行比对
# --------------------------------------------------------------------------- #
def test_perspective7_renders_the_expected_lines(rtm, pool15) -> None:
    """逐行比对字面量。只比长度是假绿：删错行、换顺序都测不出来。

    比对时两侧都 `rstrip()`：精算表是**空格对齐表**，每行尾部补齐到同一
    显示宽度（用户硬约束：每一行显示宽度相等），补齐用的空格不是内容。
    正文内容仍逐字比对；等宽由下面 `test_rank_table_rows_are_equal_width`
    单独钉住。
    """
    lines = app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool15).splitlines()
    assert [ln.rstrip() for ln in lines] == [ln.rstrip() for ln in EXPECTED.splitlines()]


def test_rank_table_rows_are_equal_width(rtm, pool15) -> None:
    """精算表每一行（两行表头 + 15 行数据）显示宽度必须完全相同。

    判据是显示宽度（中文/全角 2 列），**不是** `len`：`#10` 比 `#4` 宽 1 列，
    `轻度形变·局部偏移` 比 `四维撕裂·数据投毒焦点(诱饵)` 窄 6 列，按各自内容
    拼的话同一张表会出现两种行宽（实测 71 / 81），`|` 之外的空格列全散。

    反向：把 `build_tg_view` 的补齐去掉（改回逐行 f-string）→ 本守卫变红。
    """
    lines = app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool15).splitlines()
    body = [ln for ln in lines if _rank_table_row(ln)]
    assert len(body) == 17, f'表体行数不是 2 行表头 + 15 行数据: {len(body)}'
    widths = {_display_width(ln) for ln in body}
    assert len(widths) == 1, f'精算表行宽不唯一: {sorted(widths)}'


def test_rendered_block_is_exactly_26_lines(rtm, pool15) -> None:
    """26 行是信息完整的下限：「轻度形变」是不可省的中间态，不许为凑数砍掉。"""
    text = app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool15)
    assert len(text.splitlines()) == 26


def test_mild_deformation_rows_are_present(rtm, pool15) -> None:
    """五条「轻度形变」必须都在：砍掉它们就有了没有理由的判据盲区。"""
    text = app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool15)
    mild = [ln.split()[0] for ln in text.splitlines() if '轻度形变·局部偏移' in ln]
    assert mild == ['1-2', '0-0', '2-2', '2-1', '0-2'], mild


def test_decorative_rules_and_blank_lines_are_gone(rtm, pool15) -> None:
    """装饰分隔线与空行都不占行：26 行里没有一条纯 `─`、也没有空行。"""
    lines = app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool15).splitlines()
    assert not any(set(ln.strip()) == {'─'} for ln in lines), '装饰分隔线还在'
    assert not any(not ln.strip() for ln in lines), '空行还在'


def test_anchor_and_bait_names_are_pinned(rtm) -> None:
    """铁锚/诱饵的集合与顺序是判据本身，单独钉住，不只靠整段文本兜。"""
    assert [a['Score'] for a in rtm['iron_anchors']] == EXPECTED_ANCHORS
    assert [b['Score'] for b in rtm['toxic_baits']] == EXPECTED_BAITS


def test_pool15_order_is_the_production_one(pool15) -> None:
    assert [r['score'] for r in pool15] == EXPECTED_POOL15


# --------------------------------------------------------------------------- #
# 2. 池必须由 build_pool31_option_rows 构造，不能从 31 全表反推
# --------------------------------------------------------------------------- #
def test_pack_rows_have_no_ibi_so_the_pool_cannot_be_reversed() -> None:
    """反证：pack 行键里没有 `ibi`，反推出来的池不是同一个池。

    `RankTrackingMatrix.run` 读 `ibi`。pack 行缺这一列时它一律取 0.0，
    四个维度塌成三个，IBI 顺位全部并列 → 铁锚从 3 个错成 1 个、诱饵从 7 个错成 10 个。
    算出来但是错的比不出更糟，所以生产路径不许走这条路。
    """
    page, jc = _fixture_odds()
    import okooo_mobile_cs as okooo

    merged = okooo.merge_cs31(page['page_avg'], page['books_avg'], jc)
    rec = {
        # 生产记录存的是**已合并**的 31 键向量 + 出处表，不是 25 键原始页。
        'correct_score_page_avg': merged['scores'],
        'correct_score_books_avg': page['books_avg'],
        'correct_score_jc_official': jc,
        'jc_score_odds': jc,
        'cs31_provenance': merged['provenance'],
    }
    analyzer = pipe.DeepSeekAnalyzer
    provenance = analyzer.resolve_cs31_provenance(rec, {})
    pack = analyzer.build_theo_mkt_31_pack(
        [],
        lam_home=HOME_LAMBDA,
        lam_away=AWAY_LAMBDA,
        jc_score_odds=jc,
        extra_market_odds=analyzer._collect_legal_cs_market_odds(rec, []),
        market_provenance=provenance['provenance'] or None,
        market_provenance_source=provenance['source'] or '',
    )
    assert pack['rows'], 'pack 为空则本反证无意义'
    for row in pack['rows']:
        assert 'ibi' not in row, row

    packed = sorted(pack['rows'], key=lambda r: -(r.get('theory') or 0))[:15]
    wrong = app.RankTrackingMatrix.run(
        packed, ou_line=OU_LINE, asian_handicap=ASIAN_HANDICAP,
        lambda_home=HOME_LAMBDA, lambda_away=AWAY_LAMBDA,
    )
    assert wrong['anchor_scores'] == ['0-1'], 'pack 反推的铁锚集合变了；本反证需同步重算'
    assert len(wrong['bait_scores']) == 10


def test_emit_path_builds_the_pool_from_build_pool31_option_rows() -> None:
    """源码级守卫：发送侧必须用 `build_pool31_option_rows` 造池，不许读 pack。

    只看「有没有调 build_pool31_option_rows」不够——把 `odds_correct_score=`
    改成从 pack 行还原，那个调用还在，守卫会假绿（反证 R4 实测过）。
    所以这里按段落切出视角7 那一段代码（从 `_rank7_lines` 声明到段装配），
    把注释行剔掉后要求它**完全不提 pack**：一旦有人改回反推，`pack` 字样
    必然出现在段内，守卫就红。
    """
    block = _rank7_block(_function_body(APP_PATH.read_text(encoding='utf-8'),
                                        'def emit_pipeline_deepseek_tg_report'))
    assert 'build_pool31_option_rows(' in block
    assert 'odds_correct_score=_rtm7_market or {}' in block
    # 池不许来自 31 全表：pack 本身、以及 pack 行的键名（`market_odds_raw` /
    # `jc_odds_raw` / `theo_mkt_31_pack`）在段内一个都不许出现。
    # 反证 R4：把 odds_correct_score 改成从 pack 行还原 → 本条变红。
    for forbidden in ('theo_mkt_31_pack', 'market_odds_raw', 'jc_odds_raw'):
        assert forbidden not in block, (
            f'视角7 的池不许来自 31 全表（出现 {forbidden}）：pack 行缺 ibi，反推会改判铁锚/诱饵'
        )


def test_rank7_block_is_present_and_non_empty() -> None:
    """上面那条守卫的前提：真的切到了那一段（切不到就等于没守）。"""
    block = _rank7_block(_function_body(APP_PATH.read_text(encoding='utf-8'),
                                        'def emit_pipeline_deepseek_tg_report'))
    assert '_rank7_lines' in block
    assert 'build_tg_view(' in block
    assert 'RankTrackingMatrix.run(' in block


def test_emit_path_does_not_fall_back_to_recomputing_in_the_pipeline() -> None:
    """取不到就不出这一段：pipeline 不反向依赖 RankTrackingMatrix。"""
    source = PIPE_PATH.read_text(encoding='utf-8')
    body = _function_body(source, 'def build_deepseek_only_tg_sections')
    assert 'RankTrackingMatrix' not in body


# --------------------------------------------------------------------------- #
# 3. 自成一条消息（`\x0c`），不另写分页逻辑
# --------------------------------------------------------------------------- #
def test_rank_section_starts_with_a_forced_page_break() -> None:
    """段前缀必须是 `\\x0c`：前 15 行是等宽表，挤在上一条里读者分不清表头归属。"""
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='T',
        rank_tracking_tg_lines=EXPECTED.splitlines(),
        ds_payload={},
    )
    rank = [s for s in sections if '视角7' in s]
    assert len(rank) == 1
    assert rank[0].startswith('\x0c')
    assert rank[0].lstrip('\x0c') == EXPECTED


def test_rank_section_survives_the_real_splitter_as_its_own_message() -> None:
    """交给真正的切分器：视角7 自成一条，表头就是那一页的第一行，26 行完整。"""
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='T',
        rank_tracking_tg_lines=EXPECTED.splitlines(),
        six_market_fact_tg_lines=['🔎【六盘口事实板】', '  亚盘让球=-0.5'],
        ds_payload={},
    )
    report = '\n\n'.join(sections)
    parts = pipe.split_tg_html_preserving_pre(report, 4000)
    heads = [p.splitlines()[0] for p in parts if p.strip()]
    assert '🧭【视角7：顺位追踪矩阵与拓扑过滤器】' in heads
    rank_page = next(p for p in parts if p.startswith('🧭【视角7'))
    # 这一条从标题开始，26 行一行不缺、一行不错序（后续段可以跟在后面，
    # 本段只负责让自己从新消息起头——与市均前16 同款：只有前缀分页符）。
    assert rank_page.splitlines()[:26] == EXPECTED.splitlines()


def test_pipeline_does_not_grow_a_second_pagination_layer() -> None:
    """分页逻辑只有 `_carry_page_breaks` 一份。"""
    source = PIPE_PATH.read_text(encoding='utf-8')
    assert source.count('def _carry_page_breaks') == 1
    assert source.count('def split_tg_html_preserving_pre') == 1


def test_rank_section_name_is_registered_for_boundary_scanning() -> None:
    assert '【视角7：顺位追踪矩阵与拓扑过滤器】' in pipe.DeepSeekAnalyzer.REGISTERED_TG_SECTIONS
    assert '【视角7：顺位追踪矩阵与拓扑过滤器】' not in pipe.DeepSeekAnalyzer.REQUIRED_TG_SECTIONS


def test_absent_lines_produce_no_section_at_all() -> None:
    """取不到就不出这一段——不留空标题、不留占位段。"""
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='T', rank_tracking_tg_lines=[], ds_payload={},
    )
    assert not any('视角7' in s for s in sections)


# --------------------------------------------------------------------------- #
# 4. 死代码 build_prompt_section（类方法）已删
# --------------------------------------------------------------------------- #
def test_class_method_build_prompt_section_is_gone() -> None:
    """零调用点的类方法：`rg -n "build_prompt_section\\("` 曾经只命中 def 本身。"""
    assert 'def build_prompt_section' not in APP_PATH.read_text(encoding='utf-8')
    assert not hasattr(app.RankTrackingMatrix, 'build_prompt_section')


def test_build_tg_view_is_still_the_only_tg_renderer() -> None:
    """删的是死方法，不是整类：同类的 build_tg_view / run 都还在。"""
    assert hasattr(app.RankTrackingMatrix, 'build_tg_view')
    assert hasattr(app.RankTrackingMatrix, 'run')


# --------------------------------------------------------------------------- #
# 5. 三处 run 调用点的处置：两处保留不动，TG 那处接回
# --------------------------------------------------------------------------- #
def test_the_three_run_call_sites_are_accounted_for() -> None:
    """全仓 `RankTrackingMatrix.run(` 恰好 4 处：`analyze_match` 里原有的 3 处不动，
    发送侧新增 1 处（本次接回）。少一处说明有人删了不该删的调用点。"""
    source = APP_PATH.read_text(encoding='utf-8')
    assert source.count('RankTrackingMatrix.run(') == 4

    # 铁锚提权/诱饵降权那处：喂 _gemini_pool15_enriched，保留
    assert '_rtm_result = RankTrackingMatrix.run(' in source
    # Gemini 视角那处：复用 _rtm_result 或按自身池重算，保留
    assert '_gemini_rank_tracking = _rtm_result if' in source
    # analyze_match 的 TG 区段那处（写1读0）保留不动
    assert '_rtm_tg_result = RankTrackingMatrix.run(' in source


def test_emit_side_computes_its_own_rank_tracking_lines() -> None:
    """接回的那处：发送侧自己算一遍，不复用 analyze_match 的局部变量。"""
    source = APP_PATH.read_text(encoding='utf-8')
    body = _function_body(source, 'def emit_pipeline_deepseek_tg_report')
    assert '_rtm7_pool' in body
    assert 'build_tg_view(' in body
    assert '_rank_tracking_text' not in body


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
#: 精算表的表体行：两行表头（`比分`/`理论顺位` 打头）与 `比分 #N #N #N #N` 数据行。
_RANK_ROW_RE = re.compile(r'^ *((比分|理论顺位)(\s|$)|[0-9]-\d(\s|$)|(胜|平|负)其它(\s|$))')


def _rank_table_row(line: str) -> bool:
    """精算表的一行（表头两行 + 数据行），不含段标题与表尾汇总。"""
    text = str(line)
    if not text.strip():
        return False
    return bool(_RANK_ROW_RE.match(text))


def _display_width(text: str) -> int:
    """独立实现的显示宽度：CJK 全角 2 列。**不使用**被测模块的宽度函数。"""
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text))


def _function_body(source: str, def_line: str) -> str:
    """按缩进切出一个顶层函数的正文，避免整份 5 万行源码里做子串断言。"""
    start = source.index(def_line)
    lines = source[start:].splitlines()
    out = [lines[0]]
    for line in lines[1:]:
        if line and not line.startswith((' ', '\t', ')')):
            break
        out.append(line)
    return '\n'.join(out)


def _rank7_block(body: str) -> str:
    """从 emit 函数体里切出视角7 那一段：`_rank7_lines` 声明 → 段装配实参。"""
    start = body.index('_rank7_lines: list[str] = []')
    end = body.index('rank_tracking_tg_lines=_rank7_lines', start)
    return body[start:end + len('rank_tracking_tg_lines=_rank7_lines')]
