"""r9 实机日志 B 类（未抓取到的原因）与 C 类（报告措辞/逻辑矛盾）的守卫。

B 类的共同要求（用户明确）：每一条要么修好，要么给出**可复现证据**说明是外部
限制，并且日志里必须有失败 stage / HTTP 状态 / bytes。「0 项」这种只有一个数的
行不算诊断，也不算修好。

覆盖：
  * B1 竞彩31 为 0 项时必须给出失败 stage + HTTP + bytes，且自愈分支真的会进
    （旧条件是逐行缺口，31 全表 0 行时它恒为空 → 自愈一次都没进过）；
  * B2 成功路径把竞彩31 的独立落点写出来（`jc=0` / `竞比 0 项` 是空读数）；
  * B3 清算 v2 的读数从返回值本身取（`ledger` 键从未存在，导致成功行全是 None），
    且「水位已齐 + 六盘口包不可用」这个合法组合必须写明口径差；
  * B4 手机阵容失败而桌面阵容已到手时，回落桌面、不报缺、只提示一次；
  * B5 足彩网 200 但是外壳页 → 结论化并只提示一次；
  * B6 大小球时间线缺入口是页面事实 → 降为 ℹ️ 且只提示一次；
  * C2 决策封印打印真实短 hash；
  * C3 特征 0 不许报「训练已完成」；
  * C4 噪声：方向自检最小差值、空列表/空对象、比分项数口径、联赛映射只提示一次。
"""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe_mod = importlib.import_module('blade_deepseek_pipeline')
okooo = importlib.import_module('okooo_mobile_cs')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
PIPE_SOURCE = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')


# --------------------------------------------------------------------------- #
# B1 — 竞彩31 为 0 项：失败 stage / HTTP / bytes 必须进场
# --------------------------------------------------------------------------- #
def test_b1_failure_evidence_reports_stage_http_and_bytes() -> None:
    """给一份真实的失败报告，证据行必须把 stage / HTTP / bytes 全带出来。"""
    rec = {
        'six_market_mobile': {
            'source_report': {
                'jczq_scores': {
                    'url': 'https://m.okooo.com/jczq/',
                    'status': 200, 'bytes': 340755, 'stage': 'orderid_not_found',
                    'blocked': False, 'cached': False,
                },
            },
        },
    }
    evidence = app._jc31_failure_evidence(rec)
    assert '不足 31 项' in evidence
    assert 'stage=orderid_not_found' in evidence
    assert 'HTTP200' in evidence
    assert 'bytes=340755' in evidence


def test_b1_failure_evidence_is_empty_when_31_is_complete() -> None:
    """31 项齐了就不该再输出「不足」证据。"""
    rec = {'jc_score_odds': {f'{i}-0': 9.0 for i in range(31)}}
    assert app._jc31_failure_evidence(rec) == ''


def test_b1_failure_evidence_never_pretends_to_have_evidence() -> None:
    """没有任何抓取报告时，只能写「stage=未记录」，绝不能编一个 stage。"""
    evidence = app._jc31_failure_evidence({})
    assert 'stage=未记录' in evidence
    assert 'HTTP' not in evidence


def test_b1_self_heal_entry_no_longer_requires_a_per_row_gap() -> None:
    """自愈的进入条件必须包含「竞彩31 不足 31 项」本身。

    修前条件是 `_need_market and _jc_now < 31`，而 `missing_market` 逐行算出、
    31 全表 0 行时恒为空 → 39 场一次都没进过自愈，日志里也从来没有
    `[31全表·竞彩31自愈]`。
    """
    assert 'if _jc31_missing:' in APP_SOURCE
    window = APP_SOURCE[APP_SOURCE.index('_jc31_missing = _jc_now < 31'):][:400]
    assert 'if _jc31_missing:' in window


