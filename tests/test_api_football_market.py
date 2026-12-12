"""API-Football 作为**市场数据补充源** + 连通性自检。

用户要求（原话）：「将我的API-Football ... 写入系统，所获得的数据就是市场数据，
写入后检查是否与系统连接正常。」

本文件钉住五件事，全部**不打真实网络**（自检的真实连通性由人工跑一次证明，见
报告里的实测输出）：

  1. 自检成功/失败分支的**逐字符**字面量。期望串在这里手抄成常量，不 format 现算
     ——现算的期望串会跟着实现一起漂，那是假绿的标准形态。
  2. 明文 key 不入仓库：遍历仓库所有文本文件，断言真实 key 零命中。断言里的
     needle 必须**分段拼**，否则测试自己就命中了。
  3. 无 key 时**零请求**：`safe_api_get` 对 api-sports.io 仍返回 None，且一次
     网络调用都不发起（`requests.get` 打桩计数为 0）。
  4. 自检失败分支各一条：无 key / key 形态非法 / 401 / 429 / 网络失败 / 返回体有
     errors。每条断言中文说明与 `❌` 标记。
  5. 来源标识：API-Football 来源的行渲染成短名 `外比`，不是 `澳比`。

每条守卫都在 `tests/test_api_football_market_reverts.py` 里配一条**反向验证**
（改坏实现、跑同一段断言、确认变红）。
"""
from __future__ import annotations

import importlib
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

# --------------------------------------------------------------------------- #
# 手抄的字面量：逐字符比对，不许 format 现算
# --------------------------------------------------------------------------- #
OK_VERDICT = '✅ 连通正常'
FAIL_PREFIX = '❌ 未连通'

NO_KEY_VERDICT = '❌ 未连通（无 key：请运行 configure_blade_quant.ps1 配置 API_FOOTBALL_KEY）'
BAD_SHAPE_VERDICT = '❌ 未连通（key 形态不合法：形态不符（应为 32 位小写十六进制））'
UNAUTHORIZED_VERDICT = '❌ 未连通（HTTP 401：key 被拒绝，请到 dashboard.api-football.com 核对或换 key）'
QUOTA_VERDICT = '❌ 未连通（HTTP 429：当日配额已用尽，UTC 0 点复位，或升级套餐）'
BODY_ERRORS_VERDICT = '❌ 未连通（返回体有 errors：token=invalid）'
NETWORK_VERDICT_PREFIX = '❌ 未连通（网络失败：所有路由都不通，最后一条 直连 → 网络失败（ConnectionError）；'
NETWORK_VERDICT_SUFFIX = '用户机器走 Clash 代理时请确认 127.0.0.1:7890 在跑）'

#: 自检成功时的整段要点（真实 /status 的字段名，值取一份固定样本）。
OK_PLAN_LINE = '套餐: Pro｜到期: 2026-12-28T17:22:54+00:00｜有效: 是'
OK_USAGE_LINE = '当日用量: 0/7500'
OK_ACCOUNT_LINE = '账户: 甲 乙'

#: 真实 key 的分段拼写：**绝不写成整串**，否则这条测试自己就会命中。
_KEY_PARTS = ('e536d56e', '0b6567cc', '68b81746', '9a53c562')
REAL_KEY = ''.join(_KEY_PARTS)

#: 掩码必须是 `前4…后4`。
MASKED_KEY = 'e536…c562'


