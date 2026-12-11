"""r23 守卫：精简载荷 / 折价仲裁 / 门控标定 / 逐比分统一指标。

每条守卫都驱动**真实实现**，并且都在文件里给出「植入缺陷 → 期望变红」的
变异说明；`scripts/guard_mutations.py` 会真的把这些变异打进临时副本再跑一遍，
所以「变红」不是声称，是实测。

守卫分组：

* G1–G6：门控标定（固化阈值 / 绝对刻度 / 整体平移 / 空平局组 / 样本不足 / 两态）
* P1–P4：精简载荷（键集合、Top5 截断、缺失不许兜底、中文约束）
* S1–S2：`side` 唯一出处、折价率唯一实现
* M1–M2：首选方向不许静默回退、门控 `final_direction` 不许写死
* D1：`min_depth` 仍按比值量纲比较
"""
from __future__ import annotations

import inspect
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blade_deepseek_pipeline as pipe  # noqa: E402
import deepseek_compact_payload as compact  # noqa: E402
import score_direction_v3 as v3  # noqa: E402
import scoreline_arbitration as sa  # noqa: E402
import unified_scoreline_metric as um  # noqa: E402
from scoreline_arbitration import ScorelineOdds  # noqa: E402

DSA = pipe.DeepSeekAnalyzer

#: 一套「全盘压赔」的盘面（折价率全为正）：门控在这个形状上应当能放行。
HOT_PITCH = [
    ("0-0", 8.00, 7.20), ("1-1", 5.60, 5.10), ("2-2", 16.00, 13.60),
    ("1-0", 7.60, 6.90), ("2-0", 9.10, 8.10), ("2-1", 10.10, 8.60),
    ("3-0", 15.00, 12.60), ("0-1", 9.30, 8.20), ("1-2", 11.00, 9.40),
    ("0-2", 13.00, 11.50), ("3-1", 20.00, 17.00), ("3-2", 28.00, 24.00),
]
#: 一套「全盘高赔放水」的盘面（折价率全为负）。
COLD_PITCH = [
    ("0-0", 9.00, 10.80), ("1-1", 6.00, 6.60), ("2-2", 15.00, 16.50),
    ("1-0", 8.00, 8.80), ("2-0", 9.50, 10.40), ("2-1", 9.00, 11.00),
    ("3-0", 12.00, 12.70), ("0-1", 11.00, 12.60), ("1-2", 13.00, 14.20),
    ("0-2", 14.00, 15.30), ("3-1", 21.00, 23.00), ("3-2", 30.00, 33.00),
]


def _items(pitch):
    return [ScorelineOdds(score, mkt, jc) for score, mkt, jc in pitch]


def _draws(items):
    return [x for x in items if sa._side_of(x.score) == "平"]


# --------------------------------------------------------------------------- #
# G1：任一分位门槛改回字面量常数 → 红
# --------------------------------------------------------------------------- #
def test_G1_calibrated_floors_track_the_play_lines_not_literals(monkeypatch) -> None:
    """分位门槛必须随盘面变化，且不等于旧的三个字面量。

    变异（`scripts/guard_mutations.py` 的 `G1`）：把 `calibrate_draw_gate` 的返回值
    改成 `DrawGateConfig(0.05, -0.15, 0.03, available=True)` —— 两个盘面的门槛
    变成同一组数，本守卫的第二条断言立即红。
    """
    hot = sa.calibrate_draw_gate(_items(HOT_PITCH))
    cold = sa.calibrate_draw_gate(_items(COLD_PITCH))
    assert hot.available and cold.available
    for cfg in (hot, cold):
        assert (cfg.core_defense_floor, cfg.backup_floor, cfg.dump_ceiling) != (0.05, 0.03, -0.15)
    assert hot.core_defense_floor != cold.core_defense_floor
    assert hot.dump_ceiling != cold.dump_ceiling
    # 分位阶必须是比例，不是百分数刻度
    assert cfg_ranks_ok(hot)


def cfg_ranks_ok(cfg) -> bool:
    return all(0.0 < rank < 1.0 for rank in cfg.quantile_ranks)


