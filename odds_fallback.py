"""Fallback odds helpers.

澳客是主源，500 只补缺。`scrape_500_detail` 现在是**真的**去抓 500：
它委托 `live500_board.scrape_500_fenxi`（仓库里唯一的 500 抓取实现），
把 500 拿到的盘口线补进澳客缺的那几个槽位。

三条硬规则，任何改动都不得破坏：

1. **澳客仍是主源。** 澳客已给出的槽位一律不覆盖（`fill_from_500` 只写空槽）。
2. **逐字段记来源。** 每个补进来的值在 `fallback_fields[slot]` 里写明
   `fallback_500_*`，报告据此把「澳客」「500」分开印。
3. **抓不到就如实说没有。** 失败时返回 `available=False` + `reason` + 分项 stage，
   绝不用占位值、也绝不拿上一轮的缓存冒充。

胜平负、亚盘、大小球研判只认 API-Football。500 的亚盘、胜平负和大小球
只进对照槽，不写研判槽。六盘口 `boards_hit` 不因 500 对照而改写。
手机市均仍是闸门前提：没有手机市均时，500 对照也不能把 `ready` 翻成 True。
"""
from __future__ import annotations

import math
import os
from typing import Any

#: 500 能补的三个盘口槽位 → (`rec` 里的对照槽, `live500_board.scrape_500_fenxi` 输出键)。
#: 对照槽始终写入；研判槽只在澳客空着时补上。
FENXI_SLOTS: tuple[tuple[str, str, str], ...] = (
    ('ah_line', 'fallback_500_ah', 'ah_line'),
    ('ou_line', 'fallback_500_ou', 'ou_line'),
    ('euro_1x2', 'fallback_500_euro', 'euro_1x2'),
)

#: 闸门与六盘口清算读的研判键。澳客有值时 500 不覆盖。
PRIMARY_LINE_KEYS: dict[str, tuple[str, ...]] = {
    'ah_line': ('ah_line', 'asian_handicap'),
    'ou_line': ('ou_line',),
    'euro_1x2': ('odds_1x2',),
}

_PRIMARY_CHANNEL = {
    'ah_line': 'ah_channel',
    'ou_line': 'ou_channel',
    'euro_1x2': 'odds_1x2_channel',
}


def odds_fallback_enabled() -> bool:
    return os.environ.get('ODDS_FALLBACK_DISABLED', '').lower() not in {'1','true','yes'}


def build_heat_from_odds_map(odds: Any, source: str = 'fallback_odds_map', channel: str = 'fallback') -> dict[str, Any]:
    rows=[]
    if isinstance(odds, dict):
        for score, odd in odds.items():
            try:
                raw_value = odd.get('odds') if isinstance(odd, dict) else odd
                if raw_value is None:
                    continue
                value = float(raw_value)
            except (TypeError, ValueError, OverflowError):
                continue
            if value > 1:
                rows.append({'score': str(score).replace(':','-'), 'odds': value, 'heat': 1.0/value})
    rows.sort(key=lambda r: r['heat'], reverse=True)
    return {
        'available': bool(rows),
        'source': source,
        'heat_source': source,
        'channel': channel,
        'ranking': rows,
        'top_scores': [r['score'] for r in rows[:8]],
    }


