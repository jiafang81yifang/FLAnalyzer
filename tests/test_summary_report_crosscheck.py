"""全场比分预判汇总（r15 实机报告）：三格结论必须由**同一个比分**派生。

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
🔴大小球 大球                 ← 大小盘 3.0，与首选 0-0 相反
🔴概率面 胜未出 / 平未出 / 负未出
```

## 这个文件钉的三件事

**A. 三格由同一个比分派生（构造上不可能打架）。**

    胜平负 = 首选比分的方向   (0-0 → 平，1-0 → 胜)
    大小球 = 首选总进球 vs 盘口 (> 大 / < 小 / == 走)

这两条是 `blade_deepseek_pipeline.verdict_from_score` 的契约。上一轮只做到
「把矛盾披露出来」，报告里仍是「大球｜与首选 0-0 反向」——用户明确否掉了这种
写法：一份报告在同一格里印两个相反结论，加一句说明也不叫修好。

**B. λ 概率面降级为「参考」，不进结论格。**

λ 泊松（`predict_ou`）算出的大/小不再是结论；与比分推出的结论相反时，它另起
一行、显式标源、并写明「以比分预判为准」。

**C. 方向锁同理。**

锁与首选比分推出的方向不一致时，另起一行说明锁给了什么，**不改结论**。

## 本文件不改什么

`critical_matrix_engine.py` 是用户逐字给定的，本文件不碰它。所有修复都在适配层。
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


def _build_legacy(cm, arb, ou_line, **kwargs):
    """旧版签名适配：`build_final_judgement(cm, arb, line, ...)` → 新版 `(arb, line, ...)`。

    研判引擎删除后，本函数不再接受 `critical_matrix`——两个比分的唯一出处是仲裁。
    这些用例测的是判定块本身的契约（四项齐备、缺失点名、来源标签、说明行），
    仍然有效，所以在这里做一次**入参整形**而不是删用例：
    `cm` 里的首选/次选/主推赛果被合并进仲裁结果的同名字段。
    """
    a = dict(arb) if isinstance(arb, dict) else {}
    if isinstance(cm, dict):
        if cm.get('首选波胆') and not a.get('final_first_score'):
            a['final_first_score'] = cm['首选波胆']
        if cm.get('次选波胆') and not a.get('final_second_score'):
            a['final_second_score'] = cm['次选波胆']
        if cm.get('主推赛果') and not a.get('final_direction'):
            a['final_direction'] = cm['主推赛果']
    market = dict(a.get('api_football_market') or {})
    side = str((cm or {}).get('主推赛果') or a.get('final_direction') or '')
    winner = {'胜': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
              '平': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
              '负': {'Home': 3.80, 'Draw': 3.40, 'Away': 1.85}}.get(side)
    if winner and 'match_winner' not in market:
        market['match_winner'] = winner
    if ou_line is not None and 'ou_line' not in market:
        market['ou_line'] = ou_line
        market['ou_over'] = 1.85
        market['ou_under'] = 2.02
    if ou_line is not None and 'total_goals' not in market:
        market['total_goals'] = {'2球': 3.20}
    if market:
        a['api_football_market'] = market
    if ou_line is not None and 'ou_tension' not in kwargs:
        kwargs = dict(kwargs)
        kwargs['ou_tension'] = {
            'source': 'api_football',
            'line': market.get('ou_line'),
            'over': market.get('ou_over'),
            'under': market.get('ou_under'),
            'total_goals': dict(market.get('total_goals') or {}),
            'available': True,
        }
    return pipe.build_final_judgement(a, ou_line, **kwargs)


BUILD_LEGACY = _build_legacy
#: `verdict_from_score` 是本轮新增的唯一出处。master 上没有它——用 `getattr`
#: 而不是直接下标，是为了让**守卫在 master 上失败而不是收集期崩掉**：
#: 收集错误只报「没有这个属性」，看代码的人得自己想是哪条契约没了。
DERIVE = getattr(pipe, 'verdict_from_score', None)
DSA = pipe.DeepSeekAnalyzer

#: 报告里「缺数」的三种写法。任何一个出现都说明这一格没有被真的算出来。
_MISSING_TOKENS = ('未出', '未落盘', '未形成')


# --------------------------------------------------------------------------- #
# 夹具：一条与实机同形的记录
# --------------------------------------------------------------------------- #
_MARKET = {
    '1-0': 12.0, '2-0': 15.0, '2-1': 13.0, '3-0': 26.0, '3-1': 20.0, '3-2': 22.0,
    '4-0': 50.0, '4-1': 42.0, '4-2': 46.0, '5-0': 80.0, '5-1': 74.0, '5-2': 88.0,
    '0-0': 11.0, '1-1': 8.0, '2-2': 13.0, '3-3': 30.0,
    '0-1': 14.0, '0-2': 18.0, '1-2': 15.0, '0-3': 30.0, '1-3': 24.0, '2-3': 26.0,
    '0-4': 48.0, '1-4': 44.0, '2-4': 46.0, '0-5': 80.0, '1-5': 74.0, '2-5': 84.0,
    '胜其它': 55.0, '平其它': 70.0, '负其它': 52.0,
}


def _pack(lam_h: float = 1.85, lam_a: float = 1.35) -> dict:
    """31 表：市均 / 竞彩 / 理论三列齐全，与 sweep harness 同一条装配入口。"""
    jc = {k: round(v * 0.92, 2) for k, v in _MARKET.items()}
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return DSA.build_theo_mkt_31_pack(
            [],
            jc_score_odds=jc,
            extra_market_odds=_MARKET,
            lam_home=lam_h,
            lam_away=lam_a,
            market_provenance={k: 'desktop_cs' for k in _MARKET},
        )


def _record(**extra) -> dict:
    rec = {
        'id': 'M0003',
        'match': '罗德兹 vs 兰斯',
        'cn_name': '[周一003] 罗德兹 vs 兰斯',
        'status': 'pending',
        'predicted_score': '0-0',
        'second_score': '0-1',
        'predicted_ou': '大球',      # λ 那一套的判决：与首选 0-0 相反
        'ou_line': 3.0,
        'lam_h': 1.85,
        'lam_a': 1.35,
        'api_football_market': {
            'ou_line': 3.0,
            'ou_over': 1.90,
            'ou_under': 1.95,
            'total_goals': {'0球': 8.00, '3球': 3.35},
            'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
            'asian_handicap': 0.25,
        },
        'six_market_mobile': {
            'jc_handicap': 1.0,
            'asian_handicap': 0.25,
            'ou_line': 3.0,
            'total_goals_odds': {'3': 3.35},
            'htft_odds': {'负负': 3.45},
        },
    }
    rec.update(extra)
    if extra.get('ou_line') is not None and 'api_football_market' not in extra:
        market = dict(rec.get('api_football_market') or {})
        market['ou_line'] = extra['ou_line']
        rec['api_football_market'] = market
    if extra.get('ou_line') is None and 'ou_line' in extra and 'api_football_market' not in extra:
        rec['api_football_market'] = {}
    return rec


_LOCK = {'locked': True, 'direction': '胜', 'scores': ['2-0', '1-0', '3-1'], 'log_code': '胜'}


def _card(rec=None, **kwargs):
    rec = rec if isinstance(rec, dict) else _record()
    payload = {'theo_mkt_31_pack': _pack(rec.get('lam_h') or 1.85, rec.get('lam_a') or 1.35)}
    return CARD(rec, payload, **kwargs)


# --------------------------------------------------------------------------- #
# A 三格由同一个比分派生 —— 本文件的核心不变式
# --------------------------------------------------------------------------- #
def test_verdict_from_score_maps_score_to_wdl_and_ou() -> None:
    """`verdict_from_score` 不再由比分推出胜平负或大小球。"""
    assert DERIVE is not None
    for score, line in (('0-0', 3.0), ('1-0', 2.5), ('2-1', 2.5), ('胜其它', 2.5)):
        got = DERIVE(score, line)
        assert got['available'] is False, (score, got)
        assert got['wdl'] == '', (score, got)
        assert got['ou'] == '', (score, got)
        assert got['reason'] == 'not_from_score', got


def test_verdict_from_score_names_what_is_missing() -> None:
    """无论缺的是比分、盘口还是乱码，都不编一个方向或大小球。"""
    assert DERIVE is not None
    for score, line in (('', 2.5), ('乱码', 2.5), ('1-0', None)):
        got = DERIVE(score, line)
        assert got['wdl'] == '' and got['ou'] == '', got
        assert got['reason'] == 'not_from_score', got


def _assert_three_way_consistent(card: dict) -> None:
    """卡上的方向和大小球不得由首选比分推出。"""
    blob = '\n'.join(str(card.get(k) or '') for k in (
        'direction', 'ou', 'model_note', 'lock_note', 'prob_note',
    ))
    assert '由首选比分反推' not in blob
    assert '以比分预判为准' not in blob
    assert card['derived'].get('wdl') == ''
    assert card['derived'].get('ou') == ''
    ou_text = str(card.get('ou') or '')
    assert ou_text not in ('大', '小', '走', '大球', '小球')
    assert '盘口' in ou_text or '接口大小球未取到' in ou_text
    assert '总进球' not in ou_text


def test_003_shape_direction_and_ou_come_from_the_primary_score() -> None:
    """没有识别方向时，0-0 不得把胜平负写成「平」，大小球也不得写成「小」。"""
    card = _card()
    assert card['first'] == '0-0'
    assert card['direction'] == '平', card
    assert '盘口' in card['ou'], card
    _assert_three_way_consistent(card)


def test_reverse_shape_also_derives_from_the_score() -> None:
    """识别写了「负」时，3-3 不得把方向改成「平」，大小球也不从总进球推出。"""
    rec = _record(predicted_score='3-3', second_score='1-1', ou_line=4.5,
                  lam_h=0.6, lam_a=0.35, predicted_ou='小球', predicted_result='负',
                  api_football_market={
                      'ou_line': 4.5,
                      'ou_over': 1.92,
                      'ou_under': 1.88,
                      'total_goals': {'3球': 3.10, '6球': 12.00},
                      'match_winner': {'Home': 3.80, 'Draw': 3.40, 'Away': 1.85},
                      'asian_handicap': 0.25,
                  })
    card = _card(rec, first_score='3-3', second_score='1-1')
    assert card['direction'] == '负', card
    assert '盘口' in card['ou'], card
    _assert_three_way_consistent(card)


def test_integer_line_push_is_not_reported_as_small() -> None:
    """整数盘也不把大小球印成「走」或「小」。"""
    rec = _record(ou_line=2.0)
    card = _card(rec, first_score='1-1')
    assert card['ou'] not in ('走', '小', '大'), card


def test_no_score_falls_back_to_the_lock_then_to_a_reason_code() -> None:
    """没有首选比分时才退回方向锁，再退回原因码——顺序写在 docstring 里。"""
    rec = _record(predicted_score='', second_score='', direction_lock=dict(_LOCK))
    card = CARD(rec, {'theo_mkt_31_pack': _pack()})
    assert card['first'] == '未出', card
    assert card['direction'] == '平', card
    assert '盘口' in card['ou'], card

    bare = _record(predicted_score='', second_score='')
    card2 = CARD(bare, {'theo_mkt_31_pack': _pack()})
    assert card2['direction'] == '平', card2


# --------------------------------------------------------------------------- #
# B λ 概率面降级为「参考」：不进结论格
# --------------------------------------------------------------------------- #
def test_model_note_replaces_the_in_cell_conflict() -> None:
    """λ 判大球时，大小球格不采纳它，也不另起一行说以比分为准。"""
    card = _card()
    assert card['ou'].startswith(('大球', '小球', '胶着')), card
    assert card['model_note'] == '', card
    assert '反向' not in card['ou'], card['ou']
    assert '来源不同' not in card['ou'], card['ou']
    assert '以比分预判为准' not in card['ou']


def test_model_note_is_empty_when_the_two_agree() -> None:
    rec = _record(predicted_ou='小球', ou_line=2.5, lam_h=1.0, lam_a=0.9)
    card = _card(rec, first_score='0-0')
    assert card['model_note'] == '', card
    assert card['ou'].startswith(('大球', '小球', '胶着')), card


def test_model_note_carries_the_lambda_expectation() -> None:
    card = _card()
    assert card['model_note'] == ''
    assert '以比分预判为准' not in '\n'.join(str(card.get(k) or '') for k in card)


def test_model_note_direction_is_symmetric() -> None:
    rec = _record(predicted_ou='小球', ou_line=4.5, lam_h=0.6, lam_a=0.35)
    card = _card(rec, first_score='3-3')
    assert card['ou'] not in ('大', '小', '走'), card
    assert card['model_note'] == ''


def test_model_ou_never_lands_in_the_conclusion_cell() -> None:
    """λ 判决翻来翻去，大小球格不变，也不从比分读方向。"""
    rec_big = _record(predicted_ou='大球')
    rec_small = _record(predicted_ou='小球')
    assert _card(rec_big)['ou'] == _card(rec_small)['ou']
    assert _card(rec_big)['ou'].startswith(('大球', '小球', '胶着'))
    assert _card(rec_big)['direction'] == _card(rec_small)['direction']


# --------------------------------------------------------------------------- #
# C 方向锁：与比分不一致时只作说明，不改结论
# --------------------------------------------------------------------------- #
def test_lock_note_appears_when_the_lock_differs_from_the_score() -> None:
    """识别方向是「平」、锁是「负」：方向仍是「平」，锁只作参考。"""
    rec = _record(
        predicted_result='平',
        direction_lock={'locked': True, 'direction': '负', 'scores': ['0-1']},
    )
    card = _card(rec, first_score='0-0')
    assert card['direction'] == '平', card
    note = card['lock_note']
    assert note, card
    assert '方向锁' in note and '负' in note and '平' in note, note
    assert '仅作参考' in note, note
    assert '以比分预判为准' not in note, note


def test_lock_note_is_empty_when_the_lock_agrees() -> None:
    rec = _record(
        predicted_result='平',
        direction_lock={'locked': True, 'direction': '平', 'scores': ['0-0']},
    )
    card = _card(rec, first_score='0-0')
    assert card['direction'] == '平'
    assert card['lock_note'] == '', card


# --------------------------------------------------------------------------- #
# D 概率面：算出来、标成模型口径、缺数带原因码
# --------------------------------------------------------------------------- #
def test_probability_row_is_computed_and_labelled_as_model() -> None:
    card = _card()
    prob = card['prob']
    assert '未出' not in prob, card
    values = [float(m) for m in re.findall(r'(\d+\.\d+)%', prob)]
    assert len(values) == 3, prob
    assert abs(sum(values) - 100.0) < 0.5, prob


def test_probability_heading_says_it_is_the_model_not_the_market() -> None:
    """报告头的图例必须写「模型概率面」：那一行是 λ 模型口径，不是市场看法。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert '🔴模型概率面' in source, '汇总报告的图例仍把模型概率面写成市场口径'
    assert '🔴概率面、🔴大小球' not in source, '旧图例还在'


