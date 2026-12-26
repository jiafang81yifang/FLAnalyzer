"""单文件内嵌模块的**注册顺序**守卫：`blade_ml_engine` 必须先于 `blade_deepseek_pipeline`。

## 为什么需要这个守卫

`blade_deepseek_pipeline.DeepSeekAnalyzer` 的**类体**里取用了 `blade_ml_engine`
的常量（池标签 `POOL_TAG_*` = `blade_ml_engine.POOL_*`；用户 2026-12-08 要求
复用、不另立字面量）。而**类体是在模块执行时求值的**，不是调用时才求值。

单文件版按 `build_single_file.MODULES` 的顺序逐个 `exec` 注册内嵌模块。
若 `blade_ml_engine` 排在 `blade_deepseek_pipeline` 之后，后者执行到类体时
`import blade_ml_engine` 必然 `ModuleNotFoundError` —— 整个单文件版启动即崩
（已实测：`File "<embedded:blade_deepseek_pipeline>", line 6709, in
DeepSeekAnalyzer … ModuleNotFoundError: No module named 'blade_ml_engine'`）。

这个坑极易被「整理成字母序」改回去，所以钉两条：

  1. **静态**：`MODULES` 里 `blade_ml_engine` 的下标 **小于**
     `blade_deepseek_pipeline` 的下标；
  2. **行为**：真的按 `MODULES` 顺序执行内嵌块后，
     `blade_deepseek_pipeline` 的类体求值时 `blade_ml_engine` 常量已存在。

第 2 条带**反证**：把顺序反过来跑同一段内嵌块，必须 `ModuleNotFoundError`。
没有反证的话，「顺序对了」可能只是因为内嵌块本身能跑，跟顺序无关。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
for extra in (str(ROOT), str(SCRIPTS)):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import build_single_file

ML = 'blade_ml_engine'
PIPE = 'blade_deepseek_pipeline'
START = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
END = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'


# --------------------------------------------------------------------------- #
# 1. 静态守卫：MODULES 下标
# --------------------------------------------------------------------------- #
def test_ml_engine_is_registered_before_the_pipeline() -> None:
    """`blade_ml_engine` 必须排在 `blade_deepseek_pipeline` 之前。

    顺序反了的话，管道模块执行到类体时 `import blade_ml_engine` 会失败
    （见本文件头注释里那段实测栈）。
    """
    modules = list(build_single_file.MODULES)
    assert modules.count(ML) == 1, modules
    assert modules.count(PIPE) == 1, modules
    assert modules.index(ML) < modules.index(PIPE), (
        f'{ML} 必须排在 {PIPE} 之前（当前 {ML}=#{modules.index(ML)}、'
        f'{PIPE}=#{modules.index(PIPE)}）。顺序反了单文件版会在类体求值时 '
        "ModuleNotFoundError。别把这个顺序「整理」回去。"
    )
    # 管道审计要读缺赔目录。目录模块若后注册，单文件启动时会拿到空集合，
    # 把胜其它/平其它/负其它误报成市场缺项。
    assert modules.index('score_matrix_attribution') < modules.index(PIPE)


def test_missing_pool_constants_raise_a_self_explaining_error(tmp_path: Path) -> None:
    """旧版 `blade_ml_engine`（无 `POOL_*`）必须给出**点明两边**的错误，而不是裸 AttributeError。

    实测过的坑：拿本分支的 `blade_deepseek_pipeline.py` 配 PR #124 之前的
    `blade_ml_engine.py`，整棵测试树崩在收集期，报
    `AttributeError: module 'blade_ml_engine' has no attribute 'POOL_HOT'` ——
    报错点在类体，读者看不出是「两个文件版本不配套」。

    这里在子进程里复刻那个混合树，断言错误信息同时提到缺的常量名与 ml_engine。
    也断言**不静默降级**（不返回字面量兜底）：兜底等于留第二份口径。
    """
    lone = tmp_path / 'old_ml'
    lone.mkdir()
    shutil.copy2(ROOT / f'{PIPE}.py', lone / f'{PIPE}.py')
    # 一个「有 module 但没有 POOL_*」的旧 ml_engine。
    (lone / f'{ML}.py').write_text(
        '"""Old blade_ml_engine without POOL_* (pre-#124)."""\n'
        'SKLEARN_OK = False\n',
        encoding='utf-8',
    )
    probe = lone / 'probe.py'
    probe.write_text(
        'import sys\n'
        f'sys.path.insert(0, {str(lone)!r})\n'
        f'import {PIPE}\n'
        'print("UNEXPECTEDLY_OK")\n',
        encoding='utf-8',
    )
    env = {
        key: value for key, value in __import__('os').environ.items()
        if key not in ('PYTHONPATH', 'BLADE_PREFER_SIBLING_MODULES')
    } | {'PYTHONIOENCODING': 'utf-8'}
    proc = subprocess.run(
        [sys.executable, str(probe)],
        cwd=str(lone), capture_output=True, text=True, timeout=300, check=False, env=env,
    )
    assert proc.returncode != 0, (
        '旧 ml_engine 居然能让管道模块导入 —— 说明池标签被静默兜底了：\n'
        + (proc.stdout or '') + (proc.stderr or '')
    )
    text = (proc.stdout or '') + (proc.stderr or '')
    assert 'RuntimeError' in text, text
    assert 'POOL_HOT' in text, text
    assert ML in text, text
    # 明确禁止绕过的提示要在（防止下一个人改成「兜底字面量」）。
    assert '不要在本模块另写一份字面量' in text, text
    assert 'UNEXPECTEDLY_OK' not in text, text


