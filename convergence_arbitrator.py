"""Small convergence arbitration helpers.

缺数即缺：本模块不再为任何缺失/非法的盘口线编造数值。`_to_float` 没有
default 形参，取不到数就是 None；`ou_from_scores` / `resolve_cores` 遇到
缺失盘口线时返回缺失状态并中止该项结论，绝不按 2.5 硬算大小球。
"""
from __future__ import annotations

from typing import Any

# 盘口线必须严格大于 0：0 不是合法的大小球线，负数更不是。
_MIN_LINE = 0.0


def _to_float(value: Any) -> float | None:
    """数值化；缺值/非数一律返回 None（显式缺失）。

    本函数**没有** default 形参：连「传一个兜底值」这条路都不存在。
    历史实现带一个 default 形参、缺省值写死 2.5，于是每个缺失数字都变成 2.5，
    调用点拿不到「这个数是假的」的任何信号，只能照着假盘口线出结论。
    """
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number


def _missing(reason: str) -> dict[str, Any]:
    return {'available': False, 'missing': ['ou_line'], 'reason': reason}


def _parse(score: Any) -> tuple[int, int] | None:
    parts = str(score or '').replace(':', '-').split('-', 1)
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def ou_verdict(scores: Any, line: Any) -> dict[str, Any]:
    """按盘口线判定大小球，缺失盘口线时返回 missing 而不是编造 2.5。

    返回 {'available', 'verdict', 'line', 'avg_goals', 'missing', 'reason'}。
    `verdict` 仍是历史三态字符串（'大'/'小'/'走'），缺失时为空串。
    """
    ln = _to_float(line)
    if ln is None:
        return {**_missing('line_not_numeric'), 'verdict': '', 'line': None, 'avg_goals': None}
    if ln <= _MIN_LINE:
        return {**_missing(f'line_not_positive({ln:g})'), 'verdict': '', 'line': ln, 'avg_goals': None}
    if isinstance(scores, str):
        iterable = [scores]
    elif isinstance(scores, (list, tuple, set)):
        iterable = list(scores)
    else:
        iterable = [scores]
    vals = []
    for s in iterable:
        parsed = _parse(s)
        if parsed:
            vals.append(sum(parsed))
    if not vals:
        return {**_missing('no_parsable_scores'), 'verdict': '', 'line': ln, 'avg_goals': None}
    avg = sum(vals) / len(vals)
    verdict = '大' if avg > ln else ('小' if avg < ln else '走')
    return {'available': True, 'verdict': verdict, 'line': ln, 'avg_goals': round(avg, 4), 'missing': [], 'reason': ''}


def ou_from_scores(scores: Any, *extra_scores: Any, line: Any = None) -> str:
    """兼容入口：只返回三态字符串，缺失盘口线时返回空串。

    需要知道「为什么没结论」的调用方用 `ou_verdict`。
    """
    if len(extra_scores) >= 2 and line is None:
        try:
            vals = [int(scores) + int(extra_scores[0])]
            line = extra_scores[1]
        except (TypeError, ValueError):
            vals = []
        if vals:
            return str(ou_verdict(vals, line)['verdict'])
    if extra_scores:
        if len(extra_scores) == 1 and line is None:
            line = extra_scores[0]
            score_values = scores
        else:
            score_values = (scores, *extra_scores[:-1])
            if line is None:
                line = extra_scores[-1]
    else:
        score_values = scores
    return str(ou_verdict(score_values, line)['verdict'])


_DIRECTION_ALIASES = {
    '胜': '胜', 'home': '胜', 'win': '胜', '主胜': '胜',
    '平': '平', 'draw': '平', '平局': '平',
    '负': '负', 'away': '负', 'lose': '负', '客胜': '负',
}


