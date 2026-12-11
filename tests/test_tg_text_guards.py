"""TG 报告面三条硬规矩的守卫：禁英文（队名除外）、上下左右对齐、数值 2 位小数。

用户 2026-12-11 逐条给定：

  1. 除**队名本身含英文字母**（`Man City`、`Bayern`）外，报告面上任何英文都不许出现
     ——缩写、字段名、变量名、英文小标题、英文括号说明都不行。抬头里的 `vs` 是
     已批准的固定格式，保留。
  2. 矩阵必须上下左右对齐：每行显示宽度相等（中文按 2 列算，**不用 `len`**），
     每个 `|` 落在同一显示列，且表格在等宽块内发送。
  3. 报告面数值只保留小数点后 2 位；缺值仍是 `—`／`未定`，绝不写 `0.00`；
     判据与比较一律用未舍入原值，舍入只发生在渲染。

本文件钉的是**守卫本身有牙**，不是只钉「当前实现恰好合格」，所以每一类都配了
反向用例（喂坏输入必须红）。三条都至少有一条用例走**真实渲染路径**
（`emit_pipeline_deepseek_tg_report` 打桩 HTTP/模型后拿到的最终正文），
避免「只测字符串拼接」的假绿。
"""
from __future__ import annotations

import importlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# 守卫本身是**测试专用**的独立实现（放 tests/ 下，和 battle_fixtures 同做法），
# 所以要把 tests 目录也加进 sys.path 才能按名字导入。
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
sdr = importlib.import_module('score_discrimination_report')
sm = importlib.import_module('score_matrices')
guard = importlib.import_module('tg_text_guard')

DA = pipe.DeepSeekAnalyzer
FID = '1338958'


# --------------------------------------------------------------------------- #
# 夹具：一份"有报价"的 31 表（与 test_tg_chinese_only 同一口径）
# --------------------------------------------------------------------------- #
def _jc31() -> dict[str, float]:
    return {o: round(3.4 + (i % 12) * 1.27, 2) for i, o in enumerate(pipe.JCZQ_ALL_OPTIONS)}


NINE_JC_ONLY = ['0-4', '0-5', '1-5', '2-4', '2-5', '2-6', '0-6', '1-6', '0-7+']


def _page22() -> dict[str, float]:
    jc = _jc31()
    return {o.replace('-', ':'): jc[o] for o in pipe.JCZQ_ALL_OPTIONS if o not in NINE_JC_ONLY}


def _six() -> dict[str, Any]:
    return {
        'asian_handicap': -0.75,
        'ou_line': 2.75,
        'odds_1x2': {'home': 1.91, 'draw': 3.86, 'away': 2.8},
        'jc_handicap': -1.0,
        'total_goals_odds': {str(i): float(4 + i) for i in range(8)},
        'htft_odds': {k: float(5 + i) for i, k in enumerate(
            ('胜胜', '胜平', '胜负', '平胜', '平平', '平负', '负胜', '负平', '负负'))},
    }


def _record(match: str = '曼城 vs 皇马', kickoff: str = '2026-12-11 03:00',
            no: str = '周五006') -> dict[str, Any]:
    jc = _jc31()
    return {
        'match': match, 'cn_name': match, 'no': no, 'time': kickoff, 'status': 'pending',
        'pipeline_scrape_done': True, 'predicted_score': '1-0',
        'okooo_match_id': FID,
        'correct_score_page_avg': _page22(),
        'correct_score_books_avg': dict(_page22()),
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
        'six_market_mobile': _six(),
        'lam_h': 1.45, 'lam_a': 1.10, 'lambda_home': 1.45, 'lambda_away': 1.10,
    }


MODEL_BODY = (
    '📌 模型表现自动分析报告\n'
    '🧠【数据分析研判报告】\n'
    '方向锁判定报告 台账01｜三者共同作用｜缺失判定｜命中率改进\n'
    '①比分 2-1 ②比分 1-0\n'
)


@pytest.fixture(autouse=True)
def _isolate_tg_delivery_state() -> Any:
    app.reset_tg_delivery_state()
    yield
    app.reset_tg_delivery_state()


