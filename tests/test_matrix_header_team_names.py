"""r11 实机日志：同一场报告一边打出完整队名，一边 `[矩阵抬头] 主客队名均缺失`。

两条真实路径，两个根因，各自钉一组守卫：

1. **阶段1 五阶绞杀矩阵**（`execute_15to2_matrix`，每场必走）：队名不是从
   `cn_name` 取，而是用正则去 DeepSeek Step1/Step2 **模型原文的首行**里找
   `A vs B`。模型首行写不写对阵、怎么写，每场都不一样——这就是 45 场里
   006/009/011/012 告警、007/008/010 不告警的原因。
2. **阶段2 发报**（`emit_pipeline_deepseek_tg_report`）：补发循环把
   `rec['match'] or rec['cn_name'] or str(fid)` 当 `cn_name` 传进来，记录的
   `match` 一旦是澳客 Match ID（`1335616`），重建出来的 `ds_payload['match']`
   就是这串数字，31 表补渲染（`_apply_rendered_pack_tables`）切不出队名。

形状一律照抄实机：`[竞彩-周六0NN] 队名 vs 队名`、无空格 `埃沃斯堡VS斯图加特`、
fid / `match` 为澳客数字 Match ID。
"""
from __future__ import annotations

import ast
import contextlib
import html
import importlib
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe_mod = importlib.import_module('blade_deepseek_pipeline')
okooo = importlib.import_module('okooo_mobile_cs')
DSA = pipe_mod.DeepSeekAnalyzer
FIXTURES = Path(__file__).resolve().parent / 'fixtures'

MATCH_ID = '1335616'
T31_HEAD = '📈【31项市均×竞彩对比表】'
CM_HEAD = '五阶绞杀'
WARN_TAG = '[矩阵抬头]'
#: 抬头行里不许出现的「像 Match ID 的纯数字」（5 位以上，赛号 006 之类不算）。
BARE_ID_RE = re.compile(r'(?<!\d)\d{5,}(?!\d)')

#: (cn_name 实机形状, 期望矩阵抬头)
REAL_SHAPES = [
    ('[竞彩-周六006] 桑坦德竞技 vs 拉科', ' 桑坦德竞技 对 拉科'),
    ('桑坦德竞技 vs 拉科', ' 桑坦德竞技 对 拉科'),
    ('埃沃斯堡VS斯图加特', ' 埃沃斯堡 对 斯图加特'),
    ('[竞彩-周日017] 埃沃斯堡VS斯图加特', ' 埃沃斯堡 对 斯图加特'),
]


# --------------------------------------------------------------------------- #
# 公共：一条阶段1 跑完的记录 + 真实阶段2 入口（网络全部短路）
# --------------------------------------------------------------------------- #
def _stub_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'scrape_okooo_detail', lambda *a, **k: {})
    for name in (
        'scrape_okooo_mobile_cs_zuizhi', 'scrape_okooo_mobile_six_markets',
        'scrape_okooo_mobile_lineup', 'scrape_okooo_mobile_exchange_pnl',
        'scrape_okooo_mobile_ah_ou_books', 'fetch_jczq31',
    ):
        monkeypatch.setattr(okooo, name, lambda *a, **k: {'available': False}, raising=False)


