"""31 项竞彩比分盘的**固定目录归属**（市短矩阵 12 / 市热矩阵 10 / 缺赔 9）。

用户 2026-12-09 逐字给定的模块本体，只做了三处必要修正（见下）。

本模块回答两件事：某个比分在这套 31 项盘里属于哪一张固定矩阵；按矩阵类型与
胜平负方向筛选一批候选比分。**不看赔率、不联网、不 print、无副作用**，因此可以
被 ``scripts/build_single_file.py`` 内嵌进单文件版。

## 分层（2026-12-10 定案）

* **静态层（本模块）**：31 项目录归属，纯字符串，与当天赔率无关。它负责
  **矩阵分类**与**按矩阵/方向过滤候选**（`filter_scores` 正是干这个的），
  但**不得改写本场归属**——那由动态层给出。
* **动态层**（``split_hot_short`` 的去水概率差）：回答本场哪些比分偏热偏冷、
  本场归因计数与头向。

两层并存，各自都有职责，**不互相顶替**：同一个比分可以「静态属于市热」而
「本场归属市短」，报告必须并列写出并标层名（``静态基线（31项目录）`` /
``本场归属（动态）``）。

## 口径红线（用户 2026-12-09 定，违反即算两把尺子混用）

* 本模块的「市短 / 市热 / 缺赔」是**固定目录归属**，纯结构性，与当天赔率无关：
  31 项 = 市短 12 + 市热 10 + 缺赔 9，与 ``score_matrices.THIRTY_ONE_SCORES``
  集合完全相等。
* 本场「市热 / 市短」的**唯一判据**是
  ``blade_deepseek_pipeline.DeepSeekAnalyzer.split_hot_short``（去水隐含概率差），
  本模块不覆盖、不参与、也不许被拿来顶替它。两套名字撞车但不是一回事：
  报告里必须分名写「静态基线（31项目录）=」与「本场归属（动态）=」。
* 本模块负责**静态分类**与**按矩阵/方向过滤候选**；不改写本场归属（那是动态层
  的事）。不进权重、不做 veto、不进市热/市短命中分母。

## 「缺赔」是目录级语义

这里的 9 项是竞彩单边 5 球封顶的 6 个独立格（5-0/5-1/5-2/0-5/1-5/2-5）加 3 个
「其它」聚合桶，结构上就是「这套 31 项盘在这个位置上**市场从来没有报价**」，
**不是**「今天这家抓包漏了」。本场到底有没有报价，唯一判据仍是
``score_matrices._jc_filled_scores``——缺源不补造，两者不得互相顶替。
"""
from __future__ import annotations  # noqa: I001 - 用户原文 import 顺序（pandas 在后），逐字保留

from dataclasses import dataclass, asdict
from typing import Iterable, Sequence  # noqa: UP035 - 用户原文写法，逐字保留

# 修正 3/3 定案：**保留顶层 `import pandas as pd`**（brief §2.3 的第一个选项）。
# 实测依据：单文件内嵌块先于 app 自己 `:794` 的 pandas 导入执行，但 app 本来就
# 无条件导入 pandas（`requirements.txt` 硬依赖），所以总启动耗时实测无变化
# （改前 1.354/1.364s，改后 1.336/1.350s，同机同环境各三次），
# `scripts/verify_embedded_modules.py` 26 个模块 0 mismatch、单文件版启动正常。
# 两个条件都没触发，就不下沉成惰性导入，离用户原文更近一步。
import pandas as pd


# 1. 市短比分矩阵（12项）
SHORT_MATRIX: dict[str, list[str]] = {
    "胜": ["3-1", "4-0", "4-1", "4-2"],
    "平": ["0-0", "1-1"],
    "负": ["0-1", "0-2", "0-3", "0-4", "1-4", "2-4"],
}

# 2. 市热·胜平负比分矩阵（10项）
HOT_MATRIX: dict[str, list[str]] = {
    "胜": ["1-0", "2-0", "2-1", "3-0", "3-2"],
    "平": ["2-2", "3-3"],
    "负": ["1-2", "1-3", "2-3"],
}

# 3. 缺赔/长尾比分（9项，与市短12项 + 市热10项构成31项）
OTHER_MATRIX: dict[str, list[str]] = {
    "胜": ["5-0", "5-1", "5-2", "胜其它"],
    "平": ["平其它"],
    "负": ["0-5", "1-5", "2-5", "负其它"],
}


