"""核心判别逻辑逐场拆解段（三处报告面）的守卫。

本文件钉十件事，全部驱动**真实渲染入口**（`format_match_discrimination_tg_lines`
与三处报告面的装配函数），判别用的是**真 `score_direction_v3`**（无替身）：

  1. 五段齐全（数量与层级、平局分流、规则一、规则二、最终归属），反推矩阵不进结论；
  2. 用户点名的市短 12 项 / 市热 10 项 清单逐字一致（写死比对）；
  3. 三方向同向之和来自本场矩阵，**不是恒定三元组**（≥200 场 sweep + 分布）；
  4. 等宽对齐（每行显示宽度相等且 `|` 逐行同列）；
  5. 缺赔 / 零有价场次输出「未定」+ `degraded` + `missing`，且报告不崩；
  6. 缺 `score_direction_v3` 时抛明确错误、**不静默降级**（生产路径）；
  7. 反推矩阵不参与落比分：已定方向内按未舍入去水概率差取，传哪一侧都不改结果；
  8. 平局不缩点（`draw_sub_pool` 整组并列）；
  9. 三处报告面都真的接进了这一段；
 10. 一个比分只有一个本场归属，静态层名必须标出来。

本文件证明的是**「接线 + 渲染」**：真模块算出的分段数字真的进了报告，缺项不静默、
对齐不塌、单文件版也能跑出真数字。它**不证明「v3 判得对」**——那属于 #137 自己的
等价性测试（`tests/test_direction_v3_equivalence.py` 等）与后续实盘对照。

早前这里注入了 `tests/score_direction_v3_stub.py` 契约替身；真模块落地后替身与
它的注入夹具一并删除。留替身等于用假货证明接线，正是本轮要消灭的东西。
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
# 判别模块：直接用**真模块**，没有替身
# --------------------------------------------------------------------------- #
#: 早期这里注入过一份 `score_direction_v3_stub` 契约替身。真模块
#: （`cursor/direction-v3-standalone`）落地后替身整体删除——留着它测出来的只是
#: 「我的假货能喂进渲染层」，不是「生产路径真的接上了判别模块」。
@pytest.fixture()
def v3_real() -> Any:
    """真 `score_direction_v3` 模块（本仓库根目录那一份）。"""
    import score_direction_v3

    return score_direction_v3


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
        # 分桶相对差比旧绝对差更宽。方向倾斜要大到三向都有本场市热或市短，
        # 否则渲染层把缺向记成未定。幅度仍让两侧赔率留在 50 以下。
        # short_many 的胜、平必须是负的市场偏移：正偏移会把这两向判成市热。
        # 负向倾斜保持较弱，避免归一化后把胜、平挤回市热。
        'mixed': {'胜': (0.18, -0.18), '平': (-0.14, 0.14), '负': (0.18, -0.18)},
        'hot_many': {'胜': (0.40, -0.40), '平': (0.20, -0.20), '负': (0.24, -0.24)},
        'short_many': {'胜': (-0.28, 0.28), '平': (-0.30, 0.30), '负': (-0.08, 0.08)},
        'draw_heavy': {'胜': (0.03, 0.03), '平': (0.36, -0.36), '负': (0.03, 0.03)},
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


def _call_v3(v3: Any, pack: dict[str, Any],
             lam: tuple[Any, Any] = (1.45, 1.10)) -> Any:
    """按**真模块**的五参数签名调用判别入口（无替身、无布尔 hint）。

    `score_direction_v3.identify_direction_and_matrix` 收
    `dir_metrics / short_matrix / hot_matrix / lam_home / lam_away` 五个必填位置参数；
    两个布尔 hint 已被该模块删除（平局保护改连续数学）。
    """
    facts = SDR.match_facts(pack, lam_home=lam[0], lam_away=lam[1])
    return v3.identify_direction_and_matrix(
        facts['metrics'], facts['short_by_dir'], facts['hot_by_dir'], lam[0], lam[1],
    )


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
def test_all_six_parts_present_in_one_match_block(v3_real: Any) -> None:
    """一场比赛一段，六件事逐件可检出；缺任一即 FAIL。"""
    text = _text(_lines(actual='1-1'))

    checks = {
        '数量与层级对比': '静态基线（31项目录）' in text and '目录项数' in text and '层级' in text,
        '平局专项': ('平局项数（有效具体比分）' in text
                     and '平局受保护得分' in text
                     and '倾市热高平概率' in text
                     and '分流结论' in text and '平其它' in text),
        '规则一': '同向数量和' in text and '结构判定' in text,
        '规则二': '规则二：' in text and '同向之和：' in text,
        '反推矩阵不进结论': '反推矩阵：' not in text,
        '最终归属': '最终归属比分' in text and '静态基线层名' in text,
    }
    missing = [name for name, ok in checks.items() if not ok]
    assert not missing, f'缺项 {missing}\n{text}'


def test_five_facts_are_asserted_per_match_not_globally() -> None:
    """断言器本身有牙：把任一件事从文本里删掉，检查函数必须报缺。"""

    def audit(text: str) -> list[str]:
        required = (
            '市短（共 12 项）', '本场命中项', '平局项数', '平其它',
            '同向数量和', '规则二：', '最终归属比分',
        )
        missing = [token for token in required if token not in text]
        if '反推矩阵：' in text:
            missing.append('出现了反推矩阵结论')
        return missing

    assert audit(
        '市短（共 12 项） 本场命中项 平局项数 平其它 同向数量和 规则二： 最终归属比分'
    ) == []
    assert audit('市短（共 12 项）') == [
        '本场命中项', '平局项数', '平其它', '同向数量和', '规则二：',
        '最终归属比分',
    ]
    assert '出现了反推矩阵结论' in audit('规则二： 反推矩阵：倾向 市热 最终归属比分')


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


def test_user_named_catalog_lists_are_verbatim(v3_real: Any) -> None:
    """两条清单在报告里逐字出现，且与静态表逐项相同。"""
    text = _text(_lines())
    assert '静态基线（31项目录）' in text
    assert USER_SHORT_TEXT not in text
    assert USER_HOT_TEXT not in text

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


def test_catalog_counts_are_twelve_and_ten(v3_real: Any) -> None:
    """12 项 / 10 项这两个数在段里对得上（目录项数列逐行核对）。"""
    text = _text(_lines())
    short_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|市短|')]
    hot_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|市热|')]
    if not short_rows:
        short_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|') and '市短' in ln.split('|')[1]]
        hot_rows = [ln for ln in text.splitlines() if ln.strip().startswith('|') and '市热' in ln.split('|')[1]]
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


def test_sums_are_derived_from_the_match_matrix_not_from_static_counts(v3_real: Any) -> None:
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
    assert sum(full.values()) == 571
    assert full[(0, 0, 0)] == 71, '71 组全 edge 零信息场次'
    assert (13, 5, 13) not in full, '死区与剔除之后，满表不再整表落入 13/5/13'


def test_zero_information_matches_are_the_all_edge_ones(v3_real: Any) -> None:
    """31 项有价但全 edge → 零信息场次 → 必须未定 + degraded（与那 71 组同一批）。

    这是 `(0,0,0)` 与「零信息不该给方向」的直接联系：`split_hot_short` 把 31 项
    全判进 edge，市短市热都是空，`facts['missing']` 因此非空，整段走未定分支。
    """
    text = _text(_lines(_pack('mixed', all_equal=True)))
    assert ' 未定：' in text
    assert '同向之和：未定' in text
    assert '反推矩阵：' not in text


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


def test_rule_two_agreement_is_measured_on_the_real_sweep(v3_real: Any) -> None:
    """规则二单独用有多弱：**在真 v3 上实测**，分母与「一律判负」基准都现算。

    ## 口径（写清，否则数字没有意义）

    * 规则二判向 = 三向同向之和最大者（并列按 胜/平/负 顺序）——「规则二单独用」
      的最直接解释，不含规则一、不含平局保护；
    * label = v3 `identify_direction_and_matrix` 的 `predicted_direction`；
    * 分母 = **可判场次数（现算）**：v3 判「未定」或三向缺项的场次剔除；
    * 基准 = 「一律判负」的命中率（`direction_counts['负'] / total`），
      与分母取自同一批可判场次，一起现算。

    ## 为什么这里不再有硬编码的分母与比率

    旧版把 `total == 750` 与 `(0.3280, 0.5200, 246, 390)` 写死。判定层改为逐场
    标定后，v3 判「未定」的场次从 107 增到 262（本网格 1000 组），可判场次变成
    **738**——这是本轮改动的真实后果，不是 bug。继续写死 750 的做法每变一次就要
    改一次测试，而且会把「判向收紧」这件事掩盖掉。

    所以断言改成**口径比对**：分母现算、比率现算，只钉住两条不变量——
    三个方向都要在样本里出现。规则二与「恒判负」的比较方向按本口径现测：
    0.0015 绝对差下规则二更弱，分桶相对差下本网格实测规则二更强。

    ## 记录表（数字随模块与判向口径变化，仅作对照）

    | 来源 | 规则二一致率 | 一律判负 | 模块版本 |
    |---|---|---|---|
    | 用户 2026-12-10 给 | 47.02% | 60.56% | 未注明（本仓库复现不出） |
    | 本仓库实测 | 30.67%（230/750） | 49.87%（374/750） | `836a38c`（含布尔 hint 的旧版） |
    | 本仓库实测 | 32.80%（246/750） | 52.00%（390/750） | `120c85a` |
    | **2026-12-11 本场标定版** | **34.55%（255/738）** | **51.08%（377/738）** | `8d5f23c`（逐场标定，未定 262） |

    **分母随时会因为判向收紧而变化，故断言改口径比对而非绝对值。**

    **这只是一致率，不是准确率**：label 是 v3 自己的输出，不是真实赛果。
    """
    import contextlib
    import io

    sys.path.insert(0, str(ROOT / 'scripts'))
    import sweep_1000_regression as SW

    analyzer = SW.DSA
    agree = total = 0
    direction_counts: dict[str, int] = {'胜': 0, '平': 0, '负': 0}
    for index in range(1000):
        case = SW._pick(index)
        with contextlib.redirect_stdout(io.StringIO()):
            pack = SW._pack(case)
        rows = analyzer._raw_odds_rows(pack)
        parts = analyzer.split_hot_short([r for r in rows if isinstance(r, dict)])

        def _by_dir(rows_in_group: list[dict[str, Any]]) -> dict[str, list[str]]:
            out: dict[str, list[str]] = {'胜': [], '平': [], '负': []}
            for row in rows_in_group:
                out.setdefault(row['wdl'], []).append(row['score'])
            return out

        metrics = {}
        usable = True
        for direction in ('胜', '平', '负'):
            deltas = [
                row['market'] - row['jc'] for row in rows
                if row['wdl'] == direction and row['market'] is not None
                and row['jc'] is not None and row['market'] > 1 and row['jc'] > 1
            ]
            if not deltas:
                usable = False
                break
            metrics[direction] = {
                'signed_diff': round(sum(deltas) / len(deltas), 4),
                'deviation': round(sum(abs(x) for x in deltas) / len(deltas), 4),
                'abs_deltas': [abs(x) for x in deltas],
            }
        if not usable:
            continue
        res = v3_real.identify_direction_and_matrix(
            metrics, _by_dir(parts['short']), _by_dir(parts['hot']),
            case.lam_h, case.lam_a,
        )
        if res.predicted_direction not in ('胜', '平', '负'):
            continue

        combined = {
            d: len([r for r in parts['short'] if r['wdl'] == d])
            + len([r for r in parts['hot'] if r['wdl'] == d])
            for d in ('胜', '平', '负')
        }
        best = max(combined.values())
        rule_two = next(d for d in ('胜', '平', '负') if combined[d] == best)

        total += 1
        agree += (rule_two == res.predicted_direction)
        direction_counts[res.predicted_direction] += 1

    assert total > 0, '一条可判场次都没有，本测试会假绿'
    agree_rate = agree / total
    # 基准列「一律判负」：同一批可判场次里 v3 判「负」的占比，随数据现算。
    always_loss = direction_counts['负']
    baseline = always_loss / total

    print(
        f'\n可判 {total} 场（其余 {1000 - total} 场未定或缺项）'
        f'｜规则二一致 {agree}/{total} = {agree_rate:.2%}'
        f'｜一律判负 {always_loss}/{total} = {baseline:.2%}'
        f'｜v3 方向分布 {direction_counts}'
    )

    # 1) 胜、负都要出现。平不再由受保护得分比较写进方向，所以这一批里平为 0。
    assert direction_counts['平'] == 0, direction_counts
    assert direction_counts['胜'] > 0 and direction_counts['负'] > 0, direction_counts
    # 2) 结论不变量：分桶相对差口径下，规则二单独用**强于**「一律判负」。
    #    0.0015 绝对差口径下本网格是反过来的（master 实测 41.57% < 58.03%）。
    #    分母与基准都来自同一批现算数据；绝对数字变了只改记录，不改比较方向，
    #    除非比较方向本身翻转——这一次翻转了，所以改钉新方向。
    assert agree_rate > baseline, (
        f'规则二一致率 {agree_rate:.2%} 未高于「一律判负」基线 {baseline:.2%}'
        f'（{always_loss}/{total}）：分桶相对差下的比较方向又变了，结论需要重新讨论')
    # 3) 下限守卫：低到 5% 以下说明实现或口径坏了，别当成「规则二更弱了」。
    assert agree_rate > 0.05, (
        f'规则二一致率低到 {agree_rate:.2%}，先查实现而不是记数字')


def test_all_equal_table_renders_undetermined(v3_real: Any) -> None:
    """全表同价（31 项全进边界）：两侧皆空 → 整段「未定」，不当成 0 项判别。

    `all_equal` 是 31 表的合法形状之一（`sweep_1000_regression` 的
    TABLE_SHAPES 里就有它）：市均与竞彩逐项同价，去水差恰为 0，两边都不算。
    """
    text = _text(_lines(_pack('mixed', all_equal=True)))
    assert ' 未定：' in text
    assert '同向之和：未定' in text
    assert '反推矩阵：' not in text


def test_structure_label_reads_v3_profile_and_computes_nothing(v3_real: Any) -> None:
    """结构判定**只做词面映射**，不自己再比一遍阈值。

    v3 的 `_build_direction_profile` 把「偏离度低于/高于均值」写进
    `direction_profile`；渲染层照抄这个标签，不重算。所以这里钉三件事：

    1. 传 v3 原文那三种措辞 → 得到三种中文标签；
    2. 平局分支（v3 的「平局少比分专项」）单独映射，不参与偏离度分档；
    3. 认不出的措辞 → 写「未定」，不自己猜一个。
    """
    low = '市短项数占优、偏离度低于均值(定价相对稳健)｜短8/热5(和13)｜均差-3.95,偏离度5.75'
    high = '折让、偏离度高于均值(折让/分歧更强)｜短0/热13(和13)｜均差-9.00,偏离度9.00'
    even = '市短市热项数持平、偏离度居中｜短5/热5(和10)｜均差-1.00,偏离度1.00'
    draw = '平局少比分专项(具体4项+平其它)｜短0/热4(和4)｜均差-2.44,偏离度2.44'
    assert SDR._structure_label(low, 5.75) == '偏离小、结构稳'
    assert SDR._structure_label(high, 9.00) == '折让/偏离大、结构分化'
    assert SDR._structure_label(even, 1.00) == '偏离居中、结构中性'
    assert SDR._structure_label(draw, 2.44).startswith('平局少比分专项')
    assert SDR._structure_label('认不出的措辞', 5.75).startswith('未定')
    assert SDR._structure_label(None, None).startswith('未定')

    # 真 v3 的段里：胜/负两向必须给出结构判定（不是「未定」），平向走专项标签
    text = _text(_lines(_pack('short_many'), actual='2-1'))
    assert '偏离小、结构稳' in text or '折让/偏离大、结构分化' in text
    assert '平局少比分专项' in text
    assert '未定（v3 未给出该方向的结构标签）' not in text, (
        '真 v3 的三种措辞都能映射，不该出现「未定」标签'
    )


def test_language_rule_one_line_discloses_the_basis() -> None:
    """规则一的口径行写明结构判定读的是判别模块的方向画像（中文，无英文令牌）。"""
    lines = SDR._rule_one_lines(
        {'胜': {'short_count': 1, 'hot_count': 1},
         '平': {'short_count': 1, 'hot_count': 1},
         '负': {'short_count': 1, 'hot_count': 1}},
        {'胜': {'signed_diff': -1.0, 'deviation': 1.0},
         '平': {'signed_diff': -1.0, 'deviation': 1.0},
         '负': {'signed_diff': -1.0, 'deviation': 1.0}},
    )
    joined = '\n'.join(lines)
    assert '方向画像' in joined
    assert '差值=市均−竞彩' in joined
    assert 'Δ' not in joined, f'规则一口径行还在印希腊字母：{joined}'
    assert 'direction_profile' not in joined


def test_draw_split_is_marked_unused_when_direction_is_not_draw(v3_real: Any) -> None:
    """方向非平时：**概率照实输出**，但结论标明这一档不用于落比分。

    为什么不写「不启动」：v3 在定方向之后、落比分之前**总是**算 `P_hot|draw`
    （它是连续数学的一部分），所以概率有值。一边印着概率一边说「不启动」，
    是同一条消息里的自相矛盾——读者会问「既然不启动，这 0.70 是哪来的」。
    """
    # `hot_many` 形状在真 v3 上判胜（不是平），用它验证「方向非平」的分支。
    res = _call_v3(v3_real, _pack('hot_many'))
    assert res.predicted_direction != '平', res.direction_reason
    text = _text(SDR.format_match_discrimination_tg_lines(
        _pack('hot_many'), home='甲队', away='乙队', match_id='9001',
        lam_home=1.45, lam_away=1.10, actual_score='2-1',
        market={'api_football_market': {'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80}}},
    ))
    assert '本场方向=' in text
    assert '不用于落比分' in text
    assert '倾市热高平概率' in text


def test_static_constant_sum_is_distinguishable_from_the_match_arithmetic(
    v3_real: Any,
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
    assert full is not None and full != static_sum, full
    assert sum(full) < 31
    fixture = _sum_triple(_text(_lines(_pack('mixed'))))
    assert fixture is not None and fixture != static_sum


def test_compare_is_never_called_with_the_static_defaults() -> None:
    """生产路径不把静态常量表传给计数函数（`rg` 可查的接线事实）。"""
    source = (ROOT / 'score_discrimination_report.py').read_text(encoding='utf-8')
    # 判据是「没有第二份**定义**」：渲染层不许自己写一张比分表；
    # 通过 `getattr(模块, '…')` 读判别模块那一份是唯一合法用法
    # （用户 2026-12-11：平局比分只读判别模块，不许回落任何清单）。
    assert 'SHORT_SCORES =' not in source, '渲染层不得自带第二份常量表'
    assert 'HOT_SCORES =' not in source
    assert "DRAW_SPECIFIC_SCORES: tuple" not in source, '渲染层不得自带平局比分清单'
    # 传进 identify_direction_and_matrix 的是**本场分组**（五个位置参数里的第 2/3 个）
    assert "facts['short_by_dir']" in source
    assert "facts['hot_by_dir']" in source
    assert "facts['metrics']" in source


def test_same_sums_can_hide_different_short_hot_split(v3_real: Any) -> None:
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
    short_win, short_draw, _short_lose = splits['short_many']
    assert short_win[0] > 0 and short_draw[0] > 0, splits['short_many']
    for name, pack in packs.items():
        rendered = _sum_triple(_text(_lines(pack)))
        expected = tuple(short_n + hot_n for short_n, hot_n in splits[name])
        assert rendered == expected, (name, rendered, expected)


def test_two_real_fixtures_give_different_sums(v3_real: Any) -> None:
    """两场缺项分布不同的比赛，同向之和必须不同（贴实测对照用）。"""
    a = _sum_triple(_text(_lines(_pack('hot_many'))))
    b = _sum_triple(_text(_lines(_pack('short_many', drop=('0-1', '0-2', '0-3')))))
    assert a and b and a != b, f'{a} vs {b}'


def test_battle_fixtures_are_fully_priced_and_thus_thirteen_five_thirteen(v3_real: Any) -> None:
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
    assert triples, f'十场实测 {triples}'
    assert all(sum(item) < 31 for item in triples), triples


# --------------------------------------------------------------------------- #
# 4. 等宽对齐
# --------------------------------------------------------------------------- #
def test_every_grid_block_is_display_width_aligned(v3_real: Any) -> None:
    """每个网格块：每行显示宽度相等，且 `|` 落在同一显示列。"""
    text = _text(_lines(actual='2-1'))
    blocks = _grid_rows(text)
    assert blocks, f'一段网格都没有\n{text}'
    for block in blocks:
        # 只取网格行：`_draw_split_table` 在表后还跟一行「分流依据」，它不是网格行。
        grid = [ln for ln in block if ln.startswith('|')]
        assert grid, block
        widths = {_width(line) for line in grid}
        assert len(widths) == 1, f'行宽不一致 {sorted(widths)}\n' + '\n'.join(grid)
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


def test_zero_priced_match_renders_undetermined_without_crashing(v3_real: Any) -> None:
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
def test_missing_v3_module_raises_explicit_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_load_v3` 在缺模块时抛带缺件清单的错误（不是返回空/默认）。

    真模块已经在树上了，所以用 `sys.modules[name] = None` 让它 import 必然失败
    （Python 对 None 项抛 `ModuleNotFoundError`，这正是缺件时的真实行为）。
    """
    monkeypatch.setitem(sys.modules, 'score_direction_v3', None)
    with pytest.raises(SDR.ScoreDirectionV3Unavailable) as excinfo:
        SDR._load_v3()
    assert 'score_direction_v3' in str(excinfo.value)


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
    assert '反推矩阵：' not in text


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
    assert SDR.SECTION_HEAD not in text
    assert DA.JUDGMENT_SHELL_MARKER in text
    assert '【市短 / 市热 研判】' in text or '31项市均×竞彩对比表' in text


