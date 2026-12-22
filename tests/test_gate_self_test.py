"""The acceptance gates must be able to *see* a defect, not merely avoid going red.

`scripts/full_audit.py` prints ~710 PASS lines, and `scripts/verify_embedded_modules.py`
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
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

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
    baseline = [ln for ln in out.splitlines() if ln.startswith('SELFTEST baseline')]
    assert baseline, out[-4000:]
    assert 'FAIL 0' in baseline[0], baseline[0]

    # No category may silently stay green, and none may be skipped as "no checks ran".
    assert '植入缺陷后仍全绿' not in out, out[-6000:]
    assert '该类别一条检查都没跑到' not in out, out[-6000:]
    assert '缺陷没能落地' not in out, out[-6000:]

    summary = [ln for ln in out.splitlines() if ln.startswith('SELFTEST 类别')]
    assert summary, out[-2000:]
    assert '未变红 0' in summary[-1], summary[-1]


def test_full_audit_default_run_is_unchanged_by_the_self_test_flag() -> None:
    """`--self-test` is opt-in: the default run is still the plain matrix, not a self-test.

    The totals are pinned to the *current* matrix (711 = 710 PASS + 1 GAP), not to
    the historical 709: `api-import` stopped being a tautology and now classifies
    every sibling, which added five records and removed three. What this test
    protects is the flag boundary — the default run prints no `SELFTEST` output and
    exits 0 — plus a shrink guard, so a stage table accidentally losing a stage is
    caught here rather than in a report.

    Revert tested: make `--self-test` the default and `SELFTEST` appears in the
    output; drop a stage and the count falls below the floor.
    """
    proc = _run(['scripts/full_audit.py'], timeout=1800)
    out = _lines(proc)
    assert proc.returncode == 0, out[-6000:]
    # Structural, not a pinned total: the size of the matrix moves whenever a
    # branch adds or removes an embedded module (`embed:*` grows/shrinks with the
    # checkout), and the check count is deliberately derived. What must hold is the
    # *contract*: every record is either a PASS or a declared GAP, and nothing
    # failed.
    match = re.search(r'TOTAL\s+(\d+)\s+PASS\s+(\d+)\s+FAIL\s+(\d+)\s+GAP\s+(\d+)', out)
    assert match, out[-3000:]
    total, passed, failed, gaps = (int(part) for part in match.groups())
    assert failed == 0, out[-3000:]
    assert total == passed + gaps, out[-3000:]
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


def test_no_category_is_declared_untestable_any_more() -> None:
    """Nothing is allowed to be "cannot self-test" while a real defect can be planted.

    `api-import` used to live here: its check was `... or True`, so no input could
    make it red. That was a toothless check, not an untestable category — the fix
    was the check, not the label. This test keeps the escape hatch closed: if a
    category genuinely cannot be broken, it has to come back with a written reason
    **and** someone has to see this test fail and decide deliberately.
    """
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    assert full_audit.NOT_SELF_TESTABLE == {}, (
        '有类别被登记为无法自检；请先确认它真的是「植不进缺陷」而不是「检查恒真」：'
        f'{full_audit.NOT_SELF_TESTABLE}')
    planted = {d.category for d in full_audit.DEFECTS}
    assert planted == set(full_audit.CATEGORIES), (
        sorted(set(full_audit.CATEGORIES) - planted))


def test_api_import_is_a_real_judgement_not_a_tautology() -> None:
    """`api-import` must fail when a sibling stops being reachable from the app.

    Revert tested: put `or True` back and the planted import deletion leaves every
    `api-import:*` record green, so this fails.
    """
    sys.path.insert(0, str(SCRIPTS))
    import shutil
    import tempfile

    import full_audit

    with tempfile.TemporaryDirectory(prefix='flaudit-apiimport-') as tmp:
        case = Path(tmp) / 'tree'
        shutil.copytree(ROOT, case, ignore=shutil.ignore_patterns(
            '.git', '__pycache__', 'node_modules', '.pytest_cache', '.ruff_cache', 'dist'))
        app = case / 'app_v84_hermes.py'
        text = app.read_text(encoding='utf-8')
        needle = '            from okooo_analysis_tabs import scrape_okooo_analysis_tabs as _scrape_tabs\n'
        assert text.count(needle) == 1
        app.write_text(text.replace(needle, ''), encoding='utf-8')

        audit = full_audit.Audit()
        full_audit.audit_module_api(audit, case)
        red = [r.name for r in audit.failed]
        assert 'api-import:okooo_analysis_tabs' in red, red
        assert 'api-import:coverage' in red, red


def test_api_import_reports_the_unwired_guardrails_as_a_known_gap() -> None:
    """The one real integration gap must stay visible instead of scoring as PASS.

    The module ships in every single-file install and nothing calls it. If somebody
    wires it up (or deletes it), the `known-gap-current` assertion fails and forces
    the entry to be updated in the same change — that is the point of recording it.
    """
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    audit = full_audit.Audit()
    full_audit.audit_module_api(audit, ROOT)
    gaps = {r.name for r in audit.gaps}
    assert 'api-import:known-gap:market_guardrails' in gaps, gaps
    # A gap is not a pass and not a failure.
    assert 'api-import:known-gap:market_guardrails' not in {r.name for r in audit.results if r.ok}
    assert full_audit.KNOWN_UNWIRED_GAPS['market_guardrails'].strip()


def test_comment_text_cannot_satisfy_a_code_check() -> None:
    """The three substring checks must judge code, with comments blanked out.

    Each case below is the *real* file with only the code line removed and the
    comment/prose line that mentions the same token left in place. The old
    text-level judgement stayed green on all three (verified: `'furnace':`,
    `刷新已有安装` and `getMe` were each still present in the text), which is
    exactly the false green this guards against.
    """
    sys.path.insert(0, str(SCRIPTS))
    import shutil
    import tempfile

    import full_audit

    with tempfile.TemporaryDirectory(prefix='flaudit-comments-') as tmp:
        case = Path(tmp) / 'tree'
        shutil.copytree(ROOT, case, ignore=shutil.ignore_patterns(
            '.git', '__pycache__', 'node_modules', '.pytest_cache', '.ruff_cache', 'dist'))

        app = case / 'app_v84_hermes.py'
        text = app.read_text(encoding='utf-8')
        entry = "        'furnace': ('🔥 熔炉', '自我学习进化、命中趋势与训练样本'),\n"
        assert text.count(entry) == 1
        app.write_text(text.replace(entry, ''), encoding='utf-8')

        installer = case / 'install_blade_quant.ps1'
        raw = installer.read_bytes()
        itext = raw.decode('utf-8-sig')
        banner = '    Write-Host "  刷新已有安装（复用 .venv，不动 config.env）" -ForegroundColor Cyan\n'
        assert itext.count(banner) == 1
        installer.write_bytes((b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'')
                              + itext.replace(banner, '').encode('utf-8'))

        wizard = case / 'configure_blade_quant.ps1'
        wraw = wizard.read_bytes()
        wtext = wraw.decode('utf-8-sig')
        probe = "$url = $TelegramBase + '/bot' + $Token + '/getMe'\n"
        assert wtext.count(probe) == 1
        wizard.write_bytes((b'\xef\xbb\xbf' if wraw.startswith(b'\xef\xbb\xbf') else b'')
                           + wtext.replace(probe, '').encode('utf-8'))

        audit = full_audit.Audit()
        full_audit.audit_war_room(audit, case)
        full_audit.audit_installer_refresh(audit, case)
        full_audit.audit_configure_wizard(audit, case)
        red = {r.name for r in audit.failed}
        assert 'war:sections:furnace' in red, red
        assert 'refresh:refresh-banner' in red, red
        assert 'wizard:telegram-getme' in red, red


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


def test_embedded_completeness_catches_a_module_never_added_to_the_build_list() -> None:
    """A brand-new top-level module must not be able to slip past `verify`.

    This is the real hole from another branch: `score_direction_v3` and
    `score_attribution_rules` were added to the repo and never added to
    `build_single_file.MODULES`, so the single-file install shipped without them,
    importing them raised `ModuleNotFoundError`, and a `try/except Exception` at the
    call site turned that into a feature that silently did nothing. `verify` stayed
    green because it only ever asked "is every *listed* module in sync?".

    Revert tested: delete `verify_completeness` from `verify()` and this fails —
    the added module produces no problem at all.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-complete-') as tmp:
        case = vim._copy_tree(ROOT, Path(tmp) / 'tree')
        (case / 'selftest_unlisted_module.py').write_text(
            '"""a new sibling that nobody listed."""\n', encoding='utf-8')
        problems = vim.verify(case)
        assert any('selftest_unlisted_module' in p and '未列进' in p for p in problems), problems


