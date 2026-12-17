"""Shared test isolation.

Three load-bearing things live here. Each one exists because of a failure that is
green when a file runs alone and red in a full run — the class of defect a
per-test assertion cannot catch, because the damage lands in *someone else's*
test.

1. **`sys.path`** — many tests import a sibling runtime module by bare name
   (`import score_matrices`, `import okooo_mobile_cs`, …) instead of
   `spec_from_file_location`, and `pytest` does not add the rootdir to
   `sys.path`; it adds the test file's own directory. Without this the suite
   dies at collection with `ModuleNotFoundError: No module named
   'odds_index_math'`.

2. **No test may leave a live thread behind** — see `_join_stray_threads`.
   `app._start_background_skill` spawns a daemon thread and returns immediately.
   A test that calls the real `deepseek_flash_skill_dispatch('auto_run')` gets
   that thread and never waits for it. The thread then outlives its test and
   keeps calling `app.save_json(app.HISTORY_FILE, …)`.

   That is what corrupted E9: `scripts/sweep_100k_e2e.run_shard` redirects
   `app.HISTORY_FILE` to its own temp file with
   `mock.patch.object(app, 'HISTORY_FILE', hist_path)`, and `HISTORY_FILE` is a
   **module attribute shared by the whole process**. A stray thread that wakes
   up inside that window reads the redirected path and writes the E9 replay
   record — so the replay under comparison is not the one the first pass wrote.
   Proven directly: a worker thread started inside such a patch writes to the
   patched path (see the guard in `tests/test_thread_isolation.py`).

3. **No test may write into the process working directory** — see
   `_isolate_cwd_writes`. Same shape of damage: a leftover `match_history.json`
   makes the next test's "an empty program directory stays empty" assertion fail
   on someone else's debris.

The old autouse fixture that redirected `CODE_IMPROVEMENTS_DIR` is gone with the
write it redirected: `analyze_and_generate` no longer touches the filesystem, so
there is nothing to keep out of the tree. `tests/test_side_effect_hygiene.py`
proves that directly, and from an empty directory rather than from a patched
constant.
"""
from __future__ import annotations

import importlib
import os
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The app's embedded-module loader uses the embedded copy whenever a sibling
# `<name>.py` differs from it — right for a single-file install, wrong for this
# source tree, where the revert controls (`scripts/matrix_revert_control.py`,
# `scripts/verify_gate_reverts.sh`) edit a sibling module in place and expect the
# tests to see the edit. The loader's explicit switch keeps the source-tree
# semantics; tests that exercise the single-file behaviour run in a subprocess
# with the variable removed.
os.environ.setdefault('BLADE_PREFER_SIBLING_MODULES', '1')

#: How long a stray thread gets to finish before we give up on it.
#:
#: This is not a "grant the racy thing more time" knob. It is the boundary
#: between "the thread was going to exit on its own" and "the thread is blocked
#: forever". A daemon thread blocked on a socket that the offline stubs made
#: unreachable will not exit in any amount of time, so waiting longer would just
#: slow the suite down without fixing anything. What matters is that the thread
#: is *known about* and reported, not that it is waited out.
_STRAY_THREAD_TIMEOUT_S = 10.0

#: Files/dirs a test may legitimately create in the repo root. Kept explicit and
#: narrow: everything a test writes of its own belongs under `tmp_path`.
#:
#: The temptation is to add `reports/` here — production code creates it
#: (`okooo_mobile_cs._cache_dir()` does `mkdir(parents=True)`) and it is a legal
#: runtime artefact. Adding it would be the wrong fix: it would only silence the
#: symptom while letting whatever gets written *inside* `reports/` go unexamined.
#: Instead `_redirect_runtime_output` below points those paths at a tmp dir, so
#: the directory never appears in the repo root at all.
#:
#: `.pytest_cache/` is the one entry that belongs here rather than in a redirect:
#:
#:   * **no test creates it.** pytest itself does (`Cache` calls
#:     `self.cachedir.mkdir()` lazily, the first time something touches the cache),
#:     so there is nothing for a test to route through `tmp_path`, and no env
#:     variable or ini switch that a checkout-local redirect can use portably.
#:   * **it is not debris of this suite.** It is pytest's own bookkeeping dir,
#:     named identically by every pytest run on every machine, and it never holds
#:     anything a "the working directory was left untouched" assertion guards
#:     against — those look at real program outputs (`match_history.json`,
#:     `brain_rules.txt`, …), see `tests/test_side_effect_hygiene.py`.
#:   * **on a pristine checkout it appears mid-run**, during some arbitrary test's
#:     teardown window. Before this line, a fresh clone failed exactly one run with
#:     `ERROR at teardown of ... 在仓库根目录留下了文件：['.pytest_cache']` —
#:     attributed to whichever test happened to be running, which is precisely the
#:     mis-attribution this fixture exists to prevent.
#:
#: `tests/test_thread_isolation.py` had already carved the same name out of its
#: own snapshot for the same reason; this is that judgement applied once, in the
#: shared place, instead of once per guard.
_ALLOWED_ROOT_WRITES: frozenset[str] = frozenset({'.pytest_cache'})

