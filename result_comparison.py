"""复盘与机器学习共用的赛果比对。实际赛果只认 API-Football 完场数据。"""
from __future__ import annotations

import html
import math
import re
from typing import Any

SOURCE = 'api_football'
# 不用【】作标题：电报发送会把同名章节当成重复段删掉。
TITLE = '赛果比对：'
GREEN = '🟢'
FINISHED = frozenset({'FT', 'AET', 'PEN'})
MISSING_ACTUAL = '接口实际赛果未取到'


def _d(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _goals(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r'\d+', value.strip()):
        return int(value.strip())
    return None


def parse_score(value: Any) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'\s*(\d+)\s*[-:：]\s*(\d+)\s*', value)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _score_text(pair: tuple[int, int]) -> str:
    return f'{pair[0]}-{pair[1]}'


def _pair(block: Any) -> tuple[int, int] | None:
    block = _d(block)
    home, away = _goals(block.get('home')), _goals(block.get('away'))
    if home is None or away is None:
        return None
    return home, away


def parse_fixture_result(item: Any) -> dict[str, Any] | None:
    """只收已完场比赛的常规时间比分；加时和点球不计入常规盘口。"""
    item = _d(item)
    fixture = _d(item.get('fixture'))
    status = str(_d(fixture.get('status')).get('short') or '').strip().upper()
    fixture_id = str(fixture.get('id') or '').strip()
    if status not in FINISHED or not fixture_id:
        return None
    score = _d(item.get('score'))
    full = _pair(score.get('fulltime'))
    if full is None and status == 'FT':
        full = _pair(item.get('goals'))
    if full is None:
        return None
    half = _pair(score.get('halftime'))
    return {
        'source': SOURCE,
        'fixture_id': fixture_id,
        'status': status,
        'score': _score_text(full),
        'halftime': _score_text(half) if half is not None else None,
    }


def view(info: Any) -> dict[str, Any]:
    info = dict(info) if isinstance(info, dict) else {}
    payload = _d(_d(info.get('pipeline_report_bundle')).get('ds_payload'))
    market = _d(info.get('api_football_market'))
    if not market:
        market = _d(payload.get('api_football_market')) or _d(
            _d(info.get('six_market_mobile')).get('api_football_boards')
        )
        if market:
            info['api_football_market'] = dict(market)
    usage = _d(info.get('api_football_usage'))
    if not usage and _d(payload.get('api_football_usage')):
        info['api_football_usage'] = dict(payload['api_football_usage'])
    return info


def api_fixture_id(info: Any) -> str:
    """只取明确属于 API-Football 的赛事编号，不把澳客或 500 的编号当接口编号。"""
    info = view(info)
    payload = _d(_d(info.get('pipeline_report_bundle')).get('ds_payload'))
    candidates = [
        info.get('api_fixture_id'),
        info.get('api_football_fixture_id'),
        _d(info.get('api_football_market')).get('fixture_id'),
        _d(info.get('api_football_usage')).get('fixture_id'),
        _d(_d(info.get('six_market_mobile')).get('api_football_boards')).get('fixture_id'),
        _d(payload.get('api_football_market')).get('fixture_id'),
        _d(payload.get('api_football_usage')).get('fixture_id'),
    ]
    for candidate in candidates:
        text = str(candidate or '').strip()
        if text.isdigit() and int(text) > 0:
            return text
    return ''


def actual_result(info: Any) -> dict[str, Any] | None:
    info = _d(info)
    stored = info.get('api_football_result')
    if isinstance(stored, dict):
        pair = parse_score(stored.get('score'))
        if (
            stored.get('source') == SOURCE
            and str(stored.get('status') or '') in FINISHED
            and pair is not None
        ):
            known = api_fixture_id(info)
            stored_id = str(stored.get('fixture_id') or '')
            if known and stored_id and known != stored_id:
                return None
            return dict(stored)
        return None
    source = str(info.get('result_source') or info.get('source_tag') or '').strip().lower()
    if source in {'api_football', 'api-football', 'api_sports', 'api_sports_backfill'}:
        pair = parse_score(info.get('actual_score'))
        if pair is not None and str(info.get('status') or 'completed').lower() == 'completed':
            return {'source': SOURCE, 'status': 'FT', 'score': _score_text(pair), 'halftime': None}
    return None


def _wdl(pair: tuple[int, int]) -> str:
    return '胜' if pair[0] > pair[1] else ('负' if pair[0] < pair[1] else '平')


