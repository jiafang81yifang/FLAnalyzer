"""500（live.500.com / odds.500.com / trade.500.com）的结构化抓取与解析。

本模块是**仓库里唯一的 500 抓取实现**。澳客抓不到时的兜底（`odds_fallback.scrape_500_detail`）
直接调这里的 `scrape_500_fenxi`，不允许出现第二套 500 抓取。

来源与可达性（2026-11-29 实测，逐条记在 `SOURCE_REACHABILITY` 与
`tests/fixtures/odds500_capture_20261129.json`）：

    https://live.500.com/                          200  竞彩比分盘（39 场）
    https://live.500.com/zqdc.php                  200  单场/北单比分盘（308 行）
    https://live.500.com/detail.php?fid=<fid>&r=1  200  该场直播子页
    https://live.500.com/jczq.php                  301  只有跳转，无正文
    https://odds.500.com/fenxi/yazhi-<fid>.shtml   200  亚指对比（公司级 + 平均值行）
    https://odds.500.com/fenxi/ouzhi-<fid>.shtml   200  百家欧指（公司级 + 平均值行）
    https://odds.500.com/fenxi/rangqiu-<fid>.shtml 200  让球指数（公司级）
    https://odds.500.com/fenxi/daxiao-<fid>.shtml  200  大小对比（公司级 + 平均值行）
    https://odds.500.com/fenxi/bifen-<fid>.shtml   200  比分指数：**只有**进球指数(0~7+)与半全场，没有逐比分波胆
    https://odds.500.com/fenxi/yingkui-<fid>.shtml 404  盈利指数页已不存在
    https://odds.500.com/fenxi/history.php?MatchID=<id>  404  历史页已不存在
    https://trade.500.com/jczq/index.php?playid=271&g=2&date=<YYYY-MM-DD>
                                                   200  竞彩官方 31 项比分盘（逐项 SP）

两条必须记住的实测事实：

1. **`odds.500.com` 需要一个 Referer 才给正文。** 不带 Referer 的请求稳定返回一个
   988 字节的 EdgeOne bot challenge 页（HTTP 200，正文只有 `EO_Bot_Ssid` 脚本）。
   带同站 Referer（`https://odds.500.com/fenxi/...` 或 `https://live.500.com/`）就返回
   179656 字节的真实页面。这不是 UA / Accept / Accept-Language 的问题，逐个组合都试过。
   `scrape_500_fenxi` 因此把 Referer 一起下发，并把「拿到的是挑战页」单独判成一类失败
   （`stage='bot_challenge'`），不当作「页面结构变了」。

2. **500 没有 25/26 项波胆盘。** `bifen-<fid>.shtml` 是「进球指数对比 + 半全场」，
   没有逐比分赔率；`fenxi1/inc/ajax.php?t=bodan` 返回 `[]`。500 真正给出的是
   亚盘 / 欧指 / 让球 / 大小球 四类公司级盘口（含平均值行），以及竞彩官方 31 项比分盘。
   所以兜底补的是**盘口线**与**竞彩口径的比分赔率**，术语上必须标「竞彩」，绝不能
   把 trade 页那 31 项说成「市场」。

3. **500 会限流。** 同一出口连抓六、七张页时，会返回一张 HTTP 200、约 124KB、
   正文只有 `<script>alert("checking...")</script>` 的中间页（整张 `datatb` 不存在）。
   这不是「没数据」也不是「改版」：解析器把它单列成 `rate_limited_interstitial`，
   `scrape_500_fenxi` 隔 `FENXI_PACE_SECONDS` 重试**一次**，仍失败就如实上报。

4. **trade 页是混编编码。** 正文 gb2312，中段却嵌了一段 UTF-8 的 JSON 键，
   整页严格 `gb18030` 会在 offset 112645 抛错。`decode_500_html` 因此按「谁解出的
   中文更多」在两个候选里选，不用任何一个编码硬解。

`ODDS_TABS_UNAVAILABLE` 只列真的取不到的页（盈亏、历史同赔），可达的四张盘口与
trade 比分页都在 `ODDS_TABS_REACHABLE` 里，两者合起来才是完整清单。

join key：盘面行上的 `order="5001"` 就是澳客 `oddsData` 的键（同一条 `<tr>` 上
还有 `fid`）。本模块只负责把 `order` 规范成 `str(int(x))` 并原样交出，不做匹配。
"""
from __future__ import annotations

import re
import socket
import time
from typing import Any
from urllib.parse import urlparse, urlunparse

from okooo_mobile_cs import _fetch_detail, _num_of, decode_okooo_html

BOARD_URL = 'https://live.500.com/'
ZQDC_URL = 'https://live.500.com/zqdc.php'
DETAIL_URL = 'https://live.500.com/detail.php?fid={fid}&r=1'
FENXI_URL = 'https://odds.500.com/fenxi/{tab}-{fid}.shtml'
TRADE_BF_URL = 'https://trade.500.com/jczq/index.php'

SOURCE_REACHABILITY: tuple[dict[str, Any], ...] = (
    {'url': BOARD_URL, 'status': 200, 'bytes': 129069, 'content': '竞彩比分盘 39 场', 'ok': True},
    {'url': ZQDC_URL, 'status': 200, 'bytes': 700459, 'content': '单场比分盘 308 行', 'ok': True},
    {'url': DETAIL_URL, 'status': 200, 'bytes': 17917, 'content': '该场直播子页', 'ok': True},
    {'url': 'https://live.500.com/jczq.php', 'status': 301, 'bytes': 3,
     'content': '只有 301 跳转，无正文', 'ok': False},
    {'url': FENXI_URL.format(tab='yazhi', fid='<fid>'), 'status': 200, 'bytes': 179656,
     'content': '亚指对比 16 家公司 + 平均值行（需 Referer）', 'ok': True},
    {'url': FENXI_URL.format(tab='ouzhi', fid='<fid>'), 'status': 200, 'bytes': 266862,
     'content': '百家欧指 57 家公司 + 平均值行（需 Referer）', 'ok': True},
    {'url': FENXI_URL.format(tab='rangqiu', fid='<fid>'), 'status': 200, 'bytes': 189041,
     'content': '让球指数 13 家公司（需 Referer）', 'ok': True},
    {'url': FENXI_URL.format(tab='daxiao', fid='<fid>'), 'status': 200, 'bytes': 181588,
     'content': '大小对比 17 家公司 + 平均值行（需 Referer）', 'ok': True},
    {'url': FENXI_URL.format(tab='bifen', fid='<fid>'), 'status': 200, 'bytes': 145772,
     'content': '比分指数只有进球指数(0~7+)与半全场，无逐比分波胆（需 Referer）', 'ok': True},
    {'url': TRADE_BF_URL + '?playid=271&g=2&date=<YYYY-MM-DD>', 'status': 200, 'bytes': 149649,
     'content': '竞彩官方 31 项比分盘（逐项 SP）', 'ok': True},
    {'url': FENXI_URL.format(tab='yingkui', fid='<fid>'), 'status': 404, 'bytes': 16,
     'content': '盈利指数页不存在', 'ok': False},
    {'url': 'https://odds.500.com/fenxi/history.php?MatchID=<id>', 'status': 404, 'bytes': 16,
     'content': '历史同赔页不存在', 'ok': False},
)

