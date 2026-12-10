"""澳客移动端（m.okooo.com）全维度接口嗅探器：Playwright 按需抓包，落盘 JSON。

定位
----
这是**按需工具**，不是默认抓取链路。它需要真实浏览器与真实网络，只在你明确
要求「把这场比赛的接口报文抓下来」时才跑：

    python okooo_api_sniffer.py "https://m.okooo.com/soccer/match/1234567/"
    python app_v84_hermes.py --sniff-okooo "https://m.okooo.com/soccer/match/1234567/"

抓回来的 JSON 只落盘，供人工或下游自行读取。
（原 `--parse-okooo-json` 与它的映射器 `okooo_sniffed_parser` 已随研判引擎
一并移除，本模块不再链接到任何解析器。）

Playwright 为什么必须惰性导入
-----------------------------
Playwright 在 `requirements-browser.txt` 里单列，**不在** `requirements.txt`：普通
用户不需要多下 54MB wheel + 415MB 内核。但本模块会被 `scripts/build_single_file.py`
内嵌进 `app_v84_hermes.py`，所以模块顶层一旦出现 `import playwright`，没装浏览器的
用户跑 `--diagnose` 就会在启动第一步 ImportError，整个程序起不来。因此：

* 顶层只允许标准库；
* Playwright 只在 `_load_playwright()` 里 import（函数体内），没装时抛
  `PlaywrightUnavailable`，带一条**中文、可直接照抄**的安装命令；
* 守卫 `tests/test_okooo_playwright_guard.py` 用 AST 钉住"全仓任何引用 playwright
  的模块都不许在模块顶层导入它"。

`resource_type == "document"` 的取舍
-----------------------------------
移动端详情页的整页 HTML 也走 `document`，用户原代码把它一并截获。首屏 HTML 里确实
夹着服务端直出的赔率片段，保留有价值——但必须限体积：一场比赛的整页 HTML 可达数百
KB，几个标签页切换下来 JSON 能撑到几十 MB，后续解析和落盘都会被拖垮。因此
`_is_target_api` 放行后还有 `MAX_BODY_BYTES`（2MB）硬上限，超限只记 URL 与字节数，
不记正文（`skipped="body_too_large"`）。

抓取值 vs 合成值
----------------
本模块**只产出抓取值**：每条记录都带 `source="browser_network_capture"`，摘要里
`provenance="playwright_live_capture"`。它不做任何补数、不填任何默认赔率。
"没抓到"就是没抓到，由解析层决定怎么标合成。
"""
from __future__ import annotations

import argparse
import asyncio
import errno
import json
import re
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

#: 单条响应正文的硬上限。超过只记 URL/长度，不记正文（见模块 docstring）。
MAX_BODY_BYTES = 2 * 1024 * 1024

#: 导出目录。`reports/` 是本仓库既有的缓存/对账目录，且已被测试重定向到 tmp。
DEFAULT_OUTPUT_DIR = 'reports'

#: 记录里统一的来源标记：这些数据是浏览器网络层截获的原文，不是推导/补数。
CAPTURE_SOURCE = 'browser_network_capture'

#: 需要逐个触摸切换的四个数据标签页。
DEFAULT_TABS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('欧赔/百家欧赔', ('欧赔', '百家欧赔', '欧指')),
    ('亚盘/让球盘', ('亚盘', '亚指', '让球')),
    ('大小球/进球数', ('大小球', '大小', '进球数')),
    ('必发盈亏/交易', ('必发', '盈亏', '交易', '必发指数')),
)

_IGNORE_EXT = ('.png', '.jpg', '.jpeg', '.gif', '.css', '.js', '.woff', '.svg', '.ico')
_AD_HOSTS = ('hm.baidu.com', 'cnzz.com', 'google', 'umeng')
_TARGET_KEYWORDS = (
    'odds', 'betfair', 'asia', 'overunder', 'daxiao', 'yapan',
    'oupei', 'bifa', 'ajax', 'match', 'data',
)