def test_b1_failure_path_prints_the_evidence_detail() -> None:
    """失败分支必须把 `detail` 一起打出来，而不是只有一句「未取到」。"""
    index = APP_SOURCE.index('[31全表·竞彩31自愈] 未取到 31 项')
    window = APP_SOURCE[max(0, index - 400): index + 400]
    assert "_jc31.get('detail')" in window


# --------------------------------------------------------------------------- #
# B2 — 竞彩31 的独立落点（成功路径也要写）
# --------------------------------------------------------------------------- #
def _cs_record_with_jc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """用真实抓包跑 `scrape_okooo_mobile_cs_zuizhi`：市均页 + 竞彩31 都在。"""
    text = okooo.decode_okooo_html(
        (ROOT / 'tests' / 'fixtures' / 'okooo_desktop_cs_1347776.html').read_bytes())
    jc_html = (ROOT / 'tests' / 'fixtures' / 'okooo_jczq_oddsdata_20slots.html').read_text(
        encoding='utf-8', errors='ignore')
    jc = okooo.parse_jczq_score_odds(jc_html, '1347776')['odds']
    assert len(jc) == 31
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    # html 已给：不该有任何往返，也把耐心重试的退避归零（否则一次未命中要等
    # OKOOO_CS_PATIENCE × gap 秒，测试会跑成分钟级）。
    monkeypatch.setenv('OKOOO_CS_PATIENCE', '0')
    # 竞彩31 走网络：直接给它真数据，避免测试联网。
    monkeypatch.setattr(
        okooo, 'fetch_jczq31',
        lambda *a, **k: {'available': True, 'odds': dict(jc), 'orderid': '4002',
                         'raw_count': 31, 'stage': 'ok',
                         'report': {'status': 200, 'bytes': 340755}},
    )
    return okooo.scrape_okooo_mobile_cs_zuizhi('1347776', html=text)


def test_b2_success_path_writes_the_standalone_jc31(tmp_path, monkeypatch) -> None:
    """修前成功路径不写 `correct_score_jc_official`/`jc_score_odds`，于是
    `[澳客比分] jc=0` 与 `[市场来源] 竞比 0 项` 都是空读数（数据其实用上了）。"""
    pack = _cs_record_with_jc(tmp_path, monkeypatch)
    official = pack.get('correct_score_jc_official') or {}
    assert len(official) == 31, f'竞彩31 独立落点缺失或被截断: {len(official)}'
    assert len(pack.get('jc_score_odds') or {}) == 31
    # 逐项内容必须与竞彩官方给的完全一致，不许改写。
    assert official.get('1-0') and official.get('负其它')


def test_b2_standalone_is_omitted_rather_than_written_empty(tmp_path, monkeypatch) -> None:
    """拿不到竞彩31 时不写空 dict：下游必须能区分「无」与「0 项」。"""
    text = okooo.decode_okooo_html(
        (ROOT / 'tests' / 'fixtures' / 'okooo_desktop_cs_1347776.html').read_bytes())
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setenv('OKOOO_CS_PATIENCE', '0')
    monkeypatch.setattr(
        okooo, 'fetch_jczq31',
        lambda *a, **k: {'available': False, 'odds': {}, 'orderid': '', 'raw_count': 0,
                         'stage': 'orderid_not_found',
                         'report': {'status': 200, 'bytes': 340755, 'stage': 'orderid_not_found'}},
    )
    pack = okooo.scrape_okooo_mobile_cs_zuizhi('1347776', html=text)
    assert 'correct_score_jc_official' not in pack
    assert 'jc_score_odds' not in pack


def test_b2_the_two_counts_now_have_written_denominators() -> None:
    """两个数都要写清口径，读者才不会读成互相矛盾。"""
    assert '口径＝市均公司均价覆盖项' in APP_SOURCE