#: 500 侧可达、且解析器真的会读的四张公司级盘口。顺序即抓取顺序与报告顺序。
ODDS_TABS_REACHABLE: tuple[dict[str, str], ...] = (
    {'tab': 'yazhi', 'label': '亚盘', 'url': FENXI_URL.format(tab='yazhi', fid='{fid}')},
    {'tab': 'daxiao', 'label': '大小球', 'url': FENXI_URL.format(tab='daxiao', fid='{fid}')},
    {'tab': 'ouzhi', 'label': '欧指', 'url': FENXI_URL.format(tab='ouzhi', fid='{fid}')},
    {'tab': 'rangqiu', 'label': '让球', 'url': FENXI_URL.format(tab='rangqiu', fid='{fid}')},
)

# 500 真的取不到的页。**只列取不到的**：可达的四张盘口在 `ODDS_TABS_REACHABLE`。
# 盈亏页与历史同赔页是 404（页面已下线），不是「本机网络不可达」——两者原因不同，
# 文案必须区分，否则读者会去查网络而我方其实什么都没抓错。
ODDS_TABS_UNAVAILABLE: tuple[dict[str, str], ...] = (
    {'tab': '盈亏', 'url': FENXI_URL.format(tab='yingkui', fid='{fid}'), 'reason': 'page_gone_404'},
    {'tab': '历史同赔', 'url': 'https://odds.500.com/fenxi/history.php?MatchID={match_id}',
     'reason': 'page_gone_404'},
    {'tab': '波胆', 'url': FENXI_URL.format(tab='bifen', fid='{fid}') + '（已抓，但该页无逐比分波胆）',
     'reason': 'page_has_no_correct_score_board'},
)

#: 500 需要一个同站 Referer 才给正文，否则回 988 字节的 EdgeOne 挑战页。
FENXI_REFERER = 'https://live.500.com/'

#: 部分解析器把 `odds.500.com` 指到 127.0.0.1（2026-11-29 抓包已记录）。
#: 这时改连 EdgeOne CNAME 的真实地址，Host/SNI 仍用 odds.500.com。
_ODDS500_CNAME = 'odds.500.com.eo.dnse2.com'


def _host_resolves_loopback(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443)
    except OSError:
        return False
    ips = {item[4][0] for item in infos if item and item[4]}
    return bool(ips) and ips <= {'127.0.0.1', '::1'}


def _odds500_edge_ips() -> list[str]:
    try:
        infos = socket.getaddrinfo(_ODDS500_CNAME, 443)
    except OSError:
        return []
    out: list[str] = []
    for item in infos:
        ip = item[4][0] if item and item[4] else ''
        if ip and ip not in out and ip not in {'127.0.0.1', '::1'}:
            out.append(ip)
    return out


def _fetch_odds500_pinned(url: str, *, referer: str, timeout: int = 20) -> dict[str, Any]:
    """`odds.500.com` 被解析到本机回环时，按 CNAME 地址取同一张页。"""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.poolmanager import PoolManager

    parsed = urlparse(url)
    host = (parsed.hostname or '').lower()
    if host != 'odds.500.com':
        return {'ok': False, 'status': 0, 'bytes': 0, 'html': '', 'error': 'not_odds500'}
    ips = _odds500_edge_ips()
    if not ips:
        return {'ok': False, 'status': 0, 'bytes': 0, 'html': '', 'error': 'odds500_cname_unresolved'}

    class _PinnedAdapter(HTTPAdapter):
        def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
            pool_kwargs['server_hostname'] = host
            pool_kwargs['assert_hostname'] = host
            self.poolmanager = PoolManager(
                num_pools=connections, maxsize=maxsize, block=block, **pool_kwargs,
            )

    last_error = 'odds500_pinned_failed'
    for ip in ips[:3]:
        session = requests.Session()
        session.mount('https://', _PinnedAdapter())
        ip_url = urlunparse(parsed._replace(netloc=ip))
        try:
            resp = session.get(
                ip_url,
                headers={
                    'Host': host,
                    'User-Agent': (
                        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                        'AppleWebKit/537.36 (KHTML, like Gecko) '
                        'Chrome/120.0.0.0 Safari/537.36'
                    ),
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    'Accept-Language': 'zh-CN,zh;q=0.9',
                    'Referer': referer,
                },
                timeout=timeout,
                allow_redirects=True,
            )
        except Exception as exc:  # noqa: BLE001 - 换下一个边缘地址
            last_error = f'{type(exc).__name__}: {str(exc)[:100]}'
            continue
        raw = bytes(resp.content or b'')
        html = decode_500_html(raw) if raw else ''
        ok = bool(resp.status_code == 200 and html)
        return {
            'ok': ok,
            'status': int(resp.status_code),
            'bytes': len(raw),
            'html': html,
            'content': raw,
            'error': '' if ok else f'HTTP {resp.status_code}',
            'pinned_ip': ip,
        }
    return {'ok': False, 'status': 0, 'bytes': 0, 'html': '', 'error': last_error}


def _fetch_500_detail(url: str, *, proxies: Any = None, session: Any = None,
                      timeout: int = 20, referer: Any = None) -> dict[str, Any]:
    """500 抓取入口：常规 `_fetch_detail` 失败且 odds 主机落到回环时改走钉扎地址。"""
    page = _fetch_detail(
        url, proxies=proxies, session=session, retries=1, timeout=timeout,
        referer=referer,
    )
    if page.get('ok'):
        return page
    host = (urlparse(url).hostname or '').lower()
    if host == 'odds.500.com' and _host_resolves_loopback(host):
        pinned = _fetch_odds500_pinned(
            url, referer=str(referer or FENXI_REFERER), timeout=timeout,
        )
        if pinned.get('ok'):
            return pinned
        page = dict(page)
        page['error'] = str(page.get('error') or '') + f"; pinned={pinned.get('error')}"
    return page


def normalize_order(value: Any) -> str:
    """竞彩编号规范化。

    `5002` / `'5002'` / `' 05002 '` 必须是同一个键，否则同一场会出两行。
    非纯数字（空、'-'、'None'）返回空串——空串是「没有」，不是 0。
    """
    token = str(value if value is not None else '').strip()
    if not token:
        return ''
    try:
        return str(int(token))
    except (TypeError, ValueError):
        return ''


def _clean(fragment: Any) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', str(fragment or ''))).strip()


def _attr(attrs: str, name: str) -> str:
    found = re.search(rf'{re.escape(name)}="([^"]*)"', attrs or '')
    return found.group(1).strip() if found else ''


def _row_blocks(html: Any) -> list[tuple[str, str, str]]:
    """`[(fid, <tr> 属性, 行内 HTML)]`，按 `id="a<fid>"` 定位每一场。"""
    out: list[tuple[str, str, str]] = []
    for fid, attrs, inner in re.findall(
        r'<tr\s+id="a(\d+)"([^>]*)>([\s\S]*?)</tr>', str(html or ''), re.IGNORECASE,
    ):
        out.append((fid, attrs, inner))
    return out


def _cells(row: str) -> list[str]:
    return re.findall(r'<td[^>]*>([\s\S]*?)</td>', row, re.IGNORECASE)