#: 远端已经挂断连接时，`socket.shutdown()` 在各平台报的错误码。
#: `ConnectionResetError` 的 errno 不一定是 ECONNRESET：Linux 上对端先 close 常是
#: ENOTCONN(107)/EPIPE(32)/ECONNABORTED(103)，macOS 上已 shutdown 过是 EINVAL(22)。
#: Windows 则把 WSAECONNRESET(10054) 放进 `winerror`，`errno` 可能是 0 甚至同值——
#: 所以下面同时收 Windows 码，两种落点都能命中。
_PEER_CLOSED_ERRNOS: frozenset[int] = frozenset({
    errno.ECONNRESET,    # 104；Windows 同一含义的 WinError 是 10054
    errno.ECONNABORTED,  # 103
    errno.EPIPE,         # 32
    errno.ESHUTDOWN,     # 108
    errno.ENOTCONN,      # 107
    errno.EINVAL,        # macOS：socket 已 shutdown/关闭后再次 shutdown
})

#: Windows 的 `WinError` 码，与上面同义。Python 在 Windows 上把
#: `OSError.winerror` 设为 10054 一类；`errno` 可能是 0，所以必须单独看。
_PEER_CLOSED_WINERRORS: frozenset[int] = frozenset({
    10054,  # WSAECONNRESET 远程主机强迫关闭了一个现有的连接
    10053,  # WSAECONNABORTED 软件导致连接中止
    10058,  # WSAESHUTDOWN 传输端点已发送数据后无法再发送
    10038,  # WSAENOTSOCK 句柄已不是有效 socket
})

#: 判据统一成一张码表：`winerror` 与 `errno` 都按它比。
#: Windows 的码也收进 `errno` 一侧——有的路径把 10054 直接塞在 errno 里，
#: 而 10054 在任何 POSIX 平台上都不是合法 errno，不会有误伤。
_PEER_CLOSED_CODES: frozenset[int] = _PEER_CLOSED_ERRNOS | _PEER_CLOSED_WINERRORS

#: 断连降级后打的那一行。测试与运维都按这一行 grep，措辞改动会同时改动报告。
_PEER_CLOSED_LOG_PREFIX = '[事件循环] 连接被远端关闭'

#: 已装过处理器的 loop 上的标记。Streamlit 每次 rerun 都会重跑脚本顶层，
#: 不挡住就会一层层套 handler（链越套越长，最后每个回调异常过 N 个闭包）。
_FILTER_ATTR = '_flanalyzer_peer_closed_filter'


def _describe_peer_closed(exc: BaseException) -> str:
    """`ConnectionResetError(10054)` → `WinError 10054` / 其他 → `errno N`。

    只用于日志；判据在 `is_peer_closed_disconnect` 里看类型与错误码。
    """
    _winerror = getattr(exc, 'winerror', None)
    if isinstance(_winerror, int) and _winerror:
        return f'WinError {_winerror}'
    _errno = getattr(exc, 'errno', None)
    if isinstance(_errno, int) and _errno:
        return f'errno {_errno}'
    return type(exc).__name__


def is_peer_closed_disconnect(exc: BaseException | None) -> bool:
    """这条异常是否只是「远端/本端 socket 已关闭」，与业务无关。

    判据是**类型 + 错误码**，不解析 traceback 文本：

      * 类型必须是 `ConnectionResetError` / `ConnectionAbortedError` /
        `BrokenPipeError` / `ConnectionError`；
      * 错误码必须落在 `_PEER_CLOSED_CODES`。Windows 的 10054 记在 `winerror`
        上（`errno` 可能是 0），Linux/macOS 记在 `errno` 上，两处都看。

    `ConnectionError` 家族里没有任何错误码的实例也接受：transport 层自己抛的
    就是 `ConnectionResetError()` 这种无参实例，拒绝它等于把同一类噪音放回去。
    `TimeoutError` / `CancelledError` / 任何 `ValueError` 等一律返回 False。
    """
    if exc is None or isinstance(exc, (asyncio.CancelledError, TimeoutError)):
        return False
    if not isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError, ConnectionError)):
        return False
    for _code in (getattr(exc, 'winerror', None), getattr(exc, 'errno', None)):
        if isinstance(_code, int) and _code:
            return _code in _PEER_CLOSED_CODES
    # 无错误码的 ConnectionError 家族实例：transport 层自己构造的那种。
    return True


