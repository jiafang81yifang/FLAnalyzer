"""【视角7：顺位追踪矩阵与拓扑过滤器】已按用户要求整段删除。

用户 2026-11-29 原话：关闭 TG 报告中的「视角7：顺位追踪矩阵」与「拓扑过滤器输出」
这两段，把原有的定义和逻辑全部删除清除（不是加开关隐藏，是删代码）。

删除面（本文件原先把它们逐个钉成契约，所以整份重写）：

  * 报告段 `🧭【视角7：顺位追踪矩阵与拓扑过滤器】` 与它的 26 行版式；
  * 段内那套东西：四维顺位精算表、位移极差、拓扑角色、马尔可夫稳态、Fisher 权重；
  * 装配侧：`_rtm7_pool` / `_rank7_lines` / `rank_tracking_tg_lines` 三个入口；
  * 注册表里的段名（`REGISTERED_TG_SECTIONS`）。

**没有**因此放宽任何仍然有效的断言：这三件事仍然由别的守卫钉着——
市热/市短判据只有 `split_hot_short` 一份（`test_hot_short_research`）、
等宽块归属（`test_tg_pre_blocks`）、分页不切表（`test_matrix_grid_pagination`）。

本文件现在守的是「删除确实发生了」：段名不在注册表里、渲染结果里不出现这些
字样、装配侧不再读那两个字段、源码里没有残留的渲染函数。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    app = importlib.import_module('app_v84_hermes')

DSA = pipe.DeepSeekAnalyzer
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
PIPE_SOURCE = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')

FORBIDDEN = ('视角7', '顺位追踪', '拓扑过滤器')


def test_section_name_is_not_registered() -> None:
    """段名必须从注册表里消失，否则边界扫描还会为它切一段。"""
    assert '【视角7：顺位追踪矩阵与拓扑过滤器】' not in DSA.REGISTERED_TG_SECTIONS
    assert not any('视角7' in name for name in DSA.REGISTERED_TG_SECTIONS)


def test_rendered_report_never_contains_the_section() -> None:
    """真实装配路径跑一遍：六项里的任何一个字样都不许出现。"""
    pack = {'rows': [
        {'score': '1-0', 'market_odds_raw': 6.0, 'jc_odds_raw': 8.0},
        {'score': '0-0', 'market_odds_raw': 9.0, 'jc_odds_raw': 7.0},
    ]}
    text = '\n'.join(DSA.build_deepseek_only_tg_sections(
        title_line='[周六001] 甲队 vs 乙队 2026-11-28 03:30',
        theo_mkt_31_tg_lines=DSA.format_theo_mkt_31_tg_lines(
            pack, home='甲队', away='乙队'),
        ds_payload={'theo_mkt_31_pack': pack},
        heat_tg_lines=['HEATMARK'],
        home='甲队', away='乙队',
    ))
    for needle in FORBIDDEN:
        assert needle not in text, needle


def test_pipeline_source_has_no_residue() -> None:
    """源码里没有残留的渲染函数或段名（注释里的迁移说明不算）。"""
    assert 'rank_tracking_tg_lines' not in PIPE_SOURCE
    for needle in FORBIDDEN:
        residue = [
            ln for ln in PIPE_SOURCE.splitlines()
            if needle in ln and '删除' not in ln
        ]
        assert not residue, residue


def test_app_assembly_no_longer_reads_the_removed_fields() -> None:
    """装配侧不再产出 / 读取这两段的字段。"""
    assert '_rank7_lines' not in APP_SOURCE
    assert '_rtm7_pool' not in APP_SOURCE
    assert 'rank_tracking_tg_lines=' not in APP_SOURCE


def test_build_tg_view_is_gone() -> None:
    """`RankTrackingMatrix.build_tg_view` 是这两段唯一的 TG 出口，必须删掉。"""
    assert not hasattr(app.RankTrackingMatrix, 'build_tg_view')