def parse_board(html: Any, *, source: str = 'live500_board') -> dict[str, Any]:
    """解析 `live.500.com/` 竞彩比分盘（也适用于 `zqdc.php`，列布局一致）。

    真实行（`live500_board_20261127.html`，129069B）：

        <tr id="a1450871" order="5001" status="2" gy="澳超,麦克阿瑟FC,墨尔本城"
            lid="312" fid="1450871" sid="20046" ...>
          <td …><input …/>周五001</td>                          ← 竞彩编号展示
          <td …><a …>澳超</a></td>                               ← 联赛
          <td>第6轮</td><td>11-27 16:40</td><td>&nbsp;</td>      ← 轮次/开赛/状态
          <td …>…麦克阿瑟FC…<span class="sp_sr">(+1)</span></td> ← 主队 + 让球标记
          <td><div class="pk">…class="clt1">2</…data-ao="平手"…class="clt3">0</…></div></td>
          <td …>…墨尔本城…</td>                                  ← 客队
          <td class="red"> - </td>                               ← 半场
          <td class="bf_op">…</td>                               ← 奖金（zqdc 才有数）
          <td class="red">&nbsp;</td>                            ← 结果
          …
        </tr>

    `status="0"` = 未开赛（第 5 列写「未」，比分位为空）；已开赛为其他值。
    因此 `home_score=None` 在未开赛场次上是**正确**结果，不是缺数据。
    """
    rows = _row_blocks(html)
    out: dict[str, Any] = {
        'available': False, 'source': source,
        'match_count': len(rows), 'matches': [], 'stage': 'ok',
        'fid_to_order': {}, 'order_to_fid': {},
        'order_missing': 0, 'joinable': 0,
    }
    if not rows:
        out['stage'] = 'no_match_rows'
        return out
    seen: set[str] = set()
    for fid, attrs, inner in rows:
        cells = _cells(inner)
        if len(cells) < 9:
            continue
        order = normalize_order(_attr(attrs, 'order'))
        if order and order in seen:
            # 同一 order 出现两行只可能是同一场的重复渲染：留第一次，
            # 重复的进 duplicates 供审计，不产生第二行矩阵。
            out.setdefault('duplicates', []).append({'order': order, 'fid': fid})
            continue
        if order:
            seen.add(order)
        else:
            # `zqdc.php` 的行**没有** order 属性（只有序号），这一页无法按竞彩
            # 编号 join。如实计数，不拿序号冒充 order。
            out['order_missing'] += 1
        gy = _attr(attrs, 'gy').split(',')
        yy = _attr(attrs, 'yy').split(',')
        status = _attr(attrs, 'status')
        pk = cells[6] if len(cells) > 6 else ''
        home_score = _clean(re.search(r'class="clt1"[^>]*>([\s\S]*?)</a>', pk).group(1)) \
            if re.search(r'class="clt1"[^>]*>([\s\S]*?)</a>', pk) else ''
        away_score = _clean(re.search(r'class="clt3"[^>]*>([\s\S]*?)</a>', pk).group(1)) \
            if re.search(r'class="clt3"[^>]*>([\s\S]*?)</a>', pk) else ''
        handicap_m = re.search(r'class="fgreen"[^>]*data-ao="([^"]*)"[^>]*data-pb="([^"]*)"', pk)
        if not handicap_m:
            handicap_m = re.search(r'class="fgreen"[^>]*data-pb="([^"]*)"', pk)
        handicap_label = (handicap_m.group(1) if handicap_m else '')
        half_time = _clean(cells[8]) if len(cells) > 8 else ''
        # zqdc.php 的第 10 列是「参考SP值」三个奖金；live/ 盘没有数（&nbsp;）。
        bonus = [
            _num_of(v) for v in re.findall(r'<span[^>]*>\s*([\d.]+)\s*</span>', cells[9])
        ] if len(cells) > 9 else []
        entry = {
            'order': order,
            'fid': fid,
            'local_no': _clean(re.sub(r'<input[^>]*/>', '', cells[0])),
            'league': _clean(cells[1]),
            'round': _clean(cells[2]),
            'kickoff': _clean(cells[3]),
            'status': status,
            'started': status not in ('', '0'),
            'home': _clean(re.sub(r'<span class="(?:gray|sp_rq|sp_sr)">[^<]*</span>', '', cells[5])),
            'away': _clean(re.sub(r'<span class="(?:gray|yellowcard|sp_rq|sp_sr)">[^<]*</span>', '', cells[7])),
            'home_rank': (re.search(r'<span class="gray">\[(\d+)\]</span>', cells[5]) or [None, ''])[1]
            if re.search(r'<span class="gray">\[(\d+)\]</span>', cells[5]) else '',
            'away_rank': (re.search(r'<span class="gray">\[(\d+)\]</span>', cells[7]) or [None, ''])[1]
            if re.search(r'<span class="gray">\[(\d+)\]</span>', cells[7]) else '',
            'home_score': int(home_score) if home_score.isdigit() else None,
            'away_score': int(away_score) if away_score.isdigit() else None,
            'half_time': half_time if half_time not in ('-', '') else '',
            'handicap_label': handicap_label,
            'sp_bonus': [b for b in bonus if b is not None] or [],
            'lid': _attr(attrs, 'lid'),
            'sid': _attr(attrs, 'sid'),
            'gy': gy[1:] if len(gy) > 1 else [],
            'yy': yy[1:] if len(yy) > 1 else [],
            'detail_url': DETAIL_URL.format(fid=fid),
            'source': source,
        }
        out['matches'].append(entry)
        if order:
            out['fid_to_order'][fid] = order
            out['order_to_fid'][order] = fid
    out['joinable'] = len(out['order_to_fid'])
    out['available'] = bool(out['matches'])
    if not out['available']:
        out['stage'] = 'no_parsable_rows'
    return out


PLAYERS_PER_SIDE = 11


def parse_detail(html: Any, *, fid: str = '') -> dict[str, Any]:
    """解析单场直播子页（`detail.php?fid=<fid>&r=1`）。

    真实结构（`live500_detail_1450871_20261127.html`，17447B，gb2312）：

        <title>麦克阿瑟FCVS墨尔本城足球比赛直播…</title>
        <div class="h"><a>2026-11-27 16:40 2026-2027 澳超第6轮</a></div>
        <td class="teamvs"><span class="score">2 - 0</span></td>
        <div class="title">预计首发阵容</div><div class="content">…11 行…</div>
        <div class="title">后备</div><div class="content content2">…</div>
        <div class="title">球队技术统计</div>
          <td width="40">7</td><td …bgcolor="#e4e4e4">射门</td><td width="40">7</td>

    注意：主客两侧的「预计首发阵容/后备」用**同一个** `div.title` 文案，
    各出现两次（先主后客）。所以侧别按出现顺序判定，不按标题判定。
    技术统计只有一组（主/客同处一行），不存在重复计数问题。
    """
    text = str(html or '')
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'fid': str(fid or ''),
        'title': '', 'head': '', 'score': '', 'home': '', 'away': '',
        'lineups': {}, 'stats': {}, 'stat_order': [],
    }
    title_m = re.search(r'<title[^>]*>([\s\S]*?)</title>', text, re.IGNORECASE)
    out['title'] = _clean(title_m.group(1)) if title_m else ''
    head_m = re.search(r'<div class="h">([\s\S]*?)</div>', text)
    out['head'] = _clean(head_m.group(1)) if head_m else ''
    score_m = re.search(r'<span class="score">([^<]*)</span>', text)
    out['score'] = _clean(score_m.group(1)) if score_m else ''
    names = re.findall(r'<h2 class="team_title"><a[^>]*>([^<]*)</a></h2>', text)
    if len(names) >= 2:
        out['home'], out['away'] = names[0].strip(), names[1].strip()

    # 首发/后备：按标题出现顺序配对，主队先。标题拿不到名字就用序号命名，
    # 绝不把客队的名单写成主队的。
    sides = ('home', 'away')
    blocks = list(re.finditer(
        r'<div class="title">\s*(预计首发阵容|后备)\s*</div>\s*<div class="content[^"]*">([\s\S]*?)</div>',
        text,
    ))
    starters: dict[str, list[str]] = {'home': [], 'away': []}
    subs: dict[str, list[str]] = {'home': [], 'away': []}
    side_index = 0
    last_kind = ''
    for match in blocks:
        kind = 'starters' if match.group(1) == '预计首发阵容' else 'subs'
        if kind == 'starters' and last_kind == 'subs':
            side_index = min(side_index + 1, 1)
        side = sides[side_index]
        players = [
            _clean(re.sub(r'<td[^>]*>\s*</td>', '', row))
            for row in re.findall(r'<tr>([\s\S]*?)</tr>', match.group(2), re.IGNORECASE)
        ]
        players = [p for p in players if p and p != '&nbsp;']
        (starters if kind == 'starters' else subs)[side] = players
        last_kind = kind
    out['lineups'] = {
        'starters': starters, 'subs': subs,
        'starters_count': {s: len(starters[s]) for s in sides},
        'expected_starters': PLAYERS_PER_SIDE,
        'starters_complete': all(len(starters[s]) == PLAYERS_PER_SIDE for s in sides),
    }

    for home_v, label, away_v in re.findall(
        r'<td width="40" align="center">([^<]*)</td>\s*'
        r'<td height="33" align="center" bgcolor="#e4e4e4">([^<]*)</td>\s*'
        r'<td width="40" align="center">([^<]*)</td>',
        text,
    ):
        key = label.strip()
        if not key or key in out['stats']:
            continue
        out['stats'][key] = {'home': _num_of(home_v), 'away': _num_of(away_v),
                             'home_text': home_v.strip(), 'away_text': away_v.strip()}
        out['stat_order'].append(key)
    out['available'] = bool(out['stats'] or out['lineups']['starters']['home'] or out['score'])
    if not out['available']:
        out['stage'] = 'no_detail_blocks'
    return out


