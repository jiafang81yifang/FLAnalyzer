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

#: 用户点名的四个平局具体比分（低平两项 + 高平两项）与独立列出的「平其它」。
DRAW_SPECIFIC_SCORES: tuple[str, ...] = ('0-0', '1-1', '2-2', '3-3')
DRAW_OTHER_SCORE = '平其它'

#: 31 项目中「缺赔」的九个目录格（结构上就没有独立市场报价，不是今天漏抓）。
MISSING_DIRECTORY_SCORES: tuple[str, ...] = (
    '5-0', '5-1', '5-2', '胜其它', '平其它', '0-5', '1-5', '2-5', '负其它',
)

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

#: 胶着判定的偏离度容差。
#:
#: **本项目口径**：v3 原文只把 `draw_balance_hint` / `high_scoring_hint` 当入参，
#: 没给导出规则；两处都禁止写死成常量布尔，必须由本场数据导出。这里取 `0.35`，
#: 与 v3 判平用的 `0.35` 同一个数，不另立第二个阈值。
DRAW_HINT_DEVIATION_TOL = 0.35

#: 平局保护那一节必须逐场给全的量（规范 §E 逐字）：(键名, 中文标签)。
#:
#: 键名是**取值契约**，与判别模块的落点逐字一致；本模块一个数都不算，
#: 只按这张表取值、渲染、缺就写「未定」并点名。
DRAW_PROTECTION_FIELDS: tuple[tuple[str, str], ...] = (
    ('N_draw', 'N_draw（平局有效具体比分数）'),
    ('N_non_draw_mean', 'N̄_non-draw（胜/负两向平均项数）'),
    ('C_draw', 'C_draw（稀疏度补偿系数）'),
    ('delta_wl', 'Δ_wl（胜负分歧度）'),
    ('W_balance', 'W_balance（胶着权重）'),
    ('S_draw_raw', 'S_draw,raw（平局原始得分）'),
    ('B_draw', 'B_draw（均差/偏离度调整项）'),
    ('S_draw_prot', 'S_draw,prot（受保护得分）'),
    ('S_win', 'S_win（竞争方向·胜 得分）'),
    ('S_loss', 'S_loss（竞争方向·负 得分）'),
    ('G_attack', 'G_attack（进球/对攻倾向指数）'),
    ('delta_M_draw', 'ΔM_draw（平向 hot−short 差）'),
    ('P_hot_draw', 'P_hot｜draw（倾市热高平概率）'),
    ('P_short_draw', 'P_short｜draw（倾市短低平概率）'),
)

#: 四个标定参数：(键名, 中文标签)。**本模块不写死任何数值**——
#: α/τ/β/γ1/γ2 由标定脚本产出并由判别模块带出，缺就写「未定」。
DRAW_PARAM_FIELDS: tuple[tuple[str, str], ...] = (
    ('alpha', 'α（稀疏度补偿强度）'),
    ('tau', 'τ（胶着带宽）'),
    ('beta', 'β（保护增益）'),
    ('gamma1', 'γ1（G_attack 敏感度）'),
    ('gamma2', 'γ2（ΔM_draw 敏感度）'),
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
        }
    return {'metrics': metrics, 'priced': priced, 'unpriced': unpriced, 'missing': missing}


def draw_balance_hint(metrics: dict[str, dict[str, float]]) -> bool:
    """由本场数据导出 `draw_balance_hint`（本项目口径，见 `DRAW_HINT_DEVIATION_TOL`）。

    胜负两侧偏离度之差不超过容差 ⇒ 视为胶着。任一方向缺失返回 False：
    缺数据不是「胶着」的证据。
    """
    win = metrics.get('胜')
    lose = metrics.get('负')
    if not isinstance(win, dict) or not isinstance(lose, dict):
        return False
    return abs(float(win['deviation']) - float(lose['deviation'])) <= DRAW_HINT_DEVIATION_TOL


