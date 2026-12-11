"""scoreline_arbitration 的手工演示（sibling 模块顶层不许有 `__main__` 演示）。

用户原文第三份带一段 `if __name__ == "__main__":` 样本，按本仓规矩外移到这里：
`unified_odds_evaluator` 同一条约定——模块本身只导出纯函数与数据类，演示、打印、
样本数据全部留在 `scripts/` 下。

用法：

    python scripts/demo_scoreline_arbitration.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scoreline_arbitration import (  # noqa: E402 - 需要仓库根先进 sys.path
    ScorelineOdds,
    arbitrate_match_prediction,
    evaluate_draw_override_gate,
    get_top_discounted_scores,
)

SAMPLE_ODDS = [
    ScorelineOdds("0-0", 8.07, 10.00),
    ScorelineOdds("1-1", 5.72, 5.50),
    ScorelineOdds("2-2", 14.75, 11.00),
    ScorelineOdds("1-2", 9.93, 7.50),
    ScorelineOdds("2-1", 10.09, 8.00),
    ScorelineOdds("0-2", 11.59, 11.00),
    ScorelineOdds("1-0", 7.60, 8.25),
]


def main() -> None:
    print("Top 5 竞彩折价率比分：", get_top_discounted_scores(SAMPLE_ODDS, top_n=5))
    gate = evaluate_draw_override_gate(
        s_draw_prot=12.1212,
        s_win=10.3123,
        s_loss=9.0444,
        draw_items=[x for x in SAMPLE_ODDS if x.score in ("0-0", "1-1", "2-2")],
    )
    print("平局反超门控结果：", gate)
    print(
        "组合仲裁：",
        arbitrate_match_prediction(
            SAMPLE_ODDS,
            s_draw_prot=12.1212,
            s_win=10.3123,
            s_loss=9.0444,
            model_top_direction="负",
            ou_line=2.50,
        ),
    )


if __name__ == "__main__":
    main()