def scrape_500_board(
    *, html: Any = None, url: str = BOARD_URL, proxies: Any = None, session: Any = None,
    source: str = 'live500_board',
) -> dict[str, Any]:
    """抓一个 500 比分盘并解析。抓不到时如实例外抛，`report` 里带 URL/状态/字节。

    `report.elapsed_ms` 是这次真实往返的耗时：盘面在阶段1 挡在每场比赛之前，
    所以这个数必须能从日志里读出来，而不是只在压测时量过。
    """
    page: dict[str, Any] = {}
    started = time.perf_counter()
    if html is None:
        page = _fetch_detail(url, proxies=proxies, session=session, retries=1, timeout=20)
        if not page.get('ok'):
            return {
                'available': False, 'source': source, 'stage': 'fetch_failed',
                'match_count': 0, 'matches': [], 'fid_to_order': {}, 'order_to_fid': {},
                'elapsed_ms': int((time.perf_counter() - started) * 1000),
                'report': {'url': url, 'status': int(page.get('status') or 0),
                           'bytes': int(page.get('bytes') or 0),
                           'elapsed_ms': int((time.perf_counter() - started) * 1000),
                           'error': str(page.get('error') or '')},
            }
        html = page.get('html')
    parsed = parse_board(html, source=source)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    parsed['report'] = {
        'url': url,
        'status': int(page.get('status') or 0),
        'bytes': int(page.get('bytes') or 0) or len(str(html).encode('utf-8', 'ignore')),
        'elapsed_ms': elapsed_ms,
        'title': str(page.get('title') or ''),
    }
    # 顶层也放一份：只放在 `report` 里时，任何按顶层键读返回值的调用方都会
    # 拿到 None（真实发生过）。两处同源同值，不存在漂移。
    parsed['elapsed_ms'] = elapsed_ms
    return parsed


def scrape_500_detail(fid: Any, *, html: Any = None, proxies: Any = None,
                      session: Any = None) -> dict[str, Any]:
    """抓并解析某一场的 `detail.php`。`fid` 必须是 500 的 fid，不是澳客 MatchID。"""
    key = str(fid or '').strip()
    url = DETAIL_URL.format(fid=key)
    if not key:
        return {'available': False, 'stage': 'no_fid', 'fid': '', 'report': {'url': url}}
    page: dict[str, Any] = {}
    if html is None:
        page = _fetch_detail(url, proxies=proxies, session=session, retries=1, timeout=20)
        if not page.get('ok'):
            return {'available': False, 'stage': 'fetch_failed', 'fid': key,
                    'report': {'url': url, 'status': int(page.get('status') or 0),
                               'bytes': int(page.get('bytes') or 0),
                               'error': str(page.get('error') or '')}}
        html = page.get('html')
    parsed = parse_detail(html, fid=key)
    parsed['report'] = {
        'url': url,
        'status': int(page.get('status') or 0),
        'bytes': int(page.get('bytes') or 0) or len(str(html).encode('utf-8', 'ignore')),
        'title': str(page.get('title') or parsed.get('title') or ''),
    }
    return parsed


def decode_500_html(raw: Any) -> str:
    """500 页面是 gb2312（meta 声明），但**有页面是混编的**。

    实测（`odds500_trade_jczq_bf_271_20261127.html`，149649B）：正文是 gb2312，
    中段却嵌了一段 UTF-8 的 JSON 键（`'2\\xe4\\xb8\\xb21'` 之类）。整页严格
    `gb18030` 在 offset 112645 抛 `UnicodeDecodeError`，而退回 `utf-8`+replace
    会把**所有中文**（包括 `data-matchnum="周五002"`）解成 `����`。

    所以顺序是：先 `decode_okooo_html`（它按 meta charset 解、对 gb2312/gbk 映射到
    gb18030 超集、并反转义 `\\uXXXX`）；它给出的文本**不带替换符**就用它。
    严格解码失败时用 `gb18030` + `replace` 兜底：gb2312 部分（也就是我们真正要读的
    中文）全对，只有那段 UTF-8 的 JSON 键会变成替换符——而那些键本来也不读。
    """
    text = decode_okooo_html(raw)
    if '\ufffd' not in text:
        return text
    data = bytes(raw or b'') if not isinstance(raw, str) else b''
    if not data:
        return text
    fallback = data.decode('gb18030', 'replace')
    # 谁解出的中文更多就用谁：这是唯一不靠猜的判据（两边的 ASCII 部分一样长）。
    def _cjk(value: str) -> int:
        return sum(1 for ch in value if '\u4e00' <= ch <= '\u9fff')

    return fallback if _cjk(fallback) >= _cjk(text) else text


# --------------------------------------------------------------------------- #
# odds.500.com 四张公司级盘口 + 竞彩官方 31 项比分盘
#
# 这一节是「澳客抓不到时由 500 补缺」唯一的数据源。解析器全部是纯函数：
# 只吃 HTML 字符串，不联网、不读文件、不抛异常（结构不符就如实返回 stage）。
# --------------------------------------------------------------------------- #

#: EdgeOne 挑战页的特征串。见到它就是「被拦」，不是「页面改版」。
_BOT_CHALLENGE_MARKERS = ('EO_Bot_Ssid', '_0x649a', 'function a(a){')

#: 限流/风控中间页。实测（2026-11-29，同一轮第六次抓 `odds.500.com`）：
#: `rangqiu-1430592.shtml` 返回 124267B、HTTP 200，但正文末尾是
#: `<script>alert("checking...")</script>`，整张 `datatb` 不存在。
#: 这不是「本场没数据」，也不是「页面改版」——是同一个出口请求太快被要求复查。
#: 两者处置完全不同：前者该报「无盘口」，后者该报「被限流，稍后重试」。
_INTERSTITIAL_MARKERS = ('alert("checking', "alert('checking", 'checking...')


def is_interstitial(html: Any) -> bool:
    """这次拿到的是不是 500 的「checking...」限流中间页。"""
    text = str(html or '')
    if not text:
        return False
    if 'id="datatb"' in text:
        return False
    return any(marker in text for marker in _INTERSTITIAL_MARKERS)


