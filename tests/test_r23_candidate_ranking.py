"""候选池排序守卫：本场两分量 z 分数等权（`combined = z_p + z_d`）。

本文件只钉**候选池排序与并列处理**这一条链，不碰其它层。

## 排序键为什么是两分量 z 分数

旧主键里，未被压赔的那些行按 `abs(deviation)` 升序 —— 那等价于「竞彩赔率与市均
最接近者优先」，是一条与场次无关的恒定偏好；而且旧键大面积并列，`sort_values`
默认不保证稳定，并列胜者由输入行序决定。

新键的两个分量都是**本场内部**用中位数/MAD 标准化后的 z 分数：

    z_p = z(ln 市均去水隐含概率)
    z_d = z(本场折价率 (M−J)/M)
    combined = z_p + z_d

## 两条互相独立的性质（不要混淆）

1. **行序无关**：同一份数据换输入顺序、跑 20 次，首选/次选必须完全一致。
2. **相对判据的尺度不变性**：市均整体等比缩放，`z_p` 与 `z_d` 都**严格不变**
   （两者都是 z 分数，对仿射变换不敏感），因此 `combined` 不变、首选不变。
   这不是缺陷，是「相对位置」的定义。真正该变的是**相对结构**改变
   （市均大小顺序倒置、只把某一个比分的竞彩压深）——那种改变必须让首选动。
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

import app_v84_hermes as app  # noqa: E402

MARKET = {
    '1-0': 8.0, '2-0': 9.0, '2-1': 10.0, '3-0': 12.0, '3-1': 13.0, '4-0': 15.0,
    '0-0': 9.0, '1-1': 6.0, '0-1': 9.5, '0-2': 13.0, '1-2': 11.0, '3-3': 40.0,
}
JC = {
    '1-0': 7.0, '2-0': 8.0, '2-1': 9.0, '3-0': 10.0, '3-1': 11.0, '4-0': 13.0,
    '0-0': 10.0, '1-1': 6.5, '0-1': 11.0, '0-2': 15.0, '1-2': 13.0, '3-3': 45.0,
}


def _frame(market=None, jc=None):
    return app.ScoreOddsAnalyzer.frame_from_odds(market or MARKET, jc or JC)


def _pick(market=None, jc=None):
    verdict = app.ScoreOddsAnalyzerModule.analyze({'ou_line': None}, _frame(market, jc))
    return (verdict.first_score, verdict.second_score) if verdict else None


# --------------------------------------------------------------------------- #
# 1. `combined` 由两个 z 分量等权相加，没有任何字面量阈值
# --------------------------------------------------------------------------- #
def test_combined_is_the_sum_of_two_robust_z_scores() -> None:
    """`combined` 必须逐行等于 `z_price + z_discount`（两列都存在时）。

    变异：把主键换回 `abs(deviation)` 升序 —— 本守卫红（`combined` 列不存在或
    与两分量之和对不上）。
    """
    analyzer = app.ScoreOddsAnalyzer(_frame())
    out = analyzer.run_full_analysis()
    assert {'z_price', 'z_discount', 'combined', 'rank_tie'} <= set(out.columns)
    for _, row in out.iterrows():
        parts = [v for v in (row['z_price'], row['z_discount']) if v is not None]
        assert row['combined'] == pytest.approx(sum(parts), abs=1e-9)


def test_ranking_has_no_literal_thresholds() -> None:
    """排序段不许再出现 `abs(deviation)`、`_sup`/`_ord` 那套常量偏好。

    变异：把 `out['_ord'] = ...abs(deviation)...` 写回 —— 本守卫红。
    """
    import ast
    import io
    import tokenize

    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = src.index('def run_full_analysis(self):')
    chunk = src[start:start + 9000]
    chunk = chunk.split('\n    def ')[0]
    code = []
    for token in tokenize.generate_tokens(io.StringIO(chunk).readline):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        code.append(token.string)
    joined = ' '.join(code)
    assert 'abs ( r [ \'deviation_rate\' ] )' not in joined
    assert "_ord" not in joined and "_sup" not in joined
    assert 'combined' in joined
    ast.parse(chunk.split('\n')[0]) if False else None


def test_z_score_components_are_scale_free() -> None:
    """两分量都是 z 分数：整体等比缩放后 `combined` 必须逐行不变。

    这是相对判据的定义，不是缺陷。变异：把某一分量换成绝对量
    （例如原始赔率差）—— 本守卫红（缩放后会变）。
    """
    base = app.ScoreOddsAnalyzer(_frame()).run_full_analysis()
    scaled = app.ScoreOddsAnalyzer(
        _frame({k: round(v * 1.10, 4) for k, v in MARKET.items()})
    ).run_full_analysis()
    by_score = {r['score']: r['combined'] for _, r in scaled.iterrows()}
    for _, row in base.iterrows():
        assert by_score[row['score']] == pytest.approx(row['combined'], abs=1e-6)


# --------------------------------------------------------------------------- #
# 2. 行序无关：20 次打乱输入，首选/次选完全一致
# --------------------------------------------------------------------------- #
def test_row_order_shuffle_cannot_change_the_pick() -> None:
    """打乱输入行序 20 次，首选与次选必须唯一且不变。

    变异：把 `kind='mergesort'` 去掉并删掉 `rank_tie` 标记 —— 本守卫红
    （同价表上并列胜者随行序漂移）。
    """
    frame = _frame()
    seen = set()
    for _ in range(20):
        rows = list(frame.to_dict(orient='records'))
        random.shuffle(rows)
        verdict = app.ScoreOddsAnalyzerModule.analyze(
            {'ou_line': None}, pd.DataFrame(rows))
        seen.add((verdict.first_score, verdict.second_score) if verdict else None)
    assert len(seen) == 1, f'行序变化改变了结论：{seen}'


# --------------------------------------------------------------------------- #
# 3. 并列必须显式，不许被打破成「挑一个推荐」
# --------------------------------------------------------------------------- #
def test_ties_are_marked_and_not_broken() -> None:
    """`combined` 相同的行必须标 `rank_tie` 并交出 `tie_groups`。

    全同价表上所有行 `combined` 完全相等，必然形成一个大并列组。

    变异：把 `rank_tie` 恒置 False、或加一个次键把并列打破 —— 本守卫红。
    """
    # 市均与竞彩都取同一值：折价率整列相同 → z_d 整列 None；ln 概率整列相同 →
    # z_p 整列 None；于是所有行的 `combined` 完全相等，构成一个大并列组。
    flat = {k: 10.0 for k in JC}
    analyzer = app.ScoreOddsAnalyzer(_frame(flat, flat))
    out = analyzer.run_full_analysis()
    assert 'rank_tie' in out.columns
    assert analyzer.tie_groups, '全同价时必须交出并列组'
    assert max(len(g) for g in analyzer.tie_groups) >= 2
    # 并列组内的行必须全部带标记
    tied_scores = {s for group in analyzer.tie_groups for s in group}
    flagged = {r['score'] for _, r in out.iterrows() if r['rank_tie']}
    assert tied_scores <= flagged


def test_top_tie_makes_the_module_abstain() -> None:
    """首位并列时本模块**不投票**（返回 None），由上层标并列未定。

    变异：并列时按文本序挑第一个 —— 本守卫红。
    """
    flat = {k: 10.0 for k in JC}
    verdict = app.ScoreOddsAnalyzerModule.analyze({'ou_line': None}, _frame(flat, flat))
    assert verdict is None


# --------------------------------------------------------------------------- #
# 4. 相对结构改变必须改变结论
# --------------------------------------------------------------------------- #
def test_reversing_the_market_order_changes_the_pick() -> None:
    """把市均大小顺序整体倒置（相对结构反转），首选必须改变。

    变异：排序键只看 `is_suppressed` 一个布尔 —— 本守卫红。
    """
    base = _pick()
    values = sorted(MARKET.values())
    reversed_market = {
        score: values[len(values) - 1 - index]
        for index, score in enumerate(sorted(MARKET, key=lambda k: MARKET[k]))
    }
    assert _pick(reversed_market) != base


def test_pressing_the_hottest_score_changes_the_pick() -> None:
    """只把最热比分（市均最低）的竞彩压深 50%，首选必须改变。

    变异：`z_d` 分量不参与 `combined` —— 本守卫红（折价变了但排序不动）。
    """
    base = _pick()
    hottest = min(MARKET, key=lambda k: MARKET[k])
    pressed = dict(JC)
    pressed[hottest] = round(pressed[hottest] * 0.5, 4)
    assert _pick(jc=pressed) != base