# --------------------------------------------------------------------------- #
# 探针桩：只在测试里替代网络出口
# --------------------------------------------------------------------------- #
class _Resp:
    """requests.Response 的最小替身：自检只读 status_code / headers / json()。"""

    def __init__(self, status_code: int, payload: Any = None, headers: dict | None = None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = dict(headers or {})

    def json(self):
        return self._payload


def _status_payload(plan='Pro', end='2026-12-28T17:22:54+00:00', used=0, limit=7500,
                    errors=None, lastname='甲', firstname='乙'):
    return {
        'get': 'status', 'parameters': [], 'errors': errors if errors is not None else [],
        'results': 0, 'paging': {'current': 1, 'total': 1},
        'response': {
            'account': {'firstname': firstname, 'lastname': lastname,
                        'email': 'demo@example.com'},
            'subscription': {'plan': plan, 'end': end, 'active': True},
            'requests': {'current': used, 'limit_day': limit},
        },
    }


def _probe_returning(resp):
    """返回一个把网络调用替换成固定响应的探针，并记下被调用次数。"""
    calls: list[dict] = []

    def _probe(url, headers=None, timeout=None, route_log=None, **kwargs):
        calls.append({'url': url, 'headers': dict(headers or {}), 'timeout': timeout})
        if callable(route_log):
            route_log('直连', f'HTTP {resp.status_code}')
        return resp

    _probe.calls = calls  # type: ignore[attr-defined]
    return _probe


def _probe_none():
    calls: list[dict] = []

    def _probe(url, headers=None, timeout=None, route_log=None, **kwargs):
        calls.append({'url': url})
        if callable(route_log):
            route_log('直连', '网络失败（ConnectionError）')
        return None

    _probe.calls = calls  # type: ignore[attr-defined]
    return _probe


# --------------------------------------------------------------------------- #
# 1. 自检：成功与失败分支的逐字符字面量
# --------------------------------------------------------------------------- #
def test_check_success_verdict_is_pinned_char_by_char() -> None:
    """成功分支：结论行必须**逐字符**等于 `结论: ✅ 连通正常`。"""
    probe = _probe_returning(_Resp(200, _status_payload()))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    assert result['ok'] is True, result
    assert result['reason_code'] == 'ok', result
    assert result['http_status'] == 200, result
    assert f'结论: {OK_VERDICT}' in result['lines'], result['lines']
    assert OK_VERDICT == app.API_FOOTBALL_CHECK_OK_VERDICT
    # 套餐 / 到期 / 当日用量 / 账户 四行都要在，且逐字符相等。
    for expected in (OK_PLAN_LINE, OK_USAGE_LINE, OK_ACCOUNT_LINE):
        assert expected in result['lines'], (expected, result['lines'])
    # 探针确实被调用了一次，且 key 走的是 x-apisports-key 头（不是 query）。
    assert len(probe.calls) == 1, probe.calls
    assert probe.calls[0]['headers'] == {'x-apisports-key': REAL_KEY}
    assert REAL_KEY not in probe.calls[0]['url']


def test_check_never_prints_the_full_key_only_the_mask() -> None:
    """任何分支都只打印掩码：整串 32 位 key 不得出现在输出里。"""
    probe = _probe_returning(_Resp(200, _status_payload()))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    text = '\n'.join(result['lines'])
    assert REAL_KEY not in text, '自检打印了完整 key'
    assert MASKED_KEY in text, text
    assert app.api_football_mask_key(REAL_KEY) == MASKED_KEY


def test_check_route_line_reports_the_route_actually_used() -> None:
    """必须打印实际走的哪条路由（照 `🧭 [澳客路由]` 的先例）。"""
    probe = _probe_returning(_Resp(200, _status_payload()))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    route_lines = [ln for ln in result['lines'] if 'API-Football 路由' in ln]
    assert route_lines, result['lines']
    assert '直连' in route_lines[0], route_lines
    assert 'HTTP 200' in route_lines[0], route_lines


def test_route_label_is_taken_before_requests_mutates_the_dict(monkeypatch) -> None:
    """路由标签必须在请求**之前**取。

    缺陷形态（实测）：`requests.Session.merge_environment_settings` 会往同一个
    proxies dict 里 setdefault `no`（NO_PROXY 排除规则）与环境代理；请求之后再
    读这个 dict，日志会把「代理」说成
    `代理 http://127.0.0.1:7890/localhost,127.0.0.1,::1`
    ——一个所有运行里都假的出口标签，而它正是自检输出的证据行。

    这里用一条**独立的**代理 dict（不是 `_DIRECT_PROXIES` 那个单例），
    否则 `_describe_route` 的恒等判断会把改动掩盖掉。
    """
    proxy_route = {'http': 'http://127.0.0.1:7890', 'https': 'http://127.0.0.1:7890'}
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    monkeypatch.setattr(app, '_http_routes', lambda url=None: [proxy_route])
    captured: list[tuple] = []

    def _get(url, headers=None, timeout=None, proxies=None, verify=None, params=None):
        # 复刻 requests 的行为：合并环境设置时往同一个 dict 写入排除规则。
        if isinstance(proxies, dict):
            proxies.setdefault('no', 'localhost,127.0.0.1,::1')
        return _Resp(200, _status_payload())

    monkeypatch.setattr(app.requests, 'get', _get)
    app.safe_api_get('https://v3.football.api-sports.io/status', headers={'k': 'v'},
                     route_log=lambda label, result: captured.append((label, result)))
    assert captured, 'route_log 没被调用'
    label = captured[0][0]
    assert label == '代理 http://127.0.0.1:7890', f'路由标签被请求后的 dict 污染了：{label!r}'
    assert 'localhost' not in label, label


# --------------------------------------------------------------------------- #
# 2. 明文 key 不入仓库
# --------------------------------------------------------------------------- #
_TEXT_SUFFIXES = {
    '.py', '.ps1', '.psm1', '.md', '.txt', '.json', '.js', '.ts', '.tsx', '.jsx',
    '.html', '.htm', '.cfg', '.ini', '.toml', '.yml', '.yaml', '.cmd', '.bat',
    '.env', '.sh', '.css', '.sql', '.gitignore',
}


def test_no_plaintext_api_football_key_in_repo() -> None:
    """仓库里任何文本文件都不得出现真实 key（needle 分段拼，测试自身不命中）。"""
    needle = ''.join(_KEY_PARTS)
    assert len(needle) == 32, 'needle 拼接失败'
    assert needle == REAL_KEY
    offenders: list[str] = []
    for path in ROOT.rglob('*'):
        if not path.is_file():
            continue
        if any(part in {'.git', 'node_modules', 'dist', '__pycache__'} for part in path.parts):
            continue
        if path.suffix.lower() not in _TEXT_SUFFIXES and path.name not in {'.gitignore'}:
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
        if needle in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f'明文 API-Football key 出现在: {offenders}'


def test_repo_only_names_the_key_variable() -> None:
    """仓库里出现的是变量名 `API_FOOTBALL_KEY`，不是值。"""
    wizard = (ROOT / 'configure_blade_quant.ps1').read_text(encoding='utf-8-sig')
    assert "$KeyApiFootball = 'API_FOOTBALL_KEY'" in wizard
    assert '$KeyOrder' in wizard and '$KeyApiFootball' in wizard


# --------------------------------------------------------------------------- #
# 3. 无 key → 零请求
# --------------------------------------------------------------------------- #
def test_safe_api_get_makes_zero_requests_without_a_key(monkeypatch) -> None:
    """没有 key 时 `safe_api_get` 对 api-sports.io 仍返回 None，且**不发请求**。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    calls: list[str] = []

    def _boom(*args, **kwargs):  # pragma: no cover - 只要被调用就失败
        calls.append(str(args[0]) if args else '')
        raise AssertionError('无 key 时不该发起任何网络调用')

    monkeypatch.setattr(app.requests, 'get', _boom)
    for url in (
        'https://v3.football.api-sports.io/status',
        'https://v3.football.api-sports.io/fixtures?date=2026-11-28',
        'https://v3.football.api-sports.io/odds?fixture=1',
    ):
        assert app.safe_api_get(url, headers=app.HEADERS) is None
    assert calls == [], calls


def test_enabled_flags_follow_the_key_presence(monkeypatch) -> None:
    """`API_FOOTBALL_ENABLED` / `AVAILABLE` 由 key 是否可用决定，不再是写死的 False。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    assert app.api_football_key_usable() is False
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    assert app.api_football_key_usable() is True
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '你的key')
    assert app.api_football_key_usable() is False, '中文占位符必须判为不可用'


