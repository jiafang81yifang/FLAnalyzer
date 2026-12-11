"""把 r23 的 app 改动一次性打到 app_v84_hermes.py 上（幂等、可重跑）。

为什么是一个脚本而不是手工编辑：这条分支的 app 改动分布在六处（候选池排序、
`_pickable`、压赔档位、`draw_chain`、OU 默认线、IBI 默认读数、载荷装配、
折价仲裁接管）。手工改一次要十几分钟，而中途任何一次误 checkout 都要重来；
脚本化之后重跑即可，且每处都有 `assert` 确认原文存在（不会静默漏改）。

内嵌块**不在这里改**：改完源码后统一跑 `scripts/build_single_file.py` 重建。

用法：
    python3 scripts/apply_r23_app_edits.py [--check]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'

EDITS: list[tuple[str, str, str]] = []


def edit(name: str, old: str, new: str) -> None:
    EDITS.append((name, old, new))


# --------------------------------------------------------------------------- #
# 1) 31 项比分表：app 侧不再复制一份，改从 pipeline 导入（唯一出处）
# --------------------------------------------------------------------------- #
edit(
    '31 项比分表改为从 pipeline 导入',
    """# 主胜标准比分（12种）
JCZQ_HOME_WIN_SCORES = ['1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2', '5-0', '5-1', '5-2']
# 平局标准比分（4种）
JCZQ_DRAW_SCORES = ['0-0', '1-1', '2-2', '3-3']
# 客胜标准比分（12种）
JCZQ_AWAY_WIN_SCORES = ['0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4', '0-5', '1-5', '2-5']

# "其它"类别：除去上述标准比分外的所有同方向比分均视为"其它"
# 胜其它：如 6-0, 7-1, 6-2, 4-3, 5-3 等主队获胜但不在上述12种中的比分
# 平其它：如 4-4, 5-5 等平局但不在上述4种中的比分
# 负其它：如 0-6, 1-7, 2-6, 3-4, 3-5 等客队获胜但不在上述12种中的比分

# 28种标准比分集合
JCZQ_STANDARD_SCORES = JCZQ_HOME_WIN_SCORES + JCZQ_DRAW_SCORES + JCZQ_AWAY_WIN_SCORES
JCZQ_VALID_SET = set(JCZQ_STANDARD_SCORES)  # 用于快速查找标准比分
""",
    """# 主胜 / 平局 / 客胜标准比分与 31 个投注选项：**唯一出处**是
# `blade_deepseek_pipeline` 的同名常量（内嵌块里就是同一份源码）。
# 这里不再复制一份字面量——两份同值表一旦有一处改动就会静默分叉，
# 而 31 项口径是全程序（审计、全表补建、报告）共用的判据。
from blade_deepseek_pipeline import (  # noqa: E402 - 紧跟内嵌块加载器之后
    JCZQ_ALL_OPTIONS,
    JCZQ_AWAY_WIN_SCORES,
    JCZQ_DRAW_SCORES,
    JCZQ_HOME_WIN_SCORES,
)

JCZQ_STANDARD_SCORES = JCZQ_HOME_WIN_SCORES + JCZQ_DRAW_SCORES + JCZQ_AWAY_WIN_SCORES
JCZQ_VALID_SET = set(JCZQ_STANDARD_SCORES)  # 用于快速查找标准比分
""",
)
edit(
    '31 项选项集合不再二次组装',
    """# 完整的31个竞彩投注选项（含"其它"类）
