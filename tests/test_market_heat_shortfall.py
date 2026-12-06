"""市热市短**资金口径**供给层（`market_heat_shortfall`）守卫。

用户 2026-12-04 给的 `OutcomeMarketData` + `extract_market_heat_and_shortfall`
原码与一份 `__main__` 样例。本文件钉四件事：

1. **用户代码逐字**：五个阈值/权重一个字不改，样例五条输出逐字复现。
2. **`pnl_std` 用总体标准差（ddof=0）**：换成样本标准差后**数值**会变。
3. **边界与截断**：`>=` / `<=` 的两侧、`top_k_scores`、互斥兜底、空输入、
   `pnl_std` 下限。
4. **缺数据不造数**：胜平负三向拿不到 volume/pnl 就整段 `available: False`。

## 一处已裁决的样例偏差

用户给的期望输出写 `market_short_dirs: ['draw', 'under']`，但按**用户自己的代码**
`away` 的 `vol_ratio = 0.15/0.24 = 0.625 <= 0.65` 且 `pnl = +25000 > 0`，两条判据
都满足，所以它应当进市短。协调者裁决：**以代码为准**，实现返回
`['draw', 'away', 'under']`，本文件逐字断言这一行，并**不给 `away` 加特例**。
其余四条输出与用户逐字一致。
"""
from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

mhs = importlib.import_module('market_heat_shortfall')
OutcomeMarketData = mhs.OutcomeMarketData
extract = mhs.extract_market_heat_and_shortfall


# 用户样例的两组快照，逐字照抄（含正负号）。
RAW_DIRS = [
    OutcomeMarketData('home',  implied_prob=0.48, volume_share=0.71, back_pending_vol=85000, lay_pending_vol=12000, bookmaker_pnl=-42000),
    OutcomeMarketData('draw',  implied_prob=0.28, volume_share=0.14, back_pending_vol=5000,  lay_pending_vol=22000, bookmaker_pnl=+28000),
    OutcomeMarketData('away',  implied_prob=0.24, volume_share=0.15, back_pending_vol=6000,  lay_pending_vol=19000, bookmaker_pnl=+25000),
    OutcomeMarketData('over',  implied_prob=0.55, volume_share=0.78, back_pending_vol=62000, lay_pending_vol=9000,  bookmaker_pnl=-31000),
    OutcomeMarketData('under', implied_prob=0.45, volume_share=0.22, back_pending_vol=4000,  lay_pending_vol=18000, bookmaker_pnl=+29000),
]
RAW_SCORES = [
    OutcomeMarketData('2-0', implied_prob=0.11, volume_share=0.24, back_pending_vol=18000, lay_pending_vol=2000, bookmaker_pnl=-19500),
    OutcomeMarketData('2-1', implied_prob=0.12, volume_share=0.21, back_pending_vol=15000, lay_pending_vol=3000, bookmaker_pnl=-14200),
    OutcomeMarketData('1-0', implied_prob=0.10, volume_share=0.13, back_pending_vol=8000,  lay_pending_vol=6000, bookmaker_pnl=-4500),
    OutcomeMarketData('1-1', implied_prob=0.11, volume_share=0.07, back_pending_vol=2100,  lay_pending_vol=9500, bookmaker_pnl=+11200),
    OutcomeMarketData('0-0', implied_prob=0.08, volume_share=0.03, back_pending_vol=900,   lay_pending_vol=8200, bookmaker_pnl=+15800),
    OutcomeMarketData('0-1', implied_prob=0.07, volume_share=0.04, back_pending_vol=1100,  lay_pending_vol=7400, bookmaker_pnl=+13400),
]


def _sample() -> dict:
    return extract(list(RAW_DIRS), list(RAW_SCORES))


# --------------------------------------------------------------------------- #
# 1. 用户样例逐字复现
# --------------------------------------------------------------------------- #
def test_sample_heat_dirs_are_verbatim() -> None:
    assert _sample()['market_heat_dirs'] == ['home', 'over']