def high_scoring_hint(lam_home: Any, lam_away: Any) -> bool | None:
    """由本场期望总进球导出 `high_scoring_hint`（本项目口径）。

    阈值复用 `score_attribution_rules.D3_ATTACK_TOTAL_GOALS_MIN`，不新造一个数；
    λ 缺失返回 False（没有 λ 就没有「高进攻」的证据）。

    **返回 None 表示「算不出来」，不是 False**：阈值来源模块不在（单文件版漏打包
    过 `score_attribution_rules`）时，这里不猜、不回落任何数字，由调用方把整段
    标成未定并点名缺件。
    """
    home = _finite(lam_home)
    away = _finite(lam_away)
    if home is None or away is None:
        return False
    try:
        import score_attribution_rules as rules
    except ModuleNotFoundError:
        return None
    threshold = _finite(getattr(rules, 'D3_ATTACK_TOTAL_GOALS_MIN', None))
    if threshold is None:
        return None
    return (home + away) >= threshold


def _draw_rows(rows: Any) -> dict[str, dict[str, Any]]:
    """四个平局具体比分 + `平其它` 的报价底座。"""
    by_score = {str(r.get('score') or ''): r for r in (rows or [])}
    out: dict[str, dict[str, Any]] = {}
    for score in (*DRAW_SPECIFIC_SCORES, DRAW_OTHER_SCORE):
        row = by_score.get(score) or {}
        market = _finite(row.get('market'))
        jc = _finite(row.get('jc'))
        delta = (market - jc) if (market is not None and jc is not None) else None
        if score in ('0-0', '1-1'):
            side = '市短低平'
        elif score in ('2-2', '3-3'):
            side = '市热高平'
        else:
            side = '平其它（缺赔目录格）'
        out[score] = {
            'score': score, 'side': side, 'market': market, 'jc': jc, 'delta': delta,
            'priced': market is not None and jc is not None,
        }
    return out


def _draw_protection(res: Any) -> dict[str, Any]:
    """平局保护的 14 个量：**只读判别模块的返回值**，本层不实现这套数学。

    取值口的契约（优先级自上而下）：

    1. `res.draw_protection` 字典（判别模块的落点），键名与
       `DRAW_PROTECTION_FIELDS` 逐字一致；参数 α/τ/β/γ1/γ2 放在同一个字典的
       `params` 子字典里；
    2. `res` 上的同名属性（模块直接把量铺在结果对象上时的形状）。

    两处都没有、或某个量不是有限数（NaN / inf / 非数）→ 该量记 `None`，
    报告渲染「未定」并点名缺哪一个。**不补 0、不猜、不写默认值**，
    也不在本层定义 α/τ/β/γ1/γ2 的任何数值——四个参数由标定脚本产出。

    返回 `{values, params, missing, split, split_basis}`。
    """
    block: dict[str, Any] = {}
    raw_block = getattr(res, 'draw_protection', None)
    if isinstance(raw_block, dict):
        block = dict(raw_block)
    # 两种落点都认：量直接铺在 `draw_protection` 上，或包一层 `values` 子字典。
    # 判别模块的落点形状在本条分支里还没定稿，渲染层按两种读，避免形状一变
    # 整节塌成「未定」。
    nested = block.get('values')
    if isinstance(nested, dict):
        block = {**block, **nested}
    params = block.get('params') if isinstance(block.get('params'), dict) else {}

    values: dict[str, float | None] = {}
    missing: list[str] = []
    for key, label in DRAW_PROTECTION_FIELDS:
        raw = block.get(key)
        if raw is None:
            raw = getattr(res, key, None)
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
    return {
        'values': values,
        'params': param_values,
        'missing': missing,
        'param_missing': param_missing,
        'split': split,
        'split_basis': split_basis,
    }