def is_bot_challenge(html: Any) -> bool:
    """这次拿到的是不是 500 的 EdgeOne 挑战页（988 字节，只有一段脚本）。"""
    text = str(html or '')
    if not text:
        return False
    if len(text) > 20000:
        # 真页面最小的也有 49KB；挑战页 988 字节。长度本身就是判据之一，
        # 但只用它否掉大页面，绝不用它去肯定。
        return False
    return any(marker in text for marker in _BOT_CHALLENGE_MARKERS)


def _strip_tags(fragment: Any) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', str(fragment or ''))).strip()


def _num_or_none(text: Any) -> float | None:
    """页面上一个数字格 → float。`-` / `&nbsp;` / 空 → None（不是 0）。"""
    raw = _strip_tags(text).replace('\u00a0', ' ').strip()
    if not raw:
        return None
    m = re.search(r'-?\d+(?:\.\d+)?', raw)
    if not m:
        return None
    try:
        return float(m.group(0))
    except (TypeError, ValueError, OverflowError):
        return None


def _table_block(html: Any, table_id: str) -> str:
    """取出 `<table ... id="<table_id>">` 的**整段**（含嵌套表）。

    不能用 `find('</table>')` 截断：`datatb` 的每个公司行里都嵌着一两张小表
    （`class="pl_table_data"`），第一个 `</table>` 落在第一个单元格内部，
    截出来的块只有表头。这里按 `<table`/`</table>` 的嵌套深度找真正的收尾标签。

    `table_id` 可能挂在外层 `<div class="table_btm" id="table_btm">` 上
    （亚盘/大小球的平均值行就是这样），此时要取它的**下一个** `<table>`；
    直接 `rfind('<table')` 会拿到页头那张表，切出来一行「平均值」都没有。
    """
    text = str(html or '')
    start = text.find(f'id="{table_id}"')
    if start < 0:
        return ''
    tag_open = text.rfind('<', 0, start)
    if tag_open >= 0 and text[tag_open: tag_open + 6].lower() == '<table':
        open_at = tag_open
    else:
        open_at = text.find('<table', start)
        if open_at < 0:
            return ''
    depth = 0
    for m in re.finditer(r'<(/?)table\b', text[open_at:], re.IGNORECASE):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return text[open_at: open_at + m.end()]
    return text[open_at:]


def _row_blocks_in(block: Any) -> list[tuple[str, str]]:
    """把一段表格 HTML 按**顶层** `<tr>` 切片，返回 `[(属性, 内文)]`。

    嵌套表（公司行里的 `pl_table_data`）里的 `<tr>` 属于单元格内部，不是本表的行。
    传入的 `block` 就是外层 `<table>` 本身，所以**外层表的行处在深度 1**：
    深度 1 的 `<tr>` 才是行，深度 ≥2 的全是单元格里的小表。
    """
    text = str(block or '')
    rows: list[tuple[str, str]] = []
    depth = 0
    row_start = -1
    row_attrs = ''
    for m in re.finditer(r'<(/?)table\b|<tr\b([^>]*)>|</tr>', text, re.IGNORECASE):
        token = m.group(0).lower()
        if token.startswith('<table'):
            depth += 1
        elif token.startswith('</table'):
            depth -= 1
        elif depth == 1 and token.startswith('<tr'):
            row_start = m.end()
            row_attrs = m.group(2) or ''
        elif depth == 1 and token == '</tr>' and row_start >= 0:
            rows.append((row_attrs, text[row_start:m.start()]))
            row_start = -1
    return rows


def _table_rows(html: Any, table_id: str) -> list[tuple[str, str]]:
    """`id="<table_id>"` 那张表的顶层行。"""
    return _row_blocks_in(_table_block(html, table_id))


def _avg_footer_row(html: Any) -> list[str]:
    """`table_btm` 里「平均值」那一行的 `<tr>` 属性 + 内文（初盘/即时各一格的容器）。"""
    block = _table_block(html, 'table_btm')
    if not block:
        return []
    for attrs, inner in _row_blocks_in(block):
        if '平均值' in inner:
            return [attrs, inner]
    return []


def _pl_groups(html_fragment: Any, *, line_from_ref: bool = True) -> list[dict[str, Any]]:
    """把一段 HTML 里的每个 `class="pl_table_data"` 小表读成三元组。

    页面结构（实测，亚盘/大小球同一套壳子）：

        <table cellspacing="0" cellpadding="0" class="pl_table_data">
          <tbody><tr>
            <td width="58" row="1" class="ying">0.830↑</td>
            <td row="1" ref="-0.250">平手/半球</td>
            <td width="58" row="1" class="ping">0.750↓</td>
            <td width="40"><span class="tb_tdul_more"></span></td>
          </tr></tbody>
        </table>

    `ref` 是**归一化后的盘口线**（`-0.250` = 主让 0.25），比中文盘口名可靠：
    「受半球」写作 `ref="0.500"` 且文字带「受」前缀，而「半球」是 `ref="-0.500"`。
    两者不能靠文字前缀猜，必须优先用 `ref`。

    **但 `table_btm` 的平均值行没有 `ref`**（实测）：盘口格只写 `-0.250` 纯数字。
    这时用 `okooo_mobile_cs.ah_text_to_line` 解析——同一个含义全仓只有一份实现，
    绝不在本模块另写一套中文盘口解析。欧指页的小表三格都是赔率、没有盘口格，
    所以「没有盘口线但有 ≥3 个数字」也返回（`line=None`），否则 57 家会被判成 0 家。
    """
    out: list[dict[str, Any]] = []
    for inner in re.findall(
        r'<table[^>]*class="pl_table_data"[^>]*>([\s\S]*?)</table>', str(html_fragment or ''), re.IGNORECASE,
    ):
        cells = re.findall(r'<td([^>]*)>([\s\S]*?)</td>', inner, re.IGNORECASE)
        if len(cells) < 3:
            continue
        values: list[float | None] = []
        line: float | None = None
        line_text = ''
        middle_text = ''
        for index, (attrs, cell) in enumerate(cells):
            ref_m = re.search(r'ref="(-?\d+(?:\.\d+)?)"', attrs)
            if ref_m:
                try:
                    line = float(ref_m.group(1))
                except (TypeError, ValueError, OverflowError):
                    line = None
                line_text = _strip_tags(cell)
                continue
            value = _num_or_none(cell)
            if value is not None:
                values.append(value)
            if index == 1:
                middle_text = _strip_tags(cell)
        if line is None and line_from_ref and len(values) >= 3 and len(cells) >= 4:
            # 平均值行：三格是 水 / 盘 / 水，中间格就是盘口本身。
            middle_value = _num_or_none(cells[1][1])
            if middle_value is not None:
                line = middle_value
                line_text = middle_text
                values = [v for v in values if v != middle_value][:2]
        if line is None and len(values) < 3:
            continue
        if line is not None and not line_text:
            line_text = middle_text
        out.append({
            'line': line,
            'line_text': line_text,
            'left': values[0] if values else None,
            'right': values[1] if len(values) > 1 else None,
            'values': values,
        })
    return out