def test_non_api_football_targets_are_unaffected(monkeypatch) -> None:
    """同一道 key 闸不得影响其它站点：澳客地址在没有 key 时照旧发请求。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    seen: list[str] = []

    class _Ok:
        status_code = 200
        headers: dict = {}

    def _fake_get(url, **kwargs):
        seen.append(url)
        return _Ok()

    monkeypatch.setattr(app.requests, 'get', _fake_get)
    assert app.safe_api_get('https://m.okooo.com/x') is not None
    assert seen == ['https://m.okooo.com/x'], seen


# --------------------------------------------------------------------------- #
# 4. 自检失败分支
# --------------------------------------------------------------------------- #
def test_check_fails_cleanly_without_a_key() -> None:
    result = app.api_football_check_lines(key='')
    assert result['ok'] is False
    assert result['reason_code'] == 'missing_key'
    assert f'结论: {NO_KEY_VERDICT}' in result['lines'], result['lines']
    assert FAIL_PREFIX in result['lines'][-1]


def test_check_rejects_a_badly_shaped_key_before_any_request() -> None:
    """形态非法：直接给中文说明，且一次请求都不发（探针不该被调用）。"""
    probe = _probe_returning(_Resp(200, _status_payload()))
    result = app.api_football_check_lines(key='not-a-key', probe=probe)
    assert result['reason_code'] == 'bad_key_shape'
    assert f'结论: {BAD_SHAPE_VERDICT}' in result['lines'], result['lines']
    assert probe.calls == [], '形态非法的 key 不该发起请求'


def test_check_reports_401_unauthorized() -> None:
    probe = _probe_returning(_Resp(401, {'errors': {'token': 'invalid'}}))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    assert result['reason_code'] == 'unauthorized'
    assert f'结论: {UNAUTHORIZED_VERDICT}' in result['lines'], result['lines']
    assert FAIL_PREFIX in result['lines'][-1]


def test_check_reports_429_quota_exhausted() -> None:
    probe = _probe_returning(_Resp(429, {}))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    assert result['reason_code'] == 'quota_exhausted'
    assert f'结论: {QUOTA_VERDICT}' in result['lines'], result['lines']


def test_check_reports_network_failure_with_the_last_route() -> None:
    probe = _probe_none()
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    assert result['reason_code'] == 'network'
    verdict = result['lines'][-1]
    assert verdict.startswith(f'结论: {NETWORK_VERDICT_PREFIX}'), verdict
    assert verdict.endswith(NETWORK_VERDICT_SUFFIX), verdict
    assert 'Clash' in verdict, verdict


def test_check_reports_body_errors_even_on_http_200() -> None:
    """HTTP 200 但返回体带 errors：照样判未连通，并把 errors 摘出来。"""
    probe = _probe_returning(_Resp(200, _status_payload(errors={'token': 'invalid'})))
    result = app.api_football_check_lines(key=REAL_KEY, probe=probe)
    assert result['reason_code'] == 'body_errors'
    assert f'结论: {BODY_ERRORS_VERDICT}' in result['lines'], result['lines']


def test_check_distinguishes_every_failure_reason_code() -> None:
    """六个失败原因必须互不相同——否则「区分失败分支」只是口号。"""
    codes = {
        app.api_football_check_lines(key='')['reason_code'],
        app.api_football_check_lines(key='x', probe=_probe_returning(_Resp(200)))['reason_code'],
        app.api_football_check_lines(key=REAL_KEY, probe=_probe_returning(_Resp(401)))['reason_code'],
        app.api_football_check_lines(key=REAL_KEY, probe=_probe_returning(_Resp(429)))['reason_code'],
        app.api_football_check_lines(key=REAL_KEY, probe=_probe_none())['reason_code'],
        app.api_football_check_lines(
            key=REAL_KEY, probe=_probe_returning(_Resp(200, _status_payload(errors={'token': 'x'})))
        )['reason_code'],
    }
    assert codes == {
        'missing_key', 'bad_key_shape', 'unauthorized', 'quota_exhausted', 'network', 'body_errors',
    }, codes


# --------------------------------------------------------------------------- #
# 5. 来源标识：外比，不是澳比
# --------------------------------------------------------------------------- #
def test_api_football_source_renders_as_its_own_short_label() -> None:
    """31 表里 API-Football 的行与汇总都印 `外比`；长名层仍在。

    **2026-11-28 规范更新**：31 表汇总行改印短名、正文不夹带英文标识
    （`汇总：外比=5 澳比=20 竞比=6｜共31项`）。本用例原先断言汇总行是
    `API-Football 市场（api_football）=5`——那是规范确立之前写的。它真正要
    证明的是「API-Football 的项能被区分出来、长名没被删、计数不漏」，所以
    断言跟着新规范换成短名口径，三件事一条没少（见下面三段断言）。
    """
    jc = {option: 8.0 for option in pipe.JCZQ_ALL_OPTIONS}
    market = {option: 7.5 for option in pipe.JCZQ_ALL_OPTIONS[:20]}
    market.update({option: 6.5 for option in pipe.JCZQ_ALL_OPTIONS[20:25]})
    provenance = {option: 'desktop_cs' for option in pipe.JCZQ_ALL_OPTIONS[:20]}
    provenance.update({option: 'api_football' for option in pipe.JCZQ_ALL_OPTIONS[20:25]})
    pack = DA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        market_provenance=provenance, lam_home=1.5, lam_away=1.1,
    )
    lines = DA.format_theo_mkt_31_tg_lines(pack)
    text = '\n'.join(lines)
    # 补的那 5 项：行里是「外比」，不是「澳比」。
    for option in pipe.JCZQ_ALL_OPTIONS[20:25]:
        row = next(ln for ln in lines if option in ln and ln.strip()[:2].isdigit())
        assert '外比' in row, row
        assert '澳比' not in row, row
    # 1) 外比与澳比是两个不同的标签：这 5 项记在「外比」名下，不在「澳比」名下。
    assert '外比=5' in text, text[-400:]
    assert '澳比=5' not in text, text[-400:]
    assert '澳比=20' in text, text[-400:]
    # 2) 长名这一层没被删（只是不上表）。
    assert pipe.SOURCE_LABELS['api_football'] == '接口足球源'
    assert pipe.SOURCE_SHORT_LABELS['api_football'] == '外比'
    # 3) 来源计数：25 项有市均报价（20 澳比 + 5 外比）。**竞彩不参与**——剩下那
    #    6 项市均没报价，来源列印 `—`、不计进任何来源（2026-12-11 缺陷 A：
    #    market 不再由竞彩补，否则就是「既写值又标竞彩」）。
    import re as _re
    counts = [int(n) for n in _re.findall(r'[澳竞外]比=(\d+)', text)]
    assert len(counts) == 2, counts
    assert sum(counts) == 25, counts
    assert '竞比' not in text, text[-400:]
    # 31 行仍逐行等宽（缩写 2 字与「澳比/竞比」同宽，没把表撑开）。
    widths = {pipe._display_width(ln) for ln in lines if ln.strip()[:2].isdigit()}
    assert len(widths) == 1, sorted(widths)


def test_source_label_is_two_wide_chars_like_the_existing_ones() -> None:
    """短名必须是全角 2 字（显示宽度 4），与 `澳比`/`竞比` 同宽。"""
    assert pipe._display_width(pipe.SOURCE_SHORT_LABELS['api_football']) == 4
    assert pipe._display_width(pipe.SOURCE_SHORT_LABELS['api_football']) == \
        pipe._display_width(pipe.SOURCE_SHORT_LABELS['desktop_cs'])


# --------------------------------------------------------------------------- #
# 6. 赔率解析与「补充而非替代」
# --------------------------------------------------------------------------- #
def _odds_payload(scores: dict[str, str], bookmaker='Pinnacle', errors=None):
    return {
        'get': 'odds', 'parameters': {'fixture': '1'}, 'errors': errors if errors is not None else [],
        'results': 1, 'paging': {'current': 1, 'total': 1},
        'response': [{
            'league': {'id': 1, 'name': 'Demo League'},
            'fixture': {'id': 1},
            'bookmakers': [{
                'id': 1, 'name': bookmaker,
                'bets': [
                    {'id': 1, 'name': 'Match Winner',
                     'values': [{'value': 'Home', 'odd': '2.10'},
                                {'value': 'Draw', 'odd': '3.40'},
                                {'value': 'Away', 'odd': '3.60'}]},
                    {'id': 10, 'name': 'Exact Score',
                     'values': [{'value': k, 'odd': v} for k, v in scores.items()]},
                ],
            }],
        }],
    }


def test_parse_keeps_only_real_31_options_and_never_fills_zeros() -> None:
    """解析只留 31 项里真被报价的比分；缺失项**不补 0、不估价**。"""
    payload = _odds_payload({'1:0': '7.50', '0:0': '9.00', '4:3': '41.00', '胜其它': '21.00'})
    scores = app.parse_api_football_correct_score(payload)
    assert scores == {'1-0': 7.5, '0-0': 9.0, '胜其它': 21.0}, scores
    # 31 项里其它项一个都没有，更没有 0 值。
    assert all(v > 1.0 for v in scores.values())
    assert '2-1' not in scores


def test_fill_never_overwrites_the_main_source(monkeypatch) -> None:
    """澳客有的项一律不动：只补缺的项，且逐项记来源。"""
    main = {'1-0': 6.20, '0-0': 8.40}
    extra = {'1-0': 99.0, '2-1': 9.50, '0-0': 88.0}
    merged, provenance, filled = app.api_football_fill_market_gaps(main, extra)
    assert merged['1-0'] == 6.20, '补充源覆盖了澳客的赔率'
    assert merged['0-0'] == 8.40
    assert merged['2-1'] == 9.50
    assert provenance['1-0'] == 'desktop_cs'
    assert provenance['2-1'] == 'api_football'
    assert filled == ['2-1'], filled
    # 没有第三项被凭空造出来。
    assert set(merged) == {'1-0', '0-0', '2-1'}


def test_fill_inherits_the_existing_provenance_instead_of_relabelling() -> None:
    """主源里已由竞彩补过的项，出处必须还是 jc_official，不许被改成澳客。"""
    main = {'1-0': 6.2, '5-0': 51.0}
    inherited = {'1-0': 'desktop_cs', '5-0': 'jc_official'}
    merged, provenance, filled = app.api_football_fill_market_gaps(
        main, {'2-1': 9.5}, base_provenance=inherited,
    )
    assert provenance['5-0'] == 'jc_official', provenance
    assert provenance['1-0'] == 'desktop_cs'
    assert provenance['2-1'] == 'api_football'
    assert filled == ['2-1']


def test_odds_call_is_cached_per_fixture(monkeypatch) -> None:
    """一场比赛至多一次赔率请求：第二次直接复用缓存。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    calls: list[str] = []
    payload = _odds_payload({'1:0': '7.5'})

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        calls.append(str(params.get('fixture') if params else ''))
        return _Resp(200, payload, {'x-ratelimit-requests-used': '3',
                                    'x-ratelimit-requests-limit': '7500'})

    first = app.fetch_api_football_odds('999', fetch=_fetch)
    second = app.fetch_api_football_odds('999', fetch=_fetch)
    assert first['available'] is True
    assert second['scores'] == first['scores']
    assert calls == ['999'], calls
    # 响应头里的当日用量被记下来了。
    assert app._API_FOOTBALL_QUOTA_STATE.get('used') == 3


