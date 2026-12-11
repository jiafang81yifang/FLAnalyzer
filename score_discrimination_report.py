"""核心判别逻辑（v3）逐场拆解段的渲染层。

## 只做渲染，不做判别

判别本体在 `score_direction_v3`（另一位同事在 `cursor/attribution-then-score-fix`
落地）。本模块**不重写**它：函数名、签名、公式、常量、`round(...,4)` 一律以该模块
为准，本模块只负责把它的返回值排成中文等宽报告。

`score_direction_v3` 是一条**外部依赖契约**：`_load_v3()` 里写死 import，缺模块
或缺任何一个约定名字就抛 `ScoreDirectionV3Unavailable`（带缺件清单），**绝不**
静默降级成一份看起来正常、其实是本模块自己猜的报告。

## 逐场段落顺序（用户 2026-12-10 给定，固定不许调换）

1. 市短（共 12 项）vs 市热（共 10 项）胜平负项数与层级对比 —— 目录清单逐字照抄，
   逐场另给「本场命中了几项、具体是哪几项」；
2. 平局专项：0-0 / 1-1（市短低平）与 2-2 / 3-3（市热高平）的报价与命中状态，
   本场分流到低平还是高平、依据是哪个字段；平其它单独列；
3. 规则一：每方向「市短项数 + 市热项数 = 同向数量和」+ 均差 + 偏离度/abs_diff，
   判定该方向是「偏离小、结构稳」还是「折让/偏离大、结构分化」；
4. 规则二：三方向同向之和比对，联合规则一之后判成哪个方向；
5. 由已定方向反推偏市热还是偏市短；
6. 最终归属：一个比分一个本场归属，静态类型标层名（市短/市热），并单列
   方向判定 / 矩阵覆盖率 / 全列命中率 / 比分精确命中率四项。

## 口径（两把尺子分名，不许互相顶替）

* **分组判据（去水概率差）**：哪些比分属本场市热/市短，唯一来源
  `DeepSeekAnalyzer.split_hot_short`，本模块只读。
* **折让度量（Δ=市均−竞彩）**：`signed_diff`（有符号，负=折让）与
  `deviation`（`abs_diff`，绝对偏离度），原始赔率量纲，逐方向取有价项的均值。
  缺赔项不计入，分母写成「计入 N 项」。
* 任何方向缺价、非有限值、或有价项为 0 → 该方向视为缺失，全段输出
  `未定` + `degraded` + `missing`，不猜、不补默认值。
"""
from __future__ import annotations

import math
from typing import Any, ClassVar

DIRECTIONS: tuple[str, str, str] = ('胜', '平', '负')

#: 平局比分清单**不在本模块存**（用户 2026-12-11：渲染层不许再存一份比分清单）。
#: 唯一来源是判别模块 `score_direction_v3` 的 `DRAW_SPECIFIC_SCORES` /
#: `DRAW_OTHER_SCORE` / `SHORT_SCORES['平']` / `HOT_SCORES['平']`。
#: 读不到就显式打印「平局比分来源缺」并跳过该行，**绝不回落任何清单**。
DRAW_SOURCE_MISSING = '平局比分来源缺'


def draw_score_sets(*, v3: Any = None) -> dict[str, tuple[str, ...]] | None:
    """平局比分三件套，全部取自判别模块；缺名或缺模块 → `None`。

    返回 `{'specific': 4 项, 'low': 市短低平 2 项, 'high': 市热高平 2 项,
    'other': 平其它}`。任何一项取不到都返回 `None`——半份清单比没有清单更危险，
    它会让报告在「有 2 项、缺 2 项」时看起来正常。
    """
    module = v3 if v3 is not None else _maybe_v3()
    if module is None:
        return None
    specific = [str(s) for s in (getattr(module, 'DRAW_SPECIFIC_SCORES', None) or [])]
    other = str(getattr(module, 'DRAW_OTHER_SCORE', '') or '')
    low = [str(s) for s in ((getattr(module, 'SHORT_SCORES', {}) or {}).get('平') or [])]
    high = [str(s) for s in ((getattr(module, 'HOT_SCORES', {}) or {}).get('平') or [])]
    if not specific or not other or not low or not high:
        return None
    return {
        'specific': tuple(specific), 'other': (other,),
        'low': tuple(low), 'high': tuple(high),
    }


def _maybe_v3() -> Any:
    """尽力取判别模块；缺模块返回 `None`（调用方据此显式报「来源缺」）。"""
    try:
        return _load_v3()
    except ScoreDirectionV3Unavailable:
        return None

#: 31 项目中「缺赔」的九个目录格（结构上就没有独立市场报价，不是今天漏抓）。
#: **不在本层写死**：唯一出处是 `score_matrix_attribution.OTHER_MATRIX`
#: （31 项固定目录归属）。本层只是读它、拍平成一个元组，供夹具与自检使用。
def missing_directory_scores() -> tuple[str, ...]:
    import score_matrix_attribution as sma

    out: list[str] = []
    for scores in (sma.OTHER_MATRIX or {}).values():
        out.extend(str(s) for s in scores)
    return tuple(out)


MISSING_DIRECTORY_SCORES: tuple[str, ...] = missing_directory_scores()

#: 31 项总数（市短 12 + 市热 10 + 缺赔 9），矩阵覆盖率的分母。
TOTAL_DIRECTORY_SCORES = 31

#: 市短 / 市热 的目录清单与层级定性 —— **用户原文，一个字不许改**。
#: `tests/test_discrimination_report.py` 逐字比对这两行。
SHORT_MATRIX_TEXT = (
    '市短（共 12 项）：胜 4（3-1, 4-0, 4-1, 4-2；偏穿盘大胜）、'
    '平 2（0-0, 1-1；偏低比分僵持）、'
    '负 6（0-1, 0-2, 0-3, 0-4, 1-4, 2-4；客胜项数最多，偏折让）'
)
HOT_MATRIX_TEXT = (
    '市热（共 10 项）：胜 5（1-0, 2-0, 2-1, 3-0, 3-2；偏中低常规/中高对抗）、'
    '平 2（2-2, 3-3；偏对攻高平）、'
    '负 3（1-2, 1-3, 2-3；偏中低/对攻客胜）'
)

#: 方向的层级定性（同上两行括号内的原文，逐字）。
LAYER_TAGS: dict[tuple[str, str], str] = {
    ('市短', '胜'): '偏穿盘大胜',
    ('市短', '平'): '偏低比分僵持',
    ('市短', '负'): '客胜项数最多，偏折让',
    ('市热', '胜'): '偏中低常规/中高对抗',
    ('市热', '平'): '偏对攻高平',
    ('市热', '负'): '偏中低/对攻客胜',
}

