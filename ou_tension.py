"""胜平负、亚盘、大小球只读本场已取到的 API-Football 数据。

大小球读 API-Football 的盘口、大、小，不读总进球，也不读澳客或 500。
亚盘读 API-Football 的盘口、主、客。两项都只比较本场接口报价，给出明确赛果。
总进球可以单独读取，但不得顶替大小球。
缺对应数据时显式披露缺口，不编造、不改用其他来源。
赛果不由首选比分反推。
"""
from __future__ import annotations

import math
from typing import Any

MISSING_OU = '接口大小球未取到'
MISSING_GOALS = '接口总进球未取到'
MISSING_AH = '接口亚盘未取到'
MISSING_WDL = '接口胜平负未取到'
MISSING_CS = '接口波胆未取到'
MISSING_OU25 = '接口二点五大球未取到'
MISSING_OU35 = '接口三点五小球未取到'
SOURCE = 'api_football'
GOAL_ORDER = ('0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+')
_SIDE_CN = {'Home': '胜', 'Draw': '平', 'Away': '负', 'home': '胜', 'draw': '平', 'away': '负'}


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _odd(value: Any) -> float | None:
    number = _num(value)
    if number is None or number <= 1.0:
        return None
    return number


def _line(value: Any) -> float | None:
    number = _num(value)
    if number is None:
        return None
    return number


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _goal_key(raw: Any) -> str:
    text = str(raw or '').strip()
    if text in GOAL_ORDER:
        return text
    if text in {'7', '7球', '7+', 'more 7', 'more7'}:
        return '7+'
    if text.endswith('球') and text[:-1].isdigit():
        return f'{int(text[:-1])}球' if int(text[:-1]) <= 6 else '7+'
    if text.isdigit():
        number = int(text)
        return '7+' if number >= 7 else f'{number}球'
    return ''


def _af_blocks(rec: Any = None, payload: Any = None) -> list[dict[str, Any]]:
    rec_d = _as_dict(rec)
    payload_d = _as_dict(payload)
    rec_six = _as_dict(rec_d.get('six_market_mobile'))
    payload_six = _as_dict(payload_d.get('six_market_mobile'))
    rec_board = _as_dict(rec_d.get('cross_market_board'))
    payload_board = _as_dict(payload_d.get('cross_market_board'))
    blocks = [
        _as_dict(rec_d.get('api_football_market')),
        _as_dict(payload_d.get('api_football_market')),
        _as_dict(rec_six.get('api_football_boards')),
        _as_dict(payload_six.get('api_football_boards')),
        _as_dict(_as_dict(rec_board.get('six_market_mobile')).get('api_football_boards')),
        _as_dict(_as_dict(payload_board.get('six_market_mobile')).get('api_football_boards')),
        _as_dict(rec_d.get('api_football_ou')),
        _as_dict(payload_d.get('api_football_ou')),
    ]
    # 研判槽在 API 写入后通道是 api_football。澳客或 500 通道不进。
    for holder in (rec_d, payload_d):
        extra: dict[str, Any] = {}
        if str(holder.get('odds_1x2_channel') or '') == SOURCE and isinstance(holder.get('odds_1x2'), dict):
            extra['match_winner'] = dict(holder.get('odds_1x2') or {})
            extra['odds_1x2'] = dict(holder.get('odds_1x2') or {})
        if str(holder.get('ah_channel') or '') == SOURCE and holder.get('asian_handicap') is not None:
            extra['asian_handicap'] = holder.get('asian_handicap')
            if isinstance(holder.get('asian_handicap_odds'), dict):
                extra['asian_handicap_odds'] = dict(holder.get('asian_handicap_odds') or {})
        if str(holder.get('ou_channel') or '') == SOURCE:
            if holder.get('ou_line') is not None:
                extra['ou_line'] = holder.get('ou_line')
            over = holder.get('ou_over')
            if over is None:
                over = holder.get('ou_over_water')
            under = holder.get('ou_under')
            if under is None:
                under = holder.get('ou_under_water')
            if over is not None:
                extra['ou_over'] = over
            if under is not None:
                extra['ou_under'] = under
            if holder.get('ou_25_over') is not None:
                extra['ou_25_over'] = holder.get('ou_25_over')
            if holder.get('ou_35_under') is not None:
                extra['ou_35_under'] = holder.get('ou_35_under')
            if isinstance(holder.get('ou_quotes'), dict):
                extra['ou_quotes'] = dict(holder.get('ou_quotes') or {})
        if extra:
            blocks.append(extra)
        if (
            str(holder.get('odds_1x2_channel') or '') == SOURCE
            and isinstance(holder.get('match_winner'), dict)
            and holder.get('match_winner')
        ):
            blocks.append({'match_winner': dict(holder.get('match_winner') or {})})
        if isinstance(holder.get('total_goals'), dict) and holder.get('source') == SOURCE:
            blocks.append({'total_goals': dict(holder.get('total_goals') or {})})
    return blocks