# --------------------------------------------------------------------------- #
# G2：分位阶改成绝对百分数刻度 → 红
# --------------------------------------------------------------------------- #
def test_G2_quantile_ranks_are_proportions_not_percent_scales() -> None:
    """`quantile_ranks` 只允许 (0,1) 内的比例。

    变异（`G2`）：把 `calibrate_draw_gate` 的 `ranks` 改成 `(5.0, 3.0, -15.0)`
    （照搬旧阈值的百分点写法）—— 本守卫直接红。
    """
    cfg = sa.calibrate_draw_gate(_items(HOT_PITCH))
    assert cfg.quantile_ranks == (0.75, 0.50, 0.25)
    assert all(0.0 < rank < 1.0 for rank in cfg.quantile_ranks)
    # 门槛是赔率比值量纲（|值| 不会是一串百分数），与「5.0 / 3.0」那种刻度不同
    assert -1.0 < cfg.core_defense_floor < 1.0
    assert -1.0 < cfg.dump_ceiling < 1.0


# --------------------------------------------------------------------------- #
# G3（最关键）：整体折价率上移 10pp 后结论必须变
# --------------------------------------------------------------------------- #
def _shift(items, delta):
    out = []
    for x in items:
        target = x.discount_rate + delta
        jc = x.market_odds * (1.0 - target)
        out.append(ScorelineOdds(x.score, x.market_odds, max(jc, 1.0001)))
    return out


#: G3 用的盘面：全盘普遍放水，平局是「相对最抗跌」的一项——折价仍是负的。
#: 整体上移 10 个百分点后，平局折价转为正数，门控结论必须翻转。
G3_RATES = [
    ("0-0", -0.020), ("1-1", -0.050), ("2-2", -0.030),
    ("1-0", -0.090), ("2-0", -0.110), ("2-1", -0.070),
    ("3-0", -0.150), ("0-1", -0.100), ("1-2", -0.130),
    ("0-2", -0.180), ("3-1", -0.200), ("3-2", -0.120),
]


def _pitch_from_rates(rates, market=10.0):
    return [ScorelineOdds(score, market, market * (1.0 - rate)) for score, rate in rates]


def test_G3_whole_board_shift_changes_the_verdict() -> None:
    """同一场把折价率整体挪动 10 个百分点，门控结论必须跟着变。

    纯秩序统计量对整体平移是**不变量**——所以门槛必须带一个非可调锚
    （`discount_rate` 的代数零点 0），否则「全场普遍压赔」与「全场普遍放水」
    会被判成同一个结论。变异（`G3`）：把 `calibrate_draw_gate` 里的
    `max(q3, 0.0)` / `min(q1, 0.0)` 去锚成裸 `q3` / `q1`，本守卫红。
    """
    base = _pitch_from_rates(G3_RATES)
    shifted = _shift(base, 0.10)    # 整体上移 10pp：全场从放水翻到压赔
    before = sa.evaluate_draw_override_gate(
        14.0, 10.0, 9.0, _draws(base), calibration_items=base)
    after = sa.evaluate_draw_override_gate(
        14.0, 10.0, 9.0, _draws(shifted), calibration_items=shifted)
    assert before["allow_draw_override"] is False
    assert after["allow_draw_override"] is True
    assert before["calibration"]["core_defense_floor"] == 0.0
    assert after["calibration"]["core_defense_floor"] > 0.0


# --------------------------------------------------------------------------- #
# G4：平局组为空仍返回 True/False → 红
# --------------------------------------------------------------------------- #
def test_G4_empty_draw_group_is_undecidable_and_named() -> None:
    """平局组为空必须 `allow_draw_override=None` 并点名，不许给布尔。

    变异（`G4`）：`evaluate_draw_override_gate` 里把不可判定分支的
    `allow_draw_override` 改成 `False` —— 本守卫红。
    """
    items = _items(HOT_PITCH)
    non_draw = [x for x in items if sa._side_of(x.score) != "平"]
    gate = sa.evaluate_draw_override_gate(12.0, 10.0, 9.0, [], calibration_items=non_draw)
    assert gate["allow_draw_override"] is None
    assert gate["final_direction"] in ("胜", "负")
    assert gate["block_reasons"]
    assert any("平局组" in reason for reason in gate["block_reasons"])


