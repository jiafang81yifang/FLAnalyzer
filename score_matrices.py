"""Exact-score matrix: the 31 scores, plus the three-channel |Δ| summary.

用户 2026-11-29 要求关闭 TG 报告里的「15 战术池矩阵」段，并把数据层一并删除：
「战术池」是 31 项全集的固定 15 桶聚合，它唯一的用途就是那一张表，报告下线后
没有任何用户可见的消费点（TG 渲染、Markdown 渲染、CLI 都不再输出它）。因此
``TacticalPoolRow`` / ``build_tactical_pools`` / ``TACTICAL_POOL_DEFINITIONS`` /
``matrix_tactical_pools`` 全部删除，不留「以后可能用」的死代码。

用户 2026-12-06 要求关闭 TG 报告里的「最低前 8 均差矩阵」段，同样整段删除、
不留开关：这张表只列出 |Δ| 最小的 8 个比分，而 31 项表已经把每个比分的有符号
Δ 全部印出来了，它没有携带任何新信息。数据层按「战术池」那次的同一判据下线：
``Top8DeltaRow`` / ``top_8_min_abs_delta`` / ``_top8_sort_key`` / 构建段一并删除。
摘要段仍要的「第 1/第 2 名比值」改为直接对 ``priced_rows`` 排序后取前两名，
不再经 Top-8 表：``rank1_rank2_ratio`` / ``is_even_match`` / ``channel_summary``
全部保留在原处，摘要段一行不少。

Markdown 侧同步下线这一节：它与 TG 是同一份「比分矩阵」报告的两种渲染，
只删一边会让桌面看到一个 TG 已经不存在的小节（「15 战术池」那次也是两边一起下线）。

用户 2026-12-06 又要求关闭 TG 报告里剩下的这一整段 ``🎯【比分矩阵】``
（31 项网格 + 三向 |Δ| 摘要），这次**只摘装配、不删本体**：``score_matrices``
仍是 31 项市均/竞彩/Δ 与三向均差的唯一渲染出口，``market_guardrails`` 的护栏 2
集成、``scripts/runtime_module_self_check.py`` 与十余份测试都直调
``build_score_matrices`` / ``format_matrices_telegram`` /
``format_matrices_markdown`` / ``format_matrices_tg_messages`` 核对数字与版式，
连函数一起删会把那些守卫一并废掉（判据与 ``format_market_vs_jingcai_odds_tg_lines``
相同：口径唯一出口，摘挂载、留本体）。装配侧的两个入口
（``build_deepseek_only_tg_sections`` 与该段在 ``app_v84_hermes`` 里的调用）都已删除，
报告里不再出现这一节；本模块的所有渲染函数因此**当前没有报告侧调用点**。

``THIRTY_ONE_SCORES`` / ``CANONICAL_PIPELINE_ORDER`` / ``PIPELINE_POSITION``
三者关系见各自 docstring。
"""
from __future__ import annotations

import math
import statistics
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from blade_deepseek_pipeline import assert_grid_aligned, build_grid_lines


class MatrixIntegrityError(ValueError):
    """31 比分矩阵与三向 |Δ| 摘要构建时因缺失/非法数据抛出的熔断异常。"""


# 标准 31 个精确比分全集（顺序与竞彩/澳客 31 项保持一致，用户指定，勿改）。
THIRTY_ONE_SCORES: tuple[str, ...] = (
    # 主胜 13 项
    "1-0", "2-0", "2-1", "3-0", "3-1", "3-2",
    "4-0", "4-1", "4-2", "5-0", "5-1", "5-2", "胜其它",
    # 平局 5 项
    "0-0", "1-1", "2-2", "3-3", "平其它",
    # 客胜 13 项
    "0-1", "0-2", "1-2", "0-3", "1-3", "2-3",
    "0-4", "1-4", "2-4", "0-5", "1-5", "2-5", "负其它",
)

# 仓库既有规范顺序（blade_deepseek_pipeline.JCZQ_ALL_OPTIONS）：
# 12 主胜 + 4 平局 + 12 客胜 + ['胜其它','平其它','负其它']。
# 与 THIRTY_ONE_SCORES 集合相同、顺序不同（首个分歧在 idx 12：
# 本模块 '胜其它' vs 流水线 '0-0'）。两者**不可**按下标 zip，必须按比分名映射；
# PIPELINE_POSITION 给出 score -> 流水线下标，专门用来避免错位。
CANONICAL_PIPELINE_ORDER: tuple[str, ...] = (
    "1-0", "2-0", "2-1", "3-0", "3-1", "3-2",
    "4-0", "4-1", "4-2", "5-0", "5-1", "5-2",
    "0-0", "1-1", "2-2", "3-3",
    "0-1", "0-2", "1-2", "0-3", "1-3", "2-3",
    "0-4", "1-4", "2-4", "0-5", "1-5", "2-5",
    "胜其它", "平其它", "负其它",
)

_SCORE_INDEX: dict[str, int] = {score: idx for idx, score in enumerate(THIRTY_ONE_SCORES)}

# score -> 流水线（JCZQ_ALL_OPTIONS）下标。按名映射，不按下标。
PIPELINE_POSITION: dict[str, int] = {
    score: idx for idx, score in enumerate(CANONICAL_PIPELINE_ORDER)
}

SCORE_DIRECTION_MAP: dict[str, str] = {
    "1-0": "WIN", "2-0": "WIN", "2-1": "WIN",
    "3-0": "WIN", "3-1": "WIN", "3-2": "WIN",
    "4-0": "WIN", "4-1": "WIN", "4-2": "WIN",
    "5-0": "WIN", "5-1": "WIN", "5-2": "WIN",
    "胜其它": "WIN",
    "0-0": "DRAW", "1-1": "DRAW", "2-2": "DRAW", "3-3": "DRAW", "平其它": "DRAW",
    "0-1": "LOSS", "0-2": "LOSS", "1-2": "LOSS",
    "0-3": "LOSS", "1-3": "LOSS", "2-3": "LOSS",
    "0-4": "LOSS", "1-4": "LOSS", "2-4": "LOSS",
    "0-5": "LOSS", "1-5": "LOSS", "2-5": "LOSS",
    "负其它": "LOSS",
}

CORE_PROTECTED_SET = {"1-0", "2-0", "0-1", "0-2", "1-1"}
OVERKILL_TAIL_SET = {"胜其它", "负其它"}

DIRECTION_ORDER: tuple[str, ...] = ("WIN", "DRAW", "LOSS")
EXPECTED_DIRECTION_COUNTS: dict[str, int] = {"WIN": 13, "DRAW": 5, "LOSS": 13}

# 第 1 名与第 2 名比值 <= 该阈值即判为均势（1.35 均势检测）。
EQUAL_MATCH_RATIO_THRESHOLD: float = 1.35


@dataclass(frozen=True)
class ScoreMatrixRow:
    """31 个比分矩阵单行条目。

    ``market_avg_odds`` / ``delta`` / ``abs_delta`` 允许为 ``None``，含义是**市均
    对该比分没有报价**（不是「市均等于竞彩」）。生产记录里 merge_cs31 会用竞彩
    官方赔率填城市均覆盖不到的 9 项，值与竞彩完全相等；若照单全收，这 9 项的
    Δ 恒为 0，那是恒等式而非盘口贴近，会把 31 项表与三向 |Δ| 均值一起带偏。
    此时 ``market_avg_odds=None``、``has_market_price=False``，该行照常列出，
    但不参与 Δ 统计与三向 |Δ| 均值。
    """

    score: str
    direction: str
    market_avg_odds: float | None
    lottery_odds: float
    delta: float | None  # 市均赔率 - 竞彩赔率；市均无报价时 None
    abs_delta: float | None
    heat_seats: int
    is_core_protected: bool
    is_overkill_tail: bool
    has_market_price: bool = True


@dataclass(frozen=True)
class ChannelAbsSummary:
    """三向通道 |Δ| 摘要（WIN/DRAW/LOSS）。

    均值只对**有真实市均报价**的行求值；``*_priced_count`` 是各方向参与均值
    的行数，``*_count`` 是该方向的比分总数（固定 13/5/13，用来校验方向树）。
    """

    win_mean_abs_delta: float | None
    draw_mean_abs_delta: float | None
    loss_mean_abs_delta: float | None
    win_count: int
    draw_count: int
    loss_count: int
    min_channel: str
    channel_spread: float | None
    win_priced_count: int = 0
    draw_priced_count: int = 0
    loss_priced_count: int = 0
    min_channel_partial: bool = False
    """``min_channel`` 是否在「某方向无有价行、均值缺项」的情况下选出的。
    True 表示这个「最小通道」只在剩余方向里比较过，读者需要知道。"""


@dataclass(frozen=True)
class CompleteScoreMatrices:
    """31 项比分矩阵 + 三向 |Δ| 摘要的完整输出容器。"""

    match_id: str
    matrix_31: list[ScoreMatrixRow]
    rank1_rank2_ratio: float | None
    is_even_match: bool | None
    channel_summary: ChannelAbsSummary
    market_priced_count: int = 31
    """31 项里有真实市均报价的项数（生产记录通常 22，其余 9 项为竞彩填充）。
    ``None`` 不参与任何均值/排序，本字段让读者一眼看出分母是多少。"""

    @property
    def channel_abs_summary(self) -> dict[str, float | None]:
        """旧字典形状的只读别名（键名与原版一致），主输出仍是 channel_summary。

        某方向整向无可比价时该键为 ``None``——不是 0，0 会被读成「完全贴合盘口」。
        """
        return {
            "WIN_mean_abs_delta": self.channel_summary.win_mean_abs_delta,
            "DRAW_mean_abs_delta": self.channel_summary.draw_mean_abs_delta,
            "LOSS_mean_abs_delta": self.channel_summary.loss_mean_abs_delta,
        }


def _parse_odds(val: Any, label: str) -> float:
    """严格解析赔率：接受 int / float / 数字字符串，失败即抛，绝不给默认值。

    与 convergence_arbitrator._to_float 接受同一类输入（``float(value)`` 能解析的
    数值与字符串），但**没有** ``default`` 参数：那个实现失败时返回 2.5，
    正是本模块禁止的静默兜底。

    超出 float 表示范围的整数（如 ``10**400``）会让 ``float()`` 抛 ``OverflowError``，
    而不是 ``ValueError``。数据问题一律是 MatrixIntegrityError，所以连同
    ``decimal.InvalidOperation`` 一起在此收口，绝不让数值域异常漏给调用方。
    """
    if isinstance(val, bool) or val is None:
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 赔率缺失或非法: {val!r}")
    if not isinstance(val, (int, float, str)):
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 赔率类型非法: {type(val).__name__}")
    try:
        num = float(val)
        # 放在同一个 try 里：转换和有限性判定任何一步的数值域异常都统一收口。
        finite = math.isfinite(num)
    except (TypeError, ValueError, OverflowError, InvalidOperation) as exc:
        raise MatrixIntegrityError(
            f"[矩阵熔断] {_cn_error_label(label)} 赔率无法解析为有限数值（溢出或非数值）: {val!r}"
        ) from exc
    if not finite:
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 赔率数值非法: {num!r}")
    if num <= 1.0:
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 赔率必须 > 1.0: {num!r}")
    return round(num, 4)