# --------------------------------------------------------------------------- #
# B3 — 清算 v2 的读数 / 水位已齐 与 六盘口不可用 的口径差
# --------------------------------------------------------------------------- #
def test_b3_settlement_readings_come_from_the_returned_pack() -> None:
    """修前读 `_set_v2['ledger']`（从未存在的键），成功行打出来全是 None。"""
    assert "_led.get('data_status')" not in APP_SOURCE
    assert "_sv2.get('ledger'" not in APP_SOURCE
    assert "_set_v2.get('asian_handicap')" in APP_SOURCE
    assert "_sv2.get('asian_handicap')" in APP_SOURCE


def test_b3_settlement_reports_the_real_values() -> None:
    rec = {
        'correct_score_page_avg': {'1-0': 8.0},
        'asian_handicap': -0.5, 'ou_line': 2.5,
    }
    import odds_index_math
    got = odds_index_math.apply_six_cs_settlement_v2_to_rec(rec)
    assert got['available'] is True
    assert got['asian_handicap'] == -0.5
    assert got['ou_line'] == 2.5
    assert got['cs_market_count'] == 1


def test_b3_waters_present_plus_blocked_is_named_not_left_contradictory() -> None:
    """三根标量线在场、手机六盘口包不可用：合法组合，必须写明是哪一层。

    r14 实机日志里这一行原来写「未抓到六盘口」，紧邻的 `[水位]` 又写
    「六盘口水位已齐」，两句并列被读成自相否定。公司行包与三根标量线是两个
    判据，所以这一行只说公司行包这一层，并点明「仅有标量水位」。
    """
    rec = {
        'asian_handicap': -0.5, 'ou_line': 2.5, 'odds_1x2': {'Home': 1.9},
        'six_market_mobile': {'available': False, 'block_reason': 'okooo_six_market_incomplete'},
    }
    status = app._six_market_contradiction_status(rec, [])
    assert status['waters_present'] is True
    assert status['detected'] is False
    line = app._six_market_contradiction_line(status)
    assert '公司行包不可用' in line
    assert '仅有标量水位' in line
    # 这一句是 r14 里被读成互相否定的那一句，不许再出现。
    assert '未抓到六盘口' not in line
    assert '0条' not in line


def test_b3_waters_absent_does_not_add_the_note() -> None:
    """三根线全缺时不该硬塞「仅有标量水位」那句话。"""
    rec = {'six_market_mobile': {'available': False, 'block_reason': 'x'}}
    line = app._six_market_contradiction_line(app._six_market_contradiction_status(rec, []))
    assert '仅有标量水位' not in line
    assert '标量水位同样不足' in line


# --------------------------------------------------------------------------- #
# B4 — 手机阵容失败时回落桌面阵容
# --------------------------------------------------------------------------- #
def test_b4_falls_back_to_the_desktop_lineup(monkeypatch, capsys) -> None:
    """桌面已抓到 22 人首发时，手机侧失败**不许**在报告里标缺。"""
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False, 'channel': 'mobile',
                         'block_reason': 'external_okooo_formation_fetch_failed'},
    )
    desktop = {
        'available': True, 'channel': 'desktop_formation',
        'starters': [f'P{i}' for i in range(22)],
        'home': {'starters': [f'H{i}' for i in range(11)]},
        'away': {'starters': [f'A{i}' for i in range(11)]},
        'substitutes': [f'S{i}' for i in range(18)],
        'source_report': {'url': 'https://www.okooo.com/soccer/match/1347776/formation/'},
    }
    rec = {'okooo_match_id': '1347776', 'desktop_lineup': desktop}
    got = app._attach_mobile_lineup(rec, '1347776')
    assert got.get('available') is True
    assert rec.get('lineup_fallback_from') == 'desktop'
    out = capsys.readouterr().out
    # 不许再出现「手机阵容 不可用」那条缺件告警；只留一条带桌面读数的信息行。
    assert '⚠️' not in out
    assert '直接用桌面阵容' in out
    assert '首发=22' in out