def _flatten_matrix(matrix_by_dir: dict[str, list[str]]) -> dict[str, str]:
    """将 {方向: [比分列表]} 展平为 {比分: 方向}。"""
    mapping: dict[str, str] = {}
    for direction, scores in matrix_by_dir.items():
        for sc in scores:
            mapping[sc.strip()] = direction
    return mapping


SHORT_SCORE_TO_DIR: dict[str, str] = _flatten_matrix(SHORT_MATRIX)
HOT_SCORE_TO_DIR: dict[str, str] = _flatten_matrix(HOT_MATRIX)
OTHER_SCORE_TO_DIR: dict[str, str] = _flatten_matrix(OTHER_MATRIX)


def _normalize_score(score: str) -> str:
    """比分入口归一：`：` 与 `:` 一律换成 `-`。

    **修正 1/3（入口分隔符归一）**。用户原文只在 `identify_score` 里做了
    ``strip()``。本仓库全线（``score_matrices``、``blade_deepseek_pipeline``
    的 ``_norm_score``）都用 ``replace('：','-').replace(':','-')`` 归一，
    不归一的话 ``"3:1"`` 会落进「未知」，同一份报告里同一个比分就有两个归属。

    只加在**入口**（`identify_score` / `infer_direction_from_score` /
    `filter_scores` 的入参）；`SHORT_MATRIX` 等常量字面量保持用户原文不动。
    """
    return str(score if score is not None else '').replace('：', '-').replace(':', '-').strip()


def infer_direction_from_score(score: str) -> str | None:
    """无赔率条件下，直接由比分字符串推断胜/平/负方向。"""
    s = _normalize_score(score)
    if s == "胜其它":
        return "胜"
    if s == "平其它":
        return "平"
    if s == "负其它":
        return "负"

    if "-" not in s:
        return None

    parts = s.split("-", 1)
    try:
        home_goals = int(parts[0].strip())
        away_goals = int(parts[1].strip())
    except ValueError:
        return None

    if home_goals > away_goals:
        return "胜"
    if home_goals == away_goals:
        return "平"
    return "负"


def build_score_matrix_df() -> pd.DataFrame:
    """构建31项标准比分的纯矩阵归因表（不含赔率、差值与队名）。"""
    rows: list[dict] = []

    for sc, direction in SHORT_SCORE_TO_DIR.items():
        rows.append(
            {
                "score": sc,
                "direction": direction,
                "matrix_type": "市短",
                "matrix_label": f"市短·{direction}",
            }
        )

    for sc, direction in HOT_SCORE_TO_DIR.items():
        rows.append(
            {
                "score": sc,
                "direction": direction,
                "matrix_type": "市热",
                "matrix_label": f"市热·{direction}",
            }
        )

    for sc, direction in OTHER_SCORE_TO_DIR.items():
        rows.append(
            {
                "score": sc,
                "direction": direction,
                "matrix_type": "缺赔",
                "matrix_label": f"缺赔·{direction}",
            }
        )

    return pd.DataFrame(rows)


SCORE_MATRIX_DF: pd.DataFrame = build_score_matrix_df()
SCORE_META_MAP: dict[str, dict] = {
    row["score"]: row for row in SCORE_MATRIX_DF.to_dict(orient="records")
}


@dataclass
class ScoreTag:
    score: str
    direction: str | None
    matrix_type: str
    matrix_label: str
    is_known_31: bool


def identify_score(score: str) -> ScoreTag:
    """识别单个比分所属矩阵（市短 / 市热 / 缺赔 / 未知）及胜平负方向。"""
    s = _normalize_score(score)
    meta = SCORE_META_MAP.get(s)
    if meta:
        return ScoreTag(
            score=s,
            direction=meta["direction"],
            matrix_type=meta["matrix_type"],
            matrix_label=meta["matrix_label"],
            is_known_31=True,
        )

    return ScoreTag(
        score=s,
        direction=infer_direction_from_score(s),
        matrix_type="未知",
        matrix_label="未知",
        is_known_31=False,
    )


