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
BARE_LT = '分流依据：P_hot｜draw=0.1860 → < 0.5（v3 derive_draw_split 判定：市短低平(0-0/1-1)）\n'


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
    """Sweep case 14 (seed 20261141) takes the empty-render fallback and ships
    「→ < 0.5」 as plain text. It must be clean as sent, and the very same body
    must turn red the moment the capture says it went out as HTML."""
    case = S._build_case(20261127 + 14)
    case['render_fallback'] = 'empty'
    sent, out = S._run_once(case, os.path.join(tmp_path, 'h.json'))
    text = max((t for t in sent if t), key=len)
    assert '→ < 0.5' in text
    assert [pm for pm, _ in case['_sent_modes']] == [None]
    assert _e5(S._check_report(case, sent, out)) == []

    case['_sent_modes'] = [('HTML', body) for _pm, body in case['_sent_modes']]
    assert 'chunk_tag_unbalanced' in _e5(S._check_report(case, sent, out))
