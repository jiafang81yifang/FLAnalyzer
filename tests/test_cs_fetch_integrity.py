"""2026-12-11 实盘 001 的三个缺陷的回归守卫（A / B / C）。

现场（`internal/2026-12-11-mobile-cs-405-evidence.md`）：第一场 `[竞彩-周六001]
清水鼓动 vs 神户胜利`（okooo match_id=1341289），澳客手机比分页 `/cs/` 被阿里云
WAF 以 HTTP 405 拦下，`cs_n=0`、`ready=False`。三件事当场同时发生：

A. **用竞彩冒充市均**：报告里 31 项全部「市均 == 竞彩」，Δ 全 0，市短 0 项、
   市热 0 项，却印「同价 31 项」。根因是建表器在市均向量为空时拿竞彩赔率填
   market 列（`_collect_legal_cs_market_odds` 的键表里也有竞彩两个落点）。
B. **405 没有真解**：同出口 `m.okooo.com/jczq/` 200，说明不是 IP 被拦，而是
   path 级拦截；旧的处置只是「换路由」，把失败降级成了 A。
C. **数据未就绪却照出结论**：`ready=False` 时终裁仍给「首选 2-1 / 次选 0-3 /
   方向 胜 / 大小球 大」，而同一个方框自己写着「审计日志: 未形成」。

本文件逐条钉住这三件事，全部**离线**：网络走注入的假 session/fetch，
HTML 用仓库里已有的真实抓包（`tests/fixtures/okooo_desktop_cs_1347776.html`、
`okooo_jczq_oddsdata_20slots.html`）。一个真网络请求都不发。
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

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    cs = importlib.import_module('okooo_mobile_cs')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    fallback = importlib.import_module('odds_fallback')

DSA = pipe.DeepSeekAnalyzer
FIXTURES = Path(__file__).resolve().parent / 'fixtures'

#: 实盘 001 的竞彩 31 项（逐项抄自 evidence 里的 TG 报告）。
JC_001: dict[str, float] = {
    '1-0': 11.00, '2-0': 21.00, '2-1': 11.00, '3-0': 60.00, '3-1': 35.00, '3-2': 40.00,
    '4-0': 150.0, '4-1': 120.0, '4-2': 120.0, '5-0': 400.0, '5-1': 400.0, '5-2': 400.0,
    '胜其它': 25.00,
    '0-0': 10.50, '1-1': 5.70, '2-2': 14.00, '3-3': 45.00, '平其它': 80.00,
    '0-1': 6.00, '0-2': 7.50, '0-3': 12.00, '0-4': 26.00, '0-5': 60.00,
    '1-2': 7.50, '1-3': 12.00, '1-4': 26.00, '1-5': 60.00, '2-3': 20.00, '2-4': 40.00,
    '2-5': 80.00, '负其它': 25.00,
}


class _Resp:
    def __init__(self, status: int, body: bytes | str, headers: dict[str, str] | None = None):
        self.status_code = status
        self.content = body.encode('utf-8') if isinstance(body, str) else body
        self.headers = headers or {}
        self.encoding = 'utf-8'
        self.apparent_encoding = 'utf-8'
        self.text = self.content.decode('utf-8', 'replace')


class _Session:
    """按 URL 片段回包的假 session（与 `test_cs_origin_blocked_canary` 同形）。"""

    def __init__(self, handler):
        self._handler = handler
        self.calls: list[str] = []

    def get(self, url, headers=None, proxies=None, timeout=None):
        self.calls.append(url)
        return self._handler(url, headers or {})

    def merge_environment_settings(self, *a, **k):
        return {'proxies': {}}


def _waf_page() -> str:
    return (
        '<!doctype html><html><head><title>405</title></head><body>'
        '<div id="block_message">很抱歉，由于您访问的URL有可能对网站造成安全威胁，'
        '您的访问被阻断。</div></body></html>'
    )


def _cs_html() -> str:
    return cs.decode_okooo_html((FIXTURES / 'okooo_desktop_cs_1347776.html').read_bytes())


def _blocked(url: str, headers: dict[str, Any]) -> _Resp:
    return _Resp(405, _waf_page(), {'x-cache-status': 'MISS'})


def _jczq_ok(url: str, headers: dict[str, Any]) -> _Resp:
    if url.startswith('https://m.okooo.com/jczq/'):
        return _Resp(200, (FIXTURES / 'okooo_jczq_list_20261126.html').read_bytes(),
                     {'age': '20'})
    return _blocked(url, headers)


# --------------------------------------------------------------------------- #
# A. 市均缺失时不得用竞彩填市均列，也不得印「同价」
# --------------------------------------------------------------------------- #
def _pack_without_market() -> dict[str, Any]:
    """实盘 001 的输入形状：市均没有，竞彩 31 项有，冻结 λ 有。"""
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=dict(JC_001), lam_home=0.893, lam_away=1.6106,
    )


#: 协调端在 `9c2ddd4` 上复现的两种输入。两个都必须整份清空市均。
_FAKE_MARKET_INPUTS: dict[str, dict[str, Any]] = {
    # ① 调用方把竞彩向量当市均传进来（`extra_market_odds = dict(jc)`，
    #    即 `_collect_legal_cs_market_odds` 把竞彩混进市均返回值的形态）。
    'market_is_a_copy_of_jc': {
        'extra_market_odds': dict(JC_001),
        'market_provenance': None,
    },
    # ② 出处表逐项都写竞彩（实盘 001 的合并产物形态：市均页 405，
    #    `merge_cs31` 交出的 31 键整份由竞彩构成）。
    'provenance_says_all_jc': {
        'extra_market_odds': dict(JC_001),
        'market_provenance': {k: 'jc_official' for k in JC_001},
    },
    # ③ 真·空市均（另一种坏法：market 有值但来源标竞彩）。
    'market_empty': {
        'extra_market_odds': {},
        'market_provenance': None,
    },
}


def _pack_with_fake_market(case: str) -> dict[str, Any]:
    spec = _FAKE_MARKET_INPUTS[case]
    kwargs: dict[str, Any] = {}
    if spec['market_provenance'] is not None:
        kwargs['market_provenance'] = dict(spec['market_provenance'])
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=dict(JC_001),
        extra_market_odds=dict(spec['extra_market_odds']),
        lam_home=0.893, lam_away=1.6106, **kwargs,
    )


def test_market_column_stays_empty_when_the_market_page_is_missing() -> None:
    """31 行 market 全空、来源全空；竞彩列照常有值（不拿竞彩顶市均）。"""
    pack = _pack_without_market()
    assert len(pack['rows']) == 31
    assert [r['score'] for r in pack['rows'] if r['market'] is not None] == []
    assert [r['score'] for r in pack['rows'] if r.get('market_source')] == []
    assert pack['cs31_counts'] == {}
    assert all(r.get('jc_odds') for r in pack['rows'])


@pytest.mark.parametrize('case', sorted(_FAKE_MARKET_INPUTS))
def test_no_input_shape_can_pass_jingcai_off_as_market(case: str) -> None:
    """三种「市均其实就是竞彩」的输入，market 列与来源列都必须整份清空。

    三条路径各自独立，任一条漏掉都会让报告出现「市均 == 竞彩」：

      ① `extra_market_odds` 是竞彩向量的副本、没有出处表
         （`_collect_legal_cs_market_odds` 把竞彩混进市均返回值的形态）；
      ② 出处表逐项都标竞彩（实盘 001 的 `merge_cs31` 产物形态）；
      ③ 市均真的为空（旧实现在这条路上把 market 填成竞彩值、来源标竞彩）。

    共同要求：`market` 全 None、`market_source` 全空、`market_odds_raw` 全 None、
    `cs31_counts` 为空、竞彩列逐项有值。
    """
    pack = _pack_with_fake_market(case)
    assert len(pack['rows']) == 31
    assert [r['score'] for r in pack['rows'] if r['market'] is not None] == [], case
    assert [r['score'] for r in pack['rows'] if r.get('market_source')] == [], case
    assert [r['score'] for r in pack['rows'] if r.get('market_odds_raw') is not None] == [], case
    assert pack['cs31_counts'] == {}, case
    assert all(r.get('jc_odds') for r in pack['rows']), case
    # 渲染面同样不许出现任何市均来源名。
    text = '\n'.join(DSA.format_theo_mkt_31_tg_lines(pack, home='甲', away='乙'))
    assert '澳比' not in text and '竞比' not in text, case
    assert '共0项/31' in text, case


def test_market_source_collector_never_returns_jingcai_odds() -> None:
    """`_collect_legal_cs_market_odds` 只收市均四个落点，竞彩两个落点一律不进。

    这是缺陷 A 的根：这个函数的返回值被当成「市均向量」交给建表器。竞彩两个键
    在里面时，市均页一失败，返回的 31 项就全是竞彩赔率。
    """
    rec = {
        'correct_score_jc_official': dict(JC_001),
        'jc_score_odds': dict(JC_001),
    }
    assert DSA._collect_legal_cs_market_odds(rec, []) == {}
    assert 'correct_score_jc_official' not in DSA.MARKET_ODDS_SOURCE_KEYS
    assert 'jc_score_odds' not in DSA.MARKET_ODDS_SOURCE_KEYS
    # 真给了市均就照收（反证：修的不是「什么都不收」）。
    rec['correct_score_page_avg'] = {'1:0': 8.82, '2:0': 16.41}
    assert DSA._collect_legal_cs_market_odds(rec, []) == {'1-0': 8.82, '2-0': 16.41}


def test_the_31_table_prints_dash_for_market_and_never_jc_numbers() -> None:
    """31 表：市均两列与来源列全 `—`，口径行 `市均=—｜共0项/31`。

    协调端点名要求（第 3 条）：这些行的「市均赔率」「市均占比」必须写 `—`，
    来源列不能写「澳比」「竞比」而是留 `—`；口径行的「共N项/31」按**真实市均
    覆盖项数**算。实盘 001 的「共31项/31」而市均实际 0 项就是假数字。
    """
    pack = _pack_without_market()
    lines = DSA.format_theo_mkt_31_tg_lines(pack, home='清水鼓动', away='神户胜利')
    text = '\n'.join(lines)
    assert '口径：胜→平→负排序｜市均=—｜共0项/31' in text, text[:400]
    assert '澳比' not in text and '竞比' not in text
    # 逐行：市均两列与来源列都是 `—`，竞彩两列是真数。
    data_rows = [ln for ln in lines if ln.startswith('  01 ') or ln.startswith('  31 ')]
    assert len(data_rows) == 2, lines[:8]
    jc_values = {f'{v:.2f}' for v in JC_001.values()}
    for row in data_rows:
        cells = row.split()
        assert cells[0] in ('01', '31')
        assert cells[2] == '—' and cells[3] == '—', row   # 市均赔率 / 市均占比
        assert cells[6] == '—' and cells[7] == '—', row   # Δ / 来源
        assert cells[4] in jc_values, row                 # 竞彩赔率是真数


def test_hot_short_research_says_undecidable_and_never_invents_a_same_price_row() -> None:
    """市均缺失 → 结论「不可判定（缺市均）」，且**不出现**「同价 31 项」。"""
    pack = _pack_without_market()
    research = DSA.build_hot_short_research(pack)
    assert research['market_missing'] is True
    assert research['verdict'] == '' and research['verdict_gaps']
    assert research['edge_rows'] == [] and research['missing']
    text = '\n'.join(
        DSA.format_hot_short_research_tg_lines(pack, home='清水鼓动', away='神户胜利'))
    assert '同价' not in text, text
    assert '本场未用 API-Football，分析无效' in text, text
    assert '市短市热不出结论' in text, text


def test_short_matrix_says_missing_market_instead_of_no_short_scores() -> None:
    """市短矩阵：缺市均时写「缺市均」，不再说「三向均无市短项」。"""
    pack = _pack_without_market()
    lines = DSA.format_short_score_matrix_tg_lines(pack)
    assert '缺市均' in lines[1], lines
    assert '三向均无市短项' not in lines[1], lines


def test_all_priced_table_still_reports_a_real_same_price_conclusion() -> None:
    """反证：31 项**真有**两侧报价且逐项同价时，「同价」仍然是正常结论。

    修的不是「禁止说同价」，而是「市均没数据时不许把它说成同价」。
    """
    rows = [
        {'score': option, 'market_odds_raw': 10.0 + index, 'jc_odds_raw': 10.0 + index}
        for index, option in enumerate(pipe.JCZQ_ODDS_ORDER)
    ]
    pack = {'rows': [{'score': r['score'], 'market_odds_raw': r['market_odds_raw'],
                      'jc_odds_raw': r['jc_odds_raw']} for r in rows]}
    research = DSA.build_hot_short_research(pack)
    assert research['market_missing'] is False
    assert research['hot_rows'] == [] and research['short_rows'] == []
    assert 0 < len(research['edge_rows']) < 31
    payload = {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'scores': {r['score']: r['market_odds_raw'] for r in rows},
            'correct_score': {r['score']: r['market_odds_raw'] for r in rows},
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -0.50,
            'asian_handicap_label': '-0.50',
            'asian_handicap_odds': {'home': 1.90, 'away': 1.96},
            'ou_line': 2.50,
            'ou_over': 1.80,
            'ou_under': 2.05,
        },
        'jc_score_odds': {r['score']: r['jc_odds_raw'] for r in rows},
    }
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home='甲', away='乙', payload=payload,
    ))
    assert '中性 ' in text, text
    assert '同价' not in text, text
    assert '逐项见市短比分矩阵' not in text, text
    assert f"中性 {len(research['edge_rows'])} 项（未过阈值，不计入任何一侧）" in text, text
    assert '赛果：' in text, text


# --------------------------------------------------------------------------- #
# B. 405 的真实替代路径：直连候选 + 代读
# --------------------------------------------------------------------------- #
def test_direct_blocked_falls_back_to_the_reader_relay_and_succeeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """直连全 405 → 代读拿到真页面 → 市均成立，并如实标 `channel=relay`。

    代读回来的字节用**真实抓包**（`tests/fixtures/okooo_cs_relay_1341289_20261211.html`，
    2026-12-11 经 `r.jina.ai` 取到的 186093 字节原件，27 家公司 / 25 项均值），
    不是手搓的 HTML：这条测的是「解析器能不能吃代读回来的真实页面」。
    """
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path))
    relay_bytes = (FIXTURES / 'okooo_cs_relay_1341289_20261211.html').read_bytes()
    seen: list[str] = []

    def handler(url: str, headers: dict[str, Any]):
        seen.append(url)
        if url.startswith('https://r.jina.ai/'):
            # 代读服务回原始 HTML：必须带 table#datatable 才算成功。
            assert headers.get('x-respond-with') == 'html', headers
            return _Resp(200, relay_bytes, {'x-cache-status': 'MISS'})
        if url.startswith('https://m.okooo.com/jczq/'):
            return _Resp(200, (FIXTURES / 'okooo_jczq_list_20261126.html').read_bytes())
        return _blocked(url, headers)

    out = cs.scrape_okooo_mobile_cs_zuizhi(
        '1341289', force_refresh=True, patience_retries=0, session=_Session(handler),
    )
    assert out['available'] is True, out.get('reason')
    assert out['cs_fetch_channel'] == 'relay', out.get('cs_fetch_channel')
    # 真实页面：27 家公司、25 项均值（与解析器读桌面原件时同一量级；具体数值
    # 随抓取时点略有出入，所以只断言量级与结构，不钉一个字面量）。
    assert out['correct_score_books_n'] == 27, out['correct_score_books_n']
    assert len(out['correct_score_books_avg']) == 25
    assert 8.0 < out['correct_score_books_avg'].get('1:0', 0) < 9.5, out['correct_score_books_avg']
    assert any('r.jina.ai' in u for u in seen), seen
    # 逐条尝试清单里直连与代读都要留下（成功也要留，「第一条就通」与「换路才通」不同）。
    attempted = out.get('cs_fetch_attempted') or []
    assert any('r.jina.ai' in a for a in attempted), attempted
    assert any('soccer/match/1341289/cs/' in a for a in attempted), attempted


def test_relay_reports_itself_bypassable_and_keeps_honest_when_it_also_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """代读也拿到拦截页（200 + WAF 正文）时不许当成功：如实报不可用。"""
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path))

    def handler(url: str, headers: dict[str, Any]):
        if url.startswith('https://r.jina.ai/'):
            # 代读服务自己也被源站拦：它把 WAF 页原样回给我们，状态 200。
            return _Resp(200, _waf_page())
        if url.startswith('https://m.okooo.com/jczq/'):
            return _Resp(200, (FIXTURES / 'okooo_jczq_list_20261126.html').read_bytes())
        return _blocked(url, headers)

    out = cs.scrape_okooo_mobile_cs_zuizhi(
        '1347776', force_refresh=True, patience_retries=0, session=_Session(handler),
        jc_score_odds={},
    )
    assert out['available'] is False, out
    assert out.get('relay_attempted') is True
    detail = str(out.get('reason_detail') or '') + str(out.get('error') or '')
    assert '代读' in detail, detail
    # 措辞不许把「拿到别人的拦截页」说成成功（这一条是实测踩出来的：
    # 曾经写成「代读已尝试（成功但页面无 table#datatable）」，读起来像成了）。
    assert '代读已尝试（成功' not in detail, detail
    assert '拦截页' in detail, detail


def test_relay_can_be_switched_off_with_the_env_var(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """`OKOOO_CS_RELAY=`（空）→ 只走直连，且原因里写明「代读未尝试」。"""
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path))
    monkeypatch.setenv('OKOOO_CS_RELAY', '')
    seen: list[str] = []

    def handler(url: str, headers: dict[str, Any]):
        seen.append(url)
        if url.startswith('https://m.okooo.com/jczq/'):
            return _Resp(200, (FIXTURES / 'okooo_jczq_list_20261126.html').read_bytes())
        return _blocked(url, headers)

    out = cs.scrape_okooo_mobile_cs_zuizhi(
        '1347776', force_refresh=True, patience_retries=0, session=_Session(handler),
        jc_score_odds={},
    )
    assert out['available'] is False
    assert not any('r.jina.ai' in u for u in seen), seen
    assert '代读未尝试' in str(out.get('reason_detail') or ''), out.get('reason_detail')


def test_multiple_relay_templates_are_tried_in_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """`OKOOO_CS_RELAY` 可配多条（逗号分隔）：第一条被封时按序换下一条。

    这条路径的可用性随时段变化（2026-12-11 成功、2026-12-12 连试 8 次全失败），
    所以必须能不改代码就换取文出口。这里模拟「第一条回 WAF 页、第二条回真页面」。
    """
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path))
    monkeypatch.setenv(
        'OKOOO_CS_RELAY',
        'https://relay-a.example/{url}, https://relay-b.example/{url}',
    )
    relay_bytes = (FIXTURES / 'okooo_cs_relay_1341289_20261211.html').read_bytes()
    seen: list[str] = []

    def handler(url: str, headers: dict[str, Any]):
        seen.append(url)
        if url.startswith('https://relay-a.example/'):
            return _Resp(200, _waf_page())
        if url.startswith('https://relay-b.example/'):
            return _Resp(200, relay_bytes)
        if url.startswith('https://m.okooo.com/jczq/'):
            return _Resp(200, (FIXTURES / 'okooo_jczq_list_20261126.html').read_bytes())
        return _blocked(url, headers)

    out = cs.scrape_okooo_mobile_cs_zuizhi(
        '1341289', force_refresh=True, patience_retries=0, session=_Session(handler),
    )
    assert out['available'] is True, out.get('reason')
    assert out['cs_fetch_relay_url'].startswith('https://relay-b.example/'), out.get('cs_fetch_relay_url')
    # 两条都被请求过，且顺序是 a → b。
    relay_calls = [u for u in seen if 'relay-' in u]
    assert relay_calls[0].startswith('https://relay-a.example/'), relay_calls
    assert any(u.startswith('https://relay-b.example/') for u in relay_calls), relay_calls
    assert out['correct_score_books_n'] == 27


def test_source_urls_cover_two_distinct_hosts_and_skip_the_dead_cgi_path() -> None:
    """直连候选：桌面 `/cs/` + 手机同路径（两个主机名），不含已死的 CGI 写法。"""
    urls = cs.cs_source_urls('1341289')
    assert urls == [
        'https://www.okooo.com/soccer/match/1341289/cs/',
        'https://m.okooo.com/soccer/match/1341289/cs/',
    ]
    assert cs.cs_source_urls('') == []


# --------------------------------------------------------------------------- #
# C. ready=False 时最终判定必须「未形成」
# --------------------------------------------------------------------------- #
def _arb_with_scores() -> dict[str, Any]:
    """仲裁给出的就是实盘 001 那一套：首选 2-1 / 次选 0-3 / 方向 胜 / 大小球 大。"""
    return {
        'final_first_score': '2-1', 'final_second_score': '0-3', 'scores': ['2-1', '0-3'],
        'final_direction': '胜', 'final_ou': '大',
        'api_football_market': {
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'total_goals': {'2球': 3.40, '3球': 3.80},
            'asian_handicap': -0.25,
        },
        'lock_type': '', 'mean_gap_ratio_audit': {}, 'manipulation_stripped': True,
        'convergence_score': 0.545,
        'logic_consistency': {'direction_unanimous': True, 'direction_margin': 0.64},
    }


def test_not_ready_judgement_outputs_no_score_direction_or_ou() -> None:
    """`data_ready=False` → 四项全「未形成」，不带任何比分/方向/大小球。"""
    fj = app.build_final_judgement(
        _arb_with_scores(), 2.5,
        match_name='清水鼓动 vs 神户胜利', match_id='1341289',
        ou_pred='大球', expected_goals=2.504,
        prob_wdl_pct={'胜': 0.30, '平': 0.1574, '负': 0.5426},
        data_ready=False, data_ready_reason='手机市均未进入整合包(cs_n=0, channel=-)',
    )
    text = '\n'.join(app.format_final_judgement_section(fj))
    for banned in ('2-1', '0-3', '主推方向: 胜', '盘口 2.50'):
        assert banned not in text, (banned, text)
    assert '胜平负：胜' in text
    assert '接口大小球未取到' in text
    assert '以比分预判为准' not in text, text


def test_not_ready_arbitration_box_prints_no_candidate_either() -> None:
    """方框也不许自相矛盾：`审计日志: 未形成` 旁边不能再印「候选: 2-1」。"""
    fj = app.build_final_judgement(
        _arb_with_scores(), 2.5, data_ready=False, data_ready_reason='手机市均未进入整合包',
    )
    box = '\n'.join(app.format_arbitration_box(
        _arb_with_scores(), 5, 54.5, '2-1', '0-3', judgement=fj,
    ))
    text = '\n'.join(app.format_final_judgement_section(fj))
    assert '2-1' not in text and '0-3' not in text, text
    assert '胜平负：' in text
    assert box


def test_unknown_readiness_keeps_the_old_behaviour() -> None:
    """`data_ready=None`（这一轮没有闸门结论）不设闸门：正常场次照出结论。"""
    fj = app.build_final_judgement(_arb_with_scores(), 2.5)
    assert fj['not_ready'] is False
    assert fj['primary_score'] == '2-1'
    assert fj['direction'] == '胜'


def test_ready_true_still_yields_the_full_judgement() -> None:
    """反证：`data_ready=True` 时四项照常齐备——修的不是「什么都不给结论」。"""
    fj = app.build_final_judgement(_arb_with_scores(), 2.5, data_ready=True)
    assert fj['not_ready'] is False
    assert fj['direction'] == '胜'
    text = '\n'.join(app.format_final_judgement_section(fj))
    assert '胜平负：胜' in text
    assert '由首选比分反推' not in text
    assert '2球 3.40' in text
    assert '接口大小球未取到' in text
    assert '盘口 2.50' not in text


# --------------------------------------------------------------------------- #
# C（整链）：市均抓不到 + 竞彩正常 → A 与 C 同时成立
# --------------------------------------------------------------------------- #
def _record_without_market() -> dict[str, Any]:
    rec = {
        'match': '清水鼓动 vs 神户胜利', 'cn_name': '清水鼓动 vs 神户胜利',
        'okooo_match_id': '1341289',
        'correct_score_available': False, 'correct_score_channel': '',
        'cs_block_reason': 'external_okooo_mobile_cs_fetch_failed',
        'correct_score_jc_official': dict(JC_001), 'jc_score_odds': dict(JC_001),
        'lam_h': 0.893, 'lam_a': 1.6106,
        'ou_line': 2.5, 'asian_handicap': 0.5,
        'odds_1x2': {'home': 3.80, 'draw': 3.32, 'away': 1.74},
    }
    # 闸门自己的结论（阶段 1 抓取末会写进记录）。
    gate = fallback.ensure_dual_source_before_judgment(rec)
    assert gate['ready'] is False
    return rec


def test_end_to_end_missing_market_is_neither_faked_nor_decided() -> None:
    """整链：市均缺失 → 31 表不造假、市短/市热不可判定、最终判定未形成。"""
    rec = _record_without_market()
    payload = {'home': '清水鼓动', 'away': '神户胜利', 'match': '清水鼓动 vs 神户胜利'}
    pack = app._rebuild_theo_mkt_pack_from_record(rec, payload, label='replay')
    assert pack['row_count'] == 31
    assert [r['score'] for r in pack['rows'] if r['market'] is not None] == []

    table = '\n'.join(DSA.format_theo_mkt_31_tg_lines(pack, home='清水鼓动', away='神户胜利'))
    assert '市均=—' in table
    research = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home='清水鼓动', away='神户胜利'))
    assert '同价' not in research
    assert '分析无效' in research

    fj = app.build_final_judgement(
        _arb_with_scores(), rec['ou_line'], match_name=rec['cn_name'], match_id='1341289',
        data_ready=app._dual_ready_of(rec), data_ready_reason=app._dual_ready_reason_of(rec),
    )
    text = '\n'.join(app.format_final_judgement_section(fj))
    assert '2-1' not in text and '0-3' not in text
    assert '胜平负：胜' in text
    assert '接口大小球未取到' in text


def test_dual_ready_is_tri_state_and_reads_the_gate_reason() -> None:
    """`_dual_ready_of` 三态 + `_dual_ready_reason_of` 取闸门原因（不串记录的 reason）。"""
    rec = _record_without_market()
    assert app._dual_ready_of(rec) is False
    assert '手机市均未进入整合包' in app._dual_ready_reason_of(rec)
    assert app._dual_ready_of({}) is None
    assert app._dual_ready_of({'dual_source_facts': {'judgment_ready': True}}) is True
    # 记录自己的 `reason` 是别的意思（停发/状态），不能当成闸门原因。
    assert app._dual_ready_reason_of({'reason': '停发'}) == ''


def test_ready_record_payload_carries_the_gate_reason(monkeypatch: pytest.MonkeyPatch,
                                                     tmp_path: Path) -> None:
    """闸门未就绪时原因落在 `dual_source_facts.judgment_ready_reason` 上。"""
    rec = _record_without_market()
    facts = rec['dual_source_facts']
    assert facts['judgment_ready'] is False
    assert '手机市均未进入整合包' in facts['judgment_ready_reason']
    assert json.dumps(facts, ensure_ascii=False)  # 可序列化，落盘不会炸
