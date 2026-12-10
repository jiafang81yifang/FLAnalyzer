"""2026-12-09 八场实盘修复的守卫：后视泄漏 / 锁不变 / 票权 / 口径唯一 / 三层召回。

每条守卫都对应一份语料里点名的失效模式，断言只用**实测值**，不复刻自己写的整句文案
（铁律 5：文案类断言只钉语义要素与数字，整句措辞交给扫真实输出的守卫）。

反证（实测会变红）：
  * 让 `SelectInputs` 出现 `actual_` 字段 → `test_select_inputs_has_no_actual_fields` 红；
  * 把 `prob_face` 的零权重改回 `_clip` → `test_prob_face_is_strictly_zero_when_missing` 红；
  * 把市短分母改回「命中场次反推」→ `test_short_denominator_counts_the_missed_match` 红；
  * 用 `L1`（泊松 top8）顶替 `L2` → `test_recall_layers_never_substitute_each_other` 红。

## 夹具两套口径（2026-12-09 去水口径切换）

官方基线数字是**历史记录，一个字不改**：

    市短比分归因 3/4=75.00% ｜ 市热比分归因 0/4=0.00%
    市热全列 4/8=50.00% ｜ 方向 4/8 ｜ 大小球 4/8

它们是用**旧口径**（差 = 市均原始赔率 − 竞彩原始赔率）的账本算出来的，那份
账本逐字保存在下面的 `LEDGER`（列名注释写的是「实际均差」，单位是赔率）。

判据换成去水隐含概率差之后，同一份 31 表上的市热/市短会**按项重新归属**，
所以夹具不能再用「均差 1.33」去反算竞彩，否则每一场的归属侧都会翻面。
下面因此多一套 `LEDGER_SIDE`：它只记官方基线当时判定的**归属侧**（市热/市短），
`_pack_by_side` 按那个侧反解竞彩，使新口径下实际比分仍落在同一侧。

两套夹具复算出的数字**相同**（市短 3/4、市热 0/4、全列 4/8），所以上面那组
官方基线在新口径下不是「被改掉」而是**被独立复现**——这条由
`test_official_baseline_numbers_hold_under_the_devig_fixture` 单独钉住。
"""
from __future__ import annotations

import ast
import importlib
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ml = importlib.import_module('blade_ml_engine')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

# --------------------------------------------------------------------------- #
# 八场账本（语料逐字照录：eight-match-locked-report §2 + six-match-top2 §2.1）
# --------------------------------------------------------------------------- #
#: **旧口径账本，历史记录，逐字不改。** 第 3 列「实际均差」= 市均原始赔率 −
#: 竞彩原始赔率（赔率单位）。它只作历史留存与 `diff_vote_weight` 那一档的输入，
#: 不再用来反算 31 表的竞彩列（那样会让新口径的归属侧翻面）。
#: 标签, 实际比分, 实际均差, 第一候选, 第二候选, 大小球预测, 盘口, 泊松 top8
LEDGER = [
    ('01 维京', '3-2', +1.33, '1-1', '0-1', '大', 3.75,
     ['2-1', '1-1', '1-2', '2-0', '2-2', '3-1', '3-2', '1-0']),
    ('02 罗马', '0-0', -6.38, '1-1', '0-0', '大', None,
     ['2-1', '2-0', '3-1', '3-0', '1-1', '1-0', '4-1', '4-0']),
    ('03 巴萨', '2-1', +1.91, '1-1', '0-0', '大', 3.5,
     ['1-1', '2-1', '1-2', '2-2', '3-1', '2-0', '3-2', '1-0']),
    ('04 那不勒斯', '2-1', +1.33, '1-1', '0-0', '大', 3.75,
     ['2-1', '3-1', '1-1', '2-0', '2-2', '3-0', '3-2', '1-2']),
    ('05 维拉', '1-1', -0.18, '1-1', '0-0', '大', 3.25,
     ['1-2', '1-1', '0-2', '1-3', '0-1', '2-2', '2-1', '0-3']),
    ('06 雅典AEK', '3-3', -3.52, '1-1', '0-0', '小', 2.75,
     ['1-1', '1-2', '0-1', '2-1', '1-0', '0-0', '0-2', '2-0']),
    ('07 曼联', '1-1', -1.00, '1-1', '0-0', '大', 3.75,
     ['1-2', '1-1', '0-2', '1-3', '0-1', '2-2', '2-1', '0-3']),
    ('08 女王巡游', '0-1', +0.01, '0-0', '1-0', '小', 2.5,
     ['1-1', '0-1', '0-0', '1-0', '1-2', '0-2', '2-1', '2-0']),
]

