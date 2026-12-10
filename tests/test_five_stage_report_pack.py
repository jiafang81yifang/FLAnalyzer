"""出报侧【五阶绞杀研判】必须读到与阶段1同一份 31 包里的那六个字段。

## 缺陷（用户 r13 实机日志，广岛三箭 vs 神户胜利，okooo mid=1341285）

阶段1 明明算出了市热/市短：

    📊 [五阶绞杀·市热市短] 原始赔率差口径: 市热 9 / 市短 13（缺失 9）
    📊 [五阶绞杀·市热市短·差中位数] 原始赔率差 热 +1.04 / 短 -2.83

推给 TG 的同一场却是：

    缺 max_exposure_dir，未启用第 1 刀（敞口熔断）
    缺 market_heat_scores，未启用第 2 刀（市热比分清除）
    [第二刀-市热剿杀] 未启用（缺 market_heat_scores），本刀未剔除任何候选

六个字段：`max_exposure_dir` / `hot_score` / `defense_focus` /
`market_heat_scores` / `market_short_scores` / `over_odds`。

## 断链点（三条，都在「重建」这一侧）

`rebuild_pipeline_bundle_from_history` 是阶段2 发报实际读的那条路。它把
引擎入参从**另一份形状**拼出来，而那份形状与阶段1 落盘的东西对不上：

1. **31 表的行骨架**只读 `direction_full_rows` / `jc_cross_rows`。阶段1 从不落
   这两个键，它落的是 `pool31_enriched`。于是重建出来的 31 表**恒为 0 行**，
   `market_odds_raw` 全 None → `split_hot_short` 双空 → 市热/市短四个集合全缺。
2. **敞口三件套**只读嵌套的 `ai_fund_signal`。阶段1 落的是摊平的
   `exposure_direction` / `exposure_score`，从来不落 `ai_fund_signal`，更不落
   `defense_focus`。于是第一刀与第五步恒「未启用」。
3. **大球赔率**读 `six_market_mobile['ou']['over']`，而抓取层把上盘水位写在
   `six_market_mobile.ou_over_water` 上 —— 那一格从来没人写。

## 本文件钉什么

* 真实形状的 31 包（`market_odds_raw` 有值）走**重建路径** → 出报块第二刀
  不「未启用」、日志里出现被市热斩杀的比分、引擎给了的字段都出现在正文；
* 反向：市均全空时仍如实写「未启用」，且原因准确（不是笼统的「缺」）；
* 资金口径只有方向层数据时，比分层回落赔率差口径必须在正文里写明口径来源，
  不许让「资金来源=成交量盈亏」盖住比分层（那是造数）。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import os
import re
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


#: 六个字段的**真实键名**（`critical_matrix_engine.MatchContextV2` 的字段名，
#: 用户逐字给定，一个字不能改）。出报块与断言都用这一份，别处不再手抄。
SIX_FIELDS = (
    'max_exposure_dir',
    'hot_score',
    'defense_focus',
    'market_heat_scores',
    'market_short_scores',
    'over_odds',
)


def _record(*, market: bool = True, fund: bool = False) -> dict[str, Any]:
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
    if fund:
        # 资金口径：胜平负三向的成交量与盈亏齐（逐项波胆全仓没有这份数据）。
        # 这一份的形状来自 `market_heat_shortfall` 的样例：主队成交超配且庄家亏钱
        # → 市热方向 home；平局成交萎缩且庄家高盈利 → 市短方向 draw。
        # **注意 score 层的两个集合仍然是空的** —— 逐项波胆没有成交量来源。
        rec['mobile_exchange_pnl'] = {'available': True, 'betfair_trade': {'rows': [
            {'wdl': '胜', 'odds': 3.05, 'volume': 900000, 'pnl': -489356},
            {'wdl': '平', 'odds': 4.20, 'volume': 1000, 'pnl': 2093340},
            {'wdl': '负', 'odds': 1.47, 'volume': 999000, 'pnl': 1744008},
        ]}}
    return rec


def _rebuild(rec: dict[str, Any]) -> dict[str, Any]:
    with contextlib.redirect_stdout(io.StringIO()):
        return app.rebuild_pipeline_bundle_from_history(
            rec, fid=str(rec.get('id')), cn_name=rec['match'],
        )


def _render(bundle: dict[str, Any]) -> str:
    cm = bundle.get('critical_matrix') or {}
    return '\n'.join(DSA.format_critical_matrix_tg_lines(
        cm, home='广岛三箭', away='神户胜利'))


# --------------------------------------------------------------------------- #
# 1. 真实形状的 31 包走重建路径：第二刀必须真的开火
# --------------------------------------------------------------------------- #
def test_rebuild_builds_a_31_pack_with_real_market_odds() -> None:
    """31 表的 `market_odds_raw` 非空行数必须 > 0（修复前恒 0，因为行骨架取错了地方）。"""
    bundle = _rebuild(_record())
    pack = (bundle.get('ds_payload') or {}).get('theo_mkt_31_pack') or {}
    rows = [r for r in (pack.get('rows') or []) if isinstance(r, dict)]
    assert rows, '重建出来的 31 表一行都没有 —— 引擎读不到市均'
    n_raw = sum(1 for r in rows if r.get('market_odds_raw') is not None)
    assert n_raw > 0, f'31 表 {len(rows)} 行里 market_odds_raw 全空，市热/市短无从谈起'
    diag = DSA.hot_short_diagnostic(pack)
    assert diag['raw']['hot'] + diag['raw']['short'] > 0, diag['raw']


def test_report_block_has_no_disabled_stage_two() -> None:
    """① 第二刀不是「未启用」：正文里没有第二刀那行「未启用」，日志里出现斩杀比分。"""
    text = _render(_rebuild(_record()))
    assert '未启用第 2 刀' not in text, text
    stage2 = [ln for ln in text.splitlines() if '第二刀' in ln]
    assert stage2, text
    assert '未启用' not in stage2[0], stage2[0]
    assert '清除市热比分' in stage2[0], stage2[0]


def test_report_log_names_at_least_one_market_heat_killed_score() -> None:
    """② 日志里出现至少一个被市热斩杀的比分（名字本身，不是只有计数）。"""
    bundle = _rebuild(_record())
    text = _render(bundle)
    stage2 = next(ln for ln in text.splitlines() if '第二刀' in ln)
    killed = re.findall(r"'(\d+-\d+)'", stage2.split('剩余')[0])
    assert killed, f'第二刀没点名任何一个被斩杀的比分: {stage2}'
    heat = (bundle.get('critical_matrix') or {}).get('ctx', {}).get('market_heat_scores') or []
    assert set(killed) <= set(heat), (killed, heat)


def test_every_engine_supplied_field_is_rendered_verbatim() -> None:
    """③ 引擎确实给了的字段都出现在正文里，且是引擎那份值（不是出报侧另算的）。"""
    bundle = _rebuild(_record())
    cm = bundle.get('critical_matrix') or {}
    ctx = cm.get('ctx') or {}
    assert cm.get('available') is True, cm.get('reason')
    text = _render(bundle)

    # 这一场六个字段引擎全给了：给了的不许出现在 missing 里。
    given = [k for k in SIX_FIELDS if k in ctx]
    assert set(given) == set(SIX_FIELDS), {'given': given, 'missing': cm.get('missing')}
    assert not cm.get('missing'), cm.get('missing')

    # 市热比分必须被第二刀逐个点名（它们在池内时就是被清除的那些）。
    for score in ctx['market_heat_scores']:
        assert score in text, (score, text)
    # 市短比分**不再要求逐个出现在这个块里**：2026-12-09 起候选池先按归因方向
    # 收窄，市短名单是**全表读数**，其中属于其它方向的比分本来就不在池里，也就
    # 不会被这一段点名。这里改钉「全表读数没有丢」——三向只数与归因侧都印在文里，
    # 报告因此仍能核对市短这一侧到底有几只、属于哪个方向。
    for score in ctx['market_short_scores']:
        assert score in pipe.JCZQ_ALL_OPTIONS, score
    decision = cm.get('direction_decision') or {}
    assert decision.get('short_counts'), decision
    for direction in ('胜', '平', '负'):
        assert f'{direction}{decision["short_counts"].get(direction, 0)}' in text, text
    assert '大球诱盘=' in text
    stage1 = next(ln for ln in text.splitlines() if '第一刀' in ln)
    assert ctx['max_exposure_dir'] in stage1, (ctx['max_exposure_dir'], stage1)
    assert ctx['hot_score'] in stage1, (ctx['hot_score'], stage1)


def test_over_odds_is_taken_from_the_mobile_over_water_slot() -> None:
    """大球赔率取的是 `six_market_mobile.ou_over_water`（抓取层真正写的那一格）。"""
    cm = _rebuild(_record()).get('critical_matrix') or {}
    assert (cm.get('ctx') or {}).get('over_odds') == 1.35, cm.get('ctx')
    assert '第三刀' not in (cm.get('disabled_stages') or {}), cm.get('disabled_stages')


def test_legacy_flat_exposure_keys_still_reach_the_engine() -> None:
    """旧记录的摊平键（`exposure_direction` 等）也必须被认，不需要嵌套 dict。

    `hot_score` 这里断言的是「摊平键确实被读进来了」，而不是「它就等于记录的
    `exposure_score`」：31 表识别出市短压赔陷阱时，`hot_score` 优先取
    `cs31_heat_scores[0]`（用户 2026-12-06 给定的连带影响），会盖过记录里的
    那个比分。摊平键是否被读到，用 `max_exposure_dir` / `defense_focus` 与
    「`hot_score` 非空」共同证明——这两项没有第二来源可以顶替。
    """
    rec = _record()
    assert 'ai_fund_signal' not in rec, '夹具必须走旧形状：只有摊平键'
    ctx = (_rebuild(rec).get('critical_matrix') or {}).get('ctx') or {}
    assert ctx.get('max_exposure_dir') == 'away', ctx
    assert ctx.get('defense_focus') == 'draw', ctx
    assert ctx.get('hot_score'), ctx


def test_new_records_persist_the_nested_signal_too() -> None:
    """阶段1 现在同时落嵌套 `ai_fund_signal` 与 `defense_focus`，两种读法都有值。"""
    src = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert '"ai_fund_signal": dict(ai_fund_signal or {})' in src, (
        '阶段1 没把 ai_fund_signal 落盘：重建路径读不到敞口三件套'
    )
    assert "\"defense_focus\": ai_fund_signal.get('defense_focus', '')" in src


# --------------------------------------------------------------------------- #
# 2. 反向：市均全空时仍如实「未启用」，原因要精确
# --------------------------------------------------------------------------- #
def test_no_market_odds_keeps_stage_two_disabled_and_says_why() -> None:
    """市均全空 → 第二刀如实「未启用」，点名的正是 market_heat_scores 这一类。"""
    bundle = _rebuild(_record(market=False))
    cm = bundle.get('critical_matrix') or {}
    text = _render(bundle)
    stage2 = next(ln for ln in text.splitlines() if '第二刀' in ln)
    assert '未启用' in stage2, stage2
    assert 'market_heat_scores' in stage2 or 'market_heat_dirs' in stage2, stage2
    assert any(str(k).startswith('market_heat') for k in (cm.get('missing') or [])), cm.get('missing')


def test_no_market_odds_reports_no_heat_scores_rather_than_zero_killed() -> None:
    """市均全空时不许出现「清除市热比分 []」这种假读数 —— 那会读成「一项都不热」。"""
    text = _render(_rebuild(_record(market=False)))
    stage2 = next(ln for ln in text.splitlines() if '第二刀' in ln)
    assert '清除市热比分 []' not in stage2, stage2


def test_disabled_reason_never_claims_a_field_the_engine_had() -> None:
    """反向断言：引擎给了的字段不许出现在「缺 X」那一行里（不许拿缺件盖住真值）。"""
    bundle = _rebuild(_record())
    ctx = (bundle.get('critical_matrix') or {}).get('ctx') or {}
    text = _render(bundle)
    for key in SIX_FIELDS:
        if key in ctx:
            assert f'缺 {key}' not in text, f'{key} 引擎给了值，正文却说「缺 {key}」'


# --------------------------------------------------------------------------- #
# 3. 资金口径：比分层回落赔率差口径必须在正文里写明
# --------------------------------------------------------------------------- #
def test_fund_path_states_the_score_layer_yardstick_instead_of_hiding_it() -> None:
    """资金口径只有方向层数据；比分层回落赔率差口径，正文必须点明是哪一格。"""
    bundle = _rebuild(_record(fund=True))
    cm = bundle.get('critical_matrix') or {}
    assert cm.get('funding_source') == '成交量盈亏', cm.get('funding_source')
    ctx = cm.get('ctx') or {}
    assert ctx.get('market_heat_scores'), ctx
    text = _render(bundle)
    assert '资金来源=成交量盈亏' in text
    assert '比分层' in text and '赔率差' in text, text
    stage2 = next(ln for ln in text.splitlines() if '第二刀' in ln)
    assert '未启用' not in stage2, stage2


def test_fund_path_never_invents_score_level_turnover() -> None:
    """资金口径下的市热比分不是「按成交额算的」：口径行必须说清它来自赔率差。"""
    cm = _rebuild(_record(fund=True)).get('critical_matrix') or {}
    assert (cm.get('score_funding') or {}).get('market_heat_scores') == '赔率差', cm.get('score_funding')