def _check_heat_seats(val: Any, label: str) -> int:
    """严格解析热度席位：接受无小数部分的 int / float / 数字字符串。

    ``1`` / ``1.0`` / ``"1"`` / ``"1.0"`` 都收下并转 int；``1.5`` / ``-1`` /
    ``"abc"`` / ``True`` 抛 MatrixIntegrityError。绝不 ``int(x)`` 硬截断
    （``1.9`` 会被静默截成 1）。
    """
    if isinstance(val, bool) or val is None:
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 热度席位非法: {val!r}")
    if isinstance(val, int):
        num = val
    elif isinstance(val, float):
        if not math.isfinite(val) or not float(val).is_integer():
            raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 热度席位必须为整数: {val!r}")
        num = int(val)
    elif isinstance(val, str):
        try:
            dec = Decimal(val.strip())
        except (InvalidOperation, ValueError) as exc:
            raise MatrixIntegrityError(
                f"[矩阵熔断] {_cn_error_label(label)} 热度席位无法解析为整数: {val!r}"
            ) from exc
        if not dec.is_finite() or dec != dec.to_integral_value():
            raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 热度席位必须为整数: {val!r}")
        num = int(dec)
    else:
        raise MatrixIntegrityError(
            f"[矩阵熔断] {_cn_error_label(label)} 热度席位类型非法: {type(val).__name__}"
        )
    if num < 0:
        raise MatrixIntegrityError(f"[矩阵熔断] {_cn_error_label(label)} 热度席位不得为负: {num!r}")
    return num


def _check_match_id(match_id: Any) -> str:
    """match_id 会进 Markdown 与 TG：非空、<=64 字符、不含换行与竖线。"""
    if not isinstance(match_id, str):
        raise MatrixIntegrityError(
            f"[矩阵熔断] 场次号（match_id）必须为字符串: {type(match_id).__name__}"
        )
    text = match_id.strip()
    if not text:
        raise MatrixIntegrityError("[矩阵熔断] 场次号（match_id）不能为空")
    if len(text) > 64:
        raise MatrixIntegrityError(f"[矩阵熔断] 场次号（match_id）长度 {len(text)} 超过上限 64")
    if "\n" in text or "\r" in text:
        raise MatrixIntegrityError(f"[矩阵熔断] 场次号（match_id）不得包含换行: {text!r}")
    if "|" in text:
        raise MatrixIntegrityError(f"[矩阵熔断] 场次号（match_id）不得包含竖线: {text!r}")
    return text


def _mean(values: Sequence[float], label: str) -> float:
    """均值前断言非空；空样本抛 MatrixIntegrityError 并点名池/方向。

    ``statistics.mean([])`` 抛的是 ``StatisticsError``，调用方拦不住，
    所以这里先拦一道，错误类型统一为 MatrixIntegrityError。
    """
    if not values:
        raise MatrixIntegrityError(
            f"[矩阵熔断] {_cn_error_label(label)} 样本为空，均值无定义（拒绝默认值兜底）"
        )
    return statistics.mean(values)


def _delta_rank_sort_key(row: ScoreMatrixRow) -> tuple[float, int, int, int, float, int]:
    """按 |Δ| 升序的确定性排序键（并列时逐级打破平手）。

    唯一用途是摘要段的「第 1/第 2 名比值」：最低前 8 均差矩阵按用户要求下线后，
    摘要仍需要一对**确定**的前两名，否则并列时前两名会跟着字典插入顺序变。
    原 `_top8_sort_key` 的六级键原样保留，所以同一份输入算出的比值与删表前逐位
    一致（不是重新定义口径，只是不再有「表」这个消费者）。

    只对**有市均报价**的行调用（``build_score_matrices`` 已先筛掉无价行），
    所以 ``abs_delta`` 在这里必然非 None；为 None 直接熔断，而不是拿 0 排序。

    1. abs_delta 升序（主键）
    2. 核心受保护优先
    3. 尾部杀穿靠后
    4. heat_seats 降序
    5. lottery_odds 升序
    6. THIRTY_ONE_SCORES 原始下标（确定性来自固定全集顺序，不用字符串比较）
    """
    if row.abs_delta is None:
        raise MatrixIntegrityError(
            f"[矩阵熔断] 无市均报价的比分 {row.score!r} 不得参与 |Δ| 排名"
        )
    return (
        row.abs_delta,
        0 if row.is_core_protected else 1,
        1 if row.is_overkill_tail else 0,
        -row.heat_seats,
        row.lottery_odds,
        _SCORE_INDEX[row.score],
    )


def build_score_matrices(
    match_id: str,
    market_avg_scores: dict[str, Any],
    jc_scores_data: dict[str, dict[str, Any]],
    *,
    unpriced_scores: Sequence[str] | None = None,
) -> CompleteScoreMatrices:
    """基于完整 31 项比分数据构建：
    1) 31 个比分矩阵
    2) 三向 |Δ| 摘要（含「第 1/第 2 名比值」与均势判定）

    严格要求 31 项比分全部齐备，缺失任何一项立即抛错，禁止默认值兜底。

    ``unpriced_scores``：这些比分**没有真实市均报价**（生产里是 merge_cs31 用
    竞彩赔率填充的那 9 项）。它们仍然必须出现在 ``market_avg_scores`` 里（31 项
    齐备是对「抓全」的校验），但：
      * ``market_avg_odds`` 记 ``None``，**不采用**传进来的那个等于竞彩的值；
      * ``delta`` / ``abs_delta`` 记 ``None``（不是 0.0：0 意为「贴着盘口」）；
      * 不参与三向 |Δ| 均值，也不参与「第 1/第 2 名」的 |Δ| 排名。
    这些比分在 ``market_avg_scores`` 里的值必须是能解析的赔率或 ``None``；
    传 ``None`` 也接受（表示「这个键在，但没有报价」）。
    """
    clean_match_id = _check_match_id(match_id)
    if not isinstance(market_avg_scores, dict) or not isinstance(jc_scores_data, dict):
        raise MatrixIntegrityError("[矩阵熔断] 市均比分表（market_avg_scores）与竞彩比分表（jc_scores_data）必须为字典")

    unpriced = {str(s).replace(':', '-').strip() for s in (unpriced_scores or ())}
    unknown_unpriced = sorted(unpriced - set(THIRTY_ONE_SCORES))
    if unknown_unpriced:
        raise MatrixIntegrityError(
            f"[矩阵熔断] 无市均报价项列表（unpriced_scores）含未知比分: {unknown_unpriced}"
        )

    # 严格校验 31 个比分全集无缺失、无多余未知项
    expected_set = set(THIRTY_ONE_SCORES)
    actual_m_set = set(market_avg_scores.keys())
    actual_j_set = set(jc_scores_data.keys())
    if actual_m_set != expected_set:
        missing = sorted(expected_set - actual_m_set)
        extra = sorted(actual_m_set - expected_set)
        raise MatrixIntegrityError(
            f"[矩阵熔断] 市均比分表（market_avg_scores）31 比分不完整，缺失={missing}，多余={extra}"
        )
    if actual_j_set != expected_set:
        missing = sorted(expected_set - actual_j_set)
        extra = sorted(actual_j_set - expected_set)
        raise MatrixIntegrityError(
            f"[矩阵熔断] 竞彩比分表（jc_scores_data）31 比分不完整，缺失={missing}，多余={extra}"
        )

    # 1. 构建 31 个比分矩阵
    matrix_31: list[ScoreMatrixRow] = []
    row_by_score: dict[str, ScoreMatrixRow] = {}

    for sc in THIRTY_ONE_SCORES:
        j_item = jc_scores_data[sc]
        if not isinstance(j_item, dict):
            raise MatrixIntegrityError(f"[矩阵熔断] 竞彩比分表（jc_scores_data）里的 {sc} 项不是字典")
        j_odd = _parse_odds(j_item.get("odds"), f"jc_scores_data.{sc}.odds")
        heat = _check_heat_seats(j_item.get("heat_seats"), f"jc_scores_data.{sc}.heat_seats")

        is_priced = sc not in unpriced
        if is_priced:
            m_odd: float | None = _parse_odds(market_avg_scores[sc], f"market_avg_scores.{sc}")
        else:
            # 无市均报价：不采用传进来的值（生产里它就等于竞彩价），记 None。
            # 若给了 None 也照收；给了别的值只做一次可解析性校验，绝不使用。
            raw = market_avg_scores[sc]
            if raw is not None:
                _parse_odds(raw, f"market_avg_scores.{sc}")
            m_odd = None
        if m_odd is None:
            delta: float | None = None
            abs_delta: float | None = None
        else:
            delta = round(m_odd - j_odd, 4)
            abs_delta = round(abs(delta), 4)
        row = ScoreMatrixRow(
            score=sc,
            direction=SCORE_DIRECTION_MAP[sc],
            market_avg_odds=m_odd,
            lottery_odds=j_odd,
            delta=delta,
            abs_delta=abs_delta,
            heat_seats=heat,
            is_core_protected=sc in CORE_PROTECTED_SET,
            is_overkill_tail=sc in OVERKILL_TAIL_SET,
            has_market_price=is_priced,
        )
        matrix_31.append(row)
        row_by_score[sc] = row

    priced_rows = [r for r in matrix_31 if r.has_market_price]
    if not priced_rows:
        raise MatrixIntegrityError(
            "[矩阵熔断] 31 项全部无市均报价，矩阵无可比价（拒绝全 None 出表）"
        )

    # 2. 「第 1/第 2 名比值」：对有价行按 |Δ| 升序排名后取前两名。
    #    只在有市均报价的行里选：竞彩填充项的 Δ 是恒等式，混进来会挤掉真名次。
    #    这里原先是「先建最低前 8 均差矩阵、再取第 2 行的 ratio_to_rank1」——
    #    那张表已下线，排序键与取数口径原样保留，所以比值与删表前逐位一致。
    ranked_priced = sorted(priced_rows, key=_delta_rank_sort_key)
    rank1_abs = ranked_priced[0].abs_delta
    if rank1_abs is None:  # pragma: no cover - _delta_rank_sort_key 已拒绝 None
        raise MatrixIntegrityError("[矩阵熔断] |Δ| 首名无市均报价，比值无定义")
    if rank1_abs == 0.0:
        # 有价行里 |Δ| 最小值为 0，除数为 0，比值无定义。
        raise MatrixIntegrityError(
            f"[矩阵熔断] 有市均报价的项里 |Δ| 最小值为 0（{ranked_priced[0].score}），"
            "第 1/第 2 名比值无定义，拒绝 1e-9 兜底"
        )

    # 有价行不足 2 项时「第 1/第 2 名比值」无定义——不编一个 1.0 出来。
    if len(ranked_priced) >= 2:
        rank2_abs = ranked_priced[1].abs_delta
        if rank2_abs is None:  # pragma: no cover - 同上
            raise MatrixIntegrityError("[矩阵熔断] |Δ| 次名无市均报价，比值无定义")
        rank1_rank2_ratio: float | None = round(rank2_abs / rank1_abs, 4)
        is_even_match: bool | None = rank1_rank2_ratio <= EQUAL_MATCH_RATIO_THRESHOLD
    else:
        rank1_rank2_ratio = None
        is_even_match = None

    # 三向通道均差绝对值均值汇总
    by_direction: dict[str, list[ScoreMatrixRow]] = {d: [] for d in DIRECTION_ORDER}
    for row in matrix_31:
        by_direction[row.direction].append(row)
    counts = {d: len(by_direction[d]) for d in DIRECTION_ORDER}
    for direction in DIRECTION_ORDER:
        if counts[direction] != EXPECTED_DIRECTION_COUNTS[direction]:
            raise MatrixIntegrityError(
                f"[矩阵熔断] {direction} 方向比分数量应为 {EXPECTED_DIRECTION_COUNTS[direction]}，"
                f"实际 {counts[direction]}，31 项方向树不完整"
            )
    # 均值分母只数有市均报价的行；整向无可比价时该方向均值记 None，
    # 不拿 0 顶上去（0 会被误读成「完全贴合盘口」）。
    channel_means: dict[str, float] = {}
    channel_missing: set[str] = set()
    priced_counts: dict[str, int] = {}
    for direction in DIRECTION_ORDER:
        priced = [r for r in by_direction[direction] if r.has_market_price]
        priced_counts[direction] = len(priced)
        abs_values = [r.abs_delta for r in priced if r.abs_delta is not None]
        if abs_values:
            channel_means[direction] = round(
                _mean(abs_values, f"{direction} 方向 abs_delta"), 4
            )
        else:
            channel_missing.add(direction)

    defined = [d for d in DIRECTION_ORDER if d in channel_means]
    min_channel_partial = len(defined) < len(DIRECTION_ORDER)
    spread: float | None = None
    if defined:
        means = [channel_means[d] for d in defined]
        min_channel = min(defined, key=lambda d: (channel_means[d], DIRECTION_ORDER.index(d)))
        spread = max(means) - min(means)
    else:  # pragma: no cover - priced_rows 非空已在上面保证至少一条有价行
        min_channel = ""

    channel_summary = ChannelAbsSummary(
        win_mean_abs_delta=channel_means.get("WIN"),
        draw_mean_abs_delta=channel_means.get("DRAW"),
        loss_mean_abs_delta=channel_means.get("LOSS"),
        win_count=counts["WIN"],
        draw_count=counts["DRAW"],
        loss_count=counts["LOSS"],
        min_channel=min_channel,
        channel_spread=spread,
        win_priced_count=priced_counts["WIN"],
        draw_priced_count=priced_counts["DRAW"],
        loss_priced_count=priced_counts["LOSS"],
        min_channel_partial=min_channel_partial,
    )

    return CompleteScoreMatrices(
        match_id=clean_match_id,
        matrix_31=matrix_31,
        rank1_rank2_ratio=rank1_rank2_ratio,
        is_even_match=is_even_match,
        channel_summary=channel_summary,
        market_priced_count=len(priced_rows),
    )