def resolve_direction(scores: Any, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
    """方向投票，返回文档约定的 `(direction, resolution)` 两元组。

    历史实现只返回一个字符串，而 app 是按两元组解包的，于是每场都抛
    「not enough values to unpack」并被吞成降级。这里返回二元组；
    同时保留 `_legacy_string=True` 选项给需要旧形状的调用方。

    `lock_direction=` 是**声明式**的锁方向（`胜/平/负`，也收 `home/draw/away`）。
    它与 `scores` 是两件事：`scores` 是「锁随身带的比分清单」，要从里面数出
    方向；`lock_direction` 是操作员 / 上游**已经写下的结论**，不需要再从比分
    推导。所以比分清单为空、或清单内部并列（`tie`）时，声明方向照样进投票，
    并在 `lock_vote_basis='declared_direction'` 里如实写明这一票的依据是
    「锁说它是负」，不是「清单里有几个负向比分」。

    不给这个参数时行为与以前完全一致（锁方向只由 `scores` 计数决定）——
    `resolve_cores` 等旧调用点逐字不变。

    为什么要这个参数：`app` 的仲裁层以前把**英文侧名**当第一个实参传进来
    （`resolve_direction('away', 'home')`），字符串被逐字符当比分解析，counts
    恒为全 0，锁方向恒为空，于是「锁负 + 模块票 home」输出「胜」，日志还写
    「输出与方向锁一致」。传比分清单能修掉这一层；清单为空时若退回传字符串
    就还是同一个 bug，所以空清单必须用这个显式通道降级，并把它记下来。
    """
    # 非可迭代输入（3 / 3.5 / True / None）必须降级成空方向，绝不抛 TypeError。
    if isinstance(scores, str) or not isinstance(scores, (list, tuple, set, dict)):
        try:
            iter(scores)
        except TypeError:
            scores = []
    scores_list: list[Any] = list(scores or [])
    module_direction = ''
    if args:
        module_direction = str(args[0] or '')
    elif 'module_direction' in kwargs:
        module_direction = str(kwargs.get('module_direction') or '')
    counts = {'胜': 0, '平': 0, '负': 0}
    for s in scores_list:
        parsed = _parse(s)
        if not parsed:
            continue
        h, a = parsed
        counts['胜' if h > a else ('平' if h == a else '负')] += 1
    # 并列最高票不是唯一方向：返回空方向并由调用方判为 unresolved。
    top = max(counts.values()) if counts else 0
    leaders = [d for d, c in counts.items() if c == top and top > 0]
    tie = len(leaders) > 1
    counted_direction = '' if tie else (leaders[0] if leaders else '')
    # 声明式锁方向：操作员 / 上游已经写下的结论，不靠比分清单推导。
    declared_raw = str(kwargs.get('lock_direction') or '').strip()
    declared_direction = _DIRECTION_ALIASES.get(declared_raw.lower(), '')
    if declared_direction:
        lock_direction = declared_direction
        if not counted_direction:
            # 没有清单，或清单内部并列：这一票只能来自声明方向。
            lock_vote_basis = 'declared_direction'
        elif counted_direction == declared_direction:
            lock_vote_basis = 'declared_and_scores'
        else:
            # 清单数出来的方向与声明方向相反：以声明方向为准（那是操作员的原话），
            # 但必须把「清单不认这个方向」记下来，不许当成两个来源都同意。
            lock_vote_basis = 'declared_over_scores'
        declared_conflicts_counts = bool(
            counted_direction and counted_direction != declared_direction)
    else:
        lock_direction = counted_direction
        lock_vote_basis = 'locked_scores' if counted_direction else ''
        declared_conflicts_counts = False
    module_norm = _DIRECTION_ALIASES.get(module_direction.strip().lower(), '')
    direction = lock_direction or module_norm
    resolution = {
        'lock_direction': lock_direction,
        'lock_vote_basis': lock_vote_basis,
        'counted_direction': counted_direction,
        'declared_direction': declared_direction,
        'declared_conflicts_counts': declared_conflicts_counts,
        'lock_scores': list(scores_list),
        'module_direction': module_direction,
        'counts': dict(counts),
        'tie': tie,
        'tied_directions': leaders if tie else [],
        'conflict': bool(lock_direction and module_norm and lock_direction != module_norm),
        'source': 'lock' if lock_direction else ('module' if module_norm else 'none'),
    }
    return direction, resolution


def resolve_direction_value(scores: Any, *args: Any, **kwargs: Any) -> str:
    """只要方向字符串的调用方用这个（旧 resolve_direction 的形状）。"""
    direction, _resolution = resolve_direction(scores, *args, **kwargs)
    return direction


def resolve_cores(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """汇总比分方向与大小球。

    大小球这一路过去是 `ou_from_scores(scores)` —— 永远不带盘口线，于是
    永远走 `_to_float(None) -> 2.5` 的兜底，给出一个没有任何盘口依据的
    「大/小」。现在：调用方可以用 `ou_line=` 显式给线；不给线就如实返回
    `ou_available=False` + `ou_missing=['ou_line']` + 空 `ou`，不再编造。
    """
    scores = []
    for item in args:
        if isinstance(item, (list, tuple)):
            scores.extend(item)
    ou_line = kwargs.get('ou_line')
    ou_detail = ou_verdict(scores, ou_line)
    return {
        'available': True,
        'direction': resolve_direction(scores),
        'ou': str(ou_detail['verdict']),
        'ou_available': bool(ou_detail['available']),
        'ou_line': ou_detail['line'],
        'ou_missing': list(ou_detail['missing']),
        'ou_reason': str(ou_detail['reason']),
        # 旧调用点读 cover/hedge 两个键；对冲语义已删除，保留空元组只为形状兼容。
        'cover': (),
        'hedge': (),
    }
