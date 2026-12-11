"""r23 的 app 接线改动（第三组）：默认值清除 + 载荷装配。

与另两支脚本同样的规矩：幂等、`--check` 只报告、每处都先确认原文在。
内嵌块不在这里改，改完统一跑 `scripts/build_single_file.py`。

用法：
    python3 scripts/apply_r23_app_wiring.py [--check]
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'

EDITS: list[tuple[str, str, str]] = []


def edit(name: str, old: str, new: str) -> None:
    EDITS.append((name, old, new))


# --------------------------------------------------------------------------- #
# 1) 大小球映射：缺盘口线 → 显式不可判定（不再 `line=2.5`）
# --------------------------------------------------------------------------- #
edit(
    'map_over_under 去掉默认 2.5',
    '''    def map_over_under(self, matrix, line=2.5):
        """2. 大小球 (Over/Under) 映射：逐个总进球取 ou_over_under_shares 的大球份额
        （整数盘走盘各半、四分盘半注拆分），按概率加权。
        """
        totals = self._marginal_by(matrix, lambda h, a: h + a)
        over_prob = _weighted_share(totals, lambda n: ou_over_under_shares(n, line)[0])
        return {"line": line, "over_prob": round(over_prob, 4), "under_prob": round(1.0 - over_prob, 4)}''',
    '''    def map_over_under(self, matrix, line=None):
        """2. 大小球 (Over/Under) 映射：逐个总进球取 ou_over_under_shares 的大球份额
        （整数盘走盘各半、四分盘半注拆分），按概率加权。

        `line` **没有默认值**（旧的是 `2.5`）：缺盘口线时返回显式不可判定
        （`available=False` + `missing=['ou_line']`），不按 2.5 硬算。旧实现的
        `line=2.5` 会让「本场拿到的是 2.5」与「本场根本没拿到线」在输出里长得
        一模一样。
        """
        if line is None or not isinstance(line, (int, float)) or float(line) <= 0:
            return {'available': False, 'missing': ['ou_line'],
                    'reason': 'ou_line_not_formed', 'line': None}
        totals = self._marginal_by(matrix, lambda h, a: h + a)
        over_prob = _weighted_share(totals, lambda n: ou_over_under_shares(n, line)[0])
        return {'available': True, 'line': line,
                'over_prob': round(over_prob, 4), 'under_prob': round(1.0 - over_prob, 4)}''',
)

# --------------------------------------------------------------------------- #
# 2) IBI 缺项：不适用并记原因（不再用 9.9 兜底）
# --------------------------------------------------------------------------- #
edit(
    'BladeQuantEngine 增加 last_skip_reason',
    '''    def __init__(self):
        # 注册动态熔断协议链 (按优先级排列)
        self.protocols = [''',
    '''    def __init__(self):
        # 协议链里「因缺数据不适用」的原因（逐条中文）。缺 IBI 项时协议不适用，
        # 这里记下原因供报告与排障读，不静默跳过。
        self.last_skip_reason = ''
        # 注册动态熔断协议链 (按优先级排列)
        self.protocols = [''',
)
edit(
    '深盘冰封协议：IBI 缺项不适用',
    '''    def protocol_deep_handicap_freeze(self, ctx: MatchContext):
        """【深盘冰封与交叉矩阵绝对优先协议】(防奥林匹亚式 0-0 闷平)"""
        if ctx.handicap >= 0.75 and ctx.away_surge_ratio > 0.50:  # noqa: SIM102 - intentional degraded-mode guard or structure-preserving fallback
            if ctx.ibi.get('0-0', 9.9) < 0.60 and ctx.ibi.get('2-2', 0.0) > 1.80:''',
    '''    def protocol_deep_handicap_freeze(self, ctx: MatchContext):
        """【深盘冰封与交叉矩阵绝对优先协议】(防奥林匹亚式 0-0 闷平)

        IBI 缺项时**不适用**（返回 None 并记原因），不拿默认值当读数：
        旧实现给缺失项一个「极高」的兜底读数，于是缺数据反而更容易触发熔断，
        结论与数据无关。
        """
        if ctx.handicap >= 0.75 and ctx.away_surge_ratio > 0.50:  # noqa: SIM102 - intentional degraded-mode guard or structure-preserving fallback
            ibi_00 = ctx.ibi.get('0-0')
            ibi_22 = ctx.ibi.get('2-2')
            if ibi_00 is None or ibi_22 is None:
                self.last_skip_reason = (
                    '深盘冰封协议不适用：IBI 缺 '
                    + '、'.join(n for n, v in (('0-0', ibi_00), ('2-2', ibi_22)) if v is None)
                )
                return None
            if float(ibi_00) < 0.60 and float(ibi_22) > 1.80:''',
)
edit(
    '极寒客胜容错协议：IBI 缺项不适用',
    '''    def protocol_extreme_away_tolerance(self, ctx: MatchContext):
        """【极寒客胜下的小球穿盘容错协议】(防哈尔姆斯 0-2 被主观抛弃)"""
        if len(ctx.market) > 2 and ctx.market[2] > 0.65 and ctx.psde_ou == "UNDER":  # noqa: SIM102 - intentional degraded-mode guard or structure-preserving fallback
            if 0.85 < ctx.ibi.get('0-2', 9.9) < 1.50:''',
    '''    def protocol_extreme_away_tolerance(self, ctx: MatchContext):
        """【极寒客胜下的小球穿盘容错协议】(防哈尔姆斯 0-2 被主观抛弃)

        IBI 缺项时**不适用**（返回 None 并记原因）：旧实现给缺失项一个「极高」
        的兜底读数，会让缺数据更容易触发容错。
        """
        if len(ctx.market) > 2 and ctx.market[2] > 0.65 and ctx.psde_ou == "UNDER":  # noqa: SIM102 - intentional degraded-mode guard or structure-preserving fallback
            ibi_02 = ctx.ibi.get('0-2')
            if ibi_02 is None:
                self.last_skip_reason = '极寒客胜容错协议不适用：IBI 缺 0-2'
                return None
            if 0.85 < float(ibi_02) < 1.50:''',
)

# --------------------------------------------------------------------------- #
# 3) draw_chain：删本地同值兜底表，取不到就空 + 点名
# --------------------------------------------------------------------------- #
edit(
    'draw_chain 去掉本地兜底表',
    """# 平局链的竞彩口径：竞彩 31 项比分盘里的平局格只有 0-0/1-1/2-2/3-3，
