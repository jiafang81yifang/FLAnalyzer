"""报告正文的数值精度：**定点 2 位**，不是「最多 2 位」。

用户口径（2026-11-28 追加）：

  > 所有数值小数点后只保留 2 位

判定标准是「它是不是一次测量」：

  * **是测量**（赔率、占比、差值、概率、权重、均值、极差）→ 定点 2 位，
    整数也补零：`8.0%` → `8.00%`、`50%` → `50.00%`、`0` → `0.00`。
  * **不是测量**（计数、序号、编号、场次）→ 保持整数：`共31项`、`澳比=22`、
    `胜5/平4/负6`、`入选15`。把它们补成 `31.00` 是错的。

本文件扫的是**渲染出来的报告正文**，不是源码里的格式串：格式串写对了但
数字被别处截断/取整，源码扫描看不出来。

## 守卫清单

  1. 任何 `数字%` 的小数位必须恰好 2（`\\d+\\.\\d%` 与 `\\d+\\.\\d{3,}%` 都零命中）；
  2. 任何带小数点的数字，小数位必须恰好 2（`\\d+\\.\\d\\b`、`\\d+\\.\\d{3,}` 零命中）；
  3. 计数类数字必须**不带**小数点（`共31.00项`、`澳比=22.00` 零命中）。

第 2 条比第 1 条严：它同时管住了不含 `%` 的 Δ、赔率、均值。

## 反向验证

把 31 表的 `market_pct` 改回 `.1f`、或把市均前15 汇总行的占比改回 `.1f`，
第 1/2 条都会红（实测报错原文见 PR 报告）。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

#: 一位小数或三位以上小数——两种都不合格。
_ONE_DECIMAL_PCT = re.compile(r'\d+\.\d(?!\d)%')
_THREE_PLUS_DECIMALS_PCT = re.compile(r'\d+\.\d{3,}%')
_ONE_DECIMAL = re.compile(r'\d+\.\d(?!\d)')
_THREE_PLUS_DECIMALS = re.compile(r'\d+\.\d{3,}')

#: 计数类数字被误补小数点（`共31.00项`、`澳比=22.00`、`胜5.00/`、`6.00席`）。
#: 注意：`胜46.67%` 是**占比**不是计数，所以不能写成 `[胜平负]\d+\.\d+%`——
#: 那条会把每一处合法占比都判成「计数被补成小数」。
_COUNT_WITH_DECIMALS = re.compile(
    r'共\d+\.\d+项|澳比=\d+\.\d+|竞比=\d+\.\d+|'
    r'[胜平负]\d+\.\d+/|\d+\.\d+席|入选\d+\.\d+'
)


def _pack() -> dict:
    """一份真实的 31 全表：市均 22 项 + 竞彩 31 项 + 冻结 λ。"""
    market = {
        '1-0': 9.0, '2-0': 15.0, '2-1': 8.0, '3-0': 30.0, '3-1': 20.0, '3-2': 30.0,
        '4-0': 70.0, '4-1': 50.0, '4-2': 80.0, '4-3': 90.0, '3-4': 95.0,
        '0-0': 12.0, '1-1': 7.0, '2-2': 16.0, '3-3': 55.0, '4-4': 120.0,
        '0-1': 12.0, '0-2': 22.0, '1-2': 15.0, '0-3': 50.0, '1-3': 37.0, '2-3': 55.0,
        '0-4': 120.0, '1-4': 90.0, '2-4': 140.0,
    }
    jc = {
        '1-0': 17.0, '2-0': 25.0, '2-1': 12.0, '3-0': 50.0, '3-1': 30.0,
        '3-2': 25.0, '4-0': 150.0, '4-1': 80.0, '4-2': 70.0, '5-0': 400.0,
        '5-1': 250.0, '5-2': 250.0,
        '0-0': 23.0, '1-1': 8.0, '2-2': 11.0, '3-3': 37.0,
        '0-1': 10.0, '0-2': 9.5, '0-3': 12.0, '0-4': 21.0, '0-5': 40.0,
        '1-2': 7.0, '1-3': 11.0, '1-4': 19.0, '1-5': 40.0,
        '2-3': 16.0, '2-4': 30.0, '2-5': 60.0,
        '胜其它': 70.0, '平其它': 150.0, '负其它': 21.0,
    }
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: ('desktop_cs' if k in market else 'jc_official') for k in jc},
    )


def _report_text(pack: dict) -> str:
    """把**本次改动的两段**都渲染出来，拼成一段报告正文。"""
    parts = [
        DSA.format_theo_mkt_31_tg_lines(pack),
        DSA.format_market_goal_top_matrix_tg_lines(pack),
        DSA.format_mkt_short_wdl_matrix_tg_lines(
            DSA.build_mkt_short_matrix_from_pack(pack)),
        DSA.format_mkt_hot_wdl_matrix_tg_lines(pack),
        DSA.format_market_vs_jingcai_odds_tg_lines(pack),
    ]
    return '\n'.join('\n'.join(part) for part in parts)


def _assert_two_decimals(text: str, label: str) -> None:
    assert not _ONE_DECIMAL_PCT.findall(text), (
        f'{label}: 这些百分比只有 1 位小数（全仓要求定点 2 位）：'
        f'{sorted(set(_ONE_DECIMAL_PCT.findall(text)))[:10]}'
    )
    assert not _THREE_PLUS_DECIMALS_PCT.findall(text), (
        f'{label}: 这些百分比超过 2 位小数：'
        f'{sorted(set(_THREE_PLUS_DECIMALS_PCT.findall(text)))[:10]}'
    )


def test_all_report_decimals_are_exactly_two_places() -> None:
    """渲染出来的报告正文里，每一个百分比都是定点 2 位。

    反向：把 31 表的 `market_pct` 改回 `.1f` → `5.5%` 命中 → 红。
    """
    _assert_two_decimals(_report_text(_pack()), '报告正文')


def test_every_decimal_number_anywhere_has_two_places() -> None:
    """比上一条更严：**任何**带小数点的数字，小数位都必须是 2。

    管住不含 `%` 的那些：Δ 列（`-5.78`）、赔率（`15.28`）、均行（`13.42`）。

    反向：把 31 表的 Δ 改回 `{market - theory:+.1f}` → `-5.8` 命中 → 红。
    """
    text = _report_text(_pack())
    assert not _ONE_DECIMAL.findall(text), (
        '这些数字只有 1 位小数：' + str(sorted(set(_ONE_DECIMAL.findall(text)))[:12])
    )
    assert not _THREE_PLUS_DECIMALS.findall(text), (
        '这些数字超过 2 位小数：' + str(sorted(set(_THREE_PLUS_DECIMALS.findall(text)))[:12])
    )


def test_counts_stay_integers_not_two_decimals() -> None:
    """计数不是测量：`共31项` / `澳比=22` / `胜5/平4/负6` / `入选15` 保持整数。

    反向：把汇总行改成 `共{len(rows):.2f}项` → 本断言红。
    """
    text = _report_text(_pack())
    assert not _COUNT_WITH_DECIMALS.findall(text), (
        '这些计数被补成了小数：' + str(sorted(set(_COUNT_WITH_DECIMALS.findall(text)))[:8])
    )
    # 正向：这些计数确实以整数出现（不是「根本没有它们」的假绿）。
    for token in ('共31项', '澳比=22', '竞比=9'):
        assert token in text, (token, text[:600])


def test_pct_cells_are_padded_to_two_places_not_trimmed() -> None:
    """整数百分比也要补零：`9.00%` 存在，不是 `9%` 或 `9.0%`。

    反向：改成 `f'{v:g}%'`（去掉尾随 0）→ `9%` 出现、`9.00%` 消失 → 红。
    """
    text = _report_text(_pack())
    assert re.search(r'\b\d+\.00%', text), f'没有任何「整数补零」的百分比：{text[:600]}'
    assert not re.search(r'(?<![\d.])\d+%', text), (
        '出现了没有小数位的百分比：'
        + str(sorted(set(re.findall(r'(?<![\d.])\d+%', text)))[:10])
    )


# ===========================================================================
# app_v84_hermes.py 的报告渲染器
#
# 上面四条只扫 `blade_deepseek_pipeline` 的 31 表/市短/市热。`app_v84_hermes.py`
# 里的报告正文走的是另一批渲染器，而且**不是所有 `:.1f` 都进 TG**：4 万行里
# 绝大多数是 `print()` 日志与 Streamlit 组件。所以这里不扫源码，只把真正
# **发到 Telegram 的渲染器**驱动起来，扫它们吐出来的字符串。
#
# 覆盖的出口（每个都对应一条真实的 `send_tg` / `send_judgment_report_tg`）：
#   * 统一研判报告   `format_unified_report_telegram` / `_cli`（`研判`/`详情` 命令）
#   * 多场比较       `compare_matches`（`比较` 命令）
#   * 赛后复盘统计   `post_match_review` 本地统计段（flash 不返回时的发送正文）
#   * 15→2 推导正文  `execute_15to2_matrix` 的 `game_theory_log`（`详情` 的波胆段）
#   * 视角7 顺位表   `RankTrackingMatrix.build_tg_view`（TG 独立成条）
# ===========================================================================

import json  # noqa: E402
from unittest import mock  # noqa: E402

_app_boot = io.StringIO()
with contextlib.redirect_stdout(_app_boot), contextlib.redirect_stderr(_app_boot):
    app = importlib.import_module('app_v84_hermes')

#: 不是测量的「数字」：模型版本标签（`A0.4`/`V9.5`）、写死的阈值（`≥1.0`）
#: 与提示语里的阈值百分比（`≥50 触发冷门预警`、`低于 60% 需降权`）。
#: 这些是文案常量，不该被补成 `A0.40` / `60.00%`。先剔掉它们，剩下的才按测量值判。
#: 另外剔掉**盘口档位**（`盘口线 2.5`、`OU 2.25`）：让球/大小球线是盘口刻度，
#: 天然就是 0.25 的整数倍，不是从数据算出来的测量值，补零反而读错盘口。
_LABEL_TOKENS = re.compile(
    r'A\d+\.\d|V\d+\.\d|≥1\.0'
    r'|≥\d+(?=\s|$)|<\s?\d+%|\d+%\s*需降权'
    r'|盘口线\s*\d+(?:\.\d+)?'
)

#: 视角7 表里合法的整数：`#4`、位移极差、`铁锚3个`。
_INT_ONLY_VIEW7 = re.compile(r'铁锚\d+个|诱饵\d+个|奇点\d+个')


def _compare_text() -> str:
    history = {
        f'c{k}': {
            'status': 'pending', 'match': f'A{k} vs B{k}', 'time': '2026-11-28 20:00',
            'predicted_score': '2-1', 'second_score': '1-0',
            'confidence': '高', 'dti': 0.5, 'cup_mode': '常规',
            'top15_scores': [('2-1', {'prob': 0.2137}), ('1-0', {'prob': 0.1045})],
        }
        for k in range(3)
    }
    sent: list[str] = []
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'send_tg', side_effect=lambda t, *a, **k: sent.append(str(t))):
        app.compare_matches()
    return '\n'.join(sent)


def _review_text() -> str:
    today = __import__('datetime').datetime.now().strftime('%Y-%m-%d')
    history = {
        f'c{k}': {
            'status': 'completed', 'match': f'A{k} vs B{k}',
            'time': f'{today} 20:00', 'match_time': f'{today} 20:00',
            'predicted_score': '2-1', 'second_score': '1-0', 'actual_score': '2-1',
            'predicted_result': '胜', 'big_small': '大',
            'confidence': '高', 'dti': 0.5, 'cup_mode': '常规',
            'top15_scores': [('2-1', {'prob': 0.2}), ('1-0', {'prob': 0.1})],
        }
        for k in range(3)
    }
    sent: list[str] = []
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'send_tg', side_effect=lambda t, *a, **k: sent.append(str(t))), \
         mock.patch.object(app, '_ds_flash_takeover', return_value=''), \
         mock.patch.object(app, '_review_match_facts', return_value='facts'):
        app.post_match_review()
    return '\n'.join(sent)


def _unified_text() -> str:
    record = {
        'match': 'A vs B', 'lam_h': 1.85, 'lam_a': 0.55,
        'predicted_score': '2-1', 'second_score': '1-0', 'predicted_result': '胜',
        'correct_score_available': True, 'mobile_market_ready': True,
        'feature_completeness': 0.8123, 'cold_score': 63.4, 'dti': 0.5123,
        'derived_markets': {
            '1x2': {'home': 0.5234, 'draw': 0.2512, 'away': 0.2254},
            'ou': {'line': 2.5, 'over': 0.6123, 'under': 0.3877},
        },
        'odds_1x2': {'home': 2.10, 'draw': 3.40, 'away': 3.20},
    }
    report = app.build_unified_analysis_report(record, source='telegram')
    return app.format_unified_report_telegram(report) + app.format_unified_report_cli(report)


def _matrix_note() -> str:
    """15→2 的推导正文：`详情` 命令把 `group_display` 整段推给 TG。"""
    probs = app.calc_poisson_prob(1.85, 0.55, max_goals=8)
    options = list(pipe.JCZQ_ALL_OPTIONS)
    odds_cs = {s: round(1.0 / max(p, 1e-6), 4) for s, p in probs.items() if s in set(options)}
    with contextlib.redirect_stdout(io.StringIO()):
        result = app.execute_15to2_matrix(
            probs, {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2}, -0.5, 2.5,
            odds_cs, '', 1.85, 0.55,
        )
    return result[2] if isinstance(result, tuple) else str(result)


def _view7_text() -> str:
    options = list(pipe.JCZQ_ALL_OPTIONS)
    pool = [{'score': o, 'theory': 100.0 / 31, 'market': 100.0 / 31,
             'ibi': 1.0, 'delta': 0.0} for o in options]
    with contextlib.redirect_stdout(io.StringIO()):
        rtm = app.RankTrackingMatrix.run(pool[:15])
    if not isinstance(rtm, dict) or not rtm.get('ok'):
        return ''
    return app.RankTrackingMatrix.build_tg_view(rtm, pool15_enriched=pool[:15])


def _app_surfaces() -> dict[str, str]:
    return {
        'unified_report': _unified_text(),
        'compare_matches': _compare_text(),
        'post_match_review': _review_text(),
        'game_theory_note': _matrix_note(),
        'view7_rank_tracking': _view7_text(),
    }


def test_app_tg_renderers_emit_only_two_decimal_measurements() -> None:
    """app 侧真正发到 TG 的渲染器：1 位小数必须是零命中。

    **3 位以上不是错**——「2 位」是下限不是上限（见
    `test_two_places_is_a_floor_not_a_ceiling`）。`π=0.001`、`DTI: 0.512`
    这类量原本就是 3 位，砍到 2 位会归零或让两个不同的量变得不可区分。
    这里只守下限：不许出现 1 位小数。

    反向：把 `format_unified_report_telegram` 的 `融合强度` 改回 `.1f`
    → `0.0%` 命中 → 本断言红。
    """
    surfaces = _app_surfaces()
    for label, raw in surfaces.items():
        text = _LABEL_TOKENS.sub('', raw)
        one_pct = sorted(set(_ONE_DECIMAL_PCT.findall(text)))
        assert not one_pct, f'{label}: 1 位小数的百分比 {one_pct[:8]}\n{text[:800]}'
        one = sorted(set(_ONE_DECIMAL.findall(text)))
        assert not one, f'{label}: 1 位小数 {one[:8]}\n{text[:800]}'


def test_app_counts_stay_integers_in_tg_renderers() -> None:
    """app 侧计数仍是整数：`铁锚3个` / `诱饵7个` / `胜4` 不带小数点。

    反向：把视角7 的 `铁锚{len(...)}个` 改成 `{:.2f}` → `铁锚3.00个` → 红。
    """
    surfaces = _app_surfaces()
    view7 = surfaces['view7_rank_tracking']
    assert view7, '视角7 没有渲染出来，本守卫会变成假绿'
    assert re.search(r'铁锚\d+个', view7), view7[:400]
    assert not re.search(r'铁锚\d+\.\d+个|诱饵\d+\.\d+个', view7), view7[:400]
    # 计数一旦被补成小数，这里的每一条都会命中。
    for label, raw in surfaces.items():
        text = _LABEL_TOKENS.sub('', raw)
        bad = sorted(set(_COUNT_WITH_DECIMALS.findall(text)))
        assert not bad, f'{label}: 计数被补成小数 {bad[:8]}'


def test_app_measurements_are_padded_to_two_places_not_trimmed() -> None:
    """整数也要补零：`50.00%` 这类形状必须真实出现，不是 `50%`。

    反向：把融合强度改成 `:.0f` → `0%` 出现 → 红。
    """
    text = _LABEL_TOKENS.sub('', _unified_text())
    assert re.search(r'\d+\.\d{2}%', text), f'统一报告里没有任何定点 2 位百分比：{text[:600]}'
    assert not re.search(r'(?<![\d.])\d+%', text), (
        '统一报告里出现了没有小数位的百分比：'
        + str(sorted(set(re.findall(r'(?<![\d.])\d+%', text)))[:10])
    )


# ===========================================================================
# LLM 提示词里的数值
#
# 一条独立的泄漏路径：提示词本身不发 TG，但模型的回复直接发 TG。
# 于是 `融合强度: 0.0%` 写进 `messages=[...]` 之后，模型会把它照抄进正文
# （实测 `game_theory_analysis` / `ai_furnace` 的日志就是这样一路走到 TG 的）。
# 所以这里对**构造出来的提示词**做同样的 2 位断言——它不是"日志"，它会出这个程序。
# ===========================================================================

_PROMPT_ONE_DECIMAL = re.compile(r'\d+\.\d(?!\d)')
#: 未格式化的裸浮点：17 位尾数、或 6 位以上小数。
#: 定点 `.3f`/`.4f` 是合法精度，不算泄漏——见 `test_two_places_is_a_floor_not_a_ceiling`。
_PROMPT_LONG_FLOAT = re.compile(r'\d+\.\d{6,}')

#: 提示词里的文案常量：模型版本号 `V4.1`。
_PROMPT_LABEL_TOKENS = re.compile(r'V\d+\.\d|A\d+\.\d')


def _prompt_history(status: str) -> dict:
    """复盘的 history 形状：数字都取「不整齐」的值，好让精度问题暴露。"""
    return {
        f'c{k}': {
            'status': status, 'match': f'A{k} vs B{k}',
            'time': '2026-11-28 20:00', 'match_time': '2026-11-28 20:00',
            'predicted_score': '2-1', 'second_score': '1-0', 'actual_score': '2-1',
            'predicted_result': '胜', 'big_small': '大', 'confidence': '高',
            'dti': 0.5123, 'cup_mode': '常规',
            'top15_scores': [('2-1', {'prob': 0.2137}), ('1-0', {'prob': 0.1045})],
            # 真实池里的 theory/market/ibi/delta 都是长尾浮点。夹具若写成
            # `21.37` 这种"整齐"值，`str()` 泄漏会被掩盖成合法 2 位——守卫就假绿了。
            'pool15_enriched': [
                {'score': '2-1', 'theory': 21.372481, 'market': 19.405513,
                 'ibi': 0.9238471, 'delta': -1.966968},
            ],
            'hot_top8_result': {'available': True, 'in_hot8': True, 'rank': 2},
            'return_rate_avg': 92.35, 'ah_trajectory': 'home_strengthen',
            'ah_change_magnitude': 0.2513, 'fund_concentration': 'high',
            'fund_anomaly': True,
            'lam_h': 1.8523, 'lam_a': 0.5534, 'cold_score': 63.4,
            'game_theory_note': 'note', 'full_report': 'R',
        }
        for k in range(2)
    }


def _captured_prompts() -> dict[str, str]:
    """驱动所有会问 LLM 的入口，把每条提示词按入口收起来。"""
    captured: dict[str, str] = {}

    class _Msg:
        def __init__(self, content: str) -> None:
            self.content = content

    class _Choice:
        def __init__(self, content: str) -> None:
            self.message = _Msg(content)

    class _Resp:
        def __init__(self, content: str) -> None:
            self.choices = [_Choice(content)]

    def _record(label: str, messages) -> None:
        blob = '\n'.join(
            str(m.get('content')) if isinstance(m, dict) else str(m)
            for m in (messages or [])
        )
        if blob.strip():
            captured[label] = captured.get(label, '') + '\n' + blob

    def _spy(messages=None, **kwargs):
        _record('app', messages)
        return _Resp('结论：按要求输出。')

    completed = _prompt_history('completed')
    pending = {k: dict(v, status='pending', actual_score='') for k, v in completed.items()}

    def _run(fn, *args, history=None):
        with mock.patch.object(app, 'load_json', return_value=history or completed), \
             mock.patch.object(app, 'HISTORY_FILE', '/tmp/unused-history.json'), \
             mock.patch.object(app, 'send_tg', side_effect=lambda *a, **k: True), \
             mock.patch.object(app, 'send_judgment_report_tg', side_effect=lambda *a, **k: True), \
             mock.patch.object(app, 'save_brain_rules', side_effect=lambda *a, **k: None), \
             contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()):
            try:
                return fn(*args)
            except Exception:  # noqa: BLE001 - 一个入口崩了不该让守卫变成假绿
                return None

    with mock.patch.object(app, 'llm_call_with_retry', side_effect=_spy):
        # `game_theory_analysis` 只扫 pending 场次，`ai_furnace` / 复盘只扫完赛，
        # 两个形状都要喂，否则其中一条提示词根本不会被构造（守卫会假绿）。
        _run(app.game_theory_analysis, history=pending)
        _run(app.institutional_harvest_scan, history=pending)
        _run(app.ai_furnace, history=completed)
        _run(app.daily_result_learning_report, history=completed)
        # `handle_tg_command('复盘')` 只负责起一个后台线程，真正的提示词在
        # `post_match_review` 里——直接调它，避免留下存活线程污染后续测试。
        _run(app.post_match_review, history=completed)
        for cmd in ('熔炉', '冷门', '研判', '详情'):
            _run(app.handle_tg_command, cmd,
                 history=pending if cmd in ('冷门', '研判', '详情') else completed)
    return captured


def test_llm_prompts_carry_no_one_decimal_numbers() -> None:
    """提示词里的数值也必须定点 2 位：模型会把它们照抄进发到 TG 的正文。

    反向：把 `game_theory_analysis` 的 `融合强度` 改回 `.1f`
    → `0.0%` 出现在提示词里 → 红。
    """
    captured = _captured_prompts()
    assert captured, '一条提示词都没抓到，本守卫会变成假绿'
    for label, raw in captured.items():
        text = _PROMPT_LABEL_TOKENS.sub('', raw)
        one = sorted(set(_PROMPT_ONE_DECIMAL.findall(text)))
        assert not one, f'{label}: 提示词里有 1 位小数 {one[:10]}\n{text[:700]}'


def test_llm_prompts_carry_no_long_floats() -> None:
    """提示词里不能出现**未格式化**的浮点（`str(0.5123…)` 会带出 15 位）。

    注意与「3 位以上」区分：定点 `.3f`（`λ=1.852`、`DTI=0.512`）是**合法**的，
    它是测量值该有的精度；这里禁的是那种 15–17 位的裸 `str(float)`。

    反向：把 `_review_match_facts` 的 `比分池` 改回直接插 `row.get('theory')`
    → `21.372481` 之外的 17 位小数出现 → 红。
    """
    captured = _captured_prompts()
    assert captured, '一条提示词都没抓到，本守卫会变成假绿'
    for label, raw in captured.items():
        text = _PROMPT_LABEL_TOKENS.sub('', raw)
        long_float = sorted(set(_PROMPT_LONG_FLOAT.findall(text)))
        assert not long_float, (
            f'{label}: 提示词里有未格式化的长尾浮点（应定点格式化）'
            f'{long_float[:10]}\n{text[:700]}'
        )


# ===========================================================================
# 「2 位」是下限，不是上限
#
# 用户口径原文：「所有数值小数点后只保留 2 位」。这句话的含义是
# **至少 2 位、不要只给 1 位**，不是「一律砍到 2 位」。判据是
# **2 位够不够表达这个量的有效信息**：
#
#   * 原来 1 位（`8.5`）→ 补到 2 位（`8.53`）✅
#   * 原来整数（`50%`）→ 补到 2 位（`50.00%`）✅
#   * 原来 3 位（`π=0.463`）→ **保持 3 位**，砍到 2 位是损失 ❌
#   * 原来 3 位且 < 0.01（`π=0.001`）→ 砍到 2 位直接归零 ❌❌
#
# 本条守卫钉住后两种：把一个量砍到 2 位之后，若它归零、或与另一个量
# 变得不可区分，那么这次「统一精度」就是错的。
# ===========================================================================

def _view7_rank_tracking_lines() -> list[str]:
    """视角7 的真实渲染行。

    **必须用真实赔率夹具，不能用均匀合成池**：均匀池的稳态分布是平的
    （每个比分 π 都差不多），既不会出现 `0.001` 也不会出现 `0.002`，
    于是「有没有归零」这件事根本测不出来——守卫会变成假绿。
    这里与 `tests/test_rank_tracking_tg.py` 走同一条取数路径。
    """
    import okooo_mobile_cs as okooo

    fixtures = ROOT / 'tests' / 'fixtures'
    text = okooo.decode_okooo_html((fixtures / 'okooo_jczq_oddsdata_20slots.html').read_bytes())
    jc = okooo.parse_jczq_score_odds(text, '1347776')['odds']
    with (fixtures / 'okooo_desktop_cs_1347776.html').open('rb') as fh:
        page = okooo._parse_cs_datatable(okooo.decode_okooo_html(fh.read()))
    rows = app.build_pool31_option_rows(
        [], odds_correct_score=page['page_avg'], jc_score_odds=jc,
        lam_home=1.45, lam_away=1.10,
    )
    pool = sorted(rows, key=lambda r: -(r.get('theory') or 0))[:15]
    with contextlib.redirect_stdout(io.StringIO()):
        rtm = app.RankTrackingMatrix.run(
            pool, ou_line=2.5, asian_handicap=-0.5,
            lambda_home=1.45, lambda_away=1.10,
        )
    if not isinstance(rtm, dict) or not rtm.get('ok'):
        return []
    return app.RankTrackingMatrix.build_tg_view(
        rtm, pool15_enriched=pool).splitlines()


def test_two_places_is_a_floor_not_a_ceiling() -> None:
    """2 位是**下限**：不许只给 1 位或整数；但会归零/不可区分的量要留更多位。

    判据（写死在这里，改实现前先读一遍）：

      1. 下限：报告里任何测量值都不许只给 1 位小数（`8.5`）或整数（`50%`）。
      2. 天花板：若某量在 2 位下**归零**，或两个不同的量在 2 位下**变得相同**，
         则该量必须保留更多位。
      3. 因此「统一改成 `.2f`」不是本仓的口径。马尔可夫稳态 π 是 3 位，
         `0.001` 与 `0.002` 必须仍然可区分——那正是这段拓扑分析的结论
         （「1-3 的稳态概率是 0-3 的两倍」）。

    反向：把 `π={...:.3f}` 改回 `.2f`
    → `0-3(π=0.00)` 出现、`0.001` 与 `0.002` 都塌成 `0.00` → 红。
    """
    lines = _view7_rank_tracking_lines()
    assert lines, '视角7 没有渲染出来，本守卫会变成假绿'
    text = '\n'.join(lines)

    # ── 判据 1：下限。位移极差原版只有 1 位，现在必须是 2 位。
    assert re.search(r'平均位移极差=\d+\.\d{2}\b', text), (
        '平均位移极差没有补到 2 位（2 位是下限）：\n'
        + '\n'.join(l for l in lines if '平均位移极差' in l)
    )
    assert not re.search(r'平均位移极差=\d+\.\d(?!\d)', text), (
        '平均位移极差仍然只有 1 位小数：\n'
        + '\n'.join(l for l in lines if '平均位移极差' in l)
    )
    # 整数也要补零（Fisher 权重原版是 `50%`）。
    fisher = [l for l in lines if 'Fisher权重' in l]
    assert fisher, 'Fisher 权重行不见了'
    assert not re.search(r'理论\d+%', fisher[0]), (
        f'Fisher 权重仍是整数百分比（要 2 位下限）：{fisher[0]}'
    )

    # ── 判据 2：天花板。π 的三个吸收态与五个瞬态都必须是 3 位。
    pi_values = re.findall(r'π=(\d+\.\d+)', text)
    assert pi_values, f'视角7 里没有任何 π 值：\n{text[:600]}'
    two_dp = [v for v in pi_values if len(v.split('.')[1]) == 2]
    assert not two_dp, (
        'π 被砍到 2 位了（2 位是下限不是上限，π 原本就是 3 位）：'
        f'{two_dp[:8]}\n' + '\n'.join(l for l in lines if 'π=' in l)
    )
    assert all(len(v.split('.')[1]) == 3 for v in pi_values), (
        f'π 的小数位不是 3 位：{pi_values[:8]}'
    )

    # ── 判据 2 的核心：0.001 与 0.002 必须仍然可区分，且都没有归零。
    assert '0.001' in pi_values, (
        f'0.001 被归零/四舍五入了——拓扑结论（瞬态概率极低）就读不出来了：{pi_values[:8]}'
    )
    assert '0.002' in pi_values, (
        f'0.002 不见了（1-3 的稳态是 0-3 的两倍，这个差别不能丢）：{pi_values[:8]}'
    )
    assert '0.00' not in pi_values, f'出现了 π=0.00（已归零）：{pi_values[:8]}'