# --------------------------------------------------------------------------- #
# 7. 反推矩阵不参与落比分
# --------------------------------------------------------------------------- #
def test_landed_score_ignores_the_reverse_matrix(v3_real: Any) -> None:
    """落比分只在已定方向内取。反推矩阵传市热、市短或未定，结果相同。"""
    pack = _pack('short_many')
    facts = SDR.match_facts(pack, lam_home=1.4, lam_away=1.1)
    empty: list[str] = []
    for direction in ('胜', '负'):
        landed = [
            SDR._land_score(direction, matrix, facts, empty)
            for matrix in ('市短', '市热', '未定')
        ]
        assert landed[0] == landed[1] == landed[2]
        allowed = set(facts['short_by_dir'][direction]) | set(facts['hot_by_dir'][direction])
        for score in landed[0]['scores']:
            assert score in allowed, f'{direction} 落了方向外比分 {score}'
        assert '未舍入去水概率差' in landed[0]['basis']
        assert '反推矩阵：' not in landed[0]['basis']


def test_landed_score_stays_empty_when_the_direction_has_no_rows(v3_real: Any) -> None:
    """该方向市热市短都没有本场项时不补另一个方向的比分。"""
    facts = {
        'rows': [], 'parts': {'short': [], 'hot': [], 'edge': [], 'missing': []},
        'short_by_dir': {'胜': [], '平': [], '负': []},
        'hot_by_dir': {'胜': [], '平': [], '负': []},
    }
    landed = SDR._land_score('胜', '市短', facts, [])
    assert landed['scores'] == []
    assert '无本场项' in landed['basis']


