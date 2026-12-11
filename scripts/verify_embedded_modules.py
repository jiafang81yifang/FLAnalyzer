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

#: Top-level runtime modules that are deliberately **not** embedded, with the reason.
#:
#: The completeness check (below) requires every `ROOT/*.py` module to be listed in
#: `build_single_file.MODULES`. These are the exceptions, and each one needs a
#: reason that says why it cannot or must not ride inside the single file — a
#: module in here without a real reason is a hole that has merely been renamed.
#:
#: Why this table has to exist at all: a sibling that is missing from `MODULES`
#: is missing from the shipped single file, so an import of it raises
#: `ModuleNotFoundError` at runtime — and a `try/except Exception` around the call
#: turns that into "the feature silently does nothing" while every existing check
#: stays green. That is exactly how `score_direction_v3` and
#: `score_attribution_rules` shipped broken: neither was in `MODULES`, and
#: `verify` only ever asked "is every *listed* module in sync?", never "is every
#: module listed?".
TOP_LEVEL_EXEMPT: dict[str, str] = {
    'app_v84_hermes': (
        '宿主文件本身。它是内嵌块的容器，不是被内嵌的对象；把自己内嵌进自己不可能，'
        '安装器直接下载这一份（$AppName）。'
    ),
    'okooo_jczq_scraper': (
        '给用户手动跑的 CLI（`python okooo_jczq_scraper.py --html ...`），不进程序运行时。'
        '它不内嵌的理由是它**必须在模块级 import okooo_mobile_cs 的私有符号**'
        '（`_http_attempt` 等），而单文件版的内嵌副本以 `<embedded:...>` 伪文件执行、'
        '私有符号的绑定语义与磁盘版不同；因此安装器把它作为独立文件单独下载'
        '（`$ScraperName` → `Get-RemoteArtifact -FileName $ScraperName`，install 脚本第 443 行），'
        '放在安装目录里与 app 并列。'
    ),
}


def top_level_modules(root: Path) -> list[str]:
    """Every runtime module at the repository root, excluding the host app."""
    return sorted(p.stem for p in root.glob('*.py') if p.stem != Path(APP).stem)


def build_module_list(root: Path) -> list[str]:
    """`build_single_file.MODULES`, read by AST rather than imported."""
    path = root / 'scripts' / 'build_single_file.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            if any(t.id == 'MODULES' for t in targets):
                value = ast.literal_eval(node.value)
                if not isinstance(value, list):
                    raise SystemExit('build_single_file.MODULES is not a list literal')
                return [str(item) for item in value]
    raise SystemExit('build_single_file.MODULES not found')


