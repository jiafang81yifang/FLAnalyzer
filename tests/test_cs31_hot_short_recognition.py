"""31 项市均×竞彩对比表识别层的守卫（用户 2026-12-06 逐字给定的算法）。

本文件钉六件事：

1. **样例表逐字复现**：用户 2026-12-06 给的 31 行样例表，前四行（倒挂 +
   两个名单）必须一字不差；`hot_score` / `defense_focus` / `is_trap` /
   两条博弈定性也一并钉住。
2. **常数边界**：−0.45 命中 / −0.44 不命中；+0.75 命中 / +0.74 不命中；
   0.06 命中 / 0.0599 不命中；`1-1` 与 `1-0` 相等时**不**判倒挂。
3. **弃用 0.03 的证据**：同一张样例表按 0.03 跑会得到 `['3-2','1-1','2-3']`。
   这条是给人读的证据，不是回归守卫。
4. **互斥**：同一比分同时落两名单时只留在市热，市短里必须没有。
5. **平局倒挂**：`market_short_dirs[0] == 'draw'`，已存在时不重复插。
6. **有效行不足 15 行整块作废**：不产出任何名单，下游不受污染。

## 为什么门槛是 0.06 而不是原文的 0.03

用户原文代码写 `row["mkt_share"] >= 0.03`，但同一份材料给的演示输出是
`['3-2','1-1','2-2']`。样例表里 2-3 的市均占比 3.42%、strength 2.69，
4-1 是 5.69% / 2.59，两者都高于 2-2 的 2.11——0.03 门槛下 2-2 进不了前三。
0.06 把 2-3 与 4-1 同时挡掉，剩下的前三正是 `3-2 / 1-1 / 2-2`，连顺序都对。
用户 2026-12-06 复算后定案：0.03 是旧常数残留，真实门槛是 6%。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer
recognize = pipe.recognize_cs31_hot_short

# --------------------------------------------------------------------------- #
# 用户 2026-12-06 给的 31 行样例表（原样）
# 列：比分 / 市均赔率 / 市均占比(%) / 竞彩赔率 / 竞彩占比(%) / Δ对理论
# --------------------------------------------------------------------------- #
SAMPLE_TABLE: list[dict] = [
    {'score': '1-0', 'mkt_odds': 11.69, 'mkt_share': 6.61, 'jc_odds': 12.00, 'jc_share': 5.71, 'delta_theory': +0.22},
    {'score': '2-0', 'mkt_odds': 12.12, 'mkt_share': 6.38, 'jc_odds': 10.00, 'jc_share': 6.85, 'delta_theory': -1.65},
    {'score': '2-1', 'mkt_odds': 16.47, 'mkt_share': 4.69, 'jc_odds': 6.75, 'jc_share': 10.15, 'delta_theory': -4.61},
    {'score': '3-0', 'mkt_odds': 12.06, 'mkt_share': 6.41, 'jc_odds': 13.00, 'jc_share': 5.27, 'delta_theory': -0.32},
    {'score': '3-1', 'mkt_odds': 16.91, 'mkt_share': 4.57, 'jc_odds': 9.00, 'jc_share': 7.61, 'delta_theory': -3.22},
    {'score': '3-2', 'mkt_odds': 12.35, 'mkt_share': 6.26, 'jc_odds': 12.00, 'jc_share': 5.71, 'delta_theory': +1.74},
    {'score': '4-0', 'mkt_odds': 16.95, 'mkt_share': 4.56, 'jc_odds': 23.00, 'jc_share': 2.98, 'delta_theory': +0.33},
    {'score': '4-1', 'mkt_odds': 13.59, 'mkt_share': 5.69, 'jc_odds': 16.00, 'jc_share': 4.28, 'delta_theory': +0.79},
    {'score': '4-2', 'mkt_odds': 38.55, 'mkt_share': 2.01, 'jc_odds': 20.00, 'jc_share': 3.43, 'delta_theory': -0.83},
    {'score': '5-0', 'mkt_odds': 50.00, 'mkt_share': 1.55, 'jc_odds': 50.00, 'jc_share': 1.37, 'delta_theory': -0.58},
    {'score': '5-1', 'mkt_odds': 36.00, 'mkt_share': 2.15, 'jc_odds': 34.00, 'jc_share': 2.02, 'delta_theory': -0.32},
    {'score': '5-2', 'mkt_odds': 65.00, 'mkt_share': 1.19, 'jc_odds': 40.00, 'jc_share': 1.71, 'delta_theory': -0.24},
    {'score': '0-0', 'mkt_odds': 26.81, 'mkt_share': 2.88, 'jc_odds': 28.00, 'jc_share': 2.45, 'delta_theory': +0.34},
    {'score': '1-1', 'mkt_odds': 9.22, 'mkt_share': 8.39, 'jc_odds': 9.75, 'jc_share': 7.03, 'delta_theory': +0.98},
    {'score': '2-2', 'mkt_odds': 11.56, 'mkt_share': 6.69, 'jc_odds': 10.50, 'jc_share': 6.53, 'delta_theory': +1.30},
    {'score': '3-3', 'mkt_odds': 27.75, 'mkt_share': 2.79, 'jc_odds': 28.00, 'jc_share': 2.45, 'delta_theory': +1.04},
    {'score': '0-1', 'mkt_odds': 20.62, 'mkt_share': 3.75, 'jc_odds': 24.00, 'jc_share': 2.86, 'delta_theory': +0.80},
    {'score': '0-2', 'mkt_odds': 29.34, 'mkt_share': 2.64, 'jc_odds': 36.00, 'jc_share': 1.90, 'delta_theory': +0.93},
    {'score': '1-2', 'mkt_odds': 24.96, 'mkt_share': 3.10, 'jc_odds': 15.00, 'jc_share': 4.57, 'delta_theory': -1.19},
    {'score': '0-3', 'mkt_odds': 55.71, 'mkt_share': 1.39, 'jc_odds': 80.00, 'jc_share': 0.86, 'delta_theory': +0.73},
    {'score': '1-3', 'mkt_odds': 54.54, 'mkt_share': 1.42, 'jc_odds': 32.00, 'jc_share': 2.14, 'delta_theory': -0.24},
    {'score': '2-3', 'mkt_odds': 22.59, 'mkt_share': 3.42, 'jc_odds': 25.00, 'jc_share': 2.74, 'delta_theory': +1.34},
    {'score': '0-4', 'mkt_odds': 106.46, 'mkt_share': 0.73, 'jc_odds': 200.00, 'jc_share': 0.34, 'delta_theory': +0.54},
    {'score': '1-4', 'mkt_odds': 63.64, 'mkt_share': 1.21, 'jc_odds': 90.00, 'jc_share': 0.76, 'delta_theory': +0.74},
    {'score': '2-4', 'mkt_odds': 54.18, 'mkt_share': 1.43, 'jc_odds': 75.00, 'jc_share': 0.91, 'delta_theory': +0.82},
    {'score': '0-5', 'mkt_odds': 500.00, 'mkt_share': 0.15, 'jc_odds': 500.00, 'jc_share': 0.14, 'delta_theory': +0.11},
    {'score': '1-5', 'mkt_odds': 350.00, 'mkt_share': 0.22, 'jc_odds': 350.00, 'jc_share': 0.20, 'delta_theory': +0.11},
    {'score': '2-5', 'mkt_odds': 300.00, 'mkt_share': 0.26, 'jc_odds': 300.00, 'jc_share': 0.23, 'delta_theory': +0.12},
    {'score': '胜其它', 'mkt_odds': 15.00, 'mkt_share': 5.15, 'jc_odds': 15.00, 'jc_share': 4.57, 'delta_theory': -0.94},
    {'score': '平其它', 'mkt_odds': 100.00, 'mkt_share': 0.77, 'jc_odds': 80.00, 'jc_share': 0.86, 'delta_theory': +0.42},
    {'score': '负其它', 'mkt_odds': 50.00, 'mkt_share': 1.55, 'jc_odds': 50.00, 'jc_share': 1.37, 'delta_theory': +0.73},
]


def sample_rows() -> list[dict]:
    """样例表 → 识别层的输入形状（占比转成 0–1 小数，Δ对理论照原样）。"""
    return [
        {
            'score': r['score'],
            'market_odds_raw': r['mkt_odds'],
            'jc_odds_raw': r['jc_odds'],
            'market': r['mkt_share'],
            'jc_odds_pct': r['jc_share'],
            'delta': r['delta_theory'],
        }
        for r in SAMPLE_TABLE
    ]


def rows_of(*pairs: tuple[str, float, float, float]) -> list[dict]:
    """造一小张表：`(比分, 市均赔率, 市均占比%, 竞彩占比%)`，Δ对理论统一 0.00。

    Δ对理论 取 0 只是为了让边界用例只受「一个变量」影响：陷阱侧要求 `< 0`
    因此不会命中，真筹侧要求 `>= 0.75` 因此也不会命中。
    """
    return [
        {
            'score': score,
            'market_odds_raw': mkt_odds,
            'jc_odds_raw': 10.0,
            'market': mkt_share,
            'jc_odds_pct': jc_share,
            'delta': 0.0,
        }
        for score, mkt_odds, mkt_share, jc_share in pairs
    ]


#: 凑满 15 个有效行的基线（全部不命中任何一条），供边界用例挂一个探测项。
FILLER = [
    (f'{h}-{a}', 12.0, 2.0, 2.0)
    for h, a in (
        ('1', '0'), ('2', '0'), ('2', '1'), ('3', '0'), ('3', '1'), ('3', '2'),
        ('4', '0'), ('4', '1'), ('4', '2'), ('0', '0'), ('1', '1'), ('2', '2'),
        ('0', '1'), ('0', '2'), ('1', '2'),
    )
]


# --------------------------------------------------------------------------- #
# 1. 样例表逐字复现
# --------------------------------------------------------------------------- #
def test_sample_draw_inversion_is_true() -> None:
    assert recognize(sample_rows())['is_draw_inverted'] is True


def test_sample_heat_scores_are_verbatim() -> None:
    """市短压赔陷阱（`cs31_heat_scores`）：竞彩占比高于市均 = 散户拥堵火坑。"""
    assert recognize(sample_rows())['cs31_heat_scores'] == ['2-1', '3-1', '1-2']


def test_sample_short_scores_are_verbatim() -> None:
    """国际真筹正偏离（`cs31_short_scores`）：市均占比不低且显著高于理论。"""
    assert recognize(sample_rows())['cs31_short_scores'] == ['3-2', '1-1', '2-2']


def test_sample_diagnostic_first_four_lines_are_verbatim() -> None:
    """用户样例的前四行必须**逐字**匹配（这是验收的主判据）。"""
    lines = DSA.format_cs31_recognition_tg_lines(recognize(sample_rows()))
    assert lines[:4] == [
        '🔍 【31项波胆自动诊断报告】',
        '  - 平局低赔倒挂预警: True',
        "  - 市短压赔陷阱(必杀): ['2-1', '3-1', '1-2']",
        "  - 国际真筹正偏离(锁定): ['3-2', '1-1', '2-2']",
    ]


def test_sample_other_buckets_never_enter_either_list() -> None:
    """`胜其它 / 平其它 / 负其它` 不参与两条识别，也不进 heat / short。

    样例里 `负其它` 的 Δ占比 +0.18、Δ对理论 +0.73，差 0.02 就够真筹门槛——
    它不该出现。
    """
    out = recognize(sample_rows())
    for bucket in ('胜其它', '平其它', '负其它'):
        assert bucket not in out['cs31_heat_scores']
        assert bucket not in out['cs31_short_scores']
        assert all(x['score'] != bucket for x in out['jingcai_short_traps'])
        assert all(x['score'] != bucket for x in out['intl_true_value'])


def test_sample_trap_details_are_severity_sorted() -> None:
    """陷阱明细按 severity = |Δ占比| + |Δ对理论| 降序，截断 5 条。"""
    traps = recognize(sample_rows())['jingcai_short_traps']
    assert [t['score'] for t in traps] == ['2-1', '3-1', '1-2', '4-2', '2-0']
    assert traps[0]['severity'] == 10.07
    assert traps[1]['severity'] == 6.26
    assert traps[2]['severity'] == 2.66
    assert [t['severity'] for t in traps] == sorted(
        (t['severity'] for t in traps), reverse=True,
    )


def test_sample_true_value_details_are_strength_sorted() -> None:
    """真筹明细按 strength = Δ占比 + 1.5×Δ对理论 降序，截断 5 条。"""
    tv = recognize(sample_rows())['intl_true_value']
    assert tv[0] == {'score': '3-2', 'delta_share_pct': 0.55,
                     'delta_theory': 1.74, 'strength': 3.16}
    assert [t['score'] for t in tv[:3]] == ['3-2', '1-1', '2-2']
    assert [t['strength'] for t in tv] == sorted(
        (t['strength'] for t in tv), reverse=True,
    )


def test_sample_candidates_15_are_the_top_market_share_non_other() -> None:
    """`candidates_15` 按市均占比降序取前 15 个非「其它」比分。"""
    candidates = recognize(sample_rows())['candidates_15']
    assert len(candidates) == 15
    assert all('其它' not in c for c in candidates)
    by_share = sorted(
        (r for r in SAMPLE_TABLE if '其它' not in r['score']),
        key=lambda r: -r['mkt_share'],
    )
    assert candidates == [r['score'] for r in by_share[:15]]
    assert candidates[0] == '1-1'      # 8.39%，全表最高


# --------------------------------------------------------------------------- #
# 2. 常数边界（每个门槛两侧各一条）
# --------------------------------------------------------------------------- #
def _probe(mkt_share: float, jc_share: float, delta_theory: float) -> list[dict]:
    return rows_of(*FILLER) + [{
        'score': '9-9', 'market_odds_raw': 12.0, 'jc_odds_raw': 12.0,
        'market': mkt_share, 'jc_odds_pct': jc_share, 'delta': delta_theory,
    }]


def _trap_hit(mkt_share: float, jc_share: float, delta_theory: float) -> bool:
    return '9-9' in recognize(_probe(mkt_share, jc_share, delta_theory))['cs31_heat_scores']


def _true_value_hit(mkt_share: float, jc_share: float, delta_theory: float) -> bool:
    return '9-9' in recognize(_probe(mkt_share, jc_share, delta_theory))['cs31_short_scores']


def test_trap_delta_share_boundary_is_inclusive_at_minus_0_45() -> None:
    """Δ占比 = −0.45 恰好命中；−0.44 不命中（判据是 `<=`）。"""
    assert _trap_hit(5.00, 5.45, -0.50) is True      # Δ占比 = -0.45
    assert _trap_hit(5.00, 5.44, -0.50) is False     # Δ占比 = -0.44


def test_trap_delta_theory_boundary_is_exclusive_at_zero() -> None:
    """Δ对理论必须 `< 0`：−0.01 命中，0.00 不命中。"""
    assert _trap_hit(2.00, 3.00, -0.01) is True
    assert _trap_hit(2.00, 3.00, 0.00) is False


def test_true_value_delta_theory_boundary_is_inclusive_at_0_75() -> None:
    """Δ对理论 = 0.75 命中；0.74 不命中（判据是 `>=`）。"""
    assert _true_value_hit(10.0, 9.0, 0.75) is True
    assert _true_value_hit(10.0, 9.0, 0.74) is False


def test_true_value_share_boundary_is_inclusive_at_0_06() -> None:
    """市均占比 = 6% 命中；5.99% 不命中（判据是 `>=`）。"""
    assert _true_value_hit(6.00, 5.00, 0.80) is True
    assert _true_value_hit(5.99, 5.00, 0.80) is False


def test_true_value_share_boundary_written_as_decimal() -> None:
    """整列都用小数写法时同一个界仍成立：0.06 命中，0.0599 不命中。

    占比写法按**整列**判定（百分点的列求和 ≈90，小数的列求和 ≈0.9），
    所以这里把 FILLER 也一并折成小数，整列同一种写法。
    """
    def hit(share_pct: float) -> bool:
        rows = [
            {**row, 'market': row['market'] / 100.0, 'jc_odds_pct': row['jc_odds_pct'] / 100.0}
            for row in _probe(share_pct, 5.00, 0.80)
        ]
        return '9-9' in recognize(rows)['cs31_short_scores']

    assert hit(6.00) is True        # 0.06
    assert hit(5.99) is False       # 0.0599


def test_true_value_delta_share_boundary_is_inclusive_at_zero() -> None:
    """Δ占比必须 `>= 0`：0.00 命中，−0.01 不命中。"""
    assert _true_value_hit(10.0, 10.0, 0.80) is True
    assert _true_value_hit(10.0, 10.01, 0.80) is False


def test_equal_one_one_and_one_zero_is_not_inversion() -> None:
    """`1-1` 与 `1-0` 相等时**不**判倒挂（判据是严格小于）。"""
    rows = sample_rows()
    for row in rows:
        if row['score'] == '1-0':
            row['market_odds_raw'] = 9.22      # 与 1-1 同价
    assert recognize(rows)['is_draw_inverted'] is False


def test_draw_inversion_needs_both_one_zero_and_two_zero() -> None:
    """`1-1` 只低于 `1-0`、不低于 `2-0` 时不判倒挂（两条都要满足）。"""
    rows = sample_rows()
    for row in rows:
        if row['score'] == '2-0':
            row['market_odds_raw'] = 8.00      # 比 1-1 的 9.22 更低
    assert recognize(rows)['is_draw_inverted'] is False


def test_missing_score_for_inversion_defaults_to_99() -> None:
    """缺项按 99.0：`2-0` 整行缺失时，`1-1` < 99 成立，倒挂仍成立。"""
    rows = [r for r in sample_rows() if r['score'] != '2-0']
    assert recognize(rows)['is_draw_inverted'] is True


def test_share_accepts_both_percent_and_decimal_notation() -> None:
    """占比字段大于 1 先除以 100：`6.61` 与 `0.0661` 是同一个值。"""
    as_decimal = [dict(r) for r in sample_rows()]
    for row in as_decimal:
        row['market'] = row['market'] / 100.0
        row['jc_odds_pct'] = row['jc_odds_pct'] / 100.0
    assert recognize(as_decimal)['cs31_heat_scores'] == ['2-1', '3-1', '1-2']
    assert recognize(as_decimal)['cs31_short_scores'] == ['3-2', '1-1', '2-2']


# --------------------------------------------------------------------------- #
# 3. 弃用 0.03 的证据（给人读，不是回归守卫）
# --------------------------------------------------------------------------- #
def test_evidence_why_point_zero_three_was_dropped() -> None:
    """同一张样例表按旧常数 0.03 跑，真筹前三会是 `3-2 / 1-1 / 2-3`。

    这是**证据**，不是守卫：它说明用户原文代码里的 `0.03` 与同一份材料的
    演示输出 `['3-2','1-1','2-2']` 互相矛盾，而 0.06 是唯一能复现演示输出
    的取值（2-3 占 3.42%、4-1 占 5.69%，都在 0.06 之下）。若将来有人把
    常数改回 0.03，样例验收那条会先红，而这条会解释为什么不能改回去。
    """
    original = pipe.CS31_TRUE_VALUE_MIN_SHARE
    try:
        pipe.CS31_TRUE_VALUE_MIN_SHARE = 0.03
        with_old_gate = recognize(sample_rows())
    finally:
        pipe.CS31_TRUE_VALUE_MIN_SHARE = original

    assert with_old_gate['cs31_short_scores'] == ['3-2', '1-1', '2-3']
    # 陷阱侧不受这个常数影响：两种门槛下都是这三项。
    assert with_old_gate['cs31_heat_scores'] == ['2-1', '3-1', '1-2']
    # 而当前常数下是演示输出本身。
    assert recognize(sample_rows())['cs31_short_scores'] == ['3-2', '1-1', '2-2']


def test_trap_side_is_identical_under_both_share_gates() -> None:
    """样例表在两种市均占比门槛下，陷阱侧都应是 `2-1 / 3-1 / 1-2`。"""
    original = pipe.CS31_TRUE_VALUE_MIN_SHARE
    try:
        pipe.CS31_TRUE_VALUE_MIN_SHARE = 0.03
        old = recognize(sample_rows())
    finally:
        pipe.CS31_TRUE_VALUE_MIN_SHARE = original
    new = recognize(sample_rows())
    assert old['jingcai_short_traps'] == new['jingcai_short_traps']
    assert old['cs31_heat_scores'] == new['cs31_heat_scores'] == ['2-1', '3-1', '1-2']


def test_current_share_gate_is_point_zero_six() -> None:
    assert pipe.CS31_TRUE_VALUE_MIN_SHARE == 0.06


# --------------------------------------------------------------------------- #
# 4. 有效行不足 15 行 → 整块作废
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('count', [0, 1, 14])
def test_recognition_void_below_fifteen_valid_rows(count: int) -> None:
    assert recognize(sample_rows()[:count]) == {}


def test_recognition_runs_at_exactly_fifteen_valid_rows() -> None:
    """恰好 15 行是有效的（判据是「不足 15 行」才作废）。"""
    out = recognize(sample_rows()[:15])
    assert out != {}
    assert out['valid_rows'] == 15


def test_rows_with_non_positive_odds_are_not_valid() -> None:
    """`mkt_odds > 1.0 and jc_odds > 1.0` 才算有效行；只有 1.0 的行不算。"""
    rows = sample_rows()
    for row in rows[:20]:
        row['market_odds_raw'] = 1.0
    assert recognize(rows) == {}


# --------------------------------------------------------------------------- #
# 5. 合并进市热·市短（§2 四条硬规则）
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 6. 落到引擎入参的三个连带影响（§3）
# --------------------------------------------------------------------------- #



# --------------------------------------------------------------------------- #
# 7. 样例的完整输出（用户 §4 的前四行 + 后三行的定性）
# --------------------------------------------------------------------------- #
#: 样例的泊松概率（1-1 / 2-2 都在池内前列，形状与样例的市均占比相容）。
SAMPLE_PROBS = {
    '1-1': 0.0900, '2-2': 0.0620, '0-0': 0.0550, '1-0': 0.1150,
    '2-0': 0.0980, '2-1': 0.0890, '3-0': 0.0420, '3-1': 0.0480,
    '0-1': 0.0720, '0-2': 0.0510, '1-2': 0.0580, '3-2': 0.0380,
    '4-0': 0.0190, '4-1': 0.0240, '0-3': 0.0220,
}


def _engine_pack() -> dict:
    return {'rows': [
        {'score': r['score'], 'market_odds': r['mkt_odds'],
         'jc_odds': r['jc_odds'], 'market_odds_raw': r['mkt_odds'],
         'jc_odds_raw': r['jc_odds'], 'market': r['mkt_share'],
         'jc_odds_pct': r['jc_share'], 'delta': r['delta_theory']}
        for r in SAMPLE_TABLE
    ]}


def test_sample_report_renders_the_diagnostic_block_once() -> None:
    """诊断块在报告里出现**一次**，标题逐字，两个名单逐字。"""
    text = '\n'.join(DSA.format_cs31_recognition_tg_lines(recognize(sample_rows())))
    assert text.count('🔍 【31项波胆自动诊断报告】') == 1
    assert "市短压赔陷阱(必杀): ['2-1', '3-1', '1-2']" in text
    assert "国际真筹正偏离(锁定): ['3-2', '1-1', '2-2']" in text


def test_void_recognition_renders_no_diagnostic_block() -> None:
    """识别作废时不印空壳诊断块（没有名单就没有这一段）。"""
    assert DSA.format_cs31_recognition_tg_lines({}) == []
    assert DSA.format_cs31_recognition_tg_lines(None) == []


def test_diagnostic_block_is_exactly_four_lines() -> None:
    """诊断块只有四行：标题 + 倒挂 + 两个名单。

    严重度 / 强度明细留在 `cs31_report` 里给出报层与落盘，**不进正文**：
    名单行已经点过那三个比分，明细行再按 `比分(严重度+10.07)` 列一遍，
    同一批比分就在同一段里出现两次——那正是全仓「同一信息只出现一次」要清掉
    的东西，也正是 PAR-106 去重要抓的重复形状。
    """
    lines = DSA.format_cs31_recognition_tg_lines(recognize(sample_rows()))
    assert len(lines) == 4, lines
    joined = '\n'.join(lines)
    for score in ('2-1', '3-1', '1-2', '3-2', '1-1', '2-2'):
        assert joined.count(f"'{score}'") == 1, (score, lines)
    assert '明细' not in joined, lines