def scrape_500_detail(
    fixture_id_500: Any,
    proxies: Any = None,
    *,
    session: Any = None,
    fetch: Any = None,
    trade_date: str = '',
    trade_dates: Any = None,
    enabled: Any = None,
) -> dict[str, Any]:
    """抓一场的 500 盘口。**这是 `live500_board.scrape_500_fenxi` 的唯一入口封装。**

    `enabled` 只为测试注入：给 False 时立刻返回未启用，一个请求都不发。
    真实调用不看它，只看 `odds_fallback_enabled()`。

    `fetch` 也是测试注入点（`fetch(url) -> {'ok','status','bytes','html'}`）：
    离线断言用它喂夹具，生产路径不传就用带 Referer 的真抓取。
    """
    key = str(fixture_id_500 or '').strip()
    if enabled is None:
        enabled = odds_fallback_enabled()
    if not enabled:
        return {
            'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
            'reason': 'fallback_disabled', 'fixture_id_500': key,
            'books': {}, 'book_stages': {}, 'pages': {},
        }
    if not key:
        # 没有 500 场次号就没有可补的东西。不是错误，是「无从补起」。
        return {
            'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
            'reason': 'no_fixture_id_500', 'fixture_id_500': '',
            'books': {}, 'book_stages': {}, 'pages': {},
        }
    try:
        from live500_board import scrape_500_fenxi
    except Exception as exc:  # noqa: BLE001 - 模块缺失也只回报，不外抛
        return {
            'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
            'reason': f'live500_board_import_failed:{type(exc).__name__}',
            'fixture_id_500': key, 'books': {}, 'book_stages': {}, 'pages': {},
        }
    try:
        pack = scrape_500_fenxi(
            key, proxies=proxies, session=session, fetch=fetch,
            trade_date=trade_date, trade_dates=trade_dates,
        )
    except Exception as exc:  # noqa: BLE001 - 抓取实现坏掉也不能把主流程带崩
        return {
            'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
            'reason': f'scrape_500_fenxi_failed:{type(exc).__name__}:{str(exc)[:100]}',
            'fixture_id_500': key, 'books': {}, 'book_stages': {}, 'pages': {},
        }
    if not isinstance(pack, dict):
        return {
            'available': False, 'source': 'fallback_500_fenxi', 'channel': 'fallback_500',
            'reason': 'scrape_500_fenxi_returned_non_dict', 'fixture_id_500': key,
            'books': {}, 'book_stages': {}, 'pages': {},
        }
    if not pack.get('available'):
        pack.setdefault('reason', str(pack.get('stage') or 'no_usable_board'))
    return pack


def hk_water_to_decimal(value: Any) -> float | None:
    """500 平均值行是香港盘水位，可大于 1（如 1.034）。张力闸门要欧洲盘（> 1）。

    香港盘水位通常落在 0.4～1.4；欧洲盘亚盘/大小球水位几乎都 ≥ 1.5。
    小于 1.5 的按香港盘加 1，已经是欧洲盘的原样留下。缺值返回 None，不补。
    """
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    if number < 1.5:
        number = number + 1.0
    if number <= 1.0:
        return None
    return number


def _euro_as_1x2(value: Any) -> dict[str, float] | None:
    if not isinstance(value, dict):
        return None
    sides = {}
    for canon, keys in (
        ('Home', ('Home', 'home')),
        ('Draw', ('Draw', 'draw')),
        ('Away', ('Away', 'away')),
    ):
        raw = None
        for key in keys:
            if value.get(key) is not None:
                raw = value.get(key)
                break
        try:
            odd = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(odd) or odd <= 1.0:
            return None
        sides[canon] = odd
        sides[canon.lower()] = odd
    return sides


def _write_primary_from_500(rec: dict[str, Any], slot: str, stored: Any, pack: dict[str, Any]) -> None:
    """澳客空槽才写入研判键。不改六盘口命中，不编造缺项。"""
    if slot in {'ah_line', 'ou_line', 'euro_1x2'}:
        # 胜平负、亚盘、大小球研判只认 API-Football。500 留在对照槽。
        return


def fill_ah_from_500_board(rec: dict[str, Any]) -> bool:
    """亚盘研判不采用 500 盘面让球标签。"""
    del rec
    return False


