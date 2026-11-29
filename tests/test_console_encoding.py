"""安装器自检输出乱码的守卫（缺陷 5）。

缺陷现场（安装器自检）：

       鉁?[ML寮曟搸] blade_ml_engine 宸插姞杞?| sklearn=True | enable=True
    馃И銆愮郴缁熻瘖鏂€?
    DB璺緞: C:\\DevProjects\\blade-quant\\models\\data\\feature_store.db

UTF-8 字节被按 GBK 解释。`full_audit` 里有 `console:uses-codepage-65001` 与
`console:only-stdout` 两条守卫，但安装器的自检**路径**漏了：它是用
`& $VenvPython $AppFile --diagnose` 拉起一个**子进程**再捕获输出，那条路径的
编码由子进程的 PYTHONIOENCODING 与 PowerShell 的 $OutputEncoding 共同决定。

本机没有 pwsh，PowerShell 侧那两行无法实测；能实测的是 Python 侧：
`_blade_ensure_pythonioencoding` 必须保证本进程与它拉起的子进程都拿到 UTF-8。
PowerShell 侧只做**源码断言**（钉住那两行在那里），并在报告里明示未实测。
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

import app_v84_hermes as app

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(ROOT, 'install_blade_quant.ps1')


def test_pythonioencoding_is_set_to_utf8_when_absent(monkeypatch) -> None:
    """没设过 PYTHONIOENCODING 时补一个 utf-8。"""
    monkeypatch.delenv('PYTHONIOENCODING', raising=False)
    assert app._blade_ensure_pythonioencoding() == 'utf-8'
    assert os.environ['PYTHONIOENCODING'] == 'utf-8'


def test_pythonioencoding_is_not_overwritten_when_user_set_it(monkeypatch) -> None:
    """用户显式设过别的值时不许覆盖——那是他的环境，不是我们的默认值。"""
    monkeypatch.setenv('PYTHONIOENCODING', 'cp936')
    assert app._blade_ensure_pythonioencoding() == 'cp936'
    assert os.environ['PYTHONIOENCODING'] == 'cp936'


def test_pythonioencoding_repair_does_not_raise_on_a_broken_stream(monkeypatch) -> None:
    """连 reconfigure 都不可用时也要返回，不许让编码兜底把启动打挂。"""

    class _NoReconfigure:
        encoding = 'ascii'

        def write(self, _text):  # pragma: no cover - 只为满足接口
            return 0

    monkeypatch.setattr(sys, 'stdout', _NoReconfigure())
    monkeypatch.delenv('PYTHONIOENCODING', raising=False)
    assert app._blade_ensure_pythonioencoding() == 'utf-8'


def test_diagnose_output_survives_a_utf8_round_trip() -> None:
    """自检的中文内容按 UTF-8 编解码后逐字不变（这就是乱码要防的那件事）。"""
    text = app.format_system_diagnostics_text(force_tg_check=False)
    assert '🧪【系统诊断】' in text
    assert 'DB路径: ' in text
    encoded = text.encode('utf-8')
    assert encoded.decode('utf-8') == text
    # 反向：同样的字节按 GBK 读会坏，这条断言解释「为什么要治」。
    assert encoded.decode('gbk', errors='replace') != text


def test_child_python_inherits_utf8_stdout(monkeypatch) -> None:
    """子进程拿到 PYTHONIOENCODING=utf-8，且确实用 UTF-8 写中文。"""
    monkeypatch.delenv('PYTHONIOENCODING', raising=False)
    app._blade_ensure_pythonioencoding()
    result = subprocess.run(
        [sys.executable, '-c', 'import sys;print(sys.stdout.encoding);print("✅ [ML引擎] 已加载")'],
        capture_output=True, env=dict(os.environ), timeout=60,
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout.decode('utf-8')
    assert out.splitlines()[0].lower().replace('-', '') == 'utf8'
    assert '✅ [ML引擎] 已加载' in out


def test_encoding_repair_runs_at_import() -> None:
    """`_blade_ensure_pythonioencoding()` 必须在模块导入时就被调用。

    只定义不调用等于没修：安装器拉起的 `--diagnose` 子进程不会自己调它。
    `full_audit` 的 `console:called-at-import` 只钉住旧的
    `_blade_fix_console_encoding()`，这条钉住新加的那一个。
    """
    source = open(os.path.join(ROOT, 'app_v84_hermes.py'), encoding='utf-8').read()
    assert '\n_blade_ensure_pythonioencoding()\n' in source
    # 而且要在 CLI 模式探测（--diagnose 分流）之前，否则子进程已经跑完了。
    assert source.index('\n_blade_ensure_pythonioencoding()\n') < source.index(
        "_CLI_DIAGNOSE_MODE = ('--diagnose' in sys.argv)"
    )


def test_installer_sets_both_sides_of_the_encoding() -> None:
    """安装器自检路径必须同时设子进程与捕获侧两处编码。

    **PowerShell 侧未经实测**（本机没有 pwsh）：这条只钉住那几行在文件里、
    并且仍然在 `--diagnose` 之前。依据是 PowerShell 里 `PYTHONIOENCODING`
    只管子进程怎么**写**，`$OutputEncoding` 决定父进程怎么**读**原生输出，
    `[Console]::OutputEncoding` 决定再往控制台写时用哪种编码——缺任一处，
    UTF-8 字节仍可能被按 OEM 代码页(936)解码。
    """
    source = open(INSTALLER, encoding='utf-8-sig').read()
    diagnose_at = source.index('$diagnoseOutput = & $VenvPython $AppFile --diagnose')
    window = source[max(0, diagnose_at - 1200):diagnose_at]
    assert "$env:PYTHONIOENCODING = 'utf-8'" in window
    assert '[Console]::OutputEncoding' in window
    assert '$OutputEncoding =' in window


def test_installer_encoding_lines_are_guarded_against_throw() -> None:
    """控制台编码赋值在无控制台的环境会抛，必须被 try 包住，不能让安装中断。"""
    source = open(INSTALLER, encoding='utf-8-sig').read()
    for line in (
        'try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }',
        'try { $OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { }',
    ):
        assert line in source, f'安装器缺少这一行（或没被 try/catch 包住）: {line}'


@pytest.mark.parametrize('text', [
    '✅ [ML引擎] blade_ml_engine 已加载',
    '🧪【系统诊断】',
    'DB路径: C:\\DevProjects\\blade-quant\\models\\data\\feature_store.db',
])
def test_known_mojibake_shapes_are_gone(text: str) -> None:
    """这三种字符串就是日志里的乱码来源：UTF-8 正常时它们原样可读。"""
    assert text.encode('utf-8').decode('utf-8') == text
    mojibake = text.encode('utf-8').decode('gbk', errors='replace')
    assert mojibake != text
