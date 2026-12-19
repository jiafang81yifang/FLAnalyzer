"""大小球张力：先去水，再比同线水差、盘线位移和比分池。

大小球结论只来自盘口线与双边水位，不由首选比分的总进球反推。
缺一侧水位时只保留盘口线，不编方向。
"""
from __future__ import annotations

import math
import re
from typing import Any

WATER_GAP = 0.15
HIGH_LINE = 3.5
DEEP_AH = 1.5
DOMINANT_SIDE = 0.70
OVERWHELMING_ODDS = 1.40

CAPPED_BUCKETS = frozenset({'胜其它', '平其它', '负其它', '胜其他', '平其他', '负其他'})
JCZQ_ONLY_CAPS = frozenset({'5-0', '0-5', '5-1', '1-5', '5-2', '2-5'})

_SCORE_RE = re.compile(r'^(\d+)\s*[-:]\s*(\d+)$')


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
    if number is None or number <= 0:
        return None
    return number


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def dejuice_ou(over: Any, under: Any) -> dict[str, float] | None:
    """同一盘口双边去水。缺一侧就返回空，不补水位。"""
    over_odd = _odd(over)
    under_odd = _odd(under)
    if over_odd is None or under_odd is None:
        return None
    raw_over = 1.0 / over_odd
    raw_under = 1.0 / under_odd
    total = raw_over + raw_under
    if total <= 0:
        return None
    return {
        'over': over_odd,
        'under': under_odd,
        'p_over_raw': raw_over,
        'p_under_raw': raw_under,
        'p_over': raw_over / total,
        'p_under': raw_under / total,
        'delta': over_odd - under_odd,
    }


def _first_odd(*values: Any) -> float | None:
    for value in values:
        odd = _odd(value)
        if odd is not None:
            return odd
    return None


def _first_line(*values: Any) -> float | None:
    for value in values:
        line = _line(value)
        if line is not None:
            return line
    return None


def _first_ah(*values: Any) -> float | None:
    for value in values:
        number = _num(value)
        if number is not None:
            return number
    return None


def collect_ou_inputs(rec: Any = None, payload: Any = None) -> dict[str, Any]:
    """从记录和研判包收集盘口线、双边水位、初盘、亚盘和胜平负。

    澳客六盘口水位优先；记录上的水位只在六盘口没给出时使用。
    API-Football 水位只补空槽。缺项保持空，不编 2.5。
    """
    rec_d = _as_dict(rec)
    payload_d = _as_dict(payload)
    six = _as_dict(rec_d.get('six_market_mobile')) or _as_dict(payload_d.get('six_market_mobile'))
    af = _as_dict(rec_d.get('api_football_market')) or _as_dict(payload_d.get('api_football_market'))
    af_boards = _as_dict(six.get('api_football_boards'))
    odds_1x2 = (
        _as_dict(rec_d.get('odds_1x2'))
        or _as_dict(payload_d.get('odds_1x2'))
        or _as_dict(six.get('odds_1x2'))
    )
    model_probs = rec_d.get('model_probs')
    if not isinstance(model_probs, dict):
        model_probs = payload_d.get('model_probs')
    if not isinstance(model_probs, dict):
        model_probs = {}
    return {
        'line': _first_line(
            rec_d.get('ou_line'), payload_d.get('ou_line'),
            six.get('ou_line'), af.get('ou_line'), af_boards.get('ou_line'),
        ),
        'over': _first_odd(
            six.get('ou_over_water'),
            rec_d.get('ou_over'), rec_d.get('ou_over_water'),
            payload_d.get('ou_over'), payload_d.get('ou_over_water'),
            af.get('ou_over'), af_boards.get('ou_over'),
        ),
        'under': _first_odd(
            six.get('ou_under_water'),
            rec_d.get('ou_under'), rec_d.get('ou_under_water'),
            payload_d.get('ou_under'), payload_d.get('ou_under_water'),
            af.get('ou_under'), af_boards.get('ou_under'),
        ),
        'open_line': _first_line(
            six.get('ou_start_line'), rec_d.get('ou_start_line'), payload_d.get('ou_start_line'),
        ),
        'open_over': _first_odd(
            six.get('ou_start_over_water'),
            rec_d.get('ou_start_over_water'), payload_d.get('ou_start_over_water'),
        ),
        'open_under': _first_odd(
            six.get('ou_start_under_water'),
            rec_d.get('ou_start_under_water'), payload_d.get('ou_start_under_water'),
        ),
        'ah_line': _first_ah(
            rec_d.get('ah_line'), rec_d.get('asian_handicap'),
            payload_d.get('ah_line'), payload_d.get('asian_handicap'),
            six.get('asian_handicap'), af.get('asian_handicap'),
        ),
        'odds_1x2': odds_1x2,
        'model_probs': dict(model_probs),
    }