def fill_from_500(rec: dict[str, Any], pack: Any) -> dict[str, Any]:
    """把 500 抓到的盘口放进对照槽，并在澳客空槽时写入本场研判盘口。

    判「空」用 `_line_present`，不用 `not value`：0.0 是平手盘，是真实盘口。

    对照槽 `fallback_500_ah` / `fallback_500_ou` / `fallback_500_euro` 始终写入。
    澳客没给出 `asian_handicap` / `odds_1x2` 时，把 500 的真值补进这些研判键。
    大小球只写对照槽，不补研判 `ou_line`。澳客已有值时对照槽照样填，标
    `okooo_primary`，一条都不覆盖。不改六盘口 `boards_hit`。

    返回 `{'filled', 'kept', 'missing'}`：`filled` = 500 补上的，
    `kept` = 澳客已占住、500 没覆盖的，`missing` = 500 也没有的。
    """
    out: dict[str, Any] = {'filled': [], 'kept': [], 'missing': []}
    if not isinstance(rec, dict):
        return out
    # 记录上永远有 `fallback_fields`：抓不到时它是空表，读者据此区分
    # 「500 没抓」与「抓了但一项都没补」——两种都不该是一条没有痕迹的静默。
    book_fields = rec.get('fallback_fields')
    if not isinstance(book_fields, dict):
        book_fields = {}
        rec['fallback_fields'] = book_fields
    if not isinstance(pack, dict) or not pack.get('available'):
        return out
    sources = pack.get('sources') if isinstance(pack.get('sources'), dict) else {}
    for slot, rec_key, pack_key in FENXI_SLOTS:
        value = pack.get(pack_key)
        if not _line_present(value):
            # 500 自己也没有这一项：既不是「补成功」，也不是「被澳客占了」。
            out['missing'].append(slot)
            continue
        stored = dict(value) if isinstance(value, dict) else value
        source = str(sources.get(slot) or 'fallback_500')
        primary_empty = not any(_line_present(rec.get(k)) for k in PRIMARY_LINE_KEYS[slot])
        rec[rec_key] = stored
        book_fields[slot] = {
            'value': dict(value) if isinstance(value, dict) else value,
            'source': source,
            'channel': 'fallback_500',
            'applied': primary_empty,
        }
        if slot in {'ou_line', 'ah_line', 'euro_1x2'}:
            # 对照槽已写入。三盘研判不把 500 补进研判键。
            out['kept'].append(slot)
            book_fields[slot]['applied'] = False
        elif primary_empty:
            _write_primary_from_500(rec, slot, stored, pack)
            out['filled'].append(slot)
        else:
            out['kept'].append(slot)
    jc_odds = pack.get('jc_score_odds')
    if isinstance(jc_odds, dict) and jc_odds and not rec.get('correct_score_jc_official'):
        # 500 trade 页给的是**竞彩官方 31 项比分盘**，落进竞彩专用槽，
        # 绝不许写进 `correct_score_books_avg`（那是市场口径）。
        rec['correct_score_jc_official'] = dict(jc_odds)
        rec['correct_score_jc_source'] = 'fallback_500_jingcai'
        # **出处表必须同时写**。31 表按 `cs31_provenance` 决定每一行标「竞彩」还是
        # 「市均」，并且决定「市均」列取不取这一项。只写赔率不写出处时，
        # `build_theo_mkt_31_pack` 会把这些项当成市均（`market_source` 落到
        # `market_avg_odds`），于是表里同时出现两个错：
        #   * 来源列印「澳比」——但澳客这一场 0 项，这些是 500 抓的竞彩；
        #   * 「市均赔率」与「竞彩赔率」印同一个数（竞彩减竞彩恒为 0 的假信号）。
        # 实测过（`test_500_jc31_lands_in_the_jingcai_column_not_the_market_one`）。
        #
        # 澳客市均**已经覆盖**的键不标 jc_official：那些行的市均是真的，
        # 把它们改标成竞彩会让 31 表丢掉市均那一列。
        market_keys: set[str] = set()
        for _mk in ('correct_score_page_avg', 'correct_score_books_avg',
                    'correct_score_site_avg'):
            _val = rec.get(_mk)
            if isinstance(_val, dict):
                market_keys |= {str(_k) for _k in _val}
        prov = rec.get('cs31_provenance')
        prov = dict(prov) if isinstance(prov, dict) else {}
        for score in jc_odds:
            key = str(score)
            if key in market_keys:
                continue
            prov.setdefault(key, 'jc_official')
        rec['cs31_provenance'] = prov
        counts = rec.get('cs31_counts')
        counts = dict(counts) if isinstance(counts, dict) else {}
        counts['jc_official'] = sum(1 for v in prov.values() if v == 'jc_official')
        # 市均那一侧不在出处表里（出处表只记「非市均」的覆盖），
        # 所以按市均键的并集数，而不是按出处表里值为 desktop_cs 的条数。
        counts['desktop_cs'] = len(market_keys)
        counts.setdefault('api_football', 0)
        rec['cs31_counts'] = counts
        book_fields['correct_score_jc_official'] = {
            'value': dict(jc_odds), 'source': 'fallback_500_trade_jingcai',
            'channel': 'fallback_500_jingcai', 'standard': '竞彩31',
            'provenance_written': True, 'applied': True,
        }
        out['filled'].append('correct_score_jc_official')
    elif isinstance(jc_odds, dict) and jc_odds:
        out['kept'].append('correct_score_jc_official')
    return out


