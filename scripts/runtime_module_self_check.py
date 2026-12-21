"""Self-check runtime support modules used by app_v84_hermes."""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('OKOOO_CACHE_DIR', tempfile.mkdtemp(prefix='flanalyzer-okooo-selfcheck-'))

import blade_deepseek_pipeline as ds
import blade_ml_engine as ml
import convergence_arbitrator as arb
import odds_fallback as fb
import odds_index_math as odds
import okooo_mobile_cs as okooo
import score_matrices as sm
import sporttery_jc as jc
import unified_odds_evaluator as unified
from ProductionRunnerBridge import attach_engine_clearing

#: The exact inputs the score-matrix blocks share; kept here so a self-test stub
#: and the real call cannot drift apart.
MATRIX_MARKET = {score: 10.0 for score in sm.THIRTY_ONE_SCORES}
MATRIX_JC = {score: {'odds': 9.0, 'heat_seats': 1} for score in sm.THIRTY_ONE_SCORES}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def require_dict(value: Any, key: str | None = None) -> dict[str, Any]:
    require(isinstance(value, dict), f'expected dict, got {type(value).__name__}')
    data = value
    if key is not None:
        require(key in data, f'missing key {key!r}: {data}')
    return data


# --------------------------------------------------------------------------- #
# Blocks, one per category
# --------------------------------------------------------------------------- #
#: category -> the check body. Each raises AssertionError when the module under
#: test returns the wrong shape; that is what the self-test drives a defect into.
def check_prompt_assembly() -> None:
    messages = ds.assemble_prompt(facts={'score': '1-0'}, task='self-check')
    require(bool(messages) and messages[0]['role'] == 'system', 'deepseek prompt assembly failed')


def check_local_json() -> None:
    require_dict(ds.deepseek_json(ds.assemble_prompt(facts={'score': '1-0'}, task='self-check')))


def check_jc_payload() -> None:
    require_dict(ds.DeepSeekAnalyzer.build_jc_cross_only_payload({'match': 'A vs B'}),
                 'judgment_universe')


def check_ml_train() -> None:
    bundle = ml.train_from_history(
        {'1': {'actual_score': '2-1', 'lam_h': 1.5, 'lam_a': 1.0}}, save=False)
    require_dict(bundle, 'rows')


def check_ml_predict() -> None:
    predicted = require_dict(ml.predict_match_ml({'lam_h': 1.2, 'lam_a': 0.8}), 'top_scores')
    require(predicted.get('preferred_score') == '', 'poisson must not emit a first pick')


def check_okooo_zuizhi() -> None:
    heat = okooo.scrape_okooo_mobile_cs_zuizhi(
        'demo', html='<td>1-0</td><td>6.5</td><td>1-1</td><td>5.2</td>')
    require_dict(heat, 'ranking')


def check_okooo_six() -> None:
    six = okooo.scrape_okooo_mobile_six_markets('demo', html='大小 2.5 亚盘 -0.5')
    require_dict(six, 'boards_hit')


def check_odds_instant() -> None:
    inst = odds.calc_instant_probs(2.0, 3.2, 4.0)
    require(bool(inst['valid'] and inst['home']), 'instant probability calculation failed')


def check_odds_fallback() -> None:
    rec = {'odds_correct_score': {'1-0': 6.0}}
    require_dict(fb.apply_fallback_cs_to_rec(rec), 'ranking')


def check_jc_table() -> None:
    table = jc.build_merged_market_heat_jc_table(
        {'ranking': [{'score': '1-0', 'heat': 0.2}]}, {'1-0': 6.0})
    require_dict(table, 'rows')


def check_arbitration() -> None:
    direction, resolution = arb.resolve_direction(['1-0', '2-1'])
    require(direction == '' and isinstance(resolution, dict), 'arbitration direction failed')
    ou = arb.ou_verdict(['1-1', '2-1'], 2.5)
    require(isinstance(ou, dict) and ou.get('verdict') == '' and ou.get('available') is False,
            'arbitration ou failed')


