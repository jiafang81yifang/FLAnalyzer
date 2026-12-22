"""四道护栏 + 五阶段清算中已定义的两个阶段：纯函数实现。

本模块只做判定，不碰 IO、不做网络、不引入 streamlit / pandas / requests / torch。
输入是结构化字典，输出是判定结果字典。方向语义的约束写在下面。

方向约束（用户 2026-11-26 裁决）
--------------------------------
1. ``direction`` 永远单一（``'H'`` / ``'D'`` / ``'A'`` 之一）。
2. 护栏 2（2 倍邻近 / 1.35 均势）与护栏 4（ΔW 降级）**只输出风险标记**：
   不修改 ``direction``，不在任何推荐集合里塞入第二个胜平负方向。
3. 护栏 1 是宪法级否决（``一票否决，覆盖微观``），它是唯一允许改写
   ``direction`` 的护栏，且只改写成**一个**方向。
4. 护栏 3 只调权重并剥夺首选资格，从不改方向。
5. Overkill 只在比分方向与已锁定 ``direction`` 一致时激活候选池，
   方向不一致时只记录不采纳。

量纲（务必先读）
----------------
* **Δ（渠道均差）**：按规范 §0.1 的定义 ``Δ = 市均赔率 − 竞彩官方赔率``，
  单位是**赔率**，不是百分点。本模块所有 Δ 入参（``abs_deltas`` 的三向均值、
  ``score_deltas`` 的逐比分有符号值）都按这个量纲读取，
  ``+0.50`` / ``-0.50`` / ``+20.0`` 这些阈值也都在这个量纲上比较。
* **ΔW（护栏 4 的首/次权差）**：来自引擎 ``_score_weight`` 的 ``total``，
  那是 **0–1 尺度**（``theory/100 + market/100`` 再加 0.01/0.02 步长修正）。
  规范写的 ``ΔW < 5.0`` 是**百分点**，所以在 0–1 尺度上必须
  ``delta_w_pp = delta_w_raw * 100`` 之后再与 5.0 比较。
  直接拿 0–1 的 ``delta_w_raw`` 比 5.0 会恒真（实测 400 组有效 payload
  全部命中），每一场都会被钉到 0.60 置信度。

五阶段清算的范围
----------------
规范 §0.3 逐字给出的只有「阶段 1 ``MIN_ABS_DIFF_LOCK``」与
「阶段 2 ``TRUE PROTECTION``（含 Overkill Protocol）」两个阶段；
阶段 3–5 在本轮规范里没有任何文字定义，因此本模块**不发明**它们，
只实现有定义的两个阶段。
"""
from __future__ import annotations

import dataclasses
import math
import re
from typing import Any

# --------------------------------------------------------------------------- #
# 常量表：**只保留结构性定义**；判据阈值一律由本场分布给出
# --------------------------------------------------------------------------- #
# 历史：这一段曾是一整排与场次无关的阈值——`TIER_DOMINANCE_THRESHOLD = 2`、
# `NEIGHBORHOOD_RATIO_THRESHOLD = 2.0`、`EVEN_MATCH_ABS_RATIO_THRESHOLD = 1.35`、
# `HEAT_SEAT_THRESHOLD = 4`、`TRAP_DELTA_THRESHOLD = 0.50`、
# `TRAP_WEIGHT_FACTOR = 0.20`、`CONFIDENCE_DELTA_W_THRESHOLD_PP = 5.0`、
# `DECAYED_CONFIDENCE = 0.60`、`PROTECTION_MULTIPLIER_BASE = 2.50`、
# `PROTECTION_DELTA_THRESHOLD = -0.50`、`OVERKILL_DELTA_THRESHOLD = 20.0`，
# 外加两份写死的比分清单（`PROTECTION_CORE_SCORES` / `OVERKILL_SCORES`）。
# 它们与用户 2026-12-11 的裁决直接冲突：同一个「+0.50」「4 席」「2.0 倍」在
# 不同场次上含义完全不同，固定刻度把「本场相对位置」丢掉了。
#
# 现在每个判据的阈值都由**本场输入**现算（分位 / 次序 / 等分份额），
# 标不出就返回 `status='undecidable'` 并点名缺什么——不换新常量、不猜。
#
# 保留的只有**词汇与结构**：否决标记字符串、方向↔桶映射、通道别名、聚合桶。
# 这些不是阈值，是「哪个词指哪个东西」的定义，删掉会让同一个比分有两个名字。

#: 规范要求的两个具名否决标记（逐字，供下游按字符串识别）。
VETO_TIER_DOMINANCE_WIN = 'V16_31_Fundamental_Tier_Dominance_Win'
VETO_TIER_DOMINANCE_LOSS = 'V16_31_Fundamental_Tier_Dominance_Loss'

#: 未命中任何否决时的 ``veto_action``（沿用引擎既有取值，不得改动）。
VETO_NONE = 'NONE'

#: 判据标不出时的状态值。与 ``skipped``（没给输入）分开：这是「给了输入，
#: 但本场分布不足以定出门槛」，调用方必须按 degraded 披露。
STATUS_UNDECIDABLE = 'undecidable'

#: 联赛压力权重缺省时的来源标记（C4 唯一允许「取不到就当 0」的地方）。
LEAGUE_PRESSURE_SOURCE_UNAVAILABLE = 'unavailable'

#: 联赛 → 压力权重。默认空字典：没有可靠来源，查不到就如实报缺。
LEAGUE_PRESSURE_WEIGHTS: dict[str, float] = {}

#: 护栏 3 的**展示**窗口：回显「市均最便宜的那批」有多少行给读者看。
#: 它**不参与**席位计数与任何判定——席位来自 `split_hot_short` 的市热组
#: （用户 2026-12-06）。这里留着一个整数是「显示多少行」这个版式选择，
#: 不是判据刻度；换掉它不会改变任何结论。
HEAT_SEAT_WINDOW = 8

#: 分位阶：判据门槛取本场分布的**上四分位**（「显著偏高」那一档）。
#: 它是秩位比例，不是赔率刻度，所以对场次尺度不敏感。
UPPER_QUANTILE = 0.75

#: 分位阶：判据门槛取本场分布的**下四分位**（「显著偏低」那一档）。
LOWER_QUANTILE = 0.25

#: 标定所需的最少样本数（三向 / 三个以上逐比分）。
MIN_CALIBRATION_SAMPLES = 3


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def _pstdev(values: Sequence[float]) -> float:
    """总体标准差（本场就是全部样本，不做无偏修正）。"""
    if not values:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def _quantile(values: Sequence[float], q: float) -> float:
    """线性插值分位数（与 numpy 默认 method='linear' 同形）。"""
    ordered = sorted(float(v) for v in values)
    if not ordered:
        raise ValueError('empty')
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


#: PAR-9 已落地的禁用词表：风险陈述里不得出现任何选号指引。
PICK_LANGUAGE = ('首选', '次选', '双选', '强推', '推荐')

#: 护栏 3 命中时对外的那句风险陈述。
#:
#: 刻意不含 PAR-9 的五个词里的任何一个字，也不靠近义替换绕过：这里说的是
#: 「优先资格」，即这些比分的排队位置被降级，而不是「换一个选号建议」。
#: 渲染侧（报告 / TG 段落）有独立扫描，靠本模块的否定式豁免躲不过去。
TRAP_RISK_NOTE = '热度与通道均差背离，相关比分已失去优先资格'

#: 方向 → 赛果桶，以及桶 → 方向。
BUCKET_OF_DIRECTION = {'H': 'home', 'D': 'draw', 'A': 'away'}
DIRECTION_OF_BUCKET = {'home': 'H', 'draw': 'D', 'away': 'A'}
DIRECTIONS = ('H', 'D', 'A')

#: 通道名：规范写 Home/Away，引擎写 WIN/LOSS，矩阵写 胜/平/负。
#: ``|ΔHome| = |Δ_WIN| = |Δ_胜|``，``|ΔAway| = |Δ_LOSS| = |Δ_负|``，平局不参与比值。
HOME_CHANNEL_LABEL = '胜'
DRAW_CHANNEL_LABEL = '平'
AWAY_CHANNEL_LABEL = '负'

#: ``abs_deltas`` 接受的写法 -> 通道。中文是主口径。
#:
#: 三种非中文写法里，**只有小写那一组是矩阵模块的真实字段名**：
#: ``score_matrices.ChannelAbsSummary`` 声明的是 ``win_mean_abs_delta`` /
#: ``draw_mean_abs_delta`` / ``loss_mean_abs_delta``（全小写）。集成契约 §1.1
#: 要求直接接受注入的 ``ChannelAbsSummary``，所以这三个必须认。
#:
#: ``WIN`` / ``DRAW`` / ``LOSS`` 与首字母大写的 ``WIN_mean_abs_delta`` 一组是
#: **本模块自定义的别名**，对应矩阵模块 ``CompleteScoreMatrices.channel_abs_summary``
#: 那个旧字典形状的便利属性 —— 它不是 ``ChannelAbsSummary`` 本体。
#:
#: 同一通道给了多种写法且数值不一致时**报冲突**，不静默挑一个。
CHANNEL_ALIASES: dict[str, str] = {
    # 中文主口径
    '胜': HOME_CHANNEL_LABEL,
    '平': DRAW_CHANNEL_LABEL,
    '负': AWAY_CHANNEL_LABEL,
    # 矩阵模块 ChannelAbsSummary 的真实字段名（小写，dataclass 本体与 asdict）
    'win_mean_abs_delta': HOME_CHANNEL_LABEL,
    'draw_mean_abs_delta': DRAW_CHANNEL_LABEL,
    'loss_mean_abs_delta': AWAY_CHANNEL_LABEL,
    # 本模块自定义别名：矩阵模块 channel_abs_summary 的旧字典形状
    'WIN_mean_abs_delta': HOME_CHANNEL_LABEL,
    'DRAW_mean_abs_delta': DRAW_CHANNEL_LABEL,
    'LOSS_mean_abs_delta': AWAY_CHANNEL_LABEL,
    # 本模块自定义别名：裸方向名
    'WIN': HOME_CHANNEL_LABEL,
    'DRAW': DRAW_CHANNEL_LABEL,
    'LOSS': AWAY_CHANNEL_LABEL,
}

