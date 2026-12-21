"""胜平负、亚盘、大小球只读本场已取到的 API-Football 数据。

大小球读 API-Football 总进球，不读大小球盘口线。
不读澳客、不读 500，不做本地胜平负、亚盘、总进球或大小球判定。
缺对应数据时显式披露缺口，不编造、不改用其他来源。
"""
from __future__ import annotations

import math
from typing import Any

MISSING_OU = '接口总进球未取到'
MISSING_AH = '接口亚盘未取到'
MISSING_WDL = '接口胜平负未取到'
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


def collect_ou_inputs(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """大小球只收集本场 API-Football 总进球。不读大小球盘口线。"""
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
    missing = not goals
    return {
        'line': None,
        'over': None,
        'under': None,
        'total_goals': goals,
        'open_line': None,
        'open_over': None,
        'open_under': None,
        'ah_line': None,
        'odds_1x2': {},
        'model_probs': {},
        'source': SOURCE if not missing else '',
        'missing': missing,
        'missing_reason': MISSING_OU if missing else '',
    }


def read_api_football_ou(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """本场大小球读数。只认 API-Football 总进球。"""
    inputs = collect_ou_inputs(rec, payload)
    goals = dict(inputs.get('total_goals') or {})
    pack = {
        'line': None,
        'over': None,
        'under': None,
        'total_goals': goals,
        'source': inputs.get('source') or '',
        'available': bool(goals),
        'missing': bool(inputs.get('missing')),
        'missing_reason': inputs.get('missing_reason') or '',
        'label': '',
        'notes': [],
    }
    pack['label'] = judgement_ou_text(pack)
    if pack['missing']:
        pack['notes'] = [MISSING_OU]
    return pack


def judgement_ou_text(pack: Any, line: Any = None) -> str:
    """大小球报告面：只印 API-Football 总进球报价。"""
    del line
    tension = pack if isinstance(pack, dict) else {}
    goals = tension.get('total_goals') if isinstance(tension.get('total_goals'), dict) else {}
    if not goals and tension.get('source') == SOURCE:
        goals = _total_goals_from(tension)
    if not goals:
        return MISSING_OU
    bits = []
    for label in GOAL_ORDER:
        odd = _odd(goals.get(label))
        if odd is not None:
            bits.append(f'{label} {odd:.2f}')
    if not bits:
        return MISSING_OU
    return '总进球 ' + '，'.join(bits)


def format_ou_tg_lines(pack: Any) -> list[str]:
    """报告面全中文。缺 API-Football 总进球就写缺口。"""
    lines = ['【大小球】']
    text = judgement_ou_text(pack)
    if text == MISSING_OU:
        lines.append(MISSING_OU)
        return lines
    lines.append(text)
    lines.append('出处 接口数据')
    return lines


def format_ou_tension_tg_lines(pack: Any) -> list[str]:
    """兼容旧名：只印 API-Football 总进球。"""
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
    """亚盘只读 API-Football Asian Handicap。"""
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
        if line is not None:
            break
    if line is None:
        return {
            'available': False,
            'source': '',
            'line': None,
            'home': None,
            'away': None,
            'label': MISSING_AH,
            'missing_reason': MISSING_AH,
        }
    text = f'盘口 {line:.2f}'
    if home is not None and away is not None:
        text += f'，主 {home:.2f}，客 {away:.2f}'
    return {
        'available': True,
        'source': SOURCE,
        'line': line,
        'home': home,
        'away': away,
        'raw_label': label,
        'label': text,
        'missing_reason': '',
    }
