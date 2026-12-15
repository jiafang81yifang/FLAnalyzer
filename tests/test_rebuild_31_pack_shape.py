"""重建路径读的是阶段1 真实落盘形状：31 表行骨架取自 `pool31_enriched`、嵌套敞口信号随记录落盘。

这两条原在 `tests/test_five_stage_report_pack.py`，该文件随五阶绞杀引擎整体删除；
其余用例测的是引擎出报块（`critical_matrix`），对象已不存在。这两条测的
`rebuild_pipeline_bundle_from_history` / `theo_mkt_31_pack` / `hot_short_diagnostic` 与
阶段1 落盘语句仍在生产代码里，所以原样保留。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import os
import sys
from pathlib import Path
from typing import Any

os.environ.setdefault('BLADE_HEADLESS', '1')

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')
    _market_mod = importlib.import_module('test_engine_market_odds_input')

import pytest

DSA = pipe.DeepSeekAnalyzer
FID = '1341285'


@pytest.fixture(autouse=True)
def _offline_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    """重建路径会补抓六盘口（`_ensure_mobile_six`）并重写记录里的行情块。

    本文件测的是「重建读的是哪一份落盘形状」，不是抓取层；放真实网络进来，
    夹具里的 `six_market_mobile.ou_over_water` / `mobile_exchange_pnl` 会被一次
    405 失败覆盖掉，测出来的「缺」是抓取失败的假红。与同族用例一致地全部桩掉。
    """
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda rec: True)


def _record(*, market: bool = True) -> dict[str, Any]:
    """一份**阶段1 真实落盘形状**的记录（广岛 场同构）。

    `market=False` 造的是「市均全空」那一场：真实记录里市均抓不到时
    `correct_score_page_avg` 就是空 dict，`pool31_enriched` 里有理论列但市均全 None。
    """
    mkt = _market_mod._market_for(1.45, 1.10) if market else {}
    jc = _market_mod._jc_for(mkt, _market_mod.HEAT6, _market_mod.SHORT2) if market else {}
    rec: dict[str, Any] = {
        'id': FID,
        'okooo_match_id': FID,
        'match': '广岛三箭 vs 神户胜利',
        'cn_name': '广岛三箭 vs 神户胜利',
        'home_team': '广岛三箭',
        'away_team': '神户胜利',
        'no': '周六001',
        'time': '2026-12-06 18:00',
        'match_time': '2026-12-06 18:00',
        'kickoff_time': '18:00',
        'kickoff_source': 'okooo',
        'status': 'pending',
        'pipeline_scrape_done': True,
        'pipeline_phase': 'stage1',
        'lam_h': 1.45,
        'lam_a': 1.10,
        'lambda_home': 1.45,
        'lambda_away': 1.10,
        'ou_line': 2.5,
        'asian_handicap': -0.5,
        'odds_1x2': {'home': 2.10, 'draw': 3.40, 'away': 3.20},
        'odds_correct_score': dict(mkt),
        'correct_score_page_avg': dict(mkt),
        'jc_score_odds': dict(jc),
        # 阶段1 真正落下来的就是这一份 31 行（理论列）；`direction_full_rows` /
        # `jc_cross_rows` 从来没落过 —— 这正是断链点 1。
        'pool31_enriched': [],
        # 阶段1 落的是**摊平**的敞口三项（断链点 2：从来不落 `ai_fund_signal`）。
        #
        # 敞口取 `away` 而不是 `home`：2026-12-09 起候选池先按**只数归因方向**收窄，
        # 本场归因方向是「胜」，而敞口 `home` 正是「胜」——第一刀会把收窄后的池
        # 整批斩掉，于是引擎给不出结论（那种边界见 `test_exposure_colliding_with_
        # the_attributed_direction_empties_the_pool_and_says_so`）。本文件钉的是
        # 「31 表进引擎、第二刀开火」，敞口取相反一侧不影响这条判据。
        'exposure_direction': 'away',
        'exposure_score': '2-0',
        'defense_focus': 'draw',
        'profit_bias': 'home',
        'fund_direction': 'home',
        'fund_anomaly': False,
        'return_rate_avg': 0.0,
        'six_market_mobile': {
            'asian_handicap': -0.5,
            'ou_line': 2.5,
            # 澳客手机大小球上盘水位 —— 抓取层真实写的就是这一格（断链点 3）。
            'ou_over_water': 1.35,
            'ou_under_water': 3.10,
            'odds_1x2': {'home': 2.10, 'draw': 3.40, 'away': 3.20},
            'jc_handicap': -1,
        },
        'mobile_exchange_pnl': {'available': False, 'reason': 'fixture_absent'},
    }
    return rec


def _rebuild(rec: dict[str, Any]) -> dict[str, Any]:
    with contextlib.redirect_stdout(io.StringIO()):
        return app.rebuild_pipeline_bundle_from_history(
            rec, fid=str(rec.get('id')), cn_name=rec['match'],
        )


def test_rebuild_builds_a_31_pack_with_real_market_odds() -> None:
    """31 表的 `market_odds_raw` 非空行数必须 > 0（修复前恒 0，因为行骨架取错了地方）。"""
    bundle = _rebuild(_record())
    pack = (bundle.get('ds_payload') or {}).get('theo_mkt_31_pack') or {}
    rows = [r for r in (pack.get('rows') or []) if isinstance(r, dict)]
    assert rows, '重建出来的 31 表一行都没有 —— 引擎读不到市均'
    n_raw = sum(1 for r in rows if r.get('market_odds_raw') is not None)
    assert n_raw > 0, f'31 表 {len(rows)} 行里 market_odds_raw 全空，市热/市短无从谈起'
    diag = DSA.hot_short_diagnostic(pack)
    assert 'raw' not in diag
    assert diag['prob']['hot'] + diag['prob']['short'] > 0, diag['prob']


def test_new_records_persist_the_nested_signal_too() -> None:
    """阶段1 现在同时落嵌套 `ai_fund_signal` 与 `defense_focus`，两种读法都有值。"""
    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert '"ai_fund_signal": dict(ai_fund_signal or {})' in src, (
        '阶段1 没把 ai_fund_signal 落盘：重建路径读不到敞口三件套'
    )
    assert "\"defense_focus\": ai_fund_signal.get('defense_focus', '')" in src