def test_the_order_is_documented_next_to_the_list() -> None:
    """顺序的原因必须写在 `MODULES` 旁边，否则下一个人只看到「顺序怪」就会改回去。"""
    source = (SCRIPTS / 'build_single_file.py').read_text(encoding='utf-8')
    head = source[:source.index(START)]
    assert ML in head, '没在 MODULES 附近找到 blade_ml_engine 的说明'
    # 两句关键语义都要在：先于 + 类体取用常量。
    window = head[max(0, head.index('MODULES = [')):]
    assert '先于' in window or '之前' in window, window[:600]
    assert '类体' in window, window[:600]


# --------------------------------------------------------------------------- #
# 2. 行为守卫：真的按 MODULES 顺序执行内嵌块
# --------------------------------------------------------------------------- #
_EXEC_PRELUDE = textwrap.dedent('''
    import json, sys
    from pathlib import Path

    single = Path(sys.argv[1]).read_text(encoding='utf-8')
    start = %(start)r
    end = %(end)r
    block = single.split(start, 1)[1].split(end, 1)[0]

    # 不清 sys.path（那会连标准库一起清掉）。子进程的 cwd 是 dist/，没有同名
    # 兄弟 .py；父进程传进来的环境已去掉了 PYTHONPATH，所以 `import blade_ml_engine`
    # 只能命中内嵌块注册进 sys.modules 的那一份。
    ns = {'__name__': 'order_probe'}
    exec(compile(block, 'embedded', 'exec'), ns)

    pipe = sys.modules['blade_deepseek_pipeline']
    print('POOL_TAG_HOT=' + str(pipe.DeepSeekAnalyzer.POOL_TAG_HOT))
    print('POOL_TAG_OUT=' + str(pipe.DeepSeekAnalyzer.POOL_TAG_OUT))
    print('ORDER_OK')
''')


