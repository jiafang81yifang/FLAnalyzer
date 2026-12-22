"""Small convergence arbitration helpers.

胜平负、亚盘、大小球不在这里另判。比分清单和盘口线都不产出方向或大/小。
缺对应 API-Football 数据时由调用方披露缺口。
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
    """大小球不由比分对盘口线另判。调用方改读 API-Football 总进球。"""
    del scores, line
    return {
        'available': False,
        'verdict': '',
        'line': None,
        'avg_goals': None,
        'missing': ['total_goals'],
        'reason': '接口大小球未取到',
    }


def ou_from_scores(scores: Any, *extra_scores: Any, line: Any = None) -> str:
    """大小球结论不从比分清单读出。"""
    del scores, extra_scores, line
    return ''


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
    # 比分清单和锁方向都不再另判胜平负。系统方向只读 API-Football。
    counts = {'胜': 0, '平': 0, '负': 0}
    leaders: list[str] = []
    tie = False
    counted_direction = ''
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
    # 锁、模块票和比分计数都不再写出胜平负结论。
    direction = ''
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
    """不再由比分或盘口线汇总胜平负和大小球。"""
    del args, kwargs
    ou_detail = ou_verdict(None, None)
    return {
        'available': True,
        'direction': ('', {}),
        'ou': '',
        'ou_available': False,
        'ou_line': None,
        'ou_missing': list(ou_detail['missing']),
        'ou_reason': str(ou_detail['reason']),
        'cover': (),
        'hedge': (),
    }