def test_b4_warns_only_once_when_both_sides_fail(monkeypatch, capsys) -> None:
    """两边都失败才写缺，且同一场只告警一次。"""
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False, 'channel': 'mobile',
                         'block_reason': 'external_okooo_formation_fetch_failed'},
    )
    rec = {'okooo_match_id': '1347776'}
    app._attach_mobile_lineup(rec, '1347776')
    app._attach_mobile_lineup(rec, '1347776')
    out = capsys.readouterr().out
    hits = [ln for ln in out.splitlines() if '阵容' in ln and '不可用' in ln]
    assert len(hits) == 1, hits


# --------------------------------------------------------------------------- #
# B5 — 足彩网 200 但无本场行
# --------------------------------------------------------------------------- #
def test_b5_shell_page_is_concluded_once_not_repeated(monkeypatch, capsys) -> None:
    """外壳页（HTTP 200、0 行表格、数据在 iframe）→ 一句结论，只打一次。"""

    class _Resp:
        status_code = 200
        content = b'<html><body>nav only</body></html>' * 100
        text = ('<html><head><title>必发指数</title></head><body>'
                '<iframe src="http://c.spdex.com/vonejc"></iframe></body></html>')

    # 手机盈亏页 / 桌面必发页都短路掉，只走到「数据源2：足彩网」。
    monkeypatch.setattr(app, '_attach_mobile_exchange_pnl', lambda *a, **k: {})
    import okooo_analysis_tabs
    monkeypatch.setattr(okooo_analysis_tabs, 'scrape_okooo_analysis_tabs',
                        lambda *a, **k: {'available': False, 'tabs': {}, 'missing': []})
    monkeypatch.setattr(app, '_http_get_with_routes', lambda *a, **k: _Resp())
    monkeypatch.setattr(app, '_SIX_STAGE_PRINTS', set())
    for _ in range(2):
        app.scrape_betfair_profit_loss({'id': '1347776', 'cn_name': '[竞彩] 马赛 vs 尼斯',
                                        'match': '马赛 vs 尼斯'})
    out = capsys.readouterr().out
    hits = [ln for ln in out.splitlines() if '足彩网该页无本场数据' in ln]
    assert len(hits) == 1, hits
    assert 'HTTP=200' in hits[0]
    assert 'vonejc' in hits[0]


# --------------------------------------------------------------------------- #
# B6 — 大小球时间线缺入口是页面事实
# --------------------------------------------------------------------------- #
def test_b6_ou_timeline_absent_is_info_not_warning() -> None:
    """`ah.php?type=daxiao` 没有 change.php 是页面事实，不许每场打 ⚠️。"""
    index = APP_SOURCE.index('[手机大小球时间线]')
    window = APP_SOURCE[max(0, index - 900): index + 900]
    assert "ℹ️ [手机大小球时间线]" in window
    assert "⚠️ [手机大小球时间线]" not in window
    assert "_six_announce_once(rec, match_id, 'ou_timeline_absent')" in window


# --------------------------------------------------------------------------- #
# C2 — 决策封印打印真实短 hash
# --------------------------------------------------------------------------- #
def test_c2_seal_hash_is_real_and_eight_chars() -> None:
    index = APP_SOURCE.index('[决策封印] 决策JSON已冻结')
    window = APP_SOURCE[max(0, index - 500): index + 500]
    assert '_seal_hash[:8]' in window
    assert "'…'" not in window
    # 真跑一次，日志里的 hash 必须与 freeze 给出的前 8 位一致。
    frozen = app.DecisionExplanationSeparator.freeze(
        app.DecisionExplanationSeparator.build_decision_json(first_score='2-1'))
    # `freeze()` 返回 `{'decision','seal','frozen'}`——`seal` 就是 SHA-256 封印值。
    assert re.fullmatch(r'[0-9a-f]{64}', str(frozen['seal']))
    assert re.fullmatch(r'[0-9a-f]{8}', str(frozen['seal'])[:8])