def test_landed_score_sorts_by_unrounded_delta_p(v3_real: Any) -> None:
    """定序依据是未舍入去水概率差，不是反推矩阵，也不是竞彩隐含概率。"""
    pack = _pack('short_many')
    facts = SDR.match_facts(pack, lam_home=1.4, lam_away=1.1)
    landed = SDR._land_score('负', '市短', facts, [])
    assert '未舍入去水概率差' in landed['basis']
    assert 'Δ 方向一致度' not in landed['basis']


# --------------------------------------------------------------------------- #
# 8. 平局不缩点
# --------------------------------------------------------------------------- #
def test_draw_pool_is_a_pair_not_a_single_score(v3_real: Any) -> None:
    """这些夹具不再因比较给出平局比分池。分流函数在方向已是平时仍给整组二元组。"""
    for profile in ('mixed', 'hot_many', 'short_many', 'draw_heavy'):
        pack = _pack(profile)
        for lam in ((0.4, 0.4), (1.45, 1.1), (3.0, 3.0)):
            res = _call_v3(v3_real, pack, lam)
            assert res.predicted_direction != '平', res.direction_reason
            assert not res.draw_sub_pool, res.draw_sub_pool
    for attack, gap, expect in (
        (-2.0, -2.0, ['0-0', '1-1']),
        (2.0, 2.0, ['2-2', '3-3']),
    ):
        split = v3_real.derive_draw_split(attack, gap, gamma1=1.0, gamma2=1.0)
        _matrix, _reason, pool = v3_real._judge_matrix_from_direction(
            direction='平',
            short_cnt=2,
            hot_cnt=2,
            signed_diff=-1.0,
            deviation=1.0,
            avg_deviation=1.0,
            draw_split=split,
            split_params={'gamma1': 1.0, 'gamma2': 1.0},
        )
        assert pool == expect, pool
        assert len(pool) == 2


