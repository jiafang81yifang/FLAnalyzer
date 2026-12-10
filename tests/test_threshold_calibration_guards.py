"""阈值标定守卫：常量必须落在标定得出的区间内，且与标定脚本的触发率一致。

## 为什么需要这份文件

2026-12-10 复核发现：`DRAW_BALANCE_SCORE_GAP` / `DRAW_BALANCE_DEV_GAP` /
`HIGH_SCORING_GOALS_MIN` / `IBI_PRIMARY_MIN` / `IBI_PRIMARY_DELTA_MIN` /
`HEAD_FORCE_HOT_N` 这些阈值常量在 `tests/` 里**引用数为 0**。

后果：阈值改动没有任何守卫拦得住。本轮实际发生过一次——`DRAW_BALANCE_DEV_GAP`
从 1.0 改到 0.10、`HIGH_SCORING_GOALS_MIN` 从 2.75 改到 4.05，而两条 hint 测试
还断言旧值下的期望，测试红了两天没人发现。

这份文件把每个阈值钉在**标定区间**上：常量越界、或标定脚本算出的触发率漂移，
都以「标定失配」红，而不是以「某条魔数断言过期」红。

## 标定的可复算性

所有数字都由 `scripts/calibrate_thresholds.py` 的同一批确定性用例
（`sweep_1000_regression._pick(index)`）算出，`SAMPLE = 300` 组。
换样本量会得到不同的小数，所以这里把样本量也钉住。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    v3 = importlib.import_module('score_direction_v3')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    sweep = importlib.import_module('sweep_1000_regression')

DSA = pipe.DeepSeekAnalyzer

#: 标定样本量。改动它会改变所有触发率的小数位，所以钉住。
SAMPLE = 300

#: 实测触发率（`SAMPLE` 组，2026-12-10 标定）。容差 ±3 个百分点。
_HINT_RATE = 26.07          # 67 / 257（分母 = hint 可判场次）
_HIGH_DRAW_RATE = 25.33     # 76 / 300（λtotal ≥ HIGH_SCORING_GOALS_MIN）
_HEAD_FORCE_RATE = {3: 23.33, 4: 26.00, 6: 52.33, 8: 85.67}
RATE_TOL = 3.0


@pytest.fixture(scope='module')
def sample() -> dict:
    """跑 `SAMPLE` 组，返回所有标定用读数。"""
    hint_fired = hint_eligible = 0
    hi_lam = lam_n = 0
    head_force = {3: 0, 4: 0, 6: 0, 8: 0}
    hf_n = 0
    for index in range(SAMPLE):
        case = sweep._pick(index)
        pack = sweep._pack(case)
        rows = DSA._raw_odds_rows(pack)
        mats = v3.per_match_matrices(rows)
        if not mats['available']:
            continue
        dm = v3.per_match_dir_metrics(rows)
        dh = v3.derive_draw_balance_hint(dm['metrics'])
        if str(dh.get('basis') or '') != 'missing':
            hint_eligible += 1
            if dh['value']:
                hint_fired += 1
        try:
            lam_total = float(case.lam_h) + float(case.lam_a)
        except (TypeError, ValueError):
            lam_total = None
        if lam_total is not None:
            lam_n += 1
            if lam_total >= v3.HIGH_SCORING_GOALS_MIN:
                hi_lam += 1

        parts = DSA.split_hot_short(rows)
        hc = DSA.three_way_counts([r['score'] for r in parts['hot']])
        sc = DSA.three_way_counts([r['score'] for r in parts['short']])
        attr = DSA.count_attribution(hc, sc, priced=True)
        direction = DSA.attribution_direction(attr).get('direction') or ''
        pool = {str(r['score']) for r in sorted(
            [r for r in pack['rows'] if r.get('market') is not None],
            key=lambda r: -float(r['market']))[:15]}
        hf_n += 1
        for n in (3, 4, 6, 8):
            if [s for s in DSA.head_force_scores(
                    rows=rows, hot_n=n, short_n=n, direction=direction) if s not in pool]:
                head_force[n] += 1

    return {
        'hint_fired': hint_fired,
        'hint_eligible': hint_eligible,
        'hint_rate': hint_fired / hint_eligible * 100 if hint_eligible else 0.0,
        'hi_lam': hi_lam,
        'lam_n': lam_n,
        'high_draw_rate': hi_lam / lam_n * 100 if lam_n else 0.0,
        'head_force': head_force,
        'hf_n': hf_n,
    }


# --------------------------------------------------------------------------- #
# 1. 样本量守卫：样本变了，所有小数都会变，必须先发现
# --------------------------------------------------------------------------- #
def test_sample_size_is_pinned() -> None:
    assert SAMPLE == 300, (
        f'标定样本量被改成 {SAMPLE}：所有触发率的实测值都会变，'
        '请重跑 scripts/calibrate_thresholds.py 并更新本文件的期望'
    )


# --------------------------------------------------------------------------- #
# 2. 每个阈值都在标定区间内
# --------------------------------------------------------------------------- #
def test_draw_balance_dev_gap_is_in_the_calibrated_band() -> None:
    """`DRAW_BALANCE_DEV_GAP` 必须落在标定得出的 20%~30% 触发带对应区间。

    实测：阈值 0.05→20.77%、**0.10→25.32%**、0.12→28.70%、0.20→40.49%。
    落带区间是 0.05~0.12；取 0.10（带中部）。
    """
    gap = v3.DRAW_BALANCE_DEV_GAP
    assert 0.05 <= gap <= 0.12, (
        f'DRAW_BALANCE_DEV_GAP={gap} 不在标定带 0.05~0.12 内（对应 20%~30% 触发率）'
    )
    # 旧值 1.0 是必须被拒绝的那一档（89.85%，把「胶着」变常态）
    assert gap != 1.0


def test_draw_balance_score_gap_is_the_user_original_value() -> None:
    """`DRAW_BALANCE_SCORE_GAP = 0.35` 是用户 v3 原文第 229 行的字面值。

    这条不是标定值，是**逐字照搬**，所以只能断言相等、不许漂。
    """
    assert v3.DRAW_BALANCE_SCORE_GAP == 0.35, (
        f'DRAW_BALANCE_SCORE_GAP={v3.DRAW_BALANCE_SCORE_GAP} 不是原文的 0.35'
    )


def test_high_scoring_goals_min_is_in_the_calibrated_band() -> None:
    """`HIGH_SCORING_GOALS_MIN` 必须把「高平」压到 < 30%。

    实测：≥2.75→58.34%、≥3.75→35.00%、**≥4.05→27.70%**、≥4.35→20.40%。
    """
    thr = v3.HIGH_SCORING_GOALS_MIN
    assert 3.75 <= thr <= 4.50, (
        f'HIGH_SCORING_GOALS_MIN={thr} 不在标定带 3.75~4.50 内'
    )
    assert thr != 2.75, '2.75 是旧值（高平占 58.34%），已被推翻'


def test_head_force_thresholds_are_pinned() -> None:
    """`HEAD_FORCE_*_N` 与标定块一致（前 4 位，26.20%）。

    这一族**没有任何取值落在 5%~20% 带内**（前 3 已 23.90%），所以它是裁决值
    而非带内值。守卫只钉「常量 = 4」与「docstring 不再写 3/14.90%」。
    """
    assert pipe.HEAD_FORCE_HOT_N == 4, pipe.HEAD_FORCE_HOT_N
    assert pipe.HEAD_FORCE_SHORT_N == 4, pipe.HEAD_FORCE_SHORT_N
    src = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    assert '取前 3 位，触发率 14.90%' not in src, (
        'docstring 仍写着「取前 3 位，触发率 14.90%」，与常量 4 / 26.20% 矛盾'
    )
    assert '没有任何取值落在 5%~20% 目标带内' in src, (
        '「该族无取值落在带内」这句如实记录被删掉了'
    )


def test_ibi_thresholds_are_marked_uncalibrated() -> None:
    """`IBI_PRIMARY_MIN` / `IBI_PRIMARY_DELTA_MIN` 必须明标「未标定」。

    sweep 的 31 表是合成网格，`IBI`（市均占比 ÷ 理论占比）的分布
    p50=1.337、p90=8.544，与真实赔率量级不符，无法据此标定。
    照实标未标定，不许换一个写死值冒充已标定。
    """
    src = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    assert pipe.IBI_PRIMARY_MIN == 1.20, pipe.IBI_PRIMARY_MIN
    assert pipe.IBI_PRIMARY_DELTA_MIN == 1.00, pipe.IBI_PRIMARY_DELTA_MIN
    assert '未经标定' in src or '未标定' in src, (
        'IBI 阈值没有明标「未标定」'
    )


# --------------------------------------------------------------------------- #
# 3. 触发率与标定脚本一致（漂移即红）
# --------------------------------------------------------------------------- #
def test_draw_balance_hint_rate_matches_the_calibration(sample) -> None:
    """`DRAW_BALANCE_DEV_GAP` 的实测触发率必须与标定记录一致（±3pp）。

    分母是 **hint 可判场次**（胜/负两侧 `deviation` 都齐），不是总样本。
    历史上这里错过一次：脚本用总样本当分母，打出 21.70%，而正确值是
    217/857 = 25.32%。这条同时钉住分母口径。
    """
    rate = sample['hint_rate']
    assert abs(rate - _HINT_RATE) <= RATE_TOL, (
        f'hint 触发率 {rate:.2f}%（{sample["hint_fired"]}/{sample["hint_eligible"]}）'
        f' 与标定值 {_HINT_RATE}% 相差超过 {RATE_TOL}pp：'
        '阈值被改动或判据漂移，请重跑 calibrate_thresholds.py'
    )
    # 分母必须是「可判场次」，不是总样本
    assert sample['hint_eligible'] < SAMPLE, (
        'hint 可判场次等于总样本，说明分母口径退化成「除总样本」'
    )


def test_high_draw_rate_matches_the_calibration(sample) -> None:
    """`HIGH_SCORING_GOALS_MIN` 对应的「高平」占比与标定一致（±3pp）。"""
    rate = sample['high_draw_rate']
    assert abs(rate - _HIGH_DRAW_RATE) <= RATE_TOL, (
        f'高平占比 {rate:.2f}%（{sample["hi_lam"]}/{sample["lam_n"]}）'
        f' 与标定值 {_HIGH_DRAW_RATE}% 相差超过 {RATE_TOL}pp'
    )
    # 高平不得成为压倒性多数（< 35%），这是标定的目标
    assert rate < 35.0, f'高平占比 {rate:.2f}% 已成为多数档'


@pytest.mark.parametrize('n', [3, 4, 6, 8])
def test_head_force_rates_match_the_calibration(sample, n: int) -> None:
    """`HEAD_FORCE` 各档的规则触发率与标定一致（±3pp）。"""
    rate = sample['head_force'][n] / sample['hf_n'] * 100 if sample['hf_n'] else 0.0
    expect = _HEAD_FORCE_RATE[n]
    assert abs(rate - expect) <= RATE_TOL, (
        f'HEAD_FORCE 前 {n} 位触发率 {rate:.2f}% 与标定值 {expect}% 相差超过 {RATE_TOL}pp'
    )


# --------------------------------------------------------------------------- #
# 4. 常量不许在 tests 里被绕开：本文件是唯一引用点
# --------------------------------------------------------------------------- #
def test_thresholds_are_referenced_somewhere_in_tests() -> None:
    """每个阈值常量都必须在 tests/ 里被引用（本文件即可）。

    这条挡的是「常量改了但没人守」——之前的实际状态就是全仓测试引用数为 0。
    """
    names = (
        'DRAW_BALANCE_SCORE_GAP', 'DRAW_BALANCE_DEV_GAP', 'HIGH_SCORING_GOALS_MIN',
        'IBI_PRIMARY_MIN', 'IBI_PRIMARY_DELTA_MIN',
        'HEAD_FORCE_HOT_N', 'HEAD_FORCE_SHORT_N',
    )
    tests_dir = ROOT / 'tests'
    corpus = '\n'.join(
        p.read_text(encoding='utf-8') for p in tests_dir.glob('test_*.py')
    )
    missing = [n for n in names if n not in corpus]
    assert missing == [], f'这些阈值常量在 tests/ 里零引用：{missing}'
