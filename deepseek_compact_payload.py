"""阶段2 研判的精简载荷：把三万五千字符的长事实包换成一张固定键的 JSON。

用户 2026-12-11 给定函数名、签名、JSON 键名与系统提示词正文，一字不改。
实盘日志里阶段2 的 `payload=35922字符`（`📡 [阶段2·DeepSeek]` 那一行）就是这个
载荷要替代的量级；它只保留模型真正要回答的三件事：哪几个比分被竞彩压得最深、
平局反超门控有没有放行、以及缺了哪些数据。

## `allow_draw_override` 不是新的布尔判据

它必须由既有的连续计算得出：`score_direction_v3` 已经算好的 `s_draw_prot` 与
`best_non_draw_score` 比较（`s_draw_prot > best_non_draw_score` 才可能放行），
再叠上 `scoreline_arbitration.evaluate_draw_override_gate` 的两层折价证据
（核心平局折价门槛、0-0 高赔放水拦截）。**不允许**写死 `True/False`，也不允许
在入参缺失时用常量兜底：缺就输出 `None`，并在 `block_reasons` 与 `data_gaps`
里点名缺的是哪一项。

## 折价率两个量纲

载荷里的 `discount_rate` / `discount_pct` 是 `(市均 − 竞彩) / 市均`（比值，正数
压赔、负数高赔放水），**不是** `Δ = 市均赔率 − 竞彩官方赔率`（绝对差）。两者
不可混用：同一个 +0.50 的 Δ 在 3.00 与 15.00 的赔率上折价率差五倍。
"""
from __future__ import annotations

import json
import math
from typing import Any

COMPACT_SYSTEM_PROMPT = """你是定量盘口复核助手。严格依据输入 JSON 作答，禁止估算或补全 data_gaps 中的缺失字段。
输出要求（不超过 220 字）：
1. 资金防线：结合 top_discounted_scores 指出竞彩压赔最深的比分与方向倾向。
2. 门控结论：明确说明 draw_override_gate.allow_draw_override 是否放行平局，以及主推方向。
3. 风险提示：点明关键赛果风险与缺赔盲区。"""

#: `top_discounted_scores` 只送前 5 条：模型的第 1 条任务只问「压赔最深」，
#: 第 6 名以后对这句话没有增量信息，只会把载荷撑大。
TOP_DISCOUNTED_LIMIT = 5

#: 缺项在 `data_gaps` 里的写法前缀。`data_gaps` 是给模型看的**缺口清单**，
#: 不是日志，所以每条都要能独立读懂缺的是什么、为什么缺。
GAP_PREFIX = "gate_result 缺 "

#: 中文输出约束的**默认正文**。`COMPACT_SYSTEM_PROMPT` 是用户逐字给定的常量，
#: 里面没有「必须中文回答」这一句，而 TG 报告的硬规矩是除队名外不得出现任何
#: 英文。所以中文约束挂在**调用侧组装 messages 时**（`build_compact_messages`），
#: 一个字都不往 `COMPACT_SYSTEM_PROMPT` 里加。
#:
#: 内容与 `blade_deepseek_pipeline.FULL_CHINESE_DIRECTIVE` 等价；之所以不直接
#: 常量引用：那个常量属于 pipeline 模块的提示词资产，本模块必须能被单文件版
#: 独立执行。调用方（app / pipeline）应当把 `FULL_CHINESE_DIRECTIVE` 原文传进来，
#: 这里只是**它缺席时**的等价兜底——两处文本语义相同，测试钉住「messages 里
#: 一定存在中文输出约束」。
DEFAULT_CHINESE_DIRECTIVE = (
    '输出语言（硬性要求，先读这一条）：正文必须全部用简体中文书写。'
    '不得出现英文句子、英文小标题、英文短语，也不得用英文词代替中文术语——'
    '赔率、盘口、让球、水位、亚盘、欧指、大小球、上盘、下盘、比分、'
    '理论概率、市场概率、方向锁、数据缺口这些词一律写中文。'
    '数字、比分（如 2-1）、赔率值、百分比、正负号这些是数据，原样保留。'
)