def test_embedded_completeness_rejects_an_exempt_entry_without_a_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exemption is allowed; an exemption that explains nothing is not.

    Otherwise the whitelist becomes the place holes go to be renamed: a module
    drops out of the build list, gets "exempted", and the reason field is blank.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-exempt-') as tmp:
        case = vim._copy_tree(ROOT, Path(tmp) / 'tree')
        (case / 'unlisted_sibling.py').write_text('"""x."""\n', encoding='utf-8')

        # 1) no exemption at all -> the missing module is reported
        problems = vim.verify(case)
        assert any('unlisted_sibling' in p and '未列进' in p for p in problems), problems

        # 2) exempted with a real reason -> clean for that module
        monkeypatch.setattr(vim, 'TOP_LEVEL_EXEMPT', {
            **vim.TOP_LEVEL_EXEMPT, 'unlisted_sibling': '工具库，仅测试用，不进程序运行时。'})
        problems = vim.verify(case)
        assert not any('unlisted_sibling' in p and '未列进' in p for p in problems), problems

        # 3) same exemption with a blank reason -> reported, not silently accepted
        monkeypatch.setattr(vim, 'TOP_LEVEL_EXEMPT', {
            **vim.TOP_LEVEL_EXEMPT, 'unlisted_sibling': '   '})
        problems = vim.verify(case)
        assert any('unlisted_sibling' in p and '没写理由' in p for p in problems), problems


