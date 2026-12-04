"""r9 实机日志（用户 2026-12-04，39 场全量）暴露的 A 类硬错误的红→绿守卫。

每一条都按「修前会红、修后会绿」写：断言钉的是**修法本身**，不是实现的细节。
A1 与 A3 的输入是缺陷清单里的**原串**（协调者已在本机复现过），不是自造的近似值。

覆盖：
  * A1 `sporttery_jc.format_merged_heat_jc_tg_lines` 列宽用 `len` 而填格用
    `_display_width`，表头 4 > 3 自己把表炸掉；
  * A2 矩阵抬头主客队名三级兜底（记录 → payload → 从 `match` 文本切）；
  * A3 `extract_dual_scores_from_judgment_text` 把小数赔率/日期当比分抽出来；
  * A4 阶段2 用「有没有市均」而不是「读数有没有变」判重建，把阶段1 bundle
    每场 pop 掉，39 场全部走有损重建。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

jc_mod = importlib.import_module('sporttery_jc')
pipe_mod = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe_mod.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# A1 — 澳客竞方合并表：表头 4 列 > 列宽 3，表自己炸
# --------------------------------------------------------------------------- #
#: 缺陷清单里的原串（39 场每场一行，`ValueError: 单元格超宽 显示4>3，拒绝截断: '比分'`）。
A1_ROWS = {
    'rows': [
        {'score': '1-0', 'heat': 0.9, 'jc_odds': 8.05},
        {'score': '2-1', 'heat': 0.8, 'jc_odds': 9.5},
        {'score': '0-0', 'heat': 0.7, 'jc_odds': 11.0},
    ]
}


def test_a1_merged_table_does_not_explode_on_the_original_three_rows() -> None:
    """修前：`ValueError: 单元格超宽 显示4>3`。修后：正常成表。

    `len('比分') == 2` 但当列宽下界、`_display_width('比分') == 4` 当填格判据，
    最长比分格 `1-1`（3 列）时 `widths[0] = 3`，表头就装不下了。
    """
    lines = jc_mod.format_merged_heat_jc_tg_lines(A1_ROWS)  # 修前这里抛 ValueError
    assert lines, '成表后至少要有段标题 + 表头 + 三行数据'
    assert len(lines) == 5, lines


def test_a1_every_table_line_has_one_display_width() -> None:
    """整张表（表头 + 三行数据）显示宽度必须相等——这张表是空格对齐，没有 `|`。"""
    lines = jc_mod.format_merged_heat_jc_tg_lines(A1_ROWS)
    body = lines[1:]  # 第 0 行是段标题 `📊【市均***竞彩对比表】`
    widths = {pipe_mod._display_width(ln) for ln in body}
    assert len(widths) == 1, f'表体行宽不唯一 {sorted(widths)}: {body}'
    assert all('|' not in ln for ln in body), '空格对齐表里不该出现 `|`'


def test_a1_header_cells_are_present_and_data_is_not_mangled() -> None:
    """断言内容而不是长度：三列列头都在，且逐行比分/赔率仍是输入的真值。"""
    body = jc_mod.format_merged_heat_jc_tg_lines(A1_ROWS)[1:]
    head = body[0].split()
    assert head == ['比分', '市热', '竞彩'], head
    for row, source in zip(body[1:], A1_ROWS['rows']):
        cells = row.split()
        assert cells[0] == source['score']
        assert float(cells[1]) == pytest.approx(source['heat'])
        assert float(cells[2]) == pytest.approx(source['jc_odds'])


def test_a1_score_column_is_sized_by_display_width_not_len() -> None:
    """反证：把下界换回 `len('比分')`，`1-1` 这一格必然炸——守卫因此有牙。"""
    rows = {'rows': [{'score': '1-1', 'heat': 0.5, 'jc_odds': 4.2}]}
    lines = jc_mod.format_merged_heat_jc_tg_lines(rows)
    header = lines[1].strip()
    assert header.startswith('比分')
    # 列宽必须 >= 表头显示宽度 4；`len('比分')` 只给 2，`_cell_fit` 立刻抛错。
    score_col = header.split('  ')[0]
    assert pipe_mod._display_width(score_col) >= 4, repr(score_col)
    assert lines[2].strip().startswith('1-1')


def test_a1_metadata_keys_are_never_printed_as_scores() -> None:
    """第一列是**白名单**：英文元数据键与小写脏值一律不印。

    缺陷来源：`_merged_score_text` 的 docstring 写着「只要像比分的键」，实现里
    却只挡了 `-` 和 `None`，于是 `available` / `match_id` / `source` / `latest_odds`
    被当成比分印进正文（`available 市热=- 竞彩=1.0`）。这是历史上真的发生过的一类
    缺陷，2026-12-04 的 R3 模糊测试又把它抓出来（第 68、72 轮）。

    反证：把 `_SCORE_CELL_RE` 换回「只要非空就返回」→ 本守卫立刻红。
    """
    rows = {'rows': [
        {'score': 'available', 'heat': 0.9, 'jc_odds': 8.0},
        {'score': 'match_id', 'heat': 0.8, 'jc_odds': 9.0},
        {'score': 'source', 'heat': 0.7, 'jc_odds': 7.0},
        {'score': 'latest_odds', 'heat': 0.6, 'jc_odds': 6.0},
        {'score': '1-0', 'heat': 0.5, 'jc_odds': 5.0},
        {'score': '胜其它', 'heat': 0.4, 'jc_odds': 4.0},
        {'score': '0：1', 'heat': 0.3, 'jc_odds': 3.0},
    ]}
    body = '\n'.join(jc_mod.format_merged_heat_jc_tg_lines(rows))
    for meta in ('available', 'match_id', 'source', 'latest_odds'):
        assert meta not in body, f'元数据键 {meta} 被印成了比分：\n{body}'
    # 真比分必须还在，且全角冒号已被归一。
    assert '1-0' in body
    assert '胜其它' in body
    assert '0-1' in body
    assert '0：1' not in body


def test_a1_metadata_only_table_says_there_is_nothing_to_merge() -> None:
    """整张表都是元数据键时，如实写「暂无可以合并的比分数据」，不印空壳表。"""
    rows = {'rows': [{'score': s, 'heat': 0.5, 'jc_odds': 4.0}
                     for s in ('available', 'match_id', 'source')]}
    body = '\n'.join(jc_mod.format_merged_heat_jc_tg_lines(rows))
    assert '暂无可以合并的比分数据' in body, body
    assert table_header_absent(body)


def table_header_absent(body: str) -> bool:
    """空壳表的判据：数据表头 `比分  市热  竞彩` 不该出现（段名里有 `市均***竞彩`）。"""
    return not any(ln.strip().startswith('比分') for ln in body.splitlines())


# --------------------------------------------------------------------------- #
# A2 — 矩阵抬头主客队名均缺失
# --------------------------------------------------------------------------- #
def _a2_pack() -> dict[str, Any]:
    """最小可用 31 全表：让各矩阵段真的渲染出抬头（而不是走「未形成」）。"""
    return {
        'available': True,
        'rows': [
            {
                'score': option,
                'theory': 0.03,
                'market': 0.031 + idx * 0.0001,
                'market_odds_raw': 30.0 + idx,
                'jc_odds_raw': 25.0 + idx,
                'jc_odds_pct': 0.031,
                'market_source': 'okooo_cs',
            }
            for idx, option in enumerate(pipe_mod.JCZQ_ODDS_ORDER)
        ],
    }


def test_a2_title_falls_back_to_the_match_text() -> None:
    """给一条**只有 `match`** 的 rec：抬头必须是真实队名，且 0 次「队名未形成」。

    修前：`rec['home_team']` / `ds_payload['home']` 都不存在 → 两级全空 →
    `_team_pair_lines` 打印「主客队名均缺失」并写「队名未形成」。
    """
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lines = DSA.build_deepseek_only_tg_sections(
            title_line='[竞彩-周日017] 埃沃斯堡 vs 斯图加特',
            kickoff='2026-12-06 21:30',
            match_no='周日017',
            ds_payload={
                'match': '[竞彩-周日017] 埃沃斯堡 vs 斯图加特',
                'theo_mkt_31_pack': _a2_pack(),
            },
            deepseek_section_lines=['🧠【DeepSeek 数据分析研判报告】', '  正文'],
        )
    text = '\n'.join(lines)
    assert '埃沃斯堡 对 斯图加特' in text, text[:400]
    assert '队名未形成' not in text
    assert '队名未形成' not in buf.getvalue(), '修后连告警都不该再出现'


def test_a2_never_falls_back_to_the_match_number() -> None:
    """取不到队名时只写缺件，**绝不**回落成赛事号（`周日017` 不是队名）。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lines = DSA.build_deepseek_only_tg_sections(
            title_line='[竞彩-周日017]',
            ds_payload={'theo_mkt_31_pack': _a2_pack()},
        )
    text = '\n'.join(lines)
    assert '队名未形成（缺主队与客队名）' in text
    assert '周日017 对' not in text


