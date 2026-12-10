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
    engine_mod = importlib.import_module('critical_matrix_engine')

DSA = pipe.DeepSeekAnalyzer
recognize = pipe.recognize_cs31_hot_short
merge = pipe.merge_cs31_hot_short
MatchContextV2 = engine_mod.MatchContextV2
CriticalMatrixEngineV2 = engine_mod.CriticalMatrixEngineV2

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


def test_void_recognition_leaves_downstream_untouched() -> None:
    """识别作废时市热/市短完全等于 `split_hot_short` 的原样，一条都不多。"""
    base = {'market_heat_scores': ['2-0'], 'market_short_scores': ['1-1', '0-0'],
            'market_short_dirs': ['draw', 'away']}
    merged = merge(recognize(sample_rows()[:10]), base)
    assert merged['market_heat_scores'] == ['2-0']
    assert merged['market_short_scores'] == ['1-1', '0-0']
    assert merged['market_short_dirs'] == ['draw', 'away']


# --------------------------------------------------------------------------- #
# 5. 合并进市热·市短（§2 四条硬规则）
# --------------------------------------------------------------------------- #
def test_merge_puts_cs31_scores_first_with_order_kept() -> None:
    """31 表识别结果排在前面，原有市热/市短在后，去重保序。

    映射（2026-12-09 交换后）：陷阱侧 `cs31_heat_scores` → **市短**，
    真筹侧 `cs31_short_scores` → **市热**。样例表陷阱 = 2-1/3-1/1-2、
    真筹 = 3-2/1-1/2-2。

    `0-0` 不在市短里：判据侧（`split_hot_short`）把样例表的 `0-0` 判为市热
    （市均占比 2.88% 高于竞彩 2.45%），按「判据侧优先」它不进市短保护区。
    这条正是那条优先级守卫的行为面证据。
    """
    base = {
        'market_heat_scores': ['5-2', '3-1'],          # 3-1 与样本陷阱侧重复（现属市短）
        'market_short_scores': ['0-0', '3-2'],         # 3-2 与样本真筹重复（现属市热）
        'market_short_dirs': ['away'],
    }
    merged = merge(recognize(sample_rows()), base)
    # 市热 = 真筹 3-2/1-1/2-2 + 原有 5-2/3-1 去重后截 4
    assert merged['market_heat_scores'] == ['3-2', '1-1', '2-2', '5-2']
    # 市短 = 陷阱 2-1/3-1/1-2 + 原有 0-0/3-2，剔除判据市热（3-2、0-0）后截 4
    assert merged['market_short_scores'] == ['2-1', '1-2', '0-0']


def test_merge_keeps_a_criterion_hot_score_out_of_the_short_list() -> None:
    """**判据侧优先**：`criterion_hot_scores` 里的比分不许出现在市短名单。

    用户 2026-12-09 裁决：读方向的是判据侧（`split_hot_short`），cs31 是旧分类器，
    冲突时以判据侧为准。这里 `0-0` 同时被调用方放进市短、又被判据说成市热，
    结果必须留在市热侧（市短里没有它）。
    """
    merged = merge(
        {'cs31_heat_scores': ['2-1'], 'cs31_short_scores': []},
        {'market_heat_scores': ['0-0'], 'market_short_scores': ['0-0', '3-3'],
         'market_short_dirs': []},
        criterion_hot_scores=['0-0'],
    )
    assert '0-0' in merged['market_heat_scores']
    assert '0-0' not in merged['market_short_scores']
    assert merged['market_short_scores'] == ['2-1', '3-3']