def _home_odd(odds_1x2: Any) -> float | None:
    block = _as_dict(odds_1x2)
    return _first_odd(block.get('Home'), block.get('home'), block.get('胜'))


def _away_odd(odds_1x2: Any) -> float | None:
    block = _as_dict(odds_1x2)
    return _first_odd(block.get('Away'), block.get('away'), block.get('负'))


def _prob(model_probs: Any, *keys: str) -> float | None:
    block = _as_dict(model_probs)
    for key in keys:
        number = _num(block.get(key))
        if number is None:
            continue
        if number > 1.0:
            number = number / 100.0
        if 0.0 <= number <= 1.0:
            return number
    return None


def _side_overwhelming(ah_line: float | None, odds_1x2: Any, model_probs: Any) -> bool:
    home_p = _prob(model_probs, 'W', '胜', 'home')
    away_p = _prob(model_probs, 'L', '负', 'away')
    home_odd = _home_odd(odds_1x2)
    away_odd = _away_odd(odds_1x2)
    if ah_line is not None and ah_line > 0:
        if away_p is not None and away_p >= DOMINANT_SIDE:
            return True
        return away_odd is not None and away_odd <= OVERWHELMING_ODDS
    if home_p is not None and home_p >= DOMINANT_SIDE:
        return True
    return home_odd is not None and home_odd <= OVERWHELMING_ODDS


def _strong_cover(ah_line: float | None, odds_1x2: Any, model_probs: Any) -> bool:
    if ah_line is None or abs(ah_line) < DEEP_AH:
        return False
    return _side_overwhelming(ah_line, odds_1x2, model_probs)


def _label_for(line: float | None, side: str, movement: str, hold: bool) -> str:
    line_text = f'{line:.2f}' if line is not None else ''
    if hold:
        return f'待补全 盘口 {line_text}' if line_text else '待补全'
    if movement == 'true_under':
        return f'真走小 盘口 {line_text}' if line_text else '真走小'
    if movement == 'true_over':
        return f'真走大 盘口 {line_text}' if line_text else '真走大'
    if side == 'under':
        return f'偏小 盘口 {line_text}' if line_text else '偏小'
    if side == 'over':
        return f'偏大 盘口 {line_text}' if line_text else '偏大'
    if side == 'balanced':
        return f'胶着 盘口 {line_text}' if line_text else '胶着'
    if line_text:
        return f'盘口 {line_text}'
    return ''


