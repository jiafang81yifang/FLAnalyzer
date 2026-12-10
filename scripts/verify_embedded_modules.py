"""Verify the embedded `_sources` block in app_v84_hermes.py matches repo bytes.

The embedded block is the merge-conflict hotspot: two branches can both touch it
and a resolution can silently keep one side's copy of a module. This parses the
block with `ast` (not a regex) and compares every module's full text byte-for-byte
against the sibling file on disk.

It also checks the two other things a single-file install depends on:
  * `_FLANALYZER_EMBEDDED_HASHES` / `_FLANALYZER_EMBEDDED_BUILD_ID` — the loader uses
    them to decide whether a sibling `<name>.py` may replace the embedded copy, so a
    stale hash would make it trust (or reject) the wrong file;
  * the embedded knowledge base — `SkillMatchingEngine._SEED_SKILLS` and the
    `EMBEDDED_TEAM_NAME_MAP` / `EMBEDDED_LEAGUE_MAP` tables inside the embedded
    `api_football_fixtures` — must equal `knowledge_base/*.json` by content.

Usage:
    python scripts/verify_embedded_modules.py [repo_root]

Exit code 0 when every module matches, 1 otherwise.
"""
from __future__ import annotations

import ast
import hashlib
import json
import shutil
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] if __name__ == '__main__' else None
APP = 'app_v84_hermes.py'
START = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
END = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
SEED_START = '# >>> FLANALYZER_EMBEDDED_KNOWLEDGE_BASE >>>'
SEED_END = '# <<< FLANALYZER_EMBEDDED_KNOWLEDGE_BASE <<<'
SKILL_KB_FILES = ('statistical_skills.json', 'strategy_skills.json')
#: file name -> (payload key, constant name inside api_football_fixtures)
MAP_KB_FILES = {
    'team_name_map.json': ('teams', 'EMBEDDED_TEAM_NAME_MAP'),
    'league_map.json': ('leagues', 'EMBEDDED_LEAGUE_MAP'),
}


def embedded_sources(app_text: str) -> dict[str, str]:
    """Pull `_sources = {...}` out of the embedded function via AST.

    Parsing the whole app and walking to the literal is the only check that cannot
    be fooled by a `}` inside a module body (a brace-counting scan can) and cannot
    be fooled by a stale duplicate copy elsewhere in the file.
    """
    if START not in app_text or END not in app_text:
        raise SystemExit(f'embedded block sentinels missing: {START!r} / {END!r}')
    block = app_text.split(START, 1)[1].split(END, 1)[0]
    tree = ast.parse(block)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            if any(t.id == '_sources' for t in targets):
                value = ast.literal_eval(node.value)
                if not isinstance(value, dict):
                    raise SystemExit('_sources is not a dict literal')
                return {str(k): str(v) for k, v in value.items()}
    raise SystemExit('_sources assignment not found in the embedded block')