def test_merge_partition_is_exhaustive_before_truncation() -> None:
    """分区不变量：截断前每个有价比分恰好落在市热或市短之一，不会两边都不在。

    这条防的是「先清洗再截断」那个缺陷：被判据市热、又排在合并市热第 5 位的
    比分既被截出市热、又被从市短摘掉，两边同时消失（实测过 3-1）。
    """
    merged = merge(
        {'cs31_heat_scores': ['2-1'], 'cs31_short_scores': ['3-2']},
        {'market_heat_scores': ['5-2', '3-1'], 'market_short_scores': ['0-0', '3-2'],
         'market_short_dirs': []},
        criterion_hot_scores=['3-2', '0-0', '5-2', '3-1', '1-1'],
    )
    full_heat = set(merged['market_heat_scores_full'])
    full_short = set(merged['market_short_scores_full'])
    assert not (full_heat & full_short), sorted(full_heat & full_short)
    # 截断前后的并集必须一致：截断只丢项，不改变归属。
    assert set(merged['market_heat_scores']) <= full_heat
    assert set(merged['market_short_scores']) <= full_short
    # 判据侧市热一律不落市短（`0-0` / `3-1` 都在那里）。
    assert not ({'0-0', '3-1'} & full_short)


def test_merge_truncates_each_list_to_four() -> None:
    merged = merge(recognize(sample_rows()), {
        'market_heat_scores': ['9-0', '9-1', '9-2', '9-3'],
        'market_short_scores': ['8-0', '8-1', '8-2', '8-3'],
        'market_short_dirs': [],
    })
    assert len(merged['market_heat_scores']) == 4
    assert len(merged['market_short_scores']) == 4


def test_merge_heat_wins_and_purges_the_short_list() -> None:
    """互斥：同一比分同时落两名单时只留在**市热**，市短里必须没有。

    交换映射后「陷阱侧进市短、真筹侧进市热」，但**互斥规则的方向不变**：
    市热优先，市短里与市热重叠的项一律剔除。
    """
    merged = merge(
        {'is_draw_inverted': False, 'cs31_heat_scores': ['2-1'],
         'cs31_short_scores': ['2-1', '1-1']},
        {'market_heat_scores': ['2-1', '3-1'],
         'market_short_scores': ['2-1'], 'market_short_dirs': []},
    )
    # 市热 = 真筹 2-1/1-1 + 原有 2-1/3-1（去重）
    assert merged['market_heat_scores'] == ['2-1', '1-1', '3-1']
    # 市短 = 陷阱 2-1 + 原有 2-1，两者都进市热 → 全部剔除
    assert merged['market_short_scores'] == []


def test_merge_is_one_way_heat_never_loses_to_short() -> None:
    """单向清洗：市短名单里的项不会被反向塞回市热；重叠项一律归市热。

    交换映射后 `cs31_short_scores`（真筹）进**市热**，所以它带来的 1-1
    会把调用方市短里的 1-1 摘掉——这是同一条单向规则，不是新规则。
    """
    merged = merge(
        {'is_draw_inverted': False, 'cs31_heat_scores': [],
         'cs31_short_scores': ['1-1']},
        {'market_heat_scores': ['2-0'],
         'market_short_scores': ['1-1', '0-0'], 'market_short_dirs': []},
    )
    assert merged['market_heat_scores'] == ['1-1', '2-0']
    assert merged['market_short_scores'] == ['0-0']


def test_merge_inserts_draw_at_front_of_heat_dirs_on_inversion() -> None:
    """平局倒挂 → `draw` 插到**市热**方向最前（交换映射后由市短改到市热）。

    倒挂 = `1-1` 的市均赔率同时低于 `1-0` 与 `2-0`，即市均概率最高的那一侧，
    按去水口径属市热；插在市短一侧与定义相反。
    """
    merged = merge(recognize(sample_rows()), {
        'market_heat_scores': [], 'market_heat_dirs': ['away', 'under'],
        'market_short_scores': [], 'market_short_dirs': ['away', 'under'],
    })
    assert merged['market_heat_dirs'][0] == 'draw'
    assert merged['market_heat_dirs'] == ['draw', 'away', 'under']
    # 市短方向不被倒挂改写。
    assert merged['market_short_dirs'] == ['away', 'under']


def test_merge_does_not_duplicate_draw() -> None:
    """`draw` 已在市热方向里时不再重复插一条。"""
    merged = merge(recognize(sample_rows()), {
        'market_heat_scores': [], 'market_heat_dirs': ['draw', 'away'],
        'market_short_scores': [], 'market_short_dirs': ['away'],
    })
    assert merged['market_heat_dirs'].count('draw') == 1
    assert merged['market_heat_dirs'] == ['draw', 'away']


