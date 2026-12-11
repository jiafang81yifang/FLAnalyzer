"""唯一判定块：一份报告必须同时给两个比分、主推方向与大小球。

用户 2026-12-05 的要求：「系统识别判定必须给出 2 个比分赛果和其他预判赛果。」
四项（首选比分 / 次选比分 / 主推方向 / 大小球）取不到时**必须点名缺哪个输入**，
不许留空、不许印 `-`、不许只写「未形成」了事。

修前三个断点（实机 43 场日志）：

1. 仲裁方框的「备选」经常是 `-` —— `format_arbitration_box` 读的是仲裁自己的
   `final_second_score`，而它是「第一个有比分投票的模块」的次选，那个模块没给
   次选就是空串，不会回落到仲裁的次选。
2. 主推方向为空时只往 `anomaly_payload['predicted_result_absent_reason']` 写一句
   内部原因，报告上看不到。
3. 大小球 `final_ou` 缺盘口线时是空串，方框那行 `大小球: ` 就留空。

这里钉住的是**判定的取值链与渲染**，不是引擎的判据：引擎（
`critical_matrix_engine.py`）是用户逐字给定的，本 PR 一行不动。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')

BUILD = pipe.build_final_judgement


def _build_legacy(cm, arb, ou_line, **kwargs):
    """旧版签名适配：`build_final_judgement(cm, arb, line, ...)` → 新版 `(arb, line, ...)`。

    研判引擎删除后，本函数不再接受 `critical_matrix`——两个比分的唯一出处是仲裁。
    这些用例测的是判定块本身的契约（四项齐备、缺失点名、来源标签、说明行），
    仍然有效，所以在这里做一次**入参整形**而不是删用例：
    `cm` 里的首选/次选/主推赛果被合并进仲裁结果的同名字段。
    """
    a = dict(arb) if isinstance(arb, dict) else {}
    if isinstance(cm, dict):
        if cm.get('首选波胆') and not a.get('final_first_score'):
            a['final_first_score'] = cm['首选波胆']
        if cm.get('次选波胆') and not a.get('final_second_score'):
            a['final_second_score'] = cm['次选波胆']
        if cm.get('主推赛果') and not a.get('final_direction'):
            a['final_direction'] = cm['主推赛果']
    return pipe.build_final_judgement(a, ou_line, **kwargs)


BUILD_LEGACY = _build_legacy
LINES = pipe.format_final_judgement_lines
SECTION = pipe.format_final_judgement_section
DSA = pipe.DeepSeekAnalyzer

#: 渲染里绝不允许出现的「空值三兄弟」。
_EMPTY_TOKENS = ('None', 'null', '| 备选: -')


def _cm(**extra) -> dict:
    base = {
        'available': True,
        'reason': '',
        '主推赛果': '平',
        '首选波胆': '0-0',
        '次选波胆': '1-0',
        '首选博弈定性': '常规博弈留存',
        '次选博弈定性': '常规博弈留存',
    }
    base.update(extra)
    return base


def _arb(**extra) -> dict:
    base = {'final_first_score': '', 'final_second_score': ''}
    base.update(extra)
    return base


def _assert_no_empty_render(lines: list[str]) -> None:
    text = '\n'.join(lines)
    for token in _EMPTY_TOKENS:
        assert token not in text, f'渲染里出现了空值标记 {token!r}：\n{text}'
    for line in lines:
        # ` 标签: ` 后面不许什么都没有。
        if ': ' in line:
            assert line.split(': ', 1)[1].strip(), f'空值行：{line!r}'
        assert re.search(r':\s*-?$', line) is None, f'行尾是空或 `-`：{line!r}'


# --------------------------------------------------------------------------- #
# 1. 四项齐全
# --------------------------------------------------------------------------- #
def test_all_four_fields_form_a_complete_judgement() -> None:
    j = BUILD_LEGACY(_cm(), _arb(), 3.5, ou_pred='小球', match_name='甲 vs 乙', match_id='1347776')
    assert j['available'] is True
    assert j['missing'] == []
    assert j['primary_score'] == '0-0'
    assert j['secondary_score'] == '1-0'
    assert j['direction'] == '平'
    assert j['ou'] == '小'
    assert j['source'] == {
        'primary_score': 'arbitration',
        'secondary_score': 'arbitration',
        # 引擎的 `主推赛果` 与比分推出的方向一致（都是「平」），所以标签仍是引擎；
        # 不一致时它会变成 `derived_from_primary`（见第 8 节）。
        'direction': 'derived_from_primary',
        # 大小球**只从比分推**：`over_under_engine` 这一档已随本轮修复下线。
        'ou': 'score_vs_line',
    }
    lines = j['lines']
    assert len(lines) == 5, lines
    _assert_no_empty_render(lines)
    assert lines[0] == ' 首选比分: 0-0'
    assert lines[1] == ' 次选比分: 1-0'
    assert lines[2] == ' 主推方向: 平（由首选比分反推）'
    assert lines[3] == ' 大小球　: 小（盘口 3.50）'
    assert lines[4] == ' 来源: 比分=仲裁 / 方向=由首选比分反推 / 大小球=比分×盘口线'


def test_full_section_has_the_head_line_and_five_rows() -> None:
    j = BUILD_LEGACY(_cm(), _arb(), 3.5, ou_pred='小球')
    sec = SECTION(j)
    assert sec[0] == '🎯【最终判定】'
    assert len(sec) == 6
    _assert_no_empty_render(sec)


def test_rows_are_aligned_by_display_width_not_by_len() -> None:
    """四个标签都补到同一显示宽度：`大小球` 比 `首选比分` 少一个汉字，要补全角空格。"""
    def _w(text: str) -> int:
        return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in text)

    j = BUILD_LEGACY(_cm(), _arb(), 3.5, ou_pred='小球')
    label_rows = j['lines'][:4]
    colons = [ln.index(':') for ln in label_rows]
    assert len({_w(ln[:i]) for ln, i in zip(label_rows, colons)}) == 1, label_rows
    assert j['lines'][3] == ' 大小球\u3000: 小（盘口 3.50）'


# --------------------------------------------------------------------------- #
# 2. 次选回落
# --------------------------------------------------------------------------- #
def test_secondary_falls_back_to_arbitration_when_engine_has_none() -> None:
    j = BUILD_LEGACY(_cm(次选波胆=''), _arb(final_second_score='2-0'), 2.5, ou_pred='大球')
    assert j['secondary_score'] == '2-0'
    assert j['source']['secondary_score'] == 'arbitration'
    assert 'secondary_score' not in j['missing']
    assert ' 次选比分: 2-0' in j['lines']
    # 来源行必须说清次选是谁给的。
    assert '比分=仲裁' in '\n'.join(j['lines'])


# --------------------------------------------------------------------------- #
# 3. 次选与首选相同 → 视为缺，去回落；回落也没有就点名
# --------------------------------------------------------------------------- #
def test_secondary_equal_to_primary_is_not_a_second_score() -> None:
    j = BUILD_LEGACY(_cm(首选波胆='0-0', 次选波胆='0-0'), _arb(), 2.5, ou_pred='小球')
    assert j['secondary_score'] == ''
    assert 'secondary_score' in j['missing']
    rows = [ln for ln in j['lines'] if ln.startswith(' 次选比分:')]
    assert len(rows) == 1
    assert '0-0' in rows[0]  # 原因里要说清重复的是哪个比分
    assert '仲裁的次选比分与首选比分相同（0-0）' in rows[0]
    assert not rows[0].rstrip().endswith('-')
    assert '未形成' in rows[0]


def test_secondary_equal_to_primary_then_falls_back_to_arbitration() -> None:
    j = BUILD_LEGACY(_cm(首选波胆='0-0', 次选波胆='0-0'), _arb(final_second_score='1-1'), 2.5)
    assert j['secondary_score'] == '1-1'
    assert j['source']['secondary_score'] == 'arbitration'


def test_arbitration_secondary_equal_to_primary_is_rejected_too() -> None:
    j = BUILD_LEGACY(_cm(次选波胆=''), _arb(final_second_score='0-0'), 2.5)
    assert j['secondary_score'] == ''
    assert 'secondary_score' in j['missing']
    assert '仲裁的次选比分与首选比分相同（0-0）' in j['missing_detail']['secondary_score']


# --------------------------------------------------------------------------- #
# 4. 方向缺失 → 由首选比分反推，且自报家门
# --------------------------------------------------------------------------- #
def test_direction_is_derived_from_primary_when_engine_gives_none() -> None:
    j = BUILD_LEGACY(_cm(主推赛果='', 首选波胆='0-0', 次选波胆='1-0'), _arb(), 2.5)
    assert j['direction'] == '平'
    assert j['source']['direction'] == 'derived_from_primary'
    row = next(ln for ln in j['lines'] if '主推方向' in ln)
    assert '（由首选比分反推）' in row, row
    assert '方向=由首选比分反推' in '\n'.join(j['lines'])


def test_direction_cannot_be_derived_without_a_primary_score() -> None:
    j = BUILD_LEGACY({'available': False, 'reason': 'engine_unavailable'}, {}, 2.5)
    assert j['direction'] == ''
    assert 'direction' in j['missing']
    row = next(ln for ln in j['lines'] if '主推方向' in ln)
    assert '未形成' in row and '首选比分' in row


# --------------------------------------------------------------------------- #
# 5. 缺 ou_line → 点名，且绝不出现 2.5
# --------------------------------------------------------------------------- #
def test_missing_ou_line_is_named_and_never_replaced_by_2_5() -> None:
    j = BUILD_LEGACY(_cm(), _arb(), None)
    assert j['ou'] == ''
    assert 'ou' in j['missing']
    text = '\n'.join(j['lines'])
    assert '2.5' not in text, text
    row = next(ln for ln in j['lines'] if '大小球' in ln)
    # 缺项点名用**报告面中文名**（`ou_line` 是字段名，TG 报告面禁英文，
    # 用户 2026-12-11；渲染侧已改成「盘口线」）。两条硬约束不变：
    # 既要说清「未形成」，也要点名缺的是哪一项。
    assert '未形成' in row and '盘口线未取到' in row, row
    assert '缺 盘口线' in row, row
    assert j['missing_detail']['ou'] == '盘口线未取到'
    _assert_no_empty_render(j['lines'])


def test_zero_and_negative_lines_are_treated_as_missing() -> None:
    for bad in (0, 0.0, -1.5, '不是数字'):
        j = BUILD_LEGACY(_cm(), _arb(), bad)
        assert 'ou' in j['missing'], bad
        assert '2.5' not in '\n'.join(j['lines']), bad


# --------------------------------------------------------------------------- #
# 6. 全缺
# --------------------------------------------------------------------------- #
def test_everything_missing_still_renders_a_named_reason_per_row() -> None:
    j = BUILD_LEGACY({'available': False, 'reason': 'engine_inputs_missing', 'missing': ['ou_line']}, {}, None)
    assert j['available'] is False
    assert set(j['missing']) == {'primary_score', 'secondary_score', 'direction', 'ou'}
    rows = [ln for ln in j['lines'] if ln.startswith(' ')]
    _assert_no_empty_render(j['lines'])
    for field, keyword in (
        ('首选比分', '缺 首选比分'),
        ('次选比分', '缺 次选比分'),
        ('主推方向', '缺 主推方向'),
        ('大小球　', '缺 盘口线'),
    ):
        row = next(ln for ln in rows if ln.startswith(f' {field}:'))
        assert keyword in row, row
    assert any(ln.startswith('⚠️ 本场判定不完整') for ln in j['lines'])
    warn = next(ln for ln in j['lines'] if ln.startswith('⚠️ 本场判定不完整'))
    for name in ('首选比分', '次选比分', '主推方向', '大小球'):
        assert name in warn, warn
    assert '仲裁未给出首选比分' in j['missing_detail']['primary_score']


def test_absent_reason_from_payload_reaches_the_report() -> None:
    """`predicted_result_absent_reason` 以前只躺在 payload 里，现在要出现在报告上。"""
    why = '仲裁未给出主推赛果（engine_unavailable）'
    j = BUILD_LEGACY({'available': False, 'reason': 'engine_unavailable'}, {}, None, absent_reason=why)
    assert why in j['missing_detail']['direction']
    assert why in '\n'.join(j['lines'])


# --------------------------------------------------------------------------- #
# 7. 方框不再出 `-`
# --------------------------------------------------------------------------- #
def _box_result(**extra) -> dict:
    base = {
        'final_direction': '胜', 'direction_code': 'home', 'final_ou': '小',
        'lock_type': '', 'mean_gap_ratio_audit': {}, 'manipulation_stripped': True,
        'logic_consistency': {'direction_unanimous': False, 'direction_margin': 0.13},
        'writes_first_score': False,
    }
    base.update(extra)
    return base


def test_arbitration_box_takes_its_backup_score_from_the_judgement() -> None:
    """引擎有次选、仲裁没有次选：`备选:` 后面必须是判定块的次选，不是 `-`。"""
    judgement = BUILD_LEGACY(_cm(次选波胆='1-0'), _arb(final_second_score=''), 2.5, ou_pred='小球')
    assert judgement['secondary_score'] == '1-0'
    box = app.format_arbitration_box(
        _box_result(), 8, 50.0, '0-0', '', judgement=judgement,
    )
    row = next(ln for ln in box if '备选:' in ln)
    assert '备选: 1-0' in row, row
    assert not row.rstrip('║ ').endswith('-')


def test_arbitration_box_reads_the_judgement_off_the_result_when_not_passed() -> None:
    judgement = BUILD_LEGACY(_cm(次选波胆='1-0'), _arb(), 2.5)
    box = app.format_arbitration_box(
        _box_result(final_judgement=judgement), 8, 50.0, '0-0', '',
    )
    assert '备选: 1-0' in '\n'.join(box)


def test_arbitration_box_never_prints_a_dash_when_nothing_is_known() -> None:
    box = app.format_arbitration_box(_box_result(), 8, 50.0, '0-0', '')
    row = next(ln for ln in box if '备选:' in ln)
    assert '备选: 未形成（缺 次选比分）' in row, row
    assert not row.rstrip('║ ').endswith('-')


def test_arbitration_box_still_uses_the_passed_second_when_no_judgement() -> None:
    """旧调用方（不给判定块）行为不变：形参有值就用形参。"""
    box = app.format_arbitration_box(_box_result(), 8, 50.0, '3-1', '0-2')
    assert '候选: 3-1 | 备选: 0-2' in '\n'.join(box)


# --------------------------------------------------------------------------- #
# 8. 方向与比分恒等：**比分赢**，引擎那一路降级为参考
# --------------------------------------------------------------------------- #
def test_direction_always_follows_the_primary_score() -> None:
    """首选 0-0（方向「平」），引擎的 `主推赛果` 却说「负」：结论必须是「平」。

    用户 2026-12-07 的裁决：三格由同一个比分派生，构造上不许打架。引擎的
    `主推赛果` 因此**不再是结论的来源**——它与比分推出的方向不一致时，另起一行
    说明（`lock_note` 之外的 engine 侧说明由 `source` 自报），结论永远跟比分走。
    """
    j = BUILD_LEGACY(_cm(主推赛果='负', 首选波胆='0-0', 次选波胆='1-0'), _arb(), 2.5)
    assert j['direction'] == '平', j
    assert j['source']['direction'] == 'derived_from_primary', j['source']
    row = next(ln for ln in j['lines'] if '主推方向' in ln)
    assert '由首选比分反推' in row, row


def test_direction_has_exactly_one_source_in_the_assembly_code() -> None:
    """装配代码里方向只有**一条**取值链：首选比分，没有第二处改写。"""
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.index('def build_final_judgement(')
    end = source.index('def _fj_ou_text(')
    body = source[start:end]
    # 只有一处赋值，且它读的是 `verdict_from_score`（比分派生的唯一出处）。
    assert body.count("judgement['direction'] =") == 1, body
    assert "_from_score.get('wdl')" in body, body
    # 引擎的 `主推赛果` 不再参与结论：它最多用来判断 source 标签。
    assert "judgement['direction'] = _cm_dir" not in body, body


# --------------------------------------------------------------------------- #
# 9. 装配进正文：位置在研判正文之前
# --------------------------------------------------------------------------- #
def test_report_puts_the_judgement_section_before_the_analysis_body() -> None:
    """【最终判定】必须排在研判正文之前。

    原断言还要求它排在引擎那一段之后——那一段随引擎删除，已不存在，
    所以这里只钉「判定块 → 正文」这一条顺序不变式（它才是读者关心的位置）。
    """
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲 vs 乙 2026-12-05 03:30',
        ds_payload={
            'unified_arbitration': {'final_first_score': '0-0', 'final_second_score': '2-0'},
            'ou_line': 3.5,
            'big_small': '小球',
        },
        deepseek_section_lines=['🧠【DeepSeek 数据分析研判报告】', '  正文正文'],
        home='甲', away='乙',
    )
    text = '\n\n'.join(sections)
    assert '🎯【最终判定】' in text
    order = [text.find(m) for m in ('🎯【最终判定】', 'DeepSeek 数据分析研判报告')]
    assert all(i >= 0 for i in order), order
    assert order == sorted(order), order
    assert '【最终判定】' in DSA.REGISTERED_TG_SECTIONS
    assert not DSA._section_is_empty(text, '【最终判定】')


def test_report_section_names_what_is_missing() -> None:
    """缺 ou_line 的场次：正文那一节要写「盘口线未取到」，而不是空白。"""
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲 vs 乙 2026-12-05 03:30',
        ds_payload={'unified_arbitration': {'final_first_score': '0-0'}},
        home='甲', away='乙',
    )
    text = '\n\n'.join(sections)
    assert '🎯【最终判定】' in text
    assert '盘口线未取到' in text
    assert '⚠️ 本场判定不完整' in text
    assert '2.5' not in text


def test_report_omits_the_section_when_there_is_no_judgement_input_at_all() -> None:
    sections = DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲 vs 乙 2026-12-05 03:30',
        theo_mkt_31_pack={'available': True, 'rows': []},
        home='甲', away='乙',
    )
    assert '🎯【最终判定】' not in '\n\n'.join(sections)


# --------------------------------------------------------------------------- #
# 10. 合规：这一节不能出现被禁的推荐话术
# --------------------------------------------------------------------------- #
def test_judgement_text_passes_the_banned_word_guard() -> None:
    """`scripts/sweep_100k_e2e.py` 的 E6 禁令：裸「首选/次选」算推荐话术。

    这一节是**新加进正文**的，它必须自己就合规，不能靠别处先删词。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        'sweep_100k_e2e', str(ROOT / 'scripts' / 'sweep_100k_e2e.py'),
    )
    sweep = importlib.util.module_from_spec(spec)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(sweep)

    cases = [
        BUILD_LEGACY(_cm(), _arb(), 3.5, ou_pred='小球'),
        BUILD_LEGACY(_cm(次选波胆=''), _arb(final_second_score='2-0'), 2.5),
        BUILD_LEGACY(_cm(首选波胆='0-0', 次选波胆='0-0'), _arb(), 2.5),
        BUILD_LEGACY({'available': False, 'reason': 'engine_inputs_missing'}, {}, None,
              absent_reason='仲裁未给出主推赛果（engine_inputs_missing）'),
        BUILD_LEGACY(_cm(主推赛果=''), _arb(), None),
    ]
    for judgement in cases:
        text = '\n'.join(SECTION(judgement))
        stripped = text
        for allowed in sweep.BANNED_ALLOWED:
            stripped = stripped.replace(allowed, '')
        for word in sweep.BANNED_WORDS:
            assert word not in stripped, f'判定块里出现被禁词 {word!r}：\n{text}'


# --------------------------------------------------------------------------- #
# 11. 引擎不动：判据仍是逐字给定的那一份
# --------------------------------------------------------------------------- #