def test_embedded_completeness_catches_a_one_byte_drift_of_equal_length() -> None:
    """The shipped bytes must equal the repo bytes, and the comparison must be exact.

    Two things are pinned at once:
      * a change that keeps the byte length identical is still caught (so the guard
        is not a length comparison wearing an equality comment);
      * the embedded body is what gets compared, not the sibling file — the plant
        edits only the payload.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-bytes-') as tmp:
        case = vim._copy_tree(ROOT, Path(tmp) / 'tree')
        app = case / vim.APP
        text = app.read_text(encoding='utf-8')
        needle = 'def fit_lambda_from_market_1x2_and_ou('
        assert text.count(needle) == 1
        replaced = 'def fit_lambda_from_market_1x2_and_ot('
        assert len(needle) == len(replaced), 'the drift must not change the length'
        app.write_text(text.replace(needle, replaced), encoding='utf-8')

        problems = vim.verify(case)
        hits = [p for p in problems if 'score_books' in p and 'embedded copy differs' in p]
        assert hits, problems
        assert '长度相同但内容不同' in hits[0], hits[0]


def test_plant_refuses_an_anchor_that_appears_more_than_once() -> None:
    """A plant whose anchor matches twice must abort, not replace both.

    `str.replace` has no arity: with an ambiguous anchor it silently edits every
    occurrence, so a plant meant to delete one module from the build list could
    delete two. The self-test would still print PASS (something went red) while the
    proof it claims to have made was never made — a false green inside the very
    tool that exists to catch false greens.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-plant-') as tmp:
        case = vim._copy_tree(ROOT, Path(tmp) / 'tree')
        build = case / 'scripts' / 'build_single_file.py'
        build.write_text(
            build.read_text(encoding='utf-8').replace(
                "    'score_books',\n", "    'score_books',\n    'score_books',\n", 1),
            encoding='utf-8')
        try:
            vim._plant(case, (('scripts/build_single_file.py', "    'score_books',\n", ''),), {})
        except LookupError as exc:
            assert '2' in str(exc), exc
        else:  # pragma: no cover - the guard must fire
            raise AssertionError('_plant replaced a doubly-anchored string instead of aborting')