def _total_goals_from(block: dict[str, Any]) -> dict[str, float]:
    raw = block.get('total_goals')
    if not isinstance(raw, dict) or not raw:
        raw = block.get('total_goals_odds')
    out: dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        label = _goal_key(key)
        odd = _odd(value)
        if label and odd is not None and label not in out:
            out[label] = odd
    return out


def _quote_map(raw: Any) -> dict[float, dict[str, float]]:
    """把接口留下的分盘大小球收成 {盘口: {over/under: 报价}}。"""
    out: dict[float, dict[str, float]] = {}
    if not isinstance(raw, dict):
        return out
    for key, sides in raw.items():
        line = _line(key)
        if line is None or not isinstance(sides, dict):
            continue
        slot = out.setdefault(line, {})
        over = _odd(sides.get('over') if sides.get('over') is not None else sides.get('Over'))
        under = _odd(sides.get('under') if sides.get('under') is not None else sides.get('Under'))
        if over is not None:
            slot['over'] = over
        if under is not None:
            slot['under'] = under
    return out


def _side_on_line(quotes: dict[float, dict[str, float]], line: float, side: str) -> float | None:
    for got, sides in quotes.items():
        if abs(got - line) < 1e-9:
            return sides.get(side)
    return None


def read_api_football_ou_anchors(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """2.50 大球和 3.50 小球只读接口大小球对应盘口。

    主盘如果不是 2.50，不能把主盘大球当成 2.50。主盘如果不是 3.50，
    不能把 2.50 的小球冒充 3.50。总进球不顶替大小球。
    """
    quotes: dict[float, dict[str, float]] = {}
    ou_25_over = None
    ou_35_under = None
    for block in _af_blocks(rec, payload):
        if ou_25_over is None:
            ou_25_over = _odd(block.get('ou_25_over'))
        if ou_35_under is None:
            ou_35_under = _odd(block.get('ou_35_under'))
        got = _quote_map(block.get('ou_quotes'))
        for line, sides in got.items():
            slot = quotes.setdefault(line, {})
            slot.update(sides)
        line, over, under = _ou_quote(block)
        if line is not None:
            slot = quotes.setdefault(line, {})
            if over is not None:
                slot.setdefault('over', over)
            if under is not None:
                slot.setdefault('under', under)
        if ou_25_over is None:
            ou_25_over = _side_on_line(quotes, 2.5, 'over')
        if ou_35_under is None:
            ou_35_under = _side_on_line(quotes, 3.5, 'under')
        if ou_25_over is not None and ou_35_under is not None:
            break
    missing = []
    if ou_25_over is None:
        missing.append(MISSING_OU25)
    if ou_35_under is None:
        missing.append(MISSING_OU35)
    return {
        'ou_25_over': ou_25_over,
        'ou_35_under': ou_35_under,
        'ou_quotes': {str(line): dict(sides) for line, sides in quotes.items()},
        'source': SOURCE if ou_25_over is not None or ou_35_under is not None else '',
        'missing': missing,
        'available': ou_25_over is not None or ou_35_under is not None,
    }


def _ou_quote(block: dict[str, Any]) -> tuple[float | None, float | None, float | None]:
    line = _line(block.get('ou_line'))
    over = _odd(block.get('ou_over'))
    if over is None:
        over = _odd(block.get('ou_over_water'))
    under = _odd(block.get('ou_under'))
    if under is None:
        under = _odd(block.get('ou_under_water'))
    return line, over, under


def collect_total_goals(rec: Any = None, payload: Any = None) -> dict[str, float]:
    """总进球只收集本场 API-Football 报价。不把它当成大小球。"""
    goals: dict[str, float] = {}
    rec_d = _as_dict(rec)
    payload_d = _as_dict(payload)
    if rec_d.get('source') == SOURCE and isinstance(rec_d.get('total_goals'), dict):
        goals = _total_goals_from(rec_d)
    elif payload_d.get('source') == SOURCE and isinstance(payload_d.get('total_goals'), dict):
        goals = _total_goals_from(payload_d)
    if not goals:
        for block in _af_blocks(rec, payload):
            goals = _total_goals_from(block)
            if goals:
                break
    return goals


def read_api_football_total_goals(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """总进球读数。与大小球分开，缺则点名接口总进球未取到。"""
    goals = collect_total_goals(rec, payload)
    pack = {
        'total_goals': goals,
        'source': SOURCE if goals else '',
        'available': bool(goals),
        'missing': not goals,
        'missing_reason': '' if goals else MISSING_GOALS,
        'label': '',
    }
    if not goals:
        pack['label'] = MISSING_GOALS
        return pack
    bits = []
    for label in GOAL_ORDER:
        odd = _odd(goals.get(label))
        if odd is not None:
            bits.append(f'{label} {odd:.2f}')
    pack['label'] = '总进球 ' + '，'.join(bits) if bits else MISSING_GOALS
    if not bits:
        pack['available'] = False
        pack['missing'] = True
        pack['missing_reason'] = MISSING_GOALS
        pack['source'] = ''
    return pack


def collect_ou_inputs(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """大小球只收集本场 API-Football 的盘口、大、小。总进球另放，不顶替。"""
    line = None
    over = None
    under = None
    for block in _af_blocks(rec, payload):
        got_line, got_over, got_under = _ou_quote(block)
        if line is None and got_line is not None:
            line = got_line
        if over is None and got_over is not None:
            over = got_over
        if under is None and got_under is not None:
            under = got_under
        if line is not None and over is not None and under is not None:
            break
    goals = collect_total_goals(rec, payload)
    complete = line is not None and over is not None and under is not None
    return {
        'line': line if complete else None,
        'over': over if complete else None,
        'under': under if complete else None,
        'total_goals': goals,
        'open_line': None,
        'open_over': None,
        'open_under': None,
        'ah_line': None,
        'odds_1x2': {},
        'model_probs': {},
        'source': SOURCE if complete else '',
        'missing': not complete,
        'missing_reason': '' if complete else MISSING_OU,
    }


def _ou_side(over: float, under: float) -> str:
    """只比较接口给出的大、小报价。报价更低的一侧是这一档的赛果。"""
    if over < under:
        return '大球'
    if under < over:
        return '小球'
    return '胶着'


def _ah_side(home: float, away: float) -> str:
    """只比较接口给出的主、客报价。报价更低的一侧是这一盘的赛果。"""
    if home < away:
        return '主赢盘'
    if away < home:
        return '客赢盘'
    return '水位并列'


def _ah_line_text(pack: dict[str, Any]) -> str:
    """盘口优先用接口原文。没有原文时才把已解析的盘口写成两位。"""
    raw = str(pack.get('raw_label') or '').strip()
    if raw:
        return raw
    quote_line = _line(pack.get('line'))
    if quote_line is None:
        return ''
    return f'{quote_line:.2f}'


def judgement_ah_text(pack: Any) -> str:
    """亚盘报告面：先写赛果，再印 API-Football 盘口、主、客。"""
    tension = pack if isinstance(pack, dict) else {}
    quote_line = _line(tension.get('line'))
    home = _odd(tension.get('home'))
    away = _odd(tension.get('away'))
    line_text = _ah_line_text(tension)
    if quote_line is None or home is None or away is None or not line_text:
        return MISSING_AH
    side = str(tension.get('side') or '') or _ah_side(home, away)
    return f'{side} 盘口 {line_text}，主 {home:.2f}，客 {away:.2f}'


def explicit_api_results(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """本场明确赛果。胜平负、亚盘、大小球都只读已取到的接口数据。"""
    wdl = read_api_football_wdl(rec, payload)
    ah = read_api_football_ah(rec, payload)
    ou = read_api_football_ou(rec, payload)
    cs = read_api_football_cs(rec, payload)
    goals = read_api_football_total_goals(rec, payload)
    parts: list[str] = []
    if wdl.get('available'):
        parts.append(str(wdl.get('direction') or '最短赔并列'))
    if ah.get('available'):
        parts.append(str(ah.get('side') or ''))
    if ou.get('available'):
        parts.append(str(ou.get('side') or ''))
    parts = [item for item in parts if item]
    return {
        'wdl': wdl,
        'ah': ah,
        'ou': ou,
        'cs': cs,
        'goals': goals,
        'wdl_text': str(wdl.get('label') or MISSING_WDL),
        'ah_text': str(ah.get('label') or MISSING_AH),
        'ou_text': str(ou.get('label') or MISSING_OU),
        'result_text': '；'.join(parts) if parts else '接口数据不足，未出赛果',
        'complete': bool(wdl.get('available') and ah.get('available') and ou.get('available')),
    }


def format_explicit_result_lines(rec: Any = None, payload: Any = None, *, indent: str = ' ') -> list[str]:
    """报告面的三盘赛果。缺哪一盘就写哪一盘的缺口，不另算。"""
    pack = explicit_api_results(rec, payload)
    pad = indent if indent is not None else ''
    return [
        f'{pad}胜平负：{pack["wdl_text"]}',
        f'{pad}亚盘：{pack["ah_text"]}',
        f'{pad}大小球：{pack["ou_text"]}',
        f'{pad}赛果：{pack["result_text"]}',
    ]


def read_api_football_ou(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """本场大小球读数。只认 API-Football 盘口、大、小。"""
    inputs = collect_ou_inputs(rec, payload)
    pack = {
        'line': inputs.get('line'),
        'over': inputs.get('over'),
        'under': inputs.get('under'),
        'total_goals': dict(inputs.get('total_goals') or {}),
        'source': inputs.get('source') or '',
        'available': not bool(inputs.get('missing')),
        'missing': bool(inputs.get('missing')),
        'missing_reason': inputs.get('missing_reason') or '',
        'label': '',
        'notes': [],
        'side': '',
    }
    if pack['available']:
        pack['side'] = _ou_side(float(pack['over']), float(pack['under']))
    pack['label'] = judgement_ou_text(pack)
    if pack['missing']:
        pack['notes'] = [MISSING_OU]
    return pack


def judgement_ou_text(pack: Any, line: Any = None) -> str:
    """大小球报告面：先写赛果，再印 API-Football 盘口、大、小。"""
    del line
    tension = pack if isinstance(pack, dict) else {}
    quote_line = _line(tension.get('line'))
    over = _odd(tension.get('over'))
    under = _odd(tension.get('under'))
    if quote_line is None or over is None or under is None:
        return MISSING_OU
    side = str(tension.get('side') or '') or _ou_side(over, under)
    return f'{side} 盘口 {quote_line:.2f}，大 {over:.2f}，小 {under:.2f}'


def format_ou_tg_lines(pack: Any) -> list[str]:
    """报告面全中文。缺 API-Football 大小球就写缺口。总进球不写进这一段。"""
    lines = ['【大小球】']
    text = judgement_ou_text(pack)
    if text == MISSING_OU:
        lines.append(MISSING_OU)
        return lines
    lines.append(text)
    lines.append('出处 接口数据')
    return lines


def format_ou_tension_tg_lines(pack: Any) -> list[str]:
    """兼容旧名：只印 API-Football 大小球。"""
    return format_ou_tg_lines(pack)


def read_api_football_wdl(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """胜平负只读 API-Football Match Winner。最短赔只作读数，不另算方向。"""
    winner: dict[str, float] = {}
    for block in _af_blocks(rec, payload):
        raw = block.get('match_winner') if isinstance(block.get('match_winner'), dict) else {}
        if not raw and isinstance(block.get('odds_1x2'), dict):
            raw = block.get('odds_1x2') or {}
        home = _odd(raw.get('Home') if raw.get('Home') is not None else raw.get('home'))
        draw = _odd(raw.get('Draw') if raw.get('Draw') is not None else raw.get('draw'))
        away = _odd(raw.get('Away') if raw.get('Away') is not None else raw.get('away'))
        if home is not None and draw is not None and away is not None:
            winner = {'Home': home, 'Draw': draw, 'Away': away}
            break
    if not winner:
        return {
            'available': False,
            'source': '',
            'odds': {},
            'direction': '',
            'label': MISSING_WDL,
            'missing_reason': MISSING_WDL,
        }
    lowest = min(winner.values())
    sides = [side for side, odd in winner.items() if abs(odd - lowest) < 1e-12]
    direction = _SIDE_CN[sides[0]] if len(sides) == 1 else ''
    label = (
        f"胜 {winner['Home']:.2f}，平 {winner['Draw']:.2f}，负 {winner['Away']:.2f}"
    )
    if direction:
        label = f'{direction}（{label}）'
    else:
        label = f'最短赔并列（{label}）'
    return {
        'available': True,
        'source': SOURCE,
        'odds': winner,
        'direction': direction,
        'label': label,
        'missing_reason': '',
    }


def read_api_football_ah(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """亚盘只读本场 API-Football 的盘口、主、客。三项不齐就披露缺口。"""
    line = None
    home = None
    away = None
    label = ''
    for block in _af_blocks(rec, payload):
        if line is None and block.get('asian_handicap') is not None:
            line = _line(block.get('asian_handicap'))
            label = str(block.get('asian_handicap_label') or '')
        odds = block.get('asian_handicap_odds') if isinstance(block.get('asian_handicap_odds'), dict) else {}
        if home is None:
            home = _odd(odds.get('home') if odds.get('home') is not None else odds.get('Home'))
        if away is None:
            away = _odd(odds.get('away') if odds.get('away') is not None else odds.get('Away'))
        if line is not None and home is not None and away is not None:
            break
    if line is None or home is None or away is None:
        return {
            'available': False,
            'source': '',
            'line': None,
            'home': None,
            'away': None,
            'side': '',
            'label': MISSING_AH,
            'missing_reason': MISSING_AH,
        }
    side = _ah_side(home, away)
    pack = {
        'available': True,
        'source': SOURCE,
        'line': line,
        'home': home,
        'away': away,
        'raw_label': label,
        'side': side,
        'label': '',
        'missing_reason': '',
    }
    pack['label'] = judgement_ah_text(pack)
    return pack


def _cs_from_block(block: dict[str, Any]) -> dict[str, float]:
    raw = {}
    if isinstance(block.get('correct_score'), dict):
        raw = block.get('correct_score') or {}
    elif isinstance(block.get('scores'), dict):
        raw = block.get('scores') or {}
    out: dict[str, float] = {}
    for key, value in raw.items():
        text = str(key or '').strip().replace(':', '-')
        parts = text.split('-')
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            continue
        odd = _odd(value)
        if odd is None:
            continue
        label = f'{int(parts[0])}-{int(parts[1])}'
        if label not in out:
            out[label] = odd
    return out


def read_api_football_cs(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """波胆只读本场 API-Football。不读澳客均赔，也不读竞彩。"""
    odds: dict[str, float] = {}
    for block in _af_blocks(rec, payload):
        got = _cs_from_block(block)
        if got:
            odds = got
            break
    rec_d = rec if isinstance(rec, dict) else {}
    payload_d = payload if isinstance(payload, dict) else {}
    if not odds:
        for holder in (rec_d, payload_d):
            market = holder.get('api_football_market') if isinstance(holder.get('api_football_market'), dict) else {}
            got = _cs_from_block(market)
            if got:
                odds = got
                break
            boards = market.get('boards') if isinstance(market.get('boards'), dict) else {}
            got = _cs_from_block(boards)
            if got:
                odds = got
                break
    if not odds:
        return {
            'available': False,
            'source': '',
            'odds': {},
            'missing_reason': MISSING_CS,
        }
    return {
        'available': True,
        'source': SOURCE,
        'odds': odds,
        'missing_reason': '',
    }
