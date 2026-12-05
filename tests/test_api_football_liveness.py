"""每次抓取都要申报 API-Football 连通性，TG 报告里也要写明。

用户原话（2026-12-05）：「每次抓取必须检查是否连接上 api-football.com，TG 报告中必须要说明」。

钉住的契约：

  1. `api_football_liveness()` 是唯一探测入口，判据全部来自
     `api_football_check_lines()`（不另写一套）。成功结果进程内缓存 10 分钟；
     失败不缓存（下次抓取立刻重试）；没有 key 时零请求。
  2. 每场一条 `🌐 [API-Football]` 日志（缓存命中也打），三种形态：已连通 /
     未连通（点名原因）/ 未配置 key。
  3. 每场 TG 报告一条中文行，数据只走 `ds_payload['api_football_status']`；
     键缺失写「本次未探测」。key 的任何片段都不许进 TG。
  4. 探测异常只降级成「未连通（探测异常）」，绝不抛到抓取主链路。

期望串一律手抄成字面量，不 format 现算。全部不打真实网络。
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

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
DA = pipe.DeepSeekAnalyzer

#: 明显是假的 32 位十六进制 key（分段拼，免得全仓扫描把它当成真 key）。
FAKE_KEY = 'feedface' + '0' * 8 + '1' * 8 + 'cafebabe'
FAKE_HEAD = FAKE_KEY[:4]
FAKE_TAIL = FAKE_KEY[-4:]

# ---- 手抄的日志行 ---------------------------------------------------------- #
LOG_OK_DIRECT = '      🌐 [API-Football] 已连通 api-football.com（套餐 Pro｜今日 1234/7500｜路由 直连）'
LOG_OK_PROXY = (
    '      🌐 [API-Football] 已连通 api-football.com'
    '（套餐 Pro｜今日 1234/7500｜路由 代理 http://127.0.0.1:7890）'
)
LOG_OK_CACHED = (
    '      🌐 [API-Football] 已连通 api-football.com'
    '（套餐 Pro｜今日 1234/7500｜路由 直连｜复用 100 秒前的探测）'
)
LOG_401 = '      🌐 [API-Football] 未连通（HTTP 401：key 被拒绝；市场数据改用澳客）'
LOG_429 = '      🌐 [API-Football] 未连通（HTTP 429：当日配额已用尽；市场数据改用澳客）'
LOG_NETWORK = '      🌐 [API-Football] 未连通（网络失败：所有路由都不通；市场数据改用澳客）'
LOG_PROBE_ERROR = '      🌐 [API-Football] 未连通（探测异常：RuntimeError；市场数据改用澳客）'
LOG_NO_KEY = '      🌐 [API-Football] 未配置 key（未启用，不会发任何请求；市场数据只用澳客）'

# ---- 手抄的 TG 行 ---------------------------------------------------------- #
TG_OK = 'API-Football：已连通（今日 1234/7500）'
TG_NETWORK = 'API-Football：未连通（网络失败）— 市场数据仅澳客'
TG_NO_KEY = 'API-Football：未配置 key — 市场数据仅澳客'
TG_NOT_PROBED = 'API-Football：本次未探测'


class _Resp:
    def __init__(self, status_code: int, payload: Any = None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers: dict = {}

    def json(self):
        return self._payload


def _status_payload(used=1234, limit=7500):
    return {
        'get': 'status', 'errors': [], 'results': 0,
        'response': {
            'account': {'firstname': '乙', 'lastname': '甲', 'email': 'demo@example.com'},
            'subscription': {'plan': 'Pro', 'end': '2026-12-28T17:22:54+00:00', 'active': True},
            'requests': {'current': used, 'limit_day': limit},
        },
    }


def _probe(resp=None, *, route='直连', raises: BaseException | None = None):
    """记录调用次数的假探针；`resp=None` 表示所有路由都不通。"""
    calls: list[dict] = []

    def _fn(url, headers=None, timeout=None, route_log=None, **kwargs):
        calls.append({'url': url, 'headers': dict(headers or {})})
        if raises is not None:
            raise raises
        if callable(route_log):
            route_log(route, f'HTTP {resp.status_code}' if resp is not None else '网络失败（ConnectionError）')
        return resp

    _fn.calls = calls  # type: ignore[attr-defined]
    return _fn


@pytest.fixture(autouse=True)
def _fresh_state(monkeypatch: pytest.MonkeyPatch):
    """每条用例从空缓存开始；探测会顺手记当日用量，也隔离掉。"""
    monkeypatch.setattr(app, '_API_FOOTBALL_LIVENESS_CACHE', {}, raising=False)
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})


def _no_fragments(text: str) -> None:
    assert FAKE_KEY not in text
    assert FAKE_HEAD not in text, text
    assert FAKE_TAIL not in text, text


# --------------------------------------------------------------------------- #
# 1. 探测本体：判据全部来自 api_football_check_lines
# --------------------------------------------------------------------------- #
def test_ok_probe_parses_plan_usage_and_logs_connected() -> None:
    probe = _probe(_Resp(200, _status_payload()))
    st = app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    assert st['ok'] is True
    assert st['reason_code'] == 'ok'
    assert st['verdict'] == '✅ 连通正常'
    assert st['plan'] == 'Pro'
    assert st['end'] == '2026-12-28T17:22:54+00:00'
    assert st['used'] == 1234
    assert st['limit'] == 7500
    assert st['route'] == '直连'
    assert st['checked_at'] == 1000.0
    assert len(probe.calls) == 1
    assert probe.calls[0]['url'].endswith('/status')
    log = app.format_api_football_liveness_log(st, now=1000.0)
    assert '已连通 api-football.com' in log
    assert log == LOG_OK_DIRECT
    _no_fragments(log)
    _no_fragments(json.dumps(st, ensure_ascii=False))


def test_ok_log_names_the_proxy_route_actually_used() -> None:
    probe = _probe(_Resp(200, _status_payload()), route='代理 http://127.0.0.1:7890')
    st = app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    assert app.format_api_football_liveness_log(st, now=1000.0) == LOG_OK_PROXY


def test_liveness_reuses_check_lines_instead_of_its_own_rules(monkeypatch) -> None:
    seen: list[dict] = []
    real = app.api_football_check_lines

    def _spy(key=None, probe=None, route_log=None):
        seen.append({'key': key})
        return real(key=key, probe=probe, route_log=route_log)

    monkeypatch.setattr(app, 'api_football_check_lines', _spy)
    app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0)
    assert len(seen) == 1


def test_401_is_unauthorized_and_the_log_names_401() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(401, {'errors': {'token': 'x'}})), now=1.0)
    assert st['ok'] is False
    assert st['reason_code'] == 'unauthorized'
    log = app.format_api_football_liveness_log(st, now=1.0)
    assert '401' in log
    assert log == LOG_401


def test_429_is_quota_exhausted() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(429)), now=1.0)
    assert st['ok'] is False
    assert st['reason_code'] == 'quota_exhausted'
    assert app.format_api_football_liveness_log(st, now=1.0) == LOG_429


def test_probe_exception_is_network_and_never_raises() -> None:
    probe = _probe(raises=ConnectionError('boom'))
    st = app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1.0)
    assert st['ok'] is False
    assert st['reason_code'] == 'network'
    assert app.format_api_football_liveness_log(st, now=1.0) == LOG_NETWORK


def test_all_routes_down_is_network() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(None), now=1.0)
    assert st['reason_code'] == 'network'
    assert app.format_api_football_liveness_log(st, now=1.0) == LOG_NETWORK


def test_exception_inside_the_check_degrades_to_probe_error(monkeypatch) -> None:
    def _boom(**_kwargs):
        raise RuntimeError('check exploded')

    monkeypatch.setattr(app, 'api_football_check_lines', _boom)
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0)
    assert st['ok'] is False
    assert st['reason_code'] == 'probe_error'
    assert '探测异常' in st['verdict']
    assert app.format_api_football_liveness_log(st, now=1.0) == LOG_PROBE_ERROR


def test_no_key_sends_nothing_and_reports_missing_key() -> None:
    probe = _probe(_Resp(200, _status_payload()))
    st = app.api_football_liveness(key='', probe=probe, now=1.0)
    assert probe.calls == []
    assert st['ok'] is False
    assert st['reason_code'] == 'missing_key'
    assert app.format_api_football_liveness_log(st, now=1.0) == LOG_NO_KEY


def test_no_key_in_the_globals_sends_nothing(monkeypatch) -> None:
    """生产调用不传 key：读全局配置，配置为空时同样零请求。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, '_API_FOOTBALL_KEY_RAW', '')
    probe = _probe(_Resp(200, _status_payload()))
    st = app.api_football_liveness(probe=probe, now=1.0)
    assert probe.calls == []
    assert st['reason_code'] == 'missing_key'