def source_sha256(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def expected_build_id(hashes: dict[str, str]) -> str:
    joined = '\n'.join(f'{name}={hashes[name]}' for name in sorted(hashes))
    return hashlib.sha256(joined.encode('utf-8')).hexdigest()


def embedded_hashes(app_text: str) -> tuple[dict[str, str], str]:
    """`(_FLANALYZER_EMBEDDED_HASHES, _FLANALYZER_EMBEDDED_BUILD_ID)` from the block; empty when absent."""
    block = app_text.split(START, 1)[1].split(END, 1)[0]
    hashes: dict[str, str] = {}
    build = ''
    for node in ast.parse(block).body:
        if not isinstance(node, ast.Assign):
            continue
        names = {t.id for t in node.targets if isinstance(t, ast.Name)}
        if '_FLANALYZER_EMBEDDED_HASHES' in names:
            value = ast.literal_eval(node.value)
            hashes = {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}
        elif '_FLANALYZER_EMBEDDED_BUILD_ID' in names:
            build = str(ast.literal_eval(node.value))
    return hashes, build


def _literal_assignments(source: str, wanted: set[str]) -> dict[str, object]:
    out: dict[str, object] = {}
    for node in ast.walk(ast.parse(source)):
        target = None
        if isinstance(node, ast.Assign):
            target = next((t.id for t in node.targets if isinstance(t, ast.Name) and t.id in wanted), None)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target = node.target.id if node.target.id in wanted else None
        if target and node.value is not None:
            out[target] = ast.literal_eval(node.value)
    return out


def embedded_seed_skills(app_text: str) -> dict:
    """`SkillMatchingEngine._SEED_SKILLS` (its generated block is indented class-body code)."""
    if SEED_START not in app_text or SEED_END not in app_text:
        return {}
    block = app_text.split(SEED_START, 1)[1].split(SEED_END, 1)[0]
    value = _literal_assignments(textwrap.dedent(block), {'_SEED_SKILLS'}).get('_SEED_SKILLS')
    return value if isinstance(value, dict) else {}


def embedded_fixture_maps(module_source: str) -> dict[str, object]:
    """`{file name: document}` for the lookup tables embedded in api_football_fixtures."""
    consts = {const: name for name, (_key, const) in MAP_KB_FILES.items()}
    found = _literal_assignments(module_source, set(consts))
    return {consts[const]: value for const, value in found.items()}


def verify_knowledge_base(root: Path, app_text: str, sources: dict[str, str]) -> list[str]:
    """Embedded knowledge base vs `knowledge_base/*.json`, compared by parsed content."""
    problems: list[str] = []
    kb_dir = root / 'knowledge_base'
    skills = embedded_seed_skills(app_text)
    maps = embedded_fixture_maps(sources.get('api_football_fixtures', ''))
    for name in (*SKILL_KB_FILES, *MAP_KB_FILES):
        path = kb_dir / name
        try:
            repo_doc = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            problems.append(f'knowledge_base/{name}: unreadable in the repository ({type(exc).__name__})')
            continue
        if name in MAP_KB_FILES:
            embedded = maps.get(name)
            if embedded is None:
                problems.append(f'knowledge_base/{name}: not embedded in api_football_fixtures')
            elif embedded != repo_doc:
                problems.append(
                    f'knowledge_base/{name}: 表内容与仓库不一致（embedded '
                    f'{len(embedded.get(MAP_KB_FILES[name][0]) or {}) if isinstance(embedded, dict) else 0} vs '
                    f'repo {len(repo_doc.get(MAP_KB_FILES[name][0]) or {})} entries）'
                    ' — run scripts/build_single_file.py'
                )
        else:
            repo_skills = repo_doc.get('skills') if isinstance(repo_doc, dict) else None
            if skills.get(name) != repo_skills:
                problems.append(
                    f'knowledge_base/{name}: 内嵌技能与仓库不一致 — run scripts/build_single_file.py'
                )
    return problems


def verify(root: Path) -> list[str]:
    """Return a list of human-readable problems; empty means clean."""
    app_text = (root / APP).read_text(encoding='utf-8')
    sources = embedded_sources(app_text)
    problems: list[str] = []

    on_disk = {
        p.stem: p.read_text(encoding='utf-8')
        for p in sorted(root.glob('*.py'))
        if p.stem in sources
    }
    missing_from_disk = sorted(set(sources) - set(on_disk))
    for name in missing_from_disk:
        problems.append(f'{name}: embedded but no sibling {name}.py on disk')

    for name, embedded in sources.items():
        local = on_disk.get(name)
        if local is None:
            continue
        if embedded != local:
            problems.append(
                f'{name}: embedded copy differs from {name}.py '
                f'({len(embedded)} vs {len(local)} bytes) — run scripts/build_single_file.py'
            )

    hashes, build = embedded_hashes(app_text)
    if not hashes:
        problems.append('_FLANALYZER_EMBEDDED_HASHES: missing from the embedded block')
    for name in sorted(set(sources) | set(hashes)):
        recorded = hashes.get(name)
        if recorded is None:
            if hashes:
                problems.append(f'{name}: 内嵌哈希缺失 — run scripts/build_single_file.py')
            continue
        if name not in sources:
            problems.append(f'{name}: 内嵌哈希指向不存在的内嵌模块')
            continue
        if recorded != source_sha256(sources[name]):
            problems.append(f'{name}: 内嵌哈希与内嵌源码不符 — run scripts/build_single_file.py')
        local = on_disk.get(name)
        if local is not None and recorded != source_sha256(local):
            problems.append(
                f'{name}: 内嵌哈希与仓库不符（内嵌 {recorded[:12]} / 仓库 {source_sha256(local)[:12]}）'
                ' — run scripts/build_single_file.py'
            )
    if hashes and build != expected_build_id(hashes):
        problems.append('_FLANALYZER_EMBEDDED_BUILD_ID: does not match the embedded hashes')

    problems.extend(verify_knowledge_base(root, app_text, sources))

    # Every embedded module must also be listed in the build script's MODULES, and
    # every shipped knowledge_base file in its KB lists.
    build_text = (root / 'scripts' / 'build_single_file.py').read_text(encoding='utf-8')
    for name in sources:
        if f"'{name}'" not in build_text:
            problems.append(f'{name}: embedded but not listed in build_single_file.MODULES')
    for name in (*SKILL_KB_FILES, *MAP_KB_FILES):
        if f"'{name}'" not in build_text:
            problems.append(f'knowledge_base/{name}: not listed in build_single_file KB files')

    return problems


# --------------------------------------------------------------------------- #
# Self-test: prove the verifier can see a defect
# --------------------------------------------------------------------------- #
#: Defect categories this verifier can plant, keyed to the problem-message shapes
#: `verify` produces. `classify` is a substring probe of the message: the strings
#: are user-facing Chinese/English text, so they double as the machine key here
#: rather than adding a parallel error-code field to every `problems.append`.
CATEGORIES: dict[str, tuple[str, ...]] = {
    'copy-drift': ('embedded copy differs', 'embedded but no sibling'),
    'hash-mismatch': ('内嵌哈希与内嵌源码不符', '内嵌哈希与仓库不符',
                      '内嵌哈希缺失', '内嵌哈希指向不存在的内嵌模块',
                      '_FLANALYZER_EMBEDDED_HASHES'),
    'build-id': ('_FLANALYZER_EMBEDDED_BUILD_ID',),
    'kb-content': ('内嵌技能与仓库不一致', '表内容与仓库不一致'),
    'build-list': ('not listed in build_single_file',),
}

#: category -> (description, [(relative path, old, new), ...]).
#:
#: Every plant is a *content* change on a copy of the tree, never a change to this
#: script: a self-test that edited its own assertions could always pass.
DEFECTS: dict[str, tuple[str, tuple[tuple[str, str, str], ...]]] = {
    'copy-drift': (
        'score_books.py 正文加一行注释但不重建内嵌块',
        (('score_books.py', 'from __future__ import annotations',
          'from __future__ import annotations\n# selftest drift: body changed, embed stale'),),
    ),
    'hash-mismatch': (
        '把 _FLANALYZER_EMBEDDED_HASHES 里 score_books 的哈希改掉',
        ((APP, '    "score_books": "0df159125821d4daf8338c7897a330febd71884903185904581c7f18d0ba654d"',
          '    "score_books": "0df159125821d4daf8338c7897a330febd71884903185904581c7f18d0ba654e"'),),
    ),
    'build-id': (
        '把 _FLANALYZER_EMBEDDED_BUILD_ID 改成别的值',
        ((APP, '_FLANALYZER_EMBEDDED_BUILD_ID = ', '_FLANALYZER_EMBEDDED_BUILD_ID = "0" #'),),
    ),
    'kb-content': (
        '改 knowledge_base/statistical_skills.json 里一条技能 id 但不重建（JSON 仍合法）',
        (('knowledge_base/statistical_skills.json', '"id": "STAT-001"', '"id": "STAT-001-selftest"'),),
    ),
    'build-list': (
        '从 build_single_file.MODULES 里去掉一个已内嵌的模块',
        (('scripts/build_single_file.py', "    'score_books',\n", ''),),
    ),
}


def classify(problem: str) -> str:
    """The category a problem message belongs to, or '' when it matches none."""
    for category, needles in CATEGORIES.items():
        if any(needle in problem for needle in needles):
            return category
    return ''


def _plant(tree: Path, edits: tuple[tuple[str, str, str], ...]) -> None:
    for rel, old, new in edits:
        path = tree / rel
        text = path.read_text(encoding='utf-8')
        if text.count(old) != 1:
            raise LookupError(f'{rel}: 锚点出现 {text.count(old)} 次（要求 1 次）: {old[:60]!r}')
        path.write_text(text.replace(old, new), encoding='utf-8')


#: Files `verify` reads; a copy only needs these, which keeps each case fast.
_COPY_FILES = (APP, 'scripts/build_single_file.py')


def _copy_tree(root: Path, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for name in _COPY_FILES:
        target = dst / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / name).read_bytes())
    for path in root.glob('*.py'):
        (dst / path.name).write_bytes(path.read_bytes())
    (dst / 'knowledge_base').mkdir(parents=True, exist_ok=True)
    for path in (root / 'knowledge_base').glob('*.json'):
        (dst / 'knowledge_base' / path.name).write_bytes(path.read_bytes())
    return dst