def _cell(value: Any) -> str:
    """Markdown 单元格转义：裸竖线会被当成列分隔符，必须写成 \\|。"""
    return str(value).replace("|", "\\|")


NO_PRICE_MARK = "—"  # 无报价：与「赔率为 0」区分开，0 是贴着盘口的极端值


#: 矩阵错误文案里出现的**内部字段路径** → 中文。错误文案会原样进
#: 「未形成（…）」并出现在用户读的正文里，所以路径名也必须说中文。
#: 英文原路径放在括号里，排障时照旧能定位到代码。
_ERROR_PATH_LABELS: dict[str, str] = {
    'market_avg_scores': '市均比分表',
    'jc_scores_data': '竞彩比分表',
    'unpriced_scores': '无市均报价项列表',
    'odds': '赔率',
    'heat_seats': '热度席位',
    'match_id': '场次号',
}


def _cn_error_label(label: Any) -> str:
    """把 `jc_scores_data.1-0.odds` 这类字段路径翻成中文。

    逐段翻译，已知段换中文、未知段（比分、池 id）原样保留——比分是数据，
    不能翻译；未知字段名原样留着也比空串好。整条路径最后括进括号，
    让排障者一眼能对照代码里的键名。
    """
    token = str(label or '').strip()
    if not token:
        return '未知字段'
    parts = token.split('.')
    translated = [_ERROR_PATH_LABELS.get(part, part) for part in parts]
    human = '.'.join(translated)
    return f'{human}（{token}）' if human != token else token


def _fmt_odds(value: float | None, spec: str = ".2f") -> str:
    return NO_PRICE_MARK if value is None else format(value, spec)


def _fmt_delta(value: float | None) -> str:
    return NO_PRICE_MARK if value is None else f"{value:+.4f}"


def _fmt_abs(value: float | None) -> str:
    return NO_PRICE_MARK if value is None else f"{value:.4f}"


#: 方向键 → 中文。矩阵正文只印中文方向，英文键仍在结构化结果里。
_DIRECTION_CN_LABELS: dict[str, str] = {'WIN': '胜', 'DRAW': '平', 'LOSS': '负'}


def _direction_cn_label(direction: Any) -> str:
    token = str(direction or '').strip()
    return _DIRECTION_CN_LABELS.get(token, token)