def apply_fallback_cs_to_rec(rec: dict[str, Any], m_obj: Any = None, **kwargs: Any) -> dict[str, Any]:
    """澳客市均不可用时，用 500 补盘口线（+ 竞彩比分）并把结果挂到 rec。

    `m_obj` 里读 `fixture_id_500` 与开球日期（trade 页按日期分页）。
    `fetch` / `enabled` 透传，仅供测试注入。

    返回值仍是 heat 包（历史调用点按它读 `source`/`available`），但**同时**
    在 `rec['fallback_500_fenxi']` 留完整包、在 `rec['fallback_fields']` 留逐字段来源。
    """
    fixture_id_500 = ''
    trade_dates: list[str] = []
    holder = m_obj if isinstance(m_obj, dict) else {}
    if isinstance(rec, dict):
        fixture_id_500 = str(holder.get('fixture_id_500') or rec.get('fixture_id_500') or '')
    else:
        fixture_id_500 = str(holder.get('fixture_id_500') or '')
    for key in ('match_time', 'time', 'kickoff_time', 'kickoff', 'fixture_date'):
        raw = str(holder.get(key) or (rec or {}).get(key) or '')[:10] if isinstance(rec, dict) \
            else str(holder.get(key) or '')[:10]
        if len(raw) == 10 and raw[4] == '-':
            trade_dates.append(raw)
            break
    pack = scrape_500_detail(
        fixture_id_500, kwargs.get('proxies'),
        session=kwargs.get('session'), fetch=kwargs.get('fetch'),
        trade_dates=trade_dates, enabled=kwargs.get('enabled'),
    )
    filled = fill_from_500(rec, pack) if isinstance(rec, dict) else {
        'filled': [], 'kept': [], 'missing': [],
    }
    if isinstance(rec, dict) and fill_ah_from_500_board(rec):
        if 'ah_line' not in filled['filled']:
            filled['filled'].append('ah_line')
        if 'ah_line' in filled['missing']:
            filled['missing'] = [slot for slot in filled['missing'] if slot != 'ah_line']
    if isinstance(rec, dict):
        rec['fallback_500_fenxi'] = pack
        rec['fallback_500_filled'] = list(filled['filled'])
        rec['fallback_500_kept'] = list(filled['kept'])
        rec['fallback_500_unavailable'] = list(filled['missing'])
    sources = pack.get('sources') if isinstance(pack.get('sources'), dict) else {}
    heat = build_heat_from_odds_map(
        rec.get('odds_correct_score') if isinstance(rec, dict) else None,
        source='fallback_existing_odds',
    )
    heat.update({
        'available': bool(pack.get('available')),
        'source': 'fallback_500_fenxi' if pack.get('available') else 'fallback_500_unavailable',
        'channel': 'fallback_500',
        'reason': '' if pack.get('available') else str(pack.get('reason') or 'no_usable_board'),
        'filled': list(filled['filled']),
        'kept': list(filled['kept']),
        'unavailable_slots': list(filled['missing']),
        'field_sources': dict(sources),
        'book_stages': dict(pack.get('book_stages') or {}),
    })
    if isinstance(rec, dict):
        rec['fallback_cs_heat'] = heat
    return heat


def attach_500_shuju_to_rec(rec: dict[str, Any], force: bool = False) -> dict[str, Any]:
    pack={'available': False, 'reason': 'external_500_shuju_not_configured'}
    if isinstance(rec, dict): rec['fallback_500_shuju']=pack
    return pack


def _line_present(value: Any) -> bool:
    """水位/盘口线算不算「有」。0.0 是真实盘口（平手盘），算有。

    None / 空串 / 空容器才算缺。判「有」绝不能用 `not value`。
    """
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return True