def _split_from_probability(p_hot: float | None, res: Any) -> tuple[dict[str, Any], str]:
    """`P_hot|draw` → 分流结论。阈值 0.5 是规范原文（`≥ 0.5` 取市热高平）。

    概率缺失时**不猜**：若判别模块另给了 `draw_sub_pool`，如实转述它并标明
    「概率未形成，按模块给的分组转述」；两者都没有就写未定。
    """
    pool = getattr(res, 'draw_sub_pool', None)
    pool_list = [str(s) for s in pool] if isinstance(pool, (list, tuple)) else []
    if p_hot is not None:
        if p_hot >= 0.5:
            label = '市热高平'
            scores = ['2-2', '3-3']
            basis = f'P_hot｜draw={p_hot:.4f} ≥ 0.5（规范阈值），倾向市热高平'
        else:
            label = '市短低平'
            scores = ['0-0', '1-1']
            basis = f'P_hot｜draw={p_hot:.4f} < 0.5（规范阈值），倾向市短低平'
        if pool_list and set(pool_list) != set(scores):
            basis += f'｜注意：模块 draw_sub_pool={pool_list} 与概率结论不一致，按概率口径出结论'
        return {'pool': scores, 'label': label}, basis
    if pool_list:
        low = set(pool_list) == {'0-0', '1-1'}
        high = set(pool_list) == {'2-2', '3-3'}
        label = '市短低平' if low else ('市热高平' if high else '未定')
        return (
            {'pool': pool_list, 'label': label},
            f'P_hot｜draw 未形成，按模块 draw_sub_pool={pool_list} 转述',
        )
    return {'pool': [], 'label': '未定'}, 'P_hot｜draw 未形成且模块未给 draw_sub_pool'


def match_facts(pack: Any = None, *, lam_home: Any = None, lam_away: Any = None) -> dict[str, Any]:
    """一场比赛的全部输入事实。**只读**，不改任何判别口径。"""
    analyzer = _analyzer()
    rows = analyzer._raw_odds_rows(pack if isinstance(pack, dict) else {})
    parts = analyzer.split_hot_short([row for row in rows if isinstance(row, dict)])
    metrics_info = direction_metrics(rows)

    missing: list[str] = list(metrics_info['missing'])
    if not parts['short'] and not parts['hot']:
        missing.append('split_hot_short 分组（市短与市热均为空）')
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
        'draw_rows': _draw_rows(rows),
        'missing': list(dict.fromkeys(missing)),
        'lam_home': _finite(lam_home),
        'lam_away': _finite(lam_away),
    }


def _grid(header: list[str], rows: list[list[str]], aligns: list[str]) -> list[str]:
    """等宽网格：复用 pipeline 的唯一实现，渲染前先自检对齐。"""
    import blade_deepseek_pipeline as pipe

    grid = pipe.build_grid_lines(header, rows, aligns=aligns)
    check = pipe.grid_aligns_report(grid)
    if not check.get('aligned'):
        raise ValueError(f'逐场拆解段网格未对齐：{check}')
    return grid


def _fmt(value: Any) -> str:
    """数值只留有效位（四位小数口径），缺值写「未定」。"""
    number = _finite(value)
    return '未定' if number is None else f'{round(number, 4):.4f}'


def _fmt_signed(value: Any) -> str:
    number = _finite(value)
    return '未定' if number is None else f'{round(number, 4):+.4f}'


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
    """平局专项三张表：四个具体比分报价 → 保护量 → 分流量。

    表的顺序就是规范 §D 的判定顺序（定方向 → 平局保护 → 分流），也是读者追问
    「为什么是平、平又是哪一档」的顺序。全部数字 `round(...,4)`，一个不省。
    """
    lines = _draw_price_table(facts, actual)
    lines.extend(_draw_protection_table(protection, direction))
    lines.extend(_draw_split_table(protection, direction))
    return lines