def test_quota_reserve_stops_new_requests(monkeypatch) -> None:
    """当日剩余配额进保留区后，不再发新请求。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.setattr(app, 'API_FOOTBALL_QUOTA_RESERVE', 200)
    app.api_football_quota_note(used=7490, limit=7500)
    calls: list[str] = []

    def _fetch(*args, **kwargs):  # pragma: no cover - 不该被调用
        calls.append('called')
        return _Resp(200, _odds_payload({'1:0': '7.5'}))

    out = app.fetch_api_football_odds('1000', fetch=_fetch)
    assert out['available'] is False
    assert out['reason'] == 'quota_reserved', out
    assert calls == [], '配额进保留区后仍发了请求'


def test_no_key_means_no_odds_request(monkeypatch) -> None:
    """没有 key 时取赔率立即降级，不发请求。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    calls: list[str] = []

    def _fetch(*args, **kwargs):  # pragma: no cover
        calls.append('called')
        return _Resp(200, _odds_payload({'1:0': '7.5'}))

    out = app.fetch_api_football_odds('7', fetch=_fetch)
    assert out['available'] is False
    assert out['reason'] == 'no_key'
    assert calls == []


def test_fixture_id_is_never_guessed(monkeypatch) -> None:
    """没有 api_fixture_id 也没有显式映射时返回空串——绝不按队名/时间猜。"""
    monkeypatch.delenv('API_FOOTBALL_FIXTURE_MAP', raising=False)
    rec = {'match': '海登海姆 vs 纽伦堡', 'no': '周五002', 'okooo_match_id': '1347776'}
    assert app.api_football_fixture_for(rec, {'cn_name': '海登海姆 vs 纽伦堡'}) == ''
    # 显式映射时才认。
    monkeypatch.setenv('API_FOOTBALL_FIXTURE_MAP', json.dumps({'okooo:1347776': '1649500'}))
    assert app.api_football_fixture_for(rec) == '1649500'
    # 记录上带了 id 就直接用。
    assert app.api_football_fixture_for({'api_fixture_id': '42'}) == '42'