def _footer_groups(html_fragment: Any) -> list[dict[str, Any]]:
    """`table_btm` 平均值行的两组小表（即时 / 初始）。

    这三格是 `水 / 盘 / 水`，中间格**没有 `ref`**（实测：亚盘写 `-0.250`，
    大小球写 `3.25`），所以不能走 `_pl_groups` 的「有 ref 才算盘口」判定。
    只在 `table_btm` 这条路用这个函数，公司行仍走 `_pl_groups`。
    """
    out: list[dict[str, Any]] = []
    for inner in re.findall(
        r'<table[^>]*class="pl_table_data"[^>]*>([\s\S]*?)</table>', str(html_fragment or ''), re.IGNORECASE,
    ):
        cells = re.findall(r'<td([^>]*)>([\s\S]*?)</td>', inner, re.IGNORECASE)
        if len(cells) < 3:
            continue
        left = _num_or_none(cells[0][1])
        line = _num_or_none(cells[1][1])
        right = _num_or_none(cells[2][1])
        if line is None:
            continue
        out.append({
            'line': line,
            'line_text': _strip_tags(cells[1][1]),
            'left': left,
            'right': right,
            'values': [left, right],
        })
    return out


def _company_rows(html: Any, table_id: str = 'datatb') -> list[dict[str, Any]]:
    """`datatb` 里的公司行：公司名 + 即时盘 + 初始盘。

    公司名有两种写法（实测两份抓包都有）：公司单元格里 `<a href=... title="威***">`
    （href 是 `odds.500.com/yazhi.php?cid=293`），或者**只有 `title` 属性**、
    不带 `<a>`（`<td class="tb_plgs" row="1" title="B*****">`）。只认第一种时，
    第二种公司的 `company` 会是空串；名字丢了不影响数值，但报告里「哪家公司」
    就无从指认，所以两种都取。
    """
    rows: list[dict[str, Any]] = []
    for attrs, inner in _table_rows(html, table_id):
        if 'class="tr' not in attrs.replace('\u00a0', ' '):
            continue
        m_cid = re.search(r'id="(\d+)"', attrs)
        groups = _pl_groups(inner)
        if not groups:
            continue
        name_m = re.search(r'class="tb_plgs"[^>]*title="([^"]*)"', inner) \
            or re.search(r'<a[^>]*title="([^"]*)"', inner) \
            or re.search(r'title="([^"]*)"', inner)
        rows.append({
            'cid': m_cid.group(1) if m_cid else '',
            'company': _strip_tags(name_m.group(1)) if name_m else '',
            'live': groups[0] if groups else {},
            'opening': groups[1] if len(groups) > 1 else {},
        })
    return rows

def parse_500_asian(html: Any) -> dict[str, Any]:
    """亚指对比页。返回平均值行（即时/初始）+ 公司行。

    平均值行在 `table_btm` 里，**不在** `datatb` 里——实测两份亚指抓包的
    `datatb` 都只有公司行，`table_btm` 才有「平均值 / 最高值 / 最低值」三行。
    所以这里两处都找：先 `datatb` 的公司行，再 `table_btm` 的平均值行。
    """
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'book': '亚盘',
        'live_line': None, 'live_line_text': '', 'live_home_water': None, 'live_away_water': None,
        'opening_line': None, 'opening_line_text': '', 'opening_home_water': None,
        'opening_away_water': None, 'companies': [], 'company_count': 0,
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    footer = _avg_footer_row(html)
    if footer:
        groups = _footer_groups(footer[1])
        live = groups[0] if groups else {}
        opening = groups[1] if len(groups) > 1 else {}
        out.update({
            'live_line': live.get('line'), 'live_line_text': live.get('line_text') or '',
            'live_home_water': live.get('left'), 'live_away_water': live.get('right'),
            'opening_line': opening.get('line'),
            'opening_line_text': opening.get('line_text') or '',
            'opening_home_water': opening.get('left'),
            'opening_away_water': opening.get('right'),
        })
    out['companies'] = _company_rows(html)
    out['company_count'] = len(out['companies'])
    out['available'] = bool(out['live_line'] is not None or out['company_count'])
    if not out['available']:
        # 平均值行和公司行同时为空：页面结构变了（或本场无数据）。两者必须能分开。
        out['stage'] = 'no_parsable_rows' if 'id="datatb"' not in str(html or '') else 'no_data_rows'
    return out


def parse_500_ou(html: Any) -> dict[str, Any]:
    """大小对比页。结构与亚指页同构，只是盘口语义是「总进球线」。"""
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'book': '大小球',
        'live_line': None, 'live_over_water': None, 'live_under_water': None,
        'opening_line': None, 'opening_over_water': None, 'opening_under_water': None,
        'companies': [], 'company_count': 0,
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    footer = _avg_footer_row(html)
    if footer:
        groups = _footer_groups(footer[1])
        live = groups[0] if groups else {}
        opening = groups[1] if len(groups) > 1 else {}
        out.update({
            'live_line': live.get('line'), 'live_over_water': live.get('left'),
            'live_under_water': live.get('right'),
            'opening_line': opening.get('line'), 'opening_over_water': opening.get('left'),
            'opening_under_water': opening.get('right'),
        })
    out['companies'] = _company_rows(html)
    out['company_count'] = len(out['companies'])
    out['available'] = bool(out['live_line'] is not None or out['company_count'])
    if not out['available']:
        out['stage'] = 'no_parsable_rows' if 'id="datatb"' not in str(html or '') else 'no_data_rows'
    return out


def parse_500_euro(html: Any) -> dict[str, Any]:
    """百家欧指页。平均值行的 id 是固定的一串（`avwinj2` 等），比位置可靠。"""
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'book': '欧指',
        'home': None, 'draw': None, 'away': None,
        'opening_home': None, 'opening_draw': None, 'opening_away': None,
        'return_rate': None, 'company_count': 0,
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    text = str(html or '')

    def _by_id(tag_id: str) -> float | None:
        m = re.search(rf'id="{tag_id}"[^>]*>\s*(-?\d+(?:\.\d+)?)', text)
        return float(m.group(1)) if m else None

    out['home'] = _by_id('avwinj2')
    out['draw'] = _by_id('avdrawj2')
    out['away'] = _by_id('avlostj2')
    out['opening_home'] = _by_id('avwinc2')
    out['opening_draw'] = _by_id('avdrawc2')
    out['opening_away'] = _by_id('avlostc2')
    out['return_rate'] = _by_id('avpaylj2')
    out['company_count'] = len(_company_rows(html))
    out['available'] = bool(
        out['home'] is not None and out['draw'] is not None and out['away'] is not None
    ) or bool(out['company_count'])
    if not out['available']:
        out['stage'] = 'no_parsable_rows' if 'id="datatb"' not in text else 'no_data_rows'
    return out


def parse_500_handicap(html: Any) -> dict[str, Any]:
    """让球指数页。没有平均值行，只能取公司行的即时三赔。

    `handicapline` 是行属性（`-1` = 主让 1），页面说明明确写着
    「负数为主队让球，正数为客队让球」——与亚盘 `ref` 同一套符号。
    """
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'book': '让球',
        'companies': [], 'company_count': 0, 'line_mode': None, 'line_mode_count': 0,
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    rows: list[dict[str, Any]] = []
    for attrs, inner in _table_rows(html, 'datatb'):
        m_line = re.search(r'handicapline="(-?\d+(?:\.\d+)?)"', attrs)
        m_cid = re.search(r'id="(\d+)"', attrs)
        name_m = re.search(r'class="tb_plgs"[^>]*title="([^"]*)"', inner) \
            or re.search(r'<a[^>]*title="([^"]*)"', inner) \
            or re.search(r'title="([^"]*)"', inner)
        groups = _pl_groups(inner)
        odds = []
        for cell in re.findall(r'<td[^>]*>\s*(\d+(?:\.\d+)?)\s*</td>', inner):
            try:
                odds.append(float(cell))
            except (TypeError, ValueError, OverflowError):
                continue
        line = float(m_line.group(1)) if m_line else (groups[0].get('line') if groups else None)
        if line is None or len(odds) < 3:
            # 让球一行必须是「盘口线 + 胜/平/负三赔」。少任何一样就不是一行盘口，
            # 宁可整行不要，也不能拿两个数字凑一行——那会让 available 变成假真相。
            continue
        rows.append({
            'cid': m_cid.group(1) if m_cid else '',
            'company': _strip_tags(name_m.group(1)) if name_m else '',
            'line': line,
            'live': groups[0] if groups else {},
            'opening': groups[1] if len(groups) > 1 else {},
            'odds': odds[:3],
        })
    out['companies'] = rows
    out['company_count'] = len(rows)
    # 众数盘口线：让球盘没有「平均值」行，取公司行里出现最多的那条线。
    counts: dict[float, int] = {}
    for row in rows:
        line = row.get('line')
        if line is None:
            continue
        counts[line] = counts.get(line, 0) + 1
    if counts:
        mode = max(counts.items(), key=lambda kv: (kv[1], -abs(kv[0])))
        out['line_mode'], out['line_mode_count'] = mode[0], mode[1]
    out['available'] = bool(rows)
    if not out['available']:
        out['stage'] = 'no_parsable_rows' if 'id="datatb"' not in str(html or '') else 'no_data_rows'
    return out