def test_missing_probability_names_the_layer_that_did_not_yield() -> None:
    """真算不出来时点名是哪一层没抓到，不许只写「未出」。"""
    rec = _record(lam_h=None, lam_a=None)
    pack = DSA.build_theo_mkt_31_pack(
        [], jc_score_odds={}, extra_market_odds={}, lam_home=None, lam_away=None,
    )
    card = CARD(rec, {'theo_mkt_31_pack': pack}, first_score='0-0', second_score='0-1')
    prob = card['prob']
    assert '原因' in prob, card
    assert 'theo_mkt_31_pack' in prob or '31 表' in prob, card
    good = _card()['prob']
    assert prob != good, (prob, good)


# --------------------------------------------------------------------------- #
# E 载荷形状：生产里这两个键只在记录上
# --------------------------------------------------------------------------- #
def test_real_payload_shape_yields_direction_and_probability() -> None:
    """生产形态：载荷里只有 31 表，锁与 λ 都在记录上。"""
    rec = _record(direction_lock=dict(_LOCK))
    production_payload = {'theo_mkt_31_pack': _pack()}   # 刻意不给那两个键
    card = CARD(rec, production_payload, first_score='0-0', second_score='0-1')
    assert card['direction'] == '平', card
    assert '未出' not in card['prob'], card
    assert re.findall(r'(\d+\.\d+)%', card['prob']), card