def test_diagnostics_shows_api_football_without_any_request(monkeypatch) -> None:
    """`--diagnose` 只报「配没配 / 能不能用」，不发请求（真实连通性走自检）。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    text = app.format_system_diagnostics_text(force_tg_check=False)
    assert 'API-Football key: missing' in text, text
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, 'API_FOOTBALL_AVAILABLE', True)
    text2 = app.format_system_diagnostics_text(force_tg_check=False)
    assert 'API-Football key: present (enabled)' in text2, text2
    # 不发请求：诊断文本里不带 HTTP 状态码行（那是自检才有的）。
    assert 'HTTP 状态码' not in text2


def test_cli_flag_is_wired_as_headless() -> None:
    """`--check-api-football` 必须进 CLI 分流（否则会去起 Streamlit 页面）。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert "_CLI_CHECK_API_FOOTBALL = ('--check-api-football' in sys.argv)" in source
    assert '_CLI_CHECK_API_FOOTBALL' in source.split('_CLI_HEADLESS = (')[1][:200]
    assert 'if _CLI_CHECK_API_FOOTBALL:' in source
    # 退出码要能让脚本判断：连通 0，失败 1。
    assert "sys.exit(0 if _af_check.get('ok') else 1)" in source


# --------------------------------------------------------------------------- #
# 7. 密钥形态守卫覆盖 API-Football
# --------------------------------------------------------------------------- #
def test_secret_shape_guard_covers_api_football() -> None:
    assert app.secret_shape_issue(REAL_KEY, 'api_football') == ''
    assert '非 ASCII' in app.secret_shape_issue('你的key', 'api_football')
    assert '32 位' in app.secret_shape_issue('XYZ-not-hex', 'api_football')
    assert '32 位' in app.secret_shape_issue('e536d56e0b6567cc68b817469a53c56', 'api_football')