def test_a2_explicit_team_names_still_win() -> None:
    """调用方本来就给了队名时，三级兜底不许改写它。"""
    lines = DSA.build_deepseek_only_tg_sections(
        home='马竞', away='贝蒂斯',
        ds_payload={'match': '甲 vs 乙', 'theo_mkt_31_pack': _a2_pack()},
    )
    text = '\n'.join(lines)
    assert '马竞 对 贝蒂斯' in text
    assert '甲 对 乙' not in text


def test_a2_split_helper_handles_real_shapes() -> None:
    assert DSA._team_pair_from_match_text('[竞彩-周日017] 埃沃斯堡 vs 斯图加特') == (
        '埃沃斯堡', '斯图加特')
    assert DSA._team_pair_from_match_text('海牙 VS 乌德勒支') == ('海牙', '乌德勒支')
    # 切不出来就如实给空，不猜。
    assert DSA._team_pair_from_match_text('单队名') == ('', '')
    assert DSA._team_pair_from_match_text('') == ('', '')


# --------------------------------------------------------------------------- #
# A3 — 研判正文抽比分的正则把赔率/日期当比分
# --------------------------------------------------------------------------- #
#: 缺陷清单里的原串：小数赔率被小数点后的数字「截」成假的比分。
A3_ODDS_STRINGS = ['1.18-4.50', '1.16-6.50', '1.14-8.00', '1.13-9.50']
A3_DATE_STRING = '2026-12-07'