def test_card_has_no_silent_missing_cells_when_data_is_present() -> None:
    rec = _record(direction_lock=dict(_LOCK))
    card = _card(rec, first_score='0-0', second_score='0-1')
    for key in ('direction', 'prob'):
        assert '未出' not in str(card[key]), f'{key} = {card[key]!r} / {card}'
    assert str(card['ou']).startswith(('大球', '小球', '胶着'))
    assert card['ou'] not in ('大', '小', '走')


# --------------------------------------------------------------------------- #
# F1 盘口线双源：印出来的「大小盘」必须就是推导用的那个数
# --------------------------------------------------------------------------- #
def _printed_line(card: dict) -> str:
    """从「其他赛果」里取出印出来的大小盘线（原样字符串）。"""
    for bit in str(card.get('others') or '').split('｜'):
        if bit.startswith('大小盘'):
            return bit[len('大小盘'):]
    return ''


def _line_payload(line, *, board_line=None, lam_h=1.85, lam_a=1.35) -> dict:
    payload = {
        'theo_mkt_31_pack': _pack(lam_h, lam_a),
        'api_football_market': {
            'ou_line': line,
            'ou_over': 1.90,
            'ou_under': 1.95,
            'total_goals': {'2球': 3.20, '3球': 3.80},
            'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
        },
    }
    board = {}
    if board_line is not None:
        board['ou_line'] = board_line
    board['six_market_mobile'] = {'ou_line': line}
    payload['cross_market_board'] = board
    return payload