def _draw_price_table(facts: dict[str, Any], actual: str) -> list[str]:
    """四个平局具体比分的报价与命中状态，`平其它` 单独一行。"""
    rows: list[list[str]] = []
    for score in (*DRAW_SPECIFIC_SCORES, DRAW_OTHER_SCORE):
        info = facts['draw_rows'][score]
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
            '—' if info['delta'] is None else f'{info["delta"]:+.4f}',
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
    for key, label in DRAW_PROTECTION_FIELDS:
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
            f'{label.split("（")[0]}={params[key]:.4f}'
            for key, label in DRAW_PARAM_FIELDS
        )
        lines.append(' 参数：' + shown)
    return lines


def _draw_split_table(protection: dict[str, Any], direction: str) -> list[str]:
    """分流量那 5 个数：G_attack → ΔM_draw → 两个概率 → 分流结论。"""
    values = protection['values']
    missing = set(protection['missing'])
    rows: list[list[str]] = []
    for key, label in DRAW_PROTECTION_FIELDS:
        if key not in ('G_attack', 'delta_M_draw', 'P_hot_draw', 'P_short_draw'):
            continue
        rows.append([label, _cell(values.get(key), label in missing), _unit_of(key)])
    split = protection['split']
    if direction != '平':
        conclusion = f'不启动（本场方向={direction or "未定"}，平局分流只在方向=平时启动）'
    else:
        conclusion = (
            f"{split['label']}｜候选 "
            + (' / '.join(split['pool']) if split['pool'] else '未定')
            + f"｜依据 {protection['split_basis']}"
        )
    rows.append(['分流结论', conclusion, '—'])
    return _grid(['量', '取值', '单位'], rows, ['left', 'left', 'left'])


def _cell(value: float | None, missing: bool) -> str:
    """一位量：有值就 `round(...,4)` 原样输出，缺就写「未定」。"""
    if missing or value is None:
        return '未定'
    return '未定' if not _is_finite(value) else f'{round(value, 4):.4f}'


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
    「平局保护得分 vs 胜/负得分」的相对关系，以及方向是不是平。
    """
    if prot is None or win is None or loss is None:
        return '未定（缺 S_draw,prot / S_win / S_loss）'
    best = max(win, loss)
    who = '胜' if win >= loss else '负'
    relation = '高于' if prot > best else ('等于' if prot == best else '低于')
    return (
        f'S_draw,prot={prot:.4f} {relation} 竞争方向最高分（{who}={best:.4f}）'
        f'｜本场方向={direction or "未定"}'
    )


# --------------------------------------------------------------------------- #
# 第 3 件：规则一
# --------------------------------------------------------------------------- #
def _structure_label(profile: Any, deviation: float | None) -> str:
    """规则一的结构标签：**直接读 v3 的 `direction_profile`**，不另判一遍。

    v3 的 `_build_direction_profile` 已经把「偏离度低于/高于三向均值」写进
    `direction_profile`（`偏离度低于均值(定价相对稳健)` /
    `偏离度高于均值(折让/分歧更强)`）。报告只做词面映射：

        低于均值 → 偏离小、结构稳
        高于均值 → 折让/偏离大、结构分化
        居中     → 偏离居中、结构中性

    理由：阈值与比较对象都在 v3 里，渲染层再算一遍就是第二套判别逻辑——两边
    一旦分叉，同一场比赛的「结构稳/分化」会有两个答案。
    """
    if deviation is None:
        return '未定（该方向无有价项）'
    text = str(profile or '')
    if '偏离度低于均值' in text:
        return '偏离小、结构稳'
    if '偏离度高于均值' in text:
        return '折让/偏离大、结构分化'
    if '偏离度居中' in text:
        return '偏离居中、结构中性'
    return '未定（v3 未给出该方向的结构标签）'


def _rule_one_lines(comparison: dict[str, Any], metrics: dict[str, dict[str, float]],
                    assessments: dict[str, Any] | None = None) -> list[str]:
    """每方向「市短项数 + 市热项数 = 同向数量和」+ 均差 + 偏离度 + abs_diff。

    数字全部来自本场 `split_hot_short` 与本场指标，**不读静态 9/4/9**。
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
            _fmt_signed(signed), _fmt(dev), _fmt(dev),
            _structure_label((assessments or {}).get(direction, {}).get('direction_profile'), dev),
        ])
    lines = _grid(
        ['方向', '市短项数', '市热项数', '同向数量和', '均差', '偏离度', 'abs_diff', '结构判定'],
        rows,
        ['center', 'right', 'right', 'center', 'right', 'right', 'right', 'left'],
    )
    tail = '' if avg_deviation is None else f'｜三向偏离度均值 {avg_deviation:.4f}'
    lines.append(
        ' 规则一：均差=该方向有价项 Δ 均值（Δ=市均−竞彩，负为折让）'
        '｜偏离度=abs_diff=|Δ| 均值｜结构判定读 v3 的 direction_profile（与三向均值比）'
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
        f' 联合规则一后定方向：{chosen}｜{reason or "v3 未给出理由"}',
    ]