def install_peer_closed_filter(loop: asyncio.AbstractEventLoop,
                               *, from_other_thread: bool = False) -> bool:
    """在这个 loop 上把「远端已关闭」这一类异常降级成一行日志。

    **只挂在本项目自己创建/启动的 loop 上**（`sniff()` 里的 `asyncio.run`、
    独立线程里的 loop、以及本进程 Streamlit 服务器那个 loop）。不碰全局事件
    循环策略、不 patch `proactor_events`、不动 `sys.excepthook`：其它 loop
    （框架内部新建的、测试用的）保持默认。

    处理器只降级 `is_peer_closed_disconnect()` 为真的异常，其余**原样**交给
    `loop.default_exception_handler()`，所以真实回调异常照旧打完整 traceback。

    幂等：同一个 loop 上重复调用直接返回 True，不会把 handler 套成链。
    `from_other_thread=True` 时用 `call_soon_threadsafe` 装（`set_exception_handler`
    本身不是线程安全的，而我们是从 Streamlit 的脚本线程去碰服务器 loop）。

    返回 True 表示装上了（或早就装着）；循环已关闭或调用失败返回 False，
    绝不影响抓包主流程。
    """
    try:
        if loop.is_closed():
            return False
        if getattr(loop, _FILTER_ATTR, False):
            return True

        def _mark_and_install(loop_: asyncio.AbstractEventLoop) -> None:
            if getattr(loop_, _FILTER_ATTR, False) or loop_.is_closed():
                return
            _previous = loop_.get_exception_handler()

            def _handler(lp: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
                exc = context.get('exception')
                if is_peer_closed_disconnect(exc):
                    # 与 context['message'] 拼在一起打印，保留「哪条回调断的」这一信息，
                    # 否则同一行日志无法区分是传输层关闭还是别的回调。
                    _where = str(context.get('message') or '').strip()
                    _tail = f'（{_where}）' if _where else ''
                    print(f'{_PEER_CLOSED_LOG_PREFIX}（{_describe_peer_closed(exc)}），'
                          f'已忽略{_tail}', flush=True)
                    return
                # 其余异常照原样交给上一个处理器；没有就用 loop 的默认实现。
                if _previous is not None:
                    try:
                        _previous(lp, context)
                    except Exception:  # noqa: BLE001 - 上一个处理器自己抛也不能再向上
                        lp.default_exception_handler(context)
                    return
                lp.default_exception_handler(context)

            loop_.set_exception_handler(_handler)
            setattr(loop_, _FILTER_ATTR, True)

        if from_other_thread:
            loop.call_soon_threadsafe(_mark_and_install, loop)
        else:
            _mark_and_install(loop)
        return True
    except Exception:  # noqa: BLE001 - 装不上只影响日志噪音，绝不能拖垮抓包
        return False


class PlaywrightUnavailable(RuntimeError):
    """没装 Playwright（或没装浏览器内核）时抛出；消息是中文且可直接照抄执行。"""

    def __init__(self, message: str, command: str = '') -> None:
        super().__init__(message)
        self.message = message
        self.command = command


def _requirements_browser_arg() -> str | None:
    """返回一个**真能 `-r` 到**的 `requirements-browser.txt` 参数；找不到返回 None。

    为什么不能直接写死 `-r requirements-browser.txt`：`pip -r` 是按**当前工作目录**
    解析相对路径的。安装目录里只有安装器下载的几个文件，`requirements-browser.txt`
    可能并不在其中（当前 pin 就早于该文件），用户照抄就会得到
    `Could not open requirements file: [Errno 2] No such file or directory`。
    提示词号称"可直接照抄"，那就必须先确认文件在。

    查找顺序与"能不能跑"直接对应：
      1. 当前工作目录 —— pip 就是按它解析的，命中时用最短的
         `-r requirements-browser.txt`（正是用户要求的形态）；
      2. 本模块所在目录 / `sys.argv[0]` 所在目录 —— 命中时改用**带引号的绝对路径**，
         因为此时相对写法的解析基准（cwd）并不是那个目录，照抄仍会失败。
    """
    try:
        if Path('requirements-browser.txt').is_file():
            return 'requirements-browser.txt'
    except OSError:
        pass

    directories: list[Path] = []
    try:
        directories.append(Path(__file__).resolve().parent)
    except (NameError, OSError, ValueError):
        pass  # 内嵌执行时 __file__ 形如 <embedded:okooo_api_sniffer>，解析不了
    argv0 = str(sys.argv[0] or '') if sys.argv else ''
    if argv0:
        try:
            directories.append(Path(argv0).resolve().parent)
        except (OSError, ValueError):
            pass
    for directory in directories:
        candidate = directory / 'requirements-browser.txt'
        try:
            if candidate.is_file():
                return f'"{candidate}"'
        except OSError:
            continue
    return None


def install_hint(reason: str = '') -> str:
    """返回那条中文可执行提示（用当前解释器的真实路径，且**保证照抄能跑**）。

    两条路径：
      * 找得到 `requirements-browser.txt` → `-m pip install -r requirements-browser.txt`
      * 找不到 → `-m pip install playwright`（不依赖任何本地文件，任意目录可用）
    pip 走 `"{exe}" -m pip`：只给解释器路径加引号（它可能含空格），命令本身仍是一串
    普通参数；整段加引号会被 PowerShell 当成一个字符串参数传出去。
    """
    exe = sys.executable or 'python'
    req = _requirements_browser_arg()
    if req is not None:
        install_line = f'"{exe}" -m pip install -r {req}'
    else:
        install_line = f'"{exe}" -m pip install playwright'
    lines = [
        '未安装 playwright，无法嗅探澳客移动端接口。',
        f'请先运行：{install_line}',
        f'再安装浏览器内核："{exe}" -m playwright install chromium',
    ]
    if reason:
        lines.append(f'（底层报错：{reason}）')
    return '\n'.join(lines)


def _load_playwright() -> Any:
    """惰性加载 `playwright.async_api`。

    只在函数体内 import：模块顶层出现它，没装浏览器的用户就连 `--diagnose` 都跑不起来。
    返回 `async_playwright` 可调用对象。
    """
    try:
        # 类型检查器在没装 playwright 的解释器下会报 reportMissingImports；这是
        # 本模块**刻意**不在 requirements.txt 里的依赖，忽略即可。
        from playwright.async_api import async_playwright  # type: ignore[import-not-found]
    except ImportError as exc:  # 没装 wheel
        raise PlaywrightUnavailable(install_hint(str(exc)), install_hint()) from exc
    return async_playwright


def default_output_path(now: datetime | None = None, directory: str | None = None) -> str:
    """`reports/okooo_sniff_<YYYYmmdd_HHMMSS>.json`（可被 `directory` 覆盖）。"""
    stamp = (now or datetime.now()).strftime('%Y%m%d_%H%M%S')
    base = Path(directory or DEFAULT_OUTPUT_DIR)
    return str(base / f'okooo_sniff_{stamp}.json')


def _strip_jsonp(text: str) -> Any:
    """`callback({...})` / `callback([...]);` → 解析后的对象；不是 JSONP 就抛 ValueError。"""
    match = re.search(r'^[^(]+\((.*)\);?$', text, re.DOTALL)
    if not match:
        raise ValueError('not a JSONP envelope')
    return json.loads(match.group(1))


class OkoooApiSniffer:
    """m.okooo.com 移动端接口嗅探器（异步，惰性依赖 Playwright）。"""

    def __init__(self, match_url: str, output_file: str | None = None,
                 max_body_bytes: int = MAX_BODY_BYTES) -> None:
        self.match_url = match_url
        self.output_file = output_file or default_output_path()
        self.max_body_bytes = int(max_body_bytes)
        self.intercepted_records: list[dict[str, Any]] = []
        #: 因体积上限只记 URL 的记录（不记正文），解析层据此知道"这条被跳过了"。
        self.skipped_records: list[dict[str, Any]] = []
        self.capture_errors: list[str] = []
        self.current_tab_context: str = '初始首屏加载'

    # ------------------------------------------------------------------ #
    # 过滤
    # ------------------------------------------------------------------ #
    def _is_target_api(self, url: str, content_type: str) -> bool:
        """过滤图片/CSS/统计埋点，锁定赔率、盘口、必发这类业务接口。"""
        parsed = urlparse(url)
        if parsed.path.lower().endswith(_IGNORE_EXT):
            return False
        if any(ad in parsed.netloc for ad in _AD_HOSTS):
            return False
        lowered = (content_type or '').lower()
        if 'json' in lowered or 'javascript' in lowered:
            return True
        return any(key in url.lower() for key in _TARGET_KEYWORDS)

    # ------------------------------------------------------------------ #
    # 响应处理
    # ------------------------------------------------------------------ #
    def _decode_body(self, raw_text: str) -> tuple[Any, str]:
        """返回 `(parsed_body, response_type)`；解析不了就保留原文。"""
        clean = raw_text.strip()
        try:
            if clean.startswith(('{', '[')):
                return json.loads(clean), 'JSON'
        except ValueError:
            return raw_text, 'RAW_TEXT_OR_HTML'
        if '(' in clean and clean.endswith((')', ');')):
            try:
                return _strip_jsonp(clean), 'JSON'
            except ValueError:
                return raw_text, 'RAW_TEXT_OR_HTML'
        return raw_text, 'RAW_TEXT_OR_HTML'

    async def _handle_response(self, response: Any) -> None:
        """网络响应监听器：在页面渲染前截获原始报文。"""
        try:
            request = response.request
            if request.resource_type not in ('xhr', 'fetch', 'document'):
                return

            url = response.url
            headers = await response.all_headers()
            content_type = headers.get('content-type', '')
            if not self._is_target_api(url, content_type):
                return

            declared = str(headers.get('content-length') or '').strip()
            if declared.isdigit() and int(declared) > self.max_body_bytes:
                self._record_skipped(url, int(declared), 'declared_too_large')
                return

            raw_text = await response.text()
            body_bytes = len(raw_text.encode('utf-8', errors='replace'))
            if body_bytes > self.max_body_bytes:
                self._record_skipped(url, body_bytes, 'body_too_large')
                return
            if not raw_text or len(raw_text.strip()) < 5:
                return

            parsed_body, response_type = self._decode_body(raw_text)
            self.intercepted_records.append({
                'timestamp': datetime.now().strftime('%H:%M:%S.%f')[:-3],
                'trigger_stage': self.current_tab_context,
                'method': request.method,
                'status': response.status,
                'url': url,
                'request_headers': {
                    'referer': request.headers.get('referer', ''),
                    'x-requested-with': request.headers.get('x-requested-with', ''),
                },
                'response_type': response_type,
                'bytes': body_bytes,
                'source': CAPTURE_SOURCE,
                'data': parsed_body,
            })
            print(f'  [+] 捕获接口 [{self.current_tab_context}] 状态 {response.status} -> '
                  f'{url[:85]}...')
        except Exception as exc:  # noqa: BLE001 - 单条响应解析失败不能中断整场抓包
            self.capture_errors.append(f'{type(exc).__name__}: {exc}')

    def _record_skipped(self, url: str, size: int, reason: str) -> None:
        self.skipped_records.append({
            'url': url,
            'bytes': int(size),
            'skipped': reason,
            'limit': self.max_body_bytes,
            'trigger_stage': self.current_tab_context,
            'source': CAPTURE_SOURCE,
        })
        print(f'  [!] 跳过超大响应（{size} 字节 > 上限 {self.max_body_bytes}）: {url[:80]}...')

    # ------------------------------------------------------------------ #
    # 页面操作
    # ------------------------------------------------------------------ #
    async def _simulate_human_scroll(self, page: Any, pause_ms: int = 800) -> None:
        """分段滑动，触发 IntersectionObserver 懒加载。"""
        for ratio in (0.3, 0.6, 1.0):
            await page.evaluate(
                'window.scrollTo({top: document.body.scrollHeight * '
                f'{ratio}, behavior: "smooth"}})'
            )
            await page.wait_for_timeout(pause_ms)

    async def _click_tab_by_keywords(self, page: Any, tab_name: str,
                                     keywords: tuple[str, ...] | list[str],
                                     wait_ms: int = 2000) -> bool:
        """按关键词查找并触摸点击移动端标签页；点不到不算失败（可能已内嵌）。"""
        self.current_tab_context = f'切换标签页: {tab_name}'
        print(f'[*] 正在尝试激活标签页：【{tab_name}】...')
        for keyword in keywords:
            selector = (
                f"a:has-text('{keyword}'), li:has-text('{keyword}'), "
                f"span:has-text('{keyword}'), div[class*='tab']:has-text('{keyword}')"
            )
            try:
                locator = page.locator(selector).first
                if await locator.count() > 0 and await locator.is_visible():
                    # tap() 比 click() 更像真实手指，移动端风控更少拦
                    await locator.tap(timeout=3000)
                    print(f'  [OK] 触摸点击 {keyword!r}，等待异步数据包...')
                    await page.wait_for_timeout(wait_ms)
                    await self._simulate_human_scroll(page)
                    return True
            except Exception as exc:  # noqa: BLE001 - 单个关键词定位失败不是致命错误
                # 记下来但继续试下一个关键词：标签页可能是内嵌的，也可能是选择器变了。
                self.capture_errors.append(
                    f'标签页 {tab_name!r} 关键词 {keyword!r} 定位失败: {type(exc).__name__}'
                )
        print(f'  [!] 未在当前页面直接定位到【{tab_name}】按钮（可能已内嵌或需从二级菜单进入）')
        return False

    # ------------------------------------------------------------------ #
    # 主流程
    # ------------------------------------------------------------------ #
    async def run(self, *, headless: bool = True, goto_timeout_ms: int = 35000,
                  tabs: tuple[tuple[str, tuple[str, ...]], ...] = DEFAULT_TABS) -> dict[str, Any]:
        """打开比赛详情页、逐个切换数据标签、导出全部截获报文。"""
        async_playwright = _load_playwright()
        # 在**本次抓包自己的** loop 上装断连过滤器（`sniff()` 里 `asyncio.run`
        # 新建的、或独立线程里那一个）。放在 `run()` 内而不是 `sniff()` 里，
        # 是因为同步入口可能被单测直接 await，这时同样需要生效；作用域仍是
        # 当前 loop，离开即随 loop 一起销毁，不影响进程里其它 loop。
        try:
            install_peer_closed_filter(asyncio.get_running_loop())
        except RuntimeError:  # 被当作协程手动驱动时没有 running loop
            pass
        print(f'[*] 启动澳客移动端接口嗅探器 | 目标: {self.match_url}')

        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch(
                    headless=headless,
                    args=[
                        '--disable-blink-features=AutomationControlled',
                        '--no-sandbox',
                        '--disable-dev-shm-usage',
                    ],
                )
            except Exception as exc:  # 内核缺失/启动失败要给中文可执行提示
                raise PlaywrightUnavailable(
                    install_hint(f'Chromium 启动失败：{type(exc).__name__}: {exc}'),
                    install_hint(),
                ) from exc

            try:
                context = await browser.new_context(
                    user_agent=(
                        'Mozilla/5.0 (Linux; Android 14; 23116PN5BC Build/UKQ1.230804.001) '
                        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.6478.122 '
                        'Mobile Safari/537.36'
                    ),
                    viewport={'width': 393, 'height': 873},
                    device_scale_factor=2.75,
                    is_mobile=True,
                    has_touch=True,
                    locale='zh-CN',
                    timezone_id='Asia/Shanghai',
                )
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
                    'window.chrome = { runtime: {} };'
                    "Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });"
                )

                page = await context.new_page()
                page.on('response', self._handle_response)

                try:
                    await page.goto(self.match_url, wait_until='networkidle',
                                    timeout=goto_timeout_ms)
                except Exception as exc:  # noqa: BLE001 - 首屏超时仍继续抓已到达的包
                    print(f'[!] 首屏加载超时警告（继续执行抓包）: {exc}')

                await page.wait_for_timeout(2000)
                await self._simulate_human_scroll(page)

                for tab_name, keywords in tabs:
                    await self._click_tab_by_keywords(page, tab_name, keywords)
            finally:
                await browser.close()

        return self.export()

    def export(self) -> dict[str, Any]:
        """把截获结果写成 JSON，返回写入的摘要（同一份内容）。"""
        summary = {
            'target_match_url': self.match_url,
            'output_file': str(self.output_file),
            'sniff_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'provenance': 'playwright_live_capture',
            'synthetic_fields': [],
            'total_captured_apis': len(self.intercepted_records),
            'skipped_oversize': len(self.skipped_records),
            'capture_errors': list(self.capture_errors),
            'unique_endpoints': sorted({r['url'].split('?')[0] for r in self.intercepted_records}),
            'skipped_records': self.skipped_records,
            'records': self.intercepted_records,
        }
        path = Path(self.output_file)
        if path.parent and str(path.parent) not in ('', '.'):
            path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        return summary