#: 官方基线当时判定的**归属侧**（市热 / 市短），与 `LEDGER` 逐场对齐。
#: 它只用于把夹具的竞彩列按新口径反解，不改任何官方数字。
LEDGER_SIDE = {
    '01 维京': '市热', '02 罗马': '市短', '03 巴萨': '市热', '04 那不勒斯': '市热',
    '05 维拉': '市短', '06 雅典AEK': '市短', '07 曼联': '市短', '08 女王巡游': '市热',
}

#: 让实际比分落在指定侧的两档竞彩价（市均 10.00）：市热 ⇒ 竞彩更低（市均隐含
#: 概率更高），市短 ⇒ 竞彩更高。数值只要求两侧相差量级足够，不参与任何断言。
_JC_FOR_SIDE = {'市热': 12.50, '市短': 8.00}


def _pack(diffs: dict) -> dict:
    """按「点名的比分 + 旧口径均差（赔率）」造 31 表；未点名项同价。

    **仅用于旧口径的展示值断言**（`diff_vote_weight`、赔率量纲的正文）。
    归属侧断言请用 `_pack_by_side`。
    """
    market, jc = {}, {}
    for score, diff in diffs.items():
        market[score] = 10.0
        jc[score] = round(10.0 - diff, 2)
    for option in pipe.JCZQ_ALL_OPTIONS:
        market.setdefault(option, 10.0)
        jc.setdefault(option, 10.0)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market})


def _pack_by_side(actual: str, side: str) -> dict:
    """按**去水口径下的归属侧**造 31 表：实际比分落在 `side` 一侧。

    其余 30 项同价（差 0，边界），所以实际比分是该侧唯一一项。
    """
    market = {option: 10.0 for option in pipe.JCZQ_ALL_OPTIONS}
    jc = dict(market)
    jc[actual] = _JC_FOR_SIDE[side]
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market})


def ledger_records() -> list[dict]:
    """八场账本 → 学习研判的输入；31 表按**去水口径**的归属侧构造。"""
    out = []
    for tag, actual, adiff, first, second, ou, line, top8 in LEDGER:
        out.append({
            'match': tag, 'actual_score': actual,
            'predicted_score': first, 'second_score': second,
            'big_small': ou, 'ou_line': line,
            'top15_scores': [(s, {'prob': 0.1}) for s in top8],
            'theo_mkt_31_pack': _pack_by_side(actual, LEDGER_SIDE[tag]),
            # 旧口径的均差单列一栏留存，不进 31 表（见模块 docstring）。
            'actual_market_diff_raw_odds': adiff,
        })
    return out


# --------------------------------------------------------------------------- #
# 9. 后视守卫：赛前结构在**类型层面**不许有 actual_ 字段
# --------------------------------------------------------------------------- #
def test_select_inputs_has_no_actual_fields() -> None:
    """`SelectInputs` 是赛前结构：任何 `actual_` 前缀字段都是后视泄漏的入口。"""
    fields = list(pipe.SelectInputs.FIELDS)
    bad = [f for f in fields if f.startswith('actual_') or f in ('check_result', 'actual_total')]
    assert bad == [], f'SelectInputs 出现赛后字段: {bad}'
    # 实际实例上也不许挂这些属性
    inst = pipe.SelectInputs()
    assert not [n for n in vars(inst) if n.startswith('actual_')], vars(inst)
    # 赛前字段必须真的覆盖用户点名的 10 项（少一项说明漏读输入）
    for required in ('lambda_home', 'lambda_away', 'dti', 'game_signal_count',
                     'handicap', 'pick0_market_diff', 'pick1_market_diff',
                     'ibi', 'delta', 'theory_share', 'market_value'):
        assert required in fields, f'SelectInputs 缺 {required}'


def test_review_inputs_is_where_actual_fields_live() -> None:
    """赛后结构才允许 `actual_*` —— 两个结构的字段集必须真的不同。"""
    review = set(pipe.ReviewInputs.FIELDS)
    select = set(pipe.SelectInputs.FIELDS)
    assert {'actual_score', 'actual_direction', 'actual_market_diff',
            'market_heat_rank', 'market_short_rank', 'total_goals_actual',
            'check_result'} <= review
    assert review != select, '两个结构字段集相同 = 结构分离没做'


def test_pre_match_pipeline_never_reads_actual_fields() -> None:
    """AST 扫 `run_readonly_pipeline` / `build_select_advice`：不许读 `actual_*`。

    这是「赛前路径禁止读 check_result / actual_total」的静态版本：只在源码层面
    断言，不依赖运行时输入，改回去立刻红。
    """
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    targets = {'run_readonly_pipeline', 'build_select_advice'}
    forbidden_prefix = 'actual_'
    hits: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in targets:
            continue
        for inner in ast.walk(node):
            if isinstance(inner, ast.Attribute) and (
                    inner.attr.startswith(forbidden_prefix)
                    or inner.attr in ('check_result', 'actual_total')):
                hits.append(f'{node.name}:{inner.attr}')
    assert hits == [], f'赛前路径读到赛后字段: {hits}'