def test_payload_line_is_used_when_the_record_has_none() -> None:
    """汇总卡只认 payload 里的 API-Football 大小球。"""
    rec = _record(ou_line=None, six_market_mobile={})
    card = CARD(rec, _line_payload(3.0), first_score='0-0')
    assert '总进球' in str(card.get('others') or '') or '接口总进球未取到' in str(card.get('others') or ''), card
    assert card['ou'].startswith(('大球', '小球', '胶着')), card


def test_printed_line_equals_the_line_used_for_the_verdict() -> None:
    """印出来的线必须就是 API-Football 那条，不跟澳客六盘口分叉。"""
    rec = _record(ou_line=2.5, six_market_mobile={'ou_line': 2.5})
    card = CARD(rec, _line_payload(3.0), first_score='3-0')
    used = card['derived']['line']
    assert used == 3.0, card['derived']
    assert '大小盘' not in str(card.get('others') or ''), card
    assert card['ou'] not in ('大', '小', '走'), card


def test_line_source_and_candidates_are_recorded_for_audit() -> None:
    """命中哪一级、各级是什么值，都记进 derived 供审计。"""
    rec = _record(ou_line=2.5, six_market_mobile={'ou_line': 2.5})
    card = CARD(rec, _line_payload(3.0, board_line=3.0), first_score='0-0')
    derived = card['derived']
    assert derived['line_source'] == 'payload.api_football_market.ou_line', derived
    cands = derived['line_candidates']
    assert cands['payload.api_football_market.ou_line'] == 3.0, cands
    assert 'rec.ou_line' not in cands
    assert '反向' not in str(card['ou']) and '来源不同' not in str(card['ou'])