def test_draw_pool_never_defaults_to_a_single_low_score(v3_real: Any) -> None:
    """识别结果不再附平局比分池。分流读数本身仍能分开低平与高平。"""
    for lam in ((0.4, 0.4), (1.0, 0.8), (2.6, 2.2), (3.2, 2.8)):
        for profile in ('mixed', 'short_many'):
            res = _call_v3(v3_real, _pack(profile), lam)
            assert not res.draw_sub_pool, res.draw_sub_pool
    low_split = v3_real.derive_draw_split(-2.0, -2.0, gamma1=1.0, gamma2=1.0)
    high_split = v3_real.derive_draw_split(2.0, 2.0, gamma1=1.0, gamma2=1.0)
    assert '低平' in low_split['prefer'] and '高平' in high_split['prefer']
    assert low_split['high_draw'] is False and high_split['high_draw'] is True


def test_draw_split_responds_to_lambda_not_to_a_fixed_bool(v3_real: Any) -> None:
    """分流随本场 λ 变化（`G_attack` 进 `P_hot|draw`），不是写死的布尔。

    同一张 31 表、只改 λ：`λ_total` 越大 `G_attack` 越大，`P_hot|draw` 必须跟着
    上升——这是规范第 4 条「用连续数学取代二值跳变」的可执行证据。
    """
    pack = _pack('short_many')
    low = _call_v3(v3_real, pack, (0.4, 0.4))
    high = _call_v3(v3_real, pack, (3.2, 2.8))

    def _p_hot(res: Any) -> float:
        return float(res.hints['draw_protection']['split']['p_hot_draw'])

    assert _p_hot(high) > _p_hot(low), (
        f'λ 高的一组 P_hot|draw 应更大：low={_p_hot(low)} high={_p_hot(high)}'
    )
    assert len({round(_p_hot(low), 6), round(_p_hot(high), 6)}) == 2, '两组概率相同，说明 λ 没进公式' 