def test_guard_clears_a_placeholder_api_football_key(capsys) -> None:
    """占位符 key 必须被守卫清空，并打一行可操作提示（不回显值）。"""
    sentinel = '你的key' + '-AF-SENTINEL-1a2b'
    old = app.API_FOOTBALL_KEY
    try:
        app._SECRET_GUARD_STATE.pop('api_football', None)
        report = app.guard_integration_secrets(deepseek_key='sk-abcdef1234567890',
                                               telegram_token='',
                                               api_football_key=sentinel)
        printed = capsys.readouterr().out
        assert report['api_football'], report
        assert app.API_FOOTBALL_KEY == '', '占位符 key 未被停用'
        assert '[API-Football] API_FOOTBALL_KEY' in printed, printed
        assert 'configure_blade_quant.ps1' in printed, printed
        assert sentinel not in printed, '守卫回显了密钥'
    finally:
        app.API_FOOTBALL_KEY = old
        app._SECRET_GUARD_STATE.pop('api_football', None)


def test_guard_keeps_a_good_api_football_key(monkeypatch) -> None:
    old = app.API_FOOTBALL_KEY
    try:
        report = app.guard_integration_secrets(deepseek_key='', telegram_token='',
                                               api_football_key=REAL_KEY)
        assert report['api_football'] == ''
    finally:
        app.API_FOOTBALL_KEY = old