#: 竞彩官方 31 项的显示顺序（与 `blade_deepseek_pipeline.JCZQ_ODDS_ORDER` 同一份，
#: 但这里不 import 那个模块：live500_board 被它依赖，反向依赖会成环）。
JC31_ORDER: tuple[str, ...] = (
    '1:0', '2:0', '2:1', '3:0', '3:1', '3:2', '4:0', '4:1', '4:2', '5:0', '5:1', '5:2', '胜其它',
    '0:0', '1:1', '2:2', '3:3', '平其它',
    '0:1', '0:2', '1:2', '0:3', '1:3', '2:3', '0:4', '1:4', '2:4', '0:5', '1:5', '2:5', '负其它',
)

JC31_COUNT = 31


def parse_500_jc31_scores(html: Any, fid: Any = None) -> dict[str, Any]:
    """trade.500.com playid=271 的竞彩官方 31 项比分赔率。

    真实结构（`odds500_trade_jczq_bf_271_20261127.html`，149649B，gb2312）：

        <tr class="bet-tb-tr bet-tb-end" data-fixtureid="1430592" ...
            data-matchnum="周五002" data-homesxname="海登海姆" data-awaysxname="纽伦堡">
          ...
          <table class="bet-more-tb"> ... <p class="sbetbtn" data-type="bf"
                                       data-value="1:0" data-sp="9.50">1:0<i>9.50</i></p> ...

    **这是竞彩盘，不是市场盘。** 31 项含胜其它/平其它/负其它三个桶，单队 5 球封顶
    （5:0/5:1/5:2 独立成格）。报告文案必须写「竞彩」，不得写成「市场」或「波胆」。
    """
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'source': 'trade_500_jczq_bf',
        'book': '竞彩', 'fid': str(fid or ''), 'odds': {}, 'count': 0,
        'matchnum': '', 'home': '', 'away': '', 'extra_keys': [],
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    text = str(html or '')
    blocks = re.split(r'(?=<tr[^>]*class="bet-tb-tr[^"]*"[^>]*data-fixtureid=)', text)
    target = ''
    for block in blocks:
        m_fid = re.search(r'data-fixtureid="(\d+)"', block)
        if not m_fid:
            continue
        if fid and m_fid.group(1) != str(fid):
            continue
        target = block
        out['fid'] = m_fid.group(1)
        for key, attr in (('matchnum', 'data-matchnum'), ('home', 'data-homesxname'),
                          ('away', 'data-awaysxname')):
            found = re.search(rf'{attr}="([^"]*)"', block)
            if found:
                out[key] = found.group(1).strip()
        break
    if not target:
        out['stage'] = 'fixture_row_missing'
        return out
    odds: dict[str, float] = {}
    extra: list[str] = []
    for value, sp in re.findall(
        r'data-type="bf"\s+data-value="([^"]*)"\s+data-sp="([^"]*)"', target,
    ):
        key = str(value).strip()
        try:
            price = float(sp)
        except (TypeError, ValueError, OverflowError):
            continue
        if price <= 1.0:
            continue
        if key in JC31_ORDER:
            odds[key] = price
        else:
            extra.append(key)
    out['odds'] = odds
    out['count'] = len(odds)
    out['extra_keys'] = extra
    out['available'] = bool(odds)
    if not odds:
        out['stage'] = 'no_score_odds_in_row'
    elif len(odds) < JC31_COUNT:
        # 不足 31 项是**如实**的（可能停售/部分玩法未开），不是解析失败。
        out['stage'] = f'incomplete_{len(odds)}_of_{JC31_COUNT}'
    return out


def parse_500_goal_trend(html: Any) -> dict[str, Any]:
    """`bifen-<fid>.shtml` 的「进球指数对比」表（0球~7+球，含竞彩**行与足球**行）。

    这张表**不是**比分盘：它按总进球数给赔率。500 侧没有逐比分波胆，
    这里如实只交出总进球列，`correct_score_available=False` 写死。
    """
    out: dict[str, Any] = {
        'available': False, 'stage': 'ok', 'book': '总进球',
        'columns': ('0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+球'),
        'rows': {}, 'correct_score_available': False,
    }
    if is_bot_challenge(html):
        out['stage'] = 'bot_challenge'
        return out
    if is_interstitial(html):
        out['stage'] = 'rate_limited_interstitial'
        return out
    text = str(html or '')
    start = text.find('id="bifen-jqs"')
    if start < 0:
        out['stage'] = 'goal_block_missing'
        return out
    end = text.find('id="bifen-bqc"', start)
    block = text[start: end if end > 0 else len(text)]
    for row in re.findall(r'<tr class="tr[12]">([\s\S]*?)</tr>', block, re.IGNORECASE):
        name_m = re.search(r'<td class="tb_plgs"><p>([^<]*)</p>', row)
        values = [
            _num_or_none(cell)
            for cell in re.findall(r'<td[^>]*>\s*([\d.]+)\s*</td>', row)
        ]
        if not name_m:
            continue
        name = _strip_tags(name_m.group(1))
        if len(values) < 8:
            continue
        out['rows'][name] = dict(zip(out['columns'], values[:8]))
    out['available'] = bool(out['rows'])
    if not out['available']:
        out['stage'] = 'no_goal_rows'
    return out


#: 两次 500 请求之间的最小间隔（秒）。实测同一出口连续抓六七张页会触发限流，
#: 隔开就不会。这个值是保守的实测值，不是拍的。
FENXI_PACE_SECONDS = 0.6


def _pace() -> None:
    time.sleep(FENXI_PACE_SECONDS)


def _once_ok(page: Any) -> bool:
    return isinstance(page, dict) and bool(page.get('ok')) and bool(page.get('html'))