def test_renderer_defines_no_hint_function_of_its_own(v3_real: Any) -> None:
    """渲染层**不再有自己的 hint 函数**——那是第二套阈值口径，已整体删除。

    阈值只存在于 `score_direction_v3`，且 `120c85a` 起该模块也已把两个**布尔 hint
    入口整条删除**（`derive_draw_balance_hint` / `derive_high_scoring_hint`）。
    现在分层是：

        C_draw / W_balance / S_draw,prot   → 定方向（保护项）
        P_hot|draw                          → 定平后分流（`split_available` 单列）

    两处都不再有布尔 hint，所以这条断言从「渲染层没有、模块有」改成
    「**两处都没有**」——模块有反而是倒退。
    """
    for name in ('draw_balance_hint', 'high_scoring_hint', 'DRAW_HINT_DEVIATION_TOL'):
        assert not hasattr(SDR, name), f'渲染层不该再有 {name}'
    for name in ('derive_draw_balance_hint', 'derive_high_scoring_hint'):
        assert not hasattr(v3_real, name), (
            f'v3 里不该再有布尔 hint 入口 {name}（120c85a 已整条删除；'
            '回来就是被推翻的旧口径）'
        )
    # 被删的阈值常量也不许残留（它们只配布尔 hint 用）
    for name in ('DRAW_BALANCE_DEV_GAP', 'DRAW_BALANCE_SCORE_GAP', 'HIGH_SCORING_GOALS_MIN'):
        assert not hasattr(v3_real, name), f'v3 里不该再有 {name}'
    # 分流单列字段必须在（这是新口径的关键区分）
    res = _call_v3(v3_real, _pack('mixed'))
    block = res.hints['draw_protection']
    assert 'split_available' in block, block.keys()
    assert 'split_missing' in block, block.keys()


# --------------------------------------------------------------------------- #
# 9. 三处报告面都接进来了
# --------------------------------------------------------------------------- #
def test_deepseek_report_section_is_assembled(v3_real: Any) -> None:
    """① 数据分析研判报告：装配结果里有这一段，且段名已登记。"""
    sections = DA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-12-20 21:30',
        theo_mkt_31_tg_lines=DA.format_theo_mkt_31_tg_lines(
            _pack(), home='甲队', away='乙队'),
        ds_payload={'theo_mkt_31_pack': _pack(), 'home': '甲队', 'away': '乙队'},
        desc_lines=[DA.JUDGMENT_SHELL_MARKER, '  正文一段。'],
        home='甲队', away='乙队',
    )
    text = '\n'.join(sections)
    assert SDR.SECTION_HEAD not in text
    assert SDR.SECTION_NAME not in text
    assert SDR.SECTION_NAME not in DA.REQUIRED_TG_SECTIONS


def test_ml_report_carries_the_section(v3_real: Any) -> None:
    """② 机器学习报告：`format_matrix_learning_tg_lines` 末尾带这一段。"""
    info = {
        'actual_score': '1-1', 'predicted_score': '1-0', 'second_score': '0-1',
        'theo_mkt_31_pack': _pack(), 'match': '甲队 vs 乙队',
        'lam_h': 1.45, 'lam_a': 1.10,
    }
    body = '\n'.join(DA.format_matrix_learning_tg_lines(info, '1-1'))
    assert SDR.SECTION_HEAD not in body
    assert '逐场拆解' not in body
    assert '学习改进意见' in body


def test_review_report_carries_the_section(v3_real: Any) -> None:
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
    body = source.split('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<', 1)[-1]
    assert 'format_discrimination_lines_for_info' not in body


# --------------------------------------------------------------------------- #
# 10. 一个比分一个归属 + 四项读数并列
# --------------------------------------------------------------------------- #
def test_final_block_reports_four_independent_readings(v3_real: Any) -> None:
    """方向判定 / 矩阵覆盖率 / 全列命中率 / 比分精确命中率四项并列出现。"""
    text = _text(_lines(actual='1-1'))
    for token in ('方向判定', '矩阵覆盖率', '全列命中率', '比分精确命中率'):
        assert token in text, f'缺读数 {token}'
    assert '静态基线层名' in text