#: 段标题。登记进 `REGISTERED_TG_SECTIONS` 的是同一个字面量，两处必须一致。
SECTION_HEAD = '🔎【核心判别逻辑｜逐场拆解】'

#: 段标题的**裸名**（登进 `REGISTERED_TG_SECTIONS` 的那一份，不带图标）。
SECTION_NAME = '核心判别逻辑｜逐场拆解'

#: `score_direction_v3` 必须提供的名字（契约）。少任何一个都算缺模块。
REQUIRED_V3_NAMES: tuple[str, ...] = (
    'identify_direction_and_matrix',
    'compare_short_vs_hot_counts',
    '_build_direction_profile',
    '_judge_matrix_from_direction',
    'DirectionAssessment',
    'IdentificationResult',
)

#: 平局保护那一节必须逐场给全的量（规范 §E 逐字）：(键名, 中文标签, v3 落点路径)。
#:
#: 键名只作**内部取值标识**；真正的取值路径是第三列——它是判别模块
#: `score_direction_v3` 在 `IdentificationResult.hints['draw_protection']` 里的真实
#: 结构（`scarcity.N_draw` 这种写法）。本模块一个数都不算，只按表取值、渲染、
#: 缺就写「未定」并点名。
#:
#: 本模块**不定义**任何阈值：C_draw / W_balance / S_draw,prot / P_hot|draw 的
#: 全部参数与判定都在 v3 里（`ALPHA_DRAW_SCARCITY` / `TAU_BALANCE` /
#: `BETA_DRAW_PROTECT` / `GAMMA1_ATTACK` / `GAMMA2_DM_DRAW`），
#: 渲染层只回显 `hints['draw_protection']['params']`。
#: 渲染标签一律**中文**（用户 2026-12-11：TG 报告面除队名外不得出现英文）。
#: 第一列是取值键（内部标识，不上面），第二列是报告上的中文名，第三列是 v3 落点。
#: 每个值都来自本场 `hints['draw_protection']`，本层不存任何比分清单。
DRAW_PROTECTION_FIELDS: tuple[tuple[str, str, str], ...] = (
    ('N_draw', '平局项数（有效具体比分）', 'scarcity.n_draw'),
    ('N_non_draw_mean', '胜负两向平均项数', 'scarcity.n_bar_non_draw'),
    ('C_draw', '稀疏度补偿系数', 'scarcity.c_draw'),
    ('delta_wl', '胜负分歧度', 'balance.delta_wl'),
    ('W_balance', '胶着权重', 'balance.w_balance'),
    ('S_draw_raw', '平局原始得分', 'protected.s_draw_raw'),
    ('B_draw', '均差偏离调整项', 'protected.b_draw'),
    ('S_draw_prot', '平局受保护得分', 'protected.s_draw_prot'),
    ('S_win', '竞争方向·胜 得分', 'competing.s_win'),
    ('S_loss', '竞争方向·负 得分', 'competing.s_loss'),
    ('G_attack', '对攻倾向指数', 'g_attack.g_attack'),
    ('delta_M_draw', '平向市热市短差', 'split.d_m_draw'),
    ('P_hot_draw', '倾市热高平概率', 'split.p_hot_draw'),
    ('P_short_draw', '倾市短低平概率', 'split.p_short_draw'),
)

#: 标定参数：(键名, 中文标签)。**本模块不写死任何数值**——
#: 五个参数（稀疏度补偿强度 / 胶着带宽 / 保护增益 / 两档敏感度）由 v3 的标定
#: 脚本产出，经 `hints['draw_protection']['params']` 带出；缺就写「未定」。
#:
#: 标签一律**纯中文**（用户 2026-12-11 硬约束：报告面除队名外不得出现英文单词、
#: 英文缩写；希腊字母参数名 `α/τ/β/γ1/γ2` 也算符号泄漏，已按同一要求换成中文名）。
#: 内部键名（第一列）不变，只改**报告上印的字**。
DRAW_PARAM_FIELDS: tuple[tuple[str, str], ...] = (
    ('alpha', '稀疏度补偿强度'),
    ('tau', '胶着带宽'),
    ('beta', '保护增益'),
    ('gamma1', '对攻倾向敏感度'),
    ('gamma2', '平向市热市短差敏感度'),
)

#: `identify_direction_and_matrix` 的**必填入参**（v3 签名，无默认值）。
#: 渲染层按这个顺序与名字调用；任何一项缺失就不调用，整段标未定。
V3_CALL_ARGS: tuple[str, ...] = (
    'dir_metrics', 'short_matrix', 'hot_matrix', 'lam_home', 'lam_away',
)


class ScoreDirectionV3Unavailable(RuntimeError):
    """`score_direction_v3` 缺失或不满足契约。**不静默降级**，直接抛出。"""


def _load_v3() -> Any:
    """按契约取 `score_direction_v3`；缺模块或缺名字就抛明确错误。"""
    try:
        import score_direction_v3 as v3
    except ModuleNotFoundError as exc:
        raise ScoreDirectionV3Unavailable(
            '缺少 score_direction_v3 模块（核心判别逻辑 v3 尚未落地）：'
            '本段按契约直接失败，不静默降级。缺件：score_direction_v3'
        ) from exc
    missing = [name for name in REQUIRED_V3_NAMES if not hasattr(v3, name)]
    if missing:
        raise ScoreDirectionV3Unavailable(
            'score_direction_v3 不满足契约，缺少：' + '/'.join(missing)
        )
    return v3


def _analyzer() -> Any:
    """`DeepSeekAnalyzer`：分组判据与网格的唯一出处，惰性导入避免循环依赖。"""
    import blade_deepseek_pipeline as pipe

    return pipe.DeepSeekAnalyzer