def self_test(root: Path) -> int:
    """Plant one defect per category and require `verify` to report it.

    The verifier's whole job is "report a problem"; a run that reports nothing is
    indistinguishable from a run whose comparisons are broken. So each category
    gets a real defect on a throwaway copy, and a category that stays clean is a
    FAIL — silence after a planted defect is the false-green this exists to catch.
    """
    unknown = sorted(set(DEFECTS) - set(CATEGORIES))
    uncovered = sorted(set(CATEGORIES) - set(DEFECTS))
    if unknown or uncovered:
        print(f'FAIL self-test table incomplete: 未登记={unknown} 未覆盖={uncovered}')
        return 1

    with tempfile.TemporaryDirectory(prefix='vim-selftest-') as tmp:
        base = _copy_tree(root, Path(tmp) / 'baseline')
        base_problems = verify(base)
        print(f'SELFTEST baseline: PROBLEMS {len(base_problems)}')
        if base_problems:
            print('FAIL 干净副本上基线就有问题，任何红都不能归因于植入的缺陷:')
            for problem in base_problems:
                print(f'  - {problem}')
            return 1
        shutil.rmtree(base, ignore_errors=True)

        rows: list[tuple[str, str, list[str]]] = []
        for index, (category, (what, edits)) in enumerate(DEFECTS.items()):
            case = _copy_tree(root, Path(tmp) / f'case{index:02d}')
            _plant(case, edits)
            problems = verify(case)
            rows.append((category, what, [p for p in problems if classify(p) == category]))
            shutil.rmtree(case, ignore_errors=True)

    failures = 0
    print()
    print('类别 → 植入的缺陷 → verify() 报出的问题')
    for category, what, hits in rows:
        if not hits:
            print(f'FAIL {category:14s} 植入缺陷后 verify() 没有报出该类别的问题'
                  f'——这条比较没有牙齿  <- {what}')
            failures += 1
        else:
            print(f'PASS {category:14s} {hits[0][:84]}  <- {what}')

    print()
    print(f'SELFTEST 类别 {len(CATEGORIES)}  已自检 {len(rows)}  变红 {len(rows) - failures}  '
          f'未变红 {failures}')
    return 0 if failures == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    self_test_mode = '--self-test' in args
    args = [a for a in args if a != '--self-test']
    root = Path(args[0]).resolve() if args else Path(__file__).resolve().parents[1]
    if self_test_mode:
        return self_test(root)
    try:
        sources = embedded_sources((root / APP).read_text(encoding='utf-8'))
    except SystemExit as exc:
        print(f'FAIL {exc}')
        return 1
    problems = verify(root)
    print(f'embedded modules: {len(sources)}')
    for name in sorted(sources):
        print(f'  {"FAIL" if any(p.startswith(name + ":") for p in problems) else "PASS"} {name}')
    for name in (*SKILL_KB_FILES, *MAP_KB_FILES):
        label = f'knowledge_base/{name}'
        print(f'  {"FAIL" if any(p.startswith(label + ":") for p in problems) else "PASS"} {label}')
    for problem in problems:
        print(f'FAIL {problem}')
    print(f'TOTAL {len(sources)}  PROBLEMS {len(problems)}')
    return 0 if not problems else 1


if __name__ == '__main__':
    raise SystemExit(main())