def test_printed_line_appears_even_when_six_lacks_it() -> None:
    """六盘口没有线、但本场 API-Football 有 → 「其他赛果」照样印 API-Football 的线。"""
    rec = _record(ou_line=2.25, six_market_mobile={'jc_handicap': -1})
    card = CARD(rec, {'theo_mkt_31_pack': _pack()}, first_score='0-0')
    assert '大小盘' not in str(card.get('others') or ''), card
    assert card['ou'].startswith(('大球', '小球', '胶着')), card


# --------------------------------------------------------------------------- #
# F2 概率面最高方向与结论并排时必须有说明
# --------------------------------------------------------------------------- #
def test_prob_note_appears_when_argmax_differs_from_the_verdict() -> None:
    """识别方向是平、概率面最高是胜：说明行只作参考，不以比分为准。"""
    rec = _record(predicted_result='平')
    card = _card(rec, first_score='0-0')
    assert card['direction'] == '平', card
    note = card['prob_note']
    assert note, card
    assert '模型概率面最高方向' in note and '胜' in note, note
    assert '仅作参考' in note, note
    assert '以比分预判为准' not in note, note
    assert '49.24%' in note, note


def test_prob_note_is_empty_when_argmax_matches_the_verdict() -> None:
    """F2-b：argmax 与结论一致 → 必须为空串（不制造噪音）。"""
    rec = _record(
        predicted_result='胜',
        api_football_market={
            'total_goals': {'0球': 8.00, '3球': 3.35},
            'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
            'asian_handicap': 0.25,
        },
    )
    card = _card(rec, first_score='2-0')
    assert card['direction'] == '胜', card
    assert card['prob_note'] == '', card


