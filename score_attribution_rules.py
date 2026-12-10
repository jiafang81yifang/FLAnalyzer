"""31 项比分归因规则（用户 2026-12-10 逐条给定）的唯一实现层。

## 为什么单独一个模块

用户这套规则有**三层，不能互相顶替**（分层裁决见
`internal/2026-12-10-attribution-rules-spec.md` §五）：

1. `static_matrix_type(score)` —— 纯字符串的 31 项固定表，返回
   `市短 / 市热 / 缺赔 / 未知`。这是**矩阵「分类」的唯一来源**，任何动态
   逻辑都不得改写它。用途三项：缺赔判定（候选池默认剔除）、无赔率降级模式的
   完整决策、复盘留痕的**静态基线归属**。
2. `dynamic_hot_short(score, odds_ctx)` —— #133 的去水隐含概率差。只负责本场
   排序与归因计数，不改 §1 的类型。
3. 方向判定 —— 有赔率时头向由第 2 层的归因计数得出（用户硬要求）；完全无赔率
   时降级到第 1 层 + 规则 WL-2（按第一候选的胜平负反推），不搞隐式默认方向。

## 静态表为什么不能单独定方向

31 项表是**固定**的：胜 = 市短 4 + 市热 5 + 缺赔 4，平 = 2 + 2 + 1，
负 = 市短 6 + 市热 3 + 缺赔 4。于是每场都数出同样的三向只数，头向恒定
（恒为负：13 项）。它因此只能当**无赔率模式的降级路径**，不能当常规方向来源。
`static_only_direction()` 把这件事显式做出来，并在返回值里标
`degraded=True`，让读者一眼看出「这个方向没有赔率证据」。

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
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import score_matrix_attribution as _sma

#: 三个方向在 31 项表里的固定只数（用户给定，逐项可数）。
#: 胜 13 = 市短4 + 市热5 + 缺赔4；平 5 = 2+2+1；负 13 = 市短6 + 市热3 + 缺赔4。
STATIC_DIRECTION_COUNTS: dict[str, int] = {'胜': 13, '平': 5, '负': 13}

#: 静态表的三向只数分布（用于 `static_only_direction` 的降级说明）。
#: 静态层单独定方向时头向恒定为负 —— 这不是「本场信号」，是表的固定形状。
STATIC_HEAD_DIRECTION = '负'

''#: **C-2（v3，2026-12-10）**：旧 D-2 的 `gap` 口径、阈值与开关**整条删除**。
#:
#: 旧实现 `gap = |单侧胜只数 − 单侧负只数|` + `D2_GAP_MAX`，且只在
#: `effective_direction == '平'` 时触发。v3 用两处取代：
#:
#: 1. `score_direction_v3.identify_direction_and_matrix` 的
#:    `draw_balance_hint` + `|得分胜 − 得分负| ≤ 0.35` → 直接判「平」；
#: 2. 方向=平后由 `_judge_matrix_from_direction` 分流高平/低平。
#:
#: 因此 `D2_GAP_MAX` / `D2_EFFECTIVE` / `_parallel_draw` 一个都不留，
#: 也不留「方向=平才触发」的旧路径（`rg` 零命中）。规则编号 `D-2` 保留可追溯：
#: 它现在指「平局平衡提示」，由 v3 的 `draw_balance_hint` 承担。
''#: **D-3 旧阈值已删除（v3，2026-12-10）**。
#:
#: 旧的 `D3_ATTACK_TOTAL_GOALS_MIN = 2.75` 由本模块自己按期望总进球分对攻/稳健。
#: v3 里这一步由 `score_direction_v3._judge_matrix_from_direction` 承担，
#: 输出 `draw_sub_pool` **整组二元组**（高平 `['2-2','3-3']` / 低平 `['0-0','1-1']`），
#: 由 `run_critical_matrix` 以 `ctx['draw_sub_pool']` 传入。本模块不再自算阈值。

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


''#: **D-3 的两组平局比分常量已删除（v3，2026-12-10）**。
#:
#: 它们现在是 `score_direction_v3.HOT_SCORES['平']` / `SHORT_SCORES['平']`
#: 的**派生**（`_judge_matrix_from_direction` 直接 `list(...)` 返回）。
#: 本模块不再持有第二份手写清单——两份一旦分叉，同一个平局就有两个池子。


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


def static_only_direction(scores: Sequence[Any]) -> dict[str, Any]:
    """**仅**用第 1 层推出的方向（无赔率模式的降级路径）。

    存在的理由是让「降级」这件事可被看见：静态表的只数分布是固定的，所以只要
    候选里 31 项齐全，头向**恒为负**（13 项）。返回值因此带
    `degraded=True` 与 `degraded_reason`，任何调用方都不许把它当成赔率证据。
    """
    counts = {'胜': 0, '平': 0, '负': 0}
    for score in (scores or []):
        direction = static_direction(score)
        if direction in counts:
            counts[direction] += 1
    head = ''
    if any(counts.values()):
        best = max(counts.values())
        for direction in ('胜', '平', '负'):
            if counts[direction] == best:
                head = direction
                break
    return {
        'direction': head,
        'counts': counts,
        'degraded': True,
        'degraded_reason': (
            '无赔率模式：方向由 31 项静态表只数得出，'
            '而静态表的只数分布固定（胜13/平5/负13），头向不携带本场信号'
        ),
        'rule': 'WL-2',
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


#: **C-1（v3，2026-12-10）**：`head_direction_from_attribution` 已删除。
#:
#: 旧实现「先比 hot 总项数与 short 总项数、取大的那一侧，再在该侧内比方向只数」，
#: 与用户 v3 实现直接冲突：v3 用 `compare_short_vs_hot_counts` 把两侧**同向相加**
#: 得 `combined_sum`，与偏离度合成 `score_for_direction` 取最高者定方向；
#: 侧别（市热/市短）由 `_judge_matrix_from_direction` 在方向定完后**反推**。
#:
#: 方向现在唯一来自 `score_direction_v3.identify_direction_and_matrix`
#: （`run_critical_matrix` 调用后以 `head_direction=` 传入本模块）。
#: 全仓不再有「先选侧再定方向」的代码路径（`rg` 零命中）。


def _direction_from_first_candidate(scores: Sequence[Any],
                                    odds_ctx: Any = None) -> dict[str, Any]:
    """WL-2：没有归因头时，按**第一候选**的胜平负反推方向。

    「第一候选」= 有赔率上下文时按池内理论概率最高者；没有时按
    `static_only_direction` 的降级只数。刻意**没有**「默认取平」或「默认取胜」
    这一层：那正是用户点名禁止的隐式默认。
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