# --------------------------------------------------------------------------- #
# G5：有效比分不足仍给出结论 → 红
# --------------------------------------------------------------------------- #
def test_G5_too_few_valid_scores_is_undecidable() -> None:
    """有效比分少于标定下限必须不可判定。

    变异（`G5`）：把 `MIN_VALID_SAMPLE_FOR_GATE` 改成 1 —— 本守卫红。
    """
    tiny = [ScorelineOdds("0-0", 8.0, 7.2), ScorelineOdds("1-1", 5.6, 5.1),
            ScorelineOdds("1-0", 7.6, 6.9)]
    gate = sa.evaluate_draw_override_gate(12.0, 10.0, 9.0, _draws(tiny), calibration_items=tiny)
    assert gate["allow_draw_override"] is None
    assert any("有效比分" in reason for reason in gate["block_reasons"])
    assert sa.calibrate_draw_gate(tiny).available is False


# --------------------------------------------------------------------------- #
# G6：批量 fixture 上门控只出一种结论 → 红
# --------------------------------------------------------------------------- #
def test_G6_batch_produces_both_verdicts() -> None:
    """批量盘面上必须两态都出现（全放行 / 全拦截都算红）。

    变异（`G6`）：把 `allow_draw_override` 恒置 True（或恒置 False）—— 本守卫红。
    """
    verdicts = set()
    for pitch in (HOT_PITCH, COLD_PITCH):
        items = _items(pitch)
        for sdp, sw, sl in ((14.0, 9.0, 8.0), (9.0, 12.0, 10.0)):
            gate = sa.evaluate_draw_override_gate(sdp, sw, sl, _draws(items), calibration_items=items)
            verdicts.add(gate["allow_draw_override"])
    assert True in verdicts
    assert False in verdicts