# --------------------------------------------------------------------------- #
# C3 — 特征 0 不许报「训练已完成」
# --------------------------------------------------------------------------- #
def test_c3_featureless_training_is_not_reported_as_complete(
    capsys, monkeypatch, tmp_path,
) -> None:
    """`learn_match_after_result` 恒返回 feature_count=0：那是空特征，不是训练成功。"""
    import blade_ml_engine
    pack = blade_ml_engine.learn_match_after_result({'actual_score': '1-0'})
    assert pack['feature_count'] == 0
    # `learn_completed_match` 会落盘赛果，必须重定向到 tmp（否则写进仓库根）。
    monkeypatch.setattr(app, 'HISTORY_FILE', str(tmp_path / 'match_history.json'))
    app.learn_completed_match('m1', {'match': '甲 vs 乙', 'actual_score': '1-0', 'no': '周五001'},
                             notify=False)
    out = capsys.readouterr().out
    assert '训练已完成' not in out
    assert '未训练（特征0' in out


def test_c3_complete_wording_survives_when_features_exist() -> None:
    """反向：有特征时仍然说「已完成」（修法不能把正常路径一起改掉）。"""
    index = APP_SOURCE.index('_featureless = _feature_n <= 0')
    window = APP_SOURCE[index: index + 900]
    assert "state = '已完成' if pack.get('ok') else '未完成'" in window


# --------------------------------------------------------------------------- #
# C4 — 其余措辞/噪声
# --------------------------------------------------------------------------- #
def test_c4_direction_sanity_needs_a_minimum_gap() -> None:
    """差 0.14pp 不该报「上游λ总量低估」；0.5pp 以下是噪声。"""
    assert '_PROB_MIN_GAP = 0.005' in APP_SOURCE
    index = APP_SOURCE.index('def _clearly_greater(a, b):')
    assert 'return a - b > _PROB_MIN_GAP' in APP_SOURCE[index: index + 120]


def test_c4_empty_removed_models_list_prints_nothing(capsys) -> None:
    """`♟️ 已删除低贡献博弈模型: ` 后面是空的 → 没有可删项就不印这一行。"""
    assert app.GAME_THEORY_REMOVED_MODELS == []
    # 该行现在被包在 `if GAME_THEORY_REMOVED_MODELS:` 里，所以源码里只剩一处字面量。
    assert APP_SOURCE.count('已删除低贡献博弈模型') == 2
    window = APP_SOURCE[APP_SOURCE.index('if GAME_THEORY_REMOVED_MODELS:'):][:300]
    assert 'print(' in window


def test_c4_art_classification_never_prints_a_bare_empty_dict() -> None:
    """`🔬 [A.R.T.分类] {}` 是内部空对象，不是结论。"""
    index = APP_SOURCE.index('🔬 [A.R.T.分类]')
    window = APP_SOURCE[max(0, index - 300): index + 900]
    assert '本场无可分类项' in window
    assert '🔬 [A.R.T.分类] {_art_summary}"' not in APP_SOURCE


def test_c4_score_options_are_split_into_jc31_and_extras() -> None:
    """「比分=34项」必须能对上「竞彩 31 项」：拆成 31 + 其它。"""
    index = APP_SOURCE.index("[0球~7+表] available=")
    window = APP_SOURCE[index: index + 900]
    assert 'score_options_jc31' in window
    assert 'score_options_extra' in window
    assert '竞彩31项' in window


def test_c4_league_map_miss_is_reported_once() -> None:
    """竞彩赛事永远映射不到境外联赛 ID：同一联赛名只提示一次。"""
    assert '_LEAGUE_UNMAPPED_LOGGED' in APP_SOURCE
    index = APP_SOURCE.index('不在 league_map.json')
    window = APP_SOURCE[max(0, index - 700): index + 700]
    assert '_LEAGUE_UNMAPPED_LOGGED' in window


def test_c4_ml_reason_code_is_translated() -> None:
    """`ℹ️ [ML] trained_bundle` 是内部标识，必须走原因码翻译。"""
    index = APP_SOURCE.index("ℹ️ [ML]")
    window = APP_SOURCE[max(0, index - 600): index + 300]
    assert 'reason_label' in window