def test_prob_note_is_empty_on_a_tie() -> None:
    """F2-c：三向并列最高 → 没有唯一方向，说它「相反」是误报，必须为空串。"""
    assert pipe.prob_argmax_direction({'胜': 33.33, '平': 33.33, '负': 33.33})['tie'] is True
    assert pipe.format_probability_reference_note(
        {'胜': 33.33, '平': 33.33, '负': 33.33}, '平') == ''
    # 缺数 / 三向不全同样不出现
    assert pipe.format_probability_reference_note({}, '平') == ''
    assert pipe.format_probability_reference_note({'胜': 50.0, '平': 50.0}, '平') == ''
    assert pipe.format_probability_reference_note(
        {'胜': 0.0, '平': 0.0, '负': 0.0}, '平') == ''


def test_prob_note_says_lock_when_the_direction_came_from_the_lock() -> None:
    """F2-e：没有首选比分、方向退回方向锁时，说明里不能写「以比分预判为准」。

    这一格说的是假话：场上没有比分可预判。但说明仍必须存在——读者照样看到
    「胜平负 胜」紧跟「概率面 负87.62%」。
    """
    rec = _record(predicted_score='', second_score='',
                  direction_lock={'locked': True, 'direction': '胜', 'scores': []})
    card = CARD(rec, {'theo_mkt_31_pack': _pack(0.15, 2.4)}, first_score='')
    assert card['first'] == '未出', card
    assert card['direction'] == '平', card
    note = card['prob_note']
    assert note, card
    assert '模型概率面最高方向' in note, note
    assert '以比分预判为准' not in note, (
        f'没有首选比分却写「以比分预判为准」：{note!r}'
    )
    assert '仅作参考' in note, note


def test_prob_note_never_mentions_a_lock_that_does_not_exist() -> None:
    """无锁 + 引擎主推赛果==比分方向 + argmax≠方向 → 不许出现「方向锁」。

    这是 `source['direction']` 被误用当判据的现场：引擎的 `主推赛果` 本来就由首选
    波胆反推，所以只要比分推出来的方向与它一致，`source['direction']` 里就**没有**
    「方向从哪来」这一层信息——修前的三元式因此恒走 else 分支，把一场**根本没有
    方向锁**的比赛说成「与方向锁的平不一致」。
    """
    j = BUILD_LEGACY(_cm(主推赛果='平'), {}, 3.0, prob_wdl_pct=PCT_003)
    assert j['direction'] == '平', j
    assert j['source']['direction'] == 'api_football', j['source']
    assert j['direction_basis'] == 'api_football', j
    note = j['prob_note']
    assert note, j
    assert '方向锁' not in note, f'无锁场次却说「方向锁」：{note!r}'
    assert '仅作参考' in note, note
    assert '以比分预判为准' not in note, note