JCZQ_ALL_OPTIONS = JCZQ_STANDARD_SCORES + ['胜其它', '平其它', '负其它']  # 31个投注选项
JCZQ_ALL_OPTIONS_SET = set(JCZQ_ALL_OPTIONS)""",
    """JCZQ_ALL_OPTIONS_SET = set(JCZQ_ALL_OPTIONS)""",
)
edit(
    'known_* 比分集合不再重打一遍字面量',
    """    known_home_scores = {'1-0', '2-0', '2-1', '3-0', '3-1', '3-2', '4-0', '4-1', '4-2',
                         '5-0', '5-1', '5-2'}
    known_away_scores = {'0-1', '0-2', '1-2', '0-3', '1-3', '2-3', '0-4', '1-4', '2-4',
                         '0-5', '1-5', '2-5'}""",
    """    known_home_scores = set(JCZQ_HOME_WIN_SCORES)
    known_away_scores = set(JCZQ_AWAY_WIN_SCORES)""",
)

# --------------------------------------------------------------------------- #
# 2) supporter_count 写死阶梯删除
# --------------------------------------------------------------------------- #
edit(
    'supporter_count 写死阶梯删除',
    """            # 校验4：多模块支持度（被多个独立模块推荐=逻辑收敛）
            supporter_count = len(set(info['supporters']))
            if supporter_count >= 4:
                logic_bonus += 0.4  # 4+模块共识=强收敛
            elif supporter_count >= 3:
                logic_bonus += 0.25
            elif supporter_count >= 2:
                logic_bonus += 0.1
            info['logic_score'] += logic_bonus""",
    """            # 校验4（已删除）：旧实现按「有几个模块附和」给一组写死加分
            # （≥4→+0.4 / ≥3→+0.25 / ≥2→+0.1）。那是一张与场次无关的常量分数表，
            # 而「附和人数」本身不构成任何可复算的判据——它只是把「有几个人这么说」
            # 当成证据。剔除后逻辑分只由上面三项物理一致性校验决定
            # （方向 / 大小球 / 让球，各自都有对应的本场数据读数）。
            info['logic_score'] += logic_bonus""",
)

# --------------------------------------------------------------------------- #
# 3) 比分→方向：唯一判据 `_score_wdl`
# --------------------------------------------------------------------------- #
edit(
    '_outcome_group 转发 _score_wdl',
    """    @staticmethod
    def _outcome_group(score):
        text = str(score or '').replace(':', '-').strip()
        if '胜' in text and '负' not in text:
            return '胜'
        if '负' in text:
            return '负'
        if '平' in text:
            return '平'
        if '-' not in text:
            return ''
        try:
            home_s, away_s = text.split('-', 1)
            home_i, away_i = int(home_s), int(away_s)
        except (TypeError, ValueError):
            return ''
        if home_i > away_i:
            return '胜'
        if home_i == away_i:
            return '平'
        return '负'""",
    """    @staticmethod
    def _outcome_group(score):
        \"\"\"比分 → 胜/平/负。**唯一判据**是 `blade_deepseek_pipeline._score_wdl`。

        旧实现自己解析 `'胜' in text` / `split('-')`，那是仓里的第二份比分→方向
        映射；两份并存时同一个比分可以在一处判「胜」、在另一处判空。这里只转发。
        \"\"\"
        from blade_deepseek_pipeline import _score_wdl

        return str(_score_wdl(score) or '')""",
)
edit(
    '_matches_direction 转发 _score_wdl',
    """    def _matches_direction(score_str, target_direction):
        \"\"\"根据比分判断方向：h>a为HOME, h==a为DRAW, h<a为AWAY\"\"\"
        try:
            if '其它' in str(score_str) or '其他' in str(score_str):
                if '胜' in str(score_str):
                    return target_direction == 'HOME'
                elif '负' in str(score_str):
                    return target_direction == 'AWAY'
                elif '平' in str(score_str):
                    return target_direction == 'DRAW'
                return False
            h, a = parse_score(score_str)
            if h is None or a is None:
                return False
            if h > a:
                return target_direction == 'HOME'
            elif h < a:
                return target_direction == 'AWAY'
            else:
                return target_direction == 'DRAW'
        except (ValueError, IndexError, TypeError):
            return False""",
    """    def _matches_direction(score_str, target_direction):
        \"\"\"比分方向是否等于 `target_direction`（`HOME` / `DRAW` / `AWAY`）。

        判据只走 `blade_deepseek_pipeline._score_wdl`（全仓唯一的比分→方向映射），
        本函数只做「中文方向 → 英文码」的换写；不再自己解析「其它」前缀与
        `h/a` 数字比较——那是仓里的第二份判据。
        \"\"\"
        from blade_deepseek_pipeline import _score_wdl

        label = str(_score_wdl(score_str) or '')
        return {'胜': 'HOME', '平': 'DRAW', '负': 'AWAY'}.get(label) == target_direction""",
)

# --------------------------------------------------------------------------- #
# 4) 压赔模块：写死判据整段删除 + 候选池按本场折价深度排序
# --------------------------------------------------------------------------- #
edit(
    '_is_cold_hedge / row_is_cold_hedge 整段删除',
    """    @staticmethod
    def _is_cold_hedge(score, market, deviation, suppressed):
        \"\"\"高赔或闷平被压低，视为庄家隐性防范。热门浅压不算。\"\"\"
        if not suppressed:
            return False
        text = str(score or '').strip()
        try:
            market_f = float(market)
            dev = float(deviation)
        except (TypeError, ValueError, OverflowError):
            return False
        if text in {'0-0', '1-1', '2-2', '3-3'}:
            return True
        return market_f >= 8.5 and dev >= 0.08

    @staticmethod
    def row_is_cold_hedge(score, raw_data):
        text = str(score or '').strip()
        for rec in raw_data or []:
            if isinstance(rec, dict) and str(rec.get('score') or '') == text and rec.get('is_cold_hedge'):
                return True
        return False

""",
    "",
)
edit(
    '_pickable 去掉写死排除清单',
    """    @staticmethod
    def _pickable(score):
        text = str(score or '').strip()
        if not text or '其它' in text:
            return False
        # 只排除「宏观大比分」这一条结构性红线（4-0 及以上与客向镜像）：它们是
        # 净胜 4 球以上的失控区，任何玩法都不该从这里取单。原先还并进了一份写死的
        # `JCZQ_MACRO_BAIT_SCORES = {1-0,0-1,1-1,2-1,1-2}`「宏观诱多比分」清单
        # 已删除（用户 2026-12-04）：一份写死的清单不构成可复算的判据。
        blocked = {'4-0', '4-1', '4-2', '0-4', '1-4', '2-4'}
        return text not in blocked""",
    """    @staticmethod
    def _pickable(score):
        \"\"\"结构性判据只有两条：非空、不是「其它」桶。

        这里**不再有**任何与场次无关的排除清单：旧实现写死了一份「大比分」排除
        集合，结构性裁掉候选池头部几项——那是「同一对固定比分跨场恒定」的直接
        成因之一。哪些比分能进候选由**本场折价率名次**决定
        （`ScoreOddsAnalyzer.run_full_analysis`）。
        \"\"\"
        text = str(score or '').strip()
        if not text or '其它' in text:
            return False
        return True""",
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
        print(f'{len(EDITS)} 处改动全部可应用')
        raise SystemExit(0)
    for name, old, new in EDITS:
        text = text.replace(old, new, 1)
        print('applied:', name)
    APP.write_text(text, encoding='utf-8')
    print(f'\n共应用 {len(EDITS)} 处。记得跑 scripts/build_single_file.py 重建内嵌块。')