#: Runtime output that production code writes relative to the cwd, redirected
#: here so it never lands in the checkout.
#:
#: `reports/` is legal production output — `okooo_mobile_cs` writes the
#: six-market contradiction store and its HTTP cache under it — so it is *not* a
#: test writing garbage, and it must not be flagged as such. Redirecting is
#: stronger than allow-listing the directory: with the redirect the directory is
#: never created in the repo root, so there is nothing to allow.
#:
#: How each one is redirected matters, and **none of it needs a production
#: change**:
#:
#:   * `OKOOO_CACHE_DIR` / `OKOOO_STORE_PATH` — production reads both at call
#:     time (`okooo_mobile_cs._cache_dir()` / `_store_path()`). Env **crosses
#:     process boundaries**, which matters here: some tests drive
#:     `scripts/full_audit.py` and `scripts/scan_report_surfaces.py` as
#:     subprocesses, and a same-process `mock.patch` cannot reach those. Those
#:     subprocesses still create `reports/` via `mkdir(parents=True)`, which is
#:     how 2 teardown errors survived an earlier attempt that only patched.
#:   * `okooo_mobile_cs._STORE` / `app.RULES_FILE` / `app.HIT_HISTORY_FILE` —
#:     module-level paths with no env switch (or, for the app's, no reader that
#:     consults env). Patched on the module object for the whole session so the
#:     in-process writers land in tmp too.
#:
#: Session-wide rather than per-test because the writers are reached through
#: code paths a given test does not name (a review driven by a scan script, a
#: scraping helper three calls deep), so a per-test patch cannot enumerate them.
_RUNTIME_CACHE_ENV: tuple[tuple[str, str], ...] = (
    ('OKOOO_CACHE_DIR', 'okooo_cache'),
    ('OKOOO_STORE_PATH', 'six_market_contradictions.json'),
    # ruff 的缓存目录。`scripts/audit_module_api.py` 与 `scripts/check_all.py`
    # 都会跑 `python -m ruff check`，不加这项 ruff 就在**当前工作目录**建
    # `.ruff_cache/`。那些脚本是被子进程调用的，同进程的 mock 到不了，
    # 但 env 会随 `subprocess` 继承 —— 所以这一条必须走 env。
    ('RUFF_CACHE_DIR', 'ruff_cache'),
)

#: `(module name, attribute, tmp filename)` — module globals patched for the
#: whole session so runtime output lands in a tmp dir instead of the checkout.
_RUNTIME_PATH_ATTRS: tuple[tuple[str, str, str], ...] = (
    ('okooo_mobile_cs', '_STORE', 'six_market_contradictions.json'),
    ('app_v84_hermes', 'RULES_FILE', 'brain_rules.txt'),
    ('app_v84_hermes', 'HIT_HISTORY_FILE', 'hit_history.json'),
    ('app_v84_hermes', 'GAME_THEORY_FILE', 'game_theory_report.txt'),
)


@pytest.fixture(scope='session', autouse=True)
def _redirect_runtime_output(tmp_path_factory):
    """Point `reports/`-style runtime output at a session tmp dir.

    Without this, any test that reaches okooo scraping or the six-market cache
    makes production code create `reports/` **in the repo root**
    (`mkdir(parents=True)`), and `_isolate_cwd_writes` then reports dozens of
    tests as having "left a file behind". That is a false positive against
    legitimate production behaviour, and it is what turned a random single
    failure into a stable 30-error gate.

    Nothing here changes production defaults: the source still says
    `reports/six_market_contradictions.json`, `brain_rules.txt`, etc. The
    redirect lives entirely in the test session.
    """
    root = tmp_path_factory.mktemp('runtime-output')
    patchers = []

    previous_env: dict[str, str | None] = {}
    for env_name, leaf in _RUNTIME_CACHE_ENV:
        previous_env[env_name] = os.environ.get(env_name)
        target = root / leaf
        target.parent.mkdir(parents=True, exist_ok=True)
        os.environ[env_name] = str(target)

    for module_name, attr, leaf in _RUNTIME_PATH_ATTRS:
        module = importlib.import_module(module_name)
        if not hasattr(module, attr):
            continue
        # 保留原值的类型：`okooo_mobile_cs._STORE` 是 `Path`，代码对它调
        # `.with_name(...)`；塞成 `str` 会让那条路径抛 AttributeError。
        # `RULES_FILE` 等是裸文件名字符串，仍给字符串。
        original = getattr(module, attr)
        target = root / leaf
        value = target if isinstance(original, Path) else str(target)
        patcher = mock.patch.object(module, attr, value, create=True)
        patcher.start()
        patchers.append(patcher)

    yield

    for patcher in reversed(patchers):
        patcher.stop()
    for env_name, old in previous_env.items():
        if old is None:
            os.environ.pop(env_name, None)
        else:
            os.environ[env_name] = old