def format_matrices_markdown(bundle: CompleteScoreMatrices) -> str:
    """将比分矩阵与三向 |Δ| 摘要格式化为 Markdown 表格输出。

    **当前不进任何报告面**：用户 2026-12-06 要求关闭 TG 报告里的
    ``🎯【比分矩阵】`` 整段，装配点已删除；本函数是该段在桌面/Markdown 侧的
    同一份渲染（「15 战术池」那次也是两边同批下线），一并摘挂载、保留本体
    ——它与 ``format_matrices_telegram`` 是同源数字的两种渲染，
    ``tests/test_renderer_parity.py`` 靠两条渲染对账。

    市均无报价的行（竞彩填充项）在「市均赔率 / 均差 / 绝对均差」三列显示 ``—``，
    绝不显示 0.0000——那会被读成「完全贴合盘口」。

    「最低前 8 均差矩阵」这一节已按用户要求（2026-12-06）与 TG 侧一并下线：
    Markdown 是同一份「比分矩阵」报告的桌面渲染，只留一边会让桌面看到一个
    TG 上已不存在的小节（「15 战术池」那次也是两边同批下线）。
    """
    lines: list[str] = [f"# 赛事 {_cell(bundle.match_id)} 比分矩阵与三向均差\n"]

    lines.append("## 一、 31 个比分矩阵\n")
    lines.append("| 比分 | 方向 | 市均赔率 | 竞彩赔率 | 均差(Δ) | 绝对均差 | 热度席位 | 核心保护 | 尾部杀穿 |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for r in bundle.matrix_31:
        lines.append(
            f"| {_cell(r.score)} | {_cell(r.direction)} | {_fmt_odds(r.market_avg_odds)} | "
            f"{r.lottery_odds:.2f} | {_fmt_delta(r.delta)} | {_fmt_abs(r.abs_delta)} | "
            f"{r.heat_seats} | "
            f"{'是' if r.is_core_protected else '否'} | {'是' if r.is_overkill_tail else '否'} |"
        )

    cs = bundle.channel_summary

    def _chan(mean: float | None, priced: int, total: int) -> str:
        body = NO_PRICE_MARK if mean is None else f"{mean:.4f}"
        return f"{body}（{priced}/{total} 项有价）"

    spread = NO_PRICE_MARK if cs.channel_spread is None else f"{cs.channel_spread:.4f}"
    lines.append(
        f"\n> 三向通道 |Δ| 均值：WIN=`{_chan(cs.win_mean_abs_delta, cs.win_priced_count, cs.win_count)}`，"
        f"DRAW=`{_chan(cs.draw_mean_abs_delta, cs.draw_priced_count, cs.draw_count)}`，"
        f"LOSS=`{_chan(cs.loss_mean_abs_delta, cs.loss_priced_count, cs.loss_count)}`；"
        f"最小通道=`{cs.min_channel}`"
        f"{'（有方向无可比价，仅在其余方向中比较）' if cs.min_channel_partial else ''}，"
        f"通道极差=`{spread}`。"
    )
    ratio = NO_PRICE_MARK if bundle.rank1_rank2_ratio is None else f"{bundle.rank1_rank2_ratio:.4f}"
    verdict = (
        "无定义（有价项不足 2 个）"
        if bundle.is_even_match is None
        else ("均势" if bundle.is_even_match else "非均势")
    )
    lines.append(
        f"> 第 1/第 2 名比值=`{ratio}`，1.35 均势阈值判定：{verdict}。"
        f" 有市均报价项数=`{bundle.market_priced_count}/31`。"
    )
    return "\n".join(lines)


def paginate_tg_sections(
    sections: Sequence[tuple[Sequence[str], Sequence[str]]],
    max_len: int = 4096,
) -> list[str]:
    """按行分页到 Telegram 单条上限内，每页重挂所属小节的表头。

    - 绝不切断一行；单行超过上限直接抛 MatrixIntegrityError，不截断。
    - 每个分页块都以所属小节的头行开头，读者任何时候都知道在看哪张表。
    """
    if isinstance(max_len, bool) or not isinstance(max_len, int) or max_len <= 0:
        raise MatrixIntegrityError(f"[矩阵熔断] Telegram 分页上限非法: {max_len!r}")

    chunks: list[str] = []
    for headers, rows in sections:
        header_lines = list(headers)
        if not header_lines:
            raise MatrixIntegrityError("[矩阵熔断] Telegram 小节缺少表头行")
        for line in header_lines:
            if len(line) > max_len:
                raise MatrixIntegrityError(
                    f"[矩阵熔断] 表头单行长度 {len(line)} 超过 Telegram 上限 {max_len}，拒绝截断"
                )
        current: list[str] = []
        for line in rows:
            if len(line) > max_len:
                raise MatrixIntegrityError(
                    f"[矩阵熔断] 单行长度 {len(line)} 超过 Telegram 上限 {max_len}，"
                    f"拒绝截断: {line[:60]!r}"
                )
            if not current:
                if len("\n".join(header_lines + [line])) > max_len:
                    raise MatrixIntegrityError(
                        f"[矩阵熔断] 表头+单行已超过 Telegram 上限 {max_len}，无法分页且拒绝截断"
                    )
                current.append(line)
            elif len("\n".join(header_lines + current + [line])) > max_len:
                chunks.append("\n".join(header_lines + current))
                if len("\n".join(header_lines + [line])) > max_len:
                    raise MatrixIntegrityError(
                        f"[矩阵熔断] 表头+单行已超过 Telegram 上限 {max_len}，无法分页且拒绝截断"
                    )
                current = [line]
            else:
                current.append(line)
        if current:
            chunks.append("\n".join(header_lines + current))
        elif not rows:
            chunks.append("\n".join(header_lines))
    if not chunks:
        raise MatrixIntegrityError("[矩阵熔断] Telegram 小节为空，无可发送内容")
    return chunks


def format_matrices_telegram(bundle: CompleteScoreMatrices, max_len: int = 4096) -> list[str]:
    """把比分矩阵与三向 |Δ| 摘要排成可直接发给 Telegram 的消息列表（按行分页，永不截断）。

    **当前不进 TG 报告**：用户 2026-12-06 要求关闭报告里的 ``🎯【比分矩阵】``
    整段（31 项网格 + 三向 |Δ| 摘要），装配点已删除，本函数只作为该口径的
    渲染出口保留给模块自检与测试直调（见模块 docstring）。

    市均无报价的行显示 ``—``，不显示 0.00。

    正文只说中文：方向列、三向摘要标签全部走中文。

    **表的表体一律走 `build_grid_lines`**（全仓唯一的网格出口）：
    用户 2026-11-29 要求「所有矩阵统一采用等宽对齐」。改前这里用
    `f"{score:<5s} … {odds:>7.2f}"` 逐行补空格——`胜其它`（显示宽 6）与
    `1-0`（3）、`Δ +36.0000` 与 `Δ +0.5000` 两两岔开，同一张表里三四种宽度。
    列宽现在按整表最长格算一次，`|` 竖直到线；单位进列头，格子里只有值。
    """
    # 31 项表：方向 / 市均赔率 / 竞彩赔率 / Δ / 热 / 标记。
    # 「标记」列把原来的 `核` / `尾` / `市均无报价(竞彩填充)` 三段后缀合成一格，
    # 用 `·` 连接：三列定宽之后，同一行印三个互不相关的后缀会让那一列特别宽。
    m31_rows = [
        [
            r.score,
            _direction_cn_label(r.direction),
            _fmt_odds(r.market_avg_odds, '>7.2f') if r.market_avg_odds is not None else NO_PRICE_MARK,
            f'{r.lottery_odds:.2f}',
            _fmt_delta(r.delta) if r.delta is not None else NO_PRICE_MARK,
            str(r.heat_seats),
            ' · '.join(tag for tag in (
                '核' if r.is_core_protected else '',
                '尾' if r.is_overkill_tail else '',
                '' if r.has_market_price else '市均无报价(竞彩填充)',
            ) if tag) or NO_PRICE_MARK,
        ]
        for r in bundle.matrix_31
    ]
    cs = bundle.channel_summary

    def _chan(mean: float | None, priced: int, total: int) -> str:
        body = NO_PRICE_MARK if mean is None else f"{mean:.4f}"
        return f"{body}（{priced}/{total} 有价）"

    spread = NO_PRICE_MARK if cs.channel_spread is None else f"{cs.channel_spread:.4f}"
    ratio = NO_PRICE_MARK if bundle.rank1_rank2_ratio is None else f"{bundle.rank1_rank2_ratio:.4f}"
    verdict = (
        "无定义(有价项不足2)"
        if bundle.is_even_match is None
        else ("均势" if bundle.is_even_match else "非均势")
    )
    # 三个通道名翻成中文；`cs.min_channel` 本身是英文键，用同一个映射。
    summary_rows = [
        [f"主胜 {_chan(cs.win_mean_abs_delta, cs.win_priced_count, cs.win_count)}"],
        [f"平局 {_chan(cs.draw_mean_abs_delta, cs.draw_priced_count, cs.draw_count)}"],
        [f"客胜 {_chan(cs.loss_mean_abs_delta, cs.loss_priced_count, cs.loss_count)}"],
        [
            f"最小通道 {_direction_cn_label(cs.min_channel) or '—'}"
            + (f"{'(有方向无可比价,仅其余方向比较)' if cs.min_channel_partial else ''}")
            + f"，极差 {spread}"
        ],
        [f"第1/第2名比值 {ratio}，{verdict}（阈值 {EQUAL_MATCH_RATIO_THRESHOLD}）"],
        [
            f"有市均报价项数 {bundle.market_priced_count}/31"
            + f"（其余 {31 - bundle.market_priced_count} 项市均无报价，为竞彩填充）"
        ],
    ]
    # 每段各自成一张网格；表头行 = 段的第二个元素（段名那一行）。
    # 摘要段是「标签：值」而非列表，保持原样（不是矩阵，见报告）。
    # 15 战术池那一张已按用户要求删除（2026-11-29）；最低前 8 均差那一张也已
    # 按用户要求整段删除（2026-12-06），原【三、三向 |Δ| 摘要】顺延为【二】。
    # 页标题因此不再带「三套」：只剩这一张比分矩阵表，写数字只会与内容不符。
    grids = [
        (f"📊 赛事 {bundle.match_id} 比分矩阵",
         '【一、31 项比分矩阵】',
         ['比分', '向', '市均赔率', '竞彩赔率', 'Δ', '热', '标记'],
         m31_rows,
         ['left', 'center', 'right', 'right', 'right', 'right', 'left']),
    ]
    out: list[str] = []
    for page_title, section_title, header, body, aligns in grids:
        rows = build_grid_lines(header, body, aligns=aligns)
        assert_grid_aligned(section_title, rows)
        prefix = f"{page_title}\n{section_title}" if page_title else section_title
        out.append(f"{prefix}\n" + '\n'.join(rows))
    out.append("【二、三向 |Δ| 摘要】\n" + '\n'.join(row[0] for row in summary_rows))
    # 分页仍走既有的 `paginate_tg_sections`（按行切、每页重挂小节表头），
    # 与 0球表/市均前16 同一套：矩阵段的分页由页宽决定，不另写一份。
    sections = [
        ([out[0].splitlines()[0], out[0].splitlines()[1]], out[0].splitlines()[2:]),
        ([out[1].splitlines()[0]], out[1].splitlines()[1:]),
    ]
    return paginate_tg_sections(sections, max_len=max_len)


# --------------------------------------------------------------------------- #
# 生产记录适配层（app_v84_hermes 的记录形状 -> build_score_matrices 入参）
# --------------------------------------------------------------------------- #
# 三段来源在记录上的真实键名（cursor/fix-live-log-gaps 上确认的生产形状）：
#   市均 31 项  rec['correct_score_page_avg']（回退 correct_score_site_avg）
#                —— 这是 merge_cs31 的 31 键合并结果，值是裸赔率 float。
#   竞彩赔率     rec['correct_score_jc_official']（与 rec['jc_score_odds'] 同源）
#                —— 值可能是 {score: odds}，也可能是 {score: {'odds': ...}}。
#   热度席位     rec['score_market_heat']['ranking'] —— 见 heat_seats 访问器。
MATRIX_MARKET_KEYS: tuple[str, ...] = ('correct_score_page_avg', 'correct_score_site_avg')
MATRIX_JC_KEYS: tuple[str, ...] = ('correct_score_jc_official', 'jc_score_odds')
MATRIX_HEAT_KEY = 'score_market_heat'

# merge_cs31 会把「市均没有报价」的 9 项用竞彩官方赔率填进市均向量，值完全相等。
# 这 9 项若参与 Δ 比较，Δ 恒等于 0 —— 那是恒等式，不是「盘口贴近」。实测四份
# 真实抓包全部如此：zeros == jc_filled，各 9 项（见报告里的运行结果）。
# 所以按 cs31_provenance 把它们从「市均 vs 竞彩」的比较里排除，与
# blade_deepseek_pipeline 的 _implied_vec「有出处时先把竞彩那一路摘出去」同一口径。
JC_PROVENANCE_LABELS = frozenset({
    'jc_official', 'jc_score_odds', 'jc', '竞彩',
})


def _provenance_of(rec: Mapping[str, Any] | None) -> dict[str, str]:
    """取 cs31_provenance（{score: desktop_cs|jc_official}），形状不合规就是空表。"""
    record = rec if isinstance(rec, Mapping) else {}
    raw = record.get('cs31_provenance')
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(k).replace(':', '-').strip(): str(v or '').strip()
        for k, v in raw.items()
    }


def _books_market_keys(rec: Mapping[str, Any] | None) -> set[str]:
    """``correct_score_books_avg``（原始市均页）里赔率 > 1 的比分集合。

    这是 ``correct_score_page_avg`` 的**唯一地面真值**：page_avg 是 merge_cs31
    的 31 键合并结果，缺的项由竞彩官方补位，值等于竞彩价；books_avg 才是澳客
    市均真正报价过的那几项。值为 None / 解析不了 / <= 1 的键一律不算报价。
    """
    record = rec if isinstance(rec, Mapping) else {}
    books = record.get('correct_score_books_avg')
    if not isinstance(books, Mapping) or not books:
        return set()
    keys: set[str] = set()
    for score, odd in books.items():
        key = str(score).replace(':', '-').strip()
        raw = odd.get('odds') if isinstance(odd, Mapping) else odd
        try:
            value = float(raw) if raw is not None else None
        except (TypeError, ValueError, OverflowError):
            value = None
        if key and value is not None and value > 1:
            keys.add(key)
    return keys


def _market_evidenced_scores(rec: Mapping[str, Any] | None) -> set[str] | None:
    """市均有真实报价的比分集合；``None`` 表示「无从判断」（按全部有市均处理）。

    判据只有两层，且**顺序不可换**：
      1. ``rec['correct_score_books_avg']`` 非空 → 它的键（赔率 > 1）就是市均
         覆盖集。page_avg 里不在这个集合里的项是竞彩官方补位，不是市均报价。
      2. books 缺失、``rec['cs31_provenance']`` 非空 → 按出处判：标
         ``jc_official`` / ``jc`` / ``竞彩`` 的算填充，其余算市均
         （``desktop_cs`` 在这里只表示「非竞彩」，不是独立证据）。
      3. 两者都缺 → ``None``：老记录无从判断，按「全部有市均」处理，不猜。

    为什么 provenance 不能排在前面：``cs31_provenance`` 记的是
    ``odds_correct_score`` 那个向量（市场主源合并结果，本场 28 项全
    ``api_football``），而矩阵读的是 ``correct_score_page_avg``（澳客 25 项 +
    竞彩 6 项 = 31）。两个向量范围不同，拿 A 表的出处去删 B 表的行，会把竞彩
    补位的 6 格当成市均报价——海伦芬 对 坎布尔 那场的表尾就是这么写错的。
    """
    books_keys = _books_market_keys(rec)
    if books_keys:
        return books_keys
    provenance = _provenance_of(rec)
    if provenance:
        return {
            score for score, label in provenance.items()
            if label not in JC_PROVENANCE_LABELS
        }
    return None