def test_sample_heat_scores_are_verbatim() -> None:
    assert _sample()['market_heat_scores'] == ['2-0', '2-1', '1-0']


def test_sample_short_dirs_includes_away_per_the_code() -> None:
    """`['draw','away','under']` —— 用户样例漏了 `away`，以代码判据为准。

    `away`：`vol_ratio = 0.15 / 0.24 = 0.625 <= 0.65` 且 `pnl = +25000 > 0`。
    这条断言就是「不迁就样例」的那道闸：给 `away` 加特例会让它变红。
    """
    assert _sample()['market_short_dirs'] == ['draw', 'away', 'under']


def test_sample_short_scores_are_verbatim() -> None:
    """0-0 在前（用户样例如此）：short_index 0-0(1.902) > 0-1(1.358)。"""
    assert _sample()['market_short_scores'] == ['0-0', '0-1', '1-1']


def test_sample_heat_concentration_is_0_745() -> None:
    assert _sample()['heat_concentration_ratio'] == pytest.approx(0.745)


def test_sample_concentration_math_is_reproducible() -> None:
    """(0.71 + 0.78) / (0.71+0.14+0.15+0.78+0.22) = 1.49 / 2.00 = 0.745。"""
    total = sum(d.volume_share for d in RAW_DIRS)
    heats = sum(d.volume_share for d in RAW_DIRS if d.key in ('home', 'over'))
    assert total == pytest.approx(2.00)
    assert round(min(heats / total, 1.0), 3) == pytest.approx(0.745)


# --------------------------------------------------------------------------- #
# 2. 总体标准差 vs 样本标准差
# --------------------------------------------------------------------------- #
def test_pnl_std_is_population_not_sample() -> None:
    """`_population_std` 必须等于 `numpy.std`（ddof=0），不等于 ddof=1 的样本标准差。

    用户样例六个比分 pnl 的总体标准差 ≈ 13880.28，样本标准差 ≈ 15205.09。
    两者只差 sqrt(n/(n-1)) = sqrt(6/5) ≈ 1.0954，所以这条能精确区分。
    """
    pnls = [s.bookmaker_pnl for s in RAW_SCORES]
    population = mhs._population_std(pnls)
    mean = sum(pnls) / len(pnls)
    sample = math.sqrt(sum((v - mean) ** 2 for v in pnls) / (len(pnls) - 1))
    assert population == pytest.approx(13880.28, abs=0.01)
    assert sample == pytest.approx(15205.09, abs=0.01)
    assert population != pytest.approx(sample, abs=100.0)


def test_population_std_matches_the_simplest_cases() -> None:
    assert mhs._population_std([]) == 0.0
    assert mhs._population_std([5.0]) == 0.0
    assert mhs._population_std([1.0, 3.0]) == pytest.approx(1.0)   # mean 2, var 1
    assert mhs._population_std([2.0, 2.0, 2.0]) == 0.0


# --------------------------------------------------------------------------- #
# 3. 边界：>= 1.30 判热、<= 0.65 判短、>= 1.8 也判热
# --------------------------------------------------------------------------- #
def _one_dir(implied: float, volume: float, pnl: float,
             back: float = 1.0, lay: float = 1.0) -> dict:
    return extract(
        [OutcomeMarketData('home', implied_prob=implied, volume_share=volume,
                           back_pending_vol=back, lay_pending_vol=lay, bookmaker_pnl=pnl)],
        [],
    )


def test_heat_threshold_is_inclusive_at_one_point_three() -> None:
    """`vol_ratio` 恰为 1.30 判市热（用户代码 `>=`）。"""
    assert _one_dir(0.50, 0.65, -100.0)['market_heat_dirs'] == ['home']   # 1.30 恰好
    assert _one_dir(0.50, 0.64, -100.0)['market_heat_dirs'] == []          # 1.28


def test_short_threshold_is_inclusive_at_zero_point_six_five() -> None:
    """`vol_ratio` 恰为 0.65 判市短（用户代码 `<=`）。"""
    assert _one_dir(0.40, 0.26, +100.0)['market_short_dirs'] == ['home']   # 0.65 恰好
    assert _one_dir(0.40, 0.27, +100.0)['market_short_dirs'] == []          # 0.675


