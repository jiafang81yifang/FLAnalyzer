"""方向锁 DTI 后校验（`analyze_match` 里调 `DeepSeekAnalyzer._score_wdl` 的第一处）修复后的行为。

## 修复前

`DeepSeekAnalyzer` 类面上没有 `_score_wdl`，这一处每次都抛 `AttributeError`，被
自己的 `except` 接住，只打印 `⚠️ [方向锁] DTI后校验异常: … has no attribute
'_score_wdl'`。也就是说，只要本场有方向锁，这条校验**从来没执行过**。

## 修复后

校验真的执行：本场首选比分方向与**操作员**锁内方向不同 → 打印
`⚠️ [方向锁] 首选比分 X 与锁内方向 Y 不一致（不事后改比分，按引擎输出为准）`；
同向或首选比分为空 → 什么都不打印。两种情况都**不改比分**——这里只是披露。

钉两层：

1. **整场真跑**：真的 `analyze_match`（网与 TG 摘掉、澳客比分页走仓库 fixture），
   history 里放一把操作员锁。修复后这一处真的调到了 `_score_wdl`，且没有
   `DTI后校验异常`；反证：把类面 `_score_wdl` 删掉，同一场又打出那行异常。
   离线时 λ 不成形，这一处拿到的首选比分是空串，所以整场跑看不到「不一致」披露。
2. **这一处的原文**：用 AST 从 `app_v84_hermes.py` 取出这一处的 `try` 块（不是抄写），
   在受控的首选比分/锁下执行：异向 → 打印披露、同向/空 → 不打印、比分不变；
   删掉类面 `_score_wdl` → 退回 `DTI后校验异常`。
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / 'app_v84_hermes.py'
FIXTURE = ROOT / 'tests' / 'fixtures' / 'okooo_desktop_cs_1347776.html'
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FID = 'DTI_LOCK_FID'
MISMATCH = '与锁内方向'
SWALLOWED = 'DTI后校验异常'


@pytest.fixture(autouse=True, scope='module')
def _restore_pipeline_runtime():
    """Importing the app calls `bind_hermes_runtime` on the shared pipeline module.

    That rebinds the DeepSeek key/model for every later test in the process
    (`analyze_match_judgment` then reports `deepseek_api_key_missing`).
    """
    import blade_deepseek_pipeline as pipe

    saved = dict(pipe._RUNTIME)
    yield
    pipe._RUNTIME.clear()
    pipe._RUNTIME.update(saved)


def _load_app() -> Any:
    module = sys.modules.get('_dti_lock_check_app')
    if module is not None:
        return module
    spec = importlib.util.spec_from_file_location('_dti_lock_check_app', APP_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules['_dti_lock_check_app'] = module
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(module)
    return module


def _operator_lock(direction: str) -> dict[str, Any]:
    return {'direction_lock': {'locked': True, 'direction': direction, 'source': 'operator'}}


# --------------------------------------------------------------------------- #
# 1. 整场真跑
# --------------------------------------------------------------------------- #
def _offline_app(monkeypatch, tmp_path: Path) -> Any:
    import requests

    def _offline(*_a, **_k):
        raise requests.ConnectionError('offline: direction lock DTI check test')

    class _OfflineSession:
        def __init__(self, *_a, **_k):
            pass

        def get(self, *_a, **_k):
            _offline()

        def post(self, *_a, **_k):
            _offline()

        def close(self):
            pass

    monkeypatch.setattr(requests, 'get', _offline)
    monkeypatch.setattr(requests, 'post', _offline)
    monkeypatch.setattr(requests, 'Session', _OfflineSession)
    monkeypatch.setattr(time, 'sleep', lambda *_a, **_k: None)
    monkeypatch.setenv('BLADE_HEADLESS', '1')
    monkeypatch.setenv('MODELS_DIR', str(tmp_path / 'models'))
    # analyze_match writes DEEPSEEK_CHAT_MODEL and the pipeline's last-completion
    # state; registering them here makes the teardown put them back.
    monkeypatch.delenv('DEEPSEEK_CHAT_MODEL', raising=False)
    import blade_deepseek_pipeline as pipe
    for name in ('_LAST_COMPLETION_ERROR', '_LAST_COMPLETION_LOCAL'):
        if hasattr(pipe, name):
            monkeypatch.setattr(pipe, name, getattr(pipe, name))
    app = _load_app()
    state = tmp_path / 'state'
    state.mkdir(exist_ok=True)
    for name in ('HISTORY_FILE', 'HIT_HISTORY_FILE', 'RULES_FILE', 'GAME_THEORY_FILE'):
        monkeypatch.setattr(app, name, str(state / Path(getattr(app, name)).name))
    monkeypatch.setattr(app, 'safe_api_get', lambda *_a, **_k: None)
    monkeypatch.setattr(app, 'send_tg', lambda *_a, **_k: False)

    okooo = sys.modules['okooo_mobile_cs']
    page = okooo._parse_cs_datatable(okooo.decode_okooo_html(FIXTURE.read_bytes()))
    fed = {'correct_score_page_avg': dict(page.get('page_avg') or {}),
           'correct_score_books_avg': dict(page.get('books_avg') or {})}
    monkeypatch.setattr(app, 'scrape_okooo_detail', lambda *_a, **_k: json.loads(json.dumps(fed)))
    return app


def _run_match(app: Any, monkeypatch, lock: str) -> tuple[str, list[tuple[Any, int]]]:
    """跑一场真 analyze_match；返回 (日志, [(传给 _score_wdl 的比分, 调用行号)])."""
    Path(app.HISTORY_FILE).write_text(
        json.dumps({FID: _operator_lock(lock)}, ensure_ascii=False), encoding='utf-8')
    calls: list[tuple[Any, int]] = []
    real = app.DeepSeekAnalyzer.__dict__.get('_score_wdl')
    if real is not None:
        def _recording(score: Any) -> str:
            calls.append((score, sys._getframe(1).f_lineno))
            return real.__func__(score)

        monkeypatch.setattr(app.DeepSeekAnalyzer, '_score_wdl', staticmethod(_recording))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        app.analyze_match({'id': FID, 'cn_name': '锁甲 vs 锁乙', 'league': '西甲',
                           'okooo_match_id': '1347776'})
    return buf.getvalue(), calls


def _dti_site_line() -> int:
    for node in ast.walk(ast.parse(APP_PATH.read_text(encoding='utf-8'))):
        if (isinstance(node, ast.Try) and any(
                isinstance(h.name, str) and h.name == '_lock_dti_err' for h in node.handlers)):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Attribute) and sub.attr == '_score_wdl'
                        and isinstance(sub.value, ast.Name) and sub.value.id == 'DeepSeekAnalyzer'):
                    return sub.lineno
    raise AssertionError('app 里找不到方向锁 DTI 后校验那一处')


def test_with_an_operator_lock_the_check_now_runs_instead_of_raising(monkeypatch, tmp_path) -> None:
    app = _offline_app(monkeypatch, tmp_path)
    log, calls = _run_match(app, monkeypatch, '负')
    site = _dti_site_line()
    assert SWALLOWED not in log, [ln for ln in log.splitlines() if SWALLOWED in ln]
    assert "has no attribute '_score_wdl'" not in log
    assert [line for _score, line in calls if line == site], (
        f'方向锁校验（app 第 {site} 行）没有调到 _score_wdl：{calls}'
    )


def test_without_the_class_attribute_the_same_match_swallows_the_error(monkeypatch, tmp_path) -> None:
    app = _offline_app(monkeypatch, tmp_path)
    monkeypatch.delattr(app.DeepSeekAnalyzer, '_score_wdl')
    log, _calls = _run_match(app, monkeypatch, '负')
    hits = [ln.strip() for ln in log.splitlines() if SWALLOWED in ln]
    assert hits and "has no attribute '_score_wdl'" in hits[0], hits


# --------------------------------------------------------------------------- #
# 2. 这一处的原文，受控输入
# --------------------------------------------------------------------------- #
def _dti_block() -> Any:
    tree = ast.parse(APP_PATH.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(
                isinstance(h.name, str) and h.name == '_lock_dti_err' for h in node.handlers):
            module = ast.Module(body=[node], type_ignores=[])
            return compile(module, str(APP_PATH), 'exec')
    raise AssertionError('app 里找不到方向锁 DTI 后校验那一处')


def _exec_block(app: Any, first_score: str, lock: str) -> tuple[str, str]:
    scope = {
        'lookup_direction_lock_payload': app.lookup_direction_lock_payload,
        'operator_locked_direction': app.operator_locked_direction,
        'DeepSeekAnalyzer': app.DeepSeekAnalyzer,
        'history': {FID: _operator_lock(lock)},
        'fid': FID,
        'first_score': first_score,
    }
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        exec(_dti_block(), scope)  # noqa: S102 - the block is the app's own source
    return buf.getvalue(), scope['first_score']


@pytest.mark.parametrize(('first_score', 'lock', 'discloses'), [
    ('3-0', '负', True),
    ('1-1', '胜', True),
    ('0-2', '平', True),
    ('2-1', '胜', False),
    ('1-1', '平', False),
    ('0-2', '负', False),
    ('', '负', False),
])
def test_the_check_discloses_only_a_mismatch_and_never_rewrites_the_score(
        first_score: str, lock: str, discloses: bool) -> None:
    app = _load_app()
    out, after = _exec_block(app, first_score, lock)
    assert SWALLOWED not in out, out
    assert after == first_score
    if discloses:
        assert f'首选比分 {first_score} {MISMATCH} {lock} 不一致' in out, out
    else:
        assert MISMATCH not in out, out


def test_the_block_without_the_class_attribute_falls_back_to_the_swallowed_error(monkeypatch) -> None:
    app = _load_app()
    monkeypatch.delattr(app.DeepSeekAnalyzer, '_score_wdl')
    out, after = _exec_block(app, '3-0', '负')
    assert after == '3-0'
    assert SWALLOWED in out and "has no attribute '_score_wdl'" in out, out
    assert MISMATCH not in out