#: 聚合比分两种写法 -> 赛果桶（与引擎 ``AGGREGATE_ALIASES`` 同义）。
AGGREGATE_BUCKETS = {
    '胜其它': 'home', '胜其他': 'home',
    '平其它': 'draw', '平其他': 'draw',
    '负其它': 'away', '负其他': 'away',
}

_SCORE_PATTERN = re.compile(r'(\d+)\s*-\s*(\d+)')


class GuardrailInputError(ValueError):
    """比值类护栏的分母不可用。

    单独定义异常类型，是为了让调用方能区分「输入缺项」与「数学上无定义」，
    而不是靠一个 0.0 兜底糊过去。
    """


# --------------------------------------------------------------------------- #
# 基础工具（不猜测、不补默认值）
# --------------------------------------------------------------------------- #
def _finite(value: Any) -> float | None:
    """把输入转成有限浮点；不接受 bool / 非数值 / NaN / inf，失败返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str):
        try:
            result = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(result):
        return None
    return result


def _cs_key(score: Any) -> str:
    """比分归一：``2:1`` / ``2 - 1`` / ``2-1`` 都成 ``2-1``。"""
    return str(score).replace('：', '-').replace(':', '-').replace(' ', '').strip()


def _parse_score(score: Any) -> tuple[int, int] | None:
    match = _SCORE_PATTERN.fullmatch(_cs_key(score))
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def _score_bucket(score: Any) -> str:
    """比分 -> ``'home'`` / ``'draw'`` / ``'away'``；无法判定返回空串。

    与引擎 ``_score_bucket`` 同义（结构性判定 + 聚合别名），但**不 import** 引擎：
    引擎所在分支已冻结并 repin，跨分支 import 会让那条 pin 失效。
    """
    text = _cs_key(score)
    aggregate = AGGREGATE_BUCKETS.get(text)
    if aggregate:
        return aggregate
    parsed = _parse_score(text)
    if parsed is None:
        return ''
    home_goals, away_goals = parsed
    if home_goals > away_goals:
        return 'home'
    if home_goals == away_goals:
        return 'draw'
    return 'away'


def _is_aggregate(score: Any) -> bool:
    return _cs_key(score) in AGGREGATE_BUCKETS


def _missing(field: str, reason: str) -> dict[str, Any]:
    return {'kind': 'missing', 'field': field, 'reason': reason}


def _invalid(field: str, reason: str) -> dict[str, Any]:
    return {'kind': 'invalid', 'field': field, 'reason': reason}


def _route(block: dict[str, Any], issue: dict[str, Any]) -> None:
    """把 ``_missing`` / ``_invalid`` 的返回值投进对应列表。

    「字段没给」与「字段给了但数学上无定义」是两件事，调用方需要分开处理：
    前者说明上游还没接，后者说明数据本身有问题。混在一个列表里会让
    「分母为 0」看起来像「还没接数据」。
    """
    key = 'missing' if issue.get('kind') == 'missing' else 'invalid'
    block[key].append({'field': issue.get('field', ''), 'reason': issue.get('reason', '')})


def _channel_pairs(abs_deltas: Any) -> tuple[list[tuple[str, Any]], dict[str, Any] | None]:
    """把入参摊平成 ``[(键写法, 原始值)]``，只取通道相关字段。

    支持三种真实交付方式：

    * ``dict``（键可以是中文 / 小写字段名 / 大写别名）
    * ``score_matrices.ChannelAbsSummary`` 这类 **dataclass 实例**
    * 任意带同名属性的对象

    dataclass 走 ``dataclasses.fields`` 逐字段 ``getattr``，**不用** ``dataclasses.asdict``：
    asdict 会把 ``min_channel: str`` / ``win_count: int`` / ``channel_spread: float``
    一并倒进判定路径，那些字段与三向 |Δ| 无关，靠「未知键忽略」放行属于运气而不是设计。
    """
    if isinstance(abs_deltas, dict):
        return [(str(key), value) for key, value in abs_deltas.items()], None
    if abs_deltas is None:
        return [], _missing('abs_deltas', 'abs_deltas 缺失')
    if dataclasses.is_dataclass(abs_deltas) and not isinstance(abs_deltas, type):
        names = [field.name for field in dataclasses.fields(abs_deltas)]
        return [(name, getattr(abs_deltas, name, None)) for name in names], None
    # 非 dataclass 但带同名属性的普通对象：只取已知的通道字段，不扫 __dict__。
    present = [name for name in CHANNEL_ALIASES if hasattr(abs_deltas, name)]
    if present:
        return [(name, getattr(abs_deltas, name, None)) for name in present], None
    return [], _missing('abs_deltas', 'abs_deltas 缺失或类型不受支持（需要字典或 ChannelAbsSummary）')


def _positive_channel_deltas(abs_deltas: Any) -> tuple[dict[str, float], dict[str, Any] | None]:
    """校验三向 |Δ| 并返回 ``{胜,平,负: 正值}``；不合格时返回问题描述。

    比值类护栏要求三向都 **> 0**：分母为 0 的比值只能靠 ``1e-9`` 之类的隐含
    兜底才算得出来，那正是零兜底约束禁止的东西。这里与引擎 ``pairwise_vote``
    的处理保持一致——宁可直接拒绝，也不编一个比值。

    输入既可以是字典，也可以是 ``score_matrices.ChannelAbsSummary`` dataclass 实例
    （集成契约 §1.1 要求直接接受注入的它）。两条路径汇到同一套校验与冲突检测。
    """
    pairs, issue = _channel_pairs(abs_deltas)
    if issue:
        return {}, issue
    # 先按别名把各种写法归到三个通道；同一通道出现互相矛盾的写法就报冲突。
    resolved: dict[str, float] = {}
    for raw_key, raw_value in pairs:
        channel = CHANNEL_ALIASES.get(str(raw_key).strip())
        if channel is None:
            continue
        value = _finite(raw_value)
        if value is None:
            return {}, _invalid(f'abs_deltas.{raw_key}', f'abs_deltas.{raw_key} 非有限数值: {raw_value!r}')
        if channel in resolved and resolved[channel] != value:
            return {}, _invalid(
                f'abs_deltas.{raw_key}',
                f'通道 {channel} 被多种写法赋了不同数值（{resolved[channel]!r} vs {value!r}）',
            )
        resolved[channel] = value
    values: dict[str, float] = {}
    for label in (HOME_CHANNEL_LABEL, DRAW_CHANNEL_LABEL, AWAY_CHANNEL_LABEL):
        if label not in resolved:
            return {}, _missing(f'abs_deltas.{label}', f'abs_deltas.{label} 缺失')
        value = resolved[label]
        if value <= 0:
            return {}, _invalid(
                f'abs_deltas.{label}',
                f'abs_deltas.{label} 必须 > 0（0 分母的比值只能靠兜底算出来）: {value!r}',
            )
        values[label] = value
    return values, None


def _signed_deltas(score_deltas: Any) -> tuple[dict[str, float], list[dict[str, Any]], list[dict[str, Any]]]:
    """把逐比分 Δ 表归一成 ``{score: float}``，同时回收缺项与不可解析项。"""
    values: dict[str, float] = {}
    missing: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    if not isinstance(score_deltas, dict):
        missing.append({'field': 'score_deltas', 'reason': 'score_deltas 缺失或不是字典'})
        return {}, missing, invalid
    for raw_score, raw_delta in score_deltas.items():
        score = _cs_key(raw_score)
        delta = _finite(raw_delta)
        if not score or delta is None:
            invalid.append({'field': f'score_deltas.{raw_score}', 'reason': '比分或 Δ 不可解析'})
            continue
        values[score] = delta
    return values, missing, invalid


#: 「否定—剥夺」结构：这些子句在**剥夺**资格，与「不做推荐」同类，
#: 扫描前整段剔除，避免把合法的否定陈述误判成选号指引。
#:
#: 只在自检层当安全网用 —— 面向用户的文案本身仍不该含被禁词字
#: （PAR-9 的输出扫描在渲染侧还有一道，靠豁免躲不过去）。
#: 每一条都以子句终止符为右边界，避免 `不得` 之类吞掉同一句后半段真正的指引。
NEGATION_CLAUSE_PATTERNS = (
    r'不具备[^，。；,;！!？?]*?资格',
    r'不满足[^，。；,;！!？?]*?条件',
    r'失去[^，。；,;！!？?]*?资格',
    r'不得[^，。；,;！!？?]*',
    r'禁止[^，。；,;！!？?]*',
    r'排除[^，。；,;！!？?]*',
)
#: 「拒绝给建议」的几个固定整串，同样是合法用法。
NEGATION_PHRASES = ('不做任何选择建议', '不做推荐', '不推荐')


def pick_language_violations(text: Any) -> list[str]:
    """返回文本中出现的 PAR-9 禁用词；空列表表示这是一句纯风险陈述。

    「否定—剥夺」结构（``不具备…资格`` / ``不满足…条件`` / ``失去…资格`` /
    ``不得…`` / ``禁止…`` / ``排除…``）与 ``不做推荐`` / ``不推荐`` 一样，
    是在**剥夺**资格而不是给予指引，扫描前整段剔除。

    剔除是按匹配区间挖掉，不是整句丢弃：``1-0 不具备首选资格，建议首选 2-0``
    会剩下后半句，``建议首选`` 照样被抓住 —— 豁免不能变成把扫描关掉。
    """
    cleaned = str(text or '')
    for pattern in NEGATION_CLAUSE_PATTERNS:
        cleaned = re.sub(pattern, '', cleaned)
    for phrase in NEGATION_PHRASES:
        cleaned = cleaned.replace(phrase, '')
    return [word for word in PICK_LANGUAGE if word in cleaned]


# --------------------------------------------------------------------------- #
# 联赛字段可靠性（C7：本轮按 check_then_decide 判为不可靠）
# --------------------------------------------------------------------------- #
def resolve_league_pressure(league_name: str | None) -> tuple[float | None, str]:
    """查联赛压力权重，返回 ``(weight, source)``。

    ``LEAGUE_PRESSURE_WEIGHTS`` 默认空字典——全仓库**没有任何** ``league_pressure``
    数据源。历史实现在这里 `return 0.0`，于是「没有数据」和「压力恰好为 0」在
    返回值里长得一模一样，下游只能靠 `source` 字符串去猜。用户 2026-12-11 裁决
    不许留这种默认值：查不到就返回 **`None`**，让调用方必须显式处理缺项。

    ``source`` 同时给出两个可区分的值：
    * ``'table'`` —— 表里有这一项；
    * ``'unavailable'`` —— 没有数据源（不是 0，是「不知道」）。
    """
    if not isinstance(league_name, str) or not league_name.strip():
        return None, LEAGUE_PRESSURE_SOURCE_UNAVAILABLE
    weight = _finite(LEAGUE_PRESSURE_WEIGHTS.get(league_name.strip()))
    if weight is None:
        return None, LEAGUE_PRESSURE_SOURCE_UNAVAILABLE
    return weight, 'table'


def is_high_entropy_league(league_name: str | None) -> tuple[bool | None, str]:
    """该联赛是否为「高熵」，**本模块判不出**（返回 ``None``，不是 ``False``）。

    历史实现**恒返回 ``(False, "unavailable")``**：那是一个写死的结论——不管
    哪个联赛都答「不是高熵」。用户 2026-12-11 裁决不许把缺失伪装成否定结论，
    所以改成答「判不出」：

    * 返回值 ``None`` = 本模块无法判定，**不等于**「不是高熵」；
    * 原因（实测）：``league_name`` 在本仓库是自由中文文本，写入时取
      ``match_record.get('league', match_record.get('league_name', ''))``，
      缺省填充 ``'未知联赛'`` / ``'竞彩赛事'``，不是受控词表。没有可信词表就
      没法把某个联赛稳定识别成「高熵」。

    想接电必须先有受控词表；在那之前，任何「荷甲算高熵」的白名单都是硬编码。
    """
    del league_name  # 参数保留是为了钉住未来接线时的签名形状
    return None, LEAGUE_PRESSURE_SOURCE_UNAVAILABLE


# --------------------------------------------------------------------------- #
# 护栏 1：宏观基本面宪法级边界
# --------------------------------------------------------------------------- #
def guardrail_1_macro_dominance(
    tier_diff: Any = None, tier_threshold: Any = None,
) -> dict[str, Any]:
    """``tier_diff`` 一票否决：档位差达到**调用方显式给的**门槛时锁定方向。

    ## 为什么门槛必须由调用方给

    `tier_diff` 是一个整数档位，**本场没有第二组数可以拿来做分布**——它是单一
    标量，分不出「本场显著」与「本场不显著」。历史实现因此把门槛写成常量 2：
    那个 2 与场次无关，等于「所有比赛都用同一把尺」。用户 2026-12-11 裁决不许
    留这种刻度，而这里又确实没有本场分布可标定，所以唯一诚实的出口是
    **显式不可判定**：

    * 调用方给了 ``tier_threshold`` → 按它判（那是调用方对本场的判断）；
    * 没给 → ``status='undecidable'`` + 点名 ``tier_threshold``，护栏不生效。

    绝不回落到 2。``tier_diff`` 本身必须由调用方显式提供（C6）：本模块不从
    排名差、赔率差或任何其它间接量推算它。
    """
    result: dict[str, Any] = {
        'guardrail': 'FUNDAMENTAL_TIER_DOMINANCE',
        'status': 'skipped',
        'applies': False,
        'tier_diff': None,
        'threshold': None,
        'veto_action': VETO_NONE,
        'locked_direction': '',
        'reason': '',
        'missing': [],
        'invalid': [],
    }
    if tier_diff is None:
        result['reason'] = 'tier_diff 缺失：宏观护栏不生效（不从排名差/赔率差反推）'
        result['missing'].append({'field': 'tier_diff', 'reason': result['reason']})
        return result
    value = _finite(tier_diff)
    if value is None:
        result['status'] = 'invalid'
        result['reason'] = f'tier_diff 非有限数值: {tier_diff!r}'
        result['invalid'].append({'field': 'tier_diff', 'reason': result['reason']})
        return result
    if not float(value).is_integer():
        result['status'] = 'invalid'
        result['reason'] = f'tier_diff 必须是整数档位，收到 {value!r}'
        result['invalid'].append({'field': 'tier_diff', 'reason': result['reason']})
        return result
    tiers = int(value)
    result['tier_diff'] = tiers

    limit = _finite(tier_threshold)
    if limit is None:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            'tier_threshold 未给出：tier_diff 是单一标量，本场没有分布可标定门槛，'
            '不按固定档位判否决'
        )
        result['missing'].append({'field': 'tier_threshold', 'reason': result['reason']})
        return result
    if limit <= 0:
        result['status'] = 'invalid'
        result['reason'] = f'tier_threshold={limit!r} 必须为正'
        result['invalid'].append({'field': 'tier_threshold', 'reason': result['reason']})
        return result
    limit = abs(limit)
    result['threshold'] = limit
    if tiers >= limit:
        result.update({
            'status': 'ok',
            'applies': True,
            'veto_action': VETO_TIER_DOMINANCE_WIN,
            'locked_direction': 'H',
            'reason': f'tier_diff={tiers} >= {limit:g}（调用方给的本场门槛）：基本面锁定主胜，覆盖微观',
        })
    elif tiers <= -limit:
        result.update({
            'status': 'ok',
            'applies': True,
            'veto_action': VETO_TIER_DOMINANCE_LOSS,
            'locked_direction': 'A',
            'reason': f'tier_diff={tiers} <= -{limit:g}（调用方给的本场门槛）：基本面锁定客胜，覆盖微观',
        })
    else:
        result.update({
            'status': 'ok',
            'applies': False,
            'veto_action': VETO_NONE,
            'reason': f'|tier_diff|={abs(tiers)} < {limit:g}：放行微观',
        })
    return result


# --------------------------------------------------------------------------- #
# 护栏 2：均差邻近 + 均势熔断（只出标记，绝不改方向）
# --------------------------------------------------------------------------- #
def channel_neighborhood_ratio(abs_deltas: Any) -> float:
    """三向 |Δ| 的「第二小 / 第一小」。分母为 0 抛 ``GuardrailInputError``。"""
    values, issue = _positive_channel_deltas(abs_deltas)
    if issue:
        raise GuardrailInputError(str(issue['reason']))
    ordered = sorted(values.values())
    return ordered[1] / ordered[0]


def home_away_abs_ratio(abs_deltas: Any) -> float:
    """``|ΔHome| / |ΔAway|`` = ``|Δ_胜| / |Δ_负|``。平局通道不参与。

    这是护栏 2 的 1.35 口径，**不是**矩阵模块的 ``rank1_rank2_ratio``
    （Top-8 前两名赔率比）。两者独立并存、分别命名，不得互相顶替。

    分母 ``|Δ_负|`` 为 0（或非正值）时抛 ``GuardrailInputError`` ——
    不返回 0.0，也不用 ``or 0.0`` / ``1e-9`` 之类的兜底把「无定义」伪装成数值。
    """
    values, issue = _positive_channel_deltas(abs_deltas)
    if issue:
        raise GuardrailInputError(str(issue['reason']))
    return values[HOME_CHANNEL_LABEL] / values[AWAY_CHANNEL_LABEL]


def guardrail_2_neighborhood(abs_deltas: Any = None) -> dict[str, Any]:
    """邻近规则：**两个最小通道彼此更近，还是各自离第三通道更近**。

    历史实现是「第二小 / 第一小 < 2.0」——2.0 是与场次无关的刻度。同一个
    「1.8 倍」在 |Δ| 量级 0.3 的场次上是 0.24 的绝对差，在量级 30 的场次上是
    24 的绝对差，两场根本不是一回事。

    现在只比**次序与间距**，一个刻度都不用：

        gap_low  = second_min − first_min        （两个最小者之间的距离）
        gap_high = third − second_min            （第二小到第三者的距离）

    两个最小通道「挤在一起」= `gap_low < gap_high`，即非单边碾压。判据是纯粹的
    相对位置，对整体缩放/平移不敏感（两者同乘 k 时不等号不变），所以不需要任何
    阈值常量，也不需要「标不出」这条分支。

    命中时**只**输出 ``neighborhood_flag = "NON_SINGLE_SIDED"`` 与间距读数，
    ``direction`` 一个字节都不动，也不产出任何跨方向集合。
    """
    result: dict[str, Any] = {
        'guardrail': 'NEIGHBORHOOD',
        'status': 'skipped',
        'triggered': False,
        'neighborhood_flag': '',
        'gap_low': None,
        'gap_high': None,
        'ratio_second_over_first': None,
        'first_min': None,
        'second_min': None,
        'third_min': None,
        'direction_modified': False,
        'risk_note': '',
        'missing': [],
        'invalid': [],
    }
    values, issue = _positive_channel_deltas(abs_deltas)
    if issue:
        result['reason'] = issue['reason']
        _route(result, issue)
        return result
    ordered = sorted(values.items(), key=lambda item: (item[1], item[0]))
    first, second, third = ordered[0][1], ordered[1][1], ordered[2][1]
    gap_low = second - first
    gap_high = third - second
    # 浮点相减会留下 1e-17 级的残差（0.6−0.3 与 0.9−0.6 不逐位相等），
    # 所以「两段一样宽」要按相对容差判，否则等宽会被误判成「前者更小」。
    _tol = 1e-12 * max(abs(gap_low), abs(gap_high), 1.0)
    equal_gaps = abs(gap_low - gap_high) <= _tol
    result.update({
        'status': 'ok',
        'first_min': round(first, 6),
        'second_min': round(second, 6),
        'third_min': round(third, 6),
        'gap_low': round(gap_low, 6),
        'gap_high': round(gap_high, 6),
        # 旧读数保留作对照：它不再参与判定。
        'ratio_second_over_first': round(second / first, 6),
    })
    if not equal_gaps and gap_low < gap_high:
        note = (
            f'胜平负三向均差两个最小者间距 {gap_low:.4f} < 到第三通道的间距 '
            f'{gap_high:.4f}，两个最小通道挤在一起，非单边碾压，尾部冷门风险上升'
        )
        result.update({
            'triggered': True,
            'neighborhood_flag': 'NON_SINGLE_SIDED',
            'risk_note': note,
        })
    return result


def guardrail_2_even_match(abs_deltas: Any = None, league_name: str | None = None) -> dict[str, Any]:
    """均势熔断：**主客通道是不是本场三对里最紧的那一对**。

    历史实现是 ``|Δ_胜|/|Δ_负| <= 1.35``——固定刻度。同一个 1.35 在「三向都很
    接近」的场次上偏松，在「主客差很大」的场次上偏紧，判不出「这场均不均势」。

    现在只用次序：把三向 |Δ| 的两两比值都归一成「大 / 小」（≥ 1）：

        r(胜,平)  r(平,负)  r(胜,负)

    判据是 ``r(胜,负) < min(r(胜,平), r(平,负))``——主客这一对**严格比另外两对
    都紧**。这就是「均势盘」的定义，一个刻度都不用，而且对整体缩放/平移不敏感
    （同一场所有 |Δ| 同乘 k 时三个比值全不变）。

    三对比值全相等（三向 |Δ| 成等比，本场分不出哪一对更紧）时
    ``status='undecidable'`` + 点名，不回落任何刻度。

    命中时**只**输出 ``fusion_flag = "EVEN_MATCH"``、比值与一句 ``draw_note``；
    绝不把 ``D`` 追加进任何方向集合，``direction`` 不变。
    """
    result: dict[str, Any] = {
        'guardrail': 'EVEN_MATCH_FUSION',
        'status': 'skipped',
        'triggered': False,
        'fusion_flag': '',
        'home_away_abs_ratio': None,
        'pairwise_ratios': {},
        'tightest_pair': '',
        'direction_modified': False,
        'draw_note': '',
        'missing': [],
        'invalid': [],
    }
    values, issue = _positive_channel_deltas(abs_deltas)
    if issue:
        result['reason'] = issue['reason']
        _route(result, issue)
        return result

    home = values[HOME_CHANNEL_LABEL]
    draw = values[DRAW_CHANNEL_LABEL]
    away = values[AWAY_CHANNEL_LABEL]

    def _norm(a: float, b: float) -> float:
        """两个通道的比值，一律归一成「大 / 小」≥ 1。"""
        return max(a, b) / min(a, b)

    hd = _norm(home, draw)
    da = _norm(draw, away)
    ha = _norm(home, away)
    ratios = {
        f'{HOME_CHANNEL_LABEL}/{DRAW_CHANNEL_LABEL}': hd,
        f'{DRAW_CHANNEL_LABEL}/{AWAY_CHANNEL_LABEL}': da,
        f'{HOME_CHANNEL_LABEL}/{AWAY_CHANNEL_LABEL}': ha,
    }
    result['pairwise_ratios'] = {k: round(v, 6) for k, v in ratios.items()}
    result['home_away_abs_ratio'] = round(ha, 6)

    ordered = sorted(ratios.values())
    if ordered[-1] - ordered[0] <= 1e-12:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            '本场三向 |Δ| 两两比值全相等：三对一样紧，判不出「哪一对最紧」，均势不可判定'
        )
        result['missing'].append({'field': 'abs_deltas', 'reason': result['reason']})
        return result

    result['status'] = 'ok'
    others_min = min(hd, da)
    if ha < others_min:
        result['tightest_pair'] = f'{HOME_CHANNEL_LABEL}/{AWAY_CHANNEL_LABEL}'
        result.update({
            'triggered': True,
            'fusion_flag': 'EVEN_MATCH',
            'draw_note': (
                f'主客通道均差比值 {ha:.4f} 严格小于另外两对（{hd:.4f}／{da:.4f}），'
                '主客是本场最紧的一对，属均势盘'
            ),
        })
    else:
        tightest = min(ratios, key=lambda k: ratios[k])
        result['tightest_pair'] = tightest
        result['reason'] = (
            f'本场最紧的一对是 {tightest}（{ratios[tightest]:.4f}），主客比值 {ha:.4f} 不是最紧'
        )
    return result


# --------------------------------------------------------------------------- #
# 护栏 3：诱多蜜罐
# --------------------------------------------------------------------------- #
def guardrail_3_inducing_trap(
    hot_scores: Any = None,
    score_deltas: Any = None,
    heat_ranking: Any = None,
) -> dict[str, Any]:
    """诱多蜜罐：某方向在本场市热组里席位**超过等分份额**，且其常见比分 Δ 偏高。

    **判据是市热组，不是「市均赔率最低前 8」。** 用户 2026-12-06 的硬约束：
    市均赔率低只说明庄家定价便宜，不等于钱压在它身上。所以席位来源是调用方
    传入的 `hot_scores`——全仓唯一判据 `split_hot_short(...)['hot']` 的比分集合。

    `heat_ranking` 只用于展示（`seat_window_display`），**不参与任何判定**。

    ## 两处门槛都改成等分/分位，不再是「4 席」「+0.50」

    * **席位门槛**：某个方向席位数超过本场市热总席位的 1/3（三向等分份额）。
      这就是「散户热度明显集中在某一向」——固定 4 席在 9 项的场次上过严、
      在 20 项的场次上过松，等分份额对项数不敏感。
    * **Δ 门槛**：该方向命中比分的 Δ 必须严格高于**本场市热组全部有价 Δ 的
      上四分位**（`UPPER_QUANTILE`）。固定 +0.50 在普遍压赔的场次上是垫底水平，
      在普遍放水的场次上是全场最强。

    席位缺失（市热组为空 / 行里没有可解析的 ``score``）时护栏**不生效**并写入
    ``missing``，**不按 0 席处理**。Δ 分布不足（有价项少于 3）时
    ``status='undecidable'`` + 点名，不回落固定门槛。

    ## 权重乘子也不再是常量

    历史实现命中后给 `TRAP_WEIGHT_FACTOR = 0.20`。那不是判据而是**结论值**，
    同样是「与场次无关的答案」。现在按本场折价深度折算：
    `乘子 = 1 / (1 + Δ / σ_热)`，`σ_热` 是本场市热组 Δ 的离散度——压得越深、
    相对本场越异常，乘子越小。σ_热 为 0 时不可标定。
    """
    result: dict[str, Any] = {
        'guardrail': 'INDUCING_TRAP',
        'status': 'skipped',
        'triggered': False,
        'flag': '',
        'seat_source': 'split_hot_short.hot',
        'seat_window_display': [],
        'seat_share_threshold': None,
        'delta_quantile': UPPER_QUANTILE,
        'delta_threshold': None,
        'seats': {},
        'seat_shares': {},
        'hot_directions': [],
        'trap_scores': [],
        'weight_multipliers': {},
        'first_pick_eligible': {},
        'missing': [],
        'invalid': [],
    }
    if isinstance(heat_ranking, (list, tuple)):
        result['seat_window_display'] = [
            _cs_key(item.get('score') or item.get('name') or '')
            if isinstance(item, dict) else _cs_key(item[0] if isinstance(item, (list, tuple)) and item else item)
            for item in heat_ranking
        ][:HEAT_SEAT_WINDOW]

    rows = hot_scores if isinstance(hot_scores, (list, tuple)) else []
    if not rows:
        reason = '市热组未给出（需要 split_hot_short 的 hot 集合）：护栏不生效（不按 0 席处理）'
        result['reason'] = reason
        result['missing'].append({'field': 'hot_scores', 'reason': reason})
        return result
    seats: dict[str, int] = {'H': 0, 'D': 0, 'A': 0}
    seat_scores: dict[str, list[str]] = {'H': [], 'D': [], 'A': []}
    parsed_rows = 0
    for item in rows:
        if isinstance(item, dict):
            raw_score = item.get('score') or item.get('name') or ''
        elif isinstance(item, (list, tuple)) and item:
            raw_score = item[0]
        else:
            raw_score = item
        score = _cs_key(raw_score)
        bucket = _score_bucket(score)
        if not score or not bucket:
            continue
        parsed_rows += 1
        direction = DIRECTION_OF_BUCKET[bucket]
        seats[direction] += 1
        seat_scores[direction].append(score)
    if parsed_rows == 0:
        reason = '市热组里没有可解析的 score：护栏不生效（不按 0 席处理）'
        result['reason'] = reason
        result['missing'].append({'field': 'hot_scores[].score', 'reason': reason})
        return result

    # 等分份额：某方向席位超过 1/3 才算「集中」。份额是比例，与总席位无关。
    share = 1.0 / len(DIRECTIONS)
    seat_shares = {d: seats[d] / parsed_rows for d in DIRECTIONS}
    hot = [d for d in DIRECTIONS if seat_shares[d] > share]
    result.update({
        'status': 'ok',
        'seats': dict(seats),
        'seat_shares': {d: round(seat_shares[d], 6) for d in DIRECTIONS},
        'seat_share_threshold': round(share, 6),
        'hot_directions': hot,
    })
    if not hot:
        return result

    deltas, missing, invalid = _signed_deltas(score_deltas)
    result['missing'].extend(missing)
    result['invalid'].extend(invalid)
    if not deltas:
        result['reason'] = 'score_deltas 缺失：无法判定蜜罐 Δ'
        result['status'] = 'skipped'
        return result

    # Δ 门槛：本场市热组全部有价 Δ 的上四分位。样本不足 → 不可标定。
    hot_priced = [deltas[s] for d in DIRECTIONS for s in seat_scores[d] if s in deltas]
    if len(hot_priced) < MIN_CALIBRATION_SAMPLES:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            f'本场市热组有价 Δ 只有 {len(hot_priced)} 项（< {MIN_CALIBRATION_SAMPLES}）：'
            'Δ 门槛不可标定，蜜罐不判定'
        )
        result['missing'].append({'field': 'score_deltas', 'reason': result['reason']})
        return result
    delta_threshold = _quantile(hot_priced, UPPER_QUANTILE)
    sigma_hot = _pstdev(hot_priced)
    result['delta_threshold'] = round(delta_threshold, 6)
    if sigma_hot <= 0:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = '本场市热组 Δ 离散度为 0：权重乘子不可标定，蜜罐不判定'
        result['missing'].append({'field': 'score_deltas', 'reason': result['reason']})
        result['hot_directions'] = []
        return result

    trap_scores: list[str] = []
    multipliers: dict[str, float] = {}
    eligible: dict[str, bool] = {}
    for direction in hot:
        for score in seat_scores[direction]:
            if _is_aggregate(score):
                continue
            delta = deltas.get(score)
            if delta is None or delta <= delta_threshold:
                continue
            # 乘子按本场折算：Δ 相对本场市热组的离散度越大，乘子越小。
            multiplier = round(1.0 / (1.0 + delta / sigma_hot), 6)
            trap_scores.append(score)
            multipliers[score] = multiplier
            eligible[score] = False
            result.setdefault('trap_detail', []).append({
                'score': score,
                'direction': direction,
                'delta': round(delta, 6),
                'seats_in_direction': seats[direction],
                'seat_share': round(seat_shares[direction], 6),
                'multiplier': multiplier,
                'reason': (
                    f'Δ={delta:.4f} > 本场市热组上四分位 {delta_threshold:.4f}，'
                    f'且该方向 {seats[direction]} 席（份额 {seat_shares[direction]:.2%}'
                    f' > 等分 {share:.2%}）'
                ),
            })
    if trap_scores:
        result.update({
            'triggered': True,
            'flag': 'INDUCING_TRAP',
            'trap_scores': trap_scores,
            'weight_multipliers': multipliers,
            'first_pick_eligible': eligible,
        })
    return result


# --------------------------------------------------------------------------- #
# 护栏 4：置信度衰减（只改置信度，不改方向）
# --------------------------------------------------------------------------- #
def guardrail_4_confidence_decay(
    primary_weight: Any = None,
    secondary_weight: Any = None,
    multi_signal_conflict: Any = None,
    gap_threshold: Any = None,
) -> dict[str, Any]:
    """首/次权差是否小到**相对本场这一对权重的量级**不足以支撑一个首选。

    历史实现是 ``ΔW < 5.0pp`` 且 ``or multi_signal_conflict``（布尔 hint），
    命中就降到固定 0.60。三处都要改：

    * **5.0pp 是与场次无关的刻度**：同一对权重 (0.30, 0.251) 在权重整体 0.3 的
      场次上是 16% 的相对差，在权重整体 0.9 的场次上只有 5.4% —— 固定 5pp 判不出
      「这场首/次是不是真的分不开」。现在改成**无量纲相对差**
      ``ΔW / max(W1, W2)``，作为连续读数 `relative_gap` 如实报出。
    * **但「多小才算分不开」这一刀，本场没有分布可标**：一场只有一个权重对，
      分不出本场的「显著」与「不显著」。所以门槛必须由调用方显式给
      （`gap_threshold`）；没给 → `status='undecidable'` + 点名，**不回落 5pp
      也不回落任何比例**。这与护栏 1 的 `tier_threshold` 同一条口径。
    * **布尔 hint 删掉**：`multi_signal_conflict` 只接受**连续量**（冲突强度，
      0~1 的多向票离散度）。传 True/False 视为非法输入，不当作判据。
    * **0.60 也不返回**：降级后的置信度是「结论值」，不能与场次无关。现在返回
      `system_confidence=None` + `decay_ratio`（本场相对差），由调用方按本场
      折算；`decay_required=True` 只表示「该降级」。

    权重缺失时 `system_confidence` 返回 `None`（调用方保留自己的置信度）。
    """
    result: dict[str, Any] = {
        'guardrail': 'CONFIDENCE_DECAY',
        'status': 'skipped',
        'triggered': False,
        'delta_w_raw': None,
        'delta_w_pp': None,
        'relative_gap': None,
        'relative_gap_threshold': None,
        'conflict_intensity': None,
        'decay_required': False,
        'decay_ratio': None,
        'system_confidence': None,
        'direction_modified': False,
        'missing': [],
        'invalid': [],
    }
    primary = _finite(primary_weight)
    secondary = _finite(secondary_weight)
    absent = [
        name
        for name, value in (('primary_weight', primary), ('secondary_weight', secondary))
        if value is None
    ]
    if absent:
        result['reason'] = f'权重缺失或非数值: {absent}'
        result['missing'].extend(
            {'field': name, 'reason': '缺失或非有限数值'} for name in absent
        )
        return result
    if primary is None or secondary is None:
        return result
    if primary < 0 or secondary < 0:
        result['status'] = 'invalid'
        result['reason'] = f'权重不得为负: primary={primary!r} secondary={secondary!r}'
        result['invalid'].append({'field': 'weight', 'reason': result['reason']})
        return result

    # 冲突强度只接受连续量。bool / 数字字符串都不算，必须显式报非法。
    conflict: float | None = None
    if multi_signal_conflict is not None:
        if isinstance(multi_signal_conflict, bool):
            result['status'] = 'invalid'
            result['reason'] = (
                'multi_signal_conflict 收到布尔值：冲突强度必须是连续量'
                '（多向票的离散度），布尔 hint 不作判据'
            )
            result['invalid'].append(
                {'field': 'multi_signal_conflict', 'reason': result['reason']})
            return result
        conflict = _finite(multi_signal_conflict)
        if conflict is None or conflict < 0 or conflict > 1:
            result['status'] = 'invalid'
            result['reason'] = (
                f'multi_signal_conflict={multi_signal_conflict!r} 必须在 [0, 1] 内'
            )
            result['invalid'].append(
                {'field': 'multi_signal_conflict', 'reason': result['reason']})
            return result

    raw = abs(primary - secondary)
    scale = max(primary, secondary)
    if scale <= 0:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = '首/次权重都为 0：相对差的分母为 0，不可标定'
        result['missing'].append({'field': 'weight', 'reason': result['reason']})
        return result
    relative_gap = raw / scale
    result.update({
        'delta_w_raw': round(raw, 6),
        'delta_w_pp': round(raw * 100.0, 6),
        'relative_gap': round(relative_gap, 6),
        'conflict_intensity': None if conflict is None else round(conflict, 6),
    })

    limit = _finite(gap_threshold)
    if limit is None:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            f'首/次相对差={relative_gap:.4f} 已算出，但 gap_threshold 未给出：'
            '一场只有一个权重对，本场没有分布可标定「多小才算分不开」，不按固定刻度判'
        )
        result['missing'].append({'field': 'gap_threshold', 'reason': result['reason']})
        return result
    if limit <= 0:
        result['status'] = 'invalid'
        result['reason'] = f'gap_threshold={limit!r} 必须为正'
        result['invalid'].append({'field': 'gap_threshold', 'reason': result['reason']})
        return result

    result['status'] = 'ok'
    result['relative_gap_threshold'] = round(limit, 6)
    weight_short = relative_gap < limit
    conflict_hit = conflict is not None and conflict >= limit
    triggered = weight_short or conflict_hit
    result['triggered'] = triggered
    if triggered:
        result['decay_required'] = True
        # 降级幅度只报「折扣比」，不报绝对置信度（那是与场次无关的结论值）。
        result['decay_ratio'] = round(
            min(relative_gap / limit, 1.0) * (1.0 - conflict if conflict else 1.0), 6)
        if weight_short:
            result['reason'] = (
                f'首/次权相对差 {relative_gap:.4f} < 门槛 {limit:.4f}'
                '（调用方给的本场门槛）：两个候选的强度不足以分主次，置信度按本场折算'
            )
        else:
            result['reason'] = (
                f'多向冲突强度 {conflict:.4f} ≥ {limit:.4f}：置信度按本场折算'
            )
    return result


# --------------------------------------------------------------------------- #
# 阶段 1：MIN_ABS_DIFF_LOCK
# --------------------------------------------------------------------------- #
def stage1_min_abs_diff_lock(
    abs_deltas: Any = None,
    direction: str | None = None,
    macro_locked_direction: str | None = None,
) -> dict[str, Any]:
    """阶段 1：取 |Δ| 最小通道为基准方向，叠加 2 倍邻近与 1.35 均势。

    方向优先级：宏观否决（护栏 1）> 调用方已定方向 > 本阶段的 |Δ| 最小通道。
    ``|Δ| 最小`` 只是**兜底方向来源**（引擎里叫 ``absolute_fallback``），
    它绝不覆盖前两级；也绝不因为邻近/均势命中就把方向换成「双选」。
    """
    result: dict[str, Any] = {
        'stage': 'MIN_ABS_DIFF_LOCK',
        'status': 'skipped',
        'min_abs_channel': '',
        'min_abs_delta': None,
        'baseline_direction': '',
        'direction_source': '',
        'applied_macro_lock': False,
        'neighborhood': {},
        'even_match': {},
        'missing': [],
        'invalid': [],
    }
    values, reason = _positive_channel_deltas(abs_deltas)
    if reason:
        result['reason'] = reason
        result['missing'].append({'field': 'abs_deltas', 'reason': reason})
        return result
    label_to_direction = {
        HOME_CHANNEL_LABEL: 'H',
        DRAW_CHANNEL_LABEL: 'D',
        AWAY_CHANNEL_LABEL: 'A',
    }
    ordered = sorted(values.items(), key=lambda item: (item[1], item[0]))
    min_label, min_value = ordered[0]
    result.update({
        'status': 'ok',
        'min_abs_channel': min_label,
        'min_abs_delta': round(min_value, 6),
    })
    macro = str(macro_locked_direction or '')
    supplied = str(direction or '')
    if macro in DIRECTIONS:
        baseline, source = macro, 'macro_tier_dominance'
        result['applied_macro_lock'] = True
    elif supplied in DIRECTIONS:
        baseline, source = supplied, 'upstream'
    else:
        baseline, source = label_to_direction[min_label], 'absolute_fallback'
    result['baseline_direction'] = baseline
    result['direction_source'] = source
    return result


# --------------------------------------------------------------------------- #
# 阶段 2：TRUE PROTECTION + Overkill Protocol
# --------------------------------------------------------------------------- #
def stage2_true_protection(
    score_deltas: Any = None,
    direction: str | None = None,
    league_name: str | None = None,
) -> dict[str, Any]:
    """零封/低赔比分的折价保护：**比分集合与门槛都由本场给出**。

    ## 两份写死的东西都删了

    * 比分集合：历史是 `PROTECTION_CORE_SCORES = ('1-0','2-0','0-1','0-2','1-1')`
      —— 五个与场次无关的固定比分。现在改成**结构筛选**，条件是「零封或低平」：

          总进球 ≤ 2 且（任一方 0 球 或 两方相等）

      覆盖 `0-0 / 1-0 / 2-0 / 0-1 / 0-2 / 1-1`——正是「零封」与「1-1 型低平」
      这两类格，不含 `2-1`、`2-2` 这类非零封的多球格。这是概念本身，
      不是一份挑选过的清单：任何一场都按自己的比分表筛。
    * 触发门槛：历史是 `-0.50`。现在取**本场全部有价 Δ 的下四分位**——即
      「折价比本场绝大多数比分都深」的那一档。样本不足时 `status='undecidable'`
      + 点名，不回落 −0.50。

    ## 乘子也不再是常量

    历史是 `2.50 + w_league_pressure`，而 `w_league_pressure` 恒为 0（没有数据
    源），于是乘子恒为 2.50 —— 一个与场次无关的结论值。现在按本场折算：

        multiplier = 1 / (1 + |Δ| / σ_Δ)   σ_Δ = 本场全部有价 Δ 的离散度

    折价越深（相对本场越异常），乘子越小。σ_Δ 为 0 时不可标定。

    结果里保留 `league_pressure_source`，让调用方看得见联赛压力没有数据源；
    它不再参与乘子计算（原来「+0」是隐式默认，现在改成如实报「未接入」）。
    """
    result: dict[str, Any] = {
        'stage': 'TRUE_PROTECTION',
        'status': 'skipped',
        'league_pressure_source': LEAGUE_PRESSURE_SOURCE_UNAVAILABLE,
        'delta_quantile': LOWER_QUANTILE,
        'delta_threshold': None,
        'core_rule': '总进球 ≤ 2 且（任一方 0 球 或 两方相等）——零封与低平格',
        'protection_candidates': [],
        'protection_rejected': [],
        'multipliers': {},
        'missing': [],
        'invalid': [],
    }
    deltas, missing, invalid = _signed_deltas(score_deltas)
    result['missing'].extend(missing)
    result['invalid'].extend(invalid)
    if not deltas:
        result['reason'] = 'score_deltas 缺失：TRUE PROTECTION 不生效'
        return result

    priced = [v for v in deltas.values() if v is not None]
    if len(priced) < MIN_CALIBRATION_SAMPLES:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            f'本场有价 Δ 只有 {len(priced)} 项（< {MIN_CALIBRATION_SAMPLES}）：'
            '折价门槛不可标定，保护不生效'
        )
        result['missing'].append({'field': 'score_deltas', 'reason': result['reason']})
        return result
    sigma = _pstdev(priced)
    threshold = _quantile(priced, LOWER_QUANTILE)
    result['delta_threshold'] = round(threshold, 6)
    if sigma <= 0:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = '本场有价 Δ 离散度为 0：乘子不可标定，保护不生效'
        result['missing'].append({'field': 'score_deltas', 'reason': result['reason']})
        return result
    result['status'] = 'ok'

    locked = str(direction or '')
    for score, delta in sorted(deltas.items()):
        parsed = _parse_score(score)
        if parsed is None:
            continue
        # 结构性筛选：零封（任一方 0 球）或低平（两方相等），且总进球 ≤ 2。
        # 不再读任何比分清单。
        home_goals, away_goals = parsed
        if home_goals + away_goals > 2:
            continue
        if home_goals != 0 and away_goals != 0 and home_goals != away_goals:
            continue
        if delta >= threshold:
            continue
        multiplier = round(1.0 / (1.0 + abs(delta) / sigma), 6)
        bucket = _score_bucket(score)
        aligned = bool(locked) and BUCKET_OF_DIRECTION.get(locked, '') == bucket
        result['multipliers'][score] = multiplier
        entry = {
            'score': score,
            'delta': round(delta, 6),
            'multiplier': multiplier,
            'bucket': bucket,
            'direction_aligned': aligned,
        }
        if aligned:
            result['protection_candidates'].append(entry)
        else:
            entry['reason'] = 'direction_mismatch'
            result['protection_rejected'].append(entry)
    if not result['protection_candidates'] and not result['protection_rejected']:
        result['reason'] = (
            f'本场没有「总进球 ≤ 1 且 Δ < 下四分位 {threshold:.4f}」的比分：保护未命中'
        )
    return result


def overkill_protocol(score_deltas: Any = None, direction: str | None = None) -> dict[str, Any]:
    """聚合桶（``X其它``）的尾部风险保护：门槛由本场 Δ 分布给出。

    历史实现固定 ``OVERKILL_SCORES = ('胜其它','胜其他','负其它','负其他')`` 与
    ``>= +20.0``。两份都是写死的：

    * 比分集合改成从 `AGGREGATE_BUCKETS`（已有的聚合桶定义）派生——
      **只取胜负两侧**（平其它不进尾部保护，它是平局分流那一臂的事），
      不再维护第二份清单；
    * 门槛改成本场全部有价 Δ 的**上四分位**：聚合桶的折价比本场绝大多数
      比分都深才算尾部异常。样本不足 → `status='undecidable'` + 点名。

    只在**该比分方向与已锁定 direction 一致**时激活候选池；方向不一致时只记录
    （``overkill_rejected``，原因 ``direction_mismatch``），绝不逆转 ``direction``。
    """
    result: dict[str, Any] = {
        'protocol': 'OVERKILL',
        'status': 'skipped',
        'overkill_activated': False,
        'overkill_candidates': [],
        'overkill_rejected': [],
        'delta_quantile': UPPER_QUANTILE,
        'delta_threshold': None,
        'score_source': 'AGGREGATE_BUCKETS(胜负两侧)',
        'missing': [],
        'invalid': [],
    }
    deltas, missing, invalid = _signed_deltas(score_deltas)
    result['missing'].extend(missing)
    result['invalid'].extend(invalid)
    if not deltas:
        result['reason'] = 'score_deltas 缺失：Overkill 不生效'
        return result

    priced = [v for v in deltas.values() if v is not None]
    if len(priced) < MIN_CALIBRATION_SAMPLES:
        result['status'] = STATUS_UNDECIDABLE
        result['reason'] = (
            f'本场有价 Δ 只有 {len(priced)} 项（< {MIN_CALIBRATION_SAMPLES}）：'
            '尾部门槛不可标定，Overkill 不判定'
        )
        result['missing'].append({'field': 'score_deltas', 'reason': result['reason']})
        return result
    threshold = _quantile(priced, UPPER_QUANTILE)
    result['delta_threshold'] = round(threshold, 6)
    result['status'] = 'ok'

    # 聚合桶从已有定义派生，只取胜负两侧（平其它归平局分流，不是尾部风险）。
    tail_scores = [score for score, bucket in AGGREGATE_BUCKETS.items()
                   if bucket in ('home', 'away')]
    locked = str(direction or '')
    for score in tail_scores:
        delta = deltas.get(score)
        if delta is None:
            continue
        if delta <= threshold:
            continue
        bucket = _score_bucket(score)
        aligned = bool(locked) and BUCKET_OF_DIRECTION.get(locked, '') == bucket
        entry = {
            'score': score,
            'delta': round(delta, 6),
            'bucket': bucket,
            'direction_aligned': aligned,
        }
        if aligned:
            result['overkill_candidates'].append(entry)
        else:
            entry['reason'] = 'direction_mismatch'
            result['overkill_rejected'].append(entry)
    result['overkill_activated'] = bool(result['overkill_candidates'])
    return result


# --------------------------------------------------------------------------- #
# 方向契约：头向唯一，允许至多一个**并行平向**
# --------------------------------------------------------------------------- #
#: 唯一允许作为并行方向的方向。用户规则 D-2（2026-12-10）只放了「平」：
#: 胜/负信号接近时平作为并行方向纳入候选，避免被胜或负单边压制。
#: 胜与负**不得**同时出现在推荐集里——那才是这条契约真正要拦的东西。
PARALLEL_DIRECTION_ALLOWED = ('D',)

#: 并行方向上限。规则 D-2 的措辞是「可将 平 作为**并行方向**」（单数），
#: 且只有平这一个方向有规则依据，所以上限是 1。
PARALLEL_DIRECTION_MAX = 1


def _recommendation_sets(result: dict[str, Any]) -> dict[str, list[Any]]:
    """收集结果里所有「会被下游当成可选比分池」的集合。"""
    protection = result.get('stage2_true_protection') or {}
    overkill = result.get('overkill_protocol') or {}
    return {
        'locked_scores': list(result.get('locked_scores') or []),
        'protection_candidates': list(protection.get('protection_candidates') or []),
        'overkill_candidates': list(overkill.get('overkill_candidates') or []),
    }


def check_direction_contract(
    head_direction: str | None,
    parallel_directions: Any = None,
    scores: Any = None,
) -> dict[str, Any]:
    """校验方向契约：**头向唯一**，允许至多一个并行平向。

    ## 为什么不是「任何推荐集合里都不许出现第二个胜平负方向」

    那条是用户 2026-11-26 的旧裁决，已被 2026-12-10 的规则 D-2 取代：胜/负
    信号接近（平衡/对冲区间）时，**平作为并行方向**纳入候选，不是替换主方向。
    旧契约会把这种合法的对冲判成违规，等于用一条过时的旧约束把 D-2 堵死。

    ## 这条契约现在拦什么

    1. `head_direction` 必须恰是一个（本模块用 ``H`` / ``D`` / ``A``）；
    2. `parallel_directions` 至多一个，且只能是 ``D``（平，
       `PARALLEL_DIRECTION_ALLOWED`）；``H`` 与 ``A`` 同时出现即为违规——
       那才是真正的「跨方向推荐」；
    3. **并行平向不改 `head_direction`**：返回值里 `head_direction` 原样带出，
       本函数从不改写它；
    4. `scores`（若有）里每一项的方向必须落在 `{head_direction} ∪ 并行方向` 内。

    与引擎 `assert_locked_contract` 同义的部分（返回报告而非抛错、越界不静默
    裁剪）保持不变：护栏是旁路判定，不该把主流水线打崩。
    """
    head_text = str(head_direction or '')
    parallels = [str(d) for d in (parallel_directions or []) if str(d or '').strip()]
    report: dict[str, Any] = {
        'ok': False,
        'head_direction': head_text,
        'parallel_directions': parallels,
        'expected_bucket': BUCKET_OF_DIRECTION.get(head_text, ''),
        'count': 0,
        'scores': [],
        'offending': [],
        'reasons': [],
    }

    if head_text not in DIRECTIONS:
        report['reasons'].append(f'head_direction 非法: {head_text!r}')
        return report

    # ---- 并行方向：数量与取值 -------------------------------------------
    if len(parallels) > PARALLEL_DIRECTION_MAX:
        report['reasons'].append(
            f'并行方向至多 {PARALLEL_DIRECTION_MAX} 个，实际 {len(parallels)} 个：{parallels}'
        )
    illegal = [d for d in parallels if d not in PARALLEL_DIRECTION_ALLOWED]
    if illegal:
        report['reasons'].append(
            f'并行方向只允许 {list(PARALLEL_DIRECTION_ALLOWED)}，出现 {illegal}'
        )
    if head_text in parallels:
        report['reasons'].append(f'并行方向 {head_text!r} 与头向相同，不应重复列出')

    # ---- 推荐集合：每一项的方向必须落在允许集合内 -----------------------
    allowed = {head_text} | set(parallels)
    # `_score_bucket` 给的是 home/draw/away，而 `DIRECTIONS` 是 H/D/A：
    # 两者必须换算到同一套词汇再比，否则每一项都会被判成越界。
    _bucket_to_dir = {v: k for k, v in BUCKET_OF_DIRECTION.items()}
    items = [item for item in (scores or []) if isinstance(item, dict)]
    report['count'] = len(items)
    report['scores'] = [_cs_key(item.get('score') or '') for item in items]
    for item in items:
        score = _cs_key(item.get('score') or '')
        bucket = _score_bucket(score)
        direction = _bucket_to_dir.get(bucket, '')
        if not direction:
            report['offending'].append({
                'score': score, 'bucket': bucket, 'reason': 'unparsable_score',
            })
            continue
        if direction not in allowed:
            report['offending'].append({
                'score': score, 'bucket': bucket, 'direction': direction,
                'reason': 'cross_direction_in_recommendation',
            })
    if report['offending']:
        report['reasons'].append(
            f'推荐集合出现头向与并行方向之外的方向（允许 {sorted(allowed)}）'
        )

    report['ok'] = not report['reasons']
    # 契约明确：并行平向只进候选核对，不改 head_direction。这里把这句话
    # 做成字段，供调用方与守卫直接断言。
    report['head_direction_unchanged'] = head_text
    return report


# --------------------------------------------------------------------------- #
# 总入口
# --------------------------------------------------------------------------- #
def evaluate_market_guardrails(payload: Any = None) -> dict[str, Any]:
    """跑四道护栏 + 两个已定义阶段，返回一份完整判定。

    ``payload`` 支持的键（缺什么报什么，绝不补默认值）：

    ``direction``         调用方（引擎 Step1）已定的方向 ``H/D/A``
    ``locked_scores``     引擎 Step6 的锁定比分（本模块只回显 + 校验，不改写）
    ``tier_diff``         宏观档位差；只能显式传入（C6）
    ``abs_deltas``        三向 |Δ| 均值 ``{胜,平,负}``，赔率量纲
    ``score_deltas``      逐比分有符号 Δ ``{比分: Δ}``，赔率量纲
    ``hot_scores``        **市热组比分**（`split_hot_short(...)['hot']`），席位来源
    ``heat_ranking``      市均最便宜的榜（**只回显展示**，不参与席位与陷阱判定）
    ``primary_weight``    Step6 首选的 ``total``（0–1 尺度）
    ``secondary_weight``  Step6 次选的 ``total``（0–1 尺度）
    ``multi_signal_conflict`` 多向票的冲突**强度**（0~1 连续量；bool 会被判非法）
    ``tier_threshold``    护栏 1 的本场档位门槛（必填；缺 → 不可判定）
    ``gap_threshold``     护栏 4 的相对差门槛（必填；缺 → 不可判定）
    ``league_name``       联赛名（自由文本，仅用于如实报「不可用」）

    返回结果里 ``direction`` 只可能被护栏 1 改写（宪法级否决），
    护栏 2/3/4 对方向的影响恒为 0，并分别用 ``direction_modified=False`` 自证。
    """
    data = dict(payload) if isinstance(payload, dict) else {}
    result: dict[str, Any] = {
        'schema': 'blade.market_guardrails.v1',
        'status': 'ok',
        'direction': '',
        'direction_before': '',
        'direction_after': '',
        'direction_source': '',
        'direction_changed_by': '',
        'locked_scores': [],
        'parallel_directions': [],
        'locked_contract': {},
        'self_check': {'ok': True, 'violations': [], 'checked_notes': 0},
        'risk_flags': [],
        'risk_notes': [],
        'league_pressure_source': LEAGUE_PRESSURE_SOURCE_UNAVAILABLE,
        'undecidable_guardrails': [],
        'overkill_activated': False,
        'overkill_candidates': [],
        'overkill_rejected': [],
        'missing': [],
        'invalid': [],
        'guardrail_1_macro_dominance': {},
        'guardrail_2_neighborhood': {},
        'guardrail_2_even_match': {},
        'guardrail_3_inducing_trap': {},
        'guardrail_4_confidence_decay': {},
        'stage1_min_abs_diff_lock': {},
        'stage2_true_protection': {},
        'overkill_protocol': {},
    }

    direction_in = str(data.get('direction') or '')
    result['direction_before'] = direction_in

    macro = guardrail_1_macro_dominance(
        data.get('tier_diff'), data.get('tier_threshold'))
    neighborhood = guardrail_2_neighborhood(data.get('abs_deltas'))
    even_match = guardrail_2_even_match(data.get('abs_deltas'), data.get('league_name'))
    trap = guardrail_3_inducing_trap(
        data.get('hot_scores'), data.get('score_deltas'),
        heat_ranking=data.get('heat_ranking'),
    )
    decay = guardrail_4_confidence_decay(
        data.get('primary_weight'),
        data.get('secondary_weight'),
        data.get('multi_signal_conflict'),
        data.get('gap_threshold'),
    )

    direction = direction_in
    direction_source = 'upstream'
    if macro.get('applies'):
        direction = str(macro.get('locked_direction') or '')
        direction_source = 'macro_tier_dominance'
        result['direction_changed_by'] = 'guardrail_1_macro_dominance'
        result['risk_flags'].append('TIER_DOMINANCE_VETO')

    stage1 = stage1_min_abs_diff_lock(
        data.get('abs_deltas'),
        direction=direction,
        macro_locked_direction=macro.get('locked_direction') if macro.get('applies') else '',
    )
    if not direction and stage1.get('baseline_direction'):
        direction = str(stage1['baseline_direction'])
        direction_source = str(stage1.get('direction_source') or '')

    stage2 = stage2_true_protection(
        data.get('score_deltas'),
        direction=direction,
        league_name=data.get('league_name'),
    )
    overkill = overkill_protocol(data.get('score_deltas'), direction=direction)

    result['direction'] = direction
    result['direction_after'] = direction
    result['direction_source'] = direction_source
    result['locked_scores'] = [
        dict(item) for item in (data.get('locked_scores') or []) if isinstance(item, dict)
    ]
    result['guardrail_1_macro_dominance'] = macro
    result['guardrail_2_neighborhood'] = neighborhood
    result['guardrail_2_even_match'] = even_match
    result['guardrail_3_inducing_trap'] = trap
    result['guardrail_4_confidence_decay'] = decay
    result['stage1_min_abs_diff_lock'] = stage1
    result['stage2_true_protection'] = stage2
    result['overkill_protocol'] = overkill
    result['league_pressure_source'] = stage2.get('league_pressure_source', LEAGUE_PRESSURE_SOURCE_UNAVAILABLE)
    result['overkill_activated'] = bool(overkill.get('overkill_activated'))
    result['overkill_candidates'] = list(overkill.get('overkill_candidates') or [])
    result['overkill_rejected'] = list(overkill.get('overkill_rejected') or [])

    if neighborhood.get('triggered'):
        result['risk_flags'].append('NON_SINGLE_SIDED')
        result['risk_notes'].append(str(neighborhood.get('risk_note') or ''))
    if even_match.get('triggered'):
        result['risk_flags'].append('EVEN_MATCH')
        result['risk_notes'].append(str(even_match.get('draw_note') or ''))
    if trap.get('triggered'):
        result['risk_flags'].append('INDUCING_TRAP')
        # 面向用户的文案里不得出现 PAR-9 的五个词（首选/次选/双选/强推/推荐），
        # 渲染侧还有一道独立扫描。这里用「优先资格」表达同一件事，不靠否定式豁免兜。
        result['risk_notes'].append(TRAP_RISK_NOTE)
    if decay.get('triggered'):
        result['risk_flags'].append('LOW_CONFIDENCE')
    if result['overkill_activated']:
        result['risk_flags'].append('OVERKILL_TAIL_PROTECTION')

    # 不可判定的护栏单独列出来：它们是「给了输入但本场标不出门槛」，
    # 与 missing（没给输入）必须分开报，否则读者会把「未标定」当成「没接」。
    for name, block in (
        ('guardrail_1_macro_dominance', macro),
        ('guardrail_2_neighborhood', neighborhood),
        ('guardrail_2_even_match', even_match),
        ('guardrail_3_inducing_trap', trap),
        ('guardrail_4_confidence_decay', decay),
        ('stage1_min_abs_diff_lock', stage1),
        ('stage2_true_protection', stage2),
        ('overkill_protocol', overkill),
    ):
        if block.get('status') == STATUS_UNDECIDABLE:
            result['undecidable_guardrails'].append({
                'guardrail': name, 'reason': block.get('reason', ''),
            })

    for block in (macro, neighborhood, even_match, trap, decay, stage1, stage2, overkill):
        for entry in block.get('missing') or []:
            result['missing'].append({'guardrail': block.get('guardrail') or block.get('stage') or block.get('protocol'), **entry})
        for entry in block.get('invalid') or []:
            result['invalid'].append({'guardrail': block.get('guardrail') or block.get('stage') or block.get('protocol'), **entry})
    if result['missing']:
        result['status'] = 'degraded'

    # 方向契约：头向唯一，允许至多一个**并行平向**（规则 D-2）。
    # 并行方向由调用方显式给出（`payload['parallel_directions']`），本模块
    # 不自行推导——那是归因层的事；这里只校验它没越界。
    _parallel = data.get('parallel_directions')
    if not isinstance(_parallel, (list, tuple)):
        _parallel = []
    contract = check_direction_contract(direction, _parallel, result['locked_scores'])
    result['parallel_directions'] = [str(d) for d in _parallel if str(d or '').strip()]
    result['locked_contract'] = contract
    # locked_scores 为空不是违规：本模块只回显并校验上游 Step6 的锁定，
    # 没有任何待校验集合时标 not_applicable，而不是给一个看起来像违规的 ok=false。
    if not result['locked_scores']:
        result['locked_contract']['status'] = 'not_applicable'
        result['locked_contract']['ok'] = None
        result['locked_contract']['reasons'] = []
    elif not contract['ok']:
        result['locked_contract']['status'] = 'violated'
        result['status'] = 'invalid'
        result['invalid'].append({'guardrail': 'DIRECTION_CONTRACT', 'reason': '; '.join(contract['reasons'])})
    else:
        result['locked_contract']['status'] = 'ok'

    # 输出语言自检：**不**并入 status。status 只反映输入是否可用、判定是否成立；
    # 一句措辞不合规不是「结论不可用」。违规走独立的 self_check 字段。
    apply_language_self_check(result)
    return result


def apply_language_self_check(result: dict[str, Any]) -> dict[str, Any]:
    """把 ``risk_notes`` 过一遍 PAR-9 禁用词扫描，结果写进 ``result['self_check']``。

    刻意**不碰** ``result['status']``：一句措辞不合规说明文案要改，不说明这次判定
    的结论不可用。status 的三种取值（ok / degraded / invalid）只由输入缺项、
    数据无效、方向契约违约决定。

    单独成函数是为了让「自检失败会不会翻 status」这件事可以被直接断言。
    """
    self_check = result.get('self_check')
    if not isinstance(self_check, dict):
        self_check = {'ok': True, 'violations': [], 'checked_notes': 0}
        result['self_check'] = self_check
    for note in result.get('risk_notes') or []:
        violations = pick_language_violations(note)
        if violations:
            self_check['ok'] = False
            self_check['violations'].append({
                'guardrail': 'PICK_LANGUAGE',
                'reason': f'风险陈述含选号指引: {note}',
                'matched': violations,
            })
    self_check['checked_notes'] = len(result.get('risk_notes') or [])
    return result
