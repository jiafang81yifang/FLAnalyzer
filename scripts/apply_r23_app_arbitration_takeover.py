"""r23 的 app 接线（第四组）：折价仲裁接管首选/次选 + 载荷日志量真实体积。

`arbitrate_match_prediction` 是本轮唯一的首选/次选出处；旧链（统一收敛仲裁自己
的 `final_first_score`）保留为**兜底**：折价仲裁不可判定时才沿用它，并在日志里
点名原因。

用法：
    python3 scripts/apply_r23_app_arbitration_takeover.py [--check]
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'

TAKEOVER_OLD = """            # ═══ 仲裁结果只进事实包，本链不覆写比分（终裁归 deepseek-flash 的 N9） ═══
            _arbitration_override_flag = False
            if _arbitration_result and _arbitration_result.get('final_first_score'):"""

TAKEOVER_NEW = '''            # ═══ 首选/次选：折价仲裁接管（唯一出处） ═══
            #
            # 入参全部**只读**既有结果：`s_draw_prot` / 三向得分来自
            # `score_direction_v3`（归因规则层的 v3 快照；快照缺读数时向同一模块
            # 的公开门面再取一次同一次计算），`model_top_direction` 是 31 项归因
            # 头向。本段**不重算**平局保护四式——那四式只在 `score_direction_v3` 里。
            _arbitration_override_flag = False
            try:
                from scoreline_arbitration import ScorelineOdds, arbitrate_match_prediction
                _sl_rules = _arbitration_result.get('attribution_rules') or {}
                _sl_v3 = _sl_rules.get('v3') if isinstance(_sl_rules.get('v3'), dict) else {}
                _sl_scores = _sl_v3.get('scores') if isinstance(_sl_v3.get('scores'), dict) else {}
                _sl_dp = _sl_v3.get('draw_protection') if isinstance(_sl_v3.get('draw_protection'), dict) else {}
                _sl_rows = [
                    {'score': str(_r.get('score') or ''),
                     'market': _r.get('market_avg'), 'jc': _r.get('lottery_odds')}
                    for _r in _raw_score_odds_list if isinstance(_r, dict)
                ]
                if not _sl_dp or not _sl_scores:
                    try:
                        import score_direction_v3 as _sl_v3mod
                        _sl_full = _sl_v3mod.evaluate_match_direction(
                            _sl_rows,
                            lam_home=locals().get('lam_h_dyn'),
                            lam_away=locals().get('lam_a_dyn'),
                        )
                        _sl_dp = (_sl_full.get('draw_protection')
                                  if isinstance(_sl_full.get('draw_protection'), dict) else {})
                        _sl_assess = (_sl_full.get('direction_assessments')
                                      if isinstance(_sl_full.get('direction_assessments'), dict) else {})
                        _sl_scores = {
                            _d: (_sl_assess.get(_d) or {}).get('score_for_direction')
                            for _d in ('胜', '平', '负')
                        }
                    except Exception as _sl_v3_err:  # noqa: BLE001 - v3 取不到就如实留空
                        print(f"   ⚠️ [折价仲裁] v3 读数补充失败: {type(_sl_v3_err).__name__}: {_sl_v3_err}")
                _sl_s_draw = (_sl_dp.get('protected') or {}).get('s_draw_prot')
                _sl_win = _sl_scores.get('胜')
                _sl_loss = _sl_scores.get('负')
                _sl_head = ''
                try:
                    from score_attribution_rules import head_direction_from_attribution as _sl_head_of
                    _sl_attr = DeepSeekAnalyzer.count_attribution(
                        _sl_v3.get('hot_counts') or {},
                        _sl_v3.get('short_counts') or {},
                        priced=bool(_sl_v3.get('scores')),
                    )
                    _sl_head = str(_sl_head_of(_sl_attr).get('head') or '')
                except Exception:  # noqa: BLE001 - 头向算不出来就空着，载荷如实标 degraded
                    _sl_head = ''
                _sl_items = [
                    ScorelineOdds(str(_r.get('score') or ''),
                                  float(_r['market_avg']), float(_r['lottery_odds']))
                    for _r in _raw_score_odds_list
                    if isinstance(_r, dict) and _r.get('market_avg') is not None
                    and _r.get('lottery_odds') is not None
                ]
                _sl_arb = arbitrate_match_prediction(
                    _sl_items,
                    # 缺失一律传 None：门控会如实报不可判定。用 -inf / 0.0 兜底会把
                    # 「得分没算出来」变成「得分是零」，门控照样给出结论。
                    s_draw_prot=float(_sl_s_draw) if isinstance(_sl_s_draw, (int, float)) else None,
                    s_win=float(_sl_win) if isinstance(_sl_win, (int, float)) else None,
                    s_loss=float(_sl_loss) if isinstance(_sl_loss, (int, float)) else None,
                    model_top_direction=_sl_head if _sl_head in ('胜', '平', '负') else None,
                    # 缺盘口线就是 None → `ou_call` 只能是「待定」，不编 2.5。
                    ou_line=(float(_omop_ou_line)
                             if isinstance(_omop_ou_line, (int, float)) else None),
                )
                _sl_pack = {
                    'v3': {'scores': dict(_sl_scores), 'draw_protection': dict(_sl_dp),
                           'hot_counts': dict(_sl_v3.get('hot_counts') or {}),
                           'short_counts': dict(_sl_v3.get('short_counts') or {})},
                    'top5_discounted': list(_sl_arb.get('top5_discounted') or []),
                    'draw_gate': dict(_sl_arb.get('draw_gate') or {}),
                    'direction_source': _sl_arb.get('direction_source'),
                    'main_direction': _sl_arb.get('main_direction'),
                    'ou_call': _sl_arb.get('ou_call'),
                    'missing': list(_sl_arb.get('missing') or []),
                }
                _arbitration_result['scoreline_arbitration'] = _sl_pack
                if _sl_arb.get('primary_score'):
                    _arbitration_result['final_first_score'] = str(_sl_arb['primary_score'])
                    _arbitration_result['final_second_score'] = str(_sl_arb.get('secondary_score') or '')
                else:
                    # 折价仲裁一项也给不出（没有正折价）：保留旧链给出的那一对，
                    # 并把原因写进日志——绝不静默清空一个已经算出来的比分。
                    _sl_pack['fallback_to_legacy'] = '折价仲裁无首选，沿用统一收敛仲裁的比分'
                print(
                    f"   🎯 [折价仲裁] 首选={_arbitration_result.get('final_first_score') or '-'} "
                    f"次选={_arbitration_result.get('final_second_score') or '-'} "
                    f"方向={_sl_arb.get('main_direction') or '-'} "
                    f"来源={_sl_arb.get('direction_source') or '-'}"
                )
                _sl_gate = _sl_pack['draw_gate']
                if _sl_gate.get('block_reasons'):
                    print(f"   🎯 [平局门控] 拦截：{'；'.join(_sl_gate['block_reasons'])}")
                elif _sl_gate.get('allow_draw_override'):
                    print("   🎯 [平局门控] 放行（得分优势 + 核心平局压赔 + 无反放水）")
                if _sl_pack['missing']:
                    print("   🎯 [折价仲裁] 不可判定项：" + '；'.join(_sl_pack['missing']))
            except Exception as _sl_err:  # noqa: BLE001 - 折价仲裁失败不拖垮主链，如实记原因
                print(f"   ⚠️ [折价仲裁] 未执行: {type(_sl_err).__name__}: {_sl_err}")
                _arbitration_result['scoreline_arbitration'] = {
                    'error': f'{type(_sl_err).__name__}: {_sl_err}'
                }

            # ═══ 仲裁结果只进事实包，本链不覆写比分（终裁归 deepseek-flash 的 N9） ═══
            if _arbitration_result and _arbitration_result.get('final_first_score'):'''

BUDGET_OLD = """    _fj_for_report = None
    try:
        _fj_arb_src = {}
        if isinstance(rec, dict) and isinstance(rec.get('unified_arbitration'), dict):
            _fj_arb_src = rec.get('unified_arbitration')
        elif isinstance(_ds_payload, dict) and isinstance(_ds_payload.get('unified_arbitration'), dict):
            _fj_arb_src = _ds_payload.get('unified_arbitration')"""

BUDGET_NEW = """    _fj_for_report = None
    try:
        _fj_arb_src = {}
        if isinstance(rec, dict) and isinstance(rec.get('unified_arbitration'), dict):
            _fj_arb_src = rec.get('unified_arbitration')
        elif isinstance(_ds_payload, dict) and isinstance(_ds_payload.get('unified_arbitration'), dict):
            _fj_arb_src = _ds_payload.get('unified_arbitration')
        # 折价仲裁的产物（首选/次选/Top5/门控/三向读数）随事实包进阶段2：
        # 精简载荷的 `top_discounted_scores` 与 `draw_override_gate` 直接读这一份。
        if isinstance(_ds_payload, dict) and isinstance(_fj_arb_src, dict):
            _sl_payload = _fj_arb_src.get('scoreline_arbitration')
            if isinstance(_sl_payload, dict):
                _ds_payload['scoreline_arbitration'] = _sl_payload
                _sl_dir = _sl_payload.get('main_direction')
                _ds_payload['judgment_analysis'] = {
                    'model_top_direction': str(_sl_dir if _sl_dir in ('胜', '平', '负') else ''),
                    'model_top_prob': _fj_arb_src.get('convergence_score') or 0.0,
                    'source': str(_sl_payload.get('direction_source') or ''),
                }"""

EDITS = [
    ('折价仲裁接管首选/次选', TAKEOVER_OLD, TAKEOVER_NEW),
    ('折价仲裁产物进阶段2 事实包', BUDGET_OLD, BUDGET_NEW),
]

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
        print(f'{len(EDITS)} 处接管改动全部可应用')
        raise SystemExit(0)
    for name, old, new in EDITS:
        text = text.replace(old, new, 1)
        print('applied:', name)
    APP.write_text(text, encoding='utf-8')
    print(f'\n共应用 {len(EDITS)} 处。记得跑 scripts/build_single_file.py 重建内嵌块。')