def _run_emit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
              rec: dict[str, Any], model_body: str = MODEL_BODY) -> str:
    """跑真实 emit，返回真正到达 Telegram 的正文（只假掉 HTTP 出口与模型回包）。"""
    sent: list[str] = []
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '-1001234567890')
    monkeypatch.setattr(app, 'TG_PROXIES', None)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE',
                        {'captured': '-1001234567890', 'printed': ''})
    monkeypatch.setattr(app, '_tg_post',
                        lambda url, payload: sent.append(str(payload.get('text') or '')) or True)
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda rec: True)
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({FID: rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist))
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
    monkeypatch.setattr(pipe, 'deepseek_chat_completion',
                        lambda messages=None, *a, **k: model_body, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_ERROR', '', raising=False)
    real_print = print
    monkeypatch.setattr('builtins.print', lambda *a, **k: None)
    try:
        app.emit_pipeline_deepseek_tg_report({'id': FID, 'cn_name': rec['match']}, i=0, total=1)
    finally:
        monkeypatch.setattr('builtins.print', real_print)
    return '\n'.join(sent)


# --------------------------------------------------------------------------- #
# 一、禁英文：扫描器 + 队名白名单
# --------------------------------------------------------------------------- #
def test_scanner_flags_a_bare_variable_name_and_names_the_token() -> None:
    """红的样子：`P_hot=0.62` 必须报错，并**点名**令牌与行号。"""
    text = '📈【31项市均×竞彩对比表】\n|比分|市热|P_hot=0.62|\n'
    with pytest.raises(AssertionError) as err:
        guard.assert_no_english(text, label='样张')
    message = str(err.value)
    assert 'P_hot' in message, message
    assert '第 2 行' in message, message


def test_scanner_returns_every_token_with_its_line_number() -> None:
    text = '第一行 P_hot\n第二行 全中文\n第三行 S_draw,prot 与 ABS_diff\n'
    findings = guard.latin_tokens(text)
    assert findings == [
        (1, 'P_hot'), (3, 'S_draw'), (3, 'prot'), (3, 'ABS_diff'),
    ], findings


def test_approved_title_line_passes_because_team_names_are_whitelisted() -> None:
    """绿的样子：`[周五006] Man City vs Real Madrid 2026-12-11 03:00` 必须过。"""
    title = '[周五006] Man City vs Real Madrid 2026-12-11 03:00'
    guard.assert_no_english(title, label='抬头')
    assert guard.latin_tokens(title) == []


def test_chinese_team_name_in_a_title_also_passes() -> None:
    guard.assert_no_english('[周五006] 曼城 vs 皇马 2026-12-11 03:00', label='抬头')


def test_english_word_outside_the_team_name_still_fails() -> None:
    """`Man City 主胜` 里除队名外的词若为英文**仍要判红**。"""
    guard.assert_no_english('Man City 主胜', label='半句')  # 队名之外的词全中文 → 绿
    with pytest.raises(AssertionError) as err:
        guard.assert_no_english('Man City win', label='半句')
    assert 'win' in str(err.value)
    assert 'Man City' not in str(err.value).replace('Man City 出现', '')


def test_team_named_tokens_are_not_split_into_fragments() -> None:
    """`Real Madrid` 必须整段被白名单吃掉，不能把 `Madrid` 单独判红。"""
    findings = guard.latin_tokens('对阵 Real Madrid 与 Bayern München')
    assert findings == [], findings


def test_vs_is_only_allowed_on_the_title_line() -> None:
    guard.assert_no_english('[周五006] 曼城 vs 皇马 2026-12-11 03:00', label='抬头')
    with pytest.raises(AssertionError) as err:
        guard.assert_no_english('曼城 vs 皇马 的对比', label='正文')
    assert 'vs' in str(err.value)


def test_html_markup_is_not_counted_as_report_text() -> None:
    guard.assert_no_english('<b>[周五006] 曼城 vs 皇马 2026-12-11 03:00</b>\n<pre>|胜|平|</pre>')


def test_legacy_candidate_letter_suffix_is_flagged() -> None:
    """反例样本：旧的「候选A／候选B」必须被判红（已中文化成「候选一／候选二」）。

    这两行是**故意喂的坏样张**，不是断言漏改：`候选A` 里的裸字母 A/B 正是
    单字母令牌那一类，扫描器必须抓出来并点名行号。旧写法若悄悄回到渲染层，
    这条会跟着真实正文用例一起红。
    """
    text = '候选A 2-0｜候选B 1-2｜方向 未形成\n候选一 2-0｜候选二 1-2｜方向 未形成'
    findings = guard.latin_tokens(text)
    assert findings == [(1, 'A'), (1, 'B')], findings
    with pytest.raises(AssertionError) as err:
        guard.assert_no_english(text, label='旧写法样张')
    assert '候选' in str(err.value) or ' A' in str(err.value)
    # 中文化后的那一行自身必须干净。
    assert guard.latin_tokens('候选一 2-0｜候选二 1-2｜方向 未形成') == []


def test_the_real_emit_body_has_no_english_outside_team_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """真实渲染路径：整份正文除队名之外零拉丁令牌，也没有希腊字母。"""
    body = _run_emit(monkeypatch, tmp_path, _record())
    assert body.strip(), '正文没发出去'
    findings = guard.latin_tokens(body, extra_names=('曼城', '皇马'))
    assert findings == [], f'英文泄漏（行号, 令牌）：{findings}'
    # 抬头与 `vs` 仍在（用户已批准的固定格式）。
    assert '[周五006] 曼城 vs 皇马 2026-12-11 03:00' in body
    # 段标题里的品牌名已换成中文；希腊字母（Δ 等）也不再出现在报告面。
    assert 'DeepSeek' not in body, '段标题还在印英文品牌名'
    assert '【数据分析研判报告】' in body, '中文段标题没出现'
    assert 'Δ' not in body, '报告面还在印希腊字母 Δ'


def test_the_real_emit_body_passes_with_english_team_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """队名含英文时也过：`Man City` / `Real Madrid` 由白名单整段吃掉的。"""
    body = _run_emit(monkeypatch, tmp_path,
                     _record(match='Man City vs Real Madrid', no='周六011'))
    assert 'Man City vs Real Madrid' in body, body[:400]
    assert guard.latin_tokens(body) == [], guard.latin_tokens(body)


# --------------------------------------------------------------------------- #
# 二、对齐：行宽 + `|` 列（喂短一字符的行必须红，并打印差异列）
# --------------------------------------------------------------------------- #
def test_alignment_accepts_a_well_formed_grid() -> None:
    rows = [['1-0', '3.40', '7.59%'], ['2-0', '4.67', '5.53%']]
    grid = pipe.build_grid_lines(['比分', '市均', '占比'], rows, aligns=['left', 'right', 'right'])
    guard.assert_report_aligned('\n'.join(grid), label='样张')


def test_alignment_flags_a_row_that_is_one_column_short_and_prints_the_diff() -> None:
    """红的样子：故意把一行裁短 1 个字符，必须报错并打印差异列。"""
    rows = [['1-0', '3.40', '7.59%'], ['2-0', '4.67', '5.53%']]
    grid = pipe.build_grid_lines(['比分', '市均', '占比'], rows, aligns=['left', 'right', 'right'])
    broken = list(grid)
    broken[1] = broken[1][:-1]
    with pytest.raises(AssertionError) as err:
        guard.assert_report_aligned('\n'.join(broken), label='样张')
    message = str(err.value)
    assert '差 -1 列' in message, message
    assert '`|` 落在' in message, message

def test_alignment_reports_pipe_column_drift_even_when_every_row_has_equal_width() -> None:
    """行宽相同但 `|` 错位（列宽分配变了）也必须红。

    这是「每行一样长」之外的第二种坏法：把两格内容互换宽度，总长不变，
    但中间的分隔符整体移位。
    """
    text = '|AAAA|BB|\n|AA|BBBB|'
    report = guard.alignment_report(text)
    assert report['aligned'] is False
    assert report['tables'][0]['pipe_ok'] is False


def test_display_width_counts_combining_marks_as_zero() -> None:
    """`N̄`（N + U+0304）必须与裸 `N` 等宽——组合符在终端里不占列。"""
    composed = 'N̄_non-draw'
    plain = 'N_non-draw'
    assert unicodedata.combining('̄') != 0
    assert guard.display_width(composed) == guard.display_width(plain)
    # 被测的实现（仓库唯一宽度出口）必须与守卫判据一致。
    assert pipe._display_width(composed) == pipe._display_width(plain)
    assert pipe._display_width(composed) == guard.display_width(composed)


def test_combining_mark_guard_has_teeth() -> None:
    """反向：用 `east_asian_width` 直接算（不排除组合符）会得到 1 列，守卫必红。"""
    composed = 'N̄'
    naive = sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in composed)
    assert naive == 2, '前提变了：U+0304 的 east_asian_width 不再是单列'
    assert guard.display_width(composed) == 1