# 4-4 及以上统一归「平其它」。这是全仓唯一口径，函数内不另写字面量。
DRAW_CHAIN_JC_SCORES_FALLBACK = ('0-0', '1-1', '2-2', '3-3')


def draw_chain_jc_scores():
    \"\"\"平局链允许的比分（按进球数升序）。

    首选 `score_matrices.THIRTY_ONE_SCORES`——那份 31 项是竞彩口径的唯一来源；
    单文件内嵌环境下取不到该模块时，退回与它同值的本地常量。
    注意：判据是「竞彩 31 项里的平局」，不是「本场概率前 31 项里的平局」。
    \"\"\"
    scores = list(DRAW_CHAIN_JC_SCORES_FALLBACK)
    try:
        from score_matrices import THIRTY_ONE_SCORES as _jc31_scores
        _derived = [
            str(sc) for sc in _jc31_scores
            if str(sc).count('-') == 1
            and str(sc).split('-')[0].isdigit()
            and str(sc).split('-')[0] == str(sc).split('-')[1]
        ]
        if _derived:
            scores = _derived
    except Exception:  # noqa: BLE001 - intentional degraded-mode guard or structure-preserving fallback
        scores = list(DRAW_CHAIN_JC_SCORES_FALLBACK)
    return tuple(sorted(set(scores), key=lambda sc: int(sc.split('-')[0])))""",
    """# 平局链的竞彩口径：竞彩 31 项比分盘里的平局格。**唯一来源**是
# `score_matrices.THIRTY_ONE_SCORES`（竞彩 31 项口径的唯一出处）；取不到时
# 返回空元组并点名原因，**不回落任何本地同值表**——那等于「取不到就用另一份
# 写死的表」，两份一旦有一处改动就会静默分叉。


def draw_chain_jc_scores() -> tuple:
    \"\"\"平局链允许的比分（按进球数升序）。取不到 31 项表时返回**空元组**。

    注意：判据是「竞彩 31 项里的平局」，不是「本场概率前 31 项里的平局」。
    调用方必须自己处理空元组（= 口径不可用），不许拿空集当「本场没有平局」。
    \"\"\"
    return tuple(draw_chain_jc_scores_detail()['scores'])


