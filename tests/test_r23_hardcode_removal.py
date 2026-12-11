"""r23 固化点清除守卫（体检线清单，逐条对应）。

每条守卫都钉住「某个与场次无关的常量/默认值」被删除这件事，并给出植入缺陷后
必须变红的写法。变异实测见 `scripts/guard_mutations.py` 的 `F1..F8`。
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as _app_pkg  # noqa: F401  - 确认包目录存在（app/ 与 app_v84_hermes.py 并存）
import app_v84_hermes as app  # noqa: E402
import blade_deepseek_pipeline as pipe  # noqa: E402
import score_books as sb  # noqa: E402

MARKET = {
    '1-0': 8.0, '2-0': 9.0, '2-1': 10.0, '3-0': 12.0, '3-1': 13.0, '4-0': 15.0,
    '0-0': 9.0, '1-1': 6.0, '0-1': 9.5, '0-2': 13.0, '1-2': 11.0,
}
JC = {
    '1-0': 7.0, '2-0': 8.0, '2-1': 9.0, '3-0': 10.0, '3-1': 11.0, '4-0': 13.0,
    '0-0': 10.0, '1-1': 6.5, '0-1': 11.0, '0-2': 15.0, '1-2': 13.0,
}


def _app_source() -> str:
    """app 源码，**剔除内嵌模块块**。

    `_sources` 里是各运行时模块的逐字副本（含 pipeline 自己的常量与注释）；
    不剔除的话，「app 是否复制了第二份比分表」这类问题会被副本里的原文干扰。
    """
    text = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = text.index('# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>')
    end = text.index('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<')
    return text[:start] + text[end:]


def _frame():
    return app.ScoreOddsAnalyzer.frame_from_odds(MARKET, JC)


# --------------------------------------------------------------------------- #
# F1：写死的候选排除清单
# --------------------------------------------------------------------------- #
def test_F1_no_hardcoded_blocked_scores() -> None:
    """`_pickable` 不许再有写死的排除清单。

    检查的是**代码**而不是 docstring/注释：文档里说明「旧实现曾有这份清单」是
    历史留痕，不是缺陷。所以先剥掉注释与字符串再判。

    变异（`F1`）：把 `blocked = {'4-0', ...}` 写回 `_pickable` —— 本守卫红。
    """
    import io
    import tokenize

    src = _app_source()
    start = src.index('def _pickable(score):')
    chunk = src[start:start + 900].split('\n    @classmethod')[0]
    code_tokens = []
    for token in tokenize.generate_tokens(io.StringIO(chunk).readline):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        code_tokens.append(token.string)
    code = ' '.join(code_tokens)
    assert 'blocked' not in code, code[:400]
    assert "'4-0'" not in code and '"4-0"' not in code
    # 行为：4-0 这类比分必须能进候选（是否被选中由本场折价率名次决定）
    assert app.ScoreOddsAnalyzerModule._pickable('4-0') is True
    assert app.ScoreOddsAnalyzerModule._pickable('0-4') is True
    # 仍然排除非标准比分
    assert app.ScoreOddsAnalyzerModule._pickable('') is False
    assert app.ScoreOddsAnalyzerModule._pickable('胜其它') is False


def test_F1b_no_same_direction_secondary_filter() -> None:
    """「同向次选」取法（`_same_dir_rest` / `_cold_same`）已整段删除。

    变异（`F1b`）：把 `_same_dir_rest` 那一段写回 `analyze` —— 本守卫红。
    """
    src = _app_source()
    assert '_same_dir_rest' not in src
    assert '_cold_same' not in src


# --------------------------------------------------------------------------- #
# F2：排序并列必须确定（打乱行序 20 次首选唯一）
# --------------------------------------------------------------------------- #
def test_F2_row_order_shuffle_cannot_change_the_pick() -> None:
    """打乱输入行序 20 次，首选/次选必须唯一且不变。

    变异（`F2`）：把 `run_full_analysis` 的排序键去掉次键与次序键
    （只留 `['_sup', '_ord']`）—— 本守卫红（并列项按容器顺序输出）。
    """
    frame = _frame()
    seen = set()
    for _ in range(20):
        rows = list(frame.to_dict(orient='records'))
        random.shuffle(rows)
        verdict = app.ScoreOddsAnalyzerModule.analyze({'ou_line': None}, pd.DataFrame(rows))
        seen.add((verdict.first_score, verdict.second_score) if verdict else None)
    assert len(seen) == 1, f'行序变化改变了结论：{seen}'


def test_F2b_ties_are_marked_not_silently_ordered() -> None:
    """主键+次键完全相同的行必须被标进 `rank_tie` 并交出去，不落到容器顺序。

    变异（`F2b`）：把 `out['rank_tie']` 恒置 False —— 本守卫红。
    """
    # 全部同价：主键与次键完全一致，必然有大并列组
    market = {score: 10.0 for score in JC}
    frame = app.ScoreOddsAnalyzer.frame_from_odds(market, JC)
    analyzer = app.ScoreOddsAnalyzer(frame)
    out = analyzer.run_full_analysis()
    assert 'rank_tie' in out.columns
    assert analyzer.tie_groups, '全部同价时必须交出并列组'
    assert max(len(g) for g in analyzer.tie_groups) >= 2
    # 并列组之外的次序仍然确定：同一份输入两次结果逐行相同
    again = app.ScoreOddsAnalyzer(app.ScoreOddsAnalyzer.frame_from_odds(market, JC)).run_full_analysis()
    assert list(out['score']) == list(again['score'])


# --------------------------------------------------------------------------- #
# F3：冷门压赔的写死判据
# --------------------------------------------------------------------------- #
def test_F3_no_hardcoded_cold_hedge_rule() -> None:
    """`_is_cold_hedge`（平局四项清单 + market>=8.5/dev>=0.08）与「冷门压赔保留」段已删。

    变异（`F3`）：把 `{'0-0','1-1','2-2','3-3'}` 或 `8.5` 写回 app —— 本守卫红。
    """
    src = _app_source()
    assert 'def _is_cold_hedge' not in src
    assert "'0-0', '1-1', '2-2', '3-3'" not in src
    assert 'cold_hedge_scores' not in src
    assert '冷门压赔保留' not in src


def test_F3b_signal_tiers_come_from_this_match_quantiles() -> None:
    """压赔档位门槛必须是本场分位：换一套赔率，档位门槛必须跟着变。"""
    a = app.ScoreOddsAnalyzer(_frame())
    a.run_full_analysis()
    market2 = {k: v * 1.6 for k, v in MARKET.items()}
    b = app.ScoreOddsAnalyzer(app.ScoreOddsAnalyzer.frame_from_odds(market2, JC))
    b.run_full_analysis()
    # 市均整体放大（竞彩不动）→ 折价率分布整体改变 → 本场分位门槛必须跟着变
    assert a.calibration['deep_floor'] != b.calibration['deep_floor']


# --------------------------------------------------------------------------- #
# F4：supporter_count 写死刻度
# --------------------------------------------------------------------------- #
def test_F4_no_supporter_count_ladder() -> None:
    """`supporter_count >= 4 → +0.4` 那串写死刻度已删除。

    变异（`F4`）：把 `supporter_count >= 4` 分支写回 —— 本守卫红。
    """
    src = _app_source()
    # 阶梯本身（`>=4 → +0.4` 那一串）必须消失；`supporters` 作为**留痕读数**
    # （`supporter_count_first`，只印进日志、不参与任何判据）可以保留。
    assert 'supporter_count >= ' not in src
    assert 'logic_bonus += 0.4' not in src
    assert 'logic_bonus += 0.25' not in src


# --------------------------------------------------------------------------- #
# F5：默认值当结论
# --------------------------------------------------------------------------- #
def test_F5_map_over_under_has_no_default_line() -> None:
    """`map_over_under(line=2.5)` 的默认线已删除：缺线必须不可判定。

    变异（`F5`）：把 `line=2.5` 写回签名 —— 本守卫红。
    """
    import inspect

    sig = inspect.signature(app.UnifiedFootballMappingEngine.map_over_under)
    assert sig.parameters['line'].default is None
    engine = app.UnifiedFootballMappingEngine()
    matrix = engine.generate_full_matrix(1.5, 1.1)
    out = engine.map_over_under(matrix)
    assert out['available'] is False and out['missing'] == ['ou_line']
    ok = engine.map_over_under(matrix, 2.5)
    assert ok['available'] is True and 0.0 <= ok['over_prob'] <= 1.0


def test_F5b_draw_chain_has_no_local_fallback_table() -> None:
    """`DRAW_CHAIN_JC_SCORES_FALLBACK` 已删除；取不到 31 项表时返回空 + 点名。

    变异（`F5b`）：把同值本地常量写回 —— 本守卫红。
    """
    src = _app_source()
    assert 'DRAW_CHAIN_JC_SCORES_FALLBACK' not in src
    detail = app.draw_chain_jc_scores_detail()
    assert detail['available'] is True
    assert all(s.split('-')[0] == s.split('-')[1] for s in detail['scores'])
    assert list(app.draw_chain_jc_scores()) == detail['scores']
    assert detail['scores'], '31 项表可用时不得返回空'


def test_F5c_ibi_lookups_never_default_to_9_9() -> None:
    """`ctx.ibi.get('0-0', 9.9)` / `('0-2', 9.9)` 的默认读数已删除。

    变异（`F5c`）：把默认值写回 —— 本守卫红。
    """
    src = _app_source()
    assert "ibi.get('0-0', 9.9)" not in src
    assert "ibi.get('0-2', 9.9)" not in src


def test_F5d_score_books_fit_refuses_without_a_line() -> None:
    """`score_books` 的 `line: float = 2.5` 已删除：缺线拒绝拟合并点名。

    变异（`F5d`）：把 `line=2.5` 写回任一签名 —— 本守卫红。
    """
    import inspect

    assert inspect.signature(sb._model_1x2_ou).parameters['line'].default is None
    assert inspect.signature(sb.fit_lambda_from_market_1x2_and_ou).parameters['line'].default is None
    assert sb._model_1x2_ou(1.5, 1.1) is None
    fit = sb.fit_lambda_from_market_1x2_and_ou(0.4, 0.3, 0.3, 0.5)
    assert fit.accepted is False and fit.lam_h is None
    assert '盘口线' in fit.reason


# --------------------------------------------------------------------------- #
# F6：比分→方向映射只留 pipeline 那份
# --------------------------------------------------------------------------- #
def test_F6_score_to_direction_has_one_implementation() -> None:
    """app 侧不再自己判方向，一律转发 `blade_deepseek_pipeline._score_wdl`。

    变异（`F6`）：把 `'胜' in text` 那段解析写回 `_outcome_group` —— 本守卫红。
    """
    import ast

    src = _app_source()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ('_outcome_group', '_matches_direction'):
            body = ast.get_source_segment(src, node) or ''
            assert '_score_wdl' in body, f'{node.name} 没有转发 _score_wdl'
    # 行为一致性：两边对同一批比分给同一答案
    for score in ('2-1', '0-0', '胜其它', '1-3', '4-4'):
        assert app.ScoreOddsAnalyzer._outcome_group(score) == pipe._score_wdl(score)
    engine_cls = app.BladeQuantEngine
    assert engine_cls._matches_direction('2-1', 'HOME') is True
    assert engine_cls._matches_direction('2-1', 'AWAY') is False
    assert engine_cls._matches_direction('胜其它', 'HOME') is True
    assert engine_cls._matches_direction('1-1', 'DRAW') is True


def test_F6b_no_duplicate_jczq_score_tables() -> None:
    """app 不再复制 31 项比分表：只从 pipeline 导入。

    变异（`F6b`）：把 `JCZQ_HOME_WIN_SCORES = ['1-0', ...]` 字面量写回 app —— 本守卫红。
    """
    src = _app_source()
    assert "JCZQ_HOME_WIN_SCORES = ['1-0'" not in src
    assert "JCZQ_AWAY_WIN_SCORES = ['0-1'" not in src
    assert app.JCZQ_HOME_WIN_SCORES is pipe.JCZQ_HOME_WIN_SCORES
    assert app.JCZQ_ALL_OPTIONS is pipe.JCZQ_ALL_OPTIONS
    assert len(app.JCZQ_ALL_OPTIONS) == 31


def test_F6c_known_score_sets_are_not_retyped() -> None:
    """`known_home_scores` / `known_away_scores` 不再重打一遍字面量。"""
    src = _app_source()
    assert "known_home_scores = {'1-0', '2-0', '2-1', '3-0'" not in src
    assert 'known_home_scores = set(JCZQ_HOME_WIN_SCORES)' in src
    assert 'known_away_scores = set(JCZQ_AWAY_WIN_SCORES)' in src