def _jc_filled_scores(rec: Mapping[str, Any] | None) -> list[str]:
    """记录里「市均其实来自竞彩官方」的比分（merge_cs31 的填充项）。

    由 :func:`_market_evidenced_scores` 单独定义口径，这里只做 31 项全集上的
    差集，保证「市均有价」与「竞彩填充」两套名单永远互补、不会各说一套。
    二者都缺（老记录）时返回空列表：按「全部有市均」处理，不新增熔断。
    """
    evidenced = _market_evidenced_scores(rec)
    if evidenced is None:
        return []
    return [score for score in THIRTY_ONE_SCORES if score not in evidenced]


def _jc_odds_of(value: Any) -> Any:
    """竞彩比分表的值可能是裸赔率，也可能是 {'odds': ...}：两种都取赔率。

    返回 None 表示「有这个键但没有可用赔率」——由 _parse_odds 照常熔断，
    绝不在这里补默认值。
    """
    if isinstance(value, dict):
        return value.get('odds')
    return value


def _heat_ranking_records(rec: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """取出 score_market_heat.ranking，形状不合规时返回空列表（不补 0）。"""
    record = rec if isinstance(rec, Mapping) else {}
    heat = record.get(MATRIX_HEAT_KEY)
    if not isinstance(heat, Mapping):
        return []
    ranking = heat.get('ranking')
    if not isinstance(ranking, (list, tuple)):
        return []
    return [row for row in ranking if isinstance(row, Mapping)]


def _matrix_heat_seats_from_rec(rec: Mapping[str, Any] | None) -> dict[str, int]:
    """按**排名位次**把 score_market_heat.ranking 映射成 31 项 heat_seats。

    口径（**唯一定义点，只此一处可改**）：
    某比分在 ``rec['score_market_heat']['ranking']`` 里的位次 ``rank``（1-based，
    最热为 1）→ ``heat_seats = TOP_HEAT_SEATS + 1 - rank``，即前 8 名依次
    8/7/6/5/4/3/2/1 席；**第 9 名及以后为 0 席**；不在榜单里的比分为 0 席。

    为什么不用「是否出现」：``build_score_market_heat_ranking`` 按赔率排序返回
    **全部** 31 项，所以「出现与否」对每一项都为真，``heat_seats`` 恒等于 1、
    ``core_heat_ratio`` 恒等于 0.0/1.0、``total_heat_seats`` 恒等于池内项数——
    这一列等于没有信息。实测（1347776）：

        ranking rows: 31
        distinct heat_seats: [1]
        distinct core_heat_ratio: [0.0, 1.0]
        total_heat_seats == pool size: True (all 15 pools)

    改用位次后，这四项才有区分度：池内热度合计不再等于项数，核心热度占比
    才有值域分布。

    这是**热度榜前 N 名的席位**，不是注单数、不是席位金额、不是下注人数。
    定义**待用户裁决**（契约 §6.1）；改口径只能改这一个函数，并同步改
    ``HEAT_SEATS_DEFINITION_NOTE`` 的脚注文案。

    ``score_market_heat`` 缺失、不是字典、``ranking`` 不是列表或为空 —— 一律
    抛 MatrixIntegrityError，**绝不返回全 0**：没有热度榜单就是没有这一维数据，
    拿 0 顶上去会让 core_heat_ratio 看起来像「算过」。

    榜单里同一比分出现多次时取**最靠前**（最小）的位次：一个比分只能坐一个席位。
    """
    record = rec if isinstance(rec, Mapping) else {}
    heat = record.get(MATRIX_HEAT_KEY)
    if not isinstance(heat, Mapping):
        raise MatrixIntegrityError(
            "[矩阵熔断] 热度席位缺失：记录没有市热榜（score_market_heat）"
            "，无法按热度榜单排名位次取 heat_seats（热度席位）"
        )
    rows = _heat_ranking_records(record)
    if not rows:
        raise MatrixIntegrityError(
            "[矩阵熔断] 热度席位缺失：市热榜排名列表（score_market_heat.ranking）为空"
        )
    best_rank: dict[str, int] = {}
    for position, row in enumerate(rows, start=1):
        score = str(row.get('score') or '').replace(':', '-').strip()
        if not score:
            continue
        if score not in best_rank or position < best_rank[score]:
            best_rank[score] = position
    return {
        score: (TOP_HEAT_SEATS + 1 - best_rank[score])
        if best_rank.get(score, 0) and best_rank[score] <= TOP_HEAT_SEATS
        else 0
        for score in THIRTY_ONE_SCORES
    }


def market_odds_from_rec(rec: Mapping[str, Any] | None) -> dict[str, Any]:
    """从记录取市均 31 项（不补齐、不造数）。

    返回的是记录里那条**合并后**的 31 键向量（merge_cs31 的产物）。其中由竞彩
    填充的比分，值等于竞彩价——调用方必须同时取 :func:`_jc_filled_scores` 并
    把它们从市均里剔出去，否则这 9 项的 Δ 会恒为 0，把三向 |Δ| 均值往下拉、
    也把「第 1/第 2 名」挤成恒等式（实测四份真实抓包全部如此）。
    """
    record = rec if isinstance(rec, Mapping) else {}
    for key in MATRIX_MARKET_KEYS:
        value = record.get(key)
        if isinstance(value, Mapping) and value:
            return {
                str(score).replace(':', '-'): (
                    odd.get('odds') if isinstance(odd, Mapping) else odd
                )
                for score, odd in value.items()
            }
    raise MatrixIntegrityError(
        "[矩阵熔断] 市均 31 项缺失：记录无 "
        + ' / '.join(MATRIX_MARKET_KEYS)
    )


def jc_scores_from_rec(rec: Mapping[str, Any] | None) -> dict[str, float]:
    """从记录取竞彩 31 项赔率（裸赔率与 {'odds': ...} 两种形状都吃）。"""
    record = rec if isinstance(rec, Mapping) else {}
    for key in MATRIX_JC_KEYS:
        value = record.get(key)
        if isinstance(value, Mapping) and value:
            return {
                str(score).replace(':', '-'): _jc_odds_of(odd)
                for score, odd in value.items()
            }
    raise MatrixIntegrityError(
        "[矩阵熔断] 竞彩比分赔率缺失：记录无 " + ' / '.join(MATRIX_JC_KEYS)
    )


def build_matrices_from_rec(
    rec: Mapping[str, Any] | None,
    match_id: str | None = None,
) -> CompleteScoreMatrices:
    """用一条生产记录直接建比分矩阵与三向 |Δ| 摘要。

    缺任何一项都由 build_score_matrices / _parse_odds 熔断，本函数不补齐、
    不给默认值、不吞异常。

    ``unpriced_scores`` 由 :func:`_jc_filled_scores` 单点给出：市均向量里没有
    市场出处证据的比分（竞彩官方补位）不参与 Δ 统计与三向均值。判据的优先级见
    :func:`_market_evidenced_scores`——``correct_score_books_avg`` 永远优先于
    ``cs31_provenance``，因为后者记的是市场主源合并后的另一个向量。
    两者都缺时无从判断，按「全部有市均」处理（老记录）。
    """
    record = rec if isinstance(rec, Mapping) else {}
    resolved_id = match_id
    if not resolved_id:
        resolved_id = str(
            record.get('id') or record.get('match') or record.get('cn_name') or ''
        )
    market = market_odds_from_rec(record)
    jc = jc_scores_from_rec(record)
    heat = _matrix_heat_seats_from_rec(record)
    jc_payload: dict[str, Any] = {}
    for score in THIRTY_ONE_SCORES:
        jc_payload[score] = {
            'odds': jc.get(score),
            'heat_seats': heat[score],
        }
    return build_score_matrices(
        resolved_id,
        market,
        jc_payload,
        unpriced_scores=_jc_filled_scores(record),
    )


HEAT_SEATS_DEFINITION_NOTE = (
    "热度席位=该比分在热度榜的排名位次，前8名依次8..1席，第9名及以后0席；"
    "定义待用户裁决，仅一处可改"
)

TOP_HEAT_SEATS = 8
"""热度榜前几名有席位：第 1 名 8 席递减到第 8 名 1 席，第 9 名及以后 0 席。

用户原话是「热度席位」，最自然的解释是「热度榜前 8 的席位」，而不是
「是否出现在榜上」——后者在真实数据上对 31 项全部为真，等于没有定义。
定义**待用户裁决**；要改只改这里与 ``_matrix_heat_seats_from_rec``。
"""

GOAL_MATRIX_TOP_N = 16
"""市均前 16：**展示用**——按真实市均赔率升序（赔率最低 = 报价最便宜）挑 16 行铺格。

它**不是**市热/命中判据（用户 2026-12-06 硬约束）：赔率低只说明庄家定价便宜，
不等于钱压在那个比分上。市热/市短只由 `DeepSeekAnalyzer.split_hot_short`
（`市均 − 竞彩` 的符号）判定；本常量产出的矩阵只用来排版。
"""

GOAL_MATRIX_PAGE_SPECS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (1, ('0球', '1球', '2球')),
    (2, ('3球', '4球', '5球')),
    (3, ('6球', '7+')),
)
"""三页：第 1 页 0/1/2 球，第 2 页 3/4/5 球，第 3 页 6球/7+。

这是**版式契约**，与 `tg_goal_table.PAGE_SPECS` 是同一份：8 列拆 3/3/2 严格
按 0球→7+ 升序。两处必须一字不差，否则同一份报告里两张表的分页点会打架
（`tests/test_tg_goal_table.py` 有一条断言直接比对两者）。
"""

OTHER_SCORES = ('胜其它', '平其它', '负其它')
"""三个「其它」项一律归 7+ 列：它们是「未列出的高比分」，语义属于 7+。
**不得**按数值硬算——`胜其它` 没有进球数，硬算会把它丢进 6 球或直接崩。
"""

GOAL_BUCKET_7PLUS = '7+'
GOAL_BUCKET_6 = '6球'

#: 「球均赔」的分母口径。**只有 `0球` 是固定值**，其余列的分母是
#: 「该列入围项各自的进球数之和」——由 `score_matrices._column_goals` 现算。
#:
#: ## 为什么不是「每列固定除 N」
#:
#: 用户原话（2026-12-06，两张表共用同一套）：

#:     球均赔 = 该列总比分总赔率 ÷ 该列总进球数，0球球均赔固定该列比分除以 3

#: 用户给的算例可直接反推分母（`internal/2026-12-06-goal-table-3pages.md` §1）：
#:
#:     6球：13.00 + 21.58 + 26.95 = 61.53，结果 3.42 → 分母 18 = 6+6+6
#:     7+ ：15.00 + 47.10 + 72.49 + 41.07 = 175.66，结果 6.27 → 分母 28 = 7×4
#:     1球：7.65 + 7.80 = 15.45，结果 7.72 → 分母 2 = 1+1
#:
#: 如果按「每列固定除 N」（6球÷6、7+÷7、1球÷1），这三列分别是 10.26 / 25.09 /
#: 15.45，与用户给的 3.42 / 6.27 / 7.72 全部不符。**分母是「该列总进球数」，
#: 不是「列号」**：同一列里有几项就累加几项的进球数。
#:
#: 这与 `tg_goal_table.column_ball_mean_parts` 是同一套算法（那边一直是
#: 「各比分进球数求和」），两张表因此给出同一个球均赔。此前本模块用固定列号
#: 当分母，同一列在两段报告里是两个数（6球：3.42 vs 10.26）。
GOAL_MATRIX_ZERO_BALL_DIVISOR = 3
"""`0球` 列的分母：用户明确「0球球均赔固定该列比分除以 3」。

该列只有 `0-0` 一个比分、按实际进球数是 0（除零），所以这一列必须给一个
固定值；其余七列都按实际进球数累加，不需要（也不允许）固定值。
"""

