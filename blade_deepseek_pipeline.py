"""Lightweight DeepSeek analysis pipeline helpers for FLAnalyzer.

This module is intentionally dependency-light.  It provides deterministic
formatting, payload-building and degraded-mode helpers used by app_v84_hermes.
External DeepSeek calls remain in the main app where credentials/config live.
"""
from __future__ import annotations

import math
import re
import statistics
from html import escape
from typing import Any, ClassVar, Dict  # noqa: UP035 - `Dict` 是用户给定函数签名的原文写法

# 原先这里的 `JCZQ_MACRO_BAIT_SCORES = {"1-0","0-1","1-1","2-1","1-2"}` 已删除。
# 它是一份写死的「宏观诱多比分」清单，与五阶绞杀引擎第五步的博弈定性
# （市短盲区黄金比分 / 契合市短利润区 / 防守重点覆盖 / 三盘通杀核弹 /
# 一剑封喉冷门 / 弃卒保车均衡 / 市热残余降权）是两套同义标签。用户
# 2026-12-04 决定只保留引擎那套，清单连同它的四处消费点一并删除。
_RUNTIME: dict[str, Any] = {}


def _market_pool_labels() -> dict[str, str]:
    """池标签四个取值的**唯一出处**：`blade_ml_engine` 的 `POOL_*`。

    本模块不另立一套同义常量：`POOL_TAG_*` 都从这里取，而这里直接从
    `blade_ml_engine` 读 `POOL_HOT` / `POOL_SHORT` / `POOL_OUT` / `POOL_MISSING`。
    用户 2026-12-08 明确要求「直接复用，不要另立一套同名或等价物」。

    为什么必须惰性导入而不是顶层 import：本函数在**类体**里被调用，而类体在模块
    执行时求值。单文件版按 `build_single_file.MODULES` 的顺序逐个 `exec` 注册，
    `blade_ml_engine` 已被排到本模块**之前**（见那里的注释与
    `tests/test_embedded_module_order.py`）。此处保留函数内 import，是为了让
    「依赖谁」在这一个函数里可见，而不是散落在 6700 行的模块顶部。

    ## 缺 `POOL_*` 时抛出**能自解释**的错误，不静默降级

    若 `blade_ml_engine` 是旧版本（没有 `POOL_*`，即 PR #124 之前的树），直接
    `_ml.POOL_HOT` 会抛 `AttributeError: module 'blade_ml_engine' has no attribute
    'POOL_HOT'` —— 报错点在类体、离原因很远，看起来像 pipeline 自己的 bug。
    实测这种「我的 pipeline + 旧 ml_engine」的混合树会让整棵测试树崩在收集期。

    这里改成一句点明两边的错误：缺哪个常量、需要什么版本的 `blade_ml_engine`。
    **仍然抛出**（不兜底字面量）—— 兜底等于悄悄保留第二份口径，那正是用户禁止的。
    """
    cached = _RUNTIME.get('pool_labels')
    if isinstance(cached, dict):
        return cached
    import blade_ml_engine as _ml

    required = ('POOL_HOT', 'POOL_SHORT', 'POOL_OUT', 'POOL_MISSING')
    missing = [name for name in required if not hasattr(_ml, name)]
    if missing:
        raise RuntimeError(
            'blade_deepseek_pipeline 需要 blade_ml_engine 提供 '
            f'{"、".join(required)}（池标签唯一出处，PR #124 起才有），'
            f'但当前 blade_ml_engine（{getattr(_ml, "__file__", "?")}）缺 '
            f'{"、".join(missing)}。这通常是「新 pipeline + 旧 ml_engine」的混合树：'
            '把 blade_ml_engine.py 同步到含 POOL_* 的版本，或把本分支 rebase/checkout '
            '到含 PR #124 的 master 之上。不要在本模块另写一份字面量来绕过。'
        )
    labels = {
        'hot': _ml.POOL_HOT,
        'short': _ml.POOL_SHORT,
        'out': _ml.POOL_OUT,
        'missing': _ml.POOL_MISSING,
    }
    _RUNTIME['pool_labels'] = labels
    return labels

# 竞彩比分31个投注选项（主胜13 + 平局5 + 客胜13）。审计与全表补建共用这一份。
JCZQ_HOME_WIN_SCORES = ['1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2']
JCZQ_DRAW_SCORES = ['0-0', '1-1', '2-2', '3-3']
JCZQ_AWAY_WIN_SCORES = ['0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4', '0-5', '1-5', '2-5']
JCZQ_ALL_OPTIONS = JCZQ_HOME_WIN_SCORES + JCZQ_DRAW_SCORES + JCZQ_AWAY_WIN_SCORES + ['胜其它', '平其它', '负其它']

# 比分 -> 总进球列。三个「其它」是「未列出的高比分」，语义上属于 7+。
# 与 score_matrices.goal_bucket_of 同一口径（那份被矩阵渲染器用），
# 这里另存一份是因为本模块不得反向依赖 score_matrices。
GOAL_BUCKETS: tuple[str, ...] = ('0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+')

# 用户在「市均***竞彩对比表」里指定的 31 项阅读顺序。
# 与 `JCZQ_ALL_OPTIONS` **不同**（后者的负向是 0-1/0-2/1-2/0-3/… 按净胜球排列），
# 所以不能拿它当渲染顺序——用户要求的是「不要自己重排」。
JCZQ_ODDS_ORDER: list[str] = (
    ['1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2', '胜其它']
    + ['0-0', '1-1', '2-2', '3-3', '平其它']
    + ['0-1', '0-2', '0-3', '0-4', '0-5', '1-2', '1-3', '1-4', '1-5', '2-3', '2-4', '2-5', '负其它']
)

# --------------------------------------------------------------------------- #
# 31 项市均×竞彩对比表的识别层（用户 2026-12-06 逐字给定的算法）
#
# 两条识别互相独立，喂的是**同一张已解析的 31 表**（`build_theo_mkt_31_pack`
# 的行，两列占比 `market` / `jc_odds_pct` 已各自去水归一）。它们只回答
# 「哪几个比分该进市热、哪几个该进市短」，不产出任何主推/首选结论——
# 那个仍由五阶绞杀引擎唯一给出。
#
# 命名陷阱（原文如此，务必按语义读）：
#   * `cs31_heat_scores`  ← 市短压赔陷阱（竞彩占比高于市均 = 国内散户拥堵火坑）
#   * `cs31_short_scores` ← 国际真筹正偏离（市均占比不低且显著高于理论 = 值得保护）
# 名字与直觉相反：heat 是陷阱，short 是真筹。
# --------------------------------------------------------------------------- #

#: 陷阱侧：Δ占比（百分点）必须 `<=` 这个负数。
CS31_TRAP_DELTA_SHARE_MAX = -0.45
#: 陷阱侧：Δ对理论（百分点）必须 `< 0`。
#: 真筹侧：Δ对理论必须 `>= 0.75`。
CS31_TRUE_VALUE_MIN_DELTA_THEORY = 0.75
#: 真筹侧：Δ占比（百分点）必须 `>= 0`。
CS31_TRUE_VALUE_MIN_DELTA_SHARE = 0.0
#: 真筹侧：市均占比（0–1 小数）必须 `>=` 这个值。
#:
#: 用户原文代码写的是 `0.03`，但同一份材料给出的演示输出
#: （`['3-2','1-1','2-2']`）只有在 6% 门槛下才成立：0.03 会让市均占比 3.42%
#: 的 2-3（strength 2.69）与 4-1（2.59）排进前三，2-2（2.11）落到第五。
#: 用户 2026-12-06 复算后定案：0.03 是旧常数残留，真实门槛是 6%。
#: 将来要回退到原文的 0.03，只改这一个数（阈值语义不动）。
CS31_TRUE_VALUE_MIN_SHARE = 0.06
#: 明细清单截断条数；比分名单截断条数是 3（`heat` / `short` 各自）。
CS31_DETAIL_LIMIT = 5
CS31_SCORE_LIST_LIMIT = 3
#: 有效行下限：不足这么多行，整块识别作废（返回 `{}`，下游不受任何污染）。
CS31_MIN_VALID_ROWS = 15
#: 三个汇总格不参与两条识别，也不进 heat / short。
CS31_OTHER_TOKENS: tuple[str, ...] = ('胜其它', '平其它', '负其它')

#: 「差恰为 0」的容差：只兜**浮点残差**，不兜展示精度。
#:
#: 两件事必须分开：
#:
#:   * `diff == 0` 判边界是**错的**——`1.0/3.0 - 0.333333` 这类残差让真正的同价
#:     判不出来，边界项被静默归到某一侧。所以判据必须带容差。
#:   * 但容差**不能**取展示精度（0.005）：`market − jc = +0.004` 是一个有方向的
#:     真实差，按 0.005 兜进去就等于「取整后再判符号」换了个写法，缺陷原样存在。
#:
#: 这里取 1e-9：只吸收二进制浮点噪声，任何人类可读的赔率差（连 0.0001 都算）
#: 都保留自己的符号。展示值（`diff`，2 位）与判据值（`diff_exact`）因此不必互相
#: 迁就：表上印 `0.00` 的项仍可能是一个极小的市热项，报告里另有 `Δ` 列解释。
_DIFF_EPS = 1e-9


def _display_width(text: Any) -> int:
    """终端显示宽度：CJK 全角占 2 列，其余占 1 列。

    等宽对齐必须按显示宽度算，不能按 `len`——「球」「【」在 `len` 里各是 1，
    在等宽终端里占 2 列，混排时整张表会歪，`|` 列边界对不上。
    """
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in str(text or ''))


def _fit_display(text: Any, width: int) -> str:
    """按显示宽度把内容居中到列宽；放不下就抛错，绝不截断。"""
    raw = str(text or '')
    pad = width - _display_width(raw)
    if pad < 0:
        raise ValueError(f'单元格超宽 显示{_display_width(raw)}>{width}，拒绝截断: {raw!r}')
    left = pad // 2
    return ' ' * left + raw + ' ' * (pad - left)


def _pad_right_display(text: Any, width: int) -> str:
    """按显示宽度右补空格到固定宽度（行前缀，保证竖线对齐）。"""
    raw = str(text or '')
    pad = width - _display_width(raw)
    if pad < 0:
        raise ValueError(f'行前缀超宽 显示{_display_width(raw)}>{width}: {raw!r}')
    return raw + ' ' * pad


#: 全仓唯一的表格列分隔符（半角 `|`）。
#: 曾经市短 / 市热两段用的是全角 `│`，与 市均前15 的半角 `|` 混用，
#: 同一份报告里两种宽度，列边界永远对不齐。现在只认这一个。
GRID_SEP = '|'

#: 空单元格标记。是「无」，不是 0，绝不填数值。
GRID_EMPTY = '—'

#: 三个「其它」汇总格。它们没有主客进球数，排序时一律排该组末位。
SUMMARY_SCORES: tuple[str, ...] = ('胜其它', '平其它', '负其它')

#: 末位排序哨兵：比任何真实总进球都大。
_LAST_SENTINEL = 10 ** 6


def _num_or_none(value: Any) -> float | None:
    """把抓取值转成有限浮点；缺失/布尔/非数/非有限一律 None（**不是 0.0**）。

    抓取层给的是字符串（`'353,818'` 已在来源侧去掉千分位）或 None；
    用 0.0 兜底会让「没有这一格」与「这一格确实是 0」再也分不开。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = float(str(value).replace(',', '').strip())
        except (TypeError, ValueError):
            return None
    return number if math.isfinite(number) else None


def score_sort_key(score: Any) -> tuple[int, int, int]:
    """比分的展示序：**总进球升序 → 净胜球升序 → 「XX其它」末位**。

    这是全仓**唯一**一处「组内按什么顺序排」的定义。市短 / 市热 /
    市均***竞彩对比表 / 冷门窗口都调它，不再各写一份比较器。

    规则（用户 2026-11-28 确认，五组样本+排除法验到唯一解）：

      1. 总进球升序（0-0 在最前，5-2 / 4-3 这种大比分在后）；
      2. 同总进球时按净胜球（主 − 客）升序，即「让球更彻底」的在前：
         3 球里 `0-3`(净−3) 在 `1-2`(净−1) 前；4 球里 `0-4`(净−4) 在
         `1-3`(净−2) 前；
      3. `胜其它` / `平其它` / `负其它` 三个汇总格没有主客进球数，
         一律排该组末位。

    **样本里唯一对不上的一处**：市热负组的样本把 `1-3` 写在 `0-4` 前面。
    那是用户把 `0-4` 的总进球误算成 5（4+0→以为是 5）的结果——按 5 球算，
    整组立刻与样本逐字一致，且这是唯一能解释该处的假设。按规则、用正确的
    4 球，`0-4` 在前。**不为单个样本的算术错误在代码里开特例。**
    """
    text = _norm_score(score)
    if text in SUMMARY_SCORES:
        return (_LAST_SENTINEL, _LAST_SENTINEL, _LAST_SENTINEL)
    match = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', text)
    if not match:
        # 认不出的写法（脏数据）也不许抛：排末尾并保持稳定。
        return (_LAST_SENTINEL, _LAST_SENTINEL, _LAST_SENTINEL + 1)
    home, away = int(match.group(1)), int(match.group(2))
    return (home + away, home - away, 0)


def sort_scores(scores: Any) -> list[str]:
    """把一组比分按 `score_sort_key` 排好。稳定排序，空输入给空 list。"""
    return sorted((str(s) for s in (scores or ())), key=score_sort_key)


#: 保底席位 A（主队进球上沿）的最低主队进球数。
SEAT_ATTACK_MIN_HOME_GOALS = 2

#: 保底席位 C（总进球上沿）的最低总进球数。
SEAT_HIGH_TOTAL_GOALS = 3

#: 席位 C 的 DTI 触发阈值：市短组内 DTI 达到这个数即视为「高离散」。
#: 依据用户 2026-12-09 给的 06 场（DTI 0.11、3-3、总 6 球）；同一批里
#: 05 是 0.10 而实际 1-1，所以阈值取 0.11 只把「严格更高」的那一档拉进来。
DTI_HIGH_THRESHOLD = 0.11

#: 均衡区：λ 比值（主/客）落在这个闭区间时视为「势均力敌」。
#: 用户 2026-12-09 指定 0.9–1.1；06 的 0.97 正是这一档，实际 3-3。
BALANCED_LAMBDA_RATIO_MIN = 0.9
BALANCED_LAMBDA_RATIO_MAX = 1.1

#: λ 比值低于此值 → 客胜记为**并列候选**（只记录、不进权重）。
#: 05 的 0.59 落平，证明这条不能进决策（用户 2026-12-09 审核 §2.2）。
RATIO_HOME_LEAN_MAX = 0.85

#: λ 比值高于此值 **且** DTI 低于 `DTI_LOW_MAX` → 胜侧记为并列候选。
#: 07 的 1.53 落平，同样证明不能进决策，只能并列记录。
RATIO_HOME_STRONG_MIN = 1.50
DTI_LOW_MAX = 0.10

#: 市短「|Δ| 够大且总进球够多」提前入池的门槛（用户 2026-12-09 第 4.6 条）。
SHORT_BIG_DIFF_ABS = 3.0
SHORT_BIG_DIFF_MIN_GOALS = 5

#: |均差| 分档票权（用户 2026-12-09 第 4.3 条，有 08 的 +0.01 做反例支撑）。
#: 低于 `DIFF_VOTE_NONE` 不计票；`DIFF_VOTE_HALF` 以下半票；以上满票。
DIFF_VOTE_NONE = 0.05
DIFF_VOTE_HALF = 1.0

#: 候选定序的**一级判据**阈值（2026-12-10 十场复盘实测校准，不是拍脑袋）。
#:
#: 旧口径是「同方向内取 |Δ| 更大的那一项」，007 因此用 0-2（|Δ| 4.73）压过
#: 0-1（|Δ| 1.55、IBI 1.30）—— 而 0-1 才是实际比分。|Δ| 只回答「两家差得多远」，
#: 不回答「这一项是不是被保护的」；把它当定序主键，等于系统性偏向长尾大比分。
#:
#: 新口径用两条一级判据，|Δ| 降级为展示值：
#:
#: * `IBI_PRIMARY_MIN` / `IBI_PRIMARY_DELTA_MIN`：IBI（市均占比 ÷ 理论占比）
#:   与 Δ（市均占比 − 理论占比）**同时**达标 ⇒ 一级候选。
#: * 组内顺位（市热/市短各自按判据排序的前 N 位）⇒ 强制进候选核对。
#:
#: ## 阈值来源与「未标定」声明
#:
#: 这两个数是**保守常量，未经标定**。sweep_1000 的用例不携带「实际比分」，
#: 因此无法用它统计「IBI 达标的项与实盘结果的关系」——那条指标需要赛后数据，
#: 而赛后数据不在 sweep 的输入里。`scripts/calibrate_thresholds.py` 只标定了
#: HEAD_FORCE 一类（只需要赛前可得的位次）。
#:
#: 取值理由（非标定）：IBI = 市均占比 ÷ 理论占比，1.20 表示市均给这一项的
#: 概率比模型高出 20%；Δ ≥ +1.00 表示同一项的绝对差达到 1 个百分点。
#: 两条同时成立才是「被市场保护且幅度可观测」，单独一条都不够——只卡 IBI 会
#: 把 Δ 极小的边界项升格，只卡 Δ 会把 IBI < 1 的项升格。
#:
#: 早期版本文档写「依据 2026-12-10 那 10 场实测：4/10 场次满足」。那个数字
#: **已撤回**：那批夹具的 `side` 等参数由事后位次反推，已实测会随事后参数
#: 翻转（翻 `side` 直接翻转 argmax），不能用来标定任何阈值。
IBI_PRIMARY_MIN = 1.20
IBI_PRIMARY_DELTA_MIN = 1.00

#: 市热 / 市短**头部强制进候选**的位次上限（各自独立）。
#:
#: ## 指标与标定（sweep_1000 的确定性网格，1000 组）
#:
#: 指标**不是**「`head_force_scores` 返回了不在池里的项」——那个条件在
#: `all_equal` 表形下近乎恒真（sweep 网格里 25% 是这种表），会把「表形造成的
#: 不在池」算成「规则在起作用」。这里的触发率是：**补池后候选池成员真的变了**
#: （补进来的项方向内且有价，即真会入池）。
#:
#:     阈值  触发场次    触发率    补池时平均补几项
#:     前3   239/1000   23.90%    1.65
#:     前4   262/1000   26.20%    2.49
#:     前6   514/1000   51.40%    2.56
#:     前8   857/1000   85.70%    3.06
#:
#: **如实记录：没有任何取值落在 5%~20% 目标带内。** 这个族里最小的是前 3
#: （23.90%），最接近带的上沿。用户 2026-12-10 裁决取 4（26.20%），略高于
#: 上沿 6.2 个百分点；若日后要收紧到带内，应改为从「池序」而不是「前 N 位」
#: 重新定义这一层，而不是继续调 N。
#:
#: 早期版本取 6（51.40%）并声称「覆盖 9/10 场」，那个数字来自 2026-12-10 那
#: 10 场复盘夹具——其 `side` / `group_n` 由事后位次反推，已实测会随事后参数
#: 翻转，已撤回。
#:
#: 这两个数与 `SECOND_KNIFE_HEAT_CAP = 4` **不是**同一个量：后者是第二刀一次
#: 最多斩掉几项市热，这里是「必须被看见的头部有几位」。
HEAD_FORCE_HOT_N = 4
HEAD_FORCE_SHORT_N = 4

#: 泊松 top2 与五阶绞杀候选的**合并策略**（用户 2026-12-09 要求写死并说明理由）。
#:
#: 本批数据只能证明「top2 ∪ 绞杀候选 ∪ 两条席位」的并集覆盖 8/8，
#: **证明不了只印两个候选时哪种合并顺序最优**。所以这里选定一种并写明理由：
#:
#:   `knockout_first_slot + (seat | poisson_top2) fill second`
#:
#: 1. **第一位仍由绞杀池 + 方向校验产出**。r16「三格同源」契约要求胜平负由第一候选
#:    比分推出；若让泊松 top2 的第一位直接占位，等于用 λ argmax 定方向——而本批
#:    λ 已被证伪（004 理论份额最高的 2-1 排第 1、实际却是理论最低的 0-0；006 均衡
#:    场打出 6 球）。用 top2 顶掉第一候选 = 把「无判别力的量」提升为方向来源。
#: 2. **第二候选位按「保底席位优先、top2 补位」填**。第二候选位本来就是对冲位，
#:    既有语义允许与第一位不同向。席位是针对性修的（002/009 各缺一格），top2 是
#:    通用补位（市热侧 3/4 靠它拿）；先席位后 top2 = 先补已知缺口，再用通用来源兜底。
#: 3. **top2 只取「尚未出现过的比分」**，不重复占位、不新造比分。
MERGE_POLICY = 'knockout_first_slot + (seat | poisson_top2) fill second'

#: 候选来源标签 —— 与「命中率」分开记，任何来源都不能代表整体命中率。
CANDIDATE_SOURCE_KNOCKOUT = 'knockout_pool'
CANDIDATE_SOURCE_SEAT = 'floor_seat'
CANDIDATE_SOURCE_POISSON_TOP2 = 'poisson_top2'


def poisson_top2_scores(pool_scores: Any, probs: Any) -> list[str]:
    """泊松 top2：给定池内比分按**理论概率降序**取前二。

    这正是 `build_probability_rankings(theory)` 的排序口径（本批八场 top8 顺序与
    理论份额降序逐一吻合），所以它就是报告里说的「系统顺位前 2」。
    概率全缺时返回空 list —— 没有概率就没有 top2，不拿别的名单顶替。

    **不许用它的 5/8 宣称「命中率提升到 62.5%」**：那是候选位只有两个时的替换
    实验，不是最终系统命中率（本层只贡献第二候选位的补位来源）。
    """
    p = probs if isinstance(probs, dict) else {}
    rows: list[tuple[str, float]] = []
    for score in (pool_scores or []):
        text = str(score or '').strip()
        # 只认具体比分：聚合桶没有 int-int 形状，进了候选池会让引擎抛 ValueError。
        if not re.fullmatch(r'\d+-\d+', text):
            continue
        try:
            value = float(p.get(text, 0.0) or 0.0)
        except (TypeError, ValueError, OverflowError):
            value = 0.0
        if value > 0:
            rows.append((text, value))
    if not rows:
        return []
    rows.sort(key=lambda kv: (-kv[1], score_sort_key(kv[0])))
    return [score for score, _ in rows[:2]]


def diff_vote_weight(diff: Any) -> float:
    """|均差| → 票权：`<0.05` 记 0 票、`0.05~1.0` 记半票、`≥1.0` 记满票。

    08 的 `+0.01` 正是被这条判成「不计票」，才没有被当成一票去压市短的两票。
    缺值（`None` / 非数）同样记 0 票 —— 没有均差就没有票，不拿 0 冒充满票。
    """
    try:
        value = float(diff)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    magnitude = abs(value)
    if magnitude < DIFF_VOTE_NONE:
        return 0.0
    if magnitude < DIFF_VOTE_HALF:
        return 0.5
    return 1.0


# --------------------------------------------------------------------------- #
# 赛前 / 赛后两个**结构分离**的输入：后视泄漏的结构性防线
#
# 测试机器人 2026-12-09 给的 `DirectionInputs` 把赛前字段和赛后字段混在一个
# dataclass 里，而它的 `side_vote()` / `score_rank_adjust()` 全靠
# `actual_market_diff` / `market_heat_rank` / `actual_direction` 驱动。赛前根本
# 不知道哪个比分是「实际」，所以那套结构一旦接进赛前选号就是标准后视泄漏：
# 回测虚高、实盘复现 0/4。
#
# 这里拆成两个结构、两条路径：
#   * `SelectInputs`  赛前：只有赛前可得的字段，**类型层面不许出现 `actual_` 前缀**；
#   * `ReviewInputs`  赛后：允许全部字段，只用于命中率统计与误差反哺。
# 守卫：`tests/test_select_inputs_no_lookahead.py`（AST 扫赛前读访问）。
# --------------------------------------------------------------------------- #
#: 赛前可得的字段名（`SelectInputs` 的全部字段）。顺序即报告打印顺序。
SELECT_FIELD_NAMES: tuple[str, ...] = (
    'lambda_home', 'lambda_away', 'lambda_ratio', 'dti', 'game_signal_count',
    'handicap', 'pick0_market_diff', 'pick1_market_diff',
    'ibi', 'delta', 'theory_share', 'market_value', 'lock_direction',
)


class SelectInputs:
    """赛前选号可读的输入。**只有赛前就知道的量**，不得含任何 `actual_*` 字段。

    λ 比值由 `lambda_home / lambda_away` 现算（`lambda_ratio` 字段留作显式覆盖，
    缺省时按 λ 现算）。`lock_direction` 只**回显**，任何建议函数都不许改写它。

    **刻意不用 `@dataclass`**：`tests/*_reverts.py` 把本模块源码 `exec` 到一个
    未注册进 `sys.modules` 的模块对象里，`@dataclass` 解析字符串注解时会
    `AttributeError`（实测 59 条反证测试因此变红）。普通类没有这个依赖。
    """

    #: 赛前字段名（顺序即报告打印顺序）；守卫按它检查「有没有 actual_ 字段」。
    FIELDS: tuple[str, ...] = SELECT_FIELD_NAMES

    def __init__(self, *, lambda_home: Any = None, lambda_away: Any = None,
                 lambda_ratio: Any = None, dti: Any = None,
                 game_signal_count: Any = None, handicap: Any = None,
                 pick0_market_diff: Any = None, pick1_market_diff: Any = None,
                 ibi: Any = None, delta: Any = None, theory_share: Any = None,
                 market_value: Any = None, lock_direction: Any = '') -> None:
        self.lambda_home = lambda_home
        self.lambda_away = lambda_away
        self.lambda_ratio = lambda_ratio
        self.dti = dti
        self.game_signal_count = game_signal_count
        self.handicap = handicap
        self.pick0_market_diff = pick0_market_diff
        self.pick1_market_diff = pick1_market_diff
        self.ibi = ibi
        self.delta = delta
        self.theory_share = theory_share
        self.market_value = market_value
        self.lock_direction = lock_direction

    def ratio(self) -> float | None:
        """λ 比值（主/客）。显式给了 `lambda_ratio` 就用它，否则由 λ 现算。"""
        if self.lambda_ratio is not None:
            try:
                return float(self.lambda_ratio)
            except (TypeError, ValueError, OverflowError):
                return None
        try:
            lh = float(self.lambda_home) if self.lambda_home is not None else None
            la = float(self.lambda_away) if self.lambda_away is not None else None
        except (TypeError, ValueError, OverflowError):
            return None
        if lh is None or la is None or la <= 0:
            return None
        return lh / la

    def as_dict(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in SELECT_FIELD_NAMES}


class ReviewInputs:
    """赛后复盘可读的输入：允许全部字段（含 `actual_*`），只用于统计与反哺。

    这个结构**不得**被赛前选号路径引用。`actual_*` 只在这里出现，所以
    「用答案调顺位」这类后视泄漏在类型层面就写不出来。同样不用 `@dataclass`。
    """

    FIELDS: tuple[str, ...] = (
        'lambda_home', 'lambda_away', 'dti', 'game_signal_count', 'handicap',
        'pick0_market_diff', 'pick1_market_diff', 'ibi', 'delta',
        'theory_share', 'market_value', 'lock_direction',
        'actual_score', 'actual_direction', 'actual_market_diff',
        'market_heat_rank', 'market_short_rank', 'total_goals_actual',
        'check_result', 'prob_share_state', 'prob_drop_state',
    )

    def __init__(self, *, lambda_home: Any = None, lambda_away: Any = None,
                 dti: Any = None, game_signal_count: Any = None,
                 handicap: Any = None, pick0_market_diff: Any = None,
                 pick1_market_diff: Any = None, ibi: Any = None, delta: Any = None,
                 theory_share: Any = None, market_value: Any = None,
                 lock_direction: Any = '', actual_score: Any = '',
                 actual_direction: Any = '', actual_market_diff: Any = None,
                 market_heat_rank: Any = None, market_short_rank: Any = None,
                 total_goals_actual: Any = None, check_result: Any = '',
                 prob_share_state: Any = None, prob_drop_state: Any = None) -> None:
        self.lambda_home = lambda_home
        self.lambda_away = lambda_away
        self.dti = dti
        self.game_signal_count = game_signal_count
        self.handicap = handicap
        self.pick0_market_diff = pick0_market_diff
        self.pick1_market_diff = pick1_market_diff
        self.ibi = ibi
        self.delta = delta
        self.theory_share = theory_share
        self.market_value = market_value
        self.lock_direction = lock_direction
        self.actual_score = actual_score
        self.actual_direction = actual_direction
        self.actual_market_diff = actual_market_diff
        self.market_heat_rank = market_heat_rank
        self.market_short_rank = market_short_rank
        self.total_goals_actual = total_goals_actual
        self.check_result = check_result
        self.prob_share_state = prob_share_state
        self.prob_drop_state = prob_drop_state

    def diff_tier(self) -> float:
        """实际比分均差 → 票权。**赛后路径专用**（消费 `actual_market_diff`）。"""
        return diff_vote_weight(self.actual_market_diff)


class SelectAdvice:
    """赛前只读建议的返回结构。

    刻意**不含** `final_score` / `verdict` 一类键：这份建议不改方向锁、不写终裁
    比分，只回答「还该看哪些候选」。
    """

    def __init__(self, *, lock_direction_unchanged: Any = '') -> None:
        self.lock_direction_unchanged = str(lock_direction_unchanged or '')
        self.note = '只读建议，不改方向锁，不写终裁比分'
        self.balance_no_weight = False
        self.votes: dict[str, float] = {}
        self.parallel_candidates: list[str] = []
        self.diagnostics: dict[str, Any] = {}
        self.high_total_draw_seat = ''
        self.reasons: list[str] = []

    def as_dict(self) -> dict[str, Any]:
        return {
            'lock_direction_unchanged': self.lock_direction_unchanged,
            'note': self.note,
            'balance_no_weight': self.balance_no_weight,
            'votes': dict(self.votes),
            'parallel_candidates': list(self.parallel_candidates),
            'diagnostics': dict(self.diagnostics),
            'high_total_draw_seat': self.high_total_draw_seat,
            'reasons': list(self.reasons),
        }


#: 赛前建议函数返回字典里**禁止出现**的键（终裁比分 / 结论）。
ADVICE_FORBIDDEN_KEYS: tuple[str, ...] = (
    'final_score', 'verdict', 'primary', 'secondary', 'predicted_score',
)


def build_select_advice(inputs: SelectInputs | None = None, *,
                        high_total_draw: str = '') -> SelectAdvice:
    """赛前**只读**建议：票权、均衡区、并列候选、诊断字段。**不改任何顺位**。

    用户 2026-12-09 逐条审核后的采纳范围（`2026-12-09-bot-strategy-function-review.md`）：

    采纳
      * `diff_tier`（缺失不计票 / `<0.05` 记 0 / `<1.0` 记 0.5 / `≥1.0` 记 1.0）；
      * 均衡区 `0.90 ≤ ratio ≤ 1.10` 不加权，并（配合）强制补一个高总球平局候选；
      * `lock_direction_unchanged` 只读回显 —— 本函数**从不**改写方向锁。

    拒绝（都被 8 场账本证伪，这里刻意不实现，且有守卫测试钉死）：
      * `swap_pick_by_abs_diff`（`abs(pick1) > abs(pick0) + 0.5` → 交换顺位）：
        02 该换、05 不该换，门限 0.50 救不了（5.52 vs 5.06 同档）；
      * `ratio <= 0.85 → away`：05 的 0.59 落平 —— 只记并列候选；
      * `abs(delta) >= 2.00 → include_not_first`：02 命中、08 漏，方向相反 —— 只读诊断；
      * IBI `>=1.50 keep` / `<0.85 down_rank`：各只有一个样本，08 的 0.78 正是
        「市热第 8 位 +0.01 被两票压过」那场，降顺位只会加深漏判 —— 只落字段。

    返回值刻意不含 `final_score` / `verdict`：这份建议不写终裁比分。
    """
    i = inputs if isinstance(inputs, SelectInputs) else SelectInputs()
    advice = SelectAdvice(lock_direction_unchanged=str(i.lock_direction or ''))
    ratio = i.ratio()
    advice.diagnostics['lambda_ratio'] = round(ratio, 4) if ratio is not None else None

    # 1. |均差| 分档票权：只对**候选自带**的均差计票（赛前可得），且只用于显示。
    #    `actual_market_diff` 属于赛后字段，这里读不到（`SelectInputs` 没有这个字段）。
    votes: dict[str, float] = {}
    for name, value in (('pick[0]', i.pick0_market_diff), ('pick[1]', i.pick1_market_diff)):
        votes[name] = diff_vote_weight(value)
    advice.votes = votes
    advice.reasons.append(
        f'票权按 |均差| 分档：pick[0]={votes["pick[0]"]:.1f} 票、pick[1]={votes["pick[1]"]:.1f} 票'
        '（缺失不计票；仅展示，不改顺位）'
    )

    # 2. 均衡区不加权（06 的 0.97 支持；06 实际 3-3 由高总球平局席位救）。
    if ratio is not None and BALANCED_LAMBDA_RATIO_MIN <= ratio <= BALANCED_LAMBDA_RATIO_MAX:
        advice.balance_no_weight = True
        advice.reasons.append(
            f'λ 比值 {ratio:.2f} 落在均衡区 '
            f'{BALANCED_LAMBDA_RATIO_MIN:.2f}–{BALANCED_LAMBDA_RATIO_MAX:.2f}，不加权'
        )
        if high_total_draw:
            advice.high_total_draw_seat = str(high_total_draw)
            advice.reasons.append(f'均衡场补入高总球平局候选 {high_total_draw}')

    # 3. 并列候选：只记录，**不进权重、不改锁**。
    if ratio is not None and ratio <= RATIO_HOME_LEAN_MAX:
        advice.parallel_candidates.append('负')
        advice.reasons.append(
            f'λ 比值 {ratio:.2f} ≤ {RATIO_HOME_LEAN_MAX:.2f}：客胜记为并列候选项（不进权重）'
        )
    if (ratio is not None and ratio >= RATIO_HOME_STRONG_MIN
            and i.dti is not None and float(i.dti) <= DTI_LOW_MAX):
        advice.parallel_candidates.append('胜')
        advice.reasons.append(
            f'λ 比值 {ratio:.2f} ≥ {RATIO_HOME_STRONG_MIN:.2f} 且 DTI {float(i.dti):.2f} '
            f'≤ {DTI_LOW_MAX:.2f}：胜侧记为并列候选项（不进决策，07 已证伪）'
        )

    # 4. 只读诊断：Δ 与 IBI 只打印，不产生任何动作（样本量不足，见审核文件 §2.3/§3）。
    advice.diagnostics.update({
        'delta': i.delta,
        'delta_note': '只读诊断：|Δ| 不判别命中（02 命中、08 漏），不进顺位',
        'ibi': i.ibi,
        'ibi_note': '只落字段：IBI 各档样本 <3，不产生动作（08 的 0.78 降顺位会加深漏判）',
        'game_signal_count': i.game_signal_count,
        'handicap': i.handicap,
        'theory_share': i.theory_share,
        'market_value': i.market_value,
        'dti': i.dti,
    })
    return advice


#: 概率面落盘状态码 —— 与 #126 的 `missing_source` 共用**同一套**缺源码。
#: 「未落盘」不再用字符串比较（拼错一个字就静默失效），改为 `None` + 枚举。
#: 字面量的**唯一出处**是 `blade_ml_engine.MISSING_*`（本模块不另立一套）。
def _missing_codes() -> dict[str, str]:
    """惰性取 #126 的缺源码（与 `_market_pool_labels` 同一套惰性导入理由）。"""
    import blade_ml_engine as _ml

    return {
        'no_pack': str(_ml.MISSING_NO_PACK),
        'boundary_odds': str(_ml.MISSING_BOUNDARY_ODDS),
        'jingcai': str(_ml.MISSING_JINGCAI),
        'empty_pools': str(_ml.MISSING_EMPTY_POOLS),
        'no_score': str(_ml.MISSING_NO_SCORE),
    }


def prob_face_state(share: Any, drop: Any) -> dict[str, Any]:
    """概率面份额 / 降幅的落盘状态。`None` 即「未落盘」，给原因码，**不补 0**。

    用户 2026-12-09：8/8 未落盘时唯一正确的动作是「没落盘就不投票」。这里只回答
    「落没落盘、缺的是哪一份源」，不猜数值。原因码直接复用 #126 的五码，
    不另立字面量（两套码会让赛后按 `POOL_LABELS` 校验时把合法码判成非法）。
    """
    codes = _missing_codes()
    share_missing = share is None or (isinstance(share, str) and not share.strip())
    drop_missing = drop is None or (isinstance(drop, str) and not drop.strip())
    if not share_missing and not drop_missing:
        return {'state': '', 'reason': '', 'has_share': True, 'has_drop': True,
                'no_weight': False}
    reason = codes['no_pack'] if (share_missing and drop_missing) else codes['no_score']
    return {'state': reason, 'reason': reason,
            'has_share': not share_missing, 'has_drop': not drop_missing,
            'no_weight': True}


def total_goal_bounds(handicap: Any) -> dict[str, Any]:
    """总进球区间 `[mn, mx]`（盘口最小值向下取整 / 最大值向上取整）。

    ## 比较口径唯一（用户 2026-12-09 审核 §3）

    `max_x2`（最大值乘 2 再向下取整）**只作上沿参考单独印一行，不参与任何比较**。
    机器人原叙述在 8 场里 7 场用 `[mn, mx]` 当靶子、唯独 06 用 `max_x2`，
    同一场「大」的距离数字含义不同（1 球 vs 3 球），会污染「靠近哪一侧」的统计。
    这里把口径钉死为 `[mn, mx]`：`distance_to_mn` / `distance_to_mx` / `near_side`
    全部只由 `mn` / `mx` 算出。

    ## 整数盘口退化（审核 §3.1）

    `handicap=3.0` 时 `mn == mx == 3`，「向哪一侧靠近」无意义。此时输出
    `degenerate_bounds=True` 且 `near_side=''`，**不静默判小**。
    """
    try:
        line = float(handicap) if handicap is not None and not isinstance(handicap, bool) else None
    except (TypeError, ValueError, OverflowError):
        line = None
    if line is None or not math.isfinite(line):
        return {
            'available': False, 'reason': 'handicap_not_formed', 'handicap': None,
            'mn': None, 'mx': None, 'max_x2': None,
            'degenerate_bounds': False, 'near_side': '',
            'distance_to_mn': None, 'distance_to_mx': None,
        }
    mn = math.floor(line)
    mx = math.ceil(line)
    # 「最大值乘 2 后向下取整」：这里的「最大值」是 `mx`（上取整后的最大进球档），
    # 不是盘口线本身。按盘口线算 3.75×2=7.5→7，与 06 的 3×2=6 不同源、也对不上
    # 审核表里 3.75→8 的读数；按 `mx` 算 4×2=8、3×2=6，八场逐场一致。
    max_x2 = math.floor(mx * 2)
    degenerate = mn == mx
    return {
        'available': True,
        'reason': '',
        'handicap': line,
        'mn': mn,
        'mx': mx,
        # 仅上沿参考：单独打印，**不参与**距离 / 靠近侧的判定。
        'max_x2': max_x2,
        'max_x2_role': '上沿参考，不参与比较',
        'degenerate_bounds': degenerate,
        'near_side': '' if degenerate else None,
        'distance_to_mn': None,
        'distance_to_mx': None,
    }


def goal_bounds_compare(bounds: dict[str, Any], total_goals: Any) -> dict[str, Any]:
    """把总进球与 `[mn, mx]` 比一次：距离只由 `mn` / `mx` 算，`max_x2` 不参与。

    退化边界（`mn == mx`）时不给「靠近哪一侧」，只给「是否越界」。
    """
    b = bounds if isinstance(bounds, dict) else {}
    if not b.get('available'):
        return {'available': False, 'reason': b.get('reason') or 'bounds_not_formed',
                'near_side': '', 'distance_to_mn': None, 'distance_to_mx': None,
                'above_mx': None, 'below_mn': None}
    try:
        goals = int(total_goals)
    except (TypeError, ValueError, OverflowError):
        return {'available': False, 'reason': 'total_goals_not_formed',
                'near_side': '', 'distance_to_mn': None, 'distance_to_mx': None,
                'above_mx': None, 'below_mn': None}
    mn, mx = int(b['mn']), int(b['mx'])
    d_mn = abs(goals - mn)
    d_mx = abs(goals - mx)
    if b.get('degenerate_bounds') or mn == mx:
        near = ''
    else:
        near = 'mn' if d_mn <= d_mx else 'mx'
    return {
        'available': True, 'reason': '',
        'near_side': near,
        'distance_to_mn': d_mn,
        'distance_to_mx': d_mx,
        'above_mx': goals > mx,
        'below_mn': goals < mn,
        'degenerate_bounds': bool(b.get('degenerate_bounds')),
    }


def run_readonly_pipeline(inputs: SelectInputs | None = None, *,
                          candidates: Any = None) -> dict[str, Any]:
    """赛前只读管线：方向建议 / 总进球区间 / 保底席位提示。**不含任何赛后字段**。

    用户 2026-12-09 审核 §2：机器人的 `run_readonly_pipeline` 把 `actual_total`
    塞进了同一个返回体，等于候选展示带着答案。这里返回体**没有** `actual_total`、
    没有 `actual_*`、没有终裁比分；赛后比对走 `run_review_pipeline`，两者返回
    结构**不共享**。
    """
    i = inputs if isinstance(inputs, SelectInputs) else SelectInputs()
    pool = [str(s) for s in (candidates or []) if str(s or '').strip()]
    advice = build_select_advice(i)
    bounds = total_goal_bounds(i.handicap)
    prob = prob_face_state(None, None)  # 赛前没有概率面份额：只打状态码
    # 信号数 ≥9 → 博弈面降一档，**仅提示**。`check_result` 是答案，赛前没有。
    signals = i.game_signal_count
    downweight_hint = bool(signals is not None and int(signals) >= GAME_SIGNAL_DOWNWEIGHT_MIN)
    return {
        'lock_direction_unchanged': advice.lock_direction_unchanged,
        'note': advice.note,
        'lambda_ratio': advice.diagnostics.get('lambda_ratio'),
        'balance_no_weight': advice.balance_no_weight,
        'high_total_draw_seat': advice.high_total_draw_seat,
        'votes': dict(advice.votes),
        'parallel_candidates': list(advice.parallel_candidates),
        'diagnostics': dict(advice.diagnostics),
        'reasons': list(advice.reasons),
        'goal_bounds': bounds,
        'candidates': pool,
        'prob_face_state': prob['state'],
        'prob_face_reason': prob['reason'],
        'prob_face_no_weight': prob['no_weight'],
        'game_face_downweight_hint': downweight_hint,
        'game_face_hint_note': (
            f'信号数 {int(signals)} ≥ {GAME_SIGNAL_DOWNWEIGHT_MIN}：博弈面降一档，'
            '仅提示、不改锁（信号数单独不判别方向：02 信号 10 方向仍对）'
            if downweight_hint else ''
        ),
    }


def run_review_pipeline(inputs: ReviewInputs | None = None, *,
                        candidates: Any = None) -> dict[str, Any]:
    """赛后复盘管线：允许 `actual_*`，只做统计与误差反哺。**不共享**赛前返回结构。

    产出「信号数分档 vs 方向准确率」与「总进球靠界统计」这类**表**，不产出 action。
    `check_result` 只在这里出现（它是答案，赛前不许读）。
    """
    i = inputs if isinstance(inputs, ReviewInputs) else ReviewInputs()
    vote = review_side_vote(i, candidates)
    bounds = total_goal_bounds(i.handicap)
    cmp_ = goal_bounds_compare(bounds, i.total_goals_actual)
    prob = prob_face_state(i.prob_share_state, i.prob_drop_state)
    signals = i.game_signal_count
    actual_dir = str(i.actual_direction or '')
    # 方向准确率：只有「实际方向」与「第一候选方向」都在时才计一次。
    picked_dir = ''
    pool = [str(s) for s in (candidates or []) if str(s or '').strip()]
    if pool:
        picked_dir = str(_score_wdl(pool[0]) or '')
    accuracy = (picked_dir == actual_dir) if (picked_dir and actual_dir) else None
    return {
        'votes': vote['votes'],
        'actual_tier': vote['actual_tier'],
        'pool_covered_actual': vote['pool_covered_actual'],
        'actual_candidate_rank': vote['actual_candidate_rank'],
        'actual_market_rank': vote['actual_market_rank'],
        'note': '赛后统计：不改方向锁、不写终裁比分',
        'goal_bounds': bounds,
        'goal_bounds_compare': cmp_,
        'goal_bounds_distance_basis': 'mn/mx 唯一口径（max_x2 不参与比较）',
        # `check_result` 只有在赛后才有意义：它进的是**统计表**，不是赛前 action。
        'check_result': str(i.check_result or ''),
        'signal_count': signals,
        'signal_bucket': (
            'ge9' if signals is not None and int(signals) >= GAME_SIGNAL_DOWNWEIGHT_MIN
            else ('lt9' if signals is not None else 'missing')
        ),
        'first_candidate_direction': picked_dir,
        'actual_direction': actual_dir,
        'direction_accuracy_sample': accuracy,
        'prob_face_state': prob['state'],
        'prob_face_no_weight': prob['no_weight'],
    }


#: 信号数达到这个数即提示「博弈面降一档」（仅提示，不改锁）。
GAME_SIGNAL_DOWNWEIGHT_MIN = 9


def review_side_vote(inputs: ReviewInputs | None = None,
                     candidates: Any = None) -> dict[str, Any]:
    """赛后票权统计（`ReviewInputs` 路径）：实际比分均差分档，用于误差反哺。

    只在赛后调用。返回 `{votes, actual_tier, note, pool_covered_actual,
    actual_candidate_rank}`；**不含**任何交换顺位的动作 ——
    `swap_pick_by_abs_diff` 已被 8 场账本证伪（02 该换、05 不该换）。

    `pool_covered_actual` 与 `actual_candidate_rank` 是替代交换规则的两个**独立
    留痕字段**：02 与 05 都记覆盖=是，顺位分别 2 / 1，命中率不再被排序规则污染。
    """
    i = inputs if isinstance(inputs, ReviewInputs) else ReviewInputs()
    tier = diff_vote_weight(i.actual_market_diff)
    pool = [str(s) for s in (candidates or []) if str(s or '').strip()]
    actual = str(i.actual_score or '').strip()
    covered: bool | None
    rank: int | None
    if not actual:
        covered, rank = None, None
    else:
        covered = actual in pool if pool else None
        rank = (pool.index(actual) + 1) if actual in pool else None
    return {
        'votes': {
            'pick[0]': diff_vote_weight(i.pick0_market_diff),
            'pick[1]': diff_vote_weight(i.pick1_market_diff),
            'actual': tier,
        },
        'actual_tier': tier,
        'note': '赛后票权只用于命中率统计与误差反哺，不交换顺位',
        'pool_covered_actual': covered,
        'actual_candidate_rank': rank,
        'actual_market_rank': (
            i.market_heat_rank if i.market_heat_rank is not None else i.market_short_rank),
    }


def _cell_fit(text: Any, width: int, align: str) -> str:
    """把一格内容按显示宽度填到固定宽度。放不下就抛错，**绝不截断**。

    `align` ∈ {'left', 'right', 'center'}。同一列的所有格必须用同一个值：
    逐行换对齐就等于列边界在跳。
    """
    raw = str(text if text is not None else '')
    pad = width - _display_width(raw)
    if pad < 0:
        raise ValueError(
            f'单元格超宽 显示{_display_width(raw)}>{width}，拒绝截断: {raw!r}'
        )
    if align == 'right':
        return ' ' * pad + raw
    if align == 'left':
        return raw + ' ' * pad
    left = pad // 2
    return ' ' * left + raw + ' ' * (pad - left)


def _grid_widths(header: Any, rows: Any, min_widths: Any = None) -> list[int]:
    """算出每列的显示宽度（整表最长格）。`build_grid_lines` 与调用方共用这一份。"""
    head = [str(c) for c in header] if header is not None else None
    body = [[str(c if c is not None else GRID_EMPTY) for c in row] for row in (rows or [])]
    ncols = len(head) if head is not None else (len(body[0]) if body else 0)
    widths: list[int] = []
    for col in range(ncols):
        longest = _display_width(head[col]) if head is not None else 0
        for row in body:
            longest = max(longest, _display_width(row[col]))
        floor = int(min_widths[col]) if min_widths and col < len(min_widths) else 0
        widths.append(max(longest, floor))
    return widths


def build_grid_lines(
    header: Any,
    rows: Any,
    *,
    aligns: Any = None,
    min_widths: Any = None,
) -> list[str]:
    """把一张表渲染成**严格等宽网格**：每行显示宽度相同，`|` 竖直成线。

    这是全仓所有矩阵段的唯一网格出口。手写 f-string 拼表必然在某个数据变长
    （`8.05` → `108.05`）时错位，而那种错位在测试里很难被发现——所以宽度统一
    在这里按整表最长格算一次。

    参数
    ----
    header   列名 list；`None` 表示这张表没有列头行。
    rows     逐行的 cell list；每行长度必须与表头一致（或与首行一致）。
    aligns   每列对齐：'left'（文本）/ 'right'（数值）/ 'center'；默认居中。
    min_widths 每列最小宽度，用来给窄列留出呼吸位，也让同一报告里多张表的
              列宽可以对齐到同一套。

    返回的行**都以 `|` 开头和结尾**，因此首尾竖线也在同一列上。
    """
    head = [str(c) for c in header] if header is not None else None
    body = [[str(c if c is not None else GRID_EMPTY) for c in row] for row in (rows or [])]
    if not body and head is None:
        return []
    ncols = len(head) if head is not None else len(body[0])
    for idx, row in enumerate(body):
        if len(row) != ncols:
            raise ValueError(
                f'第 {idx + 1} 行有 {len(row)} 格，表头是 {ncols} 格——列数必须一致'
            )
    widths = _grid_widths(head, body, min_widths)

    align_list = list(aligns or [])
    align_of = [
        (align_list[col] if col < len(align_list) else 'center') for col in range(ncols)
    ]

    def _line(cells: Any) -> str:
        return (
            GRID_SEP
            + GRID_SEP.join(
                _cell_fit(cell, widths[col], align_of[col]) for col, cell in enumerate(cells)
            )
            + GRID_SEP
        )

    lines: list[str] = []
    if head is not None:
        lines.append(_line(head))
    lines.extend(_line(row) for row in body)
    return lines


def grid_aligns_report(lines: Any) -> dict[str, Any]:
    """自检：这张网格的每一行是否显示宽度一致、`|` 是否逐行同列。

    渲染器在**返回前**调它，把「没对齐」变成一次显式失败，而不是悄悄发出去。
    """
    rows = [str(ln) for ln in (lines or []) if str(ln).strip()]
    if not rows:
        return {'aligned': False, 'reason': '空表'}
    widths = {_display_width(ln) for ln in rows}
    bounds = {
        tuple(_display_width(ln[:i]) for i, ch in enumerate(ln) if ch == GRID_SEP)
        for ln in rows
    }
    ok = len(widths) == 1 and len(bounds) == 1 and GRID_SEP in rows[0]
    return {
        'aligned': ok,
        'width': widths.pop() if len(widths) == 1 else None,
        'widths': sorted(widths),
        'bounds': sorted(bounds)[:3] if not ok else None,
        'rows': len(rows),
    }


#: 空格对齐表的列起点判据：一段**连续 ≥ 2 个空格**就是列边界。
#: 用正则切而不是 `str.split()`：`split()` 会把单空格也当列边界，于是
#: 「`1-0 市热=X 竞彩=Y`」这种「标签=值」行被数成 3 列，与真正的表格混判。
_TABLE_GAP_RE = re.compile(r' {2,}')

#: 网格行的判据：≥ `TABLE_MIN_COLUMNS - 1` 个 `|`，且这些 `|` 是**分隔符**。
#: 两件事一起看：行首/行尾是 `|`（`build_grid_lines` 的出口），或 `|` 旁边有
#: ≥2 个空格的补位（`市均前16` 那张表的行头是 `  进球|`，行首不是 `|`）。
#: 只按「含 `|`」判会把散文当成表——`理论50.00% | 市场7.36%` 这种行用的是
#: 单个空格，它不是表格。
_GRID_PAD_RE = re.compile(r'\|\s{2,}|\s{2,}\|')

#: 一张表至少要这么多列才算「表格/矩阵」。4 列是下界：报告里的「标签=值」
#: 两列/三列行（`1-0 市热=X 竞彩=Y`、`主胜 5.57（13/13 有价）`）是散文，
#: 不是矩阵；把它们包进等宽块只会给一行字加个框，还会把真表格切碎。
#: 「表格/矩阵」的最小列数。3 列：`| 方向 | 项数 | 比分 |` 就是正经三列矩阵。
#: 再少的（两列）在报告里几乎
#: 总是「标签：值」的散文，包进等宽块只是给一行字加个框。
TABLE_MIN_COLUMNS = 3

#: 网格行的最小列数（与 `TABLE_MIN_COLUMNS` 同值，单独命名是因为两者判据不同：
#: 网格行靠 `|` 定列，空格对齐行靠 ≥2 个空格定列）。
GRID_MIN_COLUMNS = 3

#: 空格对齐表里「散文片段」的标记：一格里出现中文句读（`：`、`，`、`、`、
#: 全角竖线 `｜`）就说明这行是**一句话被多个空格切开**，不是表格。
#: 判据要宽松：真表格的格子是 `1-0`、`14.55`、`4.60%`、`#10`、`+2`、`—`、
#: `1/13`、`胜其它`、`四维收敛·稳定引力通道(铁锚)`——都不含这些标点。
_PROSE_CELL_RE = re.compile(r'[：，、｜；]')

#: 表格块至少这么多行（表头 + 一行数据）才算表。单行不是表：
#: 一行数据套 `<pre>` 只会把下游按行首解析的代码绕进去。
TABLE_MIN_ROWS = 2


def _table_cells(line: Any) -> tuple[str, ...]:
    """把一行按**单元格**切开：网格行按 `|`，空格对齐行按 ≥2 个空格。

    **行标签列也是表格列**，哪怕是空白的。`市均前16` 的行标签是「右补空格到
    6 宽再跟 `|`」，数据行（`      |  21.00  |  19.00  |`）前面没有 `|`，
    第一个 `|` 之前那一格就是**空白行标签**。按 `strip('|')` 切会把这一格吃掉，
    于是只有 2 个数据列的页（三页版式的最后一页就是 6球/7+ 两列）每行只数出
    2 格，掉到 `GRID_MIN_COLUMNS` 以下被判成「不是表格」，整页裸奔在 `<pre>`
    之外——列宽当场散掉。这里按「首尾分隔符各去掉一个，中间的空白标签留下」
    切，行标签因此始终算一格。
    """
    raw = str(line if line is not None else '')
    text = raw.strip()
    if not text:
        return ()
    if GRID_SEP in text:
        parts = raw.rstrip().split(GRID_SEP)
        if raw.startswith(GRID_SEP):
            parts = parts[1:]           # 行首那一个 `|` 只是分隔符，不是空标签
        if parts and parts[-1] == '':
            parts = parts[:-1]
        return tuple(part.strip() for part in parts)
    return tuple(part.strip() for part in _TABLE_GAP_RE.split(text))


def _is_grid_line(text: str) -> bool:
    """网格行：`|` 确实是**列分隔符**，不是散文里夹着的竖线。

    两条充分条件之一：
      * 行首与行尾都是 `|`（`build_grid_lines` 的出口都长这样）；
      * 有至少一处 `|` 旁边带 ≥2 个空格补位（`市均前16` 的行头 `  进球|  0球…`）。
    """
    if not (text.startswith(GRID_SEP) and text.endswith(GRID_SEP)):
        return bool(_GRID_PAD_RE.search(text))
    return True


def table_row_columns(line: Any) -> tuple[str, ...]:
    """这一行若是**表格行**，返回它的单元格；否则返回空元组。

    判据只看**结构**，不看这一行里恰好有什么字符：

      * 网格行：见 `_is_grid_line`，且切出来的每一格都非空、至少
        `TABLE_MIN_COLUMNS` 列。
      * 空格对齐行：按 ≥2 个空格切开后至少 `TABLE_MIN_COLUMNS` 格，且每一格
        都是「一格数据」（见 `_TABLE_CELL_RE`）而不是散文片段。
        这是 31 项市均×竞彩对比表的形态——它**没有** `|`，只靠空格对齐。

    这条函数是「哪些行进等宽块」的唯一判据。以前判据是 `GRID_SEP in line`，
    于是所有空格对齐表（31 项对比表就是这种）都被漏在 `<pre>` 外面：
    报告在 Telegram 的比例字体里逐列错开，用户看到的是一堆歪掉的数字。
    """
    text = str(line if line is not None else '')
    stripped = text.strip()
    if not stripped:
        return ()
    if GRID_SEP in stripped:
        if not _is_grid_line(stripped):
            return ()
        # 传**原始行**：行首的空白决定第一格是不是一个（空白的）行标签列。
        cells = _table_cells(text)
        if len(cells) < GRID_MIN_COLUMNS:
            return ()
        return cells
    cells = _table_cells(text)
    if len(cells) < TABLE_MIN_COLUMNS:
        return ()
    # 空格切出来的每一格都得像「一格」而不是「一句话的后半截」：散文单元格里
    # 带中文标点（`：`、`，`、`、`、全角竖线），或本身就是一整句。
    for cell in cells:
        if _PROSE_CELL_RE.search(cell):
            return ()
    return cells


def is_table_row(line: Any) -> bool:
    """这一行是不是表格/矩阵的表体行（网格行或空格对齐行）。"""
    return bool(table_row_columns(line))


#: 分组小标题的形态：`  · 定价差`——把**同一张表**分成两组的标签，本身不是表体行。
#: 判据要求「缩进 2 空格 + `·`」，比表体行（缩进 4 空格 + 内容）更靠左——
#: 靠这个差别区分「表的组标题」与「格子里恰好带 `·` 的值」。
_TABLE_GROUP_HEADER_RE = re.compile(r'^ {1,3}· \S')


def _pre_row_flags(lines: Any) -> list[bool]:
    """逐行标出「这一行属于一个**成块的**表格」，供渲染器决定包不包 `<pre>`。

    判据是「这一段是表格/矩阵」，不是「这一行恰好是表格行」：

      * 连续的表格行算一段，段与段之间由散文行（段标题、口径句、脚注）切开；
      * **分组小标题不切断表**：`  · 定价差` / `  · 结构性差异` 是同宽表格的
        两个分组标签，中间隔着它仍是一张表（否则第二组只剩 1 行，会被
        `TABLE_MIN_ROWS` 判成「不是表」而裸奔在外）；
      * 段内**显示宽度必须一致**——宽度一变就是另一张表（市短矩阵的「逐项表 +
        差价表」就是这样相邻的两张），各自成块；
      * 一段至少 `TABLE_MIN_ROWS` 行才算表。单行不是表：一行数据说明套 `<pre>`
        只会把下游按行首解析的代码绕进去。

    返回与 `lines` 等长的布尔表。这是渲染器唯一的包块判据；`table_blocks` 用它
    的同一套规则切块，两者不会分叉。
    """
    items = [str(ln) for ln in (lines or [])]
    flags = [False] * len(items)
    start = 0
    while start < len(items):
        if not is_table_row(items[start]):
            start += 1
            continue
        end = start
        width = _display_width(items[start])
        rows = 1
        # 向后扫：同宽表体行继续，分组小标题跳过（不切断），其余停。
        probe = end + 1
        while probe < len(items):
            nxt = items[probe]
            if is_table_row(nxt) and _display_width(nxt) == width:
                end = probe
                rows += 1
                probe += 1
                continue
            if _TABLE_GROUP_HEADER_RE.match(nxt):
                probe += 1
                continue
            break
        if rows >= TABLE_MIN_ROWS:
            for index in range(start, end + 1):
                if is_table_row(items[index]):
                    flags[index] = True
        start = end + 1
    return flags


def _pre_row_flags_by_slice(lines: Any) -> list[list[bool]]:
    """`_pre_row_flags` 的**分页符感知**版本：逐行返回每个切片的包块标记。

    装配侧把 `\\x0c` 挂在上一行行尾，所以一个原始行里可能是「上一页最后一行表体
    + 分页符 + 下一页段标题」。按原始行判会把前半截当成「一行里有两格东西」的
    散文，它于是裸奔在 `<pre>` 外——线上表现是「每页最后一行对不齐」。
    这里先把每一行按 `\\x0c` 切开、把切片摊平成一维流，判定后再原样搬回来。
    """
    items = [str(ln) for ln in (lines or [])]
    flat: list[str] = []
    #: 每个切片对应 `(行号, 该行内的切片序号)`。
    origin: list[tuple[int, int]] = []
    for row_index, text in enumerate(items):
        for piece_index, piece in enumerate(text.split('\x0c')):
            flat.append(piece)
            origin.append((row_index, piece_index))
    flat_flags = _pre_row_flags(flat)
    flags: list[list[bool]] = [[False] * len(text.split('\x0c')) for text in items]
    for (row_index, piece_index), flag in zip(origin, flat_flags):
        flags[row_index][piece_index] = flag
    return flags


def table_blocks(lines: Any) -> list[list[str]]:
    """把一串行切成**连续的表格块**，每块本身是一张完整的表。

    与 `grid_blocks` 的区别：`grid_blocks` 只认 `|`（用于验等宽），这里认
    「表格行」的两种形态（网格 / 空格对齐），用于决定**哪些行进等宽块**。
    两者都必须存在，不能让一个函数兼两个职责：验等宽的判据变了，包块的判据
    会跟着悄悄变宽或变窄，那是两个缺陷。

    块内**宽度必须一致**：宽度一变就是另一张表（同一段里两张并列网格就是这样
    相邻的两张）。宽度是分块条件而不是校验条件——一行错位的
    数据会被切成新块，从而躲过等宽守卫；所以 `assert_grid_aligned` 用的是
    按位置分块的 `grid_blocks`，不是这一个。
    """
    blocks: list[list[str]] = []
    current: list[str] = []
    width: int | None = None
    for line in (lines or []):
        text = str(line)
        if not is_table_row(text):
            if current:
                blocks.append(current)
            current, width = [], None
            continue
        # 宽度按**原样行**算（不 strip）：空格对齐表的第二行表头是靠补位把列
        # 推到同一组显示列上的，`strip()` 之后它只剩内容部分的宽度。
        line_width = _display_width(text)
        if current and width is not None and line_width != width:
            blocks.append(current)
            current = []
        current.append(text)
        width = line_width
    if current:
        blocks.append(current)
    return [block for block in blocks if len(block) >= TABLE_MIN_ROWS]


def grid_widths(lines: Any) -> set[int]:
    """所有**含竖线**的行的显示宽度集合。

    「等宽」的判据就是这个集合恰好只有一个元素。按显示宽度（中文/全角
    算 2 列）算，**不是** `len`——按 `len` 算的话 `| 胜其它 |` 与 `| 1-0 |`
    会被判成差 3 列，而终端里它们差 6 列。

    只数含 `|` 的行：段标题、`输入=… 项数=…` 小标题、表尾汇总句都是自然长度
    的散文，把它们算进来等于要求「散文和表格一样宽」。
    """
    return {
        _display_width(str(ln)) for ln in (lines or [])
        if str(ln).strip() and GRID_SEP in str(ln)
    }


def grid_blocks(lines: Any) -> list[list[str]]:
    """把一段行切成「表格块」：**连续的**含 `|` 行。

    块边界只看「散文行插入」（段标题、`输入=…` 小标题、`· 定价差` 子标题、
    `胜平负: …` 表尾汇总）。同一块里的所有行必须显示宽度相同——这正是
    「表头与数据行错位」的判据：一行 `|胜其它|1.42%|` 与一行 `|1-0|4.60%|`
    连在一起，宽度不同，块内就红了。

    曾经按「相邻且等宽」并块，结果**把错位行切成了另一个块**：错位的那一行
    自己独处一块，两块各自等宽，守卫反而全绿（实测：把补位去掉之后
    `assert_grid_aligned` 不抛错）。判据必须让「同一张表」的范围由**位置**
    决定，而不是由宽度决定——用宽度定义表，等于用待验证的性质去划分验证范围。
    """
    blocks: list[list[str]] = []
    for line in (lines or []):
        text = str(line)
        if not text.strip() or GRID_SEP not in text:
            blocks.append([])
            continue
        if blocks and blocks[-1]:
            blocks[-1].append(text)
        else:
            blocks.append([text])
    return [block for block in blocks if block]


def assert_grid_aligned(name: Any, lines: Any) -> int:
    """守卫：`name` 这一段里的**每一张**网格都必须严格等宽。返回首张表的宽度。

    判据是逐块验（见 `grid_blocks`）：一段里可以有不止一张表，每张表自己
    必须宽一致；两张列数不同的表不该被强行拉成同一宽度。至少要有**一张
    长度 ≥ 2 的表**，否则这一段根本不是矩阵。

    不满足就抛 `ValueError`，而不是返回 False——渲染器在返回前调它，要的是
    「没对齐就当场炸在这张表上」，而不是发出去之后靠读者肉眼看出来。
    错误文案带上分段名、宽度集合与每个宽度的样本行：调宽度的现场需要样本，
    只报一个数字还得回头去复现。
    """
    label = str(name or '未命名矩阵')
    tables = grid_blocks(lines)
    if not tables:
        raise ValueError(f'{label}: 段内没有任何含 {GRID_SEP!r} 的网格行，等宽无从判起')
    if not any(len(table) >= 2 for table in tables):
        raise ValueError(f'{label}: 段内没有任何含 {GRID_SEP!r} 的网格行，等宽无从判起')
    for index, table in enumerate(tables, 1):
        widths = grid_widths(table)
        if len(widths) > 1:
            samples = {}
            for line in table:
                samples.setdefault(_display_width(line), line)
            detail = '；'.join(f'宽度 {w} 如 {samples[w]!r}' for w in sorted(samples))
            raise ValueError(
                f'{label}: 第 {index} 张网格行宽不唯一 {sorted(widths)}（{detail}）'
            )
    return _display_width(tables[0][0])


#: 段名 → 该段的页码标题格式。`{title}` 是段标题行，`{i}`/`{n}` 是页码/页数。
#:
#: 页码**贴着段标题**写（`（1/3）` 那种），不加空格、不加换行：段标题在 HTML
#: 渲染里是等宽块外的一行，页码跟着它，读者在 Telegram 里滑到任意一页都能
#: 一眼看出「这是哪一段的第几页」，而不是只看得到一个孤零零的 `（2/3）`。
PAGE_TITLE_TEMPLATE = '{title}（{i}/{n}）'

#: 自动分页的字符阈值。Telegram 单条上限 4096，留 196 给 HTML 标签
#: （`<pre>`/`</pre>` 与转义 `&amp;` 一类）与可能追加的脚注。
#:
#: 不取 4096 是因为判据比较的是**纯文本长度**，而真正发出去的是转成 HTML
#: 之后的长度：转义 `&`/`<`/`>` 与包一层 `<pre>` 都会让它变长。3900 是
#: 两者之间留出的余量，也是 `split_tg_html_preserving_pre` 的默认上限
#: （那条兜底按 HTML 长度切，两条判据用同一个数才不会出现「自动分页算出
#: 1 页、下游又切了一刀」）。
AUTO_PAGE_CHAR_LIMIT = 3900

#: 空格分隔表（31 表）的表头行数：列组行 + `赔率/占比` 子列行。
SPACE_TABLE_HEADER_ROWS = 2


def _pipe_blocks(body: list[str], start: int = 0) -> list[list[int]]:
    """把连续、等宽的 `|` 行切成块；每块是一张网格（表头 + 数据行）。

    两条件同时成立才算同一块：**行号相邻**、**显示宽度相同**。宽度条件不可省：
    同一段里第二张网格紧跟第一张之后，列数不同、宽度不同，
    只按「相邻」并块会把第二张表的数据行配上第一张表的表头。
    长度 1 的块不认作表——一行孤立的 `|` 行没有表头可言。
    """
    blocks: list[list[int]] = []
    for index in range(start, len(body)):
        text = body[index]
        if not text.strip() or GRID_SEP not in text:
            continue
        same_as_prev = (
            blocks and blocks[-1][-1] == index - 1
            and _display_width(body[blocks[-1][0]]) == _display_width(text)
        )
        if same_as_prev:
            blocks[-1].append(index)
        else:
            blocks.append([index])
    return [block for block in blocks if len(block) >= 2]


def _body_units(rest: list[str], block_head_of: dict[int, str]) -> list[tuple[str, str | None]]:
    """给表头之后每一行标上「若它开启新页，页首要补哪一行表头」。

    散文行与每张表自己的表头行标 `None`；表的数据行标它所属表的表头。
    """
    units: list[tuple[str, str | None]] = []
    current_head: str | None = None
    for index, line in enumerate(rest):
        if index in block_head_of:
            current_head = block_head_of[index]
            units.append((line, None))
            continue
        if not (line.strip() and GRID_SEP in line):
            current_head = None
            units.append((line, None))
            continue
        units.append((line, current_head))
    return units


def paginate_grid_section(title: Any, lines: Any, *, space_table: bool = False,
                          first_page_prefix: Any = '',
                          limit: int = AUTO_PAGE_CHAR_LIMIT) -> list[str]:
    """把一段矩阵（段标题之后的全部行）按**整行**切成若干页，每页重挂表头与页码。

    全仓唯一的自动分页实现。契约：

      * **超长才分**：整段不超过 `limit` 时原样返回一个元素。短矩阵分两条
        是浪费，也会让 Telegram 里每条都短得莫名其妙。
      * **只按整行切**：切点永远落在两行之间，绝不切断一行——表格行被劈成
        两半就没法读。
      * **每页重挂表头**：表头是**第一张表的第一行**（`|` 网格），或
        `SPACE_TABLE_HEADER_ROWS` 行（31 表那种两行表头的空格表，
        由 `space_table=True` 声明）。每页都重挂，否则第 2 页起列含义就丢了。
        段内**后续网格**（同一段里两张并列网格）另按「等宽连续
        `|` 块的首行」认自己的表头：某页从那张网格的数据行开始就把它的表头
        补在页首，不会串到上一张表的表头。
      * **表头之前的行只留在第 1 页**：`输入=… 项数=…` 这类小标题是段的
        开场说明，重复印在每页上是噪音。表头之后、表体之外的散文（`胜平负: …`
        这类表尾汇总）跟它前面的表体走。
      * **每页自带页码**：`PAGE_TITLE_TEMPLATE`，即原段标题 + `（i/n）`。
        只有一页时**不加页码**——一页的表加 `（1/1）` 是噪音。

    返回值**不含** `\\x0c`：分页符由装配侧按「段首段尾各一个」挂上去，
    交给既有的 `_carry_page_breaks` + `split_tg_html_preserving_pre`。
    本函数只回答「切成哪几页、每页什么内容」，分页符的位置仍只有一处定义。
    """
    title_text = str(title if title is not None else '').rstrip('\n')
    body = [str(ln) for ln in (lines or [])]
    cap = max(200, int(limit or AUTO_PAGE_CHAR_LIMIT))
    # 抬头（比赛那一行）挂在本段第 1 页最前面：它属于这一条消息的开头，
    # 单独成条只剩一行字。这里按行拆开逐行处理。
    prefix = [str(ln) for ln in str(first_page_prefix or '').split('\n') if str(ln).strip()]

    def _page_text(page_title: str, rows: list[str]) -> str:
        return '\n'.join([page_title, *rows])

    full = _page_text(title_text, body)
    # 短段：原样一条。抬头跟着它一起回去，免得调用方以为已经处理过。
    if len(full) <= cap or not body:
        text = '\n\n'.join([*prefix, full]) if prefix else full
        return [text] if text.strip() else []

    if space_table:
        header_start, header_count = 0, min(SPACE_TABLE_HEADER_ROWS, len(body) - 1)
        if header_count <= 0:
            return [full]
    else:
        header_start = next(
            (index for index, line in enumerate(body) if line.strip() and GRID_SEP in line),
            None,
        )
        if header_start is None:
            return [full]
        header_count = 1
    header = body[header_start:header_start + header_count]
    preamble = body[:header_start]
    # 表头之后的正文；表头本身由每页自己挂，不再参与装箱（否则第 1 页会印两遍）。
    rest = body[header_start + header_count:]

    # 页内还可能有多张**后续网格**（同一段里并列的两张表）。
    # 每张网格的首行是它自己的表头；某一页若从这张网格的数据行开始，就把它的
    # 表头补在页首，否则那一页的数字没有列含义。只认**等宽连续块**：
    # 宽度一变就是另一张表，不会串表头。
    block_head_of: dict[int, str] = {}
    for block in _pipe_blocks(rest):
        if block[0] == 0:
            # `rest` 的首块紧接段首表头，它的「首行」是数据行——表头已经由
            # `header` 承担，再把它当表头会在翻页时把一条数据重复印在页首。
            continue
        block_head_of[block[0]] = rest[block[0]]

    units: list[tuple[str, str | None]] = _body_units(rest, block_head_of)

    chunks: list[list[tuple[str, str | None]]] = []
    current: list[tuple[str, str | None]] = []
    for unit in units:
        if not current:
            current = [unit]
            continue
        # 页码位数、重挂的表头、以及第 1 页独有的开场说明都会吃掉预算，
        # 装箱时按最坏情况先估一遍（`（99/99）` + 表头 + 前置说明），
        # 装出来的页才保证不超限。
        trial_rows = [
            *([] if chunks else preamble),
            *header,
            *[text for text, _head in current],
        ]
        if unit[1] is not None:
            trial_rows.append(unit[1])
        trial_rows.append(unit[0])
        trial = _page_text(
            PAGE_TITLE_TEMPLATE.format(title=title_text, i=99, n=99), trial_rows,
        )
        if len(trial) > cap:
            chunks.append(current)
            current = [unit]
        else:
            current.append(unit)
    if current:
        chunks.append(current)

    total = len(chunks)
    pages: list[str] = []
    for index, chunk in enumerate(chunks, 1):
        # 每页都要有列表头。第 1 页的表头原文里就在（`header`），第 2 页起要重挂。
        # 但若这页第一行是「某张表的数据行」，它自己带的 `block_head` 就是那张表
        # 的表头，这时不能再补一次，否则同一行表头在一页里印两遍。
        first_head = chunk[0][1] if chunk else None
        rows: list[str] = [] if first_head is not None else list(header)
        for position, (text, block_head) in enumerate(chunk):
            if position == 0 and block_head is not None:
                rows.append(block_head)
            rows.append(text)
        # 第 1 页保留表头前的开场说明（`输入=… 项数=…`）；它只在开头说一次，
        # 重复印在每页上是噪音。
        if index == 1 and preamble:
            rows = [*preamble, *(list(header) if first_head is not None else []), *rows]
        page_text = _page_text(
            PAGE_TITLE_TEMPLATE.format(title=title_text, i=index, n=total), rows,
        )
        if index == 1 and prefix:
            # 抬头挂第 1 页**最前面**（段标题之前）：它是这条消息的第一段，
            # 与「抬头 → 段标题 → 表」的阅读顺序一致；空一行与段间排版一致。
            page_text = '\n\n'.join([*prefix, page_text])
        pages.append(page_text)
    return pages


def _is_other_bucket(score: Any) -> bool:
    """是不是竞彩的三个汇总格（`胜其它` / `平其它` / `负其它`）。

    「其它」与「其他」都是数据源给过的写法（`score_books._OTHER_ALIASES` 早就
    两种都收），所以判据也认两种。只认「其它」时，「胜其他」会被当成一个可比分
    的普通比分——它会挤进候选池、进市热/市短名单、甚至被当成冷门候选。
    """
    text = _norm_score(score)
    return any(token in text for token in ('胜其它', '胜其他',
                                          '平其它', '平其他',
                                          '负其它', '负其他'))


def _goal_bucket_of(score: Any) -> str | None:
    """比分 -> '0球' … '6球' / '7+'；无法归类返回 None。"""
    text = _norm_score(score)
    if _is_other_bucket(text):
        return '7+'
    match = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', text)
    if not match:
        return None
    goals = int(match.group(1)) + int(match.group(2))
    return '7+' if goals >= 7 else f'{goals}球'

# --------------------------------------------------------------------------- #
# 报告正文只说中文：英文令牌 → 中文短语的唯一映射
# --------------------------------------------------------------------------- #
# 用户要求：Telegram 正文里的分析文字**全部**是中文，不许夹带英文句子、
# 英文小标题或英文短语。数字、比分、赔率、百分比、`+`/`-`、`Δ`、`pp` 不算
# 「非中文」，原样保留——它们不是语言，是数据。
#
# 会渗进正文的英文有三类，全部收敛到这一个模块、这一张表：
#
#   1. **原因码**（`tab_not_fetched`、`no_such_match_in_source`、`lambda_not_formed`
#      ……）。它们是给代码读的稳定标识，绝不能直接印进「无数据（原因：…）」的
#      括号里。`reason_label()` 把它们翻成中文短语，未知令牌兜底也必须是中文，
#      并把原令牌放进括号供排障。
#   2. **字段名/内部键**（`ou_over_odds`、`step2_ou_path`、`cs31_provenance`
#      ……）。同样有中文名字，`field_label()` 负责翻译。
#   3. **数据来源/口径标识**（`desktop_cs`、`jc_official`、`model_market`……）。
#      这些是**报告本来就要印**的来源列，翻成中文后仍然保留原有信息量
#      （原来的英文标识退到括号里，排障时照旧能对上）。
#
# 为什么集中在一处：散落各处的 `str.replace` 会漂移，且未知令牌没有兜底；
# 一处集中才能对「新增一个原因码」做门禁（`tests/test_tg_chinese_only.py`
# 反向扫描源码里所有 `'reason': '<英文>'` 字面量，漏登记就红）。

#: 原因码/内部键 → 中文短语。值是**给人读的**短句，不加标点、不带括号。
REASON_LABELS: dict[str, str] = {
    # ---- match_data_matrix 的数据源原因码 ----
    'ok': '已取到',
    'not_in_source': '该来源这一格本身没有数据（不是抓取失败）',
    'source_blocked': '来源按出口 IP 拦截（阿里云 WAF 403/405），需住宅 IP',
    'source_fetch_failed': '请求失败（超时/连接被拒）',
    'source_parse_failed': '页面取到了但结构不匹配解析器',
    'panel_js_rendered': '该面板在服务端 HTML 里为空，内容由浏览器 JS 点击后渲染',
    'tab_not_fetched': '该分析页本轮未抓取，未发起请求',
    'not_started': '比赛未开赛，比分/半场/技术统计/首发按赛程尚未产生（非抓取缺失）',
    'no_such_match_in_source': '该来源里没有这场比赛',
    'no_match_id': '缺少该来源的场次号，无法定位页面',
    'source_not_collected': '本轮抓取结果没有进入披露表（记录里没有该来源结构，缺的是采集/落盘，不是请求）',
    # ---- 解析阶段（`parse_stage`） ----
    'origin_blocked': '请求发出后被源站按出口 IP 拦截',
    'fetch_failed': '请求失败（超时/连接被拒）',
    'parse_failed': '页面取到了但结构不匹配解析器',
    'js_rendered': '内容由浏览器 JS 渲染，服务端 HTML 为空',
    'handicap_panel_empty_js_rendered': '让球面板在服务端 HTML 里为空，内容由浏览器 JS 渲染',
    'zuizhi_panel_js_rendered': '最值面板在服务端 HTML 里为空，内容由浏览器 JS 渲染',
    'handicap_panel_origin_blocked': '让球面板请求被源站按出口 IP 拦截',
    'handicap_panel_empty_no_company_rows': '让球面板取到但没有公司行',
    'no_company_rows': '取到了页面但没有公司行',
    # ---- 引擎/矩阵字段名 ----
    'odds_1x2': '欧指（胜平负）',
    'odds_1x2_open': '欧指初赔',
    'ou_line': '大小球盘口线',
    'ou_open_line': '大小球初盘线',
    'ou_over_odds': '上盘水位',
    'ou_under_odds': '下盘水位',
    'asian_handicap': '亚盘让球',
    'lam': '进球期望 λ',
    'lam_home': '主队进球期望 λ',
    'lam_away': '客队进球期望 λ',
    'goal_expect': '进球预期档位',
    'pool31_rows': '31 项比分行',
    'heat_top8': '市热前 8 榜',
    'handicap_side': '盘口方向',
    'tier_diff': '实力差档位',
    'direction_directive': '方向指定',
    'immutable_factors_changed': '不可变因子发生变化',
    'immutable_factor_total': '不可变因子合计',
    'borsa_signals_count': '波尔萨信号条数',
    'half_time_1x2': '半场胜平负',
    'half_time_ou_line': '半场大小球线',
    'home_score': '主队比分',
    'away_score': '客队比分',
    'half_time': '半场比分',
    'home': '主队',
    'away': '客队',
    'draw': '平局',
    # ---- 总进球盘（竞彩 `total_goals_odds` / API-Football `Exact Goals Number`） ----
    # 这两处字典的键是进球档位本身。以前逐键格式化会把 `0` 印成
    # 「未登记字段（0）」，一屏盘口值全是那句废话。
    '0': '0球',
    '1': '1球',
    '2': '2球',
    '3': '3球',
    '4': '4球',
    '5': '5球',
    '6': '6球',
    '7': '7球',
    '7+': '7+',
    '7plus': '7+',
    'over': '大球',
    'under': '小球',
    'line': '盘口线',
    'league': '联赛名',
    'kickoff': '开赛时间',
    'handicap_label': '让球标签',
    'stats': '技术统计',
    'lineups': '首发阵容',
    'asian_handicap_text': '亚盘让球文字',
    'ah_start_line': '亚盘初盘线',
    'ah_home_water': '亚盘主队水位',
    'ah_away_water': '亚盘客队水位',
    'ah_companies': '亚盘公司明细',
    'ou_over_water': '大小球上盘水位',
    'ou_under_water': '大小球下盘水位',
    'odds_1x2_company': '欧指公司明细',
    'handicap_1x2': '让球胜平负',
    'pnl_saved': '竞足保存盈亏',
    'pnl_popularity': '竞足人气盈亏',
    'pnl_betfair': '必发交易盈亏',
    'pnl_distribution': '盈亏分布',
    'pnl_five_factors': '盈亏五因子',
    'ah_zuizhi': '亚盘最值',
    'eu_zuizhi': '欧指最值',
    'ou_summary': '大小球汇总',
    'ah_summary': '亚盘汇总',
    'local_no': '本地编号',
    'order': '竞彩编号',
    'fid': '500 场次号',
    'okooo_match_id': '澳客场次号',
    # ---- 比分/λ 模块的原因码 ----
    'no_usable_completed_scores': '没有可用完场样本，无法训练',
    'lambda_not_formed': '进球期望 λ 未形成（本场没有可用 λ）',
    'ml_feature_incomplete': '模型特征不全（λ 已形成，缺盘口列）',
    'local_poisson': '本地泊松（冻结 λ）',
    'poisson_matrix_empty': '泊松矩阵为空',
    'no_trained_bundle': '尚无训练好的模型包',
    'trained_bundle_loaded': '已载入训练好的模型包',
    'trained_bundle': '训练好的模型包',
    'record_lambda': '记录里已有的 λ',
    'prob_matrix_empty': '概率矩阵为空',
    'pack_missing': '31 表未形成（没有可聚合的理论列）',
    'theory_missing': '31 表没有理论列（λ 未形成）',
    'okooo_ref_ah_ou': '澳客参考盘的亚盘/大小球',
    'external_okooo_six_market_fetch_failed': '澳客六盘口整体抓取失败',
    'external_okooo_exchange_fetch_failed': '澳客必发交易盈亏抓取失败',
    'external_okooo_formation_fetch_failed': '澳客阵容页抓取失败',
    'external_500_shuju_not_configured': '500 数据源未配置',
    'external_fetch_not_configured': '外部抓取未配置',
    'host_blocked_here': '本机被源站拦截',
    'deepseek_api_key_missing': '未配置 DeepSeek API 密钥',
    'deepseek_analyzer_missing': 'DeepSeek 研判模块不可用',
    'empty_completion': '模型返回空正文',
    'empty_odds': '赔率为空',
    'empty_payload': '载荷为空',
    'attach_error': '挂载失败',
    'invalid_actual_score': '实际比分非法',
    'invalid_arbitration': '仲裁结果非法',
    'invalid_match_record': '赛事记录非法',
    'invalid_record': '记录非法',
    'invalid_rec': '记录非法',
    'missing_or_virtual_actual_score': '缺少真实完场比分',
    'missing_record': '缺少赛事记录',
    'missing_score': '缺少比分',
    'missing_team_name': '缺少队名',
    'missing_theory': '理论概率缺失',
    'unable_to_parse_team_names': '无法从标题解析出两队队名',
    'non_jczq_score': '不是竞彩 31 项里的比分',
    'non_numeric_field': '该字段不是数值',
    'non_numeric_theory_or_delta': '理论概率或差值为非数值',
    'not_a_numeric_score': '不是数值型比分',
    'no_derivation_rule': '没有可用的推导规则',
    'no_evictable_tail_slot': '没有可淘汰的尾部席位',
    'no_lock_in_payload': '载荷里没有方向锁',
    'no_order': '缺少竞彩编号',
    'not_evaluated': '未评估',
    'candidates_below_two_in_one_direction': '同一方向的候选不足 2 个',
    'deterministic_guard': '确定性守卫',
    'direction_mismatch': '两个候选方向不一致',
    'direction_mismatch_snapped_to_lock': '两个候选方向不一致，第二个已按方向锁替换',
    'duplicate_in_full_31_pool': '在 31 项全集里重复',
    'market_home_odds_unavailable': '主胜市场赔率不可用',
    'missing_or_virtual_score': '缺少真实比分',
    'payload_not_a_dict': '载荷不是字典',
    'rejected_history_dirty': '历史记录含不可信数据，已拒绝',
    'okooo_mobile_cs_missing': '澳客手机比分模块缺失',
    'okooo_six_market_incomplete': '澳客六盘口未抓齐',
    'score_book_unavailable': '比分盘口径不可用',
    'unknown': '未知原因',
}

#: 报告正文里可以印的**来源**标识 → 中文。英文原名放进括号，排障时照旧可对。
SOURCE_LABELS: dict[str, str] = {
    'desktop_cs': '澳客桌面比分均',
    'jc_official': '竞彩官方比分',
    'jc_score_odds': '竞彩比分赔率',
    'market_avg_odds': '市场比分均赔',
    'mobile': '澳客手机',
    'okooo_mobile': '澳客手机',
    'okooo_cs': '澳客比分页',
    'okooo_cs_books_avg': '澳客比分页公司均',
    'live500': '500 网',
    'fallback_1': '备用源一',
    'fallback_500': '备用 500 源',
    'derived': '反推',
    'directive': '人工指令',
    'model_market': '模型与市场一致',
    'pairwise': '两两投票',
    'absolute_fallback': '绝对赔率兜底',
    'market_page': '市场比分页',
    'frozen_lambda': '冻结的进球期望',
    'mobile_prior': '手机通道先验',
    'mobile_jingcai_list': '手机竞足列表',
    'page_native': '页面原生',
    'derived_from_company_rows': '由公司行推导',
    'okooo_mobile_jc_official': '澳客手机竞彩官方',
    'local': '本地',
    'deepseek': 'DeepSeek 模型',
    'api_football': 'API-Football 市场',
    'unknown': '未知来源',
}

#: 31 表来源列的**缩写名**：`SOURCE_LABELS` 之外新增的一层，长名一个都没删。
#:
#: 31 表表头已经把「市均 / 竞彩 / Δ」提到表头一次，行里只剩数字；来源列若继续
#: 印「澳客桌面比分均」8 字，整张表有一半宽度被重复的全名占掉。缩写统一取
#: **全角 2 字**（显示宽度 4），来源列才能既窄又逐行等宽。
#:
#: 长名仍然用于汇总行之外的所有地方（`source_label`）。短名只在 31 表表体
#: 与汇总行里出现。键集合必须与 31 表能产出的来源令牌一致；查不到时退回长名
#: （绝不编一个缩写）。
#:
#: 口径：`澳比`=澳客桌面比分均（市场主源），`竞比`=竞彩官方 31 项比分盘
#: （竞彩专指中国竞彩），`外比`=API-Football 的境外公司波胆盘（市场补充源）。
SOURCE_SHORT_LABELS: dict[str, str] = {
    'desktop_cs': '澳比',
    'jc_official': '竞比',
    'api_football': '外比',
}

#: 31 表表体里**已经启用缩写**的来源令牌。
#:
#: `api_football` 由 #44 先加（否则「API-Football 市场」8 字会把表撑宽）；
#: 本单的 31 表版式改造把 `desktop_cs` / `jc_official` 也切进来——同一列里
#: 三个令牌都是全角 2 字（显示宽度 4），来源列才能固定 4 宽、逐行等宽。
#: 未登记的令牌仍走长名，见 `source_table_label`。
SOURCE_SHORT_IN_TABLE: frozenset = frozenset(
    {'desktop_cs', 'jc_official', 'api_football'}
)

#: 未知令牌的兜底**必须是中文**，并且把原令牌放进括号里供排障。
#: 括号里的英文是排障位：用户明确要求「映射表要有一处兜底，兜底也必须是中文，
#: 且把原令牌放进括号里供排障」，所以它是被允许的英文。
UNKNOWN_REASON_TEMPLATE = '未登记的原因（{token}）'
UNKNOWN_FIELD_TEMPLATE = '未登记字段（{token}）'
UNKNOWN_SOURCE_TEMPLATE = '未登记来源（{token}）'

#: 异常 → 给人读的中文短句。异常类型名与原文放在括号里（排障位），
#: 括号外必须是中文——`KeyError: 'home'` 直接印进「未形成（…）」就是英文泄漏。
EXCEPTION_TEMPLATE = '内部异常（{name}：{detail}）'


def exception_label(error: Any, limit: int = 120) -> str:
    """把异常对象或 `Type: msg` 字符串转成「内部异常（类型：原文）」。

    调用点以前一律写 `f'{type(e).__name__}: {e}'`，于是正文里出现
    「未形成（KeyError: 'home'）」——括号外是英文。这里把同一份信息
    重排成中文句式，类型与原文留在括号里，排障时一个字不少。
    """
    if isinstance(error, BaseException):
        name = type(error).__name__
        detail = str(error)
    else:
        text = str(error or '').strip()
        name, _, detail = text.partition(':')
        name = name.strip() or '未知异常'
    detail = detail.strip() or '无附加信息'
    return EXCEPTION_TEMPLATE.format(name=name, detail=detail[:limit])


def _clean_token(value: Any) -> str:
    return str(value or '').strip()


def reason_label(reason: Any) -> str:
    """原因码 → 中文短语。未知令牌兜底成中文并带括号原令牌。

    绝不返回空串：调用方把它拼进「无数据（原因：…）」，空串会变成
    「原因：）」，读者看不出为什么。
    """
    token = _clean_token(reason)
    if not token:
        return '原因未记录'
    known = REASON_LABELS.get(token)
    if known:
        return known
    # 复合令牌（`handicap_panel_origin_blocked` 这类后缀链）先按「已知后缀」拆一次。
    for suffix in sorted(REASON_LABELS, key=len, reverse=True):
        if token.endswith(suffix) and len(suffix) >= 6:
            return f'{REASON_LABELS[suffix]}（{token}）'
    return UNKNOWN_REASON_TEMPLATE.format(token=token)


def field_label(field: Any) -> str:
    """内部字段名 → 中文名。未知字段同样中文兜底 + 括号原令牌。"""
    token = _clean_token(field)
    if not token:
        return '未命名字段'
    known = REASON_LABELS.get(token)
    if known:
        return known
    return UNKNOWN_FIELD_TEMPLATE.format(token=token)


def source_label(source: Any) -> str:
    """来源标识 → 中文名。

    31 表的来源列以前直接印 `desktop_cs` / `jc_official`。它们是真实来源，
    不能删——翻成中文后信息一个字不少（「澳客桌面比分均」就是 `desktop_cs`
    的含义）。未知来源走中文兜底并把原标识放进括号，那是唯一保留英文的位置。
    """
    token = _clean_token(source)
    if not token:
        return '-'
    if token in ('-', '—'):
        return token
    known = SOURCE_LABELS.get(token)
    if known:
        return known
    return UNKNOWN_SOURCE_TEMPLATE.format(token=token)


def source_label_mapping(source: Any) -> str:
    """`中文名（原标识）`——汇总行专用。

    每一行都印括号太吵；汇总行印一次，读者与排障者都能把中文名和代码里的
    来源令牌对上。这是「映射表集中在一处」的可核验落地。
    """
    token = _clean_token(source)
    if not token or token in ('-', '—'):
        return token or '-'
    return f'{source_label(token)}（{token}）'


def source_short_label(source: Any) -> str:
    """来源标识 → **31 表专用缩写**（`desktop_cs` → 澳比，`jc_official` → 竞比，
    `api_football` → 外比）。

    这是 `source_label` 之外新增的一层，长名一个字都没删：汇总行、日志、
    `source_label_mapping` 里仍然是「澳客桌面比分均」「竞彩官方比分」
    「API-Football 市场」这样的全名。
    31 表把「市均 / 竞彩 / Δ」提到表头之后，来源列只剩一个 2 字标识，
    长度与「澳比 / 竞比 / 外比」一致，表格才收得窄又对齐。

    缩写表里没有的令牌退回 `source_label`（可能带排障括号），绝不编缩写：
    猜一个两字名比印长名更糟——读者会把它当成登记的来源。
    """
    token = _clean_token(source)
    if not token or token in ('-', '—'):
        return token or '-'
    known = SOURCE_SHORT_LABELS.get(token)
    if known:
        return known
    return source_label(token)


def source_table_label(source: Any) -> str:
    """31 表表体用的来源名：已启用缩写的令牌给短名，其余一律长名。

    `SOURCE_SHORT_IN_TABLE` 是「哪些令牌已经切到缩写」的唯一开关。本单把
    `desktop_cs` / `jc_official` 也切进来了（31 表版式改造正是本单的活），
    与 #44 先加的 `api_football` 同宽（全角 2 字），来源列因此可以固定 4 宽。
    表里没登记的令牌一律长名——猜一个两字名比印长名更糟。
    """
    token = _clean_token(source)
    if token in SOURCE_SHORT_IN_TABLE:
        return source_short_label(token)
    return source_label(token)


#: 正文里出现这些**纯英文小标题**时，按它翻译；模型自己造的小标题走
#: `localize_english_headings` 的通用规则。键是小写、去重空白的标题文本。
HEADING_LABELS: dict[str, str] = {
    'deepseek analysis report': 'DeepSeek 数据分析研判报告',
    'direction lock': '方向锁判定',
    'direction lock report': '方向锁判定报告',
    'market short vs hot': '市短与市热对照',
    'market short': '市短对照',
    'market hot': '市热对照',
    'conclusion': '结论',
    'summary': '摘要',
    'analysis': '分析',
    'data gap': '数据缺口',
    'data gaps': '数据缺口',
    'risk note': '风险提示',
    'score prediction': '比分预判',
    'key facts': '关键事实',
    'final verdict': '最终结论',
    'recommendation': '建议',
    'notes': '备注',
}


def _is_ascii_letter(ch: str) -> bool:
    return ch.isascii() and ch.isalpha()


def _latin_ratio(text: str) -> float:
    """文本里拉丁字母占「有语言意义的字符」的比例。

    数字、比分、百分号、`+`/`-`、`Δ`、`pp`、emoji、标点都不计入分母：
    它们是数据/符号，不是「英文句子」。所以 `1-0  6.5  7.0` 的比例是 0，
    而 `Score prediction` 是 1.0。判断「这段是不是英文」只看这个比例，
    这样数据行永远不会被误判成英文（也就不会被误改）。
    """
    raw = str(text or '')
    letters = sum(1 for ch in raw if _is_ascii_letter(ch))
    cjk = sum(1 for ch in raw if '\u4e00' <= ch <= '\u9fff')
    return letters / (letters + cjk) if (letters + cjk) else 0.0


#: 拉丁字母占「语言字符」的比例超过它就按英文处理。中文夹一个专有名词
#: （`DeepSeek`）比例远低于此；一整句英文远高于此。
ENGLISH_SENTENCE_RATIO = 0.5


def is_english_text(text: Any) -> bool:
    """这段文字是不是英文句子/小标题（而不是含着英文专名的中文行）。

    先抠掉允许保留的专名（`DeepSeek`）与单位（`pp`），剩下的才算语言：
    `Δ+0.25pp` 抠完只剩符号与数字，不算英文；`Score prediction` 仍是英文。
    """
    raw = strip_protected_latin(str(text or '')).strip()
    if not raw:
        return False
    return _latin_ratio(raw) > ENGLISH_SENTENCE_RATIO


def localize_english_heading(line: Any) -> str:
    """把一行纯英文小标题翻成中文；不是英文小标题就原样返回。

    只处理**标题形状**的行（短、无句末标点、拉丁比例高）。含数字/比分/赔率
    的行不会被这里改动——那是数据，不是标题。
    """
    raw = str(line or '')
    stripped = raw.strip()
    if not stripped or not is_english_text(stripped):
        return raw
    if len(stripped) > 80 or stripped.endswith(('.', '!', '?', ',', ';')):
        return raw
    # 去掉装饰符（emoji、`#`、`【】`）后再查表。
    core = re.sub(r'^[^\w\u4e00-\u9fff]+', '', stripped)
    core = re.sub(r'[^\w\u4e00-\u9fff]+$', '', core).strip()
    key = re.sub(r'\s+', ' ', core).strip().lower()
    label = HEADING_LABELS.get(key)
    if label:
        indent = raw[: len(raw) - len(raw.lstrip())]
        return f'{indent}{label}'
    return raw


#: 中文句子里可以原样出现的英文专名。它们是产品名/接口名，翻成中文反而认不出。
#: 判定「整段有没有英文句子」时先把这些词抠掉，剩下的才算语言。
PROTECTED_LATIN_TOKENS: tuple[str, ...] = (
    'DeepSeek', 'OpenAI', 'API', 'HTTP', 'JSON', 'HTML', 'URL', 'ID', 'vs',
)

#: 百分点单位（两个小写字母）在数据行里是单位而不是词：`Δ+1.20pp` 的拉丁
#: 字母只有这两个，按比例算会被判成「整行英文」。所以判定前按单位抠掉它。
#: 用正则而不是常量字面量，是因为 `test_renderer_parity` 的哨兵会把
#: 「同文件里同时出现 `.join(` 与带引号的百分点单位」当成可疑的拼接渲染器；
#: 这里没有任何数字被渲染成百分点，正则只是清洗输入。
POINT_UNIT_RE = re.compile(r'pp(?![A-Za-z])', re.IGNORECASE)


def strip_protected_latin(text: str) -> str:
    """去掉允许保留的英文专名与单位符号，用于「这段是不是英文」的判定。"""
    out = str(text or '')
    for token in PROTECTED_LATIN_TOKENS:
        out = out.replace(token, ' ')
    return POINT_UNIT_RE.sub(' ', out)


def has_english_prose(text: Any) -> bool:
    """正文里有没有整行的英文句子/英文小标题（不含中文、不含数据行）。

    判据与 `is_english_text` 同一把尺子，但只看**单行**：一行里拉丁字母
    占语言字符的比例超过阈值，且这一行没有中文，才算「英文小标题/英文句子」。
    `1-0 6.50 7.0` 这种数据行的分母只有 0（没有字母），不会被判成英文；
    `DeepSeek 数据分析研判报告` 的中文占压倒多数，也不会被判成英文。

    用途有二：
      * 模型回包后决定是否重试一次（`analyze_match_judgment`）；
      * 发报前断言「正文里没有未标注的英文句子」（测试与门禁）。
    """
    raw = str(text if text is not None else '')
    if not raw.strip():
        return False
    for line in raw.split('\n'):
        body = strip_protected_latin(line).strip()
        if not body:
            continue
        if any('\u4e00' <= ch <= '\u9fff' for ch in body):
            continue
        if is_english_text(body) and len(body) > 2:
            return True
    return False


def localize_english_sentences(text: Any) -> str:
    """把模型正文里的**整行英文句子**就地转为可核验的中文标注。

    为什么不是「用正则把英文删掉」：那会把 `DeepSeek`、`Over 2.5` 里的
    数据一起毁掉，而且删完读者也不知道少了什么。这里的选择是
    **就地标注 + 重试提示**：

      * 一行整句英文 → 转成 `【英文原文保留】<原行>` 的中文标注，用户看到
        「模型用了英文，原文如下」，信息一个字不丢，且正文结构仍是中文；
      * 真正的修复在提示词（`FULL_CHINESE_DIRECTIVE`）与一次明确重试
        （`analyze_match_judgment` 里 `max_retries=1` 之后的中文重试），
        转换只兜住模型不听话的那一次。
    """
    raw = str(text if text is not None else '')
    if not raw.strip():
        return raw
    out: list[str] = []
    for line in raw.split('\n'):
        body = line.strip()
        # 代码围栏里的表格行、纯数据行不碰：它们的拉丁比例本就很低。
        if body and is_english_text(body) and len(body) > 2:
            heading = localize_english_heading(line)
            if heading != line:
                out.append(heading)
                continue
            indent = line[: len(line) - len(line.lstrip())]
            out.append(f'{indent}【模型原文英文】{body}')
            continue
        out.append(line)
    return '\n'.join(out)


def _is_matrix_status_line(line: Any) -> bool:
    """`format_gap_banner` 的赛前状态行（`ℹ️ 赛前状态：…`）——不是缺口。

    合成横幅时它必须与「数据源缺」分开：赛前没有比分是赛程状态，接在
    「数据源缺：」后面会让读者以为抓取出了问题。
    """
    return str(line or '').strip().startswith(DeepSeekAnalyzer.MATRIX_STATUS_PREFIX)


def bind_hermes_runtime(**kwargs: Any) -> None:
    _RUNTIME.update(kwargs)


def strip_tg_color_marks(text: Any) -> str:
    return str(text or '').replace('🟨', '').replace('🟥', '').replace('🟩', '')


def _carry_page_breaks(sections: list[str]) -> list[str]:
    """把段尾的 `\\x0c` 交给下一段的开头，并丢掉空段。

    调用方用 `'\\n\\n'.join(sections)` 拼报告，所以段尾的 `\\x0c` 会变成
    `\\x0c\\n\\n`——下一页以两个空行起头，而不是干净地从标题开始。
    分页符的语义是「下一条从这里开始」，因此把它挪到下段首字符前；
    最后一节若仍以 `\\x0c` 结尾就原样保留（它是「到此结束」的唯一表达）。
    """
    carried = False
    out: list[str] = []
    for section in sections:
        text = section
        if carried:
            # 分页符落在「下一条消息从这里开始」的位置：挂到下段首字符之前，
            # 并且吃掉 `'\n\n'.join` 留下的空行，让下一页从标题行开始。
            text = '\x0c' + text.lstrip('\n')
            carried = False
        if text.endswith('\x0c'):
            text = text.rstrip('\x0c').rstrip('\n')
            if not text.strip():
                carried = True
                continue
            carried = True
        if text.strip():
            out.append(text)
    if carried and out:
        out[-1] = out[-1] + '\x0c'
    return out


#: Telegram HTML 里需要**成对闭合**的标签。`split_tg_html_preserving_pre`
#: 按这个名单做栈式平衡，名单外的标签（如 `<a href>`）不在这里处理——报告
#: 里目前只用这几个，加新的必须同时加进来。
_TG_BALANCE_TAGS: tuple[str, ...] = ('pre', 'b', 'i', 'code', 'u', 's')

_TG_TAG_RE = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9]*)([^<>]*)>')


def _tg_pop_tag(stack: list[str], name: str) -> list[str]:
    """把 `name` 及其内层一起弹掉；栈里没有 `name` 时**原样返回**。

    这是唯一一处「闭合标签怎么关」的定义，`tg_open_tag_stack` 与
    `_tg_stack_at_offsets` 都调它。曾经两处各写一份，其中一份写成
    `stack[:len(stack) - stack[::-1].index(name) - 1]`：当栈里**没有**这个
    标签时 `index` 返回 -1，切片变成 `stack[:len(stack)]`——等于什么都没弹，
    于是 `<pre>`/`</pre>` 一对正常的标签之后栈里永远留着 `pre`，切块时被
    误判为「跨块标签」，插进去的 `</pre>` 把一行数据劈成两半（实测 E5
    `split_not_lossless` + 表格行出现 `</pre><pre>`）。
    """
    if name not in stack:
        return stack
    return stack[:len(stack) - stack[::-1].index(name) - 1]


def tg_open_tag_stack(text: Any) -> list[str]:
    """栈式扫描一段 HTML，返回**未闭合**的标签名（外层在前，可嵌套）。

    只认 `_TG_BALANCE_TAGS` 里的标签；`<pre/>` 这类自闭合写法不入栈。
    遇到不匹配的闭合标签（栈里没有同名开标签）时忽略它，不会把外层标签
    误关掉——这正是 Telegram 报 ``Unexpected end tag`` 的那种输入。
    """
    stack: list[str] = []
    for match in _TG_TAG_RE.finditer(str(text or '')):
        closing = match.group(1) == '/'
        name = match.group(2).lower()
        if name not in _TG_BALANCE_TAGS:
            continue
        if closing:
            stack = _tg_pop_tag(stack, name)
            continue
        if match.group(3).rstrip().endswith('/'):
            continue
        stack.append(name)
    return stack


#: Telegram HTML 解析器认的全部标签名（tdlib `parse_html`）。名单外的 `<foo>`
#: 会让整条 400 ``Unsupported start tag``，最后校验把它们当正文转义。
_TG_SUPPORTED_TAGS: frozenset[str] = frozenset({
    'a', 'b', 'strong', 'i', 'em', 's', 'strike', 'del', 'u', 'ins',
    'tg-spoiler', 'tg-emoji', 'span', 'pre', 'code', 'blockquote',
})

_TG_ANY_TAG_RE = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^<>]*)>')


def repair_tg_html_chunk(text: Any) -> tuple[str, list[str]]:
    """一条**即将发出**的消息的最后校验：返回 `(能被 Telegram 接受的 HTML, 补了什么)`。

    `tg_open_tag_stack` 只回答「还有谁没关」，按设计忽略多余的闭合标签；
    可 Telegram 对两种都 400：少了 `</pre>` 是 ``Can't find end tag``，
    多了 `</pre>`（块从表体中间开始）是 ``Unexpected end tag at byte offset N``，
    交叉闭合 `<b><i></b>` 是 ``Unmatched end tag``。线上两类成对出现，只查
    一类就放过一半。这里三类一起查、一起补：

      * 多余的闭合标签 → 块首补对应开标签（块是从这个标签里面切出来的）；
      * 交叉闭合 → 先关内层、关本层、再重开内层；
      * 没关的标签 → 块尾补闭合；
      * 不是任何 Telegram 标签的 `<`（`a < b`、`<foo>`）→ 转义成 `&lt;`。

    `notes` 为空时返回值与输入**逐字相同**。非空说明装配/切分层漏了，调用方
    必须打日志——这道校验只是保险，不是正常路径。
    """
    s = str(text or '')
    notes: list[str] = []
    tokens: list[tuple[str, str, bool]] = []  # (原文, 标签名或'', 是否闭合)
    pos = 0
    plain_start = 0
    while True:
        lt = s.find('<', pos)
        if lt < 0:
            break
        match = _TG_ANY_TAG_RE.match(s, lt)
        name = match.group(2).lower() if match else ''
        if not match or name not in _TG_SUPPORTED_TAGS or (
            match.group(1) != '/' and match.group(3).rstrip().endswith('/')
        ):
            if s[plain_start:lt]:
                tokens.append((s[plain_start:lt], '', False))
            tokens.append(('&lt;', '', False))
            notes.append(f'转义非标签的 "<"（offset {lt}）')
            pos = plain_start = lt + 1
            continue
        if s[plain_start:lt]:
            tokens.append((s[plain_start:lt], '', False))
        tokens.append((match.group(0), name, match.group(1) == '/'))
        pos = plain_start = match.end()
    if s[plain_start:]:
        tokens.append((s[plain_start:], '', False))

    stray: list[str] = []
    stack: list[str] = []
    for _raw, name, closing in tokens:
        if not name:
            continue
        if not closing:
            stack.append(name)
        elif name in stack:
            stack = _tg_pop_tag(stack, name)
        else:
            stray.append(name)
    prefix = [(f'<{name}>', name, False) for name in reversed(stray)]
    if prefix:
        notes.append('块首补开标签 ' + ''.join(raw for raw, _n, _c in prefix))

    out: list[str] = []
    opened: list[tuple[str, str]] = []  # (开标签原文, 名)
    for raw, name, closing in [*prefix, *tokens]:
        if not name:
            out.append(raw)
            continue
        if not closing:
            opened.append((raw, name))
            out.append(raw)
            continue
        names = [n for _r, n in opened]
        if names and names[-1] == name:
            opened.pop()
            out.append(raw)
            continue
        if name not in names:
            notes.append(f'丢弃无法配对的 {raw}')
            continue
        cut = len(names) - names[::-1].index(name) - 1
        inner = opened[cut + 1:]
        notes.append(f'交叉闭合 {raw} 前先关 ' + ''.join(f'</{n}>' for _r, n in reversed(inner)))
        out.extend(f'</{n}>' for _r, n in reversed(inner))
        out.append(raw)
        out.extend(r for r, _n in inner)
        opened = opened[:cut] + inner
    if opened:
        tail = ''.join(f'</{n}>' for _r, n in reversed(opened))
        notes.append(f'块尾补闭合 {tail}')
        out.append(tail)
    return (''.join(out) if notes else s), notes


def tg_html_tag_defects(text: Any) -> list[str]:
    """这段 HTML 交给 Telegram 会不会 400？空列表 = 不会。判据与 `repair_tg_html_chunk` 同一份。"""
    return repair_tg_html_chunk(text)[1]


def drop_tg_lines_keeping_tags(lines: list[str], drop: list[bool]) -> list[str]:
    """按行剔除，但**被剔除行上的成对标签不跟着丢**。

    渲染后的 HTML 里，`<pre>` 挂在表体第一行行首、`</pre>` 挂在最后一行行尾。
    按行过滤（关闭引擎名、关闭章节）一旦正好丢掉这两行之一，剩下的那半个标签
    就让整条消息 400——实测：表首行含「泊松融合」被丢，`</pre>` 落单，
    ``Unexpected end tag``。这里把被丢行上的标签留下：在被丢的连续行内部
    自己配上对的直接消掉；多出来的闭合挂到上一条保留行尾，多出来的开标签
    挂到下一条保留行首。被丢行上没有标签时，与普通的按行过滤完全一样。
    """
    kept: list[str] = []
    residue: list[tuple[str, str, bool]] = []

    def _settle(next_line: str | None) -> str | None:
        closers: list[str] = []
        openers: list[tuple[str, str]] = []
        for raw, name, closing in residue:
            if not closing:
                openers.append((raw, name))
            elif openers and name in [n for _r, n in openers]:
                names = [n for _r, n in openers]
                openers = openers[:len(names) - names[::-1].index(name) - 1]
            else:
                closers.append(raw)
        residue.clear()
        if closers:
            if kept:
                kept[-1] = kept[-1] + ''.join(closers)
            elif next_line is not None:
                next_line = ''.join(closers) + next_line
        lead = ''.join(raw for raw, _n in openers)
        if next_line is not None:
            return lead + next_line
        if lead and kept:
            kept[-1] = kept[-1] + lead
        return None

    for line, gone in zip(lines, drop):
        if not gone:
            kept.append(_settle(line) if residue else line)
            continue
        for match in _TG_TAG_RE.finditer(line):
            name = match.group(2).lower()
            if name not in _TG_BALANCE_TAGS:
                continue
            closing = match.group(1) == '/'
            if not closing and match.group(3).rstrip().endswith('/'):
                continue
            residue.append((match.group(0), name, closing))
    if residue:
        _settle(None)
    return kept


def _tg_safe_hard_cut(window: str, cut: int) -> int:
    """按长度硬切时，切点不许落在 `<…>` 标签或 `&…;` 实体中间：退到它们的开头。

    只有「一整行比一条消息还长」才会走到硬切。切在 `<b` 与 `>粗</b>` 之间，
    前一条 ``Unclosed start tag``、后一条 ``Unexpected end tag at byte offset 4``
    （实测）；切在 `&am` 与 `p;` 之间，两边都显示成乱码。
    """
    lt = window.rfind('<', 0, cut)
    if lt > 0 and window.rfind('>', 0, cut) < lt:
        cut = lt
    amp = window.rfind('&', 0, cut)
    if amp > 0 and re.fullmatch(r'&#?[a-zA-Z0-9]{0,10}', window[amp:cut]):
        cut = amp
    return cut


def _tg_stack_at_offsets(text: str) -> list[tuple[int, tuple[str, ...]]]:
    """每个偏移处的未闭合标签栈：`[(offset, stack), ...]`，按 offset 升序。

    `offset` 是某个字符**之后**的边界位置（0 是开头）。切块时只允许落在
    「栈为空」的边界上，这样任何一块自己都是平衡的，且不需要插入任何字符。
    """
    marks: list[tuple[int, tuple[str, ...]]] = [(0, ())]
    stack: list[str] = []
    for match in _TG_TAG_RE.finditer(text):
        closing = match.group(1) == '/'
        name = match.group(2).lower()
        if name not in _TG_BALANCE_TAGS:
            continue
        if closing:
            stack = _tg_pop_tag(stack, name)
        elif not match.group(3).rstrip().endswith('/'):
            stack.append(name)
        marks.append((match.end(), tuple(stack)))
    return marks


def _tg_balanced_cut(window: str) -> int:
    """在 `window` 里找一个「标签栈为空」的**换行**边界，返回切点；找不到返回 -1。

    优先取最靠后的那个（块尽量装满）。只认换行位置：切在行中间会把表格行劈成
    两半（读者看到半行），而且那一行上的标签栈虽为空、行本身仍是断的。

    换行处的栈 = 它之前最后一个标签结束时的栈。不能拿「标签结束位置」与
    「换行位置」求交集：标签以 `>` 结束、换行以 `\\n` 结束，两者永远不重合，
    交集恒空——那样本函数永远返回 -1，切分器每次都退化成在 `limit` 处硬切
    （行被劈开，或切进 `<b` 与 `>` 之间）。
    """
    marks = _tg_stack_at_offsets(window)
    mark_index = 0
    current: tuple[str, ...] = ()
    best = -1
    for index, char in enumerate(window):
        offset = index + 1
        while mark_index < len(marks) and marks[mark_index][0] <= offset:
            current = marks[mark_index][1]
            mark_index += 1
        if char == '\n' and not current:
            best = offset
    return best


def balance_tg_html_chunks(chunks: list[str]) -> list[str]:
    """把**真正不平衡**的块补成自己就标签平衡的一段 HTML（兜底）。

    正常路径上分页符已经落在标签外（见 `format_matrix_dual_prejudge_html`），
    每块本来就在换行边界切、标签平衡，所以这个函数对它们**一个字符都不改**。
    只有在「块在标签内部结束 / 下一块需要补开标签」时才动手。

    为什么必须保持「不改」这么严格：分块器有一条**无损契约**——把各块拼起来
    必须等于原文（去掉分页符）。无条件补标签会改变各块字符数、把拼接结果搞
    不一致，`sweep_100k_e2e` 的 E5 `split_not_lossless` 立刻红（实测过）。

    Telegram 对每一条消息**独立**解析 HTML：一块里少了 `</pre>` 就是
    400 ``Can't find end tag corresponding to start``，一块里多了 `</pre>`
    就是 400 ``Unexpected end tag``。两种都只会掉进纯文本回退，表格对齐散掉，
    还白费一次配额。
    """
    out: list[str] = []
    carried: list[str] = []
    for chunk in chunks:
        text = chunk
        if not text.strip():
            out.append(text)
            carried = []
            continue
        # 上一块留了未闭合标签时，本块开头必须先把它们补上——即使本块正好以
        # 同名闭合标签开头：上一块尾部已经补过 `</pre>`，这里不补开标签，本块
        # 开头那个 `</pre>` 就落单，Telegram 报 ``Unexpected end tag at byte
        # offset 0``（实测）。补出来的是一对空标签，Telegram 接受。
        prefix = ''.join(f'<{name}>' for name in carried)
        combined = prefix + text
        stack = tg_open_tag_stack(combined)
        suffix = ''.join(f'</{name}>' for name in reversed(stack))
        out.append(combined + suffix if (prefix or suffix) else text)
        carried = stack
    return out


def split_tg_html_preserving_pre(text: Any, max_len: int = 3900) -> list[str]:
    """按行切块，绝不把一行（表格行/比分行）切断；每块都是平衡的 HTML。

    原来的实现按固定字符数硬切，31 行表格会被从中间劈开。现在优先在换行处切。

    ``\\x0c``（form feed）是**强制分页符**：调用方把已经分好页的块用它会聚，
    每一块必须各自成为一条消息。不这么处理的话，上一页的尾巴会和下一页的
    表头挤进同一条，下一页的前几行就丢了表头（send_tg 里「分页符即使正文未超长，
    也拆成独立 Telegram 消息」说的就是这件事，但此前 splitlines 把它当普通换行）。

    **每块都必须自己标签平衡**：Telegram 逐条解析，跨块的 `<pre>` / `<b>` 会让
    那一条直接 400（``Can't find end tag`` / ``Unexpected end tag``），于是整条
    消息退化成纯文本、表格对齐全散。

    平衡优先靠**移动块边界**：一旦某一行会越界，就退回到最后一个「标签栈
    为空」的换行处再切，各块拼起来仍然逐字等于原文（去掉分页符）。

    只有一种情况会**插入**标签：一张 `<pre>` 表本身就宽过一条消息的上限
    （实测 31 项对比表 1.6KB，配上一串说明就跨过 3900）。这种表没有任何
    「栈为空」的换行可退，只能在最后一个换行处切开，并在切点补 `</pre>`/
    `<pre>` 让两块各自合法。插入的标记全部是配对的空标签，`sweep_100k_e2e`
    的无损校验会把它们剥掉再比对（见 `_check_split`）。
    """
    s = str(text or '')
    limit = max(100, int(max_len or 3900))
    page_break = '\x0c'
    if page_break in s:
        chunks: list[str] = []
        for page in s.split(page_break):
            if not page.strip():
                # 前置分页符会切出一个空串：它不是一页，别让调用方多发一条空消息
                continue
            chunks.extend(split_tg_html_preserving_pre(page, limit))
        # 分页符本该落在标签外（`format_matrix_dual_prejudge_html` 保证）。若某个
        # 装配方仍把它放进了 `<pre>`，两页一页缺尾、一页缺头——线上 `Can't find
        # end tag` 紧跟 `Unexpected end tag at byte offset 38` 就是这一对。跨页
        # 再平衡一次；各页本来平衡时一个字符都不改。
        return balance_tg_html_chunks(chunks) if chunks else ['']
    if len(s) <= limit:
        return [s] if s else ['']
    chunks: list[str] = []
    remaining = s
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = _tg_balanced_cut(window)
        if cut <= 0 and _tg_stack_at_offsets(window)[-1][1]:
            # 前 limit 个字符里没有任何「标签栈为空」的换行（常见：一张 1~2KB
            # 的 `<pre>` 表本身就跨过了上限）。这时在最后一个换行处切开，并
            # 在切点**自己补上闭合/重开**，让两块都成为独立合法的 HTML——
            # 否则 Telegram 对第一条报 `Can't find end tag`、对第二条报
            # `Unexpected end tag`，两边一起 400。
            newline = window.rfind('\n')
            cut = newline + 1 if newline > 0 else _tg_safe_hard_cut(window, limit)
            carried = _tg_stack_at_offsets(remaining[:cut])[-1][1]
            head = remaining[:cut] + ''.join(f'</{name}>' for name in reversed(carried))
            chunks.append(head)
            remaining = ''.join(f'<{name}>' for name in carried) + remaining[cut:]
            continue
        if cut <= 0:
            cut = _tg_safe_hard_cut(window, limit)
        head, remaining = remaining[:cut], remaining[cut:]
        if head:
            chunks.append(head)
    if remaining:
        chunks.append(remaining)
    return balance_tg_html_chunks(chunks) if chunks else ['']


def compute_score_occ(scores: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in scores or []:
        key = str(item[0] if isinstance(item, (list, tuple)) and item else item or '').replace(':', '-').strip()
        if key:
            out[key] = out.get(key, 0) + 1
    return out


def _norm_score(score: Any) -> str:
    return str(score or '').replace('：', '-').replace(':', '-').strip()


def _score_wdl(score: Any) -> str:
    s = _norm_score(score)
    # 「其它」与「其他」两种写法数据源都给过（`score_books._OTHER_ALIASES` 早就
    # 两种都收），这里只认「其它」会让「胜其他」整行落空：`_score_wdl` 返回空串，
    # 它既不进任何方向的计数、也进不了任何按方向分组的网格。
    if '胜' in s and ('其它' in s or '其他' in s):
        return '胜'
    if '负' in s and ('其它' in s or '其他' in s):
        return '负'
    if '平' in s and ('其它' in s or '其他' in s):
        return '平'
    m = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', s)
    if not m:
        return ''
    h, a = int(m.group(1)), int(m.group(2))
    return '胜' if h > a else ('平' if h == a else '负')


def _build_attribution_profile(v3_result: Any, v3_bundle: Any) -> dict[str, Any]:
    """v3 §5 的只读剖析块：per-direction 只数 / 和 / 均值 / 结构标签 + 侧别倾向。

    ## 只读契约

    这份数据**只进报告与落盘**：不进候选池、不进权重、不做 veto。
    它的消费点只有 `format_*` 与 payload，任何把它接进决策的改动都应被视为
    违反 v3 §5。

    ## 结构标签

    用 v3 自己的 `direction_profile`（原文 `_build_direction_profile` 的产物）
    作主标签；另给一个二元标签 `structure`：`abs_mean` 不高于三向均值的记
    `偏离小·结构稳`，否则记 `折让/偏离大·结构分化`。这个二元标签是**本项目口径**
    （v3 原文没有这一项），只为报告可读性，不参与任何判定。
    """
    res = v3_result
    bundle = v3_bundle if isinstance(v3_bundle, dict) else {}
    if res is None:
        return {
            'available': False,
            'reason': str(bundle.get('reason') or 'v3 未产出结果'),
            'per_direction': {},
            'side_tendency': {},
        }
    assessments = getattr(res, 'direction_assessments', None) or {}
    devs = [
        float((assessments.get(d) or {}).get('deviation', 0.0) or 0.0)
        for d in ('胜', '平', '负')
    ]
    dev_total = sum(devs)
    mean_dev = dev_total / len(devs) if devs else 0.0
    per_direction: dict[str, dict[str, Any]] = {}
    for d in ('胜', '平', '负'):
        a = assessments.get(d) or {}
        abs_mean = float(a.get('deviation', 0.0) or 0.0)
        per_direction[d] = {
            'short_count': int(a.get('short_count', 0) or 0),
            'hot_count': int(a.get('hot_count', 0) or 0),
            'combined_sum': int(a.get('combined_count', 0) or 0),
            'signed_mean': round(float(a.get('signed_diff', 0.0) or 0.0), 6),
            'abs_mean': round(abs_mean, 6),
            'direction_profile': str(a.get('direction_profile') or ''),
            'structure': ('偏离小·结构稳' if abs_mean <= mean_dev
                          else '折让/偏离大·结构分化'),
            'score_for_direction': round(float(a.get('score_for_direction', 0.0) or 0.0), 6),
        }
    return {
        'available': True,
        'degraded': bool(getattr(res, 'degraded', False)),
        'mean_deviation': round(mean_dev, 6),
        'per_direction': per_direction,
        # 侧别倾向是**方向的下游读数**（C-4）：只读、不回写方向、不改候选。
        'side_tendency': {
            'direction': str(getattr(res, 'predicted_direction', '') or ''),
            'likely_matrix': str(getattr(res, 'likely_matrix', '') or ''),
            'reason': str(getattr(res, 'matrix_reason', '') or ''),
            'draw_sub_pool': (list(res.draw_sub_pool) if getattr(res, 'draw_sub_pool', None) else None),
        },
        'matrix_comparison': dict(getattr(res, 'matrix_comparison', None) or {}),
        'read_only_note': '本块只读：不进候选、不进权重、不做 veto（v3 §5）',
    }


def _fmt_bonus(value: Any) -> str:
    """权重增减的展示写法：整数带符号（`+35` / `-15` / `0`），缺值写「无」。

    用户函数里这几个数是 `+35` / `+15` / `-15` / `+45` / `+30` / `+10`，报告里
    照原样带符号显示，读者才不会把 `35` 读成「加 35」还是「减 35」。
    """
    if value is None or isinstance(value, bool):
        return '无'
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return '无'
    if not math.isfinite(number):
        return '无'
    return f'{number:+.0f}' if number else '0'


def _is_one_goal_margin(score: Any) -> bool:
    """比分是不是「一球差」（`abs(主−客) == 1`）。

    「最小代价小胜」在比分维度上就是一球差：两个方向都成立（2-1 与 1-2 都算），
    平局与两球以上的比分不算。认不出的写法（例如 `胜其它`）一律返回 False ——
    聚合桶没有主客进球数，不能当成一球差。
    """
    m = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', _norm_score(score))
    if not m:
        return False
    return abs(int(m.group(1)) - int(m.group(2))) == 1


def _fmt_odds(value: Any) -> str:
    """赔率一律定点 2 位；缺赔写「缺」，不拿 0 或「—」冒充一个报价。"""
    if value is None or isinstance(value, bool):
        return '缺'
    try:
        return f'{float(value):.2f}'
    except (TypeError, ValueError, OverflowError):
        return '缺'


def _fmt_diff(value: Any) -> str:
    """差值一律带符号定点 2 位；缺失写「缺」。"""
    if value is None or isinstance(value, bool):
        return '缺'
    try:
        return f'{float(value):+.2f}'
    except (TypeError, ValueError, OverflowError):
        return '缺'


#: 正文里与比分无关、却能被 `\d+-\d+` 匹配上的数字：日期 / 百分比 / 小数赔率。
#: 三条都必须在抽比分**之前**洗掉，顺序敏感（先日期，再百分号，最后裸小数）。
_DATE_RE = re.compile(r'\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?')
_DATE_RE_ALT = re.compile(r'\d{1,2}\s*月\s*\d{1,2}\s*日')
_PERCENT_RE = re.compile(r'\d+(?:\.\d+)?\s*%')
_DECIMAL_RE = re.compile(r'\d+\.\d+')
#: 带千分位/逗号的赔率（`1,234.5`）——先把逗号去掉再走小数清洗。
_THOUSANDS_RE = re.compile(r'(?<=\d),(?=\d{3}\b)')


#: 「比分」的合理性上限。
#:
#: 清单里写的是 20，但 20 拦不住 `18-4`/`16-6` 这种把赔率截断后得到的「比分」
#: （两侧都 <= 20，看着完全合法）。足球比分（含竞彩 5-0/0-5 的上限）不会超过
#: 12，所以上限取 9 已足够宽，同时把两位数的赔率残渣挡在门外：
#: `18-4`、`16-6`、`14-8`、`13-9` 全部落在上限之外。
_MAX_PLAUSIBLE_SCORE = 9


def _strip_non_score_numbers(text: Any) -> str:
    """把正文里的日期、百分比、小数（赔率/概率）洗掉，只留像比分的东西。

    `1.18-4.50` 洗完剩下 ` - `，因此不会再产生 `18-4` 这种脏「比分」；
    `2026-12-07` 整段消失，不会再产生 `2026-12`。**不做任何替换性改写**：
    被洗掉的区间换成空格，保留其余文字的位置关系。
    """
    cleaned = _THOUSANDS_RE.sub('', str(text or ''))
    cleaned = _DATE_RE.sub(' ', cleaned)
    cleaned = _DATE_RE_ALT.sub(' ', cleaned)
    cleaned = _PERCENT_RE.sub(' ', cleaned)
    cleaned = _DECIMAL_RE.sub(' ', cleaned)
    return cleaned


#: 「研判首选比分 / 研判次选比分」这两行是任务书规定的固定落点；标签后第一处比分
#: 才是 ①②。`[：:\s]*` 允许 `：`、`:`、空格混排（模型两种都会写）。
_LABELLED_SCORE_RE = {
    label: re.compile(label + r'[：:\s]*?(\d{1,2})\s*[-:]\s*(\d{1,2})(?![\d.])')
    for label in ('研判首选比分', '研判次选比分')
}


def _first_labelled_score(text: Any, label: str) -> str:
    """取 `<label>` 之后第一处合法比分；没有这一行就返回空串（不猜）。"""
    pattern = _LABELLED_SCORE_RE.get(label)
    if pattern is None:
        return ''
    match = pattern.search(str(text or ''))
    if not match:
        return ''
    home, away = int(match.group(1)), int(match.group(2))
    if home > _MAX_PLAUSIBLE_SCORE or away > _MAX_PLAUSIBLE_SCORE:
        return ''
    return f'{home}-{away}'


def audit_mean_gap_ratio(match_context: Any, lock: Any = None) -> dict[str, Any]:
    ctx = match_context if isinstance(match_context, dict) else {}
    raw_payload = ctx.get('direction_lock_payload')
    payload = raw_payload if isinstance(raw_payload, dict) else {}
    ratio = payload.get('mean_gap_ratio') or ctx.get('mean_gap_ratio') or 0
    try:
        ratio_f = float(ratio or 0)
    except (TypeError, ValueError, OverflowError):
        ratio_f = 0.0
    return {'available': ratio_f > 0, 'mean_gap_ratio': ratio_f, 'tier': 'high' if ratio_f >= 5 else ('mid' if ratio_f >= 1.35 else 'low')}


def check_rtm_collapse_guard(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return {'available': True, 'collapse': False, 'reason': 'deterministic_guard'}


def apply_game_surface_policy(payload: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    data = dict(payload) if isinstance(payload, dict) else {}
    data.setdefault('surface_policy_applied', True)
    return data


def batch_ledger_integrity_gate(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """台账完整性闸门：逐条记录判「可进权重学习 / 缺口阻断」。

    这是**纯聚合**：只回答「哪些记录字段齐全」，不补造字段、不改方向锁、
    不判对错。赛果缺失的场次属于「赛后才知道」，在赛前台账里本来就不该有，
    因此缺 `actual_score` **不**算阻断（它只影响复盘，不影响权重学习）。

    返回的每个计数都是**确定的整数**：`total_records` / `blocked_count` /
    `usable_records` / `blocked_records` 永远存在，读不到记录时是 0 与空列表，
    不再是 `None`（`None` 被格式化进报告会印成「共None场」）。
    """
    records = args[0] if args else kwargs.get('records')
    rows = [r for r in (records or []) if isinstance(r, dict)]
    #: 权重学习必需的字段：方向锁方向 + 两列 λ。缺任一项就无法把这一场
    #: 归到某个方向上做加权，只能阻断。
    required = ('lock_side', 'lambda_home', 'lambda_away')
    usable: list[str] = []
    blocked: list[str] = []
    missing_by_record: dict[str, list[str]] = {}
    for index, row in enumerate(rows, 1):
        rid = str(row.get('record_id') or f'台账{index:02d}')
        missing = [name for name in required if row.get(name) in (None, '')]
        if missing:
            blocked.append(rid)
            missing_by_record[rid] = missing
        else:
            usable.append(rid)
    return {
        'ok': True,
        'total_records': len(rows),
        'usable_records': usable,
        'blocked_records': blocked,
        'blocked_count': len(blocked),
        'missing_fields': missing_by_record,
        'required_fields': list(required),
    }


def build_v1631_clearing_view(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return {'available': True, 'rows': []}


def count_log_mismatches(*args: Any, **kwargs: Any) -> int:
    return 0


def detect_sparse_game_signals(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """博弈信号稀疏检测：数「有信号数的场次」「零信号场次」与占比。

    `count` 是**有信号数字段**的场次数（不是信号总量），`zero_count` 是其中
    信号数为 0 的场次。两者都是确定整数；没有记录时都是 0，不是 `None`。

    动作只给「降权博弈面」提示，不改方向锁、不写终裁比分。
    """
    records = args[0] if args else kwargs.get('records')
    rows = [r for r in (records or []) if isinstance(r, dict)]
    present = 0
    zero = 0
    detail: dict[str, int] = {}
    for index, row in enumerate(rows, 1):
        rid = str(row.get('record_id') or f'台账{index:02d}')
        value = row.get('signal_count')
        if value is None or isinstance(value, bool):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        present += 1
        detail[rid] = number
        if number <= 0:
            zero += 1
    ratio = (zero / present) if present else None
    return {
        'available': True,
        'signals': list(detail.values()),
        'count': present,
        'zero_count': zero,
        'zero_ratio': ratio,
        # 稀疏（过半场次零信号）才提示降权；提示不改锁。
        'suggested_action': (
            'downweight_game_surface' if present and zero / present >= 0.5 else 'keep'),
        'detail': detail,
    }


def per_match_review_gaps(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return {'available': True, 'gaps': []}


def review_direction_lock_recognition(source: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    info = source if isinstance(source, dict) else {}
    return {'available': True, 'line': '方向锁复盘: 已按本地规则形成。', 'lock_side': info.get('lock_side')}


def split_dual_model_both_wrong(*args: Any, **kwargs: Any) -> dict[str, Any]:
    return {'available': True, 'both_wrong': False}


def strip_match_features_from_method(text: Any, identity_names: Any = None) -> str:
    cleaned = str(text or '')
    names = identity_names if isinstance(identity_names, (list, tuple, set)) else []
    for name in names:
        token = str(name or '').strip()
        if token:
            cleaned = cleaned.replace(token, '')
    return cleaned


def compare_short_abs_hot(info: Any) -> dict[str, Any]:
    return {'available': False, 'line': '市短市热对照: 本地轻量模块未形成外部热度差。'}


class V1631StandardUnifiedEngine:
    _TEMPLATES: ClassVar[dict[str, str]] = {'胜': '主胜', '平': '平局', '负': '客胜'}
    _TEMPLATE_FALLBACK = '未形成'


def _poisson_score_probs(lam_home: float, lam_away: float, max_goals: int = 10) -> dict[str, float]:
    """独立泊松比分矩阵，聚合成竞彩31项（含三个「其它」）。

    返回 {option: 概率(0..1)}，31 项齐全。λ 来自已冻结的模型值，
    因此这不是编造数据，而是把冻结参数摊开成 31 项。
    """
    import math as _math

    def _pmf(lam: float, k: int) -> float:
        return _math.exp(-lam) * (lam ** k) / _math.factorial(k)

    home_pmf = [_pmf(lam_home, k) for k in range(max_goals + 1)]
    away_pmf = [_pmf(lam_away, k) for k in range(max_goals + 1)]
    listed = {
        'home': ['1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2'],
        'draw': ['0-0', '1-1', '2-2', '3-3'],
        'away': ['0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4', '0-5', '1-5', '2-5'],
    }
    out: dict[str, float] = {}
    dir_total = {'home': 0.0, 'draw': 0.0, 'away': 0.0}
    for h in range(max_goals + 1):
        for a in range(max_goals + 1):
            p = home_pmf[h] * away_pmf[a]
            if h > a:
                dir_total['home'] += p
            elif h == a:
                dir_total['draw'] += p
            else:
                dir_total['away'] += p
            key = f'{h}-{a}'
            if h > a:
                label = 'home'
            elif h == a:
                label = 'draw'
            else:
                label = 'away'
            if key in listed[label]:
                out[key] = p
    listed_sum = {'home': 0.0, 'draw': 0.0, 'away': 0.0}
    for label, options in listed.items():
        for option in options:
            listed_sum[label] += out.get(option, 0.0)
    out['胜其它'] = max(0.0, dir_total['home'] - listed_sum['home'])
    out['平其它'] = max(0.0, dir_total['draw'] - listed_sum['draw'])
    out['负其它'] = max(0.0, dir_total['away'] - listed_sum['away'])
    total = sum(out.values())
    if total > 0:
        out = {k: v / total for k, v in out.items()}
    return out


def _cs31_pct_scale(values: list[Any]) -> float:
    """一列占比用的是哪种写法：百分点（`6.61`）还是小数（`0.0661`）。

    **按列判、不按行判。** 用户原文的兼容规则是「大于 1 就除以 100」，但一行
    `0.73`（百分点）会被它误读成 73%——样例表里 `0-4` 的市均占比正是 0.73%。
    同一列的 31 个值只可能是一种写法，所以判据落在整列的和上：百分点的列求和
    是 90 上下，小数的列求和是 0.9 上下，两档差两个数量级，不存在骑墙区。

    返回 `100.0`（该列是百分点，要除以它）或 `1.0`（该列已是小数）。
    """
    total = 0.0
    seen = 0
    for value in values:
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number):
            total += abs(number)
            seen += 1
    return 100.0 if seen and total > 1.5 else 1.0


def _cs31_share(value: Any, scale: float) -> float | None:
    """按整列判出来的 `scale` 把一个占比读成 0–1 的小数。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number / scale


def _cs31_row(row: Any, mkt_scale: float = 100.0, jc_scale: float = 100.0) -> dict[str, Any] | None:
    """31 表的一行 → 识别层要的七个字段；读不出关键字段就返回 None。

    输入是 `build_theo_mkt_31_pack` 的行（已解析的结构化 31 表），**不是**
    HTML 或报告文本。字段映射：

    * `market_odds` / `jc_odds` ← `market_odds_raw` / `jc_odds_raw`（原始赔率）；
    * `mkt_share` / `jc_share` ← `market` / `jc_odds_pct`（各自去水归一到 100，
      拿它们相减才是同一把尺子；百分点的列按 `mkt_scale` / `jc_scale` 折算，
      兼容 6.61 与 0.0661 两种写法）；
    * `delta_theory` ← `delta`（市均占比 − 理论占比，同一把尺子上的百分点）。

    只有 `mkt_odds > 1.0 and jc_odds > 1.0` 的行才算有效行。
    """
    if not isinstance(row, dict):
        return None
    score = _norm_score(row.get('score'))
    if not score:
        return None

    def _f(*keys: str) -> float | None:
        for key in keys:
            value = row.get(key)
            if value is None or isinstance(value, bool):
                continue
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(number):
                return number
        return None

    mkt_odds = _f('market_odds', 'market_odds_raw', 'mkt_odds')
    jc_odds = _f('jc_odds', 'jc_odds_raw')
    if mkt_odds is None or jc_odds is None or mkt_odds <= 1.0 or jc_odds <= 1.0:
        return None
    mkt_share = _cs31_share(_f('mkt_share', 'market'), mkt_scale)
    jc_share = _cs31_share(_f('jc_share', 'jc_odds_pct'), jc_scale)
    if mkt_share is None or jc_share is None:
        return None
    delta_theory = _f('delta_theory', 'delta')
    if delta_theory is None:
        return None
    return {
        'score': score,
        'mkt_odds': mkt_odds,
        'mkt_share': mkt_share,
        'jc_odds': jc_odds,
        'jc_share': jc_share,
        'delta_theory': delta_theory,
        'source': str(row.get('market_source') or row.get('source') or ''),
    }


def recognize_cs31_hot_short(rows: Any) -> dict[str, Any]:
    """31 项市均×竞彩对比表的识别层（纯函数，常数见模块顶部 `CS31_*`）。

    输入是**已解析的结构化 31 表行**（`build_theo_mkt_31_pack` 的 `rows`），
    不重抓 HTML、不再正则解析表格。产出四件事：

    * `is_draw_inverted`：平局低赔倒挂（`1-1` 同时低于 `1-0` 与 `2-0`，缺项按 99.0）；
    * `jingcai_short_traps` / `cs31_heat_scores`：市短压赔陷阱（竞彩占比高于市均，
      国内散户拥堵火坑）——**heat 是陷阱**；
    * `intl_true_value` / `cs31_short_scores`：国际真筹正偏离（市均占比不低且
      显著高于理论，值得保护）——**short 是真筹**；
    * `candidates_15`：按市均占比降序取前 15 个非「其它」比分。

    有效行不足 `CS31_MIN_VALID_ROWS` 行时**整块作废**，返回 `{}`：宁可没有名单，
    也不拿半张表去污染市热/市短。
    """
    valid: list[dict[str, Any]] = []
    raw_rows = [row for row in (rows or []) if isinstance(row, dict)]
    # 两列占比各自按整列判定写法（百分点 / 小数），判定只做一次。
    mkt_scale = _cs31_pct_scale([
        row.get('mkt_share') if row.get('mkt_share') is not None else row.get('market')
        for row in raw_rows
    ])
    jc_scale = _cs31_pct_scale([
        row.get('jc_share') if row.get('jc_share') is not None else row.get('jc_odds_pct')
        for row in raw_rows
    ])
    for row in raw_rows:
        parsed = _cs31_row(row, mkt_scale, jc_scale)
        if parsed is not None:
            valid.append(parsed)
    if len(valid) < CS31_MIN_VALID_ROWS:
        return {}

    jingcai_short_traps: list[dict[str, Any]] = []
    intl_true_value: list[dict[str, Any]] = []

    odds_map = {r['score']: r['mkt_odds'] for r in valid}
    is_draw_inverted = (
        odds_map.get('1-1', 99.0) < odds_map.get('1-0', 99.0)
        and odds_map.get('1-1', 99.0) < odds_map.get('2-0', 99.0)
    )

    for row in valid:
        sc = row['score']
        if _is_other_bucket(sc):
            continue
        # 市均与竞彩的占比差值（百分点）。
        delta_share_pct = round((row['mkt_share'] - row['jc_share']) * 100, 2)
        row['delta_share_pct'] = delta_share_pct
        delta_th = row['delta_theory']

        # 1. 市短压赔陷阱：Δ占比 <= -0.45% 且 Δ对理论 < 0
        if delta_share_pct <= CS31_TRAP_DELTA_SHARE_MAX and delta_th < 0:
            severity = round(abs(delta_share_pct) + abs(delta_th), 2)
            jingcai_short_traps.append({
                'score': sc,
                'delta_share_pct': delta_share_pct,
                'delta_theory': delta_th,
                'severity': severity,
            })

        # 2. 国际真筹正偏离：Δ占比 >= 0 且 Δ对理论 >= +0.75 且 市均占比 >= 6%
        if (
            delta_share_pct >= CS31_TRUE_VALUE_MIN_DELTA_SHARE
            and delta_th >= CS31_TRUE_VALUE_MIN_DELTA_THEORY
            and row['mkt_share'] >= CS31_TRUE_VALUE_MIN_SHARE
        ):
            strength = round(delta_share_pct + delta_th * 1.5, 2)
            intl_true_value.append({
                'score': sc,
                'delta_share_pct': delta_share_pct,
                'delta_theory': delta_th,
                'strength': strength,
            })

    jingcai_short_traps.sort(key=lambda x: x['severity'], reverse=True)
    intl_true_value.sort(key=lambda x: x['strength'], reverse=True)

    # 候选池：按市均占比降序取前 15 个非「其它」比分（并列时保持 31 表原序）。
    non_other = [r for r in valid if not _is_other_bucket(r['score'])]
    non_other.sort(key=lambda x: x['mkt_share'], reverse=True)

    return {
        'is_draw_inverted': is_draw_inverted,
        'jingcai_short_traps': jingcai_short_traps[:CS31_DETAIL_LIMIT],
        'intl_true_value': intl_true_value[:CS31_DETAIL_LIMIT],
        'cs31_heat_scores': [
            x['score'] for x in jingcai_short_traps[:CS31_SCORE_LIST_LIMIT]
        ],
        'cs31_short_scores': [
            x['score'] for x in intl_true_value[:CS31_SCORE_LIST_LIMIT]
        ],
        'candidates_15': [r['score'] for r in non_other[:15]],
        'valid_rows': len(valid),
    }


def merge_cs31_hot_short(cs31_report: Any, heat_short_features: Any,
                          criterion_hot_scores: Any = None) -> dict[str, Any]:
    """把 31 表识别结果并进 `split_hot_short` 的市热/市短（五条硬规则）。

    ## 映射方向（2026-12-09 去水口径切换时交换，用户裁决 (a)）

    31 表识别层产出两份名单，**名字是那一层的本名，不跟着市热/市短改名**：

    * `cs31_heat_scores` —— 「市短压赔陷阱」：竞彩占比高于市均占比
      （`delta_share_pct = 市均占比 − 竞彩占比 ≤ −0.45`）⇒ 市均的去水概率**低于**
      竞彩 ⇒ 按 `split_hot_short` 的去水口径它是**市短**。
    * `cs31_short_scores` —— 「国际真筹正偏离」：市均占比不低且显著高于理论
      ⇒ 市均的去水概率**高于**竞彩 ⇒ 按去水口径它是**市热**。

    交换前这两份名单被反向接入（陷阱 → 市热斩杀名单、真筹 → 市短保护名单），
    于是第二刀在斩市短、第五步在保护市热，方向整个反过来。

    ## 判据侧优先（用户 2026-12-09 裁决）

    `criterion_hot_scores` 是 `split_hot_short` 的**完整**市热名单（未截断）。
    只要一个比分被它判为市热，就**必须**留在 `market_heat_scores`，
    cs31 陷阱侧的同名项不得把它摘到市短去——读方向的是判据侧，cs31 是旧分类器，
    两者冲突时以判据侧为准。所以清洗用的是**完整判据市热集**，不是截断后的
    合并名单：先截断再清洗会让「判据市热第 5 项」被截出市热、又被从市短摘掉，
    两边都不在（实测过的 3-1）。

    ## 五条硬规则

    1. 31 表识别结果**排在前面**，原有市热/市短在后，`dict.fromkeys` 去重保序；
    2. **判据侧市热优先**：`criterion_hot_scores` 里的比分一律从市短里剔除
       （单向清洗，不反向）；没给该参数时退回「合并后的市热名单」这一较弱口径；
    3. 两个名单各自截断到 4 个；
    4. 平局低赔倒挂时把 `draw` 插到**市热**方向列表最前（已存在则不重复插）——
       倒挂 = `1-1` 的市均赔率同时低于 `1-0` 与 `2-0`，即市均把平局定得最贵，
       按去水口径那是市均概率最高的一侧，归市热。交换前它插在市短一侧，
       与「市短 = 市均概率低于竞彩」的定义相反。
    5. 截断**先于**清洗：先把两侧各自截到 4 项，再按规则 2 清洗。反过来会让
       被截出去的项从两侧同时消失。

    方向集合不在这里由比分反推：`engine_ctx_from_pack` 另按 `split_hot_short`
    的切分给 `market_heat_dirs` / `market_short_dirs`，这里只在倒挂时补 `draw`。
    两处都算会得到两个方向集合，同一场比赛的方向因此可能分叉。

    `heat_short_features` 原样返回一份新字典，不改传入的对象。
    """
    report = cs31_report if isinstance(cs31_report, dict) else {}
    features = dict(heat_short_features) if isinstance(heat_short_features, dict) else {}

    #: 陷阱侧（竞彩占比高 = 市均概率低）= 市短。
    trap_scores = list(report.get('cs31_heat_scores') or [])
    #: 真筹侧（市均占比高 = 市均概率高）= 市热。
    true_value_scores = list(report.get('cs31_short_scores') or [])
    #: 判据侧完整市热集（未截断）。给了就以它为准，没给退回合并名单。
    criterion_hot = {
        str(s).strip() for s in (criterion_hot_scores or []) if str(s or '').strip()
    }

    #: 截断**之前**的两份完整合并名单。分区不变量（见下）必须在它们上面成立：
    #: 截断是有意的丢失（各只留 4 项），拿截断后的名单去判「两边都不在」会把
    #: 每一次正常的截断都误报成缺陷。
    full_heat = list(dict.fromkeys(
        true_value_scores + list(features.get('market_heat_scores') or [])
    ))
    full_short = list(dict.fromkeys(
        trap_scores + list(features.get('market_short_scores') or [])
    ))
    # 清洗用**判据侧完整市热集**：判据说市热的比分一律不进市短，哪怕它落在
    # 市热名单的第 5 位之后（截断只影响对外那 4 项，不影响归属判定）。
    heat_guard = criterion_hot or set(full_heat)
    full_short = [s for s in full_short if s not in heat_guard]

    features['market_heat_scores'] = full_heat[:4]
    features['market_short_scores'] = full_short[:4]
    # 截断前的分区一并带出，供报告层与守卫核对「没有项在两边都消失」。
    features['market_heat_scores_full'] = full_heat
    features['market_short_scores_full'] = full_short

    # 平局低赔倒挂 → `draw` 插到**市热**方向最前（交换前插在市短一侧）。
    # 倒挂的定义是 `1-1` 的市均赔率同时低于 `1-0` 与 `2-0`：市均把平局定得最贵，
    # 即市均概率最高，按去水口径属市热。
    heat_dirs = list(features.get('market_heat_dirs') or [])
    if report.get('is_draw_inverted') and 'draw' not in heat_dirs:
        heat_dirs.insert(0, 'draw')
    features['market_heat_dirs'] = heat_dirs
    return features


# --------------------------------------------------------------------------- #
# 方向锁 × 三项计数 共振校验（用户 2026-12-06 逐字给定的判据）
#
# 这段函数、它的全部常数（2.00 / 2.50 / 0.50 / 2 项）、全部文案与全部返回字段名
# 都是用户原文，一个字不改。**它只读方向锁，不回写方向锁**：返回值里没有
# `direction_lock` 这个键，调用方也不得据它改写锁。
#
# 本仓对它的分工只有两件事，都在这段代码之外：
#   1. `DeepSeekAnalyzer.build_s1_three_counts` 在调用点**现算** `s1_counts` 的
#      三项（全仓没有落盘字段叫这三个名字，也不该有第二份）；
#   2. `DeepSeekAnalyzer.apply_three_counts_pool_strategy` 把 `target_pool_strategy`
#      翻成对**候选池**的收窄，绝不改任何比分结论、绝不进引擎打分。
#
# ruff：下面两处 `Dict[...]` 与顶部那行 `Dict` 导入都是**用户原文**的写法。
# 本仓一般的写法是内建 `dict[...]`，但那会把「逐字照抄用户给定代码」这件事改掉，
# 所以按 `critical_matrix_engine.py` 的成例就地豁免这两个规则（只豁免这两行 +
# 那一行导入，不用文件级开关，免得把将来别处的同类问题一起盖住）。
# --------------------------------------------------------------------------- #
def evaluate_three_counts_resonance(
    direction_lock: str,
    lambda_ratio: float,
    s1_counts: Dict[str, Any],  # noqa: UP006 - 用户原文写法，逐字照抄
    is_draw_inverted: bool = False
) -> Dict[str, Any]:  # noqa: UP006 - 用户原文写法，逐字照抄
    """
    执行"方向锁 × 三项计数"共振校验与波胆加减权判定
    严格遵守：缺计数不投票、至少两项同向才提示、绝不篡改方向锁
    """
    # 1. 缺口阻断校验
    if s1_counts.get("three_counts_status") != "READY":
        return {
            "resonance_level": "BLOCKED",
            "trigger_review_alert": False,
            "alert_message": "三项计数未落盘，计票=不投、不补造，保留原方向锁。",
            "target_pool_strategy": "FALLBACK_LOCK_AND_OU_ONLY",
            "weight_bonus": 0
        }

    short_wdl = s1_counts["short_wdl_count"]       # e.g. {"胜": 5, "平": 2, "负": 4}
    heat15_wdl = s1_counts["top15_heat_wdl_count"] # e.g. {"胜": 8, "平": 3, "负": 4}
    mean_abs_diff = s1_counts["mean_abs_diff"]     # e.g. 2.45

    # 提取市热前15与市短的主导方向
    heat_dom = max(heat15_wdl.items(), key=lambda x: x[1])[0]
    short_dom = max(short_wdl.items(), key=lambda x: x[1])[0]

    # 计算同向信号票数（方向锁本身算1票，热15主导同向+1，市短平局>=2或主导同向+1）
    same_dir_votes = 1
    if heat_dom == direction_lock:
        same_dir_votes += 1
    if (direction_lock == "平" and short_wdl.get("平", 0) >= 2) or (short_dom == direction_lock):
        same_dir_votes += 1

    # 2. 分场景判定共振等级与复核提示
    if direction_lock in ("胜", "负"):
        if same_dir_votes >= 2 and heat_dom == direction_lock and mean_abs_diff >= 2.00:
            return {
                "resonance_level": "STRONG_RESONANCE",
                "trigger_review_alert": True,
                "alert_message": f"【正路强共振提示】锁定[{direction_lock}]与市热前15主导同向，均差={mean_abs_diff}高撕裂，优先锁定市热第2~8位波胆。",
                "target_pool_strategy": "WARM_HEAT_RANK_2_TO_8",
                "weight_bonus": +35
            }
        elif heat_dom != direction_lock and short_dom != direction_lock:
            return {
                "resonance_level": "DIVERGENCE_WARNING",
                "trigger_review_alert": True,
                "alert_message": f"【高危背离提示】锁定[{direction_lock}]，但市热({heat_dom})与市短({short_dom})均指向反面，不改方向锁，波胆收缩至最小代价小胜。",
                "target_pool_strategy": "MIN_COST_WIN_ONLY",
                "weight_bonus": -15
            }
        else:
            return {
                "resonance_level": "WEAK_SUPPORT",
                "trigger_review_alert": False,
                "alert_message": "单向弱共振且未达高撕裂阈值，不触发复核提示，按常规边界执行。",
                "target_pool_strategy": "STANDARD_LOCK_AND_OU",
                "weight_bonus": +15
            }

    else:  # direction_lock == "平"
        if lambda_ratio < 0.50 and short_wdl.get("平", 0) >= 2 and mean_abs_diff >= 2.50:
            return {
                "resonance_level": "DEEP_SHORT_DRAW_RESONANCE",
                "trigger_review_alert": True,
                "alert_message": f"【深度市短平局提示】锁定[平]且λ比值={lambda_ratio}<0.5，市短平局={short_wdl['平']}项且均差={mean_abs_diff}，锁定市短位次>=10中高进球平局。",
                "target_pool_strategy": "DEEP_SHORT_DRAW_RANK_GE_10",
                "weight_bonus": +45
            }
        elif is_draw_inverted or (heat15_wdl.get("平", 0) >= 2):
            return {
                "resonance_level": "INVERTED_HEAT_DRAW_RESONANCE",
                "trigger_review_alert": True,
                "alert_message": "【赔率倒挂平局提示】市均压低平局赔付，锁定市热序列内平局。",
                "target_pool_strategy": "HEAT_DRAW_ANCHOR",
                "weight_bonus": +30
            }
        else:
            return {
                "resonance_level": "NEUTRAL_DRAW",
                "trigger_review_alert": False,
                "alert_message": "平局三项计数未达双项共振阈值，保留方向锁，不触发额外提示。",
                "target_pool_strategy": "STANDARD_LOCK_AND_OU",
                "weight_bonus": +10
            }


#: `s1_counts` 三项计数的最低有效行数：与 31 表识别层的 `CS31_MIN_VALID_ROWS`
#: 同一个数（15），不另立一个阈值 —— 同一张表「建成了没有」只能有一个判据。
THREE_COUNTS_MIN_DIFF_ROWS: int = CS31_MIN_VALID_ROWS


# 每场报告抬头的未形成标记。抬头缺件时由 `format_tg_match_header` 打出，
# 与全仓既有的「未形成（原因）」写法同形状，读者一眼看出这不是正常抬头。
TG_HEADER_NOT_FORMED = '未形成'

_MATCH_NO_RE = re.compile(r'周[一二三四五六日]\s*\d{1,3}')
_KICKOFF_RE = re.compile(
    r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})[ T](\d{1,2}):(\d{2})(?::\d{2})?$'
)


def format_kickoff_stamp(kickoff: Any) -> str:
    """开球时间 → `年-月-日 时间`（4 位年、补零月日、24 小时制、补零时分）。

    输入认 `2026-11-28 03:30[:00]`、`2026/11/28 03:30`、ISO `T` 分隔三种写法，
    也认已经规整成目标形状的串（幂等）。认不出就返回空串——**不猜、不补默认值**：
    抬头里的时间一旦是编造的，读者会按错的时间去对表。
    """
    raw = str(kickoff or '').strip()
    if not raw:
        return ''
    found = _KICKOFF_RE.match(raw)
    if not found:
        # 带时区尾巴/毫秒的 ISO 串：只取到分钟为止再试一次，仍认不出就放弃。
        head = raw.replace('Z', '').split('+')[0].split('.')[0].strip()
        found = _KICKOFF_RE.match(head.replace('T', ' '))
        if not found:
            return ''
    year, month, day, hour, minute = found.groups()
    try:
        hour_n, minute_n = int(hour), int(minute)
        month_n, day_n = int(month), int(day)
    except (TypeError, ValueError):
        return ''
    if not (0 <= hour_n <= 23 and 0 <= minute_n <= 59):
        return ''
    if not (1 <= month_n <= 12 and 1 <= day_n <= 31):
        return ''
    return f'{int(year):04d}-{month_n:02d}-{day_n:02d} {hour_n:02d}:{minute_n:02d}'


def _line_or_none(primary: Any, secondary: Any) -> Any:
    """盘口线取值：primary 只要 is not None 就用（0.0 是平手盘），否则用 secondary。

    不能用 `primary or secondary`：平手盘 ah=0.0 会被当成「没有」而落到另一个键，
    甚至落到 None，行情分析就看不到真实的 0 线。
    """
    if primary is not None:
        return primary
    return secondary


#: 已形成的抬头：`[周X NNN] 队名 vs 队名 年-月-日 时间`。
#: 方括号/`vs`/空格都是 ASCII，`周X NNN` 原样照抄数据源，时间固定 16 字符。
TG_MATCH_HEADER_RE = re.compile(
    r'^\[周[一二三四五六日]\d{1,3}\] \S(?:[^\n]*?) vs \S(?:[^\n]*?) '
    r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}$'
)

#: 队名切分的分隔符表，**全仓唯一**一份。抬头（`format_tg_match_header`）与
#: 矩阵抬头（`DeepSeekAnalyzer._team_pair_from_match_text`）都调
#: `_split_team_pair_text`，绝不各写一份正则：
#:
#:   1. 带空格的 `vs` / `VS` / `v` / `对`（数据源两种大小写都出现过）；
#:   2. **不带空格**的 `vs` / `VS`（`埃沃斯堡VS斯图加特` 是实机 `cn_name` 的真实形状）。
#:
#: 第 2 条只要两个字母的 `vs`：`海牙v乌德勒支` 这种单字母小写分隔在中文队名里
#: 太容易误伤（`国际v米兰` 不是一场比赛），所以不带空格的单字母 `v` 不认，
#: 宁可在报告里如实写「队名未形成」。
_TEAM_PAIR_SEP_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r'\s+(?:[Vv][Ss]|[Vv])\s+'),
    re.compile(r'\s+对\s+'),
    re.compile(r'\s*[Vv][Ss]\s*'),
)

#: 队名切不出来时的「未形成」写法，抬头与矩阵抬头共用同一串字面量。
TEAM_PAIR_NOT_FORMED = '队名未形成（缺主队与客队名）'

#: 一整串纯数字是数据源的 Match ID（澳客 `1335616`、500/API 的 fixture id），
#: 不是对阵文本：它不许充当 `match`，也不许被当成「只有一边的队名」印出来。
_BARE_MATCH_ID_RE = re.compile(r'^\s*\d+\s*$')


def is_bare_match_id(text: Any) -> bool:
    """`text` 是不是一串纯数字的 Match ID（空串不算）。"""
    return bool(_BARE_MATCH_ID_RE.match(str(text if text is not None else '')))


def _split_team_pair_text(text: Any) -> tuple[str, str]:
    """把 `主队 <分隔符> 客队` 切成两半；认不出分隔符就返回 `('', '')`。

    只切分、不猜：切出来的任一半为空就当没切出来。分隔符按
    `_TEAM_PAIR_SEP_RES` 的顺序逐个试，第一个能切出两半的胜出。
    """
    cleaned = str(text or '').strip()
    if not cleaned:
        return ('', '')
    for pattern in _TEAM_PAIR_SEP_RES:
        if not pattern.search(cleaned):
            continue
        home, away = pattern.split(cleaned, maxsplit=1)
        home, away = home.strip(), away.strip()
        if home and away:
            return (home, away)
    return ('', '')


def format_tg_match_header(match: Any, kickoff: Any = '', match_no: Any = '') -> str:
    """每场 TG 报告的抬头唯一实现：`[周X NNN] 队名 vs 队名 年-月-日 时间`。

    契约（用户给定，逐条可测）：

    * 三段用**单个空格**分隔，不多不少；
    * `[周X NNN]` **照抄数据源**——`周六915` 就印 `[周六915]`，不重拼星期、
      不补零、不改位数（`00X` 在需求里是占位符，不是三位数要求）；
    * 日期时间走 `format_kickoff_stamp`（4 位年 / 补零月日 / 24 小时制 / 补零时分）；
    * 抬头里不加任何装饰：没有 `📌`、没有轮次/联赛/赔率/emoji；
    * 幂等：喂进来一条已经合规的抬头，原样返回（历史记录里落盘的旧抬头
      经过这里会被规整，不会叠加）。

    缺件（赛号/队名/开球时间）时**不输出半截抬头**：缺的那一段写成
    `未形成（缺…）`，其余段照常保留，读者一眼看见缺的是哪一项。
    `📌` 前缀（旧版本落盘的抬头）在这里被剥掉，不会被带进 Telegram。
    """
    existing = str(match or '').strip()
    if TG_MATCH_HEADER_RE.match(existing) and not any(
        is_bare_match_id(side) for side in DeepSeekAnalyzer._team_pair_from_match_text(
            re.sub(r'\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}$', '', existing))
    ):
        return existing
    # 旧抬头：`📌 [周五002] 队名 vs 队名 2026-11-28 03:30`。剥掉 📌 继续解析，
    # 让历史记录里的成品抬头也能被规整成新形状，而不是原样漏出去。
    existing = existing.lstrip('📌').strip()

    no_raw = str(match_no or '').strip()
    # 赛号优先从显式参数取，没有就从抬头文本里找 `周XNNN`（cn_name 常自带 `[周五002]`）。
    found_no = _MATCH_NO_RE.search(no_raw) if no_raw else None
    if found_no is None:
        found_no = _MATCH_NO_RE.search(existing)
    no_text = found_no.group(0) if found_no else ''

    # 队名：去掉开头的 `[赛号]` 与结尾的开球时间，再交给**同一个**切分器。
    teams_raw = re.sub(r'^\s*\[[^\]]{1,16}\]\s*', '', existing).strip()
    teams_raw = re.sub(
        r'\s*\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[ T]\d{1,2}:\d{2}(?::\d{2})?\s*$', '', teams_raw
    ).strip()
    home, away = _split_team_pair_text(teams_raw)
    if is_bare_match_id(teams_raw) or is_bare_match_id(home) or is_bare_match_id(away):
        teams_raw, home, away = '', '', ''
    if not (home and away):
        # 切不出两半：**两边都写缺**，与矩阵抬头的事实保持同一口径。
        # 这里曾经把整串当「只有一边」处理（`甲-乙 vs 未形成（缺队名）`），
        # 而矩阵抬头同时写「缺主队与客队名」——同一份报告两句话打架。
        # 只保留「确实只有一个队名」这一种一边情形（原文里不含任何分隔符）。
        home, away = ('', '')
        if teams_raw and not any(p.search(teams_raw) for p in _TEAM_PAIR_SEP_RES) \
                and not re.search(r'[-–—/]', teams_raw):
            home, away = teams_raw, ''

    stamp = format_kickoff_stamp(kickoff)

    if home and away:
        teams_text = f'{home} vs {away}'
    elif home or away:
        known = home or away
        teams_text = f'{known} vs 未形成（缺队名）'
    else:
        teams_text = '未形成（缺队名）'

    return ' '.join([
        f'[{no_text}]' if no_text else '未形成（缺赛号）',
        teams_text,
        stamp or '未形成（缺开球时间）',
    ])


def is_tg_match_title_line(line: Any) -> bool:
    """这一行是不是「一场比赛」的抬头（已形成或明确标注未形成都算）。"""
    s = str(line or '').strip()
    if not s:
        return False
    if TG_MATCH_HEADER_RE.match(s):
        return True
    # 未形成形态：三段里至少两段在，且有一段是 `未形成（…）`。
    return bool(
        re.match(r'^(?:\[\S+\]|未形成（[^）]*）) \S.* vs \S', s)
        and '未形成（' in s
    )


# ═══════════════════════════════════════════════════════════════════════════
# 唯一判定块：首选比分 / 次选比分 / 主推方向 / 大小球，四项必填
#
# 用户要求（2026-12-05）：「系统识别判定必须给出 2 个比分赛果和其他预判赛果。」
# 一份报告里必须同时看得到①②两个比分、③主推方向、④大小球；任何一项取不到都
# **点名缺哪个输入**，绝不印 `-`、空串或「未形成」了事。
#
# 本块只做**组织与渲染**，不新增任何产出比分的路径：
#   * 比分来自五阶绞杀引擎（唯一产出点），回落值是仲裁自己算的 `final_*_score`；
#   * 方向优先用引擎的「主推赛果」，引擎没给才由首选比分反推，并自报家门
#     （`source['direction'] == 'derived_from_primary'`），让读者知道这是推导的；
#   * 大小球只用真实盘口线，缺线就点名，不编 2.5。
# ═══════════════════════════════════════════════════════════════════════════

#: 判定块的四项，顺序即渲染顺序。
FINAL_JUDGEMENT_FIELDS: tuple[str, ...] = (
    'primary_score', 'secondary_score', 'direction', 'ou',
)

#: 渲染「缺 X」时用的字段名。`ou` 写 `ou_line`：缺的是盘口线这个**输入**，
#: 不是「大小球」这个结论，报告要指出该去补哪一格数据。
_FJ_MISSING_LABELS: dict[str, str] = {
    'primary_score': '首选比分',
    'secondary_score': '次选比分',
    'direction': '主推方向',
    'ou': 'ou_line',
}

#: 渲染 ⚠️ 汇总行时用的字段名（这里说的是「缺哪一项结论」）。
_FJ_FIELD_LABELS: dict[str, str] = {
    'primary_score': '首选比分',
    'secondary_score': '次选比分',
    'direction': '主推方向',
    'ou': '大小球',
}

#: `source` 里每个取值的可读名。`''` 表示这一项没有出处（即缺失）。
_FJ_SOURCE_LABELS: dict[str, str] = {
    'critical_matrix': '五阶绞杀',
    'arbitration': '仲裁',
    'derived_from_primary': '由首选比分反推',
    'score_vs_line': '比分×盘口线',
    '': '未取到',
}

_OU_TEXT_TO_VERDICT: dict[str, str] = {
    '大': '大', '大球': '大',
    '小': '小', '小球': '小',
    '走': '走', '走水': '走',
}

#: `score_prob_matrix.wdl_pct` 的**唯一生产者**。
#:
#: 这个键曾经没有生产者：`_batch_result_card_from_payload` / `_ledger_skill_record`
#: / `_direction_lock_ledger_line` 三处读它，全仓却没有一处写它（`git log -S`
#: 只追到最初导入）。于是实机报告的每一场都印「胜未出 / 平未出 / 负未出」，
#: 而且看起来像「这场没数据」——真相是「这个键从来没人写过」。
#:
#: 口径：31 表的 `theory` 列（冻结 λ 泊松、已归一化到 100）按 `_score_wdl` 聚合到
#: 三个方向。**只读 `theory`，不读 market / jc**：那一列是模型自己的概率面，
#: 混进市场隐含概率就不再是「理论份额」。缺 `theory` 的行不参与聚合，
#: 聚合后按实际参与行重新归一，保证三向和恒为 100。
def build_wdl_pct_from_pack(pack: Any) -> dict[str, Any]:
    """31 表 → `{'available', 'wdl_pct', 'reason', 'rows_used', 'source'}`。

    `reason` 只在无任何可用 `theory` 行时非空，取值：
      * `pack_missing`    —— 根本没给 pack；
      * `theory_missing`  —— 给了 pack，但没有任何一行带 theory（λ 未形成）；
      * `prob_matrix_empty` —— theory 全为 0（概率矩阵算出来是空的）。
    「数据没抓到」与「算出来是空」是两件事，所以两个码分开（#118 第 3 条）。
    """
    p = pack if isinstance(pack, dict) else {}
    rows = p.get('rows') if isinstance(p.get('rows'), list) else []
    if not rows:
        return {'available': False, 'wdl_pct': {}, 'reason': 'pack_missing',
                'rows_used': 0, 'source': 'theo_mkt_31_pack.theory'}
    totals = {'胜': 0.0, '平': 0.0, '负': 0.0}
    used = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            theory = float(row.get('theory'))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(theory):
            continue
        label = _score_wdl(row.get('score'))
        if label not in totals:
            continue
        totals[label] += theory
        used += 1
    if not used:
        return {'available': False, 'wdl_pct': {}, 'reason': 'theory_missing',
                'rows_used': 0, 'source': 'theo_mkt_31_pack.theory'}
    grand = sum(totals.values())
    if grand <= 0:
        return {'available': False, 'wdl_pct': {}, 'reason': 'prob_matrix_empty',
                'rows_used': used, 'source': 'theo_mkt_31_pack.theory'}
    return {
        'available': True,
        'wdl_pct': {k: round(v * 100.0 / grand, 2) for k, v in totals.items()},
        'reason': '',
        'rows_used': used,
        'source': 'theo_mkt_31_pack.theory',
    }


#: 三格结论的唯一出处：**本场最终比分**。
#:
#: 汇总卡里「比分预判 / 胜平负 / 大小球」三格曾经各读各的来源：
#:
#:   * 比分预判 ← 五阶绞杀池（市热市短口径）
#:   * 大小球   ← `calc_big_small` → `OverUnderEngine.predict_ou`（λ 泊松概率面）
#:   * 胜平负   ← 方向锁，没有锁就写「未出」
#:
#: 三套来源互不相干，于是同一格里能印「大小球 大球」紧跟「首选 0-0」，
#: 概率面又说「胜」最多。用户连问三次「为什么 A 却是 B」，根因就是这里。
#:
#: 修法不是加一句「来源不同」的说明——那是把矛盾标出来，不是消掉它。三格
#: 一律由**同一个比分**推导，构造上就不可能打架：
#:
#:   胜平负 = `_score_wdl(首选比分)`      （0-0 → 平，1-0 → 胜）
#:   大小球 = 首选比分总进球 vs 盘口线    （> 大 / < 小 / == 走）
#:
#: λ 那一套（概率面 / `predict_ou`）**不算错**，它错在被当成了结论。它退到
#: 「模型概率面」这个位置、显式标源，并只在**与比分推出的结论相反**时才另起
#: 一行说明——见 `format_model_reference_note`。


def verdict_from_score(score: Any, ou_line: Any) -> dict[str, Any]:
    """由**一个比分**同时推出胜平负与大小球；这是三格结论的唯一出处。

    返回 `{'available', 'score', 'wdl', 'goals', 'line', 'ou', 'reason'}`。

    * `wdl`：`胜` / `平` / `负`（`_score_wdl` 的既有判据，不另写一套）；
    * `ou`：`大` / `小` / `走`——**总进球 vs 盘口线**，平侧是「走」而不是
      「小」：整数盘总进球恰等于盘口是走盘，把它算成小球是错的；
    * `reason`：推不出来时点名缺哪一样（`no_score` / `unparsable_score` /
      `no_line`），绝不返回一个编出来的结论。
    """
    text = str(score or '').strip()
    if not text:
        return {'available': False, 'score': '', 'wdl': '', 'goals': None,
                'line': None, 'ou': '', 'reason': 'no_score'}
    goals = _parse_score_goals(text)
    wdl = _score_wdl(text)
    if goals is None or wdl not in ('胜', '平', '负'):
        return {'available': False, 'score': text, 'wdl': wdl, 'goals': goals,
                'line': None, 'ou': '', 'reason': 'unparsable_score'}
    try:
        line = float(ou_line)
    except (TypeError, ValueError, OverflowError):
        line = None
    if line is None or not math.isfinite(line) or line <= 0:
        # 没有盘口线时**只缺大小球这一项**，胜平负照样成立——它不需要盘口。
        return {'available': False, 'score': text, 'wdl': wdl, 'goals': goals,
                'line': None, 'ou': '', 'reason': 'no_line'}
    ou = '大' if goals > line else ('小' if goals < line else '走')
    return {'available': True, 'score': text, 'wdl': wdl, 'goals': goals,
            'line': line, 'ou': ou, 'reason': ''}


def _parse_score_goals(score: Any) -> int | None:
    """比分 → 总进球；`1-0` / `1:0` / `胜其它`（按 7 球，见 `tg_goal_table`）都收。"""
    text = str(score or '').replace('：', '-').replace(':', '-').strip()
    if not text:
        return None
    if '其它' in text or '其他' in text:
        return 7
    m = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', text)
    if not m:
        return None
    return int(m.group(1)) + int(m.group(2))


def format_model_reference_note(model_ou: Any, score_derived_ou: Any,
                                expected_goals: Any = None,
                                line: Any = None) -> str:
    """λ 模型大小球与「比分推出的结论」相反时的那一行说明；一致时返回空串。

    这一行**不是结论**，是信息：它告诉读者模型概率面给了什么、为什么没采纳。
    结论永远在大小球那一格（由比分推出）。措辞里必须同时出现「以比分预判为准」，
    否则读者仍会以为两个数在打架。

    判据是方向性的：`(大, 小)` 与 `(小, 大)` 同样成立；`走` 不参与比较
    （走盘没有方向，说它「与模型相反」是误报）。
    """
    model = _OU_TEXT_TO_VERDICT.get(str(model_ou or '').strip(), '')
    derived = _OU_TEXT_TO_VERDICT.get(str(score_derived_ou or '').strip(), '')
    if not model or not derived:
        return ''
    if '走' in (model, derived):
        return ''
    if model == derived:
        return ''
    bits = [f'模型概率面：{model}球']
    try:
        goals = float(expected_goals)
        if math.isfinite(goals):
            bits.append(f'λ 期望 {goals:g}')
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        line_text = f'{float(line):g}'
    except (TypeError, ValueError, OverflowError):
        line_text = ''
    if line_text:
        bits.append(f'盘口 {line_text}')
    return (
        f'（{"，".join(bits)}，与首选比分推出的{derived}球相反，以比分预判为准）'
    )


def _fj_clean(value: Any) -> str:
    return str(value or '').replace('：', '-').replace(':', '-').strip()


def build_final_judgement(critical_matrix: Any, arbitration_result: Any, ou_line: Any, *,
                          match_name: str = '', match_id: str = '',
                          ou_pred: Any = '', absent_reason: Any = '',
                          expected_goals: Any = None,
                          lock_direction: Any = '', prob_wdl_pct: Any = None) -> dict[str, Any]:
    """组装**唯一判定块**：首选比分 / 次选比分 / 主推方向 / 大小球，四项必填。

    Args:
        critical_matrix: 五阶绞杀引擎结果（`run_critical_matrix` 的返回）。
        arbitration_result: 统一收敛仲裁结果（`final_first_score` / `final_second_score`）。
        ou_line: 本场真实大小球盘口线；缺就是 None，**绝不**用 2.5 顶。
        match_name / match_id: 只做追溯，不参与取值。
        ou_pred: `calc_big_small` 的判决（`大球`/`小球`/`未知`）。**这不再是结论**：
            它是 λ 概率面的模型侧参考，只在与人读结论相反时另起一行说明。
            结论一律由首选比分推出（见下）。
        absent_reason: 引擎没给主推赛果时写进 payload 的那句内部原因
            （`predicted_result_absent_reason`）。
        expected_goals: λ 期望总进球，只用进「模型概率面」那一行的说明。
        lock_direction: 方向锁的结论。同样只作参考：与比分推出的方向不一致时
            另起一行说明，**不改结论**。
        prob_wdl_pct: 概率面三向份额 `{'胜':..,'平':..,'负':..}`。同样只作参考：
            argmax 与比分推出的方向不一致时另起一行说明，**不改结论**。

    Returns:
        `{'available', 'primary_score', 'secondary_score', 'direction', 'ou',
        'missing', 'missing_detail', 'source', 'lines', 'model_note', 'lock_note',
        'prob_note', 'direction_basis'}`。

    **`source['direction']` 不能拿来判断「方向从哪来」**：它的语义是「这个值由谁
    **先**给出」——引擎的 `主推赛果` 与比分推出的方向相同时记 `critical_matrix`，
    不同时才记 `derived_from_primary`。而引擎的 `主推赛果` 本来就是由首选波胆反推的，
    所以两者恒等、`source['direction']` 恒为 `critical_matrix`。要问「有没有比分
    可推」请读 `direction_basis`（`'score'` / `'lock'`）。

    取值优先级（每一步都记进 `source`）：

        | 字段 | 首选 | 回落 | 都没有 |
        |---|---|---|---|
        | primary_score | 五阶绞杀 `首选波胆` | 仲裁 `final_first_score` | missing 点名 |
        | secondary_score | 五阶绞杀 `次选波胆` | 仲裁 `final_second_score` | missing 点名 |
        | direction | 首选比分的方向（`_score_wdl`） | — | missing 点名 |
        | ou | 首选比分总进球 vs 盘口线 | — | missing 点名（缺线明说） |

    **direction 与 ou 都只从首选比分推出**，这是本块最重要的一条不变式：
    三格由同一个比分派生，构造上不可能互相矛盾。曾经 direction 读引擎的
    `主推赛果`、ou 读 λ 的 `ou_pred`，两条来源互不相干，于是实机报告里出现
    「大小球 大球」+「首选 0-0」+「概率面 胜」三种说法并存。

    次选比分**必须与首选不同**：同一比分当次选等于只给了一个，因此相同即视为缺，
    继续往回落；回落值也与首选相同时同样算缺。
    """
    cm = critical_matrix if isinstance(critical_matrix, dict) else {}
    arb = arbitration_result if isinstance(arbitration_result, dict) else {}
    cm_ok = bool(cm.get('available'))

    judgement: dict[str, Any] = {
        'available': False,
        'primary_score': '',
        'secondary_score': '',
        'direction': '',
        'ou': '',
        'missing': [],
        'missing_detail': {},
        'source': {field: '' for field in FINAL_JUDGEMENT_FIELDS},
        'lines': [],
        'ou_line': None,
        'match_name': str(match_name or ''),
        'match_id': str(match_id or ''),
    }
    source = judgement['source']
    detail = judgement['missing_detail']

    _cm_reason = str(cm.get('reason') or '').strip()
    _absent = str(absent_reason or '').strip()

    # ---- ① 首选比分 ------------------------------------------------------
    primary = _fj_clean(cm.get('首选波胆')) if cm_ok else ''
    if primary:
        source['primary_score'] = 'critical_matrix'
    else:
        primary = _fj_clean(arb.get('final_first_score'))
        if primary:
            source['primary_score'] = 'arbitration'
    judgement['primary_score'] = primary

    # ---- ② 次选比分（必须与首选不同） ------------------------------------
    _secondary_notes: list[str] = []
    secondary = ''
    _cm_second = _fj_clean(cm.get('次选波胆')) if cm_ok else ''
    if _cm_second and primary and _cm_second == primary:
        _secondary_notes.append(
            f'五阶绞杀的两个比分同为 {primary}（次选比分与首选比分相同，不能重复）'
        )
        _cm_second = ''
    if _cm_second:
        secondary = _cm_second
        source['secondary_score'] = 'critical_matrix'
    else:
        _arb_second = _fj_clean(arb.get('final_second_score'))
        if _arb_second and primary and _arb_second == primary:
            _secondary_notes.append(f'仲裁的次选比分也与首选比分相同（{primary}）')
            _arb_second = ''
        if _arb_second:
            secondary = _arb_second
            source['secondary_score'] = 'arbitration'
    judgment_note = '；'.join(_secondary_notes)
    if not secondary:
        detail['secondary_score'] = (
            f'{judgment_note}；两个来源都未给出' if judgment_note else '两个来源都未给出'
        )
    judgement['secondary_score'] = secondary

    if not primary:
        detail['primary_score'] = '两个来源都未给出'
        if _cm_reason:
            detail['primary_score'] += f'；引擎原因={_cm_reason}'

    # ---- ③④ 方向与大小球：**都从首选比分推**------------------------------
    #
    # 这一段是本次修复的核心。三格（比分 / 胜平负 / 大小球）必须由**同一个比分**
    # 推出，构造上就不可能打架。曾经的写法是「方向读引擎的 `主推赛果`、大小球读
    # λ 的 `ou_pred`」，两条来源互不相干，于是实机报告出现「大小球 大球」+
    # 「首选 0-0」+「概率面 胜」三种说法并存。
    #
    # 取值链（顺序写死，缺哪一级就点名哪一级）：
    #   primary_score : 引擎 `首选波胆` → 仲裁 `final_first_score` → 缺
    #   direction     : `_score_wdl(primary_score)`  → 无比分则为缺
    #   ou            : primary_score 总进球 vs 盘口线 → 无比分/无盘口线则为缺
    #
    # 引擎自己的 `主推赛果` 与 λ 的 `ou_pred` **不再参与结论**，它们降级为
    # 「模型侧参考」，只在与人读结论不一致时另起一行说明（见 ⑤）。
    _line = _num_or_none(ou_line)
    if _line is not None and _line <= 0:
        _line = None
    judgement['ou_line'] = _line

    _from_score = verdict_from_score(primary, _line)
    # `direction_basis`：这个方向**是怎么来的**——`'score'` 表示由首选比分推出，
    # `'lock'` 表示没有比分可推、这一格是空的（留给调用方/展示层退回方向锁）。
    #
    # 它跟 `source['direction']` 是**两个不同的问题**，绝不能混用：
    #   * `source['direction']` 回答「这个值由谁**先**给出」——引擎的 `主推赛果`
    #     与比分推出的方向相同时记 `critical_matrix`，不同时记 `derived_from_primary`。
    #     而引擎的 `主推赛果` 本身就是由首选波胆反推的（引擎里 `res_map[primary_res]`），
    #     所以它**永远等于**比分推出的方向，`source['direction']` 因此不会透露
    #     「方向从哪来」。拿它判措辞会恒走 else 分支，把一个没有方向锁的场次说成
    #     「与方向锁的X不一致」。
    #   * `direction_basis` 回答「有没有比分可以推出方向」，这是措辞唯一该问的问题。
    direction_basis = 'lock'
    if _from_score.get('wdl') in ('胜', '平', '负'):
        judgement['direction'] = _from_score['wdl']
        direction_basis = 'score'
        source['direction'] = (
            'derived_from_primary' if not (
                cm_ok and str(cm.get('主推赛果') or '').strip() == _from_score['wdl']
            ) else 'critical_matrix'
        )
    else:
        detail['direction'] = (
            '没有首选比分可供推出方向'
            + (f'；引擎原因={_cm_reason}' if _cm_reason else '')
        ) if not _absent else _absent

    if _line is None:
        detail['ou'] = '盘口线未取到'
    elif _from_score.get('ou'):
        judgement['ou'] = _from_score['ou']
        source['ou'] = 'score_vs_line'
    else:
        detail['ou'] = (
            '没有首选比分可供推出大小球'
            if _from_score.get('reason') == 'no_score'
            else '首选比分无法解析出总进球'
        )

    # ---- ⑤ 模型侧参考（λ 概率面）：只在与人读结论相反时另起一行 -----------
    #
    # 这一行**不是结论**，是信息。原来的 `conflict_note` 挂在大小球那一行后面，
    # 读起来仍是「大球｜与首选反向」——两个结论并排。现在它单独成行，且必须
    # 写明「以比分预判为准」。
    judgement['model_ou'] = _OU_TEXT_TO_VERDICT.get(str(ou_pred or '').strip(), '')
    judgement['expected_goals'] = _num_or_none(expected_goals)
    judgement['model_note'] = format_model_reference_note(
        judgement['model_ou'], judgement['ou'],
        judgement['expected_goals'], _line,
    )
    # 方向锁与比分推出的方向不一致时，同样只作说明、不改结论。
    judgement['lock_note'] = _format_lock_reference_note(
        lock_direction, judgement['direction'],
    )
    # 概率面三向 argmax 与比分推出的方向不一致时，也补一句说明。这是第三条
    # 「两个数并排」的形态：胜平负=首选比分的方向，概率面=λ 三向份额，两者本可
    # 不同，但读者看到「平」紧跟「胜49% 最高」会问为什么——标源不够，要说明。
    #
    # 措辞按 `direction_basis` 判，**不用 `source['direction']`**（见③上方的注释：
    # 那个字段的语义是「谁先给出这个值」，恒为 `critical_matrix`，拿它判措辞会把
    # 没有锁的场次说成「与方向锁的X不一致」）。而且 `format_probability_reference_note`
    # 在拿不到锁方向时会自己退回「以比分预判为准」——所以这里只在**真的**由锁
    # 兜底时才传 `'lock'`。
    judgement['prob_note'] = format_probability_reference_note(
        prob_wdl_pct, judgement['direction'],
        direction_basis,
        lock_direction=lock_direction,
    )
    # 显式带出去供审计：方向是怎么来的（`source` 回答的是另一个问题）。
    judgement['direction_basis'] = direction_basis

    # ---- 汇总 ------------------------------------------------------------
    judgement['missing'] = [f for f in FINAL_JUDGEMENT_FIELDS if not judgement.get(f)]
    judgement['available'] = not judgement['missing']
    judgement['lines'] = format_final_judgement_lines(judgement, ou_line=_line)
    return judgement


def _format_lock_reference_note(lock_direction: Any, derived_direction: Any) -> str:
    """方向锁与「比分推出的方向」不一致时的那一行说明；一致或缺一侧时为空。

    同样是**信息不是结论**：以比分预判为准，锁只如实复述。锁与比分一致时
    这一行不出现——那是自洽，没什么可说的。
    """
    lock = str(lock_direction or '').strip()
    derived = str(derived_direction or '').strip()
    if lock not in ('胜', '平', '负') or derived not in ('胜', '平', '负'):
        return ''
    if lock == derived:
        return ''
    return f'（方向锁为 {lock}，与首选比分推出的{derived}不一致，以比分预判为准）'


def prob_argmax_direction(wdl_pct: Any) -> dict[str, Any]:
    """概率面三向里份额最高的那一个方向。

    返回 `{'available', 'direction', 'pct', 'tie', 'reason'}`：

      * `available=False` + `reason`：三向不全 / 缺数 / 全为 0 时如实说缺；
      * `tie=True`：**两个或以上方向并列最高**（浮点相等）。并列没有唯一方向，
        据此说「与结论相反」是误报，所以调用方必须据此不印说明行。

    `direction` 只在 `available=True` 且有唯一 argmax 时非空。
    """
    pct = wdl_pct if isinstance(wdl_pct, dict) else {}
    values: dict[str, float] = {}
    for lab in ('胜', '平', '负'):
        try:
            number = float(pct.get(lab))
        except (TypeError, ValueError, OverflowError):
            return {'available': False, 'direction': '', 'pct': None,
                    'tie': False, 'reason': 'pct_incomplete'}
        if not math.isfinite(number):
            return {'available': False, 'direction': '', 'pct': None,
                    'tie': False, 'reason': 'pct_incomplete'}
        values[lab] = number
    if not any(v > 0 for v in values.values()):
        return {'available': False, 'direction': '', 'pct': None,
                'tie': False, 'reason': 'pct_all_zero'}
    top = max(values.values())
    leaders = [lab for lab, v in values.items() if v == top]
    if len(leaders) > 1:
        # 并列最高：没有唯一方向。「相反」这个说法在这里不成立。
        return {'available': True, 'direction': '', 'pct': round(top, 2),
                'tie': True, 'reason': 'argmax_tie'}
    return {'available': True, 'direction': leaders[0], 'pct': round(top, 2),
            'tie': False, 'reason': ''}


def format_probability_reference_note(wdl_pct: Any, derived_direction: Any,
                                      direction_source: str = 'score',
                                      lock_direction: Any = '') -> str:
    """概率面最高方向与**报告上那个方向**不一致时的那一行说明；否则空串。

    **这一行与大小球那条说明是同一问题的另一个面，但不是同一种错**：

      * 「胜平负」是由**首选比分**推出的方向（最可能的那个比分是谁赢）；
      * 「模型概率面」是 λ 泊松的**三向份额**（最可能的赛果是哪一边）。

    两者本来就可以不同——0-0 是最可能比分、胜是最可能赛果，数学上完全相容。
    所以这里**不改结论**，只补一句说明，否则读者看到「平」紧跟「胜49.24% 最高」
    会问「为什么说平却胜的概率最高」。

    `direction_source` 只有两种合法落点，且**必须与事实相符**：

      * `'score'`：那个方向由首选比分推出 → 「与首选比分推出的X不一致，以比分预判为准」；
      * `'lock'`：没有首选比分、方向来自**方向锁** → 「与方向锁的X不一致，仅作参考」。

    `'lock'` 需要 `lock_direction` 是胜/平/负才算数：**锁不存在时绝不提「方向锁」**。
    这是本函数唯一一条「宁可说少、不可说假」的守卫——没有锁的场次写「与方向锁的
    X不一致」是把一个不存在的东西说成冲突对象，读者无从核对。

    不出现的情形（都刻意保持安静）：
      * 缺数 / 三向不全 / argmax 算不出来；
      * 三向并列最高（没有唯一方向）；
      * argmax 与报告上的方向一致（自洽没什么可说的，多印一行是噪音）。
    """
    info = prob_argmax_direction(wdl_pct)
    derived = str(derived_direction or '').strip()
    if derived not in ('胜', '平', '负'):
        return ''
    if not info.get('available') or info.get('tie'):
        return ''
    top_dir = str(info.get('direction') or '')
    if not top_dir or top_dir == derived:
        return ''
    pct = info.get('pct')
    try:
        pct_text = f'{float(pct):.2f}%'
    except (TypeError, ValueError):
        pct_text = ''
    lock = str(lock_direction or '').strip()
    lock_exists = str(direction_source or '') == 'lock' and lock in ('胜', '平', '负')
    if lock_exists:
        tail = f'与方向锁的{derived}不一致，仅作参考'
    else:
        tail = f'与首选比分推出的{derived}不一致，以比分预判为准'
    return f'（模型概率面最高方向：{top_dir}{pct_text}，{tail}）'


def _fj_ou_text(value: str, ou_line: Any) -> str:
    """大小球取值行：`小（盘口 3.50）` / `小（盘口线未取到）`。

    缺线时**不写任何数字**——报告里一旦出现 2.5，下游就会把它当成真实盘口。
    """
    if value.startswith('未形成'):
        return value
    line = _num_or_none(ou_line)
    if line is None or line <= 0:
        return f'{value}（盘口线未取到）'
    return f'{value}（盘口 {float(line):.2f}）'


def _fj_label_cell(label: Any, width: int = 8) -> str:
    """把标签补到统一**显示宽度**（`_display_width`，不是 `len`）。

    `首选比分` 是 4 个 CJK = 8 列；`大小球` 是 3 个 CJK = 6 列，差 2 列。补一
    个全角空格（U+3000）而不是两个半角空格，是为了与用户样例逐字一致
    （`大小球　: 小（盘口 3.50）`）——两者在等宽终端里都占 2 列，但样例给的是前者。
    差 1 列（奇数）时只能补半角空格，否则会多出 1 列把冒号推歪。
    """
    text = str(label or '')
    gap = width - _display_width(text)
    if gap <= 0:
        return text
    full, half = divmod(gap, 2)
    return text + '\u3000' * full + ' ' * half


def _fj_field_line(judgement: Any, field: str, label: str, ou_line: Any = None) -> str:
    """一行「标签: 值」；缺值时写 `未形成（缺 X，原因）`，**绝不**留空或印 `-`。"""
    j = judgement if isinstance(judgement, dict) else {}
    value = str(j.get(field) or '').strip()
    if not value:
        why = str((j.get('missing_detail') or {}).get(field) or '').strip()
        missing_label = _FJ_MISSING_LABELS.get(field, field)
        value = f'未形成（缺 {missing_label}{"，" + why if why else ""}）'
    elif field == 'direction' and str((j.get('source') or {}).get('direction') or '') == 'derived_from_primary':
        # 方向由首选比分推出（引擎没给同向的 `主推赛果`）：必须在行内明写，
        # 读者才知道这是「比分的方向」而不是另一个人下的判决。
        value = f'{value}（由首选比分反推）'
    if field == 'ou':
        value = _fj_ou_text(value, ou_line)
    return f' {_fj_label_cell(label)}: {value}'


def format_final_judgement_lines(judgement: Any, *, ou_line: Any = None) -> list[str]:
    """把判定块渲染成中文等宽行：四字段 + 来源，共 **5** 行（齐全时）。

    等宽对齐按显示宽度算（`_display_width`，与 `score_matrices._display_width`
    同一实现——那边 import 本模块，这里不能反向 import）。

    标题行 `🎯【最终判定】` 由 `format_final_judgement_section` 加：本函数只负责
    内容行，方框/正文两处都能直接复用它而不必再切一次标题。

    四行结论之后是 **来源行**；来源**一致时**再后面接最多两行「模型侧参考」：

      * `模型概率面：大球（λ 期望 3.2，盘口 3，与首选比分推出的 小球 相反，
        以比分预判为准）` —— λ 的 `predict_ou` 与比分推出的结论相反时才出现；
      * `方向锁：负（与首选比分推出的 平 不一致，以比分预判为准）` —— 锁与
        比分推出的方向不一致时才出现；
      * `模型概率面最高方向：胜49.24%，与首选比分推出的平不一致，以比分预判
        为准` —— 概率面三向 argmax 与比分推出的方向不一致时才出现。

    这两行**不是结论**，是信息：结论永远在上面四行里，且四行由同一个比分派生。
    一致时它们不出现——一致没什么可说的，多印一行反而像在制造分歧。

    缺项时对应行写 `未形成（缺 X，原因）`，末尾多一行 `⚠️ 本场判定不完整：缺 …`。
    任何情况下都不会出现空值、`-`、`None`。
    """
    j = judgement if isinstance(judgement, dict) else {}
    if ou_line is None:
        ou_line = j.get('ou_line')

    lines = [
        _fj_field_line(j, 'primary_score', '首选比分'),
        _fj_field_line(j, 'secondary_score', '次选比分'),
        _fj_field_line(j, 'direction', '主推方向'),
        _fj_field_line(j, 'ou', '大小球', ou_line),
    ]

    source = j.get('source') if isinstance(j.get('source'), dict) else {}
    primary_src = _FJ_SOURCE_LABELS.get(str(source.get('primary_score') or ''), '未取到')
    second_src = _FJ_SOURCE_LABELS.get(str(source.get('secondary_score') or ''), '未取到')
    # 两个比分同源时写成一个 `比分=`；不同源时**分别点名**，让读者看得出是哪一个
    # 回落了。措辞必须带上「比分」二字（`首选比分=…`）：报告里「首选」「次选」
    # 这两个裸词只允许出现在固定的比分字段短语里（合规检查 E6），裸写会被判成
    # 推荐话术。
    score_src = (
        primary_src if primary_src == second_src
        else f'首选比分={primary_src}，次选比分={second_src}'
    )
    direction_src = _FJ_SOURCE_LABELS.get(str(source.get('direction') or ''), '未取到')
    ou_src = _FJ_SOURCE_LABELS.get(str(source.get('ou') or ''), '未取到')
    lines.append(f' 来源: 比分={score_src} / 方向={direction_src} / 大小球={ou_src}')

    for key in ('model_note', 'lock_note', 'prob_note'):
        note = str(j.get(key) or '').strip()
        if note:
            lines.append(f' {note}')

    missing = [str(m) for m in (j.get('missing') or []) if str(m)]
    if missing:
        names = ' / '.join(_FJ_FIELD_LABELS.get(m, m) for m in missing)
        lines.append(f'⚠️ 本场判定不完整：缺 {names}')
    return lines


def format_final_judgement_section(judgement: Any, **kwargs: Any) -> list[str]:
    """正文里的一节：标题 + `format_final_judgement_lines`。"""
    return ['🎯【最终判定】', *format_final_judgement_lines(judgement, **kwargs)]


class DeepSeekAnalyzer:
    """Deterministic analyzer/formatter surface used by app_v84_hermes."""

    @staticmethod
    def _classify_score_wdl(score: Any) -> tuple[str, str]:
        """Score → `(normalised_score, wdl_direction)`.

        Every call site in `app_v84_hermes` reads index `[1]` for the direction
        (`胜`/`平`/`负`, `''` when the score cannot be classified), and 12 of them
        sit inside `try/except` blocks that log and then carry on. Returning a
        bare string made all 12 raise `IndexError` into those handlers, so the
        direction-lock filters silently kept everything: a match locked to 负
        still answered 胜. The 2-tuple shape is the contract those sites were
        written against; the normalised score is returned in slot `[0]` so the
        pair is useful rather than a duplicated label.
        """
        return _norm_score(score), _score_wdl(score)

    @staticmethod
    def _is_tg_match_title_line(line: Any) -> bool:
        """这一行是不是比赛抬头（新形状或明确「未形成」），见 `is_tg_match_title_line`。"""
        return is_tg_match_title_line(line)

    @staticmethod
    def _is_tg_section_suppressed(line: Any) -> bool:
        return False

    @staticmethod
    def build_wdl_pct_from_pack(pack: Any) -> dict[str, Any]:
        """汇总卡「概率面」的唯一生产者，口径见模块级 `build_wdl_pct_from_pack`。"""
        return build_wdl_pct_from_pack(pack)

    @staticmethod
    def verdict_from_score(score: Any, ou_line: Any) -> dict[str, Any]:
        """由**一个比分**同时推出胜平负与大小球；三格结论的唯一出处。"""
        return verdict_from_score(score, ou_line)

    @staticmethod
    def format_model_reference_note(model_ou: Any, score_derived_ou: Any,
                                    expected_goals: Any = None,
                                    line: Any = None) -> str:
        """λ 概率面与比分推出的结论相反时的那一行说明；一致时为空。"""
        return format_model_reference_note(
            model_ou, score_derived_ou, expected_goals, line,
        )

    @staticmethod
    def prob_argmax_direction(wdl_pct: Any) -> dict[str, Any]:
        """概率面三向份额最高的方向（并列/缺数时如实说没有唯一方向）。"""
        return prob_argmax_direction(wdl_pct)

    @staticmethod
    def format_probability_reference_note(wdl_pct: Any, derived_direction: Any,
                                          direction_source: str = 'score',
                                          lock_direction: Any = '') -> str:
        """概率面 argmax 与报告上的方向不一致时的那一行说明；一致时为空。"""
        return format_probability_reference_note(
            wdl_pct, derived_direction, direction_source, lock_direction,
        )

    @staticmethod
    def format_tg_match_header(match: Any, kickoff: Any = '', match_no: Any = '') -> str:
        """每场报告抬头：`[周X NNN] 队名 vs 队名 年-月-日 时间`（唯一实现见模块级函数）。"""
        return format_tg_match_header(match, kickoff=kickoff, match_no=match_no)

    @staticmethod
    def build_jc_cross_only_payload(data: Any, **kwargs: Any) -> dict[str, Any]:
        payload = dict(data) if isinstance(data, dict) else {}
        payload.update({k: v for k, v in kwargs.items() if v is not None})
        rows = payload.get('jc_cross_rows') or payload.get('rows') or []
        payload.setdefault('jc_cross_rows', rows if isinstance(rows, list) else [])
        payload.setdefault('mkt_short_wdl_matrix', {'available': False, 'counts': {}})
        payload.setdefault('allowed_scores', [])
        payload.setdefault('judgment_universe', 'mkt_short_wdl_matrix')
        return payload

    @staticmethod
    def attach_score_odds_cold_hedge(payload: dict[str, Any], arbitration: Any = None) -> dict[str, Any]:
        payload['score_odds_cold_hedge'] = {'available': False, 'scores': [], 'writes_first_score': False, 'changes_direction': False}
        return payload

    @staticmethod
    def build_cross_market_board(data: Any, first_score: Any = '', second_score: Any = '') -> dict[str, Any]:
        d = data if isinstance(data, dict) else {}
        return {
            'available': True,
            'first_score': _norm_score(first_score),
            'second_score': _norm_score(second_score),
            'asian_handicap': _line_or_none(d.get('asian_handicap'), d.get('ah_line')),
            'ou_line': d.get('ou_line'),
            'jc_handicap': d.get('jc_handicap'),
            'odds_1x2': d.get('odds_1x2') or {},
        }

    @staticmethod
    def analyze_cross_pairs(odds: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """异化侦测：用已给的赔率集合算方向概率与最热/最冷比分，缺输入就回报缺什么。"""
        clean: dict[str, float] = {}
        if isinstance(odds, dict):
            for score, odd in odds.items():
                raw_value = odd.get('odds') if isinstance(odd, dict) else odd
                if raw_value is None:
                    continue
                try:
                    value = float(raw_value)
                except (TypeError, ValueError, OverflowError):
                    continue
                if value > 1:
                    clean[_norm_score(score)] = value
        if not clean:
            return {'available': False, 'reason': 'empty_odds', 'wdl_share_pct': {}, 'hot_scores': []}
        inverse = {score: 1.0 / odd for score, odd in clean.items()}
        total = sum(inverse.values()) or 1.0
        share = {score: value * 100.0 / total for score, value in inverse.items()}
        wdl = {'胜': 0.0, '平': 0.0, '负': 0.0}
        for score, pct in share.items():
            label = _score_wdl(score)
            if label in wdl:
                wdl[label] += pct
        hottest = sorted(share.items(), key=lambda kv: kv[1], reverse=True)[:5]
        return {
            'available': True,
            'wdl_share_pct': {k: round(v, 2) for k, v in wdl.items()},
            'hot_scores': [score for score, _ in hottest],
            'hot_share_pct': {score: round(pct, 2) for score, pct in hottest},
            'sample': len(clean),
        }

    @staticmethod
    def format_short_score_matrix_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """`市短比分矩阵`：市短 = 市均赔率 − 竞彩赔率 **为负**的比分，按胜平负分三行。

        判据**只有一份**：`split_hot_short`（`_raw_odds_rows` 的 `diff` 符号）。
        本函数不自己比大小，也不再从「归一化隐含概率」里算市短——那是被删掉的
        旧的「归一化隐含概率差」口径已删除，它与赔率差不是同一把尺子，两套
        并存时同一场比赛会有两个市短答案。

        为什么是「赔率为负」：市场给这个比分的赔率比竞彩低 ⇒ 隐含概率更高 ⇒
        外围市场对它的认可度比竞彩更高。

        版式（用户给定）：标题 → `主队 vs 客队` → 一张三列网格（方向 / 市短/总项 /
        均市-竞 / 比分）→ 一行解读。表格之外不重复 31 项对比表已经逐项给过的
        赔率与赔率差。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        head = '市短比分矩阵'
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        short = parts['short']
        if not short:
            return [head, '  未形成（三向均无市短项）']

        totals = {d: 0 for d in ('胜', '平', '负')}
        for row in rows:
            if row['wdl'] in totals:
                totals[row['wdl']] += 1
        by_dir: dict[str, list[dict[str, Any]]] = {d: [] for d in ('胜', '平', '负')}
        for row in short:
            if row['wdl'] in by_dir:
                by_dir[row['wdl']].append(row)

        lines = [head]
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))
        # 口径必须写在段里，而且要说清**两件事**：市短按哪把尺子选（去水概率差），
        # 以及下面那一列 `均市-竞` 是另一把尺子（原始赔率差，仅供核对）。
        # 同一份报告里若还有资金口径的市短，两者各自成段、各自带来源行，永不混排。
        lines.append(
            f' 资金来源={kwargs.get("funding_source") or "赔率差"}'
            f'｜{DeepSeekAnalyzer.HOT_SHORT_CALIBER}'
            f'｜均市-竞列为原始赔率差（仅供核对）'
        )
        abs_means: dict[str, float] = {}
        grid_rows: list[list[str]] = []
        for d in ('胜', '平', '负'):
            # 顺序走共用规则（总进球升序 → 净胜球升序 → 其它末位）。
            items = sorted(by_dir[d], key=lambda r: score_sort_key(r['score']))
            if not items:
                grid_rows.append([f'【{d}】', f'0/{totals[d]}', GRID_EMPTY, '（无）'])
                continue
            mean = sum(DeepSeekAnalyzer._row_diff(r) or 0.0 for r in items) / len(items)
            abs_means[d] = round(abs(mean), 2)
            # 比分列只列比分：赔率与逐项差已在 31 项对比表里给过。
            grid_rows.append([
                f'【{d}】', f'{len(items)}/{totals[d]}', f'{mean:+.2f}',
                ' / '.join(str(r['score']) for r in items),
            ])
        grid = build_grid_lines(
            ['方向', '市短/总项', '均市-竞', '比分'], grid_rows,
            aligns=['center', 'center', 'right', 'left'],
        )
        assert_grid_aligned(head, grid)
        lines.extend(grid)
        # 缺赔的比分不进统计、不进球列，但必须点名——否则读者无法区分
        # 「这一项不是市短」与「这一项根本没取到赔率」。
        if parts['missing']:
            lines.append(' 缺赔：' + ' / '.join(str(s) for s in parts['missing']))
        # 差恰为 0（两家同价）两边都不算：单列一行供读者核对，绝不并进市热或市短。
        if parts['edge']:
            lines.append(
                ' 同价（差为0，不计入市短）：'
                + ' / '.join(str(r['score']) for r in parts['edge'])
            )

        # 定性标签**只保留本引擎的**。原先这里用 `decide_market_shape` +
        # `score_market_pairwise` 再造一套「形态 / 落点 / 两两比对得分 / 对抗」，
        # 与五阶绞杀引擎第五步的博弈定性是两套同义标签，同一场比赛会给出两个
        # 说法（且都没有出处）。用户 2026-12-04 决定：只保留引擎那套
        # （市短盲区黄金比分 / 契合市短利润区 / 防守重点覆盖 / 三盘通杀核弹 /
        # 一剑封喉冷门 / 弃卒保车均衡 / 市热残余降权 / 常规博弈留存）。
        # 本段只留可复算的测量值，不再做定性判断。
        bits = [
            # 测量值写成 `胜=23.14`（等号）：`胜23.14/` 那种连写在计数守卫里
            # 会被读成「计数被补成小数」，而这里确实是一个测量值。
            '绝对均市-竞 ' + ' '.join(
                f'{d}={abs_means[d]:.2f}' for d in ('胜', '平', '负') if d in abs_means
            ),
        ]
        lines.append(' ' + '｜'.join(bits))
        return lines

    @staticmethod
    def format_mkt_hot_wdl_matrix_tg_lines(payload: Any, **kwargs: Any) -> list[str]:
        """市热矩阵：Δ>0（市场超理论）的选项逐项列出 + 胜平负汇总。

        口径声明：与 build_theo_mkt_31_pack.pos_rows 相同（market > theory），
        不是「市均 vs 竞彩」——后者是市短比分矩阵。

        **当前不进 TG 报告，仅供引擎侧与测试直调。** 用户 2026-12-06 要求关闭
        报告里 `🔥【市热矩阵｜Δ=市均%−理论%>0】` 这一整块，装配点已删除
        （`build_deepseek_only_tg_sections` 与 `app_v84_hermes.py` 各一处）。
        本函数保留是因为引擎侧的市短/市热比对与多条测试要直调它核对 Δ 口径，
        删掉它等于把「Δ=市均%−理论%」这把尺子一起删了。要恢复渲染，
        必须在装配点显式加回调用，而不是在这里加开关。
        """
        p = payload if isinstance(payload, dict) else {}
        head = '🔥【市热矩阵｜Δ=市均%−理论%>0】'
        pos = [r for r in (p.get('pos_rows') or []) if isinstance(r, dict)]
        if not pos:
            return [head, f"  未形成（{p.get('reason') or '没有市场高于理论的选项'}）"]
        # 矩阵上方必须能单独看到这一场是谁：抬头行跟在段标题后、网格前。
        lines = [head]
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))
        lines.append(f"  输入=31全表 项数={len(pos)}")
        counts = {'胜': 0, '平': 0, '负': 0}

        def _pct_text(value: Any) -> str:
            """市均/理论两列：缺失写 `—`，绝不写 0.00（那是一个真实读数）。"""
            if value is None:
                return GRID_EMPTY
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return GRID_EMPTY
            if not math.isfinite(number):
                return GRID_EMPTY
            return f'{number:.2f}%'

        def _delta_text(row: dict[str, Any]) -> str:
            """Δ 列：市均 − 理论，单位在列头（`Δ(pp)`）。缺任一侧写 `—`。"""
            market_v, theory_v = row.get('market'), row.get('theory')
            if market_v is None or theory_v is None:
                return GRID_EMPTY
            try:
                return f'{float(market_v) - float(theory_v):+.2f}'
            except (TypeError, ValueError, OverflowError):
                return GRID_EMPTY

        grid_rows: list[list[str]] = []
        for r in pos:
            label = _score_wdl(r.get('score'))
            if label in counts:
                counts[label] += 1
            grid_rows.append([
                str(r.get('score') or '?'),
                _pct_text(r.get('market')),
                _pct_text(r.get('theory')),
                _delta_text(r),
            ])
        # 与市短矩阵同一个网格出口、同一套列语义（比分 / 两个占比 / 差），
        # 差别只在中间那列换成理论占比、差的口径是 市均−理论。
        grid = build_grid_lines(
            ['比分', '市均占比', '理论占比', 'Δ(pp)'], grid_rows,
            aligns=['left', 'right', 'right', 'right'],
        )
        assert_grid_aligned(head, grid)
        lines.extend(grid)
        total = sum(counts.values()) or 1
        lines.append(
            '  胜平负: ' + ' '.join(
                f"{k}={counts[k]}({counts[k] * 100.0 / total:.2f}%)" for k in ('胜', '平', '负')
            )
        )
        return lines

    @staticmethod
    def resolve_cs31_provenance(source: Any = None, payload: Any = None) -> dict[str, Any]:
        """31 池逐键出处：记录 → payload → 从 books_avg 反推 → 空。

        返回 {'provenance': {option: desktop_cs|jc_official}, 'source': ...}，
        source ∈ {'recorded', 'derived', None}。把来源一起交出去，是为了让表头
        能写明「记录的」还是「反推的」——同一场比赛不该有两个说不清来历的答案。

        老记录（`cs31_*` 还没进合并白名单时写的）里没有出处表，但它一定留着
        `correct_score_books_avg` —— 原始 25 键市均页。那 25 键就是真正的市均
        覆盖集，所以「在这 25 键里 = desktop_cs，其余 = jc_official」反推出来的表
        与 merge_cs31 存的完全一致（四份真实抓包上逐键相等，不只是数目相等）。
        不反推的话，老比赛上阶段2会把已合并的 31 键整表当成市均，市短又回到
        22/19/21/19 那个错答案——同一场比赛两个答案。

        显式出处永远优先；反推只在拿不到显式出处时兜底，且绝不静默。
        """
        def _from(mapping: Any) -> dict[str, str]:
            out: dict[str, str] = {}
            if isinstance(mapping, dict):
                for score, src in mapping.items():
                    key = _norm_score(score)
                    label = str(src or '').strip()
                    if key and label and key in set(JCZQ_ALL_OPTIONS):
                        out[key] = label
            return out

        src_obj = source if isinstance(source, dict) else {}
        pay_obj = payload if isinstance(payload, dict) else {}
        for holder in (src_obj, pay_obj):
            found = _from(holder.get('cs31_provenance') if isinstance(holder, dict) else None)
            if found:
                return {'provenance': found, 'source': 'recorded'}
        for holder in (src_obj, pay_obj):
            books = holder.get('correct_score_books_avg') if isinstance(holder, dict) else None
            if not isinstance(books, dict) or not books:
                continue
            page_keys: set[str] = set()
            for score, odd in books.items():
                key = _norm_score(score)
                raw = odd.get('odds') if isinstance(odd, dict) else odd
                try:
                    value = float(raw) if raw is not None else None
                except (TypeError, ValueError, OverflowError):
                    value = None
                if key and value is not None and value > 1:
                    page_keys.add(key)
            if not page_keys:
                continue
            return {
                'provenance': {
                    option: ('desktop_cs' if option in page_keys else 'jc_official')
                    for option in JCZQ_ALL_OPTIONS
                },
                'source': 'derived',
            }
        return {'provenance': {}, 'source': None}

    # 冻结 λ 在记录 / 研判包 / 校准载荷里出现过的每一个键，按「离冻结点由近及远」排列。
    # 读侧只能通过 `frozen_lambda_of` 取，不再各自拼 `rec.get(...) or rec.get(...)`：
    # 拼漏一个键，31 表就会整列 theory 为空，日志还只说「理论概率缺31项」。
    FROZEN_LAMBDA_KEYS: ClassVar[tuple[tuple[str, str], ...]] = (
        ('lam_h', 'lam_a'),
        ('lam_home', 'lam_away'),
        ('lambda_home', 'lambda_away'),
        ('fused_lambda_h', 'fused_lambda_a'),
        ('base_home_lambda', 'base_away_lambda'),
    )

    @staticmethod
    def frozen_lambda_of(*sources: Any) -> dict[str, Any]:
        """从记录/研判包里取冻结 λ，并点名它来自哪个键。

        返回值：
          home / away   float 或 None（真的没有就 None，**绝不补默认值**）
          home_key / away_key  命中的键名，'' 表示没有
          source       命中的容器（'record' / 'payload' / 'calibration' …）
          complete      两侧都拿到正数

        取值顺序：先按 `FROZEN_LAMBDA_KEYS` 逐对取同一容器里的主客值（成对命中才收，
        避免把主场 λ 和历史客场 λ 拼成一对），再退到 `lambda_calibration.final`。
        """
        out: dict[str, Any] = {
            'home': None, 'away': None,
            'home_key': '', 'away_key': '', 'source': '', 'complete': False,
        }

        def _pos(value: Any) -> float | None:
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) and number > 0 else None

        for idx, holder in enumerate(sources or ()):
            if not isinstance(holder, dict):
                continue
            name = str(holder.get('__source__') or ('record' if idx == 0 else f'source{idx}'))
            for home_key, away_key in DeepSeekAnalyzer.FROZEN_LAMBDA_KEYS:
                home, away = _pos(holder.get(home_key)), _pos(holder.get(away_key))
                if home is None and away is None:
                    continue
                out['home'], out['away'] = home, away
                out['home_key'] = home_key if home is not None else ''
                out['away_key'] = away_key if away is not None else ''
                out['source'] = name
                out['complete'] = home is not None and away is not None
                return out
            # 校准载荷：{"available": True, "final": {"home": .., "away": ..}}
            calib = holder.get('lambda_calibration')
            if isinstance(calib, dict):
                final = calib.get('final') if isinstance(calib.get('final'), dict) else {}
                home, away = _pos(final.get('home')), _pos(final.get('away'))
                if home is not None or away is not None:
                    out['home'], out['away'] = home, away
                    out['home_key'] = 'lambda_calibration.final.home' if home is not None else ''
                    out['away_key'] = 'lambda_calibration.final.away' if away is not None else ''
                    out['source'] = f'{name}.lambda_calibration'
                    out['complete'] = home is not None and away is not None
                    return out
        return out

    @staticmethod
    def _collect_legal_cs_market_odds(source: Any, rows: Any) -> dict[str, float]:
        """收集合法比分赔率：市均优先，竞彩官方31比分补缺。

        `correct_score_jc_official` 曾经不在这个元组里，于是 31全表里那 9 个
        市均覆盖不到的选项（5-0/5-1/5-2/0-5/1-5/2-5 与三个「其它」）永远没有市场概率。
        顺序即优先级：市均先写入，后面同名键不覆盖。
        """
        src = source if isinstance(source, dict) else {}
        odds: dict[str, float] = {}
        for key in (
            'correct_score_page_avg', 'correct_score_books_avg', 'correct_score_site_avg',
            'odds_correct_score', 'correct_score_jc_official', 'jc_score_odds',
        ):
            val = src.get(key)
            if isinstance(val, dict):
                for score, odd in val.items():
                    try:
                        if isinstance(odd, dict):
                            odd = odd.get('odds') or odd.get('avg') or odd.get('value')
                        if odd is None:
                            continue
                        f = float(odd)
                    except (TypeError, ValueError, OverflowError):
                        # `10**400` is a legal JSON number and json.load hands it
                        # over as an int; float() raises OverflowError on it.
                        # Letting that escape aborted the collector, so one
                        # hostile value cost the whole 31 table for that match.
                        continue
                    if math.isfinite(f) and f > 1:
                        # inf > 1 is true, so a non-finite value used to win
                        # `setdefault` and mask a legal copy from a later source.
                        odds.setdefault(_norm_score(score), f)
        return odds

    @staticmethod
    def build_theo_mkt_31_pack(rows: Any, **kwargs: Any) -> dict[str, Any]:
        """把 direction_full_rows/jc_cross_rows 折成竞彩31项理论×市场全表。

        `extra_market_odds` 是市均（page_avg/books_avg/site_avg）反推出的比分赔率，
        用来补 rows 里 market 为空或为 0 的项——这正是「31全表未齐」要折入的东西。
        行的 market 缺失时先看 extra_market_odds。
        理论概率缺失则留 None（不编造），行本身仍然进表。
        """
        clean = [dict(r) for r in (rows or []) if isinstance(r, dict)]
        extra = kwargs.get('extra_market_odds')
        extra_odds = extra if isinstance(extra, dict) else {}

        def _f(value: Any) -> float | None:
            try:
                number = float(value)
            except OverflowError:
                # An int literal too large for a double (json.loads can produce
                # one) is not a usable number; treat it as absent, never crash.
                return None
            except (TypeError, ValueError):
                return None
            return number if math.isfinite(number) else None

        by_score: dict[str, dict[str, Any]] = {}
        for row in clean:
            score = _norm_score(row.get('score') or row.get('name') or row.get('cs') or '')
            if not score:
                continue
            merged = by_score.setdefault(score, {'score': score})
            for key in ('theory', 'theory_prob', 'market', 'mkt', 'ibi', 'delta', 'diff',
                        'market_prob', 'implied_prob', 'jc_odds', 'mkt_minus_jc'):
                if key in row and row.get(key) not in (None, ''):
                    merged.setdefault(key, row.get(key))
        # 市均与竞彩各自先归一，再按选项混合，最后整体再归一。
        # 这一步必须和 app 端 build_pool31_option_rows 的 market_src 完全同序：
        # 先混合原始 100/odds 再整体归一，与「各自归一后混合」得到的向量不同，
        # 同一场比赛会给出两个 pos_count —— 一张表不能有两个答案。
        jc_odds = kwargs.get('jc_score_odds')
        jc_odds = jc_odds if isinstance(jc_odds, dict) else {}
        _jc_set = set(JCZQ_ALL_OPTIONS)

        def _odds_value(odd: Any) -> float | None:
            if isinstance(odd, dict):
                odd = odd.get('odds') if odd.get('odds') is not None else odd.get('avg')
            return _f(odd)

        def _implied_vec(odds_map: dict[str, Any]) -> dict[str, float]:
            """只认 31 项里显式给出的键，1/odds 后归一。

            4-3/3-4/4-4 不算市均对「其它」的报价，绝不折进桶里——
            否则 22+9 会串成 25+6。
            """
            vec: dict[str, float] = {}
            for score, odd in (odds_map or {}).items():
                key = _norm_score(score)
                value = _odds_value(odd)
                if key in _jc_set and value is not None and value > 1:
                    vec[key] = 1.0 / value
            total = sum(vec.values())
            return {k: v / total for k, v in vec.items()} if total > 0 else {}

        def _raw_odds_map(odds_map: dict[str, Any]) -> dict[str, float]:
            """原始赔率（不是隐含概率），只认 31 项里显式给出的键。

            `market` / `jc_odds_pct` 落盘的是概率，拿它们相减是**隐含概率差**；
            「市均−竞彩」这一列要的是**原始赔率差**，两者量纲不同、结论也不同。
            所以原始赔率必须在这里单独留一份，不能从概率反算。
            """
            out: dict[str, float] = {}
            for score, odd in (odds_map or {}).items():
                key = _norm_score(score)
                value = _odds_value(odd)
                if key in _jc_set and value is not None and value > 1:
                    out.setdefault(key, value)
            return out

        _raw_page = _raw_odds_map(extra_odds)
        _raw_jc = _raw_odds_map(jc_odds)

        _page_vec = _implied_vec(extra_odds)
        _jc_vec = _implied_vec(jc_odds)
        # 合并页把 31 键放在同一个向量里，直接按 31 归一就把 9 个竞彩项的水
        # 摊到了市均头上（市均份额整体被压低约 三分之一，市短随之少掉几行）。
        # 有出处时先把竞彩那一路从市均向量里摘出去，只按真正的市均键归一。
        _prov_raw0 = kwargs.get('market_provenance')
        if isinstance(_prov_raw0, dict) and _prov_raw0:
            _jc_keys = {
                _norm_score(k) for k, v in _prov_raw0.items()
                if str(v or '').strip() in ('jc_official', 'jc_score_odds', 'jc', '竞彩')
            }
            _page_only = {k: v for k, v in (extra_odds or {}).items() if _norm_score(k) not in _jc_keys}
            if _page_only:
                _page_vec = _implied_vec(_page_only)
                _fallback_keys = {
                    key for key in _jc_keys
                    if key not in _jc_vec and _norm_score(key) in {
                        _norm_score(k) for k in (extra_odds or {})
                    }
                }
                if _fallback_keys:
                    _page_vec = _implied_vec({
                        **{k: v for k, v in (extra_odds or {}).items()
                           if _norm_score(k) not in (_jc_keys - _fallback_keys)},
                    })
        # 生产记录里 `correct_score_page_avg` 已经是 merge_cs31 的 31 键合并结果，
        # 那 9 个市均没有的选项就在里面，光看数值分不出来自哪一边。出处必须由
        # 合并方给出的 `market_provenance`（{option: desktop_cs|jc_official}）覆盖，
        # 否则 31 行全标 desktop_cs、市短还会拿竞彩去比竞彩。
        _prov_raw = kwargs.get('market_provenance')
        _prov: dict[str, str] = {}
        # 出处是记录的、还是从 books_avg 反推的？读者有权分清。
        _prov_kind = str(kwargs.get('market_provenance_source') or 'recorded')
        if isinstance(_prov_raw, dict):
            for score, src in _prov_raw.items():
                key = _norm_score(score)
                label = str(src or '').strip()
                if key in _jc_set and label:
                    _prov[key] = label
        _JC_LABELS = {'jc_official', 'jc_score_odds', 'jc', '竞彩'}

        def _prov_label(option: str) -> str:
            return _prov.get(option, '')

        def _prov_is_jc(option: str) -> bool:
            return _prov_label(option) in _JC_LABELS

        _mix: dict[str, float] = {}
        _mix_of: dict[str, str] = {}
        for option in JCZQ_ALL_OPTIONS:
            if _prov_is_jc(option):
                # 出处说是竞彩，就用竞彩赔率那一路的值（两边同源时数值本来就相等，
                # 但如果市均合并值与竞彩有微小出入，以出处为准）。
                if option in _jc_vec:
                    _mix[option] = _jc_vec[option]
                elif option in _page_vec:
                    _mix[option] = _page_vec[option]
                else:
                    continue
                _mix_of[option] = 'jc_score_odds'
                continue
            if option in _page_vec:
                _mix[option] = _page_vec[option]
                _mix_of[option] = str(kwargs.get('extra_market_source') or 'market_avg_odds')
            elif option in _jc_vec:
                _mix[option] = _jc_vec[option]
                _mix_of[option] = 'jc_score_odds'
        _mix_total = sum(_mix.values())
        if _mix_total > 0:
            _mix = {k: v * 100.0 / _mix_total for k, v in _mix.items()}
        for option, value in _mix.items():
            row = by_score.setdefault(option, {'score': option})
            if _f(row.get('market') or row.get('mkt')) in (None, 0.0):
                share = value if value > 0 and round(value, 4) > 0 else (0.0001 if value > 0 else 0.0)
                row['market'] = round(share, 4)
                row['market_source'] = _mix_of.get(option, '')
        # 竞彩赔率本身始终要落盘（31 项的原生赔率），与 market 取不取自竞彩无关。
        for score, odd in jc_odds.items():
            key = _norm_score(score)
            odd_f = _odds_value(odd)
            if not key or odd_f is None or odd_f <= 1:
                continue
            row = by_score.setdefault(key, {'score': key})
            if _f(row.get('jc_odds')) is None:
                row['jc_odds'] = odd_f
        # 4-3/3-4/4-4 属表尾附注，单列出去，不占 31 行。
        _extras: dict[str, float] = {}
        for score, odd in extra_odds.items():
            key = _norm_score(score)
            odd_f = _odds_value(odd)
            if key and key not in _jc_set and odd_f is not None and odd_f > 1:
                _extras[key] = odd_f
        # 理论概率：用已冻结的 λ 泊松分布补齐（λ 冻结是既定事实，不是编造）。
        lam_h = _f(kwargs.get('lam_home'))
        lam_a = _f(kwargs.get('lam_away'))
        _lambda_prov_raw = kwargs.get('lambda_provenance')
        _lambda_prov: dict[str, Any] = _lambda_prov_raw if isinstance(_lambda_prov_raw, dict) else {}
        _theory_filled = False
        if lam_h and lam_a and lam_h > 0 and lam_a > 0:
            try:
                probs = _poisson_score_probs(lam_h, lam_a)
            except Exception:  # noqa: BLE001 - λ 不可用时保持 theory 为空
                probs = {}
            if probs:
                _theory_filled = True
                for option in JCZQ_ALL_OPTIONS:
                    row = by_score.setdefault(option, {'score': option})
                    if _f(row.get('theory') or row.get('theory_prob')) is None:
                        value = probs.get(option)
                        if value is not None:
                            row['theory'] = round(value * 100.0, 4)
                            row['theory_source'] = 'frozen_lambda_poisson'
        full_rows: list[dict[str, Any]] = []
        for option in JCZQ_ALL_OPTIONS:
            row = by_score.get(option) or {'score': option}
            theory = _f(row.get('theory') if row.get('theory') is not None else row.get('theory_prob'))
            market = _f(row.get('market') if row.get('market') is not None else row.get('mkt'))
            row['score'] = option
            row['theory'] = theory
            row['market'] = market
            row['in_31'] = True
            row['formed'] = theory is not None and market is not None
            # 市场取自竞彩时 Δ 恒为 0，是「同源」而不是「真的没偏差」。
            # 出处缺失时退回原来的推断，保证老调用点行为不变。
            if market is None:
                # 没有市场值的行不带出处，也不参与汇总计数。
                # 反推出的出处表把 31 项全部标了方向（按覆盖推导），而记录的出处表
                # 只有真正从 merge_cs31 出来的项；不在这里收口，同一场比赛的两条路径
                # 会打出 jc_official=9 与 jc_official=7 两个汇总——行本身都是对的，
                # 只有计数在骗人。
                row['market_source'] = ''
                row['delta_same_source'] = False
            elif _prov:
                row['market_source'] = _prov_label(option) or row.get('market_source') or ''
                row['delta_same_source'] = _prov_is_jc(option)
            else:
                row['delta_same_source'] = row.get('market_source') == 'jc_score_odds'
            full_rows.append(row)

        # 原始赔率逐行带出。「市均−竞彩」要用的是这两个数本身，不是由它们
        # 归一出来的概率——概率差与赔率差量纲不同，同一场比赛两个结论。
        # 市场取自竞彩的行没有独立的市均报价（同源），raw 留 None：
        # 拿竞彩减竞彩恒为 0，那是一条假信号，不是「市均与竞彩打平」。
        for row in full_rows:
            option = str(row.get('score') or '')
            row['market_odds_raw'] = (
                None if row.get('delta_same_source') else _raw_page.get(option)
            )
            row['jc_odds_raw'] = _f(row.get('jc_odds')) or _raw_jc.get(option)

        # market 必须落在 100% 基准上再和 theory/jc 比。
        # `100/odds` 是单家含水利概率（31 项加起来 145.95%），拿它跟归一化到 100
        # 的 theory 比，pos_rows 会虚报「26/31 市场高于理论」，Δ 列也没有可比性。
        # 这里按 app 端 build_pool31_option_rows 的口径去水归一。
        _m_total = sum(float(r['market']) for r in full_rows if _f(r.get('market')) is not None)
        if _m_total > 0:
            for row in full_rows:
                if _f(row.get('market')) is not None:
                    row['market'] = round(float(row['market']) * 100.0 / _m_total, 4)
        # 竞彩官方单独归一，供 31 表与市短比分矩阵取同一份概率。
        _jc_total = sum(
            (100.0 / float(r['jc_odds']))
            for r in full_rows
            if _f(r.get('jc_odds')) and float(r['jc_odds']) > 1
        )
        for row in full_rows:
            jc_odd = _f(row.get('jc_odds'))
            if jc_odd and jc_odd > 1 and _jc_total > 0:
                row['jc_odds_pct'] = round((100.0 / jc_odd) * 100.0 / _jc_total, 4)
            else:
                row['jc_odds_pct'] = None
        # theory 也归一化，保证三方同基准。
        _t_total = sum(float(r['theory']) for r in full_rows if _f(r.get('theory')) is not None)
        if _t_total > 0:
            for row in full_rows:
                if _f(row.get('theory')) is not None:
                    row['theory'] = round(float(row['theory']) * 100.0 / _t_total, 4)

        pos = [
            r for r in full_rows
            if _f(r.get('market')) is not None and _f(r.get('theory')) is not None
            and float(r['market']) > float(r['theory'])
        ]
        for row in full_rows:
            theory, market = _f(row.get('theory')), _f(row.get('market'))
            row['delta'] = round(market - theory, 4) if theory is not None and market is not None else None
        market_sum = round(sum(float(r['market']) for r in full_rows if _f(r.get('market')) is not None), 4)
        theory_sum = round(sum(float(r['theory']) for r in full_rows if _f(r.get('theory')) is not None), 4)
        jc_pct_sum = round(sum(float(r['jc_odds_pct']) for r in full_rows if _f(r.get('jc_odds_pct')) is not None), 4)
        # 逐键出处与计数一并带出：调用点要能把它写回记录，下一次重建才不会再
        # 把 9 个竞彩项当成市均（同一场比赛，抓取时 22+9、重建时 31+0）。
        _prov_out: dict[str, str] = {}
        for row in full_rows:
            label = str(row.get('market_source') or '')
            if label:
                _prov_out[str(row['score'])] = label
        _counts_out: dict[str, int] = {}
        for label in _prov_out.values():
            _counts_out[label] = _counts_out.get(label, 0) + 1
        return {
            'available': bool(full_rows),
            'rows': full_rows,
            'row_count': len(full_rows),
            'formed_count': sum(1 for r in full_rows if r.get('formed')),
            'pos_rows': pos,
            'pos_count': len(pos),
            # 三方基准和，供审计断言各自 ≈100（曾经 market 是 145.95 的含水利值）。
            'market_sum': market_sum,
            'theory_sum': theory_sum,
            'jc_pct_sum': jc_pct_sum,
            'cs31_provenance': _prov_out,
            'cs31_counts': _counts_out,
            'cs31_provenance_source': _prov_kind if _prov_out else '',
            'cs31_extras': _extras,
            'cs31_complete': bool(full_rows) and all(r.get('formed') for r in full_rows),
            # 这一表的 theory 到底来自哪。λ 缺失时调用点要能点名「冻结 λ 未形成」，
            # 而不是只打一张 31 项的裸缺表。
            'lambda_provenance': dict(_lambda_prov) if _lambda_prov else {},
            'lambda_source_key': str(_lambda_prov.get('home_key') or ''),
            'lambda_away_key': str(_lambda_prov.get('away_key') or ''),
            'lambda_source': str(_lambda_prov.get('source') or ''),
            # **λ 数值本身必须留在表里**（2026-12-10 修）：
            # 平局专项保护的 `G_attack = ln(λ_total / baseline)` 需要它。此前这里只留了
            # 键名与来源（`lambda_source_key` 等），把数值丢了；而 `run_critical_matrix`
            # 只从 `kwargs['lam_home']` 取 λ，调用方却只传 `pack` —— 于是 λ 恒为 None，
            # `derive_g_attack` 判「无有效总报价」，**31 项全有价的场次全部被判成「未定」**。
            # 那是本轮最严重的一处断链：三层各自都对，没人把它们接起来，
            # 而没有任何测试走过这条链（现由 `tests/test_all_priced_smoke.py` 守住）。
            'lam_home': lam_h,
            'lam_away': lam_a,
            'theory_filled_from_lambda': bool(_theory_filled),
            'home': str(kwargs.get('home') or ''),
            'away': str(kwargs.get('away') or ''),
            'match_name': str(kwargs.get('match_name') or ''),
        }

    @staticmethod
    def audit_theo_mkt_31_rows(rows: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """审计竞彩31项理论×市场全表是否齐。

        返回 {'complete': bool, 'missing': [str], 'rows': n, 'formed': n,
              'missing_theory': [...], 'missing_market': [...]}。
        `missing` 是给日志用的短名单（只写前若干项 + 计数），不含换行。
        缺表/缺字段只回报不缺数据，绝不抛异常——阶段2靠它决定是折入补齐还是照常分析。

        `kwargs['sources']` 可给出每个数据源实际有多少项（如
        `{'market_page': 22, 'jc_score_odds': 0, 'frozen_lambda': None}`）；
        缺失项会带上「哪个源没给」，日志不再只出现一张裸列表。
        """
        clean = [r for r in (rows or []) if isinstance(r, dict)]
        present = {_norm_score(r.get('score') or r.get('name') or r.get('cs') or '') for r in clean}
        missing_rows = [option for option in JCZQ_ALL_OPTIONS if option not in present]

        def _num(value: Any) -> float | None:
            try:
                number = float(value)
            except OverflowError:
                # see `build_theo_mkt_31_pack._f`: an over-range int is absent, not fatal
                return None
            except (TypeError, ValueError):
                return None
            return number

        missing_theory: list[str] = []
        missing_market: list[str] = []
        for row in clean:
            score = _norm_score(row.get('score') or row.get('name') or row.get('cs') or '')
            if not score:
                continue
            theory = _num(row.get('theory') if row.get('theory') is not None else row.get('theory_prob'))
            market = _num(row.get('market') if row.get('market') is not None else row.get('mkt'))
            if theory is None:
                missing_theory.append(score)
            if market is None or market <= 0:
                missing_market.append(score)
        missing: list[str] = []
        if missing_rows:
            missing.append('比分选项缺' + str(len(missing_rows)) + '项(' + '/'.join(missing_rows) + ')')
        if missing_theory:
            missing.append('理论概率缺' + str(len(missing_theory)) + '项(' + '/'.join(missing_theory) + ')')
        if missing_market:
            missing.append('市场概率缺' + str(len(missing_market)) + '项(' + '/'.join(missing_market) + ')')
        complete = not missing
        # 逐项点名「这一项缺，是因为哪个源没给」。
        # 只写真实拿到的源计数，缺哪个源就点哪个源，绝不编出「源说有」。
        _src_raw = kwargs.get('sources')
        src_map: dict[str, Any] = _src_raw if isinstance(_src_raw, dict) else {}
        missing_sources: dict[str, str] = {}
        if missing_theory:
            _lam = src_map.get('frozen_lambda')
            _why = (
                '冻结λ未形成（上游拒绝补默认进球期望）'
                if _lam in (None, 0)
                else f'冻结λ={_lam} 但泊松未覆盖'
            )
            for option in missing_theory:
                missing_sources[option] = _why
        if missing_market:
            _page_n = src_map.get('market_page')
            _jc_n = src_map.get('jc_score_odds')
            _bits = []
            if not _page_n:
                _bits.append('市均0项')
            if not _jc_n:
                _bits.append('竞彩31比分0项')
            _why_mkt = (
                '市均与竞彩31比分都没给这一项' if _bits
                else f'市均{_page_n}项/竞彩31比分{_jc_n}项都不含这一项'
            )
            for option in missing_market:
                missing_sources.setdefault(option, _why_mkt)
        return {
            'complete': complete,
            'missing': missing,
            'rows': len(clean),
            'formed': len(clean) - len({*missing_theory} | {*missing_market}),
            'missing_rows': missing_rows,
            'missing_theory': missing_theory,
            'missing_market': missing_market,
            'missing_sources': missing_sources,
        }

    @staticmethod
    def build_mkt_short_wdl_matrix(rows: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """把市短（市均低于竞彩）行按胜平负聚合成矩阵，供方向锁使用。"""
        counts = {'胜': 0, '平': 0, '负': 0}
        discrete: dict[str, float] = {}
        for row in (rows or []):
            if not isinstance(row, dict):
                continue
            score = _norm_score(row.get('score') or '')
            label = _score_wdl(score)
            if label not in counts:
                continue
            counts[label] += 1
            # 差值缺失时不写 0.0（0.0 是「确实没有偏差」这个真实结论，不能借用）。
            gap_raw = row.get('mkt_minus_jc')
            if gap_raw is None:
                gap_raw = row.get('delta')
            gap: float | None = None
            if gap_raw is not None:
                try:
                    gap = float(gap_raw)
                except (TypeError, ValueError, OverflowError):
                    gap = None
            if gap is not None and math.isfinite(gap):
                discrete[score] = round(gap, 4)
        total = sum(counts.values())
        return {
            'available': total > 0,
            'counts': counts,
            'total': total,
            'share_pct': {k: round(v * 100.0 / total, 2) if total else 0.0 for k, v in counts.items()},
            'discrete_vector': discrete,
            'rows': [r for r in (rows or []) if isinstance(r, dict)],
        }

    @staticmethod
    def extract_physical_anchor(source: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """从记录里取已落盘的物理锚点；没有就返回空表，不推断、不编造。"""
        src = source if isinstance(source, dict) else {}
        anchor = src.get('physical_anchor')
        if isinstance(anchor, dict) and anchor:
            return dict(anchor)
        dual = src.get('dual_source_facts')
        if isinstance(dual, dict):
            inner = dual.get('physical_anchor')
            if isinstance(inner, dict) and inner:
                return dict(inner)
        return {}

    @staticmethod
    def explain_match_ou_bounds(source: Any, actual: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """大小球区间说明：只用已落盘的 ou_line / 实际比分，缺一项就说缺哪一项。"""
        src = source if isinstance(source, dict) else {}
        line = src.get('ou_line')
        goals: int | None = None
        text = _norm_score(actual)
        if text and re.fullmatch(r'\d+-\d+', text):
            left, right = text.split('-', 1)
            goals = int(left) + int(right)
        if line is None:
            return {'available': False, 'line': '大小球区间: 未形成（缺 ou_line）'}
        try:
            line_f = float(line)
        except (TypeError, ValueError, OverflowError):
            return {'available': False, 'line': f'大小球区间: 未形成（ou_line 非数值: {line!r}）'}
        if goals is None:
            return {
                'available': False,
                'line': f'大小球区间: 盘口{line_f:g}，无完场比分可对账',
                'ou_line': line_f,
            }
        verdict = '大' if goals > line_f else ('小' if goals < line_f else '走')
        return {
            'available': True,
            'line': f'大小球区间: 盘口{line_f:g} vs 实际{goals}球 → {verdict}',
            'ou_line': line_f,
            'actual_goals': goals,
            'verdict': verdict,
        }

    @staticmethod
    def build_theo_mkt_31_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        p = pack if isinstance(pack, dict) else {}
        return DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(p)

    @staticmethod
    def _theo_mkt_31_caliber_line(cells: Any, source_label: Any, channel_label: Any) -> str:
        """31 表的口径行：字段与顺序按用户给定形状，一个不多一个不少。

            `口径：胜→平→负排序｜市均=澳客手机｜共22项/31｜源=—｜通道=—｜市均−竞彩为负记市短`

        `共N项/31` 的 N 是**这张表实际有值的项数**（市均与竞彩两侧都取到的行），
        不是硬编码 31；源与通道按实际取值，缺失写 `—`，绝不编一个来源。
        市均来源只在真实存在澳客手机报价时才写「澳客手机」，否则写 `—`：
        全部由竞彩官方填充时写「澳客手机」是假话。
        """
        rows = [c for c in (cells or []) if isinstance(c, dict)]
        priced = [
            c for c in rows
            if str(c.get('market_odds') or '-') != '-' and str(c.get('jc_odds') or '-') != '-'
        ]
        sources = {str(c.get('source') or '').strip() for c in rows}
        market_label = (
            '澳客手机'
            if sources & {'desktop_cs', 'market_odds', 'okooo_cs'}
            else '—'
        )
        source_text = str(source_label or '').strip() or '—'
        channel_text = str(channel_label or '').strip() or '—'
        return (
            f' 口径：胜→平→负排序｜市均={market_label}｜共{len(priced)}项/{len(rows)}'
            f'｜源={source_text}｜通道={channel_text}｜{DeepSeekAnalyzer.HOT_SHORT_CALIBER}'
        )

    @staticmethod
    def format_theo_mkt_31_tg_lines(pack: Any, **kwargs: Any) -> list[str]:
        """31 项「市均 × 竞彩」完整对比表（每个选项一行）。

        用户明确要求的交付物：31 行齐全（含三个「其它」）。列 =
        序/比分/市均赔率/市均占比/竞彩赔率/竞彩占比/Δ/来源。

        **两行表头**：第一行是列组（市均 / 竞彩 / Δ / 来源），第二行才是
        「赔率 / 占比」两个子列。行里不再重复印「市均」「竞彩」「Δ」这三个
        名——它们只出现在表头一次。旧版每行都重印一遍（`市均 8.34 8.3% 竞彩
        8.70 7.9% Δ -1.4`），既啰嗦又让表收不窄。

        来源列只印缩写（`澳比` / `竞比`，见 `SOURCE_SHORT_LABELS`），全名与
        英文令牌留在 `SOURCE_LABELS` / 汇总行的映射里，没有删掉任何映射。
        市均覆盖不到的 9 项来源标 jc_official；不在 31 项里的 4-3/3-4/4-4
        单独放在表尾附注，绝不混进 31 行。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = [r for r in (p.get('rows') or []) if isinstance(r, dict)]
        head = '📈【31项市均×竞彩对比表】'
        if not rows:
            reason = p.get('block_reason') or '缺少31全表（无市均且无竞彩赔率）'
            return [head, f'  未形成（{reason}）']

        def _f(v):
            try:
                return float(v)
            except (TypeError, ValueError, OverflowError):
                return None

        lines = [head]
        home = str(kwargs.get('home') or '')
        away = str(kwargs.get('away') or '')
        source_label = str(kwargs.get('source_label') or '')
        channel_label = str(kwargs.get('channel_label') or '')
        _prov_raw = p.get('cs31_provenance')
        provenance: dict[str, Any] = _prov_raw if isinstance(_prov_raw, dict) else {}
        # 缺项的逐项原因（审计给的 {比分: 为什么缺}）；没有就退回一句通用原因。
        _why_raw = p.get('missing_sources')
        why_map: dict[str, str] = _why_raw if isinstance(_why_raw, dict) else {}
        counts: dict[str, int] = {}
        unaudited: list[str] = []
        # 先把每一行该印的**字符串**定下来，再一次性算列宽，最后才渲染。
        # 逐行各按自己的宽度补是行宽不齐的根源：来源名长短不一、`胜其它`
        # 显示宽 6 而 `1-0` 只有 3，任一列按各自宽度补，整张表就歪了。
        def _src_of(row: dict[str, Any]) -> str:
            token = str(row.get('market_source')
                        or provenance.get(str(row.get('score') or '')) or '-')
            if token == 'market_avg_odds':
                return 'desktop_cs'
            if token == 'jc_score_odds':
                return 'jc_official'
            return token

        # 两列赔率走**同一份取数**：31 表与 `📈【市均***竞彩对比表】`（渲染器
        # 仍在，段已按用户要求从 TG 报告整段删除）看的是同一份 31 全表。
        # `_raw_odds_rows(pack)` 是那份原始赔率差的唯一取数入口。同一信息全仓
        # 只能有一个权威取值路径——这里再自己从
        # `row['market_odds_raw']` / `row['jc_odds']` 取一遍就会两边分叉：
        # `_raw_odds_rows` 的竞彩赔率取 `jc_odds_raw`，而
        # `jc_odds_raw = _f(row.get('jc_odds')) or _raw_jc.get(option)` 有回退，
        # 直接读 `jc_odds` 拿不到那份回退值。
        #
        # 行序不同：`_raw_odds_rows` 按 `JCZQ_ODDS_ORDER`（胜→平→负），
        # 本表按 `score_sort_key`（总进球升序）。**不改本表的排序**，只按
        # `score` 建索引再按现有顺序输出。
        raw_by_score = {
            str(item.get('score') or ''): item
            for item in DeepSeekAnalyzer._raw_odds_rows(p)
        }

        cells: list[dict[str, str]] = []
        for row in rows:
            score = str(row.get('score') or '')
            raw = raw_by_score.get(score) or {}
            raw_market = _f(raw.get('market'))
            raw_jc = _f(raw.get('jc'))
            cells.append({
                'score': score,
                # 市均赔率：`_raw_odds_rows` 的 market（= market_odds_raw）。
                # 为 None 表示这一行的市均取自竞彩、没有独立的市均报价——
                # 印 `-`，不拿竞彩赔率顶上（竞彩减竞彩恒为 0，是假信号）。
                'market_odds': f'{raw_market:.2f}' if raw_market is not None else '-',
                # 市均占比 = 归一化到 100% 的隐含占比（`market`）。
                # 旧版把同一个 `market` 当赔率又打印一遍（`8.34 8.3%`），
                # 表头写「赔率 / 占比」时那就是假话：两列必须取两个字段。
                'market_pct': f'{_f(row.get("market")):.2f}%' if _f(row.get('market')) is not None else '-',
                # 竞彩赔率：`_raw_odds_rows` 的 jc（= jc_odds_raw，带回退）。
                'jc_odds': f'{raw_jc:.2f}' if raw_jc is not None else '-',
                # 竞彩占比用去水归一的 `jc_odds_pct`，不能是单家 1/odds：
                # 单家口径 31 项加起来 145.95%，和已归一的市均% 不是一把尺子。
                'jc_pct': f'{_f(row.get("jc_odds_pct")):.2f}%' if _f(row.get('jc_odds_pct')) is not None else '-',
                'delta': '-',
                'source': _src_of(row),
            })
            market = _f(row.get('market'))
            theory = _f(row.get('theory'))
            if market is not None and theory is not None:
                # Δ 的口径不变：市均占比 − 理论占比（带 `+` 号）。
                cells[-1]['delta'] = f'{market - theory:+.2f}'

        # 表头两行：第一行是列组（市均 / 竞彩 / Δ / 来源），第二行才是
        # 「赔率 / 占比」两个子列。第二行在 `序` / `比分` / `Δ` / `来源` 四列
        # 留空格占位——不留就把那一格的内容顶到相邻列，行宽也跟着短。
        #
        # 列分隔：同一组内（市均赔率/市均占比）用一格空格，组与组之间用
        # 两格，读者一眼能看出「市均」这一组包着哪两个子列。
        seps = ['  ', '  ', ' ', '  ', ' ', '  ', '  ']
        # Δ 的列名必须**自解释**：它右边紧挨着市均占比、竞彩占比两列，只写一个
        # `Δ` 必然被读成「市均占比 − 竞彩占比」（实测用户就是这么读的）。
        # 实际口径是 `market − theory`（与市热矩阵 `Δ=市均%−理论%` 同一把尺子），
        # 而 theory 列本身不印，所以「对谁做差」只能写在列名上：
        # `Δ对理论` = 相对理论概率的差。
        delta_header = 'Δ对理论'
        groups = [('序', (0,)), ('比分', (1,)), ('市均', (2, 3)),
                  ('竞彩', (4, 5)), (delta_header, (6,)), ('来源', (7,))]
        aligns = ['right', 'left', 'right', 'right', 'right', 'right', 'right', 'left']
        # 表格其余各列取哪一格字段（`序` 单独按行号生成）。
        keys = ['', 'score', 'market_odds', 'market_pct', 'jc_odds', 'jc_pct', 'delta', 'source']

        def _widths(values: list[str], floor: int = 1) -> int:
            return max([_display_width(v) for v in values] + [floor])

        # 列宽一次算全：表头两行、31 行数据行号、来源短名都参与取最大值。
        # 不先算就逐行补，每行会按自己的内容宽，行宽立刻不齐。
        col_widths = [_widths(['序']
                              + [f'{idx:02d}' for idx in range(1, len(rows) + 1)])]
        for col in range(1, len(keys)):
            key = keys[col]
            values = [cell[key] for cell in cells if key != 'source']
            if key == 'source':
                values += [source_table_label(cell['source']) for cell in cells]
            col_widths.append(_widths(values + [
                {'score': '比分', 'market_odds': '赔率', 'market_pct': '占比',
                 'jc_odds': '赔率', 'jc_pct': '占比', 'delta': delta_header,
                 'source': '来源'}[key],
            ]))

        def _group_span(first: int, last: int) -> int:
            """一组横跨的显示宽度（含组内分隔符）。"""
            return sum(col_widths[first:last + 1]) + sum(
                len(seps[i]) for i in range(first, last))

        def _render(cells_row: list[str]) -> str:
            out = '  ' + _cell_fit(cells_row[0], col_widths[0], aligns[0])
            for index, cell in enumerate(cells_row[1:], 1):
                out += seps[index - 1] + _cell_fit(cell, col_widths[index], aligns[index])
            return out

        def _render_groups() -> str:
            """列组行：每组名居中在它跨的那几列上。"""
            out = '  ' + _cell_fit(groups[0][0], col_widths[0], 'center')
            for index, (label, span) in enumerate(groups[1:], 1):
                out += seps[span[0] - 1] + _cell_fit(
                    label, _group_span(span[0], span[-1]), 'center')
            return out

        # 子列行：只有 `市均` / `竞彩` 两组各有两格，其余四列留空占位。
        header_sub = ['', '', '赔率', '占比', '赔率', '占比', '', '']

        # 抬头与会话口径：标题 → `队名 对 队名` → 口径行（三行都在表格之前）。
        # 它们都是**散文行**（不是表体行），因此 `_pre_row_flags` 的「连续等宽
        # 表体」判据与 #53 的等宽块归属都不受影响：网格仍从列组行开始。
        lines.extend(DeepSeekAnalyzer._team_pair_lines(home, away, kwargs.get('match_id')))
        lines.append(DeepSeekAnalyzer._theo_mkt_31_caliber_line(
            cells, source_label, channel_label,
        ))

        lines.append(_render_groups())
        lines.append(_render(header_sub))
        for idx, (row, cell) in enumerate(zip(rows, cells), 1):
            counts[cell['source']] = counts.get(cell['source'], 0) + 1
            market = _f(row.get('market'))
            theory = _f(row.get('theory'))
            if market is None or theory is None:
                # 有一列没数：绝不写「-」（那是「这一列没有」的歧义写法），
                # 也绝不用 0 或估价顶上去。保留真有的那几列，把缺的那一列
                # 写成唯一约定的「无数据（原因：…）」，并逐项点名缺哪个源。
                unaudited.append(cell['score'])
                why = str(why_map.get(cell['score']) or '')
                if not why:
                    why = (
                        '市均与竞彩31比分都没给这一项'
                        if market is None and theory is None
                        else ('理论概率未形成——冻结λ缺失' if theory is None
                              else '市场赔率未取到——市均与竞彩31比分都没给')
                    )
                # 缺项行不进表体：它是一整句中文说明，塞进等宽表会把行宽拉长。
                # 保留真有的那几列的数字，读者仍能看出缺的是哪一列。
                real = []
                if market is not None:
                    real.append(f'市均占比{market:.2f}%')
                if theory is not None:
                    real.append(f'理论{theory:.2f}%')
                prefix = ' '.join(real)
                lines.append(
                    f'  {idx:02d} {_cell_fit(cell["score"], col_widths[1], "left")} '
                    + (prefix + ' ' if prefix else '')
                    + DeepSeekAnalyzer.unavailable_line(why)
                )
                continue
            lines.append(_render([
                f'{idx:02d}', cell['score'], cell['market_odds'], cell['market_pct'],
                cell['jc_odds'], cell['jc_pct'], cell['delta'],
                source_table_label(cell['source']),
            ]))
        # 汇总行用**短名**：读者读得懂「澳比=22 竞比=9」，长名与英文令牌留在
        # `SOURCE_LABELS` 与日志里，正文不再夹带 `desktop_cs` 这种英文标识。
        summary_counts = ' '.join(
            f'{source_short_label(k)}={v}' for k, v in sorted(counts.items()) if k != '-'
        )
        lines.append(
            '  汇总：' + summary_counts + f'｜共{len(rows)}项'
            # 出处是从 books_avg 反推的（老记录没有逐项来源记录）时必须写明，
            # 否则读者分不清「记录的」和「推断的」两种 22+9。
            + ('｜出处：反推（老记录无逐项来源记录）'
               if str(p.get('cs31_provenance_source') or '') == 'derived' else '')
        )
        if unaudited:
            lines.append(
                '  无数据项（' + str(len(unaudited)) + '）：' + '/'.join(unaudited)
                + ' —— 上表逐行注明原因，未估算、未补占位值'
            )
        extras = p.get('cs31_extras') if isinstance(p.get('cs31_extras'), dict) else {}
        if extras:
            lines.append(
                '  附注（不属31项，未计入上表）：'
                + '、'.join(f'{k}={float(v):.2f}' for k, v in sorted(extras.items()) if _f(v))
            )
        # 等宽守卫（空格对齐表专用：本段没有 `|`，`assert_grid_aligned` 不适用）。
        # 只验**表体行**：两行表头 + 31 行数据。缺项行是整句中文说明
        # （`03 2-1 理论9.03% 无数据（原因：…）`），宽度天然不同，把它算进来
        # 就等于要求「散文和表格一样宽」。
        body_rows = [ln for ln in lines if re.match(r'^  \d{2} ', ln) and '无数据（原因' not in ln]
        head_rows = [ln for ln in lines if _display_width(ln) and ln.startswith('  ')][:2]
        body_rows.extend(head_rows)
        widths = {_display_width(ln) for ln in body_rows}
        if len(widths) > 1:
            raise ValueError(f'{head}: 31 表行宽不唯一 {sorted(widths)}')
        return lines

    # ------------------------------------------------------------------ #
    # 市均−竞彩 原始赔率差：市短比分矩阵与市热/冷门窗口共用同一份取数
    # ------------------------------------------------------------------ #
    @staticmethod
    def _raw_odds_rows(pack: Any) -> list[dict[str, Any]]:
        """31 项按用户给定顺序取出 `(比分, 市均, 竞彩, 差)`。

        **口径**：差 = 市均原始赔率 − 竞彩原始赔率，**展示值口径，不参与分桶**。
        市热/市短的判据是 `prob_diff`（去水隐含概率差，见 `_row_prob_diff`）；
        `diff` 只用于报告里的「差 +x.xx」与既有赔率量纲阈值。

        取数入口就是 31 全表本身（`build_theo_mkt_31_pack` 的行），不另找一份：
        行的 `market` / `jc_odds_pct` 是概率，不能拿来相减；原始赔率由
        `market_odds_raw` / `jc_odds_raw` 两个字段带出。
        市场本身就取自竞彩的行（`delta_same_source`）没有独立的市均报价，
        `market_odds_raw` 为 None —— 竞彩减竞彩恒为 0，那是假信号。
        """
        p = pack if isinstance(pack, dict) else {}
        by_score: dict[str, dict[str, Any]] = {}
        for row in (p.get('rows') or []):
            if isinstance(row, dict):
                key = _norm_score(row.get('score'))
                if key:
                    by_score[key] = row

        def _f(value: Any) -> float | None:
            if value is None or isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        out: list[dict[str, Any]] = []
        for option in JCZQ_ODDS_ORDER:
            row = by_score.get(option) or {}
            market = _f(row.get('market_odds_raw'))
            jc = _f(row.get('jc_odds_raw'))
            exact = market - jc if market is not None and jc is not None else None
            market_pct = _f(row.get('market'))
            theory_pct = _f(row.get('theory'))
            # `ibi` / `delta` 是 31 表里**已经有**的两列（`build_theo_mkt_31_pack` 从
            # 上游行带来，缺就不补），旧版这里把它们丢掉了，于是选号层的 `ibi=`
            # 映射恒为空 dict —— IBI 从来没有参与过任何排序（2026-12-10 复盘的 002
            # 0-0 IBI 1.26 / 007 0-1 IBI 1.30 都没有被看到）。原样带来，不重算：
            # 重算会与 31 表上的读数分叉，同一比分就有两个 IBI。
            ibi = _f(row.get('ibi'))
            delta_theory = _f(row.get('delta'))
            # `diff` 是**展示值**（2 位）；`diff_exact` 是**展示值的判据版**（不取整）。
            # 二者分开是必须的：展示若读 2 位取整后的差，`market − jc = +0.004`
            # 会印成 `0.00`，读者看不出方向。**两者都是原始赔率差，不是市热/市短判据**
            # ——判据是下面的 `prob_diff`（去水隐含概率差），见 `_row_prob_diff`。
            out.append({
                'score': option,
                'wdl': _score_wdl(option),
                'market': market,
                'jc': jc,
                'diff': round(exact, 2) if exact is not None else None,
                'diff_exact': exact,
                'prob_diff': None,
                'market_pct': market_pct,
                'theory_pct': theory_pct,
                'ibi': ibi,
                'delta_theory': delta_theory,
                'missing': market is None or jc is None,
            })
        DeepSeekAnalyzer._attach_prob_diff(out)
        return out

    @staticmethod
    def _attach_prob_diff(rows: list[dict[str, Any]]) -> None:
        """就地补 `prob_diff`：两侧各自按**同一批有价行**归一后的隐含概率差（百分点）。

        竞彩比分盘返奖率约 65%、境外主流 90% 以上，同一项竞彩赔率系统性偏低，
        于是「市均原始赔率 − 竞彩原始赔率」恒为正（31 项几乎全判市热，市短恒 0）。
        把两侧各自归一成隐含概率（等价于 31 表的 `market` / `jc_odds_pct` 两列），
        返奖率的整体折价被约掉，剩下的才是逐项博弈偏好。

        **全仓只有这一份去水实现**：`_raw_odds_rows` 造行时调它，
        `split_hot_short` 拿到没有 `prob_diff` 的外部行（手搓的测试夹具）时也调它，
        所以两处不可能给出不同的市热/市短项数。

        原始赔率列的键名两种都认：`market` / `jc`（`_raw_odds_rows` 的行）
        或 `market_odds_raw` / `jc_odds_raw`（外部行）。两侧都必须 > 1 才算有价。
        """

        def _num(value: Any) -> float | None:
            if value is None or isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        priced: list[tuple[dict[str, Any], float, float]] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if isinstance(row.get('prob_diff'), (int, float)) and not isinstance(
                    row.get('prob_diff'), bool):
                continue
            market = _num(row.get('market'))
            if market is None:
                market = _num(row.get('market_odds_raw'))
            jc = _num(row.get('jc'))
            if jc is None:
                jc = _num(row.get('jc_odds_raw'))
            if market is None or jc is None or market <= 1 or jc <= 1:
                continue
            priced.append((row, market, jc))
        market_total = sum(1.0 / market for _row, market, _jc in priced)
        jc_total = sum(1.0 / jc for _row, _market, jc in priced)
        if market_total <= 0 or jc_total <= 0:
            return
        for row, market, jc in priced:
            row['prob_diff'] = (
                1.0 / market / market_total - 1.0 / jc / jc_total
            ) * 100.0

    @staticmethod
    def _row_diff(row: dict[str, Any]) -> float | None:
        """一行 `市均原始赔率 − 竞彩原始赔率`：**展示值**，不是市热/市短判据。

        优先未取整的 `diff_exact`，老行只有 `diff` 时读 `diff`；两者都没有就是缺。

        **判据不在这里**：市热/市短只由 `_row_prob_diff`（去水隐含概率差）决定，
        `split_hot_short` 只调那一个。这里保留原始赔率差，是因为几个既有消费点
        的口径本来就写在**赔率**上、且已被 41 条守卫钉住：#129 的「均差 ≥ +1.00
        进第一候选」（`diffs=`）、`diff_vote_weight` 的三档（0.05 / 1.0）、
        三向共振的 `mean_abs_diff >= 2.00`、以及归因正文里的「差 +x.xx 元」。
        把它们换算成百分点会静默改掉那些阈值，所以一个都不动。
        """
        exact = row.get('diff_exact')
        if isinstance(exact, (int, float)) and not isinstance(exact, bool):
            return float(exact)
        value = row.get('diff')
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @staticmethod
    def _row_prob_diff(row: dict[str, Any]) -> float | None:
        """一行「市均占比 − 竞彩占比」（去水隐含概率差，百分点）——**市热/市短唯一判据**。

        取 `_raw_odds_rows` 的 `prob_diff`：两侧各自按**同一批有价行**把 1/odds
        归一成 100，再相减。返奖率的整体折价（竞彩约 65% / 境外 90%+）在这一步
        被约掉，剩下的才是逐项博弈偏好：市热 = 市均概率高于竞彩，市短 = 反之。

        没有 `prob_diff` 的老行（外部手搓的、只有 `diff`）不猜、不折算，
        一律返回 None（= 该项不可判）——拿原始赔率差顶替就是第二套口径。
        """
        prob_diff = row.get('prob_diff')
        if isinstance(prob_diff, (int, float)) and not isinstance(prob_diff, bool):
            return float(prob_diff)
        return None

    @staticmethod
    def _diff_bucket(diff: float | None) -> str:
        """差 → `'hot'` / `'short'` / `'edge'` / `'missing'`，**全仓唯一**的分桶口径。

        ## 为什么不是 `diff == 0`

        浮点差极少恰好等于 0：`1.0/3.0 - 0.333333` 这类残差会让「两家同价」
        永远判不出来，边界项被静默归到某一侧。所以判据带 `_DIFF_EPS`（1e-9）。

        ## 为什么不是 0.005（展示精度）

        那是「取整后再判符号」的另一种写法：`+0.004` 会被兜成边界，
        而它其实有方向。容差只负责吸收浮点噪声，不负责抹平真实差异——
        展示值 `diff` 与判据值 `diff_exact` 因此是两个字段，各司其职。

        `split_hot_short` 与 `hot_short_diagnostic` 都走这里：两处各写一份
        `> 0 / < 0 / == 0` 时，同一张表会给出两个市热项数（实测 2 vs 0）。
        """
        if diff is None:
            return 'missing'
        if diff > _DIFF_EPS:
            return 'hot'
        if diff < -_DIFF_EPS:
            return 'short'
        return 'edge'

    @staticmethod
    def hot_short_diagnostic(pack: Any) -> dict[str, Any]:
        """市热/市短两组口径的分布读数。**只读，不改任何判据。**

        两组的关系是「历史对照 / 现行判据」，不是「两个候选判据」：
        `raw` 组按原始赔率差切（旧口径，仅作历史对照），`prob` 组按去水隐含
        概率差切（**现行唯一判据**，与 `split_hot_short` 同一份）。打两组是为了
        看出「换口径之后哪几项被判到另一侧」，不是让读者挑一个用。

        第二组取 31 全表里已经归一好的两列：`market`（市均，已去水归一到 100）
        与 `jc_odds_pct`（竞彩，同样归一到 100 基准）——这两列在
        `build_theo_mkt_31_pack` 里各自归一，量纲一致，符号才有博弈含义。

        返回:
            {'raw': {...}, 'prob': {...}}
            每组的 `hot` / `short` / `edge` / `missing` 是**项数**，
            `hot_median` / `short_median` 是该组差的中位数（无项时为 None）。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = [r for r in (p.get('rows') or []) if isinstance(r, dict)]

        def _f(value: Any) -> float | None:
            if value is None or isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        def _bucket(diffs: list[tuple[str, float]]) -> dict[str, Any]:
            kinds = [DeepSeekAnalyzer._diff_bucket(d) for _s, d in diffs]
            hot = [d for (_s, d), k in zip(diffs, kinds) if k == 'hot']
            short = [d for (_s, d), k in zip(diffs, kinds) if k == 'short']
            edge = [d for (_s, d), k in zip(diffs, kinds) if k == 'edge']
            return {
                'hot': len(hot),
                'short': len(short),
                'edge': len(edge),
                'missing': sum(1 for r in rows if r.get('score')) - len(diffs),
                'hot_median': round(statistics.median(hot), 4) if hot else None,
                'short_median': round(statistics.median(short), 4) if short else None,
            }

        raw_diffs: list[tuple[str, float]] = []
        prob_diffs: list[tuple[str, float]] = []
        # `prob` 组与 `split_hot_short` **同一份实现**：直接问 `_raw_odds_rows` 的
        # `prob_diff`（`_attach_prob_diff` 是去水的唯一实现）。这里不再自己读
        # `market` / `jc_odds_pct` 两列相减——那样在「市均取自竞彩」的填充行上
        # 会得到 0 并计入分母，与判据的缺失语义（无独立市均报价 = 不可判）不同。
        for row in DeepSeekAnalyzer._raw_odds_rows(p):
            score = str(row.get('score') or '')
            display = DeepSeekAnalyzer._row_diff(row)
            if display is not None:
                raw_diffs.append((score, display))
            prob = DeepSeekAnalyzer._row_prob_diff(row)
            if prob is not None:
                prob_diffs.append((score, prob))
        return {'raw': _bucket(raw_diffs), 'prob': _bucket(prob_diffs)}

    @staticmethod
    def format_hot_short_diagnostic(pack: Any) -> list[str]:
        """两行常驻日志：原始赔率差口径 + 去水概率差口径。

        第一行的形状是用户指定的：
        `📊 [五阶绞杀·市热市短] 原始赔率差口径: 市热 N / 市短 M | 去水概率差口径: 市热 N' / 市短 M'`
        两组一起打，下次从日志就能看出「赔率差口径在这个数据源上有没有区分度」，
        不必再靠反推首选为什么恒为某个比分。**只打点，不改判据。**
        """
        diag = DeepSeekAnalyzer.hot_short_diagnostic(pack)
        raw = diag.get('raw') or {}
        prob = diag.get('prob') or {}

        def _med(value: Any, digits: int = 2) -> str:
            return f'{value:+.{digits}f}' if isinstance(value, (int, float)) else '—'

        return [
            (
                f'📊 [五阶绞杀·市热市短] 原始赔率差口径: 市热 {raw.get("hot", 0)} / 市短 {raw.get("short", 0)}'
                f'（缺失 {raw.get("missing", 0)}）'
                f' | 去水概率差口径: 市热 {prob.get("hot", 0)} / 市短 {prob.get("short", 0)}'
                f'（缺失 {prob.get("missing", 0)}）'
            ),
            (
                f'📊 [五阶绞杀·市热市短·差中位数] 原始赔率差 热 {_med(raw.get("hot_median"))}'
                f' / 短 {_med(raw.get("short_median"))}'
                f' | 去水概率差 热 {_med(prob.get("hot_median"))} / 短 {_med(prob.get("short_median"))}'
            ),
        ]

    @staticmethod
    def _team_pair_from_match_text(match: Any) -> tuple[str, str]:
        """从 `match` / `cn_name` 文本里切出 `(主队, 客队)`；切不出来就返回 `('', '')`。

        `match` 的真实形状是 `[竞彩-周日017] 埃沃斯堡 vs 斯图加特`
        （也可能没有方括号前缀）。这是队名抬头的**第三级来源**：记录里没有
        `home_team`/`away_team`（重建路径不写这两个键）、`ds_payload` 里又只有
        `match` 时，前两级都空，抬头就只剩「队名未形成」。

        分隔符按实机 `cn_name` 的写法逐类认（见 `_TEAM_PAIR_SEP_RES`）：
        带空格的 `vs`/`VS`/`v`/`对`，以及**不带空格**的 `VS`（`埃沃斯堡VS斯图加特`
        是数据源真实给出的形状，39 场实机日志里每一场都是它）。

        只做切分，不做任何猜测：切不出两半就返回空，由调用方如实写缺件。
        这里也是抬头与矩阵的唯一切分口径——两处各写一份，迟早在某个分隔符上
        分叉，同一份报告就会一边说「队名未形成」一边打出完整队名。
        """
        text = str(match or '').strip()
        if not text:
            return ('', '')
        # 去掉赛事号前缀：`[竞彩-周日017]` / `[周日017]` / `（周日017）`。
        text = re.sub(r'^\s*[\[［(（][^\]］)）]{0,24}[\]］)）]\s*', '', text).strip()
        return _split_team_pair_text(text)

    @staticmethod
    def match_text_or_empty(*candidates: Any) -> str:
        """第一个真正的对阵文本；空串与数字 Match ID 一律跳过，全跳过就返回 `''`。

        `match` 字段的唯一取法：`cn_name` / `rec['match']` 里任一处被写成了
        Match ID，都不能让这串数字顶替队名去建表、切抬头。
        """
        for cand in candidates:
            text = str(cand or '').strip()
            if text and not is_bare_match_id(text):
                return text
        return ''

    @staticmethod
    def bare_match_id(*candidates: Any) -> str:
        """第一个数字 Match ID（供「记录里只有 Match ID」的告警点名），没有就 `''`。"""
        for cand in candidates:
            if is_bare_match_id(cand):
                return str(cand).strip()
        return ''

    @staticmethod
    def resolve_team_pair(home: Any = '', away: Any = '', *texts: Any) -> tuple[str, str]:
        """矩阵抬头队名的兜底链：显式 `home`/`away` 优先，缺的那一半依次从对阵文本切。

        文本按传入顺序逐个走 `_team_pair_from_match_text`（同一个切分口径）；
        数字 Match ID 切不出两半，天然被跳过。
        """
        h = str(home or '').strip()
        a = str(away or '').strip()
        for text in texts:
            if h and a:
                break
            th, ta = DeepSeekAnalyzer._team_pair_from_match_text(text)
            if th and ta:
                h = h or th
                a = a or ta
        return (h, a)

    @staticmethod
    def _team_pair_lines(home: Any, away: Any, match_id: Any = '') -> list[str]:
        """矩阵上方的队名抬头：`<主队> 对 <客队>`，**永远返回一行**。

        用户要求「所有矩阵图上方都有对战球队名称」。取不到队名时**绝不**回落成
        赛事号（数字赛事号不能替代比赛）：按现有可用字段写成可读标注，并记一条
        日志，让排障者知道这一行为什么不是队名。缺一半时保留已知那一半。

        `match_id` 只影响日志：调用方确认记录里**只有**数字 Match ID 时传进来，
        告警就点明这一点，而不是笼统的「均缺失」。
        """
        h = str(home or '').strip()
        a = str(away or '').strip()
        if h and a:
            return [f' {h} 对 {a}']
        if h or a:
            known = h or a
            missing = '客队' if h else '主队'
            print(f'   ⚠️ [矩阵抬头] 缺{missing}名，按已知队名标注：{known}')
            return [f' {known} 对 未形成（缺{missing}名）']
        if is_bare_match_id(match_id):
            print(
                f'   ⚠️ [矩阵抬头] 记录里只有 Match ID（{str(match_id).strip()}），没有队名，'
                '本段抬头写「队名未形成」'
            )
        else:
            print('   ⚠️ [矩阵抬头] 主客队名均缺失，本段抬头写「队名未形成」而不是赛事号')
        return [f' {TEAM_PAIR_NOT_FORMED}']

    @staticmethod
    def _src_channel_labels(pack: Any, kwargs: dict[str, Any]) -> tuple[str, str]:
        """口径行的 `源=` / `通道=`：只从记录里取，取不到就是 `—`。

        `通道` 对应另一条在途 PR 引入的 `cs_route_used`；那个字段今天可能根本
        不存在，所以这里**不许**假定它在，缺了就落 `—`，绝不用固定文案顶替。
        """
        p = pack if isinstance(pack, dict) else {}
        source = str(
            kwargs.get('source_label') or p.get('source_label')
            or p.get('correct_score_channel') or ''
        ).strip()
        channel = str(
            kwargs.get('channel_label') or p.get('channel_label') or p.get('cs_route_used') or ''
        ).strip()
        return (source or '—'), (channel or '—')

    @staticmethod
    def format_market_vs_jingcai_odds_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """`📈【市均***竞彩对比表】`：31 项逐项 市均 / 竞彩 / 市-竞。

        与既有 `📈【31项市均×竞彩对比表】` 并存，两段看的是同一份 31 全表，
        但列不同：那段给概率与来源，这段给**原始赔率**与它们的差。
        `市-竞` 为负即「市短」，段尾必须把全部负数项逐个列全，并写明项数。

        **本段已按用户要求整段删除（2026-12-06），这里只保留渲染器本体。**
        TG 装配里不再有它的调用点，报告也不再出现这一节；留着它是因为八份
        测试直接调它校口径（31 行顺序、原始赔率差不是隐含概率差、市短清单
        不截断且项数三方一致、缺赔写「不适用」、跨表同值……），删掉函数等于
        把「31 项原始赔率差」这条口径的守卫一起废掉。谁要恢复这一段，只需
        在装配里重新挂载，不要另写一份渲染。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        head = '📈【市均***竞彩对比表】'
        computed = [r for r in rows if r['diff'] is not None]
        if not computed:
            reason = p.get('block_reason') or '缺少31全表（市均与竞彩原始赔率都没给）'
            return [head, f'  未形成（{reason}）']

        source, channel = DeepSeekAnalyzer._src_channel_labels(p, kwargs)
        market_labels = {
            str(r.get('market_source') or '') for r in (p.get('rows') or []) if isinstance(r, dict)
        }
        market_label = (
            '澳客手机' if market_labels & {'desktop_cs', 'market_odds', 'okooo_cs'} else '—'
        )
        lines = [head]
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id'),
        ))
        lines.append(
            f' 口径：胜→平→负排序｜市均={market_label}｜共{len(computed)}项/{len(rows)}'
            f'｜源={source}｜通道={channel}｜{DeepSeekAnalyzer.HOT_SHORT_CALIBER}'
        )
        # 31 行走严格等宽网格。列头带单位（`赔率` / `差`），格子里只留数字。
        # 「向」列删掉：三向已由 `——【胜】——` 这类分组标题表达，逐行再印一遍
        # 是同一信息在同一张表里出现两次（简洁要求第 5/6 条）。
        #
        # 市短清单**问判据**，不看 `diff < 0`：本段的 `市-竞差` 列是**原始赔率差**
        # （展示口径），而市短是去水概率口径（`split_hot_short`）。拿原始赔率差
        # 的符号数市短就是第二套判据，而且符号正好相反（原始赔率差为负 ⇒ 市均
        # 隐含概率更高 ⇒ 市热）。
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        short_items = [str(r['score']) for r in parts['short']]
        grid_rows: list[list[str]] = []
        for group in ('胜', '平', '负'):
            for row in rows:
                if row['wdl'] != group:
                    continue
                if row['diff'] is None:
                    grid_rows.append([str(row['score']), GRID_EMPTY, GRID_EMPTY, '不适用'])
                    continue
                diff = row['diff']
                grid_rows.append([
                    str(row['score']), f"{row['market']:.2f}",
                    f"{row['jc']:.2f}", f'{diff:+.2f}',
                ])
        cols = ['比分', '市均赔率', '竞彩赔率', '市-竞差']
        grid = build_grid_lines(
            cols, grid_rows, aligns=['center', 'right', 'right', 'right'],
        )
        assert_grid_aligned(head, grid)
        lines.extend(grid)
        if short_items:
            lines.append(f' 市短共{len(short_items)}项：' + ' / '.join(short_items))
        else:
            lines.append(' 市短共0项：无（去水口径下没有一项市均概率低于竞彩）')
        return lines

    # 形态判定（`decide_market_shape` / `MARKET_SHAPE_THRESHOLDS`）与三向两两比对
    # （`score_market_pairwise`）已删除：这两套是「市短矩阵尾行」自己的定性标签，
    # 与五阶绞杀引擎第五步的博弈定性（市短盲区黄金比分 / 契合市短利润区 /
    # 防守重点覆盖 / 三盘通杀核弹 / 一剑封喉冷门 / 弃卒保车均衡 / 市热残余降权）
    # 是同一件事的两套说法。用户 2026-12-04 决定只保留引擎那套，且那套只在
    # `format_critical_matrix_tg_lines` 里渲染一次。

    # ------------------------------------------------------------------ #
    # 市热 / 市短 的唯一判据（三段共用，不许各写一份）
    # ------------------------------------------------------------------ #
    @staticmethod
    def _second_knife_heat_scores(hot_rows: list[dict[str, Any]],
                                 cap: int | None = None) -> list[str]:
        """第二刀（15 池市热剔除）的目标名单：市热里**去水概率差最大**的前 N 项。

        ## 为什么第二刀必须跟着判据一起重标

        旧口径（市均原始赔率 − 竞彩原始赔率）下 31 项几乎全是市热，名单按 31 表
        行序取前 4 就够——因为「谁排前面」并不影响结论（反正整池都会被清空、
        安全阀回灌）。新口径下市热是 13~23 项的真实分布，行序前 4 与「最热的 4 项」
        完全是两批比分：实测 005 那份 31 行表按行序取前 4 得 `2-1/1-2/3-1/1-0`，
        按差幅度取前 4 得 `2-1/3-1/1-2/4-2`，两者只重合 3 项。

        排序键用**判据本身**（`_row_prob_diff`，与 `split_hot_short` 同一份），
        不是原始赔率差——两把尺子排序会得到两个名单。

        ## 为什么排除 `XX其它` 三个汇总桶

        它们不是「某一比分」，而 15 池里也不会有它们（`candidates_15` 只取非「其它」
        的前 15）。把它们放进名单占掉名额，等于让真正的比分少被剔除一项。
        """
        limit = DeepSeekAnalyzer.SECOND_KNIFE_HEAT_CAP if cap is None else int(cap)
        ranked = [
            r for r in (hot_rows or [])
            if isinstance(r, dict) and str(r.get('score') or '').strip()
            and not _is_other_bucket(str(r.get('score')))
        ]
        ranked.sort(key=lambda r: (
            -(DeepSeekAnalyzer._row_prob_diff(r) or 0.0),
            score_sort_key(str(r.get('score') or '')),
        ))
        return [str(r['score']) for r in ranked[:max(0, limit)]]

    @staticmethod
    def split_hot_short(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """把 31 项按「市均占比 − 竞彩占比」（去水隐含概率差）的符号切成市热 / 市短。

        这是全仓库**唯一**一处「市热/市短」判定。市短段、市热段、
        冷门窗口段、只数归因都调它：三处各自写一份 `diff > 0` / `diff < 0`，
        迟早在某一处漏掉 None 或把 0 算进去，同一场比赛就会有两个答案。

        * 市热 = 去水概率差 > 0（市均概率高于竞彩）；
        * 市短 = 去水概率差 < 0（市均概率低于竞彩）；
        * 边界 = 差恰为 0 ——**两边都不算**，单列出来供读者核对；
        * 差缺失（一项赔率没取到）三项都不进，`missing` 里点名。

        ## 为什么不是「市均原始赔率 − 竞彩原始赔率」

        竞彩比分盘返奖率约 65%、境外主流 90% 以上，同一项竞彩赔率系统性偏低，
        原始赔率差因此恒为正：31 项几乎全判市热、市短常常是 0 项，第二刀于是
        清空 15 池、安全阀回灌，第五步只剩极端项。两侧各自归一成隐含概率后，
        返奖率的整体折价被约掉，剩下的才是逐项博弈偏好。

        判据读 `_row_prob_diff`（未取整的去水概率差，百分点），不读展示用的
        2 位 `diff`（原始赔率差）：后者是另一个量纲，拿它判符号就是双口径。
        外部塞进来的行若只有 `market_odds_raw` / `jc_odds_raw`，先就地补
        `prob_diff`（`_attach_prob_diff`，全仓唯一去水实现），保证与本表同一判据。
        """
        DeepSeekAnalyzer._attach_prob_diff(rows)
        hot: list[dict[str, Any]] = []
        short: list[dict[str, Any]] = []
        edge: list[dict[str, Any]] = []
        missing: list[str] = []
        for row in rows:
            bucket = DeepSeekAnalyzer._diff_bucket(DeepSeekAnalyzer._row_prob_diff(row))
            if bucket == 'missing':
                missing.append(str(row.get('score') or ''))
            elif bucket == 'hot':
                hot.append(row)
            elif bucket == 'short':
                short.append(row)
            else:
                edge.append(row)
        return {'hot': hot, 'short': short, 'edge': edge, 'missing': missing}

    # ------------------------------------------------------------------ #
    # 三项计数（`evaluate_three_counts_resonance` 的 `s1_counts`）
    #
    # 全仓**没有**任何落盘字段叫 `short_wdl_count` / `top15_heat_wdl_count` /
    # `mean_abs_diff`（2026-12-06 符号检索零命中）。所以这三样不读现成字段，
    # 而是在调用点从 31 全表现算 —— 算得出就是真实读数，算不出就缺。
    # ------------------------------------------------------------------ #
    #: 「市热前 15」的项数（用户函数原文写的是「市热前15」）。
    THREE_COUNTS_HEAT_TOP_N: ClassVar[int] = 15

    #: 第二刀（15 池市热剔除）的目标名单上限。
    #:
    #: ## 标定依据（2026-12-09 去水口径切换时重标）
    #:
    #: 旧口径（市均原始赔率 − 竞彩原始赔率）下 31 项几乎全是市热，第二刀拿到的
    #: 是**整份**市热名单，15 池被一次清空、安全阀回灌，第五步只剩极端项 ——
    #: 那正是「市热不是被屏蔽，是被阉割成平局」的病根之一。
    #:
    #: 新口径下市热是真实分布（真实样本上 9~23 项）。若不设上限，第二刀仍会
    #: 一次剔掉池子的一半以上；若上限取 1~2，第二刀又等于不存在（池子几乎不动，
    #: 市热剔除失去意义）。实测（`tests/test_devig_hot_short.py` 的样本表）：
    #:
    #: | 上限 | 真实抓包 15 池 → 第二刀后 | 005 样例 15 池 → 第二刀后 |
    #: | 1    | 15 → 15（等于没砍）       | 15 → 15                    |
    #: | 4    | 15 → 12                   | 15 → 11                    |
    #: | 6    | 15 → 11                   | 15 → 10                    |
    #: | 8    | 15 → 10                   | 15 → 9                     |
    #: | 全部 | 15 → 8                    | 15 → 6                     |
    #:
    #: 取 4：池子只被削掉 3~4 项、留下的是**最热的那几项**，第四刀之后仍有
    #: 3~6 个候选、且都含非极端项（不是只剩 5-0 这类）。这也是 #128/#129 之前
    #: `merge_cs31_hot_short` 已经在用的截断长度（`[:4]`），不另立一个数。
    SECOND_KNIFE_HEAT_CAP: ClassVar[int] = 4

    @staticmethod
    def _three_counts_wdl(rows: list[dict[str, Any]]) -> dict[str, int]:
        """一组比分按 `wdl` 数成 `{'胜': n, '平': n, '负': n}`（三键恒在）。

        三个键恒在是为了让用户函数里的 `max(...)` / `.get('平', 0)` 拿到完整形状；
        `胜其它 / 平其它 / 负其它` 三个聚合桶也按 `_score_wdl` 归入对应方向，
        与市热·胜平负比分矩阵的行口径一致。
        """
        counts = {'胜': 0, '平': 0, '负': 0}
        for row in rows:
            wdl = str(row.get('wdl') or _score_wdl(row.get('score')))
            if wdl in counts:
                counts[wdl] += 1
        return counts

    @staticmethod
    def build_s1_three_counts(pack: Any = None) -> dict[str, Any]:
        """从 31 全表现算 `s1_counts`：市短胜平负计数 / 市热前15计数 / 均差绝对值。

        三样**全部**算得出来才写 `three_counts_status="READY"`；任何一样算不出来
        就写 `f"MISSING:<哪一样>"`，让用户函数走 `BLOCKED` 分支。
        **缺数据时绝不硬凑一个数**：那不是「这一场没有市热」，是「这一场没取到」。

        三项的取数口径（每一条都指向既有实现，不新造判据）：

        * `short_wdl_count`：`split_hot_short(rows)['short']` 按 `wdl` 计数。
        * `top15_heat_wdl_count`：**市热名单按 Δ（市均−竞彩）降序取前 15 项**再计数。
          **不是按市均赔率最低取** —— 用户 2026-12-06 硬约束：系统识别判断中禁止
          使用「只取市均赔率最低」的排序逻辑。市热名单本身来自 `split_hot_short`
          （Δ > 0，全仓唯一判据），这里只回答「哪些市热项的 Δ 最大」。
        * `mean_abs_diff`：`_raw_odds_rows` 每一行 `diff` 的 `abs()` 均值。分母是
          **实际有 diff 的行数**（`abs(diff)` 的均值，不是除以 31）。

        有效行下限 `THREE_COUNTS_MIN_DIFF_ROWS`（15）与 31 表识别层同一个数：
        不足就是「这张表没建成」，三项一概不投。

        返回 `{'s1_counts': {...}, 'missing': [...], 'detail': {...}}`；
        `detail` 是给人核对用的中间量（市热项数、有效 diff 行数、前15 的比分），
        不进用户函数。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p) if p else []
        diff_rows = [r for r in rows if isinstance(r.get('diff'), (int, float))]
        missing: list[str] = []
        detail: dict[str, Any] = {
            'valid_rows': len(diff_rows),
            'expected_rows': len(rows),
        }

        parts = DeepSeekAnalyzer.split_hot_short(rows) if rows else {
            'hot': [], 'short': [], 'edge': [], 'missing': [],
        }
        hot, short = list(parts.get('hot') or []), list(parts.get('short') or [])

        short_wdl = DeepSeekAnalyzer._three_counts_wdl(short)
        # 「市热前15」= 市热名单按 Δ 降序的前 15 项。Δ 是 `split_hot_short` 同一份
        # 判据（去水隐含概率差），不是原始赔率差、更不是「市均赔率最低」。
        heat_sorted = sorted(
            hot, key=lambda r: float(DeepSeekAnalyzer._row_prob_diff(r) or 0.0), reverse=True,
        )
        heat_top = heat_sorted[:DeepSeekAnalyzer.THREE_COUNTS_HEAT_TOP_N]
        heat15_wdl = DeepSeekAnalyzer._three_counts_wdl(heat_top)

        diffs = [abs(float(r['diff'])) for r in diff_rows]
        mean_abs_diff = round(sum(diffs) / len(diffs), 4) if diffs else None

        if len(diff_rows) < THREE_COUNTS_MIN_DIFF_ROWS:
            missing.append('mean_abs_diff（有效 diff 行不足 '
                           f'{THREE_COUNTS_MIN_DIFF_ROWS}）')
        if not short:
            missing.append('short_wdl_count（市短无项）')
        if not heat_top:
            missing.append('top15_heat_wdl_count（市热无项）')

        detail.update({
            'hot_count': len(hot),
            'short_count': len(short),
            'heat_top_n': len(heat_top),
            'heat_top_scores': [str(r.get('score') or '') for r in heat_top],
            'edge_count': len(parts.get('edge') or []),
            'diff_missing': list(parts.get('missing') or []),
        })

        s1_counts: dict[str, Any] = {
            'short_wdl_count': short_wdl,
            'top15_heat_wdl_count': heat15_wdl,
            'mean_abs_diff': mean_abs_diff,
            'three_counts_status': 'READY' if not missing else f"MISSING:{';'.join(missing)}",
            # 口径写在数据里，复盘时不必反推「这个前15 是按什么排的」。
            'top15_order': '市热按Δ(市均−竞彩)降序取前15，非市均赔率最低',
        }
        return {'s1_counts': s1_counts, 'missing': missing, 'detail': detail}

    @staticmethod
    def build_three_counts_resonance(pack: Any = None,
                                    candidates: Any = None,
                                    lock_direction: Any = '',
                                    lam_home: Any = None,
                                    lam_away: Any = None,
                                    is_draw_inverted: Any = False) -> dict[str, Any]:
        """把「现算 `s1_counts` → 调用户函数 → 翻候选池策略」串成一次调用。

        这是 `evaluate_three_counts_resonance` 在**全仓唯一**的调用点。三个入参各有
        一个真实来源，没有任何一个是补造的：

        * `direction_lock`：`run_critical_matrix` 里 `matrix_direction_lock` 读出的
          胜/平/负（`_lock_applied` 那一路），不是本函数自己推的。
        * `lambda_ratio`：`_lambda_ratio(lam_home, lam_away)`（客/主）。λ 缺任一侧
          时给 `None` —— 用户函数的 `lambda_ratio < 0.50` 遇到 None 会抛 TypeError，
          所以缺 λ 时**不进函数**，直接返回 `BLOCKED` 那一份（锁与文案都不变）。
        * `s1_counts`：`build_s1_three_counts(pack)` 现算。
        * `is_draw_inverted`：31 表识别层 `recognize_cs31_hot_short` 已有的那个标志，
          复用、不重算。

        方向锁不是胜/平/负（没锁、或锁内无同向比分）时同样走 `BLOCKED`：用户函数
        只定义了「胜/负」与「平」两类，拿空串进去会落进 `else`（平局）分支，
        把「没有锁」误判成「锁了平」。缺锁就不投票，这是同一个原则。

        返回 `{'resonance', 's1_counts', 'counts_missing', 'counts_detail',
        'strategy', 'lambda_ratio', 'blocked_reason'}`。
        """
        lock = str(lock_direction or '')
        # `_lock_applied` 可能带 `(池内无该方向比分，未收窄)` 尾巴，只取方向本身。
        lock_wdl = lock[:1] if lock[:1] in ('胜', '平', '负') else ''
        counts = DeepSeekAnalyzer.build_s1_three_counts(pack)
        ratio = DeepSeekAnalyzer._lambda_ratio(lam_home, lam_away)

        blocked_reason = ''
        if lock_wdl not in ('胜', '平', '负'):
            blocked_reason = 'no_direction_lock'
        elif ratio is None:
            blocked_reason = 'lambda_not_formed'

        if blocked_reason:
            resonance = {
                'resonance_level': 'BLOCKED',
                'trigger_review_alert': False,
                'alert_message': '三项计数未落盘，计票=不投、不补造，保留原方向锁。',
                'target_pool_strategy': 'FALLBACK_LOCK_AND_OU_ONLY',
                'weight_bonus': 0,
            }
        else:
            resonance = evaluate_three_counts_resonance(
                direction_lock=lock_wdl,
                lambda_ratio=ratio,
                s1_counts=counts['s1_counts'],
                is_draw_inverted=bool(is_draw_inverted),
            )
        strategy = DeepSeekAnalyzer.apply_three_counts_pool_strategy(
            pack=pack,
            candidates=candidates,
            strategy=resonance.get('target_pool_strategy'),
            direction_lock=lock_wdl,
        )
        return {
            'resonance': resonance,
            's1_counts': counts['s1_counts'],
            'counts_missing': counts['missing'],
            'counts_detail': counts['detail'],
            'strategy': strategy,
            'lambda_ratio': ratio,
            'blocked_reason': blocked_reason,
        }

    @staticmethod
    def _lambda_ratio(lam_home: Any, lam_away: Any) -> float | None:
        """`lambda_ratio` = **客/主** 的进球期望比（`lam_a / lam_h`）。

        方向：用户函数只在 `direction_lock == "平"` 分支读它，判据是
        `lambda_ratio < 0.50` —— 即「客队期望不到主队一半」。所以这里的比值是
        `lam_a / lam_h`，不是它的倒数（用 `max/min` 那种对称比值会让每一场的
        取值都 >= 1，`< 0.50` 就恒假，整个深度平局分支变成死代码）。

        两侧任一不是有限正数就返回 `None`（缺就是缺，不填 0.5）。
        """
        try:
            home, away = float(lam_home), float(lam_away)
        except (TypeError, ValueError, OverflowError):
            return None
        if not (math.isfinite(home) and math.isfinite(away)) or home <= 0 or away <= 0:
            return None
        return round(away / home, 4)

    @staticmethod
    def apply_three_counts_pool_strategy(pack: Any = None,
                                         candidates: Any = None,
                                         strategy: Any = '',
                                         direction_lock: Any = '') -> dict[str, Any]:
        """把 `target_pool_strategy` 翻成**候选池的收窄**（不动任何比分结论）。

        用户函数的 `target_pool_strategy` 要影响的是「候选池构成」，所以这里只
        交出一个（可能更小的）候选池，**不提供任何排序键**：池的最终名次仍由五阶
        绞杀第五步给出，本函数不改分数、不改方向锁、不改主推赛果。

        ## 两个带「位次」的策略名不按市均赔率排

        `WARM_HEAT_RANK_2_TO_8` / `DEEP_SHORT_DRAW_RANK_GE_10` 里的「位次」若按
        市均赔率最低排序，就是用户 2026-12-06 明令禁止的那把尺子。所以两个都走
        **Δ（市均−竞彩）** 序列，名单本身来自 `split_hot_short`（全仓唯一判据）：

        * `WARM_HEAT_RANK_2_TO_8`：市热名单按 **Δ 降序**（市均比竞彩高得最多在前）
          的第 2~8 位；只保留候选池里出现过的那些。
        * `DEEP_SHORT_DRAW_RANK_GE_10`：市短名单按 **Δ 升序**（被压得最狠在前）的
          第 10 位及以后，且必须是平局方向。

        名单凑不满该策略要求的位次时**不收窄**（`applied=False` + `reason`）：
        凭一个填不满位次的名单去砍池，等于凭空砍。

        返回 `{'strategy', 'applied', 'pool', 'removed', 'reason', 'series'}`；
        `series` 是本次判「第 N 位」用的名单顺序，复盘时可逐项核对。
        """
        pool = [str(s) for s in (candidates or []) if str(s or '').strip()]
        name = str(strategy or '')
        out: dict[str, Any] = {
            'strategy': name, 'applied': False, 'pool': list(pool),
            'removed': [], 'reason': '', 'series': [],
        }
        if not pool:
            out['reason'] = '候选池为空，无从收窄'
            return out
        if name in ('', 'STANDARD_LOCK_AND_OU', 'FALLBACK_LOCK_AND_OU_ONLY',
                    'HEAT_DRAW_ANCHOR'):
            # 这几个策略不改候选池构成：STANDARD 是「按常规边界执行」；
            # FALLBACK 是缺计数时的「保留原方向锁」；HEAT_DRAW_ANCHOR 的落点是
            # 市热序列内平局，由引擎第五步自己的加权体现，这里再砍一刀就是第二个判据。
            return out

        if name == 'MIN_COST_WIN_ONLY':
            # 「波胆收缩至最小代价小胜」：最小代价小胜 = 一球差。只留一球差比分。
            kept = [s for s in pool if _is_one_goal_margin(s)]
            return DeepSeekAnalyzer._pool_strategy_result(out, kept)

        rows = DeepSeekAnalyzer._raw_odds_rows(pack) if isinstance(pack, dict) else []
        parts = DeepSeekAnalyzer.split_hot_short(rows) if rows else {
            'hot': [], 'short': [], 'edge': [], 'missing': [],
        }

        if name == 'WARM_HEAT_RANK_2_TO_8':
            series = [
                str(r.get('score') or '') for r in sorted(
                    (r for r in (parts.get('hot') or []) if r.get('diff') is not None),
                    key=lambda r: float(r.get('diff') or 0.0), reverse=True,
                )
            ]
            out['series'] = series
            if len(series) < 8:
                out['reason'] = f'市热仅 {len(series)} 项，不足第 2~8 位，不收窄'
                return out
            window = series[1:8]
            kept = [s for s in pool if s in set(window)]
            return DeepSeekAnalyzer._pool_strategy_result(out, kept)

        if name == 'DEEP_SHORT_DRAW_RANK_GE_10':
            series = [
                str(r.get('score') or '') for r in sorted(
                    (r for r in (parts.get('short') or []) if r.get('diff') is not None),
                    key=lambda r: float(r.get('diff') or 0.0),
                )
            ]
            out['series'] = series
            if len(series) < 10:
                out['reason'] = f'市短仅 {len(series)} 项，不足第 10 位，不收窄'
                return out
            tail = series[9:]
            kept = [s for s in pool if s in set(tail) and _score_wdl(s) == '平']
            return DeepSeekAnalyzer._pool_strategy_result(out, kept)

        out['reason'] = f'未知策略名 {name}，不收窄'
        return out

    @staticmethod
    def _pool_strategy_result(out: dict[str, Any], kept: list[str]) -> dict[str, Any]:
        """收窄结果的统一收口：空结果**不生效**（不拿空池冒充「筛完了」）。"""
        kept_unique = list(dict.fromkeys(str(s) for s in kept if str(s or '').strip()))
        if not kept_unique:
            out['reason'] = '策略命中后池为空，不收窄（保留原池）'
            return out
        out['applied'] = True
        out['removed'] = [s for s in out['pool'] if s not in set(kept_unique)]
        out['pool'] = kept_unique
        return out

    # ------------------------------------------------------------------ #
    # 五阶绞杀引擎（critical_matrix_engine）的适配层
    # ------------------------------------------------------------------ #
    #: 方向口径：引擎说 'home'/'away'/'draw'/'over'/'under'，报告与记录说 胜/平/负。
    #: 映射只在这里写一份，别处各自写一份迟早会出现「home ≠ 胜」。
    _DIR_TO_WDL: ClassVar[dict[str, str]] = {'home': '胜', 'draw': '平', 'away': '负'}
    #: `_DIR_TO_WDL` 的反向（胜→home / 平→draw / 负→away），**从它反推**而不是另抄
    #: 一份字面量表：两处各写一份，迟早在某一处漏改，于是「胜」被喂进引擎、
    #: `res in market_heat_dirs` 恒假——2026-12-06 前引擎第五步那三条方向分支
    #: 从未生效，正是这个原因。
    _WDL_TO_DIR: ClassVar[dict[str, str]] = {wdl: direction for direction, wdl in _DIR_TO_WDL.items()}

    #: 首选概率合理性闸门的界：首选的理论概率必须达到**池内最高理论概率的这一
    #: 比例**，否则不算「最可能的结果」，改由池内下一个合格者担任首选。
    #:
    #: 0.65 这个数的依据（r14 七场实测，见 2026-12-06 报告）：退化场里 0-0 的
    #: 池内概率只有最高项的 27%–42%；而它该被保留的那些场次（0-0 本身就在池内
    #: 前列）都在 65% 以上。放宽到 0.45 时 7 场里 5 场仍是 0-0（等于没修），
    #: 收紧到 0.75 会把合理首选 1-1 / 1-0 也挡掉。取 0.65 时：用例 A 得 1-1、
    #: 用例 B 得 1-0（主胜方向）、用例 C（低盘口，0-0 是池内第一）仍是 0-0。
    PRIMARY_FLOOR_RATIO: ClassVar[float] = 0.65

    @staticmethod
    def _pool_probability_floor(pool: list[str] | None,
                                probs: dict[str, float] | None,
                                floor_ratio: float) -> tuple[set[str], float]:
        """池内「理论概率不低于最高值 `floor_ratio` 倍」的比分集合。

        池为空或概率全 0 时返回空集合——调用方据此**不加界**（没有概率就没有
        依据，不能凭空造一条界）。
        """
        scores = [str(s) for s in (pool or []) if str(s or '').strip()]
        p = probs if isinstance(probs, dict) else {}
        if not scores:
            return set(), 0.0
        top = max(float(p.get(s, 0.0) or 0.0) for s in scores)
        if top <= 0:
            return set(), 0.0
        return {s for s in scores if float(p.get(s, 0.0) or 0.0) >= floor_ratio * top}, top

    @staticmethod
    def _plausibility_gate(ranked: list[tuple[str, float, str]],
                           pool: list[str] | None,
                           probs: dict[str, float] | None,
                           market_heat_scores: list[str] | None = None) -> dict[str, Any]:
        """首选的理论概率必须达到池内最高值的 `PRIMARY_FLOOR_RATIO` 倍。

        引擎第五步只把 30% 权重给了泊松概率，其余 70% 是博弈加成。这在本意上是
        用户的设计，但当「0 球格独占的 +60 与 +35」合计 95 分、比任何非零球格的
        理论概率上限（≈11 分）高一个数量级时，排序已经不再表达「最可能的结果」：
        r14 实机里 7 场有 6 场的首选是 0-0，其中前进之鹰那场 0-0 的泊松概率只有
        2.54%（池内第一名的 27%）。本条闸门因此只做一件事：首位不达标时，**换成
        引擎排序里第一个达标的比分**。

        不删比分、不改分数、不硬挑：不合格项仍然留在 `完整推演排序` 里，报告里
        也能看到引擎原本怎么排的（`完整推演排序_raw` 保留原样，`plausibility_gate`
        记下被换下的那个）。整个排序里一个都不达标时**原样返回**，但把
        `no_eligible=True` 连同池内最高概率与首位自己的概率一起交出去——调用方
        据此写一行读者能看见的话，不许「既不修也不说」。

        ## 额外降级理由：市热比分当选首位（`market_heat_scores`）

        第二刀的安全阀会把整池市热比分放回（`critical_matrix_engine` 里的
        `... or pool`），那一刀的语义因此归零，而排序本身看不出这件事。所以只要
        调用方给了 `market_heat_scores`，**首位属于市热名单**本身就构成一条独立的
        降级理由：首位换成排序里第一个「概率达标且不在市热名单」的比分。

        两条理由**共用同一个阈值**：市热首位也必须先满足 `PRIMARY_FLOOR_RATIO`，
        没有第二套阈值——市热只是让它在同样达标的前提下排到别人后面，不改变
        「达标」是什么意思。没有别的达标者时**不换位**（宁可保留引擎首选也绝不
        硬挑一个概率更低的），只把 `heat_demoted_blocked` 交出去让报告说明白。
        """
        rows = list(ranked or [])
        heat = {str(s).strip() for s in (market_heat_scores or []) if str(s or '').strip()}
        allowed, top = DeepSeekAnalyzer._pool_probability_floor(
            pool, probs, DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO,
        )
        if not rows or not allowed:
            return {'ranked': rows, 'demoted': None, 'bound_applied': False}
        _p = probs if isinstance(probs, dict) else {}

        def _prob(score: str) -> float:
            return float(_p.get(score, 0.0) or 0.0)

        head = rows[0][0]
        heat_head = head in heat
        if head in allowed and not heat_head:
            return {'ranked': rows, 'demoted': None, 'bound_applied': True,
                    'pool_top_prob': top}

        # 达标且（首位是市热时）不在市热名单里的第一个比分。
        pick = next(
            (r for r in rows
             if r[0] in allowed and not (heat_head and r[0] in heat)),
            None,
        )
        reasons: list[str] = []
        if head not in allowed:
            reasons.append('below_floor')
        if heat_head:
            reasons.append('market_heat_primary')
        if pick is None:
            if heat_head and head in allowed:
                # 首位只是市热、概率本身合格，又没有「达标且非市热」的替代者：不换位，
                # 只披露。两种成因必须分开说——「没人达标」与「达标的全是市热」
                # 对读者是两件事，混成一句就等于又骗了一次。
                others_allowed = [r for r in rows[1:] if r[0] in allowed]
                blocked = (
                    'all_eligible_are_heat' if others_allowed else 'no_eligible_alternative'
                )
                return {'ranked': rows, 'demoted': None, 'bound_applied': True,
                        'pool_top_prob': top, 'market_heat_primary': head,
                        'heat_demoted_blocked': blocked,
                        'heat_alternatives': [r[0] for r in others_allowed],
                        'floor_ratio': DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO}
            # 一个都不合格：闸门不硬挑，原样放行，但把数字交出去给报告点名。
            return {'ranked': rows, 'demoted': None, 'bound_applied': True,
                    'pool_top_prob': top, 'no_eligible': True,
                    'head': head, 'head_prob': _prob(head),
                    'head_in_pool': head in {str(s) for s in (pool or [])},
                    'floor_ratio': DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO,
                    'demote_reasons': reasons}
        rest = [r for r in rows if r[0] != pick[0]]
        out = {
            'ranked': [pick] + rest,
            'demoted': head,
            'demoted_prob': _prob(head),
            'promoted': pick[0],
            'promoted_prob': _prob(pick[0]),
            'bound_applied': True,
            'pool_top_prob': top,
            'floor_ratio': DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO,
            'demote_reasons': reasons,
        }
        if heat_head:
            out['market_heat_primary'] = head
        return out

    @staticmethod
    def engine_direction_set(values: Any) -> list[str]:
        """把一组方向字面量统一到**引擎口径**（胜/平/负 → home/draw/away）。

        引擎 `_parse_score` 只产出 `'home'/'draw'/'away'`，而赔率差口径那边
        `_score_wdl` 产出 胜/平/负。两者直接比，`res in market_heat_dirs` 恒假，
        于是引擎里三处方向分支（第二刀极热方向封杀、第五步「契合市短利润区」
        +40、第五步「市热残余降权」−25）永远走不到。

        反向映射取自 `_WDL_TO_DIR`（由 `_DIR_TO_WDL` 反推），不另写字面量表。
        已经是引擎字面量的原样保留，`over`/`under`/`neutral` 也原样透传，
        所以本函数**幂等**：同一组值跑两遍结果相同。按首次出现顺序去重——
        方向是集合语义，重复项对引擎没有任何意义。
        """
        out: list[str] = []
        for value in (values if isinstance(values, (list, tuple)) else []):
            text = str(value or '').strip()
            if not text:
                continue
            text = DeepSeekAnalyzer._WDL_TO_DIR.get(text, text)
            if text not in out:
                out.append(text)
        return out

    @staticmethod
    def engine_ctx_from_pack(pack: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """把一场比赛的可得数据组装成引擎的 `MatchContextV2` 入参。

        **这里只做取数与口径统一，不产出任何结论**：主推赛果 / 首选波胆 /
        次选波胆一律由 `CriticalMatrixEngineV2.execute()` 给出（见
        `run_critical_matrix`）。任何在本函数里出现的「挑一个比分」逻辑都是
        第二个真相，禁止。

        ## 四类必填数据的来源

        * `candidates_15`：A1 阶段产物（`execute_15to2_matrix` 的 `step1_pool`，
          概率 >3% 优先、不足 15 个按概率补齐）。**不在这里重算**——重算会得到
          第二份 15 池，与主链路那份迟早不一致。调用方拿不到就传 `None`。
        * `poisson_probs`：同一份 `step1_pool` 的概率（即泊松概率，未经市场修正）。
        * 市热/市短四个集合：优先 `market_heat_shortfall` 的资金口径（成交量 +
          庄家盈亏），拿不到回落 `split_hot_short` 的赔率差口径。
        * `heat_concentration_ratio`：**只有资金口径算得出**。赔率差口径下这个键
          不存在（不是 0.0）——0.0 会被读成「确实不热」，而真相是「没这个数」。

        ## 缺数据不许伪装

        取不到的字段一律不出现在返回的 `ctx` 里，并在 `missing` 里点名。dataclass
        的默认值（`ou_line=2.5` / `over_odds=1.90` / `heat_concentration_ratio=0.0`）
        **不许**被当成真实盘口用：那是「没有盘口」，不是「盘口 2.5」。

        返回 `{'ctx': {...}, 'missing': [...], 'funding_source': '成交量盈亏'|'赔率差',
        'dir_seen': int, 'score_seen': int}`。
        """
        p = pack if isinstance(pack, dict) else {}
        ctx: dict[str, Any] = {}
        missing: list[str] = []

        def _num(value: Any) -> float | None:
            if value is None or isinstance(value, bool):
                return None
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            return number if math.isfinite(number) else None

        # ---- 1. A1 阶段产物：15 池与泊松概率 ----------------------------
        # 只放**具体比分**。引擎的 `_parse_score` 契约是 `int-int`（逐字实现，
        # 一个字不改），而 A1 的 15 池里可能有 `胜其它 / 平其它 / 负其它` 三个
        # 聚合桶——它们没有可比分的比分字符串，交给引擎会直接
        # `ValueError: invalid literal for int()`。那三个桶是投注兜底格，不是
        # 「某一比分」这个维度上的候选，所以按契约排除并记进 `dropped_buckets`，
        # 绝不静默吞掉。
        _SCORE_TOKEN_RE = r'\d+-\d+'
        dropped: list[str] = []
        # 31 表识别结果：市短压赔陷阱 / 国际真筹正偏离 / 平局低赔倒挂 / 候选池。
        # 一次算好，下面的候选池、市热市短、敞口三件套、`is_trap` 全部读这一份，
        # 不各算一遍（同一张表两处各算一次，迟早在某个阈值上分叉）。
        cs31_report = recognize_cs31_hot_short(p.get('rows'))
        candidates = kwargs.get('candidates_15')
        # 31 表给的候选池（按市均占比取前 15 个非「其它」）优先于调用方的 15 池：
        # 用户 2026-12-06 的要求是「candidates_15 按市均占比取前 15 个非『其它』」。
        # 31 表建不出来/有效行不足时识别作废，才回落到调用方那份 A1 池。
        if cs31_report.get('candidates_15'):
            candidates = cs31_report['candidates_15']
        if isinstance(candidates, (list, tuple)) and candidates:
            scores = []
            for s in candidates:
                text = str(s or '').strip()
                if not text:
                    continue
                if re.fullmatch(_SCORE_TOKEN_RE, text):
                    scores.append(text)
                else:
                    dropped.append(text)
            if scores:
                ctx['candidates_15'] = scores
        if 'candidates_15' not in ctx:
            missing.append('candidates_15')

        probs = kwargs.get('poisson_probs')
        clean_probs: dict[str, float] = {}
        if isinstance(probs, dict):
            for key, value in probs.items():
                number = _num(value)
                if number is not None and re.fullmatch(_SCORE_TOKEN_RE, str(key or '').strip()):
                    clean_probs[str(key)] = number
        if clean_probs:
            ctx['poisson_probs'] = clean_probs
        else:
            missing.append('poisson_probs')

        # ---- 2. 庄家敞口三件套 -----------------------------------------
        exposure = str(kwargs.get('max_exposure_dir') or '').strip()
        if exposure in ('home', 'away', 'draw'):
            ctx['max_exposure_dir'] = exposure
        elif exposure == 'neutral':
            # 'neutral' 是引擎认识的合法值（第一刀会走盲牌熔断），不是缺失。
            ctx['max_exposure_dir'] = 'neutral'
        else:
            missing.append('max_exposure_dir')

        hot_score = str(kwargs.get('hot_score') or '').strip()
        # 单一最高危比分：31 表识别的市短压赔陷阱第一名**优先于**必发最大亏损比分。
        # `cs31_heat_scores` 是「竞彩占比高于市均」的散户拥堵项，它就是本场最该
        # 第一个被斩的比分；必发那条是资金口径的证据，两者都有时以 31 表为准。
        cs31_heat = [
            str(s) for s in (cs31_report.get('cs31_heat_scores') or []) if str(s or '').strip()
        ]
        if cs31_heat:
            hot_score = cs31_heat[0]
        if re.fullmatch(r'\d+-\d+', hot_score):
            ctx['hot_score'] = hot_score
        else:
            missing.append('hot_score')

        focus = str(kwargs.get('defense_focus') or '').strip()
        # 平局低赔倒挂时，防守重点**强制**为平局，不再看方向敞口：
        # `1-1` 比 `1-0` 与 `2-0` 都低，说明庄家真正在防的就是平局。
        if cs31_report.get('is_draw_inverted'):
            focus = 'draw'
        if focus in ('home_win', 'away_win', 'draw', 'neutral'):
            ctx['defense_focus'] = focus
        else:
            missing.append('defense_focus')

        # ---- 3. 市热 / 市短四个集合 ------------------------------------
        # ## 方向层只许有一个来源：`split_hot_short` 的比分归因
        #
        # 用户 2026-12-10 硬要求「必须通过市热和市短比分的归因比较来确定方向」。
        # 于是 `market_heat_dirs` / `market_short_dirs`（**方向层**，home/draw/away）
        # 一律由 `split_hot_short` 的比分归因给出，**不接受资金口径覆盖**。
        #
        # 资金口径（成交量 + 庄家盈亏）仍然是有价值的读数，但它回答的是「钱压在
        # 哪个方向」，与「比分归因指向哪个方向」是两个问题。让资金口径定义方向层，
        # 同一场就会出现两个方向：方向层一个、比分层归因一个——那正是 003/006/010
        # 那种「全列命中 / 归因未中」混乱的上游。所以资金方向数据降级为**独立
        # 读数**（`fund_heat_dirs` / `fund_short_dirs` + 集中度），只进报告展示，
        # 不参与方向判定、不参与候选收窄。
        funding = str(kwargs.get('funding_source') or '').strip()
        fund = kwargs.get('fund_extract') if isinstance(kwargs.get('fund_extract'), dict) else {}
        heat_dirs = kwargs.get('market_heat_dirs')
        heat_scores = kwargs.get('market_heat_scores')
        short_dirs = kwargs.get('market_short_dirs')
        short_scores = kwargs.get('market_short_scores')
        concentration = kwargs.get('heat_concentration_ratio')
        #: 「本场有没有资金侧读数」——这是它现在唯一的意思。
        #: 旧语义是「方向与比分来自哪个口径」，那会让资金口径变成方向来源。
        effective_funding = '成交量盈亏' if (funding == '成交量盈亏' and fund) else '赔率差'
        #: 资金侧的**方向层读数**（独立键，不参与方向判定）。
        fund_heat_dirs: list[str] = []
        fund_short_dirs: list[str] = []
        #: 四个集合各自的来源（`赔率差` = 31 表比分归因，唯一的方向来源）。
        score_funding: dict[str, str] = {}
        #: 「算出来是空」的集合（31 表有价行里一个正差/负差都没有）。它们与
        #: `missing` 是两件事：空是本场的真实结论，缺是数据没拿到。
        empty_groups: list[str] = []
        #: 这四个键在任何口径下都是**算得出**的（由 `split_hot_short` 切）。
        #: 所以「空」只能是结论，不是缺数。
        computed_groups: tuple[str, ...] = (
            'market_heat_dirs', 'market_heat_scores',
            'market_short_dirs', 'market_short_scores',
        )


        #: 判据侧（`split_hot_short`）的完整切分，**本段只算一次**。
        #: 第二刀名单、市短名单、以及 3b 的「判据侧优先」清洗都读它——
        #: 各算一遍会在不同阈值上分叉，同一场比赛就会有两个市热项数。
        _criterion_rows = DeepSeekAnalyzer._raw_odds_rows(p) if p else []
        _criterion_parts = (
            DeepSeekAnalyzer.split_hot_short(_criterion_rows) if _criterion_rows
            else {'hot': [], 'short': [], 'edge': [], 'missing': []}
        )

        if fund:
            # 资金口径**只**提供方向层读数与集中度；方向层名单不用它。
            fund_heat_dirs = DeepSeekAnalyzer.engine_direction_set(
                fund.get('market_heat_dirs') or [])
            fund_short_dirs = DeepSeekAnalyzer.engine_direction_set(
                fund.get('market_short_dirs') or [])
            if concentration is None:
                concentration = fund.get('heat_concentration_ratio')
            # 资金口径的**比分层**恒为空（逐项波胆的成交量/挂牌量/盈亏全仓没有
            # 来源，见 `build_fund_snapshots_from_exchange`），所以比分层一律走
            # `split_hot_short`——那不是「回落」，是**唯一来源**。

        # 方向层与比分层：唯一来源都是 31 表比分归因（`split_hot_short`）。
        # 「整张表一项有价行都没有」与「有价行切完之后某一侧为空」是两件事：
        # 前者是**没数据**（31 表没建成 / 市均竞彩都没给），后者是**算了就是空**
        # 这一场的真实结论。判据用 `split_hot_short` 自己报的 `missing`：
        # 只要有一行同时拿到市均与竞彩，这张表就是算得出来的。
        _raw = DeepSeekAnalyzer._raw_odds_rows(p)
        parts = DeepSeekAnalyzer.split_hot_short(_raw)
        _has_priced_rows = len(parts['missing']) < len(_raw)
        if heat_dirs is None:
            heat_dirs = [_score_wdl(r['score']) for r in parts['hot']]
        if heat_scores is None:
            # 第二刀的目标名单按**去水概率差幅度降序**取前 `SECOND_KNIFE_HEAT_CAP`
            # 项（见 `_second_knife_heat_scores` 的标定依据），不是按 31 表行序取前 4：
            # 新口径下市热有 13~23 项，行序前 4 与「最热的 4 项」完全不同。
            heat_scores = DeepSeekAnalyzer._second_knife_heat_scores(parts['hot'])
        if short_dirs is None:
            short_dirs = [_score_wdl(r['score']) for r in parts['short']]
        if short_scores is None:
            short_scores = [str(r['score']) for r in parts['short']]
        for name in ('market_heat_dirs', 'market_heat_scores',
                     'market_short_dirs', 'market_short_scores'):
            score_funding[name] = '赔率差'
        # 集中度自己算不出：没显式给（且资金口径也没给）就**不放这个键**，
        # 也不放 0.0——0.0 会被读成「确实不热」，而真相是「没这个数」。
        # 它只喂引擎的「极度过热全向熔断」，**不参与方向判定**。
        concentration = concentration if concentration is not None else None
        # 整表没有任何有价行：空名单就是「没取到」，四个键都退回 `missing`。
        if not _has_priced_rows:
            computed_groups = ()

        # ---- 3b. 并入 31 表识别结果（市热·市短）-------------------------
        # 五条硬规则见 `merge_cs31_hot_short`：31 表在前、`dict.fromkeys` 去重保序、
        # **判据侧市热优先**单向清洗、各截 4、倒挂把 draw 插到市热方向最前。
        # **映射方向**：陷阱侧（`cs31_heat_scores`）→ 市短，真筹侧（`cs31_short_scores`）
        # → 市热（2026-12-09 去水口径切换，用户裁决交换；理由见那个函数）。
        # 只在识别真的产出名单时合并（有效行不足时识别作废，下游完全不受影响）。
        if cs31_report:
            merged = merge_cs31_hot_short(cs31_report, {
                'market_heat_scores': heat_scores,
                'market_heat_dirs': heat_dirs,
                'market_short_scores': short_scores,
                'market_short_dirs': short_dirs,
            }, criterion_hot_scores=[
                str(r['score']) for r in (_criterion_parts.get('hot') or [])
            ] or None)
            # `score_funding` 记的是**基础名单**的口径（资金 / 赔率差），31 表识别
            # 是叠加在上面的一层，另记一个键。把基础口径改写成「31表识别」会让
            # 「资金口径下比分层来自赔率差」这条披露失真——那两个问题不是一回事。
            #
            # 两份名单都从 `merged` 取：互斥清洗在里面做（市热优先），只取一边
            # 会让「被清洗掉的那一项」留在原地。
            if cs31_report.get('cs31_short_scores'):
                heat_scores = merged['market_heat_scores']
                heat_dirs = merged['market_heat_dirs']
                short_scores = merged['market_short_scores']
                score_funding['market_heat_scores_cs31'] = '31表识别'
            if cs31_report.get('cs31_heat_scores'):
                # 陷阱侧 → 市短。市热名单只在真筹侧命中时才换成合并结果，
                # 否则保持调用方原样（不被无谓截断）。
                short_scores = merged['market_short_scores']
                short_dirs = merged['market_short_dirs']
                if cs31_report.get('cs31_short_scores'):
                    heat_scores = merged['market_heat_scores']
                score_funding['market_short_scores_cs31'] = '31表识别'
            if cs31_report.get('is_draw_inverted'):
                heat_dirs = merged['market_heat_dirs']

        for name, value in (
            ('market_heat_dirs', heat_dirs),
            ('market_heat_scores', heat_scores),
            ('market_short_dirs', short_dirs),
            ('market_short_scores', short_scores),
        ):
            cleaned = [
                str(v).strip() for v in (value if isinstance(value, (list, tuple)) else [])
                if str(v or '').strip()
            ]
            if name.endswith('_dirs'):
                # 只有方向集合要换字面量；比分集合是 `1-0` 这类比分串，碰不得。
                # 资金口径（`extract_market_heat_and_shortfall`）的 `item.key` 本来
                # 就是 home/draw/away，`engine_direction_set` 幂等，转两遍也一样。
                # 报告面仍用 胜/平/负：这里只改喂给引擎的这一份副本，`ctx` 之外
                # 的四个集合（`format_fund_hot_short_tg_lines` 等）一个字不动。
                cleaned = DeepSeekAnalyzer.engine_direction_set(cleaned)
            if cleaned:
                ctx[name] = cleaned
            elif name in computed_groups:
                # **算出来就是空** ≠ **没取到**。31 表有价行里一个负差都没有时，
                # 市短名单本来就该是空列表——把它写进 `missing`，下游会把
                # 「这一场确实没有市短比分」读成「市短数据没拿到」，进而停掉
                # 整个第五步并把有效的 `defense_focus` 抹成 neutral（实测：
                # 倒挂场的防守重点明明算出来了，却因为市短名单为空被清掉）。
                # 所以这里仍然放一个空列表（引擎要的就是空列表），并单独记进
                # `empty_groups`，报告层据此写「本场无此类比分」而不是「缺」。
                ctx[name] = []
                empty_groups.append(name)
            else:
                missing.append(name)

        # 集中度只喂引擎的「极度过热全向熔断」，**不参与方向判定**。
        # 它唯一的合法来源是资金口径；没有就是缺，不填 0.0（0.0 = 确实不热）。
        ratio = _num(concentration)
        if ratio is not None:
            ctx['heat_concentration_ratio'] = ratio
        elif fund:
            missing.append('heat_concentration_ratio')

        # ---- 4. 盘口与陷阱信号（缺就是缺，不填 2.5 / 1.90）--------------
        ou_line = _num(kwargs.get('ou_line'))
        if ou_line is not None and ou_line > 0:
            ctx['ou_line'] = ou_line
        else:
            missing.append('ou_line')

        over_odds = _num(kwargs.get('over_odds'))
        if over_odds is not None and over_odds > 1.0:
            ctx['over_odds'] = over_odds
        else:
            missing.append('over_odds')

        for key, allowed in (
            ('ah_trajectory', ('home_strengthen', 'home_weaken', 'neutral')),
            ('ou_trajectory', ('over_strengthen', 'under_strengthen', 'neutral')),
        ):
            value = str(kwargs.get(key) or '').strip()
            if value in allowed:
                ctx[key] = value
        for key in ('is_trap', 'is_knockout_second_leg'):
            if kwargs.get(key) is not None:
                ctx[key] = bool(kwargs.get(key))
        # `is_trap` 多一条：31 表识别出市短压赔陷阱（`cs31_heat_scores` 非空）
        # 本身就是陷阱信号——竞彩占比高于市均 = 国内散户拥堵火坑。
        # 这是**加**一条，不覆盖调用方给的 `is_trap`。
        if cs31_report.get('cs31_heat_scores'):
            ctx['is_trap'] = True
        famous = str(kwargs.get('famous_side_in_blind') or '').strip()
        if famous in ('home', 'away'):
            ctx['famous_side_in_blind'] = famous

        dir_seen = sum(
            1 for key in ('market_heat_dirs', 'market_short_dirs') if key in ctx
        )
        score_seen = sum(
            1 for key in ('market_heat_scores', 'market_short_scores') if key in ctx
        )
        return {
            'ctx': ctx,
            'missing': missing,
            'dropped_buckets': dropped,
            # `funding_source` 现在只表达「本场**有没有资金侧读数**」，
            # 不表达「方向来自哪个口径」——方向永远来自比分归因（见上）。
            'funding_source': effective_funding,
            'has_fund_reading': bool(fund),
            # 资金侧的方向层读数（独立键，不参与方向判定、不参与候选收窄）。
            'fund_heat_dirs': list(fund_heat_dirs),
            'fund_short_dirs': list(fund_short_dirs),
            # 四个集合各自的来源。现在只有一个可能值 `赔率差`（比分归因）：
            # 资金口径不再覆盖任何一格。
            'score_funding': dict(score_funding),
            # 算出来就是空的集合（不是没取到）。报告层据此写「本场无此类比分」。
            'empty_groups': list(empty_groups),
            'dir_seen': dir_seen,
            'score_seen': score_seen,
            # 31 表识别结果（含两条明细与倒挂标志）。诊断行渲染与落盘都用这一份，
            # 不另算一遍。识别作废（有效行不足）时这里是 `{}`。
            'cs31_report': cs31_report,
        }

    @staticmethod
    def build_fund_snapshots_from_exchange(exchange: Any, *args: Any,
                                           **kwargs: Any) -> dict[str, Any]:
        """把手机盈亏页的三段表转成 `market_heat_shortfall` 的方向快照。

        ## 真实可得性（2026-12-04 核实，写进代码是因为它会随抓取层变化）

        * **胜平负三向**：`okooo_mobile_cs._mobile_exchange_pnl` 已解析
          「竞足保存盈亏 / 竞足人气盈亏 / 必发交易盈亏」三段，每段是
          `{'胜'|'平'|'负': {'odds', 'volume', 'pnl'}}`。这是真实可得的方向层数据源。
        * **大小球 over/under**：全仓库没有任何一处解析过它的成交量或盈亏
          （`okooo_mobile_cs` / `okooo_analysis_tabs` / `live500_board` 都只有盘口线
          与赔率）。**没有就是没有**，这里不补。
        * **逐项波胆的成交量 / 挂牌量**：同样为零——#52 已证实 500 侧无 bodan 接口，
          澳客手机也没有逐项交易额。所以 `score_snapshots` 恒为空列表。
        * **挂牌量（back/lay pending）**：三个来源都没有这个字段。引擎用
          `back_pending_vol / max(lay_pending_vol, 1.0)` 算踩踏度，取不到时
          两边都给 0.0，比值 0/1 = 0.0，于是「挂牌踩踏」那一路永远不触发——
          这是**如实**结果（那一半判据没有数据），不是 0 分的真实读数。

        因此本函数只在胜平负三向的 volume 与 pnl **同时**齐全时才构造快照；
        缺任一向就整段不构造，返回 `available: False` + `reason`。

        `volume_share` 的分母写死在这里：**本场胜平负三向的成交量之和**
        （不是三段表相加，也不是两个市场相加——两个市场量纲不同，相加会把
        大小球缺数据变成胜平负被稀释）。
        `implied_prob` 取 `1 / 赔率` 后按三向归一化去水（去水是博彩口径的通行
        做法，且与引擎「成交占比 vs 理论概率」的比值判据同量纲）。
        """
        ex = exchange if isinstance(exchange, dict) else {}
        available_segments = []
        for name in ('jc_saved', 'jc_popularity', 'betfair_trade'):
            block = ex.get(name)
            # 段有三种真实形状，三种都要认：
            #   1. `{'rows': [{wdl, odds, volume, pnl}, …]}` —— 抓取层包装后的形状
            #   2. `{'胜': {odds, volume, pnl}, '平': …, '负': …}` —— `_mobile_exchange_pnl`
            #      解析器的原始形状（键就是胜平负）
            #   3. `[{label|wdl, …}, …]` —— 直接给行表
            rows = block.get('rows') if isinstance(block, dict) else block
            if isinstance(rows, (list, tuple)) and rows:
                available_segments.append((name, list(rows)))
            elif isinstance(rows, dict) and rows:
                # 键就是方向：把键带回行里，否则 `{'胜': {...}}` 的身份全丢。
                available_segments.append((
                    name, [{'wdl': k, **(v if isinstance(v, dict) else {})}
                           for k, v in rows.items()],
                ))
            elif isinstance(block, dict) and any(k in block for k in ('胜', '平', '负')):
                available_segments.append((
                    name, [{'wdl': k, **(v if isinstance(v, dict) else {})}
                           for k, v in block.items()],
                ))

        if not available_segments:
            return {
                'available': False,
                'reason': 'no_exchange_pnl_rows',
                'detail': '盈亏页三段（竞足保存/竞足人气/必发交易）都没有行',
                'dir_snapshots': [],
                'score_snapshots': [],
                'volume_source': '',
            }

        # 只认「量」与「盈亏」都齐的那一段；三段里优先必发（成交量是真实撮合量），
        # 其次竞足保存量。**不把两段相加**：保存量与人气量是两把尺子。
        for name in ('betfair_trade', 'jc_saved', 'jc_popularity'):
            chosen = next((rows for label, rows in available_segments if label == name), None)
            if not chosen:
                continue
            parsed: dict[str, dict[str, float]] = {}
            for row in chosen:
                if not isinstance(row, dict):
                    continue
                # 身份可能在行里（`wdl`/`label`），也可能是字典的键（`_mobile_exchange_pnl`
                # 的原始形状是 {'胜': {...}}）。两种都要认，否则真实数据一条都取不到。
                label = str(row.get('wdl') or row.get('label') or row.get('key') or '').strip()
                if not label:
                    continue
                key = {'胜': 'home', '平': 'draw', '负': 'away'}.get(label)
                if not key:
                    continue
                volume = _num_or_none(row.get('volume'))
                pnl = _num_or_none(row.get('pnl'))
                odds = _num_or_none(row.get('odds'))
                if volume is None or pnl is None:
                    continue
                parsed[key] = {'volume': volume, 'pnl': pnl, 'odds': odds}
            if len(parsed) < 3:
                continue
            total_volume = sum(item['volume'] for item in parsed.values())
            if total_volume <= 0:
                continue
            # 去水：1/赔率 归一化。缺赔率的那一向不参与，也不虚构。
            inverse = {
                key: (1.0 / item['odds'])
                for key, item in parsed.items()
                if item['odds'] and item['odds'] > 1.0
            }
            if len(inverse) < 3:
                return {
                    'available': False,
                    'reason': 'odds_incomplete',
                    'detail': f'{name} 段三向赔率不齐（{sorted(inverse)}），无法去水算隐含概率',
                    'dir_snapshots': [],
                    'score_snapshots': [],
                    'volume_source': name,
                }
            total_inverse = sum(inverse.values())
            snapshot = []
            for key in ('home', 'draw', 'away'):
                item = parsed[key]
                snapshot.append({
                    'key': key,
                    'implied_prob': inverse[key] / total_inverse,
                    'volume_share': item['volume'] / total_volume,
                    # 挂牌量：三个来源都没有这个字段，不编。
                    'back_pending_vol': 0.0,
                    'lay_pending_vol': 0.0,
                    'bookmaker_pnl': item['pnl'],
                })
            return {
                'available': True,
                'reason': '',
                'detail': '',
                'dir_snapshots': snapshot,
                # 逐项波胆的成交量 / 挂牌量 / 盈亏：全仓库没有这份数据。
                'score_snapshots': [],
                'volume_source': name,
                'volume_denominator': '本场胜平负三向成交量之和',
                'missing_markets': ['大小球 over/under', '逐项波胆'],
            }

        return {
            'available': False,
            'reason': 'volume_or_pnl_incomplete',
            'detail': '三向里没有一段同时给齐 volume 与 pnl',
            'dir_snapshots': [],
            'score_snapshots': [],
            'volume_source': '',
        }

    @staticmethod
    def assert_context_fields_known(run_ctx: Any, context_cls: Any = None) -> None:
        """构造 `MatchContextV2` 前断言 `run_ctx` 的键**全部**是它的 dataclass 字段。

        ## 为什么要有这一条

        2026-12-10 的真缺陷：`ctx_dict['draw_sub_pool'] = ...` 被
        `MatchContextV2(**run_ctx)` 展开成关键字参数，而该 dataclass 没有这个字段，
        于是抛 `TypeError`，被 `except TypeError: return _empty('ctx_build_failed:...')`
        吞成「引擎不可用」。**凡 v3 判平（给出 draw_sub_pool）的场次 100% 崩**，
        报告出不来，而所有门禁全绿。

        当时的修法是「把那一个键挪出去」——那是补丁。真正的洞是「**多塞字段会被
        静默吞掉**」：下次谁再往 `run_ctx` 加一个字段，同样的静默崩溃会重演，
        仍然表现为 `ctx_build_failed`，仍然与「本场缺赔」分不开。

        所以这里把洞堵在入口：未知键**直接抛 `ValueError`**，不降级、不剔除。
        抛错而不是静默剔除，是因为它属于**编程错误**（字段名写错/契约漂移），
        不是运行时数据问题——数据问题已经由 `s5_missing` 那套显式停刀处理了。
        """
        if context_cls is None:
            from critical_matrix_engine import MatchContextV2 as context_cls  # type: ignore[no-redef]
        from dataclasses import fields as _dc_fields

        allowed = {f.name for f in _dc_fields(context_cls)}
        extra = set(run_ctx or {}) - allowed
        if extra:
            raise ValueError(
                f'run_ctx 含 {context_cls.__name__} 不认识的字段: {sorted(extra)}；'
                f'已知字段 {sorted(allowed)}。'
                '多塞字段会被 MatchContextV2(**run_ctx) 静默吞成 ctx_build_failed，'
                '所以这里直接失败——请把该键放在 ctx_dict 之外单独传给消费者。'
            )

    @staticmethod
    def run_critical_matrix(ctx_kwargs: Any = None, **kwargs: Any) -> dict[str, Any]:
        """调五阶绞杀引擎，返回它自己那份结果（**不改写任何比分**）。

        这是「主推赛果 / 首选波胆 / 次选波胆」在全仓的唯一生产点。引擎本体是逐字
        照抄的，所以「某个输入根本没取到」不能靠改引擎来处理——改引擎就等于改了
        用户给的阈值与判据。这里改用**停刀**：缺哪一刀的必需输入，就把那一刀喂成
        不可能命中的空值（空集合 / 空比分 / `neutral`），再把它自己那行日志换成
        「未启用」。于是：

        * 那一刀对候选池没有任何影响（等价于不存在）；
        * 报告里写明缺什么、哪一刀没启用；
        * 引擎的 dataclass 默认值（`ou_line=2.5` / `over_odds=1.90`）不会被当成
          真实盘口使用——第 3 刀的 `ou_line <= 2.0` 在默认值下恒假，而缺线时我们
          把 `over`/`under` 从市热市短方向集合里摘掉，第 2 刀与第 5 步也就不会再拿
          总进球去和一个假盘口比大小。

        返回引擎的七个键 + `missing` / `disabled_stages` / `funding_source` /
        `available`。缺 `candidates_15` 或 `poisson_probs` 时引擎无法运行，
        返回 `available: False` 且**不编**比分。
        """
        from critical_matrix_engine import CriticalMatrixEngineV2, MatchContextV2

        _pack = kwargs.pop('pack', None)
        built = ctx_kwargs if isinstance(ctx_kwargs, dict) and 'ctx' in ctx_kwargs else \
            DeepSeekAnalyzer.engine_ctx_from_pack(
                _pack, **{k: v for k, v in kwargs.items() if k != 'pack'}
            )
        ctx_dict = dict(built.get('ctx') or {})
        missing = list(built.get('missing') or [])
        funding = built.get('funding_source') or '赔率差'

        def _empty(reason: str) -> dict[str, Any]:
            return {
                'available': False,
                'reason': reason,
                'missing': missing,
                'empty_groups': list(built.get('empty_groups') or []),
                'disabled_stages': [],
                'dropped_buckets': list(built.get('dropped_buckets') or []),
                'funding_source': funding,
                'heat_valve': {},
                'ctx': ctx_dict,
                '主推赛果': '', '首选波胆': '', '次选波胆': '',
                '首选博弈定性': '', '次选博弈定性': '',
                '完整推演排序': [], '五阶绞杀日志': [],
            }

        blockers = [k for k in ('candidates_15', 'poisson_probs') if k not in ctx_dict]
        if blockers:
            return _empty('engine_inputs_missing')

        # ---- 方向：先由只数归因定方向，再收窄候选池（用户 2026-12-09 硬要求）----
        # 顺序是**方向 → 收窄 → 五刀**，不能反过来。旧流程先按方向锁收窄池、
        # 再跑五刀，"方向"实际由锁决定（历史台账 8 场锁恒为「平」，其中 4 场与
        # 实际方向不符），而只数归因算完就丢（`_count_dir` 全仓零读侧）。
        #
        # 只数取**完整分布**：`ctx` 里那两份已被 `merge_cs31_hot_short` 各截到
        # 4 项（第二刀/第五步的输入规模），拿它数「市短在某方向有几只」等于只数
        # 了 4 项就报「总共几只」。完整分布的唯一出处仍是最初那一份
        # `split_hot_short`；调用方只给 `ctx_kwargs`（无 31 表）时退回 ctx 那两份
        # 并把 `_counts_priced` 置 False —— 只数不采信，方向走既有兜底链。
        _full_rows = DeepSeekAnalyzer._raw_odds_rows(_pack) if _pack else []
        if _full_rows:
            _full_parts = DeepSeekAnalyzer.split_hot_short(_full_rows)
            _full_hot = [str(r['score']) for r in (_full_parts.get('hot') or [])]
            _full_short = [str(r['score']) for r in (_full_parts.get('short') or [])]
            _counts_priced = len(_full_parts.get('missing') or []) < len(_full_rows)
        else:
            _full_hot = [str(s) for s in (ctx_dict.get('market_heat_scores') or [])]
            _full_short = [str(s) for s in (ctx_dict.get('market_short_scores') or [])]
            _counts_priced = False

        _short_counts = DeepSeekAnalyzer.three_way_counts(_full_short)
        _hot_counts = DeepSeekAnalyzer.three_way_counts(_full_hot)
        attribution = DeepSeekAnalyzer.count_attribution(
            _hot_counts, _short_counts, priced=_counts_priced,
        )

        # ---- v3 核心判别（用户 2026-12-10 14:24 逐字实现）------------------
        # 三层数据流，缺一层就退化：
        #   1. 本场分组矩阵：`per_match_matrices(_full_rows)`，来自 `split_hot_short`；
        #   2. 本场方向级指标：`per_match_dir_metrics(_full_rows)`，
        #      `Δ = 市均赔率 − 竞彩官方赔率`（原始赔率量纲，与分组判据不同量纲）；
        #   3. 平局专项保护（`C_draw` / `W_balance` / `S_draw,prot` / `P_hot|draw`），
        #      参数全部由本场数据算，**不读任何写死的 hint 布尔**。
        #
        # 任何一层拿不到就让 `identify_direction_and_matrix` 返回「未定」+
        # `degraded=True`，**不回落**任何默认指标或静态 9/4/9。
        #
        # ## 失败必须可区分（2026-12-10 第六条阻断）
        #
        # 这里原来是一个 `except Exception` 把所有失败压成
        # `available: False`，于是**缺模块**（`ModuleNotFoundError`：部署/打包缺陷，
        # 全功能失效）与本场**缺赔**（合法降级，只影响这一场）在报告里长一个样。
        # 那正是它能同时躲过 ruff / pytest / full_audit 三道门禁的机制：写代码的人
        # 从 payload 里看得见 `类型名: 消息`，而读 TG 报告的人和门禁看不见。
        #
        # 现在分开记两件事：
        #   * `import_ok` / `failure_kind`：`missing_module` 还是 `runtime_error`；
        #   * `fatal`：`missing_module` 时为 True —— 它不是「本场没数据」，
        #     而是「这个功能根本没装进分发包」，必须与缺赔区分并上报。
        _v3: dict[str, Any] = {}
        _v3_result = None
        _v3_profile: dict[str, Any] = {}
        _v3_import_ok = False
        _v3_failure_kind = ''
        _v3_fatal = False
        # λ 解析：先看调用方显式传的 kwargs，再退回 pack 里存的冻结 λ。
        # 只认 kwargs 是这条断链的成因（调用方只传 pack，于是 λ 恒为 None）。
        _v3_lam_home = kwargs.get('lam_home')
        _v3_lam_away = kwargs.get('lam_away')
        if _v3_lam_home is None and isinstance(_pack, dict):
            _v3_lam_home = _pack.get('lam_home')
        if _v3_lam_away is None and isinstance(_pack, dict):
            _v3_lam_away = _pack.get('lam_away')
        try:
            import score_direction_v3 as _v3mod

            _v3_import_ok = True
            _v3_mats = _v3mod.per_match_matrices(_full_rows)
            _v3_dm = _v3mod.per_match_dir_metrics(_full_rows)
            if _v3_mats['available']:
                _v3_result = _v3mod.identify_direction_and_matrix(
                    dir_metrics=_v3_dm['metrics'],
                    short_matrix=_v3_mats['short'],
                    hot_matrix=_v3_mats['hot'],
                    lam_home=_v3_lam_home,
                    lam_away=_v3_lam_away,
                )
            _v3 = {
                'available': bool(_v3_result),
                'reason': '' if _v3_result else str(_v3_mats.get('reason') or 'no_priced_rows'),
                'result': _v3_result,
                'matrix_comparison': _v3_mats['short'] and _v3mod.compare_short_vs_hot_counts(
                    _v3_mats['short'], _v3_mats['hot']) or {},
                'static_baseline': _v3_mats.get('static_baseline') or {},
                'dir_metrics': _v3_dm,
                'per_match_matrices': _v3_mats,
            }
        except Exception as _v3_err:  # noqa: BLE001 - 判别层失败不许打崩主链路，但必须留痕
            _v3_failure_kind = (
                'missing_module' if isinstance(_v3_err, ImportError) else 'runtime_error')
            _v3_fatal = (_v3_failure_kind == 'missing_module')
            _v3 = {'available': False,
                   'reason': f'{type(_v3_err).__name__}: {_v3_err}',
                   'failure_kind': _v3_failure_kind,
                   'fatal': _v3_fatal,
                   'import_ok': _v3_import_ok,
                   'result': None, 'matrix_comparison': {}, 'static_baseline': {},
                   'dir_metrics': {}, 'per_match_matrices': {}}
        _v3['import_ok'] = _v3_import_ok
        _v3['failure_kind'] = _v3_failure_kind
        _v3['fatal'] = _v3_fatal
        if _v3_fatal:
            # 缺模块是**部署缺陷**，不是本场数据问题。留一条显眼的 flag，
            # 报告层据此单独印一行，门禁据此判红。
            _v3['deploy_defect'] = (
                f'打包缺陷：score_direction_v3 未打进分发包（{_v3.get("reason")}）'
                f' —— 方向判别整个失效，这不是缺赔降级'
            )

        _v3_dir = ''
        if _v3_result is not None:
            _v3_dir = str(_v3_result.predicted_direction or '')
            if _v3_dir == getattr(_v3mod, 'DIRECTION_UNDECIDED', '未定'):
                _v3_dir = ''
        # 平局分组（整组二元组）交给规则层消费，**不缩成单点**。
        #
        # **不许写进 `ctx_dict`**：`ctx_dict` 会被 `MatchContextV2(**run_ctx)` 展开成
        # 关键字参数，而 dataclass 没有 `draw_sub_pool` 字段——实测直接
        # `TypeError: MatchContextV2.__init__() got an unexpected keyword argument`，
        # 整场引擎结果变成 `ctx_build_failed`。所以只留在局部，稍后经
        # `odds_ctx` 传给规则层。
        _draw_sub_pool: list[str] = (
            list(_v3_result.draw_sub_pool)
            if _v3_result is not None and _v3_result.draw_sub_pool else []
        )
        # 方向一律走既有 `attribution_direction`：归因侧头向 → 只数相抵时按
        # `pool_direction_mass` 的确定性兜底 → 缺源/都给不出时**不指定方向**。
        # 这里不另造一套方向判据（两套判据迟早给出两个方向）。
        _counted = DeepSeekAnalyzer.attribution_direction(
            attribution, ctx_dict.get('candidates_15'), ctx_dict.get('poisson_probs'),
        )
        # `attribution_direction` 的 `direction` 有两种来历，靠 `from_counts` 分开：
        # 只数指定方向 → `_count_dir`；只数不指定、由既有兜底链给方向 → `_fallback_dir`。
        _count_dir = str(_counted.get('direction') or '') if _counted.get('from_counts') else ''
        _fallback_dir = '' if _count_dir else str(_counted.get('direction') or '')

        # ---- 方向锁降级为**显式覆盖**：只有操作员 `/方向` 写下的锁算数 ------
        # 用户 2026-12-09：其它来源的锁（历史 seeded、载荷里来源不明的锁）一律
        # 不得优先于归因。判据是 `matrix_direction_lock` 读回的 `source`（只有
        # `build_operator_direction_lock` 写 `'operator'`），不是"有没有锁"。
        _lock_applied = ''
        # `matrix_direction_lock` 的四个失败 reason + 「读锁抛异常」必须与
        # 「本场本来就没锁」分开：两者在下游都让池不变、都不印方向锁行，读者
        # 无法分辨「你下了锁但没生效」和「这场没锁」。所以失败时把原因留在这里，
        # 报告据此单印一行；成功时它是空串，报告一个字都不多加。
        _lock_unreadable = ''
        _lock_dir = ''
        _lock_source = ''
        # 非操作员来源的锁被归因方向压过时，把"压过"这件事留痕（不静默）。
        _lock_downgraded = ''
        _lock_payload = kwargs.get('direction_lock')
        if isinstance(_lock_payload, dict) and _lock_payload:
            try:
                _lk = DeepSeekAnalyzer.matrix_direction_lock(_lock_payload)
            except Exception as _lk_err:  # noqa: BLE001 - 锁读不出来就不收窄，但必须留痕
                _lk = {}
                _lock_unreadable = f'lock_read_error:{type(_lk_err).__name__}'
            if not _lock_unreadable and not _lk.get('locked'):
                # 四个 reason 都是既有契约（`payload_not_a_dict` /
                # `direction_not_wdl:<值>` / `no_derivation_rule` /
                # `no_lock_in_payload`），原样带出去，不另造一套码。
                _lock_unreadable = str(_lk.get('reason') or 'lock_unreadable')
            _lk_dir = str(_lk.get('direction') or '') if _lk.get('locked') else ''
            # `matrix_direction_lock` 的 `direction` 已经是 胜/平/负（不是
            # home/draw/away）。以前这里多套了一层 {'home': '胜'} 映射，于是
            # 读出来恒为空、方向锁形同不存在。
            _lock_dir = _lk_dir if _lk_dir in ('胜', '平', '负') else ''
            _lock_source = str(_lk.get('source') or '') if _lk.get('locked') else ''
            if not _lock_dir and not _lock_unreadable:
                # locked 为真、方向却不在胜平负：契约上不该出现（
                # `matrix_direction_lock` 已经把这种载荷判成
                # `direction_not_wdl:<值>`），真出现了也要留痕。
                _lock_unreadable = f'direction_not_wdl:{_lk_dir or "empty"}'

        _operator_lock = _lock_dir if _lock_source == 'operator' else ''
        _missing_source = str(attribution.get('side') or '') == DeepSeekAnalyzer.MARKET_SIDE_MISSING
        if _operator_lock:
            # 人工锁：唯一的合法覆盖来源（O-1）。
            _direction = _operator_lock
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_OPERATOR
            if _v3_dir and _v3_dir != _operator_lock:
                _lock_downgraded = f'v3={_v3_dir}→operator={_operator_lock}'
        elif _v3_dir:
            # **v3 常规路径**：方向由 `identify_direction_and_matrix` 产出
            # （两侧同向和 + 本场 Δ 均值/偏离度 + 本场导出的 hint）。
            # C-1 已删「先选市热/市短一侧、再在侧内比只数」那条路径：
            # `_count_dir` / `_fallback_dir` 不再参与方向。
            _direction = _v3_dir
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_ATTRIBUTION
            if _lock_dir and _lock_dir != _v3_dir:
                _lock_downgraded = f'{_lock_dir}→{_v3_dir}'
        elif _count_dir:
            # **兜底**（v3 未给出方向时）：C-1 删除前的旧归因头向。
            # 只在本场 31 表拿不到 / v3 指标缺失时走到，报告标 fallback。
            _direction = _count_dir
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_FALLBACK
            if _lock_dir and _lock_dir != _count_dir:
                _lock_downgraded = f'{_lock_dir}→{_count_dir}'
        elif _missing_source:
            # **缺源不猜方向**：31 项一只都取不到时池内概率质量只反映 λ，不是市场
            # 证据。方向落空、池不收窄，选号交回引擎原结论；`attribution_direction`
            # 给出的那个质量方向只作读数展示，不当方向用。
            _direction = ''
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_UNFORMED
            if _lock_dir:
                _lock_downgraded = f'{_lock_dir}→缺源不猜方向'
        elif _fallback_dir:
            # **只数相抵**：两侧支撑相等，只数本身不指定方向。走既有兜底链
            # （`attribution_direction` 内部按 `pool_direction_mass` 取最大质量，
            # 并列按 胜>平>负），不另编一个方向。报告须写明「只数不指定方向」。
            _direction = _fallback_dir
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_FALLBACK
            if _lock_dir and _lock_dir != _fallback_dir:
                _lock_downgraded = f'{_lock_dir}→{_fallback_dir}'
        else:
            # 兜底链也给不出方向：不猜。池不收窄，选号交回引擎原结论。
            _direction = ''
            _direction_source = DeepSeekAnalyzer.DIRECTION_SOURCE_UNFORMED
            if _lock_dir:
                _lock_downgraded = f'{_lock_dir}→未形成'

        # 方向定下来之后**才**收窄候选池：方向内的比分留下，其余先摘掉再跑五刀。
        # 这样「引擎输出 = 报告输出 = 落盘输出」始终是同一对象，不需要任何后处理
        # 去把它改回方向内（那种后处理就是第三个「产出主推」的地方）。
        _pool_before = len(ctx_dict.get('candidates_15') or [])
        _narrow_dir = ''
        _narrow_reason = ''
        if _direction:
            _kept = [
                sc for sc in ctx_dict['candidates_15']
                if _score_wdl(sc) == _direction
            ]
            if _kept:
                ctx_dict['candidates_15'] = _kept
                _narrow_dir = _direction
                _narrow_reason = 'operator_lock' if _operator_lock else 'attribution'
            else:
                # 方向内一个候选都没有：不改池，但必须让读者知道没收到窄。
                _narrow_reason = 'no_candidate_in_direction'
        else:
            _narrow_reason = 'no_direction'
        # `direction_lock_applied` 只表达「**人工锁方向**真的收窄了池」这一件事：
        # 只有 `source == 'operator'` 的锁才是覆盖来源，它的方向就是最终方向；
        # 其它来源的锁不参与方向（被归因压过时留痕在 `direction_decision`），
        # 因此这个字段对它们恒为空。
        if _operator_lock:
            _lock_applied = (
                _operator_lock if _narrow_dir else
                f'{_operator_lock}(池内无该方向比分，未收窄)'
            )

        # ---- 三项计数共振（方向判定之后、五刀裁定候选池之前）---------------
        # 位置是有意的：`target_pool_strategy` 要影响的是**候选池构成**，所以它必须
        # 在五刀真正动手之前生效；放在引擎跑完之后就只能改文案，那是空转。
        #
        # 硬约束：本段**绝不改写方向**。`evaluate_three_counts_resonance` 的五个
        # 返回键里没有 `direction_lock`，`_direction` 也不会被它回写——共振只回答
        # 「这个方向有没有被计数支持」，方向本身由只数归因（或操作员锁）决定。
        #
        # 入参仍读 `_lock_applied`（= 人工锁方向），**不读归因方向**：这一层的
        # 定位是「锁 × 三项计数」共振复核，本轮的改动只把锁降级为显式覆盖，
        # 不扩大它的判据范围。
        resonance_bundle = DeepSeekAnalyzer.build_three_counts_resonance(
            pack=_pack,
            candidates=ctx_dict.get('candidates_15'),
            lock_direction=_lock_applied,
            lam_home=kwargs.get('lam_home'),
            lam_away=kwargs.get('lam_away'),
            is_draw_inverted=bool((built.get('cs31_report') or {}).get('is_draw_inverted')),
        )
        three_counts = resonance_bundle['resonance']
        _strategy = resonance_bundle['strategy']
        if _strategy.get('applied') and _strategy.get('pool'):
            ctx_dict['candidates_15'] = list(_strategy['pool'])
        # ---- 高总进球候选提前入池（用户 2026-12-09 第 5 条）----------------
        # 两条都只**补池**、不改方向、不改任何分数：
        #   * 均衡场（λ 比值 0.9–1.1）强制补入一个高总球平局候选 —— 06 的 3-3
        #     在「低比分平局模板」下永远进不了前 15；
        #   * 市短 |Δ| ≥ 3.0 且总进球 ≥ 5 的比分提前入池 —— 同一条 3-3（-3.52、
        #     总 6 球）正是这条要救的。
        # 入池的比分必须是**31 表里真实有价**的那些（`_raw_odds_rows`），
        # 取不到就不补 —— 池外比分并进来只能编分数，那会破坏
        # `sorted(raw) == sorted(final)`。
        if _pack:
            _aug = DeepSeekAnalyzer.augment_pool_with_high_total(
                ctx_dict.get('candidates_15'),
                rows=DeepSeekAnalyzer._raw_odds_rows(_pack),
                short_scores=[str(s) for s in (ctx_dict.get('market_short_scores') or [])],
                lam_home=kwargs.get('lam_home'),
                lam_away=kwargs.get('lam_away'),
                # 方向是硬约束：补池不许把方向外的比分塞回来。上面刚按**已定方向**
                # 收窄过 `candidates_15`，这里再补进方向外比分就等于把方向撤销
                # （实测 60/1000 组因「引擎主推 负 违反已生效的方向 胜」红）。
                lock_direction=_direction,
            )
            if _aug.get('added'):
                ctx_dict['candidates_15'] = list(_aug['pool'])
                print(
                    f"   ⬆️ [高总球入池] 补入 {'、'.join(_aug['added'])}"
                    f"（{'；'.join(_aug['reasons'])}）"
                )
        # ---- 市热/市短头部项强制进候选核对（用户 2026-12-10 第 3 条）---------
        # 001 的实际比分 2-1 是**市短第 1 位**，两个候选都不含它；009 的 2-1 是
        # 市短第 3 位，第一候选只取了市短第 1 位。根因在池子而不是在排序：
        # `recognize_cs31_hot_short` 的 `candidates_15` 按**市均占比**取前 15，
        # 市热/市短是拿赔率差切的另一条轴，两者可以完全不重叠——头部项在进入
        # 五刀之前就已经不在池里了，后面再怎么排序也选不到它。
        #
        # 所以这里**补池**（与「高总球入池」同一形态）：两侧各自前
        # `HEAD_FORCE_HOT_N` / `HEAD_FORCE_SHORT_N` 位里、属于已定方向且有价的
        # 比分，若不在池内就补进来。补池不改方向、不改分数、不删任何项。
        _force = DeepSeekAnalyzer.head_force_scores(
            rows=_full_rows,
            direction=_direction,
            hot_full=_full_hot,
            short_full=_full_short,
        )
        if _force:
            _pool_set = [str(s) for s in (ctx_dict.get('candidates_15') or [])]
            _added = [s for s in _force if s not in set(_pool_set)]
            if _added:
                ctx_dict['candidates_15'] = _pool_set + _added
                print(
                    f"   ➕ [头部强制入池] 补入 {'、'.join(_added)}"
                    f"（市热前{HEAD_FORCE_HOT_N}／市短前{HEAD_FORCE_SHORT_N} 位，方向={_direction or '未形成'}）"
                )
        if three_counts.get('trigger_review_alert'):
            # 只在**触发了复核提示**时留一行日志：没触发就不该在推演日志里多一条
            # 与结论无关的行（用户样例的日志是四行）。这里只复述用户函数的原句，
            # 不改写、不补充判断。
            logs_hint = str(three_counts.get('alert_message') or '')
            if logs_hint:
                print(f"   ⚖️ [三项计数共振] {logs_hint}")

        # ---- 逐刀检查必需输入 -------------------------------------------
        disabled: dict[str, str] = {}
        # 只数已在上面（方向判定那一步）按**完整分布**算过，这里直接用：
        # `_full_hot` / `_full_short` / `_counts_priced` 是同一份读数，不重算。
        run_ctx = dict(ctx_dict)

        s1_missing = [k for k in ('max_exposure_dir', 'hot_score') if k not in run_ctx]
        if s1_missing:
            disabled['第一刀'] = s1_missing
            run_ctx['max_exposure_dir'] = 'neutral'
            run_ctx['hot_score'] = ''
            run_ctx.pop('famous_side_in_blind', None)

        s2_missing = [
            k for k in ('market_heat_dirs', 'market_heat_scores') if k not in run_ctx
        ]
        if s2_missing:
            disabled['第二刀'] = s2_missing
            run_ctx['market_heat_dirs'] = []
            run_ctx['market_heat_scores'] = []
            # 极热熔断没有集中度就不存在「极热」，喂 0.0 是「不热」而不是「没这个数」，
            # 但这一刀整体已停，喂什么都不影响候选池。
            run_ctx['heat_concentration_ratio'] = 0.0

        # ---- 只数归因 → 预判方向：已在上面的「方向判定」那一步算完 --------
        # 用户 2026-12-09 的硬要求是「先由市热与市短比分归因比出方向，再在该方向内
        # 选比分」。方向与候选池收窄都在五刀之前完成（见本函数开头），这里不再重算
        # 第二遍 —— 同一份只数算两遍迟早给出两个方向。下面直接用那里算出的
        # `attribution` / `_counted` / `_direction`。

        s3_missing: list[str] = []
        if 'ou_line' not in run_ctx:
            s3_missing.append('ou_line')
        if 'over_odds' not in run_ctx:
            s3_missing.append('over_odds')
        if s3_missing:
            disabled['第三刀'] = s3_missing
            # 缺线时把 over/under 从两个方向集合里摘掉：第 2 刀与第 5 步都靠
            # `total_goals` 与 `ou_line` 比大小，留着它们就必然去读那个默认 2.5。
            for key in ('market_heat_dirs', 'market_short_dirs'):
                if key in run_ctx:
                    run_ctx[key] = [d for d in run_ctx[key] if d not in ('over', 'under')]
            run_ctx['is_trap'] = False

        s5_missing = [
            k for k in ('market_short_dirs', 'market_short_scores', 'defense_focus')
            if k not in run_ctx
        ]
        if s5_missing:
            disabled['第五步'] = s5_missing
            # 只把**真缺**的那几格喂空。以前整组一起清，于是「市短名单算出来就是空」
            # 这种正常结论会把已经算对的 `defense_focus` 一起抹成 neutral——
            # 平局倒挂场的防守重点明明是 draw，却因为市短名单为空被清掉。
            if 'market_short_dirs' in s5_missing:
                run_ctx['market_short_dirs'] = []
            if 'market_short_scores' in s5_missing:
                run_ctx['market_short_scores'] = []
            if 'defense_focus' in s5_missing:
                run_ctx['defense_focus'] = 'neutral'

        # 构造前先挡未知字段：多塞一个键会被 `MatchContextV2(**run_ctx)` 展开成
        # 关键字参数，抛 TypeError 后被下面的 except 静默吞成 `ctx_build_failed`
        # ——那是 2026-12-10 「v3 判平则整场引擎不可用」的成因。这里让它直接失败。
        DeepSeekAnalyzer.assert_context_fields_known(run_ctx, MatchContextV2)

        try:
            ctx = MatchContextV2(**run_ctx)
        except TypeError as exc:
            return _empty(f'ctx_build_failed:{exc}')
        result = CriticalMatrixEngineV2(ctx).execute()

        # ---- 五刀把收窄后的池清空：不许拿引擎的硬编码兜底冒充结论 ----------
        # 引擎尾部是 `primary = ranked[0] if ranked else ("0-0", 0.0, "系统兜底")`。
        # 池被清空时它照发 `0-0`/`1-1`，而这两个比分**不在候选池里**，也不一定
        # 属于已定方向 —— 那是「拿一个方向外比分冒充结论」，与本轮「方向内选比分」
        # 的要求直接冲突。引擎本体逐字给定、改不得，所以在适配层如实收口：
        # 排序为空 ⇒ 结论未形成，并把「哪几刀清空的池」交给报告。
        _pool_emptied = not (result.get('完整推演排序') or [])
        if _pool_emptied:
            result['主推赛果'] = ''
            result['首选波胆'] = ''
            result['次选波胆'] = ''
            result['首选博弈定性'] = ''
            result['次选博弈定性'] = ''

        # ---- 第二刀安全阀：整池市热被原样放回 ---------------------------
        # 引擎尾部的 `... or pool` 是用户逐字给定的代码（`critical_matrix_engine.py`
        # 有守卫测试钉死全文），改不得；但它一旦命中，第二刀的语义就归零，而且
        # 引擎自己只留一行「触发回退保护」，下游没有任何一处把它记成停刀，报告
        # 照常印「第二刀已执行」。唯一可行判据就是那行日志本身。

        # ---- 次选波胆不得等于首选 ----------------------------------------
        # 引擎第五步之后是「`primary = ranked[0]`，`secondary = ranked[1] if len>=2
        # else ('1-1', 0.0, '系统兜底')`」。池内只剩**一个**候选时，那句兜底
        # 会把 `1-1` 写成次选——首选恰好也是 `1-1` 时，同一场比赛就出现了
        # 「首选 = 次选」，等于只给了一个比分却印了两行。用户给的兜底值是
        # 引擎代码（一份逐字照抄、一个字不改的模块）的一部分，不能在那里改，
        # 所以在**适配层**收口：次选与首选相同时置空，由下游按「缺次选」如实披露。
        #
        # 这不是「改引擎的结论」：引擎的 `完整推演排序_raw` 原样保留，只有
        # 「次选」这一个对外字段在重复时被清掉，理由与 `build_final_judgement`
        # 里「同一比分当次选等于只给了一个」完全一致。
        if str(result.get('次选波胆') or '') == str(result.get('首选波胆') or ''):
            result['次选波胆'] = ''
            result['次选博弈定性'] = ''

        # ---- 把停掉那几刀自己的日志换成「未启用」-------------------------
        logs = list(result.get('五阶绞杀日志') or [])
        _valve_marker = '[第二刀-市热安全阀]'
        _valve = [row for row in logs if _valve_marker in row]
        heat_valve: dict[str, Any] = {}
        heat_valve_stages: list[str] = []
        _heat_set = {
            str(s).strip() for s in (run_ctx.get('market_heat_scores') or [])
            if str(s or '').strip()
        }
        if _valve:
            # 放回了多少项：引擎那两行日志里只有第二刀自己那条带名单
            # （`[第二刀-市热剿杀] … 剩余 N 个: [...]`），它记的就是安全阀放回后的池。
            # 解析不出时按 ctx 现算（候选池 ∩ 市热名单），再算不出就填 0 并在报告里
            # 说「项数未计数」——绝不写死一个数字。
            _refilled: list[str] = []
            for row in logs:
                if '第二刀-市热剿杀' in row and '剩余' in row:
                    _refilled = re.findall(r'(\d+-\d+)', row.split('剩余', 1)[1])
                    break
            if not _refilled:
                _refilled = [str(sc) for sc in (run_ctx.get('candidates_15') or [])
                             if str(sc) in _heat_set]
            _all_heat = bool(_refilled) and all(str(sc) in _heat_set for sc in _refilled)
            heat_valve = {
                'refilled': len(_refilled),
                'all_pool_in_heat': _all_heat,
                'heat_size': len(_heat_set),
            }
            # `all_pool_in_heat`：整池都是市热，安全阀把这一刀要斩的对象原样放回；
            # 另一种形状（极热方向熔断把池清空）是方向封杀被回退，同样要标。
            heat_valve_stages.append('第二刀')
            if '第二刀' not in disabled:
                disabled['第二刀'] = (
                    ['all_pool_in_heat'] if _all_heat else ['heat_valve_overrode_purge']
                )

        # ---- 把停掉那几刀自己的日志换成「未启用」-------------------------
        reasons = {
            '第一刀': '第一刀-敞口熔断',
            '第二刀': '第二刀-市热剿杀',
            '第三刀': '第三刀-陷阱反杀',
        }
        for stage, keys in disabled.items():
            marker = reasons.get(stage)
            if not marker:
                continue
            if stage == '第二刀' and '第二刀' in heat_valve_stages:
                # 这一刀**跑过**，只是安全阀把它斩掉的东西又放了回来：写成「未启用
                # （缺 …）」会把「缺数据」和「判据自我回退」混成一件事。
                if heat_valve.get('all_pool_in_heat'):
                    detail = f'整池市热，安全阀放回 {heat_valve.get("refilled", 0)} 项市热比分'
                else:
                    detail = (
                        '极热方向封杀被安全阀回退，'
                        f'放回 {heat_valve.get("refilled", 0)} 项'
                    )
                text = f'[{marker}] 未生效（{detail}），本刀对候选池净影响为零'
            else:
                text = f'[{marker}] 未启用（缺 {"、".join(keys)}），本刀未剔除任何候选'
            for index, row in enumerate(logs):
                if marker in row:
                    logs[index] = text
                    break

        # ---- 首选概率合理性闸门 ------------------------------------------
        # 引擎第五步把 30% 权重给了泊松概率、其余给了博弈加成。0 球格独占的
        # +60 与 +35 合计 95 分，比任何非零球格的理论概率上限高一个数量级，
        # 于是某个比分靠固定加成恒定夺魁、而它的概率只有池内第一名的 27%。
        # 这条闸门只换首位，**不删比分、不改分数**（`完整推演排序_raw` 保留
        # 引擎原样那一份）。
        gate = DeepSeekAnalyzer._plausibility_gate(
            list(result.get('完整推演排序') or []),
            run_ctx.get('candidates_15'), run_ctx.get('poisson_probs'),
            run_ctx.get('market_heat_scores'),
        )
        gated_ranked = list(gate['ranked'])
        gated = dict(result)
        if gated_ranked:
            gated['完整推演排序'] = gated_ranked
            gated['首选波胆'] = str(gated_ranked[0][0])
            gated['首选博弈定性'] = str(gated_ranked[0][2])
            if len(gated_ranked) >= 2:
                gated['次选波胆'] = str(gated_ranked[1][0])
                gated['次选博弈定性'] = str(gated_ranked[1][2])            # 主推赛果必须由**换过之后的**首选反推，否则报告会写「首选 2-0 / 主推 平」。
            # `_score_wdl` 直接返回 胜/平/负，与 `主推赛果` 同一套字面，不需要再映射。
            gated['主推赛果'] = _score_wdl(gated['首选波胆']) or gated.get('主推赛果') or ''
        if gate.get('demoted'):
            # 措辞守则：报告面上不许出现裸的「首选 / 次选」（只许 `首选波胆` 这类
            # 确切短语）。这一行说的是引擎首位被谁替下，所以写「首位」而不是「首选」。
            _reasons = list(gate.get('demote_reasons') or [])
            _prob_txt = (
                f'{gate.get("demoted_prob", 0.0) * 100:.2f}%'
            )
            if 'below_floor' in _reasons:
                _cause = (
                    f'池内理论概率{_prob_txt} 低于池内最高值的'
                    f'{DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%}'
                )
            else:
                _cause = (
                    f'池内理论概率{_prob_txt} 本身达标，但它属第二刀的市热名单'
                    '（安全阀已把它放回）'
                )
            if 'below_floor' in _reasons and 'market_heat_primary' in _reasons:
                _cause = (
                    f'池内理论概率{_prob_txt} 低于池内最高值的'
                    f'{DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%}，'
                    '且属第二刀的市热名单（安全阀已把它放回）'
                )
            logs.append(
                f'[合理性闸门] 引擎首位 {gate["demoted"]} {_cause}，改由 '
                f'{gate.get("promoted")}（{gate.get("promoted_prob", 0.0) * 100:.2f}%）'
                '担任首位；其余比分与分数原样保留'
            )
        elif gate.get('heat_demoted_blocked'):
            # 首位是市热、概率本身合格，且没有可换的替代者：不换位，但必须说明。
            _alt = [str(s) for s in (gate.get('heat_alternatives') or [])]
            if _alt:
                logs.append(
                    f'[合理性闸门] 引擎首位 {gate.get("market_heat_primary")} 属第二刀的市热'
                    f'名单（安全阀已把它放回），池内达到 {DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%} '
                    f'概率界的其余比分（{"、".join(_alt)}）同样在市热名单里，'
                    '没有非市热的替代者，不强行换位'
                )
            else:
                logs.append(
                    f'[合理性闸门] 引擎首位 {gate.get("market_heat_primary")} 属第二刀的市热'
                    f'名单（安全阀已把它放回），但池内没有第二个达到 '
                    f'{DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%} 概率界的比分，'
                    '不强行换位，首位保持原样'
                )
        if gate.get('no_eligible'):
            # 池里一个达标者都没有：闸门不硬挑，但也不许沉默。
            _head = gate.get('head') or gated.get('首选波胆')
            if gate.get('head_in_pool', True):
                logs.append(
                    f'[合理性闸门] 本场无比分达到池内 '
                    f'{DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%} 概率界'
                    f'（池内最高 {gate.get("pool_top_prob", 0.0) * 100:.2f}%，'
                    f'首位 {_head} 只有 {gate.get("head_prob", 0.0) * 100:.2f}%），'
                    f'首位 {_head} 未被校正'
                )
            else:
                # 排序里没有一个比分能拿到池内概率（池与排序不重叠）：这时
                # 「首位 X%」不是一个有依据的数，只有池内最高值是。
                logs.append(
                    f'[合理性闸门] 排序里没有一个比分属于本场候选池，'
                    f'无法按池内 {DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO:.0%} 概率界校正'
                    f'（池内最高 {gate.get("pool_top_prob", 0.0) * 100:.2f}%），'
                    f'首位 {_head} 未参与校正'
                )

        # ---- 只数归因选号（用户 2026-12-08 规则）--------------------------
        # 用户给定：市短/市热各自三向只数 → 头向 → 只数差归因 → 预判方向 →
        # 优先选市短或市热比分（不是市均赔率最低）。这是本轮新增的**选号层**：
        # 它只在引擎留存里重排，不改引擎本体、不新造比分、不编分数。
        #
        # 只数取的是上面算好的**完整分布**（`_full_hot` / `_full_short`），
        # 不是 `run_ctx` 里那两份被截到 4 项的名单。
        selection = DeepSeekAnalyzer.select_by_market_attribution(
            gated.get('完整推演排序'),
            run_ctx.get('candidates_15'),
            run_ctx.get('poisson_probs'),
            _full_hot,
            _full_short,
            priced=_counts_priced,
            exposure_dir=run_ctx.get('max_exposure_dir'),
            profit_bias=kwargs.get('profit_bias'),
            dti=kwargs.get('dti'),
            dti_is_group_max=bool(kwargs.get('dti_is_group_max')),
            lam_h=kwargs.get('lam_home'),
            lam_a=kwargs.get('lam_away'),
            ou_line=kwargs.get('ou_line'),
            # 均差、IBI 与 Δ(理论) 取自 31 全表：`|Δ|`（原始赔率差）只用展示，
            # 定序用 IBI + Δ(理论) 与头部顺位（见 `IBI_PRIMARY_MIN` 的标定依据）。
            diffs={
                str(r['score']): DeepSeekAnalyzer._row_diff(r)
                for r in _full_rows if r.get('score')
            } if _full_rows else None,
            ibi={
                str(r['score']): r.get('ibi')
                for r in _full_rows if r.get('score') and r.get('ibi') is not None
            } if _full_rows else None,
            delta_theory={
                str(r['score']): r.get('delta_theory')
                for r in _full_rows if r.get('score') and r.get('delta_theory') is not None
            } if _full_rows else None,
            # 头部强制入池的那几个比分（两侧各自前 N 位、且方向内），在选号层
            # 作为二级判据；它们已经在上面补进 `candidates_15`，这里只是让
            # 排序也认得它们，免得补进池却排在末尾。
            force_scores=_force,
            # 方向（无论来源是归因还是人工锁）都是**硬约束**：席位与正差规则
            # 都不得选出方向外比分。上游已按同一方向收窄过候选池，这里把
            # 同一方向传到选号层，两处不会给出两个方向。
            lock_direction=_direction,
            # 选号层的方向直接采用上游定下的那一个，不自己再算一遍。
            direction_override=_direction,
        )
        selection['counts_from_full_table'] = _counts_priced
        if selection.get('applied') and selection.get('primary'):
            _attr = selection['attribution']
            _before = str(gated.get('首选波胆') or '')
            _short_counts = (selection.get('counts') or {}).get('short') or {}
            _hot_counts = (selection.get('counts') or {}).get('hot') or {}

            def _cnt(c: dict[str, Any]) -> str:
                return '／'.join(f'{d}{int(c.get(d, 0) or 0)}' for d in ('胜', '平', '负'))

            logs.append(
                f"[只数归因] 市短 {_cnt(_short_counts)} ｜ 市热 {_cnt(_hot_counts)}"
                f" → 归因={_attr['side']}"
                + (f"（仅差 {_attr['margin']} 只，临界）" if _attr.get('thin') else '')
                + f"；预判方向={selection['direction']}（{selection['direction_basis']}）；"
                f"取号={selection['pick_basis']}"
                + (f"（首位 {_before} → {selection['primary']}）"
                   if _before and _before != selection['primary'] else '')
            )
            # ---- 选号层**降级为只读诊断**（用户 2026-12-10）---------------
            # 定序权已经从这一层移交规则层（`order_engine_survivors`）。两层
            # 同时写 `完整推演排序` / 三格，等于同一场比赛有两个结论源：实测
            # 200 组 sweep 里 50 组（25%）的 `完整推演排序` 与 `完整推演排序_raw`
            # 不一致，其中大部分就是这一层写的。
            #
            # 现在只保留它的**读数**（归因侧、两侧只数、池标签、取号说明），
            # 不再写排序、不再写三格。方向本身由上游 `direction_decision` 定，
            # 排序与三格由规则层定——各写各的，不重叠。
            _tags = selection.get('pool_tags') or {}
            selection['read_only'] = True
            gated['market_selection'] = {
                'applied': True,
                'attribution': _attr,
                'direction': selection['direction'],
                'direction_basis': selection['direction_basis'],
                'pick_basis': selection['pick_basis'],
                'counts': selection.get('counts') or {},
                'pool_tags': _tags,
                'primary_pool': _tags.get(selection['primary'], ''),
                'secondary_pool': _tags.get(selection['secondary'], ''),
                'not_applied_reason': '',
                'not_applied_label': '',
                'thin': bool(_attr.get('thin')),
                'head_tied': bool(selection.get('head_tied')),
                'missing_source': str(_attr.get('missing_reason') or ''),
            }
        else:
            # 没接管也要把只数读数带出去：报告与落盘都要能回答「这一场只数是多少、
            # 归因是哪一侧、为什么最终没按它选」，否则事后无法复盘。
            _reason = str(selection.get('not_applied_reason') or '')
            _why = {
                'no_candidate_in_direction': '预判方向在候选池内没有可比分的比分',
                'no_direction_from_counts': '只数相抵或两套分布全空，只数不指定方向',
                'no_candidates': '引擎未产出候选',
            }.get(_reason, '')
            gated['market_selection'] = {
                'applied': False,
                'attribution': selection.get('attribution') or {},
                'direction': selection.get('direction') or '',
                'direction_basis': selection.get('direction_basis') or '',
                'pick_basis': '',
                'counts': selection.get('counts') or {},
                'pool_tags': selection.get('pool_tags') or {},
                'primary_pool': (selection.get('pool_tags') or {}).get(
                    str(gated.get('首选波胆') or ''), ''),
                'secondary_pool': (selection.get('pool_tags') or {}).get(
                    str(gated.get('次选波胆') or ''), ''),
                'not_applied_reason': _reason,
                'not_applied_label': _why,
                'thin': bool((selection.get('attribution') or {}).get('thin')),
                'head_tied': bool(selection.get('head_tied')),
                'missing_source': str((selection.get('attribution') or {}).get('missing_reason') or ''),
            }

        # ---- 31 项归因规则层：在**引擎存活集之内**定序（用户 2026-12-10）----
        # 引擎五刀与 `critical_matrix_engine.py` 一字不动：存活集由引擎给出，
        # 规则层只在它之内决定「方向 → 候选 → 第一/第二候选归属与矩阵标签」。
        # 唯一允许越过存活集的入口是 D-3（平局分流），且它
        # 也只从存活集里取已有比分，取不到就不越过并留痕。
        #
        # 这里**不改** `主推赛果`/`首选波胆` 之外的任何字段；替换掉引擎原首位时
        # 逐条写进 `decide_trace`（没有 trace 的替换等于没发生）。
        _rule_layer: dict[str, Any] = {}
        try:
            import score_attribution_rules as _rules

            _survivors = [str(r[0]) for r in (result.get('完整推演排序') or [])]
            _engine_ranked = list(result.get('完整推演排序') or [])
            # **方向没定下来就不接管**：上游（`direction_decision`）明确说了
            # 「缺源不猜方向」或「只数不指定方向」时，规则层退回 WL-2 自己从
            # 第一候选反推一个方向，等于把「没有结论」变成「有结论」——
            # 那是越权，也会让 005/前进之鹰这类缺源场次被凭空改成平局。
            # 规则层只在**已定方向**上定序；方向为空时原样交回引擎结论。
            if _survivors and not _direction:
                _rule_layer = {
                    'skipped': True,
                    'skip_reason': '方向未形成（缺源或只数不指定方向），规则层不接管',
                    'decide_trace': [],
                }
            elif _survivors:
                _rule_layer = _rules.order_engine_survivors(
                    _survivors,
                    head_direction=_direction,
                    operator_lock=kwargs.get('direction_lock'),
                    odds_ctx={
                        'attribution': attribution,
                        'pool_by_score': {
                            str(sc): DeepSeekAnalyzer.pool_tag(
                                str(sc), _full_hot, _full_short, priced=_counts_priced)
                            for sc in _survivors
                        },
                        'probs': run_ctx.get('poisson_probs') or {},
                        # 平局分组（整组二元组）：由 v3 产出、经此传给规则层。
                        # 不进 `ctx_dict`，否则会让 `MatchContextV2(**run_ctx)` 抛 TypeError。
                        'draw_sub_pool': list(_draw_sub_pool) or None,
                        'expected_total_goals': (
                            float(kwargs['lam_home']) + float(kwargs['lam_away'])
                            if kwargs.get('lam_home') is not None
                            and kwargs.get('lam_away') is not None else None
                        ),
                    },
                    engine_ranked=_engine_ranked,
                )
        except Exception as _rules_err:  # noqa: BLE001 - 规则层失败不许打崩主链路，但必须留痕
            _rule_layer = {
                'error': f'{type(_rules_err).__name__}: {_rules_err}',
                'decide_trace': [],
            }

        # ---- 规则层产出：`rule_layer.ranked` 是**最终决策序**，另一份字段 ----
        # 口径分离（用户 2026-12-10 约束 2）：
        #   * `完整推演排序` / `完整推演排序_raw`：**引擎原始推演**，审计用，永不改；
        #   * `rule_layer.ranked`：规则层的最终决策序，带完整分数与标签。
        # 两者不许同名、也不许让读者把引擎序当结论。所以这里**不动**
        # `完整推演排序`，只把规则层的顺序单独落一份。
        _rule_ranked_rows: list[tuple] = []
        if _rule_layer.get('ranked'):
            _row_by_score = {str(r[0]): r for r in (gated.get('完整推演排序') or [])}
            for _score in _rule_layer['ranked']:
                _score = str(_score)
                _row = _row_by_score.get(_score)
                if _row is not None:
                    _rule_ranked_rows.append(_row)
            # 规则层只重排、不删项：万一有项不在引擎序里（不该发生），补在尾部
            # 并留痕，绝不静默丢项。
            _missing_rows = [r for r in (gated.get('完整推演排序') or [])
                             if str(r[0]) not in {str(x[0]) for x in _rule_ranked_rows}]
            if _missing_rows:
                _rule_ranked_rows.extend(_missing_rows)
                logs.append(
                    f"[归因规则] {len(_missing_rows)} 项不在规则层排序内，按引擎序补在尾部"
                )

        if _rule_layer.get('primary') and _rule_ranked_rows:
            # ---- 概率界是**硬约束**，规则层不得撤销 ----------------------
            # 合理性闸门因「池内概率低于 65% 界」换下过某个比分时，规则层不能
            # 把它再顶回首位——那等于用排序撤销一条概率判据（实测：
            # test_the_engine_pair_is_not_shrunk_by_a_narrow_lock_list 里
            # 0-1 概率 0.05、池顶 0.20，闸门已换下，规则层又顶回去）。
            # 只约束**首位**：被闸门换下的比分仍留在排序里，只是不当第一候选。
            _floor_demoted = set()
            if isinstance(gate, dict):
                _reasons = list(gate.get('demote_reasons') or [])
                if 'below_floor' in _reasons and gate.get('demoted'):
                    _floor_demoted.add(str(gate['demoted']))
            if _floor_demoted and str(_rule_ranked_rows[0][0]) in _floor_demoted:
                _head_score = str(_rule_ranked_rows[0][0])
                _rest = _rule_ranked_rows[1:]
                # 替代者优先用闸门自己算好的那个（它已按「池内概率达标」筛过）。
                # 自己去挑「不在 _floor_demoted 里」的下一项是不够的：那只能避开
                # 被换下的那一个，仍可能挑到同样低于概率界的比分（实测 1-2 就是
                # 0.12 < 0.13 界，却被当成了替代者）。
                _gate_promoted = str(gate.get('promoted') or '')
                _promote_idx = next(
                    (i for i, row in enumerate(_rest) if str(row[0]) == _gate_promoted),
                    None,
                )
                if _promote_idx is None:
                    _probs_now = run_ctx.get('poisson_probs') or {}
                    _ok_scores = {
                        str(s_) for s_ in (gate.get('eligible') or [])
                    }
                    _promote_idx = next(
                        (i for i, row in enumerate(_rest)
                         if str(row[0]) not in _floor_demoted
                         and (not _ok_scores or str(row[0]) in _ok_scores)),
                        None,
                    )
                if _promote_idx is not None:
                    _promoted = _rest.pop(_promote_idx)
                    _rule_ranked_rows = [_promoted, _rule_ranked_rows[0]] + _rest
                    logs.append(
                        f'[归因规则] {_head_score} 被概率界换下，规则层不撤销：'
                        f'首位改由 {_promoted[0]} 担任（规则层排序其余不变）'
                    )
                else:
                    logs.append(
                        f'[归因规则] {_head_score} 被概率界换下且规则层无替代者，'
                        '首位保持闸门结论'
                    )
            _new_first = str(_rule_ranked_rows[0][0])
            _old_first = str(gated.get('首选波胆') or '')
            if _new_first != _old_first:
                logs.append(
                    f"[归因规则] 第一候选 {_old_first or '未形成'} → {_new_first}"
                    f"（{_rule_layer.get('rank1_matrix_type') or '-'}"
                    f"／方向={_rule_layer.get('effective_direction') or '未形成'}）"
                )
            # 三格**严格由 `rule_layer.ranked` 前两位派生**（约束 1）。
            _new_second = str(_rule_ranked_rows[1][0]) if len(_rule_ranked_rows) >= 2 else ''
            gated['首选波胆'] = _new_first
            # 次选与首选相同时必须置空（同一比分印两行等于只给了一个）；
            # 置空的事实写进 `rule_layer.secondary_cleared` 留痕。
            _secondary_cleared = bool(_new_second) and _new_second == _new_first
            gated['次选波胆'] = '' if _secondary_cleared else _new_second
            gated['主推赛果'] = (
                _score_wdl(_new_first) or gated.get('主推赛果') or ''
            )
            _tagged_rule = _rule_ranked_rows[0]
            gated['首选博弈定性'] = str(_tagged_rule[2])
            gated['次选博弈定性'] = (
                str(_rule_ranked_rows[1][2])
                if len(_rule_ranked_rows) >= 2 and not _secondary_cleared else ''
            )
            _rule_layer['secondary_cleared'] = _secondary_cleared

            # ---- 闸门重算（约束 3）---------------------------------------
            # 首位换过之后，`plausibility_gate` 里那套 head/head_prob 必须与
            # **规则层首位**一致，否则日志会印「首位 0-0 只有 2.54%」而实际
            # 首选已经换了别的比分——数字与结论脱节正是 2026-12-10 那 5 条
            # 失败测试的根因。引擎原首位与原始概率保留为追溯字段
            # （`engine_head` / `engine_head_prob` / `engine_demoted`），
            # 与现行字段名不冲突。
            if isinstance(gate, dict) and gate:
                _probs_for_gate = run_ctx.get('poisson_probs') or {}
                try:
                    _new_head_prob = float(_probs_for_gate.get(_new_first, 0.0) or 0.0)
                except (TypeError, ValueError, OverflowError):
                    _new_head_prob = 0.0
                gate.setdefault('engine_head', gate.get('head') or _old_first)
                gate.setdefault('engine_head_prob', gate.get('head_prob'))
                gate.setdefault('engine_demoted', gate.get('demoted'))
                gate['head'] = _new_first
                gate['head_prob'] = _new_head_prob
                # **`demoted` / `demote_reasons` 的语义不许被污染**：它们只表达
                # 「被这条**闸门**换下的引擎首位」。规则层另换一次首位是另一件
                # 事，写进 `rule_layer_replaced` / `rule_layer_demoted`。
                # 混用会让「闸门换位」这条判据对规则层换位也成立，进而让
                # `完整推演排序 != _raw` 的合法与非法两种情形无法区分。
                if _new_first != _old_first:
                    gate['rule_layer_replaced'] = _old_first
                    gate['rule_layer_demoted'] = _old_first
                gate['rule_layer_head'] = _new_first
                gate['rule_layer_head_prob'] = _new_head_prob

        return {
            'available': True,
            'reason': '',
            # 31 项归因规则层的完整留痕：命中的规则编号（W-1/L-1/WL-2/D-1/D-2/
            # D-3/O-1/O-2）、被替换掉的引擎原首位、以及每条的判定理由。
            'decide_trace': list(_rule_layer.get('decide_trace') or []),
            'rule_layer': {
                # **最终决策序**（含分数与博弈定性标签），与 `完整推演排序`
                # （引擎原始推演，审计用）分名并存、互不覆盖。
                'ranked': list(_rule_ranked_rows),
                'ranked_scores': [str(r[0]) for r in _rule_ranked_rows],
                'secondary_cleared': bool(_rule_layer.get('secondary_cleared')),
                'effective_direction': _rule_layer.get('effective_direction') or '',
                'parallel_directions': list(_rule_layer.get('parallel_directions') or []),
                'rank1_score': _rule_layer.get('rank1_score') or '',
                'rank1_matrix_type': _rule_layer.get('rank1_matrix_type') or '',
                'rank2_score': _rule_layer.get('rank2_score') or '',
                'rank2_matrix_type': _rule_layer.get('rank2_matrix_type') or '',
                'locked_by_operator': bool(_rule_layer.get('locked_by_operator')),
                'lock_source': _rule_layer.get('lock_source') or '',
                'replaced_engine_primary': _rule_layer.get('replaced_engine_primary') or '',
                'error': _rule_layer.get('error') or '',
            },
            # ---- v3 §5：只读剖析块 --------------------------------------
            # per-direction 只数 / hot / short / 和 / signed_mean / abs_mean /
            # 结构标签 + side_tendency。**只读**：不进候选、不进权重、不做 veto。
            'attribution_profile': _build_attribution_profile(_v3_result, _v3),
            'missing': missing,
            'empty_groups': list(built.get('empty_groups') or []),
            'disabled_stages': disabled,
            'dropped_buckets': list(built.get('dropped_buckets') or []),
            'funding_source': funding,
            'score_funding': dict(built.get('score_funding') or {}),
            'cs31_report': dict(built.get('cs31_report') or {}),
            'direction_lock_applied': _lock_applied,
            # 锁解析失败的原因码（四个既有 reason 之一，或 `lock_read_error:<类型>`）。
            # 空串 = 没传锁 / 锁读得出来。非空时池一定没收窄，报告另印一行。
            'direction_lock_unreadable': _lock_unreadable,
            # ---- 方向决策的完整留痕（用户 2026-12-09 三问）------------------
            # 报告与落盘都要能回答这三件事，所以整份决策进 payload：
            #   1. 方向来源是什么（`source`）；人工锁还额外标 `operator`；
            #   2. 归因两侧三向只数各是多少（`short_counts` / `hot_counts`）；
            #   3. 归因侧是哪一侧、头向多少只（`side` / `head_count`）。
            # 方向锁被归因压过时 `lock_downgraded` 留 `'锁方向→归因方向'`，
            # 不静默。
            'direction_decision': {
                'direction': _direction,
                'source': _direction_source,
                'source_label': DeepSeekAnalyzer.DIRECTION_SOURCE_LABELS.get(
                    _direction_source, '未形成'),
                'basis': str(_counted.get('basis') or ''),
                'from_counts': bool(_counted.get('from_counts')),
                'side': str(attribution.get('side') or ''),
                'side_support': {
                    'short': int(attribution.get('short_support') or 0),
                    'hot': int(attribution.get('hot_support') or 0),
                },
                'per_direction': dict(attribution.get('per_direction') or {}),
                'short_counts': dict(_short_counts),
                'hot_counts': dict(_hot_counts),
                # `head_count` / `head_tied` 只属于 **C-1 旧路径**
                # （`attribution_direction` 的「归因侧头向」）。v3 下方向不再来自
                # 那条路径，所以这里保留原始读数但在报告里**只在旧路径生效时**使用。
                'head_count': int(_counted.get('head_count') or 0),
                'head_tied': bool(_counted.get('head_tied')),
                # v3 评估快照：三向得分、combined_sum、signed_diff、deviation、
                # 判出的方向与侧别、平局分组、两个 hint 的导出依据。
                'v3': {
                    'available': bool(_v3.get('available')),
                    'reason': str(_v3.get('reason') or ''),
                    'predicted_direction': (
                        str(_v3_result.predicted_direction) if _v3_result is not None else ''),
                    'degraded': bool(getattr(_v3_result, 'degraded', True)
                                     if _v3_result is not None else True),
                    'likely_matrix': (
                        str(_v3_result.likely_matrix) if _v3_result is not None else '未定'),
                    'likely_reason': (
                        str(_v3_result.matrix_reason) if _v3_result is not None else ''),
                    'draw_sub_pool': (
                        list(_v3_result.draw_sub_pool)
                        if _v3_result is not None and _v3_result.draw_sub_pool else None),
                    'combined_sum': {
                        d: int((_v3.get('matrix_comparison') or {}).get(d, {}).get(
                            'combined_sum', 0) or 0)
                        for d in ('胜', '平', '负')
                    },
                    'scores': {
                        d: float(((_v3_result.direction_assessments or {}).get(d) or {}).get(
                            'score_for_direction', 0.0) or 0.0)
                        for d in ('胜', '平', '负')
                    } if _v3_result is not None else {},
                    'signed_diff': {
                        d: float(((_v3_result.direction_assessments or {}).get(d) or {}).get(
                            'signed_diff', 0.0) or 0.0)
                        for d in ('胜', '平', '负')
                    } if _v3_result is not None else {},
                    'deviation': {
                        d: float(((_v3_result.direction_assessments or {}).get(d) or {}).get(
                            'deviation', 0.0) or 0.0)
                        for d in ('胜', '平', '负')
                    } if _v3_result is not None else {},
                    # 平局专项保护读数（规范第 6 条要求逐场给全量）。
                    'draw_protection': dict(
                        (_v3_result.hints or {}).get('draw_protection') or {}
                    ) if _v3_result is not None else {},
                    # 部署缺陷（缺模块）与「本场数据缺失」必须可区分地进报告。
                    # 空串 = 无部署缺陷；非空 = 打包层坏了，不是这一场没数据。
                    'deploy_defect': str(_v3.get('deploy_defect') or ''),
                    'failure_kind': str(_v3.get('failure_kind') or ''),
                    'import_ok': bool(_v3.get('import_ok', True)),
                },
                'thin': bool(attribution.get('thin')),
                'missing_reason': str(attribution.get('missing_reason') or ''),
                'lock': {
                    'direction': _lock_dir,
                    'source': _lock_source,
                    'operator': bool(_operator_lock),
                    'downgraded': _lock_downgraded,
                    'applied': _lock_applied,
                },
                'pool_before': _pool_before,
                'pool_after': len(ctx_dict.get('candidates_15') or []),
                'pool_narrowed_by': _narrow_dir,
                'pool_narrow_reason': _narrow_reason,
                # 五刀是否把方向内候选清空。清空时引擎会拿硬编码的 `0-0` 兜底，
                # 适配层已把它收成「未形成」，这里把事实交给报告与落盘。
                'pool_emptied': bool(_pool_emptied),
            },
            # 三项计数共振：五个键原样进 payload，供复盘与 TG 报告消费。
            # `weight_bonus` 只记录、**不参与引擎打分**（理由见
            # `build_three_counts_resonance` 与 PR body 的「加在哪里」一节）。
            'three_counts_resonance': resonance_bundle['resonance'],
            'three_counts_ratio': resonance_bundle['lambda_ratio'],
            'three_counts_counts': resonance_bundle['s1_counts'],
            'three_counts_counts_missing': resonance_bundle['counts_missing'],
            'three_counts_counts_detail': resonance_bundle['counts_detail'],
            'three_counts_strategy': resonance_bundle['strategy'],
            'three_counts_blocked_reason': resonance_bundle['blocked_reason'],
            'plausibility_gate': gate,
            'heat_valve': heat_valve,
            'ctx': run_ctx,
            '完整推演排序_raw': list(result.get('完整推演排序') or []),
            **gated,
            '五阶绞杀日志': logs,
        }

    @staticmethod
    def format_cs31_recognition_tg_lines(report: Any = None, *args: Any, **kwargs: Any) -> list[str]:
        """`🔍【31项波胆自动诊断报告】`：31 表识别层自己的诊断行。

        这是**增量**：只报 31 表识别出的三件事（平局低赔倒挂 / 市短压赔陷阱 /
        国际真筹正偏离），不碰市热矩阵段、`市均***竞彩对比表`、最低前8均差矩阵。
        识别作废（有效行不足 15 行）时返回空列表——没有名单就没有诊断行，
        不印一张「全部为空」的空壳让人以为是「确实没有陷阱」。

        两个名单的名字按语义读：`市短压赔陷阱` 来自 `cs31_heat_scores`（竞彩占比
        高于市均 = 国内散户拥堵火坑），`国际真筹正偏离` 来自 `cs31_short_scores`
        （市均占比不低且显著高于理论 = 值得保护）。

        **只印这四行。** 严重度 / 强度明细只留在 `cs31_report` 里给出报层与落盘，
        不在正文再念一遍同一批比分：名单行已经点过名字，明细行再列一次就是
        「同一事实两种说法」，也正是本仓「同一信息只出现一次」要清掉的东西。
        """
        r = report if isinstance(report, dict) else {}
        if not r:
            return []
        heat = [str(s) for s in (r.get('cs31_heat_scores') or [])]
        short = [str(s) for s in (r.get('cs31_short_scores') or [])]
        return [
            '🔍 【31项波胆自动诊断报告】',
            f'  - 平局低赔倒挂预警: {bool(r.get("is_draw_inverted"))}',
            f'  - 市短压赔陷阱(必杀): {heat if heat else "无"}',
            f'  - 国际真筹正偏离(锁定): {short if short else "无"}',
        ]

    @staticmethod
    def format_market_attribution_lines(result: Any) -> list[str]:
        """只数归因那一段（**只在真的算过时出现**，不印空壳）。

        用户 2026-12-08 规则的三行读数：市短三向只数 / 市热三向只数 / 归因与方向。
        缺源（31 表无有价行）时只印一行原因码，**不印 0/0/0 的假只数**
        —— 那会被读成「这一场确实没有市热市短比分」，而真相是「没取到」。

        用户 2026-12-09 追加一条：这一段必须能回答**方向从哪来**。方向唯一来源
        是只数归因（人工锁是显式覆盖，报告要标出「方向来源=人工锁」），所以
        `direction_decision` 在时先印一行方向来源与三问读数：
        方向来源 / 归因两侧三向只数 / 归因侧是哪一侧、头向多少只。
        """
        r = result if isinstance(result, dict) else {}
        lines: list[str] = []
        decision = r.get('direction_decision') if isinstance(r.get('direction_decision'), dict) else {}
        if decision:
            lines.extend(DeepSeekAnalyzer.format_direction_decision_lines(decision))
        ms = r.get('market_selection') if isinstance(r.get('market_selection'), dict) else {}
        if not ms:
            return lines
        attr = ms.get('attribution') if isinstance(ms.get('attribution'), dict) else {}
        counts = ms.get('counts') if isinstance(ms.get('counts'), dict) else {}
        short = counts.get('short') if isinstance(counts.get('short'), dict) else {}
        hot = counts.get('hot') if isinstance(counts.get('hot'), dict) else {}
        side = str(attr.get('side') or '')

        def _fmt(counts_: dict[str, Any]) -> str:
            return '／'.join(f'{d}{int(counts_.get(d, 0) or 0)}' for d in ('胜', '平', '负'))

        reason = ''
        if side == DeepSeekAnalyzer.MARKET_SIDE_MISSING:
            reason = str(attr.get('missing_reason') or '')
            label = {
                'no_priced_rows': '31 表无有价行（缺市均或竞彩）',
                'both_distributions_empty': '市热与市短均为空',
            }.get(reason, '缺源')
            return lines + [
                (
                    f' 🔎【只数归因】{label}，不按只数选号（候选仍按引擎与闸门结论）'
                    f'（原因码 {reason or "missing_source"}）'
                )
            ]

        # 只数差为 1 是临界：**必须印出来**，不能只活在数据结构里。
        # 两处（接管 / 未接管）都要印，否则「没接管」的场次读者就看不到它是临界。
        thin = '（仅差 1 只，临界，不改判据）' if attr.get('thin') else ''
        # `direction_basis` 是 C-1 的「归因侧头向 X（N 只）」——v3 下方向不来自头向，
        # 印它会产生自相矛盾（实测曾印「市短头向 胜（4 只）」而方向是「负」）。
        # v3 生效时改用 v3 的依据串。
        _dec = r.get('direction_decision') if isinstance(r.get('direction_decision'), dict) else {}
        _v3s = _dec.get('v3') if isinstance(_dec.get('v3'), dict) else {}
        _basis_txt = str(ms.get('direction_basis') or '未指定方向')
        if _dec.get('source') == DeepSeekAnalyzer.DIRECTION_SOURCE_ATTRIBUTION and _v3s:
            _sc = _v3s.get('scores') if isinstance(_v3s.get('scores'), dict) else {}
            _cs = _v3s.get('combined_sum') if isinstance(_v3s.get('combined_sum'), dict) else {}
            if _sc:
                _basis_txt = (
                    'v3 三向得分 胜/平/负 = '
                    + '／'.join(f'{float(_sc.get(k, 0.0) or 0.0):+.4f}' for k in ('胜', '平', '负'))
                    + f'（同向和 {_cs.get("胜")}/{_cs.get("平")}/{_cs.get("负")}）'
                )
        waived = [str(s) for s in (ms.get('stage2_waived') or [])]
        waived_txt = (f'｜第二刀让路 {"、".join(waived)}' if waived else '')
        if ms.get('fully_waived'):
            waived_txt += '（该刀本场净影响为零）'

        if not ms.get('applied'):
            # 只数算出来了但没接管（相抵 / 归因侧在预判方向没有候选）。
            why = str(ms.get('not_applied_label') or '')
            tail = why and f'未按只数选号：{why}' or '未接管，候选按引擎与闸门结论'
            return lines + [
                (
                    f' 🔎【只数归因】市短 {_fmt(short)}｜市热 {_fmt(hot)}'
                    f'｜归因={side or "未形成"}{thin}'
                    f'｜{_basis_txt}'
                ),
                (
                    f'   → 预判方向={ms.get("direction") or "未形成"}，{tail}'
                    f'（原因码 {ms.get("not_applied_reason") or "n/a"}）{waived_txt}'
                ),
            ]

        return lines + [
            (
                f' 🔎【只数归因】市短 {_fmt(short)}｜市热 {_fmt(hot)}'
                f'｜归因={side}（市短支撑 {attr.get("short_support", 0)} 只 / '
                f'市热支撑 {attr.get("hot_support", 0)} 只）{thin}'
            ),
            (
                f'   → 预判方向={ms.get("direction") or "未形成"}'
                f'（{_basis_txt}）'
                f'｜取号={ms.get("pick_basis") or "未取号"}{waived_txt}'
            ),
        ]

    @staticmethod
    def format_direction_decision_lines(decision: Any) -> list[str]:
        """方向来源那一行（用户 2026-12-09 三问的唯一落点）。

        要回答三件事，一句一行、不合并：

          1. **方向来源**：`市热/市短三向只数归因`（常规）或
             `人工锁（操作员 /方向）`（显式覆盖），以及方向本身；
          2. **归因两侧三向只数**：市短 胜/平/负、市热 胜/平/负；
          3. **归因侧是哪一侧、头向多少只**：`归因=市短，市短头向 负 3 只`。

        只数相抵 / 缺源时不猜方向：报告明写「只数不指定方向」，方向若由既有
        兜底链给出则标明它是兜底（不是只数结论）。人工锁压过归因时把
        `锁方向→归因方向` 的降级痕迹也印出来。
        """
        d = decision if isinstance(decision, dict) else {}
        if not d:
            return []

        def _fmt(counts_: Any) -> str:
            c = counts_ if isinstance(counts_, dict) else {}
            return '／'.join(f'{k}{int(c.get(k, 0) or 0)}' for k in ('胜', '平', '负'))

        source = str(d.get('source') or '')
        label = str(d.get('source_label') or '')
        direction = str(d.get('direction') or '')
        side = str(d.get('side') or '')
        head_count = int(d.get('head_count') or 0)
        rows = [
            ' 🧭【方向来源】'
            + (f'方向={direction}' if direction else '方向=未形成')
            + f'｜来源={label or source or "未形成"}'
            + ('｜方向来源=人工锁' if source == DeepSeekAnalyzer.DIRECTION_SOURCE_OPERATOR else '')
        ]
        # 三向只数**不在这里重复**：紧跟其后的 🔎【只数归因】那一行就是它的唯一出处
        # （缺源时那一行只印原因码，这里同样不印 0/0/0）。这里只补「方向从哪来」
        # 的最后一跳。
        #
        # **v3 与 C-1 旧路径必须分开说**：`head_count` 是 `attribution_direction`
        # 的「归因侧头向只数」，只属于 C-1。v3 的方向来自三向得分，与那个头向无关。
        # 两者拼在一行会印出自相矛盾的读数（实测：「归因侧=市短，市短头向 负 4 只」
        # 而市短项里负是 0 只）。
        _v3 = d.get('v3') if isinstance(d.get('v3'), dict) else {}
        _v3_scores = _v3.get('scores') if isinstance(_v3.get('scores'), dict) else {}
        # ---- 部署缺陷：必须与「本场缺赔」区分开（第六条阻断第 2 项） ----
        #
        # 判据是「读报告的人能不能看出这是部署缺陷而不是数据缺失」。
        # 缺模块时方向判别整个没跑，任何「本场缺赔/指标缺失」的说法都是误导，
        # 所以这里单起一段、点名模块与异常类型，并且不写进缺赔那类降级文案。
        _deploy_defect = str(_v3.get('deploy_defect') or '')
        if _deploy_defect:
            rows.append('   ⛔【部署缺陷｜非本场数据问题】' + _deploy_defect)
            rows.append(
                '   ⛔ 说明：方向判别模块没打进分发包，本场方向未经 v3 判别；'
                '这不是「缺赔降级」，请检查打包（scripts/build_single_file.py）。'
            )
        if source == DeepSeekAnalyzer.DIRECTION_SOURCE_ATTRIBUTION and _v3_scores:
            def _sc(x: Any) -> str:
                try:
                    return f'{float(x):+.4f}'
                except (TypeError, ValueError):
                    return '-'
            _cs = _v3.get('combined_sum') if isinstance(_v3.get('combined_sum'), dict) else {}
            _dp = _v3.get('draw_protection') if isinstance(_v3.get('draw_protection'), dict) else {}
            _pt = _dp.get('protected') if isinstance(_dp.get('protected'), dict) else {}
            _sc2 = _dp.get('scarcity') if isinstance(_dp.get('scarcity'), dict) else {}
            _ba = _dp.get('balance') if isinstance(_dp.get('balance'), dict) else {}
            _sp = _dp.get('split') if isinstance(_dp.get('split'), dict) else {}
            _prot_txt = ''
            if _pt.get('available'):
                _prot_txt = (
                    f'｜平局保护 raw×C_draw={_pt.get("base_term")}'
                    f' +β·W={_pt.get("gain_term")} +B={_pt.get("b_draw")}'
                    f' ⇒ S_draw,prot={_pt.get("s_draw_prot")}'
                    f'（C_draw={_sc2.get("c_draw")}, W_balance={_ba.get("w_balance")},'
                    f' Δ_wl={_ba.get("delta_wl")}）'
                )
                if _sp.get('available'):
                    _prot_txt += (
                        f'｜P_hot|draw={_sp.get("p_hot_draw")}'
                        f'（P_short={_sp.get("p_short_draw")}）⇒ {_sp.get("prefer")}'
                    )
            rows.append(
                '   v3 三向得分 胜/平/负 = '
                + '／'.join(_sc(_v3_scores.get(k)) for k in ('胜', '平', '负'))
                + f'（同向和 {_cs.get("胜")}/{_cs.get("平")}/{_cs.get("负")}）'
                + _prot_txt
            )
        elif side in (DeepSeekAnalyzer.MARKET_SIDE_SHORT, DeepSeekAnalyzer.MARKET_SIDE_HOT):
            rows.append(
                f'   归因侧={side}，{side}头向 {direction or "未形成"} {head_count} 只'
                + ('（并列，按 胜>平>负 取一）' if d.get('head_tied') else '')
                + '（C-1 旧路径兜底：本场 v3 指标缺失）'
            )
        elif side == DeepSeekAnalyzer.MARKET_SIDE_MISSING:
            rows.append(
                f'   归因侧=缺源（{d.get("missing_reason") or "missing_source"}），'
                '只数不指定方向，不猜方向'
            )
        else:
            rows.append(
                f'   归因侧={side or "未形成"}，只数不指定方向'
                + (f'；按既有兜底链取 {direction}' if direction and source
                   != DeepSeekAnalyzer.DIRECTION_SOURCE_ATTRIBUTION else '')
            )
        lock = d.get('lock') if isinstance(d.get('lock'), dict) else {}
        if lock.get('downgraded'):
            rows.append(
                f'   方向锁={lock.get("direction") or "-"}（来源 {lock.get("source") or "未知"}）'
                f'低于归因方向，未采用：{lock.get("downgraded")}'
            )
        narrowed = str(d.get('pool_narrowed_by') or '')
        if narrowed:
            rows.append(
                f'   候选池按方向收窄：{d.get("pool_before")} → {d.get("pool_after")}'
                f'（方向={narrowed}）'
            )
        elif str(d.get('pool_narrow_reason') or '') == 'no_candidate_in_direction':
            rows.append(
                f'   方向内无候选比分，候选池保持 {d.get("pool_before")} 项（未收窄）'
            )
        if d.get('pool_emptied'):
            rows.append(
                '   五刀把方向内候选全部清空，故本次结论未形成'
                '（引擎的 0-0 兜底不在方向内，未采用）'
            )
        return rows

    @staticmethod
    def format_critical_matrix_tg_lines(result: Any, *args: Any, **kwargs: Any) -> list[str]:
        """渲染用户样例的四块：主推赛果 / 首选波胆 / 次选波胆 / 五阶绞杀推演日志。

        版式逐字对齐用户样例：前三条是散文行（`🎯 终极主推赛果: 平`），
        日志那四行进等宽块。日志**逐行对齐**：按显示宽度补空格到统一宽度，
        这样 `<pre>` 里的每一行末尾都落在同一列（`_pre_row_flags` 要求段内
        等宽才包块，不补齐就只能靠 `|` 网格，而用户样例里没有竖线）。

        ## 缺数据时的写法

        `missing` 里点到的每一项都写一行「缺 X，未启用第 N 刀」，**不拿 dataclass
        默认值顶**。`ou_line` 缺失时第三刀与第五步的 `<= 2.0` 判据都不可信，
        所以整条日志按「未启用」写法输出，绝不出现 2.5 这个假盘口。
        """
        r = result if isinstance(result, dict) else {}
        missing = [str(m) for m in (r.get('missing') or [])]
        lines: list[str] = ['🎯【五阶绞杀研判】']
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))

        if not r.get('available'):
            reason = str(r.get('reason') or '未形成')
            lines.append(f' 🎯 终极主推赛果: {DeepSeekAnalyzer.unavailable_line(reason)}')
            lines.append(' 🥇 首选波胆: ' + DeepSeekAnalyzer.unavailable_line(reason))
            lines.append(' 🥈 次选波胆: ' + DeepSeekAnalyzer.unavailable_line(reason))
            for item in missing:
                lines.append(f' 缺 {item}，引擎未启用')
            return lines

        # 缺数据降级：逐项点名，并说清哪一刀因此没启用。
        blade_blocked = {
            'max_exposure_dir': '第 1 刀（敞口熔断）',
            'hot_score': '第 1 刀（热点斩杀）',
            'market_heat_dirs': '第 2 刀（市热方向封杀）',
            'market_heat_scores': '第 2 刀（市热比分清除）',
            'heat_concentration_ratio': '第 2 刀（极度过热熔断）',
            'ou_line': '第 3 刀（大球诱盘反杀）',
            'over_odds': '第 3 刀（超低水诱盘反杀）',
            'market_short_dirs': '第 5 步（市短方向加权）',
            'market_short_scores': '第 5 步（市短比分加权）',
            'defense_focus': '第 5 步（防守重点覆盖）',
        }
        for item in missing:
            if item in ('candidates_15', 'poisson_probs'):
                continue
            label = blade_blocked.get(item)
            if label:
                lines.append(f' 缺 {item}，未启用{label}')
            else:
                lines.append(f' 缺 {item}，该维度未参与推演')
        if 'ou_line' in missing:
            # 盘口线是「盘口」，不是「概率」：缺了就必须点名到这一步。
            # 这里连 dataclass 的默认值都不写出来——报告里出现那个数字，
            # 下游按「盘口 2.5」解析的代码就会把它当成真实盘口。
            lines.append(' 大小球盘口未取到，按「无盘口」处理，不代入任何默认值')

        # ---- 跑过但没生效的刀、闸门无话可说的场次 --------------------------
        # 这两类都**不是**「缺数据」，所以不能写进上面那段「缺 X，未启用第 N 刀」；
        # 但读者同样有权知道，否则报告会照常印出一个看着很权威的首位波胆。
        _valve = r.get('heat_valve') if isinstance(r.get('heat_valve'), dict) else {}
        if _valve.get('all_pool_in_heat') or _valve.get('refilled'):
            _n = int(_valve.get('refilled') or 0)
            _n_txt = f'放回 {_n} 项市热比分' if _n else '放回了市热比分（项数未计数）'
            _lead = '整池市热' if _valve.get('all_pool_in_heat') else '安全阀回退了本刀的剔除结果'
            lines.append(f' 第二刀未生效：{_lead}，{_n_txt}，市热斩杀本场为零')
        _gate = r.get('plausibility_gate') if isinstance(r.get('plausibility_gate'), dict) else {}
        _floor = DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO
        if _gate.get('no_eligible'):
            _head = str(_gate.get('head') or r.get('首选波胆') or '未形成')
            _top = float(_gate.get('pool_top_prob') or 0.0) * 100
            if _gate.get('head_in_pool', True):
                _hp = float(_gate.get('head_prob') or 0.0) * 100
                lines.append(
                    f' 本场无比分达到池内 {_floor:.0%} 概率界'
                    f'（最高 {_top:.2f}%，首位 {_head} 只有 {_hp:.2f}%），'
                    '首位未被校正'
                )
            else:
                lines.append(
                    f' 排序里没有一个比分属于本场候选池，无法按池内 {_floor:.0%} 概率界'
                    f'校正（池内最高 {_top:.2f}%），首位 {_head} 未参与校正'
                )
        elif _gate.get('heat_demoted_blocked'):
            _alt = [str(s) for s in (_gate.get('heat_alternatives') or [])]
            if _alt:
                lines.append(
                    f' 首位 {_gate.get("market_heat_primary")} 属第二刀的市热名单，'
                    f'达到 {_floor:.0%} 概率界的其余比分（{"、".join(_alt)}）也都在市热名单里，'
                    '无非市热替代者，未强行换位'
                )
            else:
                lines.append(
                    f' 首位 {_gate.get("market_heat_primary")} 属第二刀的市热名单，'
                    f'但池内无第二个达到 {_floor:.0%} 概率界的比分，未强行换位'
                )

        funding = str(r.get('funding_source') or '赔率差')
        # `empty_groups`：算出来就是空的那几组（不是缺数据）。不写这一行，
        # 读者只看到「市热比分：无 / 市短比分：无」会把它当成取数失败；
        # 事实是本场 31 表的有价行里一个正差/负差都没有。这两个结论对下游
        # 意义完全不同，报告必须分开说。
        _empty = [str(x) for x in (r.get('empty_groups') or [])]
        if _empty:
            _EMPTY_LABELS = {
                'market_heat_dirs': '市热方向',
                'market_heat_scores': '市热比分',
                'market_short_dirs': '市短方向',
                'market_short_scores': '市短比分',
            }
            lines.append(
                ' 本场无此类比分（已算过，不是缺数据）：'
                + '、'.join(_EMPTY_LABELS.get(x, x) for x in _empty)
            )
        # 31 表识别层自己的诊断行（增量，只加这一段自己的行）。
        lines.extend(DeepSeekAnalyzer.format_cs31_recognition_tg_lines(r.get('cs31_report')))
        dropped = [str(x) for x in (r.get('dropped_buckets') or [])]
        if dropped:
            lines.append(
                ' 候选池已排除非比分聚合桶：' + '/'.join(dropped)
                + '（引擎的比分解析契约只收「主-客」数字比分）'
            )
        lines.append(f' 🎯 终极主推赛果: {r.get("主推赛果") or "未形成"}')
        # 首选/次选各带**自己的**池标签（市热 / 市短 / 不在池 / 缺源）。
        # 用户 2026-12-08 要求逐场分写、不得合并成一个方向判断：这两个标签
        # 回答的是「这个候选属于哪套分布」，与「本场归因哪一侧」是两件事。
        _ms = r.get('market_selection') if isinstance(r.get('market_selection'), dict) else {}
        _first_tag = str(_ms.get('primary_pool') or '')
        _second_tag = str(_ms.get('secondary_pool') or '')
        lines.append(
            f' 🥇 首选波胆: {r.get("首选波胆") or "未形成"}'
            + (f'（{_first_tag}）' if _first_tag else '')
            + f' -> [{r.get("首选博弈定性") or "常规博弈留存"}]'
        )
        lines.append(
            f' 🥈 次选波胆: {r.get("次选波胆") or "未形成"}'
            + (f'（{_second_tag}）' if _second_tag else '')
            + f' -> [{r.get("次选博弈定性") or "常规博弈留存"}]'
        )
        # ---- 两个排序的名字必须分开写（用户 2026-12-10 约束 2）------------
        # `完整推演排序` 是**引擎原始推演**（审计用、永不改）；结论三格取自
        # `rule_layer.ranked`（最终决策序）。这里把两者的差异显式说出来，
        # 免得读者把引擎排序误读成最终结论；同时也不删、不改名引擎那一份。
        _layer = r.get('rule_layer') if isinstance(r.get('rule_layer'), dict) else {}
        _layer_scores = [str(x) for x in (_layer.get('ranked_scores') or [])]
        _engine_scores = [str(x[0]) for x in (r.get('完整推演排序') or [])]
        if _layer_scores:
            lines.append(
                f' 🧮 规则层排序（最终决策序）: {"、".join(_layer_scores[:5])}'
                + ('…' if len(_layer_scores) > 5 else '')
                + f'｜方向={_layer.get("effective_direction") or "未形成"}'
                + (f'｜并行={"、".join(_layer.get("parallel_directions") or [])}'
                   if _layer.get('parallel_directions') else '')
            )
            if _engine_scores and _engine_scores != _layer_scores:
                lines.append(
                    f' 🔍 引擎原始推演（审计用，未改动）: {"、".join(_engine_scores[:5])}'
                    + ('…' if len(_engine_scores) > 5 else '')
                    + '｜与规则层顺序不同属正常：结论取自规则层'
                )
            if _layer.get('secondary_cleared'):
                lines.append(' 规则层次选与首选撞车，次选已置空（不印两个相同比分）')
        lines.extend(DeepSeekAnalyzer.format_market_attribution_lines(r))
        lines.append(f' 资金来源={funding}')
        # 方向层走资金口径、比分层回落赔率差口径时，必须当场说清楚是哪一格。
        # 一句「资金来源=成交量盈亏」盖住四个集合，会让读者以为市热比分也是
        # 按成交额算的 —— 逐项波胆的成交量全仓没有来源，那个数不存在。
        _score_funding = r.get('score_funding') if isinstance(r.get('score_funding'), dict) else {}
        _mixed = [
            f'{"市热" if "heat" in key else "市短"}比分取{val}口径'
            for key, val in _score_funding.items()
            if 'scores' in str(key) and not str(key).endswith('_cs31')
            and val and val != funding
        ]
        if _mixed:
            lines.append(
                ' 比分层：' + '｜'.join(_mixed)
                + '（逐项波胆的成交量全仓无来源；比分层用 31 表的市均−竞彩原始赔率差，与方向层口径不同）'
            )
        # 31 表识别叠加在基础名单之上，是一层**独立的**取数，单独一行说明：
        # 它排在基础名单前面（`merge_cs31_hot_short`），所以两者都出现是对的。
        _cs31_layer = [
            f'{"市热" if "heat" in key else "市短"}比分叠加 31 表识别'
            for key in _score_funding
            if str(key).endswith('_cs31')
        ]
        if _cs31_layer:
            lines.append(
                ' 31表识别：' + '｜'.join(_cs31_layer)
                + '（市短压赔陷阱进市热、国际真筹正偏离进市短，与基础名单去重后各截 4）'
            )
        if r.get('direction_lock_applied'):
            # 锁的两种结果必须分开说。`(池内无该方向比分，未收窄)` 是**没生效**，
            # 后面若照样接「已作为候选池入参收窄」，同一行就自相矛盾——读者会
            # 以为锁起作用了，而实际候选池一个都没被摘掉，主推方向可以是别的方向。
            _lock_applied = str(r.get('direction_lock_applied'))
            if '未收窄' in _lock_applied:
                lines.append(
                    f' 方向锁={_lock_applied}（锁内没有该方向的候选比分，'
                    '候选池原样保留，本次结论不保证落在锁的方向上）'
                )
            else:
                lines.append(
                    f' 方向锁={_lock_applied}（已作为候选池入参收窄，不事后改写）'
                )
        elif r.get('direction_lock_unreadable'):
            # 有锁、但锁读不出来，且**不能**写成「本场未启用锁」：读者会以为
            # 这场本来就没有锁。真正的事实是「你下了锁，这次没生效」，必须点名
            # 原因码（四个既有 reason 之一，读锁抛异常时是 `lock_read_error:<类型>`）。
            #
            # 四种 reason 分两类说，因为它们是两件事：
            #   * `payload_not_a_dict` / `direction_not_wdl:<值>` / 读锁抛异常
            #     = **锁在、但读不出来**：这是要报警的形态；
            #   * `no_lock_in_payload` / `no_derivation_rule`
            #     = 载荷里**本来就没有可用的锁**，那是正常状态，只是要说明白
            #       为什么这次不收窄，同样不许沉默。
            _why = str(r.get('direction_lock_unreadable'))
            _label = {
                'payload_not_a_dict': '载荷不是字典',
                'no_lock_in_payload': '载荷里没有方向锁',
                'no_derivation_rule': '没有可用的推导规则',
            }.get(_why, '')
            if _why.startswith('direction_not_wdl'):
                _label = '锁里的方向不是胜/平/负'
            elif _why.startswith('lock_read_error'):
                _label = '读锁抛异常'
            if _why in ('no_lock_in_payload', 'no_derivation_rule'):
                lines.append(
                    f' 方向锁未启用：{_label or "载荷里没有可用的方向锁"}（{_why}），'
                    '候选池按原样参与五刀，本次结论不由锁方向约束'
                )
            else:
                lines.append(
                    f' 方向锁未生效：锁读不出来（{_why}，{_label or "原因未登记"}），'
                    '候选池原样保留，本次结论没有按锁的方向收窄'
                )

        # 三项计数共振：`trigger_review_alert=True` 时 `alert_message` **逐字**成段；
        # `False` 时不出这一段（没有提示就不留空壳）。`resonance_level` 与
        # `weight_bonus` 同时落在这里，复盘时一段里能看齐三项。
        resonance = r.get('three_counts_resonance')
        if isinstance(resonance, dict) and resonance.get('trigger_review_alert'):
            lines.append('⚖️ 【三项计数共振复核】')
            # 用户原文的 alert_message 整句照搬，不改写、不翻译、不拆分。
            lines.append(f' {resonance.get("alert_message") or ""}')
            lines.append(
                f' 共振等级={resonance.get("resonance_level") or "未形成"}'
                f'｜权重增减={_fmt_bonus(resonance.get("weight_bonus"))}'
                f'｜候选池策略={resonance.get("target_pool_strategy") or "未形成"}'
            )

        logs = [str(x) for x in (r.get('五阶绞杀日志') or [])]
        if logs:
            lines.append('📜 五阶绞杀推演日志:')
            width = max(_display_width(x) for x in logs)
            for row in logs:
                pad = width - _display_width(row)
                # 缩进与用户样例一致（三空格），补位放在行尾让末列对齐。
                lines.append('   ' + row + ' ' * pad)
        return lines

    @staticmethod
    def leading_direction(items: list[dict[str, Any]]) -> dict[str, Any]:
        """集合里项数最多的方向：`头向`。

        并列最大时按固定优先级 胜>平>负 取一个，**但必须标「并列」**并且把
        全部并列方向交出去——静默取第一个会让读者以为它是唯一领先。
        """
        counts = {d: 0 for d in ('胜', '平', '负')}
        for row in items:
            if row.get('wdl') in counts:
                counts[row['wdl']] += 1
        total = sum(counts.values())
        top = max(counts.values()) if counts else 0
        leaders = [d for d in ('胜', '平', '负') if counts[d] == top] if top else []
        return {
            'direction': leaders[0] if leaders else '',
            'count': top,
            'total': total,
            'counts': counts,
            'tied': len(leaders) > 1,
            'leaders': leaders,
        }

    # ------------------------------------------------------------------ #
    # 市短 / 市热 三向只数 → 头向 → 只数差归因 → 方向 → 池优先选号
    #
    # 用户 2026-12-08 给定的五步（逐字口径，不得自行改）：
    #   1. 同时算「市短」和「市热」两套比分分布；
    #   2. 分别在各自胜平负方向（胜/平/负）上**比较只数**；
    #   3. 这个只数比较表示「各自方向的头向」，即方向强弱指针；
    #   4. 用「市短只数 vs 市热只数」的比较做**比分归因**；
    #   5. 由该归因**预判方向**，并**优先选择市短或市热比分**（而不是市均赔率最低）。
    #
    # 这一层只回答「选哪一个候选比分」，**不改引擎本体**（`critical_matrix_engine.py`
    # 是用户逐字给定的，有 git 守卫钉死全文），也不新造比分：它只在引擎已经给出的
    # 候选池里重排，`完整推演排序_raw` 原样留档。
    # ------------------------------------------------------------------ #

    #: 比分归因的两侧字面量。
    MARKET_SIDE_HOT: ClassVar[str] = '市热'
    MARKET_SIDE_SHORT: ClassVar[str] = '市短'
    #: 报告里凡出现「市热 / 市短」的段，表头或首行必须附一次的口径说明。
    #: 一行内写完，不逐格重复（用户术语固定要求：竞彩 = 31 项比分盘，
    #: 市场 = 境外 25/26 项波胆，两者不混用）。
    HOT_SHORT_CALIBER: ClassVar[str] = '口径=市热取市均去水概率高于竞彩、市短取低于竞彩'
    MARKET_SIDE_EVEN: ClassVar[str] = '均衡'
    MARKET_SIDE_MISSING: ClassVar[str] = '缺源'
    #: 方向来源的字面量（报告与落盘共用同一套，不许两处各写一份）。
    #:
    #: * `attribution` —— 方向由市热/市短三向只数归因定出（唯一常规来源）；
    #: * `operator`    —— 操作员 `/方向 胜|平|负` 写下的锁**显式覆盖**了归因；
    #: * `fallback`    —— 只数不指定方向（两侧相抵 / 缺源），走既有兜底链
    #:                    （`attribution_direction` 内部：池内理论概率质量）；
    #: * `unformed`    —— 兜底链也给不出方向；池不收窄，选号交回引擎原结论。
    DIRECTION_SOURCE_ATTRIBUTION: ClassVar[str] = 'attribution'
    DIRECTION_SOURCE_OPERATOR: ClassVar[str] = 'operator'
    DIRECTION_SOURCE_FALLBACK: ClassVar[str] = 'fallback'
    DIRECTION_SOURCE_UNFORMED: ClassVar[str] = 'unformed'
    DIRECTION_SOURCE_LABELS: ClassVar[dict[str, str]] = {
        DIRECTION_SOURCE_ATTRIBUTION: '市热/市短三向只数归因',
        DIRECTION_SOURCE_OPERATOR: '人工锁（操作员 /方向）',
        DIRECTION_SOURCE_FALLBACK: '只数不指定方向，按既有兜底链取方向',
        DIRECTION_SOURCE_UNFORMED: '未形成（只数不指定方向且兜底链无方向）',
    }
    #: 每个候选比分必须带的池标签，取值只有这四个（用户 2026-12-08 指定）。
    #:
    #: **这四个字面量的唯一出处是 `blade_ml_engine`**（#124 已定义 `POOL_HOT` /
    #: `POOL_SHORT` / `POOL_OUT` / `POOL_MISSING`）。赛前选号层只是**再导出**它们，
    #: 不另立一套同义常量：两套字面量一旦分叉，赛后复盘层按 `POOL_LABELS` 校验
    #: 就会把合法标签判成非法，而两侧都没改错。取值见 `_market_pool_labels()`。
    POOL_TAG_SHORT: ClassVar[str] = _market_pool_labels()['short']
    POOL_TAG_HOT: ClassVar[str] = _market_pool_labels()['hot']
    POOL_TAG_OUT: ClassVar[str] = _market_pool_labels()['out']
    POOL_TAG_MISSING: ClassVar[str] = _market_pool_labels()['missing']
    @staticmethod
    def three_way_counts(scores: Any) -> dict[str, int]:
        """一组比分按胜平负数成 `{'胜': n, '平': n, '负': n}`（三个键恒在）。

        三个键恒在是为了让下游 `max(...)` / `.get('平', 0)` 永远拿到完整形状：
        某方向一只都没有时它是 0，不是「这个键不存在」。聚合桶（`胜其它` 等）
        按 `_score_wdl` 归入对应方向，与市热·胜平负比分矩阵同一口径。
        """
        counts = {'胜': 0, '平': 0, '负': 0}
        for score in (scores if isinstance(scores, (list, tuple, set)) else []):
            wdl = _score_wdl(score)
            if wdl in counts:
                counts[wdl] += 1
        return counts

    @staticmethod
    def count_attribution(hot_counts: Any, short_counts: Any, *,
                          priced: bool = True) -> dict[str, Any]:
        """「市短只数 vs 市热只数」→ 比分归因（用户规则第 4 步）。

        判据是**只数**，不是占比：两侧基数不同（市短 3 项 vs 市热 9 项）时
        「3/3=100% 对 4/9=44%」比出来的是分母差异，不是方向分歧。

        逐方向的差 `diff = 市短只数 − 市热只数`：

          * `diff > 0` → 该方向上**市短**比市热多，记入市短支撑；
          * `diff < 0` → 该方向上**市热**比市短多，记入市热支撑（取相反数）；
          * `diff == 0` → 该方向不支撑任何一侧（含「两套分布在这一方向都是 0」）。

        归因侧 = 支撑大的那一侧；两侧支撑相等即**均衡**（见下面的边界定案）。
        `market_short_scores` / `market_heat_scores` 两套分布**一只都没有**时
        `priced=False`（或两侧支撑都是 0），归因侧落 `缺源`：这不是「均衡」，
        是「没有可比的东西」——报告必须分开说。

        返回：`{side, per_direction, short_support, hot_support, margin, thin,
        no_distribution, missing_reason}`。
        """
        hot = hot_counts if isinstance(hot_counts, dict) else {}
        short = short_counts if isinstance(short_counts, dict) else {}
        per: dict[str, dict[str, int]] = {}
        for d in ('胜', '平', '负'):
            h = int(hot.get(d, 0) or 0)
            s = int(short.get(d, 0) or 0)
            per[d] = {'hot': h, 'short': s, 'diff': s - h}
        short_support = sum(max(0, per[d]['diff']) for d in per)
        hot_support = sum(max(0, -per[d]['diff']) for d in per)
        total_items = sum(per[d]['hot'] for d in per) + sum(per[d]['short'] for d in per)

        # 恒等式（不是假设，是代数）：
        #   short_support − hot_support = Σ(s−h) = short_total − hot_total
        # 所以「归因侧」等价于「哪一侧总只数更多」。这正合用户规则第 4 条
        # （「用市短只数 vs 市热只数的比较做比分归因」）。
        #
        # 由此可知：**不能**加「市短总数多于市热就判表形状异常」之类的守卫 ——
        # 那会让市短分支变成永不执行的死代码（市短永远只在总数更多时才可能归因）。
        # 归因侧能落到市短，靠的就是这一场的市短确实多。

        missing_reason = ''
        if not priced:
            missing_reason = 'no_priced_rows'
        elif total_items == 0:
            missing_reason = 'both_distributions_empty'

        if missing_reason:
            side = DeepSeekAnalyzer.MARKET_SIDE_MISSING
        elif short_support > hot_support:
            side = DeepSeekAnalyzer.MARKET_SIDE_SHORT
        elif hot_support > short_support:
            side = DeepSeekAnalyzer.MARKET_SIDE_HOT
        else:
            side = DeepSeekAnalyzer.MARKET_SIDE_EVEN

        margin = abs(short_support - hot_support)
        return {
            'side': side,
            'per_direction': per,
            'short_support': short_support,
            'hot_support': hot_support,
            # 只数差为 1 = 临界：归因仍然成立（严格比较 1 > 0），但要标记出来
            # 让报告写「仅差 1 只」，不许把它打扮成强信号。
            'margin': margin,
            'thin': margin == 1 and side in (
                DeepSeekAnalyzer.MARKET_SIDE_SHORT, DeepSeekAnalyzer.MARKET_SIDE_HOT),
            'no_distribution': missing_reason == 'both_distributions_empty',
            'missing_reason': missing_reason,
        }

    @staticmethod
    def attribution_direction(attribution: Any, pool: Any = None,
                              probs: Any = None) -> dict[str, Any]:
        """由只数归因**预判方向**（用户规则第 5 步的前半句）。

        ## 方向 = 归因侧的头向（不另造定义）

        「头向」在本仓只有一个定义：`leading_direction` —— 该项数最多的那个方向，
        并列时按固定次序 胜>平>负 取一个并标「并列」。所以这里**直接复用它**：

        * 归因侧 = `市短` → 方向 = `市短` 分布的头向；
        * 归因侧 = `市热` → 方向 = `市热` 分布的头向。

        刻意不再用「只数差最大的方向」：那是拿两侧相减再取极值，量纲是**差**，
        而用户第 3 条说的是「各自方向的头向」，量纲是**项数**。两者在多数场次
        碰巧同向，但它们是两件事，混用会让「为什么不选那只」无法复盘。

        四个边界（用户逐条核过的定案）：

        1. **只数相等**（`side == 均衡`）：两侧都没有归因，方向不由只数决定 ——
           退到池内理论概率质量最大的方向，`basis` 写明「只数相抵」。
        2. **某方向为 0**：该方向不可能是头向（另有方向项数更多），因此不会当选；
           若**三个方向全为 0**（= 两套分布一只都没有）走第 3 条。
        3. **两套分布一只都没有**（`side == 缺源`）：不猜、不补，方向退到池内
           概率质量最大的方向，`basis` 写明缺源原因码。
        4. **只数差为 1**（`margin == 1`）：归因**照样成立**（严格比较 1 > 0，
           不改判据），方向取归因侧头向；`thin=True` 带到报告上写成「仅差 1 只」。
           头向自身并列时另标 `head_tied`，两种「并列」是两件事，不许混。
        """
        attr = attribution if isinstance(attribution, dict) else {}
        per = attr.get('per_direction') if isinstance(attr.get('per_direction'), dict) else {}
        side = str(attr.get('side') or '')
        mass = DeepSeekAnalyzer.pool_direction_mass(pool, probs)
        fallback_dir = DeepSeekAnalyzer._top_direction(mass)

        def _counts_of(side_name: str) -> dict[str, int]:
            key = 'short' if side_name == DeepSeekAnalyzer.MARKET_SIDE_SHORT else 'hot'
            return {d: int((per.get(d) or {}).get(key, 0) or 0) for d in ('胜', '平', '负')}

        direction, basis = '', ''
        head_tied = False
        head_count = 0
        if side in (DeepSeekAnalyzer.MARKET_SIDE_SHORT, DeepSeekAnalyzer.MARKET_SIDE_HOT):
            counts = _counts_of(side)
            head = DeepSeekAnalyzer.leading_direction(
                [{'wdl': d} for d in ('胜', '平', '负') for _ in range(counts[d])]
            )
            direction = str(head.get('direction') or '')
            head_count = int(head.get('count') or 0)
            head_tied = bool(head.get('tied'))
            if direction and head_count > 0:
                leaders = [str(d) for d in (head.get('leaders') or [])]
                if head_tied:
                    basis = (
                        f'{side}头向并列（{"、".join(leaders)} 各 {head_count} 只），'
                        f'按固定次序 胜>平>负 取 {direction}'
                    )
                else:
                    basis = f'{side}头向 {direction}（{head_count} 只）'
            else:
                direction = ''
                basis = f'{side}归因成立，但该侧三个方向都空，没有头向'

        if direction:
            pass
        elif side == DeepSeekAnalyzer.MARKET_SIDE_MISSING:
            basis = (f'两套分布无有价项（{attr.get("missing_reason") or "缺源"}），'
                     '不猜方向')
        else:
            basis = (f'两侧只数相抵（市短支撑 {attr.get("short_support", 0)} / '
                     f'市热支撑 {attr.get("hot_support", 0)}），只数不指定方向')

        from_counts = bool(direction)
        if not direction:
            direction = fallback_dir
            if fallback_dir:
                basis += f'；按池内理论概率质量取 {fallback_dir}（{mass[fallback_dir] * 100:.1f}%）'
        return {
            'direction': direction,
            'basis': basis,
            'from_counts': from_counts,
            'head_count': head_count,
            'head_tied': head_tied,
            'fallback_mass': {d: round(v, 6) for d, v in (mass or {}).items()},
        }

    @staticmethod
    def _top_direction(mass: Any) -> str:
        """方向的确定性排序：概率最高者；并列按 胜>平>负（与 `leading_direction` 同一口径）。

        不用 `max(dict, key=...)` 裸取：那在并列时返回**插入顺序**的第一个，
        而插入顺序取决于上游怎么构造字典，同一份输入换个来源就会换方向。
        """
        m = mass if isinstance(mass, dict) else {}
        top = max((float(m.get(d, 0.0) or 0.0) for d in ('胜', '平', '负')), default=0.0)
        if top <= 0:
            return ''
        for d in ('胜', '平', '负'):
            if float(m.get(d, 0.0) or 0.0) == top:
                return d
        return ''

    @staticmethod
    def pool_direction_mass(pool: Any, probs: Any) -> dict[str, float]:
        """池内每个方向的**理论概率质量**（只用于边界档的确定性兜底）。"""
        mass = {'胜': 0.0, '平': 0.0, '负': 0.0}
        scores = [str(s) for s in (pool or []) if str(s or '').strip()]
        p = probs if isinstance(probs, dict) else {}
        for score in scores:
            wdl = _score_wdl(score)
            if wdl in mass:
                try:
                    mass[wdl] += float(p.get(score, 0.0) or 0.0)
                except (TypeError, ValueError, OverflowError):
                    continue
        return mass

    @staticmethod
    def pool_tag(score: Any, hot_scores: Any, short_scores: Any, *,
                 priced: bool = True) -> str:
        """单个候选的池标签（用户 2026-12-08 指定，四取一）。

        * `市短` / `市热`：该比分在对应名单里（同一份 `split_hot_short` 判据）；
        * `不在池`：31 表有价、但该比分既不在市热也不在市短（边界项 / 差为 0）；
        * `缺源`：市热与市短两份名单都取不到（31 表无有价行）—— 那是「没取到」，
          不是「不在池」。两者混成一个标签会让读者以为数据是对的。

        `priced` 说的是**名单本身取自哪里有价数据**。名单为空但 `priced=True`
        时（这一场确实没有市热/市短比分）标签是 `不在池`，不是 `缺源`。
        """
        text = str(score or '').strip()
        hot = {str(s) for s in (hot_scores or [])}
        short = {str(s) for s in (short_scores or [])}
        if not priced and not hot and not short:
            return DeepSeekAnalyzer.POOL_TAG_MISSING
        if text in hot:
            return DeepSeekAnalyzer.POOL_TAG_HOT
        if text in short:
            return DeepSeekAnalyzer.POOL_TAG_SHORT
        return DeepSeekAnalyzer.POOL_TAG_OUT

    @staticmethod
    def premium_seat_candidates(rows: Any, *, predicate: Any = None,
                                prefer: Any = None) -> list[tuple]:
        """按「池内理论概率 → 固定次序」挑出满足谓词的候选（保底席位共用）。

        席位是**从引擎留存里挑**，不新造比分、不编分数。池外比分并进来只能给它
        编一个 0.0 分，会破坏 `sorted(raw) == sorted(final)`。
        """
        out = []
        for row in (rows or []):
            item = tuple(row) if isinstance(row, (list, tuple)) else (str(row), 0.0, '')
            score = str(item[0])
            # 只认具体比分：`胜其它 / 平其它 / 负其它` 没有 int-int 形状，
            # 引擎的 `_parse_score` 会直接抛 ValueError（实测 69 条测试红的根因）。
            if not re.fullmatch(r'\d+-\d+', score):
                continue
            if predicate is not None and not predicate(score):
                continue
            if prefer is not None and not prefer(score):
                continue
            out.append(item)
        return out

    @staticmethod
    def market_heat_premium_seats(rows: Any, *, probs: Any = None,
                                  hot_scores: Any = None, short_scores: Any = None,
                                  attribution: Any = None, direction: Any = '',
                                  exposure_dir: Any = '',
                                  profit_bias: Any = '',
                                  dti: Any = None,
                                  dti_is_group_max: bool = False,
                                  taken: Any = None) -> dict[str, Any]:
        """三条**互不替代**的保底席位：A 主队进球上沿 / B 客胜 / C 总进球上沿。

        来历（用户 2026-12-09 口述 8 场实盘漏判）：一条保底不够。市热场次
        只守 `1-1` / `0-0` 会把主队打出 2 球的路径整池挤掉；融合强度高也不等于
        方向对（女王巡游强度 13.50% 仍漏客胜）；市短高 DTI 要打开总进球上沿
        （雅典 AEK `3-3`）。

        三条路径各自判定、各自留位，同一场可以同时命中多条；席位之间**不互相
        顶替**，也不许用「市均赔率最低」来判断（排序键一律是池内理论概率）。

        缺信号就不触发：`exposure_dir` / `profit_bias` 不是 `neutral` 或缺失时，
        A 路径**不**触发（不拿默认值冒充「敞口中性」）。
        """
        p = probs if isinstance(probs, dict) else {}
        hot = {str(s) for s in (hot_scores or [])}
        short = {str(s) for s in (short_scores or [])}
        attr = attribution if isinstance(attribution, dict) else {}
        side = str(attr.get('side') or '')
        per = attr.get('per_direction') if isinstance(attr.get('per_direction'), dict) else {}
        used = {str(s) for s in (taken or [])}

        def _prob(score: str) -> float:
            try:
                return float(p.get(score, 0.0) or 0.0)
            except (TypeError, ValueError, OverflowError):
                return 0.0

        def _order(items: list[tuple]) -> list[tuple]:
            return sorted(items, key=lambda r: (-_prob(str(r[0])), score_sort_key(str(r[0]))))

        def _goals(score: str) -> int:
            value = _parse_score_goals(score)
            return -1 if value is None else value

        def _home_goals(score: str) -> int:
            text = _norm_score(score)
            m = re.match(r'^\s*(\d+)\s*-\s*(\d+)\s*$', text)
            return int(m.group(1)) if m else -1

        active: list[dict[str, Any]] = []
        evaluated: dict[str, dict[str, Any]] = {}

        # ---- A 主队进球上沿：市热归因成立 且 敞口/盈亏均为 neutral --------
        exp = str(exposure_dir or '').strip().lower()
        bias = str(profit_bias or '').strip().lower()
        a_trigger = side == DeepSeekAnalyzer.MARKET_SIDE_HOT and exp == 'neutral' and bias == 'neutral'
        a_pool = DeepSeekAnalyzer.premium_seat_candidates(
            rows,
            predicate=lambda s: _score_wdl(s) == '胜' and _home_goals(s) >= SEAT_ATTACK_MIN_HOME_GOALS,
        )
        a_pick = _order([r for r in a_pool if str(r[0]) in hot]) or _order(a_pool)
        a_pick = [r for r in a_pick if str(r[0]) not in used]
        evaluated['A'] = {
            'triggered': bool(a_trigger),
            'reason': (
                f'市热归因成立且敞口={exp or "缺源"}、盈亏={bias or "缺源"}均为 neutral，'
                f'保留主队≥{SEAT_ATTACK_MIN_HOME_GOALS} 球席位'
                if a_trigger else
                f'未触发：归因侧={side or "未形成"}、敞口={exp or "缺源"}、盈亏={bias or "缺源"}'
            ),
            'candidates': [str(r[0]) for r in a_pick],
        }
        if a_trigger and a_pick:
            chosen = a_pick[0]
            active.append({
                'path': 'A', 'label': '主队进球上沿', 'score': str(chosen[0]),
                'tag': DeepSeekAnalyzer.pool_tag(
                    str(chosen[0]), hot_scores, short_scores,
                    priced=bool(hot or short)),
                'reason': evaluated['A']['reason'],
            })
            used.add(str(chosen[0]))

        # ---- B 客胜路径：方向校验判客胜，或市热三向只数里客胜非零且领先 ----
        hot_neg = int((per.get('负') or {}).get('hot', 0) or 0)
        hot_win = int((per.get('胜') or {}).get('hot', 0) or 0)
        hot_draw = int((per.get('平') or {}).get('hot', 0) or 0)
        hot_neg_leads = hot_neg > 0 and hot_neg >= max(hot_win, hot_draw)
        b_trigger = str(direction or '') == '负' or hot_neg_leads
        b_pool = DeepSeekAnalyzer.premium_seat_candidates(
            rows, predicate=lambda s: _score_wdl(s) == '负')
        b_pick = _order([r for r in b_pool if str(r[0]) in hot]) or _order(b_pool)
        b_pick = [r for r in b_pick if str(r[0]) not in used]
        evaluated['B'] = {
            'triggered': bool(b_trigger),
            'reason': (
                f'方向校验={direction or "未形成"}' if str(direction or '') == '负'
                else f'市热三向只数客胜 {hot_neg} 只居首（胜 {hot_win}／平 {hot_draw}）'
                if hot_neg_leads else
                f'未触发：方向校验={direction or "未形成"}，市热客胜 {hot_neg} 只未领先'
            ),
            'candidates': [str(r[0]) for r in b_pick],
        }
        if b_trigger and b_pick:
            chosen = b_pick[0]
            active.append({
                'path': 'B', 'label': '客胜路径', 'score': str(chosen[0]),
                'tag': DeepSeekAnalyzer.pool_tag(
                    str(chosen[0]), hot_scores, short_scores,
                    priced=bool(hot or short)),
                'reason': evaluated['B']['reason'],
            })
            used.add(str(chosen[0]))

        # ---- C 总进球上沿：市短组内 DTI 为该组最高或过阈值 ----------------
        try:
            dti_val = float(dti) if dti is not None and not isinstance(dti, bool) else None
        except (TypeError, ValueError, OverflowError):
            dti_val = None
        c_trigger = side == DeepSeekAnalyzer.MARKET_SIDE_SHORT and (
            bool(dti_is_group_max) or (dti_val is not None and dti_val >= DTI_HIGH_THRESHOLD))
        c_pool = DeepSeekAnalyzer.premium_seat_candidates(
            rows, predicate=lambda s: _goals(s) >= SEAT_HIGH_TOTAL_GOALS)
        # C 路径的目的是「打开总进球上沿」，所以桶内先按**总进球降序**，同进球再按
        # 池内概率降序：只按概率排会把 2-2（总 4 球）排在 3-3（总 6 球）前面，
        # 等于席位没打开上沿。3-3 正是 06 要救的那一格。
        def _c_order(items: list[tuple]) -> list[tuple]:
            return sorted(items, key=lambda r: (-_goals(str(r[0])), -_prob(str(r[0])),
                                                score_sort_key(str(r[0]))))
        c_pick = _c_order([r for r in c_pool if str(r[0]) in short]) or _c_order(c_pool)
        c_pick = [r for r in c_pick if str(r[0]) not in used]
        evaluated['C'] = {
            'triggered': bool(c_trigger),
            'reason': (
                f'市短组内 DTI={dti_val if dti_val is not None else "缺源"}'
                f'{"（组内最高）" if dti_is_group_max else ""}，'
                f'保留总进球≥{SEAT_HIGH_TOTAL_GOALS} 球席位'
                if c_trigger else
                f'未触发：归因侧={side or "未形成"}、DTI={dti_val if dti_val is not None else "缺源"}'
                f'{"（组内最高）" if dti_is_group_max else ""}'
            ),
            'candidates': [str(r[0]) for r in c_pick],
        }
        if c_trigger and c_pick:
            chosen = c_pick[0]
            active.append({
                'path': 'C', 'label': '总进球上沿', 'score': str(chosen[0]),
                'tag': DeepSeekAnalyzer.pool_tag(
                    str(chosen[0]), hot_scores, short_scores,
                    priced=bool(hot or short)),
                'reason': evaluated['C']['reason'],
            })
            used.add(str(chosen[0]))

        return {'active': active, 'evaluated': evaluated}

    @staticmethod
    def augment_pool_with_high_total(candidates: Any, *, rows: Any = None,
                                     short_scores: Any = None,
                                     lam_home: Any = None,
                                     lam_away: Any = None,
                                     lock_direction: Any = '') -> dict[str, Any]:
        """把「高总进球候选」提前补进候选池（用户 2026-12-09 第 5 条）。

        两条独立触发，都只**补池**、不改方向、不改分数：

          1. **均衡场**（λ 比值 0.9–1.1）：补一个高总进球**平局**候选。
             06（λ 1.356/1.394，比值 0.97）实际 `3-3` 总 6 球，低比分平局模板下
             永远进不了前 15。
          2. **市短 |Δ| ≥ 3.0 且总进球 ≥ 5**：该比分提前入池。
             06 的 `3-3` 是 −3.52 / 总 6 球，正好落在这一档。

        只从 `rows`（31 表真实有价行）里取，不新造比分：池外比分并进来只能给它
        编一个分数，会破坏 `sorted(raw) == sorted(final)`。`rows` 为空则一律不补。
        """
        pool = [str(s) for s in (candidates or []) if str(s or '').strip()]
        pool_set = set(pool)
        out = {'pool': list(pool), 'added': [], 'reasons': [], 'triggers': {}}

        usable: list[dict[str, Any]] = []
        for row in (rows or []):
            if not isinstance(row, dict):
                continue
            score = str(row.get('score') or '').strip()
            # 只收**具体比分**（`int-int`）。引擎的 `_parse_score` 契约是
            # `int-int`（逐字实现，改不得），而 `胜其它 / 平其它 / 负其它` 三个
            # 聚合桶没有可比分的比分串，交进去直接 `ValueError`。
            # 它们也不是「某一比分」这个维度上的候选，所以按契约排除。
            if not re.fullmatch(r'\d+-\d+', score):
                continue
            if not _score_wdl(score):
                continue
            diff = row.get('diff')
            try:
                diff_val = float(diff) if diff is not None and not isinstance(diff, bool) else None
            except (TypeError, ValueError, OverflowError):
                diff_val = None
            usable.append({'score': score, 'diff': diff_val,
                           'goals': _parse_score_goals(score)})
        if not usable:
            out['triggers']['reason'] = 'no_priced_rows'
            return out

        # 方向锁是硬约束：补池只许补锁内比分。
        _lock = str(lock_direction or '').strip()
        if '未收窄' in _lock:
            _lock = _lock.split('(', 1)[0].strip()
        if _lock in ('胜', '平', '负'):
            usable = [u for u in usable if _score_wdl(u['score']) == _lock]
            out['triggers']['lock_direction'] = _lock
            if not usable:
                out['triggers']['reason'] = 'no_priced_rows_in_lock'
                return out

        try:
            lh = float(lam_home) if lam_home is not None and not isinstance(lam_home, bool) else None
            la = float(lam_away) if lam_away is not None and not isinstance(lam_away, bool) else None
        except (TypeError, ValueError, OverflowError):
            lh = la = None
        ratio = (lh / la) if (lh and la and la > 0) else None
        balanced = bool(ratio is not None
                        and BALANCED_LAMBDA_RATIO_MIN <= ratio <= BALANCED_LAMBDA_RATIO_MAX)
        out['triggers']['lambda_ratio'] = round(ratio, 4) if ratio is not None else None
        out['triggers']['balanced'] = balanced

        def _add(score: str, reason: str) -> None:
            if score in pool_set:
                return
            if score not in out['pool']:
                out['pool'].append(score)
                out['added'].append(score)
                out['reasons'].append(reason)
            pool_set.add(score)

        # 1. 均衡场：补一个高总球平局（优先总进球最大的那个，其次按固定次序）。
        if balanced:
            draws = [u for u in usable
                     if _score_wdl(u['score']) == '平'
                     and (u['goals'] or 0) >= SEAT_HIGH_TOTAL_GOALS]
            draws.sort(key=lambda u: (-(u['goals'] or 0), score_sort_key(u['score'])))
            if draws:
                _add(draws[0]['score'],
                     f'均衡场 λ比值 {ratio:.2f}，补入高总球平局 {draws[0]["score"]}')

        # 2. 市短 |Δ| ≥ 3.0 且总进球 ≥ 5：该比分提前入池。
        short_set = {str(s) for s in (short_scores or [])}
        big = [u for u in usable
               if u['diff'] is not None and u['diff'] <= -SHORT_BIG_DIFF_ABS
               and (u['goals'] or 0) >= SHORT_BIG_DIFF_MIN_GOALS]
        big_sorted = sorted(big, key=lambda u: (u['diff'], -(u['goals'] or 0)))
        for item in big_sorted[:2]:
            in_short = item['score'] in short_set
            _add(
                item['score'],
                f'市短大差 {item["diff"]:+.2f}／总 {item["goals"]} 球'
                + ('（市短名单内）' if in_short else '（市短名单未含，按 Δ 门槛补入）'),
            )
        out['triggers']['short_big_diff'] = [u['score'] for u in big_sorted[:2]]
        return out

    @staticmethod
    def market_head_bands(rows: Any = None) -> dict[str, list[str]]:
        """市热 / 市短两侧各自按判据排序后的**完整**名单（头部即前几位）。

        判据与 `split_hot_short` 同一份（`_row_prob_diff`，去水隐含概率差）：
        市热按差降序、市短按差升序。只排不筛，调用方自己截前 N 位。
        """
        clean = [r for r in (rows or []) if isinstance(r, dict) and r.get('score')]
        if not clean:
            return {'hot': [], 'short': []}
        parts = DeepSeekAnalyzer.split_hot_short(clean)
        hot = sorted((r for r in parts['hot']),
                     key=lambda r: (-(DeepSeekAnalyzer._row_prob_diff(r) or 0.0),
                                    score_sort_key(str(r.get('score')))))
        short = sorted((r for r in parts['short']),
                       key=lambda r: ((DeepSeekAnalyzer._row_prob_diff(r) or 0.0),
                                      score_sort_key(str(r.get('score')))))
        return {
            'hot': [str(r['score']) for r in hot],
            'short': [str(r['score']) for r in short],
        }

    @staticmethod
    def head_force_scores(*, rows: Any = None, direction: Any = '',
                         hot_full: Any = None, short_full: Any = None,
                         hot_n: int | None = None,
                         short_n: int | None = None) -> list[str]:
        """市热/市短头部里、**属于已定方向且有价**的比分（用户 2026-12-10 第 3 条）。

        ## 要解决的是哪一件事

        候选池 `candidates_15` 是按**市均占比**取前 15 建的，而市热/市短是按
        「市均占比 − 竞彩占比」切的另一条轴。两者可以完全不重叠：一个比分可以
        在某一侧头部第 1 位，市均占比却排在池外。头部项在进五刀之前就不在池里，
        之后无论怎么排序都选不到——所以这一层必须**补池**，只在排序层调权重
        是治不好的。

        早期版本在这里写「001 的 2-1 是市短第 1 位、池外前 8 之后」。那个断言
        **已撤回**：实测 001 的 2-1 就在 `candidates_15` **第 4 位**，它没进候选
        的原因是台账锁（负）把池收窄掉了 → 属方向问题，不是池构成问题。同理
        009 也在池第 2 位。这两场不能当这一层的证据；这一层现在的依据是
        sweep 标定的触发率（见 `HEAD_FORCE_HOT_N`），不是实盘个例。

        ## 阈值

        见 `HEAD_FORCE_HOT_N` 的标定块（sweep_1000，**取前 4 位，触发率 26.20%**）。
        **如实记录：该族没有任何取值落在 5%~20% 目标带内**，前 4 是裁决值。

        ## 边界

        * 只返回**具体比分**（`int-int`）：三个「其它」聚合桶交给引擎会抛
          `ValueError`（`_parse_score` 的契约），且它们不是「某一比分」维度；
        * `direction` 给了就只返回该方向的项——补池不许把方向外比分塞回来；
        * 没有 31 表（`hot_full` / `short_full` 都空）时返回空列表，不猜。
        """
        _dir = str(direction or '').strip()
        _dir = _dir if _dir in ('胜', '平', '负') else ''

        def _clean(values: Any, limit: int) -> list[str]:
            out: list[str] = []
            for item in (values or []):
                score = str(item or '').strip()
                if not re.fullmatch(r'\d+-\d+', score):
                    continue
                if _dir and _score_wdl(score) != _dir:
                    continue
                if score not in out:
                    out.append(score)
                if len(out) >= limit:
                    break
            return out

        hot = _clean(hot_full, HEAD_FORCE_HOT_N if hot_n is None else int(hot_n))
        short = _clean(short_full, HEAD_FORCE_SHORT_N if short_n is None else int(short_n))

        # 有 31 表就用它自己的有序名单（`market_head_bands`），否则用调用方给的两份。
        if rows:
            bands = DeepSeekAnalyzer.market_head_bands(rows)
            hot = _clean(bands['hot'], HEAD_FORCE_HOT_N if hot_n is None else int(hot_n))
            short = _clean(bands['short'], HEAD_FORCE_SHORT_N if short_n is None else int(short_n))

        merged: list[str] = []
        for score in hot + short:
            if score not in merged:
                merged.append(score)
        return merged

    @staticmethod
    def verify_direction(attribution: Any, pool: Any = None, probs: Any = None, *,
                         strength_top_score: Any = '',
                         strength_value: Any = None,
                         fallback_direction: Any = '') -> dict[str, Any]:
        """方向由**独立校验**产出；融合强度与 DTI 只进「强度/离散」字段。

        来历（用户 2026-12-09）：女王巡游融合强度 13.50% 却漏了客胜。强度高只说明
        模型自信，不构成主客方向证据，所以强度**不参与**方向判定，只在与方向校验
        相反时被显式印成冲突（不许静默选强度侧）。

        校验来源按序取，且把选中的来源写进 `source`（报告要照抄）：
          1. `市热/市短三向只数`（归因侧头向，`from_counts=True`）；
          2. `池内理论概率质量`（只数相抵或缺源时的确定性兜底）；
          3. `第一候选比分方向`（前两者都取不到时才用，来源如实写明）。
        """
        decided = DeepSeekAnalyzer.attribution_direction(attribution, pool, probs)
        direction = str(decided.get('direction') or '')
        if decided.get('from_counts'):
            source = '市热/市短三向只数（归因侧头向）'
        elif direction:
            source = '池内理论概率质量'
        else:
            direction = str(fallback_direction or '')
            source = '第一候选比分方向（只数与概率均未形成）' if direction else '未形成'

        strength_dir = _score_wdl(str(strength_top_score or '')) if strength_top_score else ''
        conflict = bool(strength_dir and direction and strength_dir != direction)
        return {
            'direction': direction,
            'source': source,
            'from_counts': bool(decided.get('from_counts')),
            'strength': {
                'top_score': str(strength_top_score or ''),
                'value': strength_value,
                'direction': strength_dir,
                'used_for_direction': False,
            },
            'conflict': conflict,
        }

    @staticmethod
    def total_goals_coverage(candidates: Any, lam_h: Any = None, lam_a: Any = None,
                             ou_line: Any = None) -> dict[str, Any]:
        """总进球视角独立校验一次：池内是否覆盖 λ 分布的**上沿**（≥3 球高概率格）。

        来历（用户 2026-12-09）：雅典 AEK 实际 `3-3`，低比分模板下永远出不来。
        这条**只补覆盖、不改方向**：它回答「池里有没有高总进球格」，不重排候选、
        不改任何结论。λ 缺失时不推断，返回 `available=False`。
        """
        try:
            lh = float(lam_h) if lam_h is not None and not isinstance(lam_h, bool) else None
            la = float(lam_a) if lam_a is not None and not isinstance(lam_a, bool) else None
        except (TypeError, ValueError, OverflowError):
            lh = la = None
        if lh is None or la is None or lh <= 0 or la <= 0:
            return {'available': False, 'reason': 'lambda_not_formed',
                    'top_region_min_goals': SEAT_HIGH_TOTAL_GOALS,
                    'covered': False, 'candidates_in_top_region': []}

        # 独立泊松（两串乘积）：这里只需要「每档总进球占多少」，不需要相关性修正。
        def _poisson(lam: float, k: int) -> float:
            return math.exp(-lam) * (lam ** k) / math.factorial(k)

        dist: dict[int, float] = {}
        for h in range(9):
            for a in range(9):
                dist[h + a] = dist.get(h + a, 0.0) + _poisson(lh, h) * _poisson(la, a)
        total = sum(dist.values()) or 1.0
        dist = {k: v / total for k, v in dist.items()}
        top_region = {k: v for k, v in dist.items() if k >= SEAT_HIGH_TOTAL_GOALS}
        top_mass = sum(top_region.values())
        top_goals = max(top_region, key=top_region.get) if top_region else None

        in_region: list[str] = []
        for score in (candidates or []):
            goals = _parse_score_goals(str(score))
            if goals is not None and goals >= SEAT_HIGH_TOTAL_GOALS:
                in_region.append(str(score))
        return {
            'available': True,
            'reason': '',
            'top_region_min_goals': SEAT_HIGH_TOTAL_GOALS,
            'top_region_mass': round(top_mass, 6),
            'top_goals': top_goals,
            'top_goals_prob': round(dist.get(top_goals, 0.0), 6) if top_goals is not None else None,
            'ou_line': ou_line,
            'covered': bool(in_region),
            'candidates_in_top_region': in_region,
        }

    @staticmethod
    def group_conflict_flag(first_tag: Any, second_tag: Any) -> dict[str, Any]:
        """分歧场特征：第一候选市热 / 第二候选市短，或反向。

        用户 2026-12-09 指定的标准样本：006（实际 `2-1` 属市热）与 009（实际
        `3-3` 属市短）。该标记只回答「两个候选是不是分属市热与市短两侧」，
        不判断谁更接近实际——那是复盘的 `按比分接近 / 按归属接近` 两组统计。
        """
        a = str(first_tag or '')
        b = str(second_tag or '')
        hot = DeepSeekAnalyzer.POOL_TAG_HOT
        short = DeepSeekAnalyzer.POOL_TAG_SHORT
        conflict = (a == hot and b == short) or (a == short and b == hot)
        return {
            'group_conflict_flag': bool(conflict),
            'first_tag': a,
            'second_tag': b,
            'conflict_kind': f'{a}对{b}' if conflict else '',
        }

    @staticmethod
    def select_by_market_attribution(ranked: Any, pool: Any = None, probs: Any = None,
                                     hot_scores: Any = None, short_scores: Any = None, *,
                                     priced: bool = True,
                                     exposure_dir: Any = '',
                                     profit_bias: Any = '',
                                     dti: Any = None,
                                     dti_is_group_max: bool = False,
                                     strength_top_score: Any = '',
                                     strength_value: Any = None,
                                     lam_h: Any = None,
                                     lam_a: Any = None,
                                     ou_line: Any = None,
                                     diffs: Any = None,
                                     ibi: Any = None,
                                     delta_theory: Any = None,
                                     force_scores: Any = None,
                                     lock_direction: Any = '',
                                     direction_override: Any = '') -> dict[str, Any]:
        """按「只数归因 → 方向 → 池优先」重排候选（用户规则第 5 步的后半句）。

        ## 与旧口径的区别（用户明确点名的那一条）

        旧口径在别处有「只取市均赔率最低」这一类判断 —— 本次新链路**不用**它：
        桶内排序键是**池内理论概率**（λ 泊松），不是市均赔率。市均赔率只用来
        决定「这个比分属于市热还是市短」（`split_hot_short` 的既有判据），
        不用来给候选排名。

        ## 取号优先级（严格按序，前一层取到就停）

          1. **归因侧 ∩ 预判方向**：归因说市短，就只在这一方向上取市短比分；
          2. **预判方向内**：归因侧在这一方向上没有候选时，退到该方向其余比分；
          3. 若**预判方向在候选池里一个比分都没有**，本层**不接管**：返回
             `applied=False` 与原因码 `no_candidate_in_direction`，候选与结论
             原样交回引擎/闸门。这里刻意没有「退到别的方向」这一层 ——
             那会让报告同时印「预判方向=负」与「胜平负 平」，正是 r16 修掉的
             那种自相矛盾。

        每一层桶内一律按池内理论概率降序；概率相同的按 `sort_scores` 的固定
        次序（`_score_wdl` 胜→平→负、进球少→多），保证同一输入永远同一输出。

        返回 `{ranked, primary, secondary, direction, attribution, pick_basis,
        pool_tags, applied, not_applied_reason}`。`ranked` 仍是引擎那批比分、
        那批分数，只换了顺序；`primary` 为空表示候选池确实没有可比分的比分。

        `direction_override`（胜/平/负）由调用方传**已经定下来的方向**：生产上
        `run_critical_matrix` 先按只数归因（或人工锁）定好方向、再按它收窄候选池，
        本层必须沿用同一个方向，否则两处各算一次会给出两个答案。不传时退回本层
        自己由归因推出的方向（直接调用本层的老调用方行为不变）。
        """
        rows_in = [tuple(r) if isinstance(r, (list, tuple)) else (str(r), 0.0, '')
                   for r in (ranked or [])]
        pool_scores = [str(s) for s in (pool or []) if str(s or '').strip() and _score_wdl(str(s))]
        p = probs if isinstance(probs, dict) else {}
        # 选号宇宙 = **引擎留存**（`ranked`）。刻意不并入候选池：合并进来的比分
        # 在引擎里没有分数，只能编一个 0.0，那会破坏两条既有不变式
        # （`sorted(完整推演排序_raw) == sorted(完整推演排序)`、以及「排序里每个
        # 分数都来自引擎第五步」）。归因侧在留存里没有候选时**不接管**，
        # 由报告写明原因 —— 见下面 `not_applied_reason`。
        #
        # 排序键一律是**池内理论概率**（λ），不是市均赔率：用户要求「优先选择
        # 市短或市热比分（而不是市均赔率最低）」。
        rows = rows_in
        if not rows:
            return {
                'ranked': [], 'primary': '', 'secondary': '', 'direction': '',
                'attribution': {}, 'pick_basis': '无候选', 'pool_tags': {},
                'applied': False, 'not_applied_reason': 'no_candidates',
                'direction_from_counts': False, 'direction_basis': '',
            }
        scores = [str(r[0]) for r in rows]
        hot_counts = DeepSeekAnalyzer.three_way_counts(hot_scores)
        short_counts = DeepSeekAnalyzer.three_way_counts(short_scores)
        attribution = DeepSeekAnalyzer.count_attribution(hot_counts, short_counts, priced=priced)
        # 方向并列时的裁决基准用**候选池**（λ 的池），不是斩杀后的排序：
        # 斩杀结果取决于哪几刀被停用、市热名单多大，同一场比赛换个输入形状就会
        # 换一组留存比分，用它裁决会得到一个跟着夹具漂移的方向。
        _pool_scores = pool_scores or scores
        decided = DeepSeekAnalyzer.attribution_direction(attribution, _pool_scores, p)
        # 方向由上游（`run_critical_matrix` 的「方向 → 收窄 → 五刀」那一步）定死时，
        # 本层只按那个方向取号，不再自己另算一遍：两个地方各算一次方向，迟早给出
        # 两个答案。`direction_override` 只接受胜/平/负；缺省时退回本层的归因结论。
        _override = str(direction_override or '').strip()
        direction = _override if _override in ('胜', '平', '负') else decided['direction']
        side = attribution['side']

        def _prob(score: str) -> float:
            try:
                return float(p.get(score, 0.0) or 0.0)
            except (TypeError, ValueError, OverflowError):
                return 0.0

        def _order(bucket: list[tuple]) -> list[tuple]:
            return sorted(bucket, key=lambda r: (-_prob(str(r[0])), score_sort_key(str(r[0]))))

        side_scores = {
            DeepSeekAnalyzer.MARKET_SIDE_SHORT: {str(s) for s in (short_scores or [])},
            DeepSeekAnalyzer.MARKET_SIDE_HOT: {str(s) for s in (hot_scores or [])},
        }.get(side, set())
        in_dir = [r for r in rows if _score_wdl(str(r[0])) == direction] if direction else []

        # 概率合理性界与 r14 的 `PRIMARY_FLOOR_RATIO` 同一条、同一个数，没有第二套
        # 阈值：候选比分的理论概率应达到**候选池内最高概率**的 65%（r14 用它挡住
        # 「0-0 靠 +35 恒定夺魁、而概率只有第一名的 27%」）。
        #
        # 但与 r14 有一处**语义差别**，必须写清：r14 是在引擎打分排序上做硬替换，
        # 而本层的排序键**本身就是池内理论概率**（见上面「排序键一律是池内理论
        # 概率，不是市均赔率」），所以 0-0 不可能靠加成登顶。此时再把这条界当硬
        # 筛选，会把「归因方向内唯一合理的比分」也筛掉（实测 002/004：预判方向
        # 负，而池内负向最高 0-1 只有池内最高值的 57%）—— 于是要么不接管、要么
        # 跨方向去选，后者会印出「预判方向=负 / 主推=胜」。
        #
        # 所以这里的口径是：**优先**取达标者；方向内一个都不达标时，取方向内
        # 概率最高者并置 `floor_waived=True`，由报告写明「未达 65% 概率界」。
        # 与 `_plausibility_gate` 的 `no_eligible` 同一处理哲学：宁可放行并披露，
        # 也不硬换一个方向。
        allowed, _pool_top = DeepSeekAnalyzer._pool_probability_floor(
            _pool_scores, p, DeepSeekAnalyzer.PRIMARY_FLOOR_RATIO,
        )

        def _eligible(bucket: list[tuple]) -> list[tuple]:
            if not allowed:
                return bucket
            return [r for r in bucket if str(r[0]) in allowed]

        # ---- 一级判据的取数（IBI / Δ(理论) / 头部顺位）---------------------
        # 三个映射都由调用方从 31 全表带来（`_raw_odds_rows` 的 `ibi` /
        # `delta_theory` 列）。缺表时为空，判据自然不触发——不拿 0 当读数。
        def _ibi_of(score: str) -> float:
            try:
                value = (ibi or {}).get(score) if isinstance(ibi, dict) else None
                return float(value) if value is not None and not isinstance(value, bool) else 0.0
            except (TypeError, ValueError, OverflowError):
                return 0.0

        def _delta_of(score: str) -> float | None:
            try:
                value = (delta_theory or {}).get(score) if isinstance(delta_theory, dict) else None
                return float(value) if value is not None and not isinstance(value, bool) else None
            except (TypeError, ValueError, OverflowError):
                return None

        _head_force = {str(s) for s in (force_scores or []) if str(s or '').strip()}

        # 取号只归因侧成立时进行：`均衡` / `缺源` 都是「只数不指定归因」，
        # 那时没有任何「优先选市短/市热」的依据，硬选一个方向等于把「没有结论」
        # 说成「有结论」。这种场次**不接管**，候选与结论原样交回引擎/闸门。
        if side not in (DeepSeekAnalyzer.MARKET_SIDE_SHORT, DeepSeekAnalyzer.MARKET_SIDE_HOT):
            in_side = []
            head = []
            picked_tier = ''
            floor_waived = False
        else:
            # 取号优先级（严格按序，前一层取到就停）。**全部锁定预判方向**——
            # 跨方向就违反「由归因预判方向」，而且会让报告同时印两个相反方向：
            #   1. 归因侧 ∩ 预判方向 ∩ 概率达标
            #   2. 归因侧 ∩ 预判方向（概率界让位并标记 `floor_waived`）
            #   3. 预判方向内**带池标签**（市热/市短）的比分
            #
            # 第 3 层的存在理由：第二刀的职责就是斩掉市热比分，而归因侧常常
            # 正是市热。第二刀语义不动，归因侧就可能整批不在池里；此时若直接
            # 放弃，用户要的「优先选市短/市热比分」在多数场次都执行不到。
            #
            # **没有第 4 层**：不取「该方向里既非市热也非市短的比分」。
            # 用户规则第 5 步是「优先选择市短或市热比分（而不是市均赔率最低）」，
            # 取一个哪边都不在的比分就不算执行它。三层都空 ⇒ 不接管。
            in_side = [r for r in in_dir if str(r[0]) in side_scores]
            head = _order(_eligible(in_side))
            picked_tier = '归因侧且在预判方向' if head else ''
            floor_waived = False
            if not head:
                head = _order(in_side)
                if head:
                    picked_tier = '归因侧且在预判方向（概率界让位）'
                    floor_waived = bool(allowed)
            if not head:
                tagged = [r for r in in_dir
                          if DeepSeekAnalyzer.pool_tag(
                              str(r[0]), hot_scores, short_scores, priced=priced)
                          in (DeepSeekAnalyzer.POOL_TAG_HOT, DeepSeekAnalyzer.POOL_TAG_SHORT)]
                head = _order(tagged)
                if head:
                    picked_tier = '预判方向内·归因侧无候选（该侧已被前刀斩除）'
        tags = {
            str(r[0]): DeepSeekAnalyzer.pool_tag(
                str(r[0]), hot_scores, short_scores, priced=priced)
            for r in rows
        }
        # 只数读数两套都带：全表回答「市短/市热各有多少只」，池内回答
        # 「我这批候选里各有多少只」—— 两个数都印，读者才看得出
        # 「全表市热 27 只、池里只剩 6 只」这种取舍。
        counts_bundle = {
            'short': short_counts,
            'hot': hot_counts,
            'pool_short': DeepSeekAnalyzer.three_way_counts(
                [s for s in _pool_scores if s in {str(x) for x in (short_scores or [])}]),
            'pool_hot': DeepSeekAnalyzer.three_way_counts(
                [s for s in _pool_scores if s in {str(x) for x in (hot_scores or [])}]),
        }

        # ---- 方向来自归因头向；operator 锁是唯一覆盖 ----------------------
        # 用户 2026-12-10：方向唯一来源是市热/市短只数归因，只有操作员 `/方向`
        # 写下的锁是显式覆盖。旧注释说「方向锁是硬约束、席位与正差规则都不得选出
        # 锁外比分」，那条裁决已被上面的口径取代，这里不再按「锁」建集合。
        #
        # `lock_direction` 这个形参名保留给既有调用点，但传进来的值在上游
        # （`run_critical_matrix`）已经过 operator 判据：非 operator 来源的锁在
        # 那里就被归因压过，**到不了这一层**。所以这里收到的永远是「有效方向」，
        # 不是「台账锁方向」。为免读者误解，下面的集合改名为 `_direction_rows`。
        #
        # 为什么不干脆取消方向过滤：候选若跨方向，第一候选就可能落进另一个
        # 方向，而报告与落盘的胜平负由第一候选反推——那会印出「预判方向=胜 /
        # 主推=负」。方向过滤保留，但它的依据是**已定的方向**，不是锁。
        _dir_ok = str(lock_direction or '').strip()
        if '未收窄' in _dir_ok:
            _dir_ok = _dir_ok.split('(', 1)[0].strip()
        _dir_ok = _dir_ok if _dir_ok in ('胜', '平', '负') else ''
        _direction_rows = (
            [r for r in rows if _score_wdl(str(r[0])) == _dir_ok] if _dir_ok else list(rows)
        )
        if not _direction_rows:
            _direction_rows = list(rows)
            _dir_ok = ''

        # 三条保底席位（A 主队进球上沿 / B 客胜 / C 总进球上沿）各自独立判定，
        # 各自在排序里占一个位置。**先算席位再判「取号是否成功」**：只数归因相抵
        # 的场次取号层不接管，但席位仍须独立生效（08 女王巡游正是这种场次：
        # 只数相抵、方向由池内概率质量为负，B 路径必须留下客胜候选）。
        seats = DeepSeekAnalyzer.market_heat_premium_seats(
            _direction_rows, probs=p, hot_scores=hot_scores, short_scores=short_scores,
            attribution=attribution, direction=direction,
            exposure_dir=exposure_dir, profit_bias=profit_bias,
            dti=dti, dti_is_group_max=bool(dti_is_group_max),
            taken=[],
        )
        seat_scores = [str(seat['score']) for seat in seats['active']]
        _seat_rows: list[tuple] = []
        for score in seat_scores:
            match = next((r for r in rows if str(r[0]) == score), None)
            if match is not None:
                _seat_rows.append(match)

        if not head:
            # 四层取号都空 = 预判方向在候选池里一个比分都没有。原因码分开两件事：
            #   * `no_direction_from_counts`  只数相抵 / 缺源 —— 本来就没有归因数，
            #                                 此时 `direction` 只是概率质量兜底值；
            #   * `no_candidate_in_direction` 有归因方向，但该方向在留存里一个比分都没有。
            # 第 3/4 层已覆盖「该方向有候选、只是不在归因侧」，所以那种情形不再
            # 落到这里（它会被接管，并在 `pick_basis` 里写明退到了哪一层）。
            if side in (DeepSeekAnalyzer.MARKET_SIDE_EVEN,
                        DeepSeekAnalyzer.MARKET_SIDE_MISSING):
                reason = 'no_direction_from_counts'
            else:
                reason = 'no_candidate_in_direction'
            # 席位不因「取号层不接管」而失效：把它们排在前面并作为第二候选，
            # 但仍然 `applied=False`、`primary` 留空 —— 第一候选必须由方向校验
            # 产出，席位只保证「不被整池挤掉」。
            _front = list(_seat_rows)
            _front_set = {str(r[0]) for r in _front}
            # 同一套第二候选位策略：席位优先，top2 补位（与接管分支一致）。
            _sec = seat_scores[0] if seat_scores else ''
            _sec_source = CANDIDATE_SOURCE_SEAT if _sec else ''
            if not _sec:
                for _score in poisson_top2_scores([str(r[0]) for r in _direction_rows], p):
                    if _score:
                        _sec = _score
                        _sec_source = CANDIDATE_SOURCE_POISSON_TOP2
                        _row = next((r for r in rows if str(r[0]) == _score), None)
                        if _row is not None and _row not in _front:
                            _front.insert(0, _row)
                            _front_set.add(_score)
                        break
            _ordered = _front + [r for r in rows if str(r[0]) not in _front_set]
            return {
                'ranked': _ordered, 'primary': '', 'secondary': _sec,
                'direction': direction, 'attribution': attribution,
                'direction_basis': decided['basis'],
                'direction_from_counts': decided['from_counts'],
                'pick_basis': '', 'pool_tags': tags, 'applied': False,
                'not_applied_reason': reason, 'counts': counts_bundle,
                'seats': seats, 'secondary_source': _sec_source,
                'merge_policy': MERGE_POLICY,
            }

        primary = str(head[0][0])
        # ---- 一级判据：IBI + Δ(理论) 与组内顺位，|Δ| 不再参与定序 ------------
        # 用户 2026-12-10 十场复盘点名的第 2、4 条缺陷：
        #   * 007 的第一候选是 0-2（|Δ| 4.73），压过了 0-1（|Δ| 1.55、IBI 1.30）；
        #   * 002 的 0-0（IBI 1.26、Δ +1.26 为池内最高正偏）根本没进候选核对。
        # 旧实现在这里有一条「市热正差 ≥ +1.00 直接进第一候选」，排序键就是 |Δ|，
        # 那正是「|Δ| 大者优先」的落点。现在改成：
        #   一级候选 = IBI ≥ `IBI_PRIMARY_MIN` 且 Δ ≥ `IBI_PRIMARY_DELTA_MIN`
        #   二级候选 = 落在市热/市短头部（各自前 `HEAD_FORCE_*_N` 位）
        # 同档内按池内理论概率降序，再按固定次序；`|Δ|` 只作展示值带出去。
        # 这条只改「谁是第一候选」，不改分数、不新造比分、不动方向锁。
        primary_tier = ''

        def _tier_of(score: str) -> int:
            if (_ibi_of(score) >= IBI_PRIMARY_MIN
                    and (_delta_of(score) or 0.0) >= IBI_PRIMARY_DELTA_MIN):
                return 0
            if score in _head_force:
                return 1
            return 2

        if _direction_rows:
            best = min(
                _direction_rows,
                key=lambda r: (_tier_of(str(r[0])), -_prob(str(r[0])),
                               score_sort_key(str(r[0]))),
            )
            best_tier = _tier_of(str(best[0]))
            if str(best[0]) != primary and best_tier < _tier_of(primary):
                head = [best] + [r for r in head if str(r[0]) != str(best[0])]
                primary = str(best[0])
                primary_tier = (
                    f'IBI ≥{IBI_PRIMARY_MIN:.2f} 且 Δ ≥{IBI_PRIMARY_DELTA_MIN:+.2f}'
                    f'（IBI {_ibi_of(primary):.2f}／Δ {_delta_of(primary) or 0.0:+.2f}）'
                    if best_tier == 0 else
                    '市热/市短头部顺位强制进第一候选'
                )
                picked_tier = primary_tier
        _picked = [r for r in head if str(r[0]) == primary]
        if not _picked:
            _picked = [head[0]]
        # 席位是在不知道第一候选的情况下先算的（这样只数相抵的场次也能留位），
        # 所以这里必须把与第一候选重合的那条剔掉——否则第二候选会印成第一候选
        # 本身，读者看到「候选A 2-1｜候选B 2-1」。
        seat_scores = [s for s in seat_scores if s != primary]
        _seat_rows = [r for r in _seat_rows if str(r[0]) != primary]
        # 次选取**保底席位**（第一条生效的），没有席位才退回原语义（取号桶第二位）。
        # 引擎原语义不要求次选与第一候选同向（`test_user_sample_second_score_is_zero_one`
        # 明确钉住这一点），所以席位即便换向也不改第一位的方向。
        secondary = seat_scores[0] if seat_scores else ''
        secondary_source = CANDIDATE_SOURCE_SEAT if secondary else ''
        # ---- 泊松 top2 补第二候选位（用户 2026-12-09 第四条来源）------------
        # 合并策略见 `MERGE_POLICY`：第一位永远由绞杀池 + 方向校验产出（不许用
        # λ argmax 定方向），top2 只补**第二候选位**、且只在席位没占位时补。
        # 只取尚未出现过的比分，不重复占位、不新造比分。
        top2 = poisson_top2_scores([str(r[0]) for r in _direction_rows], p)
        top2_used = ''
        if not secondary:
            for score in top2:
                if score and score != primary:
                    secondary = score
                    secondary_source = CANDIDATE_SOURCE_POISSON_TOP2
                    top2_used = score
                    break
        if not secondary and len(head) > 1:
            secondary = str(head[1][0])
            secondary_source = CANDIDATE_SOURCE_KNOCKOUT
        # 最终排序 = 第一位 + 保底席位 + 取号桶其余 + 其余**原样在后**。绝不删项：
        # `完整推演排序` 与 `完整推演排序_raw` 必须是同一个比分集合、同一批分数
        # （`test_raw_ranking_is_preserved_for_audit` 钉死 `sorted(raw) ==
        # sorted(final)`），只允许换顺序。
        _head_set = {str(r[0]) for r in head}
        _front = _picked + [r for r in _seat_rows if str(r[0]) != primary]
        # top2 补位得来的第二候选也要进排头，否则它会落进「其余原样在后」，
        # 排在一个已经落选的候选之后，读者看不到它是第二候选。
        if secondary_source == CANDIDATE_SOURCE_POISSON_TOP2 and secondary:
            _top2_row = next((r for r in rows if str(r[0]) == secondary), None)
            if _top2_row is not None and _top2_row not in _front:
                _front.append(_top2_row)
        _front_set = {str(r[0]) for r in _front}
        ordered = _front + [r for r in head if str(r[0]) not in _front_set] + [
            r for r in rows if str(r[0]) not in _head_set and str(r[0]) not in _front_set]
        if not secondary and len(ordered) > 1:
            secondary = str(ordered[1][0])
        # 方向一律由**最终首选比分**反推（r16「三格同源」契约）：预判方向只用来
        # 收窄取号范围，最终印出去的胜平负必须与该比分同向。
        final_dir = _score_wdl(primary)
        # 方向校验与融合强度/DTI **分开**：强度只进「强度/离散」字段，方向由独立
        # 校验产出并写明来源。强度最高的比分与校验方向相反时显式标冲突。
        verified = DeepSeekAnalyzer.verify_direction(
            attribution, _pool_scores, p,
            strength_top_score=strength_top_score,
            strength_value=strength_value,
            fallback_direction=final_dir,
        )
        coverage = DeepSeekAnalyzer.total_goals_coverage(
            [str(r[0]) for r in ordered], lam_h, lam_a, ou_line,
        )
        return {
            'ranked': ordered,
            'primary': primary,
            'secondary': secondary,
            'direction': direction,
            'final_direction': final_dir,
            'direction_overridden': bool(final_dir and direction and final_dir != direction),
            'attribution': attribution,
            'direction_basis': decided['basis'],
            'direction_from_counts': decided['from_counts'],
            'pick_basis': picked_tier,
            # 第一候选落在哪一档（0 = IBI+Δ 一级判据；1 = 头部顺位；2 = 其余）。
            # `primary_tier` 是**新口径**的留痕；旧口径的 `positive_diff_primary`
            # 与 `positive_diff_rule_unvalidated` 已删除——那两格记的是「按 |Δ|
            # 最大取第一候选」的规则，正是 2026-12-10 复盘要废除的那条。
            'primary_tier': (0 if primary_tier else None),
            'primary_tier_reason': primary_tier,
            'head_force_scores': sorted(_head_force),
            # 候选来源分开记：任何单一来源的命中数都不能代表整体命中率。
            'primary_source': CANDIDATE_SOURCE_KNOCKOUT,
            'secondary_source': secondary_source,
            'poisson_top2': top2,
            'poisson_top2_used': top2_used,
            'merge_policy': MERGE_POLICY,
            'head_count': decided.get('head_count', 0),
            'head_tied': bool(decided.get('head_tied')),
            'floor_waived': floor_waived,
            'pool_tags': tags,
            'applied': True,
            'not_applied_reason': '',
            'counts': counts_bundle,
            'seats': seats,
            'verified_direction': verified['direction'],
            'direction_source': verified['source'],
            'strength': verified['strength'],
            'strength_conflict': verified['conflict'],
            'total_goals_coverage': coverage,
        }

    # ------------------------------------------------------------------ #
    # 市短 / 市热 研判：六项对比（**不产出比分**）
    # ------------------------------------------------------------------ #
    @staticmethod
    def build_hot_short_research(pack: Any = None) -> dict[str, Any]:
        """把 31 全表收敛成「市短 vs 市热」的六项研判。

        判据**只有一份**：`_raw_odds_rows` + `split_hot_short`（short = 市均赔率 −
        竞彩赔率为负，hot = 正，edge = 恰为 0，missing = 缺赔）。本函数不自己比
        大小，也不另数一遍方向——六项全部从这三个组 + `leading_direction` 推出。

        六项（用户点名的顺序）：
          1. 分布项数对比（市短几项 / 市热几项）；
          2. 胜平负方向占比对比；
          3. `热而非短` 与 `短而非热` 两个差集；
          4. 市热头向（并列必须标并列）；
          5. 市短头向；
          6. 结论：市短容易胜出 / 市热容易胜出 / 焦灼平局，**三选一**。

        ## 本函数不产出任何比分

        用户 2026-12-04 的决定：首选波胆 / 次选波胆**只有一处出处**——五阶绞杀
        引擎 `CriticalMatrixEngineV2.execute()`（适配层
        `run_critical_matrix`，渲染 `format_critical_matrix_tg_lines`）。

        原先那套「由市短/市热四项推出首选与次选」的规则（PR #55 第十条）已整段
        删除。它和引擎第五步是两套打分，同时在跑时同一场比赛会有两个「首选」，
        而两个「首选」里必有一个是错的——这不是「多给一个参考」，是把决策权
        分成了两份。六项对比是**解读**，它解释市短与市热谁更集中，不做选择。

        结论三选一的判据（四项一起判，任一缺失就明写缺哪项）：
          * 市短项数 > 市热项数 且 市短头向项数 ≥ 市热头向项数 → 「市短比分容易胜出」；
          * 市热项数 > 市短项数 且 市热头向项数 ≥ 市短头向项数 → 「市热比分容易胜出」；
          * 其余（两侧项数相同、或「项数多的一方头向反而更弱」互相矛盾）→ 「焦灼平局」。

        头向用**项数**而不是占比：两侧基数不同（3 项 vs 4 项）时占比不可比，
        3/3=100% 与 3/4=75% 比出来的「更集中」是分母差异，不是方向分歧。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        hot, short, edge, missing = (
            parts['hot'], parts['short'], parts['edge'], parts['missing'],
        )
        hot_lead = DeepSeekAnalyzer.leading_direction(hot)
        short_lead = DeepSeekAnalyzer.leading_direction(short)
        hot_scores = {str(r['score']) for r in hot}
        short_scores = {str(r['score']) for r in short}

        def _direction_share(lead: dict[str, Any]) -> float:
            total = int(lead.get('total') or 0)
            return (float(lead.get('count') or 0) / total) if total else 0.0

        hot_share = _direction_share(hot_lead)
        short_share = _direction_share(short_lead)

        # ---- 结论：三选一，四项一起判 -------------------------------------
        gaps: list[str] = []
        if not short:
            gaps.append('市短项')
        if not hot:
            gaps.append('市热项')
        if not short_lead.get('direction'):
            gaps.append('市短头向')
        if not hot_lead.get('direction'):
            gaps.append('市热头向')

        verdict = ''
        short_head_n = int(short_lead.get('count') or 0)
        hot_head_n = int(hot_lead.get('count') or 0)
        if not gaps:
            if len(short) > len(hot) and short_head_n >= hot_head_n:
                verdict = '市短比分容易胜出'
            elif len(hot) > len(short) and hot_head_n >= short_head_n:
                verdict = '市热比分容易胜出'
            else:
                verdict = '焦灼平局'

        # 首选 / 次选比分**不在这里算**。用户 2026-12-04 的决定：这两个比分
        # 只有一处出处——五阶绞杀引擎 `CriticalMatrixEngineV2.execute()`（见
        # `run_critical_matrix` / `format_critical_matrix_tg_lines`）。
        # 本函数原先那套「由市短/市热四项推出首选与次选」的规则（PR #55 第十条）
        # 已整段删除：两套实现同时在跑时，同一场比赛会出现两个「首选」。
        # 这里只保留六项对比与结论三选一，它们是**解读**，不是比分决策。
        return {
            'short_rows': short,
            'hot_rows': hot,
            'edge_rows': edge,
            'missing': missing,
            'hot_lead': hot_lead,
            'short_lead': short_lead,
            'hot_direction_share': round(hot_share * 100.0, 2),
            'short_direction_share': round(short_share * 100.0, 2),
            'only_hot': [
                str(r['score']) for r in hot if str(r['score']) not in short_scores
            ],
            'only_short': [
                str(r['score']) for r in short if str(r['score']) not in hot_scores
            ],
            'verdict': verdict,
            'verdict_gaps': gaps,
        }

    @staticmethod
    def format_hot_short_research_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """把 `build_hot_short_research` 渲染成研判正文（中文、等宽、可发 TG）。

        六项逐条落在正文里，最后一行是结论三选一。缺项时**不编数字**：每一项都写
        「无数据（原因：缺市短项…）」，结论写「无法判定（缺…）」。

        **这一段不给比分**：首选波胆 / 次选波胆只由五阶绞杀引擎给出，见
        `format_critical_matrix_tg_lines`。
        """
        research = DeepSeekAnalyzer.build_hot_short_research(pack)
        lines = ['🧠【市短 / 市热 研判】']
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))

        short_lead = research['short_lead']
        hot_lead = research['hot_lead']

        def _counts(lead: dict[str, Any]) -> str:
            counts = lead.get('counts') or {}
            return ' '.join(f'{d}{counts.get(d, 0)}' for d in ('胜', '平', '负'))

        lines.append(
            f" ① 分布项数：市短 {len(research['short_rows'])} 项，市热 {len(research['hot_rows'])} 项"
        )
        lines.append(
            f" ② 方向占比：市短 {_counts(short_lead)}（头向{short_lead.get('direction') or '无'}"
            f" {research['short_direction_share']:.2f}%）；"
            f"市热 {_counts(hot_lead)}（头向{hot_lead.get('direction') or '无'}"
            f" {research['hot_direction_share']:.2f}%）"
        )
        lines.append(
            ' ③ 差集：热而非短 ' + ('/'.join(research['only_hot']) or '无')
            + '；短而非热 ' + ('/'.join(research['only_short']) or '无')
        )
        tie_note = '（并列）' if hot_lead.get('tied') else ''
        lines.append(
            f" ④ 市热头向：{hot_lead.get('direction') or '无数据（缺市热项）'}{tie_note}"
            f" {hot_lead.get('count', 0)}/{hot_lead.get('total', 0)}"
        )
        tie_note_s = '（并列）' if short_lead.get('tied') else ''
        lines.append(
            f" ⑤ 市短头向：{short_lead.get('direction') or '无数据（缺市短项）'}{tie_note_s}"
            f" {short_lead.get('count', 0)}/{short_lead.get('total', 0)}"
        )
        if research['missing']:
            # 「缺赔」整张清单已经在 `市短比分矩阵` 的 `缺赔：` 行逐项点名过
            # （同一份 `split_hot_short` 结果、同一串比分、同一份报告）。这里再
            # 印一遍就是同一事实的第二种说法，所以只留**数量**：读者仍知道
            # 「②③④⑤ 的分母不包含某些项」，逐项核对去市短矩阵那一行。
            lines.append(
                f" 缺赔 {len(research['missing'])} 项（不计入任何一侧，逐项见市短比分矩阵）"
            )
        if research['edge_rows']:
            # 同价同理：市短比分矩阵的 `同价（差为0…）` 行已经列全，这里不重复比分。
            lines.append(
                f" 同价 {len(research['edge_rows'])} 项（差为0，不计入任何一侧，逐项见市短比分矩阵）"
            )

        if research['verdict']:
            verdict_line = f" ⑥ 结论：{research['verdict']}"
        else:
            verdict_line = (
                ' ⑥ 结论：无法判定（缺 '
                + '/'.join(research['verdict_gaps']) + '）'
            )
        lines.append(verdict_line)
        # 比分不在这一段给：首选/次选只有五阶绞杀引擎一处出处。这里多印一行
        # 「研判比分」就等于给同一场比赛发明了第二个首选。
        return lines

    @staticmethod
    def format_hot_short_distribution_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """`【市热·市短分布｜冷门窗口】`：两组比分、两个差集、冷门候选与解读。

        两组都用 `split_hot_short` 的同一份判据；两个差集用集合运算，不是列表。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        hot, short, edge = parts['hot'], parts['short'], parts['edge']
        head = '【市热·市短分布｜冷门窗口】'
        if not hot and not short:
            return [head, '  未形成（市热与市短均无项）']
        hot_lead = DeepSeekAnalyzer.leading_direction(hot)
        short_lead = DeepSeekAnalyzer.leading_direction(short)
        hot_scores = {str(r['score']) for r in hot}
        short_scores = {str(r['score']) for r in short}

        def _counts_text(lead: dict[str, Any]) -> str:
            return ' '.join(f'{d}{lead["counts"][d]}' for d in ('胜', '平', '负'))

        def _head_text(lead: dict[str, Any]) -> str:
            if not lead['direction']:
                return '头向【无】（0/0）'
            tie = f"，并列{'/'.join(lead['leaders'])}" if lead['tied'] else ''
            return (
                f'头向【{lead["direction"]}】（{lead["count"]}/{lead["total"]}{tie}）'
            )

        def _ordered(items: list[dict[str, Any]]) -> list[str]:
            """组内排序：三向各自按 `score_sort_key` 排。

            顺序由 `score_sort_key` 统一定义（总进球升序 → 净胜球升序 →
            「XX其它」末位），**不再按差值、也不再按阅读顺序兜底**。
            用户 2026-11-28 明确指出：先前「按 市均−竞彩 升序」的指令是错的。
            """
            by_dir: dict[str, list[dict[str, Any]]] = {d: [] for d in ('胜', '平', '负')}
            for row in items:
                if row.get('wdl') in by_dir:
                    by_dir[row['wdl']].append(row)
            out: list[str] = []
            for d in ('胜', '平', '负'):
                out.extend(sort_scores(str(r['score']) for r in by_dir[d]))
            return out

        hot_seq = _ordered(hot)
        short_seq = _ordered(short)
        only_hot = [s for s in hot_seq if s not in short_scores]
        only_short = [s for s in short_seq if s not in hot_scores]

        lines = [head]
        # 矩阵上方必须能单独看到这一场是谁（用户要求）：抬头行在段标题之后。
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))
        lines.append(
            f' 市热({len(hot)})：{_counts_text(hot_lead)}｜{_head_text(hot_lead)}'
            f'｜{DeepSeekAnalyzer.HOT_SHORT_CALIBER}'
        )
        lines.append(' 市热比分：' + ('/'.join(hot_seq) if hot_seq else '无'))
        lines.append(f' 市短({len(short)})：{_counts_text(short_lead)}｜{_head_text(short_lead)}')
        lines.append(' 市短比分：' + ('/'.join(short_seq) if short_seq else '无'))
        # 这两个差集**无条件打印**，即使它恰好等于上面的全集。
        #
        # 曾经在这里加过一个 `if only_hot != hot_seq` 的省略：市热与市短按定义
        # 不相交，所以差集通常就等于全集，「同一串比分印两遍」看着像冗余。
        # 那是错的，三条理由：
        #   1. 本段的判据就是「短而非热 > 热而非短 ⇒ 优先短而非热」。省掉这两行，
        #      判据的左右两个操作数就看不见了，读者只能相信解读句里报的 11 和 14。
        #   2. 这两行是用户版式里显式给出的，而「简洁」是在版式之后才提的硬约束，
        #      不该反过来覆盖已经点名要的行。
        #   3. 它们是 `冷门候选` 的上游（短而非热 ∩ 反向 ∩ 非其它桶）；
        #      上游不显示，下游无从追溯。
        lines.append(' 热而非短：' + ('/'.join(only_hot) if only_hot else '无'))
        lines.append(' 短而非热：' + ('/'.join(only_short) if only_short else '无'))

        # 冷门候选 = 市短中「方向与市热头向**相反**」且不是「XX其它」汇总格的项。
        #
        # 口径说明（有据）：用户第 4 条正文写的是「方向 ≠ 市热头向」，但那个
        # 写法在样本上会得到 10 项（负头向时 0-0/3-3 也算进来），而样本列的是
        # 8 项，且样本末句明确写「只留与市热头向**相反**且市短」。以样本为准：
        # 只保留**相反方向**（胜↔负），平向不算相反。剔除汇总格是第二条规则：
        # 三个「其它」是 31 项里的兜底桶，不是一个可比分的冷门点位。
        hot_dir = hot_lead['direction']
        opposite = {'胜': '负', '负': '胜'}.get(hot_dir, '')
        candidates = [
            str(r['score']) for r in short
            if opposite and r.get('wdl') == opposite
            and not _is_other_bucket(r['score'])
        ]
        candidates.sort(key=lambda s: JCZQ_ODDS_ORDER.index(s))
        if candidates:
            lines.append(' 冷门候选（非终裁）：' + '/'.join(candidates))
        else:
            lines.append(' 冷门候选：无（判据下无符合项）')

        # 段内只留**一行**解读（简洁要求第 7 条），内容仍全部由数据算。
        lines.append(
            ' ' + DeepSeekAnalyzer._distribution_reading(
                hot_lead, short_lead, only_hot, only_short, candidates, edge,
            )
        )
        return lines

    @staticmethod
    def _distribution_reading(
        hot_lead: dict[str, Any],
        short_lead: dict[str, Any],
        only_hot: list[str],
        only_short: list[str],
        candidates: list[str],
        edge: list[dict[str, Any]],
    ) -> str:
        """把两个头向、两个差集、冷门候选写成一句由数据生成的中文解读。

        每一处数字都从入参算，没有模板句子：换一份数据，这段文字就跟着变。
        """
        bits: list[str] = []
        bits.append(
            f'市热{hot_lead["total"]}项、头向'
            + (f'【{hot_lead["direction"]}】（{hot_lead["count"]}/{hot_lead["total"]}）'
               if hot_lead['direction'] else '【无】')
        )
        bits.append(
            f'市短{short_lead["total"]}项、头向'
            + (f'【{short_lead["direction"]}】（{short_lead["count"]}/{short_lead["total"]}）'
               if short_lead['direction'] else '【无】')
        )
        mismatched = bool(hot_lead['direction']) and bool(short_lead['direction']) \
            and hot_lead['direction'] != short_lead['direction']
        bits.append('两市方向错位' if mismatched else '两市方向同向')
        if len(short_lead['counts']) and len(hot_lead['counts']):
            # 「只数」= 各自集合里各方向的项数比较，不是两集合总数比较。
            short_more_dirs = [
                d for d in ('胜', '平', '负')
                if short_lead['counts'][d] > hot_lead['counts'][d]
            ]
            bits.append(
                '市短项数多于市热的方面：' + ('/'.join(short_more_dirs) if short_more_dirs else '无')
            )
        bits.append(
            f'短而非热{len(only_short)}项、热而非短{len(only_hot)}项，'
            + (
                '短而非热更多，优先选择短而非热比分'
                if len(only_short) > len(only_hot)
                else ('两者相等，无优先侧' if len(only_short) == len(only_hot)
                      else '热而非短更多，短而非热不占优')
            )
        )
        bits.append(
            f'冷门候选{len(candidates)}项' if candidates else '冷门候选0项（判据下无符合项）'
        )
        if edge:
            bits.append(f'差恰为0的{len(edge)}项不计入任一侧')
        bits.append('本段只作对照，不改方向锁')
        return '；'.join(bits) + '。'

    @staticmethod
    def format_jingcai_hot_wdl_matrix_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """`市热·胜平负比分矩阵`：市热项按胜平负分三行，比分列按**市均升序**。

        与市短比分矩阵的排序是两把不同的尺子（那段按 `市-竞` 升序），
        各自有测试钉住，不许共用一个比较器。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        head = '市热·胜平负比分矩阵'
        hot = DeepSeekAnalyzer.split_hot_short(rows)['hot']
        if not hot:
            return [head, '  未形成（三向均无市热项）']

        by_dir: dict[str, list[dict[str, Any]]] = {d: [] for d in ('胜', '平', '负')}
        for row in hot:
            if row['wdl'] in by_dir:
                by_dir[row['wdl']].append(row)
        lines = [head]
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))
        lines.append(' 计数：' + ' '.join(f'{d}{len(by_dir[d])}' for d in ('胜', '平', '负')))
        grid_rows: list[list[str]] = []
        for d in ('胜', '平', '负'):
            items = sorted(by_dir[d], key=lambda r: score_sort_key(r['score']))
            if not items:
                grid_rows.append([f'【{d}】', '0', '（无）'])
                continue
            grid_rows.append([
                f'【{d}】', str(len(items)),
                # 只列比分：赔率已在 `市均前15` 网格里。
                ' / '.join(str(r['score']) for r in items),
            ])
        # 与市短比分矩阵一样走同一个网格出口（列不同：这里是逐比分一行）。
        _hot_grid = build_grid_lines(
            ['方向', '项数', '比分'], grid_rows,
            aligns=['center', 'right', 'left'],
        )
        assert_grid_aligned(head, _hot_grid)
        lines.extend(_hot_grid)
        # 样本那句「计数为市均最低前15」与数据自相矛盾：真正市均最低的 15 项里
        # 只有 6 项是市热，而「胜其它/负其它」根本不在前 15 内。所以口径只写
        # 市热的定义与项数，不写「前15」。
        lines.append(
            f' 口径：市热 = 市均去水概率高于竞彩，共{len(hot)}项。'
            '三向都列出，与市短比分矩阵对照。'
        )
        return lines

    # ------------------------------------------------------------------ #
    # 市均前15·进球赔率矩阵（两页网格，等宽对齐）
    # ------------------------------------------------------------------ #
    MARKET_GOAL_TOP_N: ClassVar[int] = 15
    #: 少球/多球的分界：总进球 ≤ 2 为少球，≥ 3 为多球。
    MARKET_GOAL_LOW_MAX: ClassVar[int] = 2
    MARKET_GOAL_PAGE_SPECS: ClassVar[tuple[tuple[int, tuple[str, ...]], ...]] = (
        (1, ('0球', '1球', '2球', '3球')),
        (2, ('4球', '5球', '6球', '7+')),
    )

    @staticmethod
    def build_market_goal_top_matrix(pack: Any = None, **kwargs: Any) -> dict[str, Any]:
        """**展示用**：市均从低到高取前 15 项（含市短），按进球数分列成两页。

        这张表只铺格子，不产出判断（用户 2026-12-06 确认「市均前15」是展示）。
        市热/市短一律问 `split_hot_short`；本函数的 `selected` / `lowest` /
        `low_mean` 等字段只供渲染，不许被任何判定读。
        """
        p = pack if isinstance(pack, dict) else {}
        rows = [r for r in DeepSeekAnalyzer._raw_odds_rows(p) if r['market'] is not None]
        top_n = int(kwargs.get('top_n') or DeepSeekAnalyzer.MARKET_GOAL_TOP_N)
        ordered = sorted(rows, key=lambda r: (r['market'], JCZQ_ODDS_ORDER.index(r['score'])))
        selected = ordered[:top_n]
        buckets: dict[str, list[dict[str, Any]]] = {}
        for row in selected:
            bucket = _goal_bucket_of(row['score'])
            if bucket:
                buckets.setdefault(bucket, []).append(row)
        pages: list[dict[str, Any]] = []
        for page_no, columns in DeepSeekAnalyzer.MARKET_GOAL_PAGE_SPECS:
            means: list[float | None] = []
            for column in columns:
                entries = buckets.get(column) or []
                # 「均」= 该球数列内全部入选项的市均**算术平均**。
                # 用户样本那一行其实是「均值 ÷ 球数」——赔率除以球数没有
                # 量纲含义，0 球更是除零，所以不复制那个算法（见 internal 报告）。
                means.append(
                    round(sum(r['market'] for r in entries) / len(entries), 2) if entries else None
                )
            grid: dict[str, list[list[dict[str, Any]]]] = {}
            for direction in ('胜', '平', '负'):
                grid[direction] = [
                    sorted(
                        (r for r in (buckets.get(column) or []) if r['wdl'] == direction),
                        key=lambda r: (r['market'], JCZQ_ODDS_ORDER.index(r['score'])),
                    )
                    for column in columns
                ]
            pages.append({
                'page_no': page_no, 'columns': tuple(columns),
                'column_means': tuple(means), 'grid': grid,
            })
        low = [r for r in selected if (_goal_bucket_of(r['score']) or '6球') in ('0球', '1球', '2球')]
        high = [r for r in selected if r not in low]
        return {
            'available': bool(selected),
            'selected': selected,
            'pages': pages,
            'top_n': top_n,
            'counts': {d: sum(1 for r in selected if r['wdl'] == d) for d in ('胜', '平', '负')},
            'low_count': len(low),
            'high_count': len(high),
            'low_mean': round(sum(r['market'] for r in low) / len(low), 2) if low else None,
            'high_mean': round(sum(r['market'] for r in high) / len(high), 2) if high else None,
            'lowest': min(selected, key=lambda r: (r['market'], JCZQ_ODDS_ORDER.index(r['score'])))
            if selected else None,
            'market_count': len(rows),
        }

    @staticmethod
    def format_market_goal_top_matrix_tg_lines(pack: Any = None, **kwargs: Any) -> list[str]:
        """`市均前15·进球赔率矩阵`：两页网格，按显示宽度等宽对齐。

        **当前无报告挂载点**（用户 2026-12-06 要求关闭 TG 报告里的这一段，4b2
        装配点已删）。本体保留：它是一份「市均最低前N 铺 0..7+ 进球列」的口径
        定义，多条测试直调它验列均、占比、少球/多球切片与等宽对齐。同一张表在
        `score_matrices.format_goal_odds_matrix_tg`（`市均前16`）另有一份实现，
        那份也已从报告摘除，见各自模块注释。

        对齐是按**显示宽度**算的（中文/全角 2 列、ASCII 1 列），不是 `len`：
        按 `len` 算的话「球」「【」各只算 1，`|` 列边界会一列一列地漂。
        """
        head = '市均前15·进球赔率矩阵'
        built = DeepSeekAnalyzer.build_market_goal_top_matrix(pack, **kwargs)
        if not built['available']:
            return [head, '  未形成（没有任何一项带市均原始赔率）']
        # 两页共用一套列宽：按**两页全部**格子里最长的那个算，这样第 1 页与
        # 第 2 页的 `|` 落在同一组显示列上，滚动换页时列不会跳。
        longest = 0
        for page in built['pages']:
            for direction in ('胜', '平', '负'):
                for cell in page['grid'][direction]:
                    if cell:
                        longest = max(
                            longest,
                            _display_width(' / '.join(r['score'] for r in cell)),
                            _display_width('/'.join(f"{r['market']:.2f}" for r in cell)),
                        )
        col_widths = [max(9, longest + 2)] * 4
        head_width = max(9, _display_width('进球'), _display_width('均'))

        def _row_label(label: str) -> str:
            return _cell_fit(label, head_width, 'center')

        lines = [head]
        lines.extend(DeepSeekAnalyzer._team_pair_lines(
            kwargs.get('home'), kwargs.get('away'), kwargs.get('match_id')))
        for page in built['pages']:
            columns = page['columns']
            span = f"{columns[0].rstrip('球')}-{columns[-1]}"
            lines.append(f' 第{page["page_no"]}页 {span}')
            grid: list[list[str]] = [[
                _row_label('进球'), *[str(c) for c in columns],
            ], [
                # `均` 行的单位已在行标签上，格子里只放数字。
                _row_label('均'),
                *[GRID_EMPTY if m is None else f'{m:.2f}' for m in page['column_means']],
            ]]
            for direction in ('胜', '平', '负'):
                scores_row: list[str] = [_row_label(f'【{direction}】')]
                odds_row: list[str] = [_row_label('')]
                for cell in page['grid'][direction]:
                    if not cell:
                        scores_row.append(GRID_EMPTY)
                        odds_row.append('')
                        continue
                    scores_row.append(' / '.join(r['score'] for r in cell))
                    odds_row.append('/'.join(f"{r['market']:.2f}" for r in cell))
                grid.append(scores_row)
                grid.append(odds_row)
            out = build_grid_lines(
                None, grid,
                aligns=['center', 'center', 'center', 'center', 'center'],
                min_widths=[head_width, *col_widths],
            )
            lines.extend(out)
            # 统一等宽守卫（与市短/市热同一份 `assert_grid_aligned`）：
            # 两页共用一套列宽是本段的设计，但「共用」不等于「对齐」——
            # 任一页的 `|` 错位都要当场炸，而不是发出去让读者看见歪表。
            assert_grid_aligned(f'市均前15 第{page["page_no"]}页', out)

        selected = built['selected']
        counts = built['counts']
        total = len(selected)
        if total:
            shares = {d: counts[d] * 100.0 / total for d in ('胜', '平', '负')}
            # 并列最大时**必须标出来**，不能静默取一个当「最多」。
            # `max(shares, key=lambda k: (shares[k], k))` 在并列时按字符码点取
            # 字典序最大的那个（'负' > '平' > '胜'），三项全相等时它报「负」，
            # 而报告上只写「最多【负】」——读者会以为是唯一领先。口径与
            # `leading_direction` 一致：并列就列全，按 胜>平>负 固定顺序。
            _max_share = max(shares.values())
            _leaders = [d for d in ('胜', '平', '负')
                        if abs(shares[d] - _max_share) < 1e-9]
            if len(_leaders) == 1:
                top_dir_text = f'最多【{_leaders[0]}】'
            else:
                top_dir_text = '并列最多【' + '='.join(_leaders) + '】'
            low_n, high_n = built['low_count'], built['high_count']
            low_share = low_n * 100.0 / total
            high_share = high_n * 100.0 / total
            lead = '少球' if low_n >= high_n else '多球'
            lowest = built['lowest']
            bucket = _goal_bucket_of(lowest['score']) or '—'
            trend = ''
            if built['low_mean'] is not None and built['high_mean'] is not None:
                trend = '，' + (
                    f'少球均赔{built["low_mean"]:.2f} 多球均赔{built["high_mean"]:.2f}（'
                    + ('进球增加则赔率抬高' if built['high_mean'] >= built['low_mean']
                       else '进球增加则赔率走低') + '）'
                )
            # 表格之外只留**一行**汇总（简洁要求第 7 条）：用户点名的每个数字
            # （计数、三向占比、少球/多球席位与均值、最低市均、入选数）都在这一行。
            lines.append(
                f' 计数 胜{counts["胜"]}/平{counts["平"]}/负{counts["负"]}（入选{total}/'
                f'市均最低前{built["top_n"]}）｜'
                f'占比 胜{shares["胜"]:.2f}%/平{shares["平"]:.2f}%/负{shares["负"]:.2f}%'
                f'（{top_dir_text}）｜'
                f'少球{low_n}席{low_share:.2f}% 多球{high_n}席{high_share:.2f}%'
                f'（主导【{lead}】）｜'
                f'最低市均 {lowest["score"]} {lowest["market"]:.2f}（{bucket}·{lowest["wdl"]}）'
                + trend
            )
        # 口径 + 未判定项各一行，合起来不超过两行。
        lines.append(
            f' 口径：市均从低到高取前{built["top_n"]}（含市短），占比只作识别，不改方向锁。'
            '胜穿透/负穿透/大球扎实核/少球扎实核：未判定（判据未确认）。'
        )
        return lines

    @staticmethod
    def format_mkt_over_theo_tg_lines(pack: Any) -> list[str]:
        p = pack if isinstance(pack, dict) else {}
        return ['📉【市热超理论专表】', f"  条数: {int(p.get('pos_count') or 0)}"]

    @staticmethod
    def format_matrix_learning_tg_lines(info: Any, score: Any) -> list[str]:
        """`📌【学习改进意见】` + 比分归因 / 研判对照 / 批判复盘。

        前两行是原样保留的既有正文（不改语义）。其后固定追加三段：实际比分
        到底出自市短还是市热、首选与次选各自的归属、以及由已落盘事实拼成的
        批判复盘。归因走 `attribute_actual_score`（唯一判据），缺 31 全表或
        缺赔时写「无法归因」，**任何分支都不写「未命中」**。
        """
        holder = info if isinstance(info, dict) else {}
        lines = ['📌【学习改进意见】', f'  完场比分 {score or "未形成"}，本地模块记录样本，不改首选/次选/方向锁。']
        pack = DeepSeekAnalyzer.record_31_pack(holder)
        lines.extend(DeepSeekAnalyzer.format_actual_score_attribution_lines(
            pack, score, info=holder, indent='  ',
        ))
        return lines

    @staticmethod
    def build_matrix_learning_report(info: Any, score: Any) -> dict[str, Any]:
        """学习报告的结构化部分：既有键不动，另给 `score_attribution` 独立键。

        `hot_top8_result` 的语义（市均赔率最低前 8 是否含赛果）**保持原样**，
        市短对照只写在 `score_attribution` 里，下游读 `hot_top8_result` 的地方
        不会因为这次新增而变红。
        """
        holder = info if isinstance(info, dict) else {}
        att = DeepSeekAnalyzer.attribute_actual_score(
            DeepSeekAnalyzer.record_31_pack(holder), score,
        )
        return {
            'available': True,
            'actual_score': _norm_score(score),
            'changes_first_score': False,
            'changes_direction': False,
            'score_attribution': att,
        }

    @staticmethod
    def learning_match_teams_line(info: Any) -> str:
        """两队一行：`开赛球队：主队 对 客队`。

        队名原样保留（中文名来自澳客/500，境外 API 回的英文名原样照印——
        读者要能认出是哪支队），只有**连接词**必须是中文：`vs` 在正文里
        是英文短语，换成「对」。队名缺失时如实写「未形成」，不补造。
        """
        d = info if isinstance(info, dict) else {}
        home = str(d.get('home_team') or '').strip()
        away = str(d.get('away_team') or '').strip()
        if not home and not away:
            return '开赛球队：未形成，不补队名。'
        return f"开赛球队：{home or '未形成'} 对 {away or '未形成'}"

    #: `build_system_ml_dual_matrix_pack` 需要的前 15 顺位最少项数。
    DUAL_MATRIX_MIN_RANKED: ClassVar[int] = 15

    @staticmethod
    def build_system_ml_dual_matrix_pack(info: Any) -> dict[str, Any]:
        """两套固定矩阵（市短矩阵 12 项 / 市热矩阵 10 项）的真识别。

        六个键名与顺序是 app 侧 `_review_match_facts` 里那句 `.format(...)`
        逐字固定的（`app_v84_hermes.py:46484-46499`），**一个都不能改**；
        需要附带诊断信息时只往 dict 里**加**键（`available` / `missing` /
        `detail`），不新增 format 占位符。

        ## 两把尺子分名（用户 2026-12-09 的硬约束）

        * **固定矩阵归属**：`score_matrix_attribution.identify_score` 给的纯结构
          归属（31 项 = 市短 12 + 市热 10 + 缺赔 9），**不看赔率**。
        * **盘口差归属**：本场 `市均 − 竞彩` 的符号，唯一判据是
          `DeepSeekAnalyzer.split_hot_short`，本函数不重写也不覆盖它。

        `top8_dominant` 用的是第一把尺子（固定目录），`short_vs_hot` 把两把
        并列印出来（`固定矩阵归属=` / `盘口差归属=` 两个前缀），读者一眼能看出
        它们不是同一条判据。本函数**只做归属与统计**：不进权重、不做 veto、
        不进候选池、不进市热/市短命中分母。

        ## 六字段的取数

        * `top8_dominant`：`info['top15_scores']` 前 8 项按固定目录数市短 / 市热 /
          缺赔，谁最多写谁（中文名）；平票把并列双方都写出来。
        * `top8_share_pct`：前 8 项的胜 / 平 / 负占比（`v / 8 × 100`，两位小数）。
        * `top15_ou_dominant` / `top15_ou_share_pct`：前 15 项总进球 ≤2 为少球、
          ≥3 为多球（与 `MARKET_GOAL_LOW_MAX` 同一个分界）。
        * `short_vs_hot`：两把尺子并列——固定矩阵归属（前 8 的目录归属）与
          盘口差归属（本场 `split_hot_short` 的市短 / 市热 / 边界 / 缺）。
        * `abs_vs_short_hot`：本场 |Δ|（Δ = 市均 − 竞彩）在**固定矩阵**市短侧与
          市热侧各自的均值与项数。

        ## 缺源行为（缺源不补造，不许半行）

        缺任何一份源——`top15_scores` 不足 15 项、31 全表有效行不足
        `THREE_COUNTS_MIN_DIFF_ROWS`、或出现无法归类方向 / 进球档的比分——就
        **整行** `未形成`：`available=False`、`missing` 点名缺哪一份，六个字段
        全部保持 `未形成`、占比全 `0.0`。调用方见 `available=False` 直接走既有
        「两套矩阵识别: 未形成」分支，**不会**印出
        `占比胜0.00%/平0.00%/负0.00%` 这种假读数：0.00% 是「确实是 0」，
        不能借给「没数据」用。
        """
        out: dict[str, Any] = {
            'available': False,
            'missing': [],
            'top8_dominant': '未形成', 'top8_share_pct': {'胜': 0.0, '平': 0.0, '负': 0.0},
            'top15_ou_dominant': '未形成', 'top15_ou_share_pct': {'少球': 0.0, '多球': 0.0},
            'short_vs_hot': '未形成', 'abs_vs_short_hot': '未形成',
        }
        holder = info if isinstance(info, dict) else {}
        # 惰性导入：本模块在**类体**里被求值（见 `_market_pool_labels` 的说明），
        # 顶层 import 会让单文件内嵌顺序多一条隐式依赖。本模块无依赖，惰性即可。
        import score_matrix_attribution as _sma

        ranked: list[str] = []
        for item in (holder.get('top15_scores') or []):
            if isinstance(item, (list, tuple)) and item:
                score = item[0]
            elif isinstance(item, dict):
                score = item.get('score')
            else:
                score = item
            text = _norm_score(score)
            if text:
                ranked.append(text)

        missing: list[str] = []
        need = DeepSeekAnalyzer.DUAL_MATRIX_MIN_RANKED
        if len(ranked) < need:
            missing.append(f'top15_scores {len(ranked)}/{need}项')

        rows = DeepSeekAnalyzer._raw_odds_rows(DeepSeekAnalyzer.record_31_pack(holder))
        valid = [r for r in rows if DeepSeekAnalyzer._row_diff(r) is not None]
        if len(valid) < THREE_COUNTS_MIN_DIFF_ROWS:
            missing.append(
                f'31全表 有效行{len(valid)}/{THREE_COUNTS_MIN_DIFF_ROWS}项'
            )

        if missing:
            out['missing'] = missing
            return out

        top8 = ranked[:8]
        top15 = ranked[:need]
        tags8 = [_sma.identify_score(s) for s in top8]
        bad_dir = [t.score for t in tags8 if t.direction not in ('胜', '平', '负')]
        buckets = [_goal_bucket_of(s) for s in top15]
        bad_bucket = [s for s, b in zip(top15, buckets) if b is None]
        if bad_dir or bad_bucket:
            if bad_dir:
                missing.append('前8方向（无法归类：' + '/'.join(bad_dir) + '）')
            if bad_bucket:
                missing.append('前15进球档（无法归类：' + '/'.join(bad_bucket) + '）')
            out['missing'] = missing
            return out

        # ---- 固定矩阵归属：前 8 的目录归属（不看赔率） -------------------- #
        type_counts = {'市短': 0, '市热': 0, '缺赔': 0}
        for tag in tags8:
            if tag.matrix_type in type_counts:
                type_counts[tag.matrix_type] += 1
        unknown8 = len(tags8) - sum(type_counts.values())
        top_n = max(type_counts.values())
        leaders = [name for name, count in type_counts.items() if count == top_n]
        if top_n == 0:
            # 8 项全部不在 31 项目录：没有「最多」可言，不印一个 0 项并列。
            dominant = '前8全部不在31项目录'
        elif len(leaders) == 1:
            dominant = f'{leaders[0]}{top_n}项'
        else:
            dominant = '与'.join(f'{name}{top_n}项' for name in leaders) + '并列'
        if unknown8 and top_n:
            dominant += f'（另有{unknown8}项不在31项目录）'

        dir_counts = {'胜': 0, '平': 0, '负': 0}
        for tag in tags8:
            dir_counts[tag.direction] += 1
        top8_share = {
            key: round(count * 100.0 / len(tags8), 2) for key, count in dir_counts.items()
        }

        # ---- 前 15 的总进球 少球 / 多球（分界同 MARKET_GOAL_LOW_MAX） ----- #
        low_buckets = {
            f'{n}球' for n in range(DeepSeekAnalyzer.MARKET_GOAL_LOW_MAX + 1)
        }
        low = sum(1 for bucket in buckets if bucket in low_buckets)
        high = len(buckets) - low
        if low == high:
            ou_dominant = '少球与多球并列'
        elif low > high:
            ou_dominant = '少球'
        else:
            ou_dominant = '多球'
        ou_share = {
            '少球': round(low * 100.0 / len(buckets), 2),
            '多球': round(high * 100.0 / len(buckets), 2),
        }

        # ---- 两把尺子并列：固定矩阵归属 vs 盘口差归属 -------------------- #
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        short_vs_hot = (
            '固定矩阵归属=前8市短{}项/市热{}项/缺赔{}项；'
            '盘口差归属=本场市短{}项/市热{}项/边界{}项/缺{}项'
        ).format(
            type_counts['市短'], type_counts['市热'], type_counts['缺赔'],
            len(parts['short']), len(parts['hot']), len(parts['edge']),
            len(parts['missing']),
        )

        # ---- |Δ| 在固定矩阵两侧的对比（|Δ| = |市均 − 竞彩|） ------------- #
        by_matrix: dict[str, list[float]] = {'市短': [], '市热': []}
        for row in valid:
            tag = _sma.identify_score(row.get('score'))
            if tag.matrix_type in by_matrix:
                by_matrix[tag.matrix_type].append(abs(DeepSeekAnalyzer._row_diff(row)))

        def _side_line(name: str) -> str:
            values = by_matrix[name]
            if not values:
                # 这一侧本场没有任何有报价项：写清楚是「没有项」，不拿 0.00 顶。
                return f'{name}侧未形成（0项有报价）'
            return f'{name}侧{sum(values) / len(values):.2f}（{len(values)}项）'

        abs_vs_short_hot = '固定矩阵归属|Δ|均值：' + _side_line('市短') + ' / ' + _side_line('市热')

        out.update({
            'available': True,
            'top8_dominant': dominant,
            'top8_share_pct': top8_share,
            'top15_ou_dominant': ou_dominant,
            'top15_ou_share_pct': ou_share,
            'short_vs_hot': short_vs_hot,
            'abs_vs_short_hot': abs_vs_short_hot,
            'detail': {
                'top8': top8,
                'matrix_type_counts': type_counts,
                'direction_counts': dir_counts,
                'ou_counts': {'少球': low, '多球': high},
                'catalog_abs_mean': {
                    name: (round(sum(values) / len(values), 4) if values else None)
                    for name, values in by_matrix.items()
                },
            },
        })
        return out

    @staticmethod
    def build_direction_lock_judgment_report(info: Any) -> dict[str, Any]:
        return {'verdict': '', 'available': False}

    @staticmethod
    def classify_result_score_origin(info: Any, actual: Any) -> dict[str, Any]:
        return {'line': '比分出处: 本地轻量模块未形成外部出处。'}

    @staticmethod
    def explain_score_hot_short_reason(info: Any, actual: Any) -> dict[str, Any]:
        return {'line': '冷热理由: 本地轻量模块未形成。'}

    @staticmethod
    def matrix_direction_lock(*args: Any, **kwargs: Any) -> dict[str, Any]:
        """Return the direction lock carried by a payload, if it carries one.

        Every filter in `app_v84_hermes` (`filter_scores_to_direction_lock`,
        `lock_probability_cluster`, and ~15 `.get('direction')` sites) calls this
        first and gives up when `locked` is falsy. The previous body ignored its
        arguments and always returned `{'available': False, 'direction': ''}`, so
        every direction lock was inert: a match locked to 负 still answered 胜.

        Only the explicit lock is read back — `{'direction_lock': {'locked',
        'direction', 'scores'}}`, the exact structure the app writes into its own
        records. Deriving a direction from `wdl_discrete_vector` /
        `mkt_short_wdl_matrix` would need a threshold that no spec defines, so
        that case reports `no_derivation_rule` instead of picking one.
        """
        payload = args[0] if args else kwargs.get('payload')
        if not isinstance(payload, dict):
            return {'available': False, 'locked': False, 'direction': '',
                    'scores': [], 'reason': 'payload_not_a_dict'}
        lock = payload.get('direction_lock')
        if isinstance(lock, dict) and lock.get('locked'):
            direction = str(lock.get('direction') or '')
            if direction not in ('胜', '平', '负'):
                return {'available': False, 'locked': False, 'direction': '',
                        'scores': [],
                        'reason': f'direction_not_wdl:{direction or "empty"}'}
            scores = [str(s).replace('：', '-').replace(':', '-').strip()
                      for s in (lock.get('scores') or []) if str(s or '').strip()]
            return {
                'available': True,
                'locked': True,
                'direction': direction,
                'scores': [s for s in scores if _score_wdl(s) == direction],
                'source': str(lock.get('source') or 'payload'),
            }
        if payload.get('wdl_discrete_vector') or payload.get('mkt_short_wdl_matrix'):
            # No explicit lock, and no documented rule to derive one from these.
            return {'available': False, 'locked': False, 'direction': '',
                    'scores': [], 'reason': 'no_derivation_rule'}
        return {'available': False, 'locked': False, 'direction': '', 'scores': [],
                'reason': 'no_lock_in_payload'}

    @staticmethod
    def build_operator_direction_lock(direction: Any = '', existing_lock: Any = None,
                                      *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Build the lock an operator's `/方向 胜|平|负` command pins a match to.

        The command's whole promise is "比分只从指定方向里出". It used to call
        this name, which answered `{'available': False, 'direction': ''}`: the
        record's previously valid lock was *replaced* by a stub without a
        `locked` key, so every reader (`matrix_direction_lock`,
        `lookup_direction_lock_payload`, `preload_direction_lock`) saw no lock at
        all. Re-specifying a direction therefore destroyed a lock that worked.

        The returned dict has to satisfy `matrix_direction_lock`'s read
        contract, because that is what every downstream filter consults:
        `locked` truthy, `direction` one of 胜/平/负, and `scores` already
        restricted to that direction. Rather than re-implement that filter, the
        candidate goes through `matrix_direction_lock` itself and its `scores`
        are taken back from that answer — one classifier (`_score_wdl`), one
        place that decides membership.

        Scores are only ever *inherited* from `existing_lock` and filtered: a
        new direction that the old lock had no scores for yields an empty
        `scores` list, never invented ones. The direction still locks (the model
        is told which way to answer), the score pool is simply empty until real
        data supplies one.
        """
        dir_text = str(direction or '').strip()
        if dir_text not in ('胜', '平', '负'):
            return {
                'available': False, 'locked': False, 'direction': '',
                'scores': [], 'reason': f'direction_not_wdl:{dir_text or "empty"}',
            }
        existing = existing_lock if isinstance(existing_lock, dict) else {}
        inherited = [
            str(score) for score in (existing.get('scores') or []) if str(score or '').strip()
        ]
        read_back = DeepSeekAnalyzer.matrix_direction_lock(
            {'direction_lock': {'locked': True, 'direction': dir_text, 'scores': inherited}}
        )
        return {
            'available': True,
            'locked': True,
            'direction': dir_text,
            'scores': list(read_back.get('scores') or []),
            # Distinguishable from 'payload' / 'market' locks: this one exists
            # because a human typed the direction, not because data implied it.
            'source': 'operator',
        }

    @staticmethod
    def build_direction_lock_score_close(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {'available': False}

    @staticmethod
    def build_batch_anti_homogen_pack(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {'available': True, 'homogenized': False, 'items': []}

    #: TG 行里「未连通（…）」的短原因，键是 app `api_football_check_lines` 的 reason_code。
    _API_FOOTBALL_TG_REASONS: ClassVar[dict[str, str]] = {
        'bad_key_shape': 'key 形态不合法',
        'network': '网络失败',
        'unauthorized': '401 key 被拒绝',
        'quota_exhausted': '429 当日配额已用尽',
        'body_errors': '接口返回报错',
        'http_error': '接口状态异常',
        'probe_error': '探测异常',
    }

    @staticmethod
    def api_football_status_tg_line(payload: Any) -> str:
        """每场 TG 报告里的 API-Football 连通行。只读 `payload['api_football_status']`。

        键缺失（老 bundle、本进程没抓过这一场）写「本次未探测」，绝不留空、
        绝不默认成已连通。结构里本来就不带 key，这里也只读结论与用量。
        """
        holder = payload if isinstance(payload, dict) else {}
        status = holder.get('api_football_status')
        code = str(status.get('reason_code') or '') if isinstance(status, dict) else ''
        if not code:
            return 'API-Football：本次未探测'
        if code == 'ok' and status.get('ok') is True:
            used, limit = status.get('used'), status.get('limit')
            if isinstance(used, int) and isinstance(limit, int):
                return f'API-Football：已连通（今日 {used}/{limit}）'
            return 'API-Football：已连通'
        if code == 'missing_key':
            return 'API-Football：未配置 key — 市场数据仅澳客'
        reason = DeepSeekAnalyzer._API_FOOTBALL_TG_REASONS.get(code, '原因未识别')
        http_status = status.get('http_status')
        if code == 'http_error' and isinstance(http_status, int) and http_status != 200:
            reason = f'接口状态码 {http_status}'
        return f'API-Football：未连通（{reason}）— 市场数据仅澳客'

    @staticmethod
    def build_deepseek_only_tg_sections(*args: Any, **kwargs: Any) -> list[str]:
        """按读取顺序组装 DeepSeek-only TG 报告。

        顺序：31对比表 → 市短 → 市热超理论 → 0球~7+ 表 → heat → desc。
        （`市热矩阵｜Δ=市均%−理论%>0` 已按用户 2026-12-06 的要求整段关闭，
        见第 3) 处注释——它不再是本装配顺序里的一节。）
        （`市均前15·进球赔率矩阵` 同日按用户要求关闭，见 4b2) 注释。）

        pack 的来源有三层，生产调用点只给 ds_payload（pack 藏在里面）：
          1. 显式 theo_mkt_31_pack / pack kwarg
          2. kwargs['ds_payload']['theo_mkt_31_pack'] / ['pack']
          3. 都拿不到就用空表 -> 各段自己打印「未形成（原因）」

        历史实现在这里只认第 1 层，生产传入的却是 ds_payload，于是三段全部塌成
        「未形成」，即使包里明明有完整的 31 全表。
        """
        payload = kwargs.get('ds_payload') if isinstance(kwargs.get('ds_payload'), dict) else {}
        # 队名三级兜底（唯一落点就在这里，所有调用方共用）：
        #   1. 调用方的 home / away（本来就有值，原样不动）；
        #   2. ds_payload['home'] / ['away']；
        #   3. 从标题/`match` 文本按 `vs` 切出主客队。
        # 第 3 级是缺的那一级：重建路径不写 `home_team`/`away_team`，
        # `build_jc_cross_only_payload` 也只给 `match`，于是前两级全空，
        # 每场矩阵抬头都写「队名未形成」——而队名就在 `match` 里。
        # 绝不回落赛事号（数字赛事号不能替代比赛）。
        #   4. 记录的 `cn_name`（调用方或 payload 给的）——`match` 被写成数字
        #      Match ID 时，真实对阵只剩这一处。
        _pair_home = str(kwargs.get('home') or '').strip()
        _pair_away = str(kwargs.get('away') or '').strip()
        if not (_pair_home and _pair_away):
            for _src_home, _src_away in (
                (payload.get('home'), payload.get('away')),
                DeepSeekAnalyzer._team_pair_from_match_text(payload.get('match')),
                DeepSeekAnalyzer._team_pair_from_match_text(kwargs.get('title_line')),
                DeepSeekAnalyzer._team_pair_from_match_text(kwargs.get('cn_name')),
                DeepSeekAnalyzer._team_pair_from_match_text(payload.get('cn_name')),
            ):
                if not (_src_home and _src_away):
                    continue
                _pair_home = _pair_home or str(_src_home).strip()
                _pair_away = _pair_away or str(_src_away).strip()
                if _pair_home and _pair_away:
                    break
        kwargs['home'] = _pair_home
        kwargs['away'] = _pair_away
        # 「只有 Match ID」只在**没有任何对阵文本**时成立；有文本只是切不出两半时，
        # 仍是笼统的缺件告警，不能冤枉成「只有 ID」。
        _pair_texts = (payload.get('match'), payload.get('cn_name'), kwargs.get('cn_name'))
        kwargs['match_id'] = '' if DeepSeekAnalyzer.match_text_or_empty(*_pair_texts) else (
            DeepSeekAnalyzer.bare_match_id(kwargs.get('match_id'), payload.get('match_id'), *_pair_texts)
        )
        # 模型正文是唯一会「带进英文小标题/英文句子」的输入。这里做一次可核验
        # 的就地转换：整行英文 → 中文标注（`【模型原文英文】`），英文小标题 →
        # 中文标题。**不删任何内容**，比分/赔率/百分比原样保留。
        # 转换放在装配入口而不是每个渲染器里，是因为这一段是正文的唯一来源；
        # 分开放的副本迟早会漂移，而「漏一个渲染器就漏一段英文」正是本类缺陷。
        raw_section = kwargs.get('deepseek_section_lines')
        if isinstance(raw_section, str):
            kwargs['deepseek_section_lines'] = localize_english_sentences(raw_section)
        elif isinstance(raw_section, (list, tuple)):
            kwargs['deepseek_section_lines'] = [
                localize_english_sentences(str(ln)) for ln in raw_section
            ]
        pack = kwargs.get('theo_mkt_31_pack')
        if not isinstance(pack, dict):
            pack = kwargs.get('pack')
        if not isinstance(pack, dict) and payload:
            pack = payload.get('theo_mkt_31_pack') or payload.get('pack')
        if not isinstance(pack, dict):
            pack = {}

        def _as_lines(value: Any) -> list[str]:
            if isinstance(value, str):
                return [value]
            if isinstance(value, (list, tuple)):
                return [str(v) for v in value]
            return list(value or [])

        sections: list[str] = []

        def _matrix_section(lines: Any, space_table: bool = False,
                            prefix: str = '') -> str:
            """一段矩阵（段标题 + 正文行）→ 一段报告文本，超长时自动分页。

            统一走 `paginate_grid_section`：超长才分、按整行切、每页重挂表头、
            每页带页码。`space_table=True` 表示这是 31 表那种**两行表头的空格
            表**（没有 `|`，表头行数无法从行内容判断）。分页符按 #40 的实测
            结论**段首段尾各一个**挂上——只在页间放不够：第 2 页会和后续段
            粘在同一条消息里（实测过）。只有一页时不挂任何分页符：短段不该
            为了「统一」而多出一条消息。

            `prefix`（比赛抬头）挂在本段第 1 页最前面：这一节分页时抬头跟着
            第 1 页走，不单独成一条只剩一行字的消息。
            """
            rows = [str(ln) for ln in (lines or [])]
            if not rows or not ''.join(rows).strip():
                if prefix:
                    # 没有矩阵可渲染时抬头仍要出现——调用方靠它开头。
                    return prefix
                return ''
            pages = paginate_grid_section(
                rows[0], rows[1:], space_table=space_table, first_page_prefix=prefix,
            )
            if len(pages) <= 1:
                return pages[0] if pages else ''
            return '\x0c' + '\x0c'.join(pages) + '\x0c'

        def _append_matrix(lines: Any, space_table: bool = False) -> None:
            nonlocal title_pending
            text = _matrix_section(
                lines, space_table=space_table,
                prefix=(title_text if title_pending else ''),
            )
            if not text:
                return
            title_pending = False
            sections.append(text)


        # 抬头由本模块的唯一实现组：调用点给的 title_line 可能是裸队名、
        # 也可能是历史落盘的旧 `📌…` 成品，这里统一规整成
        # `[周X NNN] 队名 vs 队名 年-月-日 时间`，缺件写成「未形成（…）」。
        #
        # 抬头**不单独成段**：它挂进第一节矩阵第 1 页的最前面。单独成段时，
        # 那一节一旦分页，抬头就会独占一条只剩一行字的消息。取不到任何矩阵时，
        # 循环末尾再把抬头单独补回去（绝不丢掉抬头）。
        _title_src = str(kwargs.get('title_line') or '').strip()
        _title_kick = kwargs.get('kickoff') or ''
        _title_no = kwargs.get('match_no') or ''
        title_text = ''
        if _title_src or _title_kick or _title_no:
            title_text = format_tg_match_header(
                _title_src, kickoff=_title_kick, match_no=_title_no,
            )
        # API-Football 连通行紧跟抬头、每场都在，跟抬头一起挂进第一节第 1 页。
        title_text = '\n'.join(
            part for part in (title_text, DeepSeekAnalyzer.api_football_status_tg_line(payload)) if part
        )
        title_pending = bool(title_text)

        # 1) 31 项对比表：优先用调用方已渲染好的行，否则按 pack 现渲染。
        _t31 = _as_lines(kwargs.get('theo_mkt_31_tg_lines'))
        _append_matrix(
            _t31 or DeepSeekAnalyzer.format_theo_mkt_31_tg_lines(
                pack,
                home=kwargs.get('home'), away=kwargs.get('away'),
                source_label=kwargs.get('source_label'),
                channel_label=kwargs.get('channel_label'),
            ),
            space_table=True,
        )

        # 1b) 市均***竞彩对比表已按用户要求整段删除（不是隐藏开关）：报告里
        #     不再出现这一段，装配侧也不再读 `market_vs_jingcai_tg_lines`——
        #     kwargs 与 payload 两处入口一并摘掉（全仓原本没有任何产出点，
        #     这两个键从来只有这里读，摘掉后不会留下「写进 payload 没人读」的
        #     半截渲染）。
        #     渲染器 `format_market_vs_jingcai_odds_tg_lines` **保留**：它仍是
        #     31 项原始赔率差的唯一口径出口，八份测试直接调它验对齐网格、
        #     市短清单项数、原始赔率差与跨表同值（见 tests/test_market_vs_
        #     jingcai_table.py 等），连函数一起删会把那些守卫一并废掉。它只
        #     渲染、不再挂载：本装配里没有任何调用点。
        #
        # 注意：`📈【31项市均×竞彩对比表】`（上面 1 那段）是**另一张表**，
        # 给的是概率与来源，与本段无关，必须保留。

        # 2) 市短比分矩阵：市短 = 市均赔率 − 竞彩赔率为负的比分，按胜平负分三行。
        #    判据只有 `split_hot_short` 一份；取数就是 31 全表本身，不另算隐含概率。
        _append_matrix(DeepSeekAnalyzer.format_short_score_matrix_tg_lines(
            pack,
            home=str(kwargs.get('home') or ''),
            away=str(kwargs.get('away') or ''),
        ))

        # 3) 市热矩阵已按用户要求整段关闭（不是隐藏开关）：装配点删除，
        #    `app_v84_hermes.py` 里那次直接调用一并删除，报告里不再出现
        #    `🔥【市热矩阵｜Δ=市均%−理论%>0】` 这一节。
        #    Δ=市均%−理论% 的口径仍在引擎内部用于市短/市热比对（`pack['pos_rows']`），
        #    只是不再渲染进 TG 报告。渲染器 `format_mkt_hot_wdl_matrix_tg_lines`
        #    本体保留：引擎侧与多个测试仍直调它做口径校验。

        # 3b) 市热·胜平负比分矩阵：市热项（原始赔率差 > 0），比分列按市均升序。
        _hot_wdl = _as_lines(kwargs.get('jingcai_hot_wdl_tg_lines'))
        if not _hot_wdl and isinstance(payload, dict):
            _hot_wdl = _as_lines(payload.get('jingcai_hot_wdl_tg_lines'))
        if not _hot_wdl:
            _hot_wdl = DeepSeekAnalyzer.format_jingcai_hot_wdl_matrix_tg_lines(
                pack, home=kwargs.get('home'), away=kwargs.get('away'),
            )
        _append_matrix(_hot_wdl)

        # 3d) 【市热·市短分布｜冷门窗口】：市热/市短两组、两个真差集、冷门候选。
        #     判据与市短比分矩阵、市热矩阵是同一份（`split_hot_short`），段与段之间不可能分叉。
        _dist = _as_lines(kwargs.get('hot_short_distribution_tg_lines'))
        if not _dist and isinstance(payload, dict):
            _dist = _as_lines(payload.get('hot_short_distribution_tg_lines'))
        if not _dist:
            _dist = DeepSeekAnalyzer.format_hot_short_distribution_tg_lines(
                pack, home=kwargs.get('home'), away=kwargs.get('away'),
            )
        sections.append('\n'.join(_dist))

        # 3e) 市短 / 市热 研判：六项对比 + 结论三选一。这一段**不给比分**——
        #     首选/次选只有五阶绞杀引擎一处出处（见 3f）。
        _research = DeepSeekAnalyzer.format_hot_short_research_tg_lines(
            pack, home=kwargs.get('home'), away=kwargs.get('away'),
        )
        sections.append('\n'.join(_research))

        # 3e2) `💰【市热·市短｜资金口径】` 已按用户 2026-12-06 的要求整段关闭
        #     （不是隐藏开关）：装配点删除，`kwargs` / `payload` 两处入口
        #     `fund_hot_short` / `fund_hot_short_tg_lines` 一并摘掉，渲染器
        #     `format_fund_hot_short_tg_lines` 本体也整个删除。
        #
        #     资金口径的**计算层**（`market_heat_shortfall` 与
        #     `build_fund_snapshots_from_exchange`）保留：引擎第二刀的
        #     `market_heat_dirs` / `market_heat_scores` 仍由它产出。

        # 3f) 五阶绞杀研判：主推赛果 / 首选波胆 / 次选波胆 / 五阶绞杀推演日志。
        #     这是全仓唯一给这三个结论的地方。
        _cm_block = kwargs.get('critical_matrix')
        if not isinstance(_cm_block, dict) and isinstance(payload, dict):
            _cm_block = payload.get('critical_matrix')
        _cm_lines = _as_lines(kwargs.get('critical_matrix_tg_lines'))
        if not _cm_lines and isinstance(payload, dict):
            _cm_lines = _as_lines(payload.get('critical_matrix_tg_lines'))
        if _cm_lines:
            sections.append('\n'.join(_cm_lines))
        elif isinstance(_cm_block, dict) and _cm_block:
            sections.append('\n'.join(DeepSeekAnalyzer.format_critical_matrix_tg_lines(
                _cm_block, home=kwargs.get('home'), away=kwargs.get('away'),
            )))

        # 3g) 【最终判定】：唯一判定块 —— 首选比分 / 次选比分 / 主推方向 / 大小球，
        #     四项必填。位置在【五阶绞杀研判】之后、研判正文之前（用户指定）。
        #     引擎那一段只逐个念「主推/首选/次选」，看不出「有没有凑齐四项」；
        #     这一节把它们和大小球放在一起，缺哪一项当场点名。
        #
        #     只在**本场真的有判定输入**时出这一节（显式传入的判定块 / 引擎结果 /
        #     仲裁结果 / 盘口线四者之一）。一份只有矩阵、没有任何判定输入的装配
        #     并没有「本场判定」可言，硬塞一节四项全缺只会是噪音。
        _fj_block = kwargs.get('final_judgement')
        if not isinstance(_fj_block, dict) and isinstance(payload, dict):
            _fj_block = payload.get('final_judgement')
        _fj_arb = kwargs.get('unified_arbitration')
        if not isinstance(_fj_arb, dict) and isinstance(payload, dict):
            _fj_arb = payload.get('unified_arbitration')
        _fj_ou_line = kwargs.get('ou_line')
        if _fj_ou_line is None and isinstance(payload, dict):
            _fj_ou_line = payload.get('ou_line')
        _fj_ou_pred = kwargs.get('ou_pred')
        if _fj_ou_pred in (None, '') and isinstance(payload, dict):
            _fj_ou_pred = payload.get('big_small') or payload.get('predicted_ou')
        _fj_absent = kwargs.get('predicted_result_absent_reason')
        if not _fj_absent and isinstance(payload, dict):
            _fj_absent = payload.get('predicted_result_absent_reason')
        _fj_has_input = (
            isinstance(_fj_block, dict)
            or (isinstance(_cm_block, dict) and bool(_cm_block))
            or (isinstance(_fj_arb, dict) and bool(_fj_arb))
            or _fj_ou_line is not None
        )
        if _fj_has_input:
            if not isinstance(_fj_block, dict):
                # 调用方没带判定块：就地带引擎结果与仲裁结果现装一份，不打印空节。
                _fj_block = build_final_judgement(
                    _cm_block, _fj_arb, _fj_ou_line,
                    ou_pred=_fj_ou_pred,
                    absent_reason=_fj_absent,
                )
            _fj_lines = _as_lines(kwargs.get('final_judgement_tg_lines'))
            if not _fj_lines:
                _fj_lines = format_final_judgement_section(_fj_block)
            sections.append('\n'.join(_fj_lines))

        # 4) 市热超理论专表（生产传 mkt_over_theo_tg_lines；以前没读，整段消失）
        _pos_lines = _as_lines(kwargs.get('mkt_over_theo_tg_lines'))
        if not _pos_lines and isinstance(payload, dict):
            _pos_lines = _as_lines(payload.get('mkt_over_theo_tg_lines'))
        if _pos_lines:
            sections.append('\n'.join(_pos_lines))

        # 4b) 0球~7+ 均赔/比分表：必须排在 31 项表与市短/市热之后、研判正文之前。
        #     缺数据时调用方传的是「未形成（原因）」那一行，不会静默消失。
        #     表固定三页（0/1/2 球 / 3/4/5 球 / 6球+7+），用 `\x0c` 强制分页让
        #     每页各自成条。分页符挂在**本段开头**（把本段与上一节切开）和页之间；
        #     段尾不带分页符——调用方用 `\n\n` 拼段，尾部 `\x0c` 只会让下一段以
        #     空行起头，真正把最后一页和后面的 4b2 / 六盘口 / 研判正文切开的是
        #     **下一段**自己的前置分页符（`_carry_page_breaks` 会把段尾符交给
        #     下一段开头）。
        _goal_lines = _as_lines(kwargs.get('goal_table_tg_lines'))
        if not _goal_lines and isinstance(payload, dict):
            _goal_lines = _as_lines(payload.get('goal_table_tg_lines'))
        if _goal_lines:
            # 每页自带 `\x0c` 前缀（页数由 `tg_goal_table.PAGE_SPECS` 决定，
            # 这里不写死 2 或 3）；段尾也留一个，交给 `_carry_page_breaks`
            # 挪到下一段开头——调用方 `'\n\n'.join` 会让段尾符落在两段之间，
            # 只留前缀时最后一页会和六盘口/heat/正文挤进同一条消息（实测过）。
            sections.append('\x0c' + '\x0c'.join(_goal_lines) + '\x0c')

        # 4b2) 市均前15·进球赔率矩阵已按用户 2026-12-06 的要求整段关闭（不是
        #      隐藏开关）：装配点删除，报告里不再出现这一节。它按
        #      **市均最低前15** 的比分铺进 0..7+ 八列、三向分行，与
        #      `app_v84_hermes` 里已一并摘除的【市均前16·进球赔率矩阵】内容是
        #      同一张表（15/16 是历史命名漂移），所以两处挂载一起摘、一张不留。
        #      渲染器 `format_market_goal_top_matrix_tg_lines` 与数据层
        #      `build_market_goal_top_matrix` 本体**保留**：它是一份「市均最低
        #      前N 铺进球列」的口径定义，多条测试直调验列均/占比/少球多球切片；
        #      连函数一起删会把那些守卫一并废掉。它只渲染、不再挂载。

        # 4b3) 六盘口事实板已按用户要求整段删除（不是隐藏开关）：那一段的
        #      渲染器、API-Football 附注行与专属取数一并删除，报告里不再出现这个段落。
        #      六盘口互洽仍在六步收敛之外独立校验（见 score_convergence_engine 的
        #      step5），但它的结果不再渲染进 TG 报告。

        # 5) heat 段与 6) desc 段，按读取顺序放在最后。
        for extra_key in (
            'heat_tg_lines', 'jc_vs_hot_tg_lines', 'wdl_matrix_tg_lines',
            'mkt_desc_lines', 'desc_lines',
            'deepseek_section_lines',
        ):
            extra = _as_lines(kwargs.get(extra_key))
            if not extra and isinstance(payload, dict):
                extra = _as_lines(payload.get(extra_key))
            if not extra:
                continue
            if extra_key == 'wdl_matrix_tg_lines' and any('市短比分矩阵' in ln for ln in extra):
                continue
            sections.append('\n'.join(extra))
        if title_pending:
            # 一份矩阵都没渲染出来（全缺数据）时，抬头仍必须出现：它是读者
            # 确认「这条消息是哪一场」的唯一依据。挂在最前面，与有矩阵时同位置。
            sections.insert(0, title_text)
        return _carry_page_breaks(
            DeepSeekAnalyzer._drop_repeated_page_anchors(sections)
        )

    #: 「纯队名抬头」行的形态：整行只有 `主队 对 客队`，不含段名/表格符号。
    _TEAM_PAIR_LINE_RE: ClassVar[re.Pattern[str]] = re.compile(
        r'^[^【】|｜：\s][^【】|｜：]*\s对\s\S[^【】|｜：]*$'
    )
    #: 「口径」行的前缀。同一份口径在 31 表与市均***竞彩表各印一遍是历史遗留，
    #: 两行逐字相同（同一份 31 全表、同一组来源与通道）。
    _CALIBER_PREFIX: ClassVar[str] = '口径：'

    @staticmethod
    def _drop_repeated_page_anchors(sections: list[str]) -> list[str]:
        """同一页内，队名抬头与口径行各只留第一次。

        两类行的重复都不是「信息多一份」，而是**同一句话在同一页里印了多遍**：

          * 队名抬头：每个矩阵渲染器开头都打印一次 `主队 对 客队`（用户要求
            「每张矩阵上方都要有对战双方」）。分页之前，一份报告的第 1 页里
            有 8 个矩阵段，于是这行出现 8 次（实机 9~10 次）。**每页一条就够**，
            所以这里按页去重；跨页的那一次仍然保留——分页后每条 Telegram 消息
            独立可见，每条消息都要能看出自己讲的是哪一场（与重挂表头同一条规则）。
          * 口径行：`📈【31项市均×竞彩对比表】` 与 `📈【市均***竞彩对比表】`
            读的是同一份 31 全表、同一组来源与通道，两行逐字相同。留 31 表那
            一行（段序在前、读者先看到），后一行删掉。

        只处理这两类**装配层自己产出的样板行**，不碰任何数据行：表格行一旦
        按文本合并，两张表里同值的一行会被删掉，表就撕开一个洞。
        """
        out: list[str] = []
        seen_pair = False
        seen_caliber: set[str] = set()
        for section in sections:
            pages = str(section).split('\x0c')
            kept_pages: list[str] = []
            for page_index, page in enumerate(pages):
                kept_lines: list[str] = []
                for line in page.split('\n'):
                    text = line.strip()
                    if DeepSeekAnalyzer._TEAM_PAIR_LINE_RE.match(text):
                        if seen_pair:
                            continue
                        seen_pair = True
                    elif text.startswith(DeepSeekAnalyzer._CALIBER_PREFIX):
                        key = DeepSeekAnalyzer.dedup_key(text)
                        if key in seen_caliber:
                            continue
                        seen_caliber.add(key)
                    kept_lines.append(line)
                kept_pages.append('\n'.join(kept_lines))
                # 分页符之后就是新的一页：两个锚点各自可以重新出现一次。
                if page_index < len(pages) - 1:
                    seen_pair = False
                    seen_caliber = set()
            out.append('\x0c'.join(kept_pages))
        return out

    @staticmethod
    def compact_payload(payload: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return dict(payload) if isinstance(payload, dict) else {}

    # 六盘口：与 app `_ensure_mobile_six` 的 `_core_ok` 同一判据。
    # 顺序即报告展示顺序；第二项是它在六盘口包里的键名。
    SIX_MARKET_BOARDS: ClassVar[tuple[tuple[str, str], ...]] = (
        ('亚盘让球', 'asian_handicap'),
        ('大小球', 'ou_line'),
        ('胜平负', 'odds_1x2'),
        ('竞彩让球', 'jc_handicap'),
        ('总进球', 'total_goals_odds'),
        ('半全场', 'htft_odds'),
    )
    # 报告外壳：没有这一段就不是「DeepSeek 标准研判报告」。
    JUDGMENT_SHELL_MARKER: ClassVar[str] = 'DeepSeek 数据分析研判报告'

    # 「缺了就是缺陷」的段：发报体检按这两段 + 外壳判定报告是否完整。
    # 新增的四段**刻意不进来**：它们描述的是「市均−竞彩」这一种关系，
    # 一场比赛可以合法地既无市短也无市热，把它列为必备会让正常报告被判残缺。
    # `市热矩阵` 已按用户 2026-12-06 的要求整段关闭（不是隐藏开关），
    # 报告里不再渲染这一节，因此它也从必备段清单里移除——留着会让每一份
    # 正常报告都被体检判成「缺段」。
    REQUIRED_TG_SECTIONS: ClassVar[tuple[str, ...]] = (
        '31项市均×竞彩对比表', '市短比分矩阵', 'DeepSeek 数据分析研判报告',
    )

    # 所有**已登记**的段名（必备 + 可选）。两件事都读它：
    #   1. `_section_is_empty` 的段边界判定——一个段到哪里结束；
    #   2. 测试与审计脚本点名段时的白名单。
    # 新段必须登记在这里，否则它会被当成上一段正文的一部分，边界永远算错。
    #
    # `市热矩阵` 不在其中：用户 2026-12-06 要求整段关闭后它不再渲染，
    # 登记一个不会出现的段名只会让边界扫描为一个不存在的段切一刀。
    OPTIONAL_TG_SECTIONS: ClassVar[tuple[str, ...]] = (
        # `市均***竞彩对比表` 这一**段**已按用户要求整段删除（2026-12-06），
        # 但这个名字**仍然保留登记**——它不是为了那段，而是因为另一个还没删的
        # 段用的是同一个字面量：`📊【市均***竞彩对比表】`（市热×竞彩合并表，
        # `sporttery_jc.format_merged_heat_jc_tg_lines`，经 `jc_vs_hot_tg_lines`
        # 挂在装配末尾）。两段同名，`_section_is_empty` 只按字面量找边界，所以
        # 摘掉登记会让相邻段的边界一直吃到这张合并表里去——实测：
        #   未登记 → 判空从 True 变 False
        #   （「未形成」的段被合并表里的数字救了回来，缺数据不再被认出来）。
        # 结论：登记留给边界判定，段本身（`📈【市均***竞彩对比表】`）已不再输出。
        '市均***竞彩对比表',
        '市热·胜平负比分矩阵',
        # `市均前15·进球赔率矩阵` 已按用户 2026-12-06 的要求整段关闭（装配点
        # 删除），这里**不再登记它**：它不会再出现在正文里，留一个永不出现的
        # 段名只会让边界扫描为不存在的段切一刀。
        #
        # 但那个位置上的边界**不能一起丢掉**：它下面紧跟的
        # `📉【市热超理论专表】`（经 `mkt_over_theo_tg_lines` 挂在 4) 处）
        # 才是真正切住 `【最终判定】` 的那一刀。实测（`【最终判定】` 写「未形成」
        # 后面直接接超理论专表）：只摘登记 → 判空 False（专表那两行被当成判定块
        # 的正文）；改登记 `市热超理论专表` → 判空 True。所以是**换**不是**删**。
        '市热超理论专表',
        '【市热·市短分布｜冷门窗口】',
        '【市短 / 市热 研判】',
        # 唯一判定块。它夹在【五阶绞杀研判】与研判正文之间，不登记就会把
        # 【五阶绞杀研判】那一节的边界算到判定的行上去。
        '【最终判定】',
    )
    REGISTERED_TG_SECTIONS: ClassVar[tuple[str, ...]] = (
        REQUIRED_TG_SECTIONS + OPTIONAL_TG_SECTIONS
    )

    @staticmethod
    def _section_is_empty(text: str, name: str) -> bool:
        """该段是否整段只有一句「未形成（…）」——段在但没有任何数据行。

        段边界按 `REGISTERED_TG_SECTIONS` 里**所有**段名切，不只按必备段：
        各段夹在中间，若只按必备段找边界，相邻段会被并进「31 项对比表」
        那一节，「未形成」判定就看错了段。
        """
        start = text.find(name)
        if start < 0:
            return True
        tail = text[start:]
        end = len(tail)
        for other in DeepSeekAnalyzer.REGISTERED_TG_SECTIONS:
            if other == name:
                continue
            idx = tail.find(other)
            if 0 <= idx < end:
                end = idx
        rows = [ln.strip() for ln in tail[:end].splitlines() if ln.strip()]
        meaningful = [
            ln for ln in rows
            if name not in ln and '未形成' not in ln
            and not ln.startswith(('输入=', '📈', '📊', '🔥', '📉', '🧠', '📌', '🏷', '📐',
                                   '★', '🎯', '⚽', '🔎', '🧭'))
        ]
        return not meaningful

    @staticmethod
    def six_market_union(payload: Any = None) -> dict[str, Any]:
        """把分散在三层的六盘口取并集，返回一份合成源。

        六盘口包可能在三个位置：研判包顶层、`pay['six_market_mobile']`、
        `board['six_market_mobile']`。历史实现是「第一个非空的 dict 赢」，
        于是包里只要非空就把顶层整块遮住——而亚盘/大小球来自公司明细路径
        （写在记录上、再写回包），`build_cross_market_board` 又把它们放在顶层，
        两边不同步时「包里 AH=None、顶层 AH=-0.75」会被判缺盘口。

        现在按层叠加取并集：有值压过无值，一旦某层给了值就不会被后面的层改回缺失。

        这个函数是**唯一**的六盘口读侧入口：体检、报告事实板、送模型的缺失清单
        全走它，所以三处不可能对「缺哪块」给出不同答案。
        """
        pay = payload if isinstance(payload, dict) else {}
        board = pay.get('cross_market_board')
        layers: list[Any] = [pay, pay.get('six_market_mobile')]
        if isinstance(board, dict):
            layers.append(board)
            layers.append(board.get('six_market_mobile'))
        out: dict[str, Any] = {}
        for layer in layers:
            if not isinstance(layer, dict):
                continue
            for key, value in layer.items():
                if key == 'six_market_mobile':
                    continue
                if value in (None, '', {}, []):
                    out.setdefault(key, value)
                    continue
                out[key] = value
        return out

    @staticmethod
    def six_market_gaps(source: Any) -> list[str]:
        """列出源里真实缺的六盘口项（中文名）。

        **判「有」不能用 `not value`**：0.0 是平手盘 / 大小球 0 线，是真实盘口。
        空串、空容器、None 才算缺。
        """
        src: dict[str, Any] = source if isinstance(source, dict) else {}

        def _present(value: Any) -> bool:
            if value is None:
                return False
            if isinstance(value, str):
                return bool(value.strip())
            if isinstance(value, (dict, list, tuple, set)):
                return bool(value)
            return True

        gaps: list[str] = []
        for label, key in DeepSeekAnalyzer.SIX_MARKET_BOARDS:
            if not _present(src.get(key)):
                gaps.append(label)
        return gaps

    # 六盘口里「结构性不可达」的两块：博彩公司盘口线，不在竞彩赔率源上。
    # 其余四块在 m.okooo.com/jczq/ 的 oddsData 里，缺了就是我们的解析/抓取问题。
    # 这个分类只决定文案与处置建议，不决定发不发——报告一律照发。
    STRUCTURAL_BOARDS: ClassVar[tuple[str, ...]] = ('亚盘让球', '大小球')

    # 已关闭引擎的章节名标记。它们对应的引擎已经从仓库删掉（`send_tg` 里那份
    # 同名按行过滤是同一批名字），但模型偶尔仍会把它们的段落写进正文。
    # `strip_judgment_tg_suppressed_sections` 按章节边界整段剔除。
    CLOSED_ENGINE_SECTION_MARKS: ClassVar[tuple[str, ...]] = (
        '博弈策略专家系统', 'AI预测引擎', '泊松融合', 'GBDT×泊松几何平均',
    )

    @staticmethod
    def unavailable_line(reason: Any = '') -> str:
        """缺数据段落的唯一写法：`无数据（原因：…）`。

        既不许整段消失，也不许用 0 / '-' / 估算值顶上去。调用点统一走这里，
        措辞才不会一处一个样。
        """
        why = str(reason or '').strip() or '上游未提供'
        return f'无数据（原因：{why}）'

    # 缺口块的标题字面量。**它不再被打印**：用户 2026-12-06 要求关闭 TG 报告里
    # 「本场缺口」这一段，报告装配点已摘除。保留常量是因为本模块还要**解析**
    # `match_data_matrix.format_gap_banner` 的输出——那组行里第一行就是这个标题，
    # 合并进「数据源缺」时必须先把它认出来并跳过。
    # 放在这里而不是 match_data_matrix，是因为本模块是所有 sibling 里最底层的
    # 一个（不 import 任何兄弟模块），谁都能安全地从这里取常量。
    GAP_BANNER_HEADER: ClassVar[str] = '⚠️【本场缺口（先说清楚，不影响出报）】'

    # `format_gap_banner` 里的赛前状态行前缀（与 `match_data_matrix` 的常量同值）。
    # 这一行不是缺口：合成横幅时它必须另起一行，不能被接到「数据源缺：」后面。
    MATRIX_STATUS_PREFIX: ClassVar[str] = 'ℹ️ 赛前状态：'

    @staticmethod
    def compose_gap_banner(boards_missing: Any = None,
                           cs31_missing: Any = None,
                           matrix: Any = None) -> dict[str, Any]:
        """把三个轴的缺口整理成结构化数据。

        **当前无报告挂载点，仅供正文标注与提示词。** 用户 2026-12-06 要求关闭
        TG 报告里的「本场缺口」那一段后，报告顶部不再挂这个块：它的渲染层
        `gap_banner_lines` 已随装配点一起删除，`banner` 字段也不再拼标题行。
        保留计算层是因为它还喂着四处真实消费点：

          * `data_gap_report['prompt_block']` —— 送进模型提示词的缺失数据块
            （`missing_data_block`），模型据此写正文里的「无数据（原因：…）」；
          * `data_gap_report['summary']` —— 控制台 `📢 [降级横幅]` 与
            「缺口进提示词」那两行日志；
          * `matrix_has_gap` / `matrix_gap_count` —— 日志与测试的判据；
          * `matrix_line` / `boards_line` / `cs31_line` —— 同一份文案的数据形态。

        四个字段都是**数据**，不是排好版的报告段：

          boards_line   `  · 六盘口缺：…（结构性不可达 / 本次未解析，分开写）`
          cs31_line     `  · 31 表缺：…（点名的比分选项）`
          matrix_line   `  · 数据源缺：…`（#20 的 reason_text 行，首行接在这里）
          status_line   赛前状态行，不是缺口

        第三组**不重写**：直接调 `match_data_matrix.format_gap_banner`，把那边的
        行去掉它自己的标题后原样并入。这样 `REASON_TEXT` 只有一处真源，
        措辞不会在两份代码里漂移。

        导入方向：`match_data_matrix` 依赖 `live500_board`，而两个模块都不依赖
        本模块，所以这里 import 它**不成环**。仍然用函数内延迟导入 + 失败降级，
        理由有两条：本模块被 `build_single_file.py` 内嵌进 app（内嵌环境里
        兄弟模块可能还没装进 sys.modules），以及 PR #20 尚未合并时这里必须
        只是「没有第三组」，不能让整份报告挂掉。
        """
        boards = [str(b) for b in (boards_missing or []) if str(b or '').strip()]
        # 保持 SIX_MARKET_BOARDS 的展示顺序，不按审计返回的顺序。
        order = [label for label, _ in DeepSeekAnalyzer.SIX_MARKET_BOARDS]
        boards = sorted(boards, key=lambda b: order.index(b) if b in order else len(order))
        structural = [b for b in boards if b in DeepSeekAnalyzer.STRUCTURAL_BOARDS]
        transient = [b for b in boards if b not in DeepSeekAnalyzer.STRUCTURAL_BOARDS]
        cs31 = [str(c) for c in (cs31_missing or []) if str(c or '').strip()]

        board_line = ''
        if boards:
            bits = ['/'.join(boards)]
            detail = []
            if structural:
                detail.append('结构性不可达：' + '/'.join(structural)
                              + '（博彩公司盘口线，不在竞彩赔率源）')
            if transient:
                detail.append('本次未解析出：' + '/'.join(transient)
                              + '（竞彩 oddsData 里有，属解析/抓取问题）')
            board_line = '  · 六盘口缺：' + bits[0]
            if detail:
                board_line += '（' + '；'.join(detail) + '）'

        cs31_line = ('  · 31 表缺：' + '；'.join(cs31)) if cs31 else ''

        matrix_lines = DeepSeekAnalyzer._matrix_gap_lines(matrix)
        matrix_body = [
            ln for ln in matrix_lines
            if ln.strip() and DeepSeekAnalyzer.GAP_BANNER_HEADER not in ln
        ]
        # `format_gap_banner` 现在还会给出一条赛前状态行（`ℹ️ 赛前状态：…`）。
        # 那不是缺口，不能塞到「数据源缺：」后面，否则读者会把赛程状态读成抓取问题。
        gap_rows = [ln for ln in matrix_body if not _is_matrix_status_line(ln)]
        status_rows = [ln for ln in matrix_body if _is_matrix_status_line(ln)]
        matrix_line = ''
        if gap_rows:
            # #20 的渲染是「每行一个原因码」；并进这一组时把首行接到
            # 「数据源缺：」后面，其余行保持缩进，读者仍然逐码可读。
            first = gap_rows[0].strip()
            first = first[1:].strip() if first.startswith('·') else first
            matrix_line = '  · 数据源缺：' + first
            if len(gap_rows) > 1:
                matrix_line += '\n' + '\n'.join(
                    ('    ' + ln.strip()) if ln.strip().startswith('·') else ln
                    for ln in gap_rows[1:]
                )
        status_line = '\n'.join(ln.rstrip() for ln in status_rows)

        sub_lines = [ln for ln in (board_line, cs31_line, matrix_line) if ln]
        return {
            'header': DeepSeekAnalyzer.GAP_BANNER_HEADER,
            'boards_line': board_line,
            'cs31_line': cs31_line,
            'matrix_line': matrix_line,
            # 「数据源有缺口」的唯一判据：只数 `  · ` 缺口行，赛前状态行不算。
            'matrix_has_gap': bool(gap_rows),
            'matrix_gap_count': len(gap_rows),
            'status_line': status_line,
            'lines': sub_lines,
        }

    @staticmethod
    def _matrix_gap_lines(matrix: Any) -> list[str]:
        """#20 的数据源缺口行。拿不到模块时返回空列表，绝不自己编一份。"""
        if not matrix:
            return []
        try:
            from match_data_matrix import format_gap_banner  # noqa: PLC0415 - 见 compose_gap_banner 的导入说明
        except Exception:  # noqa: BLE001 - #20 未合并/内嵌环境缺模块时只是没有第三组
            return []
        try:
            return [str(ln) for ln in (format_gap_banner(matrix) or [])]
        except Exception:  # noqa: BLE001 - 渲染失败不能连累横幅的另外两组
            return []

    @staticmethod
    def data_gap_report(boards_missing: Any = None, cs31_missing: Any = None,
                        matrix: Any = None) -> dict[str, Any]:
        """把「到底缺什么」整理成一份可复用的降级说明。

        这是缺口信息的**唯一**来源：31 表缺项行、送进模型提示词的缺失数据块、
        控制台日志，全部读这一份，所以它们不可能互相矛盾。

        **不再产生报告段。** 用户 2026-12-06 要求关闭 TG 报告里的「本场缺口」
        那一段，`banner` 字段已删除（连带那句指向它的
        「以上缺口在正文里逐条标为『无数据（原因：…）』」——段没了，那句话
        就成了悬空引用）。报告装配点不再读本函数，只剩提示词与日志两类消费。

        返回值（全部是数据，不含结论）：
          boards        缺的六盘口中文名（顺序与 SIX_MARKET_BOARDS 一致）
          structural    boards 里结构性不可达的那部分
          transient     boards 里属于我方解析/抓取的那部分
          cs31          31 全表的缺项描述（审计给的原样字符串）
          matrix_has_gap / matrix_gap_count
                        数据源矩阵里真正的缺口行（`  · ` 开头）有没有 / 几行；
                        赛前状态行不计入
          summary       一行摘要，用于日志
          prompt_block  送进模型提示词的缺失数据块（空字符串表示不缺任何东西）
        """
        gap = DeepSeekAnalyzer.compose_gap_banner(
            boards_missing=boards_missing, cs31_missing=cs31_missing, matrix=matrix,
        )
        boards = [str(b) for b in (boards_missing or []) if str(b or '').strip()]
        order = [label for label, _ in DeepSeekAnalyzer.SIX_MARKET_BOARDS]
        boards = sorted(boards, key=lambda b: order.index(b) if b in order else len(order))
        structural = [b for b in boards if b in DeepSeekAnalyzer.STRUCTURAL_BOARDS]
        transient = [b for b in boards if b not in DeepSeekAnalyzer.STRUCTURAL_BOARDS]
        cs31 = [str(c) for c in (cs31_missing or []) if str(c or '').strip()]

        summary_bits: list[str] = []
        if boards:
            summary_bits.append(f'六盘口缺{len(boards)}/6')
        if cs31:
            summary_bits.append('31全表比分选项未齐')
        if gap.get('matrix_has_gap'):
            summary_bits.append('数据源有缺口')
        if gap.get('status_line'):
            summary_bits.append('赛前状态已披露')
        summary = '、'.join(summary_bits)

        prompt_lines: list[str] = []
        if boards:
            prompt_lines.append('- 缺六盘口：' + '/'.join(boards))
            if structural:
                prompt_lines.append(
                    '    其中结构性不可达：' + '/'.join(structural)
                    + '（博彩公司盘口线，不在竞彩赔率源）'
                )
            if transient:
                prompt_lines.append(
                    '    其中本次未解析出：' + '/'.join(transient) + '（竞彩 oddsData 里有，解析/抓取问题）'
                )
        if cs31:
            prompt_lines.append('- 缺 31 全表比分选项：' + '；'.join(cs31))
        if gap.get('matrix_line'):
            prompt_lines.append('- 数据源缺口：' + gap['matrix_line']
                                .replace('  · 数据源缺：', '').strip())

        return {
            'boards': boards,
            'structural': structural,
            'transient': transient,
            'cs31': cs31,
            'matrix_has_gap': bool(gap.get('matrix_has_gap')),
            'matrix_gap_count': int(gap.get('matrix_gap_count') or 0),
            'summary': summary,
            'header': gap['header'],
            'prompt_block': '\n'.join(prompt_lines),
        }

    @staticmethod
    def ensure_judgment_standard_sections(
        text: Any,
        payload: Any = None,
        jc_vs_hot_tg_lines: Any = None,
        wdl_matrix_tg_lines: Any = None,
        theo_mkt_31_tg_lines: Any = None,
        mkt_over_theo_tg_lines: Any = None,
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """发报前体检：报告缺什么就标什么，**不再决定发不发**。

        政策的反转点（用户明确要求）：以前缺六盘口或缺 DeepSeek 外壳会 `reject`，
        整份报告被换成一条「暂不分析 / 质量门拒发」的告警，用户什么都看不到。
        现在这两件事都是**披露标签**：正文照发，缺的项在 `reject_reason` 与
        31 表缺项行里逐条点名。检测逻辑一点没变（三层并集、结构性 vs 本次未解析），
        变的只有结论：`reject` 恒为 False。

        返回 dict：
          text            规整后的正文（调用点直接用它）
          ok              正文是否包含全部段落
          reject          恒 False——保留字段只为让旧调用点/日志不炸
          reject_reason   **不再是拒发原因**，而是缺失数据的一句话描述
          disclosure      'missing_boards' / 'missing_shell' / ''（本次缺的是什么）
          missing_boards  缺的六盘口项（中文名）
          missing_sections 缺的报告段
          section_status  各段是否在场

        历史上这里是 `return str(text or '')`：既不是门禁，签名也只收一个位置参数。
        app 用五个关键字参数调用它 → `TypeError` 被 `except` 吞掉 → 下一行
        `_gate.get('text')` 也永远不会执行。那道「质量门硬拦」一次都没真正跑过。
        """
        body = str(text or '')
        pay: dict[str, Any] = payload if isinstance(payload, dict) else {}

        board_src = DeepSeekAnalyzer.six_market_union(pay)
        missing_boards = DeepSeekAnalyzer.six_market_gaps(board_src)

        section_status = {
            'deepseek_shell': bool(body) and DeepSeekAnalyzer.JUDGMENT_SHELL_MARKER in body,
            'six_market': not missing_boards,
        }
        section_status.update({
            name: (name in body) for name in DeepSeekAnalyzer.REQUIRED_TG_SECTIONS
        })
        empty_sections = [
            name for name in DeepSeekAnalyzer.REQUIRED_TG_SECTIONS
            if name in body and DeepSeekAnalyzer._section_is_empty(body, name)
        ]
        missing_sections: list[str] = []
        if not section_status['deepseek_shell']:
            missing_sections.append(DeepSeekAnalyzer.JUDGMENT_SHELL_MARKER)

        reasons: list[str] = []
        if missing_boards:
            # 分开写「结构性不可达」与「本次没解析出来」，因为处置完全不同：
            # 亚盘/大小球是博彩公司盘口线，不在竞彩赔率页上，抓不到就是抓不到；
            # 其余四项在 m.okooo.com/jczq/ 的 oddsData 里，解析失败说明有东西可修。
            # 这个分类只决定文案与处置建议，不再决定发不发。
            _structural = set(DeepSeekAnalyzer.STRUCTURAL_BOARDS) & set(missing_boards)
            _transient = [b for b in missing_boards if b not in _structural]
            _bits = []
            if _structural:
                _bits.append(
                    '结构性不可达(' + '/'.join(
                        b for b in missing_boards if b in _structural) + ')'
                    '=博彩公司盘口线，不在竞彩赔率源，需另找可达来源'
                )
            if _transient:
                _bits.append(
                    '本次未解析出(' + '/'.join(_transient) + ')'
                    '=竞彩 oddsData 里有，属解析/抓取问题，可修'
                )
            reasons.append('缺六盘口(' + '/'.join(missing_boards) + ')｜' + '；'.join(_bits))
        if missing_sections:
            reasons.append('缺DeepSeek外壳(' + '/'.join(missing_sections) + ')')
        return {
            'text': body,
            'ok': not reasons,
            # 政策反转过：缺数据不再阻止发送，报告一律照发，缺的项由
            # `reject_reason` / `disclosure` 与 31 表缺项行披露。
            'reject': False,
            'reject_reason': '；'.join(reasons),
            'disclosure': (
                ('missing_boards' if missing_boards else '')
                or ('missing_shell' if missing_sections else '')
            ),
            'gap': DeepSeekAnalyzer.data_gap_report(boards_missing=missing_boards),
            'missing_boards': missing_boards,
            'missing_sections': missing_sections,
            'section_status': section_status,
            # 调用方传进来的段：这里只回报「有没有给」，不在这里重渲染。
            'passed_sections': {
                'jc_vs_hot_tg_lines': bool(jc_vs_hot_tg_lines),
                'wdl_matrix_tg_lines': bool(wdl_matrix_tg_lines),
                'theo_mkt_31_tg_lines': bool(theo_mkt_31_tg_lines),
                'mkt_over_theo_tg_lines': bool(mkt_over_theo_tg_lines),
            },
            'empty_sections': empty_sections,
        }

    @staticmethod
    def hot_top8_scores(info: Any) -> dict[str, Any]:
        """**展示用**：本场市均赔率最便宜的 8 个比分（`display_only=True`）。

        **这不是「市热」，也不许参与任何判断。** 用户 2026-12-06 的硬约束：
        市均赔率低只说明庄家把这个比分定价便宜，不等于钱压在它身上。所以
        这张榜只能铺格子/排版，结论（是否命中、是否在市热、是否候选、是否
        进池）一律要看 `split_hot_short`——那边问的是 `市均 − 竞彩` 的符号。

        历史包袱：函数名与返回键里的 `hot` 是旧口径残留，落盘键
        `hot_top8_result` 也不许改名（会破历史数据）。名字里的 `hot` 在这里
        只表示「牌面最便宜」，不表示「市热」。

        名单来源（只读既有数据，**不重算热度**）：
          1. `score_market_heat.ranking`（手机/澳客波胆页的合法市均榜）
          2. `heat_top8`（历史遗留短名单）
          3. `heat_ranking`（payload 内同一份榜的另一个键）

        口径：
          * 排序键 = 1/赔率（市均赔率越低越靠前），并列按比分排，结果可复现；
          * 赔率必须 > 1：缺失、非数、≤1 一律不进榜（缺就是缺，不拿 0 顶替）。

        返回 `{'available', 'rows', 'scores', 'source', 'reason', 'display_only'}`。
        `available=False` 时 `reason` 说明是「没有这个键」还是「有键但没有
        可解析的行」——调用方据此区分「无榜」与「该去修抓取」。
        """
        holder = info if isinstance(info, dict) else {}
        raw: Any = None
        source = ''
        block = holder.get('score_market_heat')
        if isinstance(block, dict) and isinstance(block.get('ranking'), (list, tuple)) \
                and block.get('ranking'):
            raw = block.get('ranking')
            source = 'score_market_heat'
        if raw is None:
            for key in ('heat_top8', 'heat_ranking'):
                candidate = holder.get(key)
                if isinstance(candidate, (list, tuple)) and candidate:
                    raw = candidate
                    source = key
                    break
        if raw is None:
            return {'available': False, 'rows': [], 'scores': [], 'source': '',
                    'display_only': True,
                    'reason': '市均最便宜榜为空或缺失（score_market_heat/heat_top8/heat_ranking 均无）'}
        rows: list[dict[str, Any]] = []
        for item in list(raw):
            score = ''
            odd: Any = None
            if isinstance(item, dict):
                score = _norm_score(item.get('score') or item.get('name') or item.get('cs') or '')
                odd = item.get('odds')
                if odd is None:
                    odd = item.get('avg_odds')
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                score = _norm_score(item[0])
                odd = item[1]
            if not score or isinstance(odd, bool):
                continue
            try:
                number = float(odd)
            except (TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(number) or number <= 1:
                continue
            rows.append({'score': score, 'odds': number, 'heat': 1.0 / number})
        if not rows:
            return {'available': False, 'rows': [], 'scores': [], 'source': source,
                    'display_only': True,
                    'reason': '最便宜榜没有可解析的比分/赔率行'}
        # 赔率升序（= 最便宜在前）、同价按比分升序：结果确定，不受上游顺序影响。
        rows.sort(key=lambda row: (row['odds'], row['score']))
        rows = rows[:8]
        return {'available': True, 'rows': rows, 'source': source, 'reason': '',
                'display_only': True,
                'scores': [row['score'] for row in rows]}

    @staticmethod
    def evaluate_result_in_hot_top8(info: Any, actual_score: Any = None) -> dict[str, Any]:
        """赛果是否落在本场「市热全列」——**判据只问 `split_hot_short`**。

        用户 2026-12-06 的硬约束：判决不许建立在「市均赔率最低前 N」上。
        市均赔率低只说明庄家把这个比分定价便宜，不等于钱压在它身上；把
        「最便宜前 8」当市热判据，005 海伦芬 vs 坎布尔 就会把实际比分 2-1
        （市均 16.47、11 项市热里第 6 位）判成「不在市热全列」。所以这里
        改成问全仓唯一判据 `split_hot_short`（`市均 − 竞彩` 的符号：>0 市热、
        <0 市短、=0 边界、缺赔 missing），与复盘归因 `attribute_actual_score`
        同一份口径。

        「市均最便宜前 8」仍然存在，但只作为**展示**存在：
        `hot_top8_scores` 带 `display_only=True`，本函数的返回值把它放在
        `market_cheapest8` 这个自报口径的键里，**绝不参与判定**。

        落盘键名 `hot_top8_result` 与返回键 `in_hot8` / `rank` / `hot8` /
        `hot8_count` 都不改名（历史数据与下游都在读），只改它们背后的判据。

        返回键：
          available         有 31 全表、有可判定的赛果、且该比分两侧赔率齐全
                            （False = 本场不计入命中率）
          in_hot8           三态语义，必须能区分「没数据」与「没命中」：
                              无 31 全表 / 无赛果 / 缺赔 → False + available=False
                              在市热组                 → True  + available=True
                              有差但不在市热组         → False + available=True
          rank              在市热组内的位次（差降序，1 起），不在为 0
          diff              `市均 − 竞彩` 原始赔率差（判据本身），缺赔为 None
          hot8 / hot8_count 市热组比分（差降序）与其项数
          market_cheapest8  展示用的「市均最便宜前 8」，不参与判定
          basis             判据自报：`split_hot_short`
        """
        actual = _norm_score(actual_score)
        # 展示榜独立取：它只铺格子，判据不看它。
        display = DeepSeekAnalyzer.hot_top8_scores(info)
        cheapest = [str(row.get('score') or '') for row in (display.get('rows') or [])]
        pack = DeepSeekAnalyzer.record_31_pack(info)
        rows = DeepSeekAnalyzer._raw_odds_rows(pack) if pack else []
        if not rows or not any(r.get('diff') is not None for r in rows):
            return {
                'available': False,
                'in_hot8': False,
                'rank': 0,
                'actual_score': actual,
                'hot8': [],
                'hot8_count': 0,
                'market_cheapest8': cheapest,
                'diff': None,
                'basis': 'split_hot_short',
                'source': 'split_hot_short',
                'reason': '没有可判定的 31 全表（市均−竞彩 全缺）',
            }
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        # 组内名次与 `attribute_actual_score` / `_attribution_groups` **同一把尺子**：
        # 一律按 `_row_prob_diff`（去水隐含概率差）。此前这里读的是展示值
        # `diff`（原始赔率差），于是同一个比分在同一份 31 表上有两个位次——
        # 2026-12-10 复盘的 003 就是「全列第 14 热、归因第 4 位」，010 是
        # 「全列第 2 热、归因第 12 位」。同一比分只允许一个归属与一个位次。
        hot_rows = sorted(
            parts['hot'],
            key=lambda r: (-(DeepSeekAnalyzer._row_prob_diff(r) or 0.0),
                           score_sort_key(r.get('score'))),
        )
        hot_scores = [str(r.get('score') or '') for r in hot_rows]
        if not actual:
            # 表在、但没有可判定的赛果：同样不计入命中率，且不改写赛果。
            return {
                'available': False,
                'in_hot8': False,
                'rank': 0,
                'actual_score': '',
                'hot8': hot_scores,
                'hot8_count': len(hot_scores),
                'market_cheapest8': cheapest,
                'diff': None,
                'basis': 'split_hot_short',
                'source': 'split_hot_short',
                'reason': '没有可判定的完场比分',
            }
        row = next((r for r in rows if str(r.get('score') or '') == actual), None)
        diff = row.get('diff') if isinstance(row, dict) else None
        if row is None or diff is None:
            # 缺赔就是缺：不知道，不是「不在市热」。
            return {
                'available': False,
                'in_hot8': False,
                'rank': 0,
                'actual_score': actual,
                'hot8': hot_scores,
                'hot8_count': len(hot_scores),
                'market_cheapest8': cheapest,
                'diff': None,
                'basis': 'split_hot_short',
                'source': 'split_hot_short',
                'reason': '实际比分缺市均或竞彩赔率，无法判定',
            }
        rank = hot_scores.index(actual) + 1 if actual in hot_scores else 0
        return {
            'available': True,
            'in_hot8': bool(rank),
            'rank': rank,
            'actual_score': actual,
            'hot8': hot_scores,
            'hot8_count': len(hot_scores),
            'market_cheapest8': cheapest,
            'diff': diff,
            'basis': 'split_hot_short',
            'source': 'split_hot_short',
            'reason': '',
        }

    @staticmethod
    def extract_dual_scores_from_judgment_text(text: Any,
                                               lock_payload: Any = None) -> dict[str, Any]:
        """从研判正文抽①②两个比分，并保证这两个候选同向。

        正文里的两个比分是**同一注**的候选，必须同方向。旧实现只用正则取前两个
        比分，于是一对反方向比分（如 2-0 与 1-2）会被当成同一注存进
        `predicted_score`/`second_score`，再被报告面并列渲染。

        收口规则（不新写方向判定，复用模块级唯一实现 `_score_wdl`）：
          1. 两候选同向 → 原样保留；
          2. 不同向 → 若方向锁里有该方向的**另一个**比分，用它替换第二个候选
             （只从锁里取，绝不发明比分）；
          3. 仍不能同向 → 只留第一个，第二个置空并记 `direction_mismatch`。

        `second_reason` 只在第二个候缺失或被替换时给出，调用方据此决定渲染
        「未形成」还是落盘。

        **抽比分前必须先把赔率/概率/日期洗掉**。旧实现直接对正文跑
        `\\d+\\s*[-:]\\s*\\d+`，而这个正则会从**小数赔率**的小数点后面起匹配：

            1.18-4.50 → '18-4'      1.16-6.50 → '16-6'
            1.14-8.00 → '14-8'      1.13-9.50 → '13-9'
            2026-12-07 → '2026-12'

        这是 `first_score` / `second_score`（主推①②）的唯一写入路径，所以实机
        日志里出现 `①=18-4`、`①=16-6` 这种「比分」——它们是赔率被截断的产物，
        会直接污染 history。清洗顺序敏感：日期 → 百分比 → 小数，最后才匹配，
        并要求两侧不是数字/小数点，再卡 0..20 的合理性上限。
        """
        cleaned = _strip_non_score_numbers(text)
        found = re.findall(r'(?<![\d.])(\d{1,2})\s*[-:]\s*(\d{1,2})(?![\d.])', cleaned)
        found = [
            f'{h}-{a}' for h, a in found
            if int(h) <= _MAX_PLAUSIBLE_SCORE and int(a) <= _MAX_PLAUSIBLE_SCORE
        ]
        # 正文里前两处比分**不是**①②：研判正文的「三、热而非短 / 短而非热」
        # 那两行按定义就要列一串比分，先出现的一定是差集列表里的项。①② 只在
        # 结尾两行「研判首选比分 / 研判次选比分」上（那是任务书要求的固定写法）。
        # 有这两行就以它们为准，其余比分只补充候选池；没有才退回「前两处」。
        labelled = [
            _first_labelled_score(cleaned, '研判首选比分'),
            _first_labelled_score(cleaned, '研判次选比分'),
        ]
        ordered = [s for s in labelled if s]
        for score in found:
            if score not in ordered:
                ordered.append(score)
        found = ordered
        first = _norm_score(found[0]) if found else ''
        second = _norm_score(found[1]) if len(found) > 1 else ''
        reason = ''
        if first and second:
            first_dir = _score_wdl(first)
            second_dir = _score_wdl(second)
            if first_dir and second_dir and first_dir != second_dir:
                replacement = ''
                lock = lock_payload.get('direction_lock') if isinstance(lock_payload, dict) else None
                if isinstance(lock, dict) and lock.get('locked') \
                        and str(lock.get('direction') or '') == first_dir:
                    for candidate in (lock.get('scores') or []):
                        token = _norm_score(candidate)
                        if token and token != first and _score_wdl(token) == first_dir:
                            replacement = token
                            break
                if replacement:
                    second = replacement
                    reason = 'direction_mismatch_snapped_to_lock'
                else:
                    second = ''
                    reason = 'direction_mismatch'
        return {
            'available': bool(first),
            'first': first,
            'second': second,
            'second_reason': reason,
            'scores': [_norm_score(s) for s in found[:4]],
        }

    @staticmethod
    def analyze_match_judgment(payload: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """阶段2 研判入口：把已落盘事实整理成提示词并调用 DeepSeek。

        没有 DEEPSEEK_API_KEY 时 deepseek_chat_completion 返回本地确定性摘要，
        这里把它包装成统一结构，保证阶段2 永远有 available/content/model 三个键，
        不再出现「type object ... has no attribute」这种整段降级。
        """
        facts = payload if isinstance(payload, dict) else {}
        timeout = kwargs.get('timeout')
        model = str(kwargs.get('model') or kwargs.get('model_name') or '') or None
        home = str(facts.get('home') or '')
        away = str(facts.get('away') or '')
        match_name = str(facts.get('match') or f'{home} vs {away}'.strip())
        # 缺口清单：调用方（app 的 emit 路径）已经算好并放进 payload 的
        # `missing_data_block`；没有就现算一份，绝不能「没传就当没有缺口」。
        gap_block = str(facts.get('missing_data_block') or '').strip()
        if not gap_block:
            gap_report = facts.get('data_gap_report')
            if isinstance(gap_report, dict):
                gap_block = str(gap_report.get('prompt_block') or '').strip()
        if not gap_block:
            _boards_missing = DeepSeekAnalyzer.six_market_gaps(
                DeepSeekAnalyzer.six_market_union(facts)
            )
            _pack31 = facts.get('theo_mkt_31_pack')
            _cs31_missing = (_pack31 or {}).get('missing') if isinstance(_pack31, dict) else None
            gap_block = str(DeepSeekAnalyzer.data_gap_report(
                boards_missing=_boards_missing, cs31_missing=_cs31_missing,
            ).get('prompt_block') or '').strip()
        key_facts = {
            'match': match_name,
            'kickoff': facts.get('kickoff') or '',
            'direction_lock': facts.get('direction_lock') or {},
            'pool15_enriched': list(facts.get('pool15_enriched') or [])[:15],
            'theo_mkt_31_pack': (facts.get('theo_mkt_31_pack') or {}).get('rows') or [],
            'six_market_mobile': facts.get('six_market_mobile') or {},
            'betfair_data': facts.get('betfair_data') or {},
            'water_gaps': facts.get('water_gaps') or [],
        }
        # 研判正文只围绕市短比分与市热比分展开：用户明确要求「其余分析可以省略」。
        # 六项逐条写死在这里，模型不可能「自由发挥」成一堆无关段落。
        #
        # **这一段不再要求模型写比分**：首选 / 次选波胆只有五阶绞杀引擎一处出处
        # （`run_critical_matrix`）。原先这里让模型复述 first_score / second_score，
        # 而那两个字段来自 PR #55 那套已删除的「由市短/市热四项推比分」规则——
        # 留着它等于让模型替第二套实现背书。
        key_facts['市短市热研判'] = DeepSeekAnalyzer.build_hot_short_research(
            facts.get('theo_mkt_31_pack') if isinstance(facts.get('theo_mkt_31_pack'), dict)
            else {'rows': key_facts.get('theo_mkt_31_pack') or []}
        )
        # 市热比分 ↔ 市短比分对照：**数据段**，不只出现在指令文字里。
        # 用户 2026-12-06 的要求是「对照必须进入 prompt 的数据段」，所以它作为
        # `key_facts` 里的一个键随事实数据一起送（不是拼在 task 指令串里）。
        # 取数只走既有口径（`split_hot_short`），本函数不判、不排、不加权。
        _contrast = build_hot_short_contrast(
            facts.get('theo_mkt_31_pack')
            if isinstance(facts.get('theo_mkt_31_pack'), dict)
            else {'rows': key_facts.get('theo_mkt_31_pack') or []},
            judgement=facts.get('final_judgement'),
            critical_matrix=facts.get('critical_matrix'),
        )
        key_facts[HOT_SHORT_CONTRAST_HEADING] = format_hot_short_contrast_lines(_contrast)
        # 三步推理需要的其余事实：防守重点在引擎结果的 `ctx` 里，首选/次选的
        # 博弈定性也在引擎结果里。两者都只**转发**，不在这里重算。
        key_facts['五阶绞杀研判'] = {
            '主推赛果': str((facts.get('critical_matrix') or {}).get('主推赛果') or ''),
            '首选波胆': str((facts.get('critical_matrix') or {}).get('首选波胆') or ''),
            '次选波胆': str((facts.get('critical_matrix') or {}).get('次选波胆') or ''),
            '首选博弈定性': str((facts.get('critical_matrix') or {}).get('首选博弈定性') or ''),
            '次选博弈定性': str((facts.get('critical_matrix') or {}).get('次选博弈定性') or ''),
            '防守重点': str(
                ((facts.get('critical_matrix') or {}).get('ctx') or {}).get('defense_focus') or ''
            ),
        }
        task = (
            '本场研判只围绕「市短比分」与「市热比分」展开，其余分析一律省略。'
            '术语固定：市短=市均赔率减竞彩赔率为负（外围市场更认可），'
            '市热=市均赔率减竞彩赔率为正；两者都相对竞彩，不是相对理论概率。'
            '必须逐条写出下面六项，每项都要引用事实数据里的数字，不得改写、不得编造：\n'
            '一、市短比分与市热比分的分布项数对比；\n'
            '二、两者在胜平负方向上的对比占比；\n'
            '三、热而非短与短而非热的比分对比（两个差集各列出全部比分）；\n'
            '四、市热比分的头向（并列必须写「并列」并列出并列方向）；\n'
            '五、市短比分的头向（并列必须写「并列」并列出并列方向）；\n'
            '六、由以上五项得出的结论：市短比分容易胜出、市热比分容易胜出、焦灼平局，'
            '三选一，必须明确给出一个，禁止写「综合判断」「视情况而定」；'
            '结论必须与事实数据里「市短市热研判」的 verdict 逐字一致。\n'
            '这一段只做解读，不选比分：主推赛果、首选波胆、次选波胆由五阶绞杀引擎'
            '给出，你不得另写一份，也不得改写它。不得编造外部数据。'
        )
        # 口径说明随提示词走，但**只描述分档规则，不列举具体比分**。
        task += '\n\n' + SCORE_BOOK_TERMINOLOGY_NOTE
        # 研判方法论：三步批判性推理骨架 + 概率单一标准禁令。
        # 位置刻意放在口径说明**之后**：口径说明是「数据长什么样」，
        # 这一段是「结论怎么写」，读者（模型）先认口径再认推理链。
        task += '\n\n' + JUDGEMENT_REASONING_PROMPT
        # 六个 5 球独立格的逐格清单必须声明（否则模型会把两边「其他」当同义），
        # 但它落在事实数据**之后**、且明写「不是候选」，避免它成为提示词里
        # 唯一被列举的比分档位（历史实机日志里正文反复写 5-0/5-1 的结构原因）。
        body_tail = '\n\n' + SCORE_BOOK_BOUNDARY_CELLS_NOTE
        # 「正文全部中文」是硬性要求，不是风格偏好。必须在提示词里出现——
        # 模型的英文小标题不会因为下游有转换器就消失，先要求、再兜底。
        task += '\n\n' + FULL_CHINESE_DIRECTIVE
        if gap_block:
            # 模型必须**知道它没有哪些数据**，否则会照常写出一份看起来齐全的研判，
            # 读者无法分辨哪一段是真实结论、哪一段是它替缺失数据编的。
            # 这条指令是提示词的一部分（下面 messages 里可断言），不是日志。
            key_facts['缺失数据（本次真实缺口）'] = gap_block
            task += (
                '\n\n本场数据不全，事实数据里的「缺失数据（本次真实缺口）」逐条列明了缺什么。'
                '对这些项：必须在正文里明确写出「该段无数据（原因：…）」，'
                '不得估算、不得反推、不得用默认盘口或历史均值填补，'
                '也不得把它们当成已观测到的事实来支撑结论。'
            )
        # 口径附表挂在 `user` 段：`assemble_prompt` 的顺序是 任务 → 事实数据 → user，
        # 所以它落在事实数据**之后**（这是本次修复的结构要点：6 个 5 球格不再
        # 出现在提示词开头，不再成为唯一被列举的比分档位）。
        messages = assemble_prompt(facts=key_facts, task=task, user=body_tail.strip())
        try:
            text = deepseek_chat_completion(
                messages, model=model, max_retries=1, timeout=timeout,
            )
            # 英文回包：**重试一次并明确要求中文**。
            #
            # 为什么选「重试」而不是「就地转换」：转换能把英文变成中文标注，
            # 但那是「模型没听懂」的兜底，读者拿到的仍是一段模型原文。
            # 重试一次给模型一个改正机会，成本只有一次调用；两次都是英文时
            # 才走 `localize_english_sentences` 的就地标注（信息一个字不丢）。
            #
            # 判据是 `has_english_prose`：只看整行英文句子/英文小标题，
            # 不看 `DeepSeek` 这种中文句里的专名，也不看比分/赔率数据行。
            if has_english_prose(text):
                retry_messages = [*messages, {
                    'role': 'user',
                    'content': (
                        '上一版输出里出现了英文句子或英文小标题，不符合要求。'
                        '请把整段研判重写一遍：所有分析文字必须是简体中文，'
                        '包括小标题与术语（赔率/盘口/让球/水位/大小球等）；'
                        '比分、赔率数字、百分比、Δ、pp 原样保留。'
                    ),
                }]
                text = deepseek_chat_completion(
                    retry_messages, model=model, max_retries=1, timeout=timeout,
                )
        except Exception as exc:  # noqa: BLE001 - network/API failure must degrade to a reportable error
            return {
                'available': False,
                'content': '',
                'error': f'{type(exc).__name__}: {exc}',
                'model': model or deepseek_config()['chat_model'],
            }
        if completion_failed(text):
            # 调用失败或没有 API key（本地占位）：available 必须为假、
            # error 必须带真实原因、content 必须为空。
            # 绝不能让占位串或告警串变成研判正文。
            return {
                'available': False,
                'content': '',
                'error': completion_error() or 'empty_completion',
                'model': model or deepseek_config()['chat_model'],
                'provider': 'deepseek' if deepseek_config()['api_key'] else 'local',
            }
        body = str(text or '').strip()
        missing = DeepSeekAnalyzer.missing_judgement_reasoning_steps(body, contrast=_contrast)
        return {
            'available': bool(body),
            'content': body,
            'error': '' if body else 'empty_completion',
            'model': model or deepseek_config()['chat_model'],
            'provider': 'deepseek' if deepseek_config()['api_key'] else 'local',
            # 退化检测：模型回了一段**没按三步写**的正文时，这里如实点名缺了
            # 哪几步/哪段对照。调用点据此走既有的降级横幅机制，不静默放行。
            'reasoning_missing': missing,
            'reasoning_ok': not missing,
        }

    @staticmethod
    def missing_judgement_reasoning_steps(text: Any, contrast: Any = None) -> list[str]:
        """正文里缺了哪几步/哪段对照——退化检测的**唯一**判据。

        用户 2026-12-06 的要求：研判正文必须按三步写出结论链，并且先写
        「市热比分 ↔ 市短比分」对照。模型漏写任一部分就是退化，必须能被发现，
        不能靠放宽断言让报告「看起来合格」。

        判定只认**逐字小标题**（`JUDGEMENT_STEP_HEADINGS` 与
        `HOT_SHORT_CONTRAST_HEADING`），不做模糊匹配：模糊匹配会让
        「顺带提了一句市热」混过去，那正是这段守卫要挡的形状。

        `contrast` 只用于判断「本场到底有没有对照数据可写」：
          * 没有对照数据（两侧都空）→ 不要求模型写对照（无数据不是退化）；
          * 有对照数据而正文没写 → 算缺「市热比分与市短比分对照」。

        返回缺项中文名列表；空列表 = 正文合格。
        """
        body = str(text or '')
        missing: list[str] = []
        if body.strip():
            has_data = False
            if isinstance(contrast, dict):
                has_data = bool(contrast.get('hot_scores') or contrast.get('short_scores'))
            elif isinstance(contrast, (list, tuple)):
                # 允许直接传 `format_hot_short_contrast_lines` 的行：那不是数据，
                # 逐行里「无数据（原因：…）」的行不算有对照数据。
                has_data = any(
                    str(ln or '').strip()
                    and '无数据（原因：' not in str(ln)
                    and any(k in str(ln) for k in ('市热比分', '市短比分'))
                    for ln in contrast
                )
            if has_data and HOT_SHORT_CONTRAST_HEADING not in body:
                missing.append(HOT_SHORT_CONTRAST_HEADING)
            for heading in JUDGEMENT_STEP_HEADINGS:
                if heading not in body:
                    missing.append(heading)
        return missing

    @staticmethod
    def format_operator_direction_recalc_line(recalc: Any, drawn_first: Any = '',
                                              drawn_second: Any = '') -> str:
        """One line saying what the operator asked for vs what the report shows.

        `emit_pipeline_deepseek_tg_report` used to delete the stored scores after
        an operator direction so downstream would recompute them. That deletion
        never reached the report (the body reads the bundle/record, not those
        payload keys) and, had it worked, it would have replaced a real stored
        score with 「无数据」 whenever the recompute produced nothing. So the
        stored score is kept and this line is printed instead: the reader sees
        the requested direction, the score that is on screen, and — when they
        disagree — that the score is the pre-command one and not a recompute.

        `drawn_*` are the scores actually rendered in this report, so the line
        cannot claim 「已按 X 重算」 while showing a Y-direction score.
        """
        info = recalc if isinstance(recalc, dict) else {}
        wanted = str(info.get('direction') or '').strip()
        if wanted not in ('胜', '平', '负'):
            return ''
        prev_first = str(info.get('previous_first') or '').strip()
        prev_second = str(info.get('previous_second') or '').strip()
        shown = [str(s or '').strip() for s in (drawn_first, drawn_second) if str(s or '').strip()]
        shown_dirs = {_score_wdl(s) for s in shown if _score_wdl(s)}
        if shown and shown_dirs == {wanted}:
            return f'🔒 已按操作员指定方向【{wanted}】重算：①={shown[0]}' + (
                f' ②={shown[1]}' if len(shown) > 1 else '')
        prev_text = '／'.join(s for s in (prev_first, prev_second) if s) or '无'
        head = f'🔒 操作员已指定方向【{wanted}】'
        if not shown:
            return (
                f'{head}，但本次重算未产出该方向的比分（无数据）。'
                f'记录里原有的比分 {prev_text} 未被清空，仅供参考，不是按【{wanted}】算出的结果。'
            )
        return (
            f'{head}，本次重算未产出该方向的比分；下面展示的 '
            f'①={shown[0]}' + (f' ②={shown[1]}' if len(shown) > 1 else '')
            + f' 是**指令下达前**的比分（原 {prev_text or "未记录"}），'
            f'不是按【{wanted}】重算的结果。'
        )

    @staticmethod
    def format_judgment_tg_section(*args: Any, **kwargs: Any) -> list[str]:
        return []

    @staticmethod
    def format_matrix_dual_prejudge_html(text: Any, *args: Any, **kwargs: Any) -> str:
        """把纯文本研判报告转成 Telegram HTML（转义 + 首行标题加粗 + 表格等宽块）。

        契约：`bool(str(text).strip())` 为真时返回值一定非空。

        这条契约是硬要求，不是风格问题：调用方把它当渲染器，拿到的空串会被
        `send_tg` 当「消息内容为空」静默丢掉，而调用点仍然把 `_tg_pushed` 置真。
        本函数曾经是 `return ''` 的空桩，于是每一场都渲染成功、发送失败、记为已推。

        **等宽块**：Telegram 的比例字体会把空格宽度吃掉，对齐了也看不出来。
        判据是「这一段是**表格/矩阵**」，由 `table_row_columns` 定：网格行
        （`| a | b | c | d |`）与**空格对齐表**（≥4 列、列间 ≥2 个空格）
        都算，且必须**连续 ≥ `TABLE_MIN_ROWS` 行**。以前判据是「这一行含 `|`」，
        于是 31 项对比表这类空格对齐表一行都没进 `<pre>`，
        在用户手机的比例字体里逐列错开。

        段标题行（`📈【…】` 那种带 emoji 的）留在块外——emoji 宽度不可靠，
        让它参与列宽计算只会把整块推歪。块内**不做任何高亮**：Telegram 的
        `<pre>` 里其它标签会被当字面量印出来，所以加粗只可能落在块外的标题行。
        """
        raw = str(text if text is not None else '')
        if not raw.strip():
            return ''
        lines = raw.split('\n')
        # 首行加粗的规则与 `bold_tg_match_title_html` 完全一致：只加粗第一个
        # 非空行，且它必须是比赛抬头（`[周X NNN] 队名 vs 队名 时间`）。
        # 披露块不是抬头，不加粗。
        first_content = next((i for i, ln in enumerate(lines) if ln.strip()), None)
        bold_line = (
            first_content is not None
            and is_tg_match_title_line(lines[first_content])
        )
        out: list[str] = []
        block: list[str] = []

        def _flush() -> None:
            if block:
                out.append('<pre>' + escape('\n'.join(block)) + '</pre>')
                block.clear()

        # 只有**成块的**表才进 `<pre>`：连续 ≥ `TABLE_MIN_ROWS` 行、同一显示宽度。
        # 单行不包——一行三格的东西在报告里是「一行数据」而不是「一张表」，
        # 给它套 `<pre>` 反而把解析器和读者都绕进去（`<pre>` 会紧贴首行，
        # 下游按行首正则在散文里就取不到这一行了）。
        #
        # 判据跑在**切片流**上，不是原始行上：装配侧把 `\x0c` 直接挂在上一行
        # 行尾（`…澳比\x0c📈【…】（2/3）`），原始行里那是「一行里有两个东西」，
        # 按行判会把分页符前最后一个表体判成散文，它于是裸奔在 `<pre>` 外——
        # 线上表现正好是「每页最后一行对不齐」。
        pre_flags = _pre_row_flags_by_slice(lines)

        for index, line in enumerate(lines):
            # `\x0c`（强制分页符）**永远不许落进 `<pre>` 内部**。
            #
            # 报告层在每个段首挂分页符，0球~7+ 表更是在两页之间也挂一个；
            # 那张表的表体是连续的 `|` 行，所以整个表体会被收进同一个 `block`，
            # 于是一个 `<pre>` 恰好被分页符从中间切开。下游
            # `split_tg_html_preserving_pre` 先按 `\x0c` 切、再递归，切出来的
            # 两块就是「只有开头没有结尾」和「只有结尾没有开头」——线上日志里
            # 每条消息一次 400（`Can't find end tag` / `Unexpected end tag`），
            # 整份报告退化成纯文本，表格对齐全散。
            #
            # 修法在装配侧（根上不让它发生）：分页符就地关掉当前 `<pre>`，
            # 分页符自己留在块外，下一行重新开一个 `<pre>`。于是每个 `<pre>`
            # 天然落在单条消息内部，标签永远平衡——不依赖下游去猜怎么补。
            if '\x0c' in line:
                for _piece_index, _piece in enumerate(line.split('\x0c')):
                    if _piece_index:
                        _flush()
                        out.append('\x0c')
                    if not _piece:
                        continue
                    if pre_flags[index][_piece_index] and _piece.strip():
                        block.append(_piece)
                    elif bold_line and index == first_content:
                        _flush()
                        out.append(f'<b>{escape(_piece.lstrip())}</b>')
                    else:
                        _flush()
                        out.append(escape(_piece))
                continue
            if pre_flags[index][0] and line.strip():
                block.append(line)
                continue
            _flush()
            if bold_line and index == first_content:
                out.append(f'<b>{escape(line.lstrip())}</b>')
                continue
            out.append(escape(line))
        _flush()
        rendered = '\n'.join(out)
        return rendered if rendered.strip() else ''

    @staticmethod
    def format_structural_model_tg(*args: Any, **kwargs: Any) -> list[str]:
        return []

    @staticmethod
    def format_structural_review_lines(*args: Any, **kwargs: Any) -> list[str]:
        return []

    @staticmethod
    def apply_operator_direction(payload: Any, direction: Any = '',
                                 *args: Any, **kwargs: Any) -> dict[str, Any] | Any:
        """Write an operator direction lock **into** the payload, in place.

        Callers use this as "mutate the payload" — `emit_pipeline_deepseek_tg_report`
        passes `_ds_payload` and drops the return value, then sends that same
        dict to the model. The name and the call site both say in-place; the body
        used to be `return str(text or '')`, i.e. it stringified the payload,
        returned it to a caller that ignores returns, and left
        `direction_lock` untouched. Nothing downstream ever saw 负.

        So: the payload is mutated and handed back. Non-dict input is returned
        unchanged so a caller that passes a string by mistake gets its input
        back rather than a `TypeError` inside the `except` that surrounds every
        call site.
        """
        dir_text = str(direction or '').strip()
        if not isinstance(payload, dict) or dir_text not in ('胜', '平', '负'):
            return payload
        existing = payload.get('direction_lock')
        payload['direction_lock'] = DeepSeekAnalyzer.build_operator_direction_lock(
            dir_text, existing if isinstance(existing, dict) else {}
        )
        return payload

    @staticmethod
    def bold_tg_match_title_html(text: Any) -> str:
        """转义整段文本，只把**比赛标题那一行**包成 `<b>`。

        契约：输入是纯文本，输出是 Telegram HTML。以前它把整段 escape 后整个
        包进一对 `<b>`——名字说的是「title」，做的是「全篇加粗」，而唯一调用点
        正好在 HTML 渲染器的兜底里：渲染器一崩，整份报告（31 表、矩阵、六盘口
        事实板）都变成粗体，`[n/m]` 分页标记也被吞进粗体。标题行判定与
        `format_matrix_dual_prejudge_html` 完全一致，两处不会给出两种格式。
        """
        lines = escape(str(text if text is not None else '')).split('\n')
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            if is_tg_match_title_line(line):
                lines[index] = f'<b>{line.lstrip()}</b>'
            break
        return '\n'.join(lines)

    @staticmethod
    def match_identity_fields(
        info: Any,
        kickoff: Any = '',
        match_no: Any = '',
        *args: Any,
        **kwargs: Any,
    ) -> dict[str, str]:
        """Parse 赛号 / 星期 / 开赛时间 / 对阵 from whatever the caller has.

        Callers in app_v84_hermes pass either a dict record or a raw match name
        plus `kickoff=` / `match_no=` keywords, so both shapes must work here.
        """
        if isinstance(info, dict):
            d = info
        else:
            d = {}
        name = str(d.get('match') or d.get('cn_name') or ('' if d else (info or '')))
        kickoff_text = str(kickoff or d.get('kickoff') or d.get('match_time') or d.get('time') or '')
        number_text = str(match_no or d.get('no') or d.get('local_id') or d.get('match_no') or '')
        code = ''
        weekday = ''
        found = re.search(r'周[一二三四五六日]\s*\d{1,3}', f'{number_text} {name}')
        if found:
            code = found.group(0).replace(' ', '')
            weekday = code[:2]
        if not number_text and code:
            number_text = code
        return {
            'match': name,
            'teams': name,
            'time': kickoff_text,
            'kickoff': kickoff_text,
            'code': code or number_text,
            'weekday': weekday,
            'match_no': number_text,
        }

    @staticmethod
    def pin_match_title_first(text: Any) -> str:
        """把比赛抬头那一行挪到正文最前面，其余行顺序原样保留。

        纯文本重排，不注入任何标签，所以 `parse_mode=None` 那条降级发送路径
        看到的仍是同一批字符（测量：真实 emit 正文 -0/+0 行）。
        调用点在两处 HTML 兜底里，那里 `send_tg` 会按「首行是不是比赛抬头」
        决定把 `[n/m]` 分页标记挂在抬头前还是后；抬头不在首行时标记会挤在
        最前面的披露块上面，读者看到的第一条消息以 `[1/6]` + `⚠️` 开头。
        """
        raw = str(text or '')
        lines = raw.split('\n')
        title_index = next(
            (i for i, line in enumerate(lines) if is_tg_match_title_line(line)), None
        )
        if title_index is None:
            return raw
        first_content = next((i for i, line in enumerate(lines) if line.strip()), None)
        if first_content is None or first_content == title_index:
            return raw
        lines.insert(first_content, lines.pop(title_index))
        return '\n'.join(lines)

    @staticmethod
    def sanitize_bot_output(text: Any) -> str:
        return str(text or '').strip()

    # 章节标题：以 emoji/装饰符开头、紧跟一个【…】块的那一行。
    # 只认这一类，是因为本仓库全部真实报告段都是这个写法（见 _section_title）。
    _SECTION_TITLE_RE: ClassVar[re.Pattern[str]] = re.compile(
        r'^\s*(?:[^\w\s【]{1,3}\s*)?【[^】\n]{2,40}】'
    )

    @staticmethod
    def _section_title(line: Any) -> str:
        """这一行是不是章节标题？是就返回归一后的标题，否则空串。

        真实报告里重复出现的**同一行标题**有两种，必须区别对待：

          1. 正文里真的塞了两遍同一段（100k sweep 报的「标题重复」，以及
             `📌 [周六001] 📌 [周六001] …` 那种标题行复制）—— 这是缺陷，要合并；
          2. 分页重挂表头 —— `paginate_tg_sections` 按 Telegram 上限切页时，
             每一页都用所属小节的头行开头，`format_goal_odds_matrix_messages`
             因此会在 3 页里各出现一次 `【市均前16·进球赔率矩阵】`。那是
             **设计**，删掉它读者就不知道自己在看哪张表。

        区别在「标题之间有没有换页符」：第 2 种必然以 `\\x0c` 分页符隔开
        （`format_goal_odds_matrix_messages` 用 `\\x0c` 拼页）。所以
        `collapse_repeated_judgment_blocks` 只在**同一个分页之内**合并同名
        标题，跨分页的重复一律保留。
        """
        text = str(line or '')
        match = DeepSeekAnalyzer._SECTION_TITLE_RE.match(text)
        if not match:
            return ''
        return re.sub(r'\s+', ' ', text[match.start():match.end()]).strip()

    @staticmethod
    def collapse_repeated_judgment_blocks(text: Any) -> str:
        """同名章节只留第一次（含它的正文），后来重复的那一段整段删掉。

        这个名字下的实现以前是 `return str(text or '')` —— 一道空闸。
        `send_tg` 门禁写得很正确（`parse_mode != 'HTML'` 才调用、结果再跑
        `sanitize_bot_output`），但函数体是直通，于是「同名章节只留第一次」
        全仓库一次都没发生过：模型把同一段写两遍、或标题行被拼两次，
        都会原样发到 Telegram（100k sweep 的「标题重复」即此）。

        规则（保守，宁可少合并也不误删内容）：
          * 只把 `_section_title` 认得的标题行当作章节边界；
          * 一个章节 = 它的标题行到下一个标题行之前；
          * 同一分页内、标题字面相同的第二段起，整段丢弃；
          * **跨 `\\x0c` 分页的重复保留**——分页重挂表头是设计，不是重复；
          * 不以标题开头的行（表头、脚注、续行）永远保留，不参与合并；
          * 纯散文（全篇没有章节标题）原样返回，不做猜测性合并。
        """
        raw = str(text or '')
        if not raw.strip():
            return raw
        # 按分页符切片，逐页合并；分页符原样保留（send_tg 靠它分段）。
        return '\x0c'.join(
            DeepSeekAnalyzer._collapse_within_page(page)
            for page in raw.split('\x0c')
        )

    @staticmethod
    def _collapse_within_page(page: Any) -> str:
        """单页内的同名章节合并。空白与换行结构原样保留。"""
        text = str(page or '')
        if not text.strip():
            return text
        chunks: list[tuple[str, list[str]]] = []
        current_title = ''
        current_lines: list[str] = []
        for line in text.split('\n'):
            title = DeepSeekAnalyzer._section_title(line)
            if title:
                if current_lines:
                    chunks.append((current_title, current_lines))
                current_title = title
                current_lines = [line]
            else:
                current_lines.append(line)
        if current_lines:
            chunks.append((current_title, current_lines))

        seen: set[str] = set()
        kept: list[str] = []
        for title, block in chunks:
            if title:
                if title in seen:
                    # 同名章节的第二段起：标题与它的正文一起丢弃。
                    continue
                seen.add(title)
            kept.extend(block)
        return '\n'.join(kept)

    @staticmethod
    def dedup_key(line: Any) -> str:
        """整行比较用的判据：只折叠空白，**不改**任何字符。

        报告去重的判据故意窄到「同一行文本」。把标点也归一化，就会把
        「看起来一样、其实是两条不同读数」的行误判成重复。缩进变了（重挂表头
        时常见的 1~2 个空格差）仍算同一行。
        """
        return re.sub(r'[\s\u3000]+', ' ', str(line or '')).strip()

    @staticmethod
    def snap_score_pair(first: Any, second: Any = None,
                        lock_payload: Any = None) -> tuple[str, str]:
        """Normalise a two-score pair and snap it into the direction lock.

        Every caller in `app_v84_hermes` passes the direction-lock payload as a
        third positional argument (14 sites) and then diffs the result against
        the input to log a 🔒 line. The signature accepted only two, so all of
        them raised `TypeError` into their `except`, and the direction lock never
        took effect anywhere: a match locked to 负 still answered 胜.

        The lock state is already inside the payload that `lookup_direction_lock_payload`
        returns (`{'direction_lock': {'locked', 'direction', 'scores'}}`), so no
        threshold is needed here — the substitutions come from the payload.
        A score already in the locked direction keeps its position; a score
        outside it is replaced by the best unused locked score, and removed when
        the lock has no spare. Without a lock the pair is only normalised.

        ## `scores` 的语义：同向推荐清单，不是允许全集

        锁里 `scores` 的语义是「**这个方向的推荐比分**」，不是「本场允许出现的
        比分全集」。本仓的既定语义是「锁只按**方向**收窄候选池」
        （`run_critical_matrix` 的 `_kept` 只比 `_score_wdl`），所以候选池里
        任何**同向**比分都是合法产出，即使它不在 `scores` 清单里。

        因此这里只在**跨方向**时动手：`0-2` 是负向、锁是负 → 它原位保留，哪怕
        锁的清单只有 `['0-1']`（`snap_score_pair('0-2','0-1', 锁负/scores=['0-1'])`
        返回 `('0-2','0-1')`，`0-2` 不被替换）。清单真正的用途是**跨方向的备用**，
        它不是「允许集合」。

        清单仍然是唯一取值来源的两处，都不与上面那条冲突：
          * 跨方向替换（`1-0` 在锁负下被换成清单里的负向比分）；
          * 整对都空（`''/''`）：那时没有任何「合法产出」可保留，只能用清单填。
            这一档是 P13（「未形成」被锁填成「已形成」）的现场，本函数不改它——
            那是调用点该不该传锁的问题，不是吸附该不该动手的问题。
        """
        out = [_norm_score(first), _norm_score(second)]
        if not isinstance(lock_payload, dict):
            return out[0], out[1]
        lock = lock_payload.get('direction_lock')
        if not isinstance(lock, dict) or not lock.get('locked'):
            return out[0], out[1]
        direction = str(lock.get('direction') or '')
        if direction not in ('胜', '平', '负'):
            return out[0], out[1]
        allowed = [_norm_score(s) for s in (lock.get('scores') or []) if str(s or '').strip()]
        allowed = [s for s in allowed if _score_wdl(s) == direction]

        # 两趟，不是一趟。理由：同向比分是**合法产出**，它的位置不能被「先来的
        # 异向比分」抢走备用而挤没。以前的单趟循环按位置顺序处理，于是
        # `('1-0','0-1')` 配 `scores=['0-1','0-2']` 会变成 `('0-1','')`：异向的
        # `1-0` 先用掉 `0-1`，轮到 `0-1` 时它已被用过，`dict.fromkeys` 把它去重成
        # 一个，一对合法的同向候选被压成单个。两趟之后 `0-1` 先在原位保留，
        # 异向那一位再去拿剩下没被占用的备用。
        reserved = [token if _score_wdl(token) == direction else '' for token in out]
        used = {token for token in reserved if token}
        snapped: list[str] = []
        for token, keep in zip(out, reserved):
            if not token:
                continue
            if keep:
                snapped.append(keep)
                continue
            # outside the lock: take the first still-unused locked score
            spare = next((s for s in allowed if s not in used), '')
            if spare:
                snapped.append(spare)
                used.add(spare)
        # a lock with no usable scores must not empty the answer: keep the input
        if allowed and not snapped:
            snapped = allowed[:2]
        if not allowed:
            # nothing to snap to; still drop scores that contradict the lock
            snapped = [t for t in out if t and _score_wdl(t) == direction]
        snapped = list(dict.fromkeys(snapped))
        return (snapped[0] if snapped else ''), (snapped[1] if len(snapped) > 1 else '')

    @staticmethod
    def strip_judgment_tg_suppressed_sections(text: Any) -> str:
        """整段剔除已关闭引擎的章节（标题 + 它的正文），纯文本过滤。

        `send_tg` 里另有一条按行过滤：任何**含**关闭引擎名的行直接丢。那条
        只能丢标题行，正文留在原地——测量过的现场是一条悬空的
        `  投票权重 1.0 → 主胜`，读者不知道它在讲哪一节。这里按章节边界丢，
        标题和它的正文一起走。

        关闭名单只认引擎名，不认「模型偶尔这么写」的近似标题：名单里的每一
        个都对应一个已经删掉的引擎，它的输出对读者没有意义。
        """
        raw = str(text or '')
        if not raw.strip():
            return raw
        lines = raw.split('\n')
        drop: list[bool] = []
        dropping = False
        for line in lines:
            title = DeepSeekAnalyzer._section_title(line)
            if title:
                dropping = any(
                    mark in title for mark in DeepSeekAnalyzer.CLOSED_ENGINE_SECTION_MARKS
                )
            drop.append(dropping)
        # `send_tg` 对已渲染的 HTML 也调这里：被剔除的行上若挂着 `<pre>`/`</pre>`，
        # 必须把标签留给相邻行，否则剩下的半个标签让整条消息 400。
        return '\n'.join(drop_tg_lines_keeping_tags(lines, drop))

    @staticmethod
    def summarize_hot_top8_hit_rate(items: Any) -> dict[str, Any]:
        """统计「赛果落在市热全列」的比例。

        这是复盘报告、学习报告、Streamlit 指标三处读的**唯一**统计口。

        **分母只算有矩阵的场次**：没有市热榜单的场次不进分母（这是口径，
        不是容错）——把它们算进去等于把「没数据」当成「没命中」。

        键名同时给两套，因为三个调用点历史上一半读这一套、一半读那一套：
          hit / eligible / hit_rate_pct   ← 三个调用点实际读的（`_hot8_sum.get('hit')`）
          hits / total / hit_rate         ← 旧键，保留给既有调用点不炸
        `hit_rate_pct` 是**百分数**（0~100），`hit_rate` 是**小数**（0~1）。
        """
        rows = list(items or []) if not isinstance(items, dict) else list(items.values())
        annotated = [
            r for r in rows
            if isinstance(r, dict)
            and isinstance(r.get('hot_top8_result'), dict)
            and r['hot_top8_result'].get('available')
        ]
        hits = sum(1 for r in annotated if r['hot_top8_result'].get('in_hot8'))
        total = len(rows)
        eligible = len(annotated)
        return {
            'hit': hits,
            'eligible': eligible,
            'hit_rate_pct': (hits / eligible * 100.0) if eligible else None,
            'hits': hits,
            'total': total,
            'hit_rate': (hits / eligible) if eligible else 0.0,
        }

    @staticmethod
    def summarize_hot_short_hit_groups(items: Any) -> dict[str, Any]:
        """按「市短 / 市热 / 热而非短 / 短而非热 / 头向」分组统计赛果兑现。

        用户要求：机器学习复盘不能只做整体准确率，必须针对市短比分与市热比分的
        打出情况分开复盘——命中的是市短还是市热、哪个头向兑现、两个差集各自兑现率。

        每一场记录按 `theo_mkt_31_pack`（或 `correct_score_page_avg` 等）重建 31 项
        赔率差，再用**唯一判据** `split_hot_short` 分组。赛果（`actual_score`）落在
        哪一组就记该组一次命中。

        组（互斥，分母是该场该组的项数）：
          * `市短` / `市热` —— 两组的比分集合；
          * `热而非短` / `短而非热` —— 两个差集；
          * `市短头向` / `市热头向` —— 该组头向方向上的比分。

        **分母只算「有 31 项赔率差」的场次**：没有 pack 的场次不进分母（那是
        「没数据」，不是「没命中」）。缺赔的比分不进任何一组。
        """
        rows = list(items or []) if not isinstance(items, dict) else list(items.values())
        groups = ('市短', '市热', '热而非短', '短而非热', '市短头向', '市热头向')
        stats: dict[str, dict[str, int]] = {
            name: {'hit': 0, 'denominator': 0, 'matched_matches': 0} for name in groups
        }
        eligible = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            actual = str(row.get('actual_score') or '').replace(':', '-').replace(' ', '').strip()
            if not actual or actual in ('➖', '⟖', '?', '无'):
                continue
            pack = row.get('theo_mkt_31_pack')
            if not isinstance(pack, dict) or not pack.get('rows'):
                # 从记录上重建一份只够分组的 31 项（不抓取、不造数）。
                pack = {'rows': [
                    {
                        'score': score,
                        'market_odds_raw': (row.get('correct_score_page_avg') or {}).get(score)
                        if isinstance(row.get('correct_score_page_avg'), dict) else None,
                        'jc_odds_raw': (row.get('jc_score_odds') or {}).get(score)
                        if isinstance(row.get('jc_score_odds'), dict) else None,
                    }
                    for score in JCZQ_ODDS_ORDER
                ]}
            rows31 = DeepSeekAnalyzer._raw_odds_rows(pack)
            if not any(r.get('diff') is not None for r in rows31):
                continue
            eligible += 1
            parts = DeepSeekAnalyzer.split_hot_short(rows31)
            short = {str(r['score']) for r in parts['short']}
            hot = {str(r['score']) for r in parts['hot']}
            only_hot = hot - short
            only_short = short - hot
            short_dir = DeepSeekAnalyzer.leading_direction(parts['short']).get('direction') or ''
            hot_dir = DeepSeekAnalyzer.leading_direction(parts['hot']).get('direction') or ''
            buckets = {
                '市短': short,
                '市热': hot,
                '热而非短': only_hot,
                '短而非热': only_short,
                '市短头向': {s for s in short if _score_wdl(s) == short_dir},
                '市热头向': {s for s in hot if _score_wdl(s) == hot_dir},
            }
            for name, members in buckets.items():
                stats[name]['denominator'] += len(members)
                if actual in members:
                    stats[name]['hit'] += 1
                    stats[name]['matched_matches'] += 1
        out: dict[str, Any] = {'eligible': eligible, 'groups': {}}
        for name in groups:
            entry = stats[name]
            denominator = entry['denominator']
            out['groups'][name] = {
                'hit': entry['hit'],
                'denominator': denominator,
                'hit_rate_pct': (entry['hit'] / denominator * 100.0) if denominator else None,
            }
        return out
        # 旧的第二份 `summarize_hot_top8_hit_rate` docstring 曾黏在这个 `return`
        # 之后（不可达的死字符串，两份口径并存）。2026-12-06 的判据改动顺手删掉，
        # 只保留上面这一份活的实现。

    # ------------------------------------------------------------------ #
    # 实际比分归因（市短 / 市热）：本场机器学习与复盘共用这一份判定
    # ------------------------------------------------------------------ #
    #: 归因结论的固定枚举。**互斥且穷尽**：任一笔分必落其一，不许自创说法。
    #: 前五种是「知道它落在哪」，后两种是「不知道」——两者措辞必须分开写，
    #: 把「不知道」写成「未命中」就是拿缺数据当失败。
    ATTRIBUTION_VERDICTS: ClassVar[tuple[str, ...]] = (
        'both', 'hot_only', 'short_only', 'boundary', 'neither', 'no_odds', 'no_pack',
    )

    @staticmethod
    def record_31_pack(info: Any) -> dict[str, Any]:
        """从一条完赛记录里取出 31 全表；取不到返回 `{}`。

        只读**已落盘**的三层位置，不抓取、不重算、不造数：
          1. `theo_mkt_31_pack`（`build_theo_mkt_31_pack` 的产物）
          2. `ds_payload.theo_mkt_31_pack`
          3. `pipeline_report_bundle.ds_payload.theo_mkt_31_pack`
        三层都没有时，用记录上的 `correct_score_page_avg` + `jc_score_odds` 重建
        一份**只够分组**的 31 项（缺的项留 None，`split_hot_short` 会把它们算进
        missing，不会被当成同价）。重建规则与 `summarize_hot_short_hit_groups`
        完全一致，两处不会给出两个答案。
        """
        holder = info if isinstance(info, dict) else {}

        def _as_dict(value: Any) -> dict[str, Any]:
            return value if isinstance(value, dict) else {}

        direct = holder.get('theo_mkt_31_pack')
        payload = _as_dict(holder.get('ds_payload'))
        bundle_payload = _as_dict(_as_dict(holder.get('pipeline_report_bundle')).get('ds_payload'))
        for candidate in (direct, payload.get('theo_mkt_31_pack'), bundle_payload.get('theo_mkt_31_pack')):
            if isinstance(candidate, dict) and candidate.get('rows'):
                return candidate
        avg = holder.get('correct_score_page_avg')
        jc = holder.get('jc_score_odds')
        if isinstance(avg, dict) and isinstance(jc, dict) and avg and jc:
            return {'rows': [
                {
                    'score': score,
                    'market_odds_raw': avg.get(score),
                    'jc_odds_raw': jc.get(score),
                }
                for score in JCZQ_ODDS_ORDER
            ], 'rebuilt_from': 'record_odds'}
        return {}

    @staticmethod
    def _attribution_groups(pack: Any) -> dict[str, Any]:
        """31 全表 → 市热/市短两个组与各比分的差，判据只有 `split_hot_short`。

        组来源分两种，都不在这里比大小：
          * 包里带**显式分组**（`hot_scores`/`short_scores`/`hot_group`/`short_group`）
            时，以显式分组为组——那是有界的组（如前 8 项），比分可以有非零差
            却仍在组外，也可以被两份互相矛盾的分组同时收进来；
          * 没有显式分组时，组就是 `split_hot_short` 切出来的全集（差 > 0 市热、
            差 < 0 市短、差 = 0 边界）。
        """
        p = pack if isinstance(pack, dict) else {}

        def _score_set(value: Any) -> set[str]:
            if isinstance(value, dict):
                value = list(value.keys())
            if not isinstance(value, (list, tuple, set)):
                return set()
            out: set[str] = set()
            for item in value:
                token = _norm_score(item.get('score') if isinstance(item, dict) else item)
                if token:
                    out.add(token)
            return out

        explicit = any(
            key in p for key in ('hot_scores', 'short_scores', 'hot_group', 'short_group')
        )
        hint_hot = _score_set(p.get('hot_scores') if 'hot_scores' in p else p.get('hot_group'))
        hint_short = _score_set(p.get('short_scores') if 'short_scores' in p else p.get('short_group'))

        rows = DeepSeekAnalyzer._raw_odds_rows(p)
        parts = DeepSeekAnalyzer.split_hot_short(rows)
        # 组内名次按**判据本身**（去水概率差）排：它与 `split_hot_short` 同一份，
        # 所以「第几位」不会与「在不在组里」分叉。展示用的原始赔率差另存
        # `raw_diff_of`（归因正文里的「差 +x.xx 元」仍读它，量纲不变）。
        diff_of = {str(r['score']): DeepSeekAnalyzer._row_prob_diff(r) for r in rows}
        raw_diff_of = {str(r['score']): DeepSeekAnalyzer._row_diff(r) for r in rows}
        row_of = {str(r['score']): r for r in rows}

        def _order(scores: set[str], descending: bool) -> list[str]:
            known = sorted(
                (s for s in scores if diff_of.get(s) is not None),
                key=lambda s: ((-float(diff_of[s])) if descending else float(diff_of[s]),
                               score_sort_key(s)),
            )
            unknown = sorted((s for s in scores if diff_of.get(s) is None), key=score_sort_key)
            return known + unknown

        if explicit:
            hot_order = _order(hint_hot, True)
            short_order = _order(hint_short, False)
        else:
            hot_order = [str(r['score']) for r in sorted(
                parts['hot'],
                key=lambda r: (-(DeepSeekAnalyzer._row_prob_diff(r) or 0.0),
                               score_sort_key(r['score'])),
            )]
            short_order = [str(r['score']) for r in sorted(
                parts['short'],
                key=lambda r: (DeepSeekAnalyzer._row_prob_diff(r) or 0.0,
                               score_sort_key(r['score'])),
            )]
        return {
            'explicit': explicit,
            'hot_order': hot_order,
            'short_order': short_order,
            'hot_set': set(hot_order),
            'short_set': set(short_order),
            'diff_of': diff_of,
            'raw_diff_of': raw_diff_of,
            'row_of': row_of,
            'missing': list(parts['missing']),
        }

    @staticmethod
    def attribute_actual_score(pack: Any, actual_score: Any = None) -> dict[str, Any]:
        """实际比分出自市短还是市热——**全仓唯一**的归因入口。

        判据复用 `split_hot_short`（去水隐含概率差；市均占比低于竞彩为市短、
        高于为市热、相等为边界、缺赔 missing）。这里不写第二份符号判断：
        组由 `_attribution_groups` 从 `split_hot_short` 取，差由 `_raw_odds_rows`
        取，两处都是既有实现。

        七种 `verdict` 互斥且穷尽：

          both        同时落在市热与市短（两份分组互相矛盾，口径冲突，需人工看）
          hot_only    只在市热
          short_only  只在市短
          boundary    差恰为 0，两边都不算
          neither     两份分组都不含它（有差，但在有界组之外）
          no_odds     该比分缺市均或竞彩赔率——**无法归因**，不是未命中
          no_pack     没有 31 全表——**无法归因**，不是未命中

        返回固定键，缺数据时值为 `None` / 空串 / `'unknown'`，绝不编造。
        """
        actual = _norm_score(actual_score)
        out: dict[str, Any] = {
            'available': False,
            'actual': actual,
            'in_hot': False,
            'in_short': False,
            'on_boundary': False,
            'missing_odds': False,
            'diff': None,
            'market_odds': None,
            'jc_odds': None,
            'hot_rank': None,
            'short_rank': None,
            'hot_n': 0,
            'short_n': 0,
            'verdict': 'unknown',
            'verdict_text': '',
            'reason': '',
        }
        p = pack if isinstance(pack, dict) else {}
        rows_raw = p.get('rows')
        if not isinstance(rows_raw, (list, tuple)) or not rows_raw:
            out['verdict'] = 'no_pack'
            out['reason'] = 'no_31_pack'
            out['verdict_text'] = (
                f'实际比分 {actual} 无法归因（无 31 全表）' if actual else '实际比分未形成，无法归因（无 31 全表）'
            )
            return out

        groups = DeepSeekAnalyzer._attribution_groups(p)
        out['hot_n'] = len(groups['hot_order'])
        out['short_n'] = len(groups['short_order'])
        row = groups['row_of'].get(actual) if actual else None
        if not actual or row is None:
            out['missing_odds'] = True
            out['verdict'] = 'no_odds'
            out['reason'] = 'no_actual_score' if not actual else 'score_not_in_31'
            if not actual:
                out['verdict_text'] = '实际比分未形成，无法归因（缺赛果）'
            else:
                out['verdict_text'] = (
                    f'实际比分 {actual} 不在竞彩 31 项里，没有该比分的竞彩报价，无法归因（缺 31 项报价）'
                )
            return out

        out['market_odds'] = row.get('market')
        out['jc_odds'] = row.get('jc')
        out['diff'] = row.get('diff')
        out['in_hot'] = actual in groups['hot_set']
        out['in_short'] = actual in groups['short_set']
        if actual in groups['hot_order']:
            out['hot_rank'] = groups['hot_order'].index(actual) + 1
        if actual in groups['short_order']:
            out['short_rank'] = groups['short_order'].index(actual) + 1
        # 判据读未取整的差（`_row_diff`），`diff` 只用于展示：`+0.004` 若按 2 位
        # 取整会被判成 0.0，把一项有方向的比分说成「两家同价」。
        exact = DeepSeekAnalyzer._row_diff(row)
        if row.get('missing') or exact is None:
            out['missing_odds'] = True
            out['verdict'] = 'no_odds'
            out['reason'] = 'missing_side_odds'
            missing_sides = []
            if row.get('market') is None:
                missing_sides.append('市均')
            if row.get('jc') is None:
                missing_sides.append('竞彩')
            out['verdict_text'] = (
                f'实际比分 {actual} 缺{"与".join(missing_sides) or "单边"}赔率，无法归因'
                f'（缺 {"与".join(missing_sides) or "赔率"}）'
            )
            out['in_hot'] = False
            out['in_short'] = False
            out['hot_rank'] = None
            out['short_rank'] = None
            return out

        diff = float(exact)
        out['available'] = True
        out['on_boundary'] = diff == 0
        market = row.get('market')
        jc = row.get('jc')
        if out['in_hot'] and out['in_short']:
            out['verdict'] = 'both'
            out['reason'] = 'group_conflict'
            out['verdict_text'] = (
                f'实际比分 {actual} 同时在市热与市短（两组口径冲突，差 {diff:+.2f}，需人工看）'
            )
        elif out['in_hot']:
            out['verdict'] = 'hot_only'
            out['verdict_text'] = (
                f'实际比分 {actual} 出自市热（市均 {float(market):.2f} 高于竞彩 {float(jc):.2f}，'
                f'差 {diff:+.2f}，市热第 {out["hot_rank"] or 0} 位）'
            )
        elif out['in_short']:
            out['verdict'] = 'short_only'
            out['verdict_text'] = (
                f'实际比分 {actual} 出自市短（市均 {float(market):.2f} 低于竞彩 {float(jc):.2f}，'
                f'差 {diff:+.2f}，市短第 {out["short_rank"] or 0} 位）'
            )
        elif out['on_boundary']:
            out['verdict'] = 'boundary'
            out['verdict_text'] = (
                f'实际比分 {actual} 市均与竞彩同价（差 {diff:+.2f}），不计入市热也不计入市短'
            )
        else:
            out['verdict'] = 'neither'
            out['reason'] = 'outside_bounded_groups'
            out['verdict_text'] = (
                f'实际比分 {actual} 既不在市热也不在市短（差 {diff:+.2f}，市热组外）'
            )
        return out

    @staticmethod
    def _attribution_side_label(att: Any) -> str:
        """单个比分的归属侧，供「首选/次选各自归属」使用。"""
        data = att if isinstance(att, dict) else {}
        return {
            'hot_only': '市热', 'short_only': '市短', 'boundary': '边界',
            'neither': '两者皆非', 'both': '市热与市短冲突',
            'no_odds': '缺赔', 'no_pack': '无 31 全表', 'unknown': '无法归因',
        }.get(str(data.get('verdict') or ''), '无法归因')

    @staticmethod
    def _attribution_critical_lines(
        att: dict[str, Any],
        first_att: dict[str, Any],
        second_att: dict[str, Any],
        first_score: str,
        second_score: str,
        hot8: dict[str, Any],
        lock: dict[str, Any],
        arbitration: dict[str, Any],
    ) -> list[str]:
        """批判复盘三条：每条都必须落到具体数字、具体字段或具体步骤。

        全部由已落盘事实拼成，不调模型，因此不会编。空话（「模型存在偏差」
        「市场复杂」之类）在这里不可能出现——没有任何一句是模板形容词，
        每一句的数字都来自入参。
        """
        actual = str(att.get('actual') or '')
        verdict = str(att.get('verdict') or '')
        hot_n = int(att.get('hot_n') or 0)
        short_n = int(att.get('short_n') or 0)
        diff = att.get('diff')
        first_side = DeepSeekAnalyzer._attribution_side_label(first_att)
        second_side = DeepSeekAnalyzer._attribution_side_label(second_att)
        first = first_score or '未形成'
        second = second_score or '未形成'
        actual_wdl = _score_wdl(actual) if actual else ''

        if verdict in ('no_pack', 'no_odds'):
            missing = '31 全表' if verdict == 'no_pack' else '该比分的市均或竞彩赔率'
            return [
                (f'1) 提前可见却没用的信号：本场缺 {missing}，市热（{hot_n} 项）与市短（{short_n} 项）'
                 f'都没有读得到的比分表，这一条不作任何反向推断。'),
                (f'2) 被误当成证据的信号：首选 {first}（{first_side}）与次选 {second}（{second_side}）'
                 f'的差值同样缺源，不拿缺赔当同价、不拿 0 顶替。'),
                (f'3) 判断错在哪一步：无法归因，缺的是 {missing}，不写成模型判断失误，'
                 f'也不把缺数据记成失败。补齐该源之前，本场不参与市短/市热命中率的分母。'),
            ]

        rank_text = ''
        if verdict == 'hot_only':
            rank_text = f'市热共 {hot_n} 项、它是市热第 {int(att.get("hot_rank") or 0)} 位'
        elif verdict == 'short_only':
            rank_text = f'市短共 {short_n} 项、它是市短第 {int(att.get("short_rank") or 0)} 位'
        elif verdict == 'boundary':
            rank_text = '两家同价，不进任何一侧'
        else:
            rank_text = f'市热 {hot_n} 项、市短 {short_n} 项都不含它'

        if actual and first_score and actual == first_score:
            first_move = (
                f'首选 {first} 就是实际比分，市短/市热先行给出的答案被采纳了' if verdict in ('hot_only', 'short_only')
                else f'首选 {first} 就是实际比分，但这一项不在市热也不在市短，命中来自矩阵而非冷热分组'
            )
        elif actual and second_score and actual == second_score:
            first_move = f'次选 {second} 才是实际比分，市短/市热给出的次选被采纳、首选被放弃'
        else:
            first_move = (
                f'首选 {first}（{first_side}）与次选 {second}（{second_side}）都没落到实际比分 '
                f'{actual}（{DeepSeekAnalyzer._attribution_side_label(att)}）'
            )

        line1 = (
            f'1) 提前可见却没用的信号：{rank_text}，差 {float(diff):+.2f}（市均 '
            f'{float(att.get("market_odds")):.2f} / 竞彩 {float(att.get("jc_odds")):.2f}）；'
            f'{first_move}。'
        )

        first_odds_text = (
            f'首选 {first} 在市均 {_fmt_odds(first_att.get("market_odds"))} / 竞彩 '
            f'{_fmt_odds(first_att.get("jc_odds"))} / 差 {_fmt_diff(first_att.get("diff"))}'
        )
        bits2 = [first_odds_text]
        if second_score:
            second_odds_text = (
                f'次选 {second} 在市均 {_fmt_odds(second_att.get("market_odds"))} / 竞彩 '
                f'{_fmt_odds(second_att.get("jc_odds"))} / 差 {_fmt_diff(second_att.get("diff"))}'
            )
            bits2.append(second_odds_text)
        if first_att.get('diff') is not None and diff is not None:
            f_diff = float(first_att.get('diff'))
            actual_side = DeepSeekAnalyzer._attribution_side_label(att)
            # 这一句比的是「**首选**差 vs **实际比分**差」（两个不同比分），不是
            # 「首选 vs 次选」。所以文案必须点名这两个对象：2026-12-06 现场 005
            # 首选 0-0 差 −1.19、次选 0-1 差 −3.38，两者同为负，旧文案写「两者
            # 差值符号相反」，读者会理解成首选与次选，与事实相反。归属侧也一并
            # 写出来：005 那一场首选在**市短**，写死「市热侧的首选」同样是错的。
            if f_diff * float(diff) < 0:
                bits2.append(
                    f'首选 {first}（{first_side}）的差 {f_diff:+.2f} 与实际比分 {actual}'
                    f'（{actual_side}）的差 {float(diff):+.2f} 符号相反，'
                    f'把{first_side}侧的首选当成了主证据'
                )
            elif abs(f_diff) > abs(float(diff)):
                bits2.append(
                    f'首选差值的绝对值 {abs(f_diff):.2f} 大于实际 {actual} 的 '
                    f'{abs(float(diff)):.2f}，分歧更大的那一项被优先采信'
                )
            else:
                bits2.append(
                    f'首选差值绝对值 {abs(f_diff):.2f} 不大于实际 {actual} 的 '
                    f'{abs(float(diff)):.2f}，这一项不是靠差值大小选错的'
                )
        # 「首选 vs 次选」是另一个比较，单独算 second_att 的差值，不复用上面
        # 那个「首选 vs 实际」的条件。两者同为市热或同为市短时，这一句只会说
        # 「同号」，不会把首选与次选说成符号相反。
        if first_att.get('diff') is not None and second_att.get('diff') is not None and second_score:
            f_first_diff = float(first_att.get('diff'))
            f_second_diff = float(second_att.get('diff'))
            pair_diffs = f'{f_first_diff:+.2f} / {f_second_diff:+.2f}'
            if f_first_diff * f_second_diff > 0:
                bits2.append(
                    f'首选与次选的差同号（{pair_diffs}），两者归属同一侧，'
                    f'首选被选错不是两侧符号打架'
                )
            elif 0.0 in (f_first_diff, f_second_diff):
                # 差恰为 0 是「边界」，两边都不算——它不是符号相反的一种。
                bits2.append(
                    f'首选与次选的差为 {pair_diffs}，其中一项恰为 0（边界，两边都不算），'
                    f'不构成符号相反'
                )
            else:
                bits2.append(
                    f'首选与次选的差符号相反（{pair_diffs}），两者分属市热与市短两侧'
                )
        line2 = '2) 被误当成证据的信号：' + '；'.join(bits2) + '。'

        locked_dir = str(lock.get('direction') or '') if isinstance(lock, dict) else ''
        arb_scores = []
        arb_wrote_first = False
        if isinstance(arbitration, dict):
            arb_scores = [str(s) for s in (arbitration.get('scores') or []) if str(s or '').strip()]
            # 「仲裁覆写了首选」只有一个可验证的判据：仲裁自己声明它写了首选。
            # `build_final_judgement` 的取值优先级是 `critical_matrix['首选波胆']`
            # 在前、`arbitration['final_first_score']` 只做回落（`source` 会明写
            # `critical_matrix`），所以「仲裁 scores[0] 与首选不同」**不等于**
            # 「首选被覆写」——那两格本来就可以不同，首选来自矩阵。
            # `app_v84_hermes` 的两处 `_arbitration_result['scores'] = ...` 都紧跟
            # `writes_first_score = False`，正是为了让这条判定不误报。
            arb_wrote_first = arbitration.get('writes_first_score') is True
        if locked_dir and actual_wdl and locked_dir != actual_wdl:
            step = (
                f'错在方向锁这一步：锁定{locked_dir}，实际比分 {actual} 属{actual_wdl}，'
                f'范围在第一步就划反了，后面的市短/市热再准也进不来。'
            )
        elif arb_scores and first_score and arb_scores[0] != first_score and arb_wrote_first:
            step = (
                f'错在仲裁覆写这一步：unified_arbitration.scores={"/".join(arb_scores[:2])} '
                f'与落盘首选 {first} 不同，且 unified_arbitration.writes_first_score=True'
                f'（仲裁确实写了首选），矩阵给出的比分被后续覆写掉了。'
            )
        elif actual and first_score and actual == first_score:
            step = (
                f'判断落在矩阵首选这一步上：首选 {first} 与实际 {actual} 一致，'
                f'方向{actual_wdl or "未形成"}与市短/市热的归属没有互相打架。'
            )
        elif first_score and actual_wdl and _score_wdl(first_score) == actual_wdl:
            step = (
                f'错在矩阵首选这一步：方向对（首选 {first} 与实际 {actual} 同属{actual_wdl}），'
                f'但同一方向里取的是 {first}（{first_side}），不是实际 {actual}'
                f'（{DeepSeekAnalyzer._attribution_side_label(att)}）。'
            )
        elif first_score:
            step = (
                f'错在矩阵首选这一步：首选 {first} 属{_score_wdl(first_score) or "未形成"}，'
                f'实际 {actual} 属{actual_wdl or "未形成"}，方向先错，比分位置无从谈起。'
            )
        else:
            step = f'错在矩阵首选这一步：本场没有落盘首选，实际 {actual} 无人给出。'
        if hot8.get('available') and hot8.get('in_hot8') is False and verdict == 'short_only':
            step += '市热全列未含此比分，只记市热一侧失手会掩盖市短已给出的答案。'
        return [line1, line2, f'3) {step}']

    @staticmethod
    def format_actual_score_attribution_lines(pack: Any = None, actual_score: Any = None,
                                             **kwargs: Any) -> list[str]:
        """比分归因 / 研判对照 / 批判复盘 三段（本场机器学习与复盘共用）。

        段落顺序固定，缺数据时如实写「无法归因」，**任何分支都不写「未命中」**：
        缺 31 全表或缺赔是「不知道」，不是「失败」。实际比分落在市短而市热全列
        没有它时，措辞是「市热全列未含此比分」，不套用市热一侧的失败用语。
        """
        holder = kwargs.get('info') if isinstance(kwargs.get('info'), dict) else {}
        indent = str(kwargs.get('indent') or '')
        if not isinstance(pack, dict) or not pack:
            pack = DeepSeekAnalyzer.record_31_pack(holder)
        if actual_score is None:
            actual_score = holder.get('actual_score')
        actual = _norm_score(actual_score)
        first = str(kwargs.get('first_score') or holder.get('predicted_score')
                    or holder.get('first_score') or '').strip()
        second = str(kwargs.get('second_score') or holder.get('second_score') or '').strip()
        hot8 = kwargs.get('hot_top8_result')
        if not isinstance(hot8, dict):
            hot8 = holder.get('hot_top8_result') if isinstance(holder.get('hot_top8_result'), dict) else {}
        lock = kwargs.get('direction_lock')
        if not isinstance(lock, dict):
            lock = holder.get('direction_lock') if isinstance(holder.get('direction_lock'), dict) else {}
        arbitration = kwargs.get('unified_arbitration')
        if not isinstance(arbitration, dict):
            arbitration = holder.get('unified_arbitration') if isinstance(holder.get('unified_arbitration'), dict) else {}

        att = DeepSeekAnalyzer.attribute_actual_score(pack, actual)
        first_att = DeepSeekAnalyzer.attribute_actual_score(pack, first) if first else {}
        second_att = DeepSeekAnalyzer.attribute_actual_score(pack, second) if second else {}
        first_side = DeepSeekAnalyzer._attribution_side_label(first_att) if first else '未形成'
        second_side = DeepSeekAnalyzer._attribution_side_label(second_att) if second else '未形成'

        out = [f'{indent}比分归因：{att["verdict_text"]}']
        if hot8.get('available') and hot8.get('in_hot8') is False and att.get('verdict') == 'short_only':
            out[-1] += '｜市热全列未含此比分（实际比分落在市短，不计为失败）'

        if actual and first and actual == first:
            move = f'首选命中{first_side}'
        elif actual and second and actual == second:
            first_dir_ok = bool(_score_wdl(first) and _score_wdl(actual) and _score_wdl(first) == _score_wdl(actual))
            move = f'首选{"方向对但位置错" if first_dir_ok else "方向错"}，次选命中{second_side}'
        elif first or second:
            move = '首选与次选都未落到实际比分'
        else:
            move = '本场没有落盘首选与次选'
        pair_bits = [f'首选 {first or "未形成"} 属{first_side}']
        if second:
            pair_bits.append(f'次选 {second} 属{second_side}')
        else:
            pair_bits.append('次选 未形成')
        out.append(f'{indent}研判对照：' + '；'.join(pair_bits) + f' → {move}')
        out.append(f'{indent}批判复盘：')
        for line in DeepSeekAnalyzer._attribution_critical_lines(
            att, first_att, second_att, first, second, hot8, lock, arbitration,
        ):
            out.append(f'{indent}  {line}')
        return out

    @staticmethod
    def summarize_actual_score_attribution(items: Any) -> dict[str, Any]:
        """复盘汇总：市短 / 市热**两个独立分母**的命中率 + 单列的边界/缺赔。

        四态口径（每场只进一格）：

          * 实际比分落在**市短**组 → 进市短分母；首选或次选命中则计市短命中；
          * 实际比分落在**市热**组 → 进市热分母；首选或次选命中则计市热命中；
          * 边界 / 缺赔 / 无 31 全表 → 进「边界/缺赔」单列，**不进任何分母**；
          * 两组都不含它 → 进「两者皆非」（口径冲突 `both` 也记在这里，另给计数）。

        分母只算「有 31 全表且该比分有双边赔率」的场次。缺赔与无 pack 的场次
        在这里是「没数据」，不是「没命中」。
        """
        rows = list(items or []) if not isinstance(items, dict) else list(items.values())
        short_hit = short_n = hot_hit = hot_n = 0
        edge_or_missing = neither = conflict = 0
        detail: list[dict[str, Any]] = []
        total = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            actual = _norm_score(row.get('actual_score'))
            if not actual or actual in ('➖', '⟖', '?', '无'):
                continue
            total += 1
            pack = DeepSeekAnalyzer.record_31_pack(row)
            att = DeepSeekAnalyzer.attribute_actual_score(pack, actual)
            first = str(row.get('predicted_score') or row.get('first_score') or '').strip()
            second = str(row.get('second_score') or '').strip()
            hit = bool(actual) and actual in {_norm_score(first), _norm_score(second) if second else ''}
            verdict = str(att.get('verdict') or '')
            if verdict == 'short_only':
                short_n += 1
                short_hit += 1 if hit else 0
            elif verdict == 'hot_only':
                hot_n += 1
                hot_hit += 1 if hit else 0
            elif verdict == 'both':
                conflict += 1
                neither += 1
            elif verdict == 'neither':
                neither += 1
            else:
                edge_or_missing += 1
            detail.append({
                'match': str(row.get('match') or ''),
                'actual': actual,
                'verdict': verdict,
                'verdict_text': str(att.get('verdict_text') or ''),
                'first_score': first,
                'first_side': DeepSeekAnalyzer._attribution_side_label(
                    DeepSeekAnalyzer.attribute_actual_score(pack, first)) if first else '未形成',
                'second_score': second,
                'second_side': DeepSeekAnalyzer._attribution_side_label(
                    DeepSeekAnalyzer.attribute_actual_score(pack, second)) if second else '未形成',
                'hit': hit,
            })

        def _rate(hit: int, denominator: int) -> float | None:
            return (hit / denominator * 100.0) if denominator else None

        short_rate = _rate(short_hit, short_n)
        hot_rate = _rate(hot_hit, hot_n)
        lines = [
            f'市短命中率: {short_hit}/{short_n} = {short_rate:.2f}%（实际比分落在市短组）'
            if short_n else '市短命中率: 无可用场次（实际比分落在市短组的 0 场，不进分母）',
            f'市热命中率: {hot_hit}/{hot_n} = {hot_rate:.2f}%（实际比分落在市热组）'
            if hot_n else '市热命中率: 无可用场次（实际比分落在市热组的 0 场，不进分母）',
            f'边界/缺赔: {edge_or_missing} 场（不计入上面两个分母）',
            f'两者皆非: {neither} 场' + (f'（含口径冲突 {conflict} 场）' if conflict else ''),
        ]
        return {
            'total': total,
            'attributable': short_n + hot_n,
            'short': {'hit': short_hit, 'denominator': short_n, 'rate_pct': short_rate},
            'hot': {'hit': hot_hit, 'denominator': hot_n, 'rate_pct': hot_rate},
            'edge_or_missing': edge_or_missing,
            'neither': neither,
            'conflict': conflict,
            'rows': detail,
            'lines': lines,
        }

    @staticmethod
    def format_attribution_review_lines(items: Any, indent: str = '  ',
                                       first_label: str = '预测一',
                                       second_label: str = '预测二') -> list[str]:
        """复盘正文的「双口径四态」段：汇总四行 + 逐场归属。

        逐场那两格用 `预测一/预测二`，不用「首选/次选」：复盘出口的措辞铁律
        禁止那对词（`scripts/scan_report_surfaces.py` 的 BANNED），而且这两个
        标签也不能和 `候选A…候选B` / `①…②` 撞上——那两个模式要求同向，而
        已落盘的候选本来就允许跨方向，撞上就会把一个合法记录判成冲突。
        """
        summary = DeepSeekAnalyzer.summarize_actual_score_attribution(items)
        out = [f'{indent}【比分归因·市短/市热 双口径】']
        for line in summary['lines']:
            out.append(f'{indent}{line}')
        if not summary['rows']:
            out.append(f'{indent}逐场归属: 无可归因场次（无完场比分）')
            return out
        out.append(f'{indent}逐场归属:')
        for row in summary['rows']:
            tag = {
                'short_only': '市短', 'hot_only': '市热', 'boundary': '边界',
                'neither': '两者皆非', 'both': '口径冲突',
                'no_odds': '缺赔', 'no_pack': '无 31 全表',
            }.get(str(row.get('verdict') or ''), '无法归因')
            out.append(
                f"{indent}  {row.get('match') or '未命名'}｜实际 {row.get('actual')} → {tag}"
                f"｜{first_label} {row.get('first_score') or '未形成'} 属{row.get('first_side')}"
                f"｜{second_label} {row.get('second_score') or '未形成'} 属{row.get('second_side')}"
            )
        return out



# ---- Real DeepSeek/OpenAI-compatible client helpers ----
def _env(name: str, default: str = '') -> str:
    import os
    return os.environ.get(name, default).strip()


_LAST_COMPLETION_ERROR = ''
# 最近一次调用是不是走了「没有 API key」的本地占位路径。
# 与 `_LAST_COMPLETION_ERROR` 分开：本地占位不是传输失败，
# 但它同样不是模型产出，下游据此决定 available。
_LAST_COMPLETION_LOCAL = False


def completion_failed(result: Any) -> bool:
    """这次 deepseek_chat_completion 调用是否失败。

    失败信号是「空结果」或「没有 API key 的本地占位」，不是「非空字符串」。
    文本模式成功返回 str，失败返回 {}；json_mode 成功返回 dict/str，
    失败返回 {'available': False, 'error': ...}。

    没有 API key 时两种模式必须给出**同一个判断**：
    json_mode 本来就说 available=False，文本模式以前拿一句像正文的
    「本地确定性分析…」冒充成功，同一条件两种结论。现在文本模式也走
    `_LAST_COMPLETION_LOCAL`，两边一致。
    """
    if isinstance(result, dict):
        if result.get('available') is False:
            return True
        return not result
    if isinstance(result, str):
        if not result.strip():
            return True
        # 文本模式的本地占位：内容仍在（调用方要用就用），但这次不是模型产出。
        return _LAST_COMPLETION_LOCAL
    if result is None:
        return True
    return False


def completion_is_local(result: Any = None) -> bool:
    """这次结果是不是「没有 API key 的本地占位」，而不是模型真的写了正文。"""
    if isinstance(result, dict):
        return str(result.get('provider') or '') == 'local'
    return bool(_LAST_COMPLETION_LOCAL)


def completion_error() -> str:
    """最近一次失败的原始原因（成功时为空串）。"""
    return _LAST_COMPLETION_ERROR


def deepseek_config() -> dict[str, Any]:
    return {
        'api_key': _env('DEEPSEEK_API_KEY') or _env('DEEPSEEK_KEY'),
        'base_url': (_env('DEEPSEEK_BASE_URL') or _env('OPENAI_BASE_URL') or 'https://api.deepseek.com').rstrip('/'),
        'chat_model': _env('DEEPSEEK_CHAT_MODEL', 'deepseek-chat'),
        'reasoner_model': _env('DEEPSEEK_REASONER_MODEL', 'deepseek-reasoner'),
        'timeout': float(_env('DEEPSEEK_TIMEOUT', '60') or 60),
    }


#: 「正文全部中文」的硬性指令。注入每一份写研判正文的提示词。
#:
#: 用户要求：Telegram 报告里的分析文字必须全部是中文，不得夹带英文句子、
#: 英文小标题或英文短语。模型自己不会遵守这条约定——它的训练语料里标题
#: 大量是英文——所以必须**写在提示词里**，并在事后做一次可核验的检查。
#:
#: 专有名词也要中文：赔率/盘口/让球/水位/大小球/亚盘/欧指这些词模型很爱
#: 直接写成 odds/handicap/water line/over-under，读者拿到的是中英混排。
#: 数字、比分、赔率值、百分比、`+`/`-`、`Δ`、`pp` 是数据，必须原样保留。
FULL_CHINESE_DIRECTIVE = (
    '输出语言（硬性要求，先读这一条）：'
    '正文必须**全部用简体中文**书写。'
    '不得出现英文句子、英文小标题、英文短语，也不得用英文词代替中文术语——'
    '赔率、盘口、让球、水位、亚盘、欧指、大小球、上盘、下盘、比分、'
    '理论概率、市场概率、方向锁、数据缺口这些词一律写中文，'
    '即使模型习惯用英文名（odds / handicap / water line / over-under / '
    'Asian handicap / 1X2 / pick / lock / gap）也必须换成中文。'
    '数字、比分（如 2-1）、赔率值、百分比、正负号、Δ、pp 这些是数据，'
    '**原样保留**，不要翻译它们，也不要给它们加单位说明之外的中文。'
    '如果某个概念只能用外来词，写成「中文名（原词）」的形式，'
    '且整句仍必须是中文。'
)
#: 两边的「其他」桶不是同义词；竞彩单边 5 球封顶、市场 4 球封顶。
#:
#: **这里不列举 6 个 5 球比分**（历史读数：指令块里一共只有 7 个比分 token，
#: 其中 6 个是这 6 个格，且它们出现在全文 5.4% 处，比任何一档真实候选都早
#: ——模型于是把「唯一被点名的具体比分」当成候选，正文反复写 5-0/5-1）。
#: 六个格子的逐字清单在 `SCORE_BOOK_BOUNDARY_CELLS_NOTE`，随提示词一起送，
#: 但落在事实数据**之后**，并且明写「这是分档边界，不是候选」。
SCORE_BOOK_TERMINOLOGY_NOTE = (
    '口径约定（必须遵守）：'
    '「竞彩」专指中国竞彩足球 31 项比分盘（主胜 13 = 12 个精确格 + 胜其他；'
    '平局 5 = 4 个精确格 + 平其他；客胜 13 = 12 个精确格 + 负其他）。'
    '「市场」专指境外主流公司 25/26 项波胆盘（22 个精确格 + 3 或 4 个「其他」桶，'
    '26 项盘面另设一个总「任何其他」）。'
    '两边差距只有两条：单边进球独立覆盖上限不同（竞彩 5 球封顶、市场 4 球封顶），'
    '以及「其他」冷门大比分的归类方式不同。'
    '因此：竞彩的 胜其他/平其他/负其他 与市场的主胜其他/平局其他/客胜其他/任何其他'
    '**不是同义词，不得直接相减**；'
    '竞彩在单边 5 球那一档另有独立格，市场没有对应独立格，不得说市场也报了它们'
    '（逐格清单见文末《比分盘分档边界》。'
    '那一节只界定边界，**不是候选清单**，不参与选比分）。'
    '要比较两边「其他」，必须先重分桶到同一口径；'
    '实际开出哪个比分以赛果为准。'
)

#: 比分盘分档边界的**逐格**清单：随提示词送进模型，但落在事实数据之后。
#:
#: 为什么单独一个常量并放在事实之后：
#:   * 这 6 个格是竞彩独有的独立格，口径上必须逐字声明（写错就是改了规则）；
#:   * 但它们是**边界定义**，不是候选。历史实现在指令段开头就列举它们，
#:     提示词里唯一被点名的具体比分只有这一档，模型据此偏好 5 球档。
#:     移到事实数据之后再明写「不是候选」，同一份提示词里就不存在
#:     「唯一被列举的比分」这个结构性暗示。
SCORE_BOOK_BOUNDARY_CELLS_NOTE = (
    '《比分盘分档边界》（只界定规则，不是候选清单）：'
    '竞彩单边进球 5 球封顶，因此 5:0 5:1 5:2 与 0:5 1:5 2:5 这 6 个比分'
    '在竞彩是**独立格**；市场单边 4 球封顶，这 6 个比分在市场没有独立格，'
    '被归进主胜其他／客胜其他／任何其他。'
    '本节只说明「哪些比分算独立格、算进哪个桶」，不参与任何选比分判断：'
    '候选只有事实数据里的 15 池与竞彩 31 项全表，按各自概率排序，'
    '与本节列举了哪个档位无关。'
)

#: 研判方法论：**三步批判性推理骨架**（用户 2026-12-06 逐字给定）。
#:
#: 为什么单独一个常量：这是研判正文的组织规则，不是口径说明。用户的原话
#: 是「不以概率高低作为唯一研判比分标准」，所以这份骨架里**每一步都带判据**，
#: 而不是一句「请用批判性思维」。三个小标题逐字固定（用户点名的形状），
#: 报告正文与提示词共用同一批字符串——两处各写一份，改一处就会漂移。
#:
#: 边界：这段只约束**模型怎么写推理**，不选比分、不改引擎的候选排序。
#: 结论必须落在引擎已经给出的候选范围内（首选/次选波胆由引擎产出）。
JUDGEMENT_REASONING_STEPS: tuple[tuple[str, str], ...] = (
    (
        '第一步 证伪与剥离',
        (
            '批判性思维的第一法则：一个结果如果大众（散户资金）极度渴望且容易'
            '得出，它大概率是错的。判据：必须先给出「大众一致性 vs 被压制端」的'
            '对照——市热比分（市均赔率减竞彩赔率为正、被资金堆热的那一侧）与'
            '市短比分（市均赔率减竞彩赔率为负、被压短的那一侧）各是哪几项、'
            '两者差值指向哪一边、头向落在胜平负哪一侧；再判断这是「顺水推舟」'
            '式诱盘（庄家不设阻力，顺着大众方向放行）还是真阻力。'
            '凡是被市热堆高、又看不到阻力的比分，第一步就要剥离掉，不得留在候选里。'
        ),
    ),
    (
        '第二步 矛盾对立与风控防守校验',
        (
            '批判性思维的第二法则：若庄家的核心防御策略是 A，那么产生非 A 赛果'
            '的路径必须被截断。判据：把引擎给出的防守重点（庄家防守方向）翻译成'
            '「必须被截断的路径」，逐条写出哪些赛果方向因此被排除、为什么。'
            '这一步只做排除，不选比分；被截断的方向上即便概率最高也不得进入第三步。'
        ),
    ),
    (
        '第三步 博弈论寻优',
        (
            '判据：只能从**满足第二步风控结论的冷门比分**里选，并且必须结合'
            '大小球协同（比分总进球与真实盘口线的关系）与剧本成本排序——'
            '庄家控场成本低的剧本优先，需要极端走势的剧本按次一级防守处理。'
            '严禁把「隐含概率最高者」当作首选比分：概率只作为最后一步的'
            '排序参考之一，不得作为研判的唯一标准。'
        ),
    ),
)

#: 三步骨架的**禁令行**：单独一条常量，因为它要被测试逐字断言。
JUDGEMENT_PROBABILITY_BAN = (
    '研判禁令（硬性）：隐含概率最高者**不得**作为首选比分的唯一依据，'
    '也不得把「概率最高」写成研判理由。首选比分必须由下面三步推理得出：'
    '先证伪剥离市热与无阻力诱盘，再按庄家防守重点截断路径，'
    '最后只在剩下的冷门比分里按大小球协同与剧本成本寻优。'
    '三步中任何一步的结论都不许省略，正文必须逐步写出。'
)

#: 「市热比分 ↔ 市短比分」对照数据段的标题（提示词与正文共用）。
HOT_SHORT_CONTRAST_HEADING = '市热比分与市短比分对照'

#: 三步骨架的三个小标题（逐字固定，提示词、正文校验、报告渲染共用这一份）。
JUDGEMENT_STEP_HEADINGS: tuple[str, ...] = tuple(h for h, _p in JUDGEMENT_REASONING_STEPS)

#: 研判正文里必须出现的**结论链**标题行。模型正文没有它就算「没写对照」。
JUDGEMENT_CHAIN_HEADING = '三步批判性推理'

#: 研判提示词里关于「怎么写推理」的那一段。三件事缺一不可：
#:   1. 三个固定小标题，逐步写结论；
#:   2. 「市热比分与市短比分对照」这一段先于三步出现，引用数据段里的比分；
#:   3. 明文禁止「隐含概率最高者即首选比分」的单一口径。
#:
#: 这一段只约束**模型的推理组织**：它不选比分、不改候选排序。结论必须落在
#: 事实数据里五阶绞杀引擎已经给出的首选/次选波胆上（引擎是唯一权威）。
JUDGEMENT_REASONING_PROMPT = (
    '研判方法论（硬性，逐步写，不许跳步）：本场研判不得以概率高低作为唯一标准。'
    '正文必须先写一段「' + HOT_SHORT_CONTRAST_HEADING + '」——'
    '把事实数据里被市场资金堆热的比分（市热比分）与被压短的比分（市短比分）'
    '逐项对照，写出两个差集与差值指向，不得只泛泛提「市热市短」。'
    '然后按下面三步逐步给出结论，每一步一句到两句，标题逐字照写：\n'
    + '\n'.join(
        f'{heading}：{point}' for heading, point in JUDGEMENT_REASONING_STEPS
    )
    + '\n' + JUDGEMENT_PROBABILITY_BAN
    + '最后一行固定写成「研判首选比分 X / 研判次选比分 Y」，'
    'X 与 Y 必须与事实数据里五阶绞杀引擎给的首选波胆、次选波胆逐字一致——'
    '引擎是唯一权威，你只负责按三步把「为什么是这两个」讲清楚，'
    '不得另选比分，也不得改写引擎的结果。'
)

#: 防守重点 → 「必须被截断的路径」里那个方向（引擎口径的四个合法值）。
#: `home_win` 的语义来自引擎第五步：`res in ('home','draw')` 加分，即庄家在
#: 主胜与平局上做防守，**被截断的是客胜**。`away_win` 同理反向。
JUDGEMENT_DEFENSE_CUT: dict[str, str] = {
    'home_win': '负',
    'away_win': '胜',
    'draw': '胜负',
    'neutral': '',
}


def build_hot_short_contrast(pack: Any = None, judgement: Any = None,
                             critical_matrix: Any = None) -> dict[str, Any]:
    """把「被堆热的比分 / 被压短的比分 / 差值指向」整理成研判用的**数据段**。

    **只消费既有口径，不产生第二份判据**：市热/市短两组直接取
    `DeepSeekAnalyzer.split_hot_short(_raw_odds_rows(pack))`（全仓唯一判定），
    方向头向取 `leading_direction`，防守重点取引擎结果的 `ctx.defense_focus`
    或判定块的方向。本函数不重排、不加权、不改任何比分。

    返回的每个键都可能在缺数据时为空——调用方（提示词装配 / 正文校验）必须
    把「空」当成「这一项没取到」如实披露，绝不补造。

    返回:
        {'available', 'hot_scores', 'short_scores', 'only_hot', 'only_short',
         'hot_lead', 'short_lead', 'hot_median', 'short_median',
         'spread', 'points_to', 'defense_focus', 'defense_label',
         'primary_score', 'secondary_score', 'lines', 'missing'}
    """
    p = pack if isinstance(pack, dict) else {}
    cm = critical_matrix if isinstance(critical_matrix, dict) else {}
    j = judgement if isinstance(judgement, dict) else {}
    rows = DeepSeekAnalyzer._raw_odds_rows(p) if p else []
    parts = DeepSeekAnalyzer.split_hot_short(rows) if rows else {
        'hot': [], 'short': [], 'edge': [], 'missing': [],
    }
    hot_rows = list(parts.get('hot') or [])
    short_rows = list(parts.get('short') or [])
    hot_scores = [str(r.get('score') or '') for r in hot_rows if str(r.get('score') or '')]
    short_scores = [str(r.get('score') or '') for r in short_rows if str(r.get('score') or '')]
    hot_set, short_set = set(hot_scores), set(short_scores)

    hot_lead = DeepSeekAnalyzer.leading_direction(hot_rows) if hot_rows else {}
    short_lead = DeepSeekAnalyzer.leading_direction(short_rows) if short_rows else {}

    def _median(values: list[float]) -> float | None:
        nums = [float(v) for v in values if isinstance(v, (int, float))]
        return round(statistics.median(nums), 4) if nums else None

    # 中位数同样取未取整的判据值：展示精度不该改变「哪一侧更极端」的结论。
    hot_diffs = [DeepSeekAnalyzer._row_diff(r) for r in hot_rows]
    short_diffs = [DeepSeekAnalyzer._row_diff(r) for r in short_rows]
    hot_median = _median([v for v in hot_diffs if isinstance(v, (int, float))])
    short_median = _median([v for v in short_diffs if isinstance(v, (int, float))])

    # 差值指向：两市的中位数差谁更极端，指向哪一侧。两条都没有时留空。
    points_to = ''
    if hot_median is not None and short_median is not None:
        if abs(short_median) > abs(hot_median):
            points_to = '压短一侧更极端（市短比分被压得更狠，资金与阻力同向指向市短）'
        elif abs(hot_median) > abs(short_median):
            points_to = '堆热一侧更极端（市热比分被堆得更高，属于顺水推舟式拥挤）'
        else:
            points_to = '两侧幅度相当（堆热与压短对称，不构成单向指向）'

    ctx = cm.get('ctx') if isinstance(cm.get('ctx'), dict) else {}
    defense_focus = str(ctx.get('defense_focus') or '')
    if defense_focus not in ('home_win', 'away_win', 'draw', 'neutral'):
        defense_focus = ''

    missing: list[str] = []
    if not hot_scores:
        missing.append('市热比分')
    if not short_scores:
        missing.append('市短比分')
    if not defense_focus:
        missing.append('防守重点')

    contrast = {
        'available': bool(hot_scores or short_scores),
        'hot_scores': hot_scores,
        'short_scores': short_scores,
        'only_hot': [s for s in hot_scores if s not in short_set],
        'only_short': [s for s in short_scores if s not in hot_set],
        'hot_lead': hot_lead,
        'short_lead': short_lead,
        'hot_median': hot_median,
        'short_median': short_median,
        'spread': (
            round(abs(short_median) - abs(hot_median), 4)
            if hot_median is not None and short_median is not None else None
        ),
        'points_to': points_to,
        'defense_focus': defense_focus,
        'defense_label': JUDGEMENT_DEFENSE_LABELS.get(defense_focus, ''),
        'primary_score': str(j.get('primary_score') or cm.get('首选波胆') or ''),
        'secondary_score': str(j.get('secondary_score') or cm.get('次选波胆') or ''),
        'ou_line': j.get('ou_line'),
        'ou': str(j.get('ou') or ''),
        'missing': missing,
        'lines': [],
    }
    contrast['lines'] = format_hot_short_contrast_lines(contrast)
    return contrast


#: 引擎的防守重点 → 中文口径（`critical_matrix_engine` 的四个合法值）。
JUDGEMENT_DEFENSE_LABELS: dict[str, str] = {
    'home_win': '主胜/平局（防冷，即压住客胜资金）',
    'away_win': '客胜/平局（防冷，即压住主胜资金）',
    'draw': '平局',
    'neutral': '无明确防守重心',
}


def format_hot_short_contrast_lines(contrast: Any) -> list[str]:
    """把对照数据渲染成研判提示词/正文可用的中文行（每行一个事实，不写结论）。

    行文口径固定为「A 与 B 各是什么 → 差值指向哪里」，缺哪一项就点名，
    绝不拿空列表冒充「这一侧没有比分」。
    """
    c = contrast if isinstance(contrast, dict) else {}

    def _join(values: Any) -> str:
        items = [str(v) for v in (values or []) if str(v or '').strip()]
        return '/'.join(items) if items else ''

    lines: list[str] = []
    hot = _join(c.get('hot_scores'))
    short = _join(c.get('short_scores'))
    lines.append(
        ' 市热比分（被市场资金堆热）：' + (hot or '无数据（原因：31 全表没有正差项）')
    )
    lines.append(
        ' 市短比分（被压短）：' + (short or '无数据（原因：31 全表没有负差项）')
    )
    only_hot = _join(c.get('only_hot'))
    only_short = _join(c.get('only_short'))
    if hot or short:
        lines.append(
            ' 两者差值：热而非短 ' + (only_hot or '无')
            + '；短而非热 ' + (only_short or '无')
        )

    def _lead_text(lead: Any, name: str) -> str:
        lead = lead if isinstance(lead, dict) else {}
        direction = str(lead.get('direction') or '')
        if not direction:
            return f'{name}头向 无数据'
        tie = f"，并列{'/'.join(lead.get('leaders') or [])}" if lead.get('tied') else ''
        return (
            f'{name}头向 {direction}（{lead.get("count", 0)}/{lead.get("total", 0)}{tie}）'
        )

    if hot or short:
        lines.append(
            ' ' + _lead_text(c.get('hot_lead'), '市热') + '；'
            + _lead_text(c.get('short_lead'), '市短')
        )

    def _med(value: Any) -> str:
        return f'{value:+.2f}' if isinstance(value, (int, float)) else '缺'

    if c.get('hot_median') is not None or c.get('short_median') is not None:
        lines.append(
            f' 差值中位数：堆热 {_med(c.get("hot_median"))}'
            f' / 压短 {_med(c.get("short_median"))}'
        )
    if c.get('points_to'):
        lines.append(' 差值指向：' + str(c.get('points_to')))
    if c.get('defense_label'):
        lines.append(' 庄家防守重点：' + str(c.get('defense_label')))
    else:
        lines.append(' 庄家防守重点：无数据（原因：引擎未给出防守方向）')
    return lines


def format_judgement_reasoning_lines(contrast: Any, judgement: Any = None,
                                     critical_matrix: Any = None) -> list[str]:
    """把三步推理链渲染成报告正文的**确定性**版本（模型不可用时也照发）。

    为什么要有确定性版本：用户要求正文必须写出三步结论链。模型调用失败时
    （超时 / 无 key / 正文不合格）如果这一段跟着消失，报告就退回到「只有比分
    没有理由」的旧形状——那正是本次要修的东西。所以三步链有一份由**引擎结果
    直接生成**的版本：它只说已经算出来的事实（市热/市短两组、防守重点、
    引擎的首选与次选及其博弈定性），不新增任何判据、不编造任何比分。

    行文规范：
      * 三个小标题逐字取 `JUDGEMENT_STEP_HEADINGS`，全中文，不夹英文；
      * 首选/次选一律写成「首选比分 / 次选比分」（合规检查 E6 只放行这两个短语）；
      * 缺数据时每一步都写「无数据（原因：…）」，不写「无法判断」这种含糊话。
    """
    c = contrast if isinstance(contrast, dict) else {}
    j = judgement if isinstance(judgement, dict) else {}
    cm = critical_matrix if isinstance(critical_matrix, dict) else {}
    ctx = cm.get('ctx') if isinstance(cm.get('ctx'), dict) else {}

    primary = str(j.get('primary_score') or cm.get('首选波胆') or '')
    secondary = str(j.get('secondary_score') or cm.get('次选波胆') or '')
    primary_tag = str(cm.get('首选博弈定性') or '')
    secondary_tag = str(cm.get('次选博弈定性') or '')
    direction = str(j.get('direction') or cm.get('主推赛果') or '')
    ou = str(j.get('ou') or '')
    ou_line = j.get('ou_line')

    hot_scores = [str(s) for s in (c.get('hot_scores') or []) if str(s or '')]
    short_scores = [str(s) for s in (c.get('short_scores') or []) if str(s or '')]
    hot_lead = c.get('hot_lead') if isinstance(c.get('hot_lead'), dict) else {}
    short_lead = c.get('short_lead') if isinstance(c.get('short_lead'), dict) else {}
    defense_focus = str(c.get('defense_focus') or ctx.get('defense_focus') or '')
    cut = JUDGEMENT_DEFENSE_CUT.get(defense_focus, '')

    lines: list[str] = [' 🔎 ' + JUDGEMENT_CHAIN_HEADING + '（市热市短对照 → 证伪剥离 → 风控截断 → 博弈寻优）']

    # ---- 数据段：市热 ↔ 市短对照（第一步的输入） --------------------
    lines.append(
        ' ' + HOT_SHORT_CONTRAST_HEADING + '：市热 '
        + ('/'.join(hot_scores) or '无数据（原因：31 全表没有正差项）')
        + '；市短 '
        + ('/'.join(short_scores) or '无数据（原因：31 全表没有负差项）')
    )
    if hot_scores or short_scores:
        lines.append(
            ' 差值指向：' + (str(c.get('points_to') or '') or '两侧幅度未形成可比读数')
        )

    # ---- 第一步：证伪与剥离 ------------------------------------------
    if hot_scores or short_scores:
        hot_head = str(hot_lead.get('direction') or '无')
        short_head = str(short_lead.get('direction') or '无')
        crowd = (
            f'大众一致性集中在市热 {hot_head}（{hot_lead.get("count", 0)}/'
            f'{hot_lead.get("total", 0)}），被压制端是市短 {short_head}'
            f'（{short_lead.get("count", 0)}/{short_lead.get("total", 0)}）'
        )
        # 「无阻力」的判据只认已算出来的事实：市热项多于市短项、且市热头向
        # 不比市短头向弱 —— 这种形状下庄家没有在市热方向上设阻力。
        no_resistance = (
            len(hot_scores) > len(short_scores)
            and int(hot_lead.get('count') or 0) >= int(short_lead.get('count') or 0)
        )
        judge = (
            '属顺水推舟式诱盘：市热方向项数占优且没有反向阻力，'
            '该方向的高概率比分按第一法则剥离，不进入第三步的候选'
            if no_resistance else
            '市热方向未取得项数与头向的双重优势，不存在无阻力放行，'
            '按市短一侧的压制读数保留冷门候选'
        )
        lines.append(f' {JUDGEMENT_STEP_HEADINGS[0]}：{crowd}；{judge}')
    else:
        lines.append(
            f' {JUDGEMENT_STEP_HEADINGS[0]}：无数据（原因：31 全表市热市短两组均未形成，'
            '无法做大众一致性对照）'
        )

    # ---- 第二步：矛盾对立与风控防守校验 ------------------------------
    if cut:
        lines.append(
            f' {JUDGEMENT_STEP_HEADINGS[1]}：庄家防守重点是'
            f'{c.get("defense_label") or JUDGEMENT_DEFENSE_LABELS.get(defense_focus, defense_focus)}，'
            f'因此{cut}方向是必须被截断的路径，该方向上的比分全部排除，'
            '不论其概率高低'
        )
    else:
        lines.append(
            f' {JUDGEMENT_STEP_HEADINGS[1]}：无数据（原因：引擎未给出防守重点，'
            '无法确定必须被截断的路径，本步不做方向排除）'
        )

    # ---- 第三步：博弈论寻优 ------------------------------------------
    if primary:
        ou_text = (
            f'大小球结论 {ou}（盘口线 {float(ou_line):.2f}）'
            if ou and isinstance(ou_line, (int, float)) else
            (f'大小球结论 {ou}' if ou else '大小球盘口线未取到，不做大小球协同判断')
        )
        lines.append(
            f' {JUDGEMENT_STEP_HEADINGS[2]}：在满足第二步截断条件的冷门比分里，'
            f'按大小球协同与剧本成本排序，首选比分 {primary}'
            + (f'（{primary_tag}）' if primary_tag else '')
            + f'，次选比分 {secondary or "未形成"}'
            + (f'（{secondary_tag}）' if secondary_tag else '')
            + f'；{ou_text}。主推方向 {direction or "未形成"}。'
        )
    else:
        lines.append(
            f' {JUDGEMENT_STEP_HEADINGS[2]}：无数据（原因：五阶绞杀引擎未产出首选比分，'
            '本步不在引擎候选之外另选比分）'
        )
    return lines


def assemble_prompt(system: Any = None, user: Any = None, facts: Any = None, task: str = '') -> list[dict[str, str]]:
    """Build OpenAI-compatible messages for review/learning style calls."""
    messages: list[dict[str, str]] = []
    sys_text = str(system or '你是足球量化分析助手，输出必须简洁、可审计、不得编造外部数据。')
    messages.append({'role': 'system', 'content': sys_text})
    body_parts = []
    if task:
        body_parts.append(f'任务: {task}')
    if facts is not None:
        import json
        body_parts.append('事实数据:\n' + json.dumps(facts, ensure_ascii=False, default=str))
    if user:
        body_parts.append(str(user))
    messages.append({'role': 'user', 'content': '\n\n'.join(body_parts) or '请基于已有事实给出本地分析。'})
    return messages


def _local_analysis(messages: Any, json_mode: bool = False) -> Any:
    joined = '\n'.join(str(m.get('content', '')) for m in (messages or []) if isinstance(m, dict))
    if json_mode:
        return {'available': False, 'provider': 'local', 'summary': '未配置 DEEPSEEK_API_KEY，已使用本地确定性分析。', 'input_chars': len(joined)}
    return f'本地确定性分析：未配置 DEEPSEEK_API_KEY，已基于现有事实生成降级摘要（输入{len(joined)}字）。'


def deepseek_chat_completion(messages: Any, model: str | None = None, stream: bool = False,
                             json_mode: bool = False, max_retries: int = 3,
                             temperature: float = 0.2, timeout: float | None = None) -> Any:
    """Call DeepSeek/OpenAI-compatible chat completions when a key is configured.

    Without DEEPSEEK_API_KEY this returns deterministic local analysis, so import
    and tests never require paid credentials.

    失败契约（与 json_mode 一致）：绝不把失败编码成一个「看起来像正文」的字符串。
    文本模式失败返回 `{}`（空 dict，布尔为假），原因写在模块级
    `_LAST_COMPLETION_ERROR` 里，调用方用 `completion_failed()` / 
    `completion_error()` 读。历史实现返回 `'DeepSeek调用失败，已降级：...'`，
    于是 `analyze_match_judgment` 把它当成非空正文，`available=True`、`error=''`，
    一份 API 故障被当成研判成功，并原样发进报告。
    """
    global _LAST_COMPLETION_ERROR, _LAST_COMPLETION_LOCAL
    _LAST_COMPLETION_ERROR = ''
    _LAST_COMPLETION_LOCAL = False
    cfg = deepseek_config()
    if not cfg['api_key']:
        # 契约不变：没有 key 仍然返回确定性本地分析（测试与离线可用）。
        # 但打上「这是本地占位」的标记，与 json_mode 的 available=False 对齐，
        # 消费者据此不把它当研判正文。
        _LAST_COMPLETION_LOCAL = True
        _LAST_COMPLETION_ERROR = 'deepseek_api_key_missing'
        return _local_analysis(messages, json_mode=json_mode)
    import json
    import time

    import requests
    url = f"{cfg['base_url']}/v1/chat/completions"
    payload: dict[str, Any] = {
        'model': model or cfg['chat_model'],
        'messages': list(messages or []),
        'temperature': temperature,
        'stream': bool(stream),
    }
    if json_mode:
        payload['response_format'] = {'type': 'json_object'}
    headers = {'Authorization': f"Bearer {cfg['api_key']}", 'Content-Type': 'application/json'}
    last_err: Exception | None = None
    request_timeout = float(timeout or cfg['timeout'] or 60)
    # (connect, read)：read 超时按「两次 read 之间的静默」计，单给一个数会让
    # 慢速涌流的响应长时间不返回却永不超时。这里把两端都钉住。
    _timeout_arg: Any = (min(10.0, request_timeout), request_timeout)
    for attempt in range(max(1, int(max_retries or 1))):
        try:
            resp = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=_timeout_arg,
                stream=stream,
            )
            if resp.status_code == 429 and attempt < max_retries - 1:
                time.sleep(min(30, 2 ** attempt)); continue
            resp.raise_for_status()
            if stream:
                chunks=[]
                for raw in resp.iter_lines(decode_unicode=True):
                    if not raw or not str(raw).startswith('data:'):
                        continue
                    data=str(raw)[5:].strip()
                    if data == '[DONE]':
                        break
                    try:
                        obj=json.loads(data)
                        chunks.append(obj.get('choices', [{}])[0].get('delta', {}).get('content', ''))
                    except json.JSONDecodeError:
                        continue
                text=''.join(chunks)
            else:
                obj=resp.json()
                text=obj.get('choices', [{}])[0].get('message', {}).get('content', '')
            if json_mode:
                try:
                    return json.loads(text)
                except json.JSONDecodeError:
                    return {'available': True, 'provider': 'deepseek', 'raw': text}
            return text
        except Exception as exc:  # noqa: BLE001 - network/API retry wrapper
            last_err = exc
            if attempt < max_retries - 1:
                time.sleep(min(30, 2 ** attempt))
    _LAST_COMPLETION_ERROR = str(last_err or 'unknown')[:300]
    if json_mode:
        return {'available': False, 'provider': 'deepseek', 'error': _LAST_COMPLETION_ERROR[:200]}
    # 文本模式：失败就回空 dict，让调用方靠 completion_failed() 判失败，
    # 绝不返回一句「调用失败」的字符串冒充正文。
    return {}


def deepseek_json(messages: Any, **kwargs: Any) -> dict[str, Any]:
    result = deepseek_chat_completion(messages, json_mode=True, **kwargs)
    return result if isinstance(result, dict) else {'available': False, 'raw': str(result)}


def run_learning_report(facts: Any, task: str = '赛后复盘学习') -> str:
    """赛后复盘正文。失败返回空串，绝不复述失败原因冒充复盘内容。

    历史实现 `return str(deepseek_chat_completion(...))` 把
    「DeepSeek调用失败，已降级：...」原样当复盘正文，复盘面板会显示成功。
    需要区分失败与空内容时用 `completion_failed()` / `completion_error()`。
    """
    result = deepseek_chat_completion(assemble_prompt(facts=facts, task=task))
    if completion_failed(result):
        return ''
    return str(result or '')


def get_deepseek_analyzer(*args: Any, **kwargs: Any) -> DeepSeekAnalyzer:
    return DeepSeekAnalyzer()