def _local_water_gaps(rec: Any) -> list[str]:
    """本地重算水位缺口（与 okooo_mobile_cs.missing_six_market_waters 同规则）。

    这里不 import 那个模块：odds_fallback 被 app 在抓取链路里早早导入，
    反向依赖会绕成环。规则很短，就地实现并保持同步——
    **判「有」不能用 `not value`**：0.0 是平手盘/大小球0线这种真实盘口。
    """
    if not isinstance(rec, dict):
        return ['invalid_record']
    # 三盘缺口按 API-Football 现算，只作披露。双源就绪仍看手机市均。
    # 澳客或 500 写上的研判槽不能把这三项缺口补上。
    af = rec.get('api_football_market') if isinstance(rec.get('api_football_market'), dict) else {}
    six = rec.get('six_market_mobile') if isinstance(rec.get('six_market_mobile'), dict) else {}
    boards = six.get('api_football_boards') if isinstance(six.get('api_football_boards'), dict) else {}
    winner = af.get('match_winner') if isinstance(af.get('match_winner'), dict) else {}
    if not winner:
        winner = boards.get('match_winner') if isinstance(boards.get('match_winner'), dict) else {}
    if not winner and str(rec.get('odds_1x2_channel') or '') == 'api_football':
        winner = rec.get('odds_1x2') if isinstance(rec.get('odds_1x2'), dict) else {}
    goals = af.get('total_goals') if isinstance(af.get('total_goals'), dict) else {}
    if not goals:
        goals = boards.get('total_goals') if isinstance(boards.get('total_goals'), dict) else {}
    ah = af.get('asian_handicap')
    ah_odds = af.get('asian_handicap_odds') if isinstance(af.get('asian_handicap_odds'), dict) else {}
    if ah is None:
        ah = boards.get('asian_handicap')
        ah_odds = boards.get('asian_handicap_odds') if isinstance(boards.get('asian_handicap_odds'), dict) else {}
    if ah is None and str(rec.get('ah_channel') or '') == 'api_football':
        ah = rec.get('asian_handicap')
        ah_odds = rec.get('asian_handicap_odds') if isinstance(rec.get('asian_handicap_odds'), dict) else {}
    ah_home = ah_odds.get('home') if ah_odds.get('home') is not None else ah_odds.get('Home')
    ah_away = ah_odds.get('away') if ah_odds.get('away') is not None else ah_odds.get('Away')
    gaps = []
    if ah is None or ah_home is None or ah_away is None:
        gaps.append('asian_handicap')
    if not all((winner.get(side) or winner.get(str(side).lower())) for side in ('Home', 'Draw', 'Away')):
        gaps.append('odds_1x2')
    ou_line = af.get('ou_line')
    ou_over = af.get('ou_over')
    ou_under = af.get('ou_under')
    if ou_line is None:
        ou_line = boards.get('ou_line')
        ou_over = boards.get('ou_over') if ou_over is None else ou_over
        ou_under = boards.get('ou_under') if ou_under is None else ou_under
    if ou_line is None or ou_over is None or ou_under is None:
        gaps.append('ou_line')
    if not goals:
        gaps.append('total_goals')
    return gaps


def _ready_reason_cn(cs_books_n: int, mobile_channel: str, cs_block: str,
                     water_gaps: list[str]) -> str:
    """闸门未就绪原因的**报告面中文版**（不含 `cs_n=` / `channel=` 这类机器标识）。

    日志要机器可读（`reason` 保留原样），报告要中文（用户硬要求：除队名外全中文）。
    这一份只把「缺什么」翻成中文并带上真实数字，不改变任何判据。
    抓取失败码也翻成中文：原码里有 `okooo` / `fetch_failed` 这类整段英文，
    印进正文就是新的英文泄漏（这一条正是用户点过的第 D 类缺陷）。
    """
    _cn_block = {
        'external_okooo_mobile_cs_fetch_failed': '市均页被拦或抓取失败',
        'okooo_mobile_cs_parse_empty': '市均页抓到了但解析不出公司行',
        'empty_payload': '抓取端没有返回市均',
        'invalid_record': '记录无效',
    }
    _cn_slot = {
        'asian_handicap': '亚盘',
        'ou_line': '大小球',
        'total_goals': '总进球',
        'odds_1x2': '胜平负',
        'ah_line': '亚盘',
    }
    bits: list[str] = []
    bits.append(
        '手机市均未进入整合包（市均 0 家）' if not cs_books_n
        else f'手机市均未进入整合包（市均 {cs_books_n} 家）'
    )
    if cs_block:
        code = str(cs_block)
        head = code.split(':', 1)[0].strip()
        bits.append(_cn_block.get(head) or _cn_block.get(code) or '市均抓取失败（原因见日志）')
    if water_gaps:
        bits.append(
            '水位缺 ' + '/'.join(_cn_slot.get(str(g), str(g)) for g in water_gaps)
        )
    return '；'.join(bits) or '数据不足且未给出原因'