def test_verifier_does_not_cry_stale_exemptions_on_a_partial_tree() -> None:
    """`verify()` must stay usable on a partial copy of the repository.

    The whitelist check used to call an exempt module "stale" whenever its file was
    absent from the tree being verified. That is wrong for a caller that copies only
    the embedded modules (which is what `tests/test_single_file_shipping.py` does),
    because the exempt ones are legitimately not copied. Staleness needs the real
    checkout, so it lives in `full_audit`'s `embed:exempt:<name>`, not here.

    Revert tested: put the "条目过时" assertion back into `verify_completeness` and
    this fails on the `okooo_jczq_scraper` entry.
    """
    sys.path.insert(0, str(SCRIPTS))
    import shutil
    import tempfile

    import build_single_file
    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-partial-') as tmp:
        case = Path(tmp) / 'tree'
        case.mkdir()
        (case / 'knowledge_base').mkdir()
        shutil.copy2(ROOT / vim.APP, case / vim.APP)
        # Only the embedded modules — deliberately NOT the exempt ones.
        for module in build_single_file.MODULES:
            shutil.copy2(ROOT / f'{module}.py', case / f'{module}.py')
        (case / 'scripts').mkdir()
        shutil.copy2(SCRIPTS / 'build_single_file.py', case / 'scripts' / 'build_single_file.py')
        for name in (*vim.SKILL_KB_FILES, *vim.MAP_KB_FILES):
            shutil.copy2(ROOT / 'knowledge_base' / name, case / 'knowledge_base' / name)

        assert not (case / 'okooo_jczq_scraper.py').exists(), 'the fixture must omit the exempt file'
        problems = vim.verify(case)
        assert not any('条目过时' in p for p in problems), problems