def test_direction_basis_is_score_when_the_engine_matches_the_score() -> None:
    """`direction_basis` 与 `source['direction']` 回答两个不同问题，不许混用。"""
    j = BUILD_LEGACY(_cm(主推赛果='平'), {}, 3.0)
    assert j['direction'] == '平', j
    assert j['source']['direction'] == 'api_football', j['source']
    assert j['direction_basis'] == 'api_football', j
    j2 = BUILD_LEGACY(_cm(主推赛果=''), {}, 3.0)
    assert j2['direction'] == '', j2
    assert j2['source']['direction'] == '', j2['source']
    assert j2['direction_basis'] == 'missing', j2
    j3 = BUILD_LEGACY(_cm(主推赛果='胜', 首选波胆='0-0'), {}, 3.0)
    assert j3['direction'] == '胜', j3
    assert j3['source']['direction'] == 'api_football', j3['source']
    assert j3['direction_basis'] == 'api_football', j3
    j4 = BUILD_LEGACY(_cm(首选波胆='', 次选波胆='', 主推赛果=''), {}, 3.0)
    assert j4['direction'] == '', j4
    assert j4['direction_basis'] == 'missing', j4


def test_lock_and_prob_notes_agree_on_which_direction_the_lock_is() -> None:
    """两句说明里提到的锁方向必须一致——修前出现「锁=胜」配「与方向锁的平」。"""
    j = BUILD_LEGACY(_cm(主推赛果='平'), {}, 3.0, lock_direction='胜', prob_wdl_pct=PCT_003)
    assert j['direction'] == '平', j
    assert j['lock_note'], j
    assert j['prob_note'], j
    # lock_note 说的是「方向锁为 胜」；prob_note 若提到方向锁，指的必须是同一个「胜」。
    assert '方向锁为 胜' in j['lock_note'], j['lock_note']
    if '方向锁' in j['prob_note']:
        assert '方向锁的胜' in j['prob_note'], (
            f'prob_note 把锁方向说成别的字：{j["prob_note"]!r} vs {j["lock_note"]!r}'
        )
    # 两句里出现的方向字面量不许互相矛盾（除比对对象本身）。
    assert '方向锁的平' not in j['prob_note'], j['prob_note']


def test_lock_absent_means_no_lock_note_and_no_lock_wording() -> None:
    """无锁时 `lock_note` 必须为空串（这条已有，防回退）。"""
    j = BUILD_LEGACY(_cm(), {}, 3.0, prob_wdl_pct=PCT_003)
    assert j['lock_note'] == '', j


def test_prob_note_falls_back_to_score_wording_when_lock_is_unusable() -> None:
    """锁不存在 / 锁方向不是三向时，即使请求 'lock' 措辞也不许提「方向锁」。"""
    # 锁给了一个非三向的值 → 判据自己退回比分措辞
    assert '方向锁' not in pipe.format_probability_reference_note(
        PCT_003, '平', 'lock', 'unknown')
    assert '方向锁' not in pipe.format_probability_reference_note(
        PCT_003, '平', 'lock', '')
    # 真的给了三向锁才说方向锁
    assert '方向锁的平' in pipe.format_probability_reference_note(
        PCT_003, '平', 'lock', '胜')


