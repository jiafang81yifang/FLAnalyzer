"""The acceptance gates must be able to *see* a defect, not merely avoid going red.

`scripts/full_audit.py` prints 709 PASS lines, and `scripts/verify_embedded_modules.py`
/ `scripts/runtime_module_self_check.py` print clean summaries. None of that says the
checks have teeth: a comparison that always returns "equal" prints the same thing.

This file runs each gate's own `--self-test`, which plants one real defect per check
category and requires the matching check to go **red**. A category that stays green
after a defect is a failure here, which is the only way "the gate is green" and "the
gate would have caught this" become the same statement.

Why subprocess and not an in-process import: the gates import the sibling runtime
modules, and `sys.modules` is process-global. `tests/` already exercises those modules
(and `conftest` patches some of their globals), so an in-process run would see
whatever the rest of the session left loaded. Each gate therefore runs as its own
process, from the repo root, exactly as `scripts/check_all.py` invokes it.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'

#: The node probe in full_audit needs lodash + validator. `scripts/pytest_offline.py`
#: defaults this the same way; without it the probe FAILs, the audit reports 691
#: instead of 709, and every category baseline looks broken for the wrong reason.
NODE_PATH = '/tmp/nm/node_modules'


def _run(args: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items()
           if k not in {'PYTHONPATH', 'TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY',
                        'AUTO_CHAT_ID', 'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR',
                        'RUFF_CACHE_DIR', 'API_FOOTBALL_KEY',
                        'BLADE_API_FOOTBALL_KEY', 'SNIPER_BOT_TOKEN'}}
    env.setdefault('NODE_PATH', NODE_PATH)
    return subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, *args], cwd=str(ROOT), text=True, capture_output=True,
        timeout=timeout, check=False, env=env,
    )


def _lines(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stdout or '') + (proc.stderr or '')


# --------------------------------------------------------------------------
# scripts/full_audit.py --self-test
# --------------------------------------------------------------------------
def test_full_audit_plants_a_defect_per_category_and_every_one_goes_red() -> None:
    """Every self-testable category must go red when its defect is planted.

    Revert tested: make any check's comparison unconditional (e.g. return True from
    a probe) and its category prints `植入缺陷后仍全绿` → this test fails naming it.
    """
    proc = _run(['scripts/full_audit.py', '--self-test'], timeout=3600)
    out = _lines(proc)
    assert proc.returncode == 0, out[-6000:]

    # The baseline must be green, otherwise nothing below is attributable.
    assert 'SELFTEST baseline: 检查 709  PASS 709  FAIL 0' in out, out[-4000:]

    # No category may silently stay green, and none may be skipped as "no checks ran".
    assert '植入缺陷后仍全绿' not in out, out[-6000:]
    assert '该类别一条检查都没跑到' not in out, out[-6000:]
    assert '缺陷没能落地' not in out, out[-6000:]

    summary = [ln for ln in out.splitlines() if ln.startswith('SELFTEST 类别')]
    assert summary, out[-2000:]
    assert '未变红 0' in summary[-1], summary[-1]


def test_full_audit_default_run_is_unchanged_by_the_self_test_flag() -> None:
    """`--self-test` is opt-in: the default run must still be the shipped 709-check matrix.

    Revert tested: make `--self-test` the default (or let the stage table drop a
    stage) and the count or the FAIL column moves.
    """
    proc = _run(['scripts/full_audit.py'], timeout=1800)
    out = _lines(proc)
    assert proc.returncode == 0, out[-6000:]
    assert 'TOTAL 709  PASS 709  FAIL 0' in out, out[-3000:]
    assert 'SELFTEST' not in out, 'the default run must not print self-test output'


def test_full_audit_category_table_matches_the_checks_that_actually_report() -> None:
    """Every declared category must have a name prefix, and no prefix may be dead.

    Revert tested: rename a check so its prefix no longer matches, and the self-test
    reports `该类别一条检查都没跑到` instead of passing by accident.
    """
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    assert full_audit.CATEGORIES, 'the stage table declares no categories'
    assert len(set(full_audit.CATEGORIES)) == len(full_audit.CATEGORIES), 'duplicate category'
    for category in full_audit.CATEGORIES:
        assert full_audit.CATEGORY_PREFIXES.get(category), f'{category} has no name prefix'
    # Every category is either planted or explicitly declared untestable.
    declared = {d.category for d in full_audit.DEFECTS} | set(full_audit.NOT_SELF_TESTABLE)
    assert declared == set(full_audit.CATEGORIES)


def test_a_planted_defect_that_stays_green_is_reported_as_a_failure(capsys) -> None:
    """The false-green rule itself: a toothless check must not be scored as covered.

    This is the guard the whole file exists for. `_verdict` is pure, so the rule can
    be pinned without re-running 43 subprocesses.
    """
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    defect = full_audit.Defect('syntax', 'selftest 用的假缺陷')

    # went red -> proven
    assert full_audit._verdict([(defect, ['syntax:score_books.py'], 28, '')]) == 0
    # stayed green -> not proven
    assert full_audit._verdict([(defect, [], 28, '')]) == 1
    assert '这条检查没有牙齿' in capsys.readouterr().out
    # nothing was even run -> not proven
    assert full_audit._verdict([(defect, [], 0, '')]) == 1
    # the defect never landed -> not proven
    assert full_audit._verdict([(defect, ['syntax:x'], 28, 'LookupError: …')]) == 1


def test_untestable_categories_are_declared_with_a_reason() -> None:
    """A category nobody can break must be named, never quietly omitted."""
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    for category, reason in full_audit.NOT_SELF_TESTABLE.items():
        assert category in full_audit.CATEGORIES, category
        assert len(reason) > 40, f'{category}: the reason must say why, not just "n/a"'
        assert category not in {d.category for d in full_audit.DEFECTS}, category


# --------------------------------------------------------------------------
# scripts/verify_embedded_modules.py --self-test
# --------------------------------------------------------------------------
def test_verify_embedded_modules_self_test_sees_every_defect() -> None:
    proc = _run(['scripts/verify_embedded_modules.py', '--self-test'], timeout=900)
    out = _lines(proc)
    assert proc.returncode == 0, out[-4000:]
    assert 'SELFTEST baseline: PROBLEMS 0' in out, out[-2000:]
    assert '未变红 0' in out, out[-4000:]


def test_verify_embedded_modules_default_run_is_unchanged() -> None:
    proc = _run(['scripts/verify_embedded_modules.py'], timeout=600)
    out = _lines(proc)
    assert proc.returncode == 0, out[-4000:]
    assert 'PROBLEMS 0' in out
    assert 'SELFTEST' not in out


def test_embedded_body_drift_is_caught_not_just_a_first_line_change() -> None:
    """The `embed-in-sync` probe must compare the whole body.

    Regression test for a real hole: the probe's docstring claimed a whole-body
    comparison while the code only looked for the module's **first line**. Appending
    a line to a module's body therefore kept all 709 checks green. Restoring the
    first-line needle makes this test fail at the appended-comment case.
    """
    sys.path.insert(0, str(SCRIPTS))
    import shutil
    import tempfile

    import full_audit

    with tempfile.TemporaryDirectory(prefix='flaudit-embed-') as tmp:
        case = Path(tmp) / 'tree'
        shutil.copytree(ROOT, case, ignore=shutil.ignore_patterns(
            '.git', '__pycache__', 'node_modules', '.pytest_cache', '.ruff_cache', 'dist'))
        source = case / 'score_books.py'
        # Body change only: the docstring (first line) is untouched.
        source.write_text(
            source.read_text(encoding='utf-8') + '\n# body drift, embed not rebuilt\n',
            encoding='utf-8')
        audit = full_audit.Audit()
        full_audit.audit_embedded_block(audit, case)
        red = [r.name for r in audit.failed]
        assert 'embed-in-sync:score_books' in red, red


# --------------------------------------------------------------------------
# scripts/runtime_module_self_check.py --self-test
# --------------------------------------------------------------------------
def test_runtime_module_self_check_self_test_sees_every_defect() -> None:
    proc = _run(['scripts/runtime_module_self_check.py', '--self-test'], timeout=900)
    out = _lines(proc)
    assert proc.returncode == 0, out[-4000:]
    assert 'SELFTEST baseline: 块' in out, out[-2000:]
    assert '失败 0' in out, out[-2000:]
    assert '未变红 0' in out, out[-4000:]


def test_runtime_module_self_check_default_run_is_unchanged() -> None:
    proc = _run(['scripts/runtime_module_self_check.py'], timeout=900)
    out = _lines(proc)
    assert proc.returncode == 0, out[-4000:]
    assert '{"ok": true' in out
    assert 'SELFTEST' not in out


def test_runtime_module_check_blocks_are_all_planted() -> None:
    """Each block must have a defect, or it is a check nobody proved."""
    sys.path.insert(0, str(SCRIPTS))
    import runtime_module_self_check as rmsc

    assert set(rmsc.CHECKS) == set(rmsc.DEFECTS), (
        sorted(set(rmsc.CHECKS) - set(rmsc.DEFECTS)), sorted(set(rmsc.DEFECTS) - set(rmsc.CHECKS)))
    assert len(rmsc.CHECKS) >= 17


@pytest.mark.parametrize('category', ['matrix-count', 'matrix-tree', 'matrix-ratio'])
def test_runtime_matrix_blocks_reject_a_broken_matrix(category: str) -> None:
    """The matrix blocks assert real numbers, so a one-field break must be rejected.

    Revert tested: drop the `require(...)` body from a matrix block and this fails
    with "DID NOT RAISE" instead of silently covering it.
    """
    sys.path.insert(0, str(SCRIPTS))
    import runtime_module_self_check as rmsc

    _what, holder, attr, broken = rmsc.DEFECTS[category]
    original = holder.__dict__.get(attr) if attr in holder.__dict__ else getattr(holder, attr)
    setattr(holder, attr, broken)
    try:
        with pytest.raises(AssertionError):
            rmsc.CHECKS[category]()
    finally:
        setattr(holder, attr, original)
    # And the real module still passes afterwards (the stub did not leak).
    rmsc.CHECKS[category]()
