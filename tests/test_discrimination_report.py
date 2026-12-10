"""核心判别逻辑逐场拆解段（三处报告面）的守卫。

本文件钉十件事，全部驱动**真实渲染入口**（`format_match_discrimination_tg_lines`
与三处报告面的装配函数），只有 `score_direction_v3` 被替身注入：

  1. 六件事齐全（数量与层级、平局分流、规则一、规则二、反推、最终归属）；
  2. 用户点名的市短 12 项 / 市热 10 项 清单逐字一致（写死比对）；
  3. 三方向同向之和来自本场矩阵，**不是恒定三元组**（≥200 场 sweep + 分布）；
  4. 等宽对齐（每行显示宽度相等且 `|` 逐行同列）；
  5. 缺赔 / 零有价场次输出「未定」+ `degraded` + `missing`，且报告不崩；
  6. 缺 `score_direction_v3` 时抛明确错误、**不静默降级**（生产路径）；
  7. 禁止「先定方向再倒推比分」：落比分只在本场已判矩阵的组内取；
  8. 平局不缩点（`draw_sub_pool` 整组并列）；
  9. 三处报告面都真的接进了这一段；
 10. 一个比分只有一个本场归属，静态层名必须标出来。

替身的边界写在 `tests/score_direction_v3_stub.py` 顶部：它只做 `len()` 计数与
一行标签，**没有任何判别公式**，所以本文件证明的是「接线 + 渲染」，不是
「v3 判得对」。后者等真模块落地后 rebase 再验。
"""
from __future__ import annotations

import ast
import importlib
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
for extra in (ROOT / 'tests', ROOT / 'scripts'):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import score_discrimination_report as SDR
import score_matrix_attribution as SMA

pipe = importlib.import_module('blade_deepseek_pipeline')
DA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 契约替身注入（仅本文件；生产 import 拿到的是真模块）
# --------------------------------------------------------------------------- #
@pytest.fixture()
def v3_stub(monkeypatch: pytest.MonkeyPatch) -> Any:
    """把 `score_direction_v3` 换成替身，测试结束自动摘除。"""
    import score_direction_v3_stub as stub

    monkeypatch.setitem(sys.modules, 'score_direction_v3', stub)
    return stub