# --------------------------------------------------------------------------- #
# 第 5 件：反推市热 / 市短
# --------------------------------------------------------------------------- #
def _reverse_lines(res: Any) -> list[str]:
    matrix = str(getattr(res, 'likely_matrix', '') or '未定')
    reason = str(getattr(res, 'matrix_reason', '') or '')
    return [f' 反推矩阵：倾向 {matrix} 比分｜{reason or "v3 未给出理由"}']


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
            return {'scores': [], 'basis': '平局分组为空（v3 draw_sub_pool 未给出比分）'}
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
        column_hit = '1/1 = 1.0000' if actual in hot_set else '0/1 = 0.0000'
        if actual in scores:
            exact, exact_basis = '1/1 = 1.0000', '实际比分即本场归属比分'
        else:
            exact, exact_basis = '0/1 = 0.0000', '实际比分不是本场归属比分'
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
        ['方向判定', direction, str(getattr(res, 'direction_reason', '') or '')[:60]],
        ['矩阵覆盖率', f'{covered}/{TOTAL_DIRECTORY_SCORES} = {coverage:.4f}',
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
        ['方向', '市短项数', '市热项数', '同向数量和', '均差', '偏离度', 'abs_diff', '结构判定'],
        [[d, '未定', '未定', '未定', '未定', '未定', '未定', '未定（缺本场指标）']
         for d in DIRECTIONS],
        ['center', 'right', 'right', 'center', 'right', 'right', 'right', 'left'],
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
    scoring: bool | None = None
    if v3 is not None and not facts['missing']:
        scoring = high_scoring_hint(facts['lam_home'], facts['lam_away'])
        if scoring is None:
            # 阈值来源模块不在（单文件版曾漏打包 `score_attribution_rules`）。
            # 这个 hint 是 v3 的入参，缺它就不能假装算过——整段标未定并点名。
            degraded.append(
                'high_scoring_hint 无法导出：缺 score_attribution_rules 的 '
                'D3_ATTACK_TOTAL_GOALS_MIN（阈值不在这里写默认值）'
            )
            v3 = None
    if v3 is not None and not facts['missing']:
        try:
            res = v3.identify_direction_and_matrix(
                dir_metrics=facts['metrics'],
                short_matrix=facts['short_by_dir'],
                hot_matrix=facts['hot_by_dir'],
                draw_balance_hint=draw_balance_hint(facts['metrics']),
                high_scoring_hint=bool(scoring),
            )
        except (KeyError, TypeError, ValueError) as exc:  # v3 显式拒绝这组输入
            degraded.append(f'v3 拒绝本场输入：{type(exc).__name__}: {exc}')
            res = None
        else:
            if str(getattr(res, 'predicted_direction', '') or '') not in DIRECTIONS:
                degraded.append('v3 判定为未定（本场分组或指标不满足判别条件）')
                res = None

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
        body.extend(_final_lines(res, facts, landed, actual))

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