def scrape_500_fenxi(
    fid: Any, *, proxies: Any = None, session: Any = None,
    fetch: Any = None, trade_date: str = '', trade_dates: Any = None,
) -> dict[str, Any]:
    """抓一场比赛的全部 500 盘口并解析。澳客抓不到时由这里补缺。

    参数
    ----
    fid          500 的场次号（`odds.500.com/fenxi/...-<fid>.shtml` 里那个数）。
    fetch        注入点：`fetch(url) -> {'ok','status','bytes','html','error'}`。
                 默认 `_fetch_detail`，**带 Referer**（不带就被 EdgeOne 挑战页挡掉）。
    trade_dates  竞彩比分页要试的日期列表。500 的 trade 页是按日期分页的，
                 同一场在开球日与前一天都可能出现，所以按顺序试到命中为止。

    每个盘口独立成败：亚盘抓不到不影响大小球。返回里逐项记 `stage`，
    `available` 只在**真的拿到盘口线**时为真，绝不用占位值凑。
    """
    key = str(fid or '').strip()
    out: dict[str, Any] = {
        'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
        'fixture_id_500': key, 'stage': 'ok' if key else 'no_fid',
        'books': {}, 'book_stages': {}, 'pages': {}, 'elapsed_ms': 0,
        'ah_line': None, 'ou_line': None, 'euro_1x2': {},
        'ah_home_water': None, 'ah_away_water': None,
        'ou_over_water': None, 'ou_under_water': None,
        'jc_score_odds': {}, 'jc_score_count': 0, 'jc_score_channel': '',
        'goal_trend': {}, 'sources': {}, 'notes': [],
        'writes_first_score': False, 'changes_direction': False,
    }
    if not key:
        out['notes'].append('没有 500 场次号，无法抓取')
        return out

    started = time.perf_counter()
    fetcher = fetch or (
        lambda url: _fetch_500_detail(
            url, proxies=proxies, session=session, timeout=20,
            referer=FENXI_REFERER,
        )
    )

    def _once(url: str) -> dict[str, Any]:
        try:
            page = fetcher(url) or {}
        except Exception as exc:  # noqa: BLE001 - 抓取失败只回报原因，不外抛
            return {'ok': False, 'status': 0, 'bytes': 0, 'html': '',
                    'error': f'{type(exc).__name__}: {str(exc)[:120]}'}
        if not isinstance(page, dict):
            return {'ok': False, 'status': 0, 'bytes': 0, 'html': '', 'error': 'fetch_returned_non_dict'}
        html = page.get('content')
        if isinstance(html, (bytes, bytearray)):
            html = decode_500_html(html)
        else:
            html = page.get('html')
            if isinstance(html, bytes):
                html = decode_500_html(html)
        return {
            'ok': bool(page.get('ok')) and bool(html),
            'status': int(page.get('status') or 0),
            'bytes': int(page.get('bytes') or 0) or len(str(html or '').encode('utf-8', 'ignore')),
            'html': str(html or ''),
            'error': str(page.get('error') or ''),
        }

    def _get(url: str) -> dict[str, Any]:
        """抓一张页。命中「checking...」限流页时**只重试一次**，并隔一会儿再发。

        实测（2026-11-29）：连着抓同一台主机的五六个页面，第六个会被塞一张
        124267B 的中间页，正文只有 `alert("checking...")`。那是限流，不是没数据。
        重试一次能把大部分情况救回来；仍然限流就如实报 `rate_limited_interstitial`，
        不拿上一张页的内容凑数、也不无限重试（重试只会让限流更久）。
        """
        page = _once(url)
        if _once_ok(page) and is_interstitial(page.get('html')):
            _pace()
            page = _once(url)
        return page

    def _record(tab: str, url: str, page: dict[str, Any], parsed: dict[str, Any]) -> None:
        out['pages'][tab] = {
            'url': url, 'status': page.get('status') or 0, 'bytes': page.get('bytes') or 0,
            'stage': parsed.get('stage') or ('fetch_failed' if not page.get('ok') else 'ok'),
            'error': page.get('error') or '',
        }

    # ---- 1) 亚盘 / 大小球 / 欧指 / 让球：四张公司级盘口 ----
    parsers = {'yazhi': parse_500_asian, 'daxiao': parse_500_ou,
               'ouzhi': parse_500_euro, 'rangqiu': parse_500_handicap}
    for tab in ODDS_TABS_REACHABLE:
        name = tab['tab']
        url = tab['url'].format(fid=key)
        _pace()
        page = _get(url)
        if not page['ok']:
            parsed = {'available': False, 'stage': 'fetch_failed'}
            out['books'][name] = parsed
            out['book_stages'][name] = 'fetch_failed'
            _record(name, url, page, parsed)
            continue
        try:
            parsed = parsers[name](page['html'])
        except Exception as exc:  # noqa: BLE001 - 解析器坏了也要如实报，不崩整场
            parsed = {'available': False, 'stage': f'parser_error:{type(exc).__name__}'}
        out['books'][name] = parsed
        out['book_stages'][name] = parsed.get('stage') or 'ok'
        _record(name, url, page, parsed)

    asian = out['books'].get('yazhi') or {}
    if asian.get('available') and asian.get('live_line') is not None:
        out['ah_line'] = asian.get('live_line')
        out['ah_home_water'] = asian.get('live_home_water')
        out['ah_away_water'] = asian.get('live_away_water')
        out['sources']['ah_line'] = 'fallback_500_yazhi'
    ou = out['books'].get('daxiao') or {}
    if ou.get('available') and ou.get('live_line') is not None:
        out['ou_line'] = ou.get('live_line')
        out['ou_over_water'] = ou.get('live_over_water')
        out['ou_under_water'] = ou.get('live_under_water')
        out['sources']['ou_line'] = 'fallback_500_daxiao'
    euro = out['books'].get('ouzhi') or {}
    if euro.get('available') and euro.get('home') is not None:
        out['euro_1x2'] = {
            'home': euro.get('home'), 'draw': euro.get('draw'), 'away': euro.get('away'),
        }
        out['sources']['euro_1x2'] = 'fallback_500_ouzhi'

    # ---- 2) 进球指数（0~7+），顺带证明「500 没有逐比分波胆」 ----
    bifen_url = FENXI_URL.format(tab='bifen', fid=key)
    _pace()
    page = _get(bifen_url)
    trend = (parse_500_goal_trend(page['html']) if page['ok']
             else {'available': False, 'stage': 'fetch_failed'})
    out['goal_trend'] = trend
    _record('bifen', bifen_url, page, trend)

    # ---- 3) 竞彩官方 31 项比分盘（trade 页，按日期试到命中） ----
    dates = list(trade_dates or [])
    if trade_date and trade_date not in dates:
        dates.insert(0, trade_date)
    jc: dict[str, Any] = {'available': False, 'stage': 'no_trade_date', 'odds': {}}
    for date in dates:
        url = f'{TRADE_BF_URL}?playid=271&g=2&date={date}'
        _pace()
        page = _get(url)
        if not page['ok']:
            _record('trade_jc31', url, page, {'stage': 'fetch_failed'})
            continue
        jc = parse_500_jc31_scores(page['html'], fid=key)
        _record('trade_jc31', url, page, jc)
        if jc.get('available'):
            break
    out['jc_score_odds'] = dict(jc.get('odds') or {})
    out['jc_score_count'] = len(out['jc_score_odds'])
    if out['jc_score_count']:
        # 「竞彩」两个字必须出现在通道名里：这 31 项是中国竞彩官方的比分盘，
        # 不是境外公司的 25/26 项波胆盘，两者不得混用。
        out['jc_score_channel'] = 'fallback_500_jingcai'
        out['sources']['jc_score_odds'] = 'fallback_500_trade_jingcai'
    out['jc_score_stage'] = jc.get('stage') or 'ok'
    out['jc_score_matchnum'] = jc.get('matchnum') or ''

    out['elapsed_ms'] = int((time.perf_counter() - started) * 1000)
    out['available'] = bool(
        out['ah_line'] is not None or out['ou_line'] is not None
        or out['euro_1x2'] or out['jc_score_odds']
    )
    if not out['available']:
        out['stage'] = 'no_usable_board'
        out['notes'].append(
            '500 四张盘口与竞彩比分页都没解析出可用数据；'
            f'分项 stage={out["book_stages"]}，竞彩比分={jc.get("stage")}'
        )
    return out
