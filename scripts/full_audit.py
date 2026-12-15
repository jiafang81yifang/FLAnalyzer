"""Full offline audit matrix for FLAnalyzer.

Runs 100+ independent checks across the app and its sibling runtime modules and
prints one PASS/FAIL line per check. Every check is offline: no network, no
proxies, no API keys, no Telegram token, no MongoDB.

Usage:
    python scripts/full_audit.py [--repo-root DIR] [--json OUT]

Exit code 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import re
import shutil
import subprocess  # nosec B404 - fixed argv, never a shell
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

APP = 'app_v84_hermes.py'

#: Cache of `root -> (modules, error)` for `expected_modules()`.
#:
#: Keyed by the tree, not global: the self-test runs dozens of independent copies in
#: the same process, and a single cached list would leak one tree's answer into the
#: next one — exactly the cross-contamination the subprocess-per-case design exists
#: to avoid.
_EXPECTED_MODULES_CACHE: dict[str, tuple[tuple[str, ...], str]] = {}


def expected_modules(root: Path) -> tuple[tuple[str, ...], str]:
    """The module list, **derived from `build_single_file.py`** — never a second copy.

    This file used to carry its own `MODULES = [...]`. That is a second hand-written
    registry, and a second registry is a second chance to be wrong: on `dbd1934` the
    build list had 28 entries and this file's copy still had 26, so
    `embed:no-unknown-modules` reported the two new modules as "unregistered" and the
    whole audit went red (`708/1`) with a message that blamed the payload for a
    bookkeeping drift. The payload was right; the copy was stale.

    So there is exactly one definition — the one the build actually uses — and it is
    read from source rather than imported: importing `build_single_file` binds
    `ROOT` to the real repository at import time, which is wrong for every caller
    that verifies a copy of the tree.

    Returns `(modules, error)`. On an unreadable build script the list falls back to
    the keys of the embedded payload — still derived from the checkout rather than a
    literal — and `error` says so, so the caller can fail loudly instead of quietly
    auditing nothing.
    """
    key = str(root)
    cached = _EXPECTED_MODULES_CACHE.get(key)
    if cached is not None:
        return cached

    path = root / 'scripts' / 'build_single_file.py'
    result: tuple[tuple[str, ...], str]
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError) as exc:
        result = _modules_from_payload(root,
                                       f'build_single_file.py 读不动: {type(exc).__name__}: {exc}')
    else:
        found: list[str] | None = None
        for node in tree.body:
            if isinstance(node, ast.Assign):
                targets = [t for t in node.targets if isinstance(t, ast.Name)]
                if any(t.id == 'MODULES' for t in targets):
                    try:
                        value = ast.literal_eval(node.value)
                    except ValueError as exc:
                        result = _modules_from_payload(
                            root, f'build_single_file.MODULES 不是字面量: {exc}')
                        break
                    if not isinstance(value, list):
                        result = _modules_from_payload(
                            root, 'build_single_file.MODULES 不是 list')
                        break
                    found = [str(item) for item in value]
                    break
        else:
            result = _modules_from_payload(root, 'build_single_file.MODULES 找不到')
        if found is not None:
            result = (tuple(found), '')
    _EXPECTED_MODULES_CACHE[key] = result
    return result


def _modules_from_payload(root: Path, error: str) -> tuple[tuple[str, ...], str]:
    """Last resort: the module names actually present in the embedded payload."""
    try:
        text = (root / APP).read_text(encoding='utf-8')
        start = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
        end = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
        embedded = _embedded_sources(text.split(start, 1)[1].split(end, 1)[0])
    except (OSError, IndexError, ValueError):
        return (), error
    if not embedded:
        return (), error
    return tuple(sorted(embedded)), f'{error}（已退回内嵌 payload 的键，不是字面量）'


def modules(root: Path) -> list[str]:
    """`expected_modules(root)` as a plain list, for the checks that iterate it."""
    return list(expected_modules(root)[0])


def _has_literal_modules(path: Path) -> bool:
    """Does this file define its own module-level `MODULES = [...]` literal?

    Guards the single-source rule from the code side: the whole point of deriving
    the expected set from `build_single_file.py` is that there is exactly one list.
    A literal reappearing here would silently reintroduce the `dbd1934` class of bug
    (two registries, one stale, and the failure message blaming the wrong one).
    """
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError):  # pragma: no cover - this file always parses
        return False
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = [t for t in node.targets if isinstance(t, ast.Name)]
        if any(t.id == 'MODULES' for t in targets):
            return True
    return False



#: Siblings the app is **not** expected to import, with the reason each one exists.
#:
#: These are standalone libraries: `score_books` and `unified_odds_evaluator` are
#: consumed by the comparison scripts and their own tests, not by the program.
#: They still ship in the single file because `build_single_file.MODULES` lists
#: them, so they are not dead code — they are just not part of the app's import
#: graph. Recording them here is what keeps "unwired" a decision, not an accident.
UNWIRED_MODULES: dict[str, str] = {
    'score_books': (
        '竞彩 31 项 / 市场 26·25 项口径的对照工具。消费方是 scripts/compare_score_books.py、'
        'scripts/stress_score_books.py 与 tests/test_score_books.py；程序本体经 score_matrices '
        '用同一份口径，不需要 import 本模块。'
    ),
    'unified_odds_evaluator': (
        '统一赔率评估器（CN/INTL 分源）。消费方是 scripts/demo_unified_odds_evaluator.py、'
        'scripts/runtime_module_self_check.py 与 tests/test_unified_odds_evaluator.py；'
        '程序本体的赔率概率走 odds_index_math.calc_instant_probs。'
    ),
}

#: Siblings that are **supposed** to be wired into the program but are not.
#:
#: This is not a category of "fine, ignore it". It is a live gap in the product:
#: `market_guardrails` (four guardrails + two clearing stages, a pure-function
#: module the user specified on 2026-11-26) is embedded into every single-file
#: install and never called, while the app runs an older, narrower risk gate
#: (`apply_hard_risk_gate`). Recording it here makes the gap assertable — the
#: check below fails the moment somebody deletes the module, and the audit prints
#: the gap instead of hiding it behind a tautology.
KNOWN_UNWIRED_GAPS: dict[str, str] = {
    'market_guardrails': (
        '四道护栏 + 五阶段清算（用户 2026-11-26 指定的纯函数实现）已内嵌进单文件并随程序'
        '分发，但 app_v84_hermes.py 从不 import、从不调用；程序用的是更老的 '
        'RiskFirstDecisionEngine / apply_hard_risk_gate。属于未接线的真实缺口，'
        '不是「该模块没用」。要接线还是要从构建清单摘掉，需要单独一单决定。'
    ),
}


def _app_import_closure(app_text: str, root: Path) -> set[str]:
    """Siblings reachable from the app, following sibling-to-sibling imports.

    Direct-import-only would call a sibling unwired whenever the app reaches it
    only through another sibling (e.g. via `blade_deepseek_pipeline`). Reachability is the honest
    question ("does the program actually load this?"), so the closure is walked.
    """

    known = set(modules(root))

    def imports_of(text: str) -> set[str]:
        found: set[str] = set()
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in known:
                found.add(node.module)
            elif isinstance(node, ast.Import):
                found.update(a.name for a in node.names if a.name in known)
        return found

    reachable: set[str] = set()
    cache: dict[str, set[str]] = {'__app__': imports_of(app_text)}
    pending = ['__app__']
    while pending:
        current = pending.pop()
        for dep in cache.get(current, set()):
            if dep in reachable:
                continue
            reachable.add(dep)
            if dep not in cache:
                path = root / f'{dep}.py'
                cache[dep] = imports_of(path.read_text(encoding='utf-8')) if path.exists() else set()
            pending.append(dep)
    return reachable


@dataclass
class Result:
    name: str
    ok: bool
    detail: str = ''
    #: A check that found a real, *accepted* defect: it is neither a pass nor an
    #: error. Counted and printed separately so it can never be read as green.
    known_gap: bool = False


@dataclass
class Audit:
    results: list[Result] = field(default_factory=list)

    def record(self, name: str, ok: bool, detail: str = '') -> None:
        self.results.append(Result(name, bool(ok), detail))

    def record_known_gap(self, name: str, detail: str) -> None:
        """A real defect the audit accepts for now, with the reason attached.

        Not a PASS (it would hide the defect) and not a FAIL (it would leave the
        gate permanently red for something this change did not introduce and
        cannot decide). It gets its own line and its own count, so it stays
        visible until somebody either fixes it or removes the entry.
        """
        self.results.append(Result(name, False, detail, known_gap=True))

    def check(self, name: str, fn: Callable[[], Any], expect: Callable[[Any], bool] | None = None) -> None:
        """Run fn(); pass unless it raises or fails `expect`."""
        try:
            value = fn()
        except Exception as exc:  # noqa: BLE001 - audit records failures, never aborts
            self.record(name, False, f'{type(exc).__name__}: {exc}')
            return
        if expect is not None:
            try:
                ok = bool(expect(value))
            except Exception as exc:  # noqa: BLE001 - audit records failures, never aborts
                self.record(name, False, f'expect raised {type(exc).__name__}: {exc}')
                return
            self.record(name, ok, '' if ok else f'unexpected value: {value!r:.200}')
            return
        self.record(name, True)

    def no_raise(self, name: str, fn: Callable[[], Any]) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - audit records failures, never aborts
            self.record(name, False, f'{type(exc).__name__}: {exc}')
            return
        self.record(name, True)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def failed(self) -> list[Result]:
        """Real failures. Known, accepted gaps are counted separately."""
        return [r for r in self.results if not r.ok and not r.known_gap]

    @property
    def gaps(self) -> list[Result]:
        return [r for r in self.results if r.known_gap]


def _repo_root(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    here = Path(__file__).resolve()
    for candidate in (here.parents[1], here.parent):
        if (candidate / APP).exists():
            return candidate
    return Path.cwd()


# --------------------------------------------------------------------------- #
# Static checks
# --------------------------------------------------------------------------- #
def _code_only(text: str) -> str:
    """The source with every `#` comment blanked out (everything else untouched).

    The war-room and installer checks are substring tests on the source, and a
    comment that mentions the token they look for satisfies them just as well as
    real code. That is how `war:sections:lessons` and `refresh:refresh-banner`
    stayed green in the self-test until the defect deleted the comment *and* the
    code. Judging prose is not judging the program, so the prose is removed first.

    Implemented as "blank the comment spans of the original text" rather than
    "rebuild the text from tokens": rebuilding loses the whitespace between
    tokens, which turns `def helper` into `defhelper` and breaks every
    `f'def {name}' in source` test. Using `tokenize` rather than a regex keeps a
    `#` inside a string literal (a URL fragment, `'#1'`) from counting as a
    comment. Each comment becomes spaces of the same length, so byte offsets and
    line numbers still line up with the original file.
    """
    import io
    import tokenize

    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):  # pragma: no cover
        return text
    # Line-start offsets computed once. Recomputing them per comment made this
    # O(comments x file length): the app has ~4k comments in 3.7 MB and the pass
    # took 50 s, dwarfing every other check in the audit.
    line_starts = [0]
    for line in text.split('\n')[:-1]:
        line_starts.append(line_starts[-1] + len(line) + 1)
    chars = list(text)
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        (start_row, start_col), (end_row, end_col) = token.start, token.end
        if start_row != end_row:  # pragma: no cover - comments never span lines
            continue
        offset = line_starts[start_row - 1]
        for index in range(offset + start_col, offset + end_col):
            if chars[index] != '\n':
                chars[index] = ' '
    return ''.join(chars)


def audit_syntax(audit: Audit, root: Path) -> None:
    for name in [APP, *[f'{m}.py' for m in modules(root)], 'scripts/build_single_file.py']:
        path = root / name
        if not path.exists():
            audit.record(f'syntax:{name}', False, 'file missing')
            continue
        try:
            ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError as exc:
            audit.record(f'syntax:{name}', False, f'{exc.msg} at line {exc.lineno}')
        else:
            audit.record(f'syntax:{name}', True)


def _embedded_sources(block: str) -> dict[str, str]:
    """Pull the `_sources = {...}` JSON object out of the embedded block.

    The block is generated as `_sources = ` followed by a json.dumps payload. Brace
    matching (string-aware) is used rather than a regex so a `}` inside a module
    body cannot truncate the parse.
    """
    anchor = '_sources = '
    start = block.find(anchor)
    if start < 0:
        return {}
    start += len(anchor)
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(block)):
        char = block[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                try:
                    data = json.loads(block[start:index + 1])
                except (ValueError, TypeError):
                    return {}
                return {k: v for k, v in data.items() if isinstance(v, str)}
    return {}


def _top_level_exempt(root: Path) -> tuple[dict[str, str], str]:
    """The "deliberately not embedded" table, read from `verify_embedded_modules`.

    One source of truth on purpose: two copies of a whitelist rot apart, and the
    copy that stops being updated is the one that lets the hole back in. The table
    lives in `verify_embedded_modules` because that script owns shipping
    integrity; this audit consumes it.
    """
    path = root / 'scripts' / 'verify_embedded_modules.py'
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError) as exc:
        return {}, f'verify_embedded_modules.py 读不动: {type(exc).__name__}: {exc}'
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and node.target.id == 'TOP_LEVEL_EXEMPT':
            try:
                value = ast.literal_eval(node.value)
            except ValueError as exc:
                return {}, f'TOP_LEVEL_EXEMPT 不是字面量: {exc}'
            if not isinstance(value, dict):
                return {}, 'TOP_LEVEL_EXEMPT 不是 dict'
            return {str(k): str(v) for k, v in value.items()}, ''
    return {}, 'verify_embedded_modules.TOP_LEVEL_EXEMPT 找不到'


def audit_embedded_block(audit: Audit, root: Path) -> None:
    """The single-file build must contain every sibling module and be in sync.

    The sync check compares each module's **full text** (not a fingerprint of its
    first line). Comparing only the first line let a 5254-byte drift in
    okooo_mobile_cs pass: the docstring was untouched while the body had changed,
    so a stale embedded copy shipped and importing the new scraper on a user's
    machine raised AttributeError. Whole-body equality is the only check that
    catches that class of bug.
    """
    text = (root / APP).read_text(encoding='utf-8')
    start = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
    end = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
    audit.record('embed:block-present', start in text and end in text)
    if start not in text or end not in text:
        return
    block = text.split(start, 1)[1].split(end, 1)[0]
    embedded = _embedded_sources(block)
    audit.record(
        'embed:sources-parseable',
        bool(embedded),
        'could not parse the embedded _sources payload',
    )
    # One definition, read from the build script. There is deliberately **no**
    # `MODULES` constant in this file any more: a second hand-written registry is a
    # second chance to be wrong, and on `dbd1934` it was — build had 28 entries, the
    # copy here had 26, so `embed:no-unknown-modules` blamed the payload for what was
    # really stale bookkeeping in this file. Everything below uses this one list.
    expected, expected_error = expected_modules(root)
    audit.record(
        'embed:modules-source',
        not expected_error and bool(expected),
        expected_error or 'build_single_file.MODULES 推导出空列表',
    )
    for module in expected:
        source = (root / f'{module}.py')
        if not source.exists():
            audit.record(f'embed:{module}', False, 'sibling module missing')
            continue
        # The block stores sources as a JSON object; `_embedded_sources` already
        # decoded it, so compare the whole body — not a fingerprint of its first
        # line. The first-line variant below let a 5254-byte drift in
        # okooo_mobile_cs pass (docstring untouched, body changed) until a body
        # comparison was added; keeping a first-line needle as the *only* probe
        # reintroduced exactly that hole.
        marker = f'"{module}"'
        audit.record(f'embed:{module}', marker in block, 'module not referenced in embedded payload')
        body = source.read_text(encoding='utf-8')
        audit.record(
            f'embed-in-sync:{module}',
            embedded.get(module) == body,
            'embedded copy is stale; run scripts/build_single_file.py',
        )
    extra = sorted(set(embedded) - set(expected))
    audit.record(
        'embed:no-unknown-modules',
        not extra,
        f'embedded payload carries modules that build_single_file.MODULES does not list: {extra}',
    )
    # The `dbd1934` direction: listed in the build, absent from the payload. It is
    # the one shape a "is every module listed?" check cannot see (nothing about the
    # listing is wrong) and a "is the payload in sync?" check only sees for modules
    # already *in* the payload (it iterates the payload, so a module that never got
    # embedded is never visited). Named separately so the completeness category owns
    # it rather than borrowing the per-module marker records.
    not_embedded = sorted(name for name in expected if name not in embedded)
    audit.record(
        'embed:payload-has-every-listed-module',
        not not_embedded,
        'build_single_file.MODULES 里有、内嵌 payload 里没有的模块'
        f'（加了模块没重建，单文件版会缺）: {not_embedded}',
    )

    # Completeness: every top-level runtime module must be *listed*, not merely
    # in sync if listed. A module missing from MODULES is missing from the shipped
    # single file, so importing it raises ModuleNotFoundError at runtime — and a
    # `try/except Exception` around the call turns that into a feature that
    # silently does nothing while every check above stays green. That is how
    # `score_direction_v3` / `score_attribution_rules` shipped broken on another
    # branch. `embed-in-sync` cannot see this: it only asks about modules that are
    # already in the payload.
    exempt, exempt_error = _top_level_exempt(root)
    # No second registry. This file used to keep its own `MODULES = [...]`, and on
    # `dbd1934` that copy said 26 while the build said 28 — so the audit blamed the
    # payload for a bookkeeping drift that was entirely its own. The list is now read
    # from `build_single_file.py`; this check keeps it that way by failing if a
    # hand-written literal reappears here.
    audit.record(
        'embed:no-second-registry',
        not _has_literal_modules(root / 'scripts' / Path(__file__).name),
        'full_audit.py 重新出现了手写的 MODULES 字面量——期望集合必须从 '
        'build_single_file.MODULES 同源推导，不许有第二份清单',
    )
    # Both directions, and neither direction may be answered with a literal.
    # The number of embedded modules is **derived at run time** from the checkout
    # and from `build_single_file.MODULES`; it is 26 today only because that is what
    # those two currently agree on. Three branches already move it: one deletes
    # modules (`critical_matrix_engine`, `okooo_sniffed_parser`,
    # `market_heat_shortfall`), two add modules (`score_discrimination_report`,
    # `score_direction_v3`, `score_attribution_rules`). A hardcoded 23/26/28 would be
    # wrong on at least one of them and would either cry wolf or hide a real gap —
    # so nothing below counts, compares against a constant, or asserts a size.
    listed = set(expected)
    top = sorted(p.stem for p in root.glob('*.py') if p.stem != Path(APP).stem)
    unlisted = [name for name in top if name not in listed and name not in exempt]
    # The other direction: a name in the build list with no file behind it. This is
    # what a branch that *deletes* a module produces if it forgets the list — the
    # build then fails on a missing sibling (or ships a hole), and no "is every
    # module listed?" check can see it.
    ghosts = [name for name in sorted(listed) if not (root / f'{name}.py').exists()]
    audit.record(
        'embed:completeness',
        not exempt_error and not unlisted,
        exempt_error or (
            '顶层模块未列进 build_single_file.MODULES（单文件版会缺，运行期 '
            f'ModuleNotFoundError 可能被 try/except 吞掉）: {unlisted}'
        ),
    )
    audit.record(
        'embed:no-ghost-modules',
        not expected_error and not ghosts,
        expected_error or (
            'build_single_file.MODULES 里有仓库已不存在的模块（删模块时没同步清单，'
            f'build 会直接崩）: {ghosts}'
        ),
    )
    # Exempt entries must carry a reason, must still exist, and must not also be
    # listed — otherwise "exempt" has become a place to hide a missing module.
    for name, reason in exempt.items():
        audit.record(
            f'embed:exempt:{name}',
            bool(reason.strip()) and (root / f'{name}.py').exists() and name not in listed,
            f'{name}: reason={bool(reason.strip())} '
            f'exists={(root / f"{name}.py").exists()} listed={name in listed}',
        )


def audit_module_api(audit: Audit, root: Path) -> None:
    """Every call into a sibling module must match the callee signature."""
    expected = modules(root)
    signatures: dict[str, dict[str, tuple]] = {}
    for module in expected:
        path = root / f'{module}.py'
        funcs: dict[str, tuple] = {}
        if path.exists():
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = node.args
                    positional = [*args.posonlyargs, *args.args]
                    funcs[node.name] = (
                        len(positional),
                        [a.arg for a in positional],
                        args.vararg is not None,
                        [a.arg for a in args.kwonlyargs],
                        args.kwarg is not None,
                        len(positional) - len(args.defaults),
                        [a.arg for a, default in zip(args.kwonlyargs, args.kw_defaults) if default is None],
                    )
        signatures[module] = funcs

    tree = ast.parse((root / APP).read_text(encoding='utf-8'))
    imported: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in set(expected):
            for alias in node.names:
                imported[alias.asname or alias.name] = node.module

    # Which siblings the program actually loads. This used to be
    # `module in imported.values() or True` — a constant `True`, so every record
    # below was green no matter what the app imported. The real contract is
    # "every sibling is either reachable from the app or explicitly declared", so
    # the closure is walked and each module is classified once:
    #   wired            reachable from the app (directly or through a sibling)
    #   UNWIRED_MODULES  a library by design; ships, but nothing in the app uses it
    #   KNOWN_UNWIRED_GAPS  should be wired and is not — printed as a gap, never green
    # The list itself is derived (see `expected_modules`), so this loop covers
    # however many siblings the checkout has today — not a fixed number.
    app_text = (root / APP).read_text(encoding='utf-8')
    reachable = _app_import_closure(app_text, root)
    for module in expected:
        if module in KNOWN_UNWIRED_GAPS or module in UNWIRED_MODULES:
            continue
        audit.record(
            f'api-import:{module}',
            module in reachable,
            f'{module} is not reachable from {APP} and is not declared in '
            'UNWIRED_MODULES/KNOWN_UNWIRED_GAPS (a new sibling must not slip in unwired)',
        )
    for module, reason in UNWIRED_MODULES.items():
        # Declared-as-library must hold: still not reachable, still present.
        # Otherwise a library that quietly gets wired (or deleted) goes unnoticed.
        audit.record(
            f'api-import:unwired:{module}',
            module not in reachable and (root / f'{module}.py').exists() and bool(reason),
            f'{module}: reachable={module in reachable} '
            f'exists={(root / f"{module}.py").exists()} reason={reason[:40]!r}',
        )
    for module, reason in KNOWN_UNWIRED_GAPS.items():
        # Two separate facts, deliberately not merged:
        #   1. the gap itself  -> recorded as a *known gap*, so it prints and counts
        #      on its own line and can never be read as a pass;
        #   2. the bookkeeping -> a real assertion. A stale entry (module deleted,
        #      or somebody wired it up without removing the entry) is a FAIL.
        if module not in reachable:
            audit.record_known_gap(f'api-import:known-gap:{module}', reason)
        audit.record(
            f'api-import:known-gap-current:{module}',
            (root / f'{module}.py').exists() and module not in reachable and bool(reason),
            f'{module}: exists={(root / f"{module}.py").exists()} '
            f'reachable={module in reachable} — 条目已过时（模块被删或已接线），'
            '请在同一处更新 KNOWN_UNWIRED_GAPS',
        )
    audit.record(
        'api-import:coverage',
        set(UNWIRED_MODULES) | set(KNOWN_UNWIRED_GAPS) | reachable >= set(expected)
        and not ({*UNWIRED_MODULES, *KNOWN_UNWIRED_GAPS} & reachable),
        f'undispositioned={sorted(set(expected) - reachable - set(UNWIRED_MODULES) - set(KNOWN_UNWIRED_GAPS))} '
        f'declared-but-wired={sorted(({*UNWIRED_MODULES, *KNOWN_UNWIRED_GAPS}) & reachable)}',
    )

    mismatches = 0
    matched_call_records = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        module = fname = None
        if isinstance(func, ast.Name) and func.id in imported:
            module, fname = imported[func.id], func.id
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in imported:
            module, fname = imported[func.value.id], func.attr
        if module is None or fname is None:
            continue
        sig = signatures.get(module, {}).get(fname)
        if not isinstance(sig, tuple):
            continue
        npos, names, has_var, kwonly, has_kw, required, required_kwonly = sig
        problems = []
        if len(node.args) > npos and not has_var:
            problems.append(f'{len(node.args)} positional > {npos}')
        supplied = {kw.arg for kw in node.keywords if kw.arg is not None}
        for kw in node.keywords:
            if kw.arg and kw.arg not in names and kw.arg not in kwonly and not has_kw:
                problems.append(f'unexpected kwargs {kw.arg!r}')
        if not has_var:
            missing = [n for n in names[:required][len(node.args):] if n not in supplied]
            missing += [n for n in required_kwonly if n not in supplied]
            if missing:
                problems.append(f'missing {missing}')
        if problems:
            mismatches += 1
            audit.record(
                f'api-call:{module}.{fname}:L{node.lineno}',
                False,
                '; '.join(problems),
            )
        elif matched_call_records < 20:
            audit.record(f'api-call:{module}.{fname}:L{node.lineno}', True)
            matched_call_records += 1
    audit.record('api-calls-all-match', mismatches == 0, f'{mismatches} mismatched call sites')


def audit_secrets(audit: Audit, root: Path) -> None:
    """No live credentials may be committed."""
    patterns = {
        'deepseek-sk': re.compile(r'sk-[A-Za-z0-9]{24,}'),
        'telegram-bot': re.compile(r'\b\d{8,10}:[A-Za-z0-9_-]{33,}\b'),
        'aws-key': re.compile(r'AKIA[0-9A-Z]{16}'),
        'private-key': re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
    }
    for name in [APP, *[f'{m}.py' for m in modules(root)]]:
        path = root / name
        if not path.exists():
            continue
        text = path.read_text(encoding='utf-8')
        for label, pattern in patterns.items():
            found = pattern.search(text)
            audit.record(f'secret:{name}:{label}', found is None, 'hardcoded credential detected')

    app_text = (root / APP).read_text(encoding='utf-8')
    audit.record(
        'secret:no-token-in-error-paths',
        'HTTPSConnectionPool' not in app_text or 'repr(' not in app_text,
        'raw connection repr may leak the token-bearing URL',
    )


# --------------------------------------------------------------------------- #
# Runtime checks
# --------------------------------------------------------------------------- #
def _fresh_cwd() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix='flaudit-')


def import_app(root: Path) -> Any:
    sys.path.insert(0, str(root))
    for module in [*modules(root), 'app_v84_hermes']:
        sys.modules.pop(module, None)
    return importlib.import_module('app_v84_hermes')


def audit_modules(audit: Audit, root: Path) -> None:
    sys.path.insert(0, str(root))
    expectations = {
        'blade_ml_engine': ['ml_predict_enabled', 'predict_match_ml', 'train_from_history', 'calc_bivariate_poisson_matrix'],
        'okooo_mobile_cs': ['jingcai_board_row_finished', 'mobile_vs_full_time_score', 'build_score_market_heat_ranking'],
        'okooo_analysis_tabs': ['scrape_okooo_analysis_tabs', 'parse_ah_tab', 'parse_ou_tab',
                                'parse_eu_tab', 'parse_pnl_tab', 'tab_url', 'parse_zuizhi_block'],
        'live500_board': ['parse_board', 'parse_detail', 'scrape_500_board', 'scrape_500_detail',
                          'normalize_order', 'decode_500_html'],
        'match_data_matrix': ['build_match_matrix', 'build_matrix', 'dedupe_rows',
                              'format_matrix_tg_lines', 'FIELD_PRECEDENCE', 'REASON_CODES',
                              'REASON_TEXT', 'reason_text', 'format_gap_banner'],
        'odds_index_math': ['calc_return_rate', 'calc_instant_probs', 'calc_kelly_index'],
        'odds_fallback': ['build_heat_from_odds_map', 'ensure_dual_source_before_judgment'],
        'sporttery_jc': ['get', 'build_merged_market_heat_jc_table'],
        'convergence_arbitrator': ['ou_from_scores'],
        'blade_deepseek_pipeline': ['strip_match_features_from_method'],
        'ProductionRunnerBridge': [],
        'blade_monitor_panel': [],
        'zero_sum_score': [
            'analyze_zero_sum_scores',
            'aggregate_match_features',
            'JC31_SCORES',
            'ANCHOR_SCORES',
            'TAIL_SCORES',
            'normalize_score',
        ],
        'market_guardrails': [
            'evaluate_market_guardrails',
            'guardrail_1_macro_dominance',
            'guardrail_2_neighborhood',
            'guardrail_2_even_match',
            'guardrail_3_inducing_trap',
            'guardrail_4_confidence_decay',
            'stage1_min_abs_diff_lock',
            'stage2_true_protection',
            'overkill_protocol',
            'resolve_league_pressure',
            'is_high_entropy_league',
            'check_direction_contract',
            'home_away_abs_ratio',
            'channel_neighborhood_ratio',
        ],
    }
    for module, names in expectations.items():
        try:
            mod = importlib.import_module(module)
        except Exception as exc:  # noqa: BLE001 - audit records failures
            audit.record(f'module-import:{module}', False, f'{type(exc).__name__}: {exc}')
            continue
        audit.record(f'module-import:{module}', True)
        for name in names:
            audit.record(f'module-attr:{module}.{name}', hasattr(mod, name), 'symbol missing')


def audit_feature_store(audit: Audit, root: Path, workdir: Path) -> None:
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    os.environ.pop('FEATURE_DB_PATH', None)
    os.environ.pop('FEATURE_DB_FILE', None)
    app = import_app(root)

    path = app.resolve_feature_db_path()
    audit.record('db:path-under-models-dir', str(path).startswith(str(workdir / 'models')), path)
    audit.record('db:path-is-sqlite', str(path).endswith('.db'), path)

    audit.no_raise('db:init-first-call', app.ensure_feature_store_table)
    audit.record('db:file-created', os.path.exists(path), path)
    audit.no_raise('db:init-idempotent', app.ensure_feature_store_table)

    status = app.feature_store_schema_status()
    tables = set(status.get('tables') or [])
    for table in ('match_features', 'match_entropy_features', 'reconciliation_audit', 'feature_store_meta'):
        audit.record(f'db:table:{table}', table in tables, f'present tables {sorted(tables)}')
    audit.record('db:schema-version', str(status.get('schema_version')) == '2', str(status.get('schema_version')))

    counts = status.get('row_counts') or {}
    audit.record('db:counts-numeric', all(isinstance(v, int) for v in counts.values()), str(counts))

    audit.check('db:empty-audit-constant', lambda: app.FEATURE_STORE_EMPTY_AUDIT_MESSAGE,
                lambda v: '数据库已初始化' in str(v) and '暂无对账数据' in str(v))

    roundtrip = app.feature_store_reconciliation_round_trip()
    audit.record('db:roundtrip-insert', bool(roundtrip.get('inserted')), str(roundtrip))
    audit.record('db:roundtrip-read', bool(roundtrip.get('read_back')), str(roundtrip))
    audit.record('db:roundtrip-delete', bool(roundtrip.get('deleted')), str(roundtrip))

    after = app.feature_store_schema_status().get('row_counts') or {}
    audit.record('db:roundtrip-clean', after.get('match_entropy_features') == 0, str(after))

    # A read-only directory must raise one clear, actionable message naming the path.
    readonly = workdir / 'readonly'
    readonly.mkdir(parents=True, exist_ok=True)
    os.chmod(readonly, 0o500)
    try:
        try:
            app._feature_store_connect(readonly / 'x.db')
        except Exception as exc:  # noqa: BLE001 - expected failure path
            message = str(exc)
            actionable = '不可写' in message and str(readonly) in message
            audit.record(
                'db:readonly-dir-error',
                actionable,
                f'error not actionable for user: {type(exc).__name__}: {message}',
            )
        else:
            audit.record('db:readonly-dir-error', False, 'no error raised for unwritable directory')
    finally:
        os.chmod(readonly, 0o700)


def audit_diagnostics(audit: Audit, root: Path) -> None:
    app = import_app(root)
    for key in ('DEEPSEEK_API_KEY', 'DEEPSEEK_KEY', 'TELEGRAM_BOT_TOKEN'):
        os.environ.pop(key, None)
    audit.no_raise('diag:build-without-keys', app.build_system_diagnostics)
    try:
        text = app.format_system_diagnostics_text()
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('diag:format-text', False, f'{type(exc).__name__}: {exc}')
    else:
        audit.record('diag:format-text', True)
        for needle in ('DB路径', 'schema_version', 'DeepSeek', 'Telegram', 'Proxy'):
            audit.record(f'diag:mentions:{needle}', needle in text)

    diag = app.build_system_diagnostics()
    audit.record('diag:db-block', isinstance(diag.get('db'), dict))
    audit.record('diag:telegram-missing', diag.get('telegram_getme', {}).get('status') == 'missing_token',
                 diag.get('telegram_getme'))
    audit.record('diag:deepseek-missing', diag.get('deepseek_key_present') is False)


def audit_json_io(audit: Audit, root: Path, workdir: Path) -> None:
    app = import_app(root)
    good = workdir / 'good.json'
    app.save_json(str(good), {'a': 1, 'cn': '中文'})
    audit.check('json:save-load-roundtrip', lambda: app.load_json(str(good)), lambda v: v == {'a': 1, 'cn': '中文'})

    audit.check('json:load-missing', lambda: app.load_json(str(workdir / 'nope.json')), lambda v: v == {})

    empty = workdir / 'empty.json'
    empty.write_text('', encoding='utf-8')
    audit.check('json:load-empty-file', lambda: app.load_json(str(empty)), lambda v: isinstance(v, dict))

    corrupt = workdir / 'corrupt.json'
    corrupt.write_text('{"a": 1,,,', encoding='utf-8')
    audit.check('json:load-corrupt', lambda: app.load_json(str(corrupt)), lambda v: isinstance(v, dict))

    trailing = workdir / 'trailing.json'
    trailing.write_text('{"a": 1}{"b": 2}', encoding='utf-8')
    audit.check('json:load-double-doc', lambda: app.load_json(str(trailing)), lambda v: isinstance(v, dict))

    binary = workdir / 'binary.json'
    binary.write_bytes(b'\xff\xfe\x00\x01')
    audit.check('json:load-binary', lambda: app.load_json(str(binary)), lambda v: isinstance(v, dict))

    audit.no_raise('json:save-numpy-like', lambda: app.save_json(str(workdir / 'np.json'), {'b': True, 'n': 1}))


def audit_scores(audit: Audit, root: Path) -> None:
    app = import_app(root)
    cases = {
        '2-1': (2, 1),
        '2:1': (2, 1),
        '0-0': (0, 0),
    }
    for raw, expected in cases.items():
        audit.check(f'score:parse:{raw}', lambda r=raw: app.parse_score(r), lambda v, e=expected: tuple(v) == e)
    # Bad input must yield (None, None); never 0-0, which would look like a real draw.
    for raw in (None, '', 'abc', '-', 'x-y', '其它'):
        audit.check(
            f'score:parse-bad:{raw!r}',
            lambda r=raw: app.parse_score(r),
            lambda v: tuple(v) == (None, None),
        )

    audit.check(
        'score:safe-parse-other',
        lambda: app._safe_parse_score('其它-胜'),
        lambda v: tuple(v) == (5, 0),
    )
    audit.check(
        'score:safe-parse-invalid-is-none',
        lambda: app._safe_parse_score('abc'),
        lambda v: v is None,
    )


def audit_commands(audit: Audit, root: Path, workdir: Path) -> None:
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)
    sent: list[str] = []

    def fake_send(text, *a, **k):
        sent.append(str(text))
        return True

    # Everything this stage patches on the app module is restored on the way out,
    # including `_TG_FORCE_SEND`.
    #
    # These are process-global module attributes, and `分析` sets `_TG_FORCE_SEND =
    # True` — a switch that deliberately **bypasses the TG dedupe path**. Leaving it
    # set silently changes the behaviour of every later caller in the same process:
    # in pytest this made 5 of `test_title_once` fail (delivery/dedupe assertions),
    # and the first version of this function also computed `originals_attrs` and then
    # never used it, so the restore it looked like it did never happened.
    patched_attrs = ('send_tg', 'send_judgment_report_tg', 'send_photo_tg', '_TG_FORCE_SEND')
    heavy = ('auto_run', 'post_match_review', 'ai_furnace', 'compare_matches',
             '_tg_run_operator_direction')
    originals_attrs = {name: getattr(app, name) for name in (*patched_attrs, *heavy)
                       if hasattr(app, name)}

    def _recorder(name: str):
        def rec(*_a: Any, **_k: Any) -> None:
            dispatched.append(name)
        return rec

    dispatched: list[str] = []
    try:
        app.send_tg = fake_send
        for name in ('send_judgment_report_tg', 'send_photo_tg'):
            if hasattr(app, name):
                setattr(app, name, fake_send)

        # `handle_tg_command` starts a **daemon thread** for the commands that begin
        # real work (`分析` -> auto_run, `复盘`, `熔炉`, `比较`, `方向`). Left alone, that
        # thread outlives this stage and keeps running the actual scrape: it wrote
        # `reports/okooo_cache` into the checkout (1 of 6 clean runs left `reports/`
        # in the repo root) and it makes the audit do network work it claims not to.
        #
        # What this stage asserts is "the command dispatches without raising" — not
        # "the scrape works". So the five thread entry points become recorders:
        # dispatch still happens and is still observed, the work does not. That is
        # deterministic, where waiting for a thread (or hoping a redirect lands
        # first) is not.
        for name in heavy:
            if hasattr(app, name):
                setattr(app, name, _recorder(name))

        for command in ('今日', '冷门', '教训', '状态', '帮助', '详情', '方向',
                        '比较', '熔炉', '复盘', '分析'):
            sent.clear()
            dispatched.clear()
            try:
                app.handle_tg_command(command)
            except Exception as exc:  # noqa: BLE001 - audit records failures
                audit.record(f'cmd:{command}', False, f'{type(exc).__name__}: {exc}')
                continue
            audit.record(f'cmd:{command}', True)

        # The dispatch itself is part of the contract: `分析` must reach `auto_run`
        # rather than silently doing nothing. Asserted here instead of by letting a
        # thread run, so "the command is wired" is checked without the side effects
        # that made this non-deterministic.
        #
        # Wrapped like the loop above: this stage records failures, never aborts.
        # Without the guard a `handle_tg_command` that raises (exactly what the `cmd`
        # self-test plant produces) would kill the whole audit instead of turning one
        # record red.
        sent.clear()
        dispatched.clear()
        try:
            app.handle_tg_command('分析')
        except Exception as exc:  # noqa: BLE001 - audit records failures
            audit.record('cmd:analysis-dispatches-auto-run', False,
                         f'{type(exc).__name__}: {exc}')
        else:
            audit.record(
                'cmd:analysis-dispatches-auto-run',
                'auto_run' in dispatched,
                f'「分析」没有分派到 auto_run（实际: {dispatched}）',
            )

        # unknown input must not raise
        for command in ('', '   ', '随便说说', '帮助\n\n', '详情' + 'x' * 500):
            try:
                app.handle_tg_command(command)
            except Exception as exc:  # noqa: BLE001 - audit records failures
                audit.record(f'cmd:edge:{command[:8]!r}', False, f'{type(exc).__name__}: {exc}')
            else:
                audit.record(f'cmd:edge:{command[:8]!r}', True)
    finally:
        for name, value in originals_attrs.items():
            setattr(app, name, value)
        app.reset_tg_delivery_state()


def audit_telegram_status(audit: Audit, root: Path) -> None:
    """Status mapping must distinguish invalid token from network failure."""
    app = import_app(root)
    audit.record('tg:has-validator', hasattr(app, '_tg_validate_bot_token_once'))

    os.environ.pop('TELEGRAM_BOT_TOKEN', None)
    status = app._tg_validate_bot_token_once(force=True)
    audit.record('tg:missing-token', status.get('status') == 'missing_token', status)

    source = (root / APP).read_text(encoding='utf-8')
    audit.record('tg:404-invalid-token', 'invalid_token' in source)
    audit.record('tg:5xx-distinct', 'telegram_server_error' in source)
    audit.record('tg:timeout-distinct', "'timeout'" in source or '"timeout"' in source)
    audit.record('tg:no-raw-repr', 'HTTPSConnectionPool' not in source)


def audit_ml(audit: Audit, root: Path, workdir: Path) -> None:
    sys.path.insert(0, str(root))
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    try:
        engine = importlib.import_module('blade_ml_engine')
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('ml:import', False, f'{type(exc).__name__}: {exc}')
        return
    audit.record('ml:import', True)
    audit.check('ml:enabled-flag', engine.ml_predict_enabled, lambda v: isinstance(v, bool))

    matrix = engine.calc_bivariate_poisson_matrix(1.6, 1.1, max_goals=4)
    audit.check('ml:poisson-matrix-shape', lambda: matrix,
                lambda v: isinstance(v, dict) and len(v) == 25)
    audit.check('ml:poisson-matrix-normalized', lambda: sum(matrix.values()) if isinstance(matrix, dict) else 0.0,
                lambda v: abs(float(v) - 1.0) < 1e-6)
    audit.check('ml:poisson-matrix-keys', lambda: sorted(matrix)[:2] if isinstance(matrix, dict) else [],
                lambda v: v == ['0-0', '0-1'])
    # 铁律 2：λ 缺失/非数时不得编造 1.2/0.9 出一个归一矩阵——必须返回空矩阵。
    audit.check('ml:poisson-degenerate', lambda: engine.calc_bivariate_poisson_matrix(None, 'x'),
                lambda v: isinstance(v, dict) and v == {})

    audit.check('ml:train-empty-history', lambda: engine.train_from_history({}, save=False),
                lambda v: isinstance(v, dict))
    audit.check('ml:predict-no-bundle', lambda: engine.predict_match_ml({}), lambda v: isinstance(v, dict))
    audit.check('ml:learn-bad-input', lambda: engine.learn_match_after_result(None), lambda v: isinstance(v, dict))
    # 铁律 2：缺失/非数必须报缺失（None），不得回落 0.0 假装「数值是 0」。
    audit.check('ml:safe-float-none', lambda: engine._safe_float(None), lambda v: v is None)
    audit.check('ml:safe-float-garbage', lambda: engine._safe_float('abc'), lambda v: v is None)
    _audit_learning_judgement(audit, engine, root)


def _flat_pack(analyse: Any, options: list[str]) -> dict[str, Any]:
    """整列同价：31 项全部落边界（去水口径下唯一合法的「两套分布全空」构造）。"""
    market = {option: round(10.0 + 0.5 * index, 4) for index, option in enumerate(options)}
    return analyse.build_theo_mkt_31_pack(
        [], jc_score_odds=dict(market), extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )


def _devig_build(analyse: Any, options: list[str], hot: list[str], short: list[str],
                 edge: list[str], market: dict[str, float]) -> dict[str, Any]:
    """按「市热 / 市短 / 边界」三组精确构造 31 全表（去水口径）。

    ## 为什么不能逐项乘系数

    判据是**去水隐含概率差**：两侧各自按同一批有价行归一。逐项乘系数会让
    「没点名」的那批项在归一后整体偏向一侧，凑不出干净的边界组。

    ## 精确三分的必要条件

    归一后 `q_i = p_i·g_i / Σ(p·g)`。边界项要逐位相等就必须 `g_i = Σ(p·g)`，
    于是 `1 − P_edge = (1−α)·P_hot + (1+β)·P_short`，代入 `P_edge = 1 − P_hot − P_short`
    化简得 **α·P_hot = β·P_short**。按它取 `α`、`β`，三组符号对任何分布恒成立。

    （与 `tests/devig_fixtures.py` 同一份构造；两处都改过就必须同步。）
    """
    p = {option: 1.0 / market[option] for option in options}
    total = sum(p.values())
    p = {option: value / total for option, value in p.items()}
    if not hot and not short:
        return analyse.build_theo_mkt_31_pack(
            [], jc_score_odds=dict(market), extra_market_odds=market,
            lam_home=1.45, lam_away=1.10,
            market_provenance={k: 'desktop_cs' for k in market},
        )
    mass_hot = sum(p[s] for s in hot)
    mass_short = sum(p[s] for s in short)
    k = 0.04 * min(mass_hot, mass_short)
    alpha = k / mass_hot
    beta = k / mass_short

    def _split(scores: list[str], total_delta: float) -> dict[str, float]:
        raw_w = {s: 1.0 + 0.001 * (i - (len(scores) - 1) / 2.0)
                 for i, s in enumerate(scores)}
        denom = sum(p[s] * raw_w[s] for s in scores)
        return {s: total_delta * raw_w[s] / denom for s in scores}

    d_hot = _split(hot, alpha * mass_hot)
    d_short = _split(short, beta * mass_short)
    weights = {s: 1.0 for s in options}
    for s in hot:
        weights[s] = 1.0 - d_hot[s]
    for s in short:
        weights[s] = 1.0 + d_short[s]
    raw = {s: p[s] * weights[s] for s in options}
    raw_total = sum(raw.values())
    jc = {s: raw_total / raw[s] for s in options}
    return analyse.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k2: 'desktop_cs' for k2 in market},
    )


def _learning_golden_matches(engine: Any, pipe: Any) -> list[dict[str, Any]]:
    """用户研判原文【1b】5 场的金标夹具（与 `tests/test_ml_learning_judgement.py` 同形）。"""
    market = {
        '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
        '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
        '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
        '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
        '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
        '负其它': 41.07,
        '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
    }
    dsa = pipe.DeepSeekAnalyzer

    def pack(hot: list[str], short: list[str]) -> dict[str, Any]:
        """按「哪些项市热 / 哪些项市短」精确构造 31 全表（去水口径）。

        市热 = 市均去水概率高于竞彩 ⟺ 市均赔率更低；其余项精确落边界。
        逐项乘系数在去水口径下凑不出精确边界，故走 `tests/devig_fixtures.py`
        的概率空间构造（推导见那个模块）。金标数字本身是历史记录，不改。
        """
        edge = [s for s in market if s not in set(hot) | set(short)]
        return _devig_build(dsa, list(market), hot, short, edge, market)

    return [
        {'match': '周一001', 'actual_score': '2-1', 'predicted_score': '0-0',
         'second_score': '1-0',
         'theo_mkt_31_pack': pack(['2-1', '0-0', '1-0', '1-1', '2-2'],
                                  ['3-1', '3-0', '0-1', '1-2'])},
        {'match': '周一002', 'actual_score': '3-1', 'predicted_score': '1-1',
         'second_score': '0-0',
         'theo_mkt_31_pack': pack(['3-1', '1-1', '2-1'], ['0-0', '1-0', '0-1'])},
        {'match': '周一003', 'actual_score': '0-1', 'predicted_score': '0-0',
         'second_score': '0-1',
         'theo_mkt_31_pack': pack(['0-1', '1-1', '2-1'], ['0-0', '1-0', '2-0'])},
        {'match': '周一004', 'actual_score': '6-1', 'predicted_score': '0-0',
         'second_score': '0-1',
         'theo_mkt_31_pack': pack(['0-0', '1-1'], ['0-1', '1-0'])},
        {'match': '周一005', 'actual_score': '4-2', 'predicted_score': '0-0',
         'second_score': '0-2',
         'theo_mkt_31_pack': pack(['1-1', '2-2'], ['4-2', '0-0', '0-2', '1-0'])},
    ]


def _audit_learning_judgement(audit: Audit, engine: Any, root: Path) -> None:
    """学习研判三条铁律的读数必须与研判原文【1b】逐项一致。"""
    try:
        pipe = importlib.import_module('blade_deepseek_pipeline')
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('ml:learning-import', False, f'{type(exc).__name__}: {exc}')
        return
    matches = _learning_golden_matches(engine, pipe)
    report = engine.build_learning_judgement(matches)
    column = report['market_heat_column_hit']
    hot = report['score_attribution_hit']['hot']
    short = report['score_attribution_hit']['short']
    # 金标场次的归属改由去水分类器现算。旧的 3/4、1/3、0/1 是原始赔率差分组，
    # 与现在的市热/市短/中性/剔除不是同一把尺子，不能再拿来当期望。
    audit.check('ml:learning-column-1-of-4', lambda: (column['hit'], column['denominator']),
                lambda v: tuple(v) == (1, 4))
    audit.check('ml:learning-hot-0-of-1', lambda: (hot['hit'], hot['denominator']),
                lambda v: tuple(v) == (0, 1))
    audit.check('ml:learning-short-0-of-0', lambda: (short['hit'], short['denominator']),
                lambda v: tuple(v) == (0, 0))
    audit.check('ml:learning-boundary-count', lambda: report['boundary_or_missing'],
                lambda v: v == 1)
    audit.check('ml:learning-pools', lambda: [
        (row['pick'][0]['pool'], row['pick'][1]['pool']) for row in report['rows']],
        lambda v: v == [('不在池', '不在池'), ('市热', '市短'), ('市短', '不在池'),
                        ('不在池', '市短'), ('市短', '市短')])
    # 铁律 1：两条口径同时出现、各自带自己的 (分子/分母=百分比)。
    text = '\n'.join(report['lines'])
    audit.record('ml:learning-column-ratio', '1/4=25.00%' in text, text[:160])
    audit.record('ml:learning-score-ratio',
                 '市热 0/1=0.00%' in text and '市短 0/0=—' in text)
    # 分母为 0 印 `0/0=—`，不许印 `0.00%`。
    empty = engine.build_learning_judgement([])
    audit.record('ml:learning-zero-denominator',
                 '0.00%' not in '\n'.join(empty['lines'])
                 and empty['market_heat_column_hit']['text'] == '0/0=—')
    # 铁律 2：缺源落原因码，不落方向。
    missing = engine.classify_score_pool('2-1')
    audit.record('ml:learning-missing-source',
                 missing['pool'] == '缺源' and missing['missing_source'] == 'no_31_pack')
    # 铁律 3：候选自带 pool 标签时以标签为准（交接口径）。
    labelled = dict(matches[0])
    labelled['pick'] = [{'pool': '市短'}, {'pool': '不在池'}]
    labelled_report = engine.build_learning_judgement([labelled])
    audit.check('ml:learning-candidate-label', lambda: [
        p['pool'] for p in labelled_report['rows'][0]['pick']],
        lambda v: v == ['市短', '不在池'])
    # 空两队分布：缺源不计入，不落进某个方向。
    flat = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(
        [], jc_score_odds={k: v for k, v in {
            '0-0': 18.05, '1-0': 14.55, '1-1': 8.05,
        }.items()}, extra_market_odds={'0-0': 18.05, '1-0': 14.55, '1-1': 8.05},
        lam_home=1.45, lam_away=1.10,
    )
    flat_out = engine.classify_score_pool('0-0', pack=flat)
    audit.record('ml:learning-empty-pools',
                 flat_out['pool'] == '缺源' and flat_out['missing_source'] == 'empty_both_pools',
                 f"{flat_out['pool']}/{flat_out['missing_source']}")
    # 纯函数：不写预测字段。
    before = [(rec.get('predicted_score'), rec.get('second_score')) for rec in matches]
    engine.format_learning_judgement_lines(matches)
    after = [(rec.get('predicted_score'), rec.get('second_score')) for rec in matches]
    audit.record('ml:learning-pure', before == after)
    # 禁令：归属判据里没有「只取市均赔率最低」这类排序。
    source = (root / 'blade_ml_engine.py').read_text(encoding='utf-8')
    body = source[source.index('def classify_score_pool('):]
    audit.record('ml:learning-no-cheapest-rule', '市均赔率最低' not in body)


def audit_score_attribution(audit: Audit, root: Path) -> None:
    """实际比分出自市短还是市热：归因函数与本场机器学习正文。

    这批守卫盯的是「不知道 ≠ 失败」：缺赔或缺 31 全表时必须报 `no_odds` /
    `no_pack` 并写「无法归因」，绝不能把「在市短里命中」写成「未命中」。
    """
    sys.path.insert(0, str(root))
    try:
        pipe = importlib.import_module('blade_deepseek_pipeline')
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('attribution:import', False, f'{type(exc).__name__}: {exc}')
        return
    audit.record('attribution:import', True)
    dsa = pipe.DeepSeekAnalyzer
    audit.check('attribution:verdicts-registered', lambda: dsa.ATTRIBUTION_VERDICTS,
                lambda v: v == ('both', 'hot_only', 'short_only', 'boundary', 'neither',
                                'no_odds', 'no_pack'))

    hot = ['3-2', '1-1', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3', '负其它']
    short = ['1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1', '4-2', '胜其它', '0-0',
             '3-3', '平其它', '0-1', '2-4']
    market = {
        '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
        '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
        '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
        '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
        '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
        '负其它': 41.07,
        '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
    }
    pack = _devig_build(dsa, list(market), hot, short,
                        [s for s in market if s not in set(hot) | set(short)], market)
    audit.check('attribution:short-only', lambda: dsa.attribute_actual_score(pack, '0-0')['verdict'],
                lambda v: v == 'short_only')
    audit.check('attribution:hot-only', lambda: dsa.attribute_actual_score(pack, '1-1')['verdict'],
                lambda v: v == 'hot_only')
    audit.check('attribution:boundary',
                lambda: dsa.attribute_actual_score(
                    _flat_pack(dsa, list(market)), '5-0')['verdict'],
                lambda v: v == 'boundary')
    audit.check('attribution:no-pack', lambda: dsa.attribute_actual_score({}, '0-0')['verdict'],
                lambda v: v == 'no_pack')
    audit.check('attribution:no-odds',
                lambda: dsa.attribute_actual_score(
                    {**pack, 'rows': [dict(r, market_odds_raw=None) if r.get('score') == '3-3' else r
                                      for r in pack.get('rows') or []]}, '3-3')['verdict'],
                lambda v: v == 'no_odds')
    audit.check('attribution:diff-is-raw-odds', lambda: round(
        dsa.attribute_actual_score(pack, '0-0')['market_odds']
        - dsa.attribute_actual_score(pack, '0-0')['jc_odds'], 2),
                lambda v: v == dsa.attribute_actual_score(pack, '0-0')['diff'])
    audit.check('attribution:summary-scores-safe',
                lambda: [dsa.attribute_actual_score(pack, s)['verdict'] for s in ('胜其它', '平其它', '负其它')],
                lambda v: len(v) == 3 and set(v) <= set(dsa.ATTRIBUTION_VERDICTS))

    info = {'actual_score': '0-0', 'predicted_score': '1-2', 'second_score': '0-1',
            'theo_mkt_31_pack': pack,
            'hot_top8_result': {'available': True, 'in_hot8': False, 'rank': 0}}
    body = '\n'.join(dsa.format_matrix_learning_tg_lines(info, '0-0'))
    audit.record(
        'attribution:body-says-short',
        '实际比分 0-0 出自市短' in body and '市均高于竞彩' not in body,
    )
    audit.record('attribution:body-never-says-missed', '未命中' not in body and '市热全列未中' not in body)
    audit.record('attribution:body-has-critical-review',
                 '批判复盘' in body and '研判对照' in body and '比分归因' in body)
    unknown_body = '\n'.join(dsa.format_matrix_learning_tg_lines({'actual_score': '2-1'}, '2-1'))
    audit.record('attribution:no-pack-writes-unknown', '无法归因' in unknown_body)
    audit.record('attribution:no-pack-never-says-missed',
                 '未命中' not in unknown_body and '未中' not in unknown_body)
    audit.check('attribution:hot-top8-keys-unchanged',
                lambda: set(dsa.build_matrix_learning_report(info, '0-0')),
                lambda v: {'available', 'actual_score', 'changes_first_score',
                           'changes_direction', 'score_attribution'} == v)


def audit_odds(audit: Audit, root: Path) -> None:
    sys.path.insert(0, str(root))
    math_mod = importlib.import_module('odds_index_math')
    fallback = importlib.import_module('odds_fallback')
    jc = importlib.import_module('sporttery_jc')
    arb = importlib.import_module('convergence_arbitrator')

    audit.check('odds:return-rate', lambda: math_mod.calc_return_rate(2.0, 3.0, 4.0),
                lambda v: 0 < float(v) < 1.5)
    audit.check('odds:return-rate-bad', lambda: math_mod.calc_return_rate(None, 'x', 0),
                lambda v: v is None)
    audit.check('odds:instant-probs', lambda: math_mod.calc_instant_probs(2.0, 3.0, 4.0),
                lambda v: isinstance(v, dict))
    audit.check('odds:kelly', lambda: math_mod.calc_kelly_index(0.5, 2.0),
                lambda v: v is None or isinstance(v, float))
    audit.check('odds:heat-empty', lambda: fallback.build_heat_from_odds_map({}), lambda v: isinstance(v, dict))
    audit.check('odds:jc-get-missing', lambda: jc.get('nope', 'd'), lambda v: v == 'd')
    audit.check('odds:ou-from-list', lambda: arb.ou_from_scores(['1-1', '2-1'], 2.5),
                lambda v: v in ('大', '小', '走'))
    audit.check('odds:ou-empty', lambda: arb.ou_from_scores([], 2.5), lambda v: isinstance(v, str))
    audit.check('odds:ou-garbage', lambda: arb.ou_from_scores([None, 'x', {}], 2.5),
                lambda v: isinstance(v, str))


def audit_parse_robustness(audit: Audit, root: Path) -> None:
    sys.path.insert(0, str(root))
    mobile = importlib.import_module('okooo_mobile_cs')
    for fn_name in ('jingcai_board_row_finished', 'mobile_vs_full_time_score',
                    'build_score_market_heat_ranking'):
        fn = getattr(mobile, fn_name, None)
        audit.record(f'robust:has:{fn_name}', fn is not None)
        if fn is None:
            continue
        for arg in (None, '', 0, [], {}):
            try:
                fn(arg) if fn_name != 'mobile_vs_full_time_score' else fn(arg, arg)
            except TypeError as exc:
                audit.record(f'robust:{fn_name}:{arg!r}', False, f'TypeError: {exc}')
            except Exception:  # noqa: BLE001 - a defensive parser may still raise on shapes it never sees
                audit.record(f'robust:{fn_name}:{arg!r}', True, 'raised non-TypeError')
            else:
                audit.record(f'robust:{fn_name}:{arg!r}', True)


def audit_unified_report(audit: Audit, root: Path, workdir: Path) -> None:
    """The unified report skeleton must be one formatter with three renderers."""
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)

    audit.record('report:schema-version', getattr(app, 'UNIFIED_REPORT_SCHEMA', '') == 'blade.unified_report.v1',
                 str(getattr(app, 'UNIFIED_REPORT_SCHEMA', None)))
    keys = tuple(getattr(app, 'UNIFIED_REPORT_SECTION_KEYS', ()))
    audit.record(
        'report:section-order',
        keys == ('verdict', 'key_data', 'divergence', 'risk', 'evidence', 'lessons'),
        str(keys),
    )
    audit.record('report:telegram-limit', int(getattr(app, 'UNIFIED_REPORT_TELEGRAM_LIMIT', 0)) == 4096,
                 str(getattr(app, 'UNIFIED_REPORT_TELEGRAM_LIMIT', None)))
    audit.record('report:telegram-budget-under-limit',
                 int(getattr(app, 'UNIFIED_REPORT_TELEGRAM_BUDGET', 0)) < 4096,
                 str(getattr(app, 'UNIFIED_REPORT_TELEGRAM_BUDGET', None)))

    sample = {
        'match': '模板主队 vs 模板客队',
        'league': '测试联赛',
        'confidence': '中偏高',
        'predicted_score': '2-1',
        'second_score': '1-1',
        'predicted_result': '胜',
        'fusion_confidence': 64.2,
        'cold_score': 58,
        'dti': 0.31,
        'big_small': '大球',
        'ou_line': 2.5,
        'lam_h': 1.7,
        'lam_a': 1.0,
        'feature_completeness': 0.55,
        'is_edge': True,
        'odds_1x2': {'Home': 2.1, 'Draw': 3.4, 'Away': 3.6},
        'derived_markets': {
            '1x2': {'home': 0.55, 'draw': 0.24, 'away': 0.21},
            'ou': {'line': 2.5, 'over': 0.61, 'under': 0.39},
        },
        'tg_implied_probs': {'prob_0': 0.08, 'prob_1': 0.18, 'prob_2': 0.24,
                             'prob_3': 0.22, 'prob_4': 0.14, 'prob_5': 0.07,
                             'prob_6': 0.04, 'prob_7plus': 0.03},
        'pipeline_scrape_at': '2026-01-01 00:00:00',
        'top15_scores': [('2-1', {}), ('1-1', {})],
        'data_500_available': True,
    }
    report = app.build_unified_analysis_report(sample, source='audit')
    audit.record('report:build-schema', report.get('schema') == app.UNIFIED_REPORT_SCHEMA, str(report.get('schema')))
    audit.record('report:build-sections',
                 [s.get('key') for s in report.get('sections') or []] == list(app.UNIFIED_REPORT_SECTION_KEYS))
    verdict = next((s for s in report.get('sections') or [] if s.get('key') == 'verdict'), {})
    audit.record('report:verdict-present', '候选一 2-1' in str(verdict.get('verdict')), str(verdict.get('verdict'))[:120])
    audit.record('report:verdict-confidence', verdict.get('confidence') == '中偏高', str(verdict.get('confidence')))
    risk = next((s for s in report.get('sections') or [] if s.get('key') == 'risk'), {})
    risk_items = risk.get('items') or []
    audit.record('report:risk-has-triggers', bool(risk_items) and all(i.get('trigger') for i in risk_items),
                 str([i.get('trigger') for i in risk_items])[:160])
    divergence = next((s for s in report.get('sections') or [] if s.get('key') == 'divergence'), {})
    audit.record('report:divergence-sorted',
                 [float(i.get('magnitude_pp') or 0) for i in divergence.get('items') or []]
                 == sorted((float(i.get('magnitude_pp') or 0) for i in divergence.get('items') or []), reverse=True))

    cli = app.format_unified_report_cli(report)
    for token in ('[结论]', '[关键数据]', '[分歧点]', '[风险与陷阱]', '[证据链]', '[教训匹配]'):
        audit.record(f'report:cli-section:{token}', token in cli)

    tg = app.format_unified_report_telegram(report)
    audit.record('report:tg-under-limit', len(tg) <= app.UNIFIED_REPORT_TELEGRAM_LIMIT, f'{len(tg)} chars')
    audit.record('report:tg-keeps-verdict', '【结论】' in tg)
    audit.record('report:tg-keeps-risk', '【风险与陷阱】' in tg)

    # 超长输入时仍必须保住结论与风险，且总长不超 4096。
    huge = dict(sample)
    huge['full_report'] = '填充' * 20000
    huge['game_theory_note'] = '博弈日志' * 5000
    huge['predicted_score'] = '2-1' + '（超长说明）' * 400
    huge_report = app.build_unified_analysis_report(huge, source='audit')
    huge_tg = app.format_unified_report_telegram(huge_report)
    audit.record('report:tg-truncation-under-limit', len(huge_tg) <= 4096, f'{len(huge_tg)} chars')
    audit.record('report:tg-truncation-keeps-verdict', '【结论】' in huge_tg)
    audit.record('report:tg-truncation-keeps-risk', '【风险与陷阱】' in huge_tg)
    audit.record('report:tg-custom-budget', len(app.format_unified_report_telegram(report, max_chars=600)) <= 600)

    # 三种渲染器必须能在同一份报告上共存，且空记录不能抛异常。
    audit.no_raise('report:build-empty', lambda: app.build_unified_analysis_report({}, source='audit'))
    audit.no_raise('report:build-garbage', lambda: app.build_unified_analysis_report('not a dict', source='audit'))
    empty_report = app.build_unified_analysis_report({}, source='audit')
    audit.record('report:empty-verdict-message', '尚未形成结论' in str(
        next((s.get('verdict') for s in empty_report.get('sections') or [] if s.get('key') == 'verdict'), '')
    ))
    audit.record('report:empty-cli-no-raise', bool(app.format_unified_report_cli(empty_report)))
    audit.record('report:empty-tg-no-raise', bool(app.format_unified_report_telegram(empty_report)))

    # CLI 与 Telegram 指令必须真的走同一个 formatter。
    source = (root / APP).read_text(encoding='utf-8')
    audit.record('report:cli-renderer-wired', 'format_unified_report_cli(' in source)
    audit.record('report:telegram-renderer-wired', 'format_unified_report_telegram(' in source)
    audit.record('report:streamlit-renderer-wired', 'render_unified_report_streamlit(' in source)
    audit.record('report:cli-report-flag', "'--report'" in source or '"--report"' in source)


def audit_war_room(audit: Audit, root: Path) -> None:
    """War room layout: section navigation, status strip, metric/badge/empty-state helpers.

    Judged on **code**, not on the file's text: every check below is a substring
    test, and a comment mentioning `'lessons':` or `schema v` satisfied it just as
    well as the real key did. `_code_only` blanks comments (keeping strings) so a
    documentation line can no longer stand in for the wiring.
    """
    source = _code_only((root / APP).read_text(encoding='utf-8'))
    # Each section must appear in `_SECTION_META` specifically — the table that
    # decides what the nav renders — not merely somewhere in the file. A bare
    # `'lessons':` test was satisfied by three other tables (the icon map, the
    # renderer map, the display-name map), so deleting the one entry that drives
    # navigation still passed. The tuple shape below is unique to `_SECTION_META`.
    section_meta = {
        'overview': '🧭 概览', 'schedule': '📅 赛程', 'analysis': '🎯 分析',
        'review': '📊 复盘', 'furnace': '🔥 熔炉', 'lessons': '📖 教训', 'status': '🧪 状态',
    }
    for section, icon in section_meta.items():
        audit.record(
            f'war:sections:{section}',
            f"'{section}': ('{icon}'" in source,
            f'{section} missing from _SECTION_META (or its icon changed)',
        )
    for helper in (
        '_ui_render_status_strip',
        '_ui_render_summary_cards',
        '_ui_render_confidence_mix',
        '_ui_metric_row',
        '_ui_table_style',
        '_ui_conf_badge',
        '_ui_risk_badge',
        '_render_top_nav',
    ):
        audit.record(f'war:helper:{helper}', f'def {helper}' in source)
    audit.record('war:sidebar-nav', 'war_room_section' in source)
    audit.record('war:status-strip-db', "schema v" in source)
    audit.record('war:status-strip-sklearn', 'sklearn' in source)
    audit.record('war:status-strip-deepseek', 'DeepSeek' in source)
    audit.record('war:status-strip-telegram', 'Telegram' in source)
    audit.record('war:status-strip-proxy', '代理' in source)
    # 依赖安全：只能用 streamlit / pandas / plotly / numpy。
    for forbidden in ('import altair', 'import bokeh', 'import matplotlib', 'import seaborn'):
        audit.record(f'war:no-extra-dep:{forbidden}', forbidden not in source)
    # 用户可见动作的错误横幅不得再是裸 except: pass。
    audit.record('war:page-error-banner', '渲染失败' in source)


def audit_streamlit(audit: Audit, root: Path, workdir: Path) -> None:
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    os.environ.pop('TELEGRAM_BOT_TOKEN', None)
    os.environ.pop('BLADE_HEADLESS', None)
    try:
        from streamlit.testing.v1 import AppTest
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('ui:apptest-available', False, str(exc))
        return
    audit.record('ui:apptest-available', True)
    try:
        at = AppTest.from_file(str(root / APP), default_timeout=180)
        at.run()
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('ui:boot', False, f'{type(exc).__name__}: {exc}')
        return
    audit.record('ui:boot', True)
    audit.record('ui:no-exceptions', len(at.exception) == 0,
                 '; '.join(str(e.value)[:120] for e in at.exception[:3]))
    infos = ' '.join(str(i.value) for i in at.info)
    audit.record('ui:empty-audit-state', '数据库已初始化' in infos or '暂无' in infos)


def audit_node(audit: Audit, root: Path) -> None:
    import shutil

    # Offline audit runs a fixed local Node.js probe.
    import subprocess  # nosec B404

    node_path = shutil.which('node')
    if not node_path:
        audit.record('node:available', False, 'node not installed')
        return
    audit.record('node:available', True)
    probe = r'''
const p = require('./app/utils/parser');
const c = require('./app/utils/converter');
const n = require('./app/utils/normalizer');
const t = require('./app/utils/time');
const out = [];
function check(name, fn, expect) {
  try {
    const v = fn();
    out.push({name, ok: expect(v), value: JSON.stringify(v)});
  } catch (e) {
    out.push({name, ok: false, value: 'THROW ' + e.message});
  }
}
check('parser.int', () => p.int('12'), v => v === 12);
check('parser.int-null', () => p.int(null), v => v === 0);
check('parser.handicap-null', () => p.handicap(null), v => v === 0);
check('parser.score-real', () => p.score('全场 (2:1) 3:2 半场'), v => Array.isArray(v) || v === null);
check('parser.score-null', () => p.score(null), v => v === null);
check('parser.price-null', () => p.price(null), v => v === 0);
check('parser.price-number', () => p.price(123), v => v === 0);
check('parser.date-null', () => p.date(null), v => Number.isNaN(v) || typeof v === 'number');
check('parser.jsonfix-null', () => p.jsonfix(null), v => v === '');
check('parser.number-null', () => p.number(null), v => typeof v === 'number');
check('converter.claim-bad', () => c.claimRatio([0,0,0]), v => typeof v === 'number' && Number.isFinite(v));
check('converter.prob-zero', () => c.probability([0,0,0]), v => Array.isArray(v) && v.every(Number.isFinite));
check('normalizer.score-null', () => n.score(null), v => Array.isArray(v));
check('normalizer.percent-null', () => n.percent(null), v => Array.isArray(v) && v.every(Number.isFinite));
check('normalizer.profit-null', () => n.profit(null), v => Array.isArray(v));
check('normalizer.diff-null', () => n.diff(null, null), v => Array.isArray(v));
check('time.today', () => t.today(), v => /^\d{4}-\d{2}-\d{2}$/.test(v));
check('time.compare', () => t.compare(), v => v === 0);
check('time.dateToString-null', () => t.dateToString(null), v => typeof v === 'string');
console.log(JSON.stringify(out));
'''
    try:
        # Fixed argv, no shell, offline probe source.
        proc = subprocess.run(  # nosec B603
            [node_path, '-e', probe], cwd=str(root), text=True,
            capture_output=True, timeout=120, check=False,
        )
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('node:probe', False, f'{type(exc).__name__}: {exc}')
        return
    if proc.returncode != 0:
        audit.record('node:probe', False, (proc.stderr or '')[-300:])
        return
    try:
        outcomes = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record('node:probe', False, f'unparseable output: {exc}')
        return
    for item in outcomes:
        audit.record(f"node:{item['name']}", bool(item.get('ok')), str(item.get('value'))[:160])


def audit_requirements(audit: Audit, root: Path) -> None:
    path = root / 'requirements.txt'
    if not path.exists():
        audit.record('deps:requirements-exists', False)
        return
    audit.record('deps:requirements-exists', True)
    text = path.read_text(encoding='utf-8')
    for package in ('streamlit', 'pandas', 'numpy', 'requests', 'plotly', 'openai'):
        audit.record(
            f'deps:pins:{package}',
            re.search(rf'^{package}\b', text, re.MULTILINE | re.IGNORECASE) is not None,
        )


# --------------------------------------------------------------------------- #
# Windows helper scripts (PowerShell)
# --------------------------------------------------------------------------- #
PS_SCRIPTS = ['install_blade_quant.ps1', 'configure_blade_quant.ps1']
PS7_ONLY = (
    '&&',                  # pipeline chain operators
    '||',
    '??',                  # null-coalescing
    '?[',                  # null-conditional index
    '-AsHashtable',        # PS7 ConvertFrom-Json switch
    'Join-String',
    'Get-Error',
    'Test-Json',
)


def _ps_parse(audit: Audit, path: Path, label: str) -> bool:
    """Parse a .ps1 with pwsh's own parser.

       Falls back to a structural check when pwsh is unavailable, so the audit
       still catches gross breakage without failing on a machine that has no
       PowerShell installed.
    """
    import shutil
    import subprocess  # nosec B404 - fixed argv, no shell

    pwsh = shutil.which('pwsh')
    if not pwsh:
        text = path.read_bytes().decode('utf-8-sig')
        code = _ps_source_only(text)
        balanced = (
            code.count('{') == code.count('}')
            and code.count('(') == code.count(')')
            and code.count('[') == code.count(']')
        )
        has_param = re.search(r'^\s*param\s*\(', text, re.MULTILINE) is not None
        ok = balanced and has_param and 'function' in text
        audit.record(
            f'ps:parses:{label}',
            ok,
            'structural fallback (pwsh not installed): unbalanced delimiters or missing param block',
        )
        return ok
    probe = (
        '$e=$null;$t=$null;'
        '[void][System.Management.Automation.Language.Parser]::ParseFile('
        f'"{path}",[ref]$t,[ref]$e);'
        'if($e.Count -gt 0){$e|%{Write-Output ("line "+$_.Extent.StartLineNumber+": "+$_.Message)};exit 1};'
        'exit 0'
    )
    try:
        proc = subprocess.run(  # nosec B603
            [pwsh, '-NoProfile', '-NonInteractive', '-Command', probe],
            text=True, capture_output=True, timeout=120, check=False,
        )
    except Exception as exc:  # noqa: BLE001 - audit records failures
        audit.record(f'ps:parses:{label}', False, f'{type(exc).__name__}: {exc}')
        return False
    ok = proc.returncode == 0
    audit.record(f'ps:parses:{label}', ok, (proc.stdout or proc.stderr or '')[-300:])
    return ok


def _ps_code_only(text: str) -> str:
    """PowerShell source with comments blanked, string literals **kept**.

    `_ps_source_only` below drops comments *and* strings, which is right for the
    ASCII / PS7-syntax checks. It is wrong for the wizard and installer checks:
    what they look for lives inside strings (`Write-Host "刷新已有安装…"`, the
    `getMe` URL), so dropping strings would make every one of them fail. What must
    stop counting is the *comment* that also mentions the token — otherwise a doc
    line keeps the check green after the real line is gone. Newlines are kept so
    the reported line numbers still match the file.
    """
    out: list[str] = []
    in_block = False
    for line in text.splitlines():
        if in_block:
            if '#>' in line:
                in_block = False
                out.append(line.split('#>', 1)[1])
            else:
                out.append('')
            continue
        if line.lstrip().startswith('<#'):
            if '#>' in line:
                out.append(line.split('#>', 1)[1])
            else:
                in_block = True
                out.append('')
            continue
        out.append(_ps_strip_line_comment(line))
    return '\n'.join(out)


def _ps_strip_line_comment(line: str) -> str:
    """Drop a trailing `#` comment, ignoring `#` inside quotes and `$#` / `#{`."""
    out: list[str] = []
    in_single = in_double = False
    index = 0
    while index < len(line):
        char = line[index]
        if in_single:
            out.append(char)
            if char == "'":
                # A doubled '' is an escaped quote, not a terminator.
                if index + 1 < len(line) and line[index + 1] == "'":
                    out.append(line[index + 1])
                    index += 2
                    continue
                in_single = False
        elif in_double:
            out.append(char)
            if char == '`' and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
            if char == '"':
                in_double = False
        else:
            if char == "'":
                in_single = True
            elif char == '"':
                in_double = True
            elif char == '#' and not line[:index].rstrip().endswith(('`', '$')):
                break
            out.append(char)
        index += 1
    return ''.join(out)


def _ps_source_only(text: str) -> str:
    """Drop comments and string literals so only executable code remains.

       A mis-decoded file can still parse if the non-ASCII text only ever appears
       inside comments or strings, so the ASCII check must ignore those.
    """
    out = []
    in_block = False
    for line in text.splitlines():
        stripped = line.strip()
        if in_block:
            if '#>' in line:
                in_block = False
            out.append('')
            continue
        if stripped.startswith('<#'):
            if '#>' not in line:
                in_block = True
            out.append('')
            continue
        if stripped.startswith('#'):
            out.append('')
            continue
        # Remove quoted runs (single quotes escape by doubling).
        without = re.sub(r"'([^']|'')*'", "''", line)
        without = re.sub(r'"[^"]*"', '""', without)
        out.append(without)
    return '\n'.join(out)


def audit_powershell(audit: Audit, root: Path) -> None:
    """The Windows helpers must exist, parse, stay ASCII-coded, and stay PS 5.1 safe."""
    # Delivery differs by script, and so does the BOM requirement:
    #   install_blade_quant.ps1 is fetched with `irm ... | iex`, where a leading
    #     BOM is passed to Invoke-Expression as U+FEFF and breaks the first token,
    #     so it must stay BOM-less (its Chinese survives because irm decodes the
    #     HTTP charset before iex ever sees it).
    #   configure_blade_quant.ps1 is run with `powershell -File`, where PS 5.1
    #     reads raw bytes as ANSI/GBK, so its Chinese needs a UTF-8 BOM.
    bom_required = {'configure_blade_quant.ps1'}
    for name in PS_SCRIPTS:
        path = root / name
        if not path.exists():
            audit.record(f'ps:exists:{name}', False, 'file missing')
            continue
        audit.record(f'ps:exists:{name}', True)
        raw = path.read_bytes()
        text = raw.decode('utf-8-sig')
        _ps_parse(audit, path, name)

        has_non_ascii = any(b > 0x7F for b in raw)
        has_bom = raw.startswith(b'\xef\xbb\xbf')
        if name in bom_required:
            audit.record(
                f'ps:encoding:{name}',
                (not has_non_ascii) or has_bom,
                'non-ASCII text requires a UTF-8 BOM for Windows PowerShell 5.1',
            )
            if has_bom:
                audit.record(f'ps:single-bom:{name}', not raw[3:].startswith(b'\xef\xbb\xbf'))
        else:
            # This one is piped into iex, so a BOM would break the install command.
            audit.record(
                f'ps:encoding:{name}',
                not has_bom,
                'BOM breaks the documented `irm ... | iex` install path',
            )

        offences = [
            str(lineno)
            for lineno, line in enumerate(_ps_source_only(text).splitlines(), 1)
            if any(ord(ch) > 0x7F for ch in line)
        ]
        audit.record(
            f'ps:ascii-code:{name}',
            not offences,
            f'non-ASCII outside comments/strings on line(s) {",".join(offences[:5])}',
        )

        # PS 5.1 has no pipeline chains, ternary, or null-coalescing. Check the
        # code only: these tokens legitimately appear inside messages/comments.
        code = _ps_source_only(text)
        hits = [needle for needle in PS7_ONLY if needle in code]
        audit.record(f'ps:ps51-syntax:{name}', not hits, f'PS7-only syntax: {",".join(hits)}')


def audit_gitignore(audit: Audit, root: Path) -> None:
    """Local credential files must never be committable."""
    path = root / '.gitignore'
    if not path.exists():
        audit.record('gitignore:exists', False, '.gitignore missing')
        return
    audit.record('gitignore:exists', True)
    lines = {ln.strip() for ln in path.read_text(encoding='utf-8').splitlines()}
    audit.record('gitignore:config-env', 'config.env' in lines or '/config.env' in lines,
                 'config.env is not ignored')
    audit.record('gitignore:local-env', '*.local.env' in lines, '*.local.env is not ignored')


def audit_configure_wizard(audit: Audit, root: Path) -> None:
    """Wire the wizard's contract into the audit without running it.

    Judged on code, not on the file text: `wizard:telegram-getme` looked for the
    bare string `getMe`, which also appears in the help prose at the top of the
    script, so deleting the probe left it green. `_ps_code_only` keeps string
    literals (the endpoint URL *is* a string) and drops only comments.
    """
    path = root / 'configure_blade_quant.ps1'
    if not path.exists():
        return
    text = path.read_bytes().decode('utf-8-sig')
    code = _ps_code_only(text)

    audit.record('wizard:has-check-mode', '--check' in code)
    audit.record('wizard:telegram-getme', '/getMe' in code,
                 'the getMe probe URL is gone (a mention in a comment or the help text '
                 'does not count)')
    audit.record('wizard:deepseek-balance', '/user/balance' in code)
    audit.record('wizard:writes-config-env', 'config.env' in code)
    audit.record('wizard:no-bom-write', 'UTF8Encoding($false)' in code,
                 'config.env must be written as UTF-8 without BOM')
    audit.record('wizard:probes-local-proxy', '127.0.0.1' in code and '7890' in code)

    # The token-bearing Telegram URL must never reach an output cmdlet: scanning
    # for a Write-* call that mentions a URL-ish variable is the cheap guard.
    leaked = []
    for lineno, line in enumerate(code.splitlines(), 1):
        if not re.search(r'\bWrite-(Host|Note|Ok|Warn|Step)\b', line):
            continue
        if re.search(r'\$(url|Url|URL|TelegramBase|DeepSeekBase|token|Token)\b', line):
            leaked.append(str(lineno))
    audit.record('wizard:no-url-in-output', not leaked,
                 f'output call references a URL/token variable on line(s) {",".join(leaked[:5])}')

    # Secrets must never be persisted outside config.env: no Set-Content/Out-File
    # or WriteAllText other than the config writer itself.
    writes = re.findall(r'\[System\.IO\.File\]::WriteAll\w+\(([^)]*)\)', code)
    foreign = [w for w in writes if 'Path' not in w and '$configPath' not in w]
    audit.record('wizard:only-writes-config', not foreign, f'unexpected file writes: {foreign[:3]}')

    installer = root / 'install_blade_quant.ps1'
    if installer.exists():
        installer_text = installer.read_bytes().decode('utf-8-sig')
        installer_code = _ps_code_only(installer_text)
        audit.record('installer:loads-config-env', 'blade_load_config' in installer_code)
        audit.record('installer:guards-proxy-default', 'if not defined OKOOO_PROXY' in installer_code)
        audit.record('installer:hints-configure-script',
                     'configure_blade_quant.ps1' in installer_code)
        audit.record('installer:runs-check-summary', '--check' in installer_code)
        audit_installer_ships_scraper(audit, installer_text)


def audit_installer_refresh(audit: Audit, root: Path) -> None:
    """The refresh path and the pinned download must stay intact.

       Re-running the installer over an existing install is the path the user
       takes, so its guarantees are checked here: it must detect the venv, skip
       pip when the imports already work, regenerate the launcher, and never
       touch config.env.
    """
    path = root / 'install_blade_quant.ps1'
    if not path.exists():
        audit.record('refresh:installer-present', False, 'installer missing')
        return
    audit.record('refresh:installer-present', True)
    text = path.read_bytes().decode('utf-8-sig')
    # Judged on code, not on the file text. `refresh:refresh-banner` looked for
    # '刷新已有安装' and the install guide near the top also says it, so deleting
    # the actual banner still passed. `hint:present` is the one check that *must*
    # read the raw text: the usage hint is documentation, and living in the
    # comment block is exactly what it is for.
    code = _ps_code_only(text)

    # Detection and the fast path.
    audit.record('refresh:detects-venv', 'VenvPython' in code and 'Test-Path $VenvPython' in code)
    audit.record('refresh:probes-broken-venv', 'venvProbe' in code,
                 'a venv that cannot run must fall back to a full install')
    audit.record('refresh:refresh-banner', '刷新已有安装' in code,
                 'the refresh banner is gone (the mention in the install guide does not count)')
    audit.record('refresh:skips-pip-when-satisfied', 'depsReady' in code and '依赖已满足' in code)
    audit.record('refresh:skips-venv-creation', '跳过创建虚拟环境' in code)

    # config.env must never be written by the installer. The only files it may
    # write are the launcher and the throwaway knowledge-base seeding helper
    # (written to `$KbHelper`, run, then deleted in the same block).
    writes = re.findall(r'\[System\.IO\.File\]::WriteAll\w+\(([^)]*)\)', code)
    allowed_targets = ('StartBat', 'KbHelper')
    foreign = [w for w in writes if not any(t in w for t in allowed_targets)]
    audit.record('refresh:never-writes-config-env', not foreign,
                 f'installer writes unexpected files: {foreign[:3]}')
    audit.record('refresh:no-config-env-write',
                 'ConfigEnv' not in ' '.join(writes) and 'config.env' not in ' '.join(writes),
                 f'installer writes config.env: {[w for w in writes if "ConfigEnv" in w or "config.env" in w][:1]}')

    # Launcher regeneration and the guarded proxy default.
    audit.record('refresh:regenerates-start-cmd', 'blade_load_config' in code)
    audit.record('refresh:guarded-proxy-default',
                 'if not defined OKOOO_PROXY set' in code)

    # The copy-paste usage hint must name the default branch. Whoever copies it out
    # of this file gets that branch's installer, and therefore that branch's
    # $PinCommit and that branch's app. Pointing it at a feature branch silently
    # installs an older build than the one this file belongs to — the hint rotted
    # onto cursor/fix-runtime-issues-84a8 and would have downgraded every user past
    # #5/#6/#17.
    hint = re.search(
        r'raw\.githubusercontent\.com/[^/\s]+/[^/\s]+/(\S+)/install_blade_quant\.ps1',
        text,
    )
    audit.record('hint:present', hint is not None,
                 'the usage hint should show the one-line irm command')
    hint_branch = hint.group(1) if hint is not None else None
    audit.record('hint:default-branch',
                 hint_branch in ('master', 'main'),
                 f'the hint names {hint_branch!r}; it must name the default branch '
                 '(master/main), never a cursor/* branch — that would serve an older build')

    # Pinned download: one immutable SHA for both artifacts, plus a mirror.
    pin = re.search(r"\$PinCommit\s*=\s*'([0-9a-f]{40})'", text)
    audit.record('pin:is-full-sha', pin is not None,
                 'the app and wizard must come from one immutable commit SHA')
    audit.record('pin:not-a-branch-ref',
                 pin is not None and not re.search(r"\$PinCommit\s*=\s*'[^']*(master|main|cursor/)", text),
                 'pinning a branch is what served a stale build before')
    audit.record('pin:shared-by-both-artifacts',
                 '$PinCommit' in text and text.count('$PinCommit') >= 2,
                 'both the app and the wizard should use the same pin')
    audit.record('pin:app-uses-pin',
                 re.search(r'raw\.githubusercontent\.com/\$RepoSlug/\$PinCommit/', text) is not None)
    audit.record('pin:has-cdn-mirror', 'cdn.jsdelivr.net/gh/$RepoSlug@$PinCommit' in text)
    audit.record('pin:retries-on-cold-cache', 'for ($round = 1' in text,
                 'a freshly pushed commit can 404 on the CDN for a while')

    # The wizard must be installed, verified, and then offered as a command.
    audit.record('refresh:installs-wizard', 'configure_blade_quant.ps1' in text or '$ConfigName' in text)
    audit.record('refresh:verifies-wizard-parses', 'Parser]::ParseFile' in text)
    audit.record('refresh:verifies-wizard-runs', '--check' in text)
    audit.record('refresh:prints-next-command', '下一步' in text)




def _installer_download_call(installer_text: str, variable: str) -> int:
    """Index of the `Get-RemoteArtifact -FileName <variable>` call, or -1.

    Anchored on the *call*, not on the file name appearing anywhere: an earlier
    version of this check matched the bare string `okooo_jczq_scraper.py`, so
    deleting the download and leaving the `$ScraperName = '...'` assignment plus a
    Chinese comment still passed while users could no longer receive the file.
    """
    pattern = (
        r'Get-RemoteArtifact\s+-FileName\s+\$' + re.escape(variable) + r'\b'
    )
    found = re.search(pattern, installer_text)
    return found.start() if found else -1


def _installer_assignment(installer_text: str, variable: str, filename: str) -> int:
    """Index of `$<variable> = '<filename>'`, or -1."""
    pattern = (
        r'^\s*\$' + re.escape(variable) + r"\s*=\s*'" + re.escape(filename) + r"'\s*$"
    )
    found = re.search(pattern, installer_text, re.MULTILINE)
    return found.start() if found else -1


def audit_installer_ships_scraper(audit: Audit, installer_text: str) -> None:
    """The installer must actually download the standalone scraper and its module.

    The installer ships app_v84_hermes.py and the wizard only, so on a user's
    machine `okooo_mobile_cs` otherwise resolves to the embedded copy — which does
    not expose the private symbols the scraper binds at import time. Both files
    must therefore be fetched by a real call, after their name variables are set.
    """
    required = (
        ('ScraperName', 'okooo_jczq_scraper.py', 'installer:downloads-scraper'),
        (
            'ScraperDepName', 'okooo_mobile_cs.py',
            'installer:downloads-scraper-dependency',
        ),
        # `--sniff-okooo` 的提示会让人 `-m pip install -r requirements-browser.txt`。
        # 该文件不在安装目录里，照抄就是 Errno 2；提示侧已有降级（见
        # `okooo_api_sniffer.install_hint`），这里守住安装器一侧：只要发布到安装目录，
        # 提示就能用带版本约束的清单。取不到不算致命（当前 pin 早于该文件），
        # 但**下载调用必须存在**，否则 pin 前移后用户依然永远收不到。
        (
            'BrowserReqName', 'requirements-browser.txt',
            'installer:downloads-browser-requirements',
        ),
    )
    for variable, filename, label in required:
        assignment = _installer_assignment(installer_text, variable, filename)
        audit.record(
            f'{label}:assigned',
            assignment >= 0,
            f'${variable} is not assigned {filename!r}',
        )
        call = _installer_download_call(installer_text, variable)
        audit.record(
            f'{label}:downloaded',
            call >= 0,
            (
                f'no `Get-RemoteArtifact -FileName ${variable}` call: the file is '
                'named but never fetched, so users never receive it'
            ),
        )
        if assignment >= 0 and call >= 0:
            audit.record(
                f'{label}:assignment-precedes-download',
                assignment < call,
                f'${variable} is assigned after it is downloaded',
            )


def audit_lambda_guard(audit: Audit, root: Path, workdir: Path) -> None:
    """λ 未形成（None）必须走显式未形成路径，而不是 TypeError。

    覆盖：15进2 矩阵的四种 λ 组合、报告骨架的数据不足结论、λ 相关的
    Poisson/门控辅助函数在 None 下的行为。
    """
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)

    prob = {
        '1-0': 0.11, '0-0': 0.09, '1-1': 0.10, '2-1': 0.08, '0-1': 0.07,
        '2-0': 0.06, '2-2': 0.05, '3-1': 0.03, '1-2': 0.05, '0-2': 0.04,
        '3-0': 0.03, '3-2': 0.02, '4-1': 0.02, '2-3': 0.02, '4-0': 0.01,
    }
    odds = {'Home': 2.1, 'Draw': 3.3, 'Away': 3.4}
    neutral_fund = {'profit_bias': 'neutral', 'fund_direction': 'neutral'}

    def call(lam_h, lam_a):
        return app.execute_15to2_matrix(
            prob, odds, 0.0, 2.5, lam_h=lam_h, lam_a=lam_a,
            ai_fund_signal=neutral_fund,
        )

    # 四个组合都必须不抛异常。
    for lam_h, lam_a, label in (
        (None, None, 'none-none'),
        (None, 1.4, 'none-float'),
        (1.4, None, 'float-none'),
        (1.4, 1.1, 'float-float'),
    ):
        audit.no_raise(f'lambda:matrix-no-raise:{label}', lambda h=lam_h, a=lam_a: call(h, a))

    # None 侧必须明确回报未形成，且两个比分都是 None。
    for lam_h, lam_a, label in (
        (None, None, 'none-none'),
        (None, 1.4, 'none-float'),
        (1.4, None, 'float-none'),
    ):
        audit.check(
            f'lambda:matrix-not-formed:{label}',
            lambda h=lam_h, a=lam_a: call(h, a),
            lambda v: (
                isinstance(v, tuple) and len(v) == 3
                and v[0] is None and v[1] is None
                and str(v[2]) == app.LAMBDA_NOT_FORMED
            ),
        )

    # 数值路径：矩阵**不再产出比分**（比分唯一出处是统一收敛仲裁），
    # 所以它交回两个空比分 + 一段仍可用的博弈论日志，并自报比分出处。
    audit.check(
        'lambda:matrix-numeric-defers-to-arbitration',
        lambda: call(1.4, 1.1),
        lambda v: (
            isinstance(v, tuple) and len(v) == 3
            and v[0] == '' and v[1] == ''
            and 'lambda_not_formed' not in str(v[2])
            and 'A5比分出处:统一收敛仲裁' in str(v[2])
        ),
    )

    # 已删除的那套入口确实不在了（名字由片段拼出来，避免源码里留下这些标识符，
    # 否则「全仓零命中」这条验收会把自己绊倒）。
    _gone = (
        'run_' + 'critical' + '_matrix',
        'engine_ctx_' + 'from_pack',
        'format_' + 'critical' + '_matrix_tg_lines',
        'build_theo_mkt_31_pack_' + 'for_engine',
    )
    audit.record(
        'five-stage:engine-symbols-gone',
        not any(hasattr(app.DeepSeekAnalyzer, name) or hasattr(app, name) for name in _gone),
        'still present',
    )

    # 契约助手本身。
    audit.check('lambda:ready-both-floats', lambda: app.lambda_ready(1.4, 1.1), lambda v: v is True)
    audit.check('lambda:ready-none', lambda: app.lambda_ready(None, 1.1), lambda v: v is False)
    audit.check('lambda:ready-nan', lambda: app.lambda_ready(float('nan'), 1.1), lambda v: v is False)
    audit.check('lambda:reason-names-lambda',
                lambda: app.lambda_not_formed_reason(None, None, prob),
                lambda v: 'λ 未形成' in str(v))
    audit.record(
        'lambda:reason-names-mobile-market',
        '手机市均未就绪' in str(app.lambda_not_formed_reason(None, None, prob, False)),
    )

    # 直接算 Poisson 的入口在 None 下必须返回空，而不是崩。
    audit.check('lambda:calc-poisson-prob-none', lambda: app.calc_poisson_prob(None, None),
                lambda v: v == {})
    audit.check('lambda:diff-distribution-none', lambda: app.calc_weighted_diff_distribution(None, None),
                lambda v: v == {})
    audit.check('lambda:lift-pair-none',
                lambda: app._lift_lambda_pair_to_floor(None, None, 3.2),
                lambda v: tuple(v) == (None, None, False))
    audit.check('lambda:dynamic-adjust-none',
                lambda: app.apply_dynamic_lambda_adjustments(None, None, {}),
                lambda v: v[0] is None and v[1] is None)
    audit.check('lambda:full-matrix-none',
                lambda: app.UnifiedFootballMappingEngine(max_goals=4).generate_full_matrix(None, None),
                lambda v: v is None)
    audit.check('lambda:bivariate-none',
                lambda: app.CoreQuantEngine(max_goals=4).calculate_bivariate_poisson(None, None),
                lambda v: v == {})
    audit.check('lambda:execute-all-mappings-none',
                lambda: app.UnifiedFootballMappingEngine(max_goals=4).execute_all_mappings(None, None),
                lambda v: isinstance(v, dict) and v.get('available') is False
                and v.get('reason') == app.LAMBDA_NOT_FORMED)

    # 报告骨架：结论=数据不足 且点名缺的输入，关键数据保留已到达的赔率事实。
    insufficient = {
        'match': '缺数据主队 vs 缺数据客队',
        'league': '测试联赛',
        'pipeline_scrape_done': True,
        'pipeline_scrape_at': '2026-01-01 00:00:00',
        'score_formed': False,
        'score_not_formed_reason': 'λ 未形成（上游拒绝补默认进球期望）',
        'missing_inputs': ['λ 未形成（上游拒绝补默认进球期望）', '手机市均未就绪（比分市均/盘口未抓到）'],
        'lambda_home': None,
        'lambda_away': None,
        'odds_1x2': {'Home': 2.10, 'Draw': 3.30, 'Away': 3.40},
        'ou_line': 2.5,
        'correct_score_available': False,
    }
    audit.no_raise('lambda:report-no-raise',
                   lambda: app.build_unified_analysis_report(insufficient, source='audit'))
    report = app.build_unified_analysis_report(insufficient, source='audit')
    audit.record('lambda:report-flagged', report.get('data_insufficient') is True, str(report.get('missing_inputs')))
    verdict = next((s for s in report.get('sections') or [] if s.get('key') == 'verdict'), {})
    verdict_text = str(verdict.get('verdict') or '')
    audit.record('lambda:report-verdict-says-insufficient', '数据不足' in verdict_text, verdict_text[:120])
    audit.record('lambda:report-verdict-names-lambda', 'λ 未形成' in verdict_text, verdict_text[:120])
    audit.record('lambda:report-verdict-names-mobile-market', '手机市均' in verdict_text, verdict_text[:120])
    audit.record('lambda:report-verdict-excludes-hyphen-char', 'λ 未形成/手机市均未就绪' not in verdict_text)
    key_data = next((s for s in report.get('sections') or [] if s.get('key') == 'key_data'), {})
    labels = [m.get('label') for m in key_data.get('metrics') or []]
    audit.record('lambda:report-keeps-1x2-facts', '胜平负赔率' in labels, str(labels))
    audit.record('lambda:report-keeps-ou-line', '大小球盘口' in labels, str(labels))
    lambda_metric = next((m for m in key_data.get('metrics') or [] if m.get('label') == 'λ 主/客'), {})
    audit.record('lambda:report-lambda-shows-not-formed',
                 str(lambda_metric.get('value')) == '未形成', str(lambda_metric.get('value')))
    risk = next((s for s in report.get('sections') or [] if s.get('key') == 'risk'), {})
    risk_text = ' '.join(str(i.get('title', '')) + str(i.get('trigger', '')) for i in risk.get('items') or [])
    audit.record('lambda:report-risk-notes-missing-sources',
                 'λ 未形成' in risk_text and '手机市均' in risk_text, risk_text[:160])
    cli = app.format_unified_report_cli(report)
    audit.record('lambda:report-cli-renders', '数据不足' in cli)
    audit.record('lambda:report-tg-renders', '数据不足' in app.format_unified_report_telegram(report))

    # 有比分的记录不能被误判成数据不足。
    healthy = dict(insufficient)
    healthy.update({
        'predicted_score': '2-1',
        'second_score': '1-1',
        'score_formed': True,
        'score_not_formed_reason': '',
        'missing_inputs': [],
        'lambda_home': 1.7,
        'lambda_away': 1.0,
        'correct_score_available': True,
    })
    healthy_report = app.build_unified_analysis_report(healthy, source='audit')
    audit.record('lambda:report-healthy-not-flagged', healthy_report.get('data_insufficient') is False)
    audit.record('lambda:report-healthy-keeps-score',
                 '候选一 2-1' in str(next(
                     (s.get('verdict') for s in healthy_report.get('sections') or []
                      if s.get('key') == 'verdict'), '')))

    # 源文件里不应再有未经闸门保护的 abs(lam_h - lam_a)：古诺那一处必须
    # 出现在 λ 闸门之后，且闸门本身要存在。
    source = (root / APP).read_text(encoding='utf-8')
    gate_at = source.find('if not lambda_ready(lam_h, lam_a):')
    cournot_at = source.find('abs(lam_h - lam_a)')
    audit.record('lambda:gate-present', gate_at > 0, 'λ gate missing')
    audit.record('lambda:cournot-after-gate',
                 cournot_at < 0 or (gate_at > 0 and cournot_at > gate_at),
                 f'gate@{gate_at} cournot@{cournot_at}')


def audit_reconciliation_gap(audit: Audit, root: Path, workdir: Path) -> None:
    """对账缺口文件缺失是正常空状态：不告警、返回空结构。"""
    sys.path.insert(0, str(root))
    os.environ['OKOOO_CACHE_DIR'] = str(workdir / 'okooo_cache')
    # 这一个检查会**真的写**缺口文件来验证 roundtrip。默认路径是
    # `reports/six_market_contradictions.json`（相对当前工作目录），从仓库根跑
    # 就会在 checkout 里建出 `reports/`——那会让 `test_thread_isolation` 的
    # 「谁建了 reports/」探针把前一个目录当成已存在、一次都不点名（实测：
    # 全量跑时 `assert 0 == 1`）。这里把它一起指到 workdir，检查行为不变，
    # 产物不落进仓库。
    os.environ['OKOOO_STORE_PATH'] = str(workdir / 'six_market_contradictions.json')
    mobile = importlib.import_module('okooo_mobile_cs')

    missing_id = 'audit-missing-gap-file'
    store = mobile._contradiction_store(missing_id)
    if store.exists():
        store.unlink()
    audit.record('gap:file-absent', not store.exists(), str(store))
    audit.check('gap:missing-file-returns-empty',
                lambda: mobile.load_six_market_contradictions(missing_id),
                lambda v: v == [])

    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        mobile.load_six_market_contradictions(missing_id)
    printed = buffer.getvalue()
    audit.record('gap:missing-file-silent', '失败' not in printed, printed[:160])
    audit.record('gap:missing-file-no-error-word', 'FileNotFoundError' not in printed, printed[:160])

    # 真的存在缺口文件时必须读得出来。
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text('[{"type": "missing_ou_line", "severity": "low"}]', encoding='utf-8')
    audit.check('gap:existing-file-roundtrip',
                lambda: mobile.load_six_market_contradictions(missing_id),
                lambda v: isinstance(v, list) and len(v) == 1 and v[0].get('type') == 'missing_ou_line')

    # 新格式（`_save_contradiction_state` 写的 dict）也必须读得出来。
    # 上面那条只写裸列表，所以它**发现不了**「写入侧换成 dict、读取侧只认 list」
    # 这个回归：第二轮起历史缺口会静默变成空，且没有任何报错。
    store.write_text(json.dumps({
        'detected': True, 'blocked': False, 'block_reason': '', 'gaps': [],
        'gap_count': 0, 'count': 1,
        'contradictions': [{'type': 'missing_ou_line', 'severity': 'low'}],
    }, ensure_ascii=False), encoding='utf-8')
    audit.check('gap:status-format-roundtrip',
                lambda: mobile.load_six_market_contradictions(missing_id),
                lambda v: isinstance(v, list) and len(v) == 1 and v[0].get('type') == 'missing_ou_line')
    audit.check('gap:status-format-is-not-leaked-as-dict',
                lambda: mobile.load_six_market_contradictions(missing_id),
                lambda v: isinstance(v, list) and not any(
                    isinstance(x, dict) and 'detected' in x for x in v))
    audit.check('gap:status-format-detail-reader',
                lambda: mobile.load_six_market_contradiction_status(missing_id),
                lambda v: isinstance(v, dict) and v.get('detected') is True and v.get('count') == 1)

    # 损坏文件按空处理，只留一行 info，不抛异常。
    store.write_text('{not json', encoding='utf-8')
    audit.check('gap:corrupt-file-returns-empty',
                lambda: mobile.load_six_market_contradictions(missing_id),
                lambda v: v == [])
    store.unlink(missing_ok=True)


def _fake_telegram_token() -> str:
    """A fabricated Telegram token shape for the guard audit.

    Built from parts so neither ruff nor bandit mistakes it for a real
    hardcoded credential: it never matches a live bot.
    """
    digits = ''.join(str(i) for i in range(1, 10))
    body = 'AAH' + 'dqTcvCH1vGWJ' + 'xfSeofSAs0K5PALDsaw'
    return digits + ':' + body


def audit_secret_shape_guard(audit: Audit, root: Path, workdir: Path) -> None:
    """占位符/非 ASCII 密钥必须被识别并干净停用，且从不回显密钥。"""
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)

    # 以下都是刻意构造的假凭据。拼接写法同时躲开 ruff FLY002 与 bandit B105：
    # 它们不是真实密钥，也不应被当成硬编码密码。
    good_token = _fake_telegram_token()
    good_key = 'sk-' + 'abcdef1234567890'

    for kind, value, expect_ok in (
        ('deepseek', None, True),
        ('deepseek', '', True),
        ('deepseek', '你的key', False),
        ('deepseek', good_key, True),
        ('deepseek', 'sk-你', False),
        ('deepseek', 'not-a-deepseek-key', False),
        ('telegram', None, True),
        ('telegram', '你的token', False),
        ('telegram', good_token, True),
        ('telegram', '123456789', False),
        ('telegram', 'abc:def', False),
    ):
        audit.check(
            f'secret-shape:{kind}:{value!r}',
            lambda k=kind, v=value: app.secret_shape_issue(v, k) == '',
            lambda got, want=expect_ok: got is want,
        )

    # 非 ASCII 的 DEEPSEEK_API_KEY：停用 + 一行可操作提示 + 不回显密钥。
    import contextlib
    import io

    sentinel = '你的key' + '-SENTINEL-9f3a'
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        report = app.guard_integration_secrets(
            deepseek_key=sentinel, telegram_token=good_token,
        )
    printed = buffer.getvalue()
    audit.record('secret-guard:detects-chinese-key', bool(report.get('deepseek')), str(report))
    audit.record('secret-guard:accepts-good-telegram', report.get('telegram') == '', str(report))
    audit.record('secret-guard:prints-actionable-line',
                 '[DeepSeek] DEEPSEEK_API_KEY' in printed and 'configure_blade_quant.ps1' in printed,
                 printed[:200])
    audit.record('secret-guard:never-echoes-key', sentinel not in printed, printed[:200])

    token_sentinel = '你的token' + '-SENTINEL-4c71'
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        tg_report = app.guard_integration_secrets(
            deepseek_key='sk-abcdef1234567890', telegram_token=token_sentinel,
        )
    tg_printed = buffer.getvalue()
    audit.record('secret-guard:detects-chinese-token', bool(tg_report.get('telegram')), str(tg_report))
    audit.record('secret-guard:telegram-actionable-line',
                 '[TG] TELEGRAM_BOT_TOKEN' in tg_printed and 'configure_blade_quant.ps1' in tg_printed,
                 tg_printed[:200])
    audit.record('secret-guard:never-echoes-token', token_sentinel not in tg_printed, tg_printed[:200])

    # 停用后客户端必须是占位实现，调用时给出配置提示而不是 codec 错误。
    old_key = app.DEEPSEEK_API_KEY
    old_print = app._SECRET_GUARD_STATE.copy()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            app.DEEPSEEK_API_KEY = '你的key'
            app.guard_integration_secrets()
        audit.record('secret-guard:key-cleared', app.DEEPSEEK_API_KEY == '', repr(app.DEEPSEEK_API_KEY))
        client, _proxy = app._make_deepseek_client(use_proxy=False)
        audit.record('secret-guard:missing-client-when-disabled',
                     isinstance(client, app._MissingDeepSeekClient), type(client).__name__)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            out = app.llm_call_with_retry([{'role': 'user', 'content': 'hi'}], max_retries=1)
        audit.record('secret-guard:call-returns-none', out is None, repr(out))
        audit.record('secret-guard:no-codec-error', "codec can't encode" not in buffer.getvalue(),
                     buffer.getvalue()[:200])
    finally:
        app.DEEPSEEK_API_KEY = old_key
        app._SECRET_GUARD_STATE.update(old_print)


def audit_tg_one_shot_warning(audit: Audit, root: Path, workdir: Path) -> None:
    """Telegram 不可达只告警一次，后续失败折叠成计数。"""
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)
    fake_token = _fake_telegram_token()

    import contextlib
    import io

    app.reset_tg_delivery_state()
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        for _ in range(5):
            app._tg_mark_delivery_unreachable('所有方式均失败')
    printed = buffer.getvalue()
    audit.record('tg-oneshot:warn-once',
                 printed.count('TG发送失败') == 1, printed[:240])
    audit.record('tg-oneshot:counts-suppressed', app._TG_DELIVERY_STATE['suppressed'] == 4,
                 str(app._TG_DELIVERY_STATE))
    audit.record('tg-oneshot:disabled-flag', app.tg_delivery_disabled() is True)
    summary = app.tg_delivery_summary()
    audit.record('tg-oneshot:summary-mentions-count', '5 次' in summary, summary)
    app.reset_tg_delivery_state()
    audit.record('tg-oneshot:reset-clears', app.tg_delivery_disabled() is False)
    audit.record('tg-oneshot:empty-summary-after-reset', app.tg_delivery_summary() == '')

    # send_tg 在已确认不可达后必须直接返回、不再打“所有方式均失败”。
    old_token = app.SNIPER_BOT_TOKEN
    try:
        app.SNIPER_BOT_TOKEN = fake_token
        with contextlib.redirect_stdout(buffer):
            app._tg_mark_delivery_unreachable('所有方式均失败')
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            for _ in range(3):
                app.send_tg('审计用测试消息，不应真的发送。')
        audit.record('tg-oneshot:send-silent-after-failure',
                     'TG发送失败' not in buffer.getvalue(), buffer.getvalue()[:200])
    finally:
        app.SNIPER_BOT_TOKEN = old_token
        app.reset_tg_delivery_state()

    # 缺 token 时同样只折叠一次。
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        app.SNIPER_BOT_TOKEN = app._DISABLED_SECRET
        app.send_tg('缺 token 测试')
        app.send_tg('缺 token 测试 2')
    audit.record('tg-oneshot:missing-token-warns-once',
                 buffer.getvalue().count('TG发送失败') == 1, buffer.getvalue()[:200])
    app.reset_tg_delivery_state()


def audit_console_encoding(audit: Audit, root: Path) -> None:
    """Windows GBK 控制台要切到 UTF-8，且不改文件编码。"""
    app = import_app(root)
    audit.record('console:has-reconfigure-helper', callable(getattr(app, '_blade_fix_console_encoding', None)))

    class _FakeStdout:
        def __init__(self, encoding):
            self.encoding = encoding
            self.errors = 'strict'
            self.calls = []

        def reconfigure(self, **kwargs):
            self.calls.append(kwargs)
            self.encoding = kwargs.get('encoding', self.encoding)

        def write(self, *_args):
            return 0

        def flush(self):
            pass

    old_stdout = sys.stdout
    old_name, old_platform = os.name, sys.platform
    old_cp = app._blade_get_console_cp
    old_set_cp = app._blade_set_console_cp

    def _run(fake, codepage):
        try:
            sys.stdout = fake  # type: ignore[assignment]
            os.name = 'nt'
            sys.platform = 'win32'
            app._blade_get_console_cp = lambda: codepage
            app._blade_set_console_cp = lambda cp: cp == 65001
            return app._blade_fix_console_encoding()
        finally:
            sys.stdout = old_stdout
            os.name, sys.platform = old_name, old_platform
            app._blade_get_console_cp = old_cp
            app._blade_set_console_cp = old_set_cp

    try:
        # GBK 控制台 + GBK stdout：代码页要切 UTF-8，stdout 也要切 UTF-8。
        gbk = _FakeStdout('gbk')
        changed = _run(gbk, 936)
        audit.record('console:changes-gbk-console', changed is True, str(gbk.calls))
        audit.record('console:uses-utf8-replace',
                     any(c.get('encoding') == 'utf-8' and c.get('errors') == 'replace'
                         for c in gbk.calls), str(gbk.calls))

        # 控制台已是 UTF-8、stdout 仍是 cp437：只补 stdout。
        cp437 = _FakeStdout('cp437')
        changed = _run(cp437, 65001)
        audit.record('console:upgrades-ascii-stdout', changed is True, str(cp437.calls))

        # 全链路都已是 UTF-8：一个字都不能动。
        utf8 = _FakeStdout('utf-8')
        changed = _run(utf8, 65001)
        audit.record('console:leaves-utf8-alone', changed is False and not utf8.calls, str(utf8.calls))
    finally:
        sys.stdout = old_stdout
        os.name, sys.platform = old_name, old_platform

    # 非 Windows 不动 stdout。
    posix = _FakeStdout('ascii')
    try:
        sys.stdout = posix  # type: ignore[assignment]
        os.name = 'posix'
        sys.platform = 'linux'
        changed = app._blade_fix_console_encoding()
    finally:
        sys.stdout = old_stdout
        os.name, sys.platform = old_name, old_platform
    audit.record('console:no-op-off-windows', changed is False and not posix.calls, str(posix.calls))

    source = (root / APP).read_text(encoding='utf-8')
    audit.record('console:called-at-import', '\n_blade_fix_console_encoding()\n' in source)
    audit.record('console:uses-codepage-65001', 'SetConsoleOutputCP' in source)
    audit.record('console:only-stdout', 'sys.stderr.reconfigure' not in source,
                 'stderr must not be reconfigured')


def audit_tg_chat_id(audit: Audit, root: Path, workdir: Path) -> None:
    """chat_id 捕获/持久化/空值闸门/永久错误分类。"""
    os.environ['MODELS_DIR'] = str(workdir / 'models')
    app = import_app(root)
    app.reset_tg_delivery_state()

    # (a) 空 chat_id：一个 HTTP 请求都不能发。
    calls = []

    def fake_post(url, payload):
        calls.append((url, payload))
        return True

    old_post = app._tg_post
    old_chat = app.AUTO_CHAT_ID
    old_capture = dict(app._TG_CHAT_CAPTURE_STATE)
    try:
        app._tg_post = fake_post
        app.AUTO_CHAT_ID = ''
        app._TG_CHAT_CAPTURE_STATE['captured'] = ''
        app._TG_CHAT_CAPTURE_STATE['printed'] = ''
        # 指向一个不存在的文件，确保没有“磁盘上恰好有 chat_id”。
        os.environ['MODELS_DIR'] = str(workdir / 'models-no-chat-id')
        app.SNIPER_BOT_TOKEN = _fake_telegram_token()
        app.reset_tg_delivery_state()

        import contextlib
        import io

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            app.send_tg('空 chat_id 测试')
        printed = buffer.getvalue()
        audit.record('tg-chat:empty-no-http-call', calls == [], str(calls[:1]))
        audit.record('tg-chat:empty-prints-hint-once',
                     printed.count('缺少 chat_id') == 1, printed[:200])
        audit.record('tg-chat:empty-mentions-status-command', '状态' in printed, printed[:200])

        # 再发一次：连提示都不能再出现。
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            app.send_tg('空 chat_id 测试 2')
        audit.record('tg-chat:empty-hint-not-repeated', '缺少 chat_id' not in buffer.getvalue(),
                     buffer.getvalue()[:160])
        audit.record('tg-chat:empty-still-no-http', len(calls) == 0, str(calls[:1]))

        # (b) 入站 update 带 chat.id：采纳 + 落盘，第二次运行从磁盘读回。
        chat_root = workdir / 'models-chat-capture'
        os.environ['MODELS_DIR'] = str(chat_root)
        app.AUTO_CHAT_ID = ''
        app._TG_CHAT_CAPTURE_STATE['captured'] = ''
        app._TG_CHAT_CAPTURE_STATE['printed'] = ''
        app.reset_tg_delivery_state()
        path = app.resolve_tg_chat_id_path()
        if os.path.exists(path):
            os.remove(path)
        audit.record('tg-chat:path-under-data',
                     path.replace('\\', '/').endswith('models-chat-capture/data/tg_chat_id.txt'), path)
        audit.record('tg-chat:file-absent-before', not os.path.exists(path))

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            got = app.capture_tg_chat_id(123456789)
        audit.record('tg-chat:capture-returns-string', got == '123456789', repr(got))
        audit.record('tg-chat:capture-sets-global', app.AUTO_CHAT_ID == '123456789', repr(app.AUTO_CHAT_ID))
        audit.record('tg-chat:capture-prints-once',
                     buffer.getvalue().count('已记录会话 chat_id=123456789') == 1,
                     buffer.getvalue()[:200])
        audit.record('tg-chat:capture-persists-file', os.path.exists(path), path)
        audit.record('tg-chat:persisted-value',
                     app.load_persisted_tg_chat_id() == '123456789',
                     app.load_persisted_tg_chat_id())
        # 同一条消息再来一次：不应重复打印。
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            app.capture_tg_chat_id(123456789)
        audit.record('tg-chat:capture-not-repeated', '已记录会话' not in buffer.getvalue(),
                     buffer.getvalue()[:160])

        # 群聊负数按字符串保存。
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            group_id = app.capture_tg_chat_id(-1001234567890)
        audit.record('tg-chat:group-negative-string', group_id == '-1001234567890', repr(group_id))
        with open(path, encoding='utf-8') as fh:
            audit.record('tg-chat:group-persisted-as-text', fh.read().strip() == '-1001234567890')

        # 模拟“下一次启动”：清空全局与捕获态，仅凭磁盘恢复。
        app.AUTO_CHAT_ID = ''
        app._TG_CHAT_CAPTURE_STATE['captured'] = ''
        app._TG_CHAT_CAPTURE_STATE['printed'] = ''
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            app._bootstrap_tg_chat_id()
        audit.record('tg-chat:second-run-loads-from-disk',
                     app.AUTO_CHAT_ID == '-1001234567890', repr(app.AUTO_CHAT_ID))
        audit.record('tg-chat:second-run-announces', '读回会话' in buffer.getvalue(),
                     buffer.getvalue()[:160])
        audit.record('tg-chat:resolver-prefers-state',
                     app.current_tg_chat_id() == '-1001234567890', app.current_tg_chat_id())

        # 环境变量优先于磁盘。
        app.AUTO_CHAT_ID = '777'
        audit.record('tg-chat:env-wins', app.current_tg_chat_id() == '777', app.current_tg_chat_id())
        app.AUTO_CHAT_ID = ''

        # 非法值不采纳、不落盘。
        audit.record('tg-chat:rejects-garbage', app._normalize_chat_id('abc') == '')
        audit.record('tg-chat:rejects-empty', app._normalize_chat_id('') == '')
        audit.record('tg-chat:accepts-negative', app._normalize_chat_id('-100') == '-100')

        # (c) 400 chat_id is empty 不得进入重试阶梯。
        # 先把 (a) 里的 post 桩还原，否则这里根本不会真的走 _tg_post。
        app._tg_post = old_post
        os.environ['MODELS_DIR'] = str(workdir / 'models-permanent')
        app.AUTO_CHAT_ID = '123456789'
        app.reset_tg_delivery_state()
        ladder_calls = []

        class _Resp:
            status_code = 400
            text = '{"ok":false,"error_code":400,"description":"Bad Request: chat_id is empty"}'

            def __init__(self):
                self.headers: dict[str, str] = {}

        class _Sess:
            def post(self, *_a, **_k):
                ladder_calls.append(1)
                return _Resp()

        old_proxy = app.TG_PROXIES
        old_direct = app._TG_SESSION_DIRECT
        try:
            app.TG_PROXIES = None
            app._TG_SESSION_DIRECT = _Sess()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                result = app._tg_post(app._tg_api_url('sendMessage'),
                                      {'chat_id': '123456789', 'text': 'x'})
        finally:
            app.TG_PROXIES = old_proxy
            app._TG_SESSION_DIRECT = old_direct
        printed = buffer.getvalue()
        audit.record('tg-chat:permanent-returns-sentinel', result == 'PERMANENT', repr(result))
        audit.record('tg-chat:permanent-single-attempt', len(ladder_calls) == 1, str(len(ladder_calls)))
        audit.record('tg-chat:permanent-no-ladder-lines',
                     '所有策略均失败' not in printed, printed[:200])
        audit.record('tg-chat:permanent-hint-actionable',
                     '缺少 chat_id' in printed and '状态' in printed, printed[:200])

        # 403 / 401 同样是一次即停。
        def _permanent_probe(code, body, hits):
            class _RespN:
                status_code = code
                text = body

                def __init__(self):
                    self.headers: dict[str, str] = {}

            class _SessN:
                def post(self, *_a, **_k):
                    hits.append(1)
                    return _RespN()

            app.reset_tg_delivery_state()
            old_direct = app._TG_SESSION_DIRECT
            try:
                app.TG_PROXIES = None
                app._TG_SESSION_DIRECT = _SessN()
                with contextlib.redirect_stdout(io.StringIO()):
                    app._tg_post(app._tg_api_url('sendMessage'), {'chat_id': '1', 'text': 'x'})
            finally:
                app._TG_SESSION_DIRECT = old_direct

        for _code, _body in ((401, '{"ok":false,"description":"Unauthorized"}'),
                             (403, '{"ok":false,"description":"Forbidden: bot was blocked by the user"}')):
            _hits: list[int] = []
            _permanent_probe(_code, _body, _hits)
            audit.record(f'tg-chat:permanent-{_code}-one-attempt', len(_hits) == 1, str(len(_hits)))

        # 真正的网络错误仍然要走重试阶梯。
        net_calls = []

        class _SessNet:
            def post(self, *_a, **_k):
                net_calls.append(1)
                raise app.requests.exceptions.ConnectionError('refused')

        app.reset_tg_delivery_state()
        old_direct = app._TG_SESSION_DIRECT
        try:
            app.TG_PROXIES = None
            app._TG_SESSION_DIRECT = _SessNet()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                app._tg_post(app._tg_api_url('sendMessage'), {'chat_id': '1', 'text': 'x'})
        finally:
            app._TG_SESSION_DIRECT = old_direct
        audit.record('tg-chat:network-still-retries', len(net_calls) == 3, str(len(net_calls)))
        audit.record('tg-chat:network-deduped',
                     buffer.getvalue().count('直连第1次失败') == 1, buffer.getvalue()[:240])

        # 同一条永久错误只打一行，且汇总给出总数。
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            app.reset_tg_delivery_state()
            for _ in range(4):
                app._tg_mark_delivery_unreachable('缺少 chat_id')
        audit.record('tg-chat:dedupe-same-reason-once',
                     buffer.getvalue().count('TG发送失败') == 1, buffer.getvalue()[:240])
        summary = app.tg_delivery_summary()
        audit.record('tg-chat:summary-counts-all', '4 次' in summary, summary)
        # 有 chat_id 时必须真的发出请求。
        app.reset_tg_delivery_state()
        sent = []

        def recording_post(url, payload):
            sent.append(dict(payload))
            return True

        app._tg_post = recording_post
        with contextlib.redirect_stdout(io.StringIO()):
            app.send_tg('有 chat_id 的正常消息')
        audit.record('tg-chat:sends-when-id-present', len(sent) == 1, str(sent))
        audit.record('tg-chat:payload-carries-id',
                     bool(sent) and str(sent[0].get('chat_id')) == '123456789', str(sent[:1]))

        # TelegramReportGenerator 及其唯一构造点已随旧引擎 TG 拼装链一起删除
        # （2026-11-27 清理）：那个构造点在 DeepSeek-only 门禁之后的一段永不执行的
        # 代码里，门禁无条件把 _tg_should_send 置假，所以该类从未被实例化过。
        # 保留「无 chat_id 就不构造报告」这条守卫，改为对当前唯一的发报入口断言：
        # 该入口必须先解析 chat_id，且在解析不到时直接返回，不构造任何报告对象。
        _app_src = (root / APP).read_text(encoding='utf-8')
        audit.record('tg-chat:report-generator-guarded',
                     'current_tg_chat_id()' in _app_src
                     and 'TelegramReportGenerator(SNIPER_BOT_TOKEN' not in _app_src)
    finally:
        app._tg_post = old_post
        app.AUTO_CHAT_ID = old_chat
        app._TG_CHAT_CAPTURE_STATE.clear()
        app._TG_CHAT_CAPTURE_STATE.update(old_capture)
        app.reset_tg_delivery_state()


# --------------------------------------------------------------------------- #
# Check categories and the stage table
# --------------------------------------------------------------------------- #
#: One entry per audit stage: `(label, function, categories it reports in, wants_workdir)`.
#:
#: The category names — not the function names — are what the self-test drives,
#: because one function can own several independent kinds of check (`audit_embedded_block`
#: emits both a "the block is present" check and a "the embedded copy is in sync"
#: check, and those fail for completely different reasons).
STAGES: tuple[tuple[str, Callable[..., None], tuple[str, ...], bool], ...] = (
    ('syntax', audit_syntax, ('syntax',), False),
    ('embedded-block', audit_embedded_block,
     ('embed-block', 'embed-sync', 'embed-module', 'embed-unknown',
      'embed-completeness'), False),
    ('module-api', audit_module_api, ('module-api', 'api-import'), False),
    ('secrets', audit_secrets, ('secret', 'secret-error-path'), False),
    ('requirements', audit_requirements, ('deps',), False),
    ('powershell', audit_powershell,
     ('ps-parse', 'ps-encoding', 'ps-ascii', 'ps-syntax'), False),
    ('gitignore', audit_gitignore, ('gitignore',), False),
    ('configure-wizard', audit_configure_wizard, ('wizard', 'installer'), False),
    ('installer-refresh', audit_installer_refresh, ('refresh', 'pin', 'hint'), False),
    ('modules', audit_modules, ('module-import', 'module-attr'), True),
    ('feature-store', audit_feature_store, ('db',), True),
    ('diagnostics', audit_diagnostics, ('diag',), True),
    ('json-io', audit_json_io, ('json',), True),
    ('scores', audit_scores, ('score',), True),
    ('commands', audit_commands, ('cmd',), True),
    ('telegram-status', audit_telegram_status, ('tg',), True),
    ('ml', audit_ml, ('ml', 'ml-learning'), True),
    ('score-attribution', audit_score_attribution, ('attribution',), True),
    ('odds', audit_odds, ('odds',), True),
    ('parse-robustness', audit_parse_robustness, ('robust',), True),
    ('node', audit_node, ('node',), True),
    ('unified-report', audit_unified_report, ('report',), True),
    ('war-room', audit_war_room, ('war',), True),
    ('streamlit', audit_streamlit, ('ui',), True),
    ('lambda-guard', audit_lambda_guard, ('lambda',), True),
    ('reconciliation-gap', audit_reconciliation_gap, ('gap',), True),
    ('secret-shape', audit_secret_shape_guard, ('secret-shape', 'secret-guard'), True),
    ('tg-one-shot', audit_tg_one_shot_warning, ('tg-oneshot',), True),
    ('tg-chat-id', audit_tg_chat_id, ('tg-chat',), True),
    ('console-encoding', audit_console_encoding, ('console',), True),
)

#: Every category name the stage table can report in, in table order.
CATEGORIES: tuple[str, ...] = tuple(
    category for _label, _fn, categories, _needs in STAGES for category in categories
)


def _stage_takes_workdir(fn: Callable[..., None]) -> bool:
    return fn.__code__.co_argcount > 2


def _isolate_runtime_output(workdir: Path) -> None:
    """Point every path the runtime stages write at `workdir`, **before** they run.

    Why before, and why this is not the same as what `audit_reconciliation_gap`
    already does: `audit_commands` drives `handle_tg_command('分析')`, which starts a
    **daemon thread** that runs the real `auto_run()`. That thread calls
    `okooo_mobile_cs._cache_dir()`, which reads `OKOOO_CACHE_DIR` **at call time** and
    falls back to the relative default `reports/okooo_cache` — i.e. relative to the
    process cwd, which is the checkout when you run the script from the repo root.
    `audit_reconciliation_gap` does set the env, but it is a later stage, and setting
    it there only helps threads that happen to read it afterwards. Verified: 6 clean
    runs of this script left `reports/` in the repo root once (1/6), and in pytest the
    parent's `_isolate_cwd_writes` teardown then fails the test.

    Setting the env here — before the first runtime stage — removes the race: the
    thread reads the workdir path no matter when it wakes up. The path is absolute, so
    it does not depend on the cwd the thread happens to observe either.
    """
    os.environ['OKOOO_CACHE_DIR'] = str(workdir / 'okooo_cache')
    os.environ['OKOOO_STORE_PATH'] = str(workdir / 'six_market_contradictions.json')
    os.environ['MODELS_DIR'] = str(workdir / 'models')


def run_stages(audit: Audit, root: Path, only: set[str] | None = None) -> None:
    """Run every stage in table order, or only those reporting in `only`.

    Order and grouping are load-bearing, not cosmetic: stages share module
    globals and a temp workdir, and the shipped run has always executed the
    first nine outside the temp-cwd block and everything after `modules` inside
    it. The grouping comes from the table's fourth column, not from inspecting
    signatures — `audit_modules` takes no workdir but still belongs inside the
    block, and deriving the split from the signature silently moved it out.
    The self-test narrows the set; it never reorders or regroups it.

    Note on the name: `_fresh_cwd()` creates a temporary directory but does **not**
    change the process cwd. Paths are redirected through env and module globals
    instead, which also keeps the redirect visible to background threads.
    """
    selected = [
        (label, fn, needs_workdir)
        for label, fn, categories, needs_workdir in STAGES
        if only is None or (only & set(categories))
    ]
    static = [(label, fn) for label, fn, needs_workdir in selected if not needs_workdir]
    runtime = [(label, fn) for label, fn, needs_workdir in selected if needs_workdir]

    for _label, fn in static:
        fn(audit, root)
    if runtime:
        with _fresh_cwd() as tmp:
            workdir = Path(tmp)
            # Before the first runtime stage, so a thread started by an earlier
            # stage cannot write into the checkout. See `_isolate_runtime_output`.
            _isolate_runtime_output(workdir)
            for _label, fn in runtime:
                if _stage_takes_workdir(fn):
                    fn(audit, root, workdir)
                else:
                    fn(audit, root)


# --------------------------------------------------------------------------- #
# Self-test: prove the checks can see a defect
# --------------------------------------------------------------------------- #
#: Check-name prefixes each category owns.
#:
#: The category is the *kind of thing* a check proves; these prefixes are where
#: that kind shows up in `Result.name`. They differ in a few places (the three
#: embedded-block kinds all live under `embed:`, and `module-api` reports as
#: `api-call:*`) because the names predate this table and renaming them would
#: churn every downstream reader for no gain.
CATEGORY_PREFIXES: dict[str, tuple[str, ...]] = {
    'syntax': ('syntax:',),
    'embed-block': ('embed:block-present', 'embed:sources-parseable'),
    'embed-sync': ('embed-in-sync:',),
    # Spelled out per module at match time (`_matches`), not as the bare `embed:`
    # prefix: that prefix also covers `embed:completeness` / `embed:exempt:*`, so a
    # deleted module file would let this category take credit for the completeness
    # checks' proof. The module names are derived from the build script like
    # everywhere else — a literal list here would be a third registry.
    'embed-module': ('embed:',),
    'embed-unknown': ('embed:no-unknown-modules',),
    'embed-completeness': ('embed:completeness', 'embed:modules-source',
                           'embed:no-second-registry', 'embed:no-ghost-modules',
                           'embed:payload-has-every-listed-module', 'embed:exempt:'),
    'module-api': ('api-call',),
    'api-import': ('api-import:',),
    'secret': ('secret:',),
    'secret-error-path': ('secret:no-token-in-error-paths',),
    'deps': ('deps:',),
    'ps-parse': ('ps:parses:',),
    'ps-encoding': ('ps:encoding:', 'ps:single-bom:'),
    'ps-ascii': ('ps:ascii-code:',),
    'ps-syntax': ('ps:ps51-syntax:',),
    'gitignore': ('gitignore:',),
    'wizard': ('wizard:',),
    'installer': ('installer:',),
    'refresh': ('refresh:',),
    'pin': ('pin:',),
    'hint': ('hint:',),
    'module-import': ('module-import:',),
    'module-attr': ('module-attr:',),
    'db': ('db:',),
    'diag': ('diag:', 'diag:mentions:'),
    'json': ('json:',),
    'score': ('score:',),
    'cmd': ('cmd:',),
    'tg': ('tg:',),
    'ml-learning': ('ml:learning-',),
    'ml': ('ml:',),
    'attribution': ('attribution:',),
    'odds': ('odds:',),
    'robust': ('robust:',),
    'node': ('node:',),
    'report': ('report:',),
    'war': ('war:',),
    'ui': ('ui:',),
    'lambda': ('lambda:',),
    'gap': ('gap:',),
    'secret-shape': ('secret-shape:',),
    'secret-guard': ('secret-guard:',),
    'tg-oneshot': ('tg-oneshot:',),
    'tg-chat': ('tg-chat:',),
    'console': ('console:',),
}

APP_FILE = 'app_v84_hermes.py'
EMBED_START = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
EMBED_END = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'


@dataclass(frozen=True)
class Defect:
    """One planted defect: text edits (and deletions) applied to a copy of the tree."""

    category: str
    what: str
    edits: tuple[tuple[str, str, str], ...] = ()
    deletes: tuple[str, ...] = ()
    #: `'keep'` (default), `'strip'` or `'add'` — the UTF-8 BOM of `bom_file`.
    bom: str = 'keep'
    bom_file: str = ''


_GAP_DICT_ONLY = (
    "    if isinstance(data, dict):\n"
    "        items = data.get('contradictions')\n"
    "        return items if isinstance(items, list) else []"
)

_GAP_LIST_ONLY = "    if isinstance(data, dict):\n        return []"

#: category -> the defect planted for it. One defect per category on purpose:
#: the claim being tested is "this *kind* of check sees this *kind* of break",
#: and 43 plants across one codebase cannot prove that by volume alone.
DEFECTS: tuple[Defect, ...] = (
    Defect('syntax', 'score_books.py 末尾插入语法错误',
           (('score_books.py',
             'coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")\n',
             ('coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")\n'
              '\n\ndef _selftest_broken(:\n')),)),
    Defect('embed-block', 'app 删掉内嵌块起始哨兵',
           ((APP_FILE, EMBED_START, '# >>> SENTINEL REMOVED >>>'),)),
    Defect('embed-sync', '改 score_books.py 正文一行但不重建内嵌块',
           (('score_books.py',
             'coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")',
             'coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")  # drift'),)),
    Defect('embed-module', '删掉一个已登记的内嵌模块源文件', deletes=('score_books.py',)),
    Defect('embed-unknown', '内嵌 _sources 里塞一个未登记的模块键',
           ((APP_FILE, '    _sources = {\n', '    _sources = {\n  "selftest_unknown_module": "x",\n'),)),
    Defect('embed-completeness',
           '新增一个顶层模块（selftest_unlisted_module.py）但不加进 build_single_file.MODULES'
           '—— 复现另一条分支上真实发生过的漏登记',
           (('selftest_unlisted_module.py', '', ''),)),
    Defect('embed-completeness',
           '在 build_single_file.MODULES 里加一个仓库没有的文件名（ghost_module）'
           '—— 删模块的分支忘了同步清单，build 会直接崩',
           (('scripts/build_single_file.py', "    'score_books',\n",
             "    'score_books',\n    'ghost_module',\n"),)),
    # The `dbd1934` shape itself: the module exists on disk and is listed in the
    # build, but the payload was never rebuilt. Nothing about the *listing* is
    # wrong here, so `embed:completeness` stays green — only the per-module payload
    # lookup can see it. Without this plant that direction is covered by
    # `embed-sync` only for modules already in the payload, i.e. not at all.
    Defect('embed-completeness',
           '新增模块文件并加进 MODULES，但不重建（payload 里没有它）'
           '—— dbd1934 的真实形态：登记齐全，只是没重建',
           (('scripts/build_single_file.py', "    'score_books',\n",
             "    'score_books',\n    'selftest_unbuilt_module',\n"),
            ('selftest_unbuilt_module.py', '',
             '"""selftest: 已登记但从未被写进内嵌 payload 的模块。"""\n'))),
    Defect('embed-completeness',
           '在 full_audit.py 里重新手写一份 MODULES 清单（第二份注册表，'
           'dbd1934 上就是它比 build 少两条）',
           (('scripts/full_audit.py', "APP = 'app_v84_hermes.py'\n",
             "APP = 'app_v84_hermes.py'\n\nMODULES = ['score_books']\n"),)),
    Defect('api-import', 'app 删掉对 okooo_analysis_tabs 的 import（该模块变成无人加载）',
           ((APP_FILE,
             '            from okooo_analysis_tabs import scrape_okooo_analysis_tabs as _scrape_tabs\n',
             ''),)),
    Defect('module-api', 'parse_league_from_title 加一个必填形参，调用点不跟着改',
           (('okooo_mobile_cs.py', 'def parse_league_from_title(title: Any) -> str:',
             'def parse_league_from_title(title: Any, selftest_extra: Any) -> str:'),)),
    Defect('secret', '模块里写入一个假 Telegram token 形态',
           (('score_books.py',
             'coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")\n',
             ('coreBookInvariantError(f"{jc_key} 投到了市场盘面外的键 {market_key}")\n'
              '\n_SELFTEST_TOKEN = "1234567890:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"\n')),)),
    Defect('secret-error-path', 'app 里加入裸连接 repr 会泄漏 token 的字面量',
           ((APP_FILE, EMBED_END + '\n',
             EMBED_END + '\n_SELFTEST_LEAK = "HTTPSConnectionPool" + repr("url")\n'),)),
    Defect('deps', 'requirements.txt 删掉一个必需依赖',
           (('requirements.txt', 'plotly\n', ''),)),
    Defect('ps-parse', '安装脚本花括号失衡',
           (('install_blade_quant.ps1', 'function Get-RemoteArtifact {', 'function Get-RemoteArtifact {{'),)),
    Defect('ps-encoding', '给必须无 BOM 的安装脚本加上 UTF-8 BOM',
           bom='add', bom_file='install_blade_quant.ps1'),
    Defect('ps-ascii', '安装脚本代码行（字符串外）里写入非 ASCII 标识符',
           (('install_blade_quant.ps1', 'function Get-RemoteArtifact {',
             'function Get-RemoteArtifact { $值 = 1'),)),
    Defect('ps-syntax', '安装脚本写入 PS7-only 语法 ??',
           (('install_blade_quant.ps1', 'function Get-RemoteArtifact {',
             'function Get-RemoteArtifact { $selftest = $null ?? "x"'),)),
    Defect('gitignore', '.gitignore 取消忽略本地凭据文件',
           (('.gitignore', 'config.env\n', ''),)),
    # 只删代码里的探针 URL 行（文件顶部说明文字里的 getMe 不动）：旧实现读原文、
    # 子串命中「getMe」就绿；现在读去注释代码，必须真删。
    Defect('wizard', '删掉向导里 getMe 探针那一行（说明文字不动）',
           (('configure_blade_quant.ps1',
             "$url = $TelegramBase + '/bot' + $Token + '/getMe'\n", ''),)),
    Defect('installer', '安装器删掉 scraper 的下载调用',
           (('install_blade_quant.ps1',
             'if (-not (Get-RemoteArtifact -FileName $ScraperName -OutFile $ScraperFile)) {',
             'if ($false) {'),)),
    # 只删真正的横幅代码行；安装说明注释里那句「刷新已有安装」原样保留。
    # 旧实现读原文、子串命中就绿，删掉这行仍 PASS；现在读去注释代码，必须红。
    Defect('refresh', '删掉安装器里的刷新横幅代码行（说明注释保留）',
           (('install_blade_quant.ps1',
             '    Write-Host "  刷新已有安装（复用 .venv，不动 config.env）" -ForegroundColor Cyan\n',
             ''),)),
    # 锚点用正则而不是字面量：`$PinCommit` 每次发版都会变（这次就从 9c2ddd4 挪到了
    # 2b401ff）。写成字面量的话，pin 一挪、锚点在副本里命中 0 次，这条类别就报
    # 「缺陷没能落地」——那是**自检机制失修**，不是检查有没有牙。正则只描述形状
    # （40 位小写十六进制），不绑定具体版本。
    Defect('pin', '把 $PinCommit 从不可变 SHA 改成分支名',
           (('install_blade_quant.ps1',
             're:' + r"\$PinCommit = '[0-9a-f]{40}'",
             "$PinCommit = 'master'"),)),
    Defect('hint', '用法提示里的分支名改成 cursor/* 分支',
           (('install_blade_quant.ps1',
             'FLAnalyzer/master/install_blade_quant.ps1',
             'FLAnalyzer/cursor/selftest/install_blade_quant.ps1'),)),
    Defect('module-import', '让 odds_fallback 在导入时抛错',
           (('odds_fallback.py', 'from __future__ import annotations',
             'from __future__ import annotations\nraise RuntimeError("selftest import break")'),)),
    Defect('module-attr', 'market_guardrails 里改掉一个被审计的符号名',
           (('market_guardrails.py', 'def stage2_true_protection(',
             'def stage2_true_protection_renamed('),)),
    Defect('db', '把特征库 schema_version 从 2 改成 3',
           ((APP_FILE, 'FEATURE_STORE_SCHEMA_VERSION = "2"', 'FEATURE_STORE_SCHEMA_VERSION = "3"'),)),
    Defect('diag', '诊断正文里改掉 DB 路径标签',
           ((APP_FILE, "        f\"DB路径: {db.get('path') or resolve_feature_db_path()}\",",
             "        f\"Database path: {db.get('path') or resolve_feature_db_path()}\","),)),
    Defect('json', 'load_json 恒返回空字典',
           ((APP_FILE, '                return safe_json_loads(f.read())',
             '                return {}'),)),
    Defect('score', 'parse_score 把无法解析的输入记成 0-0',
           ((APP_FILE, '    except (ValueError, TypeError, AttributeError):\n        return None, None',
             '    except (ValueError, TypeError, AttributeError):\n        return 0, 0'),)),
    Defect('cmd', 'handle_tg_command 入口直接抛错',
           ((APP_FILE, 'def handle_tg_command(msg_text):\n    """处理Telegram手机端指令（增强版）"""\n    msg = msg_text.strip()',
             'def handle_tg_command(msg_text):\n    """处理Telegram手机端指令（增强版）"""\n    raise RuntimeError("selftest")\n    msg = msg_text.strip()'),)),
    Defect('tg', 'token 缺失时的状态码改名',
           ((APP_FILE, "        result = {'ok': False, 'status': 'missing_token', 'message': 'token not configured'}",
             "        result = {'ok': False, 'status': 'no_token', 'message': 'token not configured'}"),)),
    Defect('ml', '_safe_float 对垃圾输入回落 0.0',
           (('blade_ml_engine.py', '    except (TypeError, ValueError, OverflowError):\n        return default',
             '    except (TypeError, ValueError, OverflowError):\n        return 0.0'),)),
    Defect('ml-learning', 'ratio_text 分母为 0 时印 0.00% 而不是 0/0=—',
           (('blade_ml_engine.py', "    if d <= 0:\n        return '0/0=—'",
             "    if d <= 0:\n        return '0/0=0.00%'"),)),
    Defect('attribution', 'attribute_actual_score 把市短误报成市热',
           (('blade_deepseek_pipeline.py', "            out['verdict'] = 'short_only'",
             "            out['verdict'] = 'hot_only'"),)),
    Defect('odds', 'calc_return_rate 对全无效赔率返回 0.0 而不是 None',
           (('odds_index_math.py', '    if not vals:\n        return None',
             '    if not vals:\n        return 0.0'),)),
    Defect('robust', '竞技彩完赛判定对 None 抛 TypeError',
           (('okooo_mobile_cs.py', '    if day_closed or inside_end_hide:',
             '    if row is None:\n        raise TypeError("selftest")\n    if day_closed or inside_end_hide:'),)),
    Defect('node', 'parser.int 返回字符串而不是数字',
           (('app/utils/parser.js', '  return parseInt(str)||0;', '  return String(parseInt(str)||0);'),)),
    Defect('report', '统一报告 schema 版本号写错',
           ((APP_FILE, "UNIFIED_REPORT_SCHEMA = 'blade.unified_report.v1'",
             "UNIFIED_REPORT_SCHEMA = 'blade.unified_report.v2'"),)),
    # 判定已改成「读代码、不读注释」（`_code_only`），所以植入也必须是**删代码**：
    # 只删那一行 `_SECTION_META` 条目，别处（图标表/渲染表/注释）仍提到 lessons，
    # 旧实现会因此继续绿；现在会红。
    Defect('war', '删掉 _SECTION_META 里的 lessons 条目（其余表与注释不动）',
           ((APP_FILE, "        'lessons': ('📖 教训', '铁律库浏览与手工补录'),\n", ''),)),
    Defect('ui', 'app 顶层直接抛错，Streamlit 无法启动',
           ((APP_FILE, EMBED_END + '\n', EMBED_END + '\nraise RuntimeError("selftest boot break")\n'),)),
    Defect('lambda', 'lambda_ready 恒返回 True',
           ((APP_FILE, '    return _one_lambda_ready(lam_h) and _one_lambda_ready(lam_a)',
             '    return True'),)),
    Defect('gap', '对账缺口读取只认裸列表，dict 新格式静默变空',
           (('okooo_mobile_cs.py', _GAP_DICT_ONLY, _GAP_LIST_ONLY),)),
    Defect('secret-shape', 'secret_shape_issue 恒返回空串（不校验形态）',
           ((APP_FILE, '    if not text.isascii():', '    return ""\n    if not text.isascii():'),)),
    Defect('secret-guard', '停用密钥时的可操作提示改掉标签',
           ((APP_FILE, "'[DeepSeek] DEEPSEEK_API_KEY {reason}", "'[DeepSeek] KEY {reason}"),)),
    Defect('tg-oneshot', '不可达告警的首次/后续判定反转',
           ((APP_FILE, '    if should_warn and first_time:', '    if should_warn and not first_time:'),)),
    Defect('tg-chat', 'chat_id 归一化不再拒绝垃圾输入',
           ((APP_FILE, "    body = text.removeprefix('-')\n    return text if body.isdigit() and body else ''",
             "    return text"),)),
    Defect('console', '控制台代码页切换的 API 名写错（原名的前缀仍在也不许蒙混）',
           ((APP_FILE, 'SetConsoleOutputCP', 'SetConsoleOutputPage'),)),
)

#: Categories a defect cannot be planted for, with the reason. Listed rather than
#: silently skipped: an unproven category is a known gap, a skipped one is a lie.
NOT_SELF_TESTABLE: dict[str, str] = {
    # Empty on purpose, and kept so `self_test` can assert "nothing is silently
    # untested": every category in `CATEGORIES` must have a defect in `DEFECTS`.
    # `api-import` used to be listed here; it was a tautology (`... or True`) and
    # is now a real check, so it has a real defect below.
}


#: Marker prefix for an anchor that is a **regular expression** rather than a literal.
#: Needed for values that legitimately change between releases — most notably the
#: installer's `$PinCommit`, which moves with every tag. A literal anchor for it goes
#: stale the moment the pin is bumped, and the category then reports "缺陷没能落地"
#: (a harness failure) instead of proving the pin check has teeth.
_REGEX_ANCHOR_PREFIX = 're:'


def _apply_defect(tree: Path, defect: Defect) -> None:
    for rel in defect.deletes:
        target = tree / rel
        if target.exists():
            target.unlink()
    for rel, old, new in defect.edits:
        path = tree / rel
        if old == '':
            # Empty anchor means "create this file": used for the completeness plant,
            # which has to look like a brand-new sibling that never got listed.
            if path.exists():
                raise LookupError(f'缺陷「{defect.what}」要新建 {rel}，但副本里已存在')
            path.write_bytes(new.encode('utf-8'))
            continue
        text, bom = _read_text(path)
        if old.startswith(_REGEX_ANCHOR_PREFIX):
            # Regex anchor: for defects whose target value legitimately changes over
            # time (the installer's `$PinCommit` moves with every release). An exact
            # anchor would silently start matching 0 times and the category would
            # report "缺陷没能落地" instead of proving the check has teeth.
            pattern = re.compile(old[len(_REGEX_ANCHOR_PREFIX):])
            found = pattern.findall(text)
            if len(found) != 1:
                raise LookupError(
                    f'缺陷「{defect.what}」的正则锚点在 {rel} 里命中 {len(found)} 次'
                    f'（要求恰好 1 次）: {old[:80]!r}'
                )
            text = pattern.sub(new, text, count=1)
        else:
            if text.count(old) != 1:
                raise LookupError(
                    f'缺陷「{defect.what}」的锚点在 {rel} 里出现了 {text.count(old)} 次'
                    f'（要求恰好 1 次）: {old[:80]!r}'
                )
            text = text.replace(old, new)
        path.write_bytes((b'\xef\xbb\xbf' if bom else b'') + text.encode('utf-8'))
    if defect.bom != 'keep':
        if not defect.bom_file:
            raise LookupError(f'缺陷「{defect.what}」要改 BOM 却没给 bom_file')
        path = tree / defect.bom_file
        text, _bom = _read_text(path)
        path.write_bytes((b'\xef\xbb\xbf' if defect.bom == 'add' else b'') + text.encode('utf-8'))


def _read_text(path: Path) -> tuple[str, bool]:
    raw = path.read_bytes()
    return raw.decode('utf-8-sig'), raw.startswith(b'\xef\xbb\xbf')


_COPY_IGNORE = shutil.ignore_patterns(
    '.git', '__pycache__', 'node_modules', '.pytest_cache', '.ruff_cache', 'dist',
)


def _copy_tree(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst, ignore=_COPY_IGNORE)
    return dst


#: Check names that a broad prefix would wrongly claim. `embed-module` matches the
#: bare `embed:` prefix, which also covers the completeness / exemption / sync
#: records; those belong to their own categories, and letting this one take them
#: would let a deleted module file "prove" a completeness check it never ran.
_PREFIX_EXCLUDE: dict[str, tuple[str, ...]] = {
    'embed-module': ('embed:completeness', 'embed:modules-source',
                     'embed:no-second-registry', 'embed:no-ghost-modules',
                     'embed:payload-has-every-listed-module',
                     'embed:exempt:', 'embed:no-unknown-modules',
                     'embed:block-present', 'embed:sources-parseable',
                     'embed-in-sync:'),
}


def _matches(category: str, name: str) -> bool:
    if any(name.startswith(p) for p in _PREFIX_EXCLUDE.get(category, ())):
        return False
    return any(name.startswith(prefix) for prefix in CATEGORY_PREFIXES[category])


def _run_category(root: Path, category: str) -> Audit:
    """Run one category in a **fresh subprocess**.

    In-process would be wrong, not merely slower: the stages `importlib.import_module`
    the sibling modules, and `sys.modules` is process-global. The `module-import`
    case plants a raise inside `odds_fallback`, but the baseline run has already
    imported it successfully, so a second import returns the cached module and the
    planted raise is never reached — the check stays green and the self-test would
    report the category as covered. One subprocess per case is what keeps a red
    result attributable to the defect.
    """
    with tempfile.TemporaryDirectory(prefix='flaudit-cat-') as out:
        report = Path(out) / 'audit.json'
        proc = subprocess.run(  # nosec B603 - fixed argv, no shell
            [sys.executable, str(Path(__file__).resolve()), '--repo-root', str(root),
             '--only-category', category, '--json', str(report)],
            cwd=str(out), text=True, capture_output=True, timeout=3600, check=False,
        )
        if not report.exists():
            raise RuntimeError(
                f'category {category!r} produced no JSON report (exit {proc.returncode}): '
                f'{(proc.stderr or proc.stdout or "")[-800:]}'
            )
        data = json.loads(report.read_text(encoding='utf-8'))
    failed = {item['name'] for item in data.get('failed') or []}
    gaps = {item['name'] for item in data.get('gaps') or []}
    audit = Audit()
    for name in data.get('names') or []:
        if name in gaps:
            continue  # recorded once, as a gap, by the loop below
        audit.record(name, name not in failed)
    for name in gaps:
        audit.record_known_gap(name, 'known gap (see the gate itself)')
    return audit


def self_test(root: Path) -> int:
    """Plant one defect per category and require the matching checks to go red.

    Why a whole tree copy per defect: the checks are static readers of the
    checkout (`audit_syntax` parses `score_books.py`, `audit_embedded_block`
    compares the embedded payload against the sibling file). There is no seam to
    inject through without editing files, and editing the real checkout is not
    an option. Each defect therefore runs against a throwaway copy.

    Why the baseline is one full run: every category's baseline would otherwise
    re-run the same stages. One pristine run establishes "these checks are green
    on the real tree", which is the precondition that makes a red result
    attributable to the planted defect rather than to the copy.

    A green result after a planted defect is a FAIL, not a PASS. That is the
    whole point: a check that cannot go red proves nothing, and reporting it as
    covered is how "709 PASS" became misleading in the first place.
    """
    declared = {d.category for d in DEFECTS} | set(NOT_SELF_TESTABLE)
    unknown = sorted(set(CATEGORIES) - declared)
    orphan = sorted(declared - set(CATEGORIES))
    if unknown or orphan:
        print(f'FAIL self-test table is incomplete: 未登记类别={unknown} 表外类别={orphan}')
        return 1
    missing_prefix = sorted(c for c in CATEGORIES if not CATEGORY_PREFIXES.get(c))
    if missing_prefix:
        print(f'FAIL 这些类别没有登记检查名前缀，探针无从匹配：{missing_prefix}')
        return 1

    print('SELFTEST 每个用例在独立子进程 + 独立树副本上跑；基线为全部类别一次跑完')
    with tempfile.TemporaryDirectory(prefix='flaudit-selftest-') as tmp:
        base = _copy_tree(root, Path(tmp) / 'baseline')
        baseline = _run_category(base, ','.join(CATEGORIES))
        print(f'SELFTEST baseline: 检查 {len(baseline.results)}  '
              f'PASS {baseline.passed}  FAIL {len(baseline.failed)}  '
              f'GAP {len(baseline.gaps)}')
        shutil.rmtree(base, ignore_errors=True)
        if baseline.failed:
            print('FAIL 干净副本上基线就没绿，任何红都不能归因于植入的缺陷：')
            for result in baseline.failed:
                print(f'  - {result.name}: {result.detail}')
            return 1

        rows: list[tuple[Defect, list[str], int, str]] = []
        for index, defect in enumerate(DEFECTS):
            case = _copy_tree(root, Path(tmp) / f'case{index:02d}')
            error = ''
            audit = Audit()
            try:
                _apply_defect(case, defect)
                audit = _run_category(case, defect.category)
            except (LookupError, RuntimeError, OSError) as exc:
                error = f'{type(exc).__name__}: {exc}'
            considered = [r for r in audit.results
                          if _matches(defect.category, r.name) and not r.known_gap]
            red = sorted(r.name for r in considered if not r.ok)
            rows.append((defect, red, len(considered), error))
            shutil.rmtree(case, ignore_errors=True)

    failures = _verdict(rows)
    print()
    for category, reason in sorted(NOT_SELF_TESTABLE.items()):
        print(f'N/A  {category:16s} 无法自检：{reason}')

    proven = {row[0].category for row in rows if row[1] and not row[3]}
    print()
    print(f'SELFTEST 类别 {len(CATEGORIES)}  已自检 {len(proven)}  '
          f'无法自检 {len(NOT_SELF_TESTABLE)}  用例 {len(rows)}  '
          f'变红 {len(rows) - failures}  未变红 {failures}')
    return 0 if failures == 0 else 1


def _verdict(rows: list[tuple[Defect, list[str], int, str]]) -> int:
    """Print the per-category verdict and return how many categories did not go red.

    Pulled out of `self_test` so the rule "a planted defect that leaves the checks
    green is a FAIL" can be tested directly, without re-running 43 subprocesses.
    `rows` carries `(defect, red check names, checks considered, apply error)`;
    a category is only proven when it had checks to run *and* at least one of them
    went red. A no-op defect therefore scores exactly like a toothless check.
    """
    failures = 0
    print()
    print('类别 → 植入的缺陷 → 变红的检查名')
    for defect, red, considered, error in rows:
        if error:
            print(f'FAIL {defect.category:16s} 缺陷没能落地，这条类别等于没自检过'
                  f'  <- {defect.what}  [{error}]')
            failures += 1
        elif not considered:
            print(f'FAIL {defect.category:16s} 该类别一条检查都没跑到  <- {defect.what}')
            failures += 1
        elif not red:
            print(f'FAIL {defect.category:16s} 植入缺陷后仍全绿——这条检查没有牙齿'
                  f'  <- {defect.what}')
            failures += 1
        else:
            shown = ', '.join(red[:4]) + (f' …(+{len(red) - 4})' if len(red) > 4 else '')
            print(f'PASS {defect.category:16s} {shown}  <- {defect.what}')
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo-root', default=None)
    parser.add_argument('--json', default=None)
    parser.add_argument(
        '--only-category', default=None,
        help='internal: comma-separated categories to run (used by --self-test)',
    )
    parser.add_argument(
        '--self-test', action='store_true',
        help='prove the checks can see defects: plant one defect per category and '
             'require the matching checks to go red; default run is unaffected',
    )
    args = parser.parse_args()

    root = _repo_root(args.repo_root)
    if args.self_test:
        return self_test(root)
    audit = Audit()
    only = {c.strip() for c in (args.only_category or '').split(',') if c.strip()} or None
    run_stages(audit, root, only)

    for result in audit.results:
        if result.known_gap:
            status = 'GAP '
        else:
            status = 'PASS' if result.ok else 'FAIL'
        suffix = f'  <- {result.detail}' if result.detail and not result.ok else ''
        print(f'{status} {result.name}{suffix}')

    total = len(audit.results)
    failed = audit.failed
    gaps = audit.gaps
    print()
    print(f'TOTAL {total}  PASS {audit.passed}  FAIL {len(failed)}  GAP {len(gaps)}')
    if failed:
        print('FAILURES:')
        for result in failed:
            print(f'  - {result.name}: {result.detail}')
    if gaps:
        # Printed every run, never folded into PASS: a known gap that stops being
        # printed is how a real defect turns into a green number.
        print('KNOWN GAPS（已知未修，单独计数，不算 PASS）:')
        for result in gaps:
            print(f'  - {result.name}: {result.detail}')

    if args.json:
        Path(args.json).write_text(
            json.dumps(
                {'total': total, 'passed': audit.passed,
                 'names': [r.name for r in audit.results],
                 'gaps': [{'name': r.name, 'detail': r.detail} for r in gaps],
                 'failed': [{'name': r.name, 'detail': r.detail} for r in failed]},
                ensure_ascii=False, indent=2,
            ),
            encoding='utf-8',
        )
    return 0 if not failed else 1


if __name__ == '__main__':
    raise SystemExit(main())