def _finite(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _group_by_direction(rows: Any) -> dict[str, list[str]]:
    """把 `split_hot_short` 的一组行折成 `{方向: [比分]}`，三键恒在。"""
    out: dict[str, list[str]] = {d: [] for d in DIRECTIONS}
    for row in rows or []:
        wdl = str(row.get('wdl') or '')
        if wdl in out:
            out[wdl].append(str(row.get('score') or ''))
    return out


def direction_metrics(rows: Any) -> dict[str, Any]:
    """逐方向折让度量（Δ = 市均赔率 − 竞彩官方赔率，原始赔率量纲）。

    `metrics` 只含三向齐全的方向；`missing` 逐项点名缺哪个方向的哪个量
    （`胜.signed_diff` 这种写法）。缺价 / 非有限 / `deviation < 0` 一律按缺失处理。
    """
    metrics: dict[str, dict[str, float]] = {}
    priced: dict[str, int] = {}
    unpriced: dict[str, int] = {}
    missing: list[str] = []
    for direction in DIRECTIONS:
        deltas: list[float] = []
        skipped = 0
        for row in rows or []:
            if str(row.get('wdl') or '') != direction:
                continue
            market = _finite(row.get('market'))
            jc = _finite(row.get('jc'))
            if market is None or jc is None or market <= 1 or jc <= 1:
                skipped += 1
                continue
            deltas.append(market - jc)
        priced[direction] = len(deltas)
        unpriced[direction] = skipped
        if not deltas:
            missing.extend([f'{direction}.signed_diff', f'{direction}.deviation'])
            continue
        signed = sum(deltas) / len(deltas)
        deviation = sum(abs(value) for value in deltas) / len(deltas)
        if not math.isfinite(signed) or not math.isfinite(deviation) or deviation < 0:
            missing.extend([f'{direction}.signed_diff', f'{direction}.deviation'])
            continue
        metrics[direction] = {
            'signed_diff': round(signed, 4),
            'deviation': round(deviation, 4),
            # 逐比分 |Δ| 分布。判别模块的平局标定（α 的相对深度、γ1/γ2 的换算
            # 单位）要的是**分布**而不是均值，所以这里把整条列表带出去——这是
            # 补齐 `score_direction_v3.per_match_dir_metrics` 已产出的同名字段，
            # 不是给缺项填默认值。
            'abs_deltas': [abs(value) for value in deltas],
        }
    return {'metrics': metrics, 'priced': priced, 'unpriced': unpriced, 'missing': missing}


#: 本渲染层**不导出**任何 hint，也不持有任何阈值。
#:
#: 曾经这里有两个函数 `draw_balance_hint()` / `high_scoring_hint()`，各自带一个
#: 写死的阈值。那是渲染层自己造的第二套口径，与「不许写死成常量布尔，必须由本场
#: 数据导出」直接冲突，已整体删除（含那个 0.35 常量与「与 v3 同一个数」的注解——
#: 渲染层不该有自己对阈值的判断依据）。
#:
#: 现在的唯一来源是判别模块自己：`score_direction_v3` 已删掉布尔 hint，
#: `identify_direction_and_matrix()` 不收布尔，改收 `lam_home` / `lam_away`，由模块
#: 内部按连续数学四式算平局保护、`G_attack` 与 `P_hot|draw`，参数标定写在该模块的
#: 常量注释里。
#:
#: 渲染层只读 `res.hints['draw_protection']` 里模块算好的数，一个阈值都不重复定义。


def _draw_rows(rows: Any, drawset: dict[str, tuple[str, ...]] | None) -> dict[str, dict[str, Any]]:
    """平局各比分的报价底座。比分清单**只从判别模块来**（`drawset`）；缺来源就空表。"""
    if not drawset:
        return {}
    by_score = {str(r.get('score') or ''): r for r in (rows or [])}
    out: dict[str, dict[str, Any]] = {}
    for score in (*drawset['specific'], *drawset['other']):
        row = by_score.get(score) or {}
        market = _finite(row.get('market'))
        jc = _finite(row.get('jc'))
        delta = (market - jc) if (market is not None and jc is not None) else None
        if score in drawset['low']:
            side = '市短低平'
        elif score in drawset['high']:
            side = '市热高平'
        else:
            side = '平其它（缺赔目录格）'
        out[score] = {
            'score': score, 'side': side, 'market': market, 'jc': jc, 'delta': delta,
            'priced': market is not None and jc is not None,
        }
    return out


def _dig(block: Any, path: str) -> Any:
    """按 `'scarcity.c_draw'` 这种点路径取值；任一层缺失返回 None。"""
    node: Any = block
    for part in path.split('.'):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _draw_protection(res: Any) -> dict[str, Any]:
    """平局保护的 14 个量：**全部从 v3 的返回值里取**，本层不实现这套数学。

    取值口是 `res.hints['draw_protection']`——`score_direction_v3._compute_draw_protection`
    的真实落点。逐项路径见 `DRAW_PROTECTION_FIELDS` 第三列。

    两个例外（v3 没把它们放进 `hints`）：
        * `S_win` / `S_loss` 取自 `res.direction_assessments[方向]['score_for_direction']`，
          那是 v3 `_build_direction_profile` 的产出，正是竞争方向得分。

    缺项或非有限数（NaN / inf / 非数）→ 该量记 `None`，报告渲染「未定」并点名。
    **不补 0、不猜、不写默认值**；α/τ/β/γ1/γ2 只从 `hints['draw_protection']['params']`
    回显，本模块不定义任何数值。

    返回 `{values, params, missing, param_missing, split, split_basis, formulas}`。
    """
    hints = getattr(res, 'hints', None)
    block = hints.get('draw_protection') if isinstance(hints, dict) else {}
    if not isinstance(block, dict):
        block = {}
    params = block.get('params') if isinstance(block.get('params'), dict) else {}
    assessments = getattr(res, 'direction_assessments', None)
    if not isinstance(assessments, dict):
        assessments = {}

    def _competing(direction: str) -> Any:
        entry = assessments.get(direction)
        return entry.get('score_for_direction') if isinstance(entry, dict) else None

    values: dict[str, float | None] = {}
    missing: list[str] = []
    derived: dict[str, str] = {}
    for key, label, path in DRAW_PROTECTION_FIELDS:
        if path == 'competing.s_win':
            raw = _competing('胜')
        elif path == 'competing.s_loss':
            raw = _competing('负')
        else:
            raw = _dig(block, path)
        if raw is None and key == 'delta_M_draw':
            # 分流不可用时 v3 的 `derive_draw_split` 在 `G_attack` 缺失处提前返回，
            # 于是 `split.d_m_draw` 不带出来。但这个数**同一份**就在 v3 返回的
            # `matrix_comparison['平']['hot_minus_short']` 里——v3 自己正是拿它去调
            # `derive_draw_split` 的。这里读同一份 v3 输出，不是渲染层另算一个。
            raw = _dig(
                {'matrix_comparison': getattr(res, 'matrix_comparison', None)},
                'matrix_comparison.平.hot_minus_short',
            )
            if raw is not None:
                derived[key] = '判别模块的方向比对读数（平向市热市短差）'
        number = _finite(raw)
        values[key] = number
        if number is None:
            missing.append(label)

    param_values: dict[str, float | None] = {}
    param_missing: list[str] = []
    for key, label in DRAW_PARAM_FIELDS:
        number = _finite(params.get(key))
        param_values[key] = number
        if number is None:
            param_missing.append(label)

    split, split_basis = _split_from_probability(values.get('P_hot_draw'), res)
    # v3 `120c85a` 起把「保护可用」与「分流可用」拆成两个字段：
    #   保护项（C_draw / W_balance / S_draw,raw / B_draw）决定平局这一臂能否参战；
    #   分流项（G_attack / ΔM_draw）只在**定平之后**决定能不能给比分池。
    # 两者的缺失必须分开渲染：分流缺了不代表方向未定。
    split_available = block.get('split_available')
    split_available = bool(split_available) if isinstance(split_available, bool) else None
    split_missing = [
        str(m) for m in (block.get('split_missing') or []) if str(m or '').strip()
    ]
    return {
        'values': values,
        'params': param_values,
        'missing': missing,
        'param_missing': param_missing,
        'split': split,
        'split_basis': split_basis,
        'split_available': split_available,
        'split_missing': split_missing,
        # 哪些量不是从 `hints['draw_protection']` 直接读到、而是从 v3 另一处同一份
        # 输出补到的（当前只有 `ΔM_draw` 一种情况）。渲染层会标注来源。
        'derived': derived,
        # 口径说明由 v3 带出（B_draw 是本项目口径，不是原文）；渲染层只转述。
        'formulas': {k: block.get(k) for k in ('b_draw_formula',) if block.get(k)},
    }


def _split_from_probability(p_hot: float | None, res: Any) -> tuple[dict[str, Any], str]:
    """分流结论**直接读判别模块的判定**（`split.prefer` / `split.high_draw`），不自己比阈值。

    `P_hot|draw ≥ 0.5` 这条界线在判别模块的 `derive_draw_split` 里，渲染层只转述它的
    `prefer` 字符串。自己再比一次 0.5 就是第二套阈值判断——两边一旦分叉，同一场
    会出现两个分流结论。

    比分池同样只读模块（`draw_score_sets()`）：高平/低平两组比分**不在本层存**。
    概率与判定都缺失时**不猜**：模块给了 `draw_sub_pool` 就转述并标明「概率未形成」，
    两者都没有写未定。
    """
    hints = getattr(res, 'hints', None)
    block = hints.get('draw_protection') if isinstance(hints, dict) else {}
    split_block = block.get('split') if isinstance(block, dict) else {}
    split_block = split_block if isinstance(split_block, dict) else {}
    prefer = str(split_block.get('prefer') or '')
    high = split_block.get('high_draw')
    pool = getattr(res, 'draw_sub_pool', None)
    pool_list = [str(s) for s in pool] if isinstance(pool, (list, tuple)) else []
    drawset = draw_score_sets()

    if p_hot is not None and isinstance(high, bool):
        label = '市热高平' if high else '市短低平'
        if drawset is None:
            basis = (
                f'倾市热高平概率={p_hot:.2f} → {"≥" if high else "<"} 0.50'
                f'（判别模块分流判定：{prefer or label}）｜{DRAW_SOURCE_MISSING}，本行不比分明细'
            )
            return {'pool': [], 'label': label}, basis
        scores = list(drawset['high'] if high else drawset['low'])
        basis = (
            f'倾市热高平概率={p_hot:.2f} → {"≥" if high else "<"} 0.50'
            f'（判别模块分流判定：{prefer or label}）'
        )
        if pool_list and set(pool_list) != set(scores):
            basis += f'｜注意：模块比分池={pool_list} 与分流判定不一致'
        return {'pool': scores, 'label': label}, basis
    if pool_list:
        if drawset is None:
            return (
                {'pool': pool_list, 'label': '未定'},
                f'倾市热高平概率未形成，按模块比分池={pool_list} 转述｜{DRAW_SOURCE_MISSING}',
            )
        low = set(pool_list) == set(drawset['low'])
        high_pool = set(pool_list) == set(drawset['high'])
        label = '市短低平' if low else ('市热高平' if high_pool else '未定')
        return (
            {'pool': pool_list, 'label': label},
            f'倾市热高平概率未形成，按模块比分池={pool_list} 转述',
        )
    gap = '、'.join(
        str(m) for m in (block.get('split_missing') or []) if str(m or '').strip()
    )
    reason = f'（缺 {gap}）' if gap else ''
    return {'pool': [], 'label': '未定'}, f'倾市热高平概率未形成{reason}，模块也未给比分池'


def match_facts(pack: Any = None, *, lam_home: Any = None, lam_away: Any = None) -> dict[str, Any]:
    """一场比赛的全部输入事实。**只读**，不改任何判别口径。"""
    analyzer = _analyzer()
    rows = analyzer._raw_odds_rows(pack if isinstance(pack, dict) else {})
    parts = analyzer.split_hot_short([row for row in rows if isinstance(row, dict)])
    metrics_info = direction_metrics(rows)

    missing: list[str] = list(metrics_info['missing'])
    if not parts['short'] and not parts['hot']:
        missing.append('市热市短分组（市短与市热均为空）')
    for direction in DIRECTIONS:
        if not parts['short'] and not parts['hot']:
            break
        if not _group_by_direction(parts['short'])[direction] and not _group_by_direction(
                parts['hot'])[direction]:
            missing.append(f'{direction}组（市短/市热均无本场项）')

    return {
        'rows': rows,
        'parts': parts,
        'short_by_dir': _group_by_direction(parts['short']),
        'hot_by_dir': _group_by_direction(parts['hot']),
        'metrics': metrics_info['metrics'],
        'priced': metrics_info['priced'],
        'unpriced': metrics_info['unpriced'],
        'draw_rows': _draw_rows(rows, draw_score_sets()),
        'missing': list(dict.fromkeys(missing)),
        'lam_home': _finite(lam_home),
        'lam_away': _finite(lam_away),
    }


def _grid(header: list[str], rows: list[list[str]], aligns: list[str]) -> list[str]:
    """等宽网格：复用 pipeline 的唯一实现，渲染前先自检对齐。

    本函数只渲染**一页**。整段太长时由装配侧 `paginate_grid_section` 按行分页
    （每页重挂表头），本层不重复实现分页——分页与补位都只有一处实现。
    """
    import blade_deepseek_pipeline as pipe

    grid = pipe.build_grid_lines(header, rows, aligns=aligns)
    check = pipe.grid_aligns_report(grid)
    if not check.get('aligned'):
        raise ValueError(f'逐场拆解段网格未对齐：{check}')
    return grid


def _fmt(value: Any) -> str:
    """报告面数值：定点 2 位（用户 2026-12-11），缺值写「未定」、不写 0.00。"""
    number = _finite(value)
    return '未定' if number is None else f'{number:.2f}'


def _fmt_signed(value: Any) -> str:
    number = _finite(value)
    return '未定' if number is None else f'{number:+.2f}'


def _score_list(scores: Any) -> str:
    items = [str(s) for s in (scores or []) if str(s or '').strip()]
    return ' / '.join(items) if items else '无'


# --------------------------------------------------------------------------- #
# 第 1 件：市短 12 项 / 市热 10 项 的胜平负项数与层级对比
# --------------------------------------------------------------------------- #
def _directory() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """31 项目录里市短 / 市热两张固定矩阵（唯一出处 `score_matrix_attribution`）。"""
    import score_matrix_attribution as sma

    return sma.SHORT_MATRIX, sma.HOT_MATRIX


def _count_tier_lines(facts: dict[str, Any]) -> list[str]:
    """目录清单逐字照抄 + 逐场「命中了几项、是哪几项」。"""
    short_dir, hot_dir = _directory()
    rows: list[list[str]] = []
    for matrix, directory, groups in (
        ('市短', short_dir, facts['short_by_dir']),
        ('市热', hot_dir, facts['hot_by_dir']),
    ):
        for direction in DIRECTIONS:
            catalog = [str(s) for s in directory.get(direction, [])]
            live = [str(s) for s in groups.get(direction, [])]
            catalog_set = set(catalog)
            hit = [s for s in catalog if s in set(live)]
            outside = [s for s in live if s not in catalog_set]
            rows.append([
                matrix, direction, str(len(catalog)),
                f'{len(hit)}／{len(catalog)}', _score_list(hit),
                _score_list(outside), LAYER_TAGS[(matrix, direction)],
            ])
    lines = [SHORT_MATRIX_TEXT, HOT_MATRIX_TEXT]
    lines.extend(_grid(
        ['矩阵', '方向', '目录项数', '命中', '本场命中项', '本场目录外项', '层级'],
        rows,
        ['center', 'center', 'right', 'right', 'left', 'left', 'left'],
    ))
    return lines


# --------------------------------------------------------------------------- #
# 第 2 件：平局专项
# --------------------------------------------------------------------------- #
def _draw_lines(facts: dict[str, Any], protection: dict[str, Any],
                actual: str, direction: str) -> list[str]:
    """平局专项三张表：平局比分报价 → 保护量 → 分流量。

    表的顺序就是规范 §D 的判定顺序（定方向 → 平局保护 → 分流），也是读者追问
    「为什么是平、平又是哪一档」的顺序。数字一律按报告面口径 2 位小数。
    """
    lines = _draw_price_table(facts, actual)
    lines.extend(_draw_protection_table(protection, direction))
    lines.extend(_draw_split_table(protection, direction))
    return lines


def _draw_price_table(facts: dict[str, Any], actual: str) -> list[str]:
    """平局各比分的报价与命中状态。比分清单只读判别模块；读不到就点名跳过。"""
    drawset = draw_score_sets()
    if drawset is None:
        return [f'  {DRAW_SOURCE_MISSING}：判别模块未给出平局比分，本表跳过（不回落任何清单）']
    rows: list[list[str]] = []
    for score in (*drawset['specific'], *drawset['other']):
        info = facts['draw_rows'].get(score)
        if not info:
            continue
        if not info['priced']:
            state = '缺赔，无有价'
        elif not actual:
            state = '有价，赛前无实际比分'
        elif actual == score:
            state = '命中本场实际比分'
        else:
            state = '未落本场实际比分'
        rows.append([
            score, info['side'],
            '—' if info['market'] is None else f'{info["market"]:.2f}',
            '—' if info['jc'] is None else f'{info["jc"]:.2f}',
            '—' if info['delta'] is None else f'{info["delta"]:+.2f}',
            state,
        ])
    return _grid(
        ['比分', '归属组', '市均', '竞彩', '折叠差', '状态'],
        rows,
        ['left', 'left', 'right', 'right', 'right', 'left'],
    )


def _protection_rows(protection: dict[str, Any]) -> list[list[str]]:
    """保护量那 9 个数：稀疏度 → 胶着 → 得分 → 竞争方向得分。"""
    values = protection['values']
    missing = set(protection['missing'])
    rows: list[list[str]] = []
    for key, label, _path in DRAW_PROTECTION_FIELDS:
        if key in ('G_attack', 'delta_M_draw', 'P_hot_draw', 'P_short_draw'):
            continue
        rows.append([label, _cell(values.get(key), label in missing), _unit_of(key)])
    return rows


def _draw_protection_table(protection: dict[str, Any], direction: str) -> list[str]:
    """平局保护量（含竞争方向得分，用于证明反超或未反超）。"""
    lines = _grid(
        ['量', '取值', '单位'],
        _protection_rows(protection),
        ['left', 'right', 'left'],
    )
    win = protection['values'].get('S_win')
    loss = protection['values'].get('S_loss')
    prot = protection['values'].get('S_draw_prot')
    verdict = _overtake_verdict(direction, prot, win, loss)
    lines.append(' 反超判定：' + verdict)
    if protection['param_missing']:
        lines.append(
            ' 参数未形成：' + '、'.join(protection['param_missing'])
            + '（参数由标定脚本产出，本段不写默认值）'
        )
    else:
        params = protection['params']
        # 参数只回显模块带出的值，**本模块不定义也不校验这些数**。
        shown = '、'.join(
            f'{label.split("（")[0]}={params[key]:.2f}'
            for key, label in DRAW_PARAM_FIELDS
        )
        lines.append(' 参数：' + shown)
    return lines


def _draw_split_table(protection: dict[str, Any], direction: str) -> list[str]:
    """分流量那 5 个数：G_attack → ΔM_draw → 两个概率 → 分流结论。"""
    values = protection['values']
    missing = set(protection['missing'])
    rows: list[list[str]] = []
    for key, label, _path in DRAW_PROTECTION_FIELDS:
        if key not in ('G_attack', 'delta_M_draw', 'P_hot_draw', 'P_short_draw'):
            continue
        rows.append([label, _cell(values.get(key), label in missing), _unit_of(key)])
    split = protection['split']
    # v3 无论方向是不是平都会算 `P_hot|draw`（它在定方向之后、落比分之前）。
    # 所以概率**照实输出**；只在方向上说明「这一档不用于落比分」——写「不启动」
    # 却同时印着概率，是同一条消息里自相矛盾。
    #
    # 结论格只放**结论本身**（用户点名要的那一格），依据与推导放表外一行：
    # 长句塞进表格会把整张表撑到两倍宽，读者反而看不出哪一格是结论。
    #
    # 四种状态必须分开写，因为它们的「未定」不是一回事：
    #   a) 方向未定          → 整段都还没有结论，写「未定（本场方向未定）」
    #   b) 方向=平、分流可用  → 给出高低平与比分池
    #   c) 方向=平、分流不可用 → **方向已定**，只是比分池给不出。这是 v3 `120c85a`
    #      明确要求的语义：不能写成「未定」，否则读者会以为方向也没定下来
    #   d) 方向=胜/负         → 概率照出，标明这一档不用于落比分
    split_ok = protection.get('split_available')
    if direction in ('未定', ''):
        conclusion = '未定（本场方向未定）'
    elif direction == '平' and split_ok is False:
        # 缺哪一项写在表外的「分流依据」行里，格子里只放结论——
        # 把 `G_attack(无有效总进球报价)` 这种长串塞进来会把整张表撑宽。
        conclusion = '方向已定（平）、比分池给不出'
    else:
        conclusion = (
            split['label']
            + '｜' + (' / '.join(split['pool']) if split['pool'] else '未定')
        )
        if direction != '平':
            conclusion += f'（本场方向={direction}，不用于落比分）'
    rows.append(['分流结论', conclusion, '—'])
    lines = _grid(['量', '取值', '单位'], rows, ['left', 'left', 'left'])
    derived = protection.get('derived') or {}
    if derived.get('delta_M_draw'):
        lines.append(' 取值来源：平向市热市短差取自 ' + derived['delta_M_draw'] + '（同一份判别模块输出）')
    lines.append(' 分流依据：' + protection['split_basis'])
    if direction == '平' and split_ok is False:
        gap = '、'.join(protection.get('split_missing') or []) or '分流项'
        lines.append(' 缺件：' + gap)
        # 把「方向成立不依赖分流」这件事写成**本场读数**，不印固定判读模板。
        prot = values.get('S_draw_prot')
        win = values.get('S_win')
        loss = values.get('S_loss')
        best = max(win, loss) if win is not None and loss is not None else None
        lines.append(
            f' 方向与分流：方向=平由平局保护项定（受保护得分 {_fmt(prot)}'
            f' 对 竞争方向最高 {_fmt(best)}），不依赖 λ；'
            f'分流项缺「{gap}」，只影响比分池、不影响方向成立。'
        )
    return lines


def _cell(value: float | None, missing: bool) -> str:
    """表内一个量：有值按报告面口径 2 位输出，缺就写「未定」、绝不写 0.00。"""
    if missing or value is None:
        return '未定'
    return '未定' if not _is_finite(value) else f'{value:.2f}'


def _is_finite(value: Any) -> bool:
    return _finite(value) is not None


def _unit_of(key: str) -> str:
    """单位只写在表头/单位列，不逐格重复。"""
    return {
        'N_draw': '项',
        'N_non_draw_mean': '项',
        'C_draw': '倍',
        'delta_wl': '得分',
        'W_balance': '权重',
        'S_draw_raw': '得分',
        'B_draw': '得分',
        'S_draw_prot': '得分',
        'S_win': '得分',
        'S_loss': '得分',
        'G_attack': '无量纲',
        'delta_M_draw': '项差',
        'P_hot_draw': '概率',
        'P_short_draw': '概率',
    }.get(key, '—')


def _overtake_verdict(direction: str, prot: float | None,
                      win: float | None, loss: float | None) -> str:
    """保护得分是否反超竞争方向——结论只陈述数值关系，不改方向。

    `direction` 已经是判别模块定的方向；这一行是**读者核对用**，写清
    「平局受保护得分 vs 胜/负得分」的相对关系，以及方向是不是平。
    """
    if prot is None or win is None or loss is None:
        return '未定（缺 平局受保护得分 / 胜向得分 / 负向得分）'
    best = max(win, loss)
    who = '胜' if win >= loss else '负'
    relation = '高于' if prot > best else ('等于' if prot == best else '低于')
    return (
        f'平局受保护得分={prot:.2f} {relation} 竞争方向最高分（{who}={best:.2f}）'
        f'｜本场方向={direction or "未定"}'
    )


# --------------------------------------------------------------------------- #
# 第 3 件：规则一
# --------------------------------------------------------------------------- #
def _structure_label(profile: Any, deviation: float | None) -> str:
    """规则一的结构标签：**直接读判别模块的 `direction_profile`**，不另判一遍。

    判别模块的 `_build_direction_profile` 对胜/负分支把「偏离度低于/高于三向均值」
    写进 `direction_profile`，平分支走的是另一条支路（少比分专项，不参与偏离度分档）。
    所以这里按方向分开映射：

        胜/负 · 低于均值 → 偏离小、结构稳
        胜/负 · 高于均值 → 折让/偏离大、结构分化
        胜/负 · 居中     → 偏离居中、结构中性
        平               → 平局少比分专项（平向独立分支，不做偏离度分档）

    阈值与比较对象都在判别模块里，渲染层再算一遍就是第二套判别逻辑——两边一旦分叉，
    同一场比赛的「结构稳/分化」会有两个答案。
    """
    if deviation is None:
        return '未定（该方向无有价项）'
    text = str(profile or '')
    if '平局少比分专项' in text:
        return '平局少比分专项（平向独立分支，不做偏离度分档）'
    if '偏离度低于均值' in text:
        return '偏离小、结构稳'
    if '偏离度高于均值' in text:
        return '折让/偏离大、结构分化'
    if '偏离度居中' in text:
        return '偏离居中、结构中性'
    return '未定（判别模块未给出该方向的结构标签）'


def _rule_one_lines(comparison: dict[str, Any], metrics: dict[str, dict[str, float]],
                    assessments: dict[str, Any] | None = None) -> list[str]:
    """每方向「市短项数 + 市热项数 = 同向数量和」+ 均差 + 偏离度 + 结构判定。

    数字全部来自本场 `split_hot_short` 与本场指标，**不读静态 9/4/9**。

    「偏离度」与「绝对偏离度」在本段是**同一个数**（`deviation` 就是 |Δ| 均值），
    旧表把它印成两列，同一信息在一张表里出现两次。这里只留一列，口径写在表外
    一行（用户 2026-12-11 的简洁要求；不删任何数字）。单位进表头，格子只放数。
    """
    deviations = [
        float(metrics[d]['deviation']) for d in DIRECTIONS if d in metrics
    ]
    avg_deviation = round(sum(deviations) / len(deviations), 4) if deviations else None
    rows: list[list[str]] = []
    for direction in DIRECTIONS:
        cmp_row = comparison.get(direction) or {}
        short_n = int(cmp_row.get('short_count', 0) or 0)
        hot_n = int(cmp_row.get('hot_count', 0) or 0)
        signed = _finite((metrics.get(direction) or {}).get('signed_diff'))
        dev = _finite((metrics.get(direction) or {}).get('deviation'))
        rows.append([
            direction, str(short_n), str(hot_n), f'{short_n}+{hot_n}={short_n + hot_n}',
            _fmt_signed(signed), _fmt(dev),
            _structure_label((assessments or {}).get(direction, {}).get('direction_profile'), dev),
        ])
    lines = _grid(
        ['方向', '市短项数', '市热项数', '同向数量和', '均差', '偏离度', '结构判定'],
        rows,
        ['center', 'right', 'right', 'center', 'right', 'right', 'left'],
    )
    tail = '' if avg_deviation is None else f'｜三向偏离度均值 {avg_deviation:.2f}'
    lines.append(
        ' 规则一：均差=该方向有价项的差值均值（差值=市均−竞彩，负为折让）'
        '｜偏离度=绝对偏离度（差值绝对值的均值）'
        '｜结构判定读判别模块的方向画像（与该方向三向均值比）'
        + tail
    )
    return lines


# --------------------------------------------------------------------------- #
# 第 4 件：规则二
# --------------------------------------------------------------------------- #
def _rule_two_lines(comparison: dict[str, Any], res: Any) -> list[str]:
    """三方向同向之和的比对，以及联合规则一之后判成的方向。"""
    terms = []
    totals = []
    for direction in DIRECTIONS:
        row = comparison.get(direction) or {}
        short_n = int(row.get('short_count', 0) or 0)
        hot_n = int(row.get('hot_count', 0) or 0)
        terms.append(f'{direction}={short_n}+{hot_n}')
        totals.append(f'{direction}{short_n + hot_n}')
    chosen = str(getattr(res, 'predicted_direction', '') or '未定')
    reason = str(getattr(res, 'direction_reason', '') or '')
    return [
        ' 规则二：' + '、'.join(terms),
        ' 同向之和：' + '、'.join(totals),
        f' 联合规则一后定方向：{chosen}｜{reason or "判别模块未给出理由"}',
    ]


# --------------------------------------------------------------------------- #
# 第 5 件：反推市热 / 市短
# --------------------------------------------------------------------------- #
def _reverse_lines(res: Any) -> list[str]:
    matrix = str(getattr(res, 'likely_matrix', '') or '未定')
    reason = str(getattr(res, 'matrix_reason', '') or '')
    return [f' 反推矩阵：倾向 {matrix} 比分｜{reason or "判别模块未给出理由"}']


# --------------------------------------------------------------------------- #
# 第 6 件：最终归属 + 四项读数
# --------------------------------------------------------------------------- #
def _land_score(direction: str, matrix: str, facts: dict[str, Any],
                pool: list[str]) -> dict[str, Any]:
    """方向与矩阵已定之后，在该组内落本场归属比分。

    定序是**多键**的（禁止只用「市均赔率最低」一个键），三个键依次是：

    1. 组内**市均占比降序** —— 本场市场给这个比分的概率权重；
    2. 组内 **Δ 与本矩阵方向的一致性降序** —— 市短取 Δ 最负（折让最深）、
       市热取 Δ 最正（超理论最多），作为同占比档位的先后；
    3. 展示序（总进球升序 → 净胜球升序 → 其它末位）。

    第 2 键**不能**当第 1 键：市热组里 Δ 最正的常年是 5-0/5-1 这类长尾格，
    让它当首位等于用「超理论最多」把归属锁死在冷门上。方向本身由规则一 +
    规则二给出，不读这里的任何赔率键。
    平局不缩点：整组并列给出。
    """
    if direction == '平':
        scores = [s for s in pool if s]
        if not scores:
            return {'scores': [], 'basis': '平局分组为空（判别模块未给出平局比分池）'}
        return {'scores': scores, 'basis': '平局按整组并列给出，不缩成单点'}

    groups = facts['short_by_dir'] if matrix == '市短' else facts['hot_by_dir']
    pool_set = {str(s) for s in groups.get(direction, [])}
    in_group = [
        row for row in facts['rows']
        if str(row.get('wdl') or '') == direction and str(row.get('score') or '') in pool_set
    ]
    if not in_group:
        return {
            'scores': [],
            'basis': f'{matrix}·{direction} 组内无本场项（不改用另一矩阵的比分）',
        }

    import blade_deepseek_pipeline as pipe

    sign = -1.0 if matrix == '市短' else 1.0

    def _key(row: dict[str, Any]) -> tuple[float, float, tuple[int, int, int]]:
        share = _finite(row.get('market_pct'))
        delta = _finite(row.get('diff_exact'))
        aligned = sign * delta if delta is not None else 0.0
        return (-(share if share is not None else 0.0), -aligned, pipe.score_sort_key(row['score']))

    ordered = sorted(in_group, key=_key)
    return {
        'scores': [str(ordered[0].get('score') or '')],
        'basis': f'{matrix}·{direction} 组内按市均占比→Δ 方向一致度→展示序取首位',
    }


def _final_lines(res: Any, facts: dict[str, Any], landed: dict[str, Any],
                 actual: str) -> list[str]:
    """最终归属 + 方向判定 / 矩阵覆盖率 / 全列命中率 / 比分精确命中率（四项并列）。"""
    direction = str(getattr(res, 'predicted_direction', '') or '未定')
    matrix = str(getattr(res, 'likely_matrix', '') or '未定')
    scores = landed.get('scores') or []

    covered = (
        len(facts['parts']['short']) + len(facts['parts']['hot'])
        + len(facts['parts']['edge'])
    )
    coverage = round(covered / TOTAL_DIRECTORY_SCORES, 4)
    hot_set = {str(r.get('score') or '') for r in facts['parts']['hot']}
    short_set = {str(r.get('score') or '') for r in facts['parts']['short']}
    missing_n = len(facts['parts']['missing'])

    if actual:
        column_hit = '1/1 = 1.00' if actual in hot_set else '0/1 = 0.00'
        if actual in scores:
            exact, exact_basis = '1/1 = 1.00', '实际比分即本场归属比分'
        else:
            exact, exact_basis = '0/1 = 0.00', '实际比分不是本场归属比分'
        if direction == '平':
            exact_basis += '（平局按整组口径）'
    else:
        column_hit = '未定（无实际比分）'
        exact, exact_basis = '未定（无实际比分）', '赛前不给比分命中率'

    rows = [
        ['最终归属比分', _score_list(scores), landed.get('basis', '')],
        ['静态基线层名',
         f'{matrix}（本场归属矩阵）' if matrix in ('市短', '市热') else '未定',
         '静态目录归属，与本场归属分列'],
        # 方向理由已经在「联合规则一后定方向」那一行给过全文（同一信息只出现一次），
        # 这里只留结论本身——长句塞进表格会把整张表撑宽。
        ['方向判定', direction, '见上「联合规则一后定方向」'],
        ['矩阵覆盖率', f'{covered}/{TOTAL_DIRECTORY_SCORES} = {coverage:.2f}',
         '市短{}/市热{}/同价{}/缺赔{}'.format(
             len(short_set), len(hot_set), len(facts['parts']['edge']), missing_n)],
        ['全列命中率', column_hit, '实际比分是否落在本场市热全列'],
        ['比分精确命中率', exact, exact_basis],
    ]
    lines = _grid(['读数', '取值', '口径'], rows, ['left', 'left', 'left'])
    return lines


class _EmptyResult:
    """未定时的空结果：字段齐全但全部「未定」，避免下游取不到属性。"""

    predicted_direction = '未定'
    direction_reason = '未定（缺本场分组或本场指标）'
    likely_matrix = '未定'
    matrix_reason = '未定（方向未定，反推不启动）'
    draw_sub_pool: ClassVar[list[str]] = []
    direction_assessments: ClassVar[dict[str, dict]] = {}
    matrix_comparison: ClassVar[dict[str, dict]] = {}


def _undetermined_lines(facts: dict[str, Any], actual: str,
                        degraded: list[str]) -> list[str]:
    """未定分支：六件事的骨架都在，数值一律「未定」，绝不回落到静态 9/4/9。"""
    empty = _EmptyResult()
    lines = _count_tier_lines(facts)
    lines.extend(_draw_lines(facts, _draw_protection(empty), actual, '未定'))
    lines.extend(_grid(
        ['方向', '市短项数', '市热项数', '同向数量和', '均差', '偏离度', '结构判定'],
        [[d, '未定', '未定', '未定', '未定', '未定', '未定（缺本场指标）']
         for d in DIRECTIONS],
        ['center', 'right', 'right', 'center', 'right', 'right', 'left'],
    ))
    lines.append(' 规则二：未定（缺本场分组或本场指标，不回落静态计数）')
    lines.append(' 同向之和：未定、未定、未定')
    lines.append(' 反推矩阵：未定（方向未定，反推不启动）')
    lines.extend(_final_lines(empty, facts, {'scores': [], 'basis': '未定'}, actual))
    return lines


def build_match_discrimination_block(
    pack: Any = None, *,
    home: Any = '',
    away: Any = '',
    match_id: Any = '',
    lam_home: Any = None,
    lam_away: Any = None,
    actual_score: Any = '',
    indent: str = '',
) -> list[str]:
    """一场比赛的完整逐场拆解段（不含段标题）。缺源时输出未定 + degraded。"""
    analyzer = _analyzer()
    actual = str(actual_score or '').replace('：', '-').replace(':', '-').strip()
    facts = match_facts(pack, lam_home=lam_home, lam_away=lam_away)

    lines: list[str] = list(analyzer._team_pair_lines(home, away, match_id))
    degraded: list[str] = []

    try:
        v3 = _load_v3()
    except ScoreDirectionV3Unavailable as exc:
        v3 = None
        degraded.append(str(exc))

    res: Any = None
    if v3 is not None and not facts['missing']:
        try:
            # v3 的签名是**五个必填位置参数**：dir_metrics / short_matrix /
            # hot_matrix / lam_home / lam_away。两个布尔 hint 参数已被 v3 删除
            # （平局保护改连续数学），渲染层不再导出任何 hint。
            #
            # λ 缺失时**照样调用**：v3 会把「平局这一臂」判为不可评估，方向仍由
            # 胜/负两臂定出并标 degraded（见 v3 `identify_direction_and_matrix`
            # 的注释）。在这里提前短路会让 λ 缺失的场次连胜负方向都拿不到。
            res = v3.identify_direction_and_matrix(
                facts['metrics'],
                facts['short_by_dir'],
                facts['hot_by_dir'],
                facts['lam_home'],
                facts['lam_away'],
            )
        except (KeyError, TypeError, ValueError) as exc:  # v3 显式拒绝这组输入
            degraded.append(f'v3 拒绝本场输入：{type(exc).__name__}: {exc}')
            res = None
        else:
            if str(getattr(res, 'predicted_direction', '') or '') not in DIRECTIONS:
                # v3 给了明确理由（指标缺失 / 零信息短路），逐条转述，不自己编一句。
                reason = str(getattr(res, 'direction_reason', '') or '').strip()
                if reason:
                    degraded.append(reason)
                for item in (getattr(res, 'missing', None) or []):
                    degraded.append(str(item))
                res = None
            elif getattr(res, 'degraded', False):
                # 方向给出来了，但某一条臂没参与比较（例如 λ 缺失 → 平局臂不可评估）。
                # 照样出数，同时把 v3 的 missing 如实带到段里。
                for item in (getattr(res, 'missing', None) or []):
                    degraded.append(str(item))

    if res is None:
        degraded.extend(facts['missing'])
        body = [' 未定：' + '；'.join(dict.fromkeys(degraded))]
        body.extend(_undetermined_lines(facts, actual, degraded))
    else:
        comparison = dict(getattr(res, 'matrix_comparison', None) or {})
        protection = _draw_protection(res)
        chosen = str(getattr(res, 'predicted_direction', '') or '')
        landed = _land_score(
            chosen,
            str(getattr(res, 'likely_matrix', '') or ''),
            facts, protection['split']['pool'],
        )
        body = []
        body.extend(_count_tier_lines(facts))
        body.extend(_draw_lines(facts, protection, actual, chosen))
        body.extend(_rule_one_lines(
            comparison, facts['metrics'],
            dict(getattr(res, 'direction_assessments', None) or {}),
        ))
        body.extend(_rule_two_lines(comparison, res))
        body.extend(_reverse_lines(res))
        if chosen == '平' and protection.get('split_available') is False and not landed['scores']:
            # v3 `120c85a` 的语义：方向=平成立，但分流项缺 → 比分池给不出。
            # 这不是「最终归属未定」，而是「方向已定、比分池缺分流项」。
            landed = {
                'scores': [],
                'basis': '方向已定（平），比分池给不出（v3 split_available=False）',
            }
        body.extend(_final_lines(res, facts, landed, actual))
        if degraded:
            # v3 判出的方向可用，但它的 missing 必须如实到段（不许静默吞掉）。
            body.append(' v3 标注未参与项：' + '；'.join(dict.fromkeys(degraded)))

    lines.extend(body)
    if indent:
        return [f'{indent}{line}' if line else line for line in lines]
    return lines


def format_match_discrimination_tg_lines(
    pack: Any = None, *,
    home: Any = '',
    away: Any = '',
    match_id: Any = '',
    lam_home: Any = None,
    lam_away: Any = None,
    actual_score: Any = '',
    indent: str = '',
) -> list[str]:
    """段标题 + 逐场拆解。**永不抛异常**：缺模块/缺数据都落成可读的未定段。"""
    head = f'{indent}{SECTION_HEAD}'
    try:
        body = build_match_discrimination_block(
            pack, home=home, away=away, match_id=match_id,
            lam_home=lam_home, lam_away=lam_away,
            actual_score=actual_score, indent=indent,
        )
    except Exception as exc:  # noqa: BLE001 - 报告段不许把整份报告打崩
        body = [f'{indent} 未定：逐场拆解段渲染异常（{type(exc).__name__}: {exc}）']
    return [head, *body]