def sniff(match_url: str, output_file: str | None = None, **kwargs: Any) -> dict[str, Any]:
    """同步入口。已有事件循环时（Streamlit 等）在独立线程里新建 loop，不静默失败。"""
    sniffer = OkoooApiSniffer(match_url, output_file=output_file,
                              max_body_bytes=kwargs.pop('max_body_bytes', MAX_BODY_BYTES))
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(sniffer.run(**kwargs))

    box: dict[str, Any] = {}
    failure: dict[str, BaseException] = {}

    def _worker() -> None:
        try:
            box['value'] = asyncio.run(sniffer.run(**kwargs))
        except BaseException as exc:  # noqa: BLE001 - 原样抛回调用线程
            failure['value'] = exc

    worker = threading.Thread(target=_worker, name='okooo-sniffer-loop', daemon=True)
    worker.start()
    worker.join()
    if 'value' in failure:
        raise failure['value']
    return box['value']


def _print_summary(summary: dict[str, Any], output_file: str) -> None:
    print()
    print(f'[OK] 嗅探完成：共捕获 {summary["total_captured_apis"]} 条接口数据。')
    if summary['skipped_oversize']:
        print(f'[!] 另有 {summary["skipped_oversize"]} 条响应超过体积上限，只记了 URL。')
    print(f'[FILE] 完整报文已导出至: {output_file}')
    print('[URL] 去重后的后端接口路径:')
    for endpoint in summary['unique_endpoints']:
        print(f'   - {endpoint}')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='澳客移动端（m.okooo.com）接口嗅探：用 Playwright 抓包并落盘 JSON。',
    )
    parser.add_argument('url', help='比赛详情页 URL（必须显式给出，例如 https://m.okooo.com/soccer/match/1234567/）')
    parser.add_argument('--out', default=None,
                        help=f'导出 JSON 路径（默认 {DEFAULT_OUTPUT_DIR}/okooo_sniff_<时间戳>.json）')
    parser.add_argument('--headed', action='store_true', help='显示浏览器窗口（默认无头）')
    parser.add_argument('--max-body-bytes', type=int, default=MAX_BODY_BYTES,
                        help=f'单条响应正文上限（默认 {MAX_BODY_BYTES}）')
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        summary = sniff(
            args.url,
            output_file=args.out,
            headless=not args.headed,
            max_body_bytes=args.max_body_bytes,
        )
    except PlaywrightUnavailable as exc:
        print(exc.message, file=sys.stderr)
        return 2
    _print_summary(summary, args.out or default_output_path())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