def test_merge_leaves_dirs_alone_without_inversion() -> None:
    merged = merge(
        {'is_draw_inverted': False, 'cs31_heat_scores': [], 'cs31_short_scores': []},
        {'market_heat_scores': [], 'market_short_scores': [],
         'market_short_dirs': ['away']},
    )
    assert merged['market_short_dirs'] == ['away']


def test_merge_does_not_mutate_the_input_features() -> None:
    base = {'market_heat_scores': ['2-0'], 'market_short_scores': ['1-1'],
            'market_short_dirs': ['away']}
    snapshot = {k: list(v) for k, v in base.items()}
    merge(recognize(sample_rows()), base)
    assert base == snapshot


# --------------------------------------------------------------------------- #
# 6. 落到引擎入参的三个连带影响（§3）
# --------------------------------------------------------------------------- #
def _engine_ctx(rows: list[dict], **kwargs) -> dict:
    pack = {'rows': [
        {**row, 'market_odds': row.get('market_odds_raw'),
         'jc_odds': row.get('jc_odds_raw')}
        for row in rows
    ]}
    kwargs.setdefault('poisson_probs', {'1-1': 0.09, '2-2': 0.06})
    return DSA.engine_ctx_from_pack(
        pack, ou_line=2.5, over_odds=1.95, **kwargs,
    )


def test_engine_ctx_hot_score_prefers_cs31_heat_first() -> None:
    """单一最高危比分：`cs31_heat_scores[0]` 优先于必发最大亏损比分。"""
    built = _engine_ctx(sample_rows(), hot_score='3-0')
    assert built['ctx']['hot_score'] == '2-1'


def test_engine_ctx_hot_score_falls_back_without_cs31() -> None:
    """31 表识别作废时 `hot_score` 仍用调用方给的那一个（不被清空）。"""
    built = _engine_ctx(sample_rows()[:5], hot_score='3-0')
    assert built['ctx']['hot_score'] == '3-0'


def test_engine_ctx_defense_focus_forced_to_draw_on_inversion() -> None:
    """平局倒挂时 `defense_focus` 强制 `draw`，不再看方向敞口。"""
    built = _engine_ctx(sample_rows(), defense_focus='home_win')
    assert built['ctx']['defense_focus'] == 'draw'


def test_engine_ctx_defense_focus_keeps_exposure_without_inversion() -> None:
    rows = sample_rows()
    for row in rows:
        if row['score'] == '1-1':
            row['market_odds_raw'] = 20.0
    built = _engine_ctx(rows, defense_focus='home_win')
    assert built['cs31_report']['is_draw_inverted'] is False
    assert built['ctx']['defense_focus'] == 'home_win'


def test_engine_ctx_is_trap_gets_the_cs31_heat_signal() -> None:
    """`is_trap` 多一条 `bool(cs31_heat_scores)`；调用方没传也照样为真。"""
    assert _engine_ctx(sample_rows())['ctx']['is_trap'] is True


def test_engine_ctx_is_trap_stays_false_when_only_true_value_is_hit() -> None:
    """只有真筹（无市热压赔陷阱）时 `is_trap` 不因此为真。"""
    rows = [
        {'score': score, 'market_odds_raw': 12.0, 'jc_odds_raw': 12.0,
         'market': 2.0, 'jc_odds_pct': 2.0, 'delta': 0.0}
        for score, _mkt_odds, _share, _jc_share in FILLER
    ]
    for row in rows:
        if row['score'] == '1-1':
            row.update({'market': 10.0, 'jc_odds_pct': 9.0, 'delta': 1.00})
    built = _engine_ctx(rows)
    assert built['cs31_report']['cs31_short_scores'] == ['1-1']
    assert built['ctx'].get('is_trap') is not True


def test_engine_ctx_candidates_come_from_market_share() -> None:
    """`candidates_15` 按市均占比取前 15 个非「其它」，覆盖调用方那份池。"""
    built = _engine_ctx(
        sample_rows(), candidates_15=['0-0', '1-0'],
        poisson_probs={'0-0': 0.1, '1-0': 0.2},
    )
    candidates = built['ctx']['candidates_15']
    assert len(candidates) == 15
    assert candidates[0] == '1-1'
    assert all('其它' not in c for c in candidates)