def test_pending_imbalance_alone_triggers_heat_at_one_point_eight() -> None:
    """挂牌失衡度恰 1.80 且 pnl<0 也判市热（成交占比很低也照样触发）。"""
    hot = _one_dir(0.50, 0.10, -100.0, back=18000, lay=10000)   # imbalance = 1.8
    assert hot['market_heat_dirs'] == ['home']
    mild = _one_dir(0.50, 0.10, -100.0, back=17999, lay=10000)  # 1.7999
    assert mild['market_heat_dirs'] == []


def test_positive_pnl_never_counts_as_heat() -> None:
    """成交超配但庄家赚钱 → 不是市热（`is_heat` 要求 pnl < 0）。"""
    assert _one_dir(0.20, 0.90, +100.0)['market_heat_dirs'] == []


# --------------------------------------------------------------------------- #
# 4. top_k_scores 与互斥兜底
# --------------------------------------------------------------------------- #
def test_top_k_scores_truncates() -> None:
    snaps = [
        OutcomeMarketData(f'9-{i}', implied_prob=0.05, volume_share=0.20,
                          back_pending_vol=1000, lay_pending_vol=1000,
                          bookmaker_pnl=-1000.0 - i)
        for i in range(6)
    ]
    assert len(extract([], snaps, top_k_scores=3)['market_heat_scores']) == 3
    assert len(extract([], snaps, top_k_scores=1)['market_heat_scores']) == 1
    assert len(extract([], snaps, top_k_scores=6)['market_heat_scores']) == 6


def test_a_score_cannot_be_both_heat_and_short() -> None:
    """互斥兜底：`market_short_scores` 里剔除任何已进 heat 的比分。

    构造一个同时满足两组过滤条件的比分是不可能的（heat 要求 pnl<0、short 要求
    pnl>0），所以这里直接测兜底那一行的效果：把同一个 key 放进 heat 候选，
    看它是否被从 short 结果里摘掉。用两条同 key 的项模拟。
    """
    snaps = [
        OutcomeMarketData('1-1', implied_prob=0.11, volume_share=0.30,
                          back_pending_vol=1000, lay_pending_vol=1000, bookmaker_pnl=-900.0),
        OutcomeMarketData('1-1', implied_prob=0.11, volume_share=0.01,
                          back_pending_vol=1000, lay_pending_vol=1000, bookmaker_pnl=+900.0),
    ]
    out = extract([], snaps)
    assert '1-1' in out['market_heat_scores']
    assert '1-1' not in out['market_short_scores']


# --------------------------------------------------------------------------- #
# 5. 空输入与 pnl_std 下限
# --------------------------------------------------------------------------- #
def test_empty_input_is_all_empty_and_does_not_raise() -> None:
    """两个空列表 → 全空、集中度 0.0、不抛异常（`total_dir_volume` 兜底 1.0）。"""
    out = extract([], [])
    assert out == {
        'market_heat_dirs': [], 'market_heat_scores': [],
        'market_short_dirs': [], 'market_short_scores': [],
        'heat_concentration_ratio': 0.0,
    }


def test_identical_pnls_do_not_divide_by_zero() -> None:
    """所有 pnl 相同 → std=0 → 被 `max(..., 1.0)` 兜到 1.0。"""
    snaps = [
        OutcomeMarketData(f'9-{i}', implied_prob=0.05, volume_share=0.20,
                          back_pending_vol=1000, lay_pending_vol=1000, bookmaker_pnl=-1000.0)
        for i in range(3)
    ]
    out = extract([], snaps)     # 不抛 ZeroDivisionError
    assert len(out['market_heat_scores']) == 3


def test_concentration_is_clamped_to_one() -> None:
    """`min(..., 1.0)` 生效：全部成交都在市热方向时不得超过 1.0。"""
    out = extract(
        [OutcomeMarketData('home', implied_prob=0.10, volume_share=1.00,
                           back_pending_vol=1e6, lay_pending_vol=1, bookmaker_pnl=-1.0)],
        [],
    )
    assert out['heat_concentration_ratio'] == 1.0


