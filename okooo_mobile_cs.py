"""Mobile Okooo correct-score/market helpers.

The functions here are real deterministic parsers/normalizers. Network scraping
returns structured unavailable payloads when caller has not provided a session or
reachable service data, so app_v84_hermes can run without optional private code.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

import requests

#: 对账缺口的默认落盘路径。**生产默认值就是这一行，没有变**。
#: 需要重定向的场景（测试、跑批）用 `OKOOO_STORE_PATH`，与既有的
#: `OKOOO_CACHE_DIR` 同一套约定 —— 该变量在**调用时**读取，因此对子进程
#: 也生效（`scripts/full_audit.py`、`scripts/scan_report_surfaces.py` 这类
#: 被测试以子进程方式驱动的脚本也能被指向临时目录）。
_STORE = Path('reports/six_market_contradictions.json')
_STORE_ENV = 'OKOOO_STORE_PATH'


def _store_path() -> Path:
    """对账缺口的默认落盘路径（调用时读 env，不在 import 时固化）。"""
    override = os.environ.get(_STORE_ENV)
    return Path(override) if override else _STORE


# ---- HTTP/cache helpers ----
def _cache_dir() -> Path:
    d = Path(os.environ.get('OKOOO_CACHE_DIR', 'reports/okooo_cache'))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_id(value: Any) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]+', '_', str(value or 'unknown'))


def _cache_path(kind: str, match_id: Any) -> Path:
    return _cache_dir() / f'{kind}_{_safe_id(match_id)}.json'


def _proxy_dict(proxies: Any = None) -> dict[str, Any] | None:
    """把路由对象翻成 requests 的 `proxies=` 参数。

    两种语义**不能合并**：

      * `proxies=None`  —— 未指定。这里的既有行为是「读环境变量挑一个代理」，
        返回 `None` 表示交给 requests 走它自己的环境合并；
      * 显式直连 —— `{'http': None, 'https': None}`。它的 `None` 值在 requests 里
        表示「这一路不走代理」，是这个意思的唯一写法。

    历史缺陷：这里曾用 `{k: v for k, v in proxies.items() if isinstance(v, str) and v}`
    过滤 dict，`None` 不是 `str` 所以被抹掉 → 返回 `{}`。而 requests 里
    `proxies={}` 的语义是「我没指定，去合并环境变量」，**不是**直连。于是
    `_DIRECT_PROXIES` 与 `OKOOO_ROUTE=direct` 这两条本该绕开代理的路，在环境里
    设了 `HTTPS_PROXY` 时依然走代理，日志里也看不出差异。

    现在 dict 形状原样保留（含 `None` 值），只有非 dict 的老式入参才去读环境。
    """
    if isinstance(proxies, dict):
        # 原样保留：`{'http': None}` 是 requests 表达「显式直连」的写法。
        return dict(proxies)
    proxy = str(
        proxies
        or os.environ.get('OKOOO_PROXY')
        or os.environ.get('HTTPS_PROXY')
        or os.environ.get('HTTP_PROXY')
        or ''
    ).strip()
    return {'http': proxy, 'https': proxy} if proxy else None


_DIRECT_PROXIES: dict[str, None] = {'http': None, 'https': None}

# requests 合并环境后会把这些键放进 `proxies` 字典。只有前三个**真正参与转发**：
#   http / https / all  —— 代理地址
#   no / no_proxy       —— 排除规则（`NO_PROXY`），**不是代理**
# 历史缺陷：`_effective_proxies` 曾把「任何非空 value 都算代理」，于是 app 启动时无条件
# 设置的 `NO_PROXY=localhost,127.0.0.1,::1` 被当成了一个代理地址，`_route_label` 打出
# `proxy localhost,127.0.0.1,::1`——而这一轮其实是直连。这条日志在**所有**运行里都是假的。
_FORWARDING_PROXY_KEYS = ('http', 'https', 'all')
_NON_PROXY_KEYS = ('no', 'no_proxy')


def _effective_proxies(proxies: Any = None) -> dict[str, str]:
    """按 requests 自己的合并规则，算出这一轮真正生效的**转发代理**。

    不能用 `_proxy_dict(proxies)` 的结果当结论：`proxies={}` 在 requests 里表示
    「我没指定，去合并环境变量」，和「直连」不是一回事。只有走
    `Session.merge_environment_settings` 才能拿到最终口径，所以这里直接问它。

    但合并结果里**混着排除规则**：`NO_PROXY` 会以 `no` 键出现。它不是代理，
    所以这里只保留真正参与转发的键（`http` / `https` / `all`）且值非空的项。
    否则「直连」会被标成 `proxy localhost,127.0.0.1,::1`。
    """
    try:
        merged = requests.Session().merge_environment_settings(
            'https://m.okooo.com/', _proxy_dict(proxies), None, None, None,
        )
    except Exception:  # noqa: BLE001 - 只是日志口径，取不到就如实说不知道
        return {}
    raw = merged.get('proxies') if isinstance(merged, dict) else None
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key).strip().lower()
        if name in _NON_PROXY_KEYS:
            # 排除规则，不是出口。`NO_PROXY` 的存在不改变这一轮走不走代理。
            continue
        if name not in _FORWARDING_PROXY_KEYS:
            # 未登记的键不当成代理：宁可少报，也不把 `no` 之类的元数据说成出口。
            continue
        if value:
            out[name] = str(value)
    return out


def _route_label(proxies: Any = None) -> str:
    """这一轮实际的出口类型，供日志与不可用原因引用。

    `direct` 表示 requests 合并后没有任何代理；否则把代理地址写出来。
    用户排障时最需要的就是这一行：到底走的是代理还是直连。判据只有
    `_effective_proxies`（requests 自己的合并结果），不另写一套猜测。
    """
    effective = _effective_proxies(proxies)
    if not effective:
        return 'direct'
    return 'proxy ' + '/'.join(sorted(set(effective.values())))


def _http_get(url: str, proxies: Any = None, session: Any = None, retries: int = 2, timeout: int = 12) -> str:
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    }
    last = ''
    for attempt in range(max(1, retries)):
        try:
            sess = session or requests
            resp = sess.get(url, headers=headers, proxies=_proxy_dict(proxies), timeout=timeout)
            if resp.status_code == 200 and resp.text:
                resp.encoding = getattr(resp, 'apparent_encoding', None) or 'utf-8'
                return resp.text
            last = f'HTTP {resp.status_code}'
            # 4xx 不是网络抖动，重试只会更快被封，直接返回让上层如实报告。
            if 400 <= resp.status_code < 500:
                raise RuntimeError(last)
        except requests.RequestException as exc:
            last = f'{type(exc).__name__}: {str(exc)[:120]}'
        time.sleep(min(4, 2**attempt))
    raise RuntimeError(last or 'empty response')


_WARMUP_URL = 'https://www.okooo.com/'
_MOBILE_WARMUP_URL = 'https://m.okooo.com/jczq/'

#: 代读（reader relay）兜底模板。`{url}` 是被代读的原始地址。
#:
#: 为什么需要它：澳客对 `/soccer/match/<id>/cs/` 这类**子页**做的是 path 级拦截
#: （2026-12-11 现场：同出口 `jingcai/` 200、`/formation/` 200、`/history/` 200、
#: `/exchanges/` 200，而 `/cs/` 稳定 405 + 阿里云 WAF 页 + `x-cache-status: MISS`；
#: 换 UA / Referer / cookie 预热 / HTTP 版本 / 完整浏览器头 / headless Chrome
#: 全部同样 405）。也就是说本机出口对澳客是通的，只有这条路径被拦，
#: 所以「换出口」无效，而经第三方取文服务从它的出口取同一 URL 是另一条真实路径。
#:
#: **可用性实测记录（同一份代码、同一个 URL）**：
#:   2026-12-11 20:27 UTC  `200 / 186093` 字节，含 `table#datatable`、
#:                          27 家公司 / 25 项均值 —— 成功；
#:   2026-12-11 23:58 UTC  `200 / 2685` 字节（WAF 页）—— 失败；
#:   2026-12-12 12:57-12:59 UTC 连试 8 次全部 `200 / 2685`（WAF 页）—— 失败。
#: 即代读可用性**随时段变化**，不能保证随时可抓。因此：
#:   * 返回体必须含 `table#datatable` 才算成功（否则把 WAF 页当成功就是第二个
#:     「把失败说成成功」，见 `_relay_fetch_cs`）；
#:   * 支持配置多条代读模板（逗号分隔，按序尝试），运维可在某条被封时换另一条；
#:     留空即关闭代读。
_CS_RELAY_DEFAULT = 'https://r.jina.ai/{url}'
#: 代读服务靠这个头回**原始 HTML**；不带它回的是它自己的 Markdown 摘要，
#: 里面没有 `table#datatable`，解析不出来。
_CS_RELAY_HEADERS: dict[str, str] = {'x-respond-with': 'html'}
_CS_RELAY_REFERER = 'https://r.jina.ai/'

_DESKTOP_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
# 手机页只认手机 UA：同一个 URL 用桌面 UA 会被 WAF 挡成 403/405。
_MOBILE_UA = (
    'Mozilla/5.0 (Linux; Android 12; SM-G991B) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'
)


def decode_okooo_html(raw: Any, headers: Any = None) -> str:
    """把澳客页面字节解成文本。中文选择器全靠这一步，解错就什么都匹配不到。

    真实情况（2026-11-25 现场核对）：
      * 桌面页与多数手机页：`<meta charset="GBK">`，body 是 GBK。
      * 手机大小球页 `ah.php?type=daxiao`：**UTF-8**，而且整页是
        `\\uXXXX` 转义，没有任何 charset 声明。
    所以顺序是：meta charset → 严格 UTF-8 → gb18030 → 宽松 UTF-8，
    并且把 `\\uXXXX` 反转义。绝不用「先 gb18030 不行再换」这种猜测顺序，
    因为 GBK 字节流常常也能被 UTF-8 之外的编码解出半对半错的乱码。
    """
    if isinstance(raw, str):
        text = raw
    else:
        data = bytes(raw or b'')
        if not data:
            return ''
        head = data[:4096].lower()
        meta = re.search(rb'charset\s*=\s*["\']?\s*([a-z0-9_\-]+)', head)
        candidates: list[str] = []
        if meta:
            declared = meta.group(1).decode('ascii', 'ignore').strip().lower()
            if declared in {'gbk', 'gb2312', 'gb18030'}:
                candidates = ['gb18030']
            elif declared:
                candidates = [declared]
        candidates += ['utf-8', 'gb18030']
        text = ''
        for encoding in candidates:
            try:
                text = data.decode(encoding)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        if not text:
            text = data.decode('utf-8', 'replace')
    if '\\u' in text:
        # 有的页面把整段 HTML 写成 JS 的 \uXXXX 转义。只替换转义序列本身，
        # 不能用 unicode_escape 整体往返——那会把真实的非 ASCII 文本弄坏，
        # 而且对 "\/" 之类的 HTML 转义会告警。
        def _unescape(match: re.Match[str]) -> str:
            try:
                return chr(int(match.group(1), 16))
            except ValueError:
                return match.group(0)

        text = re.sub(r'\\u([0-9a-fA-F]{4})', _unescape, text)
    return text


#: 页 title 里 `【…】` 位置上的**非联赛**片段。澳客盈亏页的 title 是
#: `交易盈亏-海伦芬vs坎布尔【荷甲】-澳客`；`【…】` 里正常是联赛名，但也可能是站点名
#: 或「澳客」这类噪声，那些一律不算联赛名。
_LEAGUE_TITLE_NOISE = ('澳客', '交易盈亏', '盈亏', '必发', '竞彩赛事')

#: 联赛名的合理长度（去空白后计数）。长到这以外的不是联赛名，是整段标题。
_LEAGUE_TITLE_MIN_LEN = 1
_LEAGUE_TITLE_MAX_LEN = 20


def parse_league_from_title(title: Any) -> str:
    """从澳客页面 `<title>` 里取联赛名；取不到返回 `''`。

    真实标题（2026-12-05 实机日志，格式稳定）：

        交易盈亏-海伦芬vs坎布尔【荷甲】-澳客
        交易盈亏-广岛三箭vs大阪钢巴【J联赛】-澳客

    联赛名就在 `【…】` 里，因此这一路**不需要新抓任何页面**：盈亏页的 title 本来就
    已经抓下来打进日志了（`📡 [必发盈亏] 手机盈亏页: … title=…`）。

    **本函数只做字符串提取**，不查 `league_map.json`：名字对不对、有没有 id 是下游
    `_api_football_league_spec` 的事。这里替下游猜一个 id 只会把数据缺口藏起来。

    返回空串的情形（都如实返回空，不编名字）：
      * `title` 为空 / 非字符串 / 没有 `【】`；
      * `【…】` 里是空白，或长度不在 1–20 字符；
      * `【…】` 里是「澳客」「交易盈亏」这类噪声，或占位符「竞彩赛事」。
    """
    if not isinstance(title, str):
        return ''
    found = re.search(r'【\s*([^】]*?)\s*】', title)
    if not found:
        return ''
    name = re.sub(r'\s+', ' ', found.group(1)).strip()
    if not (_LEAGUE_TITLE_MIN_LEN <= len(name) <= _LEAGUE_TITLE_MAX_LEN):
        return ''
    if any(noise in name for noise in _LEAGUE_TITLE_NOISE):
        return ''
    return name


def _tag_text(html: Any, attr: Any, names: Any) -> dict[str, str]:
    """从一段 HTML 里取「标记落在 names 里」的标签文本。

    澳客两种写法都有，必须都认：
      * 手机亚指/欧指页：`<span type="xinzhu">2.17</span>`（属性）
      * 手机大小球页：`<span class="sort-xin-daqiu fontblue">1.93</span>`（class 片段）
    标签和属性还会跨行（`<em\\n class="..." type="xin">`），所以先压平空白再匹配。
    """
    wanted = {str(n) for n in (names or []) if n}
    out: dict[str, str] = {}
    for match in re.finditer(r'<(\w+)([^>]*)>([^<]*)', str(html or '')):
        attrs = re.sub(r'\s+', ' ', match.group(2))
        marks: set[str] = set()
        found = re.search(r'type\s*=\s*["\']([^"\']+)["\']', attrs)
        if found:
            marks.add(found.group(1))
        classes = re.search(r'class\s*=\s*["\']([^"\']+)["\']', attrs)
        if classes:
            marks.update(classes.group(1).split())
        hit = wanted & marks
        if not hit:
            continue
        value = re.sub(r'\s+', ' ', match.group(3)).strip()
        # 同一标签可能同时命中多个别名，按优先级全部写入，先到先得。
        for name in hit:
            out.setdefault(name, value)
    return out


def _num_of(raw: Any) -> float | None:
    token = str(raw or '').replace(',', '').replace('%', '').strip()
    if not token:
        return None
    try:
        return float(token)
    except ValueError:
        return None


def _referers_for(url: str) -> list[str]:
    """给一个页面挑 Referer 候选。

    现场核对（2026-11-25）：桌面波胆页
      * `Referer: https://www.okooo.com/`            → 405
      * `Referer: .../soccer/match/<id>/` 或 `/odds/` → 200
    所以对 /soccer/match/<id>/xxx/ 这类页面，先用「同场次页」当来源，
    首页只作最后兜底。手机页用手机赛程页。

    现场核对（2026-11-29，500 侧）：`odds.500.com` 不带 Referer 时稳定回
    988 字节的 EdgeOne 挑战页（HTTP 200，正文只有 `EO_Bot_Ssid` 脚本）；
    带**同站** Referer 就返回真页面。三条 500 域名各自给一个同站来源：
    `odds.` 用 live 比分盘、`trade.` 用竞彩大厅、`live.` 用自身首页。
    这类 Referer 与澳客无关，不能借用 `www.okooo.com`。
    """
    host = ''
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or '').lower()
    except Exception:  # noqa: BLE001 - 解析失败按未知主机处理，退回默认
        host = ''
    if host.endswith('500.com'):
        if host.startswith('odds.'):
            return ['https://live.500.com/']
        if host.startswith('trade.'):
            return ['https://trade.500.com/jczq/']
        return ['https://live.500.com/']
    if 'm.okooo.com' in url:
        return [_MOBILE_WARMUP_URL]
    found = re.search(r'https?://[^/]+(/soccer/match/\d+/)', url)
    if found:
        base = url.split('/soccer/match/')[0]
        return [f'{base}{found.group(1)}', _WARMUP_URL]
    return [_WARMUP_URL]


def _warm_session(proxies: Any = None, mobile: bool = False, referer: str | None = None) -> Any:
    """建一个带站点 cookie 的会话。

    澳客对没有 cookie 的请求可能回 405/403（阿里云 WAF 拦截页）；先用会话访问一个
    正常页拿到 cookie，再抓详情页才有机会正常。

    **这条路径此前是死代码**：`_fetch_detail` 只在「`transport_error` 且
    `retries >= 2`」时才调它，而全部 13 个调用点都传 `retries=1`（`range(0)` 空循环），
    405 又会被 `origin_blocked` 排除掉。于是文档承诺的 cookie 预热一次都没发生过。
    现在 `_fetch_detail` 在 200 之外的第一次失败后会真的建一次会话并**在同一个 session
    上重发一次**（每来源最多「无 cookie 1 次 + 有 cookie 1 次」）。

    对照：`okooo_jczq_scraper` 那条链一直是有预热的
    （`fetch_match_list` 与 `_thread_session` 都走这里），这也是同一台机器上
    `/jczq/` 能 200 而 `/cs/` 405 的一个结构性差异——两条链的会话初始化方式不同。
    """
    try:
        sess = requests.Session()
        sess.get(
            referer or (_MOBILE_WARMUP_URL if mobile else _WARMUP_URL),
            headers={
                'User-Agent': _MOBILE_UA if mobile else _DESKTOP_UA,
                'Accept-Language': 'zh-CN,zh;q=0.9',
            },
            proxies=_proxy_dict(proxies),
            timeout=15,
        )
        return sess
    except requests.RequestException:
        return requests.Session()


_BLOCK_MARKERS = (
    'your request has been blocked',
    'block_message',
    '滑动验证',
    'aliycaptcha',
)


def _cache_evidence(headers: Any) -> dict[str, Any]:
    """从响应头里取「是否命中 CDN 缓存」的原始证据。

    历史观察（2026-11-26，只在当时那个出口上成立）：同一轮里
      * 命中缓存：`age` 有值（列表页实测 age: 20 / server: Lego Server）→ 200
      * 回源：`x-cache-status: EXPIRED` 且无 age（子页实测）→ 405 WAF 拦截页

    这组观察**不足以**推出「源站按出口 IP 信誉拦截、唯一决定成败的是缓存」：
    同一进程、同一出口下 `https://m.okooo.com/jczq/` 拿到过 200（325583 字节），
    说明该出口至少对部分澳客路径是通的。所以「是不是出口被拦」必须由同出口探针
    （`_canary_probe`）当场验证，不能由这些响应头反推；`age` / `x-cache-status`
    只回答「这一次有没有命中缓存」这一个问题。

    这里只如实记录 age / x-cache-status / server / traceid，供不可用原因引用。
    """
    get = getattr(headers, 'get', None)
    if not callable(get):
        return {'age': '', 'x_cache_status': '', 'server': '', 'traceid': ''}
    return {
        'age': str(get('age') or get('Age') or '').strip(),
        'x_cache_status': str(
            get('x-cache-status') or get('X-Cache-Status')
            or get('x-cache') or get('X-Cache') or ''
        ).strip(),
        'server': str(get('server') or get('Server') or '').strip(),
        # 阿里云 WAF 拦截页会带 traceid；日志里贴它能直接对到一次具体拦截。
        'traceid': str(
            get('traceid') or get('Traceid') or get('EagleEye-TraceId')
            or get('eagleeye-traceid') or ''
        ).strip(),
    }


def _cache_hit(evidence: dict[str, Any]) -> bool:
    """命中缓存的唯一判定：age 有值且非零，或 x-cache-status 明确是 HIT。"""
    age = str(evidence.get('age') or '').strip()
    if age.isdigit() and int(age) > 0:
        return True
    return str(evidence.get('x_cache_status') or '').strip().upper() == 'HIT'


def _http_attempt(url: str, *, proxies: Any, session: Any, referer: str,
                  timeout: int, extra_headers: Any = None) -> dict[str, Any]:
    """单次 HTTP 往返：只记录「实际发生了什么」，不做任何重试决策。

    这是本模块唯一的取字节入口，`_fetch_detail` 的重试循环也走它，
    因此缓存证据、blocked 文案、解码口径全仓库只有一份。

    `extra_headers` 只给**代读**那条路用（`r.jina.ai` 要 `x-respond-with: html`
    才回原始 HTML 而不是它的 Markdown 摘要）。它不改变任何默认头。
    """
    is_mobile = 'm.okooo.com' in url
    headers = {
        'User-Agent': _MOBILE_UA if is_mobile else _DESKTOP_UA,
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Referer': referer,
    }
    if isinstance(extra_headers, dict):
        headers.update({str(k): str(v) for k, v in extra_headers.items() if k and v is not None})
    info: dict[str, Any] = {
        'ok': False, 'url': url, 'status': 0, 'bytes': 0,
        'title': '', 'blocked': False, 'origin_blocked': False, 'cache_hit': False,
        'error': '', 'html': '', 'encoding': '', 'referer': referer,
        'age': '', 'x_cache_status': '', 'server': '', 'traceid': '', 'transport_error': '',
    }
    try:
        sess = session or requests
        resp = sess.get(url, headers=headers, proxies=_proxy_dict(proxies), timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 抓取失败只回报原因，绝不外抛
        info['transport_error'] = f'{type(exc).__name__}: {str(exc)[:100]}'
        info['error'] = info['transport_error']
        return info

    info.update(_cache_evidence(getattr(resp, 'headers', None)))
    info['status'] = int(resp.status_code)
    info['bytes'] = len(resp.content or b'')
    info['encoding'] = str(resp.encoding or '').lower()
    info['cache_hit'] = _cache_hit(info)
    # 原始字节必须原样带出来：500 的 trade 页是 gb2312 正文 + 中段 UTF-8 键的混编，
    # `decode_okooo_html` 在这种页面上会把全部中文解成替换符。调用方（live500_board）
    # 需要字节本身才能按「谁解出的中文更多」来选编码，只给它已经解坏的字符串就无从补救。
    info['content'] = bytes(resp.content or b'')
    html = decode_okooo_html(resp.content or b'', resp.headers)
    info['html'] = html
    title = re.search(r'<title[^>]*>(.*?)</title>', html, re.DOTALL | re.IGNORECASE)
    info['title'] = re.sub(r'\s+', ' ', title.group(1)).strip()[:80] if title else ''
    lowered = html.lower()
    blocked_body = any(marker in lowered for marker in _BLOCK_MARKERS if marker.isascii())
    if not blocked_body:
        blocked_body = any(marker in html for marker in _BLOCK_MARKERS if not marker.isascii())
    info['blocked'] = bool(resp.status_code in (403, 405) or blocked_body)
    # 源站按出口 IP 拦截 = 403/405 **且** 响应体是 WAF 拦截页 **且** 没命中缓存。
    # 只凭状态码不算：那是「页面没了」，不是「这台机器被拦」，两者处置完全不同。
    info['origin_blocked'] = bool(
        resp.status_code in (403, 405) and blocked_body and not info['cache_hit']
    )
    info['ok'] = bool(resp.status_code == 200 and html)
    if not info['ok']:
        info['error'] = f'HTTP {resp.status_code}'
    return info


def _fetch_detail(url: str, proxies: Any = None, session: Any = None, retries: int = 1, timeout: int = 15,
                  referer: Any = None, *, only_referer: Any = None) -> dict[str, Any]:
    """抓一个页面并把「实际发生了什么」原样带回来，供不可用原因使用。

    `referer` 给了就只用它一个（调用方明确知道该发哪个来源时用：500 的
    `odds.500.com` 不带同站 Referer 会被 EdgeOne 挑战页挡掉，而澳客那套
    Referer 候选对它毫无用处——用错了只会白跑两趟）。不给就走
    `_referers_for(url)` 的候选链。

    返回 {ok, url, status, bytes, title, blocked, error, html, encoding, referer}
    外加缓存证据 `origin_blocked` / `cache_hit` / `age` / `x_cache_status` / `server`。

    尝试结构（有界，每来源最多 3 次往返）：
      1. 沿 `_referers_for` 的候选逐个试一次 Referer（桌面页 2 个、手机页 1 个）；
      2. 全部失败后**真的建一次带 cookie 的会话**（`_warm_session`）并在**同一个
         session 上**把最后一个 Referer 重发一次；
      3. 若这次是传输错误（超时/5xx）且 `retries >= 2`，再按 `retries` 退避重试。

    第 2 步是这次补上的：以前它藏在「`transport_error` 且 `retries >= 2`」的条件里，
    而全部 13 个调用点都传 `retries=1`，405 又被 `origin_blocked` 排除，所以
    `_warm_session` 在生产路径上**一次都没被调用过**——文档承诺的 cookie 预热是死代码。

    **`origin_blocked` 只描述「这一次 HTTP 往返看到了什么」**，不描述「这台机器是不是
    被源站整体拦掉」。后者只能由同出口探针（`_canary_probe`）判定：两种 405 的响应体
    一模一样（都是 `your request has been blocked`），只看响应体无法区分「Referer/
    路径不对」与「出口被拦」。返回里带 `referers_tried` / `warm_session_used`。
    """
    is_mobile = 'm.okooo.com' in url
    # `only_referer` 是「只发这一个来源」的显式覆盖（500 需要同站 Referer，澳客那套
    # 候选对它没用）；`referer` 保留给旧调用点，语义相同、同样只发一个。
    forced = str(only_referer or referer or '')
    referers = [forced] if forced else (_referers_for(url) or [_WARMUP_URL])
    active_session = session
    info: dict[str, Any] = {}
    last_error = ''
    tried: list[str] = []
    referers_tried: list[str] = []
    for candidate in referers:
        referers_tried.append(candidate)
        info = _http_attempt(
            url, proxies=proxies, session=active_session, referer=candidate, timeout=timeout,
        )
        info['referers_tried'] = list(referers_tried)
        if info['ok']:
            info['error'] = ''
            return info
        last_error = str(info.get('error') or 'empty response')
        tried.append(f'{candidate} → {last_error}')
        if info['origin_blocked']:
            # 这个 Referer 被拦：先别下结论，换下一个候选。
            continue
        if not info.get('transport_error') and 400 <= int(info['status']) < 500:
            # 非 WAF 的 4xx（404 等）：换 Referer 也不会让页面回来，直接返回。
            break
        time.sleep(min(3, 2 ** len(referers_tried)))

    # ② cookie 预热：这一次必须真的发生。只在还没有可用 session 时才建，
    #    复用的是**调用方给的 session**（同一条出口、同一份 cookie 罐）。
    warm_info: dict[str, Any] = {}
    if not info.get('ok') and active_session is None and referers_tried:
        active_session = _warm_session(
            proxies, mobile=is_mobile, referer=referers_tried[-1],
        )
        info['warm_session_used'] = True
        warm_info = _http_attempt(
            url, proxies=proxies, session=active_session,
            referer=referers_tried[-1], timeout=timeout,
        )
        warm_info['referers_tried'] = list(referers_tried)
        warm_info['warm_session_used'] = True
        info['cookie_retry'] = {
            'status': int(warm_info.get('status') or 0),
            'blocked': bool(warm_info.get('blocked')),
            'origin_blocked': bool(warm_info.get('origin_blocked')),
            'cache_hit': bool(warm_info.get('cache_hit')),
            'transport_error': str(warm_info.get('transport_error') or ''),
        }
        if warm_info.get('ok'):
            warm_info['error'] = ''
            return warm_info
        last_error = str(warm_info.get('error') or 'empty response')
        tried.append(f'cookie-session → {last_error}')
        info = dict(warm_info, cookie_retry=info.get('cookie_retry'))

    # ③ 传输错误才继续按 retries 退避；WAF/4xx 不再重试。
    if not info.get('ok') and info.get('transport_error'):
        for attempt in range(max(0, max(1, retries) - 1)):
            active_session = active_session or _warm_session(
                proxies, mobile=is_mobile, referer=referers_tried[-1] if referers_tried else None,
            )
            info = _http_attempt(
                url, proxies=proxies, session=active_session,
                referer=referers_tried[-1] if referers_tried else _WARMUP_URL, timeout=timeout,
            )
            info['referers_tried'] = list(referers_tried)
            if info['ok']:
                info['error'] = ''
                return info
            last_error = str(info.get('error') or 'empty response')
            if info['origin_blocked'] or not info.get('transport_error'):
                break
            time.sleep(min(3, 2 ** attempt))
    info['error'] = last_error or 'empty response'
    info['attempted'] = tried
    return info


def cs_source_urls(match_id: Any) -> list[str]:
    """市均波胆页的**直连**候选路径，按「最可能真的存在」排序。

    2026-12-11 现场实测（同出口、同一台机器，同一进程）：

      * `https://www.okooo.com/soccer/match/<id>/cs/`            405（阿里云 WAF 页，
        `x-cache-status: MISS`）—— 唯一含 `table#datatable` 的正式页面。
      * `m.okooo.com` 的 `match/cs.php`（CGI 写法，`MatchID` 作查询参数）—— 不放进候
        选。2026-11-28 的实机日志里它在同一主机回 404「页面找不到了」（同一次运行
        `m.okooo.com/jczq/` 是 200），2026-12-11 实测 405；两次都不是「被拦住就能靠
        重试过去」的形态，留着它只让每场多一次必然失败的往返。
      * `https://m.okooo.com/soccer/match/<id>/cs/`              405 —— 同路径的手机主机
        写法。留着它是因为它与上面那条是**两个主机名**，WAF 规则按主机下发时会分叉；
        实测今天同拦，但代价只是一次往返。

    直连候选之外还有第二条真实路线：代读（`_relay_fetch_cs`）。三条直连都被拦时才是
    「这一轮所有直连路径都拿不到」，此时才走代读，并把两条路线的结果都记进 `attempted`。
    """
    mid = str(match_id or '').strip()
    if not mid:
        return []
    return [
        f'https://www.okooo.com/soccer/match/{mid}/cs/',
        f'https://m.okooo.com/soccer/match/{mid}/cs/',
    ]


def _cs_relay_templates() -> list[str]:
    """代读模板列表：`OKOOO_CS_RELAY` 覆盖（逗号分隔，按序尝试）。

    留空 = 关闭代读；不含 `{url}` 的条目视为无效条目并跳过。默认只有一条
    （`_CS_RELAY_DEFAULT`）。配多条的意义：某一家取文服务被封时，运维可以在
    不改代码的前提下换另一条路线——这也是「至少两条真实可用的替代抓取路径」
    里代读这一侧的可运维性。
    """
    raw = os.environ.get('OKOOO_CS_RELAY')
    if raw is None:
        candidates = [_CS_RELAY_DEFAULT]
    else:
        candidates = [part.strip() for part in str(raw).split(',')]
    return [item for item in candidates if '{url}' in item]


def _relay_fetch_cs(url: str, *, proxies: Any = None, session: Any = None,
                    timeout: int = 40) -> dict[str, Any]:
    """经**代读取文服务**抓同一个澳客 URL（第二条真实抓取路径）。

    这不是「把抓不到包装成已重试」：它换的是**取文出口**（第三方服务自己出去取），
    所以澳客对本机的 path 级拦截不再生效。返回的形状与 `_fetch_detail` 一致，
    并且 `channel='relay'` / `relay_url=` 让日志与不可用原因能如实写出这一次是
    谁取到的字节。

    校验很硬：拿回来的 HTML 必须**含 `table#datatable`** 才算成功。代读服务在源站
    也给它 405 时，会把那张 WAF 错误页原样回给我们（HTTP 200 + 小体积），
    只看状态码会把它当成抓取成功——那是第二个「把失败说成成功」。

    多条模板时按序试，第一条给出可解析页面就返回；全失败时返回**最后一次**的结果，
    但 `relay_url` 填第一次尝试的地址，`relay_attempts` 记录每一条各自的结果。
    """
    templates = _cs_relay_templates()
    if not templates:
        return {
            'ok': False, 'url': url, 'status': 0, 'bytes': 0, 'title': '',
            'blocked': False, 'origin_blocked': False, 'cache_hit': False,
            'error': 'relay_disabled', 'html': '', 'encoding': '',
            'transport_error': '', 'channel': 'relay', 'relay_url': '',
            'x_cache_status': '', 'age': '', 'relay_attempts': [],
        }
    attempts: list[dict[str, Any]] = []
    info: dict[str, Any] = {}
    for template in templates:
        relay_url = template.format(url=url)
        info = _http_attempt(
            relay_url, proxies=proxies, session=session, referer=_CS_RELAY_REFERER,
            timeout=timeout, extra_headers=_CS_RELAY_HEADERS,
        )
        info['channel'] = 'relay'
        info['relay_url'] = relay_url
        info['relay_of'] = url
        if info.get('ok') and 'id="datatable"' not in str(info.get('html') or '').lower():
            # 代读服务自己也拿到拦截页：200 + WAF 正文。这不是成功。
            info['ok'] = False
            info['blocked'] = True
            info['error'] = 'relay_returned_unparseable_page'
        attempts.append({
            'relay_url': relay_url,
            'status': int(info.get('status') or 0),
            'bytes': int(info.get('bytes') or 0),
            'ok': bool(info.get('ok')),
            'error': str(info.get('error') or ''),
        })
        info['relay_attempts'] = list(attempts)
        if info.get('ok'):
            return info
    return info


def _canary_urls(match_id: Any = None) -> list[str]:
    """同出口探针的候选 URL，按「最可能 200」排序。

    第一条是 `https://m.okooo.com/jczq/`：它就在生产主路径上（`fetch_jczq31`
    与六盘口的竞彩块都抓这一页），2026-11-28 的实机日志里同一进程拿过
    `status=200 bytes=325583`。它是**同主机、同 UA 系列、已被证明可达**的路径，
    所以是最硬的反证：它 200 就说明「这台机器连不上澳客」不成立。
    其次用站点根的预热 URL 兜底。
    """
    urls = [_MOBILE_WARMUP_URL, _WARMUP_URL]
    if match_id not in (None, ''):
        # 同场次页只作最后兜底：它可能本身也被路径级规则挡住，不适合当探针。
        urls.append(f'https://www.okooo.com/soccer/match/{match_id}/')
    return urls


def _canary_probe(proxies: Any = None, session: Any = None,
                  match_id: Any = None, timeout: int = 15) -> dict[str, Any]:
    """用**同一个出口**打一条已知可达的澳客页面，验证「是不是这台机器被拦」。

    为什么要它：403/405 + WAF 响应体 + CDN 未命中只能证明**这条路径**这次没拿到，
    证明不了「出口 IP 被源站整体拦掉」。实测反例就在同一个进程里——同一次运行
    `m.okooo.com/jczq/` 是 200，而 `/soccer/match/<id>/cs/` 是 405。只凭后者就断言
    「机房/云段 IP 一律被拦、需要住宅 IP」，会把用户推去换出口，而真正该做的是
    换路径/换来源继续重试。

    探针本身成功 → 出口至少对部分澳客路径可达，`origin_blocked` 不成立；
    探针也 403/405/超时 → 才有资格说这一轮出口不可用，并且必须带上探针 URL
    与它自己的状态码作为证据。

    返回 {ok, url, status, error, cache_hit, route, transport_error}。
    失败时 additionally 带 `tried`：每个候选 URL 自己的结果——文案里必须能写出
    探针试过哪几条、各自什么状态码，而不是只报最后一条。
    """
    route = _route_label(proxies)
    last: dict[str, Any] = {'ok': False, 'url': '', 'status': 0, 'error': '',
                            'cache_hit': False, 'route': route, 'transport_error': '',
                            'tried': []}
    tried: list[dict[str, Any]] = []
    for url in _canary_urls(match_id):
        # 走和抓取完全相同的取字节入口（`_fetch_detail`），只是 retries=1：
        # 探针要回答的是「这个出口现在能不能拿到澳客页面」，不是「多试几次行不行」。
        info = _fetch_detail(url, proxies=proxies, session=session, retries=1, timeout=timeout)
        last = {
            'ok': bool(info.get('ok')),
            'url': url,
            'status': int(info.get('status') or 0),
            'error': str(info.get('error') or info.get('transport_error') or ''),
            'cache_hit': bool(info.get('cache_hit')),
            'route': route,
            'transport_error': str(info.get('transport_error') or ''),
        }
        tried.append({**last, 'tried': []})
        last['tried'] = list(tried)
        if last['ok']:
            return last
    return last


def _canary_line(probe: dict[str, Any]) -> str:
    """把探针结果压成一句可以直接贴进不可用原因的证据。

    失败时列出每个候选取到的状态码：只报最后一条会让「探针也挂了」变成一句没有
    细节的断言，而这一句正是「到底是不是出口问题」的唯一证据。
    """
    route = probe.get('route') or '?'
    rows = [r for r in (probe.get('tried') or []) if isinstance(r, dict)]
    if probe.get('ok'):
        url = str(probe.get('url') or '-')
        cached = '命中缓存' if probe.get('cache_hit') else '未命中缓存'
        return f'探针 {url} → HTTP {probe.get("status") or "?"}（{cached}, route={route}）'
    if rows:
        parts = []
        for row in rows:
            status = row.get('status') or row.get('error') or 'no-response'
            cached = '命中缓存' if row.get('cache_hit') else '未命中缓存'
            parts.append(f'{row.get("url") or "-"} → HTTP {status}（{cached}）')
        return f'探针全部失败（route={route}）：' + '；'.join(parts)
    return f'探针未取得结果（route={route}）'


def _next_referer(referers: list[str], current: str) -> str | None:
    """取当前 Referer 之后的下一个候选；没有就返回 None。"""
    try:
        index = referers.index(current)
    except ValueError:
        return referers[0] if referers else None
    return referers[index + 1] if index + 1 < len(referers) else None


# 缓存版本：打包格式一变就 +1，旧包一律拒绝并重抓。
# 没有版本的缓存会让「任何跑过旧版本的机器」永久看不到之后的修复——
# 用户的 channel=desktop_cs / books=25 / jc=0 正是旧包被当成新数据。
CACHE_SCHEMA = 3
_ACCEPTED_CS_CHANNELS = {'mobile', 'okooo_cs'}


def _cache_stamp(pack: dict[str, Any]) -> dict[str, Any]:
    """给要落盘的包盖上版本和时间戳。"""
    if isinstance(pack, dict):
        pack['cache_schema'] = CACHE_SCHEMA
        pack['built_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    return pack


def _cache_reject_reason(cache: Path, data: Any, *, require_31: bool = False) -> str:
    """判断一个缓存包还能不能用。返回拒绝原因，'' 表示可用。

    四条硬规则：
      * cache_schema 必须是当前版本（旧包 = 旧解析逻辑的产物）；
      * 六盘口包必须带 schema 3 引入的四个竞彩盘口字段，
        否则是「用旧解析器写的包」——它永远不会有 jc_handicap /
        total_goals_odds / htft_odds，继续复用等于让新解析器一次都不跑；
      * correct_score_channel 必须是现在真正会写出的通道
        （desktop_cs 是旧标签，出现即说明是旧包）；
      * 若要求 31 全表，包里必须有合并后的 31 项（cs31_complete / 31 个键）。
    """
    if not isinstance(data, dict) or not data:
        return 'cache_empty'
    # 六盘口包专用判据放在版本号之前：旧解析器写的 six 包与当前版本号只差一个数字，
    # 报「cache_schema_old」看不出是解析器换过，报「cache_schema_board_parser」
    # 才能让用户知道该重抓。cs 包（带 correct_score_page_avg）不适用这条。
    _is_six_pack = (
        'correct_score_page_avg' not in data
        and any(k in data for k in ('boards_hit', 'source_report', 'fetch_urls'))
    )
    if _is_six_pack and not any(
        k in data for k in ('jc_list_boards', 'total_goals_odds', 'htft_odds', 'jc_handicap')
    ):
        return 'cache_schema_board_parser'
    if int(data.get('cache_schema') or 0) != CACHE_SCHEMA:
        return 'cache_schema_old'
    if 'correct_score_channel' in data:
        ch = str(data.get('correct_score_channel') or '')
        if ch and ch not in _ACCEPTED_CS_CHANNELS:
            return 'cache_channel_stale'
    if require_31:
        page = data.get('correct_score_page_avg')
        n = len(page) if isinstance(page, dict) else 0
        if not data.get('cs31_complete') or n < 31:
            return 'cache_missing_jc31'
    return ''


def _read_json_cache(
    path: Path, *, require_31: bool = False, label: str = '澳客手机CS',
) -> dict[str, Any] | None:
    """读缓存；旧版本/旧通道/缺31 一律拒绝，并打印一行原因后重抓。"""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"   ⚠️ [{label}] 缓存读取跳过 {path.name}: {type(exc).__name__}")
        return None
    if not isinstance(data, dict):
        return None
    reason = _cache_reject_reason(path, data, require_31=require_31)
    if reason:
        # 明确说出来，不要静默重抓——否则用户无从知道为什么之前的修复「没生效」。
        print(
            f"   ♻️ [{label}] 缓存已作废 {path.name}: reason={reason} "
            f"(schema={data.get('cache_schema') or 0}→{CACHE_SCHEMA}, "
            f"channel={data.get('correct_score_channel') or '-'})，重新抓取"
        )
        try:
            path.unlink()
        except OSError:
            pass
        return None
    return data


def _parse_score_odds_from_text(text: str) -> dict[str, float]:
    odds = {}
    # Handles compact HTML/text containing score followed by decimal odds.
    for score, odd in re.findall(r'(?:>|\b)(\d+\s*[-:：]\s*\d+)(?:<|\b)[^\d]{0,80}([1-9]\d?(?:\.\d+)?)', text):
        try:
            odds[score.replace('：', '-').replace(':', '-').replace(' ', '')] = float(odd)
        except ValueError:
            continue
    return odds


def _okooo_only_data_mode(*args: Any, **kwargs: Any) -> bool:
    return bool(kwargs.get('data_only', False))


def _okooo_cs_odds_plausible(od: Any, floor: float = 2.01) -> bool:
    try:
        return float(od) >= float(floor)
    except (TypeError, ValueError, OverflowError):
        return False


def _looks_like_score_map(value: Any) -> bool:
    """一个 dict 是不是「比分→赔率」裸映射（而不是带键的 pack）。

    判据：没有任何已知的容器键，且过半的键看起来像比分（1-0 / 1:0 / 胜其它）。
    """
    if not isinstance(value, dict) or not value:
        return False
    known = {
        'correct_score_jc_official', 'jc_score_odds', 'correct_score_page_avg',
        'correct_score_books_avg', 'correct_score_site_avg', 'available', 'channel',
        'match_id', 'boards_hit', 'missing', 'source_report',
    }
    if known & set(value):
        return False
    score_like = 0
    for key, odd in value.items():
        text = str(key or '').strip()
        if re.fullmatch(r'\d{1,2}\s*[-:：]\s*\d{1,2}', text) or '其它' in text:
            try:
                if float(odd) > 1:
                    score_like += 1
            except (TypeError, ValueError, OverflowError):
                continue
    return score_like > 0 and score_like * 2 >= len(value)


def _okooo_apply_jc_score_fill(
    record: dict[str, Any],
    pack: dict[str, Any] | None = None,
    source_note: str = '',
    overwrite: bool = False,
) -> dict[str, Any]:
    """把竞彩比分赔率写进 record['correct_score_jc_official']。

    `pack` 既可以是带键的容器（jc_score_odds / correct_score_jc_official），
    也可以直接是裸的 {score: odd} 映射。历史上只认前者，于是调用方把裸映射
    传进来时什么都写不进去，日志里 `jc=0` 永远消不掉。
    """
    if not isinstance(record, dict):
        return {}
    src = pack if isinstance(pack, dict) else record
    jc = src.get('correct_score_jc_official') or src.get('jc_score_odds') or {}
    if not (isinstance(jc, dict) and jc) and _looks_like_score_map(src):
        jc = src
    if not (isinstance(jc, dict) and jc) and _looks_like_score_map(record):
        jc = record
    if isinstance(jc, dict) and jc:
        if overwrite or not record.get('correct_score_jc_official'):
            record['correct_score_jc_official'] = dict(jc)
        if source_note:
            record['correct_score_jc_source_note'] = source_note
    return record


def parse_mobile_nav_ft_score(html: Any, match_id: Any = None) -> str:
    text = str(html or '')
    patterns = [r'(\d+)\s*[-:：]\s*(\d+)\s*(?:完|全场|FT)?', r'全场[^0-9]*(\d+)\s*[-:：]\s*(\d+)']
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return f'{int(m.group(1))}-{int(m.group(2))}'
    return ''


def mobile_vs_full_time_score(nav_score: Any, actual_score: Any) -> bool:
    return str(nav_score or '').replace(':', '-').strip() == str(actual_score or '').replace(':', '-').replace(' (进行中)', '').strip()


def _looks_like_final_score(text: Any) -> bool:
    match = re.fullmatch(r'\s*(\d{1,2})\s*[-:：]\s*(\d{1,2})\s*', str(text or ''))
    if not match:
        return False
    left, right = int(match.group(1)), int(match.group(2))
    return 0 <= left <= 15 and 0 <= right <= 15


def jingcai_board_row_finished(
    row: Any = None,
    today_md: str = '',
    *,
    day_closed: bool = False,
    end: Any = None,
    inside_end_hide: bool = False,
) -> bool:
    if day_closed or inside_end_hide:
        return True
    end_text = str(end or '').strip().lower()
    if end_text in {'1', 'true', 'yes', 'y', 'end', 'ended', 'closed', 'finish', 'finished', 'done', '完', '已完', '全场'}:
        return True
    if end_text and _looks_like_final_score(end_text):
        return True
    try:
        zvs = row.select_one('.zVS') if row is not None and hasattr(row, 'select_one') else None
        zvs_text = zvs.get_text(strip=True) if zvs is not None else ''
        if _looks_like_final_score(zvs_text):
            return True
    except (AttributeError, TypeError):
        pass
    text = ' '.join(str(x) for x in row) if isinstance(row, (list, tuple)) else str(row or '')
    return any(k in text for k in ('完', '全场', '已完', 'FT')) or _looks_like_final_score(text)


def build_score_market_heat_ranking(
    odds_map: Any = None,
    correct_score_rows: Any = None,
    pool_enriched: Any = None,
    page_avg_odds: Any = None,
    heat_source: str = 'okooo_mobile_cs_existing_odds',
    channel: str = 'mobile',
    **kwargs: Any,
) -> dict[str, Any]:
    """按比分赔率排热度。

    `channel` 是正式参数名，但历史调用方（以及已发布的单文件内嵌副本）
    发的是 `heat_channel`。这里接受它作为别名，避免一个关键字名把整块
    score_market_heat 打挂——那会连带方向锁重建失败。
    """
    alias_channel = kwargs.get('heat_channel')
    if alias_channel and (not channel or channel == 'mobile'):
        # 显式传了别名就以它为准（默认值 'mobile' 不算显式）。
        channel = str(alias_channel)
    if not channel:
        channel = 'unknown'
    # 法律通道标签归一：桌面波胆页抓到的市均是合法的 27 家公司均值，
    # 不是被禁的「桌面分析页/pool31」。历史标签 desktop_cs 归一成 okooo_cs，
    # 让 _is_legal_mobile_cs_heat 的 okooo_cs_books_avg 分支能认它。
    # 标签归一前先强制成字符串：heat_source/channel 可能被传 None 或数字，
    # `'desktop' in None` 会直接 TypeError，把整块 heat 打挂。
    channel = str(channel or '')
    heat_source = str(heat_source or '')
    if channel in {'desktop_cs', 'okooo_desktop_cs', 'okooo_cs_desktop'}:
        channel = 'okooo_cs'
    if 'desktop' in heat_source:
        heat_source = 'okooo_cs_books_avg'
    rows = []
    odds_sources: list[tuple[str, Any]] = []
    if isinstance(odds_map, dict):
        odds_sources.extend((str(score), raw) for score, raw in odds_map.items())
    if isinstance(page_avg_odds, dict):
        odds_sources.extend((str(score), raw) for score, raw in page_avg_odds.items())
    if isinstance(correct_score_rows, dict):
        odds_sources.extend((str(score), raw) for score, raw in correct_score_rows.items())
    elif isinstance(correct_score_rows, (list, tuple)):
        for item in correct_score_rows:
            if isinstance(item, dict):
                score = item.get('score') or item.get('name') or item.get('cs')
                odds_sources.append((str(score or ''), item))
            elif isinstance(item, (list, tuple)) and item:
                odds_sources.append((str(item[0]), item[1] if len(item) > 1 else None))
            else:
                odds_sources.append((str(item), None))
    enriched_by_score: dict[str, Any] = {}
    if isinstance(pool_enriched, dict):
        enriched_by_score = {str(k).replace(':', '-'): v for k, v in pool_enriched.items()}
    elif isinstance(pool_enriched, (list, tuple)):
        for item in pool_enriched:
            if isinstance(item, dict):
                score = str(item.get('score') or item.get('name') or item.get('cs') or '').replace(':', '-')
                if score:
                    enriched_by_score[score] = item
    seen: set[str] = set()
    for score, raw in odds_sources:
        score_key = str(score or '').replace(':', '-').strip()
        if not score_key or score_key.lower() == 'none' or score_key in seen:
            continue
        seen.add(score_key)
        # `float()` raises OverflowError — not ValueError — for an int literal
        # too large for a double (e.g. a 400-digit number that `json.loads`
        # happily produced from a broken scrape field). Catching only
        # (TypeError, ValueError) let that escape to the caller. The value is
        # unrepresentable, so it lands in the same bucket as NaN/inf.
        reject = ''
        try:
            odd = raw.get('odds') or raw.get('avg') or raw.get('value') if isinstance(raw, dict) else raw
            if odd is None and score_key in enriched_by_score and isinstance(enriched_by_score[score_key], dict):
                odd = enriched_by_score[score_key].get('odds') or enriched_by_score[score_key].get('avg')
            odd_f = float(odd) if odd is not None else 0.0
        except OverflowError:
            reject = 'odds_not_finite'
            odd_f = 0.0
        except (TypeError, ValueError):
            odd_f = 0.0
        # NaN 会穿过所有比较（NaN > 1 为 False，但 NaN 会原样写进 avg_odds），
        # ±inf 会变成 1/inf=0 的「合法」热度。两者都不是赔率，按「未形成」处理：
        # 记为 0.0 并带 rejected 原因，绝不把 NaN 留在数值字段里。
        if not reject and not math.isfinite(odd_f):
            reject = 'odds_not_finite'
            odd_f = 0.0
        elif not reject and odd_f < 0:
            reject = 'odds_negative'
            odd_f = 0.0
        enriched = enriched_by_score.get(score_key)
        row = {'score': score_key, 'odds': odd_f, 'heat': (1.0 / odd_f if odd_f > 1 else 0.0)}
        if reject:
            row['odds_rejected'] = reject
        # avg_odds 是赔率的同义词：合法市均闸门按 avg_odds 数「可用的行」，
        # 只发 odds 会让真市均被判非法。
        row['avg_odds'] = odd_f
        if isinstance(enriched, dict):
            row.update({k: v for k, v in enriched.items() if k not in row})
            if row.get('avg_odds') in (None, 0, 0.0) and odd_f:
                row['avg_odds'] = odd_f
        rows.append(row)
    rows.sort(key=lambda r: r['heat'], reverse=True)
    return {
        'available': bool(rows),
        'source': heat_source,
        'heat_source': heat_source,
        'channel': channel,
        'ranking': rows,
        'top_scores': [r['score'] for r in rows[:8]],
    }


def _unavailable(reason: str, **extra: Any) -> dict[str, Any]:
    """统一的不可用载板。

    即使不可用也带空的 ranking / top_scores / source / channel，
    调方不必对「有没有这个键」做分支（自检与下游都按同一形状读取）。
    """
    data = {
        'available': False,
        'channel': 'mobile',
        'reason': reason,
        'block_reason': reason,
        'source': '',
        'heat_source': '',
        'ranking': [],
        'top_scores': [],
    }
    data.update(extra)
    return data


_CS_SCORE_HEADERS = ['1:0', '2:0', '2:1', '3:0', '3:1', '3:2', '4:0', '4:1', '4:2', '4:3',
                     '0:0', '1:1', '2:2', '3:3', '4:4']
# 客胜行没有表头，格子与表头前 10 列一一对应，但比分要反过来读：
# 表头第 1 列「1:0」在客胜行表示客队 1:0 取胜 → '0:1'。第 11 列起是 rowspan 的平局列，客胜行没有。
_CS_AWAY_FROM_HOME = ['0:1', '0:2', '1:2', '0:3', '1:3', '2:3', '0:4', '1:4', '2:4', '3:4']


def _parse_cs_datatable(html: Any) -> dict[str, Any]:
    """解析澳客波胆页 table#datatable。

    真实结构（2026-11 现场确认）：一行表头 `<b>1:0</b>…<b>4:4</b>` 共15列，
    后面每个公司占两行（主胜行 / 客胜行），客胜行少一列（最后一列 rowspan 合并）。
    第16列开始是「1:1 … 4:4」的 rowspan=2 单元格，因此客胜行的格子数更少。

    返回 {page_avg, books_avg, books_n, row_count, header_count, stage}。
    解析不到就是 stage 指向具体卡在哪一步，不给假数据。
    """
    out: dict[str, Any] = {
        'page_avg': {}, 'books_avg': {}, 'books_n': 0,
        'row_count': 0, 'header_count': 0, 'stage': 'ok',
    }
    table = re.search(r'<table[^>]*id="datatable"[^>]*>([\s\S]*?)</table>', str(html or ''), re.IGNORECASE)
    if not table:
        out['stage'] = 'datatable_missing'
        return out
    body = table.group(1)
    header = re.search(r'<tr[^>]*class="titlebg"[^>]*>([\s\S]*?)</tr>', body, re.IGNORECASE)
    if not header:
        out['stage'] = 'header_row_missing'
        return out
    cols = re.findall(r'<b>\s*(\d+)\s*:\s*(\d+)\s*</b>', header.group(1))
    if not cols:
        out['stage'] = 'header_scores_missing'
        return out
    out['header_count'] = len(cols)
    headers = [f'{home}:{away}' for home, away in cols]

    def _num(text: Any) -> float | None:
        token = str(text or '').replace(',', '').replace('%', '').strip()
        if not token or token in {'-', '—', '--'}:
            return None
        try:
            value = float(token)
        except ValueError:
            return None
        return value if value > 1 else None

    avg: dict[str, list[float]] = {}
    books: dict[str, list[float]] = {}
    books_n = 0
    home_scores: dict[str, float | None] = {}
    pending_home_for = ''  # 'avg' | 'books' | ''
    # 客胜行没有自己的表头：它的格子按固定顺序对应客胜比分，与主页表头无关。
    away_order = list(_CS_AWAY_FROM_HOME)
    for raw_row in re.finditer(r'<tr([^>]*)>([\s\S]*?)</tr>', body, re.IGNORECASE):
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', raw_row.group(2), re.IGNORECASE)
        if not cells:
            continue
        plain = [
            re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cell)).strip()
            for cell in cells
        ]
        if any('公司名' in text for text in plain):
            continue
        joined = ' '.join(plain)
        is_avg_row = '平均值' in joined
        is_border_row = ('最大值' in joined or '最小值' in joined)
        # 找这一行里「主胜 / 客胜」标记的位置
        side = ''
        side_at = -1
        for idx, text in enumerate(plain):
            if text in ('主胜', '客胜'):
                side, side_at = text, idx
                break
        # 位置必须保留：'-' 是一个「没有赔率」的占位，删掉会让整行错位。
        if side:
            slots = [_num(t) for t in plain[side_at + 1:]]
        else:
            slots = [_num(t) for t in plain[1:]]
            if not any(value is not None for value in slots):
                continue
        if is_border_row:
            continue
        if side == '主胜':
            # 主胜行决定这一对行写进哪张表；客胜行随后沿用 pending_home_for。
            home_target = avg if is_avg_row else books
            home_scores = {}
            for header, value in zip(headers, slots):
                home_scores[header] = value
                if value is not None:
                    home_target.setdefault(header, []).append(value)
            pending_home_for = 'avg' if is_avg_row else 'books'
            if not is_avg_row:
                books_n += 1
            continue
        if side == '客胜' and pending_home_for:
            # 客胜行自己不含「平均值」字样，目标表必须沿用主胜行的判定，
            # 否则客胜那一半的平均值会被当成公司数据混进 books。
            away_target = avg if pending_home_for == 'avg' else books
            merged = dict(home_scores)
            for header, value in zip(away_order, slots):
                merged[header] = value
            for header, value in merged.items():
                if value is None:
                    continue
                away_target.setdefault(header, []).append(value)
            if pending_home_for != 'avg':
                out['row_count'] += 1
            pending_home_for = ''
            continue
    if not books and not avg:
        out['stage'] = 'no_odds_rows'
        return out
    out['books_avg'] = {
        header: round(sum(values) / len(values), 4)
        for header, values in books.items() if values
    }
    out['page_avg'] = {
        header: round(sum(values) / len(values), 4)
        for header, values in avg.items() if values
    }
    if not out['page_avg']:
        # 没有「平均值」汇总行时，用已抓公司均值代替，并标明来源。
        out['page_avg'] = dict(out['books_avg'])
        out['stage'] = 'page_avg_from_books'
    out['books_n'] = books_n
    return out


def fetch_jczq31(match_id: Any, proxies: Any = None, session: Any = None) -> dict[str, Any]:
    """抓竞彩官方 31 比分赔率（唯一来源：竞足赛程页 var oddsData）。

    这是「补齐 9 个市均覆盖不到的选项」的唯一入口，供 CS 抓取、补抓、以及
    enrich 的 force_rescrape 复用（后者以前只调 scrape_okooo_mobile_cs_zuizhi，
    那条路根本不碰 jczq，所以「重新抓全」永远补不上那 9 项）。

    返回 {'available', 'odds', 'orderid', 'raw_count', 'stage', 'report'}。
    """
    mid = str(match_id or '').strip()
    out: dict[str, Any] = {'available': False, 'odds': {}, 'orderid': '', 'raw_count': 0, 'stage': ''}
    if not mid:
        out['stage'] = 'no_match_id'
        return out
    url = 'https://m.okooo.com/jczq/'
    page, cached, fetched_at = _jczq_page_cached(url, proxies=proxies, session=session)
    report = {
        'url': url, 'channel': 'mobile',
        'status': int(page.get('status') or 0),
        'bytes': int(page.get('bytes') or 0),
        'title': str(page.get('title') or ''),
        'blocked': bool(page.get('blocked')),
        'cached': bool(cached),
        'fetched_at': fetched_at,
        'stage': '',
        'orderid': '',
    }
    if not page.get('ok'):
        report['stage'] = 'fetch_failed'
        return {**out, 'stage': 'fetch_failed', 'report': report}
    parsed = parse_jczq_score_odds(page.get('html'), mid)
    report['stage'] = parsed.get('stage') or ''
    report['orderid'] = parsed.get('orderid') or ''
    if not parsed.get('available') and cached:
        # 缓存页里没有本场（抓缓存时还没上架）：真抓一次再解析。
        page = _fetch_detail(url, proxies=proxies, session=session, retries=1)
        if page.get('ok'):
            _remember_jczq_page(url, page)
            parsed = parse_jczq_score_odds(page.get('html'), mid)
            report.update({
                'status': int(page.get('status') or 0),
                'bytes': int(page.get('bytes') or 0),
                'cached': False,
                'fetched_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                'stage': parsed.get('stage') or '',
                'orderid': parsed.get('orderid') or '',
            })
    return {
        'available': bool(parsed.get('available')),
        'odds': dict(parsed.get('odds') or {}),
        'orderid': parsed.get('orderid') or '',
        'raw_count': int(parsed.get('raw_count') or 0),
        'stage': parsed.get('stage') or '',
        'report': report,
    }


def _jc_line_of_boundary(raw: Any) -> float | None:
    """页面 `Boundary.SportteryWDL` 的竞彩让球值（`+1` / `-1` / `-2` / `0`）。

    只认整数：竞彩让球是整球，出现小数说明字段含义变了，宁可不用也不硬转。
    符号保持页面原样（正数=主队受让），与 `derive_markets_from_matrix` 的
    `net + handicap` 判胜平负口径一致。
    """
    text = str(raw if raw is not None else '').strip()
    if not text:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(value) or abs(value - round(value)) > 1e-9:
        return None
    return float(round(value))


def parse_jczq_list_boards(html: Any, match_id: Any) -> dict[str, Any]:
    """从 `m.okooo.com/jczq/` 同一份 oddsData 取胜平负/竞彩让球/总进球/半全场。

    这四项与比分块（`parse_jczq_score_odds`）同页同一次请求，是它们的真实来源；
    以前只读 SportteryScore，其余四块在本仓库零命中，于是这四块只能去撞
    被 WAF 拦的桌面端点，日志里就出现「六盘口缺三个」。

    返回 {'available', 'orderid', 'blocks': {板名: {...}}, 'hit': [板名], 'stage'}。
    每块各自带 `stage`：`ok` / `block_absent`（本场没开这个玩法）/
    `odds_incomplete_N_of_M`（块在但项数不够，半填）。缺就是缺，绝不补值。
    """
    text = str(html or '')
    out: dict[str, Any] = {
        'available': False, 'orderid': '', 'blocks': {}, 'hit': [], 'stage': 'ok',
        'source': 'jczq_list_oddsData',
    }
    data = _decode_js_object(text)
    if not data:
        out['stage'] = 'odds_data_missing'
        return out
    orderid = _jc_orderid_for_match(text, match_id)
    if not orderid:
        out['stage'] = 'orderid_not_found'
        return out
    out['orderid'] = orderid
    _slot_raw = data.get(orderid)
    slot: dict[str, Any] = _slot_raw if isinstance(_slot_raw, dict) else {}
    if not slot:
        out['stage'] = 'orderid_slot_absent'
        return out
    odds_list_raw = slot.get('OddsList')
    odds_list: dict[str, Any] = odds_list_raw if isinstance(odds_list_raw, dict) else {}

    def _price(block: dict[str, Any], code: str) -> float | None:
        value = _num_of(block.get(code))
        return value if value is not None and value > 1 else None

    # 胜平负 ← SportteryNWDL（16/15/14）+ 平手块。见上方编码表的三条证据。
    straight_raw = odds_list.get('SportteryNWDL') or {}
    wdl: dict[str, Any] = {'odds_1x2': {}, 'stage': 'block_absent'}
    if isinstance(straight_raw, dict) and straight_raw:
        odds = {}
        for code, side in _JCZQ_STRAIGHT_CODES:
            value = _price(straight_raw, code)
            if value is not None:
                odds[side] = value
        if len(odds) == 3:
            wdl.update({
                'odds_1x2': {
                    **odds,
                    'Home': odds['home'], 'Draw': odds['draw'], 'Away': odds['away'],
                },
                'stage': 'ok',
                'source': 'jczq_list_oddsData',
                'source_block': 'SportteryNWDL',
                'source_url': 'https://m.okooo.com/jczq/#oddsData.OddsList.SportteryNWDL',
            })
        else:
            wdl['stage'] = f'odds_incomplete_{len(odds)}_of_3'
    out['blocks']['胜平负'] = wdl

    # 竞彩让球胜平负 ← SportteryWDL（13/11/10）+ Boundary 让球数
    handicap_raw = odds_list.get('SportteryWDL') or {}
    _boundary_raw = slot.get('Boundary')
    boundary: dict[str, Any] = _boundary_raw if isinstance(_boundary_raw, dict) else {}
    jc_line = _jc_line_of_boundary(boundary.get('SportteryWDL'))
    nwdl: dict[str, Any] = {'odds': {}, 'line': jc_line, 'stage': 'block_absent'}
    if isinstance(handicap_raw, dict) and handicap_raw:
        odds = {}
        for code, side in _JCZQ_HANDICAP_CODES:
            value = _price(handicap_raw, code)
            if value is not None:
                odds[side] = value
        if len(odds) == 3 and jc_line is not None:
            nwdl.update({
                'odds': {**odds, 'Home': odds['home'], 'Draw': odds['draw'], 'Away': odds['away']},
                'stage': 'ok',
                'source': 'jczq_list_oddsData',
                'source_block': 'SportteryWDL+Boundary.SportteryWDL',
            })
        elif len(odds) == 3:
            # 赔率齐但让球数读不出来：不能把三项赔率挂到错误的盘口上，整块不用。
            nwdl['stage'] = 'boundary_absent'
        else:
            nwdl['stage'] = f'odds_incomplete_{len(odds)}_of_3'
    out['blocks']['竞彩让球'] = nwdl

    # 总进球 0..7+
    tg_raw = odds_list.get('SportteryTotalGoals') or {}
    total_goals: dict[str, Any] = {'odds': {}, 'stage': 'block_absent'}
    if isinstance(tg_raw, dict) and tg_raw:
        odds = {}
        for code, goals in _JCZQ_TOTAL_GOALS_CODES:
            value = _price(tg_raw, code)
            if value is not None:
                odds[goals] = value
        total_goals.update({
            'odds': odds,
            'stage': 'ok' if len(odds) == 8 else f'odds_incomplete_{len(odds)}_of_8',
            'source': 'jczq_list_oddsData',
            'source_block': 'SportteryTotalGoals',
        })
    out['blocks']['总进球'] = total_goals

    # 半全场 3x3
    hf_raw = odds_list.get('SportteryHalfFull') or {}
    half_full: dict[str, Any] = {'odds': {}, 'stage': 'block_absent'}
    if isinstance(hf_raw, dict) and hf_raw:
        odds = {}
        for code, label in _JCZQ_HALF_FULL_CODES:
            value = _price(hf_raw, code)
            if value is not None:
                odds[label] = value
        half_full.update({
            'odds': odds,
            'stage': 'ok' if len(odds) == 9 else f'odds_incomplete_{len(odds)}_of_9',
            'source': 'jczq_list_oddsData',
            'source_block': 'SportteryHalfFull',
        })
    out['blocks']['半全场'] = half_full

    out['hit'] = [name for name, block in out['blocks'].items() if block.get('stage') == 'ok']
    out['available'] = bool(out['hit'])
    return out


def _board_value_present(value: Any) -> bool:
    """空串、空容器、None 算没有。0 与 0.0 是平手盘，算有。"""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return True


def copy_ok_list_boards(target: dict[str, Any], parsed: Any, *, overwrite: bool = False) -> list[str]:
    """把 oddsData 里 stage==ok 的四块抄进六盘口包。

    只抄胜平负 / 竞彩让球 / 总进球 / 半全场。亚盘和大小球不在这份 oddsData 里，
    这里不写、也不造。某一块已经有值时默认不覆盖。
    返回这次新写上的字段名。
    """
    if not isinstance(target, dict) or not isinstance(parsed, dict):
        return []
    blocks = parsed.get('blocks') if isinstance(parsed.get('blocks'), dict) else {}
    written: list[str] = []

    def _take(field: str, value: Any) -> None:
        if not _board_value_present(value):
            return
        if not overwrite and _board_value_present(target.get(field)):
            return
        target[field] = value
        written.append(field)

    for name, block in blocks.items():
        if not isinstance(block, dict) or str(block.get('stage') or '') != 'ok':
            continue
        if name == '胜平负':
            _take('odds_1x2', dict(block.get('odds_1x2') or {}))
        elif name == '竞彩让球':
            _take('jc_handicap', block.get('line'))
            if 'jc_handicap' in written or _board_value_present(target.get('jc_handicap')):
                odds = block.get('odds')
                if isinstance(odds, dict) and odds and (
                    overwrite or not _board_value_present(target.get('jc_handicap_odds'))
                ):
                    target['jc_handicap_odds'] = dict(odds)
        elif name == '总进球':
            _take('total_goals_odds', dict(block.get('odds') or {}))
        elif name == '半全场':
            _take('htft_odds', dict(block.get('odds') or {}))
    if written:
        missing = [item for item in (target.get('missing') or []) if item not in written]
        target['missing'] = missing
        hit = target.get('boards_hit')
        if not isinstance(hit, dict):
            hit = {}
            target['boards_hit'] = hit
        labels = {
            'odds_1x2': '胜平负',
            'jc_handicap': '竞彩让球',
            'total_goals_odds': '总进球',
            'htft_odds': '半全场',
        }
        for field in written:
            label = labels.get(field)
            if label:
                hit[label] = True
    return written


def _stage_reason(stage: Any, page: dict[str, Any] | None = None) -> str:
    """把解析阶段翻成一个能指导处置的原因码。

    这四个原因对应四种完全不同的动作，混成一个「fetch_failed」会让用户
    无法判断该等缓存还是该改解析：
      transport_failed   请求根本没拿到响应（超时/DNS/连接被重置）→ 重试/查网络
      http_error         拿到响应但状态码不是 200                    → 查 CDN/源站
      origin_blocked     源站按出口 IP 拦（WAF 拦截页）              → 换出口/等缓存命中
      parsed_no_rows     页面是我们认识的页，但一个公司行都没有       → 页面结构变了，改解析
      parsed_no_line     有公司行，但取不出盘口线                     → 页面结构变了，改解析
      parsed_no_company  有页面，但找不到「竞**方」公司行             → 页面结构变了，改解析
      unmapped_line      盘口线文本取到了，但中文盘口词典没收录       → 补词表
      ok                 成功
    绝不把「页面取到了但解析不出」叫 fetch_failed。
    """
    text = str(stage or '').strip()
    page = page if isinstance(page, dict) else {}
    _failed = page.get('ok') is False or (
        # attempt 记录不带 ok 键，靠它自己的 stage 判断这次尝试成没成
        page.get('ok') is None and text in ('', 'fetch_failed')
    )
    if page and _failed:
        if page.get('origin_blocked'):
            return 'origin_blocked'
        if page.get('transport_error'):
            return 'transport_failed'
        status = int(page.get('status') or 0)
        if status and status != 200:
            return f'http_error_{status}'
        if not status:
            return 'transport_failed'
        # 200 但 ok=False：拿到响应却没有可用正文（空体/非 HTML），这不是传输失败。
        return 'response_empty'
    # 没有 ok 标志时按状态码兜底判「拿到了没有」。
    if page and page.get('ok') is None:
        status = int(page.get('status') or 0)
        if status and status != 200 and text in ('', 'fetch_failed'):
            return f'http_error_{status}'
    if not text or text == 'ok':
        return 'ok'
    if text.startswith('unmapped_line_text'):
        return 'unmapped_line'
    if text in {'no_line', 'no_line_text', 'avg_row_has_no_line', 'avg_row_missing',
                'page_shell_only_data_loaded_by_js', 'latest_odds_incomplete', 'odds_incomplete',
                'no_odds'}:
        return 'parsed_no_line'
    if text in {'no_rows', 'no_odds_rows', 'page_avg_from_books'}:
        return 'parsed_no_rows'
    if text in {'company_row_missing'}:
        return 'parsed_no_company'
    return text


def _attempt_chain(attempts: Any) -> str:
    """把同一块盘口的每次尝试渲染成一条链，一次尝试只带自己的状态码与阶段。

    历史缺陷：summary 的 `status` 取第一次尝试、`stage` 取最后一次尝试，
    于是日志出现 `ou:fetch_failed/HTTP200`——HTTP 200 来自手机页，
    fetch_failed 来自桌面页，两者根本不是同一次请求。用户据此无法判断
    该等 CDN 缓存还是该改解析。
    """
    rows = [a for a in (attempts or []) if isinstance(a, dict)]
    if not rows:
        return ''
    return ' → '.join(
        '{ch} {status} {stage} {bytes}B{title}'.format(
            ch=str(a.get('channel') or '?'),
            status=('HTTP' + str(a.get('status'))) if a.get('status') else 'no-response',
            stage=_stage_reason(a.get('stage'), a),
            bytes=int(a.get('bytes') or 0),
            title=(f" {str(a.get('title'))[:40]}" if a.get('title') else ''),
        ).strip()
        for a in rows
    )


def _jc31_side_channel(
    match_id: Any, proxies: Any = None, session: Any = None,
) -> dict[str, Any]:
    """市均不可用时，仍然单独把竞彩 31 比分赔率抓回来（独立真实来源）。

    「市均页被 WAF 拦」与「竞彩31拿不到」是两件事：前者只说明市均这 22 项没有，
    后者才说明那 9 个市均覆盖不到的选项也没了。以前两者混在一个返回值里，
    市均一失败就整包返回 unavailable，竞彩31 一次都没抓过——
    「已尝试重抓。抓全前不做系统分析」因此可以无限循环。

    这里只回填 jc31 相关键；市均相关键一个都不伪造。
    """
    mid = str(match_id or '').strip()
    if not mid:
        return {}
    try:
        res = fetch_jczq31(mid, proxies=proxies, session=session)
    except Exception as exc:  # noqa: BLE001 - 竞彩31抓取失败不影响市均侧的结论
        print(f"   ⚠️ [竞彩31比分] 单独抓取异常: {type(exc).__name__}: {exc}")
        return {'jc_score_fetch_reason': f'{type(exc).__name__}: {exc}'[:200]}
    report_raw = res.get('report')
    report: dict[str, Any] = report_raw if isinstance(report_raw, dict) else {}
    odds_raw = res.get('odds')
    odds: dict[str, Any] = odds_raw if isinstance(odds_raw, dict) else {}
    out: dict[str, Any] = {
        'jc_score_fetch_reason': (
            f"available n={len(odds)} stage={res.get('stage') or '-'} "
            f"orderid={res.get('orderid') or '-'} "
            f"status={report.get('status')} bytes={report.get('bytes')} "
            f"blocked={bool(report.get('blocked'))} cached={bool(report.get('cached'))}"
        ),
    }
    if odds:
        out['jc_score_odds'] = dict(odds)
        out['jc_score_source'] = '手机竞足→更多玩法→胜平负比分'
        out['jc_score_orderid'] = res.get('orderid') or ''
        out['correct_score_jc_official'] = dict(odds)
    if not res.get('available'):
        out['jc_score_block_reason'] = (
            f"oddsData 未取到本场31项 stage={res.get('stage') or '-'} "
            f"n={len(odds)} orderid={res.get('orderid') or '-'}"
        )
    return out


def scrape_okooo_mobile_cs_zuizhi(match_id: Any, proxies: Any = None, session: Any = None, **kwargs: Any) -> dict[str, Any]:
    """抓澳客波胆（比分）市均。

    抓取路线（按成本从低到高，全部真实发生，逐条记进 `attempted`）：

      1. **直连候选**（`cs_source_urls`）：桌面 `/soccer/match/<id>/cs/` 与
         手机主机的同路径写法。每条都走 `_fetch_detail`（Referer 候选链 +
         cookie 预热 + 缓存证据）。
      2. **代读兜底**（`_relay_fetch_cs`）：直连候选全部被 path 级拦时，经取文
         服务从**它的出口**取同一个 URL。2026-12-11 实测这是唯一能拿到
         `table#datatable` 的路径（本机出口对澳客其它页面都是 200，被拦的只是
         `/cs/` 这一条 path）。`OKOOO_CS_RELAY=` 可关闭。

    不可用时 reason 必须带 URL + 状态码/异常类 + 卡在哪个解析阶段，并如实写明
    「直连与代读都试过」——绝不把抓不到包装成「已按耐心重试与换来源处置」。
    """
    html = kwargs.get('html') or kwargs.get('text')
    cache = _cache_path('cs', match_id)
    force_refresh = bool(kwargs.get('force_refresh'))
    if force_refresh and not html and cache.exists():
        # 补抓路径必须能推翻旧包，否则第二次尝试只是再读同一个陈旧文件。
        print(f"   ♻️ [澳客手机CS] force_refresh 丢弃缓存 {cache.name}，重新抓取")
        try:
            cache.unlink()
        except OSError:
            pass
    if not html and not force_refresh and cache.exists():
        cached = _read_json_cache(cache, require_31=True, label='澳客手机CS')
        if cached is not None:
            return cached
    urls: list[str] = []
    if kwargs.get('url'):
        urls = [str(kwargs.get('url'))]
    else:
        urls = cs_source_urls(match_id)
    fetch: dict[str, Any] = {}
    tried: list[str] = []
    # 代读是否被显式关掉/未取得结果：不可用原因里必须能分开写。
    relay_attempt: dict[str, Any] = {}
    relay_urls: list[str] = []
    # 「出口 IP 被拦」不能由单条路径的 403/405 推断：同一次运行里
    # `m.okooo.com/jczq/` 是 200（325583 字节）。所以被判 origin_blocked 之前
    # 必须先打一条同出口探针（`_canary_probe`），只有探针也失败才算这一轮
    # 出口不可用；探针成功就说明是路径级拦截，应当继续换来源与重试。
    patience = int(kwargs.get('patience_retries', os.environ.get('OKOOO_CS_PATIENCE') or 2) or 0)
    gap = float(kwargs.get('patience_gap', os.environ.get('OKOOO_CS_PATIENCE_GAP') or 35) or 35)
    # 探针结论先留空：只有真的有路径被判 origin_blocked 时才需要它。
    canary: dict[str, Any] = {}
    origin_blocked = False
    for url in urls:
        fetch = _fetch_detail(url, proxies=proxies, session=session, retries=1)
        if fetch.get('origin_blocked') and not canary:
            canary = _canary_probe(proxies=proxies, session=session, match_id=match_id)
            # 探针 200 = 同一出口可达，这次失败是路径/Referer 级，不是 IP 级：
            # 不置 origin_blocked，照常走耐心重试与换来源。
            origin_blocked = not canary.get('ok')
        for _attempt in range(patience if url == urls[0] else 0):
            if fetch.get('ok'):
                break
            if fetch.get('origin_blocked'):
                # 只在这条路径被判拦时复核探针；探针可达就不是 IP 拦截，继续等重试。
                if origin_blocked:
                    break
            if not fetch.get('blocked'):
                # 不是被 WAF 拦（例如 404）就没必要等，直接换下一条来源。
                break
            time.sleep(gap)
            fetch = _fetch_detail(url, proxies=proxies, session=session, retries=1)
            if fetch.get('origin_blocked') and not canary:
                canary = _canary_probe(proxies=proxies, session=session, match_id=match_id)
                origin_blocked = not canary.get('ok')
        tried.append(
            f'{url} → '
            + (f'HTTP {fetch.get("status")}' if fetch.get('status') else str(fetch.get('error') or 'no-response'))
            + (f', title={fetch.get("title")}' if fetch.get('title') else '')
            + (', blocked' if fetch.get('blocked') else '')
            + (f', x-cache-status={fetch.get("x_cache_status")}' if fetch.get('x_cache_status') else '')
            + (f', age={fetch.get("age")}' if fetch.get('age') else '')
            + (f', route={_route_label(proxies)}' if fetch.get('status') else '')
            + ', stage=fetch_failed'
        )
        if fetch.get('ok'):
            html = fetch.get('html')
            break
    if not html and urls and kwargs.get('relay', True) and canary.get('ok'):
        # ===== 第二条真实抓取路径：代读 =====
        # **只在「同出口可达、被拦的只是这条 path」时**才走这一条：
        # 探针已经证明本机连得上澳客其它页面，说明问题出在这条路径的访问控制上，
        # 换一个取文出口才有意义。探针也失败（整条出口都不通 / 离线环境）时
        # 代读同样不会通，跳过——否则每场都会多一次必然超时的第三方往返。
        # 逐条尝试（每个候选 URL 各代读一次，直到有一条回出可解析的
        # `table#datatable`），失败也逐条记进 `tried`。
        relay_urls = list(urls)[:2]
        for url in relay_urls:
            relay_attempt = _relay_fetch_cs(url, proxies=proxies, session=session)
            tried.append(
                f'代读 {relay_attempt.get("relay_url") or "-"} ← {url} → '
                + (f'HTTP {relay_attempt.get("status")}'
                   if relay_attempt.get('status') else str(relay_attempt.get('error') or 'no-response'))
                + (f', bytes={relay_attempt.get("bytes")}' if relay_attempt.get('bytes') else '')
                + (', stage=fetch_failed' if not relay_attempt.get('ok') else ', stage=ok')
            )
            if relay_attempt.get('ok'):
                fetch = relay_attempt
                html = relay_attempt.get('html')
                break
    if not html:
        # 波胆页取不到时，以前整包直接报不可用返回，连竞彩31都没抓——于是
        # 「重新抓全」永远补不上那 9 个市均覆盖不到的选项，31 表也就永远缺 9 项。
        # 市均确实没有，如实报 unavailable；但竞彩31是另一个真实来源，必须照抓。
        _relay_err = str(relay_attempt.get('error') or '')
        if relay_attempt and _relay_err == 'relay_disabled':
            _relay_note = '代读未尝试（OKOOO_CS_RELAY 已关闭）'
        elif relay_attempt:
            _relay_status = int(relay_attempt.get('status') or 0)
            _relay_bytes = int(relay_attempt.get('bytes') or 0)
            if _relay_err == 'relay_returned_unparseable_page':
                # 代读服务自己也被源站拦：把 WAF 页原样回给我们（HTTP 200 + 小体积）。
                # 措辞不能说「成功」——那不是成功，只是拿到了别人的错误页。
                _relay_note = (
                    f'代读已尝试（{_relay_status} 但拿到的是拦截页，{_relay_bytes} 字节，'
                    '无 table#datatable；代读服务同样被源站拦）'
                )
            elif _relay_status:
                _relay_note = f'代读已尝试（HTTP {_relay_status}，{_relay_bytes} 字节）'
            else:
                _relay_note = f'代读已尝试（{_relay_err or "未取得响应"}）'
        else:
            _relay_note = '代读未尝试'
        if origin_blocked:
            # 走到这里的前提是**探针也失败**：同出口连一条已知可达的澳客页面都拿不到。
            # 这才是「这一轮出口不可用」；只有这种情形才允许提「换出口」。
            # 文案里的每一条都必须是这一轮真的观察到的事实（探针 URL + 它的状态码），
            # 不能写「客户端指纹/UA/Referer/cookie 均无效」这种本轮没试过的结论。
            probe_line = _canary_line(canary)
            route = _route_label(proxies)
            return _unavailable(
                f'cs_origin_ip_blocked: 目标路径 403/405 且同出口探针同样失败（{probe_line}），'
                f'本轮出口 route={route} 对澳客不可用，疑似出口 IP 被源站拦截'
                f'（阿里云 WAF 拦截页、CDN 未命中）；{_relay_note}。'
                '处置：换出口/等缓存命中后重抓。',
                match_id=str(match_id or ''),
                error='; '.join(tried)[:600] + f' | {probe_line}',
                fetch_urls=list(urls),
                parse_stage='origin_blocked',
                origin_blocked=True,
                route=route,
                canary=dict(canary),
                canary_url=str(canary.get('url') or ''),
                canary_status=int(canary.get('status') or 0),
                cache_hit=bool(fetch.get('cache_hit')),
                age=str(fetch.get('age') or ''),
                x_cache_status=str(fetch.get('x_cache_status') or ''),
                traceid=str(fetch.get('traceid') or ''),
                relay_attempted=bool(relay_attempt),
                relay_url=str(relay_attempt.get('relay_url') or ''),
                attempted=[{'url': t.split(' → ')[0], 'result': t.split(' → ')[-1]} for t in tried],
                **_jc31_side_channel(match_id, proxies=proxies, session=session),
            )
        # 探针可达（或压根没被判 origin_blocked）：这是路径级失败，不是这台机器被拦。
        # 原因必须写清「同出口可达」与「代读也试过」，否则用户又会被推去换住宅 IP，
        # 或者误以为程序只试了一条路。
        route = _route_label(proxies)
        detail = ''
        if canary.get('ok'):
            detail = (
                f'该路径被拦（path/referer 级）：{"、".join(urls)} 返回 403/405；'
                f'但同出口其它澳客页面可达（{_canary_line(canary)}），'
                f'说明不是出口 IP 被拦，不需要换住宅 IP；route={route}。'
                f'直连 {len(urls)} 条候选 + {_relay_note}，仍未取到可解析的波胆页。'
            )
        elif fetch.get('blocked'):
            detail = (
                f'目标路径被 WAF 页拦截，但未能确认出口是否可用（未取得探针结果）；route={route}。'
                f'直连 {len(urls)} 条候选 + {_relay_note}。'
            )
        return _unavailable(
            'external_okooo_mobile_cs_fetch_failed',
            match_id=str(match_id or ''),
            error=('; '.join(tried)[:900] + (f' | {detail}' if detail else ''))[:1500],
            reason_detail=detail,
            fetch_urls=list(urls),
            parse_stage='fetch_failed',
            origin_blocked=False,
            route=route,
            canary=dict(canary),
            canary_url=str(canary.get('url') or ''),
            canary_status=int(canary.get('status') or 0),
            relay_attempted=bool(relay_attempt),
            relay_url=str(relay_attempt.get('relay_url') or ''),
            attempted=[{'url': t.split(' → ')[0], 'result': t.split(' → ')[-1]} for t in tried],
            **_jc31_side_channel(match_id, proxies=proxies, session=session),
        )
    parsed = _parse_cs_datatable(html)
    stage = str(parsed.get('stage') or 'ok')
    if not parsed.get('books_avg'):
        return _unavailable(
            'okooo_mobile_cs_parse_empty',
            match_id=str(match_id or ''),
            error=(
                f'url={fetch.get("url") or (urls[0] if urls else "")} '
                f'status={fetch.get("status")} bytes={fetch.get("bytes")} '
                f'stage={stage} headers={parsed.get("header_count")} rows={parsed.get("row_count")} '
                f'title={fetch.get("title") or "-"}'
            ),
            fetch_urls=list(urls),
            parse_stage=stage,
            **_jc31_side_channel(match_id, proxies=proxies, session=session),
        )
    # 桌面 /cs/ 波胆页是 27 家公司的合法市均，不是被禁的「桌面分析页/pool31」。
    # 通道标签用 okooo_cs（法律闸门已有 okooo_cs_books_avg 分支），
    # 不再自标 desktop_cs——那个名字会被 'desktop' 规则整体判非法。
    # 31 池唯一合并入口：市均先占，竞彩官方31补缺，逐键记出处。
    # 之前这里只交出 25 个市均键（冒号形式、还带 4-3/3-4/4-4），
    # 下游同时报「市均 25 项」和「31全表缺 9 项」——两个都对，却是两张表。
    _jc = kwargs.get('jc_score_odds')
    _jc_report: dict[str, Any] = {}
    if not isinstance(_jc, dict) or len(_jc) < 31:
        # 拿不到 31 就直接去竞彩官方抓：补抓/重抓都靠这一步，
        # 否则「重新抓全」永远补不上那 9 个市均没有的选项。
        _jc_res = fetch_jczq31(match_id, proxies=proxies, session=session)
        _jc_report = _jc_res.get('report') or {}
        if _jc_res.get('available'):
            _jc = _jc_res['odds']
    merged31 = merge_cs31(parsed['page_avg'], parsed['books_avg'], _jc)
    # 竞彩31 的**独立落点**必须与合并结果一起写。
    # `merge_cs31` 把竞彩项并进 `page_avg`（出处 jc_official），但成功路径以前
    # 不写 `correct_score_jc_official` / `jc_score_odds`，于是下游日志读到的是
    # 「jc=0」「竞比 0 项」——数据其实用上了，读数却是空。实机日志里
    # `[澳客比分] … jc=0` 与 `[市场来源] … 竞比 0 项` 就是这么来的。
    _merged_scores = merged31.get('scores') if isinstance(merged31.get('scores'), dict) else {}
    _jc_used = {
        option: _merged_scores[option]
        for option, source in (merged31.get('provenance') or {}).items()
        if source == 'jc_official' and option in _merged_scores
    }
    # 独立落点要写**竞彩官方给的整份 31 项**（合并表只标出「市均没覆盖」的那几项，
    # 但竞彩侧的读者——合并表、31 表竞彩列——要的是完整一套）。拿不到整份 31 时
    # 才退回合并里实际用到的那几项。
    _jc_standalone = (
        dict(_jc) if isinstance(_jc, dict) and len(_jc) >= 31 else dict(_jc_used)
    )
    heat = build_score_market_heat_ranking(
        merged31['scores'],
        page_avg_odds=merged31['scores'],
        heat_source='okooo_cs_books_avg',
        channel='okooo_cs',
    )
    heat.update({
        'available': True,
        'correct_score_available': True,
        'match_id': str(match_id or ''),
        'raw_count': len(merged31['scores']),
        'correct_score_page_avg': merged31['scores'],
        'correct_score_books_avg': parsed['books_avg'],
        'correct_score_books_n': parsed['books_n'],
        'correct_score_site_avg': merged31['scores'],
        'correct_score_channel': 'okooo_cs',
        'cs31_provenance': merged31['provenance'],
        'cs31_counts': merged31['counts'],
        'cs31_extras': merged31['extras'],
        'cs31_complete': merged31['complete'],
        # 竞彩31 的独立落点（见上方 `_jc_used` 注释）：这两个键是
        # `[澳客比分] jc=N` / `[市场来源] 竞比 N 项` 与 31 表竞彩侧的读点。
        # 没有竞彩项时**不写空 dict**，让下游按「无」处理而不是「0 项」。
        **({'correct_score_jc_official': dict(_jc_standalone)} if _jc_standalone else {}),
        **({'jc_score_odds': dict(_jc_standalone)} if _jc_standalone else {}),
        'cs_fetch_url': str(fetch.get('url') or (urls[0] if urls else '')),
        'cs_fetch_status': int(fetch.get('status') or 0),
        'cs_fetch_bytes': int(fetch.get('bytes') or 0),
        # 这一份字节是谁取到的：`direct`（本机直连/代理）或 `relay`（代读）。
        # 报告与日志必须能回答「市均是从哪条路拿到的」——两条路的可信度不同
        # （代读多一跳第三方），读者有权知道。
        'cs_fetch_channel': 'relay' if str(fetch.get('channel') or '') == 'relay' else 'direct',
        'cs_fetch_relay_url': str(fetch.get('relay_url') or ''),
        # 这一次到底试了哪些路径（直连候选逐条 + 代读逐条）。成功时也要留：
        # 「市均拿到了」不等于「第一条路就通了」——实盘 001 是 3 条直连全 405、
        # 代读才拿到，这份清单是唯一能让读者复核的证据。
        'cs_fetch_attempted': [str(t) for t in tried],
        'cs_parse_stage': stage,
        'pool31_forbidden': True,
    })
    try:
        cache.write_text(
            json.dumps(_cache_stamp(heat), ensure_ascii=False, indent=2), encoding='utf-8',
        )
    except OSError as exc:
        print(f"   ⚠️ [澳客手机CS] 缓存写入跳过 {cache.name}: {type(exc).__name__}: {exc}")
    return heat


_AH_NUMERALS = {
    '一': 1, '二': 2, '两': 2, '兩': 2, '三': 3, '四': 4, '五': 5,
    '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
}


def _ah_term_value(term: str) -> float | None:
    """把单个盘口词（不含 X/Y 与 受/让 前缀）换成球数。

    构造规则（不是查表）：数字 + 球 + 半。`半` 结尾加 0.5，
    `球半` 是「一球半」的省略，`半球`/`半` 是 0.5，`平`/`平手` 是 0。
    例：半球=0.5 一球=1 球半=1.5 两球半=2.5 三球=3 三半=3.5 三球半=3.5。

    这条规则是从原查表里既有的项反推出来的，每一项都自洽：
    球半=1.5、两球半=2.5、球半/两球=1.75、两球/两球半=2.25、两球半/三球=2.75。
    历史实现用 `key in body` 做模糊包含匹配，于是「三球半」先命中「球半」得到 1.5，
    一个更长的盘口被更短的词静默截断——这类错误比缺映射更危险，因为它给出一个
    看起来合法却错了一球半的数。
    """
    text = str(term or '').strip()
    if not text:
        return None
    if text in {'平', '平手'}:
        return 0.0
    if not any(ch in text for ch in ('球', '半')) and not re.search(r'[一两兩二三四五六七八九十\d]', text):
        return None
    # `半` 出现在哪里都表示 .5（半球 / 半 / 球半 / 三半 / 三球半），
    # 去掉「球」「半」后剩下的才是整数部分。顺序无关，因为中文两种写法
    # 「半球」与「球半」语义不同（0.5 vs 1.5）：前者没有整数部分，后者整数是 1。
    has_half = '半' in text
    core = text.replace('半', '').replace('球', '')
    if not core:
        if text.startswith('球'):
            # 「球半」= 一球半 = 1.5；光一个「球」按一球。
            return 1.5 if has_half else 1.0
        return 0.5 if has_half else 0.0
    if core in _AH_NUMERALS:
        base = _AH_NUMERALS[core]
    else:
        digits = re.fullmatch(r'(\d{1,2})', core)
        if not digits:
            return None
        base = int(digits.group(1))
    return float(base) + (0.5 if has_half else 0.0)


def ah_text_to_line(text: Any) -> float | None:
    """把亚盘中文盘口（含「受」前缀）换成以主队为基准的有符号盘口（主让为负）。

    「受半/一」= 主队受让 0.75 → +0.75；「半/一」= 主队让 0.75 → -0.75。
    口径与 `AsianHandicapEngine.settle_bet`（虚拟净胜 = ΔG + line）、500 亚盘 `ref`
    （「受半球」= 0.500）、竞彩 `Boundary.SportteryWDL`（+1 = 主队受让）一致。
    `X/Y` 是两档之间的中间值：(X + Y) / 2，例如 受三/三半 = +3.25。
    认不出的写法返回 None，绝不用猜测值凑数。
    """
    raw = str(text or '').strip().replace(' ', '')
    if not raw:
        return None
    receiving = raw.startswith('受')
    body = raw[1:] if receiving else raw
    # 「让球」前缀与不写前缀同义（主队让球为负）。
    body = re.sub(r'^让(球)?', '', body)
    body = body.replace('讓', '让')
    if not body:
        return None
    if '/' in body:
        parts = [p for p in body.split('/') if p]
        if len(parts) != 2:
            return None
        left, right = _ah_term_value(parts[0]), _ah_term_value(parts[1])
        if left is None or right is None:
            return None
        line = (left + right) / 2.0
    else:
        line = _ah_term_value(body)
        if line is None:
            return None
    if line == 0.0:
        return 0.0
    return line if receiving else -line


def _first_avg_index_row(html: Any) -> dict[str, Any]:
    """桌面亚指页的「平均指数」行：初盘/最新各三段（主水 盘口 客水）。"""
    out: dict[str, Any] = {'start_line_text': '', 'start_line': None,
                           'latest_line_text': '', 'latest_line': None,
                           'start_home': None, 'start_away': None,
                           'latest_home': None, 'latest_away': None}
    row = re.search(r'<tr[^>]*>\s*<td[^>]*>\s*<span>\s*平均指数\s*</span>\s*</td>([\s\S]{0,1500}?)</tr>', str(html or ''), re.IGNORECASE)
    if not row:
        return out
    cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', row.group(1), re.IGNORECASE)
    if len(cells) < 2:
        return out
    start_cell, latest_cell = cells[0], cells[1]

    def _read(cell: str) -> tuple[float | None, str, float | None]:
        home = re.search(r'type="(?:xinzhu|zhu)"[^>]*>\s*([\d.]+)', cell)
        away = re.search(r'type="(?:xinke|ke)"[^>]*>\s*([\d.]+)', cell)
        line_text = re.search(r'<em[^>]*>\s*([^<]+?)\s*</em>', cell)
        def _f(m):
            try:
                return float(m.group(1)) if m else None
            except (TypeError, ValueError, OverflowError):
                return None
        return _f(home), (line_text.group(1).strip() if line_text else ''), _f(away)

    out['start_home'], out['start_line_text'], out['start_away'] = _read(start_cell)
    out['latest_home'], out['latest_line_text'], out['latest_away'] = _read(latest_cell)
    out['start_line'] = ah_text_to_line(out['start_line_text'])
    out['latest_line'] = ah_text_to_line(out['latest_line_text'])
    return out


def _first_1x2_row(html: Any) -> dict[str, Any]:
    """桌面欧指页：竞**方那一行的最新三赔（主/平/客）。"""
    out: dict[str, Any] = {'odds_1x2': {}, 'company': '', 'stage': 'ok'}
    book = re.search(
        r'<tr[^>]*>\s*<td class="width16">\s*<a>\s*竞[^<]*</a>\s*</td>([\s\S]{0,1200}?)</tr>',
        str(html or ''), re.IGNORECASE,
    )
    if not book:
        out['stage'] = 'company_row_missing'
        return out
    latest = re.findall(r'type="xin(sheng|ping|fu)"[^>]*>\s*([\d.]+)', book.group(1))
    mapping = {'sheng': 'home', 'ping': 'draw', 'fu': 'away'}
    odds = {mapping[key]: float(value) for key, value in latest if key in mapping}
    if len(odds) < 3:
        out['stage'] = 'latest_odds_incomplete'
        return out
    out['company'] = '竞彩官方'
    out['odds_1x2'] = {
        'home': odds['home'], 'draw': odds['draw'], 'away': odds['away'],
        'Home': odds['home'], 'Draw': odds['draw'], 'Away': odds['away'],
    }
    return out


def _first_ou_line(html: Any) -> dict[str, Any]:
    """桌面大小球页：均值行的盘口与大小水位。

    注意：真实页面的 `#avgObj` 平均值行是按权限遮的（全 `-`），
    所以这里几乎永远回 `avg_row_has_no_line`。大小球以手机页 `_mobile_ou_line` 为准。
    """
    out: dict[str, Any] = {'ou_line': None, 'line_text': '', 'stage': 'ok'}
    text = str(html or '')
    if '数据加载中' in text and text.count('数据加载中') >= 1 and '均值' not in text:
        out['stage'] = 'page_shell_only_data_loaded_by_js'
        return out
    row = re.search(r'<tr[^>]*id="avgObj"[^>]*>([\s\S]{0,2500}?)</tr>', text, re.IGNORECASE)
    if not row:
        out['stage'] = 'avg_row_missing'
        return out
    cells = [
        re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', cell)).strip()
        for cell in re.findall(r'<td[^>]*>([\s\S]*?)</td>', row.group(1), re.IGNORECASE)
    ]
    for cell in cells:
        found = re.search(r'(\d+(?:\.\d+)?)\s*(?:/|、)\s*(\d+(?:\.\d+)?)', cell)
        if found:
            out['ou_line'] = round((float(found.group(1)) + float(found.group(2))) / 2, 3)
            out['line_text'] = found.group(0)
            return out
        found = re.search(r'\b([1-5]\.\d{1,2})\b', cell)
        if found:
            out['ou_line'] = float(found.group(1))
            out['line_text'] = found.group(1)
            return out
    out['stage'] = 'avg_row_has_no_line'
    return out


# ---------------------------------------------------------------------------
# 手机页解析（m.okooo.com/match/*.php）
#
# 用户实盘日志里的三块水位只有手机页真的给了数：
#   亚指   handicap.php?MatchID=<id>      25 家公司，span[type=zhu|xinzhu] + em[type=chu|xin]
#   大小球 ah.php?type=daxiao&matchId=<id> 21 家，span.sort-{chu,xin}-{daqiu,xiaoqiu} + span.filter-*
#   胜平负 odds.php?MatchID=<id>          竞**方 行 span[type=xinsheng|xinping|xinfu]
# 桌面页 /ah/ 间歇 405、/overunder/ 均价行被权限遮、/odds/ 公司行由 JS 渲染，
# 三者都取不到数，因此这些函数是主路径，桌面只留波胆。
# ---------------------------------------------------------------------------

def _mobile_ah_line(html: Any) -> dict[str, Any]:
    """手机亚指页：取「平均指数」行的最新盘口；没有就退回众数。"""
    out: dict[str, Any] = {
        'asian_handicap': None, 'line_text': '', 'stage': 'ok',
        'start_line': None, 'start_text': '', 'home_water': None, 'away_water': None,
        'company_rows': 0, 'line_source': '',
    }
    text = str(html or '')
    rows = re.findall(r'<tr[^>]*>([\s\S]*?)</tr>', text, re.IGNORECASE)
    if not rows:
        out['stage'] = 'no_rows'
        return out
    per_row: list[dict[str, Any]] = []
    for row in rows:
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', row, re.IGNORECASE)
        if len(cells) < 3:
            continue
        name = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cells[0])).strip()
        start = _tag_text(cells[1], None, ['zhu', 'chu', 'ke'])
        latest = _tag_text(cells[2], None, ['xinzhu', 'xin', 'xinke'])
        if not latest:
            continue
        per_row.append({'name': name, 'start': start, 'latest': latest})
    if not per_row:
        out['stage'] = 'no_odds_rows'
        return out
    out['company_rows'] = len(per_row)
    pick = next((r for r in per_row if '平均' in r['name']), per_row[0])
    # 公司众数是另一路独立意见，无论最终用哪一路都要记下来，供日志指出分歧。
    # 本场真实分歧（okooo_mobile_ah.html）：平均指数 受一球(+1.0)，26 家里 14 家 受半/一(+0.75)。
    # 裁决：**平均行优先**。它是站方自己对全部公司的汇总，与桌面波胆页
    # `correct_score_page_avg` 的「平均值」是同一层级的概念；众数只是「最多公司怎么说」，
    # 会把 14/26 当成全体。分歧本身不隐藏——写进 `line_disagreement`，
    # 日志能直接看到两路各给了什么，下游也不会误以为全市场一致。
    counted: dict[str, int] = {}
    for row in per_row:
        label = str(row['latest'].get('xin') or '')
        if label:
            counted[label] = counted.get(label, 0) + 1
    mode_label = max(counted.items(), key=lambda kv: kv[1])[0] if counted else ''
    out['mode_line_text'] = mode_label
    out['mode_line'] = ah_text_to_line(mode_label) if mode_label else None
    out['mode_hits'] = f'{counted.get(mode_label, 0)}/{len(per_row)}' if mode_label else ''
    if '平均' in pick['name']:
        out['line_source'] = 'avg_row'
    else:
        # 没有平均行：用最新盘口的众数，并标明来源，绝不写死一条盘口。
        if counted:
            pick = next(r for r in per_row if str(r['latest'].get('xin')) == mode_label)
            out['line_source'] = f'mode({out["mode_hits"]})'
        else:
            out['stage'] = 'no_line_text'
            return out
    out['line_text'] = str(pick['latest'].get('xin') or '').strip()
    out['start_text'] = str(pick['start'].get('chu') or '').strip()
    out['asian_handicap'] = ah_text_to_line(out['line_text'])
    out['start_line'] = ah_text_to_line(out['start_text'])
    out['home_water'] = _num_of(pick['latest'].get('xinzhu'))
    out['away_water'] = _num_of(pick['latest'].get('xinke'))
    if (
        out['line_source'] == 'avg_row'
        and out['mode_line'] is not None
        and out['asian_handicap'] is not None
        and abs(float(out['mode_line']) - float(out['asian_handicap'])) > 1e-9
    ):
        out['line_disagreement'] = (
            f"avg_row={out['asian_handicap']:g}({out['line_text']}) "
            f"vs mode={out['mode_line']:g}({out['mode_line_text']},{out['mode_hits']})"
            f"｜采用 avg_row"
        )
    if out['asian_handicap'] is None:
        out['stage'] = f'unmapped_line_text:{out["line_text"][:12]}'
    return out


def _mobile_ou_line(html: Any) -> dict[str, Any]:
    """手机大小球页：盘口线取最新 `filter-xin` 的众数，水位取同一条线的公司。"""
    out: dict[str, Any] = {
        'ou_line': None, 'line_text': '', 'stage': 'ok',
        'start_line': None, 'over_water': None, 'under_water': None,
        'start_over_water': None, 'start_under_water': None,
        'company_rows': 0, 'line_source': '',
    }
    text = str(html or '')
    rows = re.findall(r'<tr[^>]*class="[^"]*jsContentItem[^"]*"[^>]*>([\s\S]*?)</tr>', text, re.IGNORECASE)
    if not rows:
        rows = re.findall(r'<tbody class="[^"]*jsContent[^"]*"[^>]*>([\s\S]*?)</tbody>', text, re.IGNORECASE)
    if not rows:
        out['stage'] = 'no_rows'
        return out
    lines: list[float] = []
    first: dict[str, Any] = {}
    for row in rows:
        latest = _tag_text(row, None, ['sort-xin-daqiu', 'filter-xin', 'sort-xin-xiaoqiu'])
        if not latest:
            continue
        line_value = _num_of(latest.get('filter-xin'))
        if line_value is None:
            continue
        out['company_rows'] += 1
        lines.append(line_value)
        if not first:
            start = _tag_text(row, None, ['sort-chu-daqiu', 'filter-chu', 'sort-chu-xiaoqiu'])
            first = {
                'line': line_value,
                'over': _num_of(latest.get('sort-xin-daqiu')),
                'under': _num_of(latest.get('sort-xin-xiaoqiu')),
                'start_line': _num_of(start.get('filter-chu')),
            }
    if not lines:
        out['stage'] = 'no_line'
        return out
    counted: dict[float, int] = {}
    for value in lines:
        counted[value] = counted.get(value, 0) + 1
    mode_line, mode_hits = max(counted.items(), key=lambda kv: kv[1])
    # 取与盘口众数一致的第一个公司作为水位样本，保证水位与盘口同源。
    for row in rows:
        latest = _tag_text(row, None, ['sort-xin-daqiu', 'filter-xin', 'sort-xin-xiaoqiu'])
        if _num_of(latest.get('filter-xin')) == mode_line:
            out['over_water'] = _num_of(latest.get('sort-xin-daqiu'))
            out['under_water'] = _num_of(latest.get('sort-xin-xiaoqiu'))
            start = _tag_text(row, None, ['sort-chu-daqiu', 'filter-chu', 'sort-chu-xiaoqiu'])
            out['start_line'] = _num_of(start.get('filter-chu'))
            out['start_over_water'] = _num_of(start.get('sort-chu-daqiu'))
            out['start_under_water'] = _num_of(start.get('sort-chu-xiaoqiu'))
            break
    out['ou_line'] = mode_line
    out['line_text'] = f'{mode_line:g}'
    out['line_source'] = f'mode({mode_hits}/{len(lines)})'
    return out


def _mobile_1x2(html: Any) -> dict[str, Any]:
    """手机欧指页：竞**方 行的最新胜/平/负（手机页有服务端渲染的公司行）。"""
    out: dict[str, Any] = {'odds_1x2': {}, 'company': '', 'stage': 'ok', 'company_rows': 0}
    text = str(html or '')
    rows = re.findall(r'<tr[^>]*>([\s\S]*?)</tr>', text, re.IGNORECASE)
    out['company_rows'] = sum(1 for row in rows if 'xin' in row)
    for row in rows:
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', row, re.IGNORECASE)
        if len(cells) < 3:
            continue
        name = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cells[0])).strip()
        if name == '竞**方':
            latest = _tag_text(cells[2], None, ['xinsheng', 'xinping', 'xinfu'])
            home = _num_of(latest.get('xinsheng'))
            draw = _num_of(latest.get('xinping'))
            away = _num_of(latest.get('xinfu'))
            if None in (home, draw, away):
                # 有些场次竞彩官方水位缺失，退回该行的初盘，并说明来源。
                start = _tag_text(cells[1], None, ['sheng', 'ping', 'fu'])
                home = home if home is not None else _num_of(start.get('sheng'))
                draw = draw if draw is not None else _num_of(start.get('ping'))
                away = away if away is not None else _num_of(start.get('fu'))
                out['stage'] = 'latest_missing_used_start' if None not in (home, draw, away) else 'odds_incomplete'
            if None in (home, draw, away):
                return out
            out['company'] = '竞彩官方'
            out['odds_1x2'] = {
                'home': home, 'draw': draw, 'away': away,
                'Home': home, 'Draw': draw, 'Away': away,
            }
            return out
    out['stage'] = 'company_row_missing'
    return out


def _mobile_exchange_pnl(html: Any) -> dict[str, Any]:
    """手机交易盈亏页：竞足保存盈亏 / 竞足人气盈亏 / 必发交易盈亏 三段。"""
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'betfair_available': False,
        'jc_saved': {}, 'jc_popularity': {}, 'betfair_trade': {},
        'betfair_note': '', 'saved_total': None,
    }
    text = str(html or '')
    sections = re.split(r'<section class="exchange-box"', text)
    if len(sections) <= 1:
        out['stage'] = 'no_exchange_sections'
        return out

    def _table_rows(chunk: str) -> dict[str, dict[str, float | None]]:
        rows: dict[str, dict[str, float | None]] = {}
        for row in re.findall(r'<tr[^>]*>([\s\S]*?)</tr>', chunk, re.IGNORECASE):
            cells = [
                re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cell)).strip()
                for cell in re.findall(r'<td[^>]*>([\s\S]*?)</td>', row, re.IGNORECASE)
            ]
            if not cells or cells[0] not in ('胜', '平', '负'):
                continue
            numbers = [_num_of(value) for value in cells[1:]]
            rows[cells[0]] = {
                'odds': numbers[0] if len(numbers) > 0 else None,
                'volume': numbers[1] if len(numbers) > 1 else None,
                'pnl': numbers[2] if len(numbers) > 2 else None,
            }
        return rows

    for chunk in sections[1:]:
        title = re.search(r'<div class="exchange-title">\s*([^<]+)', chunk)
        name = re.sub(r'\s+', ' ', title.group(1)).strip() if title else ''
        rows = _table_rows(chunk)
        total = re.search(r'<div class="num">([\d,]+)</div>', chunk)
        if name.startswith('竞足保存盈亏'):
            out['jc_saved'] = rows
            out['saved_total'] = _num_of(total.group(1)) if total else None
        elif name.startswith('竞足人气盈亏'):
            out['jc_popularity'] = rows
        elif name.startswith('必发交易盈亏'):
            out['betfair_trade'] = rows
            has_value = any(
                (item.get('volume') or 0) or (item.get('pnl') or 0)
                for item in rows.values()
            ) if rows else False
            out['betfair_available'] = bool(has_value)
            if not has_value:
                # 页面自己写着「暂无数据」：如实说必发这段没有数，而不是伪造。
                out['betfair_note'] = '必发交易盈亏: 页面显示暂无数据（该公司/交易所未对该场挂盘）'
    out['available'] = bool(out['jc_saved'] or out['jc_popularity'])
    if not out['available'] and not out['betfair_note']:
        out['stage'] = 'no_pnl_rows'
    return out


_JCZQ_PAGE_CACHE: dict[str, dict[str, Any]] = {}


def _jczq_cache_ttl() -> float:
    try:
        return float(os.environ.get('OKOOO_JCZQ_CACHE_TTL') or 90)
    except (TypeError, ValueError, OverflowError):
        return 90.0


def _remember_jczq_page(url: str, page: dict[str, Any]) -> None:
    _JCZQ_PAGE_CACHE[url] = {
        'page': dict(page),
        'at': time.time(),
        'fetched_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def _jczq_page_cached(url: str, proxies: Any = None, session: Any = None) -> tuple[dict[str, Any], bool, str]:
    """取竞足赛程页的原始 HTML，带短 TTL 进程内缓存。

    一轮 20 场共用同一份 183KB 文档；不缓存就要下载 20 次、等 20 次 WAF。
    只缓存**原始页面**，每场仍现场解析（parse_jczq_score_odds 按 matchid 取行）。
    返回 (page, cached, fetched_at)：命中缓存时 cached=True 且带原始抓取时间，
    调用方把它写进 source_report，日志仍然说清数据是哪来的。
    """
    ttl = _jczq_cache_ttl()
    entry = _JCZQ_PAGE_CACHE.get(url)
    if entry and (time.time() - float(entry.get('at') or 0)) <= ttl:
        page = dict(entry.get('page') or {})
        if page.get('ok'):
            return page, True, str(entry.get('fetched_at') or '')
    page = _fetch_detail(url, proxies=proxies, session=session, retries=1)
    # 与波胆/阵容页同受间歇 WAF 影响：被拦时有界重试，别让 31 项比分静默变空。
    for _jc_try in range(int(os.environ.get('OKOOO_JCZQ_PATIENCE') or 2)):
        if page.get('ok') or not page.get('blocked'):
            break
        time.sleep(float(os.environ.get('OKOOO_JCZQ_PATIENCE_GAP') or 30))
        page = _fetch_detail(url, proxies=proxies, session=session, retries=1)
    if page.get('ok'):
        _remember_jczq_page(url, page)
    return page, False, time.strftime('%Y-%m-%d %H:%M:%S')


def scrape_okooo_mobile_six_markets(match_id: Any, proxies: Any = None, session: Any = None, **kwargs: Any) -> dict[str, Any]:
    """六盘口水位：亚指 / 大小球 / 胜平负，只认能解析的真实页面。

    三块各自独立抓、独立记 `source_report`（URL、状态码、字节数、页面标题、解析阶段）。
    任何一块没抓到就进 `missing` 并带上原因；绝不回填盘口线、不写待定数字。
    """
    cache = _cache_path('six', match_id)
    _force6 = bool(kwargs.get('force_refresh'))
    if _force6 and not kwargs.get('html') and not kwargs.get('text') and cache.exists():
        try:
            cache.unlink()
        except OSError:
            pass
    if not kwargs.get('html') and not kwargs.get('text') and not _force6 and cache.exists():
        cached = _read_json_cache(cache, label='澳客六盘口')
        if cached is not None:
            return cached
    mid = str(match_id or '')
    pack: dict[str, Any] = {
        'available': False,
        'channel': 'mobile',
        'match_id': mid,
        'ou_line': None,
        'asian_handicap': None,
        'odds_1x2': {},
        'boards_hit': {},
        'missing': [],
        'source_report': {},
        'fetch_urls': [],
    }
    if not mid:
        pack['block_reason'] = 'no_match_id'
        pack['missing'] = ['asian_handicap', 'ou_line', 'odds_1x2']
        return pack

    # 每块盘口按「手机页优先 → 桌面页兜底」依次尝试，直到拿到数为止。
    # 理由（2026-11-25 现场核对）：桌面 /ah/ 间歇 405、/overunder/ 均价行被权限
    # 遮成 `-`、/odds/ 公司行由 JS 渲染；手机三页都是服务端渲染，真给数。
    plan: tuple[tuple[str, str, tuple[tuple[str, str, Any], ...]], ...] = (
        (
            'ah', 'asian_handicap', (
                (f'https://m.okooo.com/match/handicap.php?MatchID={mid}', 'mobile', _mobile_ah_line),
                (f'https://www.okooo.com/soccer/match/{mid}/ah/', 'desktop', _first_avg_index_row),
            ),
        ),
        (
            'ou', 'ou_line', (
                (f'https://m.okooo.com/match/ah.php?type=daxiao&matchId={mid}', 'mobile', _mobile_ou_line),
                (f'https://www.okooo.com/soccer/match/{mid}/overunder/', 'desktop', _first_ou_line),
            ),
        ),
        (
            '1x2', 'odds_1x2', (
                (f'https://m.okooo.com/match/odds.php?MatchID={mid}', 'mobile', _mobile_1x2),
                (f'https://www.okooo.com/soccer/match/{mid}/odds/', 'desktop', _first_1x2_row),
            ),
        ),
    )
    for kind, field, sources in plan:
        board = {'ah': '亚盘让球', 'ou': '大小球', '1x2': '胜平负'}[kind]
        _attempts: list[dict[str, Any]] = []
        for url, channel, parser in sources:
            page = _fetch_detail(url, proxies=proxies, session=session, retries=1)
            pack['fetch_urls'].append(url)
            report = {
                'url': url,
                'channel': channel,
                'status': int(page.get('status') or 0),
                'bytes': int(page.get('bytes') or 0),
                'title': str(page.get('title') or ''),
                'blocked': bool(page.get('blocked')),
                # 这两个标志决定「该换出口等缓存」还是「该改解析」，必须逐次保留；
                # 丢掉它们，summary 就只剩一个状态码，原因会退化成 http_error_405。
                'origin_blocked': bool(page.get('origin_blocked')),
                'transport_error': str(page.get('transport_error') or ''),
                'cache_hit': bool(page.get('cache_hit')),
                'error': str(page.get('error') or ''),
                'stage': '',
            }
            if not page.get('ok'):
                report['stage'] = 'fetch_failed'
                _attempts.append(report)
                # 被 WAF 拦或网络失败：换下一条来源，别在同一页死等。
                continue
            parsed = parser(page.get('html'))
            if kind == 'ah':
                value = parsed.get('asian_handicap')
                report['stage'] = parsed.get('stage') or ('ok' if value is not None else 'no_line')
                report['line_text'] = parsed.get('line_text') or ''
                if value is not None:
                    pack['asian_handicap'] = value
                    pack['asian_handicap_text'] = parsed.get('line_text') or ''
                    pack['ah_start_line'] = parsed.get('start_line')
                    pack['ah_start_text'] = parsed.get('start_text') or ''
                    pack['ah_home_water'] = parsed.get('home_water')
                    pack['ah_away_water'] = parsed.get('away_water')
                    pack['ah_line_source'] = parsed.get('line_source') or ''
                    pack['boards_hit'][board] = True
            elif kind == 'ou':
                value = parsed.get('ou_line')
                report['stage'] = parsed.get('stage') or ('ok' if value is not None else 'no_line')
                report['line_text'] = parsed.get('line_text') or ''
                if value is not None:
                    pack['ou_line'] = value
                    pack['ou_line_text'] = parsed.get('line_text') or ''
                    pack['ou_start_line'] = parsed.get('start_line')
                    pack['ou_over_water'] = parsed.get('over_water')
                    pack['ou_under_water'] = parsed.get('under_water')
                    pack['ou_start_over_water'] = parsed.get('start_over_water')
                    pack['ou_start_under_water'] = parsed.get('start_under_water')
                    pack['ou_line_source'] = parsed.get('line_source') or ''
                    pack['boards_hit'][board] = True
            else:
                odds = parsed.get('odds_1x2') or {}
                report['stage'] = parsed.get('stage') or ('ok' if odds else 'no_odds')
                if odds:
                    pack['odds_1x2'] = odds
                    pack['odds_1x2_company'] = parsed.get('company') or ''
                    pack['boards_hit'][board] = True
            _attempts.append(report)
            if pack['boards_hit'].get(board):
                break
        if len(_attempts) == 1:
            _only = dict(_attempts[0])
            _only['reason'] = _stage_reason(_only.get('stage'), _only)
            _only['chain'] = _attempt_chain(_attempts)
            pack['source_report'][kind] = _only
        else:
            last = _attempts[-1] if _attempts else {}
            # status/stage/bytes/title 全部取自**同一次**尝试（最后一次）。
            # 历史缺陷：status 取第一次、stage 取最后一次，于是手机页 200 与
            # 桌面页失败拼成 `ou:fetch_failed/HTTP200` 这种自相矛盾的记录。
            # 每次尝试的完整明细留在 attempts 里，并渲染成可读的链。
            pack['source_report'][kind] = {
                'url': last.get('url', ''),
                'channel': last.get('channel', ''),
                'status': last.get('status', 0),
                'bytes': last.get('bytes', 0),
                'title': last.get('title', ''),
                'blocked': any(a.get('blocked') for a in _attempts),
                'origin_blocked': any(a.get('origin_blocked') for a in _attempts),
                'cache_hit': bool(last.get('cache_hit')),
                'error': last.get('error', ''),
                'stage': last.get('stage', ''),
                'reason': _stage_reason(last.get('stage'), last),
                'chain': _attempt_chain(_attempts),
                'attempts': _attempts,
            }
        if not pack['boards_hit'].get(board):
            pack['missing'].append(field)

    pack['available'] = bool(pack['boards_hit'])
    # 竞彩比分 31 项：唯一真实来源是竞足赛程页的 oddsData.SportteryScore。
    # 该页 183KB 且一轮 20 场都是同一份文档，所以走短 TTL 页缓存（只缓存原始页面，
    # 每场仍现场解析）。命中缓存必须如实标注，不能伪装成刚抓的。
    try:
        _jc_url = 'https://m.okooo.com/jczq/'
        _jc_page, _jc_cached, _jc_fetched_at = _jczq_page_cached(
            _jc_url, proxies=proxies, session=session,
        )
        _jc_fetch = _jc_page
        _jc_report = {
            'url': _jc_url,
            'channel': 'mobile',
            'status': int(_jc_fetch.get('status') or 0),
            'bytes': int(_jc_fetch.get('bytes') or 0),
            'title': str(_jc_fetch.get('title') or ''),
            'blocked': bool(_jc_fetch.get('blocked')),
            'error': str(_jc_fetch.get('error') or ''),
            'cached': bool(_jc_cached),
            'fetched_at': _jc_fetched_at,
            'stage': '',
        }
        if _jc_fetch.get('ok'):
            # 比分块不满 31 项时会再抓一次。再抓若被 WAF 拦，四块玩法仍用
            # 手里这份已经有 oddsData 的页面，不能改去解析失败响应。
            _jc_html = _jc_fetch.get('html')
            _jc = parse_jczq_score_odds(_jc_html, mid)
            _jc_report['stage'] = _jc.get('stage') or ''
            _jc_report['orderid'] = _jc.get('orderid') or ''
            if not _jc.get('available') and _jc_cached:
                # 缓存页里没有本场（抓缓存时这场还没上架）：允许真抓一次再解析。
                # 再抓失败就留着缓存页：胜平负在那份 oddsData 里，不能改去解析 405 的空正文。
                _jc_page = _fetch_detail(_jc_url, proxies=proxies, session=session, retries=1)
                if _jc_page.get('ok'):
                    _jc_fetch = _jc_page
                    _jc_html = _jc_page.get('html')
                    _jc_report.update({
                        'status': int(_jc_page.get('status') or 0),
                        'bytes': int(_jc_page.get('bytes') or 0),
                        'title': str(_jc_page.get('title') or ''),
                        'blocked': bool(_jc_page.get('blocked')),
                        'error': str(_jc_page.get('error') or ''),
                        'cached': False,
                        'fetched_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                    })
                    _remember_jczq_page(_jc_url, _jc_fetch)
                    _jc = parse_jczq_score_odds(_jc_html, mid)
                    _jc_report['stage'] = _jc.get('stage') or ''
                    _jc_report['orderid'] = _jc.get('orderid') or ''
            if _jc.get('available'):
                pack['jc_score_odds'] = dict(_jc['odds'])
                pack['jc_score_source'] = '手机竞足→更多玩法→胜平负比分'
                pack['jc_score_orderid'] = _jc.get('orderid') or ''
                pack['jc_score_page_cached'] = bool(_jc_cached)
                pack['boards_hit']['胜平负比分'] = True
            else:
                pack['jc_score_block_reason'] = (
                    f"oddsData 未取到本场31项 stage={_jc.get('stage')} "
                    f"orderid={_jc.get('orderid') or '-'}"
                )
            # 同一份 oddsData 里另外四块：胜平负 / 竞彩让球(+让球数) / 总进球 / 半全场。
            # 与比分块共用这一次已抓到的页面，不额外发请求，也不碰会被 WAF 拦的桌面端点。
            _lb = parse_jczq_list_boards(_jc_html, mid)
            _jc_report['list_boards'] = {
                name: {'stage': blk.get('stage'), 'reason': _stage_reason(blk.get('stage'))}
                for name, blk in (_lb.get('blocks') or {}).items()
            }
            _jc_report['list_boards_hit'] = list(_lb.get('hit') or [])
            pack['jc_list_boards'] = _lb
            _filled_fields: set[str] = set()
            for _name, _blk in (_lb.get('blocks') or {}).items():
                _stage = str(_blk.get('stage') or '')
                if _stage != 'ok':
                    pack.setdefault('jc_list_board_gaps', {})[_name] = _stage
                    continue
                # 专用通道已经拿到这块时不覆盖：那条路是「竞**方」公司行，与本页同源同价，
                # 覆盖只会让 source 字段在两次解析之间跳变。
                if pack['boards_hit'].get(_name):
                    continue
                pack['boards_hit'][_name] = True
                pack[f'{_name}_source'] = 'jczq_list_oddsData'
                if _name == '胜平负':
                    pack['odds_1x2'] = dict(_blk.get('odds_1x2') or {})
                    pack['odds_1x2_company'] = '竞彩官方'
                    pack['odds_1x2_channel'] = 'mobile'
                    pack['odds_1x2_source'] = 'jczq_list_oddsData'
                    _filled_fields.add('odds_1x2')
                elif _name == '竞彩让球':
                    pack['jc_handicap'] = _blk.get('line')
                    pack['jc_handicap_source'] = 'jczq_list_oddsData'
                    pack['jc_handicap_odds'] = dict(_blk.get('odds') or {})
                elif _name == '总进球':
                    pack['total_goals_odds'] = dict(_blk.get('odds') or {})
                    pack['total_goals_source'] = '手机竞足→更多玩法→总进球'
                elif _name == '半全场':
                    pack['htft_odds'] = dict(_blk.get('odds') or {})
                    pack['htft_source'] = '手机竞足→更多玩法→半全场'
            if _filled_fields:
                pack['missing'] = [m for m in (pack.get('missing') or []) if m not in _filled_fields]
        else:
            _jc_report['stage'] = 'fetch_failed'
            pack['jc_score_block_reason'] = (
                f"HTTP {_jc_report['status'] or _jc_fetch.get('error')}"
            )
        _jc_report['reason'] = _stage_reason(_jc_report.get('stage'), _jc_fetch)
        pack['source_report']['jczq_scores'] = _jc_report
    except Exception as _jc_err:  # noqa: BLE001 - 比分赔率抓取失败不影响三块水位
        pack['jc_score_block_reason'] = f'{type(_jc_err).__name__}: {_jc_err}'
    _hit_n = len(pack['boards_hit'])
    if _hit_n == 3:
        try:
            cache.write_text(
                json.dumps(_cache_stamp(pack), ensure_ascii=False, indent=2), encoding='utf-8',
            )
        except OSError as exc:
            print(f"   ⚠️ [澳客手机CS] 六盘口缓存写入跳过 {cache.name}: {type(exc).__name__}: {exc}")
        return pack
    pack['block_reason'] = (
        'okooo_six_market_incomplete'
        if _hit_n else 'external_okooo_six_market_fetch_failed'
    )
    return pack


_AH_CHANGE_LINK_RE = r'change\.php\?mid=(\d+)&(?:amp;)?pid=(\d+)&(?:amp;)?Type=Handicap'


def _parse_ah_change_list(html: Any) -> list[dict[str, Any]]:
    """解析单个公司的盘口变化表 `table.changeTable`。

    真实结构（m.okooo.com/match/change.php?mid=<id>&pid=<pid>&Type=Handicap&c=1）：
      <td><span class="fontblue">2.17</span><span>受半球</span><span class="fontred2">1.61</span></td>
      <td class="timetd jsChangeContent" time="11-25 21:01">赛前28小时43分</td>
    颜色 class 表示涨跌，不参与语义；取三个 span 的文本即可。
    """
    text = str(html or '')
    table = re.search(r'<table[^>]*class="changeTable"[^>]*>([\s\S]*?)</table>', text, re.IGNORECASE)
    if not table:
        return []
    changes: list[dict[str, Any]] = []
    for row in re.findall(r'<tr[^>]*>([\s\S]*?)</tr>', table.group(1), re.IGNORECASE):
        spans = [
            re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', s)).strip()
            for s in re.findall(r'<span[^>]*>([\s\S]*?)</span>', row)
        ]
        stamp = re.search(r'class="timetd[^"]*"[^>]*time="([^"]*)"[^>]*>\s*([^<]*?)\s*<', row)
        if len(spans) >= 3:
            home_water, line_text, away_water = spans[0], spans[1], spans[2]
        else:
            continue
        changes.append({
            'home_water': _num_of(home_water),
            'line_text': line_text,
            'line': ah_text_to_line(line_text),
            'away_water': _num_of(away_water),
            'time': stamp.group(1).strip() if stamp else '',
            'note': (stamp.group(2).strip() if stamp else ''),
        })
    return changes


def scrape_okooo_mobile_ah_ou_books(match_id: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """每家公司亚指/大小球明细。

    亚指：手机 `handicap.php` 每行都带 `change.php?mid=&pid=&Type=Handicap`，
    跟着抓该公司的时间线（首次/最新盘口随时间变化）。
    大小球：`ah.php?type=daxiao` **没有** change.php 链接，所以只给最新/初盘两列，
    `changes` 留空并写明 detail_block_reason——绝不编造时间线。
    """
    mid = str(match_id or '').strip()
    if not mid:
        return {'available': False, 'match_id': '', 'reason': 'no_match_id',
                'block_reason': 'no_match_id', 'ah_books': [], 'ou_books': []}
    cap = int(kwargs.get('book_cap') or os.environ.get('OKOOO_AH_BOOK_CAP') or 8)
    detail_cap = int(kwargs.get('detail_cap') or os.environ.get('OKOOO_AH_DETAIL_CAP') or 5)

    ah_url = f'https://m.okooo.com/match/handicap.php?MatchID={mid}'
    ah_page = _fetch_detail(ah_url, proxies=kwargs.get('proxies'), session=kwargs.get('session'), retries=1)
    ah_books: list[dict[str, Any]] = []
    detail_fetched = 0
    _ah_html = ah_page.get('html')
    if ah_page.get('ok') and isinstance(_ah_html, str):
        text = _ah_html
        # 注意：change.php 链接在 <tr onclick="...window.location='...'"> 的属性里，
        # 不在行内文本中。必须连 <tr ...> 标签一起抓，否则拿不到任何 pid。
        for row in re.findall(r'<tr([^>]*)>([\s\S]*?)</tr>', text, re.IGNORECASE):
            tr_attrs, inner = row
            cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', inner, re.IGNORECASE)
            if len(cells) < 3:
                continue
            pids = re.findall(_AH_CHANGE_LINK_RE, tr_attrs) or re.findall(_AH_CHANGE_LINK_RE, inner)
            name = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cells[0])).strip()
            start = _tag_text(cells[1], None, ['zhu', 'chu', 'ke'])
            latest = _tag_text(cells[2], None, ['xinzhu', 'xin', 'xinke'])
            if not latest and not pids:
                continue
            book = {
                'name': name,
                'pid': pids[0][1] if pids else '',
                'start': {'home_water': _num_of(start.get('zhu')),
                          'line_text': start.get('chu') or '',
                          'line': ah_text_to_line(start.get('chu')),
                          'away_water': _num_of(start.get('ke'))},
                'latest': {'home_water': _num_of(latest.get('xinzhu')),
                           'line_text': latest.get('xin') or '',
                           'line': ah_text_to_line(latest.get('xin')),
                           'away_water': _num_of(latest.get('xinke'))},
                'changes': [],
                'detail_url': (f'https://m.okooo.com/match/change.php?mid={pids[0][0]}&pid={pids[0][1]}&Type=Handicap&c=1'
                               if pids else ''),
                'detail_block_reason': '',
            }
            if not book['pid']:
                book['detail_block_reason'] = '该行没有 change.php 链接，无法取时间线'
            elif name and '平均' not in name and detail_fetched < detail_cap:
                detail = _fetch_detail(book['detail_url'], proxies=kwargs.get('proxies'),
                                       session=kwargs.get('session'), retries=1)
                if detail.get('ok'):
                    book['changes'] = _parse_ah_change_list(detail.get('html'))
                    detail_fetched += 1
                    if not book['changes']:
                        book['detail_block_reason'] = '变化页无可解析行(changeTable 为空)'
                else:
                    book['detail_block_reason'] = (
                        f"变化页 HTTP {detail.get('status') or detail.get('error')}"
                    )
            elif '平均' not in name:
                book['detail_block_reason'] = f'达到明细抓取上限({detail_cap}家)，只保留最新/初盘'
            ah_books.append(book)
            if len([b for b in ah_books if '平均' not in b['name']]) >= cap:
                break

    ou_url = f'https://m.okooo.com/match/ah.php?type=daxiao&matchId={mid}'
    ou_page = _fetch_detail(ou_url, proxies=kwargs.get('proxies'), session=kwargs.get('session'), retries=1)
    ou_books: list[dict[str, Any]] = []
    ou_reason = ''
    _ou_html = ou_page.get('html')
    if ou_page.get('ok') and isinstance(_ou_html, str):
        text = _ou_html
        rows = re.findall(r'<tr[^>]*class="[^"]*jsContentItem[^"]*"[^>]*>([\s\S]*?)</tr>', text, re.IGNORECASE)
        for row in rows:
            name_m = re.search(r'<td class="width16"><a>([^<]*)</a>', row)
            start = _tag_text(row, None, ['sort-chu-daqiu', 'filter-chu', 'sort-chu-xiaoqiu'])
            latest = _tag_text(row, None, ['sort-xin-daqiu', 'filter-xin', 'sort-xin-xiaoqiu'])
            if not latest:
                continue
            ou_books.append({
                'name': (name_m.group(1).strip() if name_m else ''),
                'start': {'over_water': _num_of(start.get('sort-chu-daqiu')),
                          'line': _num_of(start.get('filter-chu')),
                          'under_water': _num_of(start.get('sort-chu-xiaoqiu'))},
                'latest': {'over_water': _num_of(latest.get('sort-xin-daqiu')),
                           'line': _num_of(latest.get('filter-xin')),
                           'under_water': _num_of(latest.get('sort-xin-xiaoqiu'))},
                'changes': [],
            })
            if len(ou_books) >= cap:
                break
        ou_reason = '大小球页没有 change.php 链接，只给最新/初盘两列，无法生成时间线'
    else:
        ou_reason = f"大小球页 HTTP {ou_page.get('status') or ou_page.get('error')}"

    ah_report = {
        'url': ah_url, 'status': int(ah_page.get('status') or 0),
        'bytes': int(ah_page.get('bytes') or 0), 'title': str(ah_page.get('title') or ''),
    }
    ou_report = {
        'url': ou_url, 'status': int(ou_page.get('status') or 0),
        'bytes': int(ou_page.get('bytes') or 0), 'title': str(ou_page.get('title') or ''),
    }
    out = {
        'available': bool(ah_books or ou_books),
        'channel': 'mobile',
        'match_id': mid,
        'source_path': '手机析→亚指→盘口→公司；析→大小球→最值→公司',
        'asian_handicap': {'rows': [b for b in ah_books if '平均' in b['name']],
                           'companies': [b for b in ah_books if '平均' not in b['name']]},
        'over_under': {'rows': [], 'companies': ou_books,
                       'detail_block_reason': ou_reason},
        'ah_detail_fetched': detail_fetched,
        'source_report': {'ah': ah_report, 'ou': ou_report},
        'writes_first_score': False,
        'changes_direction': False,
    }
    if not out['available']:
        out['reason'] = 'okooo_ah_ou_books_fetch_failed'
        out['block_reason'] = 'okooo_ah_ou_books_fetch_failed'
        out['error'] = (
            f"ah HTTP {ah_report['status']} {ah_report['bytes']}B; "
            f"ou HTTP {ou_report['status']} {ou_report['bytes']}B"
        )
    return out


def scrape_okooo_mobile_exchange_pnl(match_id: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """手机交易盈亏页：竞足保存盈亏 / 竞足人气盈亏 / 必发交易盈亏。

    真实来源是 `m.okooo.com/match/exchanges.php`（桌面必发页已 405/失效）。
    必发那一段在很多场次是页面自己写着「暂无数据」，这种情况如实回报，
    不把竞足保存盈亏冒充成必发。
    """
    mid = str(match_id or '').strip()
    if not mid:
        return {'available': False, 'match_id': '', 'reason': 'no_match_id', 'writes_first_score': False}
    url = f'https://m.okooo.com/match/exchanges.php?MatchID={mid}'
    page = _fetch_detail(url, proxies=kwargs.get('proxies'), session=kwargs.get('session'), retries=1)
    report = {
        'url': url,
        'status': int(page.get('status') or 0),
        'bytes': int(page.get('bytes') or 0),
        'title': str(page.get('title') or ''),
        'blocked': bool(page.get('blocked')),
    }
    if not page.get('ok'):
        return {
            'available': False,
            'channel': 'mobile',
            'source_path': '手机竞足→析→盈亏',
            'match_id': mid,
            'reason': 'external_okooo_exchange_fetch_failed',
            'block_reason': 'external_okooo_exchange_fetch_failed',
            'error': f"{url} → HTTP {report['status'] or page.get('error')}",
            'source_report': report,
            'writes_first_score': False,
        }
    parsed = _mobile_exchange_pnl(page.get('html'))

    def _as_rows(block: Any) -> list[dict[str, Any]]:
        rows = []
        for side in ('胜', '平', '负'):
            item = (block or {}).get(side) if isinstance(block, dict) else None
            if isinstance(item, dict):
                rows.append({'wdl': side, **item})
        return rows

    out = {
        'available': bool(parsed.get('available')),
        'channel': 'mobile',
        'source_path': '手机竞足→析→盈亏',
        'match_id': mid,
        'jc_saved': {'rows': _as_rows(parsed.get('jc_saved'))},
        'jc_popularity': {'rows': _as_rows(parsed.get('jc_popularity'))},
        'betfair_trade': {'rows': _as_rows(parsed.get('betfair_trade'))},
        'betfair_available': bool(parsed.get('betfair_available')),
        'betfair_note': parsed.get('betfair_note') or '',
        'saved_total': parsed.get('saved_total'),
        'parse_stage': parsed.get('stage'),
        'source_report': report,
        'writes_first_score': False,
    }
    if not out['available']:
        out['reason'] = 'okooo_exchange_no_pnl_rows'
        out['block_reason'] = 'okooo_exchange_no_pnl_rows'
        out['error'] = (
            f"{url} 200 {report['bytes']}B title={report['title'] or '-'} "
            f"stage={parsed.get('stage')}"
        )
    return out


_ABSENCE_STATE = {'伤': '伤', '停': '停', '疑': '疑'}


def _parse_lineup_page(html: Any) -> dict[str, Any]:
    """解析桌面 /soccer/match/<id>/formation/ 阵容页。

    真实结构（2026-11-25 现场核对，1347776 191,730B / 1347778 199,508B，gb18030）：
      * `div.match-battle-field`：左半 =.field-flex-col（主队），
        右半 = `div.field-right`（客队），共 22 个 `div.field-player-box`，
        每个含 `.qius`(球衣号) / `.player-name` / `.player-price`。
      * `div.match-battle-substitution`：`主队替补` / `客队替补` 两块，
        每块若干 `a.name.playersObj` + `.price`。
      * `div.match-battle-shangting.item-home` / `.item-away`：伤停，
        每个 `div.shangting-list-item` 含 `.item-state`(伤/停) /
        `.item-text`(位置) / `.item-detail a.name` + `.price` + `.text`。
    页面上「右半」用 class field-right 标出，主客以位置区分，不靠队名猜。
    """
    text = str(html or '')
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok',
        'home': {}, 'away': {},
        'starters': [], 'substitutes': [], 'absences': [],
    }
    if 'match-battle-field' not in text:
        out['stage'] = 'no_battle_field'
        return out

    def _txt(raw: str) -> str:
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', raw)).strip()

    def _players(chunk: str, side: str) -> list[dict[str, Any]]:
        """切出所有 field-player-box。

        不能靠 `</div></a>` 收尾：页面最后一个球员的闭合标签写法不同，
        会漏掉一人（客队只剩 10）。这里按 box 起点切片。
        """
        # class 有两种写法：'field-player-box' 与 'field-player-box left-price'
        # （客队/左价球员用后者）。只匹配前者会静默漏掉整半支球队。
        starts = [m.start() for m in re.finditer(r'<div class="field-player-box\b', chunk)]
        players = []
        for idx, start in enumerate(starts):
            end = starts[idx + 1] if idx + 1 < len(starts) else len(chunk)
            box = chunk[start:end]
            number = re.search(r'<div class="qius"[^>]*>\s*([^<]*?)\s*</div>', box)
            name = re.search(r'<div class="player-name">\s*([^<]*?)\s*</div>', box)
            price = re.search(r'<div class="player-price">\s*([^<]*?)\s*</div>', box)
            if not name:
                continue
            players.append({
                'side': side,
                'number': (number.group(1).strip() if number else ''),
                'name': name.group(1).strip(),
                'price': price.group(1).strip() if price else '',
            })
        return players

    field = re.search(r'<div class="match-battle-field">([\s\S]*?)\Z', text)
    field_body = field.group(1) if field else text
    right_at = field_body.find('field-right')
    left_part = field_body[:right_at] if right_at > 0 else field_body
    right_part = field_body[right_at:] if right_at > 0 else ''
    home_starters = _players(left_part, 'home')
    away_starters = _players(right_part, 'away')
    if not away_starters and right_at > 0:
        # 右半没有 field-player-box 时，按 11 人切分（页面顺序：主队 11 后客队 11）。
        all_players = _players(field_body, 'home')
        home_starters, away_starters = all_players[:11], [
            {**p, 'side': 'away'} for p in all_players[11:]
        ]

    subs = {'home': [], 'away': []}
    sub_at = text.find('match-battle-substitution')
    if sub_at > 0:
        sub_block = text[sub_at:]
        blocks = re.split(r'<div class="item-title">\s*(主队替补|客队替补)\s*</div>', sub_block)
        for idx in range(1, len(blocks) - 1, 2):
            label = blocks[idx]
            side = 'home' if '主队' in label else 'away'
            # 价格 div 里还嵌着 <em> 标记，所以按 item-item 起点切片而不是用收尾正则；
            # 价格取 <div class="price"> 到下一个 <em 之前的纯文本。
            body = blocks[idx + 1]
            starts = [m.start() for m in re.finditer(r'<div class="item-item clearfix">', body)]
            for j, start in enumerate(starts):
                end = starts[j + 1] if j + 1 < len(starts) else len(body)
                item = body[start:end]
                name = re.search(r'class="name playersObj"[^>]*>([^<]*?)</a>', item)
                if not name:
                    continue
                price = re.search(r'<div class="price">([\s\S]*?)(?:<em|</div>)', item)
                subs[side].append({
                    'side': side,
                    'name': name.group(1).strip(),
                    'price': re.sub(r'\s+', ' ', price.group(1)).strip() if price else '',
                })

    absences = []
    for side, cls in (('home', 'item-home'), ('away', 'item-away')):
        block = re.search(
            rf'<div class="match-battle-shangting {cls}">([\s\S]*?)(?=<div class="match-battle-shangting|'
            rf'<div class="match-battle-item|</section>)', text)
        if not block:
            continue
        for item in re.findall(r'<div class="shangting-list-item clearfix">([\s\S]*?)</div>\s*</div>\s*</div>', block.group(1)):
            state = re.search(r'<div class="item-state[^"]*">\s*([^<]*?)\s*</div>', item)
            position = re.search(r'<div class="item-text">\s*([^<]*?)\s*</div>', item)
            name = re.search(r'class="name playersObj"[^>]*>([^<]*?)</a>', item)
            price = re.search(r'<div class="price">\s*([^<]*?)\s*</div>', item)
            note = re.search(r'<div class="text">\s*([^<]*?)\s*</div>', item)
            if not name:
                continue
            absences.append({
                'side': side,
                'state': (state.group(1).strip() if state else ''),
                'position': (position.group(1).strip() if position else ''),
                'name': name.group(1).strip(),
                'price': (price.group(1).strip() if price else ''),
                'note': (note.group(1).strip() if note else ''),
            })

    out['home'] = {'starters': home_starters, 'substitutes': subs['home'],
                   'absences': [a for a in absences if a['side'] == 'home']}
    out['away'] = {'starters': away_starters, 'substitutes': subs['away'],
                   'absences': [a for a in absences if a['side'] == 'away']}
    out['starters'] = home_starters + away_starters
    out['substitutes'] = subs['home'] + subs['away']
    out['absences'] = absences
    out['home_count'] = len(home_starters)
    out['away_count'] = len(away_starters)
    out['available'] = bool(out['starters'] or out['substitutes'] or out['absences'])
    if not out['available']:
        out['stage'] = 'no_players_parsed'
    return out


def scrape_okooo_mobile_lineup(match_id: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """每场阵容：桌面 `/soccer/match/<id>/formation/`（手机端没有阵容页）。

    已探明的死路（不要再试）：桌面 lineup/ players/ shuju/ → 405/404；
    手机 lineup.php formation.php analysis.php team.php → 404；
    手机 players.php 是「每场球员数据」，不是首发名单。
    """
    mid = str(match_id or '').strip()
    if not mid:
        return {
            'available': False, 'match_id': '', 'channel': 'desktop_formation',
            'home': {}, 'away': {}, 'starters': [], 'substitutes': [], 'absences': [],
            'reason': 'no_match_id', 'block_reason': 'no_match_id',
        }
    url = f'https://www.okooo.com/soccer/match/{mid}/formation/'
    page = _fetch_detail(url, proxies=kwargs.get('proxies'), session=kwargs.get('session'), retries=1)
    # 阵容页与波胆页同受间歇 WAF 405 影响（现场见过同一 URL 隔几十秒转 200）。
    # 有界耐心重试，仍然失败就如实回报，不编名单。
    patience = int(kwargs.get('patience_retries', os.environ.get('OKOOO_LINEUP_PATIENCE') or 2) or 0)
    gap = float(kwargs.get('patience_gap', os.environ.get('OKOOO_LINEUP_PATIENCE_GAP') or 35) or 35)
    for _attempt in range(patience):
        if page.get('ok') or not page.get('blocked'):
            break
        time.sleep(gap)
        page = _fetch_detail(url, proxies=kwargs.get('proxies'), session=kwargs.get('session'), retries=1)
    report = {
        'url': url, 'status': int(page.get('status') or 0),
        'bytes': int(page.get('bytes') or 0), 'title': str(page.get('title') or ''),
        'blocked': bool(page.get('blocked')),
    }
    base = {
        'match_id': mid, 'channel': 'desktop_formation', 'source_path': '桌面 析→阵容',
        'source_report': report,
    }
    if not page.get('ok'):
        return {
            **base, 'available': False, 'home': {}, 'away': {}, 'starters': [],
            'substitutes': [], 'absences': [],
            'reason': 'external_okooo_formation_fetch_failed',
            'block_reason': 'external_okooo_formation_fetch_failed',
            'error': f"{url} → HTTP {report['status'] or page.get('error')}",
        }
    parsed = _parse_lineup_page(page.get('html'))
    out = {**base, **parsed}
    if not out.get('available'):
        out['reason'] = 'okooo_formation_parse_empty'
        out['block_reason'] = 'okooo_formation_parse_empty'
        out['error'] = (
            f"{url} 200 {report['bytes']}B title={report['title'] or '-'} "
            f"stage={parsed.get('stage')}"
        )
    return out


# 竞彩比分 31 个选项的官方代码顺序：30..42 主胜、43..47 平、48..60 客胜。
# 与 oddsData.OddsList.SportteryScore 的键一一对应。
_JCZQ_SCORE_CODES: tuple[tuple[str, str], ...] = (
    *((str(30 + i), s) for i, s in enumerate(
        ['1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2', '胜其它']
    )),
    *((str(43 + i), s) for i, s in enumerate(['0-0', '1-1', '2-2', '3-3', '平其它'])),
    *((str(48 + i), s) for i, s in enumerate(
        ['0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4', '0-5', '1-5', '2-5', '负其它']
    )),
)
_JCZQ_CODE_TO_SCORE = dict(_JCZQ_SCORE_CODES)
JCZQ_SCORE_OPTIONS = tuple(score for _code, score in _JCZQ_SCORE_CODES)

# 同一条 oddsData 记录里另外四个玩法块。此前只有 SportteryScore 被读过，
# 另外四块在本仓库零命中——而它们正是胜平负/竞彩让球/总进球/半全场的真实来源，
# 且与比分块同页同一次请求，不依赖任何会被 WAF 拦的桌面端点。
#
# 哪一块是哪个市场，三条独立证据（都来自 tests/fixtures/okooo_jczq_list_20261126.html）：
#   1. 渲染行里 `betway="0"` 的 rangqiu 标签是 `rangqiu grayd` 且值 `0`（平手，即胜平负），
#      那一块的三元组等于 NWDL 的 16/15/14；`betway="1"` 的标签是
#      `rangqiu fontgreen ctrl_special data-type="rangfen" data-v="+1"`（让分），
#      那一块的三元组等于 WDL 的 13/11/10。
#   2. optionConfig：group '0' → mix 16/15/14 + ltype SportteryNWDL；
#      group '1' → mix 13/11/10 + ltype SportteryWDL，且带 `special: true`（让分那一组）。
#   3. Result 作 oracle：4 场直盘与让球盘赛果不同的比赛（4005/4007/4009/4011）里，
#      Result.SportteryWDL 4/4 等于让球盘赛果，Result.SportteryNWDL 4/4 等于直盘赛果。
# 价格相关性同样印证：Boundary 与 WDL 主胜赔率负相关（-0.70，让球线对冲了实力），
# 与 NWDL 主胜赔率正相关（+0.82，直盘随实力走）。
#
# 所以：NWDL(16/15/14) = 胜平负；WDL(13/11/10) + Boundary = 竞彩让球。
# 两块内部都是 10=客胜、13/16=主胜（与比分块「先主队」一致，但**块与块的顺序相反**）。
_JCZQ_STRAIGHT_CODES: tuple[tuple[str, str], ...] = (('16', 'home'), ('15', 'draw'), ('14', 'away'))
_JCZQ_HANDICAP_CODES: tuple[tuple[str, str], ...] = (('13', 'home'), ('11', 'draw'), ('10', 'away'))
_JCZQ_TOTAL_GOALS_CODES: tuple[tuple[str, str], ...] = (
    ('00', '0'), ('01', '1'), ('02', '2'), ('03', '3'),
    ('04', '4'), ('05', '5'), ('06', '6'), ('07', '7+'),
)
# 半全场 20..28：optionConfig 的 cn 表给出「胜/胜, 胜/平, 胜/负, 平/胜, 平平, 平/负, 负/胜, 负/平, 负/负」，
# 与 20..28 同序。价格结构独立复核（23 场 69 组）：20 组 20 恒最低 23/23、21 恒居中 23/23、22 恒最高 23/23；
# 26 组 28 最低 22/23、27 居中 21/23、26 最高 20/23。23 组的 24 居中 19/23，
# 23(平/胜) 与 25(平/负) 谁高谁低取决于双方实力，本就无价格序——这两个标签靠
# optionConfig 的同序表与「先主队」约定确定，不靠价格极值。
_JCZQ_HALF_FULL_CODES: tuple[tuple[str, str], ...] = (
    ('20', '胜胜'), ('21', '胜平'), ('22', '胜负'),
    ('23', '平胜'), ('24', '平平'), ('25', '平负'),
    ('26', '负胜'), ('27', '负平'), ('28', '负负'),
)

# 本页能给出的六盘口项（中文板名 → 包内键名）。亚盘/大小球是博彩公司盘口线，
# 不在竞彩赔率里，也不在这个页面上，不在此表内。
_JCZQ_LIST_BOARDS: tuple[tuple[str, str], ...] = (
    ('胜平负', 'odds_1x2'),
    ('竞彩让球', 'jc_handicap'),
    ('总进球', 'total_goals_odds'),
    ('半全场', 'htft_odds'),
)


def _decode_js_object(text: str, marker: str = 'var oddsData') -> dict[str, Any] | None:
    """从页面里切出 `var oddsData = {...}` 并 json.loads。

    不能直接对切片 json.loads：切片边界要按花括号配对算（还要跳过字符串里的括号）。
    """
    start = text.find(marker)
    if start < 0:
        return None
    brace = text.find('{', start)
    if brace < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    end = -1
    for idx in range(brace, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                end = idx + 1
                break
    if end < 0:
        return None
    try:
        data = json.loads(text[brace:end])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _jc_orderid_for_match(html: str, match_id: Any) -> str:
    """在竞足赛程页里把 matchid 映射到 orderid（oddsData 是按 orderid 键的）。

    同一行里有 `matchid="<id>"` 和 `id="match_<orderid>" orderid="<orderid>"`，
    但两者先后不定，所以按 jsMatchItem 分块后在同一块内取。
    """
    wanted = str(match_id or '').strip()
    if not wanted:
        return ''
    for block in re.split(r'<div[^>]*class="[^"]*jsMatchItem[^"]*"', str(html or '')):
        if f'matchid="{wanted}"' not in block:
            continue
        found = re.search(r'orderid="(\d+)"', block)
        if found:
            return found.group(1)
    return ''


def parse_jczq_score_odds(html: Any, match_id: Any) -> dict[str, Any]:
    """从 m.okooo.com/jczq/ 取本场 31 个竞彩比分赔率。

    返回 {'available', 'odds': {score: odd}, 'orderid', 'raw_count', 'stage'}。
    这是 `jc_score_odds` 的唯一真实来源（此前只有读者没有写者，31池比分永远空）。
    """
    text = str(html or '')
    out: dict[str, Any] = {'available': False, 'odds': {}, 'orderid': '', 'raw_count': 0, 'stage': 'ok'}
    data = _decode_js_object(text)
    if not data:
        out['stage'] = 'odds_data_missing'
        return out
    orderid = _jc_orderid_for_match(text, match_id)
    if not orderid:
        out['stage'] = 'orderid_not_found'
        return out
    out['orderid'] = orderid
    _slot_raw = data.get(orderid)
    slot: dict[str, Any] = _slot_raw if isinstance(_slot_raw, dict) else {}
    score_block = ((slot.get('OddsList') or {}).get('SportteryScore') or {})
    if not isinstance(score_block, dict) or not score_block:
        out['stage'] = 'sporttery_score_missing'
        return out
    odds: dict[str, float] = {}
    for code, score in _JCZQ_SCORE_CODES:
        value = _num_of(score_block.get(code))
        if value is not None and value > 1:
            odds[score] = value
    out['raw_count'] = len(score_block)
    out['odds'] = odds
    out['available'] = len(odds) >= 31
    if not out['available']:
        out['stage'] = f'incomplete_{len(odds)}_of_31'
    return out


# apply_mobile_books_lines 要搬的字段：三块水位 + 它们的来源与水位值。
# odds_1x2 漏搬过一次，导致「抓到了但记录还是空的」，进而触发重复抓取。
_MOBILE_BOOKS_FIELDS = (
    'ou_line', 'ou_line_text', 'ou_start_line', 'ou_over_water', 'ou_under_water',
    'ou_start_over_water', 'ou_start_under_water', 'ou_line_source',
    'asian_handicap', 'asian_handicap_text', 'ah_start_line', 'ah_start_text',
    'ah_home_water', 'ah_away_water', 'ah_line_source',
    'odds_1x2', 'odds_1x2_company',
)
_MOBILE_BOOKS_PROVENANCE = ('boards_hit', 'missing', 'source_report', 'fetch_urls', 'channel', 'match_id')


def _is_filled(value: Any) -> bool:
    """一个值算不算「有内容」。空串/空容器/None 都算没有。"""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def normalize_cs_key(score: Any) -> str:
    """比分键归一：`1:0` / `1：0` / 空格 → `1-0`。

    桌面 /cs/ 页给的是冒号形式，竞彩31项给的是横杠形式；不归一时两边永远对不上，
    日志里就会同时出现「市均 25 项」和「31全表缺 9 项」两个都对的说法。
    """
    return str(score or '').replace('：', '-').replace(':', '-').replace(' ', '').strip()


def merge_cs31(
    page_avg: Any = None,
    books_avg: Any = None,
    jc_odds: Any = None,
) -> dict[str, Any]:
    """把桌面波胆市均与竞彩官方31比分合并成竞彩31项全表，带逐键出处。

    这是 31 池唯一的合并入口：抓取、补抓、闸门、三视图都调它，避免各算各的。

    规则：
      * 市均（page_avg 优先，books_avg 兜底）先归一键，占它覆盖得到的项；
      * 竞彩官方 31 补市均缺的项（5-0/5-1/5-2/0-5/1-5/2-5 与三个「其它」）；
      * 市均里不属于竞彩31项的键（4-3/3-4/4-4）单独留在 extras，绝不删除，
        但也不计入 31；
      * 每一项记 provenance：desktop_cs / jc_official。

    返回 {'scores': {option: odd}, 'provenance': {option: src},
          'extras': {k: odd}, 'counts': {...}, 'complete': bool}。
    """
    from_page: dict[str, float] = {}
    for source in (page_avg, books_avg):
        if not isinstance(source, dict):
            continue
        for key, odd in source.items():
            norm = normalize_cs_key(key)
            raw = odd.get('odds') if isinstance(odd, dict) else odd
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if norm and value > 1 and norm not in from_page:
                from_page[norm] = value
    from_jc: dict[str, float] = {}
    if isinstance(jc_odds, dict):
        for key, odd in jc_odds.items():
            norm = normalize_cs_key(key)
            raw = odd.get('odds') if isinstance(odd, dict) else odd
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if norm and value > 1:
                from_jc[norm] = value

    jc_set = set(JCZQ_SCORE_OPTIONS)
    scores: dict[str, float] = {}
    provenance: dict[str, str] = {}
    extras: dict[str, float] = {}
    for option in JCZQ_SCORE_OPTIONS:
        if option in from_page:
            scores[option] = from_page[option]
            provenance[option] = 'desktop_cs'
        elif option in from_jc:
            scores[option] = from_jc[option]
            provenance[option] = 'jc_official'
    for key, value in from_page.items():
        if key not in jc_set:
            extras[key] = value
    counts = {'desktop_cs': 0, 'jc_official': 0}
    for src in provenance.values():
        counts[src] = counts.get(src, 0) + 1
    return {
        'scores': scores,
        'provenance': provenance,
        'extras': extras,
        'counts': counts,
        'missing': [o for o in JCZQ_SCORE_OPTIONS if o not in scores],
        'complete': len(scores) == 31,
        'row_count': len(scores),
    }


def seed_mobile_ah_ou_books(record: dict[str, Any], pack: dict[str, Any] | None = None) -> dict[str, Any]:
    """把盘口包放进 record['mobile_ah_ou_books']，供 apply_mobile_books_lines 读取。

    两个包在同一个键上形状不同，必须都留住：
      * books 包（scrape_okooo_mobile_ah_ou_books）：asian_handicap 是
        {'rows': [...], 'companies': [{name, pid, start, latest, changes, ...}]}
      * six 包（scrape_okooo_mobile_six_markets）：asian_handicap 是标量 -0.5
    以前直接 dict.update，标量把公司明细整块覆盖掉，刚抓到的 change.php 时间线就没了。
    现在撞到「一边 dict、一边标量」时：明细留在原键，标量另存为
    asian_handicap_line（apply_mobile_books_lines 需要这个数）。
    历史用 setdefault，先挂上的空壳会把真数据挡在外面，这里也一并按字段合并。
    """
    if not isinstance(record, dict):
        return {'available': False}
    incoming = pack if isinstance(pack, dict) else {}
    existing = record.get('mobile_ah_ou_books')
    if not isinstance(existing, dict):
        merged = dict(incoming) if incoming else {'available': False}
        _lift_scalar_ah(merged)
        record['mobile_ah_ou_books'] = merged
        return merged
    merged = dict(existing)
    for key, value in incoming.items():
        if key == 'asian_handicap':
            _merge_ah_slot(merged, value)
            continue
        if _is_filled(value) or key not in merged:
            merged[key] = value
    _lift_scalar_ah(merged)
    record['mobile_ah_ou_books'] = merged
    return merged


def _merge_ah_slot(target: dict[str, Any], value: Any) -> None:
    """asian_handicap 这个键可能是明细 dict（books 包）或标量（six 包）。

    明细 dict 留在 asian_handicap；标量写 asian_handicap_line。
    两者同时到达时都保留，谁也不覆盖谁。
    """
    if isinstance(value, dict):
        current = target.get('asian_handicap')
        if isinstance(current, dict):
            merged = dict(current)
            for k, v in value.items():
                if _is_filled(v) or k not in merged:
                    merged[k] = v
            target['asian_handicap'] = merged
        else:
            # 已存的标量先搬去 asian_handicap_line，再把明细放回主键。
            if current is not None:
                target.setdefault('asian_handicap_line', current)
            target['asian_handicap'] = dict(value)
        return
    if value is None:
        return
    if isinstance(target.get('asian_handicap'), dict):
        target['asian_handicap_line'] = value
    else:
        target['asian_handicap'] = value


def _lift_scalar_ah(target: dict[str, Any]) -> None:
    """把 asian_handicap_line 里的标量同步到记录可直接读的位置。

    只补 asian_handicap_line，不动 asian_handicap（那是明细 dict）。
    """
    if isinstance(target.get('asian_handicap'), dict) and target.get('asian_handicap_line') is None:
        row = (target['asian_handicap'].get('rows') or [{}])
        first = row[0] if row and isinstance(row[0], dict) else {}
        _latest_raw = first.get('latest')
        latest: dict[str, Any] = _latest_raw if isinstance(_latest_raw, dict) else {}
        if latest.get('line') is not None:
            target['asian_handicap_line'] = latest.get('line')


def apply_mobile_books_lines(record: dict[str, Any], books: dict[str, Any] | None = None) -> dict[str, Any]:
    """把盘口包里的水位写回记录。

    三块水位都必须搬（odds_1x2 曾漏搬），并且带上来源字段，下游才能看到出处。
    规则：包里有值才写，绝不拿空值覆盖记录里已有的非空值。
    取值顺序：显式传入的包 → 已挂上的 mobile_ah_ou_books → six_market_mobile，
    逐字段取第一个有值的，这样空壳挡不住真数据。
    """
    if not isinstance(record, dict):
        return {}
    sources = [
        books,
        record.get('mobile_ah_ou_books'),
        record.get('six_market_mobile'),
    ]
    picked: dict[str, Any] = {}
    for key in _MOBILE_BOOKS_FIELDS:
        for source in sources:
            if not isinstance(source, dict):
                continue
            value = source.get(key)
            if key == 'asian_handicap' and isinstance(value, dict):
                # 同一个键在 books 包里是公司明细 dict。水位本身要写标量，
                # 明细另存 ah_detail —— 覆盖成一个 dict 会让下游算术直接崩。
                row = (value.get('rows') or [{}])
                first = row[0] if row and isinstance(row[0], dict) else {}
                _latest_raw2 = first.get('latest')
                latest2: dict[str, Any] = _latest_raw2 if isinstance(_latest_raw2, dict) else {}
                scalar = value.get('asian_handicap')
                if scalar is None:
                    scalar = latest2.get('line')
                picked.setdefault('ah_detail', value)
                if scalar is not None and 'asian_handicap' not in picked:
                    picked['asian_handicap'] = scalar
                continue
            if _is_filled(value):
                picked[key] = value
                break
    for key, value in picked.items():
        record[key] = value
    provenance: dict[str, Any] = {}
    for key in _MOBILE_BOOKS_PROVENANCE:
        for source in sources:
            if not isinstance(source, dict):
                continue
            value = source.get(key)
            if _is_filled(value):
                provenance[key] = value
                break
    if provenance:
        existing = record.get('mobile_water_provenance')
        merged = dict(existing) if isinstance(existing, dict) else {}
        merged.update(provenance)
        record['mobile_water_provenance'] = merged
    return record


def detect_six_market_contradictions(record: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(record, dict):
        return []
    contradictions = []
    if record.get('predicted_ou') and record.get('ou_line') is None:
        contradictions.append({'type': 'missing_ou_line', 'severity': 'low'})
    return contradictions


def water_is_present(value: Any) -> bool:
    """水位字段算不算「有」。

    0.0 是真实盘口（平手盘 / 大小球 0 线），必须算有；None、空串、空容器、
    空 bool 之外的缺失都算没有。`not value` 会把 0.0 误判成缺失，
    于是全齐的记录被报缺、被整场重抓、被研判闸门挡住。
    """
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return True
    return True


_WATER_FIELDS = ('asian_handicap', 'ou_line', 'odds_1x2')


def missing_six_market_waters(record: dict[str, Any]) -> list[str]:
    if not isinstance(record, dict):
        return ['invalid_record']
    return [key for key in _WATER_FIELDS if not water_is_present(record.get(key))]


def finish_match_water_scrape(record: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
    if isinstance(record, dict):
        record['water_scrape_finished'] = True
    return {'ok': True, 'missing': missing_six_market_waters(record)}


def six_market_fetch_blocked(record: dict[str, Any]) -> bool:
    if not isinstance(record, dict):
        return True
    block = record.get('six_market_mobile')
    return isinstance(block, dict) and bool(block.get('block_reason'))


def _contradiction_store(match_id: Any = None) -> Path:
    base = _store_path()
    if match_id in (None, ''):
        return base
    return base.with_name(f'six_market_contradictions_{_safe_id(match_id)}.json')


def save_six_market_contradictions(match_id_or_items: Any, items: Any = None) -> bool:
    """落盘对账缺口。

    两种载荷都必须能落盘：
      * 列表（旧调用形状）：只写矛盾项；
      * dict（带检测状态）：额外写出 `detected` / `block_reason` / `gaps`，
        这样下游读文件时能区分「检测过、没矛盾」与「没抓到、没检测」——
        只写一个空列表会让两者长得一模一样，正是「0 条」被当成「没问题」的根因。
    """
    match_id = None if items is None else match_id_or_items
    payload = match_id_or_items if items is None else items
    path = _contradiction_store(match_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload or [], ensure_ascii=False, indent=2), encoding='utf-8')
        return True
    except OSError as exc:
        print(f"   ⚠️ [澳客手机CS] 保存对账缺口失败: {type(exc).__name__}")
        return False


def load_six_market_contradictions(match_id: Any = None) -> list[Any]:
    """读取某场的对账缺口**矛盾项列表**。

    文件不存在是正常空状态（本场还没写过缺口），不是错误：不打印告警，
    直接返回空列表。只有真的读不动（权限/JSON 损坏）才留一行提示。

    **两种落盘格式都必须能读**，否则「历史缺口」会静默变成空：
      * 裸列表（旧格式）：原样返回；
      * dict（新格式，`_save_contradiction_state` 写的）：返回它的
        `contradictions` 字段。

    这条契约是「返回矛盾项列表」，所以 dict 里那些 `detected` / `block_reason` /
    `gaps` **不**在这里返回——要读状态请用 `load_six_market_contradiction_status`。

    历史缺陷：本函数曾经只有 `return data if isinstance(data, list) else []`，
    而写入侧已改成 dict。于是第二次跑同一场时这里读到 `[]`，报告里的「上轮缺口」
    永远是空，且没有任何报错。
    """
    path = _contradiction_store(match_id)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        # 探测与读取之间被删掉：同样是空状态，不吵。
        return []
    except json.JSONDecodeError as exc:
        print(f"   ℹ️ [澳客手机CS] 对账缺口文件损坏，按空处理: {path.name} ({exc.msg})")
        return []
    except OSError as exc:
        print(f"   ℹ️ [澳客手机CS] 对账缺口文件不可读，按空处理: {path.name} ({type(exc).__name__})")
        return []
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        items = data.get('contradictions')
        return items if isinstance(items, list) else []
    return []


def load_six_market_contradiction_status(match_id: Any = None) -> dict[str, Any]:
    """读取某场的对账缺口**状态**（区分「检测过没矛盾」与「没抓到没检测」）。

    落盘格式有两种：旧版是裸列表（只有矛盾项），新版是带
    `detected` / `block_reason` / `gaps` 的 dict。裸列表无法区分那两种情形，
    所以这里如实返回 `detected=None`（未知），而不是替它猜一个 False 或 True。
    """
    path = _contradiction_store(match_id)
    if not path.exists():
        return {'detected': None, 'blocked': None, 'block_reason': '',
                'gaps': [], 'count': 0, 'contradictions': [], 'source': 'absent'}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return {'detected': None, 'blocked': None, 'block_reason': '',
                'gaps': [], 'count': 0, 'contradictions': [], 'source': 'unreadable'}
    if isinstance(data, dict):
        out = dict(data)
        out['source'] = 'status'
        items = out.get('contradictions')
        out['contradictions'] = items if isinstance(items, list) else []
        out.setdefault('count', len(out['contradictions']))
        out.setdefault('gaps', [])
        return out
    if isinstance(data, list):
        return {'detected': None, 'blocked': None, 'block_reason': '',
                'gaps': [], 'count': len(data), 'contradictions': data,
                'source': 'legacy_list'}
    return {'detected': None, 'blocked': None, 'block_reason': '',
            'gaps': [], 'count': 0, 'contradictions': [], 'source': 'unknown'}