# --------------------------------------------------------------------------- #
# 2. 频率：成功缓存 10 分钟，失败不缓存
# --------------------------------------------------------------------------- #
def test_two_calls_probe_once() -> None:
    probe = _probe(_Resp(200, _status_payload()))
    first = app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    second = app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1100.0)
    assert len(probe.calls) == 1
    assert first['ok'] and second['ok']
    assert second['checked_at'] == 1000.0
    assert second['cached'] is True
    assert app.format_api_football_liveness_log(second, now=1100.0) == LOG_OK_CACHED


def test_force_probes_again() -> None:
    probe = _probe(_Resp(200, _status_payload()))
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    app.api_football_liveness(force=True, key=FAKE_KEY, probe=probe, now=1001.0)
    assert len(probe.calls) == 2


def test_failures_are_not_cached() -> None:
    probe = _probe(_Resp(401))
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1001.0)
    assert len(probe.calls) == 2


def test_cache_expires_after_ten_minutes() -> None:
    probe = _probe(_Resp(200, _status_payload()))
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1000.0)
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1599.0)
    assert len(probe.calls) == 1
    app.api_football_liveness(key=FAKE_KEY, probe=probe, now=1601.0)
    assert len(probe.calls) == 2


def test_forty_five_matches_in_one_window_cost_one_status_call(capsys) -> None:
    """45 场挤在同一个 10 分钟窗口里：45 行申报、1 次 /status。"""
    probe = _probe(_Resp(200, _status_payload()))
    for n in range(45):
        app.api_football_announce_liveness({}, key=FAKE_KEY, probe=probe, now=1000.0 + n * 10)
    out = capsys.readouterr().out
    assert len(probe.calls) == 1
    assert out.count('🌐 [API-Football] 已连通 api-football.com') == 45


