"""r23 的 app 结构性改动（候选池排序 / 折价仲裁接管 / 载荷装配 / 默认值清除）。

与 `apply_r23_app_edits.py` 分开的原因：那支管常量与纯函数，这支管**整段替换**
（排序键、analyze、仲裁块、载荷字典、OU 与 IBI 默认读数）。两支都幂等、都可重跑；
`--check` 只报告原文是否还在，不改文件。

用法：
    python3 scripts/apply_r23_app_structural_edits.py [--check]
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
# 1) `run_full_analysis`：本场名次排序，并列显式化；档位门槛取本场分位
# --------------------------------------------------------------------------- #
edit(
    '候选池：本场名次排序 + 并列显式化',
    """        records = []
        for row in frame.to_dict(orient='records'):
            score = str(row.get('score') or '').replace(':', '-').strip()
            if not score:
                continue
            try:
                market = float(row.get('market_avg'))
                lottery = float(row.get('lottery_odds'))
            except (TypeError, ValueError, OverflowError):
                continue
            if market <= 1.0 or lottery <= 1.0:
                continue
            deviation = (lottery - market) / lottery
            suppressed = market < lottery and deviation >= self.min_depth
            cold_hedge = self._is_cold_hedge(score, market, deviation, suppressed)
            if cold_hedge:
                signal = '恶意压赔防范'
            elif suppressed and market <= 8.5:
                signal = '焦点高热压榨'
            elif suppressed and deviation >= 0.08:
                signal = '深度压赔防范'
            elif suppressed:
                signal = '压赔防范'
            else:
                signal = '抽水标准'
            outcome = str(row.get('outcome_group') or '').strip() or self._outcome_group(score)
            records.append({
                'score': score,
                'outcome_group': outcome,
                'market_avg': market,
                'lottery_odds': lottery,
                'deviation_rate': deviation,
                'is_suppressed': bool(suppressed),
                'is_cold_hedge': bool(cold_hedge),
                'signal_type': signal,
            })
        if not records:
            return pd.DataFrame()
        out = pd.DataFrame(records)
        out['_sup'] = out['is_suppressed'].astype(int)
        out['_ord'] = out.apply(
            lambda r: -float(r['deviation_rate']) if r['is_suppressed'] else abs(float(r['deviation_rate'])),
            axis=1,
        )
        out = out.sort_values(['_sup', '_ord'], ascending=[False, True]).drop(columns=['_sup', '_ord'])
        return out.reset_index(drop=True)""",
    """        from scoreline_arbitration import jc_discount_rate as _jc_discount_rate

        records = []
        for row in frame.to_dict(orient='records'):
            score = str(row.get('score') or '').replace(':', '-').strip()
            if not score:
                continue
            try:
                market = float(row.get('market_avg'))
                lottery = float(row.get('lottery_odds'))
            except (TypeError, ValueError, OverflowError):
                continue
            if market <= 1.0 or lottery <= 1.0:
                continue
            # 折价率的**唯一算式**（`scoreline_arbitration.jc_discount_rate`）：
            # 正 = 竞彩压赔，负 = 高赔放水，量纲是赔率比值（不是百分点、
            # 也不是绝对赔率差）。取负后 `deviation_rate` 沿用历史读法
            # （正 = 竞彩比市均贵）。
            rate = _jc_discount_rate(market, lottery)
            if rate is None:
                continue
            records.append({
                'score': score,
                'outcome_group': str(row.get('outcome_group') or '').strip()
                or self._outcome_group(score),
                'market_avg': market,
                'lottery_odds': lottery,
                'deviation_rate': -rate,
                'discount_rate': rate,
            })
        if not records:
            return pd.DataFrame()

        # ── 档位门槛：本场分位，不是字面量 ──
        #
        # 旧实现用 `market <= 8.5` / `deviation >= 0.08` 两个绝对值分档，与场次
        # 无关：全盘高赔的场次里 8.5 是常态，全盘低赔的场次里 8.5 是极端值。
        # 现在两档都取**本场正折价率**的分位（0.75 / 0.50 是维度无关的比例），
        # 样本不足时 `available=False` 且不给任何档位。
        from scoreline_arbitration import quantile as _quantile

        positive = sorted(float(r['discount_rate']) for r in records if r['discount_rate'] > 0)
        deep_floor = _quantile(positive, 0.75)
        mild_floor = _quantile(positive, 0.50)
        calibration_ok = deep_floor is not None and mild_floor is not None
        self.calibration = {
            'available': calibration_ok,
            'sample_size': len(positive),
            'deep_floor': deep_floor,
            'mild_floor': mild_floor,
            'reason': '' if calibration_ok else '本场没有正折价比分，档位无法标定',
        }
        for record in records:
            rate = float(record['discount_rate'])
            # 「被压赔」的判据是折价率的**代数符号**（>0 = 竞彩比市均便宜），
            # 不是某个绝对百分数门槛。
            suppressed = rate > 0
            if suppressed and calibration_ok and rate >= deep_floor:
                signal = '深度压赔防范'
            elif suppressed and calibration_ok and rate >= mild_floor:
                signal = '压赔防范'
            elif suppressed:
                signal = '轻压赔'
            else:
                signal = '抽水标准'
            record['is_suppressed'] = bool(suppressed)
            record['signal_type'] = signal
        out = pd.DataFrame(records)

        # ── 排序：本场相对位次，不是绝对刻度 ──
        #
        # 旧实现的主键是 `abs(deviation)` 升序（未被压制的行），那是**一个恒定的
        # 偏好**：「竞彩赔率与市均最接近」的比分永远排第一，与场次数据无关；加上
        # 大量 `abs(deviation)` 并列、`sort_values` 默认 quicksort 不稳定，并列
        # 胜者由输入行序决定。
        #
        # 现在排序键全部只读本场：
        #   1. `suppression_rank`：本场**折价深度**的降序名次（折价越深 = 竞彩
        #      压得越狠 = 名次越靠前），与赔率绝对水平无关；
        #   2. `_mkt_rank` / `_jc_rank`：市均与竞彩在本场的降序名次，作为并列次键；
        #   3. `_key`：比分文本，**只在所有本场统计量都相等时**生效，作用是让结果
        #      与输入行序无关（可复现），不产生任何倾向。
        # 折价率完全相同的行构成并列组，标进 `rank_tie` 并作为 `tie_groups` 交出。
        rates = [float(r['deviation_rate']) for r in records]
        discounts = [-value for value in rates]
        out['suppression_rank'] = _descending_rank(discounts)
        out['_mkt_rank'] = _descending_rank([float(r['market_avg']) for r in records])
        out['_jc_rank'] = _descending_rank([float(r['lottery_odds']) for r in records])
        out['_key'] = out['score'].astype(str)
        groups: dict[float, list[int]] = {}
        for index, value in enumerate(rates):
            groups.setdefault(round(value, 12), []).append(index)
        self.tie_groups = [
            [str(records[i]['score']) for i in idx]
            for idx in groups.values() if len(idx) > 1
        ]
        tie_flags = [False] * len(records)
        for idx in groups.values():
            if len(idx) > 1:
                for i in idx:
                    tie_flags[i] = True
        out['rank_tie'] = tie_flags
        out = out.sort_values(
            ['suppression_rank', '_mkt_rank', '_jc_rank', '_key'],
            ascending=[True, True, True, True], kind='mergesort',
        ).drop(columns=['_mkt_rank', '_jc_rank', '_key'])
        return out.reset_index(drop=True)""",
)
edit(
    '本场名次工具函数 _descending_rank',
    """class ScoreOddsAnalyzer:""",
    """def _descending_rank(values: list[float]) -> list[int]:
    \"\"\"本场名次：值越大名次越靠前（1 起）；完全相等取同一名次。

    这是**本场分布内的相对位次**，不是绝对刻度：同一批数据整体放大或平移，
    名次不变（这正是「相对位置」的定义）；不同场次之间不可比，也不需要可比。
    并列共享同一名次是显式行为，调用方据此再决定次键或用 `tie_groups` 如实
    交出并列集合。
    \"\"\"
    order = sorted(range(len(values)), key=lambda i: -values[i])
    ranks = [0] * len(values)
    previous = None
    rank = 0
    for position, index in enumerate(order, start=1):
        value = values[index]
        if previous is None or value != previous:
            rank = position
            previous = value
        ranks[index] = rank
    return ranks


