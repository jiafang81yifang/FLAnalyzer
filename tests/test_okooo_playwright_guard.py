"""Playwright 依赖守卫：全仓允许用 Playwright，但不许在模块顶层导入。

背景（用户 2026-12-05 要求）
--------------------------
原来的 `tests/test_okooo_jczq_scraper.py::test_module_has_no_playwright_dependency`
里有一条 `assert 'playwright' not in imported`，守的是「全仓禁止依赖 Playwright」。
用户要求放宽为「允许依赖 Playwright」，那条断言已删除、白名单也已扩充。

放宽不等于不要安全网。单文件版会把所有运行模块内嵌进 `app_v84_hermes.py`，
而 **Playwright 只在 `requirements-browser.txt` 里**：普通用户不会装那 54MB wheel
和 415MB 内核。所以只要任何一个内嵌模块在**顶层** `import playwright`，用户机上
`python app_v84_hermes.py --diagnose` 会在启动第一步 ImportError，整个程序起不来。

本文件补两条守卫：

(a) `test_no_module_imports_playwright_at_top_level`
    用 AST 枚举全仓 `.py`，任何**引用** playwright 的模块，其顶层
    `Import` / `ImportFrom` 里都不许出现 playwright。判定按作用域走，不按
    "文件里出现过这个字符串"：`try: import playwright` 包在 `except ImportError`
    里且位于顶层也算违规（那正是 ImportError 发生的位置），必须是函数体内的
    惰性导入。

(b) `test_scraper_fast_path_still_has_zero_playwright`
    `okooo_jczq_scraper.py` 是纯 requests 快路径，连函数体里都不许出现 playwright。
    这条性质与「全仓允许 Playwright」不矛盾，独立保留。

反证（每条都能真红）：
  * 在 `okooo_api_sniffer.py` 顶层写 `import playwright` → (a) 红；
  * 顶层写 `try: import playwright / except ImportError: pass` → (a) 红；
  * 在 `okooo_jczq_scraper.py` 任意位置写 `import playwright` → (b) 红，
    即使它写在函数里。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
#: 扫描范围：仓库自有代码。`dist/` 是构建产物、`node_modules`/`.git` 不是源码。
SCAN_SKIP_PARTS = frozenset({'.git', 'node_modules', 'dist', '__pycache__', '.venv', 'venv'})
PACKAGE = 'playwright'

#: 引用 playwright 的模块（本单新增的两个）。它们必须惰性导入，这条集合同时
#: 保证守卫没有因为"一个都没扫到"而空转。
EXPECTED_REFERRERS = frozenset({'okooo_api_sniffer'})


def _repo_python_files() -> list[Path]:
    out: list[Path] = []
    for path in sorted(ROOT.rglob('*.py')):
        if any(part in SCAN_SKIP_PARTS for part in path.parts):
            continue
        out.append(path)
    return out


def _module_root(name: str) -> str:
    return name.split('.')[0]


def _imports_playwright(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.Import):
        return any(_module_root(alias.name) == PACKAGE for alias in node.names)
    return bool(node.module) and _module_root(node.module) == PACKAGE


def _function_scope_imports(tree: ast.AST) -> list[int]:
    """在所有函数体内导入 playwright 的行号（惰性导入就应该是这些位置）。"""
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        for child in ast.walk(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)) and _imports_playwright(child):
                lines.append(child.lineno)
    return lines


def _top_level_imports(tree: ast.Module) -> list[ast.Import | ast.ImportFrom]:
    """模块顶层（含 `if` / `try` / `with` 块体内，但不含函数体）的 import 节点。

    为什么要钻进 `try:` / `if:`：`try: import playwright / except ImportError:`
    正是 ImportError 发生的那个位置，把它排除掉等于放过唯一真正会炸的写法。
    """
    found: list[ast.Import | ast.ImportFrom] = []

    def walk_block(nodes: list[ast.AST]) -> None:
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                found.append(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue  # 函数体里的导入是惰性的，不算顶层
            elif isinstance(node, ast.ClassDef):
                # 类体在导入时就会执行，按顶层处理（`class C: import playwright` 同样会炸）
                walk_block(node.body)
            elif isinstance(node, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
                walk_block(node.body)
                walk_block(getattr(node, 'orelse', []) or [])
                walk_block(getattr(node, 'finalbody', []) or [])
                for handler in getattr(node, 'handlers', []) or []:
                    walk_block(handler.body)

    walk_block(tree.body)
    return found


def _top_level_playwright_imports(tree: ast.Module) -> list[str]:
    return [f'line {node.lineno}: {ast.unparse(node)}'
            for node in _top_level_imports(tree) if _imports_playwright(node)]


def test_no_module_imports_playwright_at_top_level() -> None:
    """全仓任何引用 playwright 的模块，都不许在模块顶层导入它。

    这是「允许依赖 Playwright」之后的唯一安全网：没装浏览器的用户机上，
    顶层导入会让内嵌了这些模块的 `app_v84_hermes.py` 启动即 ImportError。
    """
    offenders: list[str] = []
    referrers: set[str] = set()
    for path in _repo_python_files():
        try:
            tree = ast.parse(path.read_text(encoding='utf-8'))
        except SyntaxError:
            continue  # 语法错误由别的门禁负责
        top_level = _top_level_playwright_imports(tree)
        if top_level or _function_scope_imports(tree):
            referrers.add(path.stem)
        for entry in top_level:
            offenders.append(f'{path.relative_to(ROOT)}: {entry}')
    assert not offenders, (
        '下列模块在顶层导入了 playwright（没装浏览器的用户机会启动即崩）：\n'
        + '\n'.join(offenders)
    )
    # 守卫不能空转：新增的嗅探器确实在引用 playwright，且是惰性引用。
    missing = sorted(EXPECTED_REFERRERS - referrers)
    assert not missing, f'未扫到预期引用 playwright 的模块 {missing}；守卫可能已空转'


def test_sniffer_imports_playwright_only_inside_a_function() -> None:
    """`okooo_api_sniffer.py` 的 playwright 导入必须在函数体内，且只在 `_load_playwright`。"""
    tree = ast.parse((ROOT / 'okooo_api_sniffer.py').read_text(encoding='utf-8'))
    assert _function_scope_imports(tree), '嗅探器应当惰性导入 playwright（函数体内）'
    lines = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for child in ast.walk(node)
        if isinstance(child, (ast.Import, ast.ImportFrom)) and _imports_playwright(child)
    }
    assert lines == {'_load_playwright'}, (
        f'playwright 只应出现在 _load_playwright 里，实际出现在 {sorted(lines)}'
    )


def test_scraper_fast_path_still_has_zero_playwright() -> None:
    """`okooo_jczq_scraper.py` 是纯 requests 快路径：任何位置都不许出现 playwright。

    与 (a) 不重复：(a) 只管"顶层不许"，这条连函数体里都不许。它守的是本文件
    「没有浏览器内核的机器也能跑」这一独立性质。
    """
    source = (ROOT / 'okooo_jczq_scraper.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    hits = [
        f'line {node.lineno}'
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom)) and _imports_playwright(node)
    ]
    assert not hits, f'okooo_jczq_scraper.py 必须零 playwright，实际：{hits}'


def test_scraper_docstring_no_longer_claims_the_whole_repo_bans_playwright() -> None:
    """docstring 口径不能再自相矛盾：允许 Playwright，但本文件仍是纯 requests 快路径。

    反证：把 "不含 Playwright" 那句写回去 → 本条红（它说的正是被用户推翻的口径）。
    """
    source = (ROOT / 'okooo_jczq_scraper.py').read_text(encoding='utf-8')
    docstring = ast.get_docstring(ast.parse(source)) or ''
    assert '不含 Playwright' not in docstring
    assert '零 Playwright' in docstring
    assert 'requests' in docstring


@pytest.mark.parametrize('snippet', [
    'import playwright\n',
    'from playwright.async_api import async_playwright\n',
    'try:\n    import playwright\nexcept ImportError:\n    pass\n',
    'if True:\n    from playwright.sync_api import sync_playwright\n',
])
def test_guard_detects_top_level_forms(tmp_path: Path, snippet: str) -> None:
    """四条真实会炸的写法，守卫都必须认出来（自证有牙）。"""
    tree = ast.parse(snippet)
    assert _top_level_playwright_imports(tree), snippet


def test_guard_allows_a_lazy_import_inside_a_function() -> None:
    """函数体内的导入是惰性的，必须放行——否则守卫会逼人写出真正的 bug。"""
    tree = ast.parse(
        'def _load():\n'
        '    from playwright.async_api import async_playwright\n'
        '    return async_playwright\n'
    )
    assert _top_level_playwright_imports(tree) == []
    assert _function_scope_imports(tree) == [2]


def test_guard_scans_a_real_repository_wide_file_set() -> None:
    """守卫的范围必须是全仓，而不是只看两个新模块。"""
    files = {path.name for path in _repo_python_files()}
    assert 'app_v84_hermes.py' in files
    assert 'okooo_jczq_scraper.py' in files
    assert 'okooo_sniffed_parser.py' in files
    assert len(files) > 50, f'只扫到 {len(files)} 个文件，范围掉了'