GOAL_MATRIX_OTHER_GOALS = 7
"""三个「其它」项各按 7 球计（与 `tg_goal_table.OTHER_GOALS` 同一口径）。

它们代表「未列出的高比分」，没有确切进球数；按 7 计是与另一张表约定的统一
折算，不是按它们可能代表的任意比分。
"""

#: 分母表只保留给**自检/说明**用：`'0球'` 是真正的固定值，其余各列的值
#: 只在「该列恰好只有一项且该项进球数等于列号」时才与实际分母相等。
#: 计算路径**不再读这张表**（读它就是把「列号」当「总进球数」）。
GOAL_MATRIX_PER_GOAL_DENOM: dict[str, int] = {
    '0球': GOAL_MATRIX_ZERO_BALL_DIVISOR,
    '1球': 1, '2球': 2, '3球': 3, '4球': 4, '5球': 5, '6球': 6,
    GOAL_BUCKET_7PLUS: GOAL_MATRIX_OTHER_GOALS,
}
"""八列的**名义**进球数（仅 `0球` 是固定分母，见上）。"""


def _numeric_goals(score: str) -> int | None:
    """数字比分的主客进球数之和；「其它」项返回 None。"""
    text = str(score or '').replace(':', '-').strip()
    if text in OTHER_SCORES:
        return None
    head, _, tail = text.partition('-')
    if not head.strip().isdigit() or not tail.strip().isdigit():
        return None
    return int(head) + int(tail)


def column_goals(column: str, scores: Iterable[str]) -> int:
    """「球均赔」的分母：该列**入围项各自的进球数之和**。

    `0球` 是唯一的固定值（`GOAL_MATRIX_ZERO_BALL_DIVISOR`，用户明确要求）：
    该列只有 `0-0`，按实际进球数是 0，除零。其余各列都按实际进球数累加：

        `6球` 里放 4-2 / 3-3 / 2-4 → 6+6+6 = 18，不是 6
        `7+`  里放 5-2 + 三个「其它」→ 7+7+7+7 = 28，不是 7（也不是 4×7 之外的任何值）
        `1球` 里放 1-0 / 0-1      → 1+1 = 2，不是 1

    这套算法与 `tg_goal_table.column_ball_mean_parts` 逐位一致，两张表的同一个
    球均赔因此必然相等。用户算例的反推见 `GOAL_MATRIX_ZERO_BALL_DIVISOR` 的注释。
    """
    if column == '0球':
        return GOAL_MATRIX_ZERO_BALL_DIVISOR
    total = 0
    for score in scores:
        goals = _numeric_goals(score)
        if goals is None:
            # 三个「其它」项按 7 计（与 `tg_goal_table.OTHER_GOALS` 同一折算）。
            total += GOAL_MATRIX_OTHER_GOALS if str(score) in OTHER_SCORES else 0
        else:
            total += goals
    return total


def goal_bucket_of(score: str) -> str | None:
    """比分 -> 列名（'0球'..'6球' / '7+'）。超出 31 项全集或无法解析返回 None。

    规则（用户口径，勿改）：
      * 进球数 0..5 直接映射成对应的「N球」；
      * 进球数恰为 6 → ``6球``（如 4-2 / 2-4 / 3-3 / 5-1 / 1-5）；
      * 进球数 >= 7 → ``7+``（如 4-3 不在 31 项内，但 5-2 是 7、4-4 是 8）；
      * ``胜其它`` / ``平其它`` / ``负其它`` → 一律 ``7+``。

    最后一条是这里最容易写错的地方：三个「其它」是「未列出的高比分」，
    语义上属于 7+，不是 6。按数值硬算会把它们丢掉或塞进 6 球列。
    """
    text = str(score or '').replace(':', '-').strip()
    if text in OTHER_SCORES:
        return GOAL_BUCKET_7PLUS
    goals = _numeric_goals(text)
    if goals is None:
        return None
    if goals >= 7:
        return GOAL_BUCKET_7PLUS
    return f'{goals}球'


def direction_of(score: str) -> str:
    """比分 -> 胜/平/负（其它项按字面，数字比分按主客大小）。"""
    text = str(score or '').replace(':', '-').strip()
    if text == '胜其它':
        return '胜'
    if text == '负其它':
        return '负'
    if text == '平其它':
        return '平'
    head, _, tail = text.partition('-')
    if not head.strip().isdigit() or not tail.strip().isdigit():
        raise MatrixIntegrityError(f"[矩阵熔断] 无法判断比分方向: {score!r}")
    home, away = int(head), int(tail)
    if home > away:
        return '胜'
    if home < away:
        return '负'
    return '平'


@dataclass(frozen=True)
class GoalMatrixCell:
    """一格：一个列 x 一个方向。``scores`` 与 ``odds`` 等长且一一对应。"""

    scores: tuple[str, ...]
    odds: tuple[float, ...]

    @property
    def is_empty(self) -> bool:
        return not self.scores


@dataclass(frozen=True)
class GoalMatrixRow:
    """一行：某方向在四列上的格子。"""

    direction: str
    cells: tuple[GoalMatrixCell, ...]


@dataclass(frozen=True)
class GoalMatrixPage:
    """一页：四列 + 三行 + 整列的「均」与「球均」。

    ``column_means`` 是**整列**（跨三个方向）的赔率算术均值，不是某一行的均值：
    版式里每列只有一个「均」。它回答「这一列平均每个**投注选项**多少钱」。

    ``column_per_goal_odds`` 是同一列的**球均赔** = 该列赔率合计 ÷ 该列总球数，
    回答「这一列平均每**一个进球**多少钱」。两把尺子，互不替代：同一列里
    进球多的比分更多（3球 有 4 项、0球 只有 1 项），分母不同，数值就不同。
    分母口径见 :data:`GOAL_MATRIX_PER_GOAL_DENOM`。空列为 ``None``。
    """

    page_no: int
    columns: tuple[str, ...]
    rows: tuple[GoalMatrixRow, ...]
    column_means: tuple[float | None, ...] = ()
    column_per_goal_odds: tuple[float | None, ...] = ()


@dataclass(frozen=True)
class GoalOddsMatrix:
    """【市均前16·进球赔率矩阵】完整数据。"""

    match_id: str
    home: str
    away: str
    selected: tuple[tuple[str, float], ...]
    """入围的 (比分, 市均赔率)，按赔率升序。``len`` 可能 < 16（市均不足）。"""
    pages: tuple[GoalMatrixPage, ...]
    available_market_count: int
    """该场有真实市均报价的项数（分母，用来判断「前 16 不足」）。"""
    jc_keys: frozenset[str] = frozenset()
    """竞彩侧有价的比分集合（只做完整性提示，不参与排名）。"""
    excluded: tuple[tuple[str, float], ...] = ()
    """有真实市均但排在前 N 之外、没进表的 (比分, 市均赔率)，按赔率升序。

    表尾必须逐项点名：不写出来，读者看到大片 ``—`` 只会当成「没抓到」。
    """
    jc_only: tuple[str, ...] = ()
    """只由竞彩官方报价补进 page_avg、没有任何市场出处证据的比分。

    它们不计入分母、不参与排序、也不进「未入表」名单——只打一行日志点名。
    海伦芬 对 坎布尔 那场的 6 个 5 球格（`5-0/5-1/5-2/0-5/1-5/2-5`）就是这一档：
    page_avg 里是竞彩官方价（500.00 这类整数），被当成市均印进了「未入表」。
    """
    denominator_note: str = ''
    """分母构成的一句话（只在分母与澳客 books 键数不同时才写）。

    表尾「市均 N 项」必须能对上日志里的 `cs市均`：相等时不必解释，不等时
    用这一句说明分母由哪几块拼成（澳客 books 几项 + 外源几项）。
    """

    @property
    def is_short(self) -> bool:
        return len(self.selected) < GOAL_MATRIX_TOP_N