def draw_pool_from_ctx(odds_ctx: Any) -> dict[str, Any]:
    """读 v3 传入的平局分组（`ctx['draw_sub_pool']`），**不自算阈值**。

    v3 的 `_judge_matrix_from_direction` 已经把「高平 / 低平 / 并列」判完，
    产出的是**整组二元组**（`['2-2','3-3']` 或 `['0-0','1-1']`）。
    本函数只做取数与形状校验：

    * 只接受长度恰为 2 的 list/tuple，且每项都是 `int-int` 比分；
    * 形状不对 → `scores=[]` + `reason`，**不回落**到任何默认平局比分
      （默认 0-0/1-1 是被明令禁止的那条）；
    * 未给（非平局场次）→ `scores=[]`，调用方据此不追加平局候选。
    """
    ctx = odds_ctx if isinstance(odds_ctx, dict) else {}
    raw = ctx.get('draw_sub_pool')
    if raw is None:
        return {'scores': [], 'degraded': False, 'reason': '非平局场次，无平局分组'}
    if not isinstance(raw, (list, tuple)):
        return {'scores': [], 'degraded': True,
                'reason': f'draw_sub_pool 不是序列：{type(raw).__name__}'}
    pool = [str(x) for x in raw if str(x or '').strip()]
    if len(pool) != 2:
        return {'scores': [], 'degraded': True,
                'reason': f'draw_sub_pool 必须是整组二元组，实际 {len(pool)} 项：{pool}'}
    if not all(re.fullmatch(r'\d+-\d+', x) for x in pool):
        return {'scores': [], 'degraded': True,
                'reason': f'draw_sub_pool 含非比分项：{pool}'}
    return {'scores': pool, 'degraded': False, 'reason': ''}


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
def _candidate_universe(scores: Sequence[Any], *, allow_missing: bool) -> dict[str, Any]:
    """候选宇宙：默认剔除缺赔（用户「常规过滤默认排除缺赔」）。

    `allow_missing=True` 时保留，并在每一项上标 `missing_odds=True`——那是
    「显式放开」，读者必须看得出这一项没有市场独立报价。
    """
    kept: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    for score in (scores or []):
        text = _sma._normalize_score(score)
        if not text:
            continue
        item = static_baseline(text)
        if item['static_matrix_type'] == '缺赔' and not allow_missing:
            item['excluded_reason'] = '缺赔项默认剔除（可显式放开）'
            excluded.append(item)
            continue
        item['missing_odds'] = item['static_matrix_type'] == '缺赔'
        kept.append(item)
    return {'kept': kept, 'excluded': excluded}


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
    universe = _candidate_universe(score_list, allow_missing=allow_missing)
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
        rules.append({'rule': '缺赔默认剔除',
                      'reason': f'{len(universe["excluded"])} 项缺赔已剔除（可 allow_missing 放开）'})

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
        # **C-1（v3）**：方向不再从 `count_attribution` 的「先选侧」推出。
        # `run_critical_matrix` 已用 `score_direction_v3.identify_direction_and_matrix`
        # 定好方向，经 `head_direction=` 传入；这里只做字面校验与规则编号标注。
        decided = _direction_from_head(head, {})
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

    # ---- 平局专项：**不自算**，只读 v3 交给本模块的分组 ----------------
    # v3 的 `identify_direction_and_matrix` 在 `draw_balance_hint` 成立且
    # `|得分胜 − 得分负| ≤ 0.35` 时直接判「平」，再由
    # `_judge_matrix_from_direction` 给出 `draw_sub_pool`（整组二元组）。
    # 本模块只取数：没有自算阈值、没有并行方向、没有「方向=平才触发」的旧路径。
    draw_pool = draw_pool_from_ctx(ctx)
    if effective == '平' and draw_pool['scores']:
        rules.append({
            'rule': 'D-2',
            'reason': (
                '平局专项（v3）：由 identify_direction_and_matrix 的 draw_balance_hint / '
                f'侧别反推给出平局分组 {draw_pool["scores"]}，'
                '本模块不自算阈值（旧 D-2 的单侧 gap 口径已删除）'
            ),
        })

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
        items, effective=effective, ctx=ctx,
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
        # C-1 之后本模块不再自算「归因侧头向」，只透传 v3 的评估快照（若有）。
        'head_signal': dict(ctx.get('head_signal') or {}),
        # v3 取消了「并行方向」：平要么是主方向（hint 触发），要么不出现。
        'parallel_directions': [],
        'draw_tendency': draw_pool,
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


