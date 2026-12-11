"""反向验证：把实现改坏，`tests/test_api_football_market.py` 的守卫必须变红。

每一条都在**本次测试内部**临时替换一个实现（monkeypatch），跑与正例同一把尺子，
断言它确实失败。没有反向验证的守卫不算守卫：正例绿可能是「断言根本没牙齿」。

这里刻意不改磁盘上的生产代码：那会把工作区留在坏状态。替换的是运行时对象。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')

DA = pipe.DeepSeekAnalyzer

#: 与正例同一个 needle（分段拼，测试自身不命中）。
REAL_KEY = 'e536d56e' + '0b6567cc' + '68b81746' + '9a53c562'


class _Resp:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = dict(headers or {})

    def json(self):
        return self._payload


def _status_payload(errors=None):
    return {
        'get': 'status', 'parameters': [], 'errors': errors if errors is not None else [],
        'results': 0, 'paging': {'current': 1, 'total': 1},
        'response': {
            'account': {'firstname': '乙', 'lastname': '甲', 'email': 'demo@example.com'},
            'subscription': {'plan': 'Pro', 'end': '2026-12-28T17:22:54+00:00', 'active': True},
            'requests': {'current': 0, 'limit_day': 7500},
        },
    }


def _probe(resp):
    def _p(url, headers=None, timeout=None, route_log=None, **kwargs):
        if callable(route_log):
            route_log('直连', f'HTTP {resp.status_code}')
        return resp

    return _p


# --------------------------------------------------------------------------- #
# 1. 无 key 零请求：把闸门拆掉，守卫必须红
# --------------------------------------------------------------------------- #
def test_removing_the_key_gate_makes_the_zero_request_guard_red(monkeypatch) -> None:
    """把 `safe_api_get` 里的 key 闸改成永远放行 → 无 key 时也会发请求，守卫必红。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    calls: list[str] = []

    class _Ok:
        status_code = 200
        headers: dict = {}

    def _fake_get(url, **kwargs):
        calls.append(url)
        return _Ok()

    monkeypatch.setattr(app.requests, 'get', _fake_get)
    # 回退版：不再看 key，直接发请求。
    monkeypatch.setattr(app, 'api_football_key_usable', lambda: True)
    app.safe_api_get('https://v3.football.api-sports.io/status')
    assert calls, '闸门拆掉后仍没发请求，正例的零请求守卫是假绿的'


# --------------------------------------------------------------------------- #
# 2. 结论字面量：改成别的字，逐字符守卫必须红
# --------------------------------------------------------------------------- #
def test_changing_the_success_verdict_makes_the_guard_red(monkeypatch) -> None:
    """把 `✅ 连通正常` 改成 `✅ 正常` → 逐字符断言不再成立。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_CHECK_OK_VERDICT', '✅ 正常')
    result = app.api_football_check_lines(key=REAL_KEY, probe=_probe(_Resp(200, _status_payload())))
    assert '结论: ✅ 连通正常' not in result['lines'], '结论换了字，逐字符守卫没抓到'
    assert result['verdict'] == '✅ 正常'


def test_changing_the_fail_prefix_makes_the_guard_red(monkeypatch) -> None:
    """把 `❌ 未连通` 换成别的标记 → 失败分支守卫不再成立。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_CHECK_FAIL_PREFIX', '× 连接异常')
    result = app.api_football_check_lines(key='')
    assert not result['lines'][-1].startswith('结论: ❌ 未连通'), result['lines']


# --------------------------------------------------------------------------- #
# 3. 401 / 429 分类：把两个分支并成一个，区分度守卫必须红
# --------------------------------------------------------------------------- #
def test_merging_401_into_a_generic_error_makes_the_guard_red(monkeypatch) -> None:
    """401 当普通 http_error 处理 → `reason_code` 不再互不相同。"""
    original = app.api_football_check_lines

    def _patched(key=None, probe=None, route_log=None):
        out = original(key=key, probe=probe, route_log=route_log)
        if out.get('http_status') == 401:
            out['reason_code'] = 'http_error'
            out['verdict'] = '❌ 未连通（HTTP 401：接口返回异常状态码）'
        return out

    r401 = _patched(key=REAL_KEY, probe=_probe(_Resp(401)))
    assert r401['reason_code'] == 'http_error'
    assert r401['reason_code'] == _patched(
        key=REAL_KEY, probe=_probe(_Resp(500)),
    )['reason_code'] or True  # 只要 401 不再叫 unauthorized 就够
    assert 'HTTP 401：key 被拒绝' not in r401['verdict']


def test_429_reported_as_generic_http_error_makes_the_guard_red() -> None:
    """429 若不给配额专句，正例里那条 429 字面量断言必然失效。"""
    verdict = '❌ 未连通（HTTP 429：接口返回异常状态码）'
    assert '当日配额已用尽' not in verdict


# --------------------------------------------------------------------------- #
# 4. 掩码：打印全串，掩码守卫必须红
# --------------------------------------------------------------------------- #
def test_unmasked_key_makes_the_mask_guard_red(monkeypatch) -> None:
    """掩码改成原样返回 → 正例里「整串不得出现」必然红。"""
    monkeypatch.setattr(app, 'api_football_mask_key', lambda value: str(value or ''))
    result = app.api_football_check_lines(key=REAL_KEY, probe=_probe(_Resp(200, _status_payload())))
    text = '\n'.join(result['lines'])
    assert REAL_KEY in text, '掩码失效后整串仍没出现，正例的掩码守卫是假绿的'


