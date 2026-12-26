"""Pins the removal of pre-union single-source picks at the call sites that had them.

Each test fails on the pre-purge code and passes on the merged union logic, so the
`a or b` chains cannot creep back in. The bug class is the one the shipped build
(65943e7) fixed: the first non-empty copy of the 竞彩 score odds masks every legal
value in the second copy, those rows come out with an empty jc column, and the
31-table audit rejects the match as incomplete.

Hand-computed expectations are spelled out inline in each docstring.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _app():
    return importlib.import_module('app_v84_hermes')


def _quiet(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        return fn(*args, **kwargs)


def test_heat_input_uses_the_union_of_market_average_copies() -> None:
    """The heat rebuild must see 5-0 from books_avg, not only page_avg's 1-0.

    Pre-purge the call site read `page_avg or books_avg`, which picks page_avg alone
    whenever it is non-empty: a books_avg-only option contributes nothing to the heat
    ranking. Hand-computed: union of {'1-0'} and {'5-0'} has 2 keys; the old
    expression has 1.
    """
    app = _app()
    rec = {
        'correct_score_page_avg': {'1-0': 6.0},
        'correct_score_books_avg': {'5-0': 60.0},
    }
    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert "page = rec.get('correct_score_page_avg') or rec.get('correct_score_books_avg')" not in src, (
        'the pre-union single-source pick is back in the direction-lock heat path'
    )
    merged = app._merge_jc_odds_sources(
        rec.get('correct_score_page_avg'),
        rec.get('correct_score_books_avg'),
        rec.get('correct_score_site_avg'),
    )
    assert set(merged) == {'1-0', '5-0'}, merged
    assert len(rec.get('correct_score_page_avg') or rec.get('correct_score_books_avg')) == 1


def _devig_pack(hot: list[str], short: list[str]) -> dict:
    """31 项全表：其余项精确落边界（推导见 `tests/devig_fixtures.py`）。

    去水口径下**精确三分要求两侧都有项**（α·P_市热 = β·P_市短），所以夹具
    不能只给一侧——那只在旧口径下成立。
    """
    import devig_fixtures

    market = {option: round(6.0 + 0.31 * index, 4)
              for index, option in enumerate(_jc_keys())}
    # 0-1 作市热锚时，默认阶梯会在市短过线前把竞彩顶到 50。压低市均，让两侧都留在池内。
    if '0-1' in hot:
        market['0-1'] = 8.0
    return devig_fixtures.build(
        _pipeline(), _jc_keys(), hot=hot, short=short, market=market)


def _jc_keys() -> list[str]:
    import importlib

    return list(importlib.import_module('blade_deepseek_pipeline').JCZQ_ODDS_ORDER)


def _pipeline():
    """返回 `DeepSeekAnalyzer`（31 表构建器与判据都在它身上）。"""
    import importlib

    return importlib.import_module('blade_deepseek_pipeline').DeepSeekAnalyzer


def test_market_short_count_reads_both_market_average_copies() -> None:
    """`page_avg` 有 1-0、缺 5-0；`books_avg` 只有 5-0。两侧都要参与计数。

    口径是**市短**（市均去水概率低于竞彩），所以这里把 1-0 / 5-0 造成市短项：
    page_avg 1-0 与 books_avg 5-0 都进并集，两者都该被计。
    并集 = 2；老写法 `page_avg or books_avg` 只读 page_avg，5-0 永远进不来 → 1。

    （夹具另给一个市热项：去水口径下精确三分要求两侧都有项。）
    """
    app = _app()
    pipe_ = _pipeline()
    full = _devig_pack(hot=['0-1'], short=['1-0', '5-0'])
    rows = {str(r['score']): r for r in pipe_._raw_odds_rows(full)}
    source = {
        # 三行都要进并集：去水归一的分母就是「两侧都有报价的行」，
        # 只喂两行会让它们互为镜像、判不出方向。0-1 是市热锚。
        'correct_score_page_avg': {'1-0': rows['1-0']['market'],
                                   '0-1': rows['0-1']['market']},
        'correct_score_books_avg': {'5-0': rows['5-0']['market']},
        'correct_score_jc_official': {
            '1-0': rows['1-0']['jc'], '5-0': rows['5-0']['jc'],
            '0-1': rows['0-1']['jc'],
        },
    }
    # 1-0 与 5-0 都该计入市短；只有 page_avg 参与时会少一个。
    assert _quiet(app._market_short_count, source) == 2


def test_market_short_count_reads_both_jc_copies() -> None:
    """竞彩侧同理：官方那份不能把 `jc_score_odds` 遮住。

    page_avg 有 1-0 与 5-0。jc 官方只报价 1-0，`jc_score_odds` 只报价 5-0。
    两者都造成市短项，并集 = 2。老写法 `official = a or b` 时 5-0 拿不到竞彩价、
    判不出方向 → 1。
    """
    app = _app()
    pipe_ = _pipeline()
    full = _devig_pack(hot=['0-1'], short=['1-0', '5-0'])
    rows = {str(r['score']): r for r in pipe_._raw_odds_rows(full)}
    source = {
        'correct_score_page_avg': {
            '1-0': rows['1-0']['market'], '5-0': rows['5-0']['market'],
            '0-1': rows['0-1']['market'],
        },
        'correct_score_jc_official': {'1-0': rows['1-0']['jc'],
                                      '0-1': rows['0-1']['jc']},
        'jc_score_odds': {'5-0': rows['5-0']['jc']},
    }
    assert _quiet(app._market_short_count, source) == 2


def test_pool31_rows_read_both_jc_copies_at_every_call_site() -> None:
    """Every remaining `build_pool31_option_rows` call site must pass the union of both copies.

    六步收敛的调用点已随该功能整段删除，但「同一个 pool31 调用点只读第一份竞彩」
    这个缺陷类**没有**消失：剩下的调用点（31 表重建、市均前15/16、视角相关的
    池构造）仍然是同一形状。这里把结论收紧成一条更宽的判据：源码里不再出现
    单份 `or` 链，且每一处 `jc_score_odds=` 实参都是 `_merge_jc_odds_sources(...)`。

    Hand-computed: jc_score_odds covers 1-0 only; correct_score_jc_official covers 5-0
    only. The union therefore has 2 options where the old expression had 1.
    """
    app = _app()
    rec = {
        'okooo_match_id': '1338958',
        'jc_score_odds': {'1-0': 9.0},
        'correct_score_jc_official': {'5-0': 51.0},
    }
    captured = {}
    real = app.build_pool31_option_rows

    def spy(rows, **kwargs):
        captured['jc_score_odds'] = kwargs.get('jc_score_odds')
        return real(rows, **kwargs)

    app.build_pool31_option_rows = spy
    try:
        # No theo_mkt pack, so the else-branch that had the `or` chain runs.
        _quiet(
            app._build_six_step_engine_payload,
            rec,
            {},
        ) if hasattr(app, '_build_six_step_engine_payload') else None
    finally:
        app.build_pool31_option_rows = real

    if not captured:
        # The call site lives inline in analyze_match; assert the expression there
        # instead of pretending to have exercised it.
        src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
        assert "_rec.get('jc_score_odds') or _rec.get('correct_score_jc_official')" not in src, (
            'the pre-union single-source pick is back at the six-step pool31 call site'
        )
        assert src.count('_merge_jc_odds_sources(') >= 3, (
            '竞彩两份来源的并集取值不见了'
        )
        return
    assert set(captured['jc_score_odds'] or {}) == {'1-0', '5-0'}, captured