def build_goal_odds_matrix(
    market_odds: Mapping[str, Any],
    jc_odds: Mapping[str, Any],
    *,
    match_id: str = '',
    home: str = '',
    away: str = '',
    top_n: int = GOAL_MATRIX_TOP_N,
    jc_only: Sequence[str] = (),
    denominator_note: str = '',
) -> GoalOddsMatrix:
    """按真实市均赔率取前 N 项，装进两页四列的目标版式。

    **纯展示**：这张矩阵的目的是把「最便宜的一批报价」铺成格子给读者看，
    它不产出任何判断结论（用户 2026-12-06 已确认这是展示不是判断）。市热/
    市短、是否命中、谁是候选，一律问 `DeepSeekAnalyzer.split_hot_short`，
    不许从 `selected` / `excluded` 里读。

    ``market_odds`` 必须是**只有真实市均报价**的那些项（竞彩填充项已在调用方
    按 :func:`_market_evidenced_scores` 剔除）；本函数再兜一层：值必须能解析成
    > 1 的有限数，解析不了直接熔断，绝不跳过或补 0。

    ``jc_odds`` 目前只用于校验该比分在竞彩侧也有价（列里要显示市均赔率，
    不需要竞彩价）；缺失不影响排名。

    ``jc_only`` / ``denominator_note`` 只带呈现信息：前者是「只由竞彩补位、
    不计入市均」的比分（日志点名用），后者是分母构成的一句话（表尾用）。
    二者都不参与排序，也不影响 ``available_market_count``。
    """
    clean_market: dict[str, float] = {}
    for score, raw in (market_odds or {}).items():
        key = str(score).replace(':', '-').strip()
        if key not in set(THIRTY_ONE_SCORES):
            continue
        clean_market[key] = _parse_odds(raw, f"market_odds.{key}")
    if not clean_market:
        raise MatrixIntegrityError(
            "[矩阵熔断] 市均前16：该场无任何真实市均报价（竞彩填充项不计入）"
        )
    # 赔率升序 = 最被看好在前；同赔率按 31 项全集顺序，保证确定性
    ordered = sorted(clean_market.items(), key=lambda kv: (kv[1], _SCORE_INDEX[kv[0]]))
    selected = tuple(ordered[:top_n])
    excluded = tuple(ordered[top_n:])
    if len(selected) + len(excluded) != len(clean_market):  # pragma: no cover - 切片恒等
        raise MatrixIntegrityError(
            f"[矩阵熔断] 市均前16：入围 {len(selected)} + 未入表 {len(excluded)} "
            f"≠ 市均 {len(clean_market)}"
        )

    buckets: dict[str, list[tuple[str, float]]] = {}
    for score, odd in selected:
        bucket = goal_bucket_of(score)
        if bucket is None:  # pragma: no cover - 31 项全集都有桶
            raise MatrixIntegrityError(
                f"[矩阵熔断] 市均前16：比分 {score!r} 无法归入任何进球数列"
            )
        buckets.setdefault(bucket, []).append((score, odd))

    pages: list[GoalMatrixPage] = []
    for page_no, columns in GOAL_MATRIX_PAGE_SPECS:
        # 列均 = 该列**所有**方向的格子里实际出现的比分赔率的均值
        # （不是某一行自己的均值——整列只有一个「均」）。
        # 球均赔 = 同一个赔率合计 ÷ **该列总进球数**（该列入围项各自进球数之和；
        # `0球` 固定按 3）。分母**不是列号**：`6球` 列放三项就是 6+6+6=18，
        # `7+` 列放四项就是 7×4=28。见 `column_goals` 与用户算例反推。
        column_means: list[float | None] = []
        per_goal: list[float | None] = []
        for column in columns:
            entries = buckets.get(column, ())
            total_odds = sum(o for _s, o in entries)
            column_means.append(round(total_odds / len(entries), 2) if entries else None)
            divisor = column_goals(column, [s for s, _o in entries]) if entries else 0
            per_goal.append(round(total_odds / divisor, 2) if entries and divisor > 0 else None)
        rows: list[GoalMatrixRow] = []
        for direction in ('胜', '平', '负'):
            cells: list[GoalMatrixCell] = []
            for column in columns:
                entries = [
                    (s, o) for s, o in buckets.get(column, ())
                    if direction_of(s) == direction
                ]
                # 同格内按赔率升序，与「最被看好在前」一致
                entries.sort(key=lambda so: (so[1], _SCORE_INDEX[so[0]]))
                cells.append(
                    GoalMatrixCell(
                        scores=tuple(s for s, _o in entries),
                        odds=tuple(o for _s, o in entries),
                    )
                )
            rows.append(GoalMatrixRow(direction=direction, cells=tuple(cells)))
        pages.append(
            GoalMatrixPage(
                page_no=page_no,
                columns=tuple(columns),
                rows=tuple(rows),
                column_means=tuple(column_means),
                column_per_goal_odds=tuple(per_goal),
            )
        )

    return GoalOddsMatrix(
        match_id=match_id,
        home=home,
        away=away,
        selected=selected,
        pages=tuple(pages),
        available_market_count=len(clean_market),
        jc_keys=frozenset(str(k).replace(':', '-') for k in (jc_odds or {})),
        excluded=excluded,
        jc_only=tuple(jc_only),
        denominator_note=denominator_note,
    )


GOAL_MATRIX_EMPTY = '—'
"""空格标记：该格没有入围比分。是「无」，不是 0，绝不填赔率。"""

_GOAL_COL_MIN_WIDTH = 9
"""每列最小宽度。用户样例里最挤的一格是 ``2-1 / 3-0``（9 字符），
所以宽度不能写死 9——按全表最长单元格取，保证「不截断」而不是「硬塞」。"""


def _display_width(text: str) -> int:
    """终端显示宽度：CJK 全角字符占 2 列，**组合符 0 列**，其余占 1 列。

    等宽对齐必须按显示宽度算，不能按 ``len``——「球」在 len 里是 1，
    在终端里占 2 列，混排时整张表会歪。

    组合符记 0 列的理由见 `blade_deepseek_pipeline._display_width`：它叠在
    前一个字上、终端不占位，但 `east_asian_width` 会把它判成 1 列宽。
    """
    total = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        total += 2 if unicodedata.east_asian_width(ch) in 'WF' else 1
    return total


def _fit_display(text: str, width: int) -> str:
    """按**显示宽度**把内容居中到列宽；放不下就抛错，绝不截断。"""
    pad = width - _display_width(text)
    if pad < 0:
        raise MatrixIntegrityError(
            f"[矩阵熔断] 进球赔率矩阵单元格超宽 显示{_display_width(text)}>{width}，"
            f"拒绝截断: {text!r}"
        )
    left = pad // 2
    right = pad - left
    return ' ' * left + text + ' ' * right


def _fit(text: str, width: int) -> str:
    """把单格内容居中到列宽；放不下就抛错，绝不截断（截断会伪造数据）。"""
    return _fit_display(text, width)


def _pad_right_display(text: str, width: int) -> str:
    """按显示宽度右补空格到固定宽度（用于【胜】这类前缀，保证竖线对齐）。"""
    pad = width - _display_width(text)
    if pad < 0:
        raise MatrixIntegrityError(
            f"[矩阵熔断] 行前缀超宽 显示{_display_width(text)}>{width}: {text!r}"
        )
    return text + ' ' * pad


def _goal_column_width(matrix: GoalOddsMatrix) -> int:
    """按全表最长单元格的**显示宽度**定列宽（至少 ``_GOAL_COL_MIN_WIDTH``）。

    「均」与「球均」两行的内容也参与取最长：它们是同一张表的行，宽了就该由
    **这一个**函数把列撑开，而不是在渲染时另补空格——另补会让 ``|`` 错列。
    """
    longest = 0
    for page in matrix.pages:
        for row in page.rows:
            for cell in row.cells:
                if cell.is_empty:
                    continue
                longest = max(longest, _display_width(' / '.join(cell.scores)))
                longest = max(
                    longest, _display_width('/'.join(format(o, '.2f') for o in cell.odds))
                )
        for extra in (page.column_means, page.column_per_goal_odds):
            for value in extra:
                if value is None:
                    continue
                longest = max(
                    longest,
                    _display_width(f'{value:.2f}'),
                )
    return max(_GOAL_COL_MIN_WIDTH, longest + 2)


GOAL_MATRIX_EMPTY_LEGEND = f'{GOAL_MATRIX_EMPTY} = 该格无入围项（不是未抓取）'
"""``—`` 的唯一解释，全表只写一次（不在格子里逐个重复）。"""

GOAL_MATRIX_PER_GOAL_LEGEND = (
    '球均赔=该列赔率合计÷总球数（0球按3计，7+与其它项按7计）'
)
"""「球均」行的唯一口径说明，全表只写一次（不在格子里逐个重复）。

它解释的是**分母**，不是数值本身——每一格都印一遍「÷球数」只会把表撑满。
"""

_GOAL_NOTE_HEAD = '  注：'
_GOAL_NOTE_INDENT = ' ' * _display_width(_GOAL_NOTE_HEAD)

#: 球均赔口径句的两半：前半是公式，后半是分母特例。合成一行放不下就折行——
#: 表宽由最长的比分格决定，最窄时 35 列（三页版式最后一页只有 6球/7+ 两列），
#: 塞一行必然溢出。
#: ``GOAL_MATRIX_PER_GOAL_LEGEND`` 就是这两半拼接，不另写一份全文。
#:
#: 分母写「该列总球数」而**不是列号**：`GOAL_MATRIX_ZERO_BALL_DIVISOR` 与
#: `column_goals` 的注释里有完整反推（用户算例是 61.53÷18，不是 ÷6）。
#: 这一行的宽度上限是 35 列（最窄一页只有 6球/7+ 两列），所以写成
#: 「÷总球数」而不是「÷该列总球数」（后者 36 列，正好超出 1 列）；
#: 「总球数」在这套口径里就是「该列各项进球数之和」。
_GOAL_PER_GOAL_CLAUSE = '球均赔=该列赔率合计÷总球数'
_GOAL_PER_GOAL_DENOM_CLAUSE = '（0球按3计，7+与其它项按7计）'
assert GOAL_MATRIX_PER_GOAL_LEGEND == _GOAL_PER_GOAL_CLAUSE + _GOAL_PER_GOAL_DENOM_CLAUSE


def _per_goal_legend_lines(prefix: str, table_width: int) -> list[str]:
    """球均赔口径：一行放得下就一行，放不下就在两个分句之间折行。

    三页版式下最窄的一页只有 2 列（6球/7+），表宽降到 35 列；所以公式句
    写成「球均赔=该列赔率合计÷总球数」（26 列）而不是重复一遍「该列」——
    加 6 列缩进后 32 列，与后半句（6+29=35）都刚好落在表宽内，两行都不越界。
    写全「÷该列总球数」会让第一行变 36 列，比表格右边框还宽 1 列。
    """
    whole = prefix + _GOAL_PER_GOAL_CLAUSE + _GOAL_PER_GOAL_DENOM_CLAUSE
    if _display_width(whole) <= table_width:
        return [whole]
    return [
        prefix + _GOAL_PER_GOAL_CLAUSE,
        _GOAL_NOTE_INDENT + _GOAL_PER_GOAL_DENOM_CLAUSE,
    ]


def _jc_only_scores(
    rec: Mapping[str, Any] | None, market: Mapping[str, Any],
) -> list[str]:
    """page_avg 里只由竞彩补位、没有任何市场出处证据的比分（31 项顺序）。

    它们**不计入市均分母、不参与排序、不进「未入表」名单**，只打一行日志点名。
    判据来自 :func:`_market_evidenced_scores`；无从判断（老记录）时返回空表。
    """
    evidenced = _market_evidenced_scores(rec)
    if evidenced is None:
        return []
    keys = {str(s).replace(':', '-').strip() for s in (market or {})}
    return [
        score for score in THIRTY_ONE_SCORES
        if score in keys and score not in evidenced
    ]


def _market_denominator_note(
    rec: Mapping[str, Any] | None, market_keys: Sequence[str],
) -> str:
    """分母构成的一句话：只在「市均 N 项」与澳客 books 键数不同时才写。

    表尾的 N 必须能和日志里的 `cs市均`（= ``len(correct_score_books_avg)``）
    对上。数量相等时无需解释（构成可以不同：分母里可以有外源补的项，澳客也
    可以有不在竞彩 31 项内的键）；不等时说清分母由哪几块拼成——澳客 books
    键内几项 + 外源几项，以及澳客另几个键为何不计入。
    """
    books = _books_market_keys(rec)
    if not books:
        return ''
    keys = {str(k).replace(':', '-').strip() for k in market_keys}
    total = len(keys)
    books_in_pool = books & set(THIRTY_ONE_SCORES)
    from_books = len(books_in_pool & keys)
    from_external = total - from_books
    books_outside_pool = len(books - set(THIRTY_ONE_SCORES))
    if len(books) == total and not books_outside_pool and not from_external:
        return ''
    note = f"{_GOAL_NOTE_HEAD}分母 {total} 项 = 澳客 books {len(books)} 键内 {from_books} 项"
    if from_external:
        note += f" + 外源 {from_external} 项"
    if books_outside_pool:
        note += f"（澳客另 {books_outside_pool} 键不在竞彩31项内，不计入）"
    return note