def _live_threads(exclude: set[int]) -> list[threading.Thread]:
    """Non-main, still-alive threads that were not running before the test."""
    current = threading.current_thread()
    return [
        t for t in threading.enumerate()
        if t is not current and t.ident not in exclude and t.is_alive()
    ]


def _thread_snapshot() -> set[int]:
    return {t.ident for t in threading.enumerate() if t.ident is not None}


def _root_snapshot() -> set[str]:
    """Entries at the repo root, so a test that writes there can be attributed."""
    try:
        return {p.name for p in ROOT.iterdir()}
    except OSError:
        return set()


@pytest.fixture(autouse=True)
def _isolate_team_name_candidates(tmp_path, monkeypatch):
    """队名候补库按测试隔离。

    不隔离的话，同一对未映射队名被两条测试各看一次，第二次会计入累计命中，
    把正式 `team_name_map.json` 写脏。候补是运行期产物，不能落在仓库根目录。
    """
    monkeypatch.setenv(
        'TEAM_NAME_CANDIDATES_PATH',
        str(tmp_path / 'team_name_candidates.json'),
    )


@pytest.fixture(autouse=True)
def _isolate_cwd_writes(request):
    """Fail the test that writes into the repo root, then clean it up.

    A leftover `match_history.json` in the repo root makes the *next* test's
    "an empty program directory stays empty" assertion fail on someone else's
    debris (that is `tests/test_side_effect_hygiene.py`). Attribution has to
    happen here because no single test can see the cause: the file appears while
    a later test is running.

    Declared **before** `_join_stray_threads` on purpose: pytest finalises
    fixtures in reverse order of setup, so the thread join runs first and this
    snapshot sees the file the stray thread wrote. Get the order wrong and a
    thread that writes a moment after its own test ends is blamed on whichever
    test is running when the file appears — the exact mis-attribution that made
    the original E9 failure look random. `tests/test_thread_isolation.py` pins
    the ordering.
    """
    before = _root_snapshot()

    yield

    after = _root_snapshot()
    created = {name for name in after - before if name not in _ALLOWED_ROOT_WRITES}
    for name in sorted(created):
        # Clean up first: even when this test fails, the debris must not be left
        # for the next one.
        path = ROOT / name
        try:
            if path.is_dir():
                import shutil
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    if created:
        pytest.fail(
            f'{request.node.nodeid} 在仓库根目录留下了文件：{sorted(created)}。'
            '测试产物必须写在 tmp_path 里（或在测试内自清理）；'
            '否则后一个"程序目录保持为空"的断言会被前一个测试的残留打红。'
        )


@pytest.fixture(autouse=True)
def _join_stray_threads(request):
    """Fail the test that leaves a live thread, and shut that thread down.

    Why this is the root fix and not a workaround: the damage is caused by a
    thread **surviving its test**. Waiting it out with a longer timeout, or
    retrying the victim, leaves the thread alive and only changes whether the
    corruption is observed — the same E9 shard would still be reading a file
    another thread may write. Joining it at the end of the test that created it
    removes the second writer entirely, so the E9 window has exactly one
    participant by construction.

    Declared **after** `_isolate_cwd_writes` so that its teardown runs first
    (pytest finalises in reverse order of setup): join the strays, then let the
    cwd snapshot see whatever they wrote.
    """
    before = _thread_snapshot()

    yield

    strays = _live_threads(before)
    for thread in strays:
        thread.join(timeout=_STRAY_THREAD_TIMEOUT_S)

    still = _live_threads(before)
    if still:
        pytest.fail(
            f'{request.node.nodeid} 留下了存活线程：'
            f'{[t.name for t in still]}。'
            '后台线程会活过测试，并可能写进**后一个**测试重定向过的模块属性'
            '（例如 run_shard 用 mock.patch 重定向的 app.HISTORY_FILE），'
            '使别人的 E9 读到不是自己写的记录。请在测试里 stub 掉起线程的入口，'
            '或在测试内 join 它。'
        )