# --------------------------------------------------------------------------- #
# 3. 每场申报：缓存命中也打一行，异常不外抛
# --------------------------------------------------------------------------- #
def test_every_match_prints_its_own_line_even_when_cached(capsys) -> None:
    probe = _probe(_Resp(200, _status_payload()))
    rec_a: dict = {}
    rec_b: dict = {}
    app.api_football_announce_liveness(rec_a, key=FAKE_KEY, probe=probe, now=1000.0)
    app.api_football_announce_liveness(rec_b, key=FAKE_KEY, probe=probe, now=1100.0)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if '🌐 [API-Football]' in ln]
    assert lines == [LOG_OK_DIRECT, LOG_OK_CACHED]
    assert len(probe.calls) == 1
    assert rec_a['api_football_status']['ok'] is True
    assert rec_b['api_football_status']['ok'] is True


def test_announce_never_raises(monkeypatch, capsys) -> None:
    def _boom(*_a, **_k):
        raise RuntimeError('liveness exploded')

    monkeypatch.setattr(app, 'api_football_liveness', _boom)
    rec: dict = {}
    st = app.api_football_announce_liveness(rec)
    assert st['ok'] is False
    assert st['reason_code'] == 'probe_error'
    assert LOG_PROBE_ERROR in capsys.readouterr().out
    assert rec['api_football_status']['reason_code'] == 'probe_error'