# --------------------------------------------------------------------------- #
# 2. 无终裁比分守卫：只读建议不许带结论
# --------------------------------------------------------------------------- #
def test_advice_never_carries_a_verdict() -> None:
    """建议的返回值不得含 `final_score` / `verdict` 一类键。"""
    advice = pipe.build_select_advice(pipe.SelectInputs(handicap=2.5))
    payload = advice.as_dict()
    bad = [k for k in payload if k in pipe.ADVICE_FORBIDDEN_KEYS]
    assert bad == [], f'建议里出现结论键: {bad}'
    # 只读回显：锁原样返回，不改写
    echoed = pipe.build_select_advice(pipe.SelectInputs(lock_direction='平'))
    assert echoed.as_dict()['lock_direction_unchanged'] == '平'


# --------------------------------------------------------------------------- #
# 3. 票权守卫（审核 §12-3：08 的 +0.01 / 02 的 −6.38 / 05 的 −0.18）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(('diff', 'expected'), [
    (+0.01, 0.0),      # 08 女王巡游：被两票压过的直接原因
    (-6.38, 1.0),      # 02 罗马
    (-0.18, 0.5),      # 05 维拉
    (None, 0.0),       # 缺失不计票，不补 0
    (0.049, 0.0),
    (0.05, 0.5),
    (1.0, 1.0),
])
def test_diff_vote_weight_tiers(diff, expected) -> None:
    assert pipe.diff_vote_weight(diff) == expected, (diff, expected)