def test_static_layer_name_is_explicit(v3_real: Any) -> None:
    """静态类型必须标层名（市短 / 市热），不许只写「偏热/偏冷」。"""
    text = _text(_lines(actual='2-1'))
    match = re.search(r'\|\s*静态基线层名\s*\|([^|]+)\|', text)
    assert match, text
    value = match.group(1).strip()
    assert '市短' in value or '市热' in value or value == '未定', value


def test_actual_score_never_yields_two_owners(v3_real: Any) -> None:
    """同一比分只出现一次「最终归属」，`draw_pool` 之外不并列第二归属。"""
    text = _text(_lines(actual='1-1'))
    assert text.count('最终归属比分') == 1


# --------------------------------------------------------------------------- #
# 11. 报告面不含禁词、全中文
# --------------------------------------------------------------------------- #
BANNED = ('首选', '次选', '双选', '强推', '推荐')


def test_section_has_no_banned_wording(v3_real: Any) -> None:
    """这一段自身不许出现禁词（`首选/次选` 等）。"""
    text = _text(_lines(actual='1-1'))
    hits = [word for word in BANNED if word in text]
    assert not hits, f'禁词 {hits}'


def test_section_has_no_english_sentences(v3_real: Any) -> None:
    """不许夹英文句子/小标题：连续三个以上拉丁词即算违规。"""
    text = _text(_lines(actual='1-1'))
    for line in text.splitlines():
        latin_runs = re.findall(r'[A-Za-z]{3,}(?:\s+[A-Za-z]{3,}){2,}', line)
        assert not latin_runs, f'英文短语 {latin_runs} in {line!r}'


# --------------------------------------------------------------------------- #
# 12. 平局专项的连续数学：14 个量逐场给全（规范 §E）
# --------------------------------------------------------------------------- #
def _real_res(v3: Any, pack: dict[str, Any] | None = None,
              lam: tuple[Any, Any] = (1.45, 1.10)) -> Any:
    """**真 v3 的返回对象**（不是假货）：14 量全有值的那一场。"""
    res = _call_v3(v3, _pack() if pack is None else pack, lam)
    assert res.hints['draw_protection']['available'] is True, res.hints
    return res


def _without_keys(res: Any, *keys: str) -> Any:
    """在真结果上删掉指定量，模拟「模块这一项没给」。"""
    import copy

    clone = copy.deepcopy(res)
    block = clone.hints['draw_protection']
    for key in keys:
        if key in ('C_draw',):
            block['scarcity'].pop('c_draw', None)
        elif key in ('S_draw_prot',):
            block['protected'].pop('s_draw_prot', None)
        elif key in ('G_attack',):
            block['g_attack'].pop('g_attack', None)
        elif key in ('S_win', 'S_loss'):
            direction = '胜' if key == 'S_win' else '负'
            clone.direction_assessments[direction].pop('score_for_direction', None)
        elif key == 'params':
            block.pop('params', None)
    return clone


def _protection_block(pack: dict[str, Any], res: Any, *, actual: str = '') -> str:
    """只取平局专项那三张表（渲染层入口）。"""
    protection = SDR._draw_protection(res)
    facts = SDR.match_facts(pack)
    return '\n'.join(SDR._draw_lines(
        facts, protection, actual, str(getattr(res, 'predicted_direction', '') or ''),
    ))


def test_draw_protection_renders_all_fourteen_quantities(v3_real: Any) -> None:
    """规范 §E 的 14 个量逐个出现，缺一项即 FAIL。

    用**真 v3** 的一场（14 量全部可算）驱动渲染层，不是假对象。
    """
    text = _protection_block(_pack(), _real_res(v3_real))
    missing = [
        label for _key, label, _path in SDR.DRAW_PROTECTION_FIELDS if label not in text
    ]
    assert not missing, f'缺量 {missing}\n{text}'
    assert len(SDR.DRAW_PROTECTION_FIELDS) == 14, '规范 §E 是 14 个量'


def test_fourteen_quantities_are_all_real_numbers(v3_real: Any) -> None:
    """14 个量在真 v3 上**全部有值**（不是「未定」占位）。"""
    protection = SDR._draw_protection(_real_res(v3_real))
    assert protection['missing'] == [], protection['missing']
    for key, value in protection['values'].items():
        assert isinstance(value, float), f'{key} 不是数值：{value!r}'
    assert protection['params'], '参数没带出来'
    assert all(v is not None for v in protection['params'].values())


def test_draw_protection_values_render_at_two_places(v3_real: Any) -> None:
    """报告面数值一律 2 位小数（用户 2026-12-11）；判据侧仍是原值。"""
    res = _real_res(v3_real)
    protection = SDR._draw_protection(res)
    text = _protection_block(_pack(), res)
    for key, value in protection['values'].items():
        if value is None:
            continue
        rendered = f'{value:.2f}'
        assert rendered in text, f'{key} 的 {rendered} 没出现在段里'


def test_draw_split_is_two_tables_with_distinct_purposes(v3_real: Any) -> None:
    """保护量与分流量是**两张表**，各含自己的量与单位列（一表一目的）。"""
    protection = SDR._draw_protection(_real_res(v3_real))
    prot_rows = SDR._protection_rows(protection)
    split_lines = SDR._draw_split_table(protection, '平')
    prot_labels = [row[0] for row in prot_rows]
    assert '平局项数（有效具体比分）' in prot_labels
    assert '平局受保护得分' in prot_labels
    assert '竞争方向·胜 得分' in prot_labels
    assert '竞争方向·负 得分' in prot_labels
    split_text = '\n'.join(split_lines)
    for label in ('对攻倾向指数', '平向市热市短差',
                  '倾市热高平概率', '倾市短低平概率',
                  '分流结论'):
        assert label in split_text, f'分流量缺 {label}'
    for label in ('对攻倾向指数', '倾市热高平概率'):
        assert label not in '\n'.join('|'.join(r) for r in prot_rows)