def _goal_matrix_tail_note(
    matrix: GoalOddsMatrix, *, table_width: int, has_empty: bool,
) -> list[str]:
    """表尾注：截断时逐项点名未入表的比分；有空格时解释一次 ``—``。

    注释在网格**之外**（不含 ``|``），按表的显示宽度换行——放不下就折行，
    绝不缩成「等 N 项」。
    """
    total = matrix.available_market_count
    if total != len(matrix.selected) + len(matrix.excluded):
        raise MatrixIntegrityError(
            f"[矩阵熔断] 市均前16：市均 {total} 项 ≠ 入围 {len(matrix.selected)}"
            f" + 未入表 {len(matrix.excluded)}"
        )
    lines: list[str] = []
    if matrix.excluded:
        current = (
            f"{_GOAL_NOTE_HEAD}市均 {total} 项，按赔率取前 {len(matrix.selected)}；"
            f"未入表 {len(matrix.excluded)} 项："
        )
        fresh = True
        tokens = [f'{score} {odd:.2f}' for score, odd in matrix.excluded]
        for index, token in enumerate(tokens):
            if index < len(tokens) - 1:
                token += ' /'
            candidate = current + token if fresh else f'{current} {token}'
            if _display_width(candidate) > table_width and current.strip():
                lines.append(current)
                candidate = _GOAL_NOTE_INDENT + token
            current, fresh = candidate, False
        lines.append(current)
    elif matrix.is_short:
        lines.append(
            f"{_GOAL_NOTE_HEAD}真实市均仅 {total} 项，前 16 不足"
            f"（已按实际 {len(matrix.selected)} 项出表）"
        )
    if has_empty:
        lines.append(
            (_GOAL_NOTE_INDENT if lines else _GOAL_NOTE_HEAD) + GOAL_MATRIX_EMPTY_LEGEND
        )
    lines.extend(
        _per_goal_legend_lines(_GOAL_NOTE_INDENT if lines else _GOAL_NOTE_HEAD, table_width)
    )
    if matrix.denominator_note:
        lines.append(matrix.denominator_note)
    return lines


def format_goal_odds_matrix_tg(matrix: GoalOddsMatrix, max_len: int = 4096) -> list[str]:
    """渲染【市均前16·进球赔率矩阵】，两页用 ``\\x0c`` 分隔。

    **当前无报告挂载点**（用户 2026-12-06 要求关闭 TG 报告里的这一段，
    `emit_pipeline_deepseek_tg_report` 里的挂载已删）。渲染器本体保留，
    它是「市均前 N 铺 0..7+ 列 + 均/球均赔」这份版式与分母口径的定义。

    版式严格照用户给的样子：每页一行标题、一行列头、一行「均」，
    然后【胜】【平】【负】三行，每行两行（比分行 + 赔率行）。
    纯文本等宽，不用 markdown 表格（TG 不渲染）。

    【关键：空格是 ``—``，不是 0】
    某格没有入围比分时，比分行与赔率行都显示 ``—``；列均也显示 ``—``。
    绝不用 0 或 0.00 表示「无」。
    """
    if isinstance(max_len, bool) or not isinstance(max_len, int) or max_len <= 0:
        raise MatrixIntegrityError(f"[矩阵熔断] Telegram 分页上限非法: {max_len!r}")

    header_name = f"{matrix.home or '主队'} 对 {matrix.away or '客队'}"
    title = f"【市均前16·进球赔率矩阵】 {header_name}".rstrip()
    width = _goal_column_width(matrix)

    pages: list[str] = []
    for page in matrix.pages:
        span = f"{page.columns[0].rstrip('球')}-{page.columns[-1]}"
        lines = [title, f"第{page.page_no}页 {span}"]
        # 列头行
        head = _pad_right_display('  进球', 6) + '|' + '|'.join(_fit(col, width) for col in page.columns) + '|'
        lines.append(head)
        # 「均」行
        # 单位在行标签（`均`）上，格子里只放数字——与 `市均前15·进球赔率矩阵`
        # 同一口径（用户 2026-11-28：单位提到表头，不逐格重复）。
        mean_cells = []
        for mean in page.column_means:
            text = GOAL_MATRIX_EMPTY if mean is None else f'{mean:.2f}'
            mean_cells.append(_fit(text, width))
        lines.append(_pad_right_display('    均', 6) + '|' + '|'.join(mean_cells) + '|')
        # 「球均」行：紧贴「均」行下方，标签同样右对齐到 6，格子同样走 _fit，
        # 所以竖线位置由 _goal_column_width 统一决定，不另定宽。
        per_goal_cells = []
        for per_goal in page.column_per_goal_odds:
            text = GOAL_MATRIX_EMPTY if per_goal is None else f'{per_goal:.2f}'
            per_goal_cells.append(_fit(text, width))
        lines.append(_pad_right_display('  球均', 6) + '|' + '|'.join(per_goal_cells) + '|')
        # 三行 x 两行
        for row in page.rows:
            score_cells = []
            odds_cells = []
            for cell in row.cells:
                if cell.is_empty:
                    score_cells.append(_fit(GOAL_MATRIX_EMPTY, width))
                    # 空格的下半行留空：上半行的「—」已经说明了「无」，
                    # 下半行再写一个「—」会让人以为这里有个赔率值叫「—」。
                    odds_cells.append(' ' * width)
                else:
                    score_cells.append(_fit(' / '.join(cell.scores), width))
                    odds_cells.append(
                        _fit('/'.join(format(o, '.2f') for o in cell.odds), width)
                    )
            lines.append(_pad_right_display(f'【{row.direction}】', 6) + '|'
                         + '|'.join(score_cells) + '|')
            lines.append(' ' * 6 + '|' + '|'.join(odds_cells) + '|')
        pages.append('\n'.join(lines))

    note_lines = _goal_matrix_tail_note(
        matrix,
        table_width=_display_width(head),
        has_empty=any(GOAL_MATRIX_EMPTY in page for page in pages),
    )
    if note_lines:
        pages[-1] = pages[-1] + '\n' + '\n'.join(note_lines)
    for page in pages:
        for line in page.splitlines():
            if len(line) > max_len:
                raise MatrixIntegrityError(
                    f"[矩阵熔断] 进球赔率矩阵单行超长 {len(line)}>{max_len}，拒绝截断"
                )
    return pages


def format_goal_odds_matrix_messages(
    rec: Mapping[str, Any] | None,
    match_id: str | None = None,
    max_len: int = 4096,
) -> list[str]:
    """生产入口：记录 -> 两页进球赔率矩阵（``\\x0c`` 分隔，send_tg 会切成两条）。

    **当前无报告挂载点**（用户 2026-12-06 要求关闭 TG 报告里的这一段，
    `emit_pipeline_deepseek_tg_report` 里的挂载已删）。本体保留：它是
    「市均前 N 铺 0..7+ 列 + 球均赔分母」这套口径的唯一实现，四个测试文件
    二十多处直调在守它（分母只认市场出处、竞彩独有格不计入、截断披露、
    球均赔分母）。

    市均口径由 :func:`_market_evidenced_scores` 单点定义：``page_avg`` 里没有
    市场出处证据的比分（竞彩官方补位的格子）不计入分母、不参与排序、不进
    「未入表」名单，只在这里打一行日志点名。
    """
    record = rec if isinstance(rec, Mapping) else {}
    resolved_id = match_id or str(
        record.get('id') or record.get('match') or record.get('cn_name') or ''
    )
    try:
        market = market_odds_from_rec(record)
    except MatrixIntegrityError as exc:
        return [f"【市均前16·进球赔率矩阵】\n  未形成（{exc}）"]
    unpriced = set(_jc_filled_scores(record))
    jc_only = _jc_only_scores(record, market)
    if jc_only:
        print(
            f"📉 [市均前16] 竞彩独有 {len(jc_only)} 格不计入市均: "
            + '/'.join(jc_only)
        )
    real_market = {s: v for s, v in market.items() if s not in unpriced}
    jc = {}
    try:
        jc = jc_scores_from_rec(record)
    except MatrixIntegrityError:
        jc = {}
    home = str(record.get('home') or record.get('home_team') or '')
    away = str(record.get('away') or record.get('away_team') or '')
    try:
        matrix = build_goal_odds_matrix(
            real_market, jc, match_id=resolved_id, home=home, away=away,
            jc_only=jc_only,
            denominator_note=_market_denominator_note(record, list(real_market)),
        )
    except MatrixIntegrityError as exc:
        return [f"【市均前16·进球赔率矩阵】\n  未形成（{exc}）"]
    pages = format_goal_odds_matrix_tg(matrix, max_len=max_len)
    return ['\x0c'.join(pages)]


def format_matrices_tg_messages(
    rec: Mapping[str, Any] | None,
    match_id: str | None = None,
    max_len: int = 4096,
) -> list[str]:
    """生产入口：记录 -> 可发送的 TG 消息列表；失败时给一段「未形成（原因）」。

    **当前不进 TG 报告**：用户 2026-12-06 要求关闭报告里的 ``🎯【比分矩阵】``
    整段，装配点（``build_deepseek_only_tg_sections`` 与
    ``app_v84_hermes.emit_pipeline_deepseek_tg_report``）都已删除。本体保留：
    它是「记录形状 -> 31 项矩阵」的唯一适配口，模块自检与十余份测试直调它
    核对未形成文案与分页，删掉会把那些守卫一并废掉。

    矩阵层的 MatrixIntegrityError 在这里被翻译成报告已有的
    「未形成（原因）」口径，其余段落不受影响；绝不打印半张表。

    heat_seats 口径脚注（``HEAT_SEATS_DEFINITION_NOTE``）**只挂末页**：
    它解释的是「热」这一列，而三页共用同一张表头、同一列的语义。挂在每一页
    末尾时，同一句解释在一份报告里出现三次（实测 3×），而读者翻到第 2 页
    也已经从第 1 页读过了。末页是读者读完这一整段的最后一行，把口径留在这里，
    既没有丢信息，也没有重复。
    """
    try:
        bundle = build_matrices_from_rec(rec, match_id=match_id)
    except MatrixIntegrityError as exc:
        return [f"🎯【比分矩阵】\n  未形成（{exc}）"]
    pages = format_matrices_telegram(bundle, max_len=max_len)
    # 末页带脚注，其余页原样：跨页的重复不是「重挂表头」，而是一整句解释。
    return [
        f"{page}\n\n  · {HEAT_SEATS_DEFINITION_NOTE}" if index == len(pages) - 1 else page
        for index, page in enumerate(pages)
    ]


if __name__ == "__main__":
    # 构造完整 31 项比分测试样本
    sample_market_avg = {sc: round(6.5 + idx * 1.4, 2) for idx, sc in enumerate(THIRTY_ONE_SCORES)}
    sample_jc = {
        sc: {
            "odds": round(sample_market_avg[sc] + ((idx % 5) - 2) * 0.35, 2),
            "heat_seats": (idx % 6) + 1,
        }
        for idx, sc in enumerate(THIRTY_ONE_SCORES)
    }
    res = build_score_matrices("M20261126_31", sample_market_avg, sample_jc)
    print(format_matrices_markdown(res))
    print()
    print(f"Telegram 分页块数: {len(format_matrices_telegram(res))}")