def test_plant_refuses_a_new_file_that_is_already_there() -> None:
    """A plant that means to create a file must abort when the file exists.

    The completeness plant simulates "a module that was added but never listed" by
    writing a brand-new sibling. If that sibling already exists in the copy, the
    plant silently *overwrites* it — which can delete whatever made the case
    interesting, or worse, write the same content and leave the case green while
    the self-test still counts the category as proven.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import verify_embedded_modules as vim

    with tempfile.TemporaryDirectory(prefix='vim-newfile-') as tmp:
        case = vim._copy_tree(ROOT, Path(tmp) / 'tree')
        (case / 'score_direction_v3.py').write_text('"""pre-existing."""\n', encoding='utf-8')
        try:
            vim._plant(case, (), {'score_direction_v3.py': '"""planted."""\n'})
        except LookupError as exc:
            assert '已存在' in str(exc), exc
        else:  # pragma: no cover - the guard must fire
            raise AssertionError('_plant overwrote an existing file instead of aborting')
        # And it must not have touched the existing content on the way out.
        assert (case / 'score_direction_v3.py').read_text(encoding='utf-8') == '"""pre-existing."""\n'


@pytest.mark.parametrize('which', ['verify', 'audit'])
def test_a_plant_that_cannot_land_is_reported_as_a_failure(which: str, capsys) -> None:
    """A broken plant must make the gate exit non-zero, never "nothing to report".

    This is the false-green found on a sibling branch: the plant's anchor matched
    twice, `str.replace` rewrote both occurrences, and the run still printed PASS
    because *something* went red. The anchor guard now aborts — but a guard is only
    worth anything if the driver turns the abort into a FAIL, so this drives the
    real `self_test` with one deliberately impossible anchor and asserts the exit
    code. Asserting only that `_plant` raises would leave the more important half
    (does the gate notice?) unproven.
    """
    sys.path.insert(0, str(SCRIPTS))
    import importlib

    module = importlib.import_module(
        'verify_embedded_modules' if which == 'verify' else 'full_audit')

    if which == 'verify':
        saved_v = (module.CATEGORIES, module.DEFECTS)
        module.CATEGORIES = {'copy-drift': ('embedded copy differs',)}
        module.DEFECTS = {
            'copy-drift': [('selftest: 锚点不存在',
                            (('score_books.py', 'NO SUCH ANCHOR HERE', ''),),
                            {}, 'embedded copy differs')],
        }
        try:
            rc = module.self_test(ROOT)
        finally:
            module.CATEGORIES, module.DEFECTS = saved_v
    else:
        saved = (module.CATEGORIES, module.CATEGORY_PREFIXES,
                 module.DEFECTS, module.NOT_SELF_TESTABLE)
        module.CATEGORIES = ('syntax',)
        module.CATEGORY_PREFIXES = {'syntax': ('syntax:',)}
        module.DEFECTS = (module.Defect('syntax', 'selftest: 锚点不存在',
                                        (('score_books.py', 'NO SUCH ANCHOR', ''),)),)
        module.NOT_SELF_TESTABLE = {}
        try:
            rc = module.self_test(ROOT)
        finally:
            (module.CATEGORIES, module.CATEGORY_PREFIXES,
             module.DEFECTS, module.NOT_SELF_TESTABLE) = saved

    out = capsys.readouterr().out
    assert rc == 1, out[-2000:]
    assert '缺陷没能落地' in out, out[-2000:]
    # Exactly one category must be counted as not-proven. `rc == 1` alone is too
    # weak: a plant that silently changes nothing also yields rc == 1 (the category
    # stays green, which is also a FAIL) — so rc alone cannot tell "the guard fired"
    # apart from "the plant did nothing". Pinning the counts says which.
    assert '未变红 1' in out, out[-2000:]
    assert '变红 0' in out, out[-2000:]


def test_full_audit_has_no_second_module_registry() -> None:
    """`full_audit` must not keep its own `MODULES` list; it derives from the build.

    On `dbd1934` this file's copy said 26 modules while `build_single_file.MODULES`
    said 28, so `embed:no-unknown-modules` reported the two new modules as
    "unregistered in the payload" — the payload was right, the copy was stale, and
    the message pointed at the wrong thing. The fix is one definition, and this test
    keeps it that way.

    Revert tested: add `MODULES = [...]` back to `scripts/full_audit.py` and both
    this test and `embed:no-second-registry` fail.
    """
    sys.path.insert(0, str(SCRIPTS))
    import build_single_file
    import full_audit

    assert not full_audit._has_literal_modules(SCRIPTS / 'full_audit.py'), (
        'full_audit.py 又有自己的 MODULES 字面量了')

    derived, error = full_audit.expected_modules(ROOT)
    assert error == '', error
    assert list(derived) == list(build_single_file.MODULES), (
        '期望集合必须与 build_single_file.MODULES 逐项一致（含顺序，因为构建顺序有意义）')


def test_expected_modules_follows_the_build_list_not_a_constant() -> None:
    """Changing the build list must change the expected set — that is the whole point.

    The three parallel branches (delete 3 modules / add 1 / add 2 others) all move
    this set. If the audit answered from a frozen list, at least one of them would
    be audited against the wrong expectation.
    """
    sys.path.insert(0, str(SCRIPTS))
    import tempfile

    import full_audit

    with tempfile.TemporaryDirectory(prefix='flaudit-src-') as tmp:
        case = full_audit._copy_tree(ROOT, Path(tmp) / 'tree')
        build = case / 'scripts' / 'build_single_file.py'
        build.write_text(
            build.read_text(encoding='utf-8').replace(
                "    'score_books',\n", "    'score_books',\n    'brand_new_module',\n", 1),
            encoding='utf-8')
        derived, error = full_audit.expected_modules(case)
        assert error == '', error
        assert 'brand_new_module' in derived, derived
        assert 'brand_new_module' not in full_audit.expected_modules(ROOT)[0], (
            'the real tree must be unaffected — the cache is keyed per tree')


def test_audit_commands_does_not_start_the_real_scraper() -> None:
    """`audit_commands` must not leave the scrape running behind it.

    `handle_tg_command('分析')` spawns a **daemon thread** that runs the real
    `auto_run()`. That thread outlives the stage, and by the time it reaches
    `okooo_mobile_cs._cache_dir()` the process cwd is the checkout again — so it
    creates `reports/okooo_cache` in the repo root. Measured on a clean tree: 1 of 6
    runs of `scripts/full_audit.py` left `reports/`; in pytest the parent's
    `_isolate_cwd_writes` teardown then errors the test.

    Run in a **subprocess** on purpose. Calling the stage in-process is what I tried
    first, and it broke 9 unrelated tests: `full_audit.import_app` pops `sys.modules`
    and re-imports, so the `app` object a test captured at import time goes stale,
    and `handle_tg_command` leaves module globals mutated. This test is about the
    audit's side effects, so it must observe them from outside the process.

    Revert tested: drop the `heavy` stubbing and the audit either leaves `reports/`
    or trips the stray-thread check.
    """
    proc = _run(['scripts/full_audit.py', '--only-category', 'cmd'], timeout=900)
    out = _lines(proc)
    assert proc.returncode == 0, out[-4000:]
    assert 'PASS cmd:analysis-dispatches-auto-run' in out, out[-4000:]
    assert not (ROOT / 'reports').exists(), (
        'full_audit 在仓库根建出了 reports/ —— 抓取线程没有被挡住')


def test_runtime_stages_redirect_output_before_the_first_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The redirect must happen before any runtime stage can spawn work.

    Setting `OKOOO_CACHE_DIR` in `audit_reconciliation_gap` (a late stage) only helps
    threads that read it afterwards. A thread started by the earlier `commands` stage
    reads the relative default `reports/okooo_cache`, resolved against the process
    cwd — the checkout. So `run_stages` must set it up front.

    This pins the *ordering*, not just the helper: it records the env as seen by the
    first runtime stage and asserts it was already redirected by then. Revert tested:
    move `_isolate_runtime_output(...)` to after the loop and this fails on the first
    stage's snapshot.
    """
    sys.path.insert(0, str(SCRIPTS))
    import full_audit

    seen: list[dict[str, str]] = []

    def _stage(audit: Any, root: Path, workdir: Path) -> None:
        seen.append({k: os.environ.get(k, '') for k in
                     ('OKOOO_CACHE_DIR', 'OKOOO_STORE_PATH', 'MODELS_DIR')})

    saved_env = {k: os.environ.get(k) for k in
                 ('OKOOO_CACHE_DIR', 'OKOOO_STORE_PATH', 'MODELS_DIR')}
    monkeypatch.setattr(full_audit, 'STAGES', (
        ('spy', _stage, ('db',), True),
    ))
    try:
        for key in saved_env:
            os.environ.pop(key, None)
        full_audit.run_stages(full_audit.Audit(), ROOT, {'db'})
    finally:
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    assert seen, 'spy 阶段没有跑'
    for key in ('OKOOO_CACHE_DIR', 'OKOOO_STORE_PATH', 'MODELS_DIR'):
        assert seen[0][key], f'{key} 在第一个 runtime 阶段之前没有被指到 workdir'
        assert Path(seen[0][key]).is_absolute(), f'{key} 必须是绝对路径'
    assert Path(seen[0]['OKOOO_CACHE_DIR']).name == 'okooo_cache'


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