@pytest.mark.parametrize('text', [*A3_ODDS_STRINGS, A3_DATE_STRING])
def test_a3_odds_and_dates_never_become_scores(text: str) -> None:
    """修前：`1.18-4.50 → '18-4'`、`2026-12-07 → '2026-12'`。修后：一个都不抽。"""
    got = DSA.extract_dual_scores_from_judgment_text(text)
    assert got['first'] == ''
    assert got['second'] == ''
    assert got['available'] is False
    assert got['scores'] == []


@pytest.mark.parametrize('text', [*A3_ODDS_STRINGS, A3_DATE_STRING])
def test_a3_no_dirty_value_reaches_first_or_second(text: str) -> None:
    """再钉一次语义：脏值绝不允许出现在 `first` / `second` 上（那是唯一写入口）。"""
    got = DSA.extract_dual_scores_from_judgment_text(text)
    assert got['first'] == ''
    assert got['second'] == ''


def test_a3_real_judgment_text_still_yields_the_two_scores() -> None:
    """真实研判正文样本：赔率、百分比、日期都在场，①② 仍必须是用户要的那两个比分。"""
    sample = (
        '一、市短比分与市热比分的分布项数对比：市短 12 项（占 38.7%），'
        '对应市场赔率 1.18-4.50 与 1.16-6.50。\n'
        '二、胜平负方向对比：胜 54.2%、平 23.1%、负 22.7%。\n'
        '三、热而非短：1-0 / 2-0；短而非热：0-1 / 1-2。\n'
        '四、市热比分头向：胜（单独）。\n'
        '五、市短比分头向：平（并列：0-0 与 1-1）。\n'
        '六、结论：市短比分容易胜出。\n'
        '开赛时间 2026-12-07 22:00，大小球 2.75 大 1.93 小 1.87。\n'
        '研判首选比分：2-1\n'
        '研判次选比分：1-0\n'
    )
    got = DSA.extract_dual_scores_from_judgment_text(sample)
    assert (got['first'], got['second']) == ('2-1', '1-0'), got


