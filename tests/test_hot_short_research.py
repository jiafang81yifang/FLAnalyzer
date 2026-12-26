"""研判正文收敛为「市短 vs 市热」：六项齐全、结论三选一、两个研判比分。

用户 2026-11-29 的两条要求（同一个 PR）：

  * 研判只围绕市短比分与市热比分展开，六项必须齐全，结论三选一不许含糊；
  * 必须给出**两个**研判比分（首选 + 次选），且都由这四项分析算出，不是另取一路。

判据只有一份：`split_hot_short`（short = 市均赔率 − 竞彩赔率为负，hot = 正，
edge = 恰为 0，missing = 缺赔）。这里不复制任何计数逻辑——断言一律拿
`build_hot_short_research` 的返回值与 `split_hot_short` 的直接结果对照。

反证（实测，见 PR 报告）：
  * 把结论判据里的项数比较去掉（恒为「焦灼平局」）→ `test_verdict_*` 变红；
  * 让次选不查重（允许与首选相同）→ `test_two_scores_are_different` 变红；
  * 可用项不足时仍凑两个（复制首选）→ 降级那条变红。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

import devig_fixtures as devig  # 同目录夹具构造器（需先置 sys.path）

DSA = pipe.DeepSeekAnalyzer
HOME, AWAY = '海登海姆', '纽伦堡'
LEGAL = set(pipe.JCZQ_ODDS_ORDER)


def _pack(short_scores, hot_scores, *, edge=(), missing=(), hot_delta=0.18, short_delta=0.18) -> dict:
    """构造 31 全表：指定哪些比分市短 / 市热 / 边界 / 缺赔。

    ## 去水口径下不能「每项给固定赔率」

    判据是去水隐含概率差：两侧各自按整批有价行归一。逐项各给一对固定赔率
    （`6.0/8.0`、`9.0/8.0`、`7.0/7.0`）会让归一因子把「边界」那批项推离 0，
    凑不出干净的组。所以这里按**目标概率比**构造（见 `tests/devig_fixtures.py`）：

    * 市热项的竞彩概率权重 < Z ⇒ 市均概率更高；
    * 市短项的权重 > Z ⇒ 市均概率更低；
    * 其余项权重恰为 Z ⇒ 两侧概率逐位相等（边界）。

    缺赔的项仍然只给一侧报价，由 `_raw_odds_rows` 记成 `missing`。
    """
    short_scores = list(short_scores)
    hot_scores = list(hot_scores)
    options = [option for option in pipe.JCZQ_ODDS_ORDER if option not in set(missing)]
    if not options:
        # 全部缺赔：没有可归一的价，判据一律记 missing。直接给一张只有比分
        # 骨架的表——这正是「31 项全缺」的形状，不需要去水构造。
        return {'rows': [{'score': option, 'market_odds_raw': None, 'jc_odds_raw': None}
                         for option in pipe.JCZQ_ODDS_ORDER]}
    edge_scores = [option for option in options
                   if option not in set(short_scores) | set(hot_scores)]
    # 按「方向内互不相同」的小步长给市均赔率，避免同向项概率完全相等。
    market = {option: round(6.0 + 0.37 * index, 4) for index, option in enumerate(options)}
    pack = devig.build(
        DSA, options,
        hot=[s for s in hot_scores if s in set(options)],
        short=[s for s in short_scores if s in set(options)],
        edge=edge_scores,
        market=market,
        hot_delta=hot_delta,
        short_delta=short_delta,
    )
    if missing:
        # 把缺赔项从竞彩列去掉：`_raw_odds_rows` 据此判 `missing`。
        jc = {
            str(row['score']): row['jc_odds_raw']
            for row in (pack.get('rows') or [])
            if row.get('score') and str(row['score']) not in set(missing)
        }
        pack = DSA.build_theo_mkt_31_pack(
            [], jc_score_odds=jc, extra_market_odds=market,
            lam_home=1.45, lam_away=1.10,
            market_provenance={k: 'desktop_cs' for k in market},
        )
    return pack


#: 市短 3 项（全是主胜）、市热 4 项（3 平局 + 1 客胜，头向=平）。
SHORT3 = ('1-0', '2-0', '2-1')
HOT4 = ('0-0', '1-1', '2-2', '0-1')


def _research(pack: dict) -> dict:
    return DSA.build_hot_short_research(pack)


# --------------------------------------------------------------------------- #
# 1. 六项齐全 + 结论三选一
# --------------------------------------------------------------------------- #
def _api_payload(pack: dict) -> dict:
    quotes = {
        str(row.get('score')): row.get('market_odds_raw')
        for row in (pack.get('rows') or [])
        if row.get('score') and row.get('market_odds_raw') is not None
    }
    jc = {
        str(row.get('score')): row.get('jc_odds_raw')
        for row in (pack.get('rows') or [])
        if row.get('score') and row.get('jc_odds_raw') is not None
    }
    return {
        'api_football_usage': {'used': True, 'reason_code': 'ok', 'reason': ''},
        'api_football_market': {
            'scores': quotes,
            'correct_score': quotes,
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': -0.50,
            'asian_handicap_label': '-0.50',
            'asian_handicap_odds': {'home': 1.90, 'away': 1.96},
            'ou_line': 2.50,
            'ou_over': 1.80,
            'ou_under': 2.05,
        },
        'jc_score_odds': jc,
    }


def test_six_items_are_all_rendered() -> None:
    """渲染正文必须有六项（①②③④⑤⑥）与一行研判比分。"""
    pack = _pack(SHORT3, HOT4)
    lines = DSA.format_hot_short_research_tg_lines(
        pack, home=HOME, away=AWAY, payload=_api_payload(pack),
    )
    text = '\n'.join(lines)
    for marker in ('① 分布项数', '② 方向占比', '③ 差集', '④ 市热头向',
                   '⑤ 市短头向', '⑥ 结论'):
        assert marker in text, (marker, text)
    assert lines[0] == '🧠【市短 / 市热 研判】'
    assert '均差：' in text
    gaps = _research(_pack(SHORT3, HOT4))['市热矩阵均差']
    assert gaps['头向'] in ('胜', '平', '负', '')
    assert _research(_pack(SHORT3, HOT4))['verdict'] == '市热比分容易胜出'
    assert lines[1].strip() == f'{HOME} 对 {AWAY}'


def test_item_counts_match_split_hot_short() -> None:
    """① 的项数必须与 `split_hot_short` 的直接结果一致（不另数一份）。"""
    pack = _pack(SHORT3, HOT4)
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    research = _research(pack)
    assert len(research['short_rows']) == len(parts['short']) == 3
    assert len(research['hot_rows']) == len(parts['hot']) == 4
    text = '\n'.join(DSA.format_hot_short_research_tg_lines(
        pack, home=HOME, away=AWAY, payload=_api_payload(pack),
    ))
    assert '市短 ' in text and '市热 ' in text
    assert '赛果：' in text
    assert '逐项见市短比分矩阵' not in text
    if '缺赔 ' in text or '缺市均' in text:
        assert '项（不计入任何一侧）' in text
    if '中性 ' in text:
        assert '项（未过阈值，不计入任何一侧）' in text


def test_difference_sets_are_exact() -> None:
    """③ 的两个差集就是真实集合差。"""
    research = _research(_pack(SHORT3, HOT4))
    assert set(research['only_short']) == set(SHORT3)
    assert set(research['only_hot']) == set(HOT4)


def test_verdict_is_one_of_three_and_follows_the_data() -> None:
    """市短 3 项 vs 市热 4 项，且市热头向 3 项不少于市短头向 3 项 → 「市热比分容易胜出」。"""
    research = _research(_pack(SHORT3, HOT4))
    assert research['verdict'] in ('市短比分容易胜出', '市热比分容易胜出', '焦灼平局')
    assert research['verdict'] == '市热比分容易胜出'


def test_verdict_flips_with_the_data() -> None:
    """市短 4 项 vs 市热 2 项 → 「市短比分容易胜出」。同一条判据反向必须跟着翻。"""
    research = _research(_pack(
        ('1-0', '2-0', '2-1', '3-0'), ('0-0', '1-1'),
        hot_delta=0.30, short_delta=0.30,
    ))
    assert research['verdict'] == '市短比分容易胜出'


def test_verdict_is_a_tie_when_counts_are_equal() -> None:
    """两侧项数相同 → 「焦灼平局」，不许硬挑一侧。"""
    research = _research(_pack(('1-0', '2-0'), ('0-0', '1-1')))
    assert research['verdict'] == '焦灼平局'


def test_head_directions_come_from_leading_direction() -> None:
    """④⑤ 的头向与 `leading_direction` 一致（含并列标记）。"""
    pack = _pack(SHORT3, HOT4)
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    research = _research(pack)
    assert research['short_lead'] == DSA.leading_direction(parts['short'])
    assert research['hot_lead'] == DSA.leading_direction(parts['hot'])
    assert research['short_lead']['direction'] == '胜'
    assert research['hot_lead']['direction'] in ('平', '负')


# --------------------------------------------------------------------------- #
# 2. 首选/次选比分**不再由本段给出**（用户 2026-12-04 的决定）
# --------------------------------------------------------------------------- #
def test_research_returns_no_score_fields_at_all() -> None:
    """PR #55 第十条那套「由市短/市热四项推出首选与次选」的规则已整段删除。

    理由：首选波胆 / 次选波胆在全仓只能有一处出处——研判引擎
    （`tests/test_critical_matrix_v2.py`）。两套打分同时在跑时，同一场比赛会
    给出两个「首选」，而其中必有一个是错的。

    这里钉的是**返回值形状**：`build_hot_short_research` 一个比分字段都不许有，
    否则那套规则就等于换了个名字活下来。
    """
    research = _research(_pack(SHORT3, HOT4))
    for gone in ('first_score', 'second_score', 'first_origin', 'second_origin',
                 'first_diff', 'second_diff', 'rule', 'judgment_available',
                 'judgment_reason', 'second_shifted', 'second_note'):
        assert gone not in research, f'{gone} 仍在研判返回值里'
    # 六项与结论仍在：它们是解读，不是比分决策。
    for keep in ('short_rows', 'hot_rows', 'edge_rows', 'missing',
                 'hot_lead', 'short_lead', 'verdict', 'verdict_gaps',
                 'only_hot', 'only_short'):
        assert keep in research, f'{keep} 被误删了'


def test_research_text_has_no_score_line() -> None:
    """渲染正文里既没有「研判首选/次选」，也没有「无法给出 2 个研判比分」。"""
    for pack in (_pack(SHORT3, HOT4), _pack((), (), missing=pipe.JCZQ_ODDS_ORDER)):
        text = '\n'.join(DSA.format_hot_short_research_tg_lines(
            pack, home=HOME, away=AWAY, payload=_api_payload(pack),
        ))
        assert '研判首选' not in text
        assert '研判次选' not in text
        assert '研判比分' not in text
        assert '逐项见市短比分矩阵' not in text


def test_deleted_rule_helpers_are_really_gone() -> None:
    """那套规则的三个辅助函数名不许以任何形式回来。"""
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    for gone in ('_ranked(edge_items', 'second_shifted', 'edge_side', 'weak_items'):
        assert gone not in source, f'{gone} 是已删除的双比分规则的一部分'


# --------------------------------------------------------------------------- #
# 4. 提示词：六项 + 两个比分，且不夹英文句子
# --------------------------------------------------------------------------- #
def test_prompt_asks_for_the_six_items() -> None:
    """研判提示词必须点名六项，并且禁掉「综合判断」这种含糊话术。

    提示词里**不许**再要「研判首选比分 / 研判次选比分」：那两个字段现在只有
    研判引擎能给。
    """
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.index('本场研判只根据事实数据')
    end = source.index('这一段不选首选比分', start)
    task = source[start:end]
    for marker in ('接口数据', '接口原始盘', '明确赛果', '大小球只读接口盘口'):
        assert marker in task, marker
    assert '市短比分容易胜出' not in task
    # 不夹英文句子：提示词片段里没有整句英文。
    assert not re.search(r'[A-Za-z]{4,}\s+[A-Za-z]{3,}\s+[A-Za-z]{3,}', task)


# --------------------------------------------------------------------------- #
# 5. 机器学习复盘：按市短 / 市热分组的兑现率
# --------------------------------------------------------------------------- #
def _history_rows():
    """两条完场记录：一条赛果落在市短，一条落在市热。"""
    pack_short_hit = _pack(('1-0', '2-0', '2-1'), ('0-0', '1-1', '2-2', '0-1'))
    pack_hot_hit = _pack(('1-0', '2-0', '2-1'), ('0-0', '1-1', '2-2', '0-1'))
    return [
        {'actual_score': '2-0', 'theo_mkt_31_pack': pack_short_hit},   # 市短命中
        {'actual_score': '1-1', 'theo_mkt_31_pack': pack_hot_hit},     # 市热命中
        {'actual_score': '3-0', 'theo_mkt_31_pack': pack_hot_hit},     # 两侧都没命中
    ]


def test_learning_groups_cover_the_four_required_buckets() -> None:
    """复盘必须给出市短/市热/热而非短/短而非热四个分组（外加两侧头向）。"""
    summary = DSA.summarize_hot_short_hit_groups(_history_rows())
    assert summary['eligible'] == 3
    for name in ('市短', '市热', '热而非短', '短而非热', '市短头向', '市热头向'):
        assert name in summary['groups'], summary['groups']
        entry = summary['groups'][name]
        assert set(entry) == {'hit', 'denominator', 'hit_rate_pct'}
        assert entry['hit_rate_pct'] is not None


def test_learning_groups_count_the_actual_hits() -> None:
    """两场命中：市短 1 次（2-0）、市热 1 次（1-1）。"""
    summary = DSA.summarize_hot_short_hit_groups(_history_rows())
    assert summary['groups']['市短']['hit'] == 1
    assert summary['groups']['市热']['hit'] == 1
    # 分母是三场累加：每场市短 3 项、市热 4 项。
    assert summary['groups']['市短']['denominator'] == 9
    assert summary['groups']['市热']['denominator'] == 12


def test_learning_groups_skip_rows_without_a_pack() -> None:
    """没有 31 项赔率差的场次不进分母——那是「没数据」，不是「没命中」。"""
    rows = [{'actual_score': '2-0'}]
    summary = DSA.summarize_hot_short_hit_groups(rows)
    assert summary['eligible'] == 0
    assert all(v['hit_rate_pct'] is None for v in summary['groups'].values())


def test_learning_report_renders_the_group_section() -> None:
    """每日复盘正文用去水阵营统计，不再印分组兑现率。"""
    review = (ROOT / 'daily_dejuice_review.py').read_text(encoding='utf-8')
    assert '【去水概率差口径 · 实际比分阵营统计】' in review
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    body = source.split('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<', 1)[-1]
    assert '【市短 / 市热 分组兑现率】' not in body


def test_research_section_reaches_the_assembled_report() -> None:
    """研判段必须真的进报告装配，六项与结论都在场。

    这一条原先还断言「研判首选 / 研判次选」在正文里。那两个比分随 PR #55 的
    规则一起删除了（首选/次选只有研判引擎一处出处），所以这里改为断言
    **它们不出现**——否则就是那套规则换了个名字活下来。
    """
    pack = _pack(SHORT3, HOT4)
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(
            pack, home=HOME, away=AWAY),
        ds_payload={**_api_payload(pack), 'theo_mkt_31_pack': pack},
        home=HOME, away=AWAY,
    ))
    assert '【市短 / 市热 研判】' in text
    assert '⑥ 结论：' in text
    assert '赛果：' in text
    assert '研判首选' not in text and '研判次选' not in text