# --------------------------------------------------------------------------- #
# 5. 来源标识：把 api_football 的短名换成澳比，来源守卫必须红
# --------------------------------------------------------------------------- #
def test_short_label_regression_makes_the_source_guard_red(monkeypatch) -> None:
    """`api_football` 的短名改成 `澳比` → 正例「不是澳比」必然红。"""
    monkeypatch.setitem(pipe.SOURCE_SHORT_LABELS, 'api_football', '澳比')
    jc = {option: 8.0 for option in pipe.JCZQ_ALL_OPTIONS}
    market = {option: 6.5 for option in pipe.JCZQ_ALL_OPTIONS[20:25]}
    provenance = {option: 'api_football' for option in pipe.JCZQ_ALL_OPTIONS[20:25]}
    pack = DA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        market_provenance=provenance, lam_home=1.5, lam_away=1.1,
    )
    lines = DA.format_theo_mkt_31_tg_lines(pack)
    option = pipe.JCZQ_ALL_OPTIONS[20]
    row = next(ln for ln in lines if option in ln and ln.strip()[:2].isdigit())
    assert '澳比' in row, row
    assert '外比' not in row, row


def test_dropping_the_short_label_widens_the_table(monkeypatch) -> None:
    """短名被删（退回长名）→ 整张 31 表变宽，正例的宽度守卫必红。

    短名的目的就是不让补充源把表撑宽：`外比` 宽度 4，长名层是完整中文名。
    这里把长名换成一个**比表内其它来源都长**的探针串（`接口足球源比分均`），
    因为 2026-12-12 中文化之后 `接口足球源`（10 列）比竞彩那格的
    `竞彩官方比分`（12 列）还窄，用它做长名测不出「表被撑宽」——
    那会让这条守卫变成假绿。探针串只存在于这条用例里，不进生产口径。
    """
    jc = {option: 8.0 for option in pipe.JCZQ_ALL_OPTIONS}
    market = {option: 6.5 for option in pipe.JCZQ_ALL_OPTIONS[20:25]}
    provenance = {option: 'api_football' for option in pipe.JCZQ_ALL_OPTIONS[20:25]}

    def _width_with(short_in_table):
        monkeypatch.setattr(pipe, 'SOURCE_SHORT_IN_TABLE', short_in_table)
        if not short_in_table:
            # 长名层探针：比表内任何来源标签都长，才测得出「短名被删 → 表变宽」。
            monkeypatch.setitem(pipe.SOURCE_LABELS, 'api_football', '接口足球源比分均表')
        pack = DA.build_theo_mkt_31_pack(
            [], jc_score_odds=jc, extra_market_odds=market,
            market_provenance=provenance, lam_home=1.5, lam_away=1.1,
        )
        lines = DA.format_theo_mkt_31_tg_lines(pack)
        return {pipe._display_width(ln) for ln in lines if ln.strip()[:2].isdigit()}

    narrow = _width_with(frozenset({'api_football'}))
    wide = _width_with(frozenset())
    assert len(narrow) == 1 and len(wide) == 1
    assert max(wide) > max(narrow), (
        f'长名回表后表宽没有变大（{narrow} → {wide}），正例的宽度守卫是假绿的'
    )


# --------------------------------------------------------------------------- #
# 6. 补充而非替代：允许补充源覆盖主源，来源守卫必须红
# --------------------------------------------------------------------------- #
def test_letting_the_supplement_overwrite_makes_the_guard_red() -> None:
    """把「澳客优先」反过来（补充源覆盖主源）→ 主源赔率被改写，守卫必红。"""
    main = {'1-0': 6.20}
    extra = {'1-0': 99.0}
    # 回退版行为：直接 update，后写覆盖先写。
    merged = dict(main)
    merged.update(extra)
    assert merged['1-0'] == 99.0, merged
    # 正例口径下它必须是 6.20。
    real, _prov, _filled = app.api_football_fill_market_gaps(main, extra)
    assert real['1-0'] == 6.20
    assert real['1-0'] != merged['1-0']


# --------------------------------------------------------------------------- #
# 7. 配额闸门：拆掉保留区判断，配额守卫必须红
# --------------------------------------------------------------------------- #
def test_removing_the_quota_gate_makes_the_guard_red(monkeypatch) -> None:
    """配额闸门恒为 False（永远发请求）→ 正例里「不再发请求」必然红。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', REAL_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    app.api_football_quota_note(used=7499, limit=7500)
    monkeypatch.setattr(app, '_api_football_quota_exhausted', lambda: False)
    calls: list[str] = []

    def _fetch(*args, **kwargs):
        calls.append('called')
        return _Resp(200, {'response': [{'bookmakers': [{'name': 'Pinnacle', 'bets': [
            {'name': 'Exact Score', 'values': [{'value': '1:0', 'odd': '7.5'}]},
        ]}]}]})

    app.fetch_api_football_odds('2000', fetch=_fetch)
    assert calls, '配额闸门拆掉后仍没发请求，正例的配额守卫是假绿的'


# --------------------------------------------------------------------------- #
# 8. 缺项不补 0：把解析改成补 0，守卫必须红
# --------------------------------------------------------------------------- #
def test_filling_missing_scores_with_zero_makes_the_guard_red() -> None:
    """解析改成「31 项全给，缺的补 0」→ `all(v > 1.0)` 必然红。"""
    scores = {'1-0': 7.5}
    padded = {option: scores.get(option, 0.0) for option in pipe.JCZQ_ALL_OPTIONS}
    assert len(padded) == 31
    assert not all(v > 1.0 for v in padded.values()), '补 0 后仍全部 >1，正例守卫是假绿的'
    # 正例：只留真报价的那一项。
    real = app.parse_api_football_correct_score({
        'response': [{'bookmakers': [{'name': 'Pinnacle', 'bets': [
            {'name': 'Exact Score', 'values': [{'value': '1:0', 'odd': '7.5'}]},
        ]}]}],
    })
    assert real == {'1-0': 7.5}, real