# --------------------------------------------------------------------------- #
# 逐比分统一指标：分层 / side / 折价率唯一实现
# --------------------------------------------------------------------------- #
def test_S1_side_is_never_recomputed_inside_the_metric() -> None:
    """`UnifiedScorelineMetric.side` 只是调用方填的字段，数据类不另算方向。

    变异（`S1`）：把 `side` 改成由 `score` 推出来的 property（复制一份判据）——
    本守卫红（AST 里出现对 `_score_wdl` 的调用，或写死的比分→方向表）。
    """
    import ast

    src = (ROOT / "unified_scoreline_metric.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    # 只认**代码**里的引用：docstring/注释里说明「唯一出处是 _score_wdl」是允许的。
    referenced = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            referenced.add(node.id)
        elif isinstance(node, ast.Attribute):
            referenced.add(node.attr)
    assert "_score_wdl" not in referenced, "数据类不得自己调用 _score_wdl 重算方向"
    assert "side" not in {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    metric = um.UnifiedScorelineMetric("1-1", "平", 5.60, 5.10, 0.20, 0.18)
    assert metric.side == "平"
    assert metric.to_llm_dict()["side"] == "平"


def test_S2_discount_rate_has_exactly_one_implementation() -> None:
    """折价率只有一个算式：`(M − J) / M`，两侧都调同一个函数。

    变异（`S2`）：在 `UnifiedScorelineMetric.jc_discount_rate` 里再写一遍
    `(self.market_odds - self.jc_odds) / self.market_odds` —— 本守卫红。
    """
    assert um.jc_discount_rate is sa.jc_discount_rate
    metric = um.UnifiedScorelineMetric("1-1", "平", 5.60, 5.10, 0.2, 0.18)
    assert metric.jc_discount_rate == pytest.approx(sa.jc_discount_rate(5.60, 5.10))
    assert sa.ScorelineOdds("1-1", 5.60, 5.10).discount_rate == pytest.approx(
        sa.jc_discount_rate(5.60, 5.10))
    src = (ROOT / "unified_scoreline_metric.py").read_text(encoding="utf-8")
    assert "(self.market_odds - self.jc_odds) / self.market_odds" not in src


def test_prob_eps_is_a_tolerance_never_a_default() -> None:
    """缺概率必须 `缺赔`，不许因为 eps 或「差值 0」被吞成 `同价`。

    变异（`EPS`）：把 `market_tag` 的 `diff is None` 分支改成 `return EVEN`——
    本守卫红。
    """
    missing = um.UnifiedScorelineMetric("1-1", "平", 5.60, 5.10, None, None)
    assert missing.market_tag is um.MarketSideTag.MISSING
    assert missing.to_llm_dict()["market_tag"] == "缺赔"
    even = um.UnifiedScorelineMetric("1-1", "平", 5.60, 5.10, 0.20, 0.20)
    assert even.market_tag is um.MarketSideTag.EVEN
    hot = um.UnifiedScorelineMetric("1-1", "平", 5.60, 5.10, 0.22, 0.20)
    assert hot.market_tag is um.MarketSideTag.MARKET_HOT


def test_prob_eps_cannot_swallow_the_whole_table() -> None:
    """把 `prob_eps` 调大到能吞掉几乎所有比分 → 红。

    变异（`EPS-BIG`）：`prob_eps` 默认值改成 1.0 —— 本守卫红。
    """
    assert um.UnifiedScorelineMetric.__dataclass_fields__["prob_eps"].default <= 1e-3
    spread = [0.30, 0.20, 0.10, 0.02]
    tagged = [um.UnifiedScorelineMetric(f"{i}-0", "胜", 5.0, 5.0, p, 0.0).market_tag
              for i, p in enumerate(spread)]
    assert tagged.count(um.MarketSideTag.EVEN) == 0


def test_metric_view_agrees_with_the_judgement_layer() -> None:
    """视图层（`market_tag`）与判定层（`split_hot_short`）在既有 fixture 上同标签。

    两层的**容差不同**，这是刻意的、必须写清：判定层（`_diff_bucket`）用 1e-9
    （百分点）只吸收浮点噪声；视图层的 `prob_eps=1e-4`（概率）是用户给定的
    「同价」容差，比判定层宽两个量级。于是存在一条窄带：`|diff|` 在
    `[1e-9, 1e-4)` 之间时，判定层给市热/市短、视图层给同价。按裁决，**判定层是
    权威**，视图层只做展示；所以本守卫断言两件事：

    1. 窄带之外必须逐项同标签（符号翻转、门槛错位都会在这里红）；
    2. 窄带内视图层必须是 `同价`（那是 `prob_eps` 的定义，不是不一致）。

    变异（`VIEW`）：把 `market_tag` 的符号翻过来 —— 第 1 条红。
    变异（`EPS-TIGHT`）：把 `prob_eps` 压到 1e-12 —— 第 2 条红。
    """
    import scripts.sweep_1000_regression as sweep

    checked = 0
    band = 0
    for index in (0, 1, 5, 11, 29):
        pack = sweep._pack(sweep._pick(index))
        rows = DSA._raw_odds_rows(pack)
        for row in rows:
            if row.get("market") is None or row.get("jc") is None:
                continue
            if row.get("prob_diff") is None or row.get("market_pct") is None:
                continue
            parts_row = DSA.split_hot_short([dict(row)])
            dynamic = (parts_row["hot"] and "市热") or (parts_row["short"] and "市短") or "同价"
            diff = float(row["prob_diff"]) / 100.0
            mkt_fair = float(row["market_pct"]) / 100.0
            metric = um.UnifiedScorelineMetric(
                str(row["score"]), str(row["wdl"]), float(row["market"]), float(row["jc"]),
                mkt_fair, mkt_fair - diff,
            )
            assert abs(metric.fair_prob_diff - diff) < 1e-12
            if abs(diff) < metric.prob_eps:
                band += 1
                assert metric.market_tag is um.MarketSideTag.EVEN
            else:
                assert metric.market_tag.value == dynamic, row["score"]
            checked += 1
    assert checked >= 100
    # 窄带语义单独钉住（真实 fixture 上恰好没有落在带内的项，所以显式构造一条）：
    # `|diff| = 1e-5` 落在 `prob_eps=1e-4` 内 → 同价；同一个 diff 在判定层
    # （eps=1e-9）仍是市热/市短。这条也是 `EPS-TIGHT` 变异的红点。
    band_metric = um.UnifiedScorelineMetric("1-1", "平", 6.0, 6.0, 0.20001, 0.20000)
    assert abs(band_metric.fair_prob_diff) < band_metric.prob_eps
    assert band_metric.market_tag is um.MarketSideTag.EVEN
    assert abs(band_metric.fair_prob_diff) > 1e-9


# --------------------------------------------------------------------------- #
# P1–P4：精简载荷
# --------------------------------------------------------------------------- #
GOOD_GATE = {
    "allow_draw_override": True,
    "final_direction": "平",
    "has_real_draw_defense": True,
    "anti_dump_pass": True,
    "core_discounts": {"0-0": 0.11, "1-1": 0.08},
    "block_reasons": [],
}


def test_P1_payload_key_set_is_fixed() -> None:
    """载荷键集合固定为五个顶层键、门控固定六个键。

    变异（`P1`）：往 payload 里多塞一个键（例如整个 `ds_payload`）—— 本守卫红。
    """
    text = compact.build_deepseek_compact_payload(
        {"home": "A", "away": "B"}, 20, 3, "胜", 0.42,
        [{"score": "1-1", "market_odds": 5.6, "jc_odds": 5.1,
          "discount_rate": 0.08, "discount_pct": "8.00%"}],
        dict(GOOD_GATE, s_draw_prot=12.0, best_non_draw_score=10.0), [],
    )
    built = json.loads(text)
    assert set(built) == {"match", "market_audit", "top_discounted_scores",
                          "draw_override_gate", "data_gaps"}
    assert set(built["market_audit"]) == {"valid_sample_count", "missing_odds_count",
                                          "model_top_direction", "model_top_prob"}
    assert set(built["draw_override_gate"]) == {
        "s_draw_prot", "best_non_draw_score", "allow_draw_override", "final_direction",
        "core_draw_discount_pct", "block_reasons"}


def test_P2_top_discounted_scores_keeps_only_five() -> None:
    """`top_discounted_scores` 只留前 5 条，且不二次转换字段。

    变异（`P2`）：去掉 `[:TOP_DISCOUNTED_LIMIT]` —— 本守卫红。
    """
    many = [{"score": f"{i}-0", "side": "胜", "market_odds": 9.0, "jc_odds": 8.0,
             "jc_discount_pct": 11.11, "raw_odds_diff": 1.0, "market_tag": "市热"}
            for i in range(9)]
    built = json.loads(compact.build_deepseek_compact_payload(
        {}, 20, 0, "胜", 0.4, many,
        dict(GOOD_GATE, s_draw_prot=12.0, best_non_draw_score=10.0), []))
    assert len(built["top_discounted_scores"]) == 5
    assert built["top_discounted_scores"][0]["jc_discount_pct"] == 11.11


def test_P3_missing_gate_inputs_give_none_never_booleans() -> None:
    """门控入参缺失必须 `None` + 点名，绝不给 True/False。

    变异（`P3`）：把 `allow_draw_override` 缺失分支改成 `False` —— 本守卫红。
    """
    empty = json.loads(compact.build_deepseek_compact_payload(
        {}, 20, 0, "胜", 0.4, [], {}, []))
    assert empty["draw_override_gate"]["allow_draw_override"] is None
    assert empty["data_gaps"]
    assert empty["draw_override_gate"]["block_reasons"]

    no_draw_scores = json.loads(compact.build_deepseek_compact_payload(
        {}, 20, 0, "胜", 0.4, [], {"s_draw_prot": 12.0}, []))
    assert no_draw_scores["draw_override_gate"]["allow_draw_override"] is None


def test_M2_final_direction_is_not_a_constant() -> None:
    """`final_direction` 不许写死：放行→平，拦截→非平局得分较高那侧。

    变异（`M2`）：把 `final_direction` 改成常量 `"平"` —— 本守卫红。
    """
    items = _items(HOT_PITCH)
    allow = sa.evaluate_draw_override_gate(14.0, 9.0, 8.0, _draws(items), calibration_items=items)
    block = sa.evaluate_draw_override_gate(8.0, 13.0, 11.0, _draws(items), calibration_items=items)
    assert allow["allow_draw_override"] is True and allow["final_direction"] == "平"
    assert block["allow_draw_override"] is False and block["final_direction"] == "胜"
    other = sa.evaluate_draw_override_gate(8.0, 9.0, 13.0, _draws(items), calibration_items=items)
    assert other["final_direction"] == "负"


# --------------------------------------------------------------------------- #
# M1：方向回退必须标 degraded
# --------------------------------------------------------------------------- #
def test_M1_fallback_direction_is_marked_degraded() -> None:
    """没有合法归因头向时，方向回退必须带 `degraded` 标记。

    变异（`M1`）：`arbitrate_match_prediction` 里回退分支不再拼接
    `DIRECTION_SOURCE_DEGRADED_MARK` —— 本守卫红。
    """
    items = _items(HOT_PITCH)
    out = sa.arbitrate_match_prediction(items, 8.0, 13.0, 11.0, model_top_direction=None)
    assert sa.DIRECTION_SOURCE_DEGRADED_MARK in str(out["direction_source"])
    headed = sa.arbitrate_match_prediction(items, 8.0, 13.0, 11.0, model_top_direction="负")
    assert sa.DIRECTION_SOURCE_DEGRADED_MARK not in str(headed["direction_source"])
    assert headed["main_direction"] == "负"


# --------------------------------------------------------------------------- #
# P4：中文输出约束必须在 messages 里
# --------------------------------------------------------------------------- #
def test_P4_chinese_directive_is_in_the_messages() -> None:
    """阶段2 messages 必须带中文输出约束（`COMPACT_SYSTEM_PROMPT` 本身不含）。

    变异（`P4`）：`build_compact_messages` 忽略 `chinese_directive` —— 本守卫红。
    """
    assert "中文" not in compact.COMPACT_SYSTEM_PROMPT
    messages = compact.build_compact_messages('{"match": {}}')
    assert [m["role"] for m in messages] == ["system", "user"]
    system = messages[0]["content"]
    assert system.startswith(compact.COMPACT_SYSTEM_PROMPT)
    assert "简体中文" in system
    assert "不得出现英文句子" in system
    with_full = compact.build_compact_messages("{}", chinese_directive=pipe.FULL_CHINESE_DIRECTIVE)
    assert pipe.FULL_CHINESE_DIRECTIVE in with_full[0]["content"]
    real = DSA.analyze_match_judgment({"home": "A", "away": "B", "theo_mkt_31_pack": {"rows": []}})
    assert real is not None


def test_P4c_prompt_latin_tokens_are_only_payload_keys() -> None:
    """`COMPACT_SYSTEM_PROMPT` 里的拉丁令牌**只允许是载荷的 JSON 键名**。

    用户给定的系统提示词逐字不可改，里面出现的 `data_gaps` /
    `top_discounted_scores` / `draw_override_gate` / `allow_draw_override` 是
    **载荷字段名**（模型必须按这些键名指代数据），`JSON` 是格式名。除此之外
    不允许有任何英文单词、英文小标题或英文术语——报告面已全面中文化，提示词
    也不该再教模型说英文。

    变异（`P4c`）：往提示词里加一句英文小标题（例如 `Risk notice:`）—— 本守卫红。
    """
    import re

    tokens = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", compact.COMPACT_SYSTEM_PROMPT))
    payload = json.loads(compact.build_deepseek_compact_payload(
        {"home": "A", "away": "B"}, 1, 0, "胜", 0.5, [], {}, []))
    allowed = {"JSON"}
    for key in payload:
        allowed.add(key)
    allowed.update(payload["market_audit"])
    allowed.update(payload["draw_override_gate"])
    stray = tokens - allowed
    assert not stray, f'提示词里出现与载荷键名无关的英文：{sorted(stray)}'


def test_P4b_stage2_sends_compact_messages(monkeypatch) -> None:
    """真实调用点发给模型的 messages 必须是精简载荷 + 中文约束。

    变异（`P4b`）：`analyze_match_judgment` 改回 `assemble_prompt(facts=...)` ——
    本守卫红（键集合与体积都不对）。
    """
    captured = []

    def _stub(messages=None, **_kwargs):
        captured.extend(messages or [])
        pipe._LAST_COMPLETION_ERROR = ""
        pipe._LAST_COMPLETION_LOCAL = False
        return "方向依据：占位。\n① 1-0 ② 2-0\n数据缺口：无。"

    monkeypatch.setattr(pipe, "deepseek_chat_completion", _stub)
    monkeypatch.setattr(pipe, "completion_failed", lambda _t: False)
    DSA.analyze_match_judgment({
        "home": "A", "away": "B", "match": "A vs B",
        "theo_mkt_31_pack": {"rows": []},
    })
    assert captured, "阶段2 没有发出任何 messages"
    system = next(m["content"] for m in captured if m["role"] == "system")
    user = next(m["content"] for m in captured if m["role"] == "user")
    assert compact.COMPACT_SYSTEM_PROMPT in system
    assert "简体中文" in system
    parsed = json.loads(user)
    assert set(parsed) == {"match", "market_audit", "top_discounted_scores",
                           "draw_override_gate", "data_gaps"}
    assert len(user) < 4000, f"精简载荷不该超过 4000 字符，实为 {len(user)}"


# --------------------------------------------------------------------------- #
# D1：min_depth 仍按比值量纲比较
# --------------------------------------------------------------------------- #
def test_D1_min_depth_stays_a_ratio() -> None:
    """`ScoreOddsAnalyzer` 的 `deviation` 必须是比值（0~1 量级），不是百分点。

    变异（`D1`）：把 `deviation` 换成百分数刻度（×100）或换成绝对赔率差 —— 本守卫红。
    """
    import app_v84_hermes as app

    market = {"1-0": 10.0, "2-0": 10.0, "0-0": 10.0}
    jc = {"1-0": 9.0, "2-0": 10.0, "0-0": 11.0}
    analyzer = app.ScoreOddsAnalyzer(app.ScoreOddsAnalyzer.frame_from_odds(market, jc))
    out = analyzer.run_full_analysis()
    deviations = list(out["deviation_rate"])
    assert deviations, "没有算出任何偏离率"
    assert all(-1.0 < d < 1.0 for d in deviations), deviations
    # 阈值也必须在同一量纲上：`min_depth` 是比值（0.03），不是 3 或 0.30 赔率点
    assert 0.0 < analyzer.min_depth < 1.0


def test_score_odds_deviation_is_the_negative_discount_rate() -> None:
    """`ScoreOddsAnalyzer` 的 `deviation_rate` 必须是 `-jc_discount_rate(M, J)`。

    变异（`D2`）：保留旧的 `(lottery - market) / lottery` —— 本守卫红。
    """
    import app_v84_hermes as app

    frame = app.ScoreOddsAnalyzer.frame_from_odds({"1-0": 10.0}, {"1-0": 9.0})
    out = app.ScoreOddsAnalyzer(frame).run_full_analysis()
    deviation = float(out["deviation_rate"].iloc[0])
    assert deviation == pytest.approx(-sa.jc_discount_rate(10.0, 9.0))
    # 旧式（分母是竞彩）在同一对数上给出不同的值：两者必须不相等，证明分母已统一
    old = (9.0 - 10.0) / 9.0
    assert not math.isclose(deviation, old, rel_tol=1e-9)


def test_ou_line_comparison_has_one_authority() -> None:
    """`infer_ou_call` 与 `convergence_arbitrator.ou_from_scores` 同判据、同词汇。

    变异（`OU`）：把 `compare_total_to_line` 的 `>` 改成 `>=` —— 本守卫红。
    """
    import convergence_arbitrator as arb

    assert sa.compare_total_to_line(3, 2.5) == "大"
    assert sa.compare_total_to_line(2, 2.5) == "小"
    assert sa.compare_total_to_line(2.5, 2.5) == "走水"
    assert sa.compare_total_to_line(None, 2.5) == "待定"
    assert sa.infer_ou_call("2-1", 2.5) == "大(2.50)"
    assert sa.infer_ou_call("1-0", 2.5) == "小(2.50)"
    assert sa.infer_ou_call("1-1", 2.0) == "走水(2.00)"
    assert sa.infer_ou_call(None, 2.5) == "待定"
    # 既有出口词汇不变
    assert arb.ou_from_scores("2-1", "1-0", line=2.5) == "大"
    assert arb.ou_from_scores("1-0", line=2.5) == "小"
    assert arb.ou_from_scores("2-0", line=2.0) == "走"


def test_calibration_is_deterministic_and_order_independent() -> None:
    """标定与输入顺序无关（同一盘面换顺序必须同一组门槛）。"""
    items = _items(HOT_PITCH)
    a = sa.calibrate_draw_gate(items)
    b = sa.calibrate_draw_gate(list(reversed(items)))
    assert (a.core_defense_floor, a.backup_floor, a.dump_ceiling) == (
        b.core_defense_floor, b.backup_floor, b.dump_ceiling)
    assert a.valid_sample_size == b.valid_sample_size


def test_gate_signature_exposes_no_literal_defaults() -> None:
    """`DrawGateConfig` 的默认值必须是 None / 0 / 空，不许是可用的阈值字面量。

    变异（`DEFAULTS`）：把某个字段默认值改回 0.05 —— 本守卫红。
    """
    cfg = sa.DrawGateConfig()
    assert cfg.core_defense_floor is None
    assert cfg.backup_floor is None
    assert cfg.dump_ceiling is None
    assert cfg.available is False
    assert cfg.missing
    sig = inspect.signature(sa.evaluate_draw_override_gate)
    assert sig.parameters["cfg"].default is None