#: 逐类覆盖的组合符样本：附加横线 / 锐音符 / 分音符 / 下加线 / 抑音符 / 组合长音符。
#: 每个样本都配一个「去掉组合符」的对照串——两者在终端里显示宽度必须相同。
_COMBINING_SAMPLES: tuple[tuple[str, str], ...] = (
    ('N\u0304', 'N'),
    ('e\u0301', 'e'),
    ('u\u0308', 'u'),
    ('a\u0332', 'a'),
    ('A\u0300', 'A'),
    ('o\u0304', 'o'),
    ('Muller\u0308', 'Muller'),
    ('N\u0304_non-draw', 'N_non-draw'),
    ('Bayern Munchen\u0308', 'Bayern Munchen'),
)


def _assert_both_widths_match(text: str, expected: int) -> None:
    """三把尺子对同一个串：pipeline / score_matrices / 守卫独立实现。"""
    got_pipe = pipe._display_width(text)
    got_matrix = sm._display_width(text)
    assert got_pipe == expected, (
        f'blade_deepseek_pipeline._display_width({text!r}) = {got_pipe}，应等于 {expected}'
    )
    assert got_matrix == expected, (
        f'score_matrices._display_width({text!r}) = {got_matrix}，应等于 {expected}'
    )
    assert got_pipe == got_matrix, (
        f'两处实现不一致：pipeline={got_pipe} / score_matrices={got_matrix}（串 {text!r}）'
    )