@pytest.fixture()
def v3_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 `import score_direction_v3` 必然失败（生产路径下的缺件行为）。"""
    monkeypatch.setitem(sys.modules, 'score_direction_v3', None)


# --------------------------------------------------------------------------- #
# 夹具：确定性的 31 表（无随机）
# --------------------------------------------------------------------------- #
def _pack(profile: str = 'mixed', *, drop: tuple[str, ...] = (),
          all_equal: bool = False, price_tail: bool = False) -> dict[str, Any]:
    """按 profile 造一份 31 表（确定性，无随机）。

    构造与 `tests/battle_fixtures.py` 同一口径：给定市均占比与竞彩占比，反推两侧
    原始赔率。`profile` 用**方向级**倾斜来改变「哪些比分落在市热/市短」——
    逐项 `index % 3` 那种交替符号会让三向计数几乎不变，测不出判别力差异。

    缺赔 9 项（`5-0` 等）照真实情况**不给报价**：它们在结构上就没有独立市场
    报价，应落 `split_hot_short` 的 missing，而不是被凑成有价项。
    """
    options = list(pipe.JCZQ_ALL_OPTIONS)
    base = 100.0 / len(options)
    # 目录里本来就没有市场报价的 9 项（市场 26 项盘 4 球封顶，不给 5-0 这类独立格）
    # + 本场显式缺赔项。这两批从两侧计数里退出，是**唯一**能让三元组变的来源。
    # `price_tail=True` 表示这 9 个「目录缺赔格」本场也有报价（31 项全有价的形状）；
    # 默认不给，与市场 26 项盘 4 球封顶的真实形状一致。
    base_missing = () if price_tail else SDR.MISSING_DIRECTORY_SCORES
    missing_set = set(base_missing) | set(drop)

    #: 方向级倾斜：(市均相对偏移, 竞彩相对偏移)。竞彩偏高 ⇒ 该向比分偏市短。
    tilts: dict[str, dict[str, tuple[float, float]]] = {
        'mixed': {'胜': (0.02, -0.02), '平': (-0.02, 0.02), '负': (0.01, 0.00)},
        'hot_many': {'胜': (0.10, -0.10), '平': (0.05, -0.05), '负': (0.06, -0.06)},
        'short_many': {'胜': (-0.10, 0.10), '平': (-0.05, 0.05), '负': (-0.12, 0.12)},
        'draw_heavy': {'胜': (0.01, 0.01), '平': (0.12, -0.12), '负': (0.01, 0.01)},
    }
    tilt = tilts[profile]

    def _direction(score: str) -> str:
        return pipe._score_wdl(score) or '胜'

    shares: dict[str, float] = {}
    jc_shares: dict[str, float] = {}
    for index, score in enumerate(options):
        if score in missing_set:
            continue
        m_tilt, j_tilt = tilt[_direction(score)]
        wobble = 0.02 * (((index * 7) % 11) - 5) / 5.0
        shares[score] = base * (1.0 + m_tilt + wobble)
        jc_shares[score] = base * (1.0 + j_tilt - wobble)

    scale = 100.0 / sum(shares.values())
    shares = {s: v * scale for s, v in shares.items()}
    jc_scale = 100.0 / sum(jc_shares.values())
    jc_shares = {s: v * jc_scale for s, v in jc_shares.items()}

    input_rows = [
        {
            'score': score,
            'theory': base,
            'market': shares[score],
            'ibi': shares[score] / base,
            'delta': shares[score] - base,
        }
        for score in options if score in shares
    ]
    # 占比 → 赔率（百分比口径）。缺赔 9 项不给报价。
    market_odds = {s: round(100.0 / shares[s], 4) for s in shares}
    jc_odds = {s: round(100.0 / jc_shares[s], 4) for s in jc_shares}
    if all_equal:
        # 全表同价：两侧赔率逐项相同 → 去水后逐项差恰为 0 → 31 项全进 edge，
        # 三向同向之和为 (0,0,0)。这是 31 表的一种合法形状（`all_equal`）。
        jc_odds = dict(market_odds)
    return DA.build_theo_mkt_31_pack(
        input_rows, jc_score_odds=jc_odds, extra_market_odds=market_odds,
    )


def _lines(pack: dict[str, Any] | None = None, *, actual: str = '',
           lam: tuple[float, float] = (1.45, 1.10)) -> list[str]:
    return SDR.format_match_discrimination_tg_lines(
        _pack() if pack is None else pack,
        home='甲队', away='乙队', match_id='9001',
        lam_home=lam[0], lam_away=lam[1], actual_score=actual,
    )


def _text(lines: list[str]) -> str:
    return '\n'.join(lines)


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in 'WF' else 1 for ch in text)


def _grid_rows(text: str) -> list[list[str]]:
    """取文本里所有 `|` 网格块。相邻两张表靠列数不同区分，不能并成一块。"""
    blocks: list[list[str]] = []
    current: list[str] = []
    columns = 0
    for line in text.splitlines():
        stripped = line.strip()
        is_grid = (
            stripped.startswith('|') and stripped.endswith('|')
            and stripped.count('|') >= 3
        )
        if not is_grid:
            if current:
                blocks.append(current)
                current = []
                columns = 0
            continue
        pipes = stripped.count('|')
        if current and pipes != columns:
            blocks.append(current)
            current = []
        columns = pipes
        current.append(stripped)
    if current:
        blocks.append(current)
    return blocks


# --------------------------------------------------------------------------- #
# 1. 六件事齐全
# --------------------------------------------------------------------------- #
def test_all_six_parts_present_in_one_match_block(v3_stub: Any) -> None:
    """一场比赛一段，六件事逐件可检出；缺任一即 FAIL。"""
    text = _text(_lines(actual='1-1'))

    checks = {
        '数量与层级对比': '市短（共 12 项）：胜 4（3-1, 4-0, 4-1, 4-2；偏穿盘大胜）' in text
                          and '本场命中项' in text and '层级' in text,
        '平局专项': ('N_draw（平局有效具体比分数）' in text
                     and 'S_draw,prot（受保护得分）' in text
                     and 'P_hot｜draw（倾市热高平概率）' in text
                     and '分流结论' in text and '平其它' in text),
        '规则一': '同向数量和' in text and '结构判定' in text,
        '规则二': '规则二：' in text and '同向之和：' in text,
        '反推市热/市短': '反推矩阵：' in text,
        '最终归属': '最终归属比分' in text and '静态基线层名' in text,
    }
    missing = [name for name, ok in checks.items() if not ok]
    assert not missing, f'缺项 {missing}\n{text}'


def test_five_facts_are_asserted_per_match_not_globally() -> None:
    """断言器本身有牙：把任一件事从文本里删掉，检查函数必须报缺。"""

    def audit(text: str) -> list[str]:
        required = (
            '市短（共 12 项）', '本场命中项', 'N_draw', '平其它',
            '同向数量和', '规则二：', '反推矩阵：', '最终归属比分',
        )
        return [token for token in required if token not in text]

    assert audit('市短（共 12 项） 本场命中项 N_draw 平其它 同向数量和 规则二： 反推矩阵： 最终归属比分') == []
    assert audit('市短（共 12 项）') == [
        '本场命中项', 'N_draw', '平其它', '同向数量和', '规则二：',
        '反推矩阵：', '最终归属比分',
    ]


# --------------------------------------------------------------------------- #
# 2. 用户点名的清单逐字一致
# --------------------------------------------------------------------------- #
USER_SHORT_TEXT = (
    '市短（共 12 项）：胜 4（3-1, 4-0, 4-1, 4-2；偏穿盘大胜）、'
    '平 2（0-0, 1-1；偏低比分僵持）、'
    '负 6（0-1, 0-2, 0-3, 0-4, 1-4, 2-4；客胜项数最多，偏折让）'
)
USER_HOT_TEXT = (
    '市热（共 10 项）：胜 5（1-0, 2-0, 2-1, 3-0, 3-2；偏中低常规/中高对抗）、'
    '平 2（2-2, 3-3；偏对攻高平）、'
    '负 3（1-2, 1-3, 2-3；偏中低/对攻客胜）'
)


def test_user_named_catalog_lists_are_verbatim(v3_stub: Any) -> None:
    """两条清单在报告里逐字出现，且与静态表逐项相同。"""
    text = _text(_lines())
    assert USER_SHORT_TEXT in text
    assert USER_HOT_TEXT in text

    assert SDR.SHORT_MATRIX_TEXT == USER_SHORT_TEXT
    assert SDR.HOT_MATRIX_TEXT == USER_HOT_TEXT

    assert SMA.SHORT_MATRIX == {
        '胜': ['3-1', '4-0', '4-1', '4-2'],
        '平': ['0-0', '1-1'],
        '负': ['0-1', '0-2', '0-3', '0-4', '1-4', '2-4'],
    }
    assert SMA.HOT_MATRIX == {
        '胜': ['1-0', '2-0', '2-1', '3-0', '3-2'],
        '平': ['2-2', '3-3'],
        '负': ['1-2', '1-3', '2-3'],
    }


def test_catalog_counts_are_twelve_and_ten(v3_stub: Any) -> None:
    """12 项 / 10 项这两个数在段里对得上（目录项数列逐行核对）。"""
    text = _text(_lines())
    short_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|市短|')]
    hot_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|市热|')]
    assert [len(SMA.SHORT_MATRIX[d]) for d in ('胜', '平', '负')] == [
        int(ln.strip().strip('|').split('|')[2]) for ln in short_rows
    ]
    assert [len(SMA.HOT_MATRIX[d]) for d in ('胜', '平', '负')] == [
        int(ln.strip().strip('|').split('|')[2]) for ln in hot_rows
    ]
    assert sum(len(v) for v in SMA.SHORT_MATRIX.values()) == 12
    assert sum(len(v) for v in SMA.HOT_MATRIX.values()) == 10


# --------------------------------------------------------------------------- #
# 3. 同向之和不是恒定三元组（≥200 场 sweep）
# --------------------------------------------------------------------------- #
def _sum_triple(text: str) -> tuple[int, int, int] | None:
    """从「同向之和：胜N、平N、负N」一行里取三元组。"""
    match = re.search(r'同向之和：胜(\d+)、平(\d+)、负(\d+)', text)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def test_sums_are_derived_from_the_match_matrix_not_from_static_counts(v3_stub: Any) -> None:
    """同向之和逐项等于**本场** `split_hot_short` 两侧计数之和（不是静态常量相加）。

    这条是「9/4/9 已删」的可执行证明：数值来源是本场两条分组，不是两张固定矩阵。
    """
    for profile, drops in (
        ('mixed', ()), ('mixed', ('3-1',)), ('short_many', ('0-1', '0-2')),
        ('hot_many', ('0-0',)),
    ):
        pack = _pack(profile, drop=drops)
        rows = DA._raw_odds_rows(pack)
        parts = DA.split_hot_short([r for r in rows if isinstance(r, dict)])
        expected = tuple(
            len([r for r in parts['short'] if r['wdl'] == d])
            + len([r for r in parts['hot'] if r['wdl'] == d])
            for d in ('胜', '平', '负')
        )
        assert _sum_triple(_text(_lines(pack))) == expected, (profile, drops, expected)


def test_sums_follow_the_real_sweep_grid_and_never_claim_22_priced() -> None:
    """真实 1000 组网格的「有价项数」只有七档，**没有 22 档**。

    实测（`scripts/sweep_1000_regression.py` 的 `_pick` + `_pack`，1000 组）：

        有价项数分布: {9: 35, 15: 108, 16: 35, 19: 108, 20: 36, 28: 107, 31: 571}

    因此：
    * **`(9,4,9)` 不是观测结果**——`22` 这一档根本不存在，9/4/9 只能作为
      「静态目录若恰好 22 格有价，按方向就是 9/4/9」的**推演**，不得写成常态；
    * 571 组 31 项有价里，**500 组是 `(13,5,13)`、71 组是 `(0,0,0)`**——那 71 组
      是全 edge 的零信息场次（市均等于竞彩、逐项差全零），恒等式只在
      **有信息子集**上成立，不是无条件成立；
    * 那 71 组与「零信息不该给方向」是**同一批场次**：它们必须走未定 + degraded。
    """
    import collections
    import contextlib
    import io

    sys.path.insert(0, str(ROOT / 'scripts'))
    import sweep_1000_regression as SW

    analyzer = SW.DSA
    priced = collections.Counter()
    by_priced: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)

    for index in range(1000):
        case = SW._pick(index)
        with contextlib.redirect_stdout(io.StringIO()):
            pack = SW._pack(case)
        rows = analyzer._raw_odds_rows(pack)
        parts = analyzer.split_hot_short([r for r in rows if isinstance(r, dict)])
        priced_n = len([r for r in rows
                        if r['market'] is not None and r['jc'] is not None])
        triple = tuple(
            len([r for r in parts['short'] if r['wdl'] == d])
            + len([r for r in parts['hot'] if r['wdl'] == d])
            for d in ('胜', '平', '负')
        )
        priced[priced_n] += 1
        by_priced[priced_n][triple] += 1

    assert dict(sorted(priced.items())) == {
        9: 35, 15: 108, 16: 35, 19: 108, 20: 36, 28: 107, 31: 571,
    }, dict(sorted(priced.items()))
    assert 22 not in priced, '22 档不存在——9/4/9 不是本网格的观测结果'

    full = by_priced[31]
    assert dict(full) == {(13, 5, 13): 500, (0, 0, 0): 71}, dict(full)
    assert full[(0, 0, 0)] == 71, '71 组全 edge 零信息场次'


def test_zero_information_matches_are_the_all_edge_ones(v3_stub: Any) -> None:
    """31 项有价但全 edge → 零信息场次 → 必须未定 + degraded（与那 71 组同一批）。

    这是 `(0,0,0)` 与「零信息不该给方向」的直接联系：`split_hot_short` 把 31 项
    全判进 edge，市短市热都是空，`facts['missing']` 因此非空，整段走未定分支。
    """
    text = _text(_lines(_pack('mixed', all_equal=True)))
    assert ' 未定：' in text
    assert '同向之和：未定' in text
    assert '反推矩阵：未定' in text


def test_static_constant_sum_is_an_inference_not_an_observation() -> None:
    """`(9,4,9)` 只能作为「两个固定矩阵常量相加」的**推演**，不许写成常态观测。"""
    static_sum = tuple(
        len(SMA.SHORT_MATRIX[d]) + len(SMA.HOT_MATRIX[d]) for d in ('胜', '平', '负')
    )
    assert static_sum == (9, 4, 9)
    # 22 = 12 + 10 是两张常量矩阵的项数之和，与任何一场的报价无关。
    assert sum(len(v) for v in SMA.SHORT_MATRIX.values()) == 12
    assert sum(len(v) for v in SMA.HOT_MATRIX.values()) == 10
    # 真实网格里没有 22 项有价这一档（上一条已验证），所以 9/4/9 不可能由观测得到。
    # 渲染层里 9/4/9 只许出现在「不读它」这类否定说明里，不许作为任何取值/常量。
    source = (ROOT / 'score_discrimination_report.py').read_text(encoding='utf-8')
    for pattern in ('(9, 4, 9)', '9, 4, 9', 'STATIC_DIRECTION_SUMS'):
        assert pattern not in source, f'渲染层把 9/4/9 写成了口径：{pattern}'


def test_rule_two_agreement_is_an_internal_consistency_metric() -> None:
    """规则二的「判别力」表述必须是**一致率**，不能写成准确率。

    ## 这两个数的来源与边界（不许当成这里的实测）

    47.02%（规则二判向与 v3 输出一致的比例）与 60.56%（「一律判负」基线）
    由用户 2026-12-10 给出。**本仓库目前复现不了**：它们要 v3 真模块的输出，
    而 `score_direction_v3` 还没落地。所以这条只能当**措辞守卫**，不能当实测。

    label 用的是 v3 自己的输出、不是真实赛果，所以它只说明**规则二与 v3 判向的
    一致程度**——内部自洽性指标，不能推成对真实赛果的判别力。
    """
    rule_two_agreement = 0.4702  # 用户给定，待 v3 落地后由实测替换
    always_loss_baseline = 0.6056  # 同上
    assert rule_two_agreement < always_loss_baseline, (
        '规则二与 v3 的一致率低于「一律判负」的基线——它单独用没有价值'
    )
    # 措辞守卫：这一段结论只许说「一致率 / 一致程度」，不许说「准确率」
    source = (ROOT / 'score_discrimination_report.py').read_text(encoding='utf-8')
    for banned in ('规则二准确率', '规则二命中率'):
        assert banned not in source, f'措辞违规：{banned}'


def test_all_equal_table_renders_undetermined(v3_stub: Any) -> None:
    """全表同价（31 项全进边界）：两侧皆空 → 整段「未定」，不当成 0 项判别。

    `all_equal` 是 31 表的合法形状之一（`sweep_1000_regression` 的
    TABLE_SHAPES 里就有它）：市均与竞彩逐项同价，去水差恰为 0，两边都不算。
    """
    text = _text(_lines(_pack('mixed', all_equal=True)))
    assert ' 未定：' in text
    assert '同向之和：未定' in text
    assert '反推矩阵：未定' in text


def test_structure_label_reads_v3_profile_and_computes_nothing(v3_stub: Any) -> None:
    """结构判定**只做词面映射**，不自己再比一遍阈值。

    v3 的 `_build_direction_profile` 把「偏离度低于/高于均值」写进
    `direction_profile`；渲染层照抄这个标签，不重算。所以这里钉两件事：

    1. 传 v3 原文那三种措辞 → 得到三种中文标签；
    2. 替身的 `direction_profile` 不含这些措辞（它是替身，不是 v3）→ 报告里
       该格必须写「未定（v3 未给出该方向的结构标签）」，而不是自己猜一个。
       这正好反证「渲染层没有第二套判别逻辑」。
    """
    low = '市短项数占优、偏离度低于均值(定价相对稳健)｜短8/热5(和13)｜均差-3.95,偏离度5.75'
    high = '折让、偏离度高于均值(折让/分歧更强)｜短0/热13(和13)｜均差-9.00,偏离度9.00'
    even = '市短市热项数持平、偏离度居中｜短5/热5(和10)｜均差-1.00,偏离度1.00'
    assert SDR._structure_label(low, 5.75) == '偏离小、结构稳'
    assert SDR._structure_label(high, 9.00) == '折让/偏离大、结构分化'
    assert SDR._structure_label(even, 1.00) == '偏离居中、结构中性'
    assert SDR._structure_label('替身标签｜短8/热5(和13)', 5.75).startswith('未定')
    assert SDR._structure_label(None, None).startswith('未定')

    text = _text(_lines(actual='2-1'))
    assert '未定（v3 未给出该方向的结构标签）' in text, (
        '替身不给 v3 措辞时，该格必须写未定而不是自己猜——这反证渲染层没有第二套逻辑'
    )


def test_language_rule_one_line_discloses_the_basis() -> None:
    """规则一的口径行写明结构判定读的是 v3 的 direction_profile。"""
    lines = SDR._rule_one_lines(
        {'胜': {'short_count': 1, 'hot_count': 1},
         '平': {'short_count': 1, 'hot_count': 1},
         '负': {'short_count': 1, 'hot_count': 1}},
        {'胜': {'signed_diff': -1.0, 'deviation': 1.0},
         '平': {'signed_diff': -1.0, 'deviation': 1.0},
         '负': {'signed_diff': -1.0, 'deviation': 1.0}},
    )
    joined = '\n'.join(lines)
    assert 'direction_profile' in joined
    assert 'Δ=市均−竞彩' in joined


def test_draw_split_is_not_started_when_direction_is_not_draw(v3_stub: Any) -> None:
    """方向非平时，分流结论写「不启动（方向=X）」，不写成缺数据。

    `short_many` 形状的胜负偏离度不接近，替身不会给 `draw_balance_hint=True`，
    于是方向落在胜/负；这时平局分流本来就不该启动。
    """
    text = _text(_lines(_pack('short_many'), actual='2-1'))
    assert '不启动（本场方向=' in text
    assert '平局分流只在方向=平时启动' in text


def test_static_constant_sum_is_distinguishable_from_the_match_arithmetic(
    v3_stub: Any,
) -> None:
    """静态常量口径 vs 本场算术：同值不同源，必须能分辨。

    ## 两个口径的真实关系（照实，不修饰）

    **静态常量口径**：把两张固定矩阵常量相加（`SHORT_MATRIX` 12 + `HOT_MATRIX` 10
    = 22 项）得到 9/4/9，与任何一场的报价无关。它只是一个**推演值**——
    「若恰好 22 格有价，按方向就是 9/4/9」。

    **本场口径**：`同向之和(d) = 该方向有价项数 = 目录项数(d) − 缺赔与同价项数(d)`。

    ## 关键事实：真实网格里没有 22 项有价这一档

    `scripts/sweep_1000_regression.py` 的 1000 组实测有价项数只有七档
    （见 `test_sums_follow_the_real_sweep_grid_and_never_claim_22_priced`）：

        9×35  15×108  16×35  19×108  20×36  28×107  31×571

    **22 不在其中。** 所以 9/4/9 **不是任何一批真实观测的结果**，任何报告措辞都
    不得把它写成「常态」或「观测值」。

    本文件里 `_pack()` 默认略过 9 个目录缺赔格，那是**测试夹具自己造的形状**，
    用它验证「22 项有价时算术给 9/4/9」是合法的推演校验，但它**不是**真实网格
    的一档，也不能反过来支撑「9/4/9 是常态」这种说法。

    判据只能是：数值逐项等于本场 `split_hot_short` 两侧计数之和（见上一条），
    缺项分布一变三元组就跟着变。
    """
    static_sum = tuple(
        len(SMA.SHORT_MATRIX[d]) + len(SMA.HOT_MATRIX[d]) for d in ('胜', '平', '负')
    )
    assert static_sum == (9, 4, 9), '两张常量矩阵相加确实是 9/4/9（推演值）'

    full = _sum_triple(_text(_lines(_pack('mixed', price_tail=True))))
    assert full == (13, 5, 13), f'满 31 项有价应为目录算术 13/5/13，实得 {full}'
    assert full != static_sum

    # 夹具形状：22 项有价（9 个目录缺赔格无报价）→ 算术给 9/4/9。
    # 这是**推演校验**，不是观测：真实网格无此档（上一条已断言）。
    fixture_22 = _sum_triple(_text(_lines(_pack('mixed'))))
    assert fixture_22 == (9, 4, 9), (
        f'夹具 22 项有价时算术应给 9/4/9，实得 {fixture_22}；'
        '判别依据是「逐项等于本场分桶」而不是数值本身'
    )
    assert fixture_22 == static_sum, '同值不同源：数值相同，来源不同'


def test_compare_is_never_called_with_the_static_defaults() -> None:
    """生产路径不把静态常量表传给计数函数（`rg` 可查的接线事实）。"""
    source = (ROOT / 'score_discrimination_report.py').read_text(encoding='utf-8')
    assert 'SHORT_SCORES' not in source, '渲染层不得自带第二份常量表'
    assert 'HOT_SCORES' not in source
    # 传进 identify_direction_and_matrix 的是本场分组
    assert 'short_matrix=facts[' in source
    assert 'hot_matrix=facts[' in source


def test_same_sums_can_hide_different_short_hot_split(v3_stub: Any) -> None:
    """同一三元组下 `short_count`/`hot_count` 可以完全不同——判别力在分布里。

    001 与 007 的实测（`tests/battle_fixtures.py`）：两者三元组都是 (13, 5, 13)，
    但胜向短/热分别是 8/5 与 2/11。规则二单独看只能定「方向」，两侧分化要看
    规则一与短热分布。
    """
    packs = {
        'hot_many': _pack('hot_many'),
        'short_many': _pack('short_many'),
    }
    splits = {}
    for name, pack in packs.items():
        rows = DA._raw_odds_rows(pack)
        parts = DA.split_hot_short([r for r in rows if isinstance(r, dict)])
        splits[name] = tuple(
            (len([r for r in parts['short'] if r['wdl'] == d]),
             len([r for r in parts['hot'] if r['wdl'] == d]))
            for d in ('胜', '平', '负')
        )
    assert splits['hot_many'] != splits['short_many'], splits
    same = _sum_triple(_text(_lines(packs['hot_many']))) == _sum_triple(
        _text(_lines(packs['short_many'])))
    assert same, '两个形状的合计相同（这是算术恒等式），差异体现在短/热分布上'


def test_two_real_fixtures_give_different_sums(v3_stub: Any) -> None:
    """两场缺项分布不同的比赛，同向之和必须不同（贴实测对照用）。"""
    a = _sum_triple(_text(_lines(_pack('hot_many'))))
    b = _sum_triple(_text(_lines(_pack('short_many', drop=('0-1', '0-2', '0-3')))))
    assert a and b and a != b, f'{a} vs {b}'


def test_battle_fixtures_are_fully_priced_and_thus_thirteen_five_thirteen(v3_stub: Any) -> None:
    """真实十场夹具 31 项全有价 → 三元组恒为 (13, 5, 13)（照实记录，不修饰）。"""
    import battle_fixtures as fixtures

    triples = set()
    for item in fixtures.build_all(pipe):
        rows = DA._raw_odds_rows(item['pack'])
        parts = DA.split_hot_short([r for r in rows if isinstance(r, dict)])
        triples.add(tuple(
            len([r for r in parts['short'] if r['wdl'] == d])
            + len([r for r in parts['hot'] if r['wdl'] == d])
            for d in ('胜', '平', '负')
        ))
    assert triples == {(13, 5, 13)}, f'十场实测 {triples}'
    assert (9, 4, 9) not in triples


# --------------------------------------------------------------------------- #
# 4. 等宽对齐
# --------------------------------------------------------------------------- #
def test_every_grid_block_is_display_width_aligned(v3_stub: Any) -> None:
    """每个网格块：每行显示宽度相等，且 `|` 落在同一显示列。"""
    text = _text(_lines(actual='2-1'))
    blocks = _grid_rows(text)
    assert blocks, f'一段网格都没有\n{text}'
    for block in blocks:
        widths = {_width(line) for line in block}
        assert len(widths) == 1, f'行宽不一致 {sorted(widths)}\n' + '\n'.join(block)
        bounds = {
            tuple(idx for idx, ch in enumerate(''.join(
                '.' if _width(line[:i]) != i else '|' for i in range(len(line))
            )) if ch == '|')
            for line in block
        }
        del bounds  # 逐字符索引在 CJK 上不可靠，改用下面的显示列判据
        positions = set()
        for line in block:
            columns = []
            acc = 0
            for ch in line:
                if ch == '|':
                    columns.append(acc)
                acc += _width(ch)
            positions.add(tuple(columns))
        assert len(positions) == 1, f'竖线列不一致 {positions}\n' + '\n'.join(block)


def test_alignment_guard_has_teeth() -> None:
    """对齐断言本身有牙：故意造一张歪表必须被判红。"""
    good = ['|甲 |乙 |', '| 1 | 2 |']
    bad = ['|甲 |乙 |', '| 1 | 22 |']
    assert len({_width(line) for line in good}) == 1
    assert len({_width(line) for line in bad}) != 1


# --------------------------------------------------------------------------- #
# 5. 缺赔 / 零有价 → 未定 + degraded + missing
# --------------------------------------------------------------------------- #
def _empty_pack() -> dict[str, Any]:
    """31 表一行报价都没有（`split_hot_short` 全落 missing）。"""
    return {'rows': [{'score': s, 'market_odds_raw': None, 'jc_odds_raw': None}
                     for s in pipe.JCZQ_ALL_OPTIONS]}


def test_zero_priced_match_renders_undetermined_without_crashing(v3_stub: Any) -> None:
    """零有价场次：不崩、不猜、给出「未定」与 `missing`，且不回落到 9/4/9。"""
    lines = SDR.format_match_discrimination_tg_lines(
        _empty_pack(), home='甲队', away='乙队', match_id='9002',
        lam_home=None, lam_away=None,
    )
    text = _text(lines)
    assert '未定' in text
    assert '同向之和：胜9' not in text
    assert '9、平4、负9' not in text
    assert ' 未定：' in text
    # 未定必须点名缺了什么
    assert '缺件' in text or '缺本场' in text or '分组' in text


def test_missing_metrics_are_named_individually() -> None:
    """`direction_metrics` 缺价时逐项点名，不补默认值。"""
    rows = [
        {'score': '1-0', 'wdl': '胜', 'market': 7.0, 'jc': 6.5},
        {'score': '0-0', 'wdl': '平', 'market': None, 'jc': 8.0},
        {'score': '0-1', 'wdl': '负', 'market': 8.0, 'jc': 1.0},
    ]
    info = SDR.direction_metrics(rows)
    assert '胜' in info['metrics']
    assert '平.signed_diff' in info['missing']
    assert '负.signed_diff' in info['missing'], 'jc<=1 是零有价，必须按缺失处理'
    assert info['priced'] == {'胜': 1, '平': 0, '负': 0}


def test_non_finite_and_negative_deviation_are_missing() -> None:
    """NaN / inf / 负偏离度一律按缺失处理。"""
    rows = [{'score': '1-0', 'wdl': '胜', 'market': float('nan'), 'jc': 6.5}]
    info = SDR.direction_metrics(rows)
    assert '胜.signed_diff' in info['missing']
    assert info['metrics'] == {}


# --------------------------------------------------------------------------- #
# 6. 缺 `score_direction_v3` → 明确错误，不静默降级
# --------------------------------------------------------------------------- #
def test_missing_v3_module_raises_explicit_error() -> None:
    """`_load_v3` 在缺模块时抛带缺件清单的错误（不是返回空/默认）。"""
    saved = sys.modules.pop('score_direction_v3', None)
    try:
        with pytest.raises(SDR.ScoreDirectionV3Unavailable) as excinfo:
            SDR._load_v3()
        assert 'score_direction_v3' in str(excinfo.value)
    finally:
        if saved is not None:
            sys.modules['score_direction_v3'] = saved


def test_missing_v3_turns_section_into_named_undetermined(v3_absent: None) -> None:
    """生产路径缺模块：段仍在、写「未定」并点名缺件，不崩、不发假结论。"""
    lines = SDR.format_match_discrimination_tg_lines(
        _pack(), home='甲队', away='乙队', match_id='9003',
        lam_home=1.4, lam_away=1.1,
    )
    text = _text(lines)
    assert SDR.SECTION_HEAD in text
    assert 'score_direction_v3' in text
    assert '未定' in text
    # 六件事的骨架仍在（缺的是数值，不是整段）
    assert '同向数量和' in text
    assert '规则二：未定' in text
    assert '反推矩阵：未定' in text


def test_v3_failure_does_not_break_the_tg_assembly(v3_absent: None) -> None:
    """缺模块时装配函数照样出整份报告：这一段不打断其它段。"""
    sections = DA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-12-20 21:30',
        theo_mkt_31_tg_lines=DA.format_theo_mkt_31_tg_lines(
            _pack(), home='甲队', away='乙队'),
        ds_payload={'theo_mkt_31_pack': _pack(), 'home': '甲队', 'away': '乙队'},
        desc_lines=[DA.JUDGMENT_SHELL_MARKER, '  正文一段。'],
        home='甲队', away='乙队',
    )
    text = '\n'.join(sections)
    assert SDR.SECTION_HEAD in text
    assert DA.JUDGMENT_SHELL_MARKER in text
    assert '市短比分矩阵' in text


# --------------------------------------------------------------------------- #
# 7. 禁止先定方向再倒推比分
# --------------------------------------------------------------------------- #
def test_landed_score_belongs_to_the_judged_matrix_group(v3_stub: Any) -> None:
    """落比分只能在已判矩阵的**同方向**组内取，不许跨矩阵/跨方向。"""
    pack = _pack('short_many')
    facts = SDR.match_facts(pack, lam_home=1.4, lam_away=1.1)
    empty: list[str] = []
    for matrix, groups in (('市短', facts['short_by_dir']), ('市热', facts['hot_by_dir'])):
        for direction in ('胜', '平', '负'):
            landed = SDR._land_score(direction, matrix, facts, empty)
            for score in landed['scores']:
                if direction == '平':
                    continue
                assert score in set(groups[direction]), (
                    f'{matrix}·{direction} 落了组外比分 {score}'
                )


def test_landed_score_never_comes_from_the_other_matrix(v3_stub: Any) -> None:
    """市短组为空时不许改用市热组补齐——那会给出第二个「本场归属」。"""
    facts = {
        'rows': [], 'parts': {'short': [], 'hot': [], 'edge': [], 'missing': []},
        'short_by_dir': {'胜': [], '平': [], '负': []},
        'hot_by_dir': {'胜': [], '平': [], '负': []},
    }
    landed = SDR._land_score('胜', '市短', facts, [])
    assert landed['scores'] == []
    assert '无本场项' in landed['basis']


def test_landed_score_uses_multiple_keys_not_only_lowest_odds(v3_stub: Any) -> None:
    """定序依据写清是多键（Δ 一致度 → 市均占比 → 展示序），不是单一赔率键。"""
    pack = _pack('short_many')
    facts = SDR.match_facts(pack, lam_home=1.4, lam_away=1.1)
    landed = SDR._land_score('负', '市短', facts, [])
    assert 'Δ 方向一致度' in landed['basis']


# --------------------------------------------------------------------------- #
# 8. 平局不缩点
# --------------------------------------------------------------------------- #
def test_draw_pool_is_a_pair_not_a_single_score(v3_stub: Any) -> None:
    """`draw_sub_pool` 是二元组（低平或高平），不许缩成 0-0/1-1 单点。"""
    seen: set[tuple[str, ...]] = set()
    for profile in ('mixed', 'hot_many', 'short_many', 'draw_heavy'):
        pack = _pack(profile)
        for lam in ((0.4, 0.4), (1.45, 1.1), (3.0, 3.0)):
            res = v3_stub.identify_direction_and_matrix(
                dir_metrics=SDR.match_facts(pack)['metrics'],
                short_matrix=SDR.match_facts(pack)['short_by_dir'],
                hot_matrix=SDR.match_facts(pack)['hot_by_dir'],
                draw_balance_hint=True,
                high_scoring_hint=SDR.high_scoring_hint(*lam),
            )
            pool = res.draw_sub_pool or []
            assert len(pool) == 2, pool
            assert set(pool) in ({'0-0', '1-1'}, {'2-2', '3-3'})
            seen.add(tuple(sorted(pool)))
    assert len(seen) >= 1


def test_high_scoring_hint_flips_the_draw_pool(v3_stub: Any) -> None:
    """高进攻提示会改变平局分流结果（低平 ↔ 高平），不是写死的布尔。"""
    pack = _pack('short_many')
    facts = SDR.match_facts(pack)
    assert facts['metrics']['平']['signed_diff'] <= 0, '本夹具的平向必须是折让（signed_diff<=0）'
    common = {
        'dir_metrics': facts['metrics'],
        'short_matrix': facts['short_by_dir'],
        'hot_matrix': facts['hot_by_dir'],
        'draw_balance_hint': True,
    }
    low = v3_stub.identify_direction_and_matrix(**common, high_scoring_hint=False)
    high = v3_stub.identify_direction_and_matrix(**common, high_scoring_hint=True)
    assert low.predicted_direction == high.predicted_direction == '平'
    assert set(low.draw_sub_pool or []) == {'0-0', '1-1'}
    assert set(high.draw_sub_pool or []) == {'2-2', '3-3'}


def test_hints_are_derived_not_hardcoded() -> None:
    """两个 hint 由本场数据导出：不同输入给出不同取值。"""
    assert SDR.high_scoring_hint(1.45, 1.10) is False
    assert SDR.high_scoring_hint(2.0, 1.4) is True
    assert SDR.high_scoring_hint(None, 1.4) is False

    calm = {'胜': {'signed_diff': -1.0, 'deviation': 1.0},
            '平': {'signed_diff': -1.0, 'deviation': 1.0},
            '负': {'signed_diff': -1.0, 'deviation': 5.0}}
    assert SDR.draw_balance_hint(calm) is False
    calm['负'] = {'signed_diff': -1.0, 'deviation': 1.2}
    assert SDR.draw_balance_hint(calm) is True
    assert SDR.draw_balance_hint({}) is False


# --------------------------------------------------------------------------- #
# 9. 三处报告面都接进来了
# --------------------------------------------------------------------------- #
def test_deepseek_report_section_is_assembled(v3_stub: Any) -> None:
    """① DeepSeek 数据分析研判报告：装配结果里有这一段，且段名已登记。"""
    sections = DA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-12-20 21:30',
        theo_mkt_31_tg_lines=DA.format_theo_mkt_31_tg_lines(
            _pack(), home='甲队', away='乙队'),
        ds_payload={'theo_mkt_31_pack': _pack(), 'home': '甲队', 'away': '乙队'},
        desc_lines=[DA.JUDGMENT_SHELL_MARKER, '  正文一段。'],
        home='甲队', away='乙队',
    )
    text = '\n'.join(sections)
    assert SDR.SECTION_HEAD in text
    assert SDR.SECTION_NAME in DA.REGISTERED_TG_SECTIONS
    assert SDR.SECTION_NAME not in DA.REQUIRED_TG_SECTIONS, (
        '依赖外部模块的段不能进必备清单：缺 v3 时会把正常报告判成残缺'
    )


def test_ml_report_carries_the_section(v3_stub: Any) -> None:
    """② 机器学习报告：`format_matrix_learning_tg_lines` 末尾带这一段。"""
    info = {
        'actual_score': '1-1', 'predicted_score': '1-0', 'second_score': '0-1',
        'theo_mkt_31_pack': _pack(), 'match': '甲队 vs 乙队',
        'lam_h': 1.45, 'lam_a': 1.10,
    }
    body = '\n'.join(DA.format_matrix_learning_tg_lines(info, '1-1'))
    assert SDR.SECTION_HEAD in body
    assert '学习改进意见' in body
    assert '本场命中项' in body


def test_review_report_carries_the_section(v3_stub: Any) -> None:
    """②' 复盘报告的逐场归属之后追加逐场拆解（同一个渲染入口）。"""
    info = {
        'actual_score': '2-1', 'match': '甲队 vs 乙队',
        'theo_mkt_31_pack': _pack(), 'lam_h': 1.2, 'lam_a': 2.0,
    }
    lines = DA.format_discrimination_lines_for_info(info, '2-1')
    text = '\n'.join(lines)
    assert SDR.SECTION_HEAD in text
    assert '最终归属比分' in text


