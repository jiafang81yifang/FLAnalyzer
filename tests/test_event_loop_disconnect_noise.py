"""Windows 上 `_call_connection_lost` 的 10054 刷屏必须降级成一行日志。

用户 2026-12-06 贴的堆栈：

    Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)
    ...
    ConnectionResetError: [WinError 10054] 远程主机强迫关闭了一个现有的连接。

它是 CPython 在 Windows 上的已知形状：transport 在远端已关闭时执行
`sock.shutdown(SHUT_RDWR)`，异常被 loop 的**默认异常处理器**捕获并打印整段
traceback。业务没坏，坏的是日志。

本文件的守卫分五组：

1. **判据**：`is_peer_closed_disconnect` 只看类型 + 错误码。Windows 的 10054、
   Linux 的 ECONNRESET/EPIPE/ENOTCONN 都算；`RuntimeError`、`ValueError`、
   `TimeoutError`、`CancelledError` 一律不算——「非断连照原样打印」靠的就是它。
2. **降级成一行**：`ConnectionResetError` 走 handler 时只打一行
   `[事件循环] 连接被远端关闭`，且**不含** traceback。
3. **其它异常原样打印**：同一 handler 下 `RuntimeError` 仍然交给
   `loop.default_exception_handler`，日志里照旧带着完整 exc_info。
4. **作用域**：`install_peer_closed_filter` 只改传入的那个 loop，
   `asyncio.get_event_loop_policy()` 的默认策略与其它 loop 未被触碰；重复安装
   不会把 handler 套成链。
5. **真实回调路径**：`call_soon` 里的回调抛 10054 时 loop 继续跑完。

全部在 Linux 上可跑：`ConnectionResetError` 与 errno 都是纯构造，
Windows 的 `winerror=10054` 用 `setattr` 打上去（CPython 的 `OSError` 允许），
不依赖任何 Windows API。
"""

from __future__ import annotations

import asyncio
import errno
import logging
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import okooo_api_sniffer as sniffer_mod


# --------------------------------------------------------------------------- #
# 夹具：一条带 Windows 错误码的 ConnectionResetError（Linux 上构造）
# --------------------------------------------------------------------------- #
def _win10054() -> ConnectionResetError:
    """复刻 Windows 上 transport 抛的那个异常对象。

    CPython 在 Windows 里构造出的是 `ConnectionResetError(10054, '...')`，
    `winerror` 由 `OSError.__init__` 填。Linux 上我们手工打上 `winerror`，
    并保留 errno=10054 这一侧——两条路径都在判据的码表里。
    """
    exc = ConnectionResetError(10054, '远程主机强迫关闭了一个现有的连接。')
    exc.winerror = 10054
    return exc


def _run_one_callback(loop: asyncio.AbstractEventLoop, exc: BaseException) -> None:
    """把 `exc` 当成一个回调里抛出的异常交给 loop 的异常处理链。

    `Handle._run` 走的正是 `call_exception_handler`，这里直接调它，
    与 `_call_connection_lost` 被 `call_soon` 驱动时是同一条路径。
    """
    loop.call_exception_handler({
        'message': 'Exception in callback _ProactorBasePipeTransport._call_connection_lost(None)',
        'exception': exc,
        'transport': None,
        'protocol': None,
    })


@pytest.fixture()
def loop():
    """一条**测试自己**创建的 loop；不装任何全局策略。"""
    _loop = asyncio.new_event_loop()
    try:
        yield _loop
    finally:
        if not _loop.is_closed():
            _loop.close()


# --------------------------------------------------------------------------- #
# 1. 判据：类型 + 错误码
# --------------------------------------------------------------------------- #
def test_winerror_10054_is_recognised_as_a_peer_close() -> None:
    assert sniffer_mod.is_peer_closed_disconnect(_win10054()) is True


@pytest.mark.parametrize('code', [
    errno.ECONNRESET, errno.ECONNABORTED, errno.EPIPE, errno.ESHUTDOWN, errno.ENOTCONN,
])
def test_posix_connection_errnos_are_recognised(code: int) -> None:
    """非 Windows 平台没有 Proactor，同一类断连以这些 errno 出现，也要认。"""
    assert sniffer_mod.is_peer_closed_disconnect(ConnectionResetError(code, 'closed')) is True


def test_connection_error_without_an_errcode_still_counts() -> None:
    """transport 会抛无参 `ConnectionResetError()`；不认它等于把噪音放回去。"""
    assert sniffer_mod.is_peer_closed_disconnect(ConnectionResetError()) is True