def filter_scores(
    scores: Sequence[str],
    matrix_types: Sequence[str] | None = None,
    directions: Sequence[str] | None = None,
    exclude_missing: bool = True,
) -> list[str]:
    """
    赛前比分过滤函数：
    - scores: 待筛选的候选比分序列
    - matrix_types: 允许的矩阵类型，如 ["市短"]、["市热"] 或 ["市短", "市热"]
    - directions: 允许的胜平负方向，如 ["胜", "平"]
    - exclude_missing: 是否排除“缺赔”项（默认 True）

    ``exclude_missing`` 的语义
    --------------------------
    **默认排除缺赔**（用户 2026-12-10 规则：「常规过滤与候选池默认排除缺赔」）。

    ``缺赔`` 是「这套 31 项盘在这个位置上市场从来没有报价」，不是「今天漏抓」；
    它们不是本场市场证据，所以默认不进候选池。

    需要 31 项全量核对时（例如复盘逐项对账、排查缺赔本身），显式传 ``False``，
    并在报告里标注这是全量口径——否则读者会把「31 项都列出来了」误读成
    「31 项都有市场报价」。
    """
    result: list[str] = []
    allowed_types = set(matrix_types) if matrix_types is not None else None
    allowed_dirs = set(directions) if directions is not None else None

    for sc in scores:
        tag = identify_score(sc)
        if exclude_missing and tag.matrix_type == "缺赔":
            continue
        if allowed_types is not None and tag.matrix_type not in allowed_types:
            continue
        if allowed_dirs is not None and tag.direction not in allowed_dirs:
            continue
        result.append(tag.score)

    return result


def identify_match_candidates(
    match_id: str,
    candidate_scores: Sequence[str],
) -> dict:
    """
    逐场比赛自动识别多个候选比分的矩阵归属与方向分布（不含队名）。
    """
    tagged_list = [asdict(identify_score(s)) for s in candidate_scores]
    short_scores = [x["score"] for x in tagged_list if x["matrix_type"] == "市短"]
    hot_scores = [x["score"] for x in tagged_list if x["matrix_type"] == "市热"]
    missing_scores = [x["score"] for x in tagged_list if x["matrix_type"] == "缺赔"]
    unknown_scores = [x["score"] for x in tagged_list if x["matrix_type"] == "未知"]

    rank1_type = tagged_list[0]["matrix_type"] if len(tagged_list) >= 1 else None
    rank2_type = tagged_list[1]["matrix_type"] if len(tagged_list) >= 2 else None

    return {
        "match_id": match_id,
        "candidate_count": len(tagged_list),
        "rank1_score": tagged_list[0]["score"] if len(tagged_list) >= 1 else None,
        "rank1_matrix_type": rank1_type,
        "rank2_score": tagged_list[1]["score"] if len(tagged_list) >= 2 else None,
        "rank2_matrix_type": rank2_type,
        "short_scores": short_scores,
        "hot_scores": hot_scores,
        "missing_scores": missing_scores,
        "unknown_scores": unknown_scores,
        "has_short": len(short_scores) > 0,
        "has_hot": len(hot_scores) > 0,
        "details": tagged_list,
    }


def _rank_matrix_summary(detail_df: pd.DataFrame, rank_no: int) -> dict:
    """统计指定候选顺位（如 1 或 2）属于“市短”与“市热”的数量及占比。"""
    # 修正 4（防御性，不改任何真实输入的读数）：整批候选为空时 `detail_df` 是
    # 无列空表，原文直接下标取 `cand_rank` 会 KeyError。空批次没有「第 N 候选」，
    # 返回与空输入分支同形状的零值，而不是抛异常把调用方一起带崩。
    if detail_df.empty or "cand_rank" not in detail_df.columns:
        return {
            "count": 0,
            "short_count": 0,
            "hot_count": 0,
            "short_ratio": 0.0,
            "hot_ratio": 0.0,
            "matrix_type_counts": {},
        }
    sub = detail_df[detail_df["cand_rank"] == rank_no]
    total = len(sub)
    short_cnt = int((sub["matrix_type"] == "市短").sum()) if total > 0 else 0
    hot_cnt = int((sub["matrix_type"] == "市热").sum()) if total > 0 else 0
    return {
        "count": total,
        "short_count": short_cnt,
        "hot_count": hot_cnt,
        "short_ratio": round(short_cnt / total, 4) if total > 0 else 0.0,
        "hot_ratio": round(hot_cnt / total, 4) if total > 0 else 0.0,
        "matrix_type_counts": sub["matrix_type"].value_counts().to_dict() if total > 0 else {},
    }