def test_review_entry_point_is_wired_into_post_match_review() -> None:
    """复盘出口的源码里确实调用了逐场拆解（不是只加了个函数没人用）。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert 'format_discrimination_lines_for_info' in source
    assert '逐场拆解' in source


# --------------------------------------------------------------------------- #
# 10. 一个比分一个归属 + 四项读数并列
# --------------------------------------------------------------------------- #
def test_final_block_reports_four_independent_readings(v3_stub: Any) -> None:
    """方向判定 / 矩阵覆盖率 / 全列命中率 / 比分精确命中率四项并列出现。"""
    text = _text(_lines(actual='1-1'))
    for token in ('方向判定', '矩阵覆盖率', '全列命中率', '比分精确命中率'):
        assert token in text, f'缺读数 {token}'
    assert '静态基线层名' in text


def test_static_layer_name_is_explicit(v3_stub: Any) -> None:
    """静态类型必须标层名（市短 / 市热），不许只写「偏热/偏冷」。"""
    text = _text(_lines(actual='2-1'))
    match = re.search(r'\|\s*静态基线层名\s*\|([^|]+)\|', text)
    assert match, text
    value = match.group(1).strip()
    assert '市短' in value or '市热' in value or value == '未定', value


def test_actual_score_never_yields_two_owners(v3_stub: Any) -> None:
    """同一比分只出现一次「最终归属」，`draw_pool` 之外不并列第二归属。"""
    text = _text(_lines(actual='1-1'))
    assert text.count('最终归属比分') == 1


# --------------------------------------------------------------------------- #
# 11. 报告面不含禁词、全中文
# --------------------------------------------------------------------------- #
BANNED = ('首选', '次选', '双选', '强推', '推荐')


def test_section_has_no_banned_wording(v3_stub: Any) -> None:
    """这一段自身不许出现禁词（`首选/次选` 等）。"""
    text = _text(_lines(actual='1-1'))
    hits = [word for word in BANNED if word in text]
    assert not hits, f'禁词 {hits}'


def test_section_has_no_english_sentences(v3_stub: Any) -> None:
    """不许夹英文句子/小标题：连续三个以上拉丁词即算违规。"""
    text = _text(_lines(actual='1-1'))
    for line in text.splitlines():
        latin_runs = re.findall(r'[A-Za-z]{3,}(?:\s+[A-Za-z]{3,}){2,}', line)
        assert not latin_runs, f'英文短语 {latin_runs} in {line!r}'


# --------------------------------------------------------------------------- #
# 12. 平局专项的连续数学：14 个量逐场给全（规范 §E）
# --------------------------------------------------------------------------- #
class _FakeDrawResult:
    """带 `draw_protection` 的结果对象：只用于验证**渲染**，不实现任何数学。

    数值都是任取的有限数，只为让 14 个量都走「有值」分支；它们**不代表**
    任何判别口径，也不参与本文件的任何结论。
    """

    def __init__(self, *, direction: str = '平', matrix: str = '市热',
                 p_hot: float = 0.63, drop: tuple[str, ...] = (),
                 params: bool = True) -> None:
        values: dict[str, Any] = {
            'N_draw': 5.0, 'N_non_draw_mean': 13.0, 'C_draw': 1.2371,
            'delta_wl': 0.4123, 'W_balance': 0.9142,
            'S_draw_raw': 5.0, 'B_draw': 0.2183, 'S_draw_prot': 8.4461,
            'S_win': 8.1012, 'S_loss': 7.6890,
            'G_attack': 0.2718, 'delta_M_draw': -1.0,
            'P_hot_draw': p_hot, 'P_short_draw': round(1.0 - p_hot, 4),
        }
        for key in drop:
            values.pop(key, None)
        self.draw_protection = {
            'values': values,
            'params': ({'alpha': 0.35, 'tau': 0.8, 'beta': 1.2,
                        'gamma1': 1.1, 'gamma2': 0.9} if params else {}),
        }
        self.predicted_direction = direction
        self.likely_matrix = matrix
        self.direction_reason = '测试夹具：方向由外部给定'
        self.matrix_reason = '测试夹具：矩阵由外部给定'
        self.draw_sub_pool = ['2-2', '3-3'] if direction == '平' else []
        self.direction_assessments = {}
        self.matrix_comparison = {
            d: {'short_count': 1, 'hot_count': 1, 'combined_sum': 2,
                'short_minus_hot': 0, 'hot_minus_short': 0}
            for d in ('胜', '平', '负')
        }


def _protection_block(pack: dict[str, Any], res: Any, *, actual: str = '') -> str:
    """只取平局专项那三张表（渲染层入口，不经过 v3）。"""
    protection = SDR._draw_protection(res)
    facts = SDR.match_facts(pack)
    return '\n'.join(SDR._draw_lines(
        facts, protection, actual, str(getattr(res, 'predicted_direction', '') or ''),
    ))


def test_draw_protection_renders_all_fourteen_quantities() -> None:
    """规范 §E 的 14 个量逐个出现，缺一项即 FAIL。"""
    text = _protection_block(_pack(), _FakeDrawResult())
    missing = [
        label for _key, label in SDR.DRAW_PROTECTION_FIELDS if label not in text
    ]
    assert not missing, f'缺量 {missing}\n{text}'
    assert len(SDR.DRAW_PROTECTION_FIELDS) == 14, '规范 §E 是 14 个量'


def test_draw_protection_values_are_rounded_to_four_places() -> None:
    """数值一律 `round(...,4)` 原样输出，不做二次美化。"""
    text = _protection_block(_pack(), _FakeDrawResult())
    for expected in ('1.2371', '0.4123', '0.9142', '8.4461', '8.1012', '7.6890',
                     '0.2718', '0.6300', '0.3700'):
        assert expected in text, f'缺 {expected}\n{text}'


def test_draw_split_is_two_tables_with_distinct_purposes() -> None:
    """保护量与分流量是**两张表**，各含自己的量与单位列（一表一目的）。"""
    protection = SDR._draw_protection(_FakeDrawResult())
    prot_rows = SDR._protection_rows(protection)
    split_lines = SDR._draw_split_table(protection, '平')
    prot_labels = [row[0] for row in prot_rows]
    assert 'N_draw（平局有效具体比分数）' in prot_labels
    assert 'S_draw,prot（受保护得分）' in prot_labels
    assert 'S_win（竞争方向·胜 得分）' in prot_labels
    assert 'S_loss（竞争方向·负 得分）' in prot_labels
    split_text = '\n'.join(split_lines)
    for label in ('G_attack（进球/对攻倾向指数）', 'ΔM_draw（平向 hot−short 差）',
                  'P_hot｜draw（倾市热高平概率）', 'P_short｜draw（倾市短低平概率）',
                  '分流结论'):
        assert label in split_text, f'分流量缺 {label}'
    # 两张表互不重复：保护量里不出现分流量，反之亦然
    for label in ('G_attack（进球/对攻倾向指数）', 'P_hot｜draw（倾市热高平概率）'):
        assert label not in '\n'.join('|'.join(r) for r in prot_rows)


def test_both_draw_tables_are_display_width_aligned() -> None:
    """两张表都等宽：每行显示宽度相等、`|` 逐行同列。"""
    protection = SDR._draw_protection(_FakeDrawResult())
    blocks = [
        SDR._grid(['量', '取值', '单位'], SDR._protection_rows(protection),
                  ['left', 'right', 'left']),
        SDR._draw_split_table(protection, '平'),
    ]
    for block in blocks:
        widths = {_width(line) for line in block}
        assert len(widths) == 1, f'行宽不一致 {sorted(widths)}\n' + '\n'.join(block)
        positions = set()
        for line in block:
            acc = 0
            columns = []
            for ch in line:
                if ch == '|':
                    columns.append(acc)
                acc += _width(ch)
            positions.add(tuple(columns))
        assert len(positions) == 1, f'竖线列不一致 {positions}\n' + '\n'.join(block)


def test_missing_quantity_renders_undetermined_and_is_named() -> None:
    """规范 §A：任何量缺失都写「未定」并点名，不补 0。"""
    protected = SDR._draw_protection(_FakeDrawResult(drop=('C_draw', 'S_draw_prot')))
    assert 'C_draw（稀疏度补偿系数）' in protected['missing']
    assert 'S_draw,prot（受保护得分）' in protected['missing']
    text = _protection_block(_pack(), _FakeDrawResult(drop=('C_draw', 'S_draw_prot')))
    assert '1.2371' not in text, '缺量不得回落到任何数值'
    assert text.count('未定') >= 2


def test_missing_competition_scores_make_the_overtake_undetermined() -> None:
    """竞争方向得分缺失 → 反超判定写未定，不假装比过。"""
    text = _protection_block(_pack(), _FakeDrawResult(drop=('S_win', 'S_loss')))
    assert '反超判定：未定' in text


def test_overtake_verdict_states_the_numeric_relation() -> None:
    """反超判定只陈述数值关系，不改方向。"""
    verdict = SDR._overtake_verdict('平', 8.4461, 8.1012, 7.6890)
    assert '高于' in verdict and '胜=8.1012' in verdict and '本场方向=平' in verdict
    verdict_low = SDR._overtake_verdict('胜', 1.0, 8.1012, 7.6890)
    assert '低于' in verdict_low


def test_split_threshold_follows_the_spec_boundary() -> None:
    """`P_hot|draw ≥ 0.5` 取市热高平，`< 0.5` 取市短低平（规范阈值，不是本模块自定）。"""
    hot = SDR._draw_protection(_FakeDrawResult(p_hot=0.5))
    assert hot['split']['label'] == '市热高平', '0.5 必须落到高平一侧（≥）'
    assert hot['split']['pool'] == ['2-2', '3-3']

    short = SDR._draw_protection(_FakeDrawResult(p_hot=0.4999))
    assert short['split']['label'] == '市短低平'
    assert short['split']['pool'] == ['0-0', '1-1']


def test_probability_and_module_pool_disagreement_is_disclosed() -> None:
    """概率结论与模块 `draw_sub_pool` 冲突时，按概率出结论并**点名冲突**。"""

    class _Conflict(_FakeDrawResult):
        def __init__(self) -> None:
            super().__init__(p_hot=0.1)
            self.draw_sub_pool = ['2-2', '3-3']

    protection = SDR._draw_protection(_Conflict())
    assert protection['split']['label'] == '市短低平'
    assert '不一致' in protection['split_basis']


def test_params_are_echoed_from_the_module_never_defined_here() -> None:
    """α/τ/β/γ1/γ2 只回显模块带出的值；模块没给就写「参数未形成」。"""
    text = _protection_block(_pack(), _FakeDrawResult())
    assert '参数：' in text
    assert 'α=0.3500' in text and 'γ2=0.9000' in text

    absent = _protection_block(_pack(), _FakeDrawResult(params=False))
    assert '参数未形成' in absent
    assert '本段不写默认值' in absent


def test_no_numeric_parameter_literals_in_the_renderer() -> None:
    """`score_discrimination_report.py` 里不许出现 α/τ/β/γ1/γ2 的数值字面量。

    判据是**源码层面**的：参数名只允许出现在 `DRAW_PARAM_FIELDS` 的键名里，
    不允许出现在任何赋值/表达式里。四个参数由标定脚本产出、由判别模块带出，
    渲染层写死任何一个都会让「篡改常量必红」失去意义。
    """
    source = (ROOT / 'score_discrimination_report.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                name = getattr(target, 'id', '')
                if name.lower() in {'alpha', 'tau', 'beta', 'gamma1', 'gamma2'}:
                    offenders.append(f'line {node.lineno}: {name} = ...')
        elif isinstance(node, ast.AnnAssign):
            name = getattr(node.target, 'id', '')
            if name.lower() in {'alpha', 'tau', 'beta', 'gamma1', 'gamma2'}:
                offenders.append(f'line {node.lineno}: {name}: ... = ...')
    assert not offenders, offenders
    # 参数名字面量只允许出现在取值表里（`DRAW_PARAM_FIELDS` 五条）
    for token in ("'alpha'", "'tau'", "'beta'", "'gamma1'", "'gamma2'"):
        assert source.count(token) == 1, f'{token} 出现了 {source.count(token)} 次，只许在取值表里出现一次'


# --------------------------------------------------------------------------- #
# 13. 单文件版：隔离目录单独加载 + 断言模块可导入（不靠 verify_embedded 变绿）
# --------------------------------------------------------------------------- #
#: 只执行单文件里的加载器段（与 `python app_v84_hermes_single.py` 启动第一步相同）。
_SINGLE_LOADER = (
    "import json, sys\n"
    "from pathlib import Path\n"
    "single = Path(sys.argv[1])\n"
    "text = single.read_text(encoding='utf-8')\n"
    "start = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'\n"
    "end = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'\n"
    "ns = {'__name__': 'single_file_loader'}\n"
    "exec(compile(text.split(start, 1)[1].split(end, 1)[0], str(single), 'exec'), ns)\n"
    "STATUS = ns['_FLANALYZER_EMBEDDED_STATUS']\n"
)

#: 这一段在单文件版里必须真的能跑通：导入渲染层 → 取阈值模块的常量 → 渲染一段。
#: 任何一步 ModuleNotFoundError 都会让整段失败（不是「变绿但缺模块」）。
_SINGLE_PROBE = '''
import json
out = {}
import score_discrimination_report as sdr
out['discrimination_file'] = sdr.__file__
out['section_head'] = sdr.SECTION_HEAD
out['has_14_fields'] = len(sdr.DRAW_PROTECTION_FIELDS)
import score_attribution_rules as rules
out['threshold'] = rules.D3_ATTACK_TOTAL_GOALS_MIN
out['high_scoring_false'] = sdr.high_scoring_hint(1.0, 1.0)
out['high_scoring_true'] = sdr.high_scoring_hint(2.0, 1.5)
import blade_deepseek_pipeline as pipe
opts = list(pipe.JCZQ_ALL_OPTIONS)
base = 100.0 / len(opts)
rows = [{'score': s, 'theory': base, 'market': base * (1 + 0.02 * ((i % 5) - 2)),
         'ibi': 1.0, 'delta': 0.0} for i, s in enumerate(opts)]
jc = {s: round(100.0 / base, 2) for s in opts}
pack = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(rows, jc_score_odds=jc)
lines = sdr.format_match_discrimination_tg_lines(pack, home='甲', away='乙',
                                                lam_home=1.45, lam_away=1.10)
out['section_lines'] = len(lines)
out['has_marker'] = sdr.SECTION_NAME in '\\n'.join(lines)
out['status'] = {}
print(json.dumps(out, ensure_ascii=False))
'''


def _single_file_env() -> dict[str, str]:
    """单文件场景的干净环境：去掉仓库路径与开关，避免兄弟文件顶替内嵌副本。"""
    import os

    drop = {
        'PYTHONPATH', 'BLADE_PREFER_SIBLING_MODULES', 'API_FOOTBALL_KEY',
        'BLADE_API_FOOTBALL_KEY', 'DEEPSEEK_API_KEY', 'TELEGRAM_BOT_TOKEN',
        'SNIPER_BOT_TOKEN', 'AUTO_CHAT_ID', 'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR',
    }
    return {k: v for k, v in os.environ.items() if k not in drop} | {'PYTHONIOENCODING': 'utf-8'}


def test_new_module_and_its_dependency_are_in_both_MODULES_lists() -> None:
    """两个模块名都必须在两处 `MODULES` 清单里（漏一处就是单文件版缺模块）。"""
    import sys as _sys

    _sys.path.insert(0, str(ROOT / 'scripts'))
    import build_single_file

    required = ['score_discrimination_report', 'score_attribution_rules']
    # `score_direction_v3` 目前不在这棵树上，`build_block()` 读不到文件会直接抛错，
    # 所以现在加不进 MODULES。**一旦它落地，本断言自动开始要求它**——这样「落地时
    # 忘了补内嵌」会在 CI 上立刻红，而不是等到用户在单文件版上撞 ModuleNotFoundError。
    if (ROOT / 'score_direction_v3.py').exists():
        required.append('score_direction_v3')
    for name in required:
        assert name in build_single_file.MODULES, f'build_single_file.MODULES 缺 {name}'

    audit_source = (ROOT / 'scripts' / 'full_audit.py').read_text(encoding='utf-8')
    block = audit_source.split('MODULES = [', 1)[1].split(']', 1)[0]
    for name in required:
        assert f"'{name}'" in block, f'full_audit.MODULES 缺 {name}'


def test_single_file_loads_our_module_in_an_isolated_dir(tmp_path: Any) -> None:
    """隔离目录 + 只放单文件：渲染层与它的阈值依赖都必须可导入并可运行。

    ## 为什么不靠 `verify_embedded_modules` 变绿

    那道门禁只校验**已在内嵌列表里**的模块是否与兄弟文件一致。模块**根本不在
    列表里**时它不会报错——`score_attribution_rules` 就是这样从 `MODULES` 里漏了
    很久而没人发现。而 `build_single_file.py` 会**先修复再产出**，跑一遍 build 就
    把漏件掩盖掉了。

    所以这里从**源码树重新构建**一份单文件，只把它一个文件放进空目录，用与
    生产启动完全相同的方式执行加载器段，然后断言三件事：
    `score_discrimination_report` 可导入、它的 `score_attribution_rules` 依赖可导入
    且常量取得到、渲染一段真的出得来。
    """
    import subprocess
    import sys as _sys
    import textwrap

    _sys.path.insert(0, str(ROOT / 'scripts'))
    import build_single_file

    # 在**内存里**把内嵌块替换成源码树刚构建的那一份，再写进 tmp。
    # 三条都不能省：
    #   1. 不依赖 `dist/` 产物——落盘 `dist/…_single.py` 的是 `main()`，靠产物会让
    #      这条用例依赖「上一次有人跑过 build」，在干净树上必红（实测过）；
    #   2. 不调 `refresh_app()`——它会改写仓库里的 `app_v84_hermes.py`，测试不该有
    #      这种副作用；
    #   3. 必须用**刚构建**的块，不能用仓库里现成的那份（那样漏打包也会绿）。
    app_text = build_single_file.APP.read_text(encoding='utf-8')
    block = build_single_file.build_block()
    start, end = build_single_file.START, build_single_file.END
    assert start in app_text and end in app_text
    text = app_text.split(start, 1)[0] + block + app_text.split(end, 1)[1]
    single = tmp_path / 'app_v84_hermes_single.py'
    single.write_text(text, encoding='utf-8')

    code = _SINGLE_LOADER + textwrap.dedent(_SINGLE_PROBE)
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [_sys.executable, '-c', code, str(single)],
        cwd=str(tmp_path), env=_single_file_env(),
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]

    import json as _json

    out = _json.loads(proc.stdout.strip().splitlines()[-1])
    assert out['discrimination_file'].startswith('<embedded:'), out['discrimination_file']
    assert out['has_14_fields'] == 14
    assert out['threshold'] > 0, '阈值模块没内嵌，取不到 D3_ATTACK_TOTAL_GOALS_MIN'
    assert out['high_scoring_false'] is False and out['high_scoring_true'] is True
    assert out['section_lines'] >= 10
    assert out['has_marker'] is True


def test_missing_threshold_module_degrades_instead_of_raising(
    v3_stub: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """阈值模块不在时 `high_scoring_hint` 给 None，整段标未定并点名（不抛、不猜）。"""
    monkeypatch.setitem(sys.modules, 'score_attribution_rules', None)
    assert SDR.high_scoring_hint(1.45, 1.10) is None

    lines = SDR.format_match_discrimination_tg_lines(
        _pack(), home='甲队', away='乙队', lam_home=1.45, lam_away=1.10,
    )
    text = '\n'.join(lines)
    assert 'score_attribution_rules' in text
    assert '未定' in text


def _embedded_hashes(block: str) -> dict[str, str]:
    """从内嵌块里取出 `_FLANALYZER_EMBEDDED_HASHES` 的键集合（AST，不按文本切）。"""
    for node in ast.walk(ast.parse(block)):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if getattr(target, 'id', '') == '_FLANALYZER_EMBEDDED_HASHES':
                    value = ast.literal_eval(node.value)
                    assert isinstance(value, dict)
                    return value
    raise AssertionError('内嵌块里没有 _FLANALYZER_EMBEDDED_HASHES')


def test_single_file_probe_has_teeth_when_a_module_is_dropped(tmp_path: Any) -> None:
    """反向验证：从 `MODULES` 里摘掉阈值模块，同一段探针必须**变红**。

    这是「那道门禁不校验有没有漏」的直接反证。做法：在内存里用被篡改的
    `MODULES` 生成内嵌块（不写仓库、不覆盖 `app_v84_hermes.py`），把块放进
    空目录执行加载器，然后跑同一段探针——它必须失败（ModuleNotFoundError）。
    """
    import subprocess
    import sys as _sys
    import textwrap

    _sys.path.insert(0, str(ROOT / 'scripts'))
    import build_single_file

    tampered = [m for m in build_single_file.MODULES if m != 'score_attribution_rules']
    assert 'score_attribution_rules' not in tampered
    original = build_single_file.MODULES
    try:
        build_single_file.MODULES = tampered
        block = build_single_file.build_block()
    finally:
        build_single_file.MODULES = original
    # 判据必须是「内嵌哈希表的键」，不能是整块文本：模块名也会出现在别的模块的
    # 源码里（渲染层自己 import 它），按文本判会假阳性。
    hashes = _embedded_hashes(block)
    assert 'score_attribution_rules' not in hashes
    assert 'score_discrimination_report' in hashes

    single = tmp_path / 'app_v84_hermes_single.py'
    single.write_text(block + '\n', encoding='utf-8')
    code = _SINGLE_LOADER + textwrap.dedent(_SINGLE_PROBE)
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [_sys.executable, '-c', code, str(single)],
        cwd=str(tmp_path), env=_single_file_env(),
        capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode != 0, (
        '漏打包 score_attribution_rules 时探针竟然还绿 —— 这道门禁没有牙\n'
        + proc.stdout[-1500:]
    )
    assert 'score_attribution_rules' in (proc.stdout + proc.stderr)
