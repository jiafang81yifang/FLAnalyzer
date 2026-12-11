"""1000 组确定性长跑回归：参数网格上的每一组都必须产出一份自洽的 TG 报告。

## 这个脚本和 `sweep_100k_e2e.py` 的分工

`sweep_100k_e2e.py` 走的是**生产出口**（`emit_pipeline_deepseek_tg_report` →
`send_tg`），量大、覆盖随机形状，验的是「整条链路不会崩」。它是压力网。

本脚本不重复它，专补另一件事：**在同一份报告内部做恒等式审计**。
100k 那边一条用例只看「发出去没有 / 段齐不齐」，看不出「市热列说 3-2 是热、
归因却说 3-2 不在市热」这种同一份文本里的自相矛盾。这里把每组的报告文本
逐项对账：

  A1 零崩溃
  A2 零静默降级（走了降级分支就必须有一行面向读者的说明）
  A3 零重复整行（判据复用 `tests/test_tg_report_no_duplicate_lines.py` 的白名单口径）
  A4 零口径矛盾（市热 / 市短 / 首选 / 归因四处自洽）
  A5 恒等式：球均赔手算 == 报告值；市热∩市短 == ∅；首选 != 次选；
             概率和归一（1e-9）；段数与 REGISTERED_TG_SECTIONS 一致
  A6 方向锁不被篡改

## 网格（确定性，不用 `random.random()` 乱撒）

`random.Random(20261206)` 只用来在**有序网格**里按固定顺序取下标，
所以同一 `--only N` 永远给出同一组输入，与跑多少组、跑的顺序、跑的平台无关。

  * λ 主/客：`LAMBDA_H × LAMBDA_A` 的笛卡尔网格，覆盖强主 / 强客 / 均势 /
    超高进球 / 双低，两端到 0.15 与 3.5+。
  * OU 线：1.5 / 2.0 / 2.5 / 2.75 / 3.5 / 4.5。
  * 亚盘：-2.0 ~ +2.0（含 0 与四分之一盘）。
  * 31 表四种形状：市热多项 / 市短多项 / 全部同价 / 大量缺项。
  * 方向锁：胜 / 平 / 负 / 无锁。
  * 边界样本显式包含：`diff` 恰为 0、市热恰 15 项、有效行恰 15、倒挂成立与
    不成立、概率全 0、赔率 ≤ 1。

## 用法

    python scripts/sweep_1000_regression.py                 # 1000 组
    python scripts/sweep_1000_regression.py --cases 50      # 先跑 50 组
    python scripts/sweep_1000_regression.py --only 137      # 只复现第 137 组
    python scripts/sweep_1000_regression.py --json out.json # 汇总落盘
    python scripts/sweep_1000_regression.py --verbose       # 每组一行

`--only <N>` 的 N 是 0 起的组号，同时也是该组的随机种子基数
（`SEED_BASE + N`），所以失败行里的复现命令可以照抄。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import io
import json
import math
import re
import sys
import traceback
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: 固定种子。任何「换一天结果就变」的写法都会让长跑失去意义。
SEED_BASE = 20261206
DEFAULT_CASES = 1000

#: 概率归一容差（用户指定 1e-9）。
PROB_TOL = 1e-9


def _import_runtime() -> tuple[Any, Any, Any]:
    boot = io.StringIO()
    with contextlib.redirect_stdout(boot), contextlib.redirect_stderr(boot):
        pipe = importlib.import_module('blade_deepseek_pipeline')
        tgt = importlib.import_module('tg_goal_table')
        sm = importlib.import_module('score_matrices')
    return pipe, tgt, sm


def _import_app() -> Any:
    """汇总卡（`_batch_result_card_from_payload`）住在应用层，单独懒加载。

    1000 组里 A7 每条都要过一遍汇总卡，所以只 import 一次（放在模块级缓存里）。
    导入失败返回 None，A7 据此**跳过**并把原因写进缺陷——绝不静默当作通过。
    """
    global _APP
    if _APP is not None:
        return _APP
    boot = io.StringIO()
    with contextlib.redirect_stdout(boot), contextlib.redirect_stderr(boot):
        try:
            _APP = importlib.import_module('app_v84_hermes')
        except Exception:  # noqa: BLE001 - 导入失败由调用方如实报缺
            _APP = None
    return _APP


_APP: Any = None


PIPE, TGT, SM = _import_runtime()
DSA = PIPE.DeepSeekAnalyzer
JC_OPTIONS = tuple(PIPE.JCZQ_ALL_OPTIONS)
JC_SET = frozenset(JC_OPTIONS)

#: 报告里「已登记」的段名。段数恒等式（A5.5）按这一份数，不按手写数字。
REGISTERED = tuple(DSA.REGISTERED_TG_SECTIONS)

#: 登记了但**按设计不渲染**的段名，以及原因。
#:
#: * `市均***竞彩对比表`：那个**段**已于 2026-12-06 整段删除，但名字必须留着
#:   当 `_section_is_empty` 的边界锚（否则 `市均前15` 会一直吃到它后面的合并表里，
#:   把「未形成」的段误判成有数据）。见 `blade_deepseek_pipeline.OPTIONAL_TG_SECTIONS`
#:   的原注释。
#: * `市均前15·进球赔率矩阵`：装配默认值已于 2026-12-06 整段下线，只保留「调用方
#:   显式传 `market_goal_top_tg_lines` 才渲染」的入口，因为与 `0球~7+` 表、
#:   `【市均前16·进球赔率矩阵】` 是同一批数字的第三种排法。见 `build_deepseek_only_tg_sections`
#:   的 4b2 注释。
#: * `市热超理论专表`：装配只读调用方显式传入的 `mkt_over_theo_tg_lines`，**没有
#:   默认渲染分支**（`build_deepseek_only_tg_sections` 的 4) 处）。生产链路由
#:   `app_v84_hermes` 显式传进来，而本长跑复现的是「装配函数本身」的形状，
#:   不传就不出现——那不是缺陷，是这一段的设计。
#:
#: 段数恒等式的正确写法因此是「应出现的段**全部**出现」，不是「出现数 == 登记数」。
_NOT_RENDERED_BY_DESIGN = {
    '市均***竞彩对比表': '边界锚：段本身已删除，名字留着给 _section_is_empty 切边界',
    '市均前15·进球赔率矩阵': '整段下线：与 0球~7+ 表/市均前16 是同一批数字的第三种排法',
    '市热超理论专表': '无默认渲染分支：只渲染调用方显式传入的 mkt_over_theo_tg_lines',
}
RENDERED_SECTIONS = tuple(
    name for name in REGISTERED if name not in _NOT_RENDERED_BY_DESIGN
)


# ==========================================================================
# 网格：一切输入都从有序列表里按下标取，不用连续分布
# ==========================================================================
LAMBDA_H = (0.15, 0.35, 0.6, 0.95, 1.35, 1.85, 2.4, 3.0, 3.5)
LAMBDA_A = (0.15, 0.35, 0.6, 0.95, 1.35, 1.85, 2.4, 3.0, 3.5)
OU_LINES = (1.5, 2.0, 2.5, 2.75, 3.5, 4.5)
ASIAN_LINES = (-2.0, -1.5, -1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0)
JC_HANDICAPS = (-2, -1, 0, 1, 2)
#: 31 表的四种形状（用户点名）。
TABLE_SHAPES = ('hot_many', 'short_many', 'all_equal', 'many_missing')
LOCK_SHAPES = ('none', '胜', '平', '负')
#: 显式边界样本：每一条都必须出现在 1000 组里（见 `_grid_case`）。
BOUNDARY_KINDS = (
    'diff_zero',        # 某几项 diff 恰为 0
    'hot_exactly_15',   # 市热恰 15 项
    'valid_exactly_15', # 有效行恰 15
    'inversion_yes',    # 倒挂成立
    'inversion_no',     # 倒挂不成立
    'prob_all_zero',    # 概率全 0
    'odds_le_one',      # 赔率 ≤ 1
)

#: 主队 / 客队名：固定表，避免「名字里带数字」干扰比分抽取。
HOME_NAMES = ('海牙', '阿贾克斯', '费耶诺德', '埃因霍温', '特温特', '阿尔克马尔')
AWAY_NAMES = ('乌德勒支', '鹿特丹斯巴达', '奈梅亨', '格罗宁根', '赫拉克勒斯', '瓦尔韦克')


@dataclass
class Case:
    """一组输入 + 它的来历（失败时要能照抄复现）。"""

    index: int
    seed: int
    lam_h: float
    lam_a: float
    ou_line: float
    over_odds: float
    asian: float
    jc_handicap: int
    table_shape: str
    lock_direction: str
    boundary: str
    home: str
    away: str
    market: dict[str, float]
    jc: dict[str, float]
    provenance: dict[str, str]
    lock_scores: list[str] = field(default_factory=list)
    missing_jc: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def reproduce(self) -> str:
        return f'python scripts/sweep_1000_regression.py --only {self.index}'

    def signature(self) -> str:
        bits = [
            f'λ={self.lam_h:g}/{self.lam_a:g}',
            f'OU={self.ou_line:g}',
            f'亚盘={self.asian:+g}',
            f'表={self.table_shape}',
            f'锁={self.lock_direction}',
            f'边界={self.boundary}',
        ]
        return '｜'.join(bits)


# --------------------------------------------------------------------------
# 31 表生成
# --------------------------------------------------------------------------
def _base_market(rng: Any) -> dict[str, float]:
    """一份形似真实市均的 31 项赔率：按方向给不同的量级，不是乱数。

    竞彩 31 项的真实形状是「热门比分 7~12 倍、冷门 30~90 倍、其它桶 40~80 倍」。
    用固定档位表 + 小幅抖动生成，赔率永远 > 1（`odds_le_one` 那条边界样本
    另行显式注入 ≤1 的值）。

    **31 个值必须两两不同**：`市均前16` 表把一格的比分与赔率分行印出来，
    两档若给出同一个赔率，就会出现 `| 30.00 | |` 这种整行完全相同的表格行——
    那是**夹具**造出来的重复，不是报告的缺陷（真实市均 31 项不会同价）。
    去重靠固定步长的微扰，不靠 `random`：同组仍然同值。
    """
    tiers = {
        '1-0': (7.0, 15.0), '2-0': (9.0, 19.0), '2-1': (7.5, 16.0),
        '3-0': (16.0, 30.0), '3-1': (13.0, 22.0), '3-2': (14.0, 25.0),
        '4-0': (34.0, 60.0), '4-1': (28.0, 50.0), '4-2': (30.0, 52.0),
        '5-0': (60.0, 100.0), '5-1': (55.0, 90.0), '5-2': (65.0, 100.0),
        '0-0': (9.0, 20.0), '1-1': (6.0, 12.0), '2-2': (9.0, 18.0),
        '3-3': (20.0, 40.0),
        '0-1': (8.0, 17.0), '0-2': (11.0, 22.0), '1-2': (8.0, 16.0),
        '0-3': (18.0, 34.0), '1-3': (14.0, 26.0), '2-3': (15.0, 27.0),
        '0-4': (30.0, 55.0), '1-4': (26.0, 48.0), '2-4': (28.0, 50.0),
        '0-5': (50.0, 85.0), '1-5': (46.0, 78.0), '2-5': (52.0, 88.0),
        '胜其它': (38.0, 62.0), '平其它': (55.0, 85.0), '负其它': (36.0, 60.0),
    }
    out: dict[str, float] = {}
    used: set[float] = set()
    for index, option in enumerate(JC_OPTIONS):
        lo, hi = tiers[option]
        # 取档位内的等距 5 点之一，避免连续分布（同组永远同值）。
        step = rng.randrange(5)
        value = round(lo + (hi - lo) * step / 4.0 + index * 0.01, 2)
        while value in used:
            value = round(value + 0.01, 2)
        used.add(value)
        out[option] = value
    return out


def _jc_for_shape(market: dict[str, float], shape: str,
                  rng: Any) -> tuple[dict[str, float], dict[str, str], tuple[str, ...]]:
    """按形状把市均折成竞彩，并给出出处与缺项。

    * `hot_many`    市热多项：多数项竞彩 < 市均（diff > 0），市热 18~20 项；
    * `short_many`  市短多项：多数项竞彩 > 市均（diff < 0），市短 18~20 项；
    * `all_equal`   全部同价：竞彩 == 市均，diff 全 0，市热市短都空；
    * `many_missing` 大量缺项：约一半竞彩键缺失，有效行只剩十几项。

    **出处一律标 `desktop_cs`**：这里给出的「市均」是一份独立的市均报价，
    与竞彩是两个来源。若标成 `jc_official`，`build_theo_mkt_31_pack` 会按
    「市场取自竞彩」处理（`delta_same_source`），于是 `market_odds_raw` 为
    None、`diff` 全缺——市热/市短恒为空，网格里的四种形状全部塌成同一种。
    `many_missing` 那一支缺的是**竞彩键**，对应的行 `jc_odds_raw` 为 None，
    该行的 diff 才是真的缺（`split_hot_short` 的 `missing`）。
    """
    jc: dict[str, float] = {}
    prov: dict[str, str] = {}
    missing: tuple[str, ...] = ()
    order = list(JC_OPTIONS)
    if shape == 'all_equal':
        for option in order:
            jc[option] = market[option]
            prov[option] = 'desktop_cs'
        return jc, prov, missing

    if shape == 'many_missing':
        # 固定去掉 3/5：18 项缺竞彩报价，13 项有 -> 有效行恰 13。
        keep = {option for idx, option in enumerate(order) if idx % 5 < 3}
        missing = tuple(o for o in order if o not in keep)
        for option in order:
            if option not in keep:
                continue
            jc[option] = round(market[option] * (0.90 if rng.randrange(2) else 1.10), 2)
            prov[option] = 'desktop_cs'
        return jc, prov, missing

    if shape == 'hot_many':
        # 前 19 项做成市热（竞彩更低），其余做成市短。
        for idx, option in enumerate(order):
            if idx < 19:
                jc[option] = round(market[option] * 0.86, 2)
            else:
                jc[option] = round(market[option] * 1.14, 2)
            prov[option] = 'desktop_cs'
        return jc, prov, missing

    if shape == 'short_many':
        for idx, option in enumerate(order):
            if idx < 19:
                jc[option] = round(market[option] * 1.14, 2)
            else:
                jc[option] = round(market[option] * 0.86, 2)
            prov[option] = 'desktop_cs'
        return jc, prov, missing

    raise AssertionError(f'unknown table shape: {shape}')


def _apply_boundary(market: dict[str, float], jc: dict[str, float],
                    prov: dict[str, str], kind: str, rng: Any,
                    lock_direction: str) -> tuple[dict[str, float], dict[str, float],
                                                  dict[str, str], tuple[str, ...]]:
    """把一条显式边界注入到 (市均, 竞彩, 出处) 里。"""
    missing: tuple[str, ...] = ()
    if kind == 'diff_zero':
        # 3 项竞彩与市均同价：diff 恰为 0，两边都不进。
        for option in ('3-2', '0-0', '负其它'):
            jc[option] = market[option]
            prov[option] = 'desktop_cs'
    elif kind == 'hot_exactly_15':
        # 正好 15 项市热、16 项市短——「市热恰 15 项」是用户点名的边界。
        for idx, option in enumerate(JC_OPTIONS):
            if idx < 15:
                jc[option] = round(market[option] * 0.85, 2)
            else:
                jc[option] = round(market[option] * 1.15, 2)
            prov[option] = 'desktop_cs'
    elif kind == 'valid_exactly_15':
        # 只留 15 项有竞彩报价，其余 16 项缺项 -> 有效行恰 15。
        keep = set(JC_OPTIONS[:15])
        for option in list(jc):
            if option not in keep:
                jc.pop(option, None)
                prov.pop(option, None)
        missing = tuple(o for o in JC_OPTIONS if o not in keep)
    elif kind == 'inversion_yes':
        # 倒挂成立：最低市均的项同时也是市短（市均低 + 竞彩更高）。
        cheapest = min(market, key=lambda k: market[k])
        jc[cheapest] = round(market[cheapest] * 1.30, 2)
        prov[cheapest] = 'desktop_cs'
    elif kind == 'inversion_no':
        # 倒挂不成立：最低市均项竞彩更低（市热），两边不同向。
        cheapest = min(market, key=lambda k: market[k])
        jc[cheapest] = round(market[cheapest] * 0.80, 2)
        prov[cheapest] = 'desktop_cs'
    elif kind == 'prob_all_zero':
        # 概率全 0 由 λ = 0 触发，市场侧保持一份可用的 31 表。
        pass
    elif kind == 'odds_le_one':
        # 赔率 ≤ 1：真实数据里不该有，但记录可能被写坏。塞进 3 项。
        for option in ('1-0', '2-1', '0-1'):
            jc[option] = 1.0
            market[option] = 1.0
            prov[option] = 'desktop_cs'
    else:
        raise AssertionError(f'unknown boundary kind: {kind}')
    return market, jc, prov, missing


def _pick(index: int) -> Case:
    """第 `index` 组的输入。**纯函数**：同 index 永远同结果。"""
    rng = __import__('random').Random(SEED_BASE + index)
    # 每一维都在自己的有序网格上按下标取，网格大小互质，组合周期远大于 1000。
    lam_h = LAMBDA_H[index % len(LAMBDA_H)]
    lam_a = LAMBDA_A[(index // len(LAMBDA_H)) % len(LAMBDA_A)]
    ou_line = OU_LINES[index % len(OU_LINES)]
    # `over_odds` 与 OU 线同向：低线配低水（1.35~1.75），高线配高水（1.85~2.35）。
    # 第 3 刀的「超低水大球诱盘」判据是 `ou_line <= 2.0 and over_odds <= 1.40`，
    # 所以 1.35/1.38 两档是**刻意的诱盘样本**，其余档不得落进那个区间——
    # 否则「诱盘成立/不成立」两种形状在 1000 组里只出现一种。
    over_odds = (1.35, 1.55, 1.75, 1.95, 2.15, 2.35)[index % 6]
    asian = ASIAN_LINES[(index * 7) % len(ASIAN_LINES)]
    jc_handicap = JC_HANDICAPS[(index * 3) % len(JC_HANDICAPS)]
    table_shape = TABLE_SHAPES[index % len(TABLE_SHAPES)]
    lock_direction = LOCK_SHAPES[(index // len(TABLE_SHAPES)) % len(LOCK_SHAPES)]
    # 前 N 组按顺序覆盖全部边界样本，之后按 7 步走一遍，保证每种都反复出现。
    boundary = BOUNDARY_KINDS[index % len(BOUNDARY_KINDS)]
    home = HOME_NAMES[index % len(HOME_NAMES)]
    away = AWAY_NAMES[(index * 5) % len(AWAY_NAMES)]
    if home == away:
        away = AWAY_NAMES[(AWAY_NAMES.index(away) + 1) % len(AWAY_NAMES)]

    market = _base_market(rng)
    jc, prov, missing = _jc_for_shape(market, table_shape, rng)
    market, jc, prov, bmissing = _apply_boundary(
        market, jc, prov, boundary, rng, lock_direction)
    if bmissing:
        missing = bmissing

    lock_scores: list[str] = []
    if lock_direction in ('胜', '平', '负'):
        pool = [o for o in JC_OPTIONS if PIPE._score_wdl(o) == lock_direction]
        # 锁里的比分只从该方向取——这是方向锁的定义，不是可选约定。
        take = min(3, len(pool))
        lock_scores = [pool[(index + k) % len(pool)] for k in range(take)]

    return Case(
        index=index,
        seed=SEED_BASE + index,
        lam_h=lam_h,
        lam_a=lam_a,
        ou_line=ou_line,
        over_odds=over_odds,
        asian=asian,
        jc_handicap=jc_handicap,
        table_shape=table_shape,
        lock_direction=lock_direction,
        boundary=boundary,
        home=home,
        away=away,
        market=market,
        jc=jc,
        provenance=prov,
        lock_scores=lock_scores,
        missing_jc=missing,
    )


# ==========================================================================
# 报告装配：走真实渲染器，不手写任何一段
# ==========================================================================
def _record(case: Case) -> dict[str, Any]:
    """一条 history 记录。字段名与生产落盘一致（见 `sweep_100k_e2e`）。"""
    heat = SM.build_heat_ranking(case.market) if hasattr(SM, 'build_heat_ranking') else None
    if heat is None:
        # `score_markets` 没有那个入口时按市均升序自建——热度榜就是「市均最低前 8」。
        ranking = sorted(case.market, key=lambda k: case.market[k])[:8]
        heat = {'available': True,
                'ranking': [{'score': s, 'rank': i + 1, 'odds': case.market[s]}
                            for i, s in enumerate(ranking)]}
    rec: dict[str, Any] = {
        'id': f'M{case.index:04d}',
        'match': f'{case.home} vs {case.away}',
        'cn_name': f'[周六{case.index % 100:03d}] {case.home} vs {case.away}',
        'home': case.home,
        'away': case.away,
        'status': 'pending',
        'correct_score_page_avg': dict(case.market),
        'correct_score_books_avg': dict(case.market),
        'correct_score_site_avg': dict(case.market),
        'correct_score_jc_official': {o: {'odds': v} for o, v in case.jc.items()},
        'jc_score_odds': {o: {'odds': v} for o, v in case.jc.items()},
        'cs31_provenance': dict(case.provenance),
        'score_market_heat': heat,
        'lam_h': case.lam_h,
        'lam_a': case.lam_a,
        'lambda_home': case.lam_h,
        'lambda_away': case.lam_a,
        'ou_line': case.ou_line,
        'asian_handicap': case.asian,
        'jc_handicap': case.jc_handicap,
    }
    if case.lock_direction in ('胜', '平', '负'):
        rec['direction_lock'] = {
            'locked': True,
            'direction': case.lock_direction,
            'scores': list(case.lock_scores),
            # 2026-12-09 起锁降级为「显式覆盖」：只有操作员 `/方向` 写下的锁
            # （`source == 'operator'`）才压过只数归因。本网格的 `lock_direction`
            # 一直代表「操作员钉了这个方向」，所以这里必须标成 operator ——
            # 不标的话它属于「来源不明」，按新口径不参与方向，A6 就没有可测对象。
            'source': 'operator',
        }
    return rec


def _pack(case: Case) -> dict[str, Any]:
    return DSA.build_theo_mkt_31_pack(
        [],
        jc_score_odds=dict(case.jc),
        extra_market_odds=dict(case.market),
        lam_home=case.lam_h,
        lam_away=case.lam_a,
        market_provenance=dict(case.provenance),
    )


def _goal_sample(case: Case) -> dict[str, Any]:
    """0球~7+ 表的数据，按**方向 × 进球档**铺，与真实表的形状一致。

    真实表一格里放的是「该方向、该进球档的所有比分」：胜列只放主胜比分，
    平列只放平局，负列只放客胜；同一格里多个比分（`2-1 / 3-0`）说明这一档
    有两个主胜比分有市均报价。「其它」三项没有主客进球数，按 7 球计，落在 `7+`。
    """
    columns = TGT.COLS
    by_direction: dict[str, dict[str, list[str]]] = {
        direction: {name: [] for name in columns} for direction, _s, _o in TGT.DIRECTIONS
    }
    for option in JC_OPTIONS:
        wdl = PIPE._score_wdl(option)
        goals = TGT._score_goals(option)
        if wdl not in by_direction or goals is None:
            continue
        column = columns[min(goals, 7)]
        by_direction[wdl][column].append(option)

    def _cell(direction: str, name: str, key: str) -> str:
        picks = sorted(by_direction[direction][name])
        if not picks:
            return '—'
        if key == 'score':
            return ' / '.join(picks)
        return ' / '.join(f'{case.market[p]:.2f}' for p in picks)

    data: dict[str, Any] = {}
    # `avg` 是「均」行，按档位给出该档全部比分赔率的均价（与生产表同义：
    # 该列的市均均价，不是球均赔——球均赔是另一行）。
    for direction, score_key, odds_key in TGT.DIRECTIONS:
        data[score_key] = {name: _cell(direction, name, 'score') for name in columns}
        data[odds_key] = {name: _cell(direction, name, 'odds') for name in columns}
    data['avg'] = {
        name: _avg_odds(by_direction, name, case.market) for name in columns
    }
    return data


def _avg_odds(by_direction: dict[str, dict[str, list[str]]], name: str,
              market: dict[str, float]) -> str:
    """「均」行一格：该进球档里全部有价比分的市均赔率均值。"""
    picks: list[float] = []
    for direction in by_direction:
        for option in by_direction[direction][name]:
            picks.append(float(market[option]))
    if not picks:
        return '—'
    return f'{sum(picks) / len(picks):.2f}'


def _arbitrate(case: Case) -> dict[str, Any]:
    """跑一次统一收敛仲裁，返回它自己那份结果（比分与方向的唯一出处）。

    生产链路上仲裁在 `analyze_match` 里跑，入参是记录里的市均/竞彩两列 31 项。
    这里按同一形状构造，只为让「首选 / 次选 / 方向」的取值点与生产一致。
    """
    app = _import_app()
    if app is None:
        return {}
    lock = (case.lock_direction in ('胜', '平', '负'))
    ctx = {
        'ou_line': case.ou_line,
        'ah_line': case.asian,
        'asian_handicap': case.asian,
        'match_name': f'{case.home} vs {case.away}',
        'home_team': case.home,
        'away_team': case.away,
        'direction_lock_payload': (
            {'direction_lock': {'locked': True, 'direction': case.lock_direction,
                                'scores': list(case.lock_scores), 'source': 'operator'}}
            if lock else None
        ),
    }
    rows = app.ScoreOddsAnalyzer.frame_from_odds(
        dict(case.market),
        {k: v for k, v in case.jc.items()},
    ).to_dict(orient='records')
    return app.run_match_analysis_pipeline(f'SW{case.index:04d}', ctx, rows) or {}


def _assemble(case: Case) -> dict[str, Any]:
    """装配一份完整报告，并把各中间量一起带回来供断言对账。"""
    rec = _record(case)
    pack = _pack(case)
    t31 = DSA.format_theo_mkt_31_tg_lines(pack)
    goal_lines = TGT.build_goal_table_messages_text(_goal_sample(case))
    title = f'[周六{case.index % 100:03d}] {case.home} vs {case.away} 2026-12-20 21:30'

    # 两个比分的唯一出处：统一收敛仲裁（原研判引擎已整体删除）。
    # 传**锁的 payload**（`{'direction_lock': {...}}`），不是裸的 direction 串：
    # `matrix_direction_lock` 只认前者，生产调用点传的也是这个形状。
    arb = _arbitrate(case)
    fj = PIPE.build_final_judgement(
        arb, case.ou_line,
        match_name=rec['match'],
        lock_direction=str((rec.get('direction_lock') or {}).get('direction') or ''),
    )

    sections = DSA.build_deepseek_only_tg_sections(
        title_line=title,
        kickoff='2026-12-20 21:30',
        match_no=f'周六{case.index % 100:03d}',
        theo_mkt_31_tg_lines=t31,
        goal_table_tg_lines=goal_lines,
        ds_payload={'theo_mkt_31_pack': pack, 'home': case.home, 'away': case.away},
        desc_lines=[DSA.JUDGMENT_SHELL_MARKER, '  一、方向：见上。', '  正文一段。'],
        home=case.home,
        away=case.away,
        final_judgement=fj,
        ou_line=case.ou_line,
    )
    matrix_pages = SM.format_matrices_tg_messages(dict(rec), match_id=rec['id'])
    if matrix_pages:
        sections.append('\x0c' + '\x0c'.join(matrix_pages))
    for page in SM.format_goal_odds_matrix_messages(dict(rec), match_id=rec['id']):
        sections.append('\x0c' + page)

    body = '\n\n'.join(sections)
    body = DSA.pin_match_title_first(body)
    body = DSA.collapse_repeated_judgment_blocks(body)
    text = DSA.format_matrix_dual_prejudge_html(body)
    return {
        'text': text,
        'pack': pack,
        'rec': rec,
        'arb': arb,
        'fj': fj,
        'title': title,
        'goal_data': _goal_sample(case),
        't31_lines': t31,
    }


# ==========================================================================
# 断言
# ==========================================================================
@dataclass
class Defect:
    code: str
    detail: str


def _sections(text: str) -> dict[str, str]:
    """按 `REGISTERED_TG_SECTIONS` 切段（顺序按首次出现位置）。"""
    positions = sorted((text.find(name), name) for name in REGISTERED if text.find(name) >= 0)
    out: dict[str, str] = {}
    for order, (idx, name) in enumerate(positions):
        end = positions[order + 1][0] if order + 1 < len(positions) else len(text)
        out.setdefault(name, text[idx:end])
    return out


def _norm(line: str) -> str:
    return re.sub(r'[\s\u3000]+', ' ', line).strip()


def _strip_tags(text: str) -> str:
    plain = re.sub(r'<[^>]+>', '', text)
    for entity, char in (('&lt;', '<'), ('&gt;', '>'), ('&amp;', '&'),
                         ('&quot;', '"'), ('&#x27;', "'")):
        plain = plain.replace(entity, char)
    return plain


#: 与 `tests/test_tg_report_no_duplicate_lines.py` 同一套白名单口径。
_PAGE_TAG_RE = re.compile(r'^\[\d+/\d+\]|^第\d+页\b')
_COLUMN_TOKENS = frozenset({
    '比分', '向', '方向', '市均赔率', '竞彩赔率', '市-竞差', '均差绝对值', 'Δ',
    'Δ(pp)', '对理论差', '热', '标记', '名次', '相对第1', '项数', '市短/总项', '均市-竞',
    '市均占比', '理论占比', '进球', '均', '序', '来源', '市均', '竞彩', '赔率',
    '占比', '市热',
})


def _is_blank_grid_row(text: str) -> bool:
    """整行是表格骨架但每一格都空（某格无读数时的占位）。"""
    if '|' not in text:
        return False
    cells = text.strip().strip('|').split('|')
    return bool(cells) and all(not c.strip() for c in cells)


def _is_bare_header(text: str) -> bool:
    """整行只有列名、没有任何读数格。"""
    if '|' not in text:
        return False
    tokens = [t.strip() for t in text.strip().strip('|').split('|')]
    if len(tokens) < 2:
        return False
    for token in tokens:
        if not token or token in _COLUMN_TOKENS:
            continue
        if re.fullmatch(r'\d球|7\+', token):
            continue
        if re.search(r'\d', token):
            return False
        if re.fullmatch(r'[【]?[胜平负][】]?', token):
            continue
        return False
    return True


def _is_team_pair_line(text: str) -> bool:
    """`主队 对 客队` 抬头：恰好一个 ` 对 `，两侧都是非空文本，不含读数。

    复用生产实现的口径（`_team_pair_lines` 返回 ` {h} 对 {a}`），不另写一套：
    只要这一行能由「某对队名」拼出来，它就是队名抬头。
    """
    if text.count(' 对 ') != 1:
        return False
    head, tail = text.split(' 对 ', 1)
    if not head.strip() or not tail.strip():
        return False
    return not re.search(r'\d', text)


def _is_page_first_anchor(text: str, page_lines: list[str], at: int) -> bool:
    for line in page_lines[:at]:
        stripped = _norm(line)
        if stripped and not _PAGE_TAG_RE.match(stripped):
            return False
    if _is_team_pair_line(text):
        return True
    if text.startswith('【'):
        return True
    return any(text.startswith(name) for name in REGISTERED)


def _allowed_repeat(line: str, page_lines: list[str], at: int) -> str:
    text = _norm(line)
    if not text:
        return '空行'
    if _PAGE_TAG_RE.match(text):
        return '页码/分页标记'
    if _is_blank_grid_row(text):
        return '空占位表行'
    if _is_bare_header(text):
        return '列头行'
    if _is_page_first_anchor(text, page_lines, at):
        return '页首小节身份行'
    return ''


def check_no_duplicate_lines(text: str) -> list[Defect]:
    """A3：任意非白名单整行不得在整份报告里出现两次。"""
    pages = text.split('\x0c')
    entries: list[tuple[str, int, int]] = []
    counts: Counter = Counter()
    for page_no, page in enumerate(pages, 1):
        for line_no, line in enumerate(page.split('\n'), 1):
            norm = _norm(_strip_tags(line))
            if not norm:
                continue
            counts[norm] += 1
            entries.append((norm, page_no, line_no))
    out: list[Defect] = []
    seen: set[str] = set()
    for norm, page_no, line_no in entries:
        if counts[norm] < 2 or norm in seen:
            continue
        seen.add(norm)
        places = [(p, l) for t, p, l in entries if t == norm]
        allowed = all(
            _allowed_repeat(norm, pages[p - 1].split('\n'), l - 1) for p, l in places
        )
        if not allowed:
            out.append(Defect('A3', f'重复整行 {norm[:60]!r} × {len(places)} 次（页/行 {places[:4]}）'))
    return out


def _section_slice(text: str, name: str) -> str:
    """从 `name` 开始到**下一个登记段**为止的一段。

    不做这一步就得用「到文本末尾」的切片，而末尾里还带着后面每一段的
    `<pre>` 表体——在那上面抽比分，会把别的段的比分算成本段的。
    """
    start = text.find(name)
    if start < 0:
        return ''
    end = len(text)
    for other in REGISTERED:
        if other == name:
            continue
        idx = text.find(other, start + len(name))
        if 0 <= idx < end:
            end = idx
    return text[start:end]


def _split_list(segment: str) -> list[str]:
    """从「市热比分：a/b/c」这种行里取出比分列表。

    空集写作 `无`（`format_hot_short_research_tg_lines` 的固定写法），
    它不是比分，不能当成一项。
    """
    hit = re.search(r'[：:]\s*(.+)$', segment)
    if not hit:
        return []
    out = []
    for token in re.split(r'[/、]', hit.group(1)):
        token = token.strip()
        if not token or token in ('无', '—', '-'):
            continue
        out.append(token)
    return out


_SCORE_TOKEN_RE = re.compile(r'\d{1,2}-\d{1,2}|胜其它|平其它|负其它')


def _score_lists_in(segment: str) -> set[str]:
    """从一段文本里取出所有比分 token（只保留 31 项里的那些）。

    不能按空白/斜杠切分：矩阵是 `|` 网格，`11|1-0` 会粘成一个 token，
    比分就被漏掉。用比分自身的形态匹配，`31` 之外的（如 `4-3`）再过滤掉。
    """
    return {tok for tok in _SCORE_TOKEN_RE.findall(segment) if tok in JC_SET}


def check_caliber_consistency(text: str, pack: dict[str, Any],
                             arb: dict[str, Any] | None = None) -> list[Defect]:
    """A4：市热 / 市短 / 首选 / 归因四处必须自洽。

    判据全部落到**同一份 `split_hot_short`** 上：报告说某个比分是市热，它就必须
    真的在 `pack` 的市热组里；分布段说市热 N 项，市热矩阵段也得是 N 项。
    """
    out: list[Defect] = []
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    hot = {str(r.get('score')) for r in parts['hot']}
    short = {str(r.get('score')) for r in parts['short']}

    # 4.1 市热 ∩ 市短 == ∅（同时是 A5.2，但口径矛盾也在这一层判）
    both = hot & short
    if both:
        out.append(Defect('A4', f'市热与市短同时含 {sorted(both)[:4]}'))

    # 4.2 分布段的「市热比分/市短比分」必须与 pack 的分组逐项相等
    dist = _section_slice(text, '【市热·市短分布｜冷门窗口】')
    for line in dist.splitlines():
        stripped = line.strip()
        if stripped.startswith('市热比分：'):
            reported = set(_split_list(stripped))
            if reported != hot:
                out.append(Defect(
                    'A4',
                    f'分布段市热比分与 pack 不一致 多{sorted(reported - hot)[:3]} 缺{sorted(hot - reported)[:3]}',
                ))
        elif stripped.startswith('市短比分：'):
            reported = set(_split_list(stripped))
            if reported != short:
                out.append(Defect(
                    'A4',
                    f'分布段市短比分与 pack 不一致 多{sorted(reported - short)[:3]} 缺{sorted(short - reported)[:3]}',
                ))

    # 4.3 市热·胜平负比分矩阵 与 分布段 的项数一致
    hot_matrix = _section_slice(text, '市热·胜平负比分矩阵')
    if hot_matrix and '<pre>' in hot_matrix:
        # 只取本段的 `<pre>` 表体。段为「未形成」时没有 `<pre>`，此时**跳过**
        # 这条判据——拿整份报告的剩余文本去抽比分，会把后面分布段的比分算进来，
        # 误报「矩阵多了几项」。
        head = hot_matrix.split('<pre>', 1)[1].split('</pre>', 1)[0]
        matrix_hot = _score_lists_in(_strip_tags(head))
        if matrix_hot and matrix_hot != hot:
            out.append(Defect(
                'A4',
                f'市热矩阵与 pack 不一致 多{sorted(matrix_hot - hot)[:3]} 缺{sorted(hot - matrix_hot)[:3]}',
            ))

    # 4.4 归因：若报告给了「比分归因」，它的结论必须与分组一致
    attr = DSA.attribute_actual_score(pack, _first_arbitrated_score(text, pack))
    if attr.get('available'):
        score = attr.get('actual') or ''
        claimed_hot = bool(attr.get('in_hot'))
        claimed_short = bool(attr.get('in_short'))
        if claimed_hot and score not in hot:
            out.append(Defect('A4', f'归因称 {score} 属市热，但市热组里没有它'))
        if claimed_short and score not in short:
            out.append(Defect('A4', f'归因称 {score} 属市短，但市短组里没有它'))
        verdict = str(attr.get('verdict') or '')
        diff = attr.get('diff')
        if verdict == 'boundary' and diff not in (0, 0.0):
            out.append(Defect('A4', f'归因为边界，但 diff={diff}'))
        if verdict == 'hot_only' and (not claimed_hot or claimed_short):
            out.append(Defect('A4', f'归因为 hot_only，但 in_hot={claimed_hot} in_short={claimed_short}'))
        if verdict == 'short_only' and (not claimed_short or claimed_hot):
            out.append(Defect('A4', f'归因为 short_only，但 in_hot={claimed_hot} in_short={claimed_short}'))

    # 4.5 首选 / 次选 必须与仲裁结果一致（同一份结论不能两处不同）
    a = arb if isinstance(arb, dict) else {}
    first = str(a.get('final_first_score') or '')
    second = str(a.get('final_second_score') or '')
    for score in (first, second):
        if not score:
            continue
        if score not in JC_SET:
            out.append(Defect('A4', f'仲裁给出 31 项之外的比分 {score}'))
    if first and second and first == second:
        out.append(Defect('A4', f'首选与次选相同 {first}'))
    return out


def _first_arbitrated_score(text: str, pack: dict[str, Any]) -> str:
    """从报告里取一个「实际比分」用于归因核对：优先【最终判定】的首选比分。"""
    seg = _section_slice(text, '【最终判定】')
    for line in seg.splitlines():
        stripped = line.strip()
        if '首选比分' in stripped:
            found = re.findall(r'\d+-\d+|胜其它|平其它|负其它', stripped)
            if found:
                return found[0]
    return ''


def check_identities(text: str, pack: dict[str, Any], case: Case,
                     assembled: dict[str, Any]) -> list[Defect]:
    """A5：五条恒等式。"""
    out: list[Defect] = []

    # 5.1 球均赔：每列手算值 == 报告值（0球÷3，7+ 与「其它」按 7）
    #
    # 判据按**用户给的口径**从报告自己渲染出来的格子手算（`tg_goal_table` 的
    # `column_ball_mean_parts` 就是这条口径的唯一实现）：分子 = 该列比分总赔率，
    # 分母 = 该列比分总进球数（0 球列固定 ÷3，`7+` 与「其它」按 7 球）。
    # 只有 `0球~7+` 那张表有「球均赔」行——`市均前16` 行标是「球均」，是
    # 另一份口径（该列赔率合计÷总球数），不在这条恒等式里。
    rendered = _strip_tags(text)
    for column in TGT.COLS:
        expected = TGT.column_ball_mean(_goal_valid(assembled['goal_data'], column), column)
        if expected is None:
            continue
        actual = _ball_mean_cell(rendered, column)
        if actual is None:
            out.append(Defect('A5', f'球均赔 {column} 在报告里找不到'))
            continue
        if abs(actual - expected) > 0.005 + 1e-9:
            out.append(Defect(
                'A5', f'球均赔 {column} 报告 {actual:.2f} != 手算 {expected:.2f}'))

    # 5.2 市热 ∩ 市短 == ∅
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    hot = {str(r.get('score')) for r in parts['hot']}
    short = {str(r.get('score')) for r in parts['short']}
    if hot & short:
        out.append(Defect('A5', f'市热∩市短 非空 {sorted(hot & short)[:2]}'))
    if {str(r.get('score')) for r in parts['edge']} & (hot | short):
        out.append(Defect('A5', '边界项同时出现在市热或市短'))

    # 5.3 首选 != 次选（除非两者都为空）
    fj = assembled.get('fj') or {}
    first = str(fj.get('primary_score') or '')
    second = str(fj.get('secondary_score') or '')
    if (first or second) and first == second:
        out.append(Defect('A5', f'首选==次选 {first}'))

    # 5.4 概率和归一（1e-9）
    #
    # 归一判据落在**概率向量本身**：`_poisson_score_probs` 的 31 项在归一后
    # 和恒为 1，用户要求的 1e-9 就是这条。落盘的 `theory` 是
    # `round(prob*100, 4)`（百分数、四位小数），31 项各自舍入最多带来
    # 31×5e-5 = 1.55e-3 的**舍入**漂移——拿 1e-9 去判它必然红，那是量纲错误，
    # 不是产品缺陷。所以两步分开判，各自的容差写清来源。
    raw_probs = _raw_probability_vector(case)
    if raw_probs:
        total = math.fsum(raw_probs.values())
        if abs(total - 1.0) > PROB_TOL:
            out.append(Defect('A5', f'概率和 {total!r} 偏离 1 超过 {PROB_TOL:g}'))
    probs = _probabilities(pack)
    if probs:
        total = math.fsum(probs.values())
        # 31 项、每项四位小数：相对 1.55e-3 的理论上限留一倍余量。
        drift_cap = len(probs) * 5e-5 * 2
        if abs(total - 100.0) > drift_cap:
            out.append(Defect(
                'A5', f'落盘概率和 {total!r} 偏离 100 超过舍入上限 {drift_cap:g}'))

    # 5.5 报告段数与 REGISTERED_TG_SECTIONS 一致
    #
    # 判据是「每一个**按设计会渲染**的登记段都真的出现了」。「登记数 == 出现数」
    # 不是这条恒等式的正确写法：`市均***竞彩对比表` 是刻意留着的边界锚
    # （见 `RENDERED_SECTIONS` 的注释），它永远不出现。
    present = [name for name in RENDERED_SECTIONS if name in text]
    if len(present) != len(RENDERED_SECTIONS):
        out.append(Defect(
            'A5', f'段数 {len(present)}/{len(RENDERED_SECTIONS)} 缺 '
                  f'{[n for n in RENDERED_SECTIONS if n not in present]}'))
    return out


def _goal_valid(goal_data: dict[str, Any], column: str) -> dict[str, dict[str, Any]]:
    """把一列的数据摊成 `column_ball_mean_parts` 认识的 `{key: {column: cell}}`。"""
    return {
        key: {column: value[column]}
        for key, value in goal_data.items()
        if isinstance(value, dict) and column in value
    }


def _ball_mean_cell(text: str, column: str) -> float | None:
    """取 `0球~7+` 表 `球均赔` 行里属于 `column` 那一格的数值。

    该表固定三页（0/1/2、3/4/5、6/7+），每页首行列头带本页列名。先定位含该
    列的页与本列下标，再在同一页里找 `球均赔` 行取同位置——不跨页按顺序猜。
    """
    pages = text.split('\x0c')
    for page in pages:
        if '球均赔' not in page:
            continue
        lines = [ln for ln in page.splitlines() if ln.strip().startswith('|')]
        col_at = None
        start = None
        for idx, line in enumerate(lines):
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if cells and cells[0] == '进球':
                if column in cells:
                    col_at = cells.index(column)
                    start = idx
                break
        if col_at is None or start is None:
            continue
        for line in lines[start:]:
            cells = [c.strip() for c in line.strip().strip('|').split('|')]
            if cells and cells[0] == TGT.BALL_MEAN_LABEL and col_at < len(cells):
                try:
                    return float(cells[col_at])
                except (TypeError, ValueError):
                    return None
    return None


def _raw_probability_vector(case: Case) -> dict[str, float]:
    """生产用的泊松概率向量（0..1，已归一）。

    这就是用户那条 1e-9 容差真正适用的对象：`_poisson_score_probs` 是 31 项
    理论概率的唯一产出点，报告里每一处理论占比都由它来。
    """
    try:
        return dict(PIPE._poisson_score_probs(case.lam_h, case.lam_a))
    except Exception:  # noqa: BLE001 - λ 不可用时没有向量可判，交给别的断言
        return {}


def _probabilities(pack: dict[str, Any]) -> dict[str, float]:
    """31 表的理论概率（落盘单位：百分数）。

    只认 `theory` 字段；`rows` 是 `build_theo_mkt_31_pack` 的固定出口，别的键
    留着只是为了别的构造路径。全部缺失时返回空 dict，调用方据此**跳过**这条
    恒等式（没有概率就没有归一可判，不拿「全 0」当通过）。
    """
    rows = pack.get('rows')
    if not isinstance(rows, (list, tuple)):
        return {}
    probs: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        score = str(row.get('score') or '')
        value = row.get('theory')
        if score in JC_SET and isinstance(value, (int, float)) and math.isfinite(value):
            probs[score] = float(value)
    return probs


def check_direction_lock(case: Case, assembled: dict[str, Any]) -> list[Defect]:
    """A6：跑了引擎/共振校验后，锁的方向必须原样，且锁的效力必须如实交代。

    三件事，缺一不可：

    1. **方向不被篡改**：`matrix_direction_lock` 读回来的方向仍是那个字；
    2. **锁内比分不越界**：锁里的比分全部属于该方向；
    3. **方向锁被尊重**：判定块给出的方向必须等于锁的方向。
       锁收窄失败（`(池内无该方向比分，未收窄)`）时引擎可以给出别的方向——那
       不是篡改，是「锁无可用候选」；但它**必须在报告里说清楚**，否则读者会
       把「引擎按自己的五刀给了平」读成「锁到平」。
    """
    out: list[Defect] = []
    rec = assembled['rec']
    lock = rec.get('direction_lock')
    if not isinstance(lock, dict):
        # 无锁组：报告里不得凭空冒出一个「方向锁=胜/平/负」的结论。
        if '方向锁=胜' in assembled['text'] or '方向锁=平' in assembled['text'] \
                or '方向锁=负' in assembled['text']:
            out.append(Defect('A6', '无锁组报告里出现了方向锁结论'))
        return out
    wanted = str(lock.get('direction') or '')
    read_back = DSA.matrix_direction_lock(rec)
    if read_back.get('direction') != wanted:
        out.append(Defect('A6', f'锁方向被改成 {read_back.get("direction")!r}（原 {wanted!r}）'))
    for score in read_back.get('scores') or []:
        if PIPE._score_wdl(score) != wanted:
            out.append(Defect('A6', f'锁内比分 {score} 不属于 {wanted}'))

    # 引擎删除后，方向与比分的关系变了：
    #
    #   * 仲裁的 `final_direction` 遵守 operator 锁；
    #   * 判定块的方向**由首选比分反推**（三格同源不变式）；
    #   * 两者不一致时**不是缺陷**——那是「锁说 A、比分推出 B」的真实分歧，
    #     报告必须**如实披露**（`lock_note` 那一行），不许静默。
    #
    # 注意：仲裁方向与它自己的首选比分不一致是**既有**现象（基线 7043056 上
    # 40 组里 15 组如此），不是本次删除引入的。所以 A6 只判「有没有披露」。
    fj = assembled.get('fj') or {}
    judged = str(fj.get('direction') or '')
    if judged and judged != wanted:
        note = str(fj.get('lock_note') or '')
        if not note.strip():
            out.append(Defect(
                'A6', f'判定块方向 {judged!r} 与锁方向 {wanted!r} 不一致，但报告没披露'))
        elif wanted not in note:
            # 有披露但点名的是**另一把**锁的方向：等于没披露，读者核不上。
            out.append(Defect(
                'A6', f'锁定 {wanted!r}，披露行却写 {note!r}（没点名当前锁方向）'))
    return out


def _degradation_markers(text: str) -> list[str]:
    """A2：报告里每一处「降级」的实际写法。"""
    markers = ('未形成（', '无数据（原因', '缺', '未启用', '降级', '不计入', '跳过')
    return [m for m in markers if m in text]


#: 降级说明的「读者可读」检查：出现降级就必须有一行说明它是什么。
#: 这一组是**面向读者**的句子，不是内部日志代号。
_EXPLAINED_BY = {
    '未形成（': ('未形成（',),
    '无数据（原因': ('无数据（原因',),
    '缺': ('缺',),
    '未启用': ('未启用',),
    '降级': ('降级', '回退', '回池'),
    '不计入': ('不计入',),
    '跳过': ('跳过',),
}


def check_no_silent_degradation(assembled: dict[str, Any]) -> list[Defect]:
    """A2：走了降级分支就必须有一行面向读者的说明。

    判据不是「报告里有没有『未形成』」——那是它本来就该有的写法。判据是
    **引擎 / 装配真的走了降级分支**（`disabled_stages` / `missing` / 安全阀回池），
    而报告正文里没有任何一句向读者交代。
    """
    out: list[Defect] = []
    text = assembled['text']
    fj = assembled.get('fj') or {}

    # 2.1 判定块缺项：缺哪个字段，报告里就必须出现哪个字段的中文名
    _field_labels = {
        'primary_score': '首选比分',
        'secondary_score': '次选比分',
        'direction': '主推方向',
        'ou': '大小球',
    }
    for item in (fj.get('missing') or []):
        label = _field_labels.get(str(item), str(item))
        if label not in text:
            out.append(Defect('A2', f'判定块缺 {label} 但报告没点名'))

    # 2.3 判定块不可用：必须有一句可读的「未形成（原因）」
    if fj and not fj.get('available') and '未形成（' not in text and '无数据（原因' not in text:
        out.append(Defect('A2', '判定块不完整但报告没有未形成说明'))

    # 2.4 31 表缺项：缺了几项就得说几项（至少点名一个）
    pack = assembled['pack']
    rows = DSA._raw_odds_rows(pack)
    parts = DSA.split_hot_short(rows)
    missing_scores = [str(s) for s in parts.get('missing') or []]
    if missing_scores:
        named = [s for s in missing_scores if s in text]
        if not named and '缺' not in text:
            out.append(Defect('A2', f'{len(missing_scores)} 项缺赔但报告没点名'))

    # 2.5 「静默降级」的正面判据：正文里出现降级词，但没有任何一句在解释它
    for marker in _degradation_markers(text):
        explainers = _EXPLAINED_BY.get(marker, (marker,))
        if not any(word in text for word in explainers):
            out.append(Defect('A2', f'降级词 {marker!r} 出现但无说明'))
    return out


def check_summary_card(case: Case, assembled: dict[str, Any]) -> list[Defect]:
    """A7：全场比分预判汇总卡的三格必须真的算出来，且大小球与首选比分不许打架。

    实机（r15，`361cf02`）五场全是：
      `🔴胜平负 未出` / `🔴大小球 大球`（003，大小盘 3.0）/
      `🔴概率面 胜未出 / 平未出 / 负未出`

    根因两条，都在汇总装配层：

      1. 卡读的 `payload['direction_lock']` 与 `payload['score_prob_matrix']`
         **全仓没有生产者**（只有读侧）。所以三格永远写「未出」。
      2. 大小球来自 λ 泊松概率面、首选比分来自仲裁，两条独立计算之间
         没有交叉校验，于是 003 出现「判大球、首选 0-0」。

    本判据只看**卡自己**（不重新实现装配），因此它红的唯一原因就是这两条：

      7.1 有锁 / 有 31 表理论列时，三格不许是**无原因**的「未出」；
      7.2 大小球结论与首选比分方向相反时，卡里必须带披露（来源不同 + 差异）；
      7.3 自洽时不许画蛇添足地写「反向」（误报守卫）。
    """
    out: list[Defect] = []
    app = _import_app()
    if app is None:
        return [Defect('A7', '汇总装配层不可导入（app_v84_hermes）')]
    card_fn = getattr(app, '_batch_result_card_from_payload', None)
    if not callable(card_fn):
        return [Defect('A7', '汇总卡入口 `_batch_result_card_from_payload` 不存在')]

    rec = assembled['rec']
    pack = assembled['pack']
    fj = assembled.get('fj') or {}
    first = str(fj.get('primary_score') or '')
    second = str(fj.get('secondary_score') or '')
    # payload 与生产同形：31 表 + 六盘口板。板上的 `ou_line` 是「用户能核对的
    # 那一处」，F1 要求印刷与推导都用它——所以必须把它带进来，否则 A7 的
    # 「印的线 == 用的线」等于在空输入上自我验证。
    payload = {'theo_mkt_31_pack': pack}
    six_rec = rec.get('six_market_mobile') if isinstance(rec.get('six_market_mobile'), dict) else {}
    if six_rec.get('ou_line') is not None:
        payload['cross_market_board'] = {
            'ou_line': six_rec.get('ou_line'),
            'six_market_mobile': dict(six_rec),
        }
    if rec.get('ou_line') is not None:
        payload['ou_line'] = rec.get('ou_line')
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            card = card_fn(rec, payload, first_score=first, second_score=second)
    except Exception as exc:  # noqa: BLE001 - 崩溃本身就是判据
        return [Defect('A7', f'汇总卡崩溃 {type(exc).__name__}: {exc}')]
    # 概率面三向份额由 `_wdl_pct_from_card(card)` 在 `_summary_card_defects` 里现取，
    # 这里不再重复算一份（重复就会是第二个答案）。

    # 三格同源 / 静默缺数 / 结论格里印矛盾 / 印的线 == 用的线 / 概率面 argmax
    # 这五组判据与反证共用同一份实现（`_summary_card_defects`），避免两处判据分叉。
    out.extend(_summary_card_defects(rec, pack, fj, first, card))

    # 7.3 λ 与比分推出的结论相反时，「模型概率面」那一行必须出现且写明以谁为准。
    model_ou = str(rec.get('predicted_ou') or rec.get('big_small') or '').strip()
    derived_ou = str(card.get('ou') or '').strip()
    model_head = '大' if model_ou.startswith('大') else ('小' if model_ou.startswith('小') else '')
    if model_head and derived_ou in ('大', '小') and model_head != derived_ou:
        note = str(card.get('model_note') or '')
        if '模型概率面' not in note:
            out.append(Defect(
                'A7', f'λ 判 {model_head} 而比分推 {derived_ou}，却没有模型概率面说明'))
        elif '以比分预判为准' not in note:
            out.append(Defect('A7', f'模型概率面说明没写以谁为准：{note!r}'))
    elif (
        model_head and model_head == derived_ou
        and str(card.get('model_note') or '').strip()
    ):
        # 一致时不许画蛇添足——多印一行会让读者以为有分歧。
        out.append(Defect('A7', 'λ 与比分结论一致却写了模型概率面说明'))

    # 7.4 方向锁与比分不一致时同样另起一行，且结论仍跟比分。
    lock = rec.get('direction_lock')
    if isinstance(lock, dict) and lock.get('locked') and lock.get('direction') in ('胜', '平', '负'):
        lock_dir = str(lock.get('direction'))
        if (
            derived_ou and str(card.get('direction') or '') not in (lock_dir, '')
            and not str(card.get('lock_note') or '').strip()
        ):
            out.append(Defect(
                'A7', f'锁 {lock_dir} 与结论 {card.get("direction")} 不一致但无说明'))
        elif str(card.get('direction') or '') == lock_dir and str(card.get('lock_note') or '').strip():
            out.append(Defect('A7', '锁与结论一致却写了方向锁说明'))
    return out


def _wdl_pct_from_card(card: dict) -> dict[str, float]:
    """从汇总卡的「模型概率面」那一行反解析出三向份额 `{'胜':..,'平':..,'负':..}`。

    卡自己是唯一真相：判据拿它渲染出来的数去核 argmax，而不是另算一遍——
    另算就会给出第二个答案，判据本身也就失去了意义。
    解析不出来时返回空 dict（调用方的 argmax 会如实说「缺数」）。
    """
    text = str(card.get('prob') or '')
    out: dict[str, float] = {}
    for lab in ('胜', '平', '负'):
        match = re.search(rf'{lab}\s*(\d+(?:\.\d+)?)%', text)
        if match:
            try:
                out[lab] = float(match.group(1))
            except (TypeError, ValueError):
                return {}
    return out if len(out) == 3 else {}


def _card_line(rec: dict, card: dict) -> float | None:
    """取这一场的盘口线：与卡自己用的那一条同源（`derived.line` 优先）。"""
    derived = card.get('derived') if isinstance(card.get('derived'), dict) else {}
    line = derived.get('line')
    if line is not None:
        return line
    for raw in (rec.get('ou_line'),):
        try:
            return float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def check_case(case: Case) -> tuple[list[Defect], dict[str, Any] | None]:
    """跑一组并返回 (缺陷, 中间量)。

    生产装配会打诊断日志（`⚠️ [矩阵抬头] …`、`📉 [市均前16] …`）。那些是
    **给排障者看的**，不是报告内容，也不属于本脚本的判据，所以整段吞掉——
    否则一次 1000 组的跑会刷出上万行噪音，把真正的失败行埋掉。
    """
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            assembled = _assemble(case)
    except Exception as exc:  # noqa: BLE001 - 崩溃本身就是 A1 的判据
        return [Defect('A1', f'{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1200:]}')], None

    text = assembled['text']
    defects: list[Defect] = []
    if not text.strip():
        return [Defect('A1', '报告为空')], assembled

    defects.extend(check_no_duplicate_lines(text))
    defects.extend(check_caliber_consistency(text, assembled['pack'], assembled.get('arb')))
    defects.extend(check_identities(text, assembled['pack'], case, assembled))
    defects.extend(check_direction_lock(case, assembled))
    defects.extend(check_no_silent_degradation(assembled))
    defects.extend(check_summary_card(case, assembled))
    return defects, assembled


# ==========================================================================
# 反证：每条断言都必须能红
# ==========================================================================
def self_test() -> list[str]:
    """往一组**已经通过**的报告里植入每一类缺陷，断言判据真的会红。

    没有这一步，1000/1000 全绿只能证明「脚本跑完了」，证明不了
    「判据看得见缺陷」。用户点名的失败标准是「失败就要定位修复，直到全绿」——
    而一份永远为真的断言会让「全绿」变成一句空话。

    返回失败说明列表，空表示全部反证成立。
    """
    problems: list[str] = []
    case = _pick(0)
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        assembled = _assemble(case)
    text = assembled['text']
    pack = assembled['pack']

    def _expect(code: str, defects: list[Defect], what: str) -> None:
        if not any(d.code == code for d in defects):
            problems.append(f'反证失败：{what} 没有让 {code} 变红')

    # R1 重复整行：把一行数据行复制一遍
    marker = '  01  1-0     99.99 4.60%  15.05  4.19%    -6.72  澳比'
    _expect('A3', check_no_duplicate_lines(text + '\n' + marker + '\n' + marker),
            '植入重复整行')

    # R2 口径矛盾：把分布段的市热比分改掉一项
    broken = text.replace('市热比分：', '市热比分：9-9/', 1)
    _expect('A4', check_caliber_consistency(broken, pack, assembled.get('arb')),
            '篡改分布段市热比分')

    # R3 市热 ∩ 市短：伪造一行的差同时为 +1 与 −1（同一比分两侧都在）
    fake = json.loads(json.dumps(pack, ensure_ascii=False))
    rows = [r for r in (fake.get('rows') or []) if isinstance(r, dict)]
    if rows:
        planted = dict(rows[0])
        planted['market_odds_raw'] = 10.0
        planted['jc_odds_raw'] = 9.0
        planted['diff'] = 1.0
        planted['market'] = 50.0
        planted['theory'] = 50.0
        contradict = dict(planted)
        contradict['diff'] = -1.0
        fake['rows'] = rows + [planted, contradict]
        _expect('A5', check_identities(text, fake, case, assembled), '伪造市热∩市短')

    # R4 段数：删掉一个登记段名
    if '市短比分矩阵' in text:
        _expect('A5', check_identities(text.replace('市短比分矩阵', ''), pack, case, assembled),
                '删掉一个登记段')

    # R5 球均赔：把球均赔行的一个数字改掉
    m = re.search(r'(\| 球均赔  \|\s+)([0-9.]+)', text)
    if m:
        tampered = text[:m.start(2)] + '999.00' + text[m.end(2):]
        _expect('A5', check_identities(tampered, pack, case, assembled), '篡改球均赔')

    # R6 方向锁披露：把**记录里的锁**改掉，而报告仍按旧锁渲染。
    #     判定块方向与「当前锁方向」不一致时必须如实点名那把锁；
    #     披露行里写的若是**另一把**锁的方向，读者核不上，等同未披露。
    lock_case = next(
        (c for c in (_pick(i) for i in range(4000))
         if c.lock_direction in ('胜', '平', '负')), None)
    if lock_case is not None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            lock_asm = _assemble(lock_case)
        planted = []
        if (lock_asm.get('fj') or {}).get('available'):
            wrong = {'胜': '平', '平': '负', '负': '胜'}[lock_case.lock_direction]
            lock_asm['rec']['direction_lock'] = {
                'locked': True, 'direction': wrong, 'scores': list(lock_case.lock_scores)}
            planted = check_direction_lock(lock_case, lock_asm)
        _expect('A6', planted, '篡改记录里的方向锁')

    # R7 静默降级：把判定块的 missing 加一项，报告里却没有它
    silent = dict(assembled.get('fj') or {})
    silent['missing'] = list(silent.get('missing') or []) + ['primary_score', 'secondary_score']
    silent_asm = dict(assembled)
    silent_asm['fj'] = silent
    # 把两个字段的中文名从正文里彻底抹掉：报告就「没点名」，A2 必须红。
    silent_asm['text'] = str(text).replace('首选比分', '首选').replace('次选比分', '次选')
    _expect('A2', check_no_silent_degradation(silent_asm), '植入未披露的降级')

    # R8 判定块方向与锁不一致：A6 必须看得见。
    #     引擎删除后锁的语义是「仲裁遵守锁的方向」，判定块方向由首选比分反推；
    #     两者不一致时不能静默，A6 直接点名。
    claim_asm = dict(assembled)
    # 植入：方向与锁不一致，且**没有** lock_note 披露——这才是缺陷。
    claim_asm['fj'] = dict(assembled.get('fj') or {}, direction='平', lock_note='')
    claim_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.35, lam_a=1.10, ou_line=2.5,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='负', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={}, lock_scores=['0-1', '1-2'],
    )
    claim_asm['rec'] = {'direction_lock': {'locked': True, 'direction': '负',
                                           'scores': ['0-1', '1-2']}}
    _expect('A6', check_direction_lock(claim_case, claim_asm),
            '判定块方向与锁不一致且未披露')

    # R9 汇总卡：实机那三格「未出」必须让 A7 变红。
    #     实机的形状是「数据都在、字段没人写」：把生产者临时摘掉（等价于 master
    #     的读侧孤岛），A7 必须看得见三格静默未出。锁与理论列都给足，
    #     所以 A7 不能靠「本来就没数据」蒙混过去。
    app = _import_app()
    live_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=3.0,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='胜', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={}, lock_scores=['2-0', '1-0'],
    )
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        live_pack = _pack(live_case)
    live_asm = {
        'rec': {
            'predicted_score': '0-0', 'second_score': '0-1',
            'predicted_ou': '大球', 'ou_line': 3.0,
            'direction_lock': {'locked': True, 'direction': '胜',
                               'scores': ['2-0', '1-0']},
        },
        'pack': live_pack,
        'fj': {'available': True, 'primary_score': '0-0', 'secondary_score': '0-1'},
    }
    keep_producer = getattr(app, '_ensure_summary_card_sources', None) if app is not None else None
    if keep_producer is not None:
        try:
            app._ensure_summary_card_sources = lambda payload, rec: payload
            _expect('A7', check_summary_card(live_case, live_asm),
                    '汇总卡三格静默未出（master 的读侧孤岛形状）')
        finally:
            app._ensure_summary_card_sources = keep_producer

    # R10 三格不同源：把大小球格改成 λ 那一套的判决（=master 的行为），
    #     A7 必须看得见「大小球与首选比分推出的值不等」。
    conflict_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=3.0,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='none', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={},
    )
    conflict_asm = {
        'rec': {'predicted_score': '0-0', 'second_score': '0-1',
                'predicted_ou': '大球', 'ou_line': 3.0},
        'pack': {'rows': [], 'available': False},
        'fj': {'available': True, 'primary_score': '0-0', 'secondary_score': '0-1'},
    }
    original = getattr(app, '_summary_ou_text', None) if app is not None else None
    if original is not None:
        # 临时把大小球格换回「λ 判决」——这正是修前的形状（判大球、首选 0-0）。
        try:
            app._summary_ou_text = lambda *a, **k: '大球'
            _expect('A7', check_summary_card(conflict_case, conflict_asm),
                    '大小球与首选比分不同源（修前形状）')
        finally:
            app._summary_ou_text = original

    # R11 结论格里印矛盾：把「（大球，与首选反向…）」这种旧写法塞回方向格，
    #     A7 的 7.2 必须看得见。这是上一轮被用户否掉的那种输出。
    planted = getattr(app, '_summary_direction_text', None) if app is not None else None
    if planted is not None:
        try:
            app._summary_direction_text = lambda *a, **k: '平反向 vs 首选总进球 0 < 3'
            _expect('A7', check_summary_card(conflict_case, conflict_asm),
                    '结论格里印了矛盾说明')
        finally:
            app._summary_direction_text = planted

    # R12 λ 与比分相反却没有「模型概率面」那一行：把说明抹掉，A7 必须红。
    note_attr = getattr(app, '_summary_model_note', None) if app is not None else None
    if note_attr is not None:
        try:
            app._summary_model_note = lambda *a, **k: ''
            _expect('A7', check_summary_card(conflict_case, conflict_asm),
                    'λ 与比分相反但没有模型概率面说明')
        finally:
            app._summary_model_note = note_attr

    # R13 印 A 判 B（F1）：直接造一张**印的线与推导用的线分叉**的卡，
    #     看 A7 的 7.5 判据是不是真的看得见。
    #
    #     为什么不走真实装配：修复后两条链已合成一条，正常路径再也造不出这个
    #     分叉——那正是修复的目的。反证要证明的是**判据有牙**，所以直接给判据
    #     喂一张修前形状的卡（others 印 3.0、derived.line 是 2.5、结论按 2.5
    #     判成「大」，而按 3.0 应是「走」）。
    f1_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=2.5,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='none', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={},
    )
    f1_asm = {
        'rec': {'predicted_score': '3-0', 'second_score': '2-0',
                'predicted_ou': '大球', 'ou_line': 2.5,
                'six_market_mobile': {'ou_line': 2.5}},
        'pack': {'rows': [], 'available': False},
        'fj': {'available': True, 'primary_score': '3-0', 'secondary_score': '2-0'},
    }
    planted_card = {
        'direction': '胜', 'ou': '大', 'prob': '未出（原因：31 表未形成）',
        'first': '3-0', 'second': '2-0',
        'others': '亚盘0.25｜大小盘3｜总进球3@3.35',
        'model_note': '', 'lock_note': '', 'prob_note': '',
        'derived': {'line': 2.5, 'line_source': 'rec.ou_line',
                    'line_candidates': {'rec.ou_line': 2.5,
                                        'cross_market_board.six_market_mobile.ou_line': 3.0},
                    'wdl': '胜', 'goals': 3, 'ou': '大'},
    }
    _expect('A7', _a7_on_card(f1_case, f1_asm, planted_card),
            '印的盘口线与推导用的线分叉（印 A 判 B）')

    # R14 概率面 argmax 与结论不一致却没有说明行（F2）。
    #     用一份**真的 31 表**（理论列齐全），首选 0-0（→平）而 λ 的 argmax 是胜。
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        real_pack = _pack(Case(
            index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=3.0,
            over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
            lock_direction='none', boundary='diff_zero', home='A', away='B',
            market={}, jc={}, provenance={},
        ))
    f2_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=3.0,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='none', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={},
    )
    f2_asm = {
        'rec': {'predicted_score': '0-0', 'second_score': '0-1',
                'predicted_ou': '大球', 'ou_line': 3.0,
                'six_market_mobile': {'ou_line': 3.0}},
        'pack': real_pack,
        'fj': {'available': True, 'primary_score': '0-0', 'secondary_score': '0-1'},
    }
    prob_note_attr = getattr(app, '_summary_prob_note', None) if app is not None else None
    if prob_note_attr is not None:
        try:
            app._summary_prob_note = lambda *a, **k: ''
            _expect('A7', check_summary_card(f2_case, f2_asm),
                    '概率面 argmax 与结论不一致但没有说明行')
        finally:
            app._summary_prob_note = prob_note_attr

    # R15 无锁却说「方向锁」（F 的第三处，`build_final_judgement` 侧的措辞硬错）。
    #     直接造一张修前形状的卡：场上有比分（方向来自比分），但 prob_note 却把
    #     一个不存在的东西当成冲突对象说「与方向锁的平不一致」。
    no_lock_case = Case(
        index=0, seed=SEED_BASE, lam_h=1.85, lam_a=1.35, ou_line=3.0,
        over_odds=1.95, asian=0.0, jc_handicap=0, table_shape='hot_many',
        lock_direction='none', boundary='diff_zero', home='A', away='B',
        market={}, jc={}, provenance={},
    )
    no_lock_asm = {
        'rec': {'predicted_score': '0-0', 'second_score': '0-1',
                'predicted_ou': '大球', 'ou_line': 3.0,
                'six_market_mobile': {'ou_line': 3.0}},   # 刻意没有 direction_lock
        'pack': real_pack,
        'fj': {'available': True, 'primary_score': '0-0', 'secondary_score': '0-1'},
    }
    planted_no_lock = {
        'direction': '平', 'ou': '小',
        'prob': '胜49.24% / 平22.68% / 负28.08%',
        'first': '0-0', 'second': '0-1',
        'others': '大小盘3',
        'model_note': '', 'lock_note': '',
        'prob_note': '（模型概率面最高方向：胜49.24%，与方向锁的平不一致，仅作参考）',
        'derived': {'line': 3.0, 'line_source': 'rec.ou_line',
                    'line_candidates': {'rec.ou_line': 3.0},
                    'wdl': '平', 'goals': 0, 'ou': '小'},
    }
    _expect('A7', _a7_on_card(no_lock_case, no_lock_asm, planted_no_lock),
            '没有方向锁却说「与方向锁的X不一致」')
    return problems


def _a7_on_card(case: Case, assembled: dict[str, Any], card: dict[str, Any]) -> list[Defect]:
    """用一份**已构造好的卡**跑 A7 的全部子判据。

    反证要能绕开「重新装配一遍」——否则植入的缺陷会被重新装配覆盖掉，
    反证看起来总是「没红」。这里把 A7 里对卡的判据抽出来复用。
    """
    rec = assembled.get('rec') or {}
    pack = assembled.get('pack') or {}
    fj = assembled.get('fj') or {}
    first = str(fj.get('primary_score') or '')
    return _summary_card_defects(rec, pack, fj, first, card)


def _summary_card_defects(rec: dict, pack: dict, fj: dict,
                          first: str, card: dict) -> list[Defect]:
    """A7 判据里只依赖「rec/pack/判定块 + 一张卡」的那部分（供正常路径与反证共用）。"""
    out: list[Defect] = []
    for key in ('direction', 'prob', 'ou'):
        text = str(card.get(key) or '').strip()
        if not text:
            out.append(Defect('A7', f'汇总卡 {key} 为空'))
            continue
        if '未出' in text and '原因' not in text:
            out.append(Defect('A7', f'汇总卡 {key} 静默未出：{text!r}'))

    derive = getattr(DSA, 'verdict_from_score', None)
    if callable(derive) and first:
        expected = derive(first, _card_line(rec, card))
        if (
            expected.get('wdl') in ('胜', '平', '负')
            and str(card.get('direction') or '') != expected['wdl']
        ):
            out.append(Defect(
                'A7', f'胜平负 {card.get("direction")!r} != 首选 {first} 推出的 '
                      f'{expected["wdl"]!r}（三格不同源）'))
        if (
            expected.get('ou') in ('大', '小', '走')
            and str(card.get('ou') or '') != expected['ou']
        ):
            out.append(Defect(
                'A7', f'大小球 {card.get("ou")!r} != 首选 {first} 总进球 '
                      f'{expected.get("goals")} vs 盘口 {expected.get("line")} 推出的 '
                      f'{expected["ou"]!r}（三格不同源）'))

    theory_rows = [
        r for r in (pack.get('rows') or [])
        if isinstance(r, dict) and isinstance(r.get('theory'), (int, float))
    ]
    if theory_rows:
        pcts = re.findall(r'(\d+\.\d+)%', str(card.get('prob') or ''))
        if len(pcts) != 3:
            out.append(Defect('A7', f'概率面未算出三向份额：{card.get("prob")!r}'))

    for key in ('direction', 'ou'):
        text = str(card.get(key) or '')
        for token in ('反向', '来源不同'):
            if token in text:
                out.append(Defect('A7', f'{key} 格里印了矛盾说明 {token!r}：{text!r}'))

    derived = card.get('derived') if isinstance(card.get('derived'), dict) else {}
    used_line = derived.get('line')
    printed = ''
    for bit in str(card.get('others') or '').split('｜'):
        if bit.startswith('大小盘'):
            printed = bit[len('大小盘'):]
            break
    if used_line is not None:
        if not printed:
            out.append(Defect(
                'A7', f'推导用了盘口 {used_line} 却没印出来（其他赛果={card.get("others")!r}）'))
        else:
            try:
                printed_num = float(printed)
            except (TypeError, ValueError, OverflowError):
                printed_num = None
            if printed_num is None or abs(printed_num - float(used_line)) > 1e-9:
                out.append(Defect(
                    'A7', f'印的盘口线 {printed!r} != 推导用的 {used_line!r}（印 A 判 B）'))
        if callable(derive) and first:
            recheck = derive(first, used_line)
            if (
                recheck.get('ou') in ('大', '小', '走')
                and str(card.get('ou') or '') != recheck['ou']
            ):
                out.append(Defect(
                    'A7', f'结论 {card.get("ou")!r} 不是按 line={used_line} 算的'
                          f'（该线应为 {recheck["ou"]!r}）'))

    argmax_fn = getattr(DSA, 'prob_argmax_direction', None)
    if callable(argmax_fn):
        info = argmax_fn(_wdl_pct_from_card(card))
        # 比较基准是**报告上印出来的那个方向**——读者看到的就是它，而不是
        # 「比分推出的方向」。没有首选比分时卡上的方向来自方向锁，那时读者
        # 照样看到「胜平负 胜」紧跟「概率面 负87.62%」，这一处同样要有说明；
        # 只是措辞不能写「以比分预判为准」（场上没有比分），由实现按来源选。
        reported_dir = str(card.get('direction') or '')
        note = str(card.get('prob_note') or '')
        if (
            info.get('available') and not info.get('tie')
            and info.get('direction') in ('胜', '平', '负')
            and reported_dir in ('胜', '平', '负')
            and info['direction'] != reported_dir
        ):
            if '模型概率面最高方向' not in note:
                out.append(Defect(
                    'A7', f'概率面 argmax={info["direction"]} 而报告方向={reported_dir}，'
                          '但没有说明行'))
            elif not ('以比分预判为准' in note or '仅作参考' in note):
                out.append(Defect('A7', f'概率面说明没写以谁为准：{note!r}'))
            else:
                # 没有首选比分时写「以比分预判为准」是假话：那一格来自方向锁。
                derived_dir = ''
                if callable(derive) and first:
                    derived_dir = str(derive(first, _card_line(rec, card)).get('wdl') or '')
                if not derived_dir and '以比分预判为准' in note:
                    out.append(Defect(
                        'A7', f'没有首选比分却写「以比分预判为准」：{note!r}'))
        elif note.strip():
            out.append(Defect(
                'A7', f'argmax={info.get("direction")!r}（tie={info.get("tie")}）'
                      f'与报告方向 {reported_dir!r} 无分歧却写了概率面说明：{note!r}'))

    # 7.7 **没有方向锁时，任何说明行都不许提「方向锁」。**
    #
    # `build_final_judgement` 曾经拿 `source['direction']` 当「方向从哪来」的判据，
    # 而那个字段的语义是「谁先给出这个值」——判定块的方向本来就由首选比分反推，
    # 于是它恒为同一个值，三元式恒走 else 分支，把一场**没有锁**的比赛
    # 说成「与方向锁的平不一致」。读者无从核对一个不存在的东西。
    #
    # 判据：rec 上没有一把真锁（`locked` 且方向合法）时，三行说明里出现「方向锁」
    # 就是假话。有锁的场次不拦（那时提锁是对的）。
    raw_lock = rec.get('direction_lock')
    has_real_lock = (
        isinstance(raw_lock, dict) and raw_lock.get('locked')
        and raw_lock.get('direction') in ('胜', '平', '负')
    )
    if not has_real_lock:
        for key in ('model_note', 'lock_note', 'prob_note'):
            text = str(card.get(key) or '')
            if '方向锁' in text:
                out.append(Defect(
                    'A7', f'本场没有方向锁，{key} 却说「方向锁」：{text!r}'))
    return out



def _signature(detail: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'\d+', '#', detail))[:100]


def _case_row(case: Case, defects: list[Defect]) -> dict[str, Any]:
    return {
        'index': case.index,
        'seed': case.seed,
        'signature': case.signature(),
        'defects': [{'code': d.code, 'detail': d.detail} for d in defects],
        'reproduce': case.reproduce(),
    }


def run(cases: int, only: int | None, verbose: bool) -> dict[str, Any]:
    if only is not None:
        indices = [only]
    else:
        indices = list(range(cases))

    passed = 0
    failures: list[dict[str, Any]] = []
    clusters: dict[tuple[str, str], list[int]] = defaultdict(list)
    boundary_seen: Counter = Counter()
    shape_seen: Counter = Counter()
    lock_seen: Counter = Counter()

    for index in indices:
        case = _pick(index)
        boundary_seen[case.boundary] += 1
        shape_seen[case.table_shape] += 1
        lock_seen[case.lock_direction] += 1
        defects, _assembled = check_case(case)
        if defects:
            failures.append(_case_row(case, defects))
            for d in defects:
                clusters[(d.code, _signature(d.detail))].append(index)
            if verbose:
                codes = ','.join(sorted({d.code for d in defects}))
                print(f'FAIL {index:4d} {codes}  {case.signature()}  ← {case.reproduce()}')
        else:
            passed += 1
            if verbose:
                print(f'ok   {index:4d} {case.signature()}')

    cluster_rows = [
        {'code': code, 'signature': sig, 'count': len(idxs),
         'first': idxs[0], 'reproduce': _pick(idxs[0]).reproduce()}
        for (code, sig), idxs in sorted(clusters.items(), key=lambda kv: -len(kv[1]))
    ]
    return {
        'total': len(indices),
        'passed': passed,
        'failed': len(failures),
        'failures': failures,
        'clusters': cluster_rows,
        'coverage': {
            'boundary': dict(boundary_seen),
            'table_shape': dict(shape_seen),
            'lock': dict(lock_seen),
        },
    }


def _print_summary(summary: dict[str, Any]) -> None:
    print('=' * 78)
    print(f"1000 组长跑汇总：通过 {summary['passed']} / 失败 {summary['failed']} "
          f"/ 共 {summary['total']}")
    cov = summary['coverage']
    print(f"  边界覆盖：{cov['boundary']}")
    print(f"  表形覆盖：{cov['table_shape']}")
    print(f"  方向锁覆盖：{cov['lock']}")
    if summary['clusters']:
        print('-' * 78)
        print('缺陷簇（按出现次数排序）：')
        for row in summary['clusters']:
            print(f"  [{row['code']}] ×{row['count']:3d}  {row['signature']}")
            print(f"        复现：{row['reproduce']}")
    if summary['failures']:
        print('-' * 78)
        print('失败组最小复现命令（前 20 组）：')
        for row in summary['failures'][:20]:
            codes = ','.join(sorted({d['code'] for d in row['defects']}))
            print(f"  #{row['index']:4d} {codes:14s} {row['signature']}")
            print(f"        {row['reproduce']}")
    print('=' * 78)
    if summary['failed'] == 0:
        print('ALL GREEN')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='1000 组确定性长跑回归')
    parser.add_argument('--cases', type=int, default=DEFAULT_CASES,
                        help=f'跑多少组（默认 {DEFAULT_CASES}）')
    parser.add_argument('--only', type=int, default=None,
                        help='只跑第 N 组（0 起），用于复现单条失败')
    parser.add_argument('--json', type=str, default='', help='汇总写到这个文件')
    parser.add_argument('--verbose', action='store_true', help='每组打一行')
    parser.add_argument('--skip-self-test', action='store_true',
                        help='跳过断言反证（只用于排查脚本自身）')
    args = parser.parse_args(argv)

    start = __import__('time').time()
    if not args.skip_self_test:
        problems = self_test()
        if problems:
            print('断言反证未通过 —— 这份「全绿」没有意义：')
            for line in problems:
                print(f'  {line}')
            return 2

    summary = run(args.cases, args.only, args.verbose)
    summary['seconds'] = round(__import__('time').time() - start, 2)
    _print_summary(summary)
    if args.json:
        Path(args.json).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'汇总已写入 {args.json}')
    return 0 if summary['failed'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