def test_both_display_width_implementations_agree_on_combining_marks() -> None:
    """两处 `_display_width` 对同一批含组合符的串必须给出**完全相同**的宽度。

    仓库里有两个宽度实现：`blade_deepseek_pipeline._display_width`（网格出口，
    表格全走它）与 `score_matrices._display_width`（矩阵侧，且它 import 不到
    pipeline，只能各写一份）。组合符 0 列这条修补是 r23 加上的——只改一处的
    后果是「同一张表在两条渲染路径里宽度不同」，而这种偏差在单侧测试里看不见：
    改的那一侧自洽，没改的那一侧也自洽，只有拿两处对**同一个串**比才暴露。
    守卫再加第三把独立尺子（`guard.display_width`），三处必须一致。
    """
    for composed, plain in _COMBINING_SAMPLES:
        expected = guard.display_width(plain)  # 独立实现：去掉组合符后的参照宽度
        assert guard.display_width(composed) == expected, (
            f'守卫自己的宽度函数把组合符算错了：{composed!r}'
        )
        _assert_both_widths_match(composed, expected)


def test_both_display_width_implementations_agree_on_ordinary_text() -> None:
    """普通文本（中文 / 全角 / ASCII / 混排）两处也必须一致，不只组合符那一条。"""
    samples = (
        '', 'abc', '比分', '胜其它', '1-0', '3.40%', '＋－×÷',
        '|比分|市均|', '【胜】/ 平其它', 'a b c', '—', '（中文括号）',
        'Müller', 'São Paulo', 'Ñuñez',
    )
    for text in samples:
        _assert_both_widths_match(text, guard.display_width(text))


def test_two_width_implementations_guard_has_teeth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """反向：只把 pipeline 那处改回「组合符算 1 列」，一致性守卫必须红。"""
    def _naive(text: Any) -> int:
        return sum(
            2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text or '')
        )

    monkeypatch.setattr(pipe, '_display_width', _naive)
    composed, plain = _COMBINING_SAMPLES[0]
    assert pipe._display_width(composed) != sm._display_width(composed), (
        '前提：只改一处时两处必须不同，否则这条反向验证无效'
    )
    with pytest.raises(AssertionError):
        _assert_both_widths_match(composed, guard.display_width(plain))


def test_the_real_emit_body_is_fully_aligned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """真实渲染路径：每个等宽块内行宽唯一、`|` 逐行同列。"""
    body = _run_emit(monkeypatch, tmp_path, _record())
    report = guard.assert_report_aligned(body, label='emit 正文')
    assert report['tables'], '正文里一张表都没有'