def test_analyze_match_announces_once_per_match_before_matching() -> None:
    src = Path(app.__file__).read_text(encoding='utf-8')
    body = src.split('def analyze_match(', 1)[1].split('\ndef ', 1)[0]
    assert body.count('api_football_announce_liveness(') == 1
    assert body.index('api_football_announce_liveness(') < body.index('api_football_fixture_for(')
    # 每场都打：不许走「只打一次」的记账集合。
    fn = src.split('def api_football_announce_liveness(', 1)[1].split('\ndef ', 1)[0]
    assert '_API_FOOTBALL_ONCE_NOTES' not in fn
    # 记录里要带上这一份，阶段2 发报才读得到。
    assert '"api_football_status":' in body


# --------------------------------------------------------------------------- #
# 4. TG 行：四种形态，key 片段零命中
# --------------------------------------------------------------------------- #
def _payload_for(status: dict | None) -> dict:
    if status is None:
        return {}
    return {'api_football_status': app.api_football_status_payload(status)}


def test_tg_line_connected() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0)
    line = DA.api_football_status_tg_line(_payload_for(st))
    assert line == TG_OK
    _no_fragments(line)


def test_tg_line_not_connected() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(None), now=1.0)
    line = DA.api_football_status_tg_line(_payload_for(st))
    assert line == TG_NETWORK
    _no_fragments(line)


def test_tg_line_missing_key() -> None:
    st = app.api_football_liveness(key='', probe=_probe(_Resp(200)), now=1.0)
    line = DA.api_football_status_tg_line(_payload_for(st))
    assert line == TG_NO_KEY
    _no_fragments(line)


@pytest.mark.parametrize('payload', [{}, {'api_football_status': None}, {'api_football_status': {}}, None])
def test_tg_line_without_the_key_says_not_probed(payload) -> None:
    line = DA.api_football_status_tg_line(payload)
    assert line == TG_NOT_PROBED
    _no_fragments(line)


def test_status_payload_carries_no_key_material() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0)
    _no_fragments(json.dumps(app.api_football_status_payload(st), ensure_ascii=False))


@pytest.mark.parametrize('code', [
    'ok', 'missing_key', 'bad_key_shape', 'network', 'unauthorized',
    'quota_exhausted', 'body_errors', 'http_error', 'probe_error', 'something_new',
])
def test_tg_lines_are_chinese(code) -> None:
    status = {'ok': code == 'ok', 'reason_code': code, 'used': 1, 'limit': 2, 'http_status': 503}
    line = DA.api_football_status_tg_line({'api_football_status': status})
    assert line.startswith('API-Football：'), line
    assert not pipe.has_english_prose(line), line
    assert '本次未探测' not in line


def test_report_puts_the_line_right_under_the_header() -> None:
    st = app.api_football_liveness(key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0)
    header = '[周五002] 海登海姆 vs 纽伦堡 2026-11-28 03:30'
    sections = DA.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡', kickoff='2026-11-28 03:30', match_no='周五002',
        ds_payload=_payload_for(st),
    )
    rows = [ln.strip('\x0c') for ln in '\n\n'.join(sections).splitlines() if ln.strip('\x0c').strip()]
    assert rows[0] == header
    assert rows[1] == TG_OK
    sections = DA.build_deepseek_only_tg_sections(
        title_line='海登海姆 vs 纽伦堡', kickoff='2026-11-28 03:30', match_no='周五002',
        ds_payload={},
    )
    rows = [ln.strip('\x0c') for ln in '\n\n'.join(sections).splitlines() if ln.strip('\x0c').strip()]
    assert rows[1] == TG_NOT_PROBED