@pytest.mark.parametrize('exc', [
    RuntimeError('回调里的真实 bug'),
    ValueError('解析失败'),
    KeyError('missing'),
    TimeoutError('超时'),
    OSError(errno.EACCES, '权限不足'),
    asyncio.CancelledError(),
])
def test_real_errors_are_never_treated_as_disconnects(exc: BaseException) -> None:
    """**这条是「不吞真实异常」的核心判据**：类型不对就一律 False。"""
    assert sniffer_mod.is_peer_closed_disconnect(exc) is False


def test_none_context_is_not_a_disconnect() -> None:
    assert sniffer_mod.is_peer_closed_disconnect(None) is False


# --------------------------------------------------------------------------- #
# 2. 降级：只打一行，没有 traceback
# --------------------------------------------------------------------------- #
def test_a_peer_close_becomes_one_readable_line(loop, capsys) -> None:
    assert sniffer_mod.install_peer_closed_filter(loop) is True
    _run_one_callback(loop, _win10054())
    out = capsys.readouterr().out

    assert '[事件循环] 连接被远端关闭' in out
    assert 'WinError 10054' in out
    # 一行就是一行：没有 traceback，也没有默认处理器那段 "Unhandled exception" 头
    assert 'Traceback (most recent call last)' not in out
    assert 'Unhandled exception in event loop' not in out
    assert out.strip().count('\n') == 0, out


def test_the_line_says_which_callback_was_involved(loop, capsys) -> None:
    """保留 `context['message']`，否则同一行日志分不清断的是哪条回调。"""
    sniffer_mod.install_peer_closed_filter(loop)
    _run_one_callback(loop, ConnectionResetError(errno.ECONNRESET, 'reset'))
    out = capsys.readouterr().out
    assert 'errno 104' in out
    assert '_call_connection_lost' in out


# --------------------------------------------------------------------------- #
# 3. 其它异常：照原样交给默认处理器（traceback 仍在）
# --------------------------------------------------------------------------- #
def test_a_real_error_still_reaches_the_default_handler(loop, caplog) -> None:
    """非断连异常必须**带 exc_info** 落到 asyncio 的 logger 上。

    判据用 logging 记录（`record.exc_info` 非空）而不是日志文本：
    文本匹配会把「恰好打印了某个词」当成通过，正是本次要避免的写法。
    """
    sniffer_mod.install_peer_closed_filter(loop)
    boom = RuntimeError('回调里的真实 bug')
    with caplog.at_level(logging.ERROR, logger='asyncio'):
        _run_one_callback(loop, boom)

    records = [r for r in caplog.records if r.name == 'asyncio']
    assert records, '真实异常必须留给 asyncio 的默认处理器打印'
    assert any(r.exc_info and r.exc_info[1] is boom for r in records), (
        '默认处理器必须收到 exc_info（即完整 traceback），不能被降级成一行'
    )
    assert any('_call_connection_lost' in r.getMessage() for r in records)
    assert not any('[事件循环]' in r.getMessage() for r in records)


def test_a_real_error_keeps_its_traceback_in_the_log(loop, caplog) -> None:
    """同一条路径的另一种观察：默认处理器把异常**连同 traceback** 交给 `asyncio` logger。

    这里用 caplog 而不是 capfd：pytest 会先截住 logging 记录，落到 fd 的时机不确定；
    「有没有 traceback」的判据本身就是 `record.exc_info` / 格式化后的文本。
    """
    sniffer_mod.install_peer_closed_filter(loop)
    with caplog.at_level(logging.ERROR, logger='asyncio'):
        _run_one_callback(loop, ZeroDivisionError('division by zero'))
    assert 'ZeroDivisionError' in caplog.text
    assert 'division by zero' in caplog.text
    assert any(r.exc_info is not None for r in caplog.records), (
        '真实异常必须带 exc_info 落日志，否则就丢了 traceback'
    )
    assert '[事件循环] 连接被远端关闭' not in caplog.text


# --------------------------------------------------------------------------- #
# 4. 作用域：只改这一个 loop
# --------------------------------------------------------------------------- #
def test_only_the_given_loop_is_touched() -> None:
    """装在一个 loop 上，另一个 loop 的处理器必须仍是默认（None）。"""
    filtered = asyncio.new_event_loop()
    untouched = asyncio.new_event_loop()
    try:
        assert sniffer_mod.install_peer_closed_filter(filtered) is True
        assert filtered.get_exception_handler() is not None
        assert untouched.get_exception_handler() is None
    finally:
        filtered.close()
        untouched.close()


def test_the_global_event_loop_policy_is_not_replaced() -> None:
    """不许改全局策略：装过滤器前后 `get_event_loop_policy()` 还是同一个对象。"""
    before = asyncio.get_event_loop_policy()
    _loop = asyncio.new_event_loop()
    try:
        sniffer_mod.install_peer_closed_filter(_loop)
        assert asyncio.get_event_loop_policy() is before
    finally:
        _loop.close()