def test_each_pre_block_holds_exactly_one_table(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """一个 `<pre>` 只装一张表：块内每行显示宽度必须唯一。

    修前实测：逐场拆解段三张表（70/67/36 列）挤在同一个 `<pre>` 里，
    在手机上是一个梯形。
    """
    body = _run_emit(monkeypatch, tmp_path, _record())
    for index, block in enumerate(re.findall(r'<pre>([\s\S]*?)</pre>', body)):
        widths = {
            guard.display_width(line)
            for line in block.split('\n')
            if line.strip()
        }
        assert len(widths) <= 1, f'第 {index + 1} 个等宽块里混了 {sorted(widths)} 种行宽'


# --------------------------------------------------------------------------- #
# 三、分页：宽度不够就多分几页（不缩写、不删数字）
# --------------------------------------------------------------------------- #
def _wide_rows(count: int) -> list[list[str]]:
    return [[f'{i:02d}', f'{3.0 + i:.2f}', f'{10.0 + i:.2f}', f'{5.0 + i:.2f}', '澳比']
            for i in range(1, count + 1)]


def test_pagination_keeps_every_row_exactly_once() -> None:
    """跨页行集合等于原表行集合（不丢不重），且每页都带表头。"""
    header = ['序', '市均', '竞彩', '占比', '来源']
    rows = _wide_rows(31)
    title = '📈【31项市均×竞彩对比表】'
    pages = guard.paginate_grid_rows(header, rows, title=title, max_rows=16)
    assert len(pages) == 2, pages
    body_rows: list[str] = []
    for page_no, page in enumerate(pages, 1):
        lines = [ln for ln in page.split('\n') if ln.strip()]
        assert lines[0] == guard.PAGE_TITLE_TEMPLATE.format(title=title, i=page_no, n=2), lines[0]
        # 每页第一行是表头（标题之后）。
        assert '序' in lines[1] and '来源' in lines[1], lines[1]
        body_rows.extend(lines[2:])
    assert len(body_rows) == len(rows), body_rows
    first_cells = [
        line.strip().strip('|').split('|')[0].strip() for line in body_rows
    ]
    assert first_cells == [row[0] for row in rows], first_cells


def test_pagination_shares_one_column_width_across_pages() -> None:
    """同一组页共用一套列宽：翻页时每个 `|` 落在同一显示列。"""
    header = ['序', '市均', '竞彩']
    rows = [[f'{i:02d}', f'{3 + i:.2f}', f'{9 + i:.2f}'] for i in range(1, 10)]
    pages = guard.paginate_grid_rows(header, rows, max_rows=4)
    assert len(pages) == 3, pages
    pipe_cols = {
        guard.pipe_columns(line)
        for page in pages
        for line in page.split('\n')
        if line.strip().startswith('|')
    }
    assert len(pipe_cols) == 1, pipe_cols
    for page in pages:
        guard.assert_report_aligned(page, label='分页样张')


def test_pagination_refuses_to_shrink_a_row_that_cannot_fit() -> None:
    """单行就超预算时抛错——绝不截断、绝不缩字号。"""
    header = ['比分', '说明']
    rows = [['1-0', '这一格的文字非常长' * 12]]
    with pytest.raises(ValueError) as err:
        guard.paginate_grid_rows(header, rows, max_width=60)
    assert '拒绝压缩' in str(err.value)


# --------------------------------------------------------------------------- #
# 四、2 位小数：只在渲染时舍入，判据仍用原值
# --------------------------------------------------------------------------- #
def test_fmt_num_truncates_to_two_places_without_touching_the_value() -> None:
    assert guard.fmt_num(0.6180339) == '0.62'
    assert guard.fmt_num(0.5000001) == '0.50'
    assert guard.fmt_num(0.6180339, signed=True) == '+0.62'
    # 原值本身没被改写：传进去的是 8 位，取回来还是 8 位。
    value = 0.6180339
    guard.fmt_num(value)
    assert value == 0.6180339


def test_missing_values_never_render_as_zero() -> None:
    """缺值仍是「—」／「未定」，绝不写 `0.00`。"""
    assert guard.fmt_num(None) == '未定'
    assert guard.fmt_pct(None) == '—'
    assert guard.fmt_num(float('nan')) == '未定'
    assert guard.fmt_num(float('inf')) == '未定'
    for rendered in (guard.fmt_num(None), guard.fmt_pct(None)):
        assert '0.00' not in rendered


def test_the_real_emit_body_has_only_two_place_decimals(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """真实渲染路径：正文里任何带小数点的数字都不超过 2 位。"""
    body = _run_emit(monkeypatch, tmp_path, _record())
    offenders = re.findall(r'(?<![\d.])\d+\.(\d{3,})', body)
    assert offenders == [], f'小数位超过 2 位：{sorted(set(offenders))}'


def test_rounding_happens_at_render_time_not_before_the_comparison() -> None:
    """变异必红：先把 `s_draw_prot` 舍到 2 位再比较，反超结论会翻。

    平局受保护得分 8.4451 与竞争方向最高 8.4461：原值下「低于」，
    先舍到 2 位（8.45 vs 8.45）就变成「等于」——这正是必须禁止的做法。
    """
    prot, win, loss = 8.4451, 8.4461, 7.6890
    raw = sdr._overtake_verdict('平', prot, win, loss)
    rounded = sdr._overtake_verdict('平', round(prot, 2), round(win, 2), round(loss, 2))
    assert '低于' in raw, raw
    assert '等于' in rounded, rounded
    assert raw != rounded


def test_draw_protection_comparison_uses_raw_values() -> None:
    """渲染出的判定行必须由**未舍入**的原值推出（与数据层同一份数）。"""
    import score_direction_v3 as v3

    pack = _pack('hot_many')
    facts = sdr.match_facts(pack, lam_home=1.62, lam_away=0.88)
    res = v3.identify_direction_and_matrix(
        facts['metrics'], facts['short_by_dir'], facts['hot_by_dir'], 1.62, 0.88,
    )
    protection = sdr._draw_protection(res)
    prot = protection['values'].get('S_draw_prot')
    win = protection['values'].get('S_win')
    loss = protection['values'].get('S_loss')
    assert None not in (prot, win, loss), '夹具应当给出完整的三项竞争读数'
    verdict = sdr._overtake_verdict(
        str(getattr(res, 'predicted_direction', '') or '未定'), prot, win, loss,
    )
    best = max(win, loss)
    expected = '高于' if prot > best else ('等于' if prot == best else '低于')
    assert expected in verdict, verdict
    # 两个数都按 2 位显示，但比较用的是原值：把原值舍到 2 位后结论可能不同，
    # 这里断言「渲染出来的关系」与「原值关系」一致。
    assert f'{prot:.2f}' in verdict and f'{best:.2f}' in verdict


# --------------------------------------------------------------------------- #
# 五、固化特征：同一段渲染跑两份不同输入，测量量不许两份同值
# --------------------------------------------------------------------------- #
def _discrimination_text(pack: dict[str, Any], lam: tuple[float, float]) -> str:
    return '\n'.join(sdr.format_match_discrimination_tg_lines(
        pack, home='甲队', away='乙队', match_id='9001',
        lam_home=lam[0], lam_away=lam[1],
    ))


def _pack(profile: str = 'mixed', drop: tuple[str, ...] = ()) -> dict[str, Any]:
    """两份形状不同的 31 表（市热偏多 / 市短偏多 + 缺项不同），供「不同场不同值」比对。

    `drop` 让两枚夹具的**有价项数**也不同：项数类读数（平局项数、两向平均项数、
    稀疏度补偿）只在项数变时才变，所以两份夹具必须真的差项数，否则测出来的
    只是「计数相同」而不是「文案固化」。
    """
    options = list(pipe.JCZQ_ALL_OPTIONS)
    base = 100.0 / len(options)
    missing = set(sdr.MISSING_DIRECTORY_SCORES) | set(drop)
    tilts = {
        'hot_many': {'胜': (0.10, -0.10), '平': (0.05, -0.05), '负': (0.06, -0.06)},
        'short_many': {'胜': (-0.10, 0.10), '平': (-0.05, 0.05), '负': (-0.12, 0.12)},
    }
    tilt = tilts[profile]
    shares: dict[str, float] = {}
    jc_shares: dict[str, float] = {}
    for index, score in enumerate(options):
        if score in missing:
            continue
        m_tilt, j_tilt = tilt[pipe._score_wdl(score) or '胜']
        wobble = 0.02 * (((index * 7) % 11) - 5) / 5.0
        shares[score] = base * (1.0 + m_tilt + wobble)
        jc_shares[score] = base * (1.0 + j_tilt - wobble)
    scale = 100.0 / sum(shares.values())
    shares = {s: v * scale for s, v in shares.items()}
    jc_scale = 100.0 / sum(jc_shares.values())
    jc_shares = {s: v * jc_scale for s, v in jc_shares.items()}
    rows = [
        {'score': s, 'theory': base, 'market': shares[s],
         'ibi': shares[s] / base, 'delta': shares[s] - base}
        for s in options if s in shares
    ]
    return DA.build_theo_mkt_31_pack(
        rows,
        jc_score_odds={s: round(100.0 / jc_shares[s], 4) for s in jc_shares},
        extra_market_odds={s: round(100.0 / shares[s], 4) for s in shares},
        lam_home=1.62, lam_away=0.88,
    )


_MEASURE_LABELS = (
    '平局项数（有效具体比分）',
    '胜负两向平均项数',
    '稀疏度补偿系数',
    '胜负分歧度',
    '胶着权重',
    '平局原始得分',
    '均差偏离调整项',
    '平局受保护得分',
    '竞争方向·胜 得分',
    '竞争方向·负 得分',
    '对攻倾向指数',
    '平向市热市短差',
    '倾市热高平概率',
    '倾市短低平概率',
)

#: 计数类读数：由**目录结构**决定（哪些平局比分有报价），两场可以合法相同。
#: 它们不参与「两场必不同值」的判据，但参与「值必须等于本场算出来的数」的判据。
_COUNT_LABELS = ('平局项数（有效具体比分）', '胜负两向平均项数')


def _label_values(text: str) -> dict[str, str]:
    """从网格行里取「标签 → 该行取值格」，用于比对两场是否印了同一个数。"""
    out: dict[str, str] = {}
    for line in text.split('\n'):
        cells = [cell.strip() for cell in line.strip().strip('|').split('|')]
        if len(cells) >= 2 and cells[0] in _MEASURE_LABELS:
            out[cells[0]] = cells[1]
    return out


def test_every_measure_label_carries_a_value_from_the_match() -> None:
    """每个测量量的值必须等于**本场算出来的数**，且随数据变化。

    两件事一起判：

      1. 数据驱动：报告里那一格的字面值 == 该场 `_draw_protection` 算出的值
         按 2 位格式化。换个写死的中文词（值仍是常量）在这里立刻红。
      2. 不同场不同值：两份不同输入（不同 λ、不同项数）下，非计数类读数
         至少要有变化；两类计数读数由目录结构决定，允许相同（不参与这条）。
    """
    import score_direction_v3 as v3

    def _facts_pack(profile: str, drop: tuple[str, ...]) -> dict[str, Any]:
        return _pack(profile, drop=drop)

    cases = (
        ('hot_many', (), (1.62, 0.88)),
        ('short_many', ('1-0', '2-1'), (0.85, 1.55)),
    )
    rendered_values: list[dict[str, str]] = []
    for profile, drop, lam in cases:
        pack = _facts_pack(profile, drop)
        facts = sdr.match_facts(pack, lam_home=lam[0], lam_away=lam[1])
        res = v3.identify_direction_and_matrix(
            facts['metrics'], facts['short_by_dir'], facts['hot_by_dir'], lam[0], lam[1],
        )
        protection = sdr._draw_protection(res)
        text = _discrimination_text(pack, lam)
        values = _label_values(text)
        assert values, f'{profile} 没渲出任何测量行'
        # 1) 值必须是本场算出来的那个数（按报告面口径 2 位）。
        for key, label, _path in sdr.DRAW_PROTECTION_FIELDS:
            if label not in values:
                continue
            number = protection['values'].get(key)
            expected = '未定' if number is None else f'{number:.2f}'
            assert values[label] == expected, (
                f'{label} 的值 {values[label]!r} 与本场算出的 {expected!r} 不一致'
                '（文案写死或取错了源）'
            )
        rendered_values.append(values)

    # 2) 不同场不同值（只看非计数类）。
    first, second = rendered_values
    frozen = [
        label for label in _MEASURE_LABELS
        if label not in _COUNT_LABELS
        and label in first and label in second
        and first[label] == second[label] and first[label] != '未定'
    ]
    assert frozen == [], f'这些量在两场不同数据下印了同一个值（固化文案）：{frozen}'


def test_measure_label_guard_has_teeth() -> None:
    """反向：人为把「倾市热高平概率」钉成同一个值，守卫必须抓出来。"""
    first = dict.fromkeys(_MEASURE_LABELS, '0.50')
    second = dict.fromkeys(_MEASURE_LABELS, '0.50')
    frozen = [
        label for label in _MEASURE_LABELS
        if first[label] == second[label] and first[label] != '未定'
    ]
    assert '倾市热高平概率' in frozen


def test_render_modules_contain_no_hardcoded_score_or_direction_literals() -> None:
    """纯渲染模块里不许出现比分/方向**硬编码**（用户 2026-12-11 的硬要求）。

    扫描范围只含「只做渲染」的模块：判别层（`score_direction_v3`、
    `score_attribution_rules`、`blade_deepseek_pipeline`）本来就该持有判据常量，
    不在扫描范围内——把它们算进来只会逼着判据散落成字面量。
    """
    offenders: list[str] = []
    pattern = re.compile(r"""['"](\d-\d)['"]""")
    for name in ('score_discrimination_report.py', 'match_data_matrix.py',
                 'sporttery_jc.py', 'blade_ml_engine.py'):
        source = (ROOT / name).read_text(encoding='utf-8').split('\n')
        for line_no, line in enumerate(source, 1):
            stripped = line.strip()
            if stripped.startswith('#'):
                continue
            match = pattern.search(stripped)
            if match:
                offenders.append(f'{name}:{line_no}: {match.group(1)}')
    assert offenders == [], f'渲染模块里写死了比分：{offenders}'


# --------------------------------------------------------------------------- #
# 六、固化特征：与场次无关的固定结论句式必须已经删除
# --------------------------------------------------------------------------- #
FROZEN_SENTENCES = (
    '顺水推舟式诱盘',
    '按第一法则剥离',
    '风险面干净，但仍按仓位纪律执行',
    '模型与市场暂无明显分歧',
    '通用铁律，长期有效',
    '1. 敬畏市场，严控仓位。',
    '继续按双口径分栏复算，两个分母不得互相替代',
    '这笔防范留在事实包',
    '保护态的比分分布被压平，首选比分可信度下降，优先看方向',
    '同模式重复下注会被集中定价，建议错开或减仓',
    '热门方向存在被做局可能，仓位下调并保留次选',
)


def _string_literals(path: Path) -> list[tuple[int, str]]:
    """文件里所有**字符串字面量**（含 f-string 片段），排除文档串与注释。

    按 AST 取而不是按行 grep：注释里为了说明「原来那句是什么」会提到旧句子，
    按行扫会把注释也判成违规，逼着人写不清缘由。

    `app_v84_hermes.py` 里那段内嵌模块源码（`_sources = {...}`，几 MB）整段跳过：
    它是构建脚本按兄弟模块生成的副本，改文案要在源模块里改、再重建；
    把它的陈旧副本算进判据只会让守卫在「改完但还没重建」这一刻假红。
    """
    import ast

    source = path.read_text(encoding='utf-8')
    skip_before, skip_after = _embedded_block_range(source)
    tree = ast.parse(source)
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, 'body', None)
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docstrings.add(id(body[0].value))

    def _skipped(line_no: int) -> bool:
        return skip_before <= line_no <= skip_after

    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in docstrings or _skipped(node.lineno):
                continue
            out.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr):
            if _skipped(node.lineno):
                continue
            parts = [
                value.value for value in node.values
                if isinstance(value, ast.Constant) and isinstance(value.value, str)
            ]
            if parts:
                out.append((node.lineno, ''.join(parts)))
    return out