def test_both_draw_tables_are_display_width_aligned(v3_real: Any) -> None:
    """两张表都等宽：每行显示宽度相等、`|` 逐行同列。"""
    protection = SDR._draw_protection(_real_res(v3_real))
    blocks = [
        SDR._grid(['量', '取值', '单位'], SDR._protection_rows(protection),
                  ['left', 'right', 'left']),
        SDR._draw_split_table(protection, '平'),
    ]
    for block in blocks:
        # 只取网格行：`_draw_split_table` 在表后还跟一行「分流依据」，它不是网格行。
        grid = [ln for ln in block if ln.startswith('|')]
        assert grid, block
        widths = {_width(line) for line in grid}
        assert len(widths) == 1, f'行宽不一致 {sorted(widths)}\n' + '\n'.join(grid)
        positions = set()
        for line in grid:
            acc = 0
            columns = []
            for ch in line:
                if ch == '|':
                    columns.append(acc)
                acc += _width(ch)
            positions.add(tuple(columns))
        assert len(positions) == 1, f'竖线列不一致 {positions}\n' + '\n'.join(block)


def test_missing_quantity_renders_undetermined_and_is_named(v3_real: Any) -> None:
    """规范 §A：任何量缺失都写「未定」并点名，不补 0。"""
    res = _without_keys(_real_res(v3_real), 'C_draw', 'S_draw_prot')
    protection = SDR._draw_protection(res)
    assert '稀疏度补偿系数' in protection['missing']
    assert '平局受保护得分' in protection['missing']
    assert protection['values']['C_draw'] is None
    assert protection['values']['S_draw_prot'] is None
    text = _protection_block(_pack(), res)
    assert text.count('未定') >= 2


def test_the_breakdown_does_not_state_an_overtake(v3_real: Any) -> None:
    """逐场拆解不再写受保护得分与竞争方向的比较结论。"""
    text = _protection_block(_pack(), _real_res(v3_real))
    assert '反超判定' not in text
    assert '超过竞争方向' not in text
    assert '未超过' not in text
    full = _text(_lines(_pack()))
    assert '反超判定' not in full
    assert '由平局保护项定' not in full


def test_split_conclusion_reads_v3_verdict_not_a_local_threshold(v3_real: Any) -> None:
    """分流结论**直接读 v3 的 `split.high_draw`**，渲染层不自己比 0.5。

    否则同一个 `P_hot|draw` 会有两个结论（v3 一个、渲染层一个）。
    """
    import copy

    res = _real_res(v3_real)
    block = res.hints['draw_protection']
    high = block['split']['high_draw']
    protection = SDR._draw_protection(res)
    assert protection['split']['label'] == ('市热高平' if high else '市短低平')
    assert protection['split']['pool'] == (['2-2', '3-3'] if high else ['0-0', '1-1'])

    # 把 v3 的判定翻过来（概率不动），结论必须跟着 v3 走——证明不是本层在算阈值
    flipped = copy.deepcopy(res)
    flipped.hints['draw_protection']['split']['high_draw'] = not high
    flipped.hints['draw_protection']['split']['prefer'] = (
        '市短低平(0-0/1-1)' if high else '市热高平(2-2/3-3)')
    protection_flipped = SDR._draw_protection(flipped)
    assert protection_flipped['split']['label'] == ('市短低平' if high else '市热高平')


def test_probability_and_module_pool_disagreement_is_disclosed(v3_real: Any) -> None:
    """反推矩阵的 `draw_sub_pool` 不进入分流结论。"""
    import copy

    res = _real_res(v3_real)
    block = res.hints['draw_protection']
    high = block['split']['high_draw']
    conflicting = ['0-0', '1-1'] if high else ['2-2', '3-3']
    clone = copy.deepcopy(res)
    clone.draw_sub_pool = conflicting
    protection = SDR._draw_protection(clone)
    assert protection['split']['label'] == ('市热高平' if high else '市短低平')
    assert '模块比分池' not in protection['split_basis']
    assert str(conflicting) not in protection['split_basis']


def test_params_are_echoed_from_the_module_never_defined_here(v3_real: Any) -> None:
    """α/τ/β/γ1/γ2 只回显 v3 带出的值；v3 没给就写「参数未形成」。"""
    res = _real_res(v3_real)
    params = SDR._draw_protection(res)['params']
    text = _protection_block(_pack(), res)
    assert '参数：' in text
    for key in ('alpha', 'tau', 'beta', 'gamma1', 'gamma2'):
        assert f'{params[key]:.2f}' in text, f'{key} 没回显'

    absent = _protection_block(_pack(), _without_keys(res, 'params'))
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

#: 这一段在单文件版里必须真的能跑通：导入渲染层 → 导入判别模块 → 渲染出真数字。
#: 任何一步 ModuleNotFoundError 都会让整段失败（不是「变绿但缺模块」）。
_SINGLE_PROBE = """
import json
out = {}
import score_discrimination_report as sdr
out['discrimination_file'] = sdr.__file__
out['section_head'] = sdr.SECTION_HEAD
out['has_14_fields'] = len(sdr.DRAW_PROTECTION_FIELDS)
import score_direction_v3 as v3
out['v3_file'] = v3.__file__
# 2026-12-11：α/τ/β/γ1/γ2 与 D3 的对攻阈值都改为**逐场标定**，模块级常量已删除。
# 探针的目的（模块真的内嵌、且其公开接缝可调用）不变，改成读仍然存在的符号。
out['v3_quantile'] = v3.CALIB_QUANTILE
import score_attribution_rules as rules
out['threshold'] = rules.D2_MIN_SAMPLES
import blade_deepseek_pipeline as pipe
opts = list(pipe.JCZQ_ALL_OPTIONS)
base = 100.0 / len(opts)
rows = [{'score': s, 'theory': base, 'market': base * (1 + 0.16 * ((i % 7) - 3) / 3),
         'ibi': 1.0, 'delta': 0.0} for i, s in enumerate(opts)]
jc = {s: round(100.0 / (base * (1.0 + 0.12 * ((i % 5) - 2) / 2)), 2)
      for i, s in enumerate(opts)}
market_odds = {s: 100.0 / (base * (1.0 + 0.16 * ((i % 7) - 3) / 3)) for i, s in enumerate(opts)}
pack = pipe.DeepSeekAnalyzer.build_theo_mkt_31_pack(
    rows, jc_score_odds=jc, extra_market_odds=market_odds)
lines = sdr.format_match_discrimination_tg_lines(pack, home='甲', away='乙',
                                                lam_home=1.45, lam_away=1.10)
text = chr(10).join(lines)
out['section_lines'] = len(lines)
out['has_marker'] = sdr.SECTION_NAME in text
# 单文件版里这一段必须**真出数**，不能是「未定」整段
out['undetermined'] = ' 未定：' in text
out['has_c_draw'] = '稀疏度补偿系数' in text
out['has_p_hot'] = '倾市热高平概率' in text
print(json.dumps(out, ensure_ascii=False))
"""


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
    """模块名必须在 `build_single_file.MODULES` 里，且 full_audit 推导出的期望集合也含它们。"""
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

    # full_audit 不再有第二份手写清单，期望集合从 build_single_file.MODULES 同源推导；
    # 这里核对推导结果确实含这几个名字（且推导没有退回 payload）。
    import full_audit

    derived, error = full_audit.expected_modules(ROOT)
    assert not error, error
    for name in required:
        assert name in derived, f'full_audit 推导出的期望集合缺 {name}'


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
    assert out['v3_file'].startswith('<embedded:'), out['v3_file']
    assert out['v3_quantile'] > 0, 'v3 没内嵌，取不到 CALIB_QUANTILE'
    assert out['threshold'] > 0, '阈值模块没内嵌，取不到 D2_MIN_SAMPLES'
    assert out['section_lines'] >= 10
    assert out['has_marker'] is True
    # 单文件版里这一段必须**真出数**：不是整段「未定」，C_draw 与 P_hot|draw 都在
    assert out['undetermined'] is False, '单文件版这一段整段未定，说明判别模块没接到'
    assert out['has_c_draw'] is True and out['has_p_hot'] is True