def judge_ou_tension(
    line: Any = None,
    over: Any = None,
    under: Any = None,
    open_line: Any = None,
    open_over: Any = None,
    open_under: Any = None,
    ah_line: Any = None,
    odds_1x2: Any = None,
    model_probs: Any = None,
) -> dict[str, Any]:
    """五层闸门。识别器仍管方向和比分，这里只给张力结论和比分池约束。"""
    close_line = _line(line)
    start_line = _line(open_line)
    ah = _num(ah_line)
    pack = dejuice_ou(over, under)
    notes: list[str] = []
    side = ''
    movement = ''
    strength = ''
    fake_tension = False
    hold_first_pick = False
    demote_high_scores = False
    allow_high_scores = False
    prefer_low_win = False
    clean_sheet_tax = False
    auxiliary_only = ah is None

    if pack is None:
        if close_line is not None:
            notes.append('双边水位未取到，只保留盘口线')
        label = _label_for(close_line, '', '', False)
        return {
            'line': close_line,
            'over': _odd(over),
            'under': _odd(under),
            'open_line': start_line,
            'open_over': _odd(open_over),
            'open_under': _odd(open_under),
            'ah_line': ah,
            'delta': None,
            'p_over': None,
            'p_under': None,
            'side': '',
            'movement': '',
            'strength': '',
            'fake_tension': False,
            'hold_first_pick': False,
            'demote_high_scores': False,
            'allow_high_scores': False,
            'prefer_low_win': False,
            'clean_sheet_tax': False,
            'auxiliary_only': auxiliary_only,
            'label': label,
            'notes': notes,
        }

    delta = pack['delta']
    if abs(delta) < WATER_GAP:
        side = 'balanced'
        notes.append('同线水差未到 0.15，定价接近，不作强方向')
    elif delta >= WATER_GAP:
        side = 'under'
        notes.append('同线大球水位更高，去水后小球概率更高')
    else:
        side = 'over'
        notes.append('同线小球水位更高，去水后大球概率更高')

    open_pack = dejuice_ou(open_over, open_under)
    line_dropped = (
        start_line is not None and close_line is not None and close_line < start_line - 1e-9
    )
    line_rose = (
        start_line is not None and close_line is not None and close_line > start_line + 1e-9
    )
    under_water_dropped = (
        open_pack is not None and pack['under'] < open_pack['under'] - 1e-9
    )
    over_water_dropped = (
        open_pack is not None and pack['over'] < open_pack['over'] - 1e-9
    )
    gap_widened_under = (
        open_pack is not None
        and start_line is not None
        and close_line is not None
        and abs(close_line - start_line) < 1e-9
        and delta > open_pack['delta'] + 1e-9
    )
    gap_widened_over = (
        open_pack is not None
        and start_line is not None
        and close_line is not None
        and abs(close_line - start_line) < 1e-9
        and delta < open_pack['delta'] - 1e-9
    )
    if (line_dropped and under_water_dropped) or gap_widened_under:
        movement = 'true_under'
        strength = 'strong'
        side = 'under'
        notes.append('盘线下调且小球降水，或盘线不变而水差扩大，记真走小')
    elif (line_rose and over_water_dropped) or gap_widened_over:
        movement = 'true_over'
        strength = 'strong'
        side = 'over'
        notes.append('盘线上调且大球降水，或盘线不变而水差扩大，记真走大')

    if close_line is not None and close_line >= HIGH_LINE and pack['over'] > pack['under']:
        fake_tension = True
        notes.append('高线硬扛：盘线停在高位且大球水位更高，破线被卡住')

    overwhelming = _side_overwhelming(ah, odds_1x2, model_probs)
    strong_cover = _strong_cover(ah, odds_1x2, model_probs)
    deep_ah = ah is not None and abs(ah) >= DEEP_AH

    if side == 'under' or movement == 'true_under':
        if strong_cover and side != 'under':
            allow_high_scores = True
        elif not strong_cover:
            demote_high_scores = True
            notes.append('偏小：总进球不少于 4 的比分默认降权')
        if pack['over'] > pack['under'] and not overwhelming:
            clean_sheet_tax = True
            notes.append('零封附加税：大球水位更高且主胜无压倒性优势，高比分零封不放行')

    if deep_ah and (side == 'over' or movement == 'true_over'):
        allow_high_scores = True
        demote_high_scores = False
        notes.append('让球深盘且大小球偏大，允许考察大比分穿盘')

    if (
        deep_ah
        and close_line is not None
        and close_line >= HIGH_LINE
        and side == 'under'
    ):
        prefer_low_win = True
        allow_high_scores = False
        demote_high_scores = True
        notes.append('让球要求净胜不少于 2 球，但 3.5 线明显压低小球，高比分不得作首选')

    if auxiliary_only:
        notes.append('亚盘缺失，大小球只作辅助校验')
        if side == 'balanced':
            hold_first_pick = True
            notes.append('水位胶着且缺亚盘，信号不足，不作主推')

    label = _label_for(close_line, side, movement, hold_first_pick)
    return {
        'line': close_line,
        'over': pack['over'],
        'under': pack['under'],
        'open_line': start_line,
        'open_over': _odd(open_over),
        'open_under': _odd(open_under),
        'ah_line': ah,
        'delta': delta,
        'p_over': pack['p_over'],
        'p_under': pack['p_under'],
        'side': side,
        'movement': movement,
        'strength': strength,
        'fake_tension': fake_tension,
        'hold_first_pick': hold_first_pick,
        'demote_high_scores': demote_high_scores,
        'allow_high_scores': allow_high_scores,
        'prefer_low_win': prefer_low_win,
        'clean_sheet_tax': clean_sheet_tax,
        'auxiliary_only': auxiliary_only,
        'label': label,
        'notes': notes,
    }


