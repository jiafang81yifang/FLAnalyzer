"""`send_tg` 以 HTML 模式一次送达：不许再出现「HTML解析失败」回退（缺陷 2 第二条守卫）。

`_tg_post` 在这里被替换成**本地假实现**：它只做一件事——把收到的 HTML 交给一个
极小的标签栈校验器。不平衡就返回 `'PARSE_ERROR'`，与 Telegram 的 400
（``Can't find end tag`` / ``Unexpected end tag``）等价。于是这条测试直接测
「报告在真实分块之后能不能让 Telegram 接受」，全程零网络请求。
"""
from __future__ import annotations

import re

import pytest

import app_v84_hermes as app
import blade_deepseek_pipeline as pipe
import tg_goal_table as tgt

_TAG_RE = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9]*)[^<>]*>')


def _balanced(text: str) -> bool:
    stack: list[str] = []
    for match in _TAG_RE.finditer(text):
        closing, name = match.group(1) == '/', match.group(2).lower()
        if name not in ('pre', 'b', 'i', 'code', 'u', 's'):
            continue
        if closing:
            if not stack or stack[-1] != name:
                return False
            stack.pop()
        else:
            stack.append(name)
    return not stack


SAMPLE = {
    'avg': {
        '0球': '18.05', '1球': '13.70', '2球': '13.66', '3球': '13.42',
        '4球': '8.10', '5球': '9.90', '6球': '12.30', '7+': '9.12',
    },
    'win_score': {col: '2-1' for col in tgt.COLS},
    'win_odds': {col: '8.40' for col in tgt.COLS},
    'draw_score': {col: '1-1' for col in tgt.COLS},
    'draw_odds': {col: '6.20' for col in tgt.COLS},
    'lose_score': {col: '0-2' for col in tgt.COLS},
    'lose_odds': {col: '11.30' for col in tgt.COLS},
}


def _pack() -> dict:
    """最小可渲染的 31 全表：够让市短比分矩阵与市热矩阵出真网格。"""
    return {'rows': [
        {'score': '1-0', 'market_odds_raw': 6.0, 'jc_odds_raw': 8.0},
        {'score': '2-0', 'market_odds_raw': 5.0, 'jc_odds_raw': 7.0},
        {'score': '2-1', 'market_odds_raw': 7.0, 'jc_odds_raw': 9.0},
        {'score': '0-0', 'market_odds_raw': 9.0, 'jc_odds_raw': 7.0},
        {'score': '1-1', 'market_odds_raw': 10.0, 'jc_odds_raw': 8.0},
    ]}


def _report_html() -> str:
    pages = tgt.build_goal_table_messages_text(SAMPLE)
    sections = pipe.DeepSeekAnalyzer.build_deepseek_only_tg_sections(
        theo_mkt_31_tg_lines=pipe.DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(
            _pack(), home='摩雷伦斯', away='圣克拉拉'),
        ds_payload={'theo_mkt_31_pack': _pack()},
        home='摩雷伦斯', away='圣克拉拉',
        title_line='[竞彩-周六014] 摩雷伦斯 vs 圣克拉拉 2026-11-28 23:00',
        goal_table_tg_lines=pages,
        mkt_over_theo_tg_lines=['📉【市热超理论专表】', '  条数: 22'],
        heat_tg_lines=['🔥【市热对照】', '  市热 6 项｜市短 19 项'],
        desc_lines=['DeepSeek 数据分析研判报告', '  正文一段。'],
    )
    report = '\n\n'.join(sections)
    return pipe.DeepSeekAnalyzer.format_matrix_dual_prejudge_html(report)


