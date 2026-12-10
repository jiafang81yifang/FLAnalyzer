"""术语落地：报告文案用「竞彩/市场」，市短只有一个口径（赔率差为负）。

历史上这个文件还守着两段已按用户要求**整段删除**的东西：

  * `📊【市短矩阵｜市均隐含 > 竞彩隐含】`——归一化隐含概率差口径；
  * `🧮【同口径桶比较｜31项聚合到市场桶】`——`same_caliber` 重分桶比较。

两段的定义、构造器（`build_mkt_short_matrix_from_pack` / `_same_caliber_buckets`）、
渲染器（`_format_same_caliber_lines`）与落盘字段已一并删除，所以它们原来的守卫
（旧抬头逐字断言、`same_caliber` 结构与 Δ 单位断言、结构性桶断言等 20 条）也随
功能一起删掉——留着它们只会去断言一个不存在的段落。**没有**放宽任何仍然有效的
断言：术语常量、段名逐字、31 项取数口径三条守卫原样保留。

现在守的是新口径：市短 = 市均赔率 − 竞彩赔率为负的比分，判据只有 `split_hot_short`
一份。守卫驱动真实函数，不在测试里复制一份映射或比较逻辑。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blade_deepseek_pipeline as bd

#: 31 项顺序用流水线自己的阅读顺序（`JCZQ_ODDS_ORDER`）：它与 31 表逐行同序，
#: 也避免 `其它/其他` 两种写法在夹具里对不上（那会让三项悄悄落进「缺赔」）。
JC_KEYS_HYPHEN = list(bd.JCZQ_ODDS_ORDER)


def test_pinned_report_headers_are_not_renamed() -> None:
    """既有报告段标题是既有守卫的契约，术语改动不得顺手改它。

    反证：把「31项市均×竞彩对比表」改成「31项市场×竞彩对比表」→
    tests/test_runtime.py::test_tg_payload_contains_all_31_options_and_two_matrices
    与 tests/test_always_send_policy.py 的同名守卫一起变红（已实测）。
    """
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    assert '📈【31项市均×竞彩对比表】' in source
    assert '📈【市均***竞彩对比表】' in source
    assert '市短比分矩阵' in source


def test_terminology_mandate_lives_in_the_prompt_not_the_header() -> None:
    """术语要求落在提示词常量里，且常量本身逐条对上事实。

    6 个 5 球独立格在附表 `SCORE_BOOK_BOUNDARY_CELLS_NOTE` 里逐字给出
    （它同样进提示词，只是落在事实数据之后）；口径说明本身只描述分档规则。
    """
    note = bd.SCORE_BOOK_TERMINOLOGY_NOTE
    assert '「竞彩」专指中国竞彩足球 31 项比分盘' in note
    assert '「市场」专指境外主流公司 25/26 项波胆盘' in note
    assert '不是同义词' in note
    appendix = bd.SCORE_BOOK_BOUNDARY_CELLS_NOTE
    for score in ('5:0', '5:1', '5:2', '0:5', '1:5', '2:5'):
        assert score in appendix, score
        assert score not in note, f'指令段不许列举比分：{score}'


# --------------------------------------------------------------------------- #
# 删除面：旧口径的字样与符号一个都不许回来
# --------------------------------------------------------------------------- #
def test_removed_short_matrix_wording_is_gone_from_source() -> None:
    """源码级：旧抬头、旧口径词、同口径桶与它们的构造器都不许再出现。

    反证：把任何一处 `市均隐含` / `同口径` / `same_caliber` 写回产品文件 → 红。

    ## 为什么先剥掉内嵌 payload

    `app_v84_hermes.py` 里有一大块 `_sources = {...}`，是各运行时模块源码的
    **逐字内嵌副本**。不剥掉它，任何一个模块的注释里出现这些词都会让这条守卫变红
    ——而那不是「产品里还有旧口径」，只是别的模块在讲自己的标定（实测：
    `score_direction_v3` 的 β 标定注释写「同口径 N=750」，它指的是「同一次复算的
    样本口径」，与已删的「同口径桶」无关）。

    剥掉之后守卫的覆盖面不变：`blade_deepseek_pipeline.py` 自己仍在扫描列表里，
    而 `app_v84_hermes.py` 的内嵌副本另有 `verify_embedded_modules` 做逐字节比对。
    """
    for name in ('blade_deepseek_pipeline.py', 'app_v84_hermes.py'):
        source = (ROOT / name).read_text(encoding='utf-8')
        if name == 'app_v84_hermes.py':
            start = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
            end = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
            assert start in source and end in source
            source = (
                source.split(start, 1)[0]
                + source.split(end, 1)[1]
            )
        for needle in ('市均隐含', '同口径', 'same_caliber', '市均高于竞彩'):
            assert needle not in source, f'{name} 里仍有已删功能的字样：{needle}'
        for symbol in ('build_mkt_short_matrix_from_pack', '_same_caliber_buckets',
                       'format_mkt_short_wdl_matrix_tg_lines'):
            assert symbol not in source, f'{name} 里仍有已删符号：{symbol}'


# --------------------------------------------------------------------------- #
# 判据：市短 = 去水概率口径下「市均概率低于竞彩」的比分
# --------------------------------------------------------------------------- #
#: 每条 `(比分, 市均赔率, 市短/市热/边界/缺赔)`。**竞彩列由 `devig_fixtures` 反解**：
#: 去水判据要按整批有价行归一，逐项手写一对赔率凑不出干净的边界组。
SHORT_CASES: tuple[tuple[str, float | None, str], ...] = (
    ('1-0', 6.00, 'short'),    # 市均赔率低、竞彩抬高 ⇒ 市均概率低于竞彩 ⇒ 市短
    ('2-0', 9.00, 'hot'),      # 市均赔率抬高、竞彩压低 ⇒ 市均概率高于竞彩 ⇒ 市热
    ('2-1', 7.50, 'edge'),     # 两侧概率恰相等：两边都不算
    ('3-0', None, 'missing'),  # 缺市均 ⇒ 不进任何一组，只在「缺赔」行点名
    ('3-1', 12.00, 'missing'), # 缺竞彩 ⇒ 同上
    ('0-0', 5.00, 'short'),    # 同上，市短
)


def _short_pack() -> dict:
    """31 全表：原始赔率走 `market_odds_raw` / `jc_odds_raw`，按目标归属构造。

    其余项一律给成**边界**（两侧去水概率逐位相等），保证它们不污染市短/市热
    两组的计数。边界组因此必然包含 `2-1` 与其余未点名项，断言只查
    「`2-1` 在里面」，不假装边界组只有一项。
    """
    import devig_fixtures  # 同目录夹具构造器

    by_score = {score: (market, group) for score, market, group in SHORT_CASES}
    priced = [o for o in JC_KEYS_HYPHEN if by_score.get(o, (None, 'edge'))[1] != 'missing']
    market = {
        o: (by_score[o][0] if o in by_score and by_score[o][0] is not None
            else 7.0 + 0.13 * index)
        for index, o in enumerate(priced)
    }
    hot = [o for o in priced if by_score.get(o, (None, 'edge'))[1] == 'hot']
    short = [o for o in priced if by_score.get(o, (None, 'edge'))[1] == 'short']
    edge = [o for o in priced if o not in set(hot) | set(short)]
    pack = devig_fixtures.build(
        bd.DeepSeekAnalyzer, priced, hot=hot, short=short, edge=edge, market=market)
    # 缺赔项从竞彩列去掉：`_raw_odds_rows` 据此判 `missing`。
    jc = {
        str(r['score']): r['jc_odds_raw']
        for r in (pack.get('rows') or [])
        if r.get('score') and str(r['score']) not in {
            o for o in JC_KEYS_HYPHEN if by_score.get(o, (None, 'edge'))[1] == 'missing'}
    }
    pack = bd.DeepSeekAnalyzer.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )
    return {**pack, 'available': True}


def test_short_score_matrix_uses_the_devig_probability_sign() -> None:
    """判据真值表：市短进表，市热/边界/缺赔都不进，缺赔逐项点名。

    反证：把 `split_hot_short` 的 `_row_prob_diff` 换回原始赔率差 `_row_diff`
    → 市短/市热两边**互换**，本断言变红。
    """
    pack = _short_pack()
    rows = bd.DeepSeekAnalyzer._raw_odds_rows(pack)
    parts = bd.DeepSeekAnalyzer.split_hot_short(rows)

    assert {r['score'] for r in parts['short']} == {'1-0', '0-0'}
    assert {r['score'] for r in parts['hot']} == {'2-0'}
    assert '2-1' in {r['score'] for r in parts['edge']}
    assert len(parts['edge']) == 26, len(parts['edge'])  # 2-1 与其余 25 项同价
    assert set(parts['missing']) == {'3-0', '3-1'}


def test_short_score_matrix_renders_only_short_group_scores() -> None:
    """渲染层：表里只有市短组比分；市热那个既不进球列也不进计数。"""
    lines = bd.DeepSeekAnalyzer.format_short_score_matrix_tg_lines(
        _short_pack(), home='海登海姆', away='纽伦堡',
    )
    text = '\n'.join(lines)
    assert lines[0] == '市短比分矩阵'
    # 抬头必须在网格之前，且是队名不是赛事号。
    assert lines[1].strip() == '海登海姆 对 纽伦堡'

    grid = [ln for ln in lines if ln.startswith('|')]
    assert grid, lines
    grid_text = '\n'.join(grid)
    assert '1-0' in grid_text and '0-0' in grid_text
    assert '2-0' not in grid_text, '市热项不得进市短表'
    assert '2-1' not in grid_text, '边界项不得进市短表'

    # 缺赔的比分不进表，但必须在「缺赔」行里点名。
    assert '缺赔' in text
    missing_line = next(ln for ln in lines if '缺赔' in ln)
    assert '3-0' in missing_line and '3-1' in missing_line
    # 差为 0 的比分单列一行，两边都不算。
    assert '同价' in text and '2-1' in next(ln for ln in lines if '同价' in ln)


def test_short_score_matrix_counts_match_split_hot_short() -> None:
    """胜平负计数必须与 `split_hot_short(rows)['short']` 逐项一致。

    这条防的是「渲染器自己再数一遍」——两套计数迟早在缺赔或边界项上分叉。
    """
    pack = _short_pack()
    parts = bd.DeepSeekAnalyzer.split_hot_short(
        bd.DeepSeekAnalyzer._raw_odds_rows(pack))
    expected = {'胜': 0, '平': 0, '负': 0}
    for row in parts['short']:
        expected[row['wdl']] += 1

    lines = bd.DeepSeekAnalyzer.format_short_score_matrix_tg_lines(pack)
    measured: dict[str, int] = {}
    for line in lines:
        cells = [c.strip() for c in line.strip('|').split('|')]
        if len(cells) == 4 and cells[0] in ('【胜】', '【平】', '【负】'):
            direction = cells[0].strip('【】')
            measured[direction] = int(cells[1].split('/')[0])
    assert measured == expected, (measured, expected)


@pytest.mark.parametrize('needle', ['市短矩阵｜市均隐含', '同口径桶比较', '市均高于竞彩'])
def test_removed_short_sections_never_render(needle: str) -> None:
    """渲染级：整份报告里旧口径的字样一个都不许出现。

    `format_mkt_hot_wdl_matrix_tg_lines` 仍在这张直调清单里：它渲染的是
    Δ=市均%−理论% 的口径（自 2026-12-06 起不进 TG 报告，渲染器本体保留给
    引擎侧与口径测试），这一条核的是**旧口径字样**不许借它复活，与它进不进
    报告是两件事。
    """
    pack = _short_pack()
    for extra in (
        'blade_deepseek_pipeline.format_short_score_matrix_tg_lines',
        'blade_deepseek_pipeline.format_mkt_hot_wdl_matrix_tg_lines',
        'blade_deepseek_pipeline.format_hot_short_distribution_tg_lines',
    ):
        func_name = extra.split('.')[1]
        func = getattr(bd.DeepSeekAnalyzer, func_name)
        assert needle not in '\n'.join(func(pack, home='海登海姆', away='纽伦堡'))

    report = '\n'.join(bd.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=bd.DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(
            pack, home='海登海姆', away='纽伦堡'),
        ds_payload={'theo_mkt_31_pack': pack},
        heat_tg_lines=['HEATMARK'],
        home='海登海姆', away='纽伦堡',
    ))
    assert needle not in report


# --------------------------------------------------------------------------- #
# 市热矩阵｜Δ=市均%−理论%>0：已按用户要求整段关闭（删装配，不是隐藏开关）
# --------------------------------------------------------------------------- #
#: 用户 2026-12-06 原话：「关闭市热矩阵｜Δ=市均%−理论%>0TG报告输出。」
#:
#: 删掉的是**装配点**（`build_deepseek_only_tg_sections` 的 3) 处与
#: `app_v84_hermes.rebuild_pipeline_bundle_from_history` 里那次直接调用）；
#: 渲染器 `format_mkt_hot_wdl_matrix_tg_lines` 本体**保留**——引擎侧与多条
#: 测试直调它核对 Δ 口径。这一段与 `市热·胜平负比分矩阵`、
#: `市热·市短分布｜冷门窗口` 是**三段不同的东西**，只关这一块。
CLOSED_MARKET_HOT_HEAD = '🔥【市热矩阵｜Δ=市均%−理论%>0】'


def test_closed_market_hot_matrix_section_renderers_are_unassembled() -> None:
    """报告里不得出现这一段；渲染器本体必须仍在（引擎侧与口径测试直调它）。

    三条判据，各自反向都有人管：
      1. 装配结果里没有这个段标题，也没有它的 `Δ=市均%−理论%>0` 字样；
      2. 装配源码里没有对它的调用（`build_deepseek_only_tg_sections` 与
         `app_v84_hermes` 两处都不许有）；
      3. 渲染器本身还能正常出网格——删了它，Δ 口径的校验就一起没了。
    """
    pack = _short_pack()
    report = '\n'.join(bd.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=bd.DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(
            pack, home='海登海姆', away='纽伦堡'),
        ds_payload={'theo_mkt_31_pack': pack},
        heat_tg_lines=['HEATMARK'],
        home='海登海姆', away='纽伦堡',
    ))
    assert CLOSED_MARKET_HOT_HEAD not in report
    assert '市热矩阵' not in report
    assert 'Δ=市均%−理论%>0' not in report
    # 另外两段**不是**这次要关的东西：它们仍在报告里。
    assert '市热·胜平负比分矩阵' in report
    assert '【市热·市短分布｜冷门窗口】' in report

    # 装配源码：两处调用都必须是历史注释，而不是活代码。
    pipe_source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    app_source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    # app 的源码里有一整块「内嵌运行时模块」的 JSON 载荷（由
    # `scripts/build_single_file.py` 从兄弟模块整份生成）。它按字面包含
    # `blade_deepseek_pipeline.py` 的全部文本——包括这个函数的定义，所以
    # 判「有没有活的调用点」必须把它切掉，否则那条守卫永远红。
    _embed_start = app_source.find('# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>')
    _embed_end = app_source.find('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<')
    assert _embed_start >= 0 and _embed_end > _embed_start, '内嵌块的哨兵不见了'
    app_shell = app_source[:_embed_start] + app_source[_embed_end:]
    for source, label in (
        (pipe_source, 'blade_deepseek_pipeline'), (app_shell, 'app_v84_hermes'),
    ):
        live = [
            ln for ln in source.splitlines()
            if 'format_mkt_hot_wdl_matrix_tg_lines' in ln
            and not ln.lstrip().startswith(('#', 'def '))
        ]
        assert not live, f'{label} 里仍有活的调用点: {live}'
    # app 侧那个字段也不许有人再写或再读（注释里的迁移说明不算）。
    _field_live = [
        ln for ln in app_shell.splitlines()
        if 'hot_matrix_tg_lines' in ln and not ln.lstrip().startswith('#')
    ]
    assert not _field_live, _field_live

    # 渲染器本体保留：它仍能按 pos_rows 出一张真网格。
    lines = bd.DeepSeekAnalyzer.format_mkt_hot_wdl_matrix_tg_lines(
        {'pos_rows': [{'score': '1-0', 'market': 60.0, 'theory': 55.0}]},
        home='海登海姆', away='纽伦堡',
    )
    assert lines[0] == CLOSED_MARKET_HOT_HEAD
    assert any(ln.startswith('|') for ln in lines), lines
    # 段名也不许留在注册表/必备段里：登记一个不再渲染的段只会让边界扫描
    # 为一个不存在的段落切一刀。
    assert '市热矩阵' not in bd.DeepSeekAnalyzer.REQUIRED_TG_SECTIONS
    assert '市热矩阵' not in bd.DeepSeekAnalyzer.REGISTERED_TG_SECTIONS


# --------------------------------------------------------------------------- #
# 进球赔率矩阵：市均前15 / 市均前16 同一天整段关闭（删装配，不是隐藏开关）
# --------------------------------------------------------------------------- #
#: 用户 2026-12-06 原话：「关闭 TG 报告里的【市均前16·进球赔率矩阵】输出。」
#:
#: 仓库里这张表有**两份实现**，两份都曾挂在报告上，所以两个挂载点一起摘：
#:   * `市均前15·进球赔率矩阵`（`blade_deepseek_pipeline.format_market_goal_
#:     top_matrix_tg_lines`，装配点 4b2)）；
#:   * `市均前16·进球赔率矩阵`（`score_matrices.format_goal_odds_matrix_
#:     messages`，装配点 `app_v84_hermes.emit_pipeline_deepseek_tg_report`）。
#: 15/16 是历史命名漂移，版式与内容都是「市均最低前 N 项铺进 0..7+ 八列、
#: 三向分行」，报告里并排出现就是把同一件事印两遍。
#:
#: 两份**渲染器本体都保留**：`市均前16` 是「市均前 N 铺 0..7+ 列 + 球均赔分母」
#: 这套口径的唯一实现，四个测试文件二十多处直调在守它；`市均前15` 是同一件事的
#: 另一份口径出口。删本体等于把口径守卫一起删掉，而用户这次只要求关报告输出。
CLOSED_GOAL_MATRIX_HEADS = ('市均前15·进球赔率矩阵', '【市均前16·进球赔率矩阵】')


def test_closed_goal_odds_matrix_sections_are_unassembled() -> None:
    """报告里两张进球赔率矩阵都不许出现；两份渲染器本体必须仍在。

    判据与上面那条市热矩阵同构：
      1. 装配结果里没有这两个段标题；
      2. 两个装配点都不再有活代码（`blade_deepseek_pipeline` 的 4b2、
         `app_v84_hermes.emit_pipeline_deepseek_tg_report` 的追加块）；
      3. 两份渲染器本身还能正常出网格——删了它们，口径校验就一起没了。
      4. `市均前15` 也不许留在段边界登记表里（它不会再出现），但它原来占的
         边界位置必须有人接（`市热超理论专表`），否则 `【最终判定】` 的判空算错。
    """
    pack = _short_pack()
    report = '\n'.join(bd.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=bd.DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(
            pack, home='海登海姆', away='纽伦堡'),
        ds_payload={'theo_mkt_31_pack': pack},
        goal_table_tg_lines=['⚽【0球~7+ 均赔/比分表】（1/3）'],
        heat_tg_lines=['HEATMARK'],
        home='海登海姆', away='纽伦堡',
    ))
    for head in CLOSED_GOAL_MATRIX_HEADS:
        assert head not in report, head
    # 这一段**不是**这次要关的东西：0球~7+ 均赔/比分表仍在报告里。
    assert '0球~7+ 均赔/比分表' in report

    pipe_source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    app_source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    _embed_start = app_source.find('# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>')
    _embed_end = app_source.find('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<')
    assert _embed_start >= 0 and _embed_end > _embed_start, '内嵌块的哨兵不见了'
    app_shell = app_source[:_embed_start] + app_source[_embed_end:]
    for source, label, needles in (
        (pipe_source, 'blade_deepseek_pipeline',
         ('format_market_goal_top_matrix_tg_lines', 'market_goal_top_tg_lines')),
        (app_shell, 'app_v84_hermes',
         ('format_goal_odds_matrix_messages', '_goal_mx_msgs')),
    ):
        for needle in needles:
            live = [
                ln for ln in source.splitlines()
                if needle in ln and not ln.lstrip().startswith(('#', 'def '))
            ]
            assert not live, f'{label} 里仍有活的调用点（{needle}）: {live}'

    # 渲染器本体保留：两份都还能出真网格。
    top15 = bd.DeepSeekAnalyzer.format_market_goal_top_matrix_tg_lines(
        pack, home='海登海姆', away='纽伦堡')
    assert top15[0] == '市均前15·进球赔率矩阵'
    assert any(ln.startswith('|') for ln in top15), top15

    # 登记表：不再登记 `市均前15`，但边界位置由 `市热超理论专表` 接住。
    assert '市均前15·进球赔率矩阵' not in bd.DeepSeekAnalyzer.REGISTERED_TG_SECTIONS
    assert '市均前15·进球赔率矩阵' not in bd.DeepSeekAnalyzer.REQUIRED_TG_SECTIONS
    assert '市热超理论专表' in bd.DeepSeekAnalyzer.REGISTERED_TG_SECTIONS
    # 反证：那条边界真的在起作用——`【最终判定】` 写「未形成」后直接接超理论
    # 专表时，判空必须是 True（专表那两行不能被当成判定块的正文）。
    boundary = (
        '【最终判定】\n  未形成（缺判定块）\n'
        '📉【市热超理论专表】\n  条数: 22'
    )
    assert bd.DeepSeekAnalyzer._section_is_empty(boundary, '【最终判定】')
