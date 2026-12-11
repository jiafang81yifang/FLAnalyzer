"""演示 0球~7+ 均赔/比分表的两种渲染（从 `tg_goal_table` 的 `__main__` 外移）。

为什么单独成脚本：`tg_goal_table` 是 sibling 运行时模块，顶层**不许**有副作用
（打印、示例数据、`if __name__ == "__main__":` 演示段）。演示留在模块里，
内嵌版每次导入都会多出一段与生产无关的示例；脚本放进 `scripts/` 就只是脚本。

用法：
    python scripts/demo_goals_table.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tg_goal_table as tgt

#: 用户 2026-12-11 给的样例（赔率取自原文），覆盖 0球 / 1球 / 2球 三列。
SAMPLE_ITEMS = (
    ("0-0", 8.07),
    ("1-0", 7.60),
    ("0-1", 7.50),
    ("2-0", 12.68),
    ("1-1", 5.72),
    ("0-2", 11.59),
)


def main() -> int:
    items = [tgt.goal_bucket_score_odds(score, odd) for score, odd in SAMPLE_ITEMS]
    table = tgt.build_goals_0_to_7plus_table(items)

    print("== Markdown 表（0/1/2 三列）")
    print(tgt.render_goals_table_markdown(table, ["0", "1", "2"]))
    print()
    print("== 等宽表（同一份数据的 Telegram 版式，第 1 页）")
    data = tgt.goal_table_data_from_items(items)
    print("\n".join(tgt.build_goal_table_page_lines(data, 1)))
    print()
    print("== 逐列汇总（分子 / 分母 / 商）")
    for bucket in ("0", "1", "2"):
        cell = table[bucket]
        if cell["odds_sum"] is None:
            print(f"  {cell['column']}: 该列没有任何有赔率的比分 → —")
            continue
        print(
            f"  {cell['column']}: 分子 {cell['odds_sum']:.2f} ÷ 分母 "
            f"{cell['divisor']} = {cell['ball_mean']:.4f} → {cell['ball_mean']:.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