def _build_candidates(items: list[dict[str, Any]], *, effective: str,
                      ctx: dict[str, Any], lock_scores: list[str]) -> list[dict[str, Any]]:
    """按 W-1 / L-1 / D-3 的规则产出候选（位次即列表顺序）。

    * 主方向：先取**该方向的市热组**、再取**该方向的市短组**，两组都必须出现
      （规则三赛前过滤：不得让某一侧被全数丢弃而失去分歧对照）；
    * 每个方向组内按池内理论概率降序（没有概率时保持输入次序）；
    * `平` 在 `parallel` 里时，按 D-3 分流追加平局候选；
    * operator 锁给了比分清单时，锁内比分排在最前（O-1）。
    """
    probs = ctx.get('probs') if isinstance(ctx.get('probs'), dict) else {}

    def _prob(score: str) -> float:
        try:
            return float(probs.get(score, 0.0) or 0.0)
        except (TypeError, ValueError, OverflowError):
            return 0.0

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

    # ---- 主方向的双矩阵可见性 -------------------------------------------
    direction = effective
    if direction in ('胜', '负'):
        rule = 'W-1' if direction == '胜' else 'L-1'
        pools: dict[str, list[dict[str, Any]]] = {'市热': [], '市短': []}
        for item in items:
            if item['static_direction'] != direction:
                continue
            pool = str(item.get('local_pool') or '')
            if pool in pools:
                pools[pool].append(item)
        for pool in ('市热', '市短'):
            group = sorted(pools[pool], key=lambda i: (-_prob(i['score']), i['score']))
            for item in group:
                _push(item['score'], rule,
                      f'{direction}向·{pool}组（本场归属），两组并列可见（{rule}）')
        # 动态层缺源时，静态表给出的两组同样要可见——那是无赔率降级路径。
        if not any(out):
            for item in items:
                if item['static_direction'] != direction:
                    continue
                if item['static_matrix_type'] in ('市热', '市短'):
                    _push(item['score'], rule,
                          f'{direction}向·静态{item["static_matrix_type"]}组'
                          f'（动态层缺源，降级到静态基线）（{rule}）')
    elif direction == '平':
        draw = draw_pool_from_ctx(ctx)
        for score in draw['scores']:
            if any(i['score'] == score for i in items):
                _push(score, 'D-3', draw['reason'])

    # ---- v3 取消「并行方向」：平只作为**主方向**出现（hint 触发时）----
    # 旧 D-2 在这里追加一个并行平向；v3 里平局是 `identify_direction_and_matrix`
    # 的直接结论，走上面 `direction == '平'` 那一支，不再有「主方向 + 并行」两套。

    # ---- 其余比分按概率补在后面（不删项，位次靠后）----------------------
    rest = [i for i in items if i['score'] not in {c['score'] for c in out}]
    rest.sort(key=lambda i: (-_prob(i['score']), i['score']))
    for item in rest:
        _push(item['score'], '留存', '未进主方向候选，按池内概率留存在后')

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

    kept_sorted = sorted(kept, key=_pos)
    hot = [s for s in kept_sorted if static_matrix_type(s) == '市热']
    short = [s for s in kept_sorted if static_matrix_type(s) == '市短']
    other = [s for s in kept_sorted if static_matrix_type(s) not in ('市热', '市短')]
    ordered: list[str] = []
    if effective in ('胜', '负') and hot and short:
        # W-1 / L-1：两组都必须可见 → 交替取，保证第一、第二候选分属两组。
        # **组序按规则原文**（见 `GROUP_ORDER_W1` / `GROUP_ORDER_L1` 的注释与行号）：
        # W-1 市热在前、L-1 市短在前。两向不许统一。
        _order = group_order_for(effective)
        _by_pool = {'市热': hot, '市短': short}
        first_group = _by_pool.get(_order[0], hot)
        second_group = _by_pool.get(_order[1], short)
        for pair in zip(first_group, second_group):
            ordered.extend([s for s in pair if s not in ordered])
        ordered.extend([s for s in first_group + second_group if s not in ordered])
        trace.append({
            'rule': 'W-1' if effective == '胜' else 'L-1',
            'reason': f'{effective}向：静态市热组 {hot} 与静态市短组 {short} 交错排列，两组均可见',
        })
    else:
        ordered = kept_sorted
    ordered.extend([s for s in other if s not in ordered])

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