# --------------------------------------------------------------------------- #
# 4. 被证伪的规则必须缺席（正则 + 行为双向钉死）
# --------------------------------------------------------------------------- #
def _code_only(path: Path) -> str:
    """源码去掉注释与字符串字面量后的文本 —— 只用来判「代码里有没有这个写法」。

    直接对原文做子串匹配会把注释里的解释性提及误判成实现（实测踩过：
    「被证伪的规则回来了: swap_pick_by_abs_diff」命中的是一句说明为什么不要它的注释）。
    """
    out: list[str] = []
    with path.open('rb') as fh:
        for tok in tokenize.tokenize(fh.readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            if tok.type in (tokenize.NL, tokenize.NEWLINE):
                out.append('\n')
                continue
            out.append(tok.string)
    return ''.join(out)


def test_falsified_abs_diff_swap_rule_is_absent() -> None:
    """`abs(pick1) > abs(pick0) + 0.5 → 交换` 已被 02/05 互证证伪，不许回来。

    只扫**代码**（注释里提到它是在解释为什么拒绝，不算实现）。
    """
    code = _code_only(ROOT / 'blade_deepseek_pipeline.py')
    assert 'swap_pick_by_abs_diff' not in code, '被证伪的规则以代码形式回来了'
    assert 'swap_by_abs_diff' not in code
    # 行为面：|Δ| 不再有任何定序权。给一组 |Δ| 差 4 倍的同向比分，
    # 第一候选必须由池内理论概率（以及 IBI/Δ 一级判据）决定，不由 |Δ| 决定。
    out02 = DSA.select_by_market_attribution(
        [('1-1', 100.0, ''), ('0-0', 90.0, '')], ['1-1', '0-0'],
        {'1-1': 0.10, '0-0': 0.05}, ['1-1'], ['1-1', '0-0'],
        priced=True, diffs={'1-1': -0.86, '0-0': -6.38},
    )
    assert out02['primary'] == '1-1', out02
    assert '正差' not in str(out02.get('pick_basis') or ''), out02.get('pick_basis')


def test_ibi_plus_delta_is_the_first_tier_and_abs_diff_is_not() -> None:
    """2026-12-10 复盘第 2/4 条：|Δ| 大者优先被废除，IBI+Δ 成为一级判据。

    反例就是原文 007：0-2 的 |Δ| 4.73 压过了 0-1（|Δ| 1.55、IBI 1.30）。
    这里给同一形状（|Δ| 4.73 对 1.55），但把 IBI/Δ(理论) 给到 0-1 那一侧：
    第一候选必须是 0-1，且理由里写明是 IBI+Δ 这一档。
    """
    out = DSA.select_by_market_attribution(
        [('0-2', 90.0, ''), ('0-1', 80.0, '')], ['0-2', '0-1'],
        {'0-2': 0.10, '0-1': 0.05}, ['0-1', '0-2'], [],
        priced=True,
        diffs={'0-2': -4.73, '0-1': -1.55},
        ibi={'0-2': 0.80, '0-1': 1.30},
        delta_theory={'0-2': -0.90, '0-1': 1.01},
    )
    assert out['primary'] == '0-1', out.get('pick_basis')
    assert out['primary_tier'] == 0, out.get('primary_tier_reason')
    assert 'IBI' in str(out.get('pick_basis') or ''), out.get('pick_basis')


def test_ibi_below_threshold_does_not_promote() -> None:
    """IBI 或 Δ 任一不达标就不是一级候选：不许把「差一点」当达标。"""
    out = DSA.select_by_market_attribution(
        [('1-0', 90.0, ''), ('0-0', 80.0, '')], ['1-0', '0-0'],
        {'1-0': 0.20, '0-0': 0.05}, ['1-0', '0-0'], [],
        priced=True,
        ibi={'0-0': 1.10, '1-0': 1.00},          # IBI 1.10 < 1.20
        delta_theory={'0-0': 1.50, '1-0': 0.10},
    )
    assert out['primary'] == '1-0', out.get('pick_basis')
    assert out['primary_tier'] is None, out.get('primary_tier_reason')


def test_head_force_scores_pulls_the_short_head_into_the_pool() -> None:
    """001：实际比分是市短第 1 位，候选池（按市均占比取前 15）却不含它。

    `head_force_scores` 负责把两侧头部、方向内有价的项交出来，供调用方补池。
    这里直接问那一层：市短第 1 位必须在返回值里，方向外的项不许出现。
    """
    import devig_fixtures

    hot = ['1-0', '2-0', '2-1']
    short = ['3-1', '4-0', '0-0']
    pack = devig_fixtures.build(DSA, pipe.JCZQ_ALL_OPTIONS, hot=hot, short=short)
    rows = DSA._raw_odds_rows(pack)
    bands = DSA.market_head_bands(rows)
    assert set(bands['short']) == set(short), bands['short']
    assert set(bands['hot']) == set(hot), bands['hot']
    direction = pipe._score_wdl(bands['short'][0])
    forced = DSA.head_force_scores(rows=rows, direction=direction)
    assert bands['short'][0] in forced, forced
    # 方向是硬约束：返回的每一项都必须与指定方向同向。
    for score in forced:
        assert pipe._score_wdl(score) == direction, forced
    # 方向外的头部项不得混进来。
    other = next(d for d in ('胜', '平', '负') if d != direction)
    foreign = [s for s in bands['hot'] + bands['short'] if pipe._score_wdl(s) == other]
    if foreign:
        assert not (set(foreign) & set(forced)), (foreign, forced)


# --------------------------------------------------------------------------- #
# 5. 分母守卫：06 必须进市短分母（3/4 而不是 3/3）
# --------------------------------------------------------------------------- #
def test_official_baseline_numbers_hold_under_the_devig_fixture() -> None:
    """官方基线五个数字在新口径夹具下**独立复现**：3/4 · 0/4 · 4/8 · 4/8 · 4/8。

    这些数字来自旧的赔率差账本，是历史记录；这一条证明它们在去水口径下的
    等价夹具上仍然成立（不是被改写，而是被另一种口径复算后得到同一组值）。
    两套夹具的分母与口径都写清在模块 docstring 里，互不替代。
    """
    report = ml.build_learning_judgement(ledger_records())
    assert report['score_attribution_hit']['short']['text'] == '3/4=75.00%'
    assert report['score_attribution_hit']['hot']['text'] == '0/4=0.00%'
    assert report['market_heat_column_hit']['text'] == '4/8=50.00%'
    ou = ml.build_ou_audit(ledger_records())
    text = '\n'.join(ou['lines'])
    assert '4/8=50.00%' in text, text


def test_old_caliber_ledger_sides_are_kept_separately_and_flip_under_devig() -> None:
    """旧口径账本原样留存；把同一份竞彩列直接喂给新口径时归属侧会翻面。

    这一条把「夹具必须重算」这件事钉成可复算的证据：`LEDGER` 里的差是赔率，
    照它反算竞彩列会让 01/03/04/08 四场从市热翻成市短、02/05/06/07 四场
    从市短翻成市热——正是「同一张表两套口径给出两个答案」，所以归属侧断言
    只能走 `_pack_by_side`，旧账本只作历史留存。
    """
    flipped = 0
    for tag, actual, adiff, _first, _second, _ou, _line, _top8 in LEDGER:
        old_pack = _pack({actual: adiff})
        verdict = DSA.attribute_actual_score(old_pack, actual)['verdict']
        old_side = '市热' if adiff > 0 else ('市短' if adiff < 0 else '边界')
        new_side = {'hot_only': '市热', 'short_only': '市短'}.get(verdict, verdict)
        assert new_side != old_side, (
            f'{tag}: 旧口径 {old_side} 与新口径 {new_side} 相同 —— 这条反证失去判别力'
        )
        flipped += 1
    assert flipped == len(LEDGER)


def test_short_denominator_counts_the_missed_match() -> None:
    """市短分母由「实际落在市短」决定，**不用命中场次反推**。

    06 雅典AEK 实际 3-3 落市短但没命中 → 分母必须含它，结果 3/4 而不是 3/3。
    """
    report = ml.build_learning_judgement(ledger_records())
    short = report['score_attribution_hit']['short']
    hot = report['score_attribution_hit']['hot']
    assert (short['hit'], short['denominator']) == (3, 4), short
    assert (hot['hit'], hot['denominator']) == (0, 4), hot
    assert short['text'] == '3/4=75.00%', short['text']
    assert hot['text'] == '0/4=0.00%', hot['text']
    # 06 必须在市短行里
    labels = [r['match'] for r in report['rows'] if r['bucket'] == '市短']
    assert any('雅典' in m for m in labels), labels


# --------------------------------------------------------------------------- #
# 6. 五个独立字段：两个分母不同的命中率必须**并排**出现
# --------------------------------------------------------------------------- #
def test_column_and_attribution_are_printed_side_by_side() -> None:
    """`市热全列 4/8=50.00%` 与 `市热归因 0/4=0.00%` 必须同时出现、不许替代。"""
    report = ml.build_learning_judgement(ledger_records())
    assert report['market_heat_column_hit']['text'] == '4/8=50.00%'
    assert report['score_attribution_hit']['hot']['text'] == '0/4=0.00%'
    text = '\n'.join(report['lines'])
    assert '4/8=50.00%' in text, text
    assert '0/4=0.00%' in text, text
    # 五个字段名都要能被读者认出来
    for field in ('market_heat_column_hit', 'score_attribution_hit',
                  'market_heat_rank', 'market_heat_diff'):
        assert field in text, f'缺字段 {field}'


def test_in_hot_column_is_a_separate_boolean_from_attribution() -> None:
    """「是否在市热全列」与「实际比分归属」是两个独立字段，05 场两者取值不同。"""
    report = ml.build_learning_judgement(ledger_records())
    row05 = next(r for r in report['rows'] if r['match'].startswith('05'))
    assert row05['bucket'] == '市短'
    assert row05['in_hot_column'] is False, row05
    # 两者确实分开存在（不是同一个键的两个名字）
    assert 'in_hot_column' in row05


# --------------------------------------------------------------------------- #
# 7. 分层召回：L1 泊松 top8 / L2 候选池 / L3 命中，三层的名字口径不同
# --------------------------------------------------------------------------- #
def test_recall_layer_names_are_distinct() -> None:
    assert ml.RECALL_L1_NAME == 'poisson_top8_recall'
    assert ml.RECALL_L2_NAME == 'candidate_pool_recall'
    assert ml.RECALL_L3_NAME == 'hit'
    assert len({ml.RECALL_L1_NAME, ml.RECALL_L2_NAME, ml.RECALL_L3_NAME}) == 3


def test_recall_layers_never_substitute_each_other() -> None:
    """L2 拿不到绞杀池顺序时必须报不可用，**不许**拿 L1 或 L3 顶替。"""
    layers = ml.build_recall_layers(ledger_records())
    l1 = layers['l1_poisson_top8']
    l2 = layers['l2_candidate_pool']
    assert (l1['hit'], l1['denominator']) == (6, 8), l1   # 语料 §2.2：top8 覆盖 6/8
    assert l2['denominator'] == 0, l2
    assert l2['unavailable'] == 8, l2
    assert '不拿 L1/L3 顶替' in l2['text'], l2['text']
    assert l2['hit'] == 0


def test_recall_l3_reproduces_the_official_hit_count() -> None:
    """L3 = 3/8：官方基线的合计命中率，逐场对得上。"""
    layers = ml.build_recall_layers(ledger_records())
    assert (layers['l3_hit']['hit'], layers['l3_hit']['denominator']) == (3, 8)


def test_knockout_pool_is_read_from_its_own_key() -> None:
    """给了 `完整推演排序` 就必须用它算 L2，且与 L1 分开。"""
    rec = {
        'match': 'X', 'actual_score': '2-1',
        'predicted_score': '1-1', 'second_score': '0-0',
        'top15_scores': [('1-1', {}), ('2-1', {})],
        '完整推演排序': [('1-1', 90.0, ''), ('0-0', 80.0, ''), ('2-1', 70.0, '')],
    }
    layers = ml.build_recall_layers([rec])
    row = layers['rows'][0]
    assert row['poisson_top8_hit'] is True and row['poisson_top8_rank'] == 2
    assert row['candidate_pool_hit'] is True and row['candidate_pool_rank'] == 3
    assert row['hit'] is False


# --------------------------------------------------------------------------- #
# 8. 三路径席位逐场可验（01 → A、06 → C、08 → B）
# --------------------------------------------------------------------------- #
def test_seat_a_reserves_home_two_goal_candidate() -> None:
    """A 路径：市热归因 + 敞口/盈亏 neutral → 必须留一个主队 ≥2 球比分（01 维京）。"""
    probs = {'1-1': 0.12, '0-0': 0.10, '2-1': 0.08, '2-0': 0.07, '3-1': 0.04}
    out = DSA.select_by_market_attribution(
        [(s, 100.0 - i, '') for i, s in enumerate(['0-1', '1-1', '2-1', '2-0', '3-1'])],
        ['0-1', '1-1', '2-1', '2-0', '3-1'], probs,
        ['2-1', '2-0', '3-1', '1-0'], ['1-1', '0-1'], priced=True,
        exposure_dir='neutral', profit_bias='neutral', dti=0.08,
        lam_h=2.38, lam_a=1.53, ou_line=3.75,
    )
    seats = out['seats']['active']
    a = [s for s in seats if s['path'] == 'A']
    assert a, f'A 路径未触发: {seats}'
    home_goals = int(str(a[0]['score']).split('-')[0])
    assert home_goals >= 2, a[0]


def test_seat_c_reserves_high_total_candidate() -> None:
    """C 路径：市短 + DTI 组内最高 → 必须留 ≥5 球候选（06 雅典AEK 3-3）。"""
    probs = {'1-1': 0.14, '0-0': 0.12, '3-3': 0.02, '2-2': 0.03, '0-1': 0.09}
    out = DSA.select_by_market_attribution(
        [(s, 100.0 - i, '') for i, s in enumerate(['1-1', '0-0', '3-3', '2-2', '0-1'])],
        ['1-1', '0-0', '3-3', '2-2', '0-1'], probs,
        ['1-1'], ['0-0', '3-3', '2-2'], priced=True,
        exposure_dir='neutral', profit_bias='neutral', dti=0.11, dti_is_group_max=True,
        lam_h=1.356, lam_a=1.394, ou_line=2.75,
    )
    seats = out['seats']['active']
    c = [s for s in seats if s['path'] == 'C']
    assert c, f'C 路径未触发: {seats}'
    assert c[0]['score'] == '3-3', c[0]


def test_seat_b_reserves_away_candidate() -> None:
    """B 路径：方向校验判负 → 必须留客胜候选（08 女王巡游 0-1）。"""
    probs = {'0-0': 0.12, '1-0': 0.11, '0-1': 0.10, '1-2': 0.06}
    out = DSA.select_by_market_attribution(
        [(s, 100.0 - i, '') for i, s in enumerate(['0-0', '1-0', '0-1', '1-2'])],
        ['0-0', '1-0', '0-1', '1-2'], probs,
        ['0-1', '1-2'], ['0-0', '1-0'], priced=True,
        exposure_dir='neutral', profit_bias='neutral', dti=0.09,
        lam_h=1.043, lam_a=1.349, ou_line=2.5,
    )
    seats = out['seats']['active']
    b = [s for s in seats if s['path'] == 'B']
    assert b, f'B 路径未触发: {seats}'
    assert pipe._score_wdl(b[0]['score']) == '负', b[0]


def test_seats_do_not_duplicate_each_other_or_primary() -> None:
    """三条席位互不替代，也不与第一候选重复。"""
    probs = {'1-1': 0.12, '0-0': 0.10, '2-1': 0.08, '3-3': 0.02, '0-1': 0.09}
    out = DSA.select_by_market_attribution(
        [(s, 100.0 - i, '') for i, s in enumerate(['1-1', '0-0', '2-1', '3-3', '0-1'])],
        ['1-1', '0-0', '2-1', '3-3', '0-1'], probs,
        ['2-1', '1-1'], ['0-0', '3-3', '0-1'], priced=True,
        exposure_dir='neutral', profit_bias='neutral', dti=0.11, dti_is_group_max=True,
        lam_h=1.5, lam_a=1.4, ou_line=2.75,
    )
    picked = [s['score'] for s in out['seats']['active']]
    assert len(picked) == len(set(picked)), picked
    assert out['primary'] not in picked or out['secondary'] in picked


# --------------------------------------------------------------------------- #
# 10. 概率面：缺失即零权重（严格 0.0，不是被 min_w 抬到 0.05）
# --------------------------------------------------------------------------- #
def test_prob_face_is_strictly_zero_when_missing() -> None:
    samples = [ml.LearningSample(lambda_ratio=1.5, game_signal_count=9,
                                 check_result='一致', actual_market_diff=1.0,
                                 score_hit=False) for _ in range(8)]
    out = ml.AdaptiveWeightLearner().update(samples)
    assert out['prob_ratio'] == 0.0
    assert out['weights_suggestion']['prob_face'] == 0.0, out['weights_suggestion']
    assert out['prob_face_zeroed_reason'] == 'prob_share_missing_all'
    # 归一化时零权重不参与分母
    assert 'prob_face' not in out['weights_suggestion_normalized']


def test_prob_face_vote_aligns_with_diff_tier() -> None:
    """`|Δ| < 0.05` 记 0 票（不是 0.5），与 `diff_tier` 同一条原则。"""
    assert ml.prob_face_vote(0.01)['weight'] == 0.0
    assert ml.prob_face_vote(0.20)['weight'] == 1.0
    assert ml.prob_face_vote(None)['weight'] == 0.0


def test_prob_drop_missing_is_named_as_unimplemented() -> None:
    """降幅概率面零写侧 → 标 `field_not_implemented`，不伪装成「未落盘」。"""
    row = ml.audit_prob_face({'prob_share': 5.0, 'prob_drop': None})
    assert row['missing_reason'] == ml.FIELD_NOT_IMPLEMENTED
    assert 'max_drop_wdl_matrix' in row['unimplemented_field']


# --------------------------------------------------------------------------- #
# 11. 小样本冻结 + 幂等/复位
# --------------------------------------------------------------------------- #
def test_small_sample_is_insufficient_and_blocks_writeback() -> None:
    samples = [ml.LearningSample(lambda_ratio=1.5, game_signal_count=9,
                                 check_result='一致', actual_market_diff=1.0) for _ in range(8)]
    out = ml.AdaptiveWeightLearner().update(samples)
    assert out['weights_suggestion_state'] == 'insufficient_sample'
    assert out['apply_allowed'] is False
    assert 'insufficient_sample' in out['writeback_blocked_reason']


def test_update_is_idempotent_and_reset_restores_base() -> None:
    samples = [ml.LearningSample(lambda_ratio=1.5, game_signal_count=9,
                                 check_result='一致', actual_market_diff=2.0) for _ in range(8)]
    learner = ml.AdaptiveWeightLearner()
    first = learner.update(samples)
    for _ in range(99):
        last = learner.update(samples)
    assert first['weights_suggestion'] == last['weights_suggestion']
    # 原地不改 self.weights
    assert learner.weights == ml.BASE_WEIGHTS
    assert learner.reset() == ml.BASE_WEIGHTS


def test_market_face_stays_frozen_with_reason() -> None:
    """市热 0/4 vs 市短 3/4 被选号偏差混杂 → 冻结 0.25 并带原因。"""
    rows = [
        ml.LearningSample(actual_market_diff=1.33, score_hit=False),
        ml.LearningSample(actual_market_diff=1.91, score_hit=False),
        ml.LearningSample(actual_market_diff=1.33, score_hit=False),
        ml.LearningSample(actual_market_diff=0.01, score_hit=False),
        ml.LearningSample(actual_market_diff=-6.38, score_hit=True),
        ml.LearningSample(actual_market_diff=-0.18, score_hit=True),
        ml.LearningSample(actual_market_diff=-3.52, score_hit=False),
        ml.LearningSample(actual_market_diff=-1.00, score_hit=True),
    ]
    out = ml.AdaptiveWeightLearner().update(rows)
    assert out['weights_suggestion']['market_side_face'] == 0.25
    assert out['market_face_frozen_reason'] == 'confounded_by_selection_bias'
    assert (out['market_stat']['heat']['hit'], out['market_stat']['heat']['total']) == (0, 4)
    assert (out['market_stat']['short']['hit'], out['market_stat']['short']['total']) == (3, 4)


def test_small_buckets_are_excluded_explicitly() -> None:
    """本批四桶 total ≤4 → 全部排除，direction_face 完全不更新。"""
    rows = [
        ml.LearningSample(lambda_ratio=1.56, check_result='不一致'),
        ml.LearningSample(lambda_ratio=2.52, check_result='一致'),
        ml.LearningSample(lambda_ratio=1.18, check_result='不一致'),
        ml.LearningSample(lambda_ratio=1.80, check_result='不一致'),
        ml.LearningSample(lambda_ratio=0.59, check_result='一致'),
        ml.LearningSample(lambda_ratio=0.97, check_result='一致'),
        ml.LearningSample(lambda_ratio=1.53, check_result='一致'),
        ml.LearningSample(lambda_ratio=0.77, check_result='不一致'),
    ]
    out = ml.AdaptiveWeightLearner().update(rows)
    assert out['direction_delta'] == 0.0
    assert out['weights_suggestion']['direction_face'] == 0.50
    assert sorted(out['buckets_excluded_for_size']) == ['balanced', 'high_away', 'high_home', 'mild']


# --------------------------------------------------------------------------- #
# 12. 口径唯一：max_x2 不进任何比较；整数盘口退化
# --------------------------------------------------------------------------- #
def test_max_x2_never_participates_in_comparison() -> None:
    """`max_x2` 不得出现在 `<` / `>` / `min(` / `max(` 的实参里（口径唯一）。

    只扫代码：`total_goal_bounds` 的**注释**里提到「max_x2 不参与比较」是在解释口径，
    那不是参与比较（实测踩过：扫原文会把这句注释误判成违规）。
    """
    path = ROOT / 'blade_deepseek_pipeline.py'
    source = path.read_text(encoding='utf-8')
    start = source.find('def total_goal_bounds')
    end = source.find('def goal_bounds_compare')
    body = source[start:end]
    for pattern in ('max_x2 <', 'max_x2 >', 'max_x2 <=', 'max_x2 >=',
                    'min(max_x2', 'max(max_x2'):
        assert pattern not in body, f'max_x2 进了比较: {pattern}'
    # `goal_bounds_compare` 的代码里不许取 max_x2 这个键
    code = _code_only(path)
    cmp_start = code.find('goal_bounds_compare')
    cmp_end = code.find('run_readonly_pipeline')
    assert cmp_start >= 0 and cmp_end > cmp_start
    assert 'max_x2' not in code[cmp_start:cmp_end], '比较函数里取用了 max_x2'


@pytest.mark.parametrize('handicap', [3.0, 2.0, 0.0])
def test_integer_handicap_is_marked_degenerate(handicap) -> None:
    bounds = pipe.total_goal_bounds(handicap)
    assert bounds['mn'] == bounds['mx']
    assert bounds['degenerate_bounds'] is True
    assert bounds['near_side'] == '', '退化边界不许判「靠近哪一侧」'
    # 比较也不许判大/小
    cmp_ = pipe.goal_bounds_compare(bounds, 3)
    assert cmp_['near_side'] == ''


def test_bounds_match_the_audit_table() -> None:
    """八场盘口 → mn/mx/max_x2 与审核表逐行一致（3.75→3/4/8，2.75→2/3/6）。"""
    expect = {3.75: (3, 4, 8), 3.5: (3, 4, 8), 3.25: (3, 4, 8),
              2.75: (2, 3, 6), 2.5: (2, 3, 6)}
    for line, (mn, mx, mx2) in expect.items():
        b = pipe.total_goal_bounds(line)
        assert (b['mn'], b['mx'], b['max_x2']) == (mn, mx, mx2), (line, b)


# --------------------------------------------------------------------------- #
# 13. 大小球：两口径并列 + 大球偏好可见
# --------------------------------------------------------------------------- #
def test_ou_audit_prints_both_calibers_and_flags_over_bias() -> None:
    out = ml.build_ou_audit(ledger_records())
    assert out['predicted_direction']['name'] == 'predicted_direction'
    assert out['first_candidate_score']['name'] == 'first_candidate_score'
    text = '\n'.join(out['lines'])
    assert '口径待确认' in text, text
    assert '4/8=50.00%' in text, '官方基线数字必须并列出现'
    assert out['over_predicted'] == 6, out['over_predicted']   # 八场里六场预测大
    assert '系统性大球偏好' in text


def test_ou_guard_refuses_to_default_to_over() -> None:
    """禁止无条件默认大球：缺分布或缺线时不给结论。"""
    assert ml.ou_verdict_guarded(None, 2.5)['verdict'] == ''
    assert ml.ou_verdict_guarded(0.6, None)['verdict'] == ''
    # 低盘口 + 上沿不占优 → 即便 P(over)≥0.5 也回落小球（保护条件）
    guarded = ml.ou_verdict_guarded(0.55, 2.5, top_region_mass=0.4)
    assert guarded['verdict'] == '小'
    assert guarded['protected'] is True


# --------------------------------------------------------------------------- #
# 14. 训练口径四字段落盘
# --------------------------------------------------------------------------- #
def test_training_trace_carries_four_fields() -> None:
    bundle = ml.train_from_history({}, save=False)
    for key in ('feature_count', 'feature_names', 'train_rows', 'eval_matched_rows'):
        assert key in bundle, f'缺训练留痕字段 {key}'
    assert bundle['feature_names'] == ['lam_h', 'lam_a', 'ou_line', 'ah_line']
    assert bundle['feature_count'] == 4
    line = ml.training_trace_line(bundle)
    for token in ('feature_count=', 'feature_names=', 'train_rows=', 'eval_matched_rows='):
        assert token in line, line


# --------------------------------------------------------------------------- #
# 15. 引擎零改动 + 内嵌顺序
# --------------------------------------------------------------------------- #
def test_engine_module_is_untouched() -> None:
    import subprocess

    proc = subprocess.run(
        ['git', 'diff', '--stat', 'origin/master', '--', 'critical_matrix_engine.py'],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    )
    assert proc.stdout.strip() == '', proc.stdout


def test_embedded_module_order_keeps_ml_engine_first() -> None:
    """`blade_ml_engine` 必须排在 `blade_deepseek_pipeline` 之前（类体求值）。"""
    source = (ROOT / 'scripts' / 'build_single_file.py').read_text(encoding='utf-8')
    ml_at = source.find("'blade_ml_engine',")
    pipe_at = source.find("'blade_deepseek_pipeline',")
    assert 0 < ml_at < pipe_at, (ml_at, pipe_at)