def _build_single(dst: Path) -> Path:
    """在沙箱里构建单文件产物（仓库根一个字节都不动）。"""
    shutil.copy2(ROOT / 'app_v84_hermes.py', dst / 'app_v84_hermes.py')
    for module in build_single_file.MODULES:
        shutil.copy2(ROOT / f'{module}.py', dst / f'{module}.py')
    (dst / 'scripts').mkdir(exist_ok=True)
    shutil.copy2(SCRIPTS / 'build_single_file.py', dst / 'scripts' / 'build_single_file.py')
    shutil.copytree(ROOT / 'knowledge_base', dst / 'knowledge_base')
    proc = subprocess.run(
        [sys.executable, str(dst / 'scripts' / 'build_single_file.py')],
        cwd=str(dst), capture_output=True, text=True, timeout=300, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return dst / 'dist' / 'app_v84_hermes_single.py'


def _run_order_probe(single: Path) -> subprocess.CompletedProcess:
    env = {
        key: value for key, value in __import__('os').environ.items()
        if key not in ('PYTHONPATH', 'BLADE_PREFER_SIBLING_MODULES')
    } | {'PYTHONIOENCODING': 'utf-8'}
    return subprocess.run(
        [sys.executable, '-c', _EXEC_PRELUDE % {'start': START, 'end': END}, str(single)],
        cwd=str(single.parent), capture_output=True, text=True, timeout=300, check=False, env=env,
    )


def test_pipeline_class_body_sees_ml_engine_constants_after_build(tmp_path: Path) -> None:
    """行为守卫：内嵌块执行完，管道类体里的池标签常量已经就位。

    这条不查源码文本，查**真的执行**：沙箱里构建单文件，再只执行那段内嵌块，
    然后读 `DeepSeekAnalyzer.POOL_TAG_*`。
    """
    single = _build_single(tmp_path)
    proc = _run_order_probe(single)
    assert proc.returncode == 0, (
        '内嵌块执行失败 —— 多半是 MODULES 顺序被改回去了：\n'
        + (proc.stdout or '') + (proc.stderr or '')
    )
    assert 'ORDER_OK' in proc.stdout, proc.stdout + proc.stderr
    assert 'POOL_TAG_HOT=市热' in proc.stdout, proc.stdout
    assert 'POOL_TAG_OUT=不在池' in proc.stdout, proc.stdout


def test_reversing_the_order_really_breaks_the_build(tmp_path: Path) -> None:
    """反证：`blade_ml_engine` 不可用时，管道模块的类体必然 `ModuleNotFoundError`。

    没有这条，「顺序对了」可能只是碰巧 —— 反证证明**顺序确实是必要条件**。
    做法：把管道模块单独拷到一个没有 `blade_ml_engine.py` 的目录里执行，
    等价于「ml_engine 还没被注册就先执行管道」。
    """
    lone = tmp_path / 'no_ml'
    lone.mkdir()
    shutil.copy2(ROOT / f'{PIPE}.py', lone / f'{PIPE}.py')
    probe = lone / 'probe.py'
    probe.write_text(
        'import sys\n'
        f'sys.path.insert(0, {str(lone)!r})\n'
        f'import {PIPE}\n'
        'print("UNEXPECTEDLY_OK")\n',
        encoding='utf-8',
    )
    env = {
        key: value for key, value in __import__('os').environ.items()
        if key not in ('PYTHONPATH', 'BLADE_PREFER_SIBLING_MODULES')
    } | {'PYTHONIOENCODING': 'utf-8'}
    proc = subprocess.run(
        [sys.executable, str(probe)],
        cwd=str(lone), capture_output=True, text=True, timeout=300, check=False, env=env,
    )
    assert proc.returncode != 0, (
        '没有 blade_ml_engine 时管道模块居然能导入 —— 说明它的类体并不依赖 ml_engine，'
        '那这条顺序守卫的前提就不成立了：\n' + (proc.stdout or '') + (proc.stderr or '')
    )
    assert 'ModuleNotFoundError' in (proc.stderr or ''), proc.stdout + proc.stderr
    assert ML in (proc.stderr or ''), proc.stdout + proc.stderr
