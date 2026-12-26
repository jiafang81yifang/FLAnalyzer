"""`app_v84_hermes` 里每个 `<内嵌类/内嵌模块>.<名字>` 都必须在真实对象上存在。

## 为什么需要这个守卫

实盘第一场就崩：`app_v84_hermes.py` 的 `analyze_match` 曾在比分落地处调用
`DeepSeekAnalyzer._score_wdl(first_score)`，而 `blade_deepseek_pipeline.DeepSeekAnalyzer`
上没有这个名字（只有模块级 `_score_wdl`），于是 `AttributeError` 被外层
`⚠️ 分析受阻` 吞掉，这一场的预测不落 history。2026-12-18 起比分落地不再
调用这一处：赛果方向不由首选比分反推。现在 app 里只剩方向锁 DTI 后校验
这一处 `DeepSeekAnalyzer._score_wdl`。类面上缺这个名字时，该处仍会打出
`⚠️ [方向锁] DTI后校验异常`。

这类缺口只有在**那一行真的被执行**时才暴露，而那一行要等到本场有首选比分才会
走到——离线测试、阶段 2 的扫描都碰不到。所以这里不跑代码，只做结构对账：

  1. **类属性**：app 里 `from <内嵌模块> import <类> [as 别名]` 绑定的每个类，
     其 `<别名>.<名字>`（读取）都必须 `hasattr(真实类, 名字)`；
  2. **模块属性**：app 里 `import <内嵌模块> [as 别名]` 绑定的每个模块，
     其 `<别名>.<名字>`（读取）都必须 `hasattr(真实模块, 名字)`。

「内嵌模块」以 `scripts/build_single_file.MODULES` 为准——单文件版里能被这样
引用的，就是这张表里的模块。失败信息逐条给出缺的名字与 app 行号。

扫描器自己也钉住：它必须看得见现行唯一的 `DeepSeekAnalyzer._score_wdl`
调用点（方向锁校验），并且对一个缺名的类确实报红；否则「全绿」可能只是
扫描器瞎了。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import inspect
import io
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'
BUILD = ROOT / 'scripts' / 'build_single_file.py'
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _embedded_modules() -> list[str]:
    tree = ast.parse(BUILD.read_text(encoding='utf-8'))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == 'MODULES' for t in node.targets
        ):
            return list(ast.literal_eval(node.value))
    raise AssertionError('scripts/build_single_file.py 里找不到 MODULES')


def _import_quietly(name: str) -> Any:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return importlib.import_module(name)


def _bindings(tree: ast.AST, modules: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """别名 → 真实类、别名 → 真实模块（只收内嵌模块的 import）。"""
    class_srcs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    module_srcs: dict[str, set[str]] = defaultdict(set)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in modules:
            for alias in node.names:
                class_srcs[alias.asname or alias.name].add((node.module, alias.name))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    module_srcs[alias.asname or alias.name].add(alias.name)

    classes: dict[str, Any] = {}
    for alias, srcs in class_srcs.items():
        found = {id(obj): obj for obj in (getattr(_import_quietly(mod), name, None) for mod, name in srcs)
                 if inspect.isclass(obj)}
        assert len(found) <= 1, f'别名 {alias} 绑定了不止一个类: {sorted(srcs)}'
        if found:
            classes[alias] = next(iter(found.values()))
    mods = {alias: [_import_quietly(m) for m in sorted(srcs)] for alias, srcs in module_srcs.items()}
    return classes, mods


def _attribute_loads(tree: ast.AST, names: set[str]) -> dict[tuple[str, str], list[int]]:
    uses: dict[tuple[str, str], list[int]] = defaultdict(list)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and isinstance(node.value, ast.Name)
            and node.value.id in names
        ):
            uses[(node.value.id, node.attr)].append(node.lineno)
    return uses


def _missing(uses: dict[tuple[str, str], list[int]], targets: dict[str, Any]) -> list[str]:
    out = []
    for (alias, attr), lines in sorted(uses.items()):
        objs = targets[alias] if isinstance(targets[alias], list) else [targets[alias]]
        for obj in objs:
            if not hasattr(obj, attr):
                owner = getattr(obj, '__qualname__', None) or getattr(obj, '__name__', repr(obj))
                out.append(f'{alias}.{attr}（真实对象 {owner} 上没有 `{attr}`）'
                           f' — app_v84_hermes.py 行 {", ".join(map(str, sorted(lines)))}')
    return out


def _scan() -> tuple[dict[tuple[str, str], list[int]], dict[str, Any],
                     dict[tuple[str, str], list[int]], dict[str, Any]]:
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    classes, mods = _bindings(tree, _embedded_modules())
    return (_attribute_loads(tree, set(classes)), classes,
            _attribute_loads(tree, set(mods)), mods)


def test_every_embedded_class_attribute_the_app_reads_exists() -> None:
    class_uses, classes, _, _ = _scan()
    assert 'DeepSeekAnalyzer' in classes, '扫描器没认出 DeepSeekAnalyzer 的 import'
    missing = _missing(class_uses, classes)
    assert not missing, (
        f'app 读取的类属性在真实类上不存在（{len(missing)} 个），'
        '执行到这一行就是 AttributeError：\n  ' + '\n  '.join(missing)
    )


def test_every_embedded_module_attribute_the_app_reads_exists() -> None:
    _, _, module_uses, mods = _scan()
    assert module_uses, '扫描器一个 `<内嵌模块>.<名字>` 都没找到'
    missing = _missing(module_uses, mods)
    assert not missing, (
        f'app 读取的模块属性在真实模块上不存在（{len(missing)} 个）：\n  ' + '\n  '.join(missing)
    )


def test_the_scanner_sees_the_remaining_score_wdl_call_site() -> None:
    """方向锁校验是现行唯一的类面调用。比分落地那处已按禁止首选反推删掉，不恢复。"""
    class_uses, _, _, _ = _scan()
    lines = class_uses.get(('DeepSeekAnalyzer', '_score_wdl'), [])
    assert len(lines) == 1, (
        f'扫描器看见 {len(lines)} 处 DeepSeekAnalyzer._score_wdl，现行只应有方向锁校验一处'
    )
    source = APP.read_text(encoding='utf-8').splitlines()
    line = source[lines[0] - 1]
    assert 'DeepSeekAnalyzer._score_wdl' in line and '_lk_wdl' in line, line


def test_the_scanner_reports_a_missing_name_with_its_line() -> None:
    class _Bare:
        pass

    tree = ast.parse('x = 1\nKls.present\nKls.absent_name\n')
    uses = _attribute_loads(tree, {'Kls'})
    _Bare.present = 1  # type: ignore[attr-defined]
    missing = _missing(uses, {'Kls': _Bare})
    assert len(missing) == 1
    assert 'absent_name' in missing[0] and '行 3' in missing[0], missing