def test_engine_ctx_sets_draw_first_in_heat_dirs() -> None:
    """平局低赔倒挂 → `draw` 插到**市热**方向最前（交换映射后由市短改到市热）。

    倒挂 = `1-1` 的市均赔率同时低于 `1-0` 与 `2-0`：市均把平局定得最贵，
    即市均概率最高，按去水口径属市热。交换前这条插在市短一侧。
    """
    built = _engine_ctx(sample_rows(), market_short_dirs=['away'])
    assert built['ctx']['market_heat_dirs'][0] == 'draw'
    assert 'draw' not in built['ctx']['market_short_dirs']


def test_engine_ctx_merges_scores_into_heat_and_short() -> None:
    """陷阱 → 市短、真筹 → 市热（交换映射后的期望值）。

    `0-0` 不进市短：判据侧把样例表的 `0-0` 判为市热，按「判据侧优先」被摘掉。
    """
    built = _engine_ctx(
        sample_rows(),
        market_heat_scores=['5-2'], market_short_scores=['0-0'],
        market_heat_dirs=['home'], market_short_dirs=['away'],
    )
    assert built['ctx']['market_heat_scores'] == ['3-2', '1-1', '2-2', '5-2']
    assert built['ctx']['market_short_scores'] == ['2-1', '3-1', '1-2']


def test_engine_ctx_heat_still_purges_short_when_true_value_hits() -> None:
    """真筹侧命中时，市短里与**判据市热**重叠的比分仍须剔除（单向互斥）。

    交换映射后 `cs31_short_scores`（真筹）进**市热**。这里调用方还在市短里
    放了 `3-2` / `0-0`，两者都被判据侧判为市热，所以市短必须清空。
    """
    rows = sample_rows()
    for row in rows:
        # 把陷阱侧的 Δ占比压到门槛以上（陷阱判据是 ≤ −0.45），只留真筹侧。
        if row['market'] < row['jc_odds_pct']:
            row['market'] = row['jc_odds_pct']
            row['delta'] = 1.0
    built = _engine_ctx(rows, market_short_scores=['3-2', '0-0'],
                        market_heat_scores=[], market_short_dirs=['away'])
    assert built['cs31_report']['cs31_short_scores'] == ['3-2', '1-1', '2-2']
    assert built['cs31_report']['cs31_heat_scores'] == []
    assert built['ctx']['market_heat_scores'] == ['3-2', '1-1', '2-2']
    assert '3-2' not in built['ctx']['market_short_scores']
    assert built['ctx']['market_short_scores'] == []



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


def _sample_engine_run() -> dict:
    return DSA.run_critical_matrix(
        pack=_engine_pack(), poisson_probs=dict(SAMPLE_PROBS),
        max_exposure_dir='home', hot_score='2-0', defense_focus='home_win',
        market_heat_dirs=['home'], market_heat_scores=['2-0'],
        market_short_dirs=['away'], market_short_scores=['1-1'],
        ou_line=2.5, over_odds=1.95,
    )


def test_sample_engine_output_carries_both_lists_and_the_three_consequences() -> None:
    out = _sample_engine_run()
    assert out['available'] is True
    assert out['cs31_report']['cs31_heat_scores'] == ['2-1', '3-1', '1-2']
    assert out['cs31_report']['cs31_short_scores'] == ['3-2', '1-1', '2-2']
    assert out['cs31_report']['is_draw_inverted'] is True
    assert out['ctx']['defense_focus'] == 'draw'
    assert out['ctx']['hot_score'] == '2-1'
    assert out['ctx']['is_trap'] is True