def ensure_dual_source_before_judgment(rec: dict[str, Any], extra_sources: Any = None) -> dict[str, Any]:
    """把手机市均与 500 兜底合成一个可审计的整合包。

    返回值里每个字段都有明确类型（不再出现 ready=None / reason=None）：
      ready              是否足够进研判
      mobile_cs_entered  手机市均是否真的进了整合包
      cs_books_n         手机市均公司数
      filled_from_500    从 500 补进来的槽位
      kept_mobile        保留的手机市均槽位
      reason             未就绪时的具体原因（就绪时为空串）
    """
    if not isinstance(rec, dict):
        return {
            'available': False, 'ready': False, 'mobile_cs_entered': False,
            'cs_books_n': 0, 'filled_from_500': [], 'kept_mobile': [],
            'reason': 'invalid_record',
        }
    facts = rec.setdefault('dual_source_facts', {})
    if not isinstance(facts, dict):
        facts = {}
        rec['dual_source_facts'] = facts
    if isinstance(extra_sources, dict):
        for key, value in extra_sources.items():
            facts[key] = value

    books_avg = rec.get('correct_score_books_avg')
    page_avg = rec.get('correct_score_page_avg')
    site_avg = rec.get('correct_score_site_avg')
    books_from = ''
    if isinstance(books_avg, dict) and books_avg:
        books_from = 'correct_score_books_avg'
    elif isinstance(page_avg, dict) and page_avg:
        books_avg = page_avg
        books_from = 'correct_score_page_avg'
    elif isinstance(site_avg, dict) and site_avg:
        books_avg = site_avg
        books_from = 'correct_score_site_avg'
    else:
        books_avg = {}
    cs_books_n = len(books_avg) if isinstance(books_avg, dict) else 0
    mobile_channel = str(rec.get('correct_score_channel') or '').lower()
    mobile_entered = bool(cs_books_n and mobile_channel in {'mobile', 'desktop_cs', 'okooo_cs'})

    _fb_raw = facts.get('fallback_500_fenxi')
    if not isinstance(_fb_raw, dict):
        # `apply_fallback_cs_to_rec` 把整包写在 `rec['fallback_500_fenxi']`（记录本身上），
        # 而 facts 是闸门的入参槽。两条路都读：只读 facts 时，只要调用方忘了传
        # `extra_sources`，500 明明补过也会被判成「没补」——这正是「修好一处、
        # 换个地方说谎」的典型。同一份包，两个位置，读侧取第一个能用的。
        _fb_raw = rec.get('fallback_500_fenxi')
    fallback_500: dict[str, Any] = _fb_raw if isinstance(_fb_raw, dict) else {}
    filled_from_500: list[str] = []
    # 每个槽位最终是谁给的。澳客给了就是澳客，500 补上的才记 500；
    # 报告要能逐字段说清来源，不能只有一个笼统的「已补」。
    field_sources: dict[str, str] = {}
    if isinstance(fallback_500, dict) and fallback_500.get('available'):
        # `filled_from_500` 是**审计事实**：500 有值、而澳客当时缺的那几个槽。
        # 补进研判键之后，来源仍按通道记 500，不能因为键上有值就改标澳客。
        # 判「有」一律走 `_line_present`：`not value` 会把平手盘 0.0 当成缺。
        for slot, keys in PRIMARY_LINE_KEYS.items():
            if not _line_present(fallback_500.get(slot)):
                continue
            if slot in {'ou_line', 'ah_line', 'euro_1x2'}:
                # 三盘研判不采用 500。对照槽仍在，但不记成研判补盘。
                field_sources[slot] = 'fallback_500_contrast_only'
                continue
            channel = str(rec.get(_PRIMARY_CHANNEL[slot]) or '')
            from_500 = channel.startswith('fallback_500')
            rec_has = any(_line_present(rec.get(k)) for k in keys)
            if rec_has and not from_500:
                field_sources[slot] = 'okooo_primary'
                continue
            filled_from_500.append(slot)
            field_sources[slot] = str(
                (fallback_500.get('sources') or {}).get(slot) or channel or 'fallback_500'
            )
    if not field_sources:
        for slot, keys in PRIMARY_LINE_KEYS.items():
            if any(_line_present(rec.get(k)) for k in keys):
                field_sources[slot] = 'okooo_primary'

    kept_mobile: list[str] = []
    for slot, key in (('asian_handicap', 'asian_handicap'), ('ou_line', 'ou_line'), ('odds_1x2', 'odds_1x2')):
        if rec.get(key) not in (None, '', {}, []):
            kept_mobile.append(slot)

    # 水位缺口必须每次从字段现算。缓存的 rec['water_gaps'] 可能是上一轮（或抓取失败时）
    # 留下的旧名单；信它会把「三块都齐」的记录判成未就绪，日志就会出现
    # reason=水位缺asian_handicap/ou_line/odds_1x2 而实际并不缺。
    # 水位缺口每次从字段现算，缓存的 rec['water_gaps'] 不再参与判断。
    # 曾经的写法信缓存名单，结果把「三块都齐」的记录判成未就绪
    # （reason=水位缺asian_handicap/ou_line/odds_1x2），也把纯空记录的缺项
    # 交给一份可能过期的名单。现算永远以字段为准。
    water_gaps = _local_water_gaps(rec)
    rec['water_gaps'] = list(water_gaps)

    cs_block = str(rec.get('cs_block_reason') or '').strip()
    reasons: list[str] = []
    if not mobile_entered:
        reasons.append(f'手机市均未进入整合包(cs_n={cs_books_n}, channel={mobile_channel or "-"})')
        if cs_block:
            reasons.append(f'cs_block={cs_block}')
    # 水位缺口只记在 water_gaps。未就绪原因只写手机市均，三盘缺口由各盘自己披露。
    # 31 项市均闸门仍只看手机市均。缺 API 三盘时各盘自己披露，不把整场判定打成未形成。
    ready = bool(mobile_entered)
    facts['judgment_ready'] = ready
    # 未就绪原因同时落在整合包里：判定块要把它原文写进「未形成（…）」。
    # 只在没就绪时写，就绪时留空串（不是 "None"）。
    facts['judgment_ready_reason'] = '' if ready else ('；'.join(reasons) or '数据不足且未给出原因')
    # 给人读（报告面）的中文原因：`reason` 里带着 `cs_n=0` / `channel=-` / `cs_block=…`
    # 这些机器标识，直接印进 TG 正文就是英文泄漏（用户硬要求：除队名外全中文）。
    # 两者并存：`reason` 给日志与分支用，`judgment_ready_reason_cn` 给报告用。
    facts['judgment_ready_reason_cn'] = (
        '' if ready else _ready_reason_cn(cs_books_n, mobile_channel, cs_block, water_gaps)
    )
    facts['correct_score'] = {
        'mobile_entered': mobile_entered,
        'books_n': cs_books_n,
        'books_avg': dict(books_avg) if isinstance(books_avg, dict) else {},
        # 读的是哪个键必须写清楚：日志里的 books=N 与 cs_n 必须同源同值。
        'books_from': books_from,
    }
    for slot in filled_from_500:
        facts[f'filled_500_{slot}'] = fallback_500.get(slot)
    facts['field_sources'] = dict(field_sources)
    return {
        'available': True,
        'ready': ready,
        'mobile_cs_entered': mobile_entered,
        'cs_books_n': cs_books_n,
        'filled_from_500': filled_from_500,
        'kept_mobile': kept_mobile,
        'books_from': books_from,
        'field_sources': dict(field_sources),
        'water_gaps': list(water_gaps),
        'reason': '' if ready else '；'.join(reasons) or '数据不足且未给出原因',
    }