def _stage1_record(**names: Any) -> dict[str, Any]:
    """阶段1 已落盘的记录：31/31 市均 + 竞彩31 + 冻结 λ 都在，队名字段由调用方给。"""
    text = okooo.decode_okooo_html((FIXTURES / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (FIXTURES / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    merged = okooo.merge_cs31(page['page_avg'], page['books_avg'], jc)
    rec: dict[str, Any] = {
        'id': MATCH_ID, 'no': '周六006', 'status': 'pending',
        'time': '2026-12-06 20:00', 'match_time': '2026-12-06 20:00',
        'kickoff_source': 'okooo_match_time',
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
        'league': '西乙', 'okooo_match_id': MATCH_ID,
        'six_market_mobile': {
            'asian_handicap': -0.5, 'ou_line': 2.5,
            'odds_1x2': {'Home': 1.9, 'Draw': 3.5, 'Away': 4.1},
            'jc_handicap': -1,
        },
    }
    rec.update(names)
    return rec


def _emit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
          rec: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """跑阶段2 补发循环的真实入口，返回 (stdout, 发出去的正文, 落盘记录)。

    `m_obj['cn_name']` 用的是补发循环（auto_run 末尾「阶段2补发」）的原表达式，
    记录 `match` 是数字 ID 时它传进来的就是这串数字。
    """
    _stub_network(monkeypatch)
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({MATCH_ID: rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist))
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    monkeypatch.setattr(
        app, 'enrich_history_okooo_cs_facts',
        lambda rec, cn_name='', force_rescrape=False: True,
    )
    monkeypatch.setattr(DSA, 'analyze_match_judgment', staticmethod(
        lambda payload=None, *a, **k: {
            'available': True, 'error': '', 'model': 'test', 'content': '① 2-1 ② 1-0'}))
    sent: list[str] = []

    def _capture(text: Any, *a: Any, **k: Any) -> bool:
        sent.append(str(text))
        return True

    monkeypatch.setattr(app, 'send_judgment_report_tg', _capture)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    m_obj = {
        'id': MATCH_ID,
        'cn_name': rec.get('match') or rec.get('cn_name') or str(MATCH_ID),
        'time': '2026-12-06 20:00', 'kickoff_source': 'okooo_match_time',
    }
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(m_obj, i=0, total=1)
    body = html.unescape(re.sub(r'<[^>]+>', '', '\n'.join(sent)))
    on_disk = json.loads(hist.read_text(encoding='utf-8'))[MATCH_ID]
    return buf.getvalue(), body, on_disk


def _header_after(body: str, head: str) -> str:
    """段标题的下一行就是矩阵抬头。"""
    lines = body.splitlines()
    for idx, line in enumerate(lines):
        if head in line and idx + 1 < len(lines):
            return lines[idx + 1]
    raise AssertionError(f'正文里没有「{head}」段：\n{body[:1500]}')


# --------------------------------------------------------------------------- #
# 1. 阶段1 五阶绞杀矩阵：队名从 cn_name 来，不看模型首行
# --------------------------------------------------------------------------- #
_PROBS = {
    '1-0': 0.16, '2-0': 0.15, '2-1': 0.14, '3-0': 0.10, '3-1': 0.09,
    '1-1': 0.07, '2-2': 0.05, '0-1': 0.05, '0-0': 0.04, '1-2': 0.04,
    '0-2': 0.03, '3-2': 0.03, '4-0': 0.02, '4-1': 0.02, '0-3': 0.01,
}
#: DeepSeek Step1 的真实开头之一：首行不写对阵，对阵在第二行，且带赛事号前缀。
_MODEL_PROSE_FIRST = '好的，下面按步骤分析庄家敞口与资金风控点。\n赛事：[竞彩-周六006] 桑坦德竞技 vs 拉科'


def _stage1_cm(cn_name: str, ai_report: str) -> tuple[str, str]:
    payload: dict[str, Any] = {}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _first, _second, note = app.execute_15to2_matrix(
            dict(_PROBS), {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2}, -0.5, 2.5,
            lam_h=1.45, lam_a=1.10, ai_report=ai_report,
            anomaly_payload_out=payload, match_name=cn_name,
        )
    return buf.getvalue(), str(note or '')


@pytest.mark.parametrize(('cn_name', 'expected'), REAL_SHAPES)
def test_stage1_critical_matrix_takes_team_names_from_cn_name(cn_name: str, expected: str) -> None:
    """模型首行没写对阵 → 修前「主客队名均缺失」；修后抬头就是 cn_name 里的队名。"""
    log, note = _stage1_cm(cn_name, _MODEL_PROSE_FIRST)
    assert expected in note.splitlines(), note[-1500:]
    assert WARN_TAG not in log, log[-1500:]


@pytest.mark.parametrize('ai_report', [
    '[Step1 API调用失败，使用默认信号]\n[Step2 API调用失败，使用默认信号]',
    '## 【必发交易量分析】\n1. 主胜赔率 1.9',
    '**埃沃斯堡 vs 斯图加特** 资金分析',
])
def test_stage1_header_does_not_depend_on_model_wording(ai_report: str) -> None:
    """同一场比赛，模型怎么开头都必须是同一个抬头（修前：随模型首行时有时无/带 `**`）。"""
    log, note = _stage1_cm('[竞彩-周日017] 埃沃斯堡VS斯图加特', ai_report)
    assert ' 埃沃斯堡 对 斯图加特' in note.splitlines(), note[-1500:]
    assert WARN_TAG not in log, log[-1500:]


def test_analyze_match_hands_cn_name_to_the_critical_matrix() -> None:
    """`analyze_match` 是 `execute_15to2_matrix` 唯一的生产调用点：必须把 `cn_name` 传进去。

    analyze_match 离线跑不起来（抓取 + 两次模型调用），所以这条钉在 AST 上：
    少了这个关键字，阶段1 抬头就又回到「从模型首行猜」。
    """
    tree = ast.parse((ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8'))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == 'analyze_match')
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)
             and getattr(n.func, 'id', '') == 'execute_15to2_matrix']
    assert calls, 'analyze_match 里找不到 execute_15to2_matrix 调用'
    for call in calls:
        kw = {k.arg: k.value for k in call.keywords}
        assert 'match_name' in kw, ast.unparse(call)[:200]
        assert ast.unparse(kw['match_name']) == 'cn_name', ast.unparse(kw['match_name'])


# --------------------------------------------------------------------------- #
# 2. 阶段2：记录 match 是数字 Match ID、cn_name 是真实对阵
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(('cn_name', 'expected'), REAL_SHAPES)
def test_stage2_31_table_header_uses_cn_name_when_match_is_a_match_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cn_name: str, expected: str,
) -> None:
    """复现：`match=1335616`、`cn_name` 为实机对阵 → 31 表抬头必须是真实队名，0 次告警。"""
    log, body, _disk = _emit(monkeypatch, tmp_path, _stage1_record(cn_name=cn_name, match=MATCH_ID))
    assert _header_after(body, T31_HEAD) == expected, body[:1500]
    assert log.count(WARN_TAG) == 0, [ln for ln in log.splitlines() if WARN_TAG in ln]


@pytest.mark.parametrize(('cn_name', '_expected'), REAL_SHAPES)
def test_match_id_never_becomes_the_payload_match(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cn_name: str, _expected: str,
) -> None:
    """反向守卫：数字 ID 不许进 `ds_payload['match']`，也不许被当队名印进任何抬头行。"""
    _log, body, disk = _emit(monkeypatch, tmp_path, _stage1_record(cn_name=cn_name, match=MATCH_ID))
    payload = (disk.get('pipeline_report_bundle') or {}).get('ds_payload') or {}
    assert not BARE_ID_RE.fullmatch(str(payload.get('match') or '').strip()), payload.get('match')
    title = body.lstrip('\x0c').splitlines()[0]
    assert not BARE_ID_RE.search(title), f'TG 抬头把数字 ID 当队名：{title!r}'
    pair_lines = [ln for ln in body.splitlines() if ' 对 ' in ln]
    assert pair_lines, body[:1500]
    for line in pair_lines:
        assert not BARE_ID_RE.search(line), f'数字 ID 被当队名印出：{line!r}'


# --------------------------------------------------------------------------- #
# 3. 真的只有 Match ID：如实写缺件，告警点名「只有 Match ID」
# --------------------------------------------------------------------------- #
def test_record_with_only_a_match_id_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """记录里除了 `1335616` 没有任何队名来源：抬头写缺件，告警说清楚缺的原因。"""
    rec = _stage1_record(match=MATCH_ID)
    log, body, _disk = _emit(monkeypatch, tmp_path, rec)
    header = _header_after(body, T31_HEAD)
    assert header == f' {pipe_mod.TEAM_PAIR_NOT_FORMED}', header
    assert MATCH_ID not in header
    warns = [ln for ln in log.splitlines() if WARN_TAG in ln]
    assert warns, log[-1500:]
    for line in warns:
        assert '只有 Match ID' in line, line
        assert '没有队名' in line, line
        assert '主客队名均缺失' not in line, line


def test_renderer_level_match_id_only_warning() -> None:
    """渲染器层：调用方只给得出数字 Match ID 时，告警文案同样点名，抬头不印数字。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lines = DSA._team_pair_lines('', '', MATCH_ID)
    assert lines == [f' {pipe_mod.TEAM_PAIR_NOT_FORMED}']
    assert '只有 Match ID' in buf.getvalue() and '没有队名' in buf.getvalue(), buf.getvalue()
    assert '主客队名均缺失' not in buf.getvalue()