def _goal_label(total: int) -> str:
    return '7+球' if total >= 7 else f'{total}球'


def _normalize_goals(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ''
    text = str(value).strip().replace('球', '')
    if text in {'7+', '7', '更多'}:
        return '7+球'
    if text.isdigit():
        return _goal_label(int(text))
    return ''


def _line_text(line: float) -> str:
    return f'{line:.2f}'


def _settle(margin: float, positive: str, negative: str) -> tuple[str, str]:
    if margin > 1e-9:
        half = abs(abs(margin) % 1 - 0.25) < 1e-9
        return positive, positive + ('（赢半）' if half else '')
    if margin < -1e-9:
        half = abs(abs(margin) % 1 - 0.25) < 1e-9
        return negative, negative + ('（赢半）' if half else '')
    return '走盘', '走盘'


def _unique_best(values: dict[str, Any], *, lowest: bool) -> str:
    clean = {}
    for key, value in values.items():
        number = _num(value)
        if number is None:
            continue
        if lowest and number <= 1:
            continue
        if not lowest and number < 0:
            continue
        clean[str(key)] = number
    if not clean:
        return ''
    best = min(clean.values()) if lowest else max(clean.values())
    winners = [key for key, number in clean.items() if abs(number - best) < 1e-12]
    return winners[0] if len(winners) == 1 else ''


_BUCKETS = {
    '胜其他': '胜', '胜其它': '胜',
    '平其他': '平', '平其它': '平',
    '负其他': '负', '负其它': '负',
}
_JC_EXACT = {
    '1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2',
    '0-0', '1-1', '2-2', '3-3',
    '0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4', '0-5', '1-5', '2-5',
}


def _score_prediction(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get('score') or value.get('name')
    pair = parse_score(value)
    if pair is not None:
        return _score_text(pair)
    text = str(value or '').strip() if isinstance(value, str) else ''
    if text in _BUCKETS:
        return text.replace('其它', '其他')
    return ''


def _score_matches(prediction: str, actual: tuple[int, int]) -> bool:
    if prediction in _BUCKETS:
        return _wdl(actual) == _BUCKETS[prediction] and _score_text(actual) not in _JC_EXACT
    return parse_score(prediction) == actual


def _stored_score(info: dict, keys: tuple[str, ...]) -> str:
    """最终落盘字段优先；最终字段明确留空时，不用其他候选补成预测。"""
    payload = _d(_d(info.get('pipeline_report_bundle')).get('ds_payload'))
    for holder in (info, payload):
        for key in keys:
            if key in holder:
                return _score_prediction(holder.get(key))
    return ''


def _ml_scores(items: Any) -> list[tuple[str, float | None]]:
    out = []
    if isinstance(items, dict):
        iterable = list(items.items())
    elif isinstance(items, (list, tuple)):
        iterable = list(items)
    else:
        iterable = []
    for item in iterable:
        prob = None
        if isinstance(item, (list, tuple)) and item:
            raw = item[0]
            prob = _num(item[1]) if len(item) > 1 else None
        elif isinstance(item, dict):
            raw = item.get('score') or item.get('name')
            prob = _num(item.get('prob', item.get('probability')))
        else:
            raw = item
        score = _score_prediction(raw)
        if score and all(score != existing for existing, _ in out):
            out.append((score, prob))
    return out


def ml_reference_snapshot(result: Any) -> dict[str, Any]:
    """保存赛前机器学习参考读数，供赛后比对；不改变正式预测。"""
    result = _d(result)
    if not result.get('available') and not result.get('used'):
        return {}
    lam = _d(result.get('poisson_lambda'))
    home, away = _num(lam.get('home')), _num(lam.get('away'))
    if home is None or away is None or home <= 0 or away <= 0:
        return {}
    return {
        'available': True,
        'poisson_lambda': {'home': home, 'away': away},
        'top_scores': [[score, prob] for score, prob in _ml_scores(result.get('top_scores'))[:2]],
        'preferred_score': _score_prediction(result.get('preferred_score')),
    }


def _normalize_wdl(value: Any) -> str:
    return {
        '胜': '胜', '主胜': '胜', 'Home': '胜', 'home': '胜',
        '平': '平', '平局': '平', 'Draw': '平', 'draw': '平',
        '负': '负', '客胜': '负', 'Away': '负', 'away': '负',
    }.get(str(value or '').strip(), '')


def compare(info: Any) -> dict[str, Any]:
    """逐项比对。correct 为 True、False 或 None（缺实际赛果、未预测或走盘）。"""
    info = view(info)
    result = actual_result(info)
    actual = parse_score(result.get('score')) if result else None
    usage = _d(info.get('api_football_usage'))
    market = _d(info.get('api_football_market'))
    used = (
        info.get('analysis_invalid') is not True
        and usage.get('used') is not False
        and (usage.get('used') is True or bool(market))
    )
    rows: list[dict[str, Any]] = []

    def add(key: str, label: str, prediction: str, actual_value: str,
            actual_display: str | None = None, *, group: str = 'review',
            match: bool | None = None) -> None:
        prediction = prediction if used else ''
        if actual is None:
            actual_value = ''
            actual_display = None
        if not prediction:
            correct = None
            status = '未预测'
        elif actual is None or not actual_value:
            correct = None
            status = '缺实际赛果'
        elif actual_value == '走盘':
            correct = None
            status = '走盘'
        else:
            correct = bool(prediction == actual_value) if match is None else bool(match)
            status = '正确' if correct else '错误'
        rows.append({
            'key': key,
            'group': group,
            'label': label,
            'prediction': prediction,
            'actual': (actual_display if actual_display is not None else actual_value) if actual is not None else '',
            'correct': correct,
            'status': status,
        })

    def add_score(key: str, label: str, prediction: str, group: str = 'review') -> None:
        matched = _score_matches(prediction, actual) if prediction and actual is not None else None
        add(key, label, prediction, _score_text(actual) if actual is not None else '',
            group=group, match=matched)

    pack: dict[str, Any] = {}
    if used:
        from ou_tension import explicit_api_results, read_api_football_ou_anchors
        pack = explicit_api_results(info, info)
        anchors = read_api_football_ou_anchors(info, info)
    else:
        anchors = {}

    regime = str(info.get('regime') or '')
    held = regime == '拒判观望'
    first = '' if held else _stored_score(info, ('predicted_score', 'first_score'))
    second = '' if held else _stored_score(info, ('second_score',))
    add_score('score_first', '首选比分', first)
    add_score('score_second', '次选比分', second)

    cs = _d(_d(pack.get('cs')).get('odds'))
    if cs:
        cs_pick = _unique_best(cs, lowest=True)
        if not cs_pick or cs_pick not in (first, second):
            add_score('market_score', '市场波胆', cs_pick)

    wdl = _d(pack.get('wdl'))
    wdl_pick = str(wdl.get('direction') or '') if wdl.get('available') else ''
    actual_wdl = _wdl(actual) if actual is not None else ''
    add('wdl', '胜平负', wdl_pick, actual_wdl)

    ou = _d(pack.get('ou'))
    ou_line = _num(ou.get('line')) if ou.get('available') else None

    def add_ou(key: str, label: str, line: float | None, side: str, group: str = 'review') -> None:
        value, display = '', ''
        if actual is not None and line is not None:
            value, display = _settle(sum(actual) - line, '大球', '小球')
        if line is not None:
            label = f'{label}（盘口 {_line_text(line)}）'
        add(key, label, side if side in ('大球', '小球') else '', value, display or None, group=group)

    def add_ah(key: str, label: str, line: float | None, side: str, group: str = 'review') -> None:
        value, display = '', ''
        if actual is not None and line is not None:
            value, display = _settle(actual[0] - actual[1] + line, '主赢盘', '客赢盘')
        if line is not None:
            label = f'{label}（盘口 {_line_text(line)}）'
        add(key, label, side if side in ('主赢盘', '客赢盘') else '', value, display or None, group=group)

    add_ou('ou', '大小球', ou_line, str(ou.get('side') or '') if ou.get('available') else '')

    goals = _d(_d(pack.get('goals')).get('total_goals'))
    goal_pick = _normalize_goals(_unique_best(goals, lowest=True)) if goals else ''
    actual_goals = _goal_label(sum(actual)) if actual is not None else ''
    add('total_goals', '总进球', goal_pick, actual_goals)

    ah = _d(pack.get('ah'))
    ah_line = _num(ah.get('line')) if ah.get('available') else None
    add_ah('ah', '亚盘', ah_line, str(ah.get('side') or '') if ah.get('available') else '')

    quotes = _d(anchors.get('ou_quotes'))
    for line_key in sorted(quotes, key=lambda item: float(item)):
        line = _num(line_key)
        if line is None or (ou_line is not None and abs(line - ou_line) < 1e-9):
            continue
        sides = _d(quotes.get(line_key))
        over, under = _num(sides.get('over')), _num(sides.get('under'))
        if over is None or under is None or over <= 1 or under <= 1:
            continue
        side = '大球' if over < under else ('小球' if under < over else '')
        add_ou(f'ou_{line:g}', '大小球分盘', line, side)

    # 已落盘的其他明确预测，仅在存在时逐项列出。
    extras = (
        ('predicted_htft', '半全场'),
        ('predicted_btts', '双方进球'),
        ('predicted_halftime_score', '半场比分'),
    )
    half = parse_score(result.get('halftime')) if result else None
    for key, label in extras:
        raw = info.get(key)
        if raw in (None, ''):
            continue
        if key == 'predicted_halftime_score':
            prediction = _score_prediction(raw)
            value = _score_text(half) if half is not None else ''
        elif key == 'predicted_htft':
            prediction = str(raw).strip()
            if not re.fullmatch(r'[胜平负]{2}', prediction):
                prediction = ''
            value = _wdl(half) + _wdl(actual) if half is not None and actual is not None else ''
        else:
            prediction = str(raw).strip()
            if prediction not in ('是', '否'):
                prediction = ''
            value = ('是' if actual[0] > 0 and actual[1] > 0 else '否') if actual is not None else ''
        add(key, label, prediction, value)

    ml = _d(info.get('ml_prediction'))
    reference = _d(ml.get('reference'))
    disabled = ml.get('enabled') is False and not ml.get('used') and not reference
    ml_source = ml
    if not disabled:
        explicit = _score_prediction(ml.get('preferred_score') or info.get('ml_preferred_score'))
        tops = _ml_scores(ml.get('top_scores'))
        if not explicit and not tops and reference:
            ml_source = reference
            explicit = _score_prediction(reference.get('preferred_score'))
            tops = _ml_scores(reference.get('top_scores'))
        ordered = []
        if explicit:
            ordered.append(explicit)
        for score, _prob in tops:
            if score not in ordered:
                ordered.append(score)
        add_score('ml_score_first', '机器学习首选比分', ordered[0] if ordered else '', 'ml')
        add_score('ml_score_second', '机器学习次选比分', ordered[1] if len(ordered) > 1 else '', 'ml')

        lam = _d(ml_source.get('poisson_lambda'))
        if not lam and reference:
            lam = _d(reference.get('poisson_lambda'))
        distribution: dict[tuple[int, int], float] = {}
        lh, la = _num(lam.get('home')), _num(lam.get('away'))
        if lh is not None and la is not None and lh > 0 and la > 0:
            from blade_ml_engine import calc_bivariate_poisson_matrix
            for score, prob in calc_bivariate_poisson_matrix(lh, la, max_goals=10).items():
                pair = parse_score(score)
                if pair is not None:
                    distribution[pair] = prob

        ml_wdl: dict[str, float] = {}
        for key, prob in _d(ml.get('xgb_1x2_probs')).items():
            side = _normalize_wdl(key)
            number = _num(prob)
            if side and number is not None:
                ml_wdl[side] = number
        if not ml_wdl:
            for pair, prob in distribution.items():
                side = _wdl(pair)
                ml_wdl[side] = ml_wdl.get(side, 0.0) + prob
        add('ml_wdl', '机器学习胜平负', _unique_best(ml_wdl, lowest=False) if ml_wdl else '',
            actual_wdl, group='ml')

        def ml_side(margin_fn, positive: str, negative: str) -> str:
            if not distribution:
                return ''
            totals = {positive: 0.0, negative: 0.0}
            for pair, prob in distribution.items():
                side, _display = _settle(margin_fn(pair), positive, negative)
                if side in totals:
                    totals[side] += prob
            return _unique_best(totals, lowest=False)

        add_ou('ml_ou', '机器学习大小球', ou_line,
               ml_side(lambda p: sum(p) - ou_line, '大球', '小球') if ou_line is not None else '',
               'ml')
        ml_goals: dict[str, float] = {}
        for pair, prob in distribution.items():
            label = _goal_label(sum(pair))
            ml_goals[label] = ml_goals.get(label, 0.0) + prob
        add('ml_total_goals', '机器学习总进球',
            _unique_best(ml_goals, lowest=False) if ml_goals else '', actual_goals, group='ml')
        add_ah('ml_ah', '机器学习亚盘', ah_line,
               ml_side(lambda p: p[0] - p[1] + ah_line, '主赢盘', '客赢盘') if ah_line is not None else '',
               'ml')
    else:
        add_score('ml_score_first', '机器学习首选比分', '', 'ml')

    return {
        'match': str(info.get('match') or info.get('cn_name') or '未知'),
        'actual_score': _score_text(actual) if actual is not None else '',
        'source': SOURCE if result else '',
        'used': used,
        'rows': rows,
    }


def _row_line(row: dict[str, Any]) -> str:
    prediction = row['prediction'] or '未预测'
    actual = row['actual'] or '—'
    line = f"比对·{row['label']}：预测 {prediction}｜实际 {actual}｜{row['status']}"
    if row['correct'] is True:
        line += f' {GREEN}'
    return line


def text_lines(info: Any, *, indent: str = '', group: str | None = None,
               include_match: bool = False) -> list[str]:
    pack = compare(info)
    title = TITLE
    if include_match:
        name = re.sub(r'\s+vs\.?\s+', ' 对 ', pack['match'], flags=re.IGNORECASE)
        title += name
    if pack['actual_score']:
        head = f"{title}实际比分 {pack['actual_score']}（API-Football）"
    else:
        head = f'{title}{MISSING_ACTUAL}'
    lines = [indent + head]
    for row in pack['rows']:
        if group is not None and row['group'] != group:
            continue
        lines.append(indent + _row_line(row))
    return lines


def batch_text(completed: Any, *, group: str | None = None) -> str:
    if isinstance(completed, dict):
        items = list(completed.values())
    elif isinstance(completed, (list, tuple)):
        items = list(completed)
    else:
        items = []
    blocks = [
        '\n'.join(text_lines(info, group=group, include_match=True))
        for info in items if isinstance(info, dict)
    ]
    return '\n\n'.join(blocks)


def html_table(info: Any, *, group: str | None = None) -> str:
    pack = compare(info)
    esc = lambda value: html.escape(str(value), quote=True)
    if pack['actual_score']:
        head = f"实际比分 {pack['actual_score']}（API-Football）"
    else:
        head = MISSING_ACTUAL
    body = []
    for row in pack['rows']:
        if group is not None and row['group'] != group:
            continue
        correct = row['correct'] is True
        style = (
            'background-color:#dcfce7;color:#166534;font-weight:600;'
            if correct else ''
        )
        cell = 'padding:6px 8px;border-bottom:1px solid rgba(128,128,128,.25);text-align:left;'
        values = (
            row['label'],
            row['prediction'] or '未预测',
            row['actual'] or '—',
            row['status'],
        )
        body.append(
            f'<tr data-correct="{"true" if correct else "false"}">'
            + ''.join(f'<td style="{cell}{style}">{esc(value)}</td>' for value in values)
            + '</tr>'
        )
    header = ''.join(
        f'<th style="padding:6px 8px;text-align:left;border-bottom:1px solid rgba(128,128,128,.4);">{name}</th>'
        for name in ('项目', '预测', '实际', '比对')
    )
    return (
        f'<div style="margin-bottom:12px;overflow-x:auto;">'
        f'<div style="font-weight:600;margin-bottom:4px;">{esc(pack["match"])}｜{esc(head)}</div>'
        f'<table style="width:100%;border-collapse:collapse;"><thead><tr>{header}</tr></thead>'
        f'<tbody>{"".join(body)}</tbody></table></div>'
    )


def strip_generated_marks(text: Any) -> str:
    """模型正文中的绿色标记不可信；绿色只由程序比对结果生成。"""
    return str(text or '').replace(GREEN, '')


def report_html(text: Any) -> str:
    """把已保存的文字报告转成界面内容，正确的比对行标绿。"""
    out = []
    for line in str(text or '').replace('\x0c', '\n').split('\n'):
        escaped = html.escape(line, quote=True)
        stripped = line.strip()
        if (
            stripped.startswith('比对·')
            and stripped.endswith(f'｜正确 {GREEN}')
            and '预测 未预测｜' not in stripped
            and '｜实际 —｜' not in stripped
        ):
            out.append(
                '<div style="background-color:#dcfce7;color:#166534;font-weight:600;">'
                + escaped + '</div>'
            )
        else:
            out.append('<div>' + (escaped or '&nbsp;') + '</div>')
    return '<div style="white-space:pre-wrap;overflow-wrap:anywhere;">' + ''.join(out) + '</div>'