# --------------------------------------------------------------------------- #
# 6. 纯函数 + 可内嵌
# --------------------------------------------------------------------------- #
def test_extract_is_pure() -> None:
    first = _sample()
    second = _sample()
    assert first == second
    # 入参未被修改
    assert RAW_DIRS[0].volume_share == 0.71 and RAW_SCORES[0].bookmaker_pnl == -19500


def test_stdlib_only_so_it_can_be_embedded() -> None:
    """内嵌运行时只保证标准库：不许 `import numpy` / `requests` / `socket`。"""
    source = (ROOT / 'market_heat_shortfall.py').read_text(encoding='utf-8')
    for needle in ('import numpy', 'import requests', 'import socket',
                   'from numpy', 'datetime.now', 'time.time'):
        assert needle not in source, f'资金口径模块出现非标准库/时钟依赖: {needle}'


def test_default_thresholds_and_weights_are_the_given_numbers() -> None:
    """五个阈值/权重逐字核对（改一个就会让用户样例失配）。"""
    import inspect
    sig = inspect.signature(extract)
    assert sig.parameters['heat_vol_ratio_th'].default == 1.30
    assert sig.parameters['short_vol_ratio_th'].default == 0.65
    assert sig.parameters['top_k_scores'].default == 3
    source = (ROOT / 'market_heat_shortfall.py').read_text(encoding='utf-8')
    for literal in ('vol_ratio >= 1.15', 'vol_ratio <= 0.85',
                    'loss_severity * 0.35', 'pending_pressure, 3.0) * 0.15',
                    '1.0 / max(vol_ratio, 0.1)) * 0.50',
                    'max(item.implied_prob, 0.01)', 'max(sc_item.implied_prob, 0.005)'):
        assert literal in source, f'用户原码里的 {literal!r} 不见了'


# --------------------------------------------------------------------------- #
# 7. 适配层：真实盈亏页 → 快照（数据可得性）
# --------------------------------------------------------------------------- #
def _fixture_exchange() -> dict:
    """用真实抓包 `tests/fixtures/okooo_mobile_exchanges.html` 解出的三段表。"""
    import okooo_mobile_cs
    raw = (ROOT / 'tests' / 'fixtures' / 'okooo_mobile_exchanges.html').read_bytes()
    return okooo_mobile_cs._mobile_exchange_pnl(raw.decode('gb18030', errors='replace'))


def _analyzer():
    pipe = importlib.import_module('blade_deepseek_pipeline')
    return pipe.DeepSeekAnalyzer


def test_exchange_snapshots_come_from_the_real_betting_rows() -> None:
    """胜平负三向 volume/pnl 真实可得，且 volume_share 按三向和归一。"""
    snaps = _analyzer().build_fund_snapshots_from_exchange(_fixture_exchange())
    assert snaps['available'] is True
    assert snaps['volume_source'] == 'jc_saved'
    shares = [row['volume_share'] for row in snaps['dir_snapshots']]
    assert sum(shares) == pytest.approx(1.0)
    probs = [row['implied_prob'] for row in snaps['dir_snapshots']]
    assert sum(probs) == pytest.approx(1.0)
    # 竞足保存盈亏那三行的手抄值（353818 / 1402 / 1744008，合计 2099228）
    by_key = {row['key']: row for row in snaps['dir_snapshots']}
    assert by_key['home']['volume_share'] == pytest.approx(353818 / 2099228)
    assert by_key['away']['bookmaker_pnl'] == pytest.approx(-464464.0)