def summarize_prematch_matches(
    matches: Iterable[dict],
    id_key: str = "match_id",
    candidates_key: str = "candidates",
) -> dict:
    """
    批量自动识别各场比赛并统计赛前比分归因汇总（不含队名），
    并单独拆出第一候选（cand_rank == 1）与第二候选（cand_rank == 2）的市短/市热统计。
    """
    match_list = list(matches)
    if not match_list:
        empty_rank = {
            "count": 0,
            "short_count": 0,
            "hot_count": 0,
            "short_ratio": 0.0,
            "hot_ratio": 0.0,
            "matrix_type_counts": {},
        }
        return {
            "match_count": 0,
            "total_candidates": 0,
            "matrix_type_counts": {},
            "matrix_type_ratios": {},
            "direction_counts": {},
            "direction_ratios": {},
            "matrix_label_counts": {},
            "match_short_coverage": 0.0,
            "match_hot_coverage": 0.0,
            "rank1_summary": empty_rank,
            "rank2_summary": empty_rank,
            "match_df": pd.DataFrame(),
            "detail_df": pd.DataFrame(),
        }

    match_rows: list[dict] = []
    all_detail_rows: list[dict] = []

    for m in match_list:
        m_id = str(m.get(id_key, ""))
        raw_cands = m.get(candidates_key)
        if raw_cands is None and "pred_score" in m:
            raw_cands = [m["pred_score"]] if m["pred_score"] else []
        cands = [str(x).strip() for x in (raw_cands or []) if str(x).strip()]

        info = identify_match_candidates(match_id=m_id, candidate_scores=cands)
        match_rows.append(
            {
                "match_id": info["match_id"],
                "candidate_count": info["candidate_count"],
                "rank1_score": info["rank1_score"],
                "rank1_matrix_type": info["rank1_matrix_type"],
                "rank2_score": info["rank2_score"],
                "rank2_matrix_type": info["rank2_matrix_type"],
                "short_scores": "/".join(info["short_scores"]),
                "hot_scores": "/".join(info["hot_scores"]),
                "missing_scores": "/".join(info["missing_scores"]),
                "has_short": info["has_short"],
                "has_hot": info["has_hot"],
            }
        )

        for idx, d in enumerate(info["details"], start=1):
            row = dict(d)
            row["match_id"] = m_id
            row["cand_rank"] = idx
            all_detail_rows.append(row)

    match_df = pd.DataFrame(match_rows)
    detail_df = pd.DataFrame(all_detail_rows)

    total_cands = len(detail_df)
    total_matches = len(match_df)

    type_counts = (
        detail_df["matrix_type"].value_counts().to_dict() if total_cands > 0 else {}
    )
    type_ratios = (
        {k: round(v / total_cands, 4) for k, v in type_counts.items()}
        if total_cands > 0
        else {}
    )

    dir_counts = (
        detail_df["direction"].fillna("未知").value_counts().to_dict()
        if total_cands > 0
        else {}
    )
    dir_ratios = (
        {k: round(v / total_cands, 4) for k, v in dir_counts.items()}
        if total_cands > 0
        else {}
    )

    label_counts = (
        detail_df["matrix_label"].value_counts().to_dict() if total_cands > 0 else {}
    )

    short_cov = round(float(match_df["has_short"].mean()), 4) if total_matches > 0 else 0.0
    hot_cov = round(float(match_df["has_hot"].mean()), 4) if total_matches > 0 else 0.0

    rank1_summary = _rank_matrix_summary(detail_df, rank_no=1)
    rank2_summary = _rank_matrix_summary(detail_df, rank_no=2)

    return {
        "match_count": total_matches,
        "total_candidates": total_cands,
        "matrix_type_counts": type_counts,
        "matrix_type_ratios": type_ratios,
        "direction_counts": dir_counts,
        "direction_ratios": dir_ratios,
        "matrix_label_counts": label_counts,
        "match_short_coverage": short_cov,
        "match_hot_coverage": hot_cov,
        "rank1_summary": rank1_summary,
        "rank2_summary": rank2_summary,
        "match_df": match_df,
        "detail_df": detail_df,
    }