# --------------------------------------------------------------------------- #
# 5. 记录 → ds_payload：只认本进程这次抓取的探测
# --------------------------------------------------------------------------- #
def test_report_status_only_trusts_this_process() -> None:
    rec: dict = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.api_football_announce_liveness(
            rec, key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0,
        )
    assert app.api_football_status_for_report(rec)['ok'] is True
    stale = {'api_football_status': dict(rec['api_football_status'], run_id='an-older-run')}
    assert app.api_football_status_for_report(stale) is None
    assert app.api_football_status_for_report({}) is None
    assert 'run_id' not in app.api_football_status_for_report(rec)


_ALL_31 = list(pipe.JCZQ_ALL_OPTIONS)
FID = '1347776'
KICKOFF = '2026-11-28 03:30'


def _record() -> dict:
    jc = {option: round(3.4 + (i % 12) * 1.27, 2) for i, option in enumerate(_ALL_31)}
    return {
        'id': FID, 'match': '海登海姆 vs 纽伦堡', 'cn_name': '[周五002] 海登海姆 vs 纽伦堡',
        'no': '周五002', 'status': 'pending', 'time': KICKOFF, 'match_time': KICKOFF,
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


def _emit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, rec: dict) -> str:
    # 重建会去补抓手机六盘口：先桩掉，测试不碰网络。
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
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
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts', lambda *a, **k: False)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda *a, **k: True)
    monkeypatch.setattr(pipe, 'deepseek_chat_completion',
                        lambda messages=None, *a, **k: (
                            '🧠【DeepSeek 数据分析研判报告】\n'
                            '①比分 2-1 ②比分 1-0\n'
                        ), raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_ERROR', '', raising=False)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.emit_pipeline_deepseek_tg_report(
            {'id': FID, 'cn_name': rec['cn_name'], 'time': KICKOFF,
             'kickoff_source': 'okooo_match_time'}, i=0, total=1)
    assert sent, 'nothing was delivered'
    return '\n'.join(sent)


def test_stage2_report_carries_this_runs_status(monkeypatch, tmp_path) -> None:
    rec = _record()
    with contextlib.redirect_stdout(io.StringIO()):
        app.api_football_announce_liveness(
            rec, key=FAKE_KEY, probe=_probe(_Resp(200, _status_payload())), now=1.0,
        )
    text = _emit(monkeypatch, tmp_path, rec)
    assert TG_OK in text
    assert TG_NOT_PROBED not in text
    _no_fragments(text)


def test_stage2_report_from_an_old_record_says_not_probed(monkeypatch, tmp_path) -> None:
    rec = _record()
    rec['api_football_status'] = {
        'ok': True, 'reason_code': 'ok', 'plan': 'Pro', 'used': 1, 'limit': 7500,
        'http_status': 200, 'checked_at': 1.0, 'run_id': 'an-older-run',
    }
    text = _emit(monkeypatch, tmp_path, rec)
    assert TG_NOT_PROBED in text
    assert '已连通' not in text


def test_pack_absent_report_also_carries_the_line(monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(app, 'send_judgment_report_tg', lambda text, parse_mode=None: sent.append(text))
    monkeypatch.setattr(app, '_record_tg_outcome', lambda **_k: None)
    rec = {'match': '海登海姆 vs 纽伦堡', 'no': '周五002', 'time': KICKOFF}
    with contextlib.redirect_stdout(io.StringIO()):
        body = app._emit_pack_absent_report(rec=rec, bundle=None, cn_name=rec['match'], fid=FID)
    assert TG_NOT_PROBED in body
    with contextlib.redirect_stdout(io.StringIO()):
        app.api_football_announce_liveness(rec, key='', probe=_probe(_Resp(200)), now=1.0)
        body = app._emit_pack_absent_report(rec=rec, bundle=None, cn_name=rec['match'], fid=FID)
    assert TG_NO_KEY in body