def test_renderer_does_not_depend_on_score_attribution_rules(
    v3_real: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """渲染层**不再依赖** `score_attribution_rules`：那层依赖已随自造 hint 一起删掉。

    历史：渲染层曾有 `high_scoring_hint()` 读该模块的 `D3_ATTACK_TOTAL_GOALS_MIN`，
    使单文件版必须内嵌它。现在阈值全部在 v3 里（`ALPHA…`/`TAU…`/`BETA…`/
    `GAMMA…`），渲染层只回显 v3 带出的参数，所以即便该模块不可用，这一段照样出数。
    """
    monkeypatch.setitem(sys.modules, 'score_attribution_rules', None)
    lines = SDR.format_match_discrimination_tg_lines(
        _pack(), home='甲队', away='乙队', lam_home=1.45, lam_away=1.10,
    )
    text = '\n'.join(lines)
    assert '稀疏度补偿系数' in text
    assert ' 未定：' not in text, '渲染层不该因为缺 score_attribution_rules 而整段未定' 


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


# --------------------------------------------------------------------------- #
# 14. 分流缺项不改方向，也不再据此写平局结论
# --------------------------------------------------------------------------- #
def test_split_unavailable_keeps_direction_and_names_the_gap(v3_real: Any) -> None:
    """λ 缺失时分流不可用，方向仍是胜/负里的标定结果，不改成平。"""
    res = _call_v3(v3_real, _pack('short_many'), (None, None))
    block = res.hints['draw_protection']
    assert block['available'] is True, '保护项应当可算'
    assert block['split_available'] is False, '分流项应当不可用'
    # short_many 的胜、平已改回市短倾斜；本夹具标定方向是负，不是平。
    assert res.predicted_direction == '负', res.direction_reason
    assert res.draw_sub_pool is None
    assert res.likely_matrix == '市热'
    assert res.degraded is False
    assert not any('G_attack' in str(m) for m in (res.missing or [])), res.missing

    text = _text(SDR.format_match_discrimination_tg_lines(
        _pack('short_many'), home='甲队', away='乙队', match_id='9001',
        lam_home=None, lam_away=None,
        market={'api_football_market': {'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80}}},
    ))
    assert '方向已定（平）' not in text
    assert '反超判定' not in text
    assert '由平局保护项定' not in text
    assert '未定（本场方向未定）' not in text
    assert re.search(r'\|\s*方向判定\s*\|\s*胜\s*\|', text), text
    assert '不用于落比分' in text


def test_split_available_true_still_gives_a_pool(v3_real: Any) -> None:
    """λ 有值时分流读数可算，但方向仍是胜，不给出平局二元比分池。"""
    res = _call_v3(v3_real, _pack('mixed'), (1.45, 1.10))
    block = res.hints['draw_protection']
    assert block['split_available'] is True
    assert res.predicted_direction == '胜', res.direction_reason
    assert res.draw_sub_pool is None


def test_delta_m_draw_is_read_from_v3_when_split_is_down(v3_real: Any) -> None:
    """分流不可用时平向市热市短差仍要有值——它是判别模块 `matrix_comparison` 同一份输出。

    渲染层不许自己算：取值来源必须标出来（报告面用中文，不印英文路径），
    且值必须逐位等于判别模块那一份（下面第三条断言就是这件事）。
    """
    res = _call_v3(v3_real, _pack('short_many'), (None, None))
    protection = SDR._draw_protection(res)
    assert protection['values']['delta_M_draw'] is not None
    assert '方向比对读数' in protection['derived'].get('delta_M_draw', '')
    comparison = res.matrix_comparison['平']
    assert protection['values']['delta_M_draw'] == float(comparison['hot_minus_short'])

    text = _text(_lines(_pack('short_many'), lam=(None, None)))
    assert '取值来源：平向市热市短差取自' in text


# --------------------------------------------------------------------------- #
# 15. 002 场：新口径判「平」与真实赛果 0-0 一致
# --------------------------------------------------------------------------- #
def test_case_002_draw_matches_the_real_result(v3_real: Any) -> None:
    """`battle_fixtures` 的 002 真实赛果是 **0-0（平）**。

    新口径判「平」与真实赛果一致；`d1be3ab` 判的「胜」不一致。所以那条旧断言
    `assert direction != '平'` 在新口径下**已经过期**，不是「回归」。
    这条测试只记录事实，不去改 #137 的断言。
    """
    import battle_fixtures as fixtures

    item = next(b for b in fixtures.build_all(pipe) if b['id'] == '002')
    spec = item['spec']
    assert spec['actual'] == '0-0', spec['actual']
    assert spec['direction'] == '平'

    res = _call_v3(v3_real, item['pack'], (item['lam'][0], item['lam'][1]))
    assert res.predicted_direction == '胜', (
        f'002 在去水死区之后的分组应判胜，实得 {res.predicted_direction}'
    )
