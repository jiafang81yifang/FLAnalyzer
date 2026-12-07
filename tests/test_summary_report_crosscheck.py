"""全场比分预判汇总（r15 实机报告）的三处缺陷：缺字段、大小球与比分互相打架。

用户 2026-12-07 从 Windows 实机（r15，installer pin `361cf02`）发来的报告：

```
【全场比分预判汇总】
1. [周一001] ... 比分预判 ①🟨0-0 ②🟨1-0
🔴胜平负 未出
🔴大小球 小球
🔴概率面 胜未出 / 平未出 / 负未出
...
3. [周一003] ... 比分预判 ①🟨0-0 ②🟨0-1
🔴胜平负 未出
🔴大小球 大球                 ← 大小盘 3.0
🔴概率面 胜未出 / 平未出 / 负未出
```

三处缺陷，逐条钉住：

* **A 汇总卡读的字段没有生产者。** `_batch_result_card_from_payload` 读
  `payload['direction_lock']` 与 `payload['score_prob_matrix']['wdl_pct']`，
  而全仓**没有任何一处**写这两个键（`git log -S` 只追到最初导入）。
  五场「胜平负 未出」与五场「胜/平/负 未出」是同一个形状：读侧在，生产侧不存在。
  这是本仓反复出现的坑的另一面——删装配时把渲染器/读侧留下了，字段生产者从
  一开始就没写。修法不是把「未出」改成别的字，而是**把这两个数真的算出来写到
  读侧读得到的键上**，并在算不出来时带上原因码（#118 第 3 条 / #109 的写法）。

* **B 大小球结论与首选比分互相打架。** 003 的大小球来自 `calc_big_small`
  → `OverUnderEngine.predict_ou`（λ 泊松 P(Over) vs P(Under)）；首选比分来自
  五阶绞杀引擎（`critical_matrix_engine`，用户逐字给定，一个字不能改）。
  这是**两条独立的计算**，中间没有任何交叉校验：λ 总期望 3.2 时 P(Over 3.0)
  略高于 P(Under)，于是判「大球」；而绞杀池按市热市短把 0-0 排到首位。
  两个数并排印着互相打架。修法是在适配层做交叉校验，二选一：
  ① 让比分与大小球同向；② 如实说明两者来源不同并点明差异。
  引擎不能改，所以只能选 ②，并且必须把差异写成读者看得懂的一行。

* **C 「预判小球却是大球比分」是同一条链的反向形态。** 001/002/004/005 里
  大小球是小球、首选 0-0/1-1 自洽；反向（判小球、首选 3-3）在同一条链上
  同样可能发生，本文件一并钉住——判据是**方向性**的，不是针对某一个样本。

## 本文件不改什么

`critical_matrix_engine.py` 是用户逐字给定的，本文件不碰它（另有
`test_critical_matrix_v2.test_critical_matrix_engine_is_untouched` 钉死全文）。
所有修复都在适配层：`app_v84_hermes._batch_result_card_from_payload` 与
`blade_deepseek_pipeline.build_final_judgement` 的交叉校验。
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
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')

CARD = app._batch_result_card_from_payload
BUILD = pipe.build_final_judgement
DSA = pipe.DeepSeekAnalyzer

#: 报告里「缺数」的三种写法。任何一个出现都说明这一格没有被真的算出来。
_MISSING_TOKENS = ('未出', '未落盘', '未形成')


# --------------------------------------------------------------------------- #
# 夹具：一条与实机同形的记录
# --------------------------------------------------------------------------- #
def _pack(lam_h: float = 1.85, lam_a: float = 1.35, ou_line: float = 3.0) -> dict:
    """31 表：市均 / 竞彩 / 理论三列齐全，与 sweep harness 同一条装配入口。"""
    market = {
        '1-0': 12.0, '2-0': 15.0, '2-1': 13.0, '3-0': 26.0, '3-1': 20.0, '3-2': 22.0,
        '4-0': 50.0, '4-1': 42.0, '4-2': 46.0, '5-0': 80.0, '5-1': 74.0, '5-2': 88.0,
        '0-0': 11.0, '1-1': 8.0, '2-2': 13.0, '3-3': 30.0,
        '0-1': 14.0, '0-2': 18.0, '1-2': 15.0, '0-3': 30.0, '1-3': 24.0, '2-3': 26.0,
        '0-4': 48.0, '1-4': 44.0, '2-4': 46.0, '0-5': 80.0, '1-5': 74.0, '2-5': 84.0,
        '胜其它': 55.0, '平其它': 70.0, '负其它': 52.0,
    }
    jc = {k: round(v * 0.92, 2) for k, v in market.items()}
    return DSA.build_theo_mkt_31_pack(
        [],
        jc_score_odds=jc,
        extra_market_odds=market,
        lam_home=lam_h,
        lam_away=lam_a,
        market_provenance={k: 'desktop_cs' for k in market},
    )


def _record(**extra) -> dict:
    rec = {
        'id': 'M0003',
        'match': '罗德兹 vs 兰斯',
        'cn_name': '[周一003] 罗德兹 vs 兰斯',
        'status': 'pending',
        'predicted_score': '0-0',
        'second_score': '0-1',
        'predicted_ou': '大球',
        'ou_line': 3.0,
        'lam_h': 1.85,
        'lam_a': 1.35,
        'six_market_mobile': {
            'jc_handicap': 1.0,
            'asian_handicap': 0.25,
            'ou_line': 3.0,
            'total_goals_odds': {'3': 3.35},
            'htft_odds': {'负负': 3.45},
        },
    }
    rec.update(extra)
    return rec


def _payload(rec: dict, pack: dict | None = None) -> dict:
    """与生产同形：31 表在 `theo_mkt_31_pack` 里，锁在 `direction_lock` 里。"""
    payload = {'theo_mkt_31_pack': pack if isinstance(pack, dict) else _pack()}
    if isinstance(rec.get('direction_lock'), dict):
        payload['direction_lock'] = rec['direction_lock']
    return payload


_LOCK = {'locked': True, 'direction': '胜', 'scores': ['2-0', '1-0', '3-1'], 'log_code': '胜'}


# --------------------------------------------------------------------------- #
# A 胜平负 / 概率面：不许「未出」，且缺数时必须带原因码
# --------------------------------------------------------------------------- #
def test_direction_is_locked_value_not_missing() -> None:
    """A1：有方向锁时，汇总卡的「胜平负」必须是锁的方向。"""
    rec = _record(direction_lock=dict(_LOCK))
    card = CARD(rec, _payload(rec), first_score='0-0', second_score='0-1')
    for token in _MISSING_TOKENS:
        assert token not in card['direction'], (
            f'胜平负仍是「{card["direction"]}」：说明读的字段没有生产者 —— {card}'
        )
    assert card['direction'] == '胜', card


def test_real_payload_shape_yields_direction_and_probability() -> None:
    """A1b：**生产形态**——载荷里只有 31 表，锁只在记录上。

    实机报告的五场正是这个形状：`pipeline_report_bundle.ds_payload` 里没有
    `direction_lock`、也没有 `score_prob_matrix`，锁与 λ 都在记录（`rec`）上。
    修前这里必然印「胜平负 未出」与「胜未出 / 平未出 / 负未出」。
    """
    rec = _record(direction_lock=dict(_LOCK))
    # 刻意不给 direction_lock / score_prob_matrix：与 stage-1 落盘的 bundle 同形。
    production_payload = {'theo_mkt_31_pack': _pack()}
    card = CARD(rec, production_payload, first_score='0-0', second_score='0-1')
    assert card['direction'] == '胜', card
    assert '未出' not in card['prob'], card
    assert re.findall(r'(\d+\.\d+)%', card['prob']), card


def test_probability_row_is_computed_from_the_31_table() -> None:
    """A2：概率面三项必须真的算出来（31 表理论列 → 三向份额）。"""
    rec = _record()
    card = CARD(rec, _payload(rec), first_score='0-0', second_score='0-1')
    prob = card['prob']
    assert '未出' not in prob, f'概率面仍是「{prob}」：wdl_pct 无人生产 —— {card}'
    values = [float(m) for m in re.findall(r'(\d+\.\d+)%', prob)]
    assert len(values) == 3, prob
    assert abs(sum(values) - 100.0) < 0.5, f'三向份额未归一：{prob}'


def test_missing_probability_names_the_layer_that_did_not_yield() -> None:
    """A3：真算不出来时必须写清是哪一层没抓到，不许只写「未出」。"""
    rec = _record(lam_h=None, lam_a=None)
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds={}, extra_market_odds={},
        lam_home=None, lam_away=None,
    )
    card = CARD(rec, {'theo_mkt_31_pack': pack}, first_score='0-0', second_score='0-1')
    prob = card['prob']
    # 31 表与 λ 都没有 -> 必须点名「哪一层」没给数，而不是一句未出。
    assert '原因' in prob, card
    assert 'theo_mkt_31_pack' in prob or '31 表' in prob, card
    # 「算出来是空」与「没抓到」必须是两条不同的说明
    good = CARD(_record(), _payload(_record()), first_score='0-0', second_score='0-1')['prob']
    assert prob != good, (prob, good)


def test_missing_direction_names_the_reason_code() -> None:
    """A4：没有锁时必须显式给原因码，不许静默「未出」。"""
    rec = _record()
    card = CARD(rec, _payload(rec), first_score='0-0', second_score='0-1')
    assert '原因' in card['direction'], (
        f'胜平负缺锁时必须带原因码，实得 {card["direction"]!r}'
    )
    assert '方向锁' in card['direction'], card['direction']


# --------------------------------------------------------------------------- #
# B 大小球与首选比分不许互相打架
# --------------------------------------------------------------------------- #
def _verdict_of(text: str) -> str:
    """取大小球格里的结论字符。结论永远在格首，冲突说明只能跟在它后面。"""
    head = str(text or '').strip()
    if head.startswith('大'):
        return '大'
    if head.startswith('小'):
        return '小'
    return ''


def test_ou_verdict_never_contradicts_the_primary_score_silently() -> None:
    """B1：003 同形——盘口 3.0 判大球、首选 0-0（总进球 0）时必须点明差异。"""
    rec = _record()
    pack = _pack()
    payload = _payload(rec, pack)
    card = CARD(rec, payload, first_score='0-0', second_score='0-1')
    ou = card['ou']
    assert _verdict_of(ou) == '大', ou
    # 首选比分 0-0 与「大球」冲突：要么改结论，要么在报告里如实说明差异。
    assert _conflict_disclosed(ou), (
        f'大小球「{ou}」与首选 0-0 冲突却没有披露：{card}'
    )


def _conflict_disclosed(ou_text: str) -> bool:
    """大小球这一格是否已经把「与首选比分不一致」写出来。"""
    return ('首选' in ou_text or '比分' in ou_text) and (
        '不一致' in ou_text or '差异' in ou_text or '反向' in ou_text
    )


def test_reverse_shape_small_ball_with_big_score_is_also_disclosed() -> None:
    """B2：反向形态——判小球而首选 3-3，必须同样披露（判据是方向性的）。"""
    rec = _record(predicted_ou='小球', ou_line=4.5, lam_h=0.6, lam_a=0.35)
    pack = _pack(lam_h=0.6, lam_a=0.35)
    payload = _payload(rec, pack)
    card = CARD(rec, payload, first_score='3-3', second_score='1-1')
    assert _verdict_of(card['ou']) == '小', card['ou']
    assert _conflict_disclosed(card['ou']), (
        f'大小球「{card["ou"]}」与首选 3-3 冲突却没有披露：{card}'
    )


def test_consistent_shape_stays_clean() -> None:
    """B3：自洽时（小球 + 0-0）不许画蛇添足地加「不一致」字样。"""
    rec = _record(predicted_ou='小球', ou_line=2.5, lam_h=1.0, lam_a=0.9)
    pack = _pack(lam_h=1.0, lam_a=0.9)
    card = CARD(rec, _payload(rec, pack), first_score='0-0', second_score='1-0')
    assert _verdict_of(card['ou']) == '小', card['ou']
    assert not _conflict_disclosed(card['ou']), (
        f'自洽的场次被写上了冲突说明：{card["ou"]!r}'
    )


# --------------------------------------------------------------------------- #
# C 同一套交叉校验也要落在「最终判定」块上（报告里不只有汇总卡）
# --------------------------------------------------------------------------- #
def test_final_judgement_flags_score_ou_conflict() -> None:
    """C1：【最终判定】同一场比赛不许两个数并排打架而不说话。"""
    cm = {
        'available': True, '主推赛果': '平', '首选波胆': '0-0', '次选波胆': '0-1',
        '首选博弈定性': '常规博弈留存', '次选博弈定性': '常规博弈留存',
        '五阶绞杀日志': [],
    }
    j = BUILD(cm, {}, 3.0, ou_pred='大球')
    assert j['ou'] == '大', j
    text = '\n'.join(j['lines'])
    assert '反向' in text or '差异' in text or '不一致' in text, text
    # 机器可读的那一层也要有，报告之外还能被审计。
    assert j['ou_conflict']['conflict'] is True, j['ou_conflict']
    assert j['conflict_note'], j


def test_final_judgement_consistent_case_has_no_conflict_note() -> None:
    """C2：自洽时不加冲突行（守卫另一侧）。"""
    cm = {
        'available': True, '主推赛果': '平', '首选波胆': '0-0', '次选波胆': '0-1',
        '首选博弈定性': '常规博弈留存', '次选博弈定性': '常规博弈留存',
        '五阶绞杀日志': [],
    }
    j = BUILD(cm, {}, 2.5, ou_pred='小球')
    text = '\n'.join(j['lines'])
    assert '不一致' not in text and '反向' not in text, text
    assert j['ou_conflict']['conflict'] is False, j['ou_conflict']
    assert j['conflict_note'] == '', j


# --------------------------------------------------------------------------- #
# D 汇总装配端到端：三段报告都不许出现「未出」/「未落盘」
# --------------------------------------------------------------------------- #
def test_card_has_no_silent_missing_cells_when_data_is_present() -> None:
    """D1：数据齐全时，汇总卡三格（胜平负 / 大小球 / 概率面）都不许写「未出」。"""
    rec = _record(direction_lock=dict(_LOCK))
    card = CARD(rec, _payload(rec, _pack()), first_score='0-0', second_score='0-1')
    for key in ('direction', 'ou', 'prob'):
        assert '未出' not in str(card[key]), f'{key} = {card[key]!r} / {card}'


def test_engine_file_is_untouched_by_this_fix() -> None:
    """D2：引擎是用户逐字给定的，本修一行不动它。"""
    assert (ROOT / 'critical_matrix_engine.py').exists()
    source = (ROOT / 'critical_matrix_engine.py').read_text(encoding='utf-8')
    # 引擎自己的守卫（另有 test_critical_matrix_v2 / test_engine_direction_literals
    # 钉死全文 sha），这里只钉「本文件没有把它改成适配层的第二真相」。
    assert 'CriticalMatrixEngineV2' in source
    assert 'def execute' in source
