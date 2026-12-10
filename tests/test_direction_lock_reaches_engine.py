"""方向锁必须真的进引擎：`/方向 胜|平|负` 在五阶绞杀下不许失效。

这条链上有两个独立的坑，各自都会让操作员指令变成一句空话：

1. **调用点漏传**。`run_critical_matrix` 支持 `direction_lock=`，但
   `execute_15to2_matrix` / `rebuild_pipeline_bundle_from_history` 两个调用点
   一度都没传。于是引擎照自己的五刀出比分，报告标题却写着「已按方向重算」。
2. **引擎不可用时把原比分清空**。`execute_15to2_matrix` 原来无条件
   `first_score = ''`，一份已落盘的真实比分被抹成「无数据」；而操作员那条路径
   的契约恰恰是「失败时保留原值并标注『指令下达前』」。

三条守卫，分别钉：
  * `/方向 负` + 引擎可用 → 落盘 `predicted_result == '负'`、`predicted_score` 是负向；
  * 引擎跑不起来时 `fallback_*` 原样透出、引擎正常时 fallback 不抢戏；
  * 两个调用点的源码实参块都含 `direction_lock=`（防止以后加第三个调用点时又漏）。

「`/方向 负` + 模型失败 → 保留原比分」那条住在 `tests/test_operator_direction_lock.py`
里（`test_report_discloses_the_pre_command_score_instead_of_showing_bare_no_data`）：
它与同族用例共享同一套真实 `handle_tg_command` fixture，跨文件复用那份 fixture
会丢掉 fixture 内部的隔离状态，测出来的「没发正文」是假红。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import io
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 复用同一套「真实 handle_tg_command → 真实 emit」夹具，别再写第二套。
sys.path.insert(0, str(ROOT / 'tests'))
_direction_mod = importlib.import_module('test_operator_direction_lock')

app = _direction_mod.app
pipe = _direction_mod.pipe
FID = _direction_mod.FID
MATCH_NO = _direction_mod.MATCH_NO
_record = _direction_mod._record
_run_direction_command = _direction_mod._run_direction_command


def _locked_record(direction: str = '胜', scores: list[str] | None = None) -> dict[str, Any]:
    """记录里先有一把**旧方向**的锁（与命令不同），命令会把它改成新方向。"""
    return _record(direction_lock={
        'locked': True,
        'direction': direction,
        'scores': list(scores or ['2-1', '2-0']),
        'source': 'operator',
    })


# --------------------------------------------------------------------------- #
# 1. 方向锁 + 引擎可用 → 落盘方向与比分都跟着锁走
# --------------------------------------------------------------------------- #
def test_direction_command_with_a_working_engine_writes_the_locked_direction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """`/方向 负` + 引擎可用 → `predicted_result == '负'`、首选是负向比分。

    反证：把 `execute_15to2_matrix` 里那行 `direction_lock=direction_lock_payload`
    删掉 → 引擎按自己的规则给「平 / 0-0」，这条断言 `predicted_result == '负'` 变红。
    """
    rec = _locked_record('胜', ['2-1', '2-0'])
    saved, sent = _run_direction_command(monkeypatch, tmp_path, rec, '负')
    assert saved.get('predicted_result') == '负', (
        f"predicted_result={saved.get('predicted_result')!r}；"
        '方向锁没有进引擎，引擎按自己的规则出方向了'
    )
    score = str(saved.get('predicted_score') or '')
    assert score, '比分被清空了'
    assert pipe._score_wdl(score) == '负', (score, saved.get('predicted_result'))
    # 正文里引擎那一段的主推赛果也必须是「负」——不许出现两个不同方向。
    body = '\n'.join(sent)
    if '终极主推赛果' in body:
        assert '终极主推赛果: 负' in body, body[:1600]


def test_engine_narrows_the_pool_when_a_lock_is_supplied() -> None:
    """直接验引擎侧：同一份 ctx，传锁与不传锁的产出不同，且锁内候选全同向。"""
    base = {
        'pack': {},
        'candidates_15': ['0-0', '0-1', '1-1', '1-0', '2-0', '2-1', '1-2', '0-2'],
        'poisson_probs': {'0-0': 0.10, '0-1': 0.09, '1-1': 0.08, '1-0': 0.12},
        'max_exposure_dir': 'home', 'hot_score': '2-0', 'defense_focus': 'draw',
        'market_heat_dirs': ['home'], 'market_heat_scores': ['2-0'],
        'market_short_dirs': ['draw', 'under'], 'market_short_scores': ['0-0', '1-1'],
        'heat_concentration_ratio': 0.70, 'ou_line': 2.5, 'over_odds': 1.90,
    }
    free = pipe.DeepSeekAnalyzer.run_critical_matrix(**base)
    locked = pipe.DeepSeekAnalyzer.run_critical_matrix(
        **base,
        direction_lock={'direction_lock': {'locked': True, 'direction': '负',
                                           'source': 'operator'}},
    )
    assert free['direction_lock_applied'] in ('', None)
    assert locked['direction_lock_applied'] == '负'
    assert all(pipe._score_wdl(s) == '负' for s in locked['ctx']['candidates_15'])
    assert locked['主推赛果'] == '负'


def test_lock_with_no_matching_scores_is_reported_verbatim() -> None:
    """锁内一个候选都没有时，`run_critical_matrix` 的提示要原样进报告。

    用户点名的写法是 `负(池内无该方向比分，未收窄)`：不静默、不假装收窄成功。
    """
    out = pipe.DeepSeekAnalyzer.run_critical_matrix(
        pack={},
        candidates_15=['1-0', '2-0', '2-1'],       # 全是主胜
        poisson_probs={'1-0': 0.12, '2-0': 0.11},
        max_exposure_dir='draw', hot_score='9-9', defense_focus='neutral',
        market_heat_dirs=['home'], market_heat_scores=[],
        market_short_dirs=[], market_short_scores=[],
        heat_concentration_ratio=0.10, ou_line=2.5, over_odds=1.90,
        direction_lock={'direction_lock': {'locked': True, 'direction': '负',
                                           'source': 'operator'}},
    )
    assert out['direction_lock_applied'] == '负(池内无该方向比分，未收窄)'
    text = '\n'.join(pipe.DeepSeekAnalyzer.format_critical_matrix_tg_lines(out))
    assert '方向锁=负(池内无该方向比分，未收窄)' in text, text


# --------------------------------------------------------------------------- #
# 2. 方向锁 + 模型失败 → 保留原比分，走「指令下达前」分支
# --------------------------------------------------------------------------- #
def test_rebuild_keeps_stored_scores_when_the_engine_cannot_run() -> None:
    """引擎跑不起来时，重建路径必须保留记录里的原比分（不抹成空串）。

    这是复核报回来那条回归的**真正生效点**：`execute_15to2_matrix` 的 else 分支
    在真实链路上不可达（λ/概率缺失都在函数开头闸门 return 了），所以「引擎不可用
    就清空比分」的实际风险在重建路径——它把 `_cm_block` 的结果写进 bundle，
    而 emit 再读 bundle。判据是「引擎真的产出了结果才覆盖」。

    构造引擎不可用：记录里没有 λ / 没有 prob_dict → 重建出来的 15 池为空。
    """
    rec = _record()
    rec.pop('prob_dict', None)
    for key in ('lam_h', 'lam_a', 'lambda_home', 'lambda_away'):
        rec[key] = None
    rec['predicted_score'] = '2-1'
    rec['second_score'] = '2-0'
    with contextlib.redirect_stdout(io.StringIO()):
        bundle = app.rebuild_pipeline_bundle_from_history(
            rec, fid=str(rec.get('okooo_match_id') or FID), cn_name=rec['match'],
        )
    cm = bundle.get('critical_matrix') or {}
    if cm.get('available'):
        # 引擎仍跑起来了（记录里还有别的概率来源）：不许用旧值顶替它的产出。
        assert bundle['first_score'] != '2-1' or bundle['second_score'] != '2-0'
    else:
        assert bundle['first_score'] == '2-1', bundle.get('first_score')
        assert bundle['second_score'] == '2-0', bundle.get('second_score')


def test_engine_success_wins_over_any_stored_score() -> None:
    """引擎产出正常时，它的比分就是最终比分（不被旧值顶替）。"""
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        first, second, _log = app.execute_15to2_matrix(
            {'0-0': 0.10, '0-1': 0.10, '1-0': 0.10, '1-1': 0.10},
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5, lam_h=1.45, lam_a=1.10,
            anomaly_payload_out=payload,
        )
    assert (payload.get('critical_matrix') or {}).get('available') is True
    assert first and second, (first, second)


# --------------------------------------------------------------------------- #
# 3. 两个调用点都必须传 `direction_lock=`（ast 级，防第三个调用点再漏）
# --------------------------------------------------------------------------- #
def test_main_pipeline_passes_the_lock_into_the_engine() -> None:
    """**主链路**（`execute_15to2_matrix`）必须把 `direction_lock_payload` 交给引擎。

    这条钉的是**每场必走**的那条路：`execute_15to2_matrix` 是 `analyze_match`
    唯一的比分入口。重建路径只是极少数的兜底，所以只补重建路径等于没修——
    线上仍是「操作员下 `/方向 负`、引擎照旧给 平/0-0」。

    反证（已实测）：把 `direction_lock=direction_lock_payload` 这行删掉 →
    `direction_lock_applied` 变空、`主推赛果` 变「平」、`首选波胆` 变 `0-0`，本条红。
    """
    probs = {
        '1-0': 0.16, '2-0': 0.15, '2-1': 0.14, '3-0': 0.10, '3-1': 0.09,
        '1-1': 0.07, '2-2': 0.05, '0-1': 0.05, '0-0': 0.04, '1-2': 0.04,
        '0-2': 0.03, '3-2': 0.03, '4-0': 0.02, '4-1': 0.02, '0-3': 0.01,
    }
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        first, _second_unused, _log = app.execute_15to2_matrix(
            {**probs},
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5,
            lam_h=1.45, lam_a=1.10,
            ai_fund_signal={'exposure_direction': 'home', 'exposure_score': '2-0',
                            'defense_focus': 'draw'},
            ai_handicap_signal={},
            direction_lock_payload={'direction_lock': {
            'locked': True, 'direction': '负', 'scores': ['0-1', '0-2'],
            'source': 'operator',
        }},
            anomaly_payload_out=payload,
        )
    cm = payload.get('critical_matrix') or {}
    assert cm.get('available') is True, cm.get('reason')
    assert cm.get('direction_lock_applied') == '负', (
        f"direction_lock_applied={cm.get('direction_lock_applied')!r}；"
        '主链路没把锁交给引擎'
    )
    assert cm.get('主推赛果') == '负', cm.get('主推赛果')
    assert pipe._score_wdl(first) == '负', (first, cm.get('首选波胆'))
    # 锁没生效时引擎会给「平 / 0-0」——把这个具体形状也钉住，免得只靠方向断言。
    assert first != '0-0', (first, cm)
    assert cm.get('首选波胆') != '0-0', cm.get('首选波胆')


def test_main_pipeline_without_a_lock_does_not_narrow() -> None:
    """主链路不传锁时不收窄（`direction_lock_payload=None` 是合法输入）。"""
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.execute_15to2_matrix(
            {'1-0': 0.20, '2-0': 0.18, '1-1': 0.15, '0-1': 0.12, '0-0': 0.10},
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5, lam_h=1.45, lam_a=1.10,
            ai_fund_signal={'exposure_direction': 'home', 'exposure_score': '2-0',
                            'defense_focus': 'draw'},
            ai_handicap_signal={},
            direction_lock_payload=None,
            anomaly_payload_out=payload,
        )
    cm = payload.get('critical_matrix') or {}
    assert cm.get('direction_lock_applied') in ('', None)


def test_every_run_critical_matrix_call_site_passes_the_direction_lock() -> None:
    """全仓每一处 `run_critical_matrix(...)` 调用都必须传 `direction_lock=`（ast 解析）。

    这条是结构性判据，不是行为测试：**同一条缺陷已经发生过两次**
    （`c1bd9c5` 两个调用点都漏 → `ea0485d` 只补了重建路径）。
    行为测试只能覆盖它当时断言的那一条路，加第三个调用点时照样漏。

    用 `ast` 而不是正则/子串：正则会被注释里的 `direction_lock=`、字符串里的同名
    文字骗过（第一版按 `in block` 判就是这么假绿的——注释里写着这个名字，
    实参里却没有）。

    断言 `sites` 非空：解析没命中时必须红，否则这条守卫本身就变成假绿。
    """
    tree = ast.parse((ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8'))
    sites = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'run_critical_matrix'
    ]
    assert sites, (
        '一个 run_critical_matrix 调用点都没找到——本守卫会假绿，'
        '先确认函数名/调用写法没变'
    )
    offenders = [
        f'app_v84_hermes.py:{call.lineno}'
        for call in sites
        if 'direction_lock' not in {kw.arg for kw in call.keywords}
    ]
    assert offenders == [], (
        f'这些 run_critical_matrix 调用点没传 direction_lock=：{offenders}；'
        '少了它，操作员 /方向 指令对引擎完全无效'
    )
    # 两个已知调用点必须都在扫描结果里，否则「只扫到一处」也会通过。
    assert len(sites) >= 2, f'只找到 {len(sites)} 处调用点：{[c.lineno for c in sites]}'


def test_both_known_call_sites_pass_the_lock_in_their_own_way() -> None:
    """两处调用点各自用**正确的那一种**取值方式（按符号对齐，不整段比对）。

    * 主链路传它自己的形参 `direction_lock_payload`；
    * 重建路径从记录里 `lookup_direction_lock_payload(...)` 取。

    ast 那条只能证明「有个 direction_lock= 实参」，证明不了「传的是对的东西」——
    比如主链路误传一个空 dict 也能过。这条补上「传的是什么」。
    """
    tree = ast.parse((ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8'))
    wanted: dict[int, str] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'run_critical_matrix'):
            continue
        for kw in node.keywords:
            if kw.arg != 'direction_lock':
                continue
            # 实参可能是 `Name`（形参直传）或 `Call`（`lookup_...(…)`）。
            value = kw.value
            if isinstance(value, ast.Name):
                label = value.id
            elif isinstance(value, ast.Call):
                fn = value.func
                label = getattr(fn, 'id', None) or getattr(fn, 'attr', None) or type(fn).__name__
            else:
                label = type(value).__name__
            wanted[node.lineno] = str(label)

    assert wanted, '没有扫描到任何 direction_lock= 实参'
    values = set(wanted.values())
    assert 'direction_lock_payload' in values, (
        f'主链路应传自己的形参 direction_lock_payload，实际传的是：{wanted}'
    )
    assert 'lookup_direction_lock_payload' in values, (
        f'重建路径应从记录取锁 lookup_direction_lock_payload(...)，实际传的是：{wanted}'
    )