def build_compact_messages(
    payload_json: str,
    chinese_directive: str | None = None,
) -> list[dict[str, str]]:
    """阶段2 真正发出去的 `messages`：系统提示词（原文）+ 中文约束 + 精简载荷。

    * system = `COMPACT_SYSTEM_PROMPT` **原文**（一个字不改）+'\\n\\n'+ 中文约束；
    * user   = `build_deepseek_compact_payload` 的 JSON 串。

    中文约束是**独立的一段**，不是对系统提示词的改写：用户给定的系统提示词必须
    逐字可核对，而中文规矩是报告面的横切约束，所有写正文的调用都带着它。
    """
    directive = str(chinese_directive or DEFAULT_CHINESE_DIRECTIVE).strip()
    system = COMPACT_SYSTEM_PROMPT if not directive else (
        f"{COMPACT_SYSTEM_PROMPT}\n\n{directive}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": str(payload_json or "")},
    ]


def _finite(value: Any) -> float | None:
    """转成有限 float；None / 非数 / NaN / inf 一律视为「缺失」。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _core_discount_pct(core_discounts: Any) -> dict[str, float]:
    """`gate_result['core_discounts']`（比值）→ 百分点，保留 2 位。"""
    src = core_discounts if isinstance(core_discounts, dict) else {}
    out: dict[str, float] = {}
    for score, rate in src.items():
        number = _finite(rate)
        if number is None:
            continue
        out[str(score)] = round(number * 100, 2)
    return out


def build_deepseek_compact_payload(
    match_info: dict[str, Any],
    valid_count: int,
    missing_count: int,
    model_top_direction: str,
    model_top_prob: float,
    top_discounted_scores: list[dict[str, Any]],
    gate_result: dict[str, Any],
    data_gaps: list[str],
) -> str:
    """组装阶段2 的精简载荷（JSON 字符串，`indent=2`、`ensure_ascii=False`）。

    输出键固定：`match` / `market_audit` / `top_discounted_scores` /
    `draw_override_gate` / `data_gaps`。多一个键、少一个键都算改口径。
    """
    gate = gate_result if isinstance(gate_result, dict) else {}
    gaps = [str(g) for g in (data_gaps or []) if str(g or "").strip()]

    s_draw_prot = _finite(gate.get("s_draw_prot"))
    best_non_draw = _finite(gate.get("best_non_draw_score"))

    block_reasons = [str(r) for r in (gate.get("block_reasons") or []) if str(r or "").strip()]

    # `allow_draw_override` **不在这里重算**：合取（得分优势 ∧ 折价证据两层）只有
    # `scoreline_arbitration.evaluate_draw_override_gate` 一份实现。本函数只做
    # 三件事：读它、把 `None` 当缺失登记、把缺失点名。
    allow_draw_override = gate.get("allow_draw_override")
    if not isinstance(allow_draw_override, bool):
        allow_draw_override = None
        missing_names = []
        if s_draw_prot is None:
            missing_names.append("s_draw_prot")
        if best_non_draw is None:
            missing_names.append("best_non_draw_score")
        if not isinstance(gate.get("has_real_draw_defense"), bool):
            missing_names.append("has_real_draw_defense")
        if not isinstance(gate.get("anti_dump_pass"), bool):
            missing_names.append("anti_dump_pass")
        detail = "、".join(missing_names) or "gate_result.allow_draw_override 未给出布尔值"
        reason = f"{GAP_PREFIX}{detail}（门控不可判定，不按默认值放行或拦截）"
        block_reasons.append(reason)
        gaps.append(reason)
    elif allow_draw_override is False and s_draw_prot is not None and best_non_draw is not None:
        if not (s_draw_prot > best_non_draw):
            block_reasons.append(
                f"受保护得分({s_draw_prot:.4f})未超过非平局最高分({best_non_draw:.4f})"
            )

    scored = [
        dict(item) for item in (top_discounted_scores or []) if isinstance(item, dict)
    ][:TOP_DISCOUNTED_LIMIT]

    payload = {
        "match": match_info if isinstance(match_info, dict) else {},
        "market_audit": {
            "valid_sample_count": valid_count,
            "missing_odds_count": missing_count,
            "model_top_direction": model_top_direction,
            "model_top_prob": model_top_prob,
        },
        "top_discounted_scores": scored,
        "draw_override_gate": {
            "s_draw_prot": s_draw_prot,
            "best_non_draw_score": best_non_draw,
            "allow_draw_override": allow_draw_override,
            "final_direction": gate.get("final_direction"),
            "core_draw_discount_pct": _core_discount_pct(gate.get("core_discounts")),
            "block_reasons": block_reasons,
        },
        "data_gaps": gaps,
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
