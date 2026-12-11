"""31 项比分归因规则（用户 2026-12-10 逐条给定）的唯一实现层。

## 为什么单独一个模块

用户这套规则有**三层，不能互相顶替**（分层裁决见
`internal/2026-12-10-attribution-rules-spec.md` §五）：

1. `static_matrix_type(score)` —— 纯字符串的 31 项固定表，返回
   `市短 / 市热 / 缺赔 / 未知`。这是**矩阵「分类」的唯一来源**，任何动态
   逻辑都不得改写它。用途**只有两项**（用户 2026-12-11 裁决收窄）：
   分类标签、缺赔标记。它**不定方向、不剔除候选、不参与定序**。
2. `dynamic_hot_short(score, odds_ctx)` —— #133 的去水隐含概率差。只负责本场
   排序与归因计数，不改 §1 的类型。
3. 方向判定 —— 有赔率时头向由第 2 层的归因计数得出（用户硬要求）；完全无赔率
   时降级到第 1 层 + 规则 WL-2（按第一候选的胜平负反推），不搞隐式默认方向。

## 静态表为什么既不配定方向、也不配定序

31 项表是**固定**的：胜 = 市短 4 + 市热 5 + 缺赔 4，平 = 2 + 2 + 1，
负 = 市短 6 + 市热 3 + 缺赔 4。三向只数每场都一样，所以：

* 拿它定方向 → 头向每场恒为负（旧 `static_only_direction()` 正是如此，已删）；
* 拿它分两组再交错定序 → 顺序只由表的书写形状决定，与场次无关；
* 拿它的「缺赔」格去剔除候选 → 剔掉的不是「本场没有报价」的比分。

用户 2026-12-11 裁决三项全禁。本模块里**唯一**的定序依据是本场动态去水概率差
（`dynamic_hot_short` 的 `dynamic_diff`）；缺赔只做标记，剔除只依据「本场无该
比分报价」这一事实（行上的 `missing`）。

## 规则编号与函数

| 规则 | 含义 | 落点 |
|---|---|---|
| W-1 | 归因头为 胜 → 有效方向 胜，候选优先取胜向市热+市短双组 | `_direction_from_head` |
| L-1 | 归因头为 负 → 有效方向 负，同上 | `_direction_from_head` |
| WL-2 | 无归因头 → 按第一候选的胜平负反推，不隐式默认 | `_direction_from_first_candidate` |
| D-1 | 归因头为 平 → 直接定平 | `_direction_from_head` |
| D-2 | 胜负信号接近 → 平作为**并行方向**（不替换） | `_parallel_draw` |
| D-3 | 定平后按低进球/对攻分流市短·平与市热·平 | `_draw_candidates` |
| O-1 | 唯一锁源：只认 operator 显式锁 | `_operator_override` |
| O-2 | 禁自动加锁：本模块绝不生成锁 | `decide_attribution`（只读） |

返回值里每一项都带 `rule` 字段，可直接回溯到上表。

## 生产入口

`UnifiedConvergenceArbitrator.arbitrate`（`app_v84_hermes`）每场都按
`arbitration_inputs` → `order_engine_survivors` → `settle_arbitration` 走一遍
本模块：头向取 `score_direction_v3` 的方向，候选取仲裁的模块推荐比分，
锁取仲裁的同一把锁。只有 O-1 / W-1 / L-1 / D-1 定出方向且方向内有候选时
才改写仲裁比分；各规则在 v3 下还剩多少决定权见 `V3_RULE_RELATION`。
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import score_matrix_attribution as _sma

# 历史：这里曾有 ``STATIC_DIRECTION_COUNTS = {'胜': 13, '平': 5, '负': 13}``、
# ``STATIC_HEAD_DIRECTION = '负'`` 与一个 ``static_only_direction()``——后者把
# 「静态表只数最多者」当无赔率模式的方向。三样都是「用静态 31 项目录定方向」：
# 目录形状固定（13/5/13），所以头向每场恒为负。用户 2026-12-11 裁决整段删除；
# 无赔率模式的唯一出口是 WL-2（按第一候选的胜平负反推）。
#
# 同一轮裁决还删/改了两个同类的固定刻度：
#   * ``D2_GAP_MAX = 1``  —— D-2 的「胜/负信号接近」阈值，改为本场三向只数的
#                            两两差分布（见 ``calibrate_parallel_gap_threshold``）；
#   * ``D3_ATTACK_TOTAL_GOALS_MIN = 2.75`` —— 「对攻」阈值，改为与本场候选池
#                            比分的平均总进球比较（见 ``_is_attacking``）；
#   * ``D2_PARALLEL_LIMIT = 2`` 是没人读的死常量（并行方向恒为「平」一个），删除。

#: D-2 标定所需的最少样本数（三个方向都要在归因侧有只数）。
D2_MIN_SAMPLES = 3

#: **W-1 / L-1 的组序**，逐字取自规则原文
#: （`internal/2026-12-10-attribution-rules-spec.md`）：
#:
#: * 第 37 行 W-1：「优先在 **市热·胜**（1-0/2-0/2-1/3-0/3-2）**与 市短·胜**
#:   （3-1/4-0/4-1/4-2）中匹配候选」→ 市热在前；
#: * 第 38 行 L-1：「优先在 **市短·负**（0-1/0-2/0-3/0-4/1-4/2-4）**与 市热·负**
#:   （1-2/1-3/2-3）中匹配候选」→ 市短在前。
#:
#: ## 两向的先后**不同，不许统一**
#:
#: 把两向都写成「市热在前」看起来更整齐，但那等于把 L-1 的第一候选换成市热组
#: 的头项，与原文的优先顺序相反——又一次「先定方向再判比分」。2026-12-10 接线
#: 第一版就是这么错的（`test_lock_arbitration_vote` 期望 0-2、实得 1-2）。
#: 常量写在这里、并附原文行号，是为了防止以后有人「顺手统一」。
GROUP_ORDER_W1: tuple[str, str] = ('市热', '市短')
GROUP_ORDER_L1: tuple[str, str] = ('市短', '市热')


def group_order_for(direction: str) -> tuple[str, str]:
    """该方向的**组序**（W-1 市热在前 / L-1 市短在前）。平局不适用，返回空元组。"""
    if direction == '胜':
        return GROUP_ORDER_W1
    if direction == '负':
        return GROUP_ORDER_L1
    return ()


#: 规则 D-3 的两组平局比分（用户给定，不许改写）。
DRAW_SHORT_SCORES: tuple[str, ...] = ('0-0', '1-1')
DRAW_HOT_SCORES: tuple[str, ...] = ('2-2', '3-3')


# --------------------------------------------------------------------------- #
# 第 1 层：静态矩阵类型（纯字符串）
# --------------------------------------------------------------------------- #
def static_matrix_type(score: Any) -> str:
    """比分 → `市短 / 市热 / 缺赔 / 未知`。**纯字符串，不看任何赔率。**

    31 项表来自 `score_matrix_attribution`（用户 2026-12-09 逐字给定的同一份
    目录），本函数不另立一份常量：两套表一旦分叉，同一个比分就有两个分类。

    表外的比分（例如 `3-3` 之外的 `4-4`、`6-0`）一律 `未知`，**不得静默归入
    市短或市热**——那是「这张表没有这一格」，不是「这一格属于某一侧」。
    """
    return str(_sma.identify_score(score).matrix_type)


def static_direction(score: Any) -> str:
    """比分 → 胜/平/负。表内按表；表外按主客进球数推；`X其它` 按字面。"""
    tag = _sma.identify_score(score)
    return str(tag.direction or '')


def static_baseline(score: Any) -> dict[str, Any]:
    """静态基线归属（留痕用）：类型 + 方向 + 是否在 31 项表内。"""
    tag = _sma.identify_score(score)
    return {
        'score': str(tag.score),
        'static_matrix_type': str(tag.matrix_type),
        'static_direction': str(tag.direction or ''),
        'static_in_31': bool(tag.is_known_31),
        'static_label': f'静态基线：{tag.matrix_label}',
    }


# --------------------------------------------------------------------------- #
# 第 2 层：动态本场归属（去水概率差）
# --------------------------------------------------------------------------- #
def dynamic_hot_short(score: Any, odds_ctx: Any = None) -> dict[str, Any]:
    """本场该比分的偏热/偏冷与幅度（第 2 层，只回答「本场」）。

    `odds_ctx` 由调用方给，支持两种形状：

    * `{'rows': [...]}` —— 31 表现成行（`_raw_odds_rows` 的产物或其上游），
      本函数自己按 `split_hot_short` 切；
    * `{'pool_by_score': {比分: '市热'|'市短'|'不在池'}}` —— 调用方已经切好。

    没有赔率上下文时返回 `available=False`，**不猜**：缺赔项本来就没有独立的
    市均报价，拿动态层去判它们冷热是无源之判。
    """
    text = _sma._normalize_score(score)
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    pool_by_score = ctx.get('pool_by_score')
    if isinstance(pool_by_score, dict) and text in pool_by_score:
        label = str(pool_by_score[text] or '')
        return {
            'available': True,
            'dynamic_pool': label,
            'dynamic_diff': None,
            'dynamic_rank': None,
            'source': 'pool_by_score',
        }
    rows = ctx.get('rows')
    if isinstance(rows, (list, tuple)) and rows:
        import blade_deepseek_pipeline as _pipe  # 惰性：避免与 pipeline 循环导入

        analyzer = _pipe.DeepSeekAnalyzer
        diff_of = {str(r['score']): analyzer._row_prob_diff(r) for r in rows if r.get('score')}
        parts = analyzer.split_hot_short([r for r in rows if isinstance(r, dict)])
        hot = [str(r['score']) for r in parts['hot']]
        short = [str(r['score']) for r in parts['short']]
        hot.sort(key=lambda s: (-(diff_of.get(s) or 0.0), s))
        short.sort(key=lambda s: ((diff_of.get(s) or 0.0), s))
        if text in hot:
            return {'available': True, 'dynamic_pool': '市热',
                    'dynamic_diff': diff_of.get(text),
                    'dynamic_rank': hot.index(text) + 1,
                    'dynamic_group_n': len(hot), 'source': 'split_hot_short'}
        if text in short:
            return {'available': True, 'dynamic_pool': '市短',
                    'dynamic_diff': diff_of.get(text),
                    'dynamic_rank': short.index(text) + 1,
                    'dynamic_group_n': len(short), 'source': 'split_hot_short'}
        return {'available': True, 'dynamic_pool': '不在池',
                'dynamic_diff': diff_of.get(text), 'dynamic_rank': None,
                'dynamic_group_n': 0, 'source': 'split_hot_short'}
    return {'available': False, 'dynamic_pool': '', 'dynamic_diff': None,
            'dynamic_rank': None, 'dynamic_group_n': 0, 'source': 'no_odds_ctx'}


# --------------------------------------------------------------------------- #
# 第 3 层：方向判定
# --------------------------------------------------------------------------- #
def _direction_from_head(head: Any, signals: Any) -> dict[str, Any]:
    """W-1 / L-1 / D-1：归因头直定方向。"""
    head = str(head or '').strip()
    if head == '胜':
        return {'direction': '胜', 'rule': 'W-1',
                'reason': '归因头向为胜，有效方向定为胜（W-1）',
                'from_counts': True}
    if head == '负':
        return {'direction': '负', 'rule': 'L-1',
                'reason': '归因头向为负，有效方向定为负（L-1）',
                'from_counts': True}
    if head == '平':
        return {'direction': '平', 'rule': 'D-1',
                'reason': '归因头向为平，直接定平（D-1）',
                'from_counts': True}
    return {'direction': '', 'rule': '', 'reason': '', 'from_counts': False}


def head_direction_from_attribution(attribution: Any) -> dict[str, Any]:
    """从 `count_attribution` 的产物取归因头向（第 2 层的计数，不改类型）。

    归因侧 = 市短或市热；头向 = 该侧三个方向里只数**唯一**最多的那一个。
    `均衡` / `缺源` 一律返回空头向——那两种情形的定义就是「只数不指定方向」。

    ## 并列时不给头向（用户 2026-12-11 第 7 条）

    历史实现是：

        for direction in ('胜', '平', '负'):
            if counts[direction] == best:
                head = direction
                break

    那等于「并列就按书写次序取胜 > 平 > 负」——一个与场次无关的隐式优先级。
    实测 `胜 == 负` 时，市热侧与市短侧都返回「胜」；载荷接线把归因头向当主推
    方向用，于是并列场合被系统性地推向「胜」。

    现在与 `choose_direction` 同一口径：并列最高时 `head=''`、`tied=[并列者]`、
    `available=True`（归因侧确实有只数，只是不指定唯一方向），`reason` 点名并列。
    调用方拿不到唯一头向时必须显式降级（退回 WL-2 或标 degraded），**不许猜**。
    """
    attr = attribution if isinstance(attribution, dict) else {}
    side = str(attr.get('side') or '')
    per = attr.get('per_direction') if isinstance(attr.get('per_direction'), dict) else {}
    if side not in ('市短', '市热'):
        return {'head': '', 'side': side, 'counts': {'胜': 0, '平': 0, '负': 0},
                'gap': None, 'available': False, 'tied': [],
                'reason': f'归因侧={side or "未形成"}，只数不指定方向'}
    key = 'short' if side == '市短' else 'hot'
    counts = {d: int((per.get(d) or {}).get(key, 0) or 0) for d in ('胜', '平', '负')}
    best = max(counts.values())
    # 达到最高只数的方向。只有**两个以上**才叫并列，此时不给头向。
    top_dirs = [d for d in ('胜', '平', '负') if counts[d] == best] if best > 0 else []
    tied = top_dirs if len(top_dirs) > 1 else []
    head = top_dirs[0] if len(top_dirs) == 1 else ''
    # 判据口径：归因侧只数差（本项目定义；原文未定义量纲）。
    gap_counts = abs(counts['胜'] - counts['负'])
    # 独立读数：diff 口径（逐方向 short − hot），只供复盘对照。
    gap_diff = None
    if isinstance(per.get('胜'), dict) and isinstance(per.get('负'), dict):
        try:
            gap_diff = abs(int(per['胜'].get('diff', 0)) - int(per['负'].get('diff', 0)))
        except (TypeError, ValueError):
            gap_diff = None

    if head:
        reason = f'{side}侧只数 胜{counts["胜"]}／平{counts["平"]}／负{counts["负"]}'
    elif tied:
        reason = (
            f'{side}侧只数 胜{counts["胜"]}／平{counts["平"]}／负{counts["负"]}：'
            f'{"、".join(tied)} 并列最高，不指定唯一头向'
        )
    else:
        reason = f'{side}侧三向只数全为 0，不指定方向'

    return {
        'head': head,
        'side': side,
        'counts': counts,
        # `tied` 只在**真正并列**（≥2 个方向同达最高）时非空；唯一最大时为空。
        'tied': tied,
        'gap': gap_counts,
        # `gap_diff` 是 diff 口径的独立读数，**不参与判定**。
        'gap_diff': gap_diff,
        # 归因侧存在即 available=True；`head` 为空表示「有只数但没有唯一头向」。
        'available': True,
        'reason': reason,
    }


def _direction_from_first_candidate(scores: Sequence[Any],
                                    odds_ctx: Any = None) -> dict[str, Any]:
    """WL-2：没有归因头时，按**第一候选**的胜平负反推方向。

    「第一候选」= 有赔率上下文时按池内理论概率最高者，没有时按调用方给的顺序
    首位。刻意**没有**「默认取平」或「默认取胜」这一层：那正是用户点名禁止的
    隐式默认。**也不再用静态表只数定方向**——静态表形状固定（13/5/13），拿它
    定方向等于每场恒判同一个方向。
    """
    ordered = [str(s) for s in (scores or []) if str(s or '').strip()]
    if not ordered:
        return {'direction': '', 'rule': 'WL-2',
                'reason': '无候选比分可反推方向（WL-2 不猜）', 'from_counts': False}
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    probs = ctx.get('probs') if isinstance(ctx.get('probs'), dict) else {}
    if probs:
        first = max(ordered, key=lambda s: (float(probs.get(s, 0.0) or 0.0),
                                           -ordered.index(s)))
    else:
        first = ordered[0]
    direction = static_direction(first)
    if not direction:
        return {'direction': '', 'rule': 'WL-2',
                'reason': f'第一候选 {first} 推不出胜平负（WL-2 不猜）',
                'from_counts': False, 'first_score': first}
    return {
        'direction': direction,
        'rule': 'WL-2',
        'reason': f'无归因头向，按第一候选 {first} 的胜平负反推为{direction}（WL-2）',
        'from_counts': False,
        'first_score': first,
    }


def calibrate_parallel_gap_threshold(signals: Any) -> dict[str, Any]:
    """D-2「胜/负信号接近」的阈值：**本场三向只数的两两差**（取代 `D2_GAP_MAX=1`）。

    口径：取本场归因侧三向只数的三组两两绝对差，阈值 = 其余两对里较小的那个，
    判据 `|胜−负| < 阈值`（严格小于）。含义是「胜与负的差距，比本场其余两对里
    最紧的那一对还紧」才算接近。

    阈值完全由本场三个只数决定：3 项候选的场次与 13 项候选的场次各按各的尺度
    判「接近」，同一个 gap 数值在两场可以给出相反结论。**没有绝对刻度。**

    三向只数不全、或三组两两差全相等（分不出哪一对最紧）时**不可标定**，
    返回 ``available=False`` + ``missing``，D-2 不触发。
    """
    counts = None
    if isinstance(signals, dict) and isinstance(signals.get('counts'), dict):
        raw = signals['counts']
        if all(isinstance(raw.get(d), (int, float)) and not isinstance(raw.get(d), bool)
               for d in ('胜', '平', '负')):
            counts = {d: float(raw[d]) for d in ('胜', '平', '负')}
    if counts is None:
        return {'available': False, 'missing': ['D-2 阈值不可标定（缺归因侧三向只数）'],
                'threshold': None, 'gap': None, 'pairs': {}}
    if len(counts) < D2_MIN_SAMPLES:
        return {'available': False,
                'missing': [f'D-2 阈值不可标定（三向样本 {len(counts)} < {D2_MIN_SAMPLES}）'],
                'threshold': None, 'gap': None, 'pairs': {}}
    pairs = {
        '胜-平': abs(counts['胜'] - counts['平']),
        '平-负': abs(counts['平'] - counts['负']),
        '胜-负': abs(counts['胜'] - counts['负']),
    }
    others = sorted([pairs['胜-平'], pairs['平-负']])
    if others[0] == others[1] == pairs['胜-负']:
        return {'available': False,
                'missing': ['D-2 阈值不可标定（三组两两只数差全相等，分不出哪一对最紧）'],
                'threshold': None, 'gap': pairs['胜-负'],
                'pairs': {k: round(v, 4) for k, v in pairs.items()}}
    return {'available': True, 'missing': [], 'threshold': round(others[0], 6),
            'gap': round(pairs['胜-负'], 6),
            'pairs': {k: round(v, 4) for k, v in pairs.items()}}


def _parallel_draw(head: Any, signals: Any) -> dict[str, Any]:
    """D-2：胜负信号接近时，把「平」作为**并行方向**纳入（不替换主方向）。

    ## 判据口径

    规则原文只写「胜 与 负 信号接近（差值不超过设定阈值）」，没说量纲。本项目
    定义为归因侧**只数差** `|胜只数 − 负只数|`，阈值由本场三向只数的两两差
    （见 ``calibrate_parallel_gap_threshold``）——**不是固定的 1 只**。
    `gap` 与阈值同源（都来自本场 `counts`），不读调用方另填的数。

    `diff` 口径（逐方向 `short − hot` 之差）作为**独立读数**一并带出
    （键 `gap_diff`），供复盘对照，**不参与判定**。
    """
    if str(head or '') not in ('胜', '负'):
        return {'parallel': [], 'rule': 'D-2', 'triggered': False,
                'reason': '归因头向不是胜/负，D-2 不适用'}
    gap_diff = None
    try:
        gap_diff = signals.get('gap_diff') if isinstance(signals, dict) else None
        gap_diff = int(gap_diff) if gap_diff is not None else None
    except (TypeError, ValueError):
        gap_diff = None
    calib = calibrate_parallel_gap_threshold(signals)
    if not calib['available']:
        return {'parallel': [], 'rule': 'D-2', 'triggered': False,
                'gap': calib.get('gap'), 'gap_diff': gap_diff, 'threshold': None,
                'calibration': calib,
                'reason': '；'.join(calib['missing']) + '，D-2 不判定（不并入平）'}
    gap = calib['gap']
    threshold = calib['threshold']
    if gap >= threshold:
        return {'parallel': [], 'rule': 'D-2', 'triggered': False, 'gap': gap,
                'gap_diff': gap_diff, 'threshold': threshold, 'calibration': calib,
                'reason': (f'胜/负只数差 {gap:g} 不小于本场阈值 {threshold:g}'
                           f'（本场三组两两只数差 {calib["pairs"]}），信号不接近，不并入平')}
    return {
        'parallel': ['平'],
        'rule': 'D-2',
        'triggered': True,
        'gap': gap,
        'gap_diff': gap_diff,
        'threshold': threshold,
        'calibration': calib,
        'reason': (
            f'胜/负只数差 {gap:g} 小于本场阈值 {threshold:g}'
            f'（本场三组两两只数差 {calib["pairs"]}），'
            '把平作为并行方向纳入候选（不替换主方向）（D-2）'
        ),
    }


def _pool_mean_goals_from_ctx(ctx: Any) -> float | None:
    """本场候选池比分的平均总进球（只数有报价的项；不足一项返回 None）。"""
    rows = ctx.get('rows') if isinstance(ctx, dict) else None
    totals: list[float] = []
    for row in (rows or []):
        if not isinstance(row, dict) or row.get('missing'):
            continue
        parts = str(row.get('score') or '').replace('：', '-').replace(':', '-').split('-')
        if len(parts) != 2:
            continue
        try:
            totals.append(float(int(parts[0]) + int(parts[1])))
        except (TypeError, ValueError):
            continue
    return sum(totals) / len(totals) if totals else None


def _is_attacking(odds_ctx: Any) -> dict[str, Any]:
    """D-3 的「偏对攻 / 偏稳健」判定：**λ_total 与本场候选池平均总进球比较**。

    历史：拿 λ_total 与固定值 2.75 比。同一个固定值在候选构成不同的场次上含义
    完全不同（候选全是 1-0/1-1 时 2.6 已是高进球，候选满是 2-1/3-2 时反而是低
    进球），已按用户裁决删除。现在的基线来自本场自己的比分构成。

    λ 缺失时退回「本场市热组里有没有市热·平（2-2/3-3）」——那也是本场数据。
    连市热组都没有、或有 λ 但本场基线标不出时**无法分流**，返回 resolved=False
    由调用方两组并列提示，不默认稳健。
    """
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    total = None
    for key in ('expected_total_goals', 'total_goals_lambda'):
        value = ctx.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total = float(value)
            break
    if total is None:
        lam_h, lam_a = ctx.get('lam_home'), ctx.get('lam_away')
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lam_h, lam_a)):
            total = float(lam_h) + float(lam_a)
    if total is None:
        pool = ctx.get('pool_by_score') if isinstance(ctx.get('pool_by_score'), dict) else {}
        if pool:
            hot_draw_in_pool = any(pool.get(s) == '市热' for s in DRAW_HOT_SCORES)
            return {'attacking': hot_draw_in_pool, 'basis': '市热·平是否在本场市热组',
                    'expected_total_goals': None, 'baseline': None, 'resolved': True}
        return {'attacking': None, 'basis': '缺源（既无 λ 也无本场市热组）',
                'expected_total_goals': None, 'baseline': None, 'resolved': False}
    baseline = _pool_mean_goals_from_ctx(ctx)
    if baseline is None or baseline <= 0:
        return {'attacking': None,
                'basis': (f'λ_total={total:.2f} 但本场候选池平均总进球不可标定，'
                          '无法判对攻'),
                'expected_total_goals': total, 'baseline': baseline, 'resolved': False}
    return {'attacking': total > baseline,
            'basis': f'λ_total {total:.2f} vs 本场候选池平均总进球 {baseline:.2f}',
            'expected_total_goals': total, 'baseline': round(baseline, 6), 'resolved': True}


def _draw_candidates(odds_ctx: Any) -> dict[str, Any]:
    """D-3：定平后按低进球/对攻分流市短·平与市热·平，**不许锁死在 1-1/0-0**。

    `odds_ctx['v3_draw']` 在场（仲裁接入点由 `arbitration_inputs` 放入）时，分流
    **只看 v3** 的 `P_hot|draw = σ(γ1·G_attack + γ2·ΔM_draw)`：λ 阈值
    λ 与本场候选池基线那条判据在这条链上没有决策效力。v3 给不出
    分组时两组并列、标未分流，不回落到 λ 阈值。
    """
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    v3_draw = ctx.get('v3_draw')
    if isinstance(v3_draw, dict):
        pool = [str(s) for s in (v3_draw.get('draw_sub_pool') or [])]
        basis = str(v3_draw.get('matrix_reason') or '')
        if len(pool) == 2:
            high = pool == list(DRAW_HOT_SCORES)
            label = '对攻' if high else '稳健'
            group = '市热·平' if high else '市短·平'
            return {'scores': pool, 'tendency': label,
                    'short_group': list(DRAW_SHORT_SCORES),
                    'hot_group': list(DRAW_HOT_SCORES),
                    'degraded': False,
                    'rule': 'D-3', 'basis': f'v3 分流：{basis}',
                    'reason': f'v3 平局分流（{basis}），平局候选取{group} '
                              f'{pool[0]}／{pool[1]} 整组并列，不选单点（D-3）'}
        return {'scores': list(DRAW_SHORT_SCORES) + list(DRAW_HOT_SCORES),
                'tendency': '未分流',
                'short_group': list(DRAW_SHORT_SCORES),
                'hot_group': list(DRAW_HOT_SCORES),
                'degraded': True,
                'rule': 'D-3', 'basis': f'v3 分流不可用：{basis or "缺 G_attack 或 ΔM_draw"}',
                'reason': ('v3 平局分流不可用：市短·平 0-0／1-1 与市热·平 2-2／3-3 '
                           '两组并列提示，不默认锁死任一组（D-3）')}
    tendency = _is_attacking(odds_ctx)
    if not tendency['resolved']:
        # 缺源：两组平局比分**并列提示**，并明确「未分流」。
        # 不选边就是这条规则的要求——选边等于替市场做了它没给的判断。
        return {'scores': list(DRAW_SHORT_SCORES) + list(DRAW_HOT_SCORES),
                'tendency': '未分流',
                'short_group': list(DRAW_SHORT_SCORES),
                'hot_group': list(DRAW_HOT_SCORES),
                'degraded': True,
                'rule': 'D-3', 'basis': tendency['basis'],
                'reason': ('平局倾向无法分流（缺 λ 且无本场市热组）：'
                           '市短·平 0-0／1-1 与市热·平 2-2／3-3 两组并列提示，'
                           '不默认锁死任一组（D-3）')}
    label = '对攻' if tendency['attacking'] else '稳健'
    scores = list(DRAW_HOT_SCORES) if tendency['attacking'] else list(DRAW_SHORT_SCORES)
    return {'scores': scores, 'tendency': label,
            'short_group': list(DRAW_SHORT_SCORES),
            'hot_group': list(DRAW_HOT_SCORES),
            'degraded': False,
            'rule': 'D-3', 'basis': tendency['basis'],
            'reason': f'倾向={label}（{tendency["basis"]}），'
                      f'平局候选取{"市热·平 2-2／3-3" if tendency["attacking"] else "市短·平 0-0／1-1"}（D-3）'}


def _operator_override(operator_lock: Any) -> dict[str, Any]:
    """O-1：只认 operator 显式锁；O-2：本模块绝不自己造锁。

    `operator_lock` 接受两种形状：裸 `{'locked','direction',...}` 或包一层
    `{'direction_lock': {...}}`。只有 `source == 'operator'` 才算数——这与
    `app_v84_hermes.operator_locked_direction` 同一判据，不另立一套。
    """
    lock = operator_lock if isinstance(operator_lock, dict) else {}
    inner = lock.get('direction_lock') if isinstance(lock.get('direction_lock'), dict) else lock
    source = str(inner.get('source') or '')
    if not inner or not inner.get('locked'):
        return {'active': False, 'locked_by_operator': False, 'lock_source': '',
                'direction': '', 'scores': [], 'rule': 'O-1',
                'reason': '未提供锁（O-2：本模块不自行生成锁）'}
    if source != 'operator':
        return {'active': False, 'locked_by_operator': False, 'lock_source': source,
                'direction': '', 'scores': [], 'rule': 'O-1',
                'reason': f'锁来源={source or "未标注"}，不是 operator，不生效（O-1）'}
    direction = str(inner.get('direction') or '')
    if direction not in ('胜', '平', '负'):
        return {'active': False, 'locked_by_operator': False, 'lock_source': source,
                'direction': '', 'scores': [], 'rule': 'O-1',
                'reason': f'锁方向={direction or "空"} 不在胜平负内，不生效（O-1）'}
    scores = [str(s).replace('：', '-').replace(':', '-').strip()
              for s in (inner.get('scores') or []) if str(s or '').strip()]
    return {
        'active': True,
        'locked_by_operator': True,
        'lock_source': 'operator',
        'direction': direction,
        'scores': [s for s in scores if static_direction(s) == direction],
        'rule': 'O-1',
        'reason': f'operator 显式锁方向={direction}（O-1：唯一锁源）',
    }


# --------------------------------------------------------------------------- #
# 候选筛选
# --------------------------------------------------------------------------- #
def _candidate_universe(
    scores: Sequence[Any], *, allow_missing: bool, odds_ctx: Any = None,
) -> dict[str, Any]:
    """候选宇宙：缺赔**只标记不剔除**（用户 2026-12-11 第 2 条）。

    历史：这里拿静态 31 项目录的 `缺赔` 分类把候选剔出去。那是用**目录的形状**
    当判据——被剔的比分未必本场没有报价，而目录里被划成缺赔的格子即使本场有
    报价也照样被丢掉。现在：

    * 剔除**只**依据「本场没有该比分赔率」这一事实：`odds_ctx['rows']` 里该
      比分的 `missing` 为真，或本场 31 表里没有这一格。
    * 静态 `缺赔` 分类保留为**标记**（`static_missing_odds`），进留痕，不影响
      是否入池。
    * `allow_missing=True` 时不剔除任何项（显式放开），标记照打。
    * 没有赔率上下文时**不做任何剔除**（无法证明某比分本场没报价），
      全部项带 `quote_missing=None`（未知，不是「没缺」）。
    """
    rows = odds_ctx.get('rows') if isinstance(odds_ctx, dict) else None
    quote_state: dict[str, bool] = {}
    if isinstance(rows, (list, tuple)):
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = _sma._normalize_score(row.get('score'))
            if key:
                quote_state[key] = bool(row.get('missing'))
    has_quotes = bool(quote_state)

    kept: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for score in (scores or []):
        text = _sma._normalize_score(score)
        if not text:
            continue
        item = static_baseline(text)
        item['static_missing_odds'] = item['static_matrix_type'] == '缺赔'
        if not has_quotes:
            item['quote_missing'] = None
        elif text in quote_state:
            item['quote_missing'] = quote_state[text]
        else:
            # 本场 31 表里没有这一格：这就是「本场无该比分报价」本身。
            item['quote_missing'] = True
        item['missing_odds'] = bool(item.get('quote_missing'))
        if item['quote_missing'] is True and not allow_missing:
            item['excluded_reason'] = '本场无该比分报价（行情缺失），剔除'
            excluded.append(item)
            continue
        kept.append(item)
    return {'kept': kept, 'excluded': excluded,
            'quote_source': 'rows' if has_quotes else '无赔率上下文'}


#: `decide_trace` 允许出现的规则编号（用户 2026-12-10 给定的八条）。
#: 守卫 `tests/test_rule_layer_ordering_invariants.py` 逐条比对，防止 trace 里
#: 混进没有编号的说明性条目。
TRACE_RULE_IDS: frozenset[str] = frozenset({
    'W-1', 'L-1', 'WL-2', 'D-1', 'D-2', 'D-3', 'O-1', 'O-2',
})


def decide_attribution(
    scores: Any,
    *,
    head_direction: Any = '',
    operator_lock: Any = None,
    odds_ctx: Any = None,
    allow_missing: bool = False,
    first_candidate: Any = '',
    second_candidate: Any = '',
) -> dict[str, Any]:
    """**完整校验/决策函数**：一组比分 → 方向 + 每项归属 + 候选与位次 + 留痕。

    不依赖 Streamlit、不联网、不读写文件，可单独喂一场数据跑出结果。

    ## 输入

    * `scores`：比分字符串序列（引擎候选、候选池、或手工给的一组都行）；
    * `head_direction`：归因头向（`胜/平/负`）。给了就走 W-1 / L-1 / D-1；
      没给就走 WL-2（按第一候选反推）。**没有隐式默认方向**；
    * `operator_lock`：operator 显式锁（O-1）。其它来源的锁不生效（O-2）；
    * `odds_ctx`：第 2 层的赔率上下文，见 `dynamic_hot_short`；另接受
      `probs`（池内理论概率，用于 WL-2 选第一候选）与
      `expected_total_goals` / `lam_home` / `lam_away`（用于 D-3 分流）；
    * `allow_missing`：显式放开缺赔项入池（默认 False）；
    * `first_candidate` / `second_candidate`：引擎已给的两个候选；给了就按它
      的位次出留痕，没有则由本函数按候选列表自己排。

    ## 输出（关键键）

    `effective_direction` / `direction_rule` / `direction_reason` /
    `head_direction` / `parallel_directions` / `locked_by_operator` /
    `lock_source` / `items`（每项含静态基线 + 本场归属）/ `candidates`
    （含位次）/ `rank1_score` / `rank1_matrix_type` / `rank2_score` /
    `rank2_matrix_type` / `rules`（本次命中的规则编号与理由）。
    """
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    score_list = [str(s) for s in (scores or []) if str(s or '').strip()]
    if first_candidate:
        score_list = [str(first_candidate)] + [s for s in score_list if s != str(first_candidate)]
    if second_candidate:
        score_list = [s for s in score_list if s != str(second_candidate)] + [str(second_candidate)]

    rules: list[dict[str, str]] = []

    # ---- 第 1 层：静态基线归属（每项都带，作为并列展示的「分类」）--------
    universe = _candidate_universe(score_list, allow_missing=allow_missing, odds_ctx=ctx)
    items: list[dict[str, Any]] = []
    for baseline in universe['kept']:
        dynamic = dynamic_hot_short(baseline['score'], ctx)
        items.append({
            **baseline,
            # 两套口径并列且**标层名**（用户规则三「口径分离」）：读者必须看得出
            # 这个标签是哪一层的归属，否则「全列命中 / 归因未中」就无法复盘。
            'static_pool_label': f'静态基线（31项目录）：{baseline["static_matrix_type"]}',
            'local_pool_label': f'本场归属（动态）：'
                                f'{dynamic["dynamic_pool"] if dynamic["available"] else "缺源"}',
            'dynamic_pool': dynamic['dynamic_pool'],
            'dynamic_diff': dynamic['dynamic_diff'],
            'dynamic_rank': dynamic['dynamic_rank'],
            'dynamic_available': dynamic['available'],
            # 本场归属（第 2 层）优先；没有赔率时落空，**不拿静态类型顶替**。
            'local_pool': dynamic['dynamic_pool'] if dynamic['available'] else '',
            'local_pool_source': 'dynamic（去水概率差）' if dynamic['available'] else '缺源',
        })
    if universe['excluded']:
        rules.append({'rule': '本场无报价剔除',
                      'reason': (f'{len(universe["excluded"])} 项本场无报价已剔除'
                                 '（可 allow_missing 放开）')})

    # ---- 方向：operator 锁（O-1）> 归因头（W-1/L-1/D-1）> WL-2 ----------
    override = _operator_override(operator_lock)
    if override['active']:
        rules.append({'rule': 'O-1', 'reason': override['reason']})
        effective = override['direction']
        direction_rule = 'O-1'
        direction_reason = override['reason']
    else:
        if str(operator_lock or ''):
            rules.append({'rule': 'O-2', 'reason': override['reason']})
        head = str(head_direction or '').strip()
        signals = head_direction_from_attribution(
            ctx.get('attribution')) if isinstance(ctx.get('attribution'), dict) else {}
        # 归因侧并列最高 → 没有唯一头向。显式记一条，不按书写次序猜一个。
        if signals.get('tied'):
            rules.append({
                'rule': 'ATTR-TIE',
                'reason': (f'归因头向并列（{"、".join(signals["tied"])}）：'
                           f'{signals.get("reason") or ""}；不按书写次序取第一个，'
                           '改用 WL-2（无唯一头向时显式降级）'),
            })
        decided = _direction_from_head(head, signals)
        if decided['direction']:
            rules.append({'rule': decided['rule'], 'reason': decided['reason']})
            effective = decided['direction']
            direction_rule = decided['rule']
            direction_reason = decided['reason']
        elif not head:
            inferred = _direction_from_first_candidate(score_list, ctx)
            rules.append({'rule': 'WL-2', 'reason': inferred['reason']})
            effective = inferred['direction']
            direction_rule = 'WL-2'
            direction_reason = inferred['reason']
        else:
            # head 给了但不在 胜/平/负：不猜，退回 WL-2。
            inferred = _direction_from_first_candidate(score_list, ctx)
            rules.append({'rule': 'WL-2',
                          'reason': f'归因头={head} 不在胜平负内；{inferred["reason"]}'})
            effective = inferred['direction']
            direction_rule = 'WL-2'
            direction_reason = inferred['reason']

    head_used = str(head_direction or '').strip()
    if head_used not in ('胜', '平', '负'):
        head_used = ''

    # ---- D-2 并行方向 ----------------------------------------------------
    signals_for_d2 = head_direction_from_attribution(
        ctx.get('attribution')) if isinstance(ctx.get('attribution'), dict) else {}
    parallel = _parallel_draw(effective, signals_for_d2)
    parallel_dirs = list(parallel['parallel']) if parallel['triggered'] else []
    # 只有**真的触发**才记 D-2。未触发时把「为什么不触发」也塞进 rules，
    # 会让「命中哪些规则」这件事不可数——读者没法区分「触发」与「考虑过」。
    if parallel['triggered']:
        rules.append({'rule': 'D-2', 'reason': parallel['reason']})

    # 方向判定这一层到此结束：快照一份，供生产接线只取「方向为什么是这个」。
    # 候选列表随后会追加「这一项为什么排在候选里」，两类记录不混。
    #
    # 只收**规则编号**（W-1/L-1/WL-2/D-1/D-2/D-3/O-1/O-2）：`decide_trace` 的
    # 契约是「每条都能回溯到一个编号」，把「缺赔默认剔除」这类过滤说明混进去
    # 会让「命中哪些规则」不可数、也会让守卫失去判别力。
    direction_rules = [
        dict(r) for r in rules
        if str(r.get('rule') or '') in TRACE_RULE_IDS
    ]

    # ---- 候选：W-1 / L-1 要求「对应方向的市热与市短两组都可见」------------
    candidates = _build_candidates(
        items, effective=effective, parallel=parallel_dirs, ctx=ctx,
        lock_scores=override['scores'] if override['active'] else [],
    )
    for entry in candidates:
        for extra in entry.get('rules') or []:
            if extra not in rules:
                rules.append(extra)

    # ---- 位次与留痕 ------------------------------------------------------
    rank1 = str(first_candidate or (candidates[0]['score'] if candidates else ''))
    rank2 = str(second_candidate or (candidates[1]['score'] if len(candidates) > 1 else ''))
    if rank1 and rank1 not in [c['score'] for c in candidates]:
        candidates.insert(0, _candidate_entry(rank1, items, effective,
                                              rule='引擎给定第一候选'))

    def _entry_of(score: str) -> dict[str, Any]:
        for cand in candidates:
            if cand['score'] == score:
                return cand
        return {}

    r1 = _entry_of(rank1)
    r2 = _entry_of(rank2)
    ledger = {
        'rank1_score': rank1,
        'rank1_matrix_type': str(r1.get('local_pool') or r1.get('static_matrix_type') or ''),
        'rank1_static_matrix_type': str(r1.get('static_matrix_type') or ''),
        'rank2_score': rank2,
        'rank2_matrix_type': str(r2.get('local_pool') or r2.get('static_matrix_type') or ''),
        'rank2_static_matrix_type': str(r2.get('static_matrix_type') or ''),
        'head_direction': head_used,
        'locked_by_operator': bool(override['locked_by_operator']),
        'lock_source': str(override['lock_source'] or ''),
    }

    return {
        'effective_direction': effective,
        'direction_rule': direction_rule,
        'direction_reason': direction_reason,
        'head_direction': head_used,
        'head_signal': signals_for_d2,
        'parallel_directions': parallel_dirs,
        'draw_tendency': _draw_candidates(ctx) if '平' in ([effective] + parallel_dirs) else {},
        'locked_by_operator': bool(override['locked_by_operator']),
        'lock_source': str(override['lock_source'] or ''),
        'operator_override': override,
        'items': items,
        'excluded': universe['excluded'],
        'candidates': candidates,
        'ledger': ledger,
        'rules': rules,
        'direction_rules': direction_rules,
        **ledger,
    }


def _candidate_entry(score: str, items: list[dict[str, Any]], effective: str,
                     *, rule: str = '') -> dict[str, Any]:
    """单个候选的记录形状：静态基线 + 本场归属 + 层名 + 规则编号。"""
    found = next((i for i in items if i['score'] == _sma._normalize_score(score)), None)
    baseline = found or static_baseline(score)
    local = str(baseline.get('local_pool') or '')
    return {
        'score': str(baseline['score']),
        'static_matrix_type': str(baseline['static_matrix_type']),
        'static_direction': str(baseline['static_direction']),
        'local_pool': local,
        # 两套口径并列且**标层名**：读者必须看得出这是哪一层的归属。
        'local_pool_label': f'本场归属（动态）：{local or "缺源"}',
        'static_pool_label': f'静态基线（31项目录）：{baseline["static_matrix_type"]}',
        'in_effective_direction': bool(effective) and baseline['static_direction'] == effective,
        'missing_odds': bool(baseline.get('missing_odds')),
        'dynamic_diff': baseline.get('dynamic_diff'),
        'rule': rule,
        'rules': [],
    }


def _build_candidates(items: list[dict[str, Any]], *, effective: str, parallel: list[str],
                      ctx: dict[str, Any], lock_scores: list[str]) -> list[dict[str, Any]]:
    """按 W-1 / L-1 / D-3 产出候选；**位次只由本场去水概率差决定**。

    * 主方向：本场归属为市热/市短的两组都要出现（规则三：不得整侧丢弃）；
      组内与组间按本场 `dynamic_diff` 降序。
    * 本场没有去水概率差的比分（缺赔 / 不在池）排在所有有读数项之后，相对次序
      取输入次序——**不拿静态 31 项分类补位**（用户 2026-12-11 第 1 条）。
    * 平局按 D-3 分流追加；operator 锁给的比分排最前（O-1）。
    """
    input_pos = {item['score']: index for index, item in enumerate(items)}
    diff_by_score: dict[str, float] = {}
    for item in items:
        value = item.get('dynamic_diff')
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            diff_by_score[item['score']] = float(value)

    def _key(score: str) -> tuple[float, int, str]:
        diff = diff_by_score.get(score)
        return (-diff if diff is not None else float('inf'),
                input_pos.get(score, 0), score)

    out: list[dict[str, Any]] = []

    def _push(score: str, rule: str, reason: str) -> None:
        if any(c['score'] == score for c in out):
            return
        entry = _candidate_entry(score, items, effective, rule=rule)
        entry['reason'] = reason
        entry['rules'] = [{'rule': rule, 'reason': reason}]
        out.append(entry)

    if lock_scores:
        for score in lock_scores:
            _push(score, 'O-1', 'operator 锁指定的比分（O-1）')

    direction = effective
    if direction in ('胜', '负'):
        rule = 'W-1' if direction == '胜' else 'L-1'
        pools: dict[str, list[str]] = {'市热': [], '市短': []}
        for item in items:
            if item['static_direction'] != direction:
                continue
            pool = str(item.get('local_pool') or '')
            if pool in pools:
                pools[pool].append(item['score'])
        for pool in ('市热', '市短'):
            for score in sorted(pools[pool], key=_key):
                _push(score, rule,
                      f'{direction}向·本场{pool}组，按本场去水概率差定序（{rule}）')
        # 本场没有去水概率差时**不拿静态分类补位**：方向内的项按输入次序留存，
        # 由「留存」规则给出，读者能看出定序依据缺失。
        if not any(out):
            for item in items:
                if item['static_direction'] != direction:
                    continue
                _push(item['score'], rule,
                      f'{direction}向·本场无去水概率差，按输入次序留存（{rule}）')
    elif direction == '平':
        draw = _draw_candidates(ctx)
        for score in draw['scores']:
            if any(i['score'] == score for i in items):
                _push(score, 'D-3', draw['reason'])

    if '平' in parallel and effective != '平':
        draw = _draw_candidates(ctx)
        for score in draw['scores']:
            if any(i['score'] == score for i in items) or not items:
                _push(score, 'D-2',
                      f'胜负信号接近，平作为并行方向纳入（{draw["reason"]}）')

    rest = [i['score'] for i in items if i['score'] not in {c['score'] for c in out}]
    rest.sort(key=_key)
    for score in rest:
        _push(score, '留存', '未进主方向候选，按本场去水概率差留存在后')

    for index, entry in enumerate(out, start=1):
        entry['rank'] = index
    return out


# --------------------------------------------------------------------------- #
# 分列统计
# --------------------------------------------------------------------------- #
def summarize_two_ranks(decisions: Any) -> dict[str, Any]:
    """第一候选与第二候选**分列**统计（市短数/占比、市热数/占比、方向分布）。

    用户规则三：「不得合并成单一笼统数字」。所以这里返回两个独立块，
    不提供任何「合计」字段——有合计就一定会有人拿它当月度指标。
    """
    rows = [d for d in (decisions or []) if isinstance(d, dict)]
    out: dict[str, Any] = {'total': len(rows), 'rank1': {}, 'rank2': {}}
    for label, key in (('rank1', 'rank1_score'), ('rank2', 'rank2_score')):
        short = hot = 0
        directions = {'胜': 0, '平': 0, '负': 0}
        for row in rows:
            score = str(row.get(key) or '')
            if not score:
                continue
            pool = str(row.get('rank1_matrix_type' if key == 'rank1_score'
                               else 'rank2_matrix_type') or '')
            if '市短' in pool:
                short += 1
            elif '市热' in pool:
                hot += 1
            direction = static_direction(score)
            if direction in directions:
                directions[direction] += 1
        filled = short + hot
        out[label] = {
            'short_count': short,
            'hot_count': hot,
            'short_ratio': round(short / filled, 4) if filled else None,
            'hot_ratio': round(hot / filled, 4) if filled else None,
            'direction_counts': directions,
            'denominator': filled,
            'note': ('分子分母只含本场归属可判定的候选；'
                     '静态基线归属另计，两者不互相顶替'),
        }
    return out


# --------------------------------------------------------------------------- #
# 引擎存活集内的规则层定序（生产入口）
# --------------------------------------------------------------------------- #
def _dynamic_order_keys(decision: Any) -> tuple[dict[str, float], dict[str, str]]:
    """从 `decide_attribution` 的结果取本场定序依据。

    返回 `({比分: dynamic_diff}, {比分: 本场归属})`。两项都只来自第 2 层（去水
    隐含概率差）；缺读数的比分**不出现在** `diff_of` 里（而不是补 0），定序时
    排在有读数项之后。两者全空（本场没有任何赔率上下文）时返回 `({}, {})`，
    调用方退回引擎原序，**不拿静态 31 项分类顶替**。
    """
    diff_of: dict[str, float] = {}
    pool_of: dict[str, str] = {}
    items = decision.get('items') if isinstance(decision, dict) else None
    for item in (items or []):
        if not isinstance(item, dict):
            continue
        score = str(item.get('score') or '')
        if not score:
            continue
        pool = str(item.get('local_pool') or '')
        if pool:
            pool_of[score] = pool
        diff = item.get('dynamic_diff')
        if isinstance(diff, (int, float)) and not isinstance(diff, bool):
            diff_of[score] = float(diff)
    return diff_of, pool_of


def order_engine_survivors(
    survivors: Any,
    *,
    head_direction: Any = '',
    operator_lock: Any = None,
    odds_ctx: Any = None,
    engine_ranked: Any = None,
    allow_missing: bool = False,
) -> dict[str, Any]:
    """在**引擎存活集之内**按规则层定序，并交出可回溯的 `decide_trace`。

    ## 边界（用户 2026-12-10 决策一）

    * 候选宇宙 = 引擎五刀跑完的存活集（`survivors`）。本函数**不新增**比分：
      `critical_matrix_engine.py` 一个字不改，五刀照旧产出存活集；
    * 唯一允许越过存活集的入口是 D-2（并行平向）与 D-3（平局分流）——它们要的
      平局比分会从 `survivors` 里已有的项里取，取不到就**不越过**（记
      `blocked`），绝不从池外编一个比分；
    * 头向由归因给出（`head_direction`），operator 锁是唯一覆盖（O-1）。

    返回 `{ranked, primary, secondary, decide_trace, ...}`；`decide_trace` 逐条
    带规则编号，可直接回溯到 W-1/L-1/WL-2/D-1/D-2/D-3/O-1/O-2。
    """
    ctx = dict(odds_ctx) if isinstance(odds_ctx, dict) else {}
    alive = [str(s) for s in (survivors or []) if str(s or '').strip()]
    decision = decide_attribution(
        alive,
        head_direction=head_direction,
        operator_lock=operator_lock,
        odds_ctx=ctx,
        allow_missing=allow_missing,
    )
    trace: list[dict[str, str]] = list(decision.get('direction_rules') or [])

    engine_order = [str(r[0]) if isinstance(r, (list, tuple)) else str(r)
                    for r in (engine_ranked or [])]
    engine_pos = {score: i for i, score in enumerate(engine_order)}

    def _pos(score: str) -> tuple[int, str]:
        return (engine_pos.get(score, len(engine_pos)), score)

    effective = str(decision['effective_direction'] or '')
    parallel = set(decision.get('parallel_directions') or [])

    def _allowed(score: str) -> bool:
        direction = static_direction(score)
        return direction == effective or direction in parallel

    kept = [s for s in alive if _allowed(s)] if effective else list(alive)
    dropped = [s for s in alive if effective and not _allowed(s)]
    if dropped:
        trace.append({
            'rule': decision['direction_rule'] or 'W-1',
            'reason': f'方向={effective}（并行={sorted(parallel)}），'
                      f'存活集内 {len(dropped)} 项方向外不参与定序：{dropped}',
        })

    # ---- 定序：**只用本场动态去水概率差**；静态 31 项目录不参与排序 ----------
    #
    # 历史（用户 2026-12-11 第 1 条点名）：这里拿静态 31 项目录的 `市热` / `市短`
    # 分类把候选分成两组，再按「W-1 市热在前 / L-1 市短在前」交错排列。那个排列
    # 与场次无关——同一批比分在任何一个场次上都排成同一个次序，因为分组依据是
    # 目录的书写形状，不是本场的赔率。已删除。
    #
    # 现在：组标签取**本场**归属（`dynamic_hot_short` 的去水概率差），组内与组间
    # 一律按本场 `dynamic_diff` 降序；没有读数的项排在最后、相对次序取引擎原序。
    # 本场完全没有赔率上下文时退回引擎原序——**也不拿静态分类顶替**。
    diff_of, pool_of = _dynamic_order_keys(decision)
    if diff_of:
        def _dyn_pos(score: str) -> tuple[float, int, str]:
            diff = diff_of.get(score)
            # 本场没有该比分去水概率差（缺赔/不在池）→ 排在所有有读数项之后，
            # 位次由引擎原序决定，不拿 0 冒充「不冷不热」。
            return (-diff if diff is not None else float('inf'),
                    engine_pos.get(score, len(engine_pos)), score)
        kept_sorted = sorted(kept, key=_dyn_pos)
    else:
        kept_sorted = sorted(kept, key=_pos)

    # operator 锁指定的比分（O-1）排在定序最前：那是操作员写下的结论，优先级
    # 高于「本场谁更热」这一层排序；锁以外仍按本场去水概率差。
    lock_lead = [str(x) for x in (decision.get('operator_override') or {}).get('scores') or []
                 if str(x) in set(kept)]

    dynamic_hot = [x for x in kept_sorted if pool_of.get(x) == '市热']
    dynamic_short = [x for x in kept_sorted if pool_of.get(x) == '市短']
    other = [x for x in kept_sorted if pool_of.get(x) not in ('市热', '市短')]
    ordered: list[str] = []
    if effective in ('胜', '负') and dynamic_hot and dynamic_short:
        # W-1 / L-1 要求「该方向两侧都可见」。组序仍按规则原文（W-1 市热在前 /
        # L-1 市短在前，见 `GROUP_ORDER_W1` / `GROUP_ORDER_L1`），但**组内的先后
        # 与分组本身都来自本场去水概率差**——把静态表整体倒转不改变任何结果。
        _order = group_order_for(effective)
        _by_pool = {'市热': dynamic_hot, '市短': dynamic_short}
        first_group = _by_pool.get(_order[0], dynamic_hot)
        second_group = _by_pool.get(_order[1], dynamic_short)
        for pair in zip(first_group, second_group):
            ordered.extend([x for x in pair if x not in ordered])
        ordered.extend([x for x in first_group + second_group if x not in ordered])
        trace.append({
            'rule': 'W-1' if effective == '胜' else 'L-1',
            'reason': (f'{effective}向：本场市热组 {dynamic_hot} 与本场市短组 '
                       f'{dynamic_short} 按去水概率差交错，两组均可见'),
        })
    else:
        ordered = kept_sorted
    ordered.extend([x for x in other if x not in ordered])

    if lock_lead:
        ordered = lock_lead + [x for x in ordered if x not in lock_lead]
        trace.append({
            'rule': 'O-1',
            'reason': f'operator 锁指定的比分 {lock_lead} 排在定序最前（O-1）',
        })

    # D-3：方向=平时，把平局两组都提到前面并标分流结果。
    if effective == '平':
        draw = decision.get('draw_tendency') or {}
        wanted = list(draw.get('scores') or [])
        draw_scores = [s for s in wanted if s in set(alive)]
        blocked = [s for s in wanted if s not in set(alive)]
        if draw_scores:
            ordered = draw_scores + [s for s in ordered if s not in set(draw_scores)]
        if blocked:
            trace.append({
                'rule': 'D-3',
                'reason': f'分流倾向={draw.get("tendency")}，但 {blocked} 不在引擎存活集内，不越过',
            })
        else:
            trace.append({'rule': 'D-3', 'reason': str(draw.get('reason') or '')})

    engine_first = engine_order[0] if engine_order else ''
    primary = ordered[0] if ordered else ''
    replaced = engine_first if engine_first and engine_first != primary else ''
    if replaced:
        trace.append({
            'rule': decision['direction_rule'] or 'WL-2',
            'reason': f'引擎原首位 {replaced} 被替换为 {primary}'
                      f'（{decision["direction_reason"]}）',
        })

    # **不删项**：方向外/未进候选的项仍然留在排序尾部。
    # 上层用 `sorted(完整推演排序_raw) == sorted(完整推演排序)` 钉死「绝不删项」，
    # 把 dropped 从 `ranked` 里去掉会让存活集从 2 项变 1 项，第二候选只能回流
    # 成第一候选（sweep 1000 的 3 组「首选==次选」就是这么来的）。
    for score in dropped:
        if score not in ordered:
            ordered.append(score)

    secondary = next((s for s in ordered[1:] if s != primary), '')
    return {
        'ranked': ordered,
        'primary': primary,
        'secondary': secondary,
        'effective_direction': effective,
        'parallel_directions': sorted(parallel),
        'rank1_score': primary,
        'rank1_matrix_type': static_matrix_type(primary) if primary else '',
        'rank2_score': secondary,
        'rank2_matrix_type': static_matrix_type(secondary) if secondary else '',
        'head_direction': decision.get('head_direction') or '',
        'locked_by_operator': bool(decision.get('locked_by_operator')),
        'lock_source': str(decision.get('lock_source') or ''),
        'decide_trace': trace,
        'replaced_engine_primary': replaced,
        'dropped_out_of_direction': dropped,
        'decision': decision,
    }


# --------------------------------------------------------------------------- #
# 统一收敛仲裁接入点（生产入口：`UnifiedConvergenceArbitrator.arbitrate`）
# --------------------------------------------------------------------------- #
#: 「方向有证据」的四条规则：O-1 是操作员显式锁；W-1 / L-1 / D-1 的头向来自
#: v3 三向得分。只有这四条允许改写仲裁比分。
#:
#: WL-2 不在里面：它是「没有头向时按第一候选反推」，而仲裁的第一候选就是仲裁
#: 原首选——规则层在这条上没有任何新信息，改写只会把 W-1/L-1 的组序硬套到一个
#: 没有方向证据的结论上。
ARBITRATION_EVIDENCE_RULES: frozenset[str] = frozenset({'O-1', 'W-1', 'L-1', 'D-1'})

#: 接到仲裁上之后，各规则编号与核心判别逻辑 v3 的关系（编号全部保留可追溯）。
#: `power` = 该编号在这条链上是否还有决策效力。
V3_RULE_RELATION: dict[str, dict[str, Any]] = {
    'W-1': {'power': True, 'note': '头向改取 v3 三向得分最高者（C-1「归因侧只数最多」作废）；组序市热在前不变'},
    'L-1': {'power': True, 'note': '头向改取 v3 三向得分最高者（C-1 作废）；组序市短在前不变'},
    'WL-2': {'power': True, 'note': 'v3 未判出方向且无人工锁时按第一候选反推；仲裁比分不改写'},
    'D-1': {'power': True, 'note': '平头向只来自 v3：S_draw,prot 超过胜/负两臂'},
    'D-2': {'power': False, 'note': '只数差的本场分位判据在本链上作废，由 v3 的 '
                                   'W_balance=exp(−Δ_wl²/(2τ²)) 进入 S_draw,prot 取代；本链不产生并行平向'},
    'D-3': {'power': True, 'note': '分流改由 v3 P_hot|draw=σ(γ1·G_attack+γ2·ΔM_draw) 给出；'
                                  'λ 对本场候选池均值的判据在本链无决策效力'},
    'O-1': {'power': True, 'note': '唯一锁源：source==operator'},
    'O-2': {'power': True, 'note': '本模块不生成锁；非 operator 锁只留痕'},
}

_DIRECTION_SET = ('胜', '平', '负')


def arbitration_odds_rows(raw_score_odds_list: Any) -> list[dict[str, Any]]:
    """仲裁的 `(score, market_avg, lottery_odds)` 行 → 31 表行（`_raw_odds_rows` 的形状）。

    仲裁侧的行出自 `ScoreOddsAnalyzer.frame_from_odds`，键是 `market_avg` /
    `lottery_odds`；v3 的 `per_match_matrices` / `per_match_dir_metrics` 与第 2 层
    `dynamic_hot_short` 读的是 `_raw_odds_rows` 的行（`market` / `jc` /
    `diff_exact` / `prob_diff`）。这里只换键名，31 项补位与去水概率差交给
    `_raw_odds_rows` 自己算——不另写一份分组判据。
    """
    import blade_deepseek_pipeline as _pipe  # 惰性：避免与 pipeline 循环导入

    if hasattr(raw_score_odds_list, 'to_dict'):
        raw_score_odds_list = raw_score_odds_list.to_dict(orient='records')
    by_score: dict[str, dict[str, Any]] = {}
    for row in (raw_score_odds_list or []):
        if not isinstance(row, dict):
            continue
        score = _sma._normalize_score(row.get('score'))
        if not score:
            continue
        market = row.get('market_avg', row.get('market_odds_raw'))
        jc = row.get('lottery_odds', row.get('jc_odds_raw'))
        by_score[score] = {'score': score, 'market_odds_raw': market, 'jc_odds_raw': jc}
    if not by_score:
        return []
    return _pipe.DeepSeekAnalyzer._raw_odds_rows({'rows': list(by_score.values())})


def _v3_snapshot(result: dict[str, Any]) -> dict[str, Any]:
    """`evaluate_match_direction` 的结论 → 规则层留痕用的平铺快照（只读，不判定）。"""
    assessments = result.get('direction_assessments') or {}
    comparison = result.get('matrix_comparison') or {}
    dp = result.get('draw_protection') or {}
    protected = dp.get('protected') or {}
    scarcity = dp.get('scarcity') or {}
    balance = dp.get('balance') or {}
    split = dp.get('split') or {}

    def _per(source: dict[str, Any], key: str) -> dict[str, Any]:
        return {d: source[d][key] for d in _DIRECTION_SET
                if isinstance(source.get(d), dict) and key in source[d]}

    return {
        'available': bool(result.get('available')),
        'degraded': bool(result.get('degraded')),
        'reason': str(result.get('reason') or ''),
        'missing': list(result.get('missing') or []),
        'predicted_direction': str(result.get('predicted_direction') or ''),
        'direction_reason': str(result.get('direction_reason') or ''),
        'scores': _per(assessments, 'score_for_direction'),
        'combined_sum': _per(comparison, 'combined_sum'),
        'short_counts': _per(comparison, 'short_count'),
        'hot_counts': _per(comparison, 'hot_count'),
        'signed_diff': {d: round(float(v), 4) for d, v in _per(assessments, 'signed_diff').items()},
        'deviation': {d: round(float(v), 4) for d, v in _per(assessments, 'deviation').items()},
        'likely_matrix': str(result.get('likely_matrix') or ''),
        'matrix_reason': str(result.get('matrix_reason') or ''),
        'draw_sub_pool': list(result.get('draw_sub_pool') or []) or None,
        'draw_protection': {
            'available': bool(dp.get('available')),
            'missing': list(dp.get('missing') or []),
            's_draw_raw': protected.get('s_draw_raw'),
            'c_draw': scarcity.get('c_draw'),
            'n_draw': scarcity.get('n_draw'),
            'n_bar_non_draw': scarcity.get('n_bar_non_draw'),
            'delta_wl': balance.get('delta_wl'),
            'w_balance': balance.get('w_balance'),
            'b_draw': protected.get('b_draw'),
            'gain_term': protected.get('gain_term'),
            's_draw_prot': protected.get('s_draw_prot'),
            'params': dict(dp.get('params') or {}),
        },
        'split': {k: split.get(k) for k in (
            'available', 'g_attack', 'd_m_draw', 'z', 'p_hot_draw', 'p_short_draw',
            'prefer', 'high_draw', 'reason')},
    }


def _v3_draw_split(snapshot: dict[str, Any]) -> dict[str, Any]:
    """D-3 在本链上的唯一输入：v3 的平局分组。

    v3 判「平」时取它的 `draw_sub_pool`；方向来自别处（例如人工锁「平」）时取 v3
    同一次计算里的分流 `P_hot|draw`——那条公式不依赖 v3 判出的方向。两者都给不出
    时 `draw_sub_pool=None`，`_draw_candidates` 两组并列、不默认任一组。
    """
    pool = snapshot.get('draw_sub_pool')
    if pool:
        return {'draw_sub_pool': list(pool), 'matrix_reason': snapshot.get('matrix_reason') or ''}
    split = snapshot.get('split') or {}
    if split.get('available'):
        high = bool(split.get('high_draw'))
        return {
            'draw_sub_pool': list(DRAW_HOT_SCORES if high else DRAW_SHORT_SCORES),
            'matrix_reason': (f'P_hot|draw={float(split["p_hot_draw"]):.3f}'
                              f'{" ≥ " if high else " < "}0.5，{split.get("prefer") or ""}'),
        }
    return {'draw_sub_pool': None,
            'matrix_reason': '；'.join(str(m) for m in snapshot.get('missing') or [])
            or str(split.get('reason') or '')}


def arbitration_inputs(raw_score_odds_list: Any, *, lam_home: Any = None,
                       lam_away: Any = None) -> dict[str, Any]:
    """仲裁接入点的上游：v3 定方向 → `order_engine_survivors` 的入参。

    方向判定的唯一出口是 `score_direction_v3.evaluate_match_direction`（v3 §4），
    本函数不另判方向，只把它的结论译成规则层的两个入参：

    * `head_direction`：v3 判出 胜/平/负 时取之；`未定` 或本场没有有价 31 表时为空，
      规则层随即走 WL-2（不猜）；
    * `odds_ctx`：`rows`（第 2 层本场归属）、`lam_home/lam_away`、`v3_draw`
      （D-3 只认 v3 的分流）。**不放** `attribution`：那是 C-1 单侧只数的入口，
      放进去会让 `head_direction_from_attribution` 与 D-2 的旧判据重新生效。
    """
    import score_direction_v3 as _v3

    rows = arbitration_odds_rows(raw_score_odds_list)
    result = _v3.evaluate_match_direction(rows, lam_home=lam_home, lam_away=lam_away)
    snapshot = _v3_snapshot(result)
    direction = snapshot['predicted_direction']
    head = direction if direction in _DIRECTION_SET else ''
    odds_ctx: dict[str, Any] = {
        'rows': rows,
        'lam_home': lam_home,
        'lam_away': lam_away,
        'v3_draw': _v3_draw_split(snapshot),
    }
    return {
        'head_direction': head,
        'odds_ctx': odds_ctx,
        'v3': snapshot,
        'priced_rows': sum(1 for r in rows if not r.get('missing')),
    }


def _source_codes() -> dict[str, str]:
    import blade_deepseek_pipeline as _pipe

    dsa = _pipe.DeepSeekAnalyzer
    return {
        'attribution': dsa.DIRECTION_SOURCE_ATTRIBUTION,
        'operator': dsa.DIRECTION_SOURCE_OPERATOR,
        'fallback': dsa.DIRECTION_SOURCE_FALLBACK,
        'unformed': dsa.DIRECTION_SOURCE_UNFORMED,
    }


#: 本链上各来源的展示名。`attribution` 在这条链上的含义是 v3 三向得分（不是
#: C-1 的单侧只数），所以不复用 pipeline 里那句「市热/市短三向只数归因」。
_SOURCE_LABELS: dict[str, str] = {
    'attribution': 'v3 三向得分（同向和 + 均差/偏离度 + 平局保护）',
    'operator': '人工锁（操作员 /方向）',
    'fallback': '无归因头向，按第一候选反推（WL-2）',
    'unformed': '未形成（v3 未判出方向、无人工锁、无可反推的候选）',
}


def settle_arbitration(ordered: dict[str, Any], inputs: dict[str, Any], *,
                       engine_first: Any = '', engine_second: Any = '',
                       lock: Any = None) -> dict[str, Any]:
    """`order_engine_survivors` 的产物 → 仲裁可用的结论（两个比分 + 方向 + 留痕）。

    改写仲裁比分要三条同时成立：

    1. 方向有证据：`direction_rule ∈ ARBITRATION_EVIDENCE_RULES`；
    2. 定序里有方向内的项（`order_engine_survivors` 把方向外的项留在尾部；方向内
       一项都没有时它的首位是方向外的比分——那不是方向内结论，不采用）；
    3. 由此取到的首选非空。

    任一条不成立时仲裁比分与方向原样保留，`reason` 写明没改写的原因。次选只取
    方向内的项；方向内只有一项时次选留空，不拿方向外的项凑数。
    """
    codes = _source_codes()
    decision = ordered.get('decision') if isinstance(ordered.get('decision'), dict) else {}
    snapshot = inputs.get('v3') if isinstance(inputs.get('v3'), dict) else {}
    effective = str(ordered.get('effective_direction') or '')
    rule = str(decision.get('direction_rule') or '')
    allowed = {effective, *(ordered.get('parallel_directions') or [])} - {''}
    ranked = [str(s) for s in (ordered.get('ranked') or [])]
    in_direction = [s for s in ranked if static_direction(s) in allowed]
    primary = in_direction[0] if in_direction else ''
    secondary = in_direction[1] if len(in_direction) > 1 else ''
    engine_first = str(engine_first or '')
    engine_second = str(engine_second or '')

    evidence = rule in ARBITRATION_EVIDENCE_RULES
    applied = bool(evidence and primary)
    if not evidence:
        reason = ('WL-2：v3 未判出方向且无人工锁，按第一候选反推即仲裁原首选；'
                  '规则层不改写仲裁比分')
    elif not primary:
        reason = (f'方向={effective}（{rule}），但仲裁候选 {len(ranked)} 项均在方向外；'
                  '规则层不改写仲裁比分，不拿方向外的项冒充方向内结论')
    elif (primary, secondary) == (engine_first, engine_second):
        reason = f'规则层 {primary}/{secondary or "-"} 与仲裁原首选一致（{rule}）'
    else:
        reason = (f'仲裁原首选 {engine_first or "-"}/{engine_second or "-"} → '
                  f'规则层 {primary}/{secondary or "-"}（{rule}）')

    if rule == 'O-1':
        source = codes['operator']
    elif rule in ('W-1', 'L-1', 'D-1'):
        source = codes['attribution']
    elif effective:
        source = codes['fallback']
    else:
        source = codes['unformed']
    label_key = next((k for k, v in codes.items() if v == source), 'unformed')

    inner = lock if isinstance(lock, dict) else {}
    if isinstance(inner.get('direction_lock'), dict):
        inner = inner['direction_lock']
    lock_dir = str(inner.get('direction') or '')
    lock_dir = {'home': '胜', 'draw': '平', 'away': '负'}.get(lock_dir, lock_dir)
    lock_source = str(inner.get('source') or '')
    lock_present = bool(inner) and bool(inner.get('locked'))
    lock_operator = lock_present and lock_source == 'operator'
    downgraded = ''
    if (lock_present and not lock_operator and lock_dir in _DIRECTION_SET
            and effective and lock_dir != effective):
        downgraded = f'{lock_dir}→{effective}'

    v3_fields = {k: snapshot.get(k) for k in (
        'scores', 'combined_sum', 'signed_diff', 'deviation', 'likely_matrix')}
    trace = [dict(entry) for entry in (ordered.get('decide_trace') or [])]
    for entry in trace:
        if entry.get('rule') == rule and rule in ('W-1', 'L-1', 'D-1'):
            entry['v3'] = v3_fields
            break

    draw_group: list[str] = []
    draw = decision.get('draw_tendency') if isinstance(decision.get('draw_tendency'), dict) else {}
    if effective == '平' and draw and not draw.get('degraded'):
        draw_group = [s for s in (draw.get('scores') or []) if s in ranked]

    return {
        'available': True,
        'applied': applied,
        'reason': reason,
        'final_first': primary if applied else engine_first,
        'final_second': secondary if applied else engine_second,
        'final_direction': effective if applied else '',
        'engine_first': engine_first,
        'engine_second': engine_second,
        'effective_direction': effective,
        'direction_rule': rule,
        'direction_reason': str(decision.get('direction_reason') or ''),
        'source': source,
        'source_label': _SOURCE_LABELS[label_key],
        'parallel_directions': list(ordered.get('parallel_directions') or []),
        'ranked': ranked,
        'in_direction': in_direction,
        'rank1_matrix_type': static_matrix_type(primary) if primary else '',
        'rank2_matrix_type': static_matrix_type(secondary) if secondary else '',
        'draw_group': draw_group,
        'draw_tendency': dict(draw),
        'decide_trace': trace,
        'v3': snapshot,
        'priced_rows': int(inputs.get('priced_rows') or 0),
        'lock': {'present': lock_present, 'direction': lock_dir, 'source': lock_source,
                 'operator': lock_operator, 'downgraded': downgraded},
        'rule_relation': {k: dict(v) for k, v in V3_RULE_RELATION.items()},
    }


def _signed(value: Any, digits: int = 4) -> str:
    try:
        return f'{float(value):+.{digits}f}'
    except (TypeError, ValueError):
        return '-'


def format_arbitration_rules_lines(settled: dict[str, Any]) -> list[str]:
    """仲裁日志里的「归因规则层」几行：方向来源 / v3 读数 / 平局保护 / 定序 / 改写与否。"""
    s = settled if isinstance(settled, dict) else {}
    if not s:
        return []
    tag = '[归因规则层]'
    v3s = s.get('v3') if isinstance(s.get('v3'), dict) else {}
    effective = str(s.get('effective_direction') or '')
    lines = [
        f'{tag} 【方向来源】' + (f'方向={effective}' if effective else '方向=未形成')
        + f'｜来源={s.get("source_label") or "-"}'
        + (f'｜规则={s["direction_rule"]}' if s.get('direction_rule') else '')
    ]
    lock = s.get('lock') if isinstance(s.get('lock'), dict) else {}
    if lock.get('operator'):
        lines.append(f'{tag} 方向来源=人工锁｜方向锁={lock.get("direction") or "-"}（O-1）')
    elif lock.get('downgraded'):
        lines.append(
            f'{tag} 方向锁={lock.get("direction") or "-"}（来源 {lock.get("source") or "未标注"}）'
            f'低于归因方向，未采用：{lock["downgraded"]}（O-2）'
        )

    if not v3s.get('available'):
        lines.append(f'{tag} v3 缺源（{v3s.get("reason") or "本场没有有价 31 表"}），不猜方向，头向留空')
    elif v3s.get('predicted_direction') not in _DIRECTION_SET:
        lines.append(
            f'{tag} v3 方向未定（{"、".join(v3s.get("missing") or []) or v3s.get("reason") or "缺项"}），不猜方向'
        )
    if v3s.get('scores'):
        sc = v3s['scores']
        cs = v3s.get('combined_sum') or {}
        sh = v3s.get('short_counts') or {}
        ht = v3s.get('hot_counts') or {}

        def _cnt(c: dict[str, Any]) -> str:
            return '／'.join(f'{d}{int(c.get(d, 0) or 0)}' for d in _DIRECTION_SET)

        lines.append(
            f'{tag} v3 三向得分 胜/平/负 = '
            + '／'.join(_signed(sc.get(d)) for d in _DIRECTION_SET)
            + f'｜同向和 {"/".join(str(int(cs.get(d, 0) or 0)) for d in _DIRECTION_SET)}'
            + f'｜市短 {_cnt(sh)}｜市热 {_cnt(ht)}'
        )
        dp = v3s.get('draw_protection') or {}
        if dp.get('available'):
            params = dp.get('params') or {}
            lines.append(
                f'{tag} 平局保护 S_draw,prot={_signed(dp.get("s_draw_prot"))} = '
                f'S_draw,raw {float(dp["s_draw_raw"]):.4f}×C_draw {float(dp["c_draw"]):.4f}'
                f' + β {params.get("beta")}×W_balance {float(dp["w_balance"]):.6f}'
                f' + B_draw {_signed(dp.get("b_draw"))}'
                f'（Δ_wl={float(dp["delta_wl"]):.4f}，τ={params.get("tau")}，α={params.get("alpha")}）'
            )
        else:
            lines.append(
                f'{tag} 平局保护 不可评估：{"、".join(dp.get("missing") or []) or "缺项"}'
                '（平这一臂不参与三向比较）'
            )
        if v3s.get('likely_matrix'):
            lines.append(
                f'{tag} 侧别反推={v3s["likely_matrix"]}（{v3s.get("matrix_reason") or "-"}），'
                '只作下游读数，不回写方向'
            )
    group = s.get('draw_group') or []
    draw = s.get('draw_tendency') if isinstance(s.get('draw_tendency'), dict) else {}
    if len(group) == 2:
        lines.append(f'{tag} 平局组 {group[0]}／{group[1]} 整组并列，不选单点（{draw.get("basis") or "D-3"}）')
    elif effective == '平' and draw:
        lines.append(f'{tag} {draw.get("reason") or "平局分流未形成"}')
    ranked = s.get('ranked') or []
    if ranked:
        lines.append(
            f'{tag} 定序 {"、".join(ranked[:8])}{"…" if len(ranked) > 8 else ""}'
            f'｜方向内 {len(s.get("in_direction") or [])} 项'
        )
    trace = s.get('decide_trace') or []
    if trace:
        lines.append(f'{tag} 规则留痕 ' + '｜'.join(
            f'{t.get("rule")}：{t.get("reason")}' for t in trace if isinstance(t, dict)))
    verdict = '已改写' if s.get('applied') else '未改写'
    lines.append(f'{tag} {verdict}：{s.get("reason") or "-"}')
    return lines