def test_score_snapshots_are_empty_because_that_data_does_not_exist() -> None:
    """逐项波胆的成交量/盈亏全仓没有来源 → 必须是空列表，不是造出来的。"""
    snaps = _analyzer().build_fund_snapshots_from_exchange(_fixture_exchange())
    assert snaps['score_snapshots'] == []
    assert snaps['missing_markets'] == ['大小球 over/under', '逐项波胆']
    # 挂牌量也没有：两边 0.0，比值 0/1 = 0，「挂牌踩踏」那一路永不触发。
    assert all(row['back_pending_vol'] == 0.0 for row in snaps['dir_snapshots'])
    assert all(row['lay_pending_vol'] == 0.0 for row in snaps['dir_snapshots'])


def test_missing_exchange_rows_report_unavailable_instead_of_a_guess() -> None:
    for empty in ({}, {'available': False}, {'jc_saved': {'rows': []}}):
        out = _analyzer().build_fund_snapshots_from_exchange(empty)
        assert out['available'] is False
        assert out['reason']
        assert out['dir_snapshots'] == [] and out['score_snapshots'] == []


def test_incomplete_volume_or_pnl_is_refused() -> None:
    """三向里缺一行的 pnl → 整段不构造（不拿 0 补齐）。"""
    pack = {'available': True, 'jc_saved': {'rows': [
        {'wdl': '胜', 'odds': 4.55, 'volume': 353818, 'pnl': 489356},
        {'wdl': '平', 'odds': 4.2, 'volume': 1402, 'pnl': 2093340},
        {'wdl': '负', 'odds': 1.47, 'volume': 1744008, 'pnl': None},
    ]}}
    out = _analyzer().build_fund_snapshots_from_exchange(pack)
    assert out['available'] is False
    assert out['reason'] == 'volume_or_pnl_incomplete'


# --------------------------------------------------------------------------- #
# 8. 报告段已关闭：渲染器不许再存在
#
# 用户 2026-12-06 要求「关闭 TG 报告里的【市热·市短｜资金口径】输出」。
# 这里断言的是**删干净**而不是加开关：渲染器本体（`format_fund_hot_short_tg_lines`）
# 已整个删除，装配侧也不再读 `fund_hot_short` / `fund_hot_short_tg_lines`。
# 计算层（`market_heat_shortfall` / `build_fund_snapshots_from_exchange`）**保留**：
# 引擎第二刀的方向/比分仍由它产出，上面的用例钉住的正是这一层。
# --------------------------------------------------------------------------- #
def test_fund_report_section_renderer_is_gone() -> None:
    """渲染器本体不存在；调用方即便硬塞入口，报告里也不会出现这一段。"""
    analyzer = _analyzer()
    assert not hasattr(analyzer, 'format_fund_hot_short_tg_lines'), (
        'format_fund_hot_short_tg_lines 应该整份删掉，而不是留一个没人调的空壳'
    )
    fund = {
        'available': True, 'market_heat_dirs': ['home'], 'market_heat_scores': ['2-0'],
        'market_short_dirs': ['draw'], 'market_short_scores': ['1-1'],
        'heat_concentration_ratio': 0.831, 'volume_source': 'jc_saved',
    }
    text = '\n'.join(analyzer.build_deepseek_only_tg_sections(
        fund_hot_short=fund,
        fund_hot_short_tg_lines=['💰【市热·市短｜资金口径】', ' 资金来源=成交量盈亏'],
        ds_payload={'fund_hot_short': fund,
                    'fund_hot_short_tg_lines': ['💰【市热·市短｜资金口径】']},
        home='甲', away='乙',
    ))
    assert '市热·市短｜资金口径' not in text
    assert '资金来源=成交量盈亏' not in text


def test_fund_calculation_layer_still_feeds_the_engine() -> None:
    """关的是报告段，不是资金口径本身：供给层仍能产出引擎要的四个集合。"""
    snaps = _analyzer().build_fund_snapshots_from_exchange(_fixture_exchange())
    fund = extract(
        [OutcomeMarketData(**row) for row in snaps['dir_snapshots']],
        [OutcomeMarketData(**row) for row in snaps['score_snapshots']],
    )
    assert fund['market_heat_dirs'], fund
    assert fund['market_short_dirs'], fund
    assert fund['heat_concentration_ratio'] is not None, fund