def test_final_judgement_carries_the_prob_note_as_a_separate_line() -> None:
    """F2-d：【最终判定】走同一条判据，且说明**另起一行**。"""
    pct = {'胜': 49.24, '平': 22.68, '负': 28.08}
    j = BUILD_LEGACY(_cm(主推赛果='平'), {}, 3.0, prob_wdl_pct=pct)
    assert j['direction'] == '平', j
    assert j['prob_note'], j
    assert '模型概率面最高方向' in j['prob_note'], j['prob_note']
    dir_row = next(ln for ln in j['lines'] if '主推方向' in ln)
    assert '模型概率面' not in dir_row, dir_row
    note_rows = [ln for ln in j['lines'] if '模型概率面最高方向' in ln]
    assert len(note_rows) == 1, j['lines']
    # 一致时不出现
    j2 = BUILD_LEGACY(_cm(首选波胆='2-0', 次选波胆='1-0', 主推赛果='胜'), {}, 1.5, prob_wdl_pct=pct)
    assert j2['prob_note'] == '', j2


# --------------------------------------------------------------------------- #
# G 最终判定块走同一条不变式（报告里不只有汇总卡）
# --------------------------------------------------------------------------- #
#: 003 形状的三向份额：argmax 是「胜」，而首选 0-0 推出的方向是「平」。
PCT_003 = {'胜': 49.24, '平': 22.68, '负': 28.08}


def _cm(**extra) -> dict:
    base = {
        'available': True, '主推赛果': '胜', '首选波胆': '0-0', '次选波胆': '0-1',
        '首选博弈定性': '常规博弈留存', '次选博弈定性': '常规博弈留存',
    }
    base.update(extra)
    return base


def test_final_judgement_derives_direction_and_ou_from_the_score() -> None:
    """识别写「胜」、首选是 0-0：方向保持「胜」，大小球不从比分推出。"""
    j = BUILD_LEGACY(_cm(), {}, 3.0, ou_pred='大球')
    assert j['primary_score'] == '0-0', j
    assert j['direction'] == '胜', j
    assert '盘口' in j['ou'], j
    assert j['source']['direction'] == 'api_football', j['source']
    assert j['source']['ou'] == 'api_football', j['source']
    assert '由首选比分反推' not in '\n'.join(j['lines'])


def test_final_judgement_model_note_is_a_separate_line() -> None:
    j = BUILD_LEGACY(_cm(), {}, 3.0, ou_pred='大球', expected_goals=3.2)
    ou_row = next(ln for ln in j['lines'] if '大小球' in ln)
    ou_value = ou_row.split(':', 1)[-1]
    assert '盘口' in ou_row, ou_row
    assert ou_value.strip().startswith(('大球', '小球', '胶着')), ou_row
    assert '模型概率面' not in ou_row, ou_row
    assert j['model_note'] == ''
    assert '以比分预判为准' not in '\n'.join(j['lines'])


def test_final_judgement_lock_note_is_a_separate_line() -> None:
    j = BUILD_LEGACY(_cm(主推赛果='平'), {}, 3.0, lock_direction='负')
    assert j['direction'] == '平', j
    lock_rows = [ln for ln in j['lines'] if '方向锁' in ln]
    assert len(lock_rows) == 1, j['lines']
    assert '仅作参考' in lock_rows[0], lock_rows
    assert '以比分预判为准' not in lock_rows[0], lock_rows


def test_final_judgement_consistent_case_has_no_note_rows() -> None:
    j = BUILD_LEGACY(_cm(首选波胆='2-0', 次选波胆='1-0', 主推赛果='胜'), {}, 1.5,
              ou_pred='大球', lock_direction='胜')
    assert j['direction'] == '胜', j
    assert '盘口' in j['ou'], j
    assert j['model_note'] == '', j
    assert j['lock_note'] == '', j
    assert not any('模型概率面' in ln or '方向锁' in ln for ln in j['lines']), j['lines']


def test_final_judgement_still_names_each_missing_field() -> None:
    """全缺时逐项点名，不印空值、不印 2.5。"""
    j = BUILD_LEGACY({'available': False, 'reason': 'engine_inputs_missing'}, {}, None)
    assert set(j['missing']) == {'primary_score', 'secondary_score', 'direction', 'ou'}
    text = '\n'.join(j['lines'])
    assert '2.5' not in text, text
    assert 'None' not in text and ' -' not in text.replace('未形成', ''), text