def test_a3_implausible_scores_are_dropped() -> None:
    """合理性上限：比分两侧都不许超过 20（`18-4` 这种即使没被洗掉也进不来）。"""
    got = DSA.extract_dual_scores_from_judgment_text('参考赔率 18-4 与 16-6')
    assert got['first'] == ''
    assert got['second'] == ''
    assert got['available'] is False
    assert got['scores'] == []


# --------------------------------------------------------------------------- #
# A4 — 阶段2 用「有没有市均」当「读数变了」，把阶段1 bundle 每场 pop 掉
# --------------------------------------------------------------------------- #
app = importlib.import_module('app_v84_hermes')
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


def _a4_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch | None = None) -> dict[str, Any]:
    """一条**阶段1 刚跑完**的记录：31/31 市均已齐、六盘口齐、bundle 已落盘。

    `monkeypatch` 给了就把所有抓取入口钉死成空：这里要验的是「bundle 会不会被
    阶段2 误删」，不是抓取本身；不钉的话 `rebuild_pipeline_bundle_from_history`
    的补抓闸门会真的去连澳客（一次 200s，测试套件不可接受）。
    """
    okooo = importlib.import_module('okooo_mobile_cs')
    if monkeypatch is not None:
        monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
        monkeypatch.setattr(app, 'scrape_okooo_detail', lambda *a, **k: {})
        for name in (
            'scrape_okooo_mobile_cs_zuizhi', 'scrape_okooo_mobile_six_markets',
            'scrape_okooo_mobile_lineup', 'scrape_okooo_mobile_exchange_pnl',
            'scrape_okooo_mobile_ah_ou_books', 'fetch_jczq31',
        ):
            monkeypatch.setattr(okooo, name, lambda *a, **k: {'available': False}, raising=False)
    text = okooo.decode_okooo_html((FIXTURES / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (FIXTURES / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    merged = okooo.merge_cs31(page['page_avg'], page['books_avg'], jc)
    rec = {
        'id': 'm1', 'match': '[周六001] 主队A vs 客队B', 'cn_name': '[周六001] 主队A vs 客队B',
        'no': '周六001', 'status': 'pending', 'time': '2026-12-06 20:00',
        'match_time': '2026-12-06 20:00', 'kickoff_source': 'okooo_match_time',
        'pipeline_scrape_done': True, 'pipeline_phase': 'scrape',
        'predicted_score': '2-1', 'second_score': '1-0', 'predicted_result': '胜',
        'lam_h': 1.45, 'lam_a': 1.10, 'lambda_home': 1.45, 'lambda_away': 1.10,
        'correct_score_page_avg': merged['scores'],
        'correct_score_books_avg': page['books_avg'],
        'correct_score_books_n': len(page['books_avg']),
        'correct_score_site_avg': merged['scores'],
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
        'cs31_provenance': merged['provenance'],
        'cs31_counts': merged['counts'],
        'league': '英超', 'okooo_match_id': '1347776',
        'six_market_mobile': {
            'asian_handicap': -0.5, 'ou_line': 2.5,
            'odds_1x2': {'Home': 1.9, 'Draw': 3.5, 'Away': 4.1},
            'jc_handicap': -1,
            'total_goals_odds': {'2': 3.4, '3': 3.8},
            'htft_odds': {'胜胜': 3.2, '平平': 6.2},
        },
    }
    bundle = app.rebuild_pipeline_bundle_from_history(dict(rec), fid='m1', cn_name=rec['cn_name'])
    rec['pipeline_report_bundle'] = bundle
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({'m1': rec}, ensure_ascii=False), encoding='utf-8')
    return rec


def _a4_emit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[str, dict]:
    """跑真实的阶段2 入口；网络全部短路，只看 bundle 有没有被误删。"""
    hist_path = tmp_path / 'match_history.json'
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist_path))
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    # 修前就是这个组合把每场打成「无研判包」：市均已齐 → enrich 返回 True →
    # `_need_rebuild` 恒真 → bundle 被 pop。
    monkeypatch.setattr(
        app, 'enrich_history_okooo_cs_facts',
        lambda rec, cn_name='', force_rescrape=False: True,
    )
    monkeypatch.setattr(pipe_mod.DeepSeekAnalyzer, 'analyze_match_judgment',
                        staticmethod(lambda payload=None, *a, **k: {
                            'available': True, 'error': '', 'model': 'test',
                            'content': '① 2-1 ② 1-0'}))
    monkeypatch.setattr(app, 'send_judgment_report_tg', lambda *a, **k: None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(
            {'id': 'm1', 'cn_name': '[周六001] 主队A vs 客队B',
             'time': '2026-12-06 20:00', 'kickoff_source': 'okooo_match_time'},
            i=0, total=1,
        )
    on_disk = json.loads(hist_path.read_text(encoding='utf-8'))['m1']
    return buf.getvalue(), on_disk


def test_a4_stage2_does_not_drop_a_bundle_stage1_wrote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """修前：`🔧 [阶段2] 无研判包，从 history 重建后发报` + bundle 被 pop。

    修后：`enrich` 返回 True 不再等于「数据变了」，阶段1 的 bundle 原地留住。
    """
    _a4_record(tmp_path, monkeypatch)
    log, on_disk = _a4_emit(monkeypatch, tmp_path)
    assert '无研判包' not in log, log[-3000:]
    assert isinstance(on_disk.get('pipeline_report_bundle'), dict)
    assert isinstance((on_disk['pipeline_report_bundle'] or {}).get('ds_payload'), dict)


def test_a4_bundle_is_reused_when_readings_did_not_move(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """读数没变时必须走「沿用」那一条，而不是重建。"""
    rec = _a4_record(tmp_path, monkeypatch)
    before = rec['pipeline_report_bundle'].get('ds_payload', {}).get('match')
    log, on_disk = _a4_emit(monkeypatch, tmp_path)
    assert '研判包沿用阶段1' in log
    assert on_disk['pipeline_report_bundle']['ds_payload'].get('match') == before


def test_a4_bundle_is_rebuilt_when_a_board_actually_changed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """反向：盘口读数真的变了，仍然必须重建（修法不能把这条一起毙掉）。"""
    _a4_record(tmp_path, monkeypatch)
    real_enrich = app.enrich_history_okooo_cs_facts

    def _enrich_and_change(rec, cn_name='', force_rescrape=False):
        rec['ou_line'] = 3.25  # 报告里会读到的一处真变化
        return real_enrich(rec, cn_name=cn_name, force_rescrape=force_rescrape)

    hist_path = tmp_path / 'match_history.json'
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist_path))
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    monkeypatch.setattr(pipe_mod.DeepSeekAnalyzer, 'analyze_match_judgment',
                        staticmethod(lambda payload=None, *a, **k: {
                            'available': True, 'error': '', 'model': 'test',
                            'content': '① 2-1 ② 1-0'}))
    monkeypatch.setattr(app, 'send_judgment_report_tg', lambda *a, **k: None)
    # 用一个只改读数、不真的走网的重建入口，避免这条测试依赖 enrich 的实现细节。
    monkeypatch.setattr(
        app, 'enrich_history_okooo_cs_facts', _enrich_and_change,
    )
    monkeypatch.setattr(app, '_OKOOO_DETAIL_KEYS', app._OKOOO_DETAIL_KEYS)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(
            {'id': 'm1', 'cn_name': '[周六001] 主队A vs 客队B',
             'time': '2026-12-06 20:00', 'kickoff_source': 'okooo_match_time'},
            i=0, total=1,
        )
    log = buf.getvalue()
    assert '研判包按当前盘口重建' in log, log[-2000:]
    assert '无研判包' not in log


def test_a4_fingerprint_ignores_dict_key_order_but_sees_a_value_change() -> None:
    """指纹的语义钉死：键序无关（同一场两种序列化），读数变化必须看得见。"""
    base = {'okooo_match_id': '1', 'ou_line': 2.5,
            'correct_score_page_avg': {'1-0': 8.0, '2-1': 9.0}}
    reordered = {'correct_score_page_avg': {'2-1': 9.0, '1-0': 8.0},
                 'ou_line': 2.5, 'okooo_match_id': '1'}
    assert app._report_board_fingerprint(base) == app._report_board_fingerprint(reordered)
    moved = dict(base, ou_line=3.0)
    assert app._report_board_fingerprint(base) != app._report_board_fingerprint(moved)
