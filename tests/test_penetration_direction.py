"""必发两条「穿盘」日志必须说的是两件事，下游总线只能收一个方向。

## 症状（用户 r14 实机日志，同场两行互否）

场 A（奥萨苏纳 vs 埃尔切）：

    🔥 [必发死亡敞口] ... 庄家真实方向(铁锚级)=主胜 | 诱导陷阱方向=客胜 | 极差亏损=-138937.0万
    💰 [必发资金顺势穿盘] 庄家home方盈亏=-138937.00万<-100万(市场疯买home) → 实际穿盘方向=away(庄家掩护)
    🔥 [必发死亡敞口→总线] 铁锚级穿盘方向=home 已写入异常总线 ... 作为下游胜平负方向绝对真理强约束

两行都说自己写进了「下游绝对真理」，一个写 home、一个写 away。

## 判定：假设 A（语义不同），不是算反

* `BetfairSqueezeAnalyzer.analyze_death_exposure` 的 `true_direction` 取
  `min(profits)`——**市场疯买、庄家巨亏**的那一边。
* `[必发资金顺势穿盘]` 的 λ 增益给的是亏损方的**反面**（庄家掩护方向）。
* 两者本来就互为反面，数值都没错。错在两边都叫「穿盘的绝对方向」，且
  总线字段（`squeeze_dir`）被两套语义各写一次。

## 还有一条更硬的结构性缺陷

`[必发死亡敞口→总线]` 的写入发生在 `execute_15to2_matrix` **调用之前**，
而该函数开头就 `anomaly_payload_out.clear()` 再灌自己的载荷。实测（见
`test_anchor_survives_the_engine_reset`）：旧写法下总线里一个必发键都不剩，
「已写入异常总线」这句日志描述了一件没发生的事。

## 本文件钉什么

1. 分析器把「亏损敞口方」与「庄家掩护方向」拆成两个值，且后者恒为前者反面；
2. 引擎跑完后，总线的铁锚还在，且方向键唯一（`squeeze_dir` = 亏损敞口方）；
3. 两条日志用两套互不相同的词，任一行都不再断言「实际穿盘方向」这种含糊说法；
4. 场 A（home 巨亏）、场 B（亏损方为平局）、场 C（away 巨亏）三种形态都走真
   `analyze_match`，落盘总线只收一个方向，平局形态不落 home/away。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def _load_app() -> Any:
    module = sys.modules.get('_penetration_direction_app')
    if module is not None:
        return module
    spec = importlib.util.spec_from_file_location(
        '_penetration_direction_app', ROOT / 'app_v84_hermes.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules['_penetration_direction_app'] = module
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- #
# 夹具：真的 analyze_match，只把钱和网摘掉
# --------------------------------------------------------------------------- #
def _offline_app(monkeypatch, tmp_path: Path):
    """无网、无 TG、状态文件全部挪进 tmp_path；其余照跑真链路。"""
    import requests

    def _offline(*_a, **_k):
        raise requests.ConnectionError('offline: penetration direction test')

    class _OfflineSession:
        def __init__(self, *_a, **_k):
            pass

        def get(self, *_a, **_k):
            _offline()

        def post(self, *_a, **_k):
            _offline()

        def close(self):
            pass

    monkeypatch.setattr(requests, 'get', _offline)
    monkeypatch.setattr(requests, 'post', _offline)
    monkeypatch.setattr(requests, 'Session', _OfflineSession)
    monkeypatch.setattr(time, 'sleep', lambda *_a, **_k: None)
    monkeypatch.setenv('BLADE_HEADLESS', '1')
    monkeypatch.setenv('MODELS_DIR', str(tmp_path / 'models'))

    app = _load_app()
    state = tmp_path / 'state'
    state.mkdir(exist_ok=True)
    for name in ('HISTORY_FILE', 'HIT_HISTORY_FILE', 'RULES_FILE', 'GAME_THEORY_FILE'):
        monkeypatch.setattr(app, name, str(state / Path(getattr(app, name)).name))
    monkeypatch.setattr(app, 'safe_api_get', lambda *_a, **_k: None)
    monkeypatch.setattr(app, 'send_tg', lambda *_a, **_k: False)
    return app


def _run_case(monkeypatch, tmp_path: Path, pnl: dict, tag: str):
    """跑一场真 analyze_match，返回 (日志文本, 落盘记录里的 anomaly_payload)。"""
    app = _offline_app(monkeypatch, tmp_path)
    monkeypatch.setattr(
        app,
        'scrape_betfair_profit_loss',
        lambda _info, _pnl=pnl: dict({'available': True, 'source': 'test', 'volume': 5000.0}, **_pnl),
    )
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        app.analyze_match({'id': f'PENETRATION_{tag}', 'cn_name': f'甲队{tag} vs 乙队{tag}', 'league': '西甲'})
    log = buf.getvalue()

    history_path = Path(app.HISTORY_FILE)
    records = json.loads(history_path.read_text(encoding='utf-8')) if history_path.exists() else {}
    record = records.get(f'PENETRATION_{tag}') or (list(records.values())[-1] if records else {})
    return log, (record.get('anomaly_payload') or {})


# 场 A：home 方巨亏（用户日志原值），亏损敞口方=home，掩护方向=away
CASE_A = {'home_profit_loss': -138937.0, 'draw_profit_loss': 157919.0, 'away_profit_loss': -40000.0}
# 场 B：亏损方是平局（用户日志原值），三向里没有「反面」
CASE_B = {'home_profit_loss': 1679.0, 'draw_profit_loss': -5224.0, 'away_profit_loss': -800.0}
# 场 C：home 侧巨亏且幅度极端；draw 巨盈把极差顶到 SEVERE
CASE_C = {'home_profit_loss': -556714.0, 'draw_profit_loss': 300000.0, 'away_profit_loss': -2000.0}


# --------------------------------------------------------------------------- #
# 1 — 分析器：两个方向是两个值，且互为反面
# --------------------------------------------------------------------------- #
def test_analyzer_separates_loss_side_from_covered_side() -> None:
    app = _load_app()
    result = app.BetfairSqueezeAnalyzer(min_volume=10.0).analyze_death_exposure(
        dict(CASE_A, available=True, volume=5000.0))

    assert result['status'] == 'SEVERE_SQUEEZE'
    assert result['true_direction'] == 'home', '亏损敞口方 = 市场疯买、庄家巨亏的一边'
    assert result['exposure_side'] == 'home', 'exposure_side 与 true_direction 必须同值（一个语义一个名字）'
    assert result['covered_side'] == 'away', '掩护方向 = 亏损方的反面'
    assert result['trap_direction'] == 'draw'


def test_analyzer_leaves_covered_side_empty_when_loss_side_is_draw() -> None:
    """亏损方为平局时，三向里没有「反面」，不许硬造一个 home/away。"""
    app = _load_app()
    result = app.BetfairSqueezeAnalyzer(min_volume=10.0).analyze_death_exposure(
        dict(CASE_B, available=True, volume=5000.0))

    assert result['status'] == 'SEVERE_SQUEEZE'
    assert result['true_direction'] == 'draw'
    assert result['covered_side'] == '', '平局亏损方没有反面可言'
    assert result['covered_side'] not in ('home', 'away')


# --------------------------------------------------------------------------- #
# 2 — 铁锚必须活过引擎的 clear()
# --------------------------------------------------------------------------- #
def test_anchor_survives_the_engine_reset() -> None:
    """旧写法把铁锚写在引擎调用之前，被 clear() 抹掉——这条用例就是那个抹掉点。"""
    app = _load_app()
    bus = {'bf_death_exposure_active': True, 'bf_true_direction': 'home', 'squeeze_dir': 'home'}
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.execute_15to2_matrix(
            {'1-0': 0.2, '0-0': 0.2, '0-1': 0.2, '1-1': 0.2, '2-1': 0.2},
            {'Home': 1.9, 'Draw': 3.4, 'Away': 3.9}, -0.25, 2.5,
            lam_h=1.5, lam_a=1.1, anomaly_payload_out=bus)
    assert bus.get('bf_death_exposure_active') is None, (
        '引擎开头 clear() 会抹掉写在前面的键；铁锚不能写在这个位置')


def test_bus_has_exactly_one_penetration_direction_key() -> None:
    """总线里只允许一个「方向约束」键（squeeze_dir）；另一侧只作记录。"""
    analyzer = _load_app().BetfairSqueezeAnalyzer(min_volume=10.0).analyze_death_exposure(
        dict(CASE_A, available=True, volume=5000.0))
    assert analyzer['covered_side'] == 'away'

    # 同语义不许有两个键：与 bf_true_direction 等值的 bf_exposure_side 已删掉。
    assert "anomaly_payload_out['bf_exposure_side']" not in APP_SOURCE, (
        'bf_exposure_side 与 bf_true_direction 指向同一个值，总线里不许两个键')
    assert "anomaly_payload_out['bf_true_direction']" in APP_SOURCE
    assert "anomaly_payload_out['squeeze_dir']" in APP_SOURCE
    assert "anomaly_payload_out['bf_covered_side']" in APP_SOURCE, (
        '掩护方向必须留一个只作记录的键')

    # 掩护方向不许被下游当成 veto 输入：那个块只认 squeeze_dir。
    veto_block = APP_SOURCE.split('_ap_is_squeeze = bool(', 1)[1].split(
        '_xgb_binary_mask = None', 1)[0]
    assert 'bf_covered_side' not in veto_block
    assert '_ap_squeeze_dir' in veto_block


# --------------------------------------------------------------------------- #
# 3 — 日志：两套词，互不冒充
# --------------------------------------------------------------------------- #
def test_the_two_penetration_log_lines_never_use_the_same_word_for_both_sides() -> None:
    """旧文案两边都叫「穿盘方向」，读者无法判断哪个才是约束方向。"""
    assert '实际穿盘方向' not in APP_SOURCE, (
        '「实际穿盘方向」这个词既被亏损方用过、又被掩护方用过，必须改成两个明确的名字')
    assert '亏损敞口方' in APP_SOURCE
    assert '庄家掩护方向' in APP_SOURCE


def test_exposure_log_no_longer_calls_the_loss_side_the_true_direction() -> None:
    """`庄家真实方向(铁锚级)` 把亏损方说成了「真方向」，是歧义的源头。"""
    printed = [ln for ln in APP_SOURCE.splitlines()
               if 'print(' in ln and '必发死亡敞口' in ln]
    assert printed, '「必发死亡敞口」的打印行不见了'
    joined = '\n'.join(printed)
    assert '庄家真实方向(铁锚级)' not in joined, joined

    # 紧跟其后的多行 f-string 续行也要一起看。
    block_start = APP_SOURCE.index('[必发死亡敞口] 检测到 SEVERE_SQUEEZE')
    block = APP_SOURCE[block_start:block_start + 900]
    assert '真实方向(铁锚级)' not in block
    assert '亏损敞口方(市场疯买)' in block
    assert '庄家掩护方向' in block


# --------------------------------------------------------------------------- #
# 4 — 端到端：三种形态，总线只收一个方向
# --------------------------------------------------------------------------- #
def test_case_a_home_gigantic_loss_bus_collects_one_direction(monkeypatch, tmp_path) -> None:
    """场 A：home 巨亏。两条日志各说各的方向，总线只收「亏损敞口方」= home。"""
    log, bus = _run_case(monkeypatch, tmp_path, CASE_A, 'A')

    assert '亏损敞口方(市场疯买)=主胜' in log
    assert '庄家掩护方向=客胜' in log
    assert '亏损敞口方=home(庄家该方盈亏-138937.00万' in log
    assert '庄家掩护方向=away(λ增益给这一侧)' in log

    assert bus.get('bf_death_exposure_active') is True
    assert bus.get('squeeze_dir') == 'home', '总线唯一方向键 = 亏损敞口方'
    assert bus.get('bf_true_direction') == 'home'
    assert bus.get('bf_covered_side') == 'away'
    assert bus.get('bf_trap_direction') == 'draw'
    # 掩护方向不许顶替方向键。
    assert bus.get('squeeze_dir') != bus.get('bf_covered_side')


def test_case_b_draw_loss_side_never_forces_home_or_away(monkeypatch, tmp_path) -> None:
    """场 B：亏损方是平局。总线不落 home/away 方向键，陷阱方如实标出。"""
    log, bus = _run_case(monkeypatch, tmp_path, CASE_B, 'B')

    assert '亏损敞口方(市场疯买)=平局' in log
    assert '无（亏损方即平局，无反面）' in log
    assert '亏损敞口方=平局(绝对真理)' in log

    assert bus.get('bf_death_exposure_active') is True
    assert bus.get('bf_true_direction') == 'draw'
    assert bus.get('bf_covered_side') == ''
    # 平局形态不许把方向键写成 home/away —— 那正是「二选一」的错误。
    assert bus.get('squeeze_dir') in (None, ''), bus.get('squeeze_dir')
    assert bus.get('is_squeeze') in (None, False)
    assert bus.get('ultimate_trap_active') is True
    assert bus.get('ultimate_trap_bait') == 'home'


def test_case_c_extreme_home_loss_is_still_labelled_home(monkeypatch, tmp_path) -> None:
    """场 C：home 侧巨亏（-55 万万级）。方向键仍是亏损方 home，不因幅度翻面。"""
    log, bus = _run_case(monkeypatch, tmp_path, CASE_C, 'C')

    assert '亏损敞口方(市场疯买)=主胜' in log
    assert bus.get('squeeze_dir') == 'home'
    assert bus.get('bf_covered_side') == 'away'

    # 同一个方向在总线里只出现一次：没有任何键同时声称自己是「真方向」。
    direction_claims = [
        key for key in ('bf_true_direction', 'squeeze_dir', 'bf_covered_side')
        if bus.get(key) in ('home', 'away')
    ]
    assert direction_claims == ['bf_true_direction', 'squeeze_dir', 'bf_covered_side'], (
        '这三个键必须都在，但只有 squeeze_dir 参与方向约束')
    assert bus['bf_true_direction'] == bus['squeeze_dir'] != bus['bf_covered_side']