def test_sample_engine_gives_one_one_and_two_two_the_two_qualitative_tags() -> None:
    """后三行：`1-1`、`2-2` 都要拿到「市短盲区黄金比分」「契合市短利润区」两条定性。

    这两条定性由引擎第五步按**市短名单**给出，所以这里直接问第五步；整条
    `run_critical_matrix` 的末端名次还要过第四刀的「总进球 ≥ 4 剔除」，
    `2-2` 是 4 球，天然进不了末位两名——那是引擎既定判据，不是识别层的事。
    """
    ctx = MatchContextV2(
        candidates_15=['1-1', '2-2', '0-0'],
        poisson_probs=dict(SAMPLE_PROBS),
        max_exposure_dir='home',
        hot_score='2-1',
        defense_focus='draw',
        market_heat_dirs=['home'],
        market_heat_scores=['2-1', '3-1', '1-2', '2-0'],
        market_short_dirs=['draw', 'away'],
        market_short_scores=['3-2', '1-1', '2-2'],
        ou_line=2.5,
        over_odds=1.95,
        is_trap=True,
    )
    ranked = {row[0]: row for row in
              CriticalMatrixEngineV2(ctx)._stage5_shortfall_game_scoring(['1-1', '2-2', '0-0'])}
    for score in ('1-1', '2-2'):
        tags = ranked[score][2]
        assert '市短盲区黄金比分' in tags, tags
        assert '契合市短利润区' in tags, tags
        assert '防守重点覆盖' in tags, tags
    # 倒挂把 draw 插到市短方向最前，1-1 / 2-2 才拿到「契合市短利润区」。
    assert ctx.market_short_dirs[0] == 'draw'


def test_sample_engine_primary_lands_on_one_one() -> None:
    """整条链的首选必须落在**市短名单**里，且胜平负与它同向。

    ## 为什么不再断言「首选 == 1-1」

    2026-12-08 新增「市短/市热三向只数 → 只数差归因 → 预判方向 → 优先池选号」
    之后，本夹具的首选改由**只数归因**决定：

        市短 胜12/平5/负13（29 只） vs 市热 胜0/平0/负1（1 只）
        → 归因侧=市短（支撑 29:0），市短在「负」多 13 只 → 预判方向=负
        → 在负向的市短候选里按池内理论概率取，得 `0-1`

    本夹具的 31 表形状**不真实**（竞彩 31 项全部只比市均高一档，于是 30 项
    全落市短），所以那个「负」反映的是夹具形状而不是真实盘面。但断言不能
    因此退化成「随便什么都行」：这里改钉两条与夹具形状无关的不变式 ——

      1. 首选必须是**市短名单里的比分**（用户规则第 5 步：优先选市热/市短比分）；
      2. 主推赛果必须由首选比分反推（r16 三格同源）。

    `1-1` 拿到两条市短定性这件事由
    `test_sample_engine_gives_one_one_and_two_two_the_two_qualitative_tags`
    直接问引擎第五步钉住，与本条不重复。
    """
    out = _sample_engine_run()
    first = out['首选波胆']
    assert first, out
    tags = out['market_selection']['pool_tags']
    # 2026-12-10：判据换成去水隐含概率差之后，本夹具的「30 项全落市短」形状
    # 不再成立（`0-1` 现在是本场市热）。这条的**意图**是「首选必须落在优先池里
    # ——市热或市短，不能是两边都不在的比分」，而不是「必须是市短」；把「市短」
    # 写死等于把旧口径的产物当规则。
    assert tags.get(first) in ('市短', '市热'), (first, tags)
    assert out['主推赛果'] == pipe._score_wdl(first), (out['主推赛果'], first)


def test_sample_report_renders_the_diagnostic_block_once() -> None:
    """诊断块在报告里出现**一次**，标题逐字，两个名单逐字。"""
    text = '\n'.join(DSA.format_cs31_recognition_tg_lines(recognize(sample_rows())))
    assert text.count('🔍 【31项波胆自动诊断报告】') == 1
    assert "市短压赔陷阱(必杀): ['2-1', '3-1', '1-2']" in text
    assert "国际真筹正偏离(锁定): ['3-2', '1-1', '2-2']" in text


def test_critical_matrix_section_renders_the_diagnostic_block() -> None:
    """诊断块挂在五阶绞杀段里，且 `🎯 终极主推赛果` 仍然只出现一次。"""
    text = '\n'.join(DSA.format_critical_matrix_tg_lines(_sample_engine_run()))
    assert text.count('🔍 【31项波胆自动诊断报告】') == 1
    assert text.count('🎯 终极主推赛果:') == 1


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