def verify_completeness(root: Path, sources: dict[str, str] | None = None) -> list[str]:
    """Every top-level module must be embedded, or exempt with a written reason.

    The gap this closes: `verify()` asks "is each *listed* module in sync?".
    A module that was never listed is not checked at all, so it can be missing
    from the shipped single file while every gate stays green — the failure then
    surfaces as `ModuleNotFoundError` inside a `try/except Exception` at runtime,
    i.e. as a feature that silently does nothing.

    **The module count is dynamic. Never assert a literal here.** Both sides of the
    comparison are derived at run time: `top_level_modules()` reads the checkout and
    `build_module_list()` reads `build_single_file.MODULES`. Its size is whatever
    the checkout has today and is **not** a constant to assert: three parallel
    branches move it — one deletes modules (`critical_matrix_engine`,
    `okooo_sniffed_parser`, `market_heat_shortfall`) and two add modules
    (`score_discrimination_report`, `score_direction_v3`,
    `score_attribution_rules`). Any literal in that position would be wrong on at
    least one branch and would either cry wolf or hide a real gap.

    Both directions are checked, because they fail for different reasons:
      * a module on disk but not in MODULES -> the single file ships without it;
      * a name in MODULES with no file      -> the build crashes on a missing sibling.
    When `sources` is supplied, a third direction is checked as well:
      * a name in MODULES but not in the payload -> the module was added and the
        payload was never rebuilt, so the single file ships without it.
    """
    problems: list[str] = []
    listed = build_module_list(root)
    listed_set = set(listed)
    modules = top_level_modules(root)

    for name in modules:
        if name in listed_set:
            continue
        if name in TOP_LEVEL_EXEMPT:
            # Exempt entries must still say why; an empty reason is a silent hole.
            if not TOP_LEVEL_EXEMPT[name].strip():
                problems.append(
                    f'{name}: 在白名单 TOP_LEVEL_EXEMPT 里但没写理由——'
                    '说不出原因就不许排除'
                )
            continue
        problems.append(
            f'{name}: 顶层模块未列进 build_single_file.MODULES，单文件版会缺这个模块'
            '（运行期 ModuleNotFoundError，可能被 try/except 静默吞掉）'
            ' — 加进 MODULES 重建，或在 TOP_LEVEL_EXEMPT 写明不内嵌的理由'
        )

    # A module that is listed but has no file cannot be embedded either.
    for name in listed:
        if not (root / f'{name}.py').exists():
            problems.append(f'{name}: 列在 build_single_file.MODULES 里但仓库没有 {name}.py')

    # Third direction: listed in MODULES but absent from the embedded payload.
    # This is the "add a module" branch's failure shape — add the file, add the
    # list entry, forget to rebuild, and the single file ships without it. The sync
    # loop in `verify()` cannot see it, because it iterates the *payload* and only
    # looks up payload entries on disk; a name that never made it into the payload
    # is simply not visited. Same runtime outcome as the missing-listing case:
    # ModuleNotFoundError swallowed by a try/except.
    if sources:
        not_embedded = [name for name in listed if name not in sources]
        for name in not_embedded:
            problems.append(
                f'{name}: 列在 build_single_file.MODULES 里但内嵌 payload 里没有它'
                '（加了模块没重建，单文件版会缺）— run scripts/build_single_file.py'
            )

    # Exempt entries that no longer exist are stale bookkeeping — but only the
    # *real checkout* can tell: `verify(root)` is a general API and is legitimately
    # called on partial trees (a fixture copies just the embedded modules), where an
    # exempt module like `okooo_jczq_scraper` is simply absent and nothing is stale.
    # Staleness is therefore asserted by `full_audit`'s `embed:exempt:<name>`, which
    # only ever runs on the actual repository. What is checked here is what the table
    # itself must satisfy without looking at the tree: a written reason, and no
    # module declared in two places at once.
    for name, reason in TOP_LEVEL_EXEMPT.items():
        if not reason.strip():
            problems.append(
                f'{name}: 在白名单 TOP_LEVEL_EXEMPT 里但没写理由——说不出原因就不许排除')
        if name in listed_set:
            problems.append(f'{name}: 既在 TOP_LEVEL_EXEMPT 又在 MODULES 里，二者只能取一个')

    return problems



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
        # Compared as bytes, not as text: what the user receives is the encoded
        # payload, so the claim worth asserting is "the shipped bytes equal the repo
        # bytes". Text equality would hide a difference that only exists in the
        # encoding, and it says nothing about length.
        embedded_bytes = embedded.encode('utf-8')
        disk_bytes = (root / f'{name}.py').read_bytes()
        if embedded_bytes != disk_bytes:
            problems.append(
                f'{name}: embedded copy differs from {name}.py '
                f'({len(embedded_bytes)} vs {len(disk_bytes)} bytes'
                f'{" — 长度相同但内容不同" if len(embedded_bytes) == len(disk_bytes) else ""})'
                ' — run scripts/build_single_file.py'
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
    problems.extend(verify_completeness(root, sources))

    # Every shipped knowledge_base file must also be listed in the build script's
    # KB lists. (The module side is checked by `verify_completeness` against the
    # parsed MODULES literal; a substring test here would be satisfied by a
    # comment that merely mentions the name.)
    build_text = (root / 'scripts' / 'build_single_file.py').read_text(encoding='utf-8')
    for name in (*SKILL_KB_FILES, *MAP_KB_FILES):
        if f"'{name}'" not in build_text:
            problems.append(f'knowledge_base/{name}: not listed in build_single_file KB files')

    return problems


# --------------------------------------------------------------------------- #
# Self-test: prove the verifier can see a defect
# --------------------------------------------------------------------------- #
#: Defect categories this verifier can plant, keyed to the problem-message shapes
#: `verify` produces. Each plant below names the message it must produce, and it
#: must be one of that category's shapes — so this table stays the single place
#: that says what "caught" means per category, and a plant cannot quietly assert
#: a message the category never claimed to cover.
CATEGORIES: dict[str, tuple[str, ...]] = {
    'copy-drift': ('embedded copy differs', 'embedded but no sibling'),
    'hash-mismatch': ('内嵌哈希与内嵌源码不符', '内嵌哈希与仓库不符',
                      '内嵌哈希缺失', '内嵌哈希指向不存在的内嵌模块',
                      '_FLANALYZER_EMBEDDED_HASHES'),
    'build-id': ('_FLANALYZER_EMBEDDED_BUILD_ID',),
    'kb-content': ('内嵌技能与仓库不一致', '表内容与仓库不一致'),
    'embedded-completeness': ('未列进 build_single_file.MODULES',
                              '列在 build_single_file.MODULES 里但仓库没有',
                              '列在 build_single_file.MODULES 里但内嵌 payload 里没有它',
                              '在白名单 TOP_LEVEL_EXEMPT 里但没写理由',
                              '既在 TOP_LEVEL_EXEMPT 又在 MODULES 里',
                              # 字节漂移也属于完整性：发出去的字节必须等于仓库字节。
                              # 这条文案与 'copy-drift' 共用——同一个比较同时服务两个
                              # 用例，两个类别各按自己的角度认领它。
                              'embedded copy differs'),
}

#: category -> [(description, [(path, old, new), ...], {new file name: body}, expect), ...].
#:
#: A category may carry more than one plant. The completeness gap has two distinct
#: shapes — a module that never got listed, and an embedded body that drifted by a
#: byte — and both have to be proven to go red, not just the easier one.
#:
#: `expect` is the problem text this plant must produce. Each plant names its own
#: expectation instead of inheriting the category's needles, because two plants in
#: one category can legitimately trip *different* assertions: the byte-drift plant
#: is caught by the byte-equality comparison, whose message the `copy-drift`
#: category already owns. Naming the expectation keeps the proof exact without
#: pretending the two plants report the same thing.
#:
#: Every plant is a *content* change on a copy of the tree, never a change to this
#: script: a self-test that edited its own assertions could always pass.
Plant = tuple[str, tuple[tuple[str, str, str], ...], dict[str, str], str]
DEFECTS: dict[str, list[Plant]] = {
    'copy-drift': [(
        'score_books.py 正文加一行注释但不重建内嵌块',
        (('score_books.py', 'from __future__ import annotations',
          'from __future__ import annotations\n# selftest drift: body changed, embed stale'),),
        {},
        'embedded copy differs',
    )],
    'hash-mismatch': [(
        '把 _FLANALYZER_EMBEDDED_HASHES 里 score_books 的哈希改掉',
        ((APP, '    "score_books": "0df159125821d4daf8338c7897a330febd71884903185904581c7f18d0ba654d"',
          '    "score_books": "0df159125821d4daf8338c7897a330febd71884903185904581c7f18d0ba654e"'),),
        {},
        '内嵌哈希与内嵌源码不符',
    )],
    'build-id': [(
        '把 _FLANALYZER_EMBEDDED_BUILD_ID 改成别的值',
        ((APP, '_FLANALYZER_EMBEDDED_BUILD_ID = ', '_FLANALYZER_EMBEDDED_BUILD_ID = "0" #'),),
        {},
        '_FLANALYZER_EMBEDDED_BUILD_ID',
    )],
    'kb-content': [(
        '改 knowledge_base/statistical_skills.json 里一条技能 id 但不重建（JSON 仍合法）',
        (('knowledge_base/statistical_skills.json', '"id": "STAT-001"', '"id": "STAT-001-selftest"'),),
        {},
        '内嵌技能与仓库不一致',
    )],
    # NOTE: the old `build-list` category ("embedded but not listed in
    # build_single_file.MODULES") is *subsumed* by `embedded-completeness` and was
    # removed rather than kept as a second, weaker check of the same thing.
    # Deleting a name from MODULES leaves that module's file at the top level, which
    # is exactly the "未列进 build_single_file.MODULES" case below — and that
    # direction also catches models that were never listed in the first place,
    # which the old check could not see.
    'embedded-completeness': [
        (
            '从 build_single_file.MODULES 里删掉一个已在仓库顶层的模块（score_books）'
            + ' —— 模块文件还在，但单文件版不会再带上它',
            (('scripts/build_single_file.py', "    'score_books',\n", ''),),
            {},
            '未列进 build_single_file.MODULES',
        ),
        (
            '新增一个顶层运行时模块（selftest_unlisted_module.py）但不加进 MODULES'
            + ' —— 复现另一条分支上真实发生过的漏登记',
            (),
            {'selftest_unlisted_module.py':
             '"""selftest: 一个从未被加进 build_single_file.MODULES 的顶层模块。"""\n'},
            '未列进 build_single_file.MODULES',
        ),
        (
            '在 MODULES 里加一个仓库没有的文件名（ghost_module）'
            + ' —— 删模块的分支忘了同步 MODULES 时的形状，build 会直接崩',
            (('scripts/build_single_file.py', "    'score_books',\n",
              "    'score_books',\n    'ghost_module',\n"),),
            {},
            '列在 build_single_file.MODULES 里但仓库没有',
        ),
        (
            '新增模块文件并加进 MODULES，但不重建（payload 里没有它）'
            + ' —— 加模块的分支最常见的形状',
            (('scripts/build_single_file.py', "    'score_books',\n",
              "    'score_books',\n    'selftest_unbuilt_module',\n"),),
            {'selftest_unbuilt_module.py':
             '"""selftest: 已登记但从未被写进内嵌 payload 的模块。"""\n'},
            '列在 build_single_file.MODULES 里但内嵌 payload 里没有它',
        ),
        (
            '把内嵌正文改一个字节（仓库同名文件不动）—— 单文件里发出去的字节与仓库不同',
            # 只在 app 的内嵌 payload 里改，仓库的 score_books.py 一个字节不动。
            # 换掉一个字符、**长度不变**：这样只有「逐字节相等」才抓得住。
            # 若把这条比较弱化成比长度，这个用例立刻变绿被本自检打红。
            ((APP, 'def fit_lambda_from_market_1x2_and_ou(', 'def fit_lambda_from_market_1x2_and_ot('),),
            {},
            'embedded copy differs',
        ),
    ],
}


def _plant(tree: Path, edits: tuple[tuple[str, str, str], ...],
           new_files: dict[str, str]) -> None:
    for name, body in new_files.items():
        path = tree / name
        if path.exists():
            raise LookupError(f'{name}: 该用例要新建文件，但副本里已存在')
        # Written as bytes: these stand in for a brand-new module that was never
        # added to the build list, and the file must look exactly like one.
        path.write_bytes(body.encode('utf-8'))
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
    # A plant may only assert a message its own category claims to cover; otherwise
    # the category table and the proofs drift apart silently.
    for category, plants in DEFECTS.items():
        for what, _edits, _new_files, expect in plants:
            if expect not in CATEGORIES[category]:
                print(f'FAIL {category}: 用例「{what}」断言的问题不在该类别登记的文案里: {expect!r}')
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

        rows: list[tuple[str, str, list[str], str]] = []
        for category, plants in DEFECTS.items():
            for index, (what, edits, new_files, expect) in enumerate(plants):
                case = _copy_tree(root, Path(tmp) / f'case-{category}-{index}')
                error = ''
                hits: list[str] = []
                try:
                    _plant(case, edits, new_files)
                    hits = [p for p in verify(case) if expect in p]
                except (LookupError, OSError) as exc:
                    error = f'{type(exc).__name__}: {exc}'
                rows.append((category, what, hits, error))
                shutil.rmtree(case, ignore_errors=True)

    failures = 0
    print()
    print('类别 → 植入的缺陷 → verify() 报出的问题')
    for category, what, hits, error in rows:
        if error:
            print(f'FAIL {category:20s} 缺陷没能落地，这条类别等于没自检过'
                  f'  <- {what}  [{error}]')
            failures += 1
        elif not hits:
            print(f'FAIL {category:20s} 植入缺陷后 verify() 没有报出该类别的问题'
                  f'——这条比较没有牙齿  <- {what}')
            failures += 1
        else:
            print(f'PASS {category:20s} {hits[0][:80]}  <- {what}')

    print()
    print(f'SELFTEST 类别 {len(CATEGORIES)}  用例 {len(rows)}  变红 {len(rows) - failures}  '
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
