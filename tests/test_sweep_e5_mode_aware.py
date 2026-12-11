"""E5 per-chunk tag balance applies to HTML deliveries only — and stays red there.

`parse_mode=None` bodies are not parsed by Telegram, so a literal `<` in them is
text. Everything below pins the other side: the same function must still flag an
unbalanced HTML chunk and a bare `<` in an HTML chunk, the plain-text path must
keep the size / lossless / page-break checks, and the real emit path must judge
each body by the mode it was actually sent with.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def S():
    scripts = str(ROOT / 'scripts')
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import sweep_100k_e2e
    return sweep_100k_e2e


UNBALANCED_HTML = '<b>标题</b>\n<pre>|1-0|8.50|\n|0-0|9.10|\n'
#: 一段**确实含裸 `<`** 的正文样张。它不是任何现存文案的拷贝：报告面中文化后
#: σ 判定式那行已不再出现裸 `<`（改成「倾市热高平概率=0.19 → 小于 0.50」），
#: 所以这里显式构造一个 HTML 敌对样张——E5 的「裸 `<` 交给 Telegram 会 400」
#: 这条判据必须继续被测，不能因为生产文案变干净就把用例弱化成空断言。
BARE_LT = '分流依据：倾市热高平概率 0.19 → < 0.50（判别模块分流判定：市短低平）\n'


def _e5(defects):
    return [d for inv, d in defects if inv == 'E5']


def test_unbalanced_html_chunk_is_still_red(S):
    assert S.PIPE.tg_html_tag_defects(UNBALANCED_HTML)
    assert 'chunk_tag_unbalanced' in _e5(S._check_split(UNBALANCED_HTML, html=True))
    # the default is the strict mode
    assert 'chunk_tag_unbalanced' in _e5(S._check_split(UNBALANCED_HTML))


def test_bare_lt_in_html_chunk_is_still_red(S):
    assert S.PIPE.tg_html_tag_defects(BARE_LT)
    assert 'chunk_tag_unbalanced' in _e5(S._check_split(BARE_LT, html=True))


def test_only_plain_text_delivery_skips_the_tag_check(S):
    assert _e5(S._check_split(BARE_LT, html=False)) == []
    assert _e5(S._check_split(UNBALANCED_HTML, html=False)) == []


def test_plain_text_keeps_size_lossless_and_page_break_checks(S, monkeypatch):
    monkeypatch.setattr(S.PIPE, 'split_tg_html_preserving_pre',
                        lambda text, limit: ['x' * (S.MAX_TG_LEN + 1), 'a\x0cb'])
    got = _e5(S._check_split('short body', html=False))
    assert f'chunk_too_long:{S.MAX_TG_LEN + 1}' in got
    assert 'page_break_survived_into_a_chunk' in got
    assert 'split_not_lossless' in got
    assert 'chunk_tag_unbalanced' not in got


def test_delivery_mode_lookup(S):
    body = BARE_LT
    assert S._delivered_as_html({'_sent_modes': [(None, body)]}, body) is False
    assert S._delivered_as_html({'_sent_modes': [('HTML', body)]}, body) is True
    # a body the capture cannot account for is judged strictly
    assert S._delivered_as_html({'_sent_modes': [(None, 'other')]}, body) is True
    assert S._delivered_as_html({}, body) is True


def test_real_empty_render_fallback_is_judged_by_its_send_mode(S, tmp_path):
    """空渲染兜底（`render_fallback='empty'`）的正文按**实际投递模式**判 E5。

    ## 这条用例测什么，以及为什么样张要自己拼

    它测的是「同一个正文，纯文本投递不该因裸 `<` 被判红，HTML 投递必须判红」——
    也就是 `_check_report` 是否读了 `_sent_modes`，而不是一律按 HTML 判。

    报告面中文化之后，σ 判定式那行已不再出现裸 `<`（改成「倾市热高平概率=0.19
    → 小于 0.50」），真实兜底正文里一个 `<` 都没有了。**前提没了不等于判据没了**：
    E5 的「裸 `<` 交给 Telegram 会 400」仍然必须被测。所以这里在真实产物后面
    追加一段确实含 `<` 的样张（`BARE_LT`），既保住「真实 emit 产出的正文」这一层，
    也保住「裸 `<` 的判定」这一层——不做成空断言，也不把生产文案改回去迁就测试。
    """
    case = S._build_case(20261127 + 14)
    case['render_fallback'] = 'empty'
    sent, out = S._run_once(case, os.path.join(tmp_path, 'h.json'))
    real_body = max((t for t in sent if t), key=len)
    # 真实兜底正文：纯文本、无标签。
    assert [pm for pm, _ in case['_sent_modes']] == [None]
    assert '<pre>' not in real_body, '兜底正文不该带等宽块标签'
    # 造一个既来自真实路径、又确实含裸 `<` 的样张。
    body = real_body + '\n' + BARE_LT
    case['_sent_modes'] = [(None, body)]
    sent = [body]
    assert '<' in body, '前提：样张必须真的含裸 `<`，否则这条用例测不到东西'
    assert _e5(S._check_report(case, sent, out)) == []

    # 同一个正文，一旦投递方式是 HTML，裸 `<` 必须被判红。
    case['_sent_modes'] = [('HTML', body)]
    assert 'chunk_tag_unbalanced' in _e5(S._check_report(case, sent, out))
