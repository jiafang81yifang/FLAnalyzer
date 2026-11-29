"""31 全表「缺 31 项」与「补齐成功」自相矛盾的守卫（缺陷 7，只诊断 + 改文案）。

缺陷现场：

    🔁 [31全表未齐] [竞彩-周一005] 卡萨皮亚 vs 布拉加 缺 比分选项缺31项(1-0/.../负其它)，先折入补齐再分析
    ✅ [31全表] 本地折入补齐成功: [竞彩-周一005] 卡萨皮亚 vs 布拉加

**诊断结论（见 internal/2026-11-29-live-log-defects.md）**：两条日志都不是假的，
假的是**第一条的措辞**。真实过程是：

  1. 进阶段2时 `theo_mkt_31_pack` 在 payload 里是**空的（0 行）**——31 全表
     还没建，不是「建好了但有 31 项缺」。审计对 0 行表逐项点名，于是输出
     「比分选项缺31项(全部31项)」，读起来像「补了 31 项缺项」。
  2. 紧接着的本地流程**第一次建表**：用 `direction_full_rows` / `jc_cross_rows`
     + 市均反推 + 竞彩官方 31 比分 + 冻结 λ 组装出 31 行，审计转 complete，
     然后打「补齐成功」。逻辑是对的（`a046955` 已经让成功行只在
     `audit.complete` 时出现），但「补齐」二字配上「缺 31 项」就自相矛盾。

所以本轮只改文案（并把两种处境分开），不动补齐逻辑——逻辑是好的。
这条守卫钉住：0 行表走「待建表」那条，且措辞里不再出现「缺」。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def test_an_unbuilt_pack_is_reported_as_pending_not_as_everything_missing() -> None:
    """0 行的表说「尚未建表」，不许说「缺 31 项」。"""
    assert '[31全表待建]' in SOURCE
    index = SOURCE.index('[31全表待建]')
    # 这条日志必须带「尚未建表(0行)」这个判据，读者一眼能看出是「还没建」。
    window = SOURCE[max(0, index - 500): index + 500]
    assert '31全表尚未建表(0行)' in window
    assert '_pack_rows0 == 0' in window


def test_the_pending_line_names_which_sources_are_merged() -> None:
    """待建表那条必须点名三个来源各有几项，否则读者不知道该等哪一步。"""
    index = SOURCE.index('[31全表待建]')
    window = SOURCE[max(0, index - 200): index + 900]
    assert '市均{' in window
    assert '竞彩31比分{' in window
    assert '冻结λ=' in window


def test_building_from_zero_rows_says_build_not_fold() -> None:
    """0 行进来建出来的表，成功日志说的是「建表成功」，不说「补齐」。"""
    assert "_build_word = '建表成功' if _pack_rows0 == 0 else '本地折入补齐成功'" in SOURCE


def test_an_actually_incomplete_pack_still_uses_the_fold_wording() -> None:
    """有行但缺项的，仍然走「未齐 / 折入补齐」那套措辞（原语义保留）。"""
    index = SOURCE.index('[31全表未齐]')
    window = SOURCE[max(0, index - 300): index + 300]
    assert '先折入补齐再分析' in window


def test_fold_success_is_still_gated_on_complete_audit() -> None:
    """成功行仍然只在 `audit.complete` 分支里（不因改文案而放宽）。"""
    index = SOURCE.index('_build_word = ')
    window = SOURCE[max(0, index - 700): index + 400]
    assert "if _cs31_audit.get('complete'):" in window
    assert '本地折入后仍不齐' in SOURCE