def test_installing_twice_does_not_stack_handlers(loop, capsys) -> None:
    """Streamlit 每次 rerun 都会重跑脚本顶层：重复安装必须是幂等的。"""
    assert sniffer_mod.install_peer_closed_filter(loop) is True
    first = loop.get_exception_handler()
    assert sniffer_mod.install_peer_closed_filter(loop) is True
    assert loop.get_exception_handler() is first

    _run_one_callback(loop, _win10054())
    out = capsys.readouterr().out
    assert out.count('[事件循环] 连接被远端关闭') == 1, out


def test_a_closed_loop_is_left_alone() -> None:
    """已关闭的 loop 上装不了——返回 False，且不抛。"""
    _loop = asyncio.new_event_loop()
    _loop.close()
    assert sniffer_mod.install_peer_closed_filter(_loop) is False


def test_the_existing_handler_is_chained_not_dropped() -> None:
    """loop 上原来就有处理器时，非断连异常要先交给它，不能直接吞掉。"""
    _loop = asyncio.new_event_loop()
    seen: list[BaseException | None] = []

    def _previous(_loop_: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        seen.append(context.get('exception'))

    try:
        _loop.set_exception_handler(_previous)
        sniffer_mod.install_peer_closed_filter(_loop)
        boom = RuntimeError('still mine')
        _run_one_callback(_loop, boom)
    finally:
        _loop.close()
    assert seen == [boom]


def test_installing_from_another_thread_schedules_onto_the_loop() -> None:
    """Streamlit 脚本线程去装服务器 loop：必须经 `call_soon_threadsafe`，
    且 loop 跑起来之后处理器真的生效。"""
    target = asyncio.new_event_loop()
    try:
        assert sniffer_mod.install_peer_closed_filter(target, from_other_thread=True) is True
        # 还没跑到 loop 上：处理器尚未落地（这正说明没有跨线程直接写）
        assert target.get_exception_handler() is None
        target.call_soon(target.stop)
        target.run_forever()
        assert target.get_exception_handler() is not None
    finally:
        if not target.is_closed():
            target.close()


# --------------------------------------------------------------------------- #
# 5. 真实回调路径：远端断开时 loop 仍跑完
# --------------------------------------------------------------------------- #
def test_a_callback_that_raises_10054_logs_one_line_and_keeps_the_loop_alive(capsys) -> None:
    """端到端形状：`call_soon` 里抛 10054 → handler 降级 → loop 继续跑完。

    这是 `_call_connection_lost` 被 `call_soon` 驱动的真实形态：异常发生在
    回调里，处理器决定打什么。断言 loop 没有被这个异常打断。
    """
    _loop = asyncio.new_event_loop()
    finished: list[str] = []

    def _lost() -> None:
        raise _win10054()

    def _after() -> None:
        finished.append('after')

    try:
        sniffer_mod.install_peer_closed_filter(_loop)
        _loop.call_soon(_lost)
        _loop.call_soon(_after)
        _loop.call_soon(_loop.stop)
        _loop.run_forever()
    finally:
        _loop.close()

    out = capsys.readouterr().out
    assert finished == ['after'], '断连噪音不许打断 loop 里后续的回调'
    assert '[事件循环] 连接被远端关闭' in out
    assert 'Traceback' not in out


def test_a_real_error_raised_in_a_callback_is_still_reported(caplog) -> None:
    """同一条回调路径上的真实异常：handler 不降级它，默认处理器照旧报出来。"""
    _loop = asyncio.new_event_loop()

    def _boom() -> None:
        raise RuntimeError('回调里的真实 bug')

    try:
        sniffer_mod.install_peer_closed_filter(_loop)
        with caplog.at_level(logging.ERROR, logger='asyncio'):
            _loop.call_soon(_boom)
            _loop.call_soon(_loop.stop)
            _loop.run_forever()
    finally:
        _loop.close()

    assert 'RuntimeError' in caplog.text
    assert '回调里的真实 bug' in caplog.text
    assert '[事件循环] 连接被远端关闭' not in caplog.text


# --------------------------------------------------------------------------- #
# 6. 仓库级守卫：不许用「一刀切」的修法，且 app 确实接上了过滤器
# --------------------------------------------------------------------------- #
APP = ROOT / 'app_v84_hermes.py'
SNIFFER = ROOT / 'okooo_api_sniffer.py'

#: 用户明确禁止的三种修法。任何一处出现都算把真实异常一起吞掉：
#:   * `set_event_loop_policy(...)` —— 换全局策略，进程里所有 loop 都变了；
#:   * `sys.excepthook = ...`       —— 未捕获异常一刀切；
#:   * `proactor_events.* = ...`    —— monkeypatch 标准库。
_FORBIDDEN_SCOPES = (
    'set_event_loop_policy(',
    'sys.excepthook =',
    'proactor_events.',
)


def _mask_tokens(path: Path, token_types: tuple[int, ...]) -> str:
    """把指定类型的 token 掩成空格（保持行列），返回源码文本。

    注释/文档里会提到这些 API（本文件与 app 的 docstring 都要提），所以判据必须
    排除它们，否则守卫会被自己的解释文字触发。
    """
    import io
    import tokenize

    text = path.read_text(encoding='utf-8')
    lines = [list(line) for line in text.splitlines(True)]
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type not in token_types:
            continue
        (srow, scol), (erow, ecol) = tok.start, tok.end
        for row in range(srow, erow + 1):
            line = lines[row - 1]
            start = scol if row == srow else 0
            end = ecol if row == erow else len(line)
            for col in range(start, min(end, len(line))):
                if line[col] != '\n':
                    line[col] = ' '
    return ''.join(''.join(line) for line in lines)


def _source_without_strings(path: Path) -> str:
    """只剩代码：字符串字面量与注释都被掩掉（用于「不许出现」的判据）。"""
    import tokenize
    return _mask_tokens(path, (tokenize.STRING, tokenize.COMMENT))


def _code_without_comments(path: Path) -> str:
    """代码 + 字符串字面量，只掩掉注释（用于「必须出现」的判据）。"""
    import tokenize
    return _mask_tokens(path, (tokenize.COMMENT,))


def test_neither_module_hijacks_a_global_hook() -> None:
    """作用域守卫：两个文件都不许改全局策略 / 全局 excepthook / patch 标准库。

    这是用户 `不许` 条款的直接落地：真实回调异常必须照原样打印，那就不能
    从进程级开关上下手。
    """
    for path in (APP, SNIFFER):
        code = _source_without_strings(path)
        for needle in _FORBIDDEN_SCOPES:
            assert needle not in code, f'{path.name} 里出现了被禁止的全局修法：{needle}'


def test_the_app_installs_the_filter_on_the_streamlit_server_loop() -> None:
    """app 必须真的对 Streamlit 服务器那个 loop 装过滤器。

    只钉「调用了」不够：早先那版 helper 装在了**当前线程**的 loop 上，
    而脚本线程没有 running loop，于是每次 rerun 都静默 return —— 等于没修。
    （app 里用 `getattr(_sniff_mod, 'install_peer_closed_filter', None)` 取函数，
    所以这里按调用形态找，而不是找那个字面名字。）
    """
    code = _code_without_comments(APP)
    assert 'install_peer_closed_filter' in code          # 名字作为 getattr 的键出现
    assert '_async_objs' in code
    assert 'from_other_thread=True' in code


def test_the_sniffer_installs_the_filter_inside_its_own_run() -> None:
    """嗅探器自己的 loop（`asyncio.run` 新建 / 独立线程里那个）也要装。"""
    code = _source_without_strings(SNIFFER)
    assert 'install_peer_closed_filter(asyncio.get_running_loop())' in code


def test_the_old_string_matching_helper_is_gone() -> None:
    """旧 helper 按 traceback 文本匹配（`'_call_connection_lost' in text`）且从未被
    调用；留着它会让人以为噪音已经处理过了。"""
    code = _source_without_strings(APP)
    assert '_blade_quiet_asyncio_noise' not in code
    assert "_noise = (" not in code


# --------------------------------------------------------------------------- #
# 7. app 侧接线：装到的是 Streamlit 服务器那个 loop，不是脚本线程的 loop
# --------------------------------------------------------------------------- #
def test_the_app_wires_the_filter_onto_the_streamlit_server_loop(monkeypatch) -> None:
    """直接调用 app 的接线函数，断言处理器落在**服务器 loop** 上。

    脚本线程自己没有 running loop（Streamlit 用一个常驻但不运行的 loop 装给
    脚本线程），所以「在当前线程里 `get_running_loop()` 装」永远装不上——这正是
    旧 helper 静默失效的原因。这里用假 runtime 把那个 loop 递进来验证。
    """
    import types

    app = __import__('app_v84_hermes')

    server_loop = asyncio.new_event_loop()
    fake_runtime = types.SimpleNamespace(
        _async_objs=types.SimpleNamespace(eventloop=server_loop),
    )
    fake_module = types.SimpleNamespace(
        exists=lambda: True,
        get_instance=lambda: fake_runtime,
    )
    try:
        monkeypatch.setattr('streamlit.runtime', fake_module, raising=False)
        assert app._install_event_loop_disconnect_filter() is None
        # 跨线程安装要排队到 loop 上，等它跑一轮
        server_loop.call_soon(server_loop.stop)
        server_loop.run_forever()
        assert server_loop.get_exception_handler() is not None
    finally:
        server_loop.close()