def draw_chain_jc_scores_detail() -> dict:
    \"\"\"`draw_chain_jc_scores` 的完整读数：`{available, scores, reason}`。

    `available=False` 时 `scores` 为空 —— **不回落任何本地同值表**。
    \"\"\"
    try:
        from score_matrices import THIRTY_ONE_SCORES as _jc31_scores
    except Exception as _err:  # noqa: BLE001 - 口径来源不可达：如实报不可用
        return {'available': False, 'scores': [],
                'reason': f'score_matrices.THIRTY_ONE_SCORES 不可用（{type(_err).__name__}: {_err}）'}
    derived = [
        str(sc) for sc in _jc31_scores
        if str(sc).count('-') == 1
        and str(sc).split('-')[0].isdigit()
        and str(sc).split('-')[0] == str(sc).split('-')[1]
    ]
    if not derived:
        return {'available': False, 'scores': [],
                'reason': 'score_matrices.THIRTY_ONE_SCORES 里没有平局格'}
    return {'available': True,
            'scores': sorted(set(derived), key=lambda sc: int(sc.split('-')[0])),
            'reason': ''}""",
)

# --------------------------------------------------------------------------- #
# 4) 阶段1 事实包：不再经 `build_jc_cross_only_payload`
# --------------------------------------------------------------------------- #
edit(
    '阶段1 载荷改为纯字典装配',
    """    ds_payload = deepseek_analyzer.build_jc_cross_only_payload(
        {
            'match': match_name,
            'kickoff': bj_time,""",
    """    # 阶段1 事实包：纯字典装配。发给模型的 JSON 由阶段2 的
    # `build_deepseek_compact_payload` 单独组装，这里不构造载荷。
    ds_payload = {
        **{
            'match': match_name,
            'kickoff': bj_time,""",
)
edit(
    '阶段1 载荷字典收尾',
    """        },
        match=match_name,
        kickoff=bj_time,
        cross_table=_merged_rb if isinstance(_merged_rb, dict) else {},
        jc_vs_hot_tg_lines=jc_vs_hot_tg_lines,
        max_rows=31,
    )
    if not isinstance(ds_payload, dict):
        ds_payload = {
            'match': match_name,
            'kickoff': bj_time,
            'judgment_universe': 'theo_mkt_31_pack',
            'allowed_scores': [],
            'jc_vs_hot_tg_lines': jc_vs_hot_tg_lines,
        }
    ds_payload['rebuild_from_history'] = True""",
    """        },
        'cross_table': _merged_rb if isinstance(_merged_rb, dict) else {},
        'jc_vs_hot_tg_lines': jc_vs_hot_tg_lines,
        'max_rows': 31,
    }
    ds_payload['rebuild_from_history'] = True""",
)
edit(
    '删除压赔载荷桩',
    """    try:
        deepseek_analyzer.attach_score_odds_cold_hedge(
            ds_payload,
            rec.get('unified_arbitration') if isinstance(rec, dict) else None,
        )
    except Exception:  # noqa: BLE001 - intentional degraded-mode guard or structure-preserving fallback
        ds_payload['score_odds_cold_hedge'] = {
            'available': False,
            'scores': [],
            'writes_first_score': False,
            'changes_direction': False,
        }
""",
    """    # 旧的压赔载荷桩已删除：它只会写入一个恒为 available=False 的空壳，
    # 而真正的首选/次选现在由本场折价率排序给出。
""",
)

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    text = APP.read_text(encoding='utf-8')
    missing = [name for name, old, _new in EDITS if old not in text]
    if missing:
        print('以下改动的原文未找到（app 源码已变，脚本需同步）：')
        for name in missing:
            print('  -', name)
        raise SystemExit(1)
    if args.check:
        print(f'{len(EDITS)} 处接线改动全部可应用')
        raise SystemExit(0)
    for name, old, new in EDITS:
        text = text.replace(old, new, 1)
        print('applied:', name)
    APP.write_text(text, encoding='utf-8')
    print(f'\n共应用 {len(EDITS)} 处。记得跑 scripts/build_single_file.py 重建内嵌块。')