def test_send_tg_html_mode_succeeds_without_parse_fallback(monkeypatch, capsys) -> None:
    """报告以 HTML 模式发出去：每个分块都被「Telegram」接受，没有一次回退。"""
    calls: list[dict] = []

    def _fake_post(url, payload):
        calls.append(dict(payload))
        body = str(payload.get('text') or '')
        if payload.get('parse_mode') == 'HTML' and not _balanced(body):
            return 'PARSE_ERROR'
        return True

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:AAFakeTokenForOfflineTestsOnly')
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')

    html = _report_html()
    assert app.send_tg(html, parse_mode='HTML') is True

    captured = capsys.readouterr()
    assert 'HTML解析失败' not in captured.out, captured.out
    assert '回退纯文本发送' not in captured.out, captured.out
    # 每个分块都以 HTML 模式发了一次，且只发了一次（没有「先失败再纯文本重发」）。
    assert calls, '一个请求都没发'
    assert all(call.get('parse_mode') == 'HTML' for call in calls), calls
    assert len(calls) == len(pipe.split_tg_html_preserving_pre(html, 4000))


def test_send_tg_repairs_a_genuinely_broken_tag_before_posting(monkeypatch, capsys) -> None:
    """对照组：真的坏标签**不许发出去**——发送前最后校验补齐、打日志，HTML 一次送达。

    这条证明上一条不是因为「假 _tg_post 永远返回成功」才通过：同一个假实现
    对原始坏 HTML 会返回 PARSE_ERROR（先断言这一点），而 `send_tg` 交给它的
    是补齐后的正文，于是一次都没有 400。
    """
    calls: list[dict] = []

    def _fake_post(url, payload):
        calls.append(dict(payload))
        body = str(payload.get('text') or '')
        if payload.get('parse_mode') == 'HTML' and not _balanced(body):
            return 'PARSE_ERROR'
        return True

    broken = '<pre>| 1 | 2 |'
    assert _fake_post('', {'text': broken, 'parse_mode': 'HTML'}) == 'PARSE_ERROR'
    calls.clear()

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:AAFakeTokenForOfflineTestsOnly')
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')

    assert app.send_tg(broken, parse_mode='HTML') is True
    captured = capsys.readouterr()
    assert 'HTML解析失败' not in captured.out
    assert '[TG标签校验] 单条消息' in captured.out
    assert '块尾补闭合 </pre>' in captured.out
    assert [call.get('parse_mode') for call in calls] == ['HTML']
    assert calls[0]['text'] == '<pre>| 1 | 2 |</pre>'


def test_send_tg_still_falls_back_when_telegram_rejects_anyway(monkeypatch, capsys) -> None:
    """标签平衡之外的原因让 Telegram 仍回 400 时，纯文本回退还在（最后一道网）。"""
    calls: list[dict] = []

    def _fake_post(url, payload):
        calls.append(dict(payload))
        return 'PARSE_ERROR' if payload.get('parse_mode') == 'HTML' else True

    monkeypatch.setattr(app, '_tg_post', _fake_post)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:AAFakeTokenForOfflineTestsOnly')
    monkeypatch.setattr(app, 'current_tg_chat_id', lambda: '1')

    assert app.send_tg('<b>标题</b>\n正文', parse_mode='HTML') is True
    captured = capsys.readouterr()
    assert 'HTML解析失败' in captured.out
    assert [call.get('parse_mode') for call in calls] == ['HTML', None]
    assert calls[1]['text'] == '标题\n正文'


@pytest.mark.parametrize('marker', [
    '⚽【0球~7+ 均赔/比分表】',
    '市短比分矩阵',
])
def test_every_preformatted_section_is_inside_its_own_pre(marker: str, monkeypatch) -> None:
    """每个等宽段都在自己的 `<pre>` 里，且分块之后仍然完整。"""
    html = _report_html()
    chunks = pipe.split_tg_html_preserving_pre(html, 4000)
    holders = [chunk for chunk in chunks if marker in chunk]
    assert holders, marker
    for chunk in holders:
        assert _balanced(chunk), chunk[:120]
        assert '<pre>' in chunk and '</pre>' in chunk
