"""变异实测：把每条缺陷真的打进源码，跑对应守卫，必须变红，然后还原。

为什么需要这个脚本：守卫测试里写的「变异（G1）：……本守卫红」如果没人真的跑过，
就只是一句声称。这里逐条把缺陷写进**真文件**、跑那条守卫、断言它失败，最后
`git checkout --` 还原。任何一条「植入后仍然通过」都会让本脚本 exit 1。

用法：

    python scripts/guard_mutations.py [--only G3]

输出每行一组：`<变异> <守卫> -> RED(期望) / GREEN(缺陷)`。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST = 'tests/test_r23_compact_payload_guards.py'

#: (变异名, 文件, 原文, 替换为, 守卫测试名)
MUTATIONS: list[tuple[str, str, str, str, str]] = [
    (
        'G1 固化阈值 0.05/0.03/-0.15',
        'scoreline_arbitration.py',
        '        core_defense_floor=max(q3, 0.0),\n'
        '        backup_floor=max(q2, 0.0),\n'
        '        dump_ceiling=min(q1, 0.0),',
        '        core_defense_floor=0.05,\n'
        '        backup_floor=0.03,\n'
        '        dump_ceiling=-0.15,',
        'test_G1_calibrated_floors_track_the_play_lines_not_literals',
    ),
    (
        'G2 分位阶改成绝对百分数刻度',
        'scoreline_arbitration.py',
        '    ranks = (0.75, 0.50, 0.25)',
        '    ranks = (5.0, 3.0, -15.0)',
        'test_G2_quantile_ranks_are_proportions_not_percent_scales',
    ),
    (
        'G3 去掉代数零点锚（纯秩序统计量）',
        'scoreline_arbitration.py',
        '        core_defense_floor=max(q3, 0.0),\n'
        '        backup_floor=max(q2, 0.0),\n'
        '        dump_ceiling=min(q1, 0.0),',
        '        core_defense_floor=q3,\n'
        '        backup_floor=q2,\n'
        '        dump_ceiling=q1,',
        'test_G3_whole_board_shift_changes_the_verdict',
    ),
    (
        'G4 平局组为空仍给 False',
        'scoreline_arbitration.py',
        '        return {\n'
        '            "allow_draw_override": None,\n'
        '            "final_direction": fallback_direction,',
        '        return {\n'
        '            "allow_draw_override": False,\n'
        '            "final_direction": fallback_direction,',
        'test_G4_empty_draw_group_is_undecidable_and_named',
    ),
    (
        'G5 有效样本下限改成 1',
        'scoreline_arbitration.py',
        'MIN_VALID_SAMPLE_FOR_GATE = 8',
        'MIN_VALID_SAMPLE_FOR_GATE = 1',
        'test_G5_too_few_valid_scores_is_undecidable',
    ),
    (
        'G6 门控恒放行（只出一种结论）',
        'scoreline_arbitration.py',
        '    allow_draw_override = bool(score_pass and has_real_draw_defense and anti_dump_pass)',
        '    allow_draw_override = True',
        'test_G6_batch_produces_both_verdicts',
    ),
    (
        'P3 门控缺入参仍给 False',
        'deepseek_compact_payload.py',
        '        allow_draw_override = None\n'
        '        missing_names = []',
        '        allow_draw_override = False\n'
        '        missing_names = []',
        'test_P3_missing_gate_inputs_give_none_never_booleans',
    ),
    (
        'EPS 缺概率被判成同价',
        'unified_scoreline_metric.py',
        '        if diff is None:\n            return MarketSideTag.MISSING',
        '        if diff is None:\n            return MarketSideTag.EVEN',
        'test_prob_eps_is_a_tolerance_never_a_default',
    ),
    (
        'EPS-BIG prob_eps 默认值调到 1.0',
        'unified_scoreline_metric.py',
        '    prob_eps: float = 1e-4',
        '    prob_eps: float = 1.0',
        'test_prob_eps_cannot_swallow_the_whole_table',
    ),
    (
        'S2 折价率第二份实现',
        'unified_scoreline_metric.py',
        '        return jc_discount_rate(self.market_odds, self.jc_odds)',
        '        return (self.market_odds - self.jc_odds) / self.market_odds',
        'test_S2_discount_rate_has_exactly_one_implementation',
    ),
    (
        'M1 方向回退不标 degraded',
        'scoreline_arbitration.py',
        '        direction_source = f"{SOURCE_SCORE_FALLBACK}·{DIRECTION_SOURCE_DEGRADED_MARK}"',
        '        direction_source = SOURCE_SCORE_FALLBACK',
        'test_M1_fallback_direction_is_marked_degraded',
    ),
    (
        'M2 final_direction 写死平',
        'scoreline_arbitration.py',
        '    final_direction = "平" if allow_draw_override else fallback_direction',
        '    final_direction = "平"',
        'test_M2_final_direction_is_not_a_constant',
    ),
    (
        'P4 messages 丢掉中文约束',
        'deepseek_compact_payload.py',
        '    system = COMPACT_SYSTEM_PROMPT if not directive else (\n'
        '        f"{COMPACT_SYSTEM_PROMPT}\\n\\n{directive}"\n'
        '    )',
        '    system = COMPACT_SYSTEM_PROMPT',
        'test_P4_chinese_directive_is_in_the_messages',
    ),
    (
        'D2 折价式改回 (J-M)/J',
        'app_v84_hermes.py',
        "            deviation = _jc_discount_rate(market, lottery)",
        "            deviation = (lottery - market) / lottery",
        'test_score_odds_deviation_is_the_negative_discount_rate',
    ),
    (
        'D1 deviation 换成百分数刻度',
        'app_v84_hermes.py',
        '            deviation = -deviation',
        '            deviation = -deviation * 100.0',
        'test_D1_min_depth_stays_a_ratio',
    ),
    (
        'DEFAULTS 默认值改回 0.05',
        'scoreline_arbitration.py',
        '    core_defense_floor: float | None = None',
        '    core_defense_floor: float | None = 0.05',
        'test_gate_signature_exposes_no_literal_defaults',
    ),
    (
        'A2 把「取折价最深比分反推方向」的降级路径加回去',
        'scoreline_arbitration.py',
        '    elif missing:\n'
        '        # 方向未定：候选保持空，`primary_score` 为 None。\n'
        '        missing.append("方向未定，首选与次选不可判定（不按任何比分反推方向）")',
        '    elif missing:\n'
        '        deepest = sorted([x for x in valid_all if x.discount_rate > 0],\n'
        '                        key=lambda x: x.discount_rate, reverse=True)\n'
        '        if deepest:\n'
        '            candidate_scores = deepest\n'
        '            derived = _side_of(deepest[0].score)\n'
        '            main_direction = derived if derived in DIRECTIONS else None\n'
        '            direction_source = "本场折价最深比分反推方向·degraded"',
        'test_A2_undetermined_direction_returns_no_direction',
    ),
    # ---- 体检线清单（固化点清除）----
    (
        'F1 候选池写死排除清单',
        'app_v84_hermes.py',
        '        # 只排除「非标准比分」（空串与「其它」桶）。哪些标准比分能进候选由\n'
        '        # **本场折价率**（`scoreline_arbitration`）决定——这里不设任何与场次\n'
        '        # 无关的排除清单：一份写死的清单会结构性地裁掉候选池头部几项，让每场\n'
        '        # 都从同一批比分里选。\n        return True',
        "        blocked = {'4-0', '4-1', '4-2', '0-4', '1-4', '2-4'}\n"
        '        return text not in blocked',
        'test_F1_no_hardcoded_blocked_scores',
    ),
    (
        'F2 排序去掉次键与次序键',
        'app_v84_hermes.py',
        "            ['_sup', '_ord', '_mkt', '_jc', '_key'],\n"
        '            ascending=[False, True, True, True, True],',
        "            ['_sup', '_ord'],\n"
        '            ascending=[False, True],',
        'test_F2_row_order_shuffle_cannot_change_the_pick',
    ),
    (
        'F2b 并列标记恒 False',
        'app_v84_hermes.py',
        "        out['rank_tie'] = tie_flags",
        "        out['rank_tie'] = False",
        'test_F2b_ties_are_marked_not_silently_ordered',
    ),
    (
        'F3 冷门压赔写死判据写回',
        'app_v84_hermes.py',
        '        if not text or \'其它\' in text:\n            return False',
        "        if str(score) in {'0-0', '1-1', '2-2', '3-3'}:\n            return False\n"
        '        if not text or \'其它\' in text:\n            return False',
        'test_F3_no_hardcoded_cold_hedge_rule',
    ),
    (
        'F4 supporter_count 写死阶梯写回',
        'app_v84_hermes.py',
        "            info['logic_score'] += logic_bonus",
        "            if len(set(info['supporters'])) >= 4:\n"
        '                logic_bonus += 0.4\n'
        "            info['logic_score'] += logic_bonus",
        'test_F4_no_supporter_count_ladder',
    ),
    (
        'F5 map_over_under 默认 2.5 写回',
        'app_v84_hermes.py',
        '    def map_over_under(self, matrix, line=None):',
        '    def map_over_under(self, matrix, line=2.5):',
        'test_F5_map_over_under_has_no_default_line',
    ),
    (
        'F5d score_books 默认 2.5 写回',
        'score_books.py',
        'def _model_1x2_ou(lam_h: float, lam_a: float, line: float | None = None,',
        'def _model_1x2_ou(lam_h: float, lam_a: float, line: float = 2.5,',
        'test_F5d_score_books_fit_refuses_without_a_line',
    ),
    (
        'F6 比分→方向第二份实现写回',
        'app_v84_hermes.py',
        '        from blade_deepseek_pipeline import _score_wdl\n\n'
        '        return str(_score_wdl(score) or \'\')',
        "        text = str(score or '')\n"
        "        if '胜' in text:\n            return '胜'\n"
        "        if '负' in text:\n            return '负'\n"
        "        return '平'",
        'test_F6_score_to_direction_has_one_implementation',
    ),
    (
        'F6b 31 项比分表字面量写回 app',
        'app_v84_hermes.py',
        'from blade_deepseek_pipeline import (  # noqa: E402 - 紧跟内嵌块加载器之后',
        "JCZQ_HOME_WIN_SCORES = ['1-0', '2-0']\n"
        "from blade_deepseek_pipeline import (  # noqa: E402 - 紧跟内嵌块加载器之后",
        'test_F6b_no_duplicate_jczq_score_tables',
    ),
]


def run_one(name: str, path: str, old: str, new: str, test: str) -> tuple[str, bool]:
    target = ROOT / path
    original = target.read_text(encoding='utf-8')
    if old not in original:
        print(f'[SKIP] {name}: 变异原文未找到（源码已变，脚本需同步）')
        return name, False
    try:
        target.write_text(original.replace(old, new, 1), encoding='utf-8')
        proc = subprocess.run(
            [sys.executable, '-m', 'pytest', f'{TEST}::{test}', '-q', '--no-header'],
            cwd=ROOT, capture_output=True, text=True,
        )
        red = proc.returncode != 0
        verdict = 'RED(期望)' if red else 'GREEN(缺陷未被发现)'
        print(f'[{"PASS" if red else "FAIL"}] {name} -> {verdict}')
        if not red:
            print(proc.stdout[-3000:])
        else:
            tail = [ln for ln in proc.stdout.splitlines() if ln.startswith(('E ', 'FAILED', 'assert'))][:3]
            for ln in tail:
                print(f'    {ln[:180]}')
        return name, red
    finally:
        target.write_text(original, encoding='utf-8')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', default='')
    args = ap.parse_args()
    picked = [m for m in MUTATIONS if not args.only or m[0].startswith(args.only)]
    results = [run_one(*m) for m in picked]
    red = sum(1 for _n, ok in results if ok)
    print(f'\n变异 {len(results)} 条：变红 {red} 条，未变红 {len(results) - red} 条')
    # 每个变异在 `finally` 里已经用原文还原；这里**不再** `git checkout --`，
    # 那会把工作区里未提交的真实改动一起抹掉。
    raise SystemExit(0 if red == len(results) else 1)


if __name__ == '__main__':
    main()
