"""每场 TG 报告抬头必须逐字符等于 `[周X NNN] 队名 vs 队名 年-月-日 时间`。

用户给的规范是硬性的：

* 三段，单个空格分隔，`[` `]` `vs` 都是 ASCII，`vs` 小写；
* `[周X NNN]` **照抄数据源**（`周六915` 就印 `[周六915]`，不重拼星期、不补零、
  不改位数）；
* 日期时间是 `2026-11-28 03:30`（4 位年、补零月日、24 小时制、补零时分）；
* 抬头里不许有任何装饰（`📌`、轮次、联赛、赔率、emoji 全部不许）；
* 缺件不许静默输出半截抬头，缺的那段写 `未形成（…）`。

**期望值全部是手抄的字面量常量**：没有一条断言用 `format(...)` / `strftime`
现算期望值——现算等于拿同一套逻辑证明自己，渲染器改错时测试会跟着一起错。
时钟无关：本文件只在 fixture 里放写死的日期，不读 `datetime.now()`。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

# 手抄的期望抬头（由实现产出后逐字符抄进来，不是现算）。
FIXTURE_KICKOFF = '2026-11-28 03:30'
FIXTURE_HEADER = '[周六915] 主队28 vs 客队38 2026-11-28 03:30'
FIXTURE_HEADER_FRI = '[周五002] 海登海姆 vs 纽伦堡 2026-11-28 03:30'
NOT_FORMED_NO = '未形成（缺赛号）'
NOT_FORMED_TIME = '未形成（缺开球时间）'
NOT_FORMED_TEAMS = '未形成（缺队名）'


# --------------------------------------------------------------------------- #
# 1. 格式化器本身：逐字符
# --------------------------------------------------------------------------- #
def test_header_is_exactly_the_three_segments() -> None:
    """`[周X NNN] 队名 vs 队名 年-月-日 时间`，逐字符。"""
    got = DSA.format_tg_match_header(
        '主队28 vs 客队38', kickoff=FIXTURE_KICKOFF, match_no='周六915',
    )
    assert got == FIXTURE_HEADER, got


def test_match_number_is_copied_verbatim_from_the_source() -> None:
    """`周六915` 照抄：不重拼「周」+星期几、不补零成三位以外的位数。"""
    assert DSA.format_tg_match_header('甲 vs 乙', FIXTURE_KICKOFF, '周六915') == (
        '[周六915] 甲 vs 乙 2026-11-28 03:30'
    )
    # 数据源给一位数就不补成三位；给三位就是三位。
    assert DSA.format_tg_match_header('甲 vs 乙', FIXTURE_KICKOFF, '周日7') == (
        '[周日7] 甲 vs 乙 2026-11-28 03:30'
    )
    assert DSA.format_tg_match_header('甲 vs 乙', FIXTURE_KICKOFF, '周一001') == (
        '[周一001] 甲 vs 乙 2026-11-28 03:30'
    )


def test_kickoff_stamp_pads_and_uses_24_hour_clock() -> None:
    """年 4 位、月日补零、24 小时制、时分补零。"""
    assert pipe.format_kickoff_stamp('2026-1-2 3:05') == '2026-01-02 03:05'
    assert pipe.format_kickoff_stamp('2026/11/28 23:59') == '2026-11-28 23:59'
    assert pipe.format_kickoff_stamp('2026-11-28T03:30:00') == '2026-11-28 03:30'
    # 已经是目标形状时幂等，不会把补零再加一遍或改成 12 小时制。
    assert pipe.format_kickoff_stamp('2026-11-28 03:30') == '2026-11-28 03:30'
    # 认不出就是空串：不猜、不补默认值。
    assert pipe.format_kickoff_stamp('待定') == ''
    assert pipe.format_kickoff_stamp('') == ''
    assert pipe.format_kickoff_stamp('2026-13-40 25:61') == ''


def test_header_has_no_decoration_at_all() -> None:
    """抬头里没有 📌、没有竖线、没有联赛/轮次/赔率，只有三段。"""
    got = DSA.format_tg_match_header(
        '海登海姆 vs 纽伦堡', kickoff=FIXTURE_KICKOFF, match_no='周五002',
    )
    assert got == FIXTURE_HEADER_FRI, got
    for banned in ('📌', '|', '｜', '轮', '英超', '赔率'):
        assert banned not in got, f'{banned!r} 不该出现在抬头里: {got!r}'
    assert got.count(' ') == 5, got          # 3 个段分隔 + 日期与时间之间 1 个
    assert got.split(' ')[1] == '海登海姆' and got.split(' ')[3] == '纽伦堡'
    assert ' VS ' not in got


def test_evening_kickoff_stays_in_24_hour_form() -> None:
    """23:30 不许被写成 11:30：24 小时制是硬要求。"""
    assert DSA.format_tg_match_header('甲 vs 乙', '2026-11-28 23:30', '周六001') == (
        '[周六001] 甲 vs 乙 2026-11-28 23:30'
    )


def test_header_is_idempotent_on_an_already_canonical_line() -> None:
    """喂一条已合规的抬头，原样返回（不然历史记录会被反复改写）。

    反向验证：把「已合规直接返回」删掉，`VS` 大小写规整会把 ` vs ` 之外的
    东西也改一遍、并且 `📌` 剥除会作用到已合规串上——这条会红。
    """
    once = DSA.format_tg_match_header('甲 vs 乙', FIXTURE_KICKOFF, '周六001')
    twice = DSA.format_tg_match_header(once, FIXTURE_KICKOFF, '周六001')
    assert once == twice == '[周六001] 甲 vs 乙 2026-11-28 03:30'


def test_legacy_pinned_header_is_rewritten_not_passed_through() -> None:
    """历史落盘的旧抬头（带 📌）必须被改写成新形状，不能原样漏出去。"""
    legacy = '📌 [周五002] 海登海姆 vs 纽伦堡 2026-11-28 03:30'
    assert DSA.format_tg_match_header(legacy, FIXTURE_KICKOFF, '周五002') == FIXTURE_HEADER_FRI


def test_uppercase_vs_is_normalised_to_lowercase() -> None:
    assert DSA.format_tg_match_header('甲队 VS 乙队', FIXTURE_KICKOFF, '周六001') == (
        '[周六001] 甲队 vs 乙队 2026-11-28 03:30'
    )


# --------------------------------------------------------------------------- #
# 2. 缺件：不输出半截抬头，缺项可见
# --------------------------------------------------------------------------- #
def test_missing_match_number_is_named_not_omitted() -> None:
    got = DSA.format_tg_match_header('甲 vs 乙', FIXTURE_KICKOFF, '')
    assert got == f'{NOT_FORMED_NO} 甲 vs 乙 2026-11-28 03:30', got


def test_missing_kickoff_is_named_not_omitted() -> None:
    got = DSA.format_tg_match_header('甲 vs 乙', '', '周六001')
    assert got == f'[周六001] 甲 vs 乙 {NOT_FORMED_TIME}', got


def test_missing_team_is_named_not_omitted() -> None:
    got = DSA.format_tg_match_header('甲队', FIXTURE_KICKOFF, '周六001')
    assert got == f'[周六001] 甲队 vs {NOT_FORMED_TEAMS} 2026-11-28 03:30', got


def test_all_three_missing_still_names_each_gap() -> None:
    got = DSA.format_tg_match_header('', '', '')
    assert got == f'{NOT_FORMED_NO} {NOT_FORMED_TEAMS} {NOT_FORMED_TIME}', got


# --------------------------------------------------------------------------- #
# 3. 真实 emit：主发报路径的第一行
# --------------------------------------------------------------------------- #
FID = '1338958'
REC_MATCH = '海登海姆 vs 纽伦堡'
REC_CN = '[周五002] 海登海姆 vs 纽伦堡'

_ALL_31 = list(pipe.JCZQ_ALL_OPTIONS)


def _jc31() -> dict[str, float]:
    return {option: round(3.4 + (i % 12) * 1.27, 2) for i, option in enumerate(_ALL_31)}


def _record() -> dict:
    jc = _jc31()
    return {
        'id': FID, 'match': REC_MATCH, 'cn_name': REC_CN, 'no': '周五002',
        'status': 'pending', 'time': FIXTURE_KICKOFF, 'match_time': FIXTURE_KICKOFF,
        'kickoff_source': 'okooo_match_time', 'okooo_match_id': '1347776',
        'pipeline_scrape_done': True, 'pipeline_phase': 'scrape',
        'predicted_score': '2-1', 'second_score': '1-0', 'predicted_result': '胜',
        'lam_h': 1.45, 'lam_a': 1.10, 'lambda_home': 1.45, 'lambda_away': 1.10,
        'correct_score_page_avg': {k: round(6.4 + i * 0.9, 2) for i, k in enumerate(_ALL_31)},
        'correct_score_books_avg': {k: round(6.5 + i * 0.8, 2) for i, k in enumerate(_ALL_31)},
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
        'six_market_mobile': {
            'asian_handicap': -0.5, 'ou_line': 2.5,
            'odds_1x2': {'Home': 1.9, 'Draw': 3.5, 'Away': 4.1},
            'jc_handicap': -1,
            'total_goals_odds': {'2': 3.4, '3': 3.8},
            'htft_odds': {'胜胜': 3.2, '平平': 6.2},
        },
    }


def _emit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    rec = _record()
    bundle = app.rebuild_pipeline_bundle_from_history(dict(rec), fid=FID, cn_name=rec['match'])
    rec['pipeline_report_bundle'] = bundle
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({FID: rec}, ensure_ascii=False), encoding='utf-8')
    sent: list[str] = []

    def _send(text, parse_mode=None):
        sent.append(str(text or ''))
        return True

    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist))
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '-1001234567890')
    monkeypatch.setattr(app, 'TG_PROXIES', None)
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE',
                        {'captured': '-1001234567890', 'printed': ''})
    monkeypatch.setattr(app, 'send_judgment_report_tg', _send)
    monkeypatch.setattr(app, 'send_tg', _send)
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts', lambda *a, **k: False)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    # 「发不发」与被测的抬头正交：桩掉闸门，避免写死的日期一过就拿到空投递。
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    monkeypatch.setattr(pipe, 'deepseek_chat_completion',
                        lambda messages=None, *a, **k: (
                            '🧠【DeepSeek 数据分析研判报告】\n'
                            '方向锁判定报告 台账01｜三者作用｜缺失判定｜命中率改进\n'
                            '①比分 2-1 ②比分 1-0\n'
                        ), raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_ERROR', '', raising=False)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(
            {'id': FID, 'cn_name': REC_CN, 'time': FIXTURE_KICKOFF,
             'kickoff_source': 'okooo_match_time'}, i=0, total=1)
    return sent


def _first_header_line(sent: list[str]) -> str:
    for text in sent:
        for line in text.splitlines():
            candidate = line.strip().removeprefix('<b>').removesuffix('</b>')
            if candidate.startswith('[') and ' vs ' in candidate:
                return candidate
    return ''


def _first_delivered_line(sent: list[str]) -> str:
    """第一条非空消息的第一行（剥掉 HTML 加粗标签与分页标记）。"""
    for text in sent:
        for line in text.splitlines():
            candidate = line.strip().removeprefix('<b>').removesuffix('</b>')
            if candidate:
                return candidate
    return ''


def test_stage2_emit_first_line_is_the_canonical_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """主发报路径（阶段2 emit）交付的第一条消息的第一行逐字符合规。

    反向验证见报告：去掉开球时间段、`vs` 改 `VS`、时间改 12 小时制，
    这条分别红在 `== FIXTURE_HEADER_FRI` 那行。
    """
    sent = _emit(monkeypatch, tmp_path)
    assert sent, 'nothing was delivered'
    assert _first_delivered_line(sent) == FIXTURE_HEADER_FRI, _first_delivered_line(sent)


def test_gap_banner_never_precedes_the_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """抬头永远是第一条消息的第一行。

    这条守卫的来历：修复前 `tg_report` 的顺序是「缺口横幅 → 抬头」，
    `_first_delivered_line` 拿到的是 `⚠️【本场缺口（先说清楚，不影响出报）】`。
    2026-12-06 用户要求关掉那一段，装配点已摘除；守卫改成**双向**——
    既要求抬头仍在首行，也要求那段不许以任何形式顶回来。
    """
    sent = _emit(monkeypatch, tmp_path)
    assert sent, 'nothing was delivered'
    body = sent[0]
    assert _first_delivered_line(sent) == FIXTURE_HEADER_FRI, _first_delivered_line(sent)
    assert '本场缺口' not in body, body[:300]


# --------------------------------------------------------------------------- #
# 4. 包缺失出口：抬头同形状，order 不再塞进抬头
# --------------------------------------------------------------------------- #
def test_pack_absent_report_also_opens_with_the_canonical_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """`_emit_pack_absent_report` 的抬头同样是三段，order 另起一行。"""
    rec = {
        'id': 'm1', 'match': '甲队 vs 乙队', 'cn_name': '[周六001] 甲队 vs 乙队',
        'no': '周六001', 'order': '4001', 'status': 'pending',
        'time': '2026-11-30 20:00', 'match_time': '2026-11-30 20:00',
        'kickoff_source': 'okooo_match_time', 'okooo_match_id': '1347776',
    }
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({'m1': rec}, ensure_ascii=False), encoding='utf-8')
    sent: list[str] = []

    def _send(text, parse_mode=None):
        sent.append(str(text or ''))
        return True

    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist))
    monkeypatch.setattr(app, 'send_judgment_report_tg', _send)
    monkeypatch.setattr(app, 'send_tg', _send)
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts', lambda *a, **k: False)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(
            {'id': 'm1', 'cn_name': rec['cn_name'], 'time': rec['time'],
             'kickoff_source': 'okooo_match_time'}, i=0, total=1)
    body = '\n'.join(t for t in sent if t)
    assert body.strip(), 'nothing was sent'
    first = body.splitlines()[0].strip()
    assert first == '[周六001] 甲队 vs 乙队 2026-11-30 20:00', first
    assert '4001' in body, 'order 号必须还在正文里（只是不塞进抬头）'


# --------------------------------------------------------------------------- #
# 5. 复盘出口：每场一条，抬头同形状
# --------------------------------------------------------------------------- #
def test_post_match_review_per_match_message_opens_with_the_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`post_match_review` 的逐场复盘消息抬头同形状（不是「汇总」那条）。"""
    history = {
        'm1': {'status': 'completed', 'match': '海登海姆 vs 纽伦堡', 'no': '周五002',
               'time': FIXTURE_KICKOFF, 'predicted_score': '2-1', 'second_score': '1-0',
               'actual_score': '2-1', 'big_small': '大',
               'top15_scores': [('2-1', {'prob': 0.2}), ('1-0', {'prob': 0.1})]},
    }
    sent: list[str] = []
    monkeypatch.setattr(app, 'load_json', lambda *a, **k: history)
    monkeypatch.setattr(app, 'send_tg', lambda text, *a, **k: sent.append(str(text)) or True)
    monkeypatch.setattr(app, '_ds_flash_takeover', lambda *a, **k: '')
    monkeypatch.setattr(app, '_review_match_facts', lambda *a, **k: 'facts')
    # 只关心逐场那条；汇总/教训/表现分析在这里没有稳定输入，静默掉。
    for name in ('save_hit_history', 'save_brain_rules'):
        if hasattr(app, name):
            monkeypatch.setattr(app, name, lambda *a, **k: None)
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.post_match_review()
    per_match = [t for t in sent if '深度统计复盘' in t]
    assert per_match, f'逐场复盘消息没发出来: {sent[:3]}'
    assert per_match[0].splitlines()[0] == FIXTURE_HEADER_FRI, per_match[0][:200]


# --------------------------------------------------------------------------- #
# 6. 统一研判出口：抬头顶到第一行
# --------------------------------------------------------------------------- #
def test_unified_report_telegram_opens_with_the_header() -> None:
    """`🧭【统一研判】` 那条的第一行必须是抬头本身。"""
    report = app.build_unified_analysis_report(_record(), source='telegram')
    text = app.format_unified_report_telegram(report)
    assert text.splitlines()[0] == FIXTURE_HEADER_FRI, text[:200]


def test_unified_report_cli_opens_with_the_header() -> None:
    """CLI 出口（「研判」指令推的就是它）第一行同样是抬头。"""
    report = app.build_unified_analysis_report(_record(), source='cli')
    text = app.format_unified_report_cli(report)
    assert text.splitlines()[0] == FIXTURE_HEADER_FRI, text[:200]