def _embedded_block_range(source: str) -> tuple[int, int]:
    """内嵌模块块的源码行区间（`(起行, 止行)`）；没有该块时返回 `(0, 0)`。"""
    start_marker = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
    end_marker = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
    start = source.find(start_marker)
    end = source.find(end_marker)
    if start < 0 or end < 0:
        return 0, 0
    return source[:start].count('\n') + 1, source[:end].count('\n') + 1


def test_fixed_sentences_are_gone_from_the_codebase() -> None:
    """这些句子与场次无关，是本轮要清除的固化特征（用户 2026-12-11）。

    它们要么删掉、要么改成由本场读数填值；这里钉的是「不许原样回到**文案**里」。
    判据只看字符串字面量（注释里写「原来那句是什么」不算违规）。
    `tg_goal_table.py` 不在扫描范围（归另一条线）。
    """
    files = ['app_v84_hermes.py', 'blade_deepseek_pipeline.py',
             'score_discrimination_report.py', 'blade_ml_engine.py', 'match_data_matrix.py']
    hits: list[str] = []
    for name in files:
        for line_no, text in _string_literals(ROOT / name):
            for sentence in FROZEN_SENTENCES:
                if sentence in text:
                    hits.append(f'{name}:{line_no}: {sentence}')
    assert hits == [], f'固化句式又出现了：{hits}'


def test_lesson_fallback_no_longer_fabricates_a_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    """教训库为空时必须返回空串，不许造一条永远命中不了的假规则。"""
    monkeypatch.setattr(app, 'RULES_FILE', '/nonexistent/brain_rules.txt')
    assert app.load_brain_rules() == ''


def test_lesson_items_report_a_real_hit_or_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """教训匹配不到本场语境时，不许挂「通用铁律」这种不看数据的理由。"""
    monkeypatch.setattr(app, 'load_brain_rules',
                        lambda: '冷门场次降低仓位\n杯赛次回合注意保守', raising=False)
    items = app._ur_lesson_items({'cold_score': 0, 'cup_mode': '常规', 'big_small': '大球'})
    reasons = [str(item.get('reason') or '') for item in items]
    assert all('通用铁律' not in reason for reason in reasons), reasons