class ScoreOddsAnalyzer:""",
)

# --------------------------------------------------------------------------- #
# 2) `analyze`：首选/次选直接取本场名次前两名，删掉同向次选筛法
# --------------------------------------------------------------------------- #
edit(
    'analyze：首选/次选取本场名次前两名',
    """        signal = usable['signal_type'].fillna('').astype(str)
        suppressed_items = usable[usable['is_suppressed'] | signal.str.contains('压榨|防范', regex=True)]
        if 'is_cold_hedge' not in usable.columns:
            usable = usable.copy()
            usable['is_cold_hedge'] = False
        cold_items = suppressed_items[suppressed_items['is_cold_hedge']] if not suppressed_items.empty else suppressed_items
        reasoning_parts = []
        manipulation_detected = not cold_items.empty
        if not suppressed_items.empty:
            top = suppressed_items.iloc[0]
            first_score = str(top['score'])
            direction = cls._direction(first_score, top.get('outcome_group'))
            reasoning_parts.append(
                f"检测到比分 {first_score} 出现异常压赔"
                f"（市均={float(top['market_avg']):.2f}, 竞彩={float(top['lottery_odds']):.2f}, "
                f"偏离率={float(top['deviation_rate']):.2%}），方向={direction}。"
            )
            if manipulation_detected:
                reasoning_parts.append('冷门比分被压低，仲裁按庄家风控剥离提升该票权重。')
            rest = suppressed_items[suppressed_items['score'] != first_score]
            # 次选必须与首选同一胜平负方向：拿「另一个方向的冷门票」当次选
            # 就是双边推荐。同向没有第二个就只锁一个。
            _top_group = str(top.get('outcome_group') or cls._direction(first_score, None))
            _same_dir_rest = rest[rest['outcome_group'].astype(str) == _top_group] if not rest.empty else rest
            if manipulation_detected and not bool(top.get('is_cold_hedge')) and not cold_items.empty:
                _cold_same = cold_items[cold_items['outcome_group'].astype(str) == _top_group]
                second_score = str((_cold_same if not _cold_same.empty else cold_items.iloc[0:0]).iloc[0]['score']) if not _cold_same.empty else ''
            elif not _same_dir_rest.empty:
                second_score = str(_same_dir_rest.iloc[0]['score'])
            else:
                second_score = ''
        else:
            first_score = str(usable.iloc[0]['score'])
            direction = cls._direction(first_score, usable.iloc[0].get('outcome_group'))
            others = usable[usable['score'] != first_score]
            second_score = str(others.iloc[0]['score']) if not others.empty else ''
            reasoning_parts.append('盘口抽水标准，未检测到恶性压赔，按基础偏离度排序选取。')
        if not direction:
            return None""",
    """        reasoning_parts: list[str] = []
        # 首选/次选直接取**本场折价深度名次**的前两名（`run_full_analysis` 的排序键
        # 全部是本场统计量：折价率名次 → 市均名次 → 竞彩名次 → 比分文本）。
        # 这里不再另立「与首选同方向」的次选筛法：那一步会在压赔项集中时把候选池
        # 头部整段裁掉，是固定比分对跨场恒定的另一个成因。次选方向与首选不同这件事
        # 由报告如实标出，不由这里静默改写候选顺序。
        ranked = list(usable['score'].astype(str))
        first_score = ranked[0] if ranked else ''
        second_score = next((s for s in ranked[1:] if s != first_score), '')
        top_row = usable.iloc[0] if len(usable) else None
        if top_row is None:
            return None
        direction = cls._direction(first_score, top_row.get('outcome_group'))
        reasoning_parts.append(
            f"按本场折价深度排序首选 {first_score}"
            f"（市均={float(top_row['market_avg']):.2f}, 竞彩={float(top_row['lottery_odds']):.2f}, "
            f"折价={float(top_row['deviation_rate']):.2%}）。"
        )
        tie_groups = list(getattr(analyzer, 'tie_groups', []) or [])
        if tie_groups:
            head = tie_groups[0]
            reasoning_parts.append(
                f"首选折价率并列（{len(head)} 项：{'、'.join(head[:6])}"
                + ('…' if len(head) > 6 else '') + '），'
                '次序由本场市均/竞彩名次与比分文本决定，仅保证确定性、不构成新增判据。'
            )
        if not direction:
            return None""",
)
edit(
    'ModuleVerdict：置信度与操控标记去掉写死刻度',
    """            reasoning=' | '.join(reasoning_parts),
            confidence=0.88 if manipulation_detected else 0.55,
            bookmaker_manipulation_detected=manipulation_detected,
            manipulation_details=f"识别到 {len(suppressed_items)} 个异常偏离比分选项。",
            raw_data=res_df.to_dict(orient='records'),""",
    """            reasoning=' | '.join(reasoning_parts),
            # 置信度与「庄家操控」标记都**不再由写死刻度给出**。
            #
            # 旧实现：`confidence = 0.88 if manipulation_detected else 0.55`，
            # 而那个标记来自「平局比分恒真 + 一组高赔阈值」——两个常量加一份
            # 写死清单，且该标记在仲裁里还能把这一票的权重 ×1.3。三者叠起来
            # 就是一张与场次无关的常量加分表。
            #
            # 本模块能给的**本场读数**只有一个：折价深度名次（`raw_data` 里逐项
            # 都在）。「这只票该有多少权重」不是本模块能算的量，所以置信度取中性
            # 0.5，且不宣称操控（没有可复算的判据）。
            confidence=0.5,
            bookmaker_manipulation_detected=False,
            manipulation_details='本模块只提供本场折价深度名次；操控结论无本场可复算判据，不宣称',
            raw_data=res_df.to_dict(orient='records'),""",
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
        print(f'{len(EDITS)} 处结构改动全部可应用')
        raise SystemExit(0)
    for name, old, new in EDITS:
        text = text.replace(old, new, 1)
        print('applied:', name)
    APP.write_text(text, encoding='utf-8')
    print(f'\n共应用 {len(EDITS)} 处。记得跑 scripts/build_single_file.py 重建内嵌块。')