def _parse_score(score: Any) -> tuple[int, int] | None:
    text = str(score or '').strip()
    if not text or text in CAPPED_BUCKETS:
        return None
    matched = _SCORE_RE.match(text.replace('：', '-'))
    if not matched:
        return None
    return int(matched.group(1)), int(matched.group(2))


def _is_capped(score: Any) -> bool:
    return str(score or '').strip() in CAPPED_BUCKETS


def _score_allowed(score: Any, pack: dict[str, Any]) -> bool:
    text = str(score or '').strip()
    if not text or _is_capped(text):
        return False
    parsed = _parse_score(text)
    if parsed is None:
        return False
    home, away = parsed
    total = home + away
    clean = home == 0 or away == 0
    if pack.get('prefer_low_win') and total >= 4:
        return False
    if pack.get('demote_high_scores') and not pack.get('allow_high_scores') and total >= 4:
        return False
    if pack.get('clean_sheet_tax') and clean and total >= 4:
        return False
    if text in JCZQ_ONLY_CAPS and pack.get('demote_high_scores'):
        return False
    return True


def apply_score_pool_gate(
    primary: Any,
    secondary: Any,
    candidates: Any,
    pack: Any,
) -> dict[str, Any]:
    """识别之后的比分池闸门。封顶桶不替竞彩独立比分格。"""
    tension = pack if isinstance(pack, dict) else {}
    first = str(primary or '').strip()
    second = str(secondary or '').strip()
    pool: list[str] = []
    for item in [first, second, *(candidates or [])]:
        text = str(item or '').strip()
        if text and text not in pool:
            pool.append(text)

    if tension.get('hold_first_pick'):
        return {
            'primary_score': '',
            'secondary_score': '',
            'changed': bool(first or second),
            'held': True,
        }

    allowed = [score for score in pool if _score_allowed(score, tension)]
    new_first = first if first and _score_allowed(first, tension) else (allowed[0] if allowed else '')
    new_second = ''
    if second and second != new_first and _score_allowed(second, tension):
        new_second = second
    if not new_second:
        for score in allowed:
            if score != new_first:
                new_second = score
                break
    changed = new_first != first or new_second != second
    return {
        'primary_score': new_first,
        'secondary_score': new_second,
        'changed': changed,
        'held': False,
    }


def judgement_ou_text(pack: Any, line: Any = None) -> str:
    tension = pack if isinstance(pack, dict) else {}
    label = str(tension.get('label') or '').strip()
    if label:
        return label
    close_line = _line(tension.get('line'))
    if close_line is None:
        close_line = _line(line)
    if close_line is not None:
        return f'盘口 {close_line:.2f}'
    return ''


def format_ou_tension_tg_lines(pack: Any) -> list[str]:
    """报告面全中文。缺水位就写未取到，不编方向。"""
    tension = pack if isinstance(pack, dict) else {}
    if not tension:
        return []
    lines = ['【大小球张力】']
    line = _line(tension.get('line'))
    if line is None:
        lines.append('盘口线未取到')
    else:
        lines.append(f'盘口 {line:.2f}')
    over = _odd(tension.get('over'))
    under = _odd(tension.get('under'))
    if over is None or under is None:
        lines.append('双边水位未取到')
    else:
        lines.append(f'大球水位 {over:.2f} / 小球水位 {under:.2f}')
        p_over = _num(tension.get('p_over'))
        p_under = _num(tension.get('p_under'))
        delta = _num(tension.get('delta'))
        if p_over is not None and p_under is not None:
            lines.append(f'去水后大球 {p_over:.2f} / 小球 {p_under:.2f}')
        if delta is not None:
            lines.append(f'水差 {delta:.2f}')
    open_line = _line(tension.get('open_line'))
    if open_line is not None:
        lines.append(f'初盘 {open_line:.2f}')
    label = str(tension.get('label') or '').strip()
    if label:
        lines.append(f'结论 {label}')
    for note in tension.get('notes') or []:
        text = str(note or '').strip()
        if text:
            lines.append(text)
    return lines