def check_bridge() -> None:
    require_dict(attach_engine_clearing({}), 'available')


def check_matrix_count() -> None:
    matrices = sm.build_score_matrices('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    require(len(matrices.matrix_31) == 31, 'score matrix must carry all 31 scores')


def check_matrix_tree() -> None:
    # 「15 战术池」（2026-11-29）与「最低前 8 均差」（2026-12-06）两张表都已按
    # 用户要求整段删除，数据层同批下线，所以这里不再断言任何 top_8 字段。
    matrices = sm.build_score_matrices('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    require(
        (matrices.channel_summary.win_count, matrices.channel_summary.draw_count,
         matrices.channel_summary.loss_count) == (13, 5, 13),
        'direction tree must be 13/5/13',
    )


def check_matrix_ratio() -> None:
    # 摘要段的「第 1/第 2 名比值」现在直接来自有价行排序，不是 Top-8 表。
    matrices = sm.build_score_matrices('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    require(matrices.rank1_rank2_ratio == 1.0, 'rank1/rank2 ratio must survive the top-8 removal')


def check_render_markdown() -> None:
    matrices = sm.build_score_matrices('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    require(bool(sm.format_matrices_markdown(matrices)), 'markdown rendering failed')


def check_render_telegram() -> None:
    matrices = sm.build_score_matrices('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    require(bool(sm.format_matrices_telegram(matrices)), 'telegram rendering failed')


def check_unified_sources() -> None:
    """竞彩盘(CN)与国际盘(INTL)必须被区分；未知来源必须拒绝而不是当默认盘口。"""
    evaluator = unified.UnifiedOddsEvaluator()
    cn = evaluator.evaluate_1x2('SELFCHECK_UNIFIED', 'CN', (1.9, 3.5, 4.1))
    require_dict(cn, 'outcomes')
    require(cn.get('source_type') == 'CN', f'source_type must stay CN: {cn.get("source_type")}')
    try:
        evaluator.evaluate_1x2('SELFCHECK_UNIFIED', 'MIXED', (1.9, 3.5, 4.1))
    except ValueError:
        pass
    else:
        raise AssertionError('unknown source_type must raise, not fall back to a default board')


CHECKS: dict[str, Callable[[], None]] = {
    'prompt-assembly': check_prompt_assembly,
    'local-json': check_local_json,
    'jc-payload': check_jc_payload,
    'ml-train': check_ml_train,
    'ml-predict': check_ml_predict,
    'okooo-zuizhi': check_okooo_zuizhi,
    'okooo-six': check_okooo_six,
    'odds-instant': check_odds_instant,
    'odds-fallback': check_odds_fallback,
    'jc-table': check_jc_table,
    'arbitration': check_arbitration,
    'bridge': check_bridge,
    'unified-sources': check_unified_sources,
    'matrix-count': check_matrix_count,
    'matrix-tree': check_matrix_tree,
    'matrix-ratio': check_matrix_ratio,
    'render-markdown': check_render_markdown,
    'render-telegram': check_render_telegram,
}

#: Blocks that reach the network when the module ignores the `html=` we pass. They
#: are still worth asserting (the shape contract holds offline), but the self-test
#: baseline blocks sockets so a sandbox without egress fails fast instead of
#: waiting out the scraper's retry ladder.
NETWORK_BLOCKS = frozenset({'okooo-zuizhi', 'okooo-six'})

#: category -> (description, module object, attribute, replacement).
#:
#: The defect is planted in the **dependency the block consumes**, not in the
#: assertion: a self-test that rewrote its own `require(...)` could always pass.
DEFECTS: dict[str, tuple[str, Any, str, Any]] = {
    'prompt-assembly': (
        'assemble_prompt 返回空消息列表', ds, 'assemble_prompt', lambda *a, **k: []),
    'local-json': (
        'deepseek_json 返回字符串而不是 dict', ds, 'deepseek_json', lambda *a, **k: 'not a dict'),
    'jc-payload': (
        'build_jc_cross_only_payload 丢掉 judgment_universe',
        ds.DeepSeekAnalyzer, 'build_jc_cross_only_payload', staticmethod(lambda *a, **k: {})),
    'ml-train': (
        'train_from_history 返回空 dict', ml, 'train_from_history', lambda *a, **k: {}),
    'ml-predict': (
        'predict_match_ml 返回空 dict', ml, 'predict_match_ml', lambda *a, **k: {}),
    'okooo-zuizhi': (
        'scrape_okooo_mobile_cs_zuizhi 返回不可用包', okooo,
        'scrape_okooo_mobile_cs_zuizhi', lambda *a, **k: {'available': False}),
    'okooo-six': (
        'scrape_okooo_mobile_six_markets 返回不可用包', okooo,
        'scrape_okooo_mobile_six_markets', lambda *a, **k: {'available': False}),
    'odds-instant': (
        'calc_instant_probs 报 valid=False', odds, 'calc_instant_probs',
        lambda *a, **k: {'valid': False, 'home': None}),
    'odds-fallback': (
        'apply_fallback_cs_to_rec 返回空 dict', fb, 'apply_fallback_cs_to_rec',
        lambda *a, **k: {}),
    'jc-table': (
        'build_merged_market_heat_jc_table 返回空 dict', jc,
        'build_merged_market_heat_jc_table', lambda *a, **k: {}),
    'arbitration': (
        'resolve_direction 又从比分写出方向', arb, 'resolve_direction',
        lambda *a, **k: ('胜', {})),
    'bridge': (
        'attach_engine_clearing 返回空 dict', sys.modules[__name__], 'attach_engine_clearing',
        lambda *a, **k: {}),
    'unified-sources': (
        '来源归一化不再拒绝未知来源，默认落到 CN 竞彩盘',
        unified.UnifiedOddsEvaluator, '_normalize_source',
        classmethod(lambda cls, source_type: str(source_type).strip().upper()
                    if str(source_type).strip().upper() in cls.VALID_SOURCES else 'CN')),
    'matrix-count': (
        'build_score_matrices 只给 30 项', sm, 'build_score_matrices',
        lambda *a, **k: _stub_matrices(scores=sm.THIRTY_ONE_SCORES[:30])),
    'matrix-tree': (
        'build_score_matrices 的方向树变成 14/4/13', sm, 'build_score_matrices',
        lambda *a, **k: _stub_matrices(counts=(14, 4, 13))),
    'matrix-ratio': (
        'build_score_matrices 的 rank1/rank2 比值变成 2.0', sm, 'build_score_matrices',
        lambda *a, **k: _stub_matrices(ratio=2.0)),
    'render-markdown': (
        'format_matrices_markdown 返回空串', sm, 'format_matrices_markdown', lambda *a, **k: ''),
    'render-telegram': (
        'format_matrices_telegram 返回空列表', sm, 'format_matrices_telegram', lambda *a, **k: []),
}


def _stub_matrices(*, scores: Any = None, counts: Any = None, ratio: Any = None) -> Any:
    """A matrix bundle with exactly one field broken, built from the real one.

    `_REAL_BUILD_MATRICES` is captured at import: the stub replaces the module
    attribute, so calling `sm.build_score_matrices` here would call the stub
    again and recurse until the stack dies.
    """
    real = _REAL_BUILD_MATRICES('SELFCHECK_31', MATRIX_MARKET, MATRIX_JC)
    names = ('win_count', 'draw_count', 'loss_count')
    summary = real.channel_summary if counts is None else type(real.channel_summary)(
        **{**{f.name: getattr(real.channel_summary, f.name)
               for f in real.channel_summary.__dataclass_fields__.values()},
           **dict(zip(names, counts))}
    )
    return type(real)(
        match_id=real.match_id,
        matrix_31=real.matrix_31 if scores is None else [real.matrix_31[0]] * len(scores),
        rank1_rank2_ratio=real.rank1_rank2_ratio if ratio is None else ratio,
        is_even_match=real.is_even_match,
        channel_summary=summary,
        market_priced_count=real.market_priced_count,
    )


#: Captured before any stub can shadow the module attribute (see `_stub_matrices`).
_REAL_BUILD_MATRICES = sm.build_score_matrices


# --------------------------------------------------------------------------- #
# Self-test
# --------------------------------------------------------------------------- #
def _block_sockets() -> Callable[[], None]:
    """Make every outbound connect fail immediately; return the undo."""
    real_connect = socket.socket.connect

    def _connect(self: Any, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        if host in ('127.0.0.1', '::1', 'localhost'):
            return real_connect(self, address)
        raise OSError(101, 'Network is unreachable (self-test)')

    socket.socket.connect = _connect

    def _undo() -> None:
        socket.socket.connect = real_connect

    return _undo


def self_test() -> int:
    """Prove each block's assertions go red when the module under test misbehaves.

    Why the defect goes into the dependency rather than the assertion: a
    `require(...)` that can be edited into passing proves nothing. Each case
    swaps the module attribute the block consumes for a broken stand-in, calls
    the untouched block, and demands AssertionError.

    Why a clean baseline first: if a block already fails on the real modules, a
    later red result cannot be attributed to the planted defect. The baseline
    also blocks sockets so the two scraper blocks fail fast on a sandbox with no
    egress instead of sleeping through the retry ladder.
    """
    unknown = sorted(set(DEFECTS) - set(CHECKS))
    uncovered = sorted(set(CHECKS) - set(DEFECTS))
    if unknown or uncovered:
        print(f'FAIL self-test table incomplete: 未登记={unknown} 未覆盖={uncovered}')
        return 1

    undo = _block_sockets()
    try:
        base_failures = []
        for category, check in CHECKS.items():
            try:
                check()
            except AssertionError as exc:
                base_failures.append(f'{category}: {exc}')
        print(f'SELFTEST baseline: 块 {len(CHECKS)}  失败 {len(base_failures)}')
        if base_failures:
            print('FAIL 真模块上基线就红，任何红都不能归因于植入的缺陷:')
            for line in base_failures:
                print(f'  - {line}')
            return 1

        rows: list[tuple[str, str, str]] = []
        for category, (what, holder, attr, broken) in DEFECTS.items():
            # Save the raw attribute from `__dict__` when present: for a classmethod
            # `getattr` returns a *bound* method, and restoring that would bind the
            # class as `self` on the next call.
            had_raw = attr in getattr(holder, '__dict__', {})
            original_raw = getattr(holder, '__dict__', {}).get(attr)
            original = getattr(holder, attr)
            setattr(holder, attr, broken)
            try:
                CHECKS[category]()
            except AssertionError as exc:
                rows.append((category, what, str(exc)))
            else:
                rows.append((category, what, ''))
            finally:
                if had_raw:
                    setattr(holder, attr, original_raw)
                else:
                    setattr(holder, attr, original)
    finally:
        undo()

    failures = 0
    print()
    print('类别 → 植入的缺陷 → 断言报出的失败')
    for category, what, message in rows:
        if message:
            print(f'PASS {category:16s} {message[:76]}  <- {what}')
        else:
            print(f'FAIL {category:16s} 植入缺陷后断言仍通过——这条检查没有牙齿  <- {what}')
            failures += 1

    print()
    print(f'SELFTEST 类别 {len(CHECKS)}  已自检 {len(rows)}  变红 {len(rows) - failures}  '
          f'未变红 {failures}')
    return 0 if failures == 0 else 1


def main(self_test_mode: bool = False) -> None:
    if self_test_mode:
        raise SystemExit(self_test())
    for check in CHECKS.values():
        check()
    print(json.dumps({'ok': True, 'checked': len(CHECKS)}, ensure_ascii=False))


if __name__ == '__main__':
    main('--self-test' in sys.argv[1:])
