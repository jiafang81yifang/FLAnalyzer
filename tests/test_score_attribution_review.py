"""复盘出口（`post_match_review` / 学习报告事实包）的双口径守卫。

`tests/test_score_attribution.py` 钉的是判定函数与学习正文；这里钉的是**复盘
出口**：`_review_match_facts` 的事实包、`post_match_review` 的本地统计段、
`daily_result_learning_report` 的双口径段。

口径（用户 2026-12-04）：

  * 市短 / 市热两个**独立分母**，缺赔与无 31 全表的场次单列、不进分母；
  * 逐场必须写出「实际比分 → 市短/市热/边界/缺赔」以及首选/次选各自的归属；
  * 实际比分落在市短时，`市热全列` 那一侧写**未含此比分**，不得写未中。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe.DeepSeekAnalyzer

HOT = ['3-2', '1-1', '2-2', '0-2', '0-3', '1-2', '1-3', '0-4', '1-4', '2-3', '负其它']
SHORT = ['1-0', '2-0', '2-1', '3-0', '3-1', '4-0', '4-1', '4-2', '胜其它', '0-0', '3-3', '平其它', '0-1', '2-4']
EDGE = ['5-0', '5-1', '5-2', '0-5', '1-5', '2-5']
MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07,
    '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}


def _pack(*, drop: tuple[str, ...] = ()) -> dict:
    """31 全表：HOT 项市热、SHORT 项市短、EDGE 恰好落边界（去水口径）。

    市热 = 市均去水概率高于竞彩 ⟺ 市均赔率更低。逐项乘系数在去水口径下
    凑不出精确边界，故走 `devig_fixtures`（推导见那个模块）。
    `drop` 让指定项缺赔（市均与竞彩两侧都不给）。
    """
    import devig_fixtures

    market = {k: v for k, v in MARKET.items() if k not in drop}
    hot = [s for s in HOT if s not in drop]
    short = [s for s in SHORT if s not in drop]
    options = list(market)
    edge = [o for o in options if o not in set(hot) | set(short)]
    return devig_fixtures.build(
        DSA, options, hot=hot, short=short, edge=edge, market=market)


def _review_body(history: dict) -> str:
    """驱动真实 `post_match_review`，返回它推出去的全部正文。"""
    sent: list[str] = []
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'send_tg',
                           side_effect=lambda t, *a, **k: sent.append(str(t))), \
         mock.patch.object(app, '_ds_flash_takeover', return_value=''), \
         mock.patch.object(app, '_review_match_facts', return_value='facts'), \
         mock.patch.object(app, 'save_hit_history', lambda *a, **k: None), \
         mock.patch.object(app, 'save_brain_rules', lambda *a, **k: None), \
         contextlib.redirect_stdout(io.StringIO()), \
         contextlib.redirect_stderr(io.StringIO()):
        app.post_match_review()
    return '\n'.join(sent)


def _today() -> str:
    import datetime
    return datetime.datetime.now().strftime('%Y-%m-%d')


# --------------------------------------------------------------------------- #
# 1. 复盘事实包：逐场给出实际比分归属 + 首选/次选各自归属
# --------------------------------------------------------------------------- #
def test_review_facts_carry_both_sides_and_the_pair_attribution() -> None:
    info = {
        'match': '甲队 vs 乙队',
        'actual_score': '0-0',
        'predicted_score': '1-2',
        'second_score': '0-1',
        'theo_mkt_31_pack': _pack(),
        'hot_top8_result': {'available': True, 'in_hot8': False, 'rank': 0},
    }
    facts = app._review_match_facts(info)
    assert '比分归因：实际比分 0-0 出自市短' in facts, facts
    assert '市均高于竞彩' not in facts, facts
    assert '首选 1-2 属市热' in facts, facts
    assert '口径矛盾' not in facts and '分组标' not in facts, facts
    assert '次选 0-1 属市短' in facts, facts
    # 市热一侧写「未含此比分」，不写「未中」。
    assert '市热全列: 未含此比分' in facts, facts
    assert '市热全列: 未中' not in facts, facts
    assert '未命中' not in facts, facts


def test_review_facts_report_unknown_source_without_calling_it_a_miss() -> None:
    """缺赔：事实包写「无法归因」，不写未命中。"""
    info = {
        'match': '甲队 vs 乙队', 'actual_score': '3-3',
        'predicted_score': '1-1', 'second_score': '0-0',
        'theo_mkt_31_pack': _pack(drop=('3-3',)),
    }
    facts = app._review_match_facts(info)
    assert '无法归因' in facts, facts
    assert '未命中' not in facts, facts


# --------------------------------------------------------------------------- #
# 2. 复盘统计段：两个分母 + 逐场归属
# --------------------------------------------------------------------------- #
def _five_matches() -> dict:
    today = _today()
    pack = _pack(drop=('3-3',))
    neither_pack = {**_pack(), 'hot_scores': ['1-1'], 'short_scores': ['0-0']}
    # 市热全列（市均最低前 8）：不含 0-0 / 0-1 / 1-1 / 2-2 / 3-3 任何一个实际比分，
    # 这样每场都会走到「市热全列未含此比分」那一支——正是要钉的措辞。
    heat = {'score_market_heat': {'ranking': [
        {'score': '1-0', 'odds': 6.5}, {'score': '2-1', 'odds': 7.0},
        {'score': '2-0', 'odds': 8.0}, {'score': '3-0', 'odds': 9.0},
        {'score': '3-1', 'odds': 10.0}, {'score': '4-0', 'odds': 11.0},
        {'score': '胜其它', 'odds': 12.0}, {'score': '4-1', 'odds': 13.0},
    ]}}

    def rec(match, actual, first, second, pack_):
        return {
            'status': 'completed', 'match': match, 'time': f'{today} 20:00',
            'predicted_score': first, 'second_score': second, 'actual_score': actual,
            'big_small': '大', 'top15_scores': [(first, {'prob': 0.2}), (second, {'prob': 0.1})],
            'theo_mkt_31_pack': pack_, **heat,
        }
    return {
        's1': rec('S1', '0-0', '1-2', '0-0', _pack()),
        's2': rec('S2', '0-1', '0-1', '1-2', _pack()),
        'h1': rec('H1', '1-1', '2-1', '1-1', _pack()),
        'm1': rec('M1', '3-3', '1-1', '0-0', pack),
        'n1': rec('N1', '2-2', '1-1', '0-0', neither_pack),
    }


def test_battle_review_summary_has_two_denominators() -> None:
    body = _review_body(_five_matches())
    assert '【去水概率差口径 · 实际比分阵营统计】' in body, body
    assert '落在市热: 2/4 (50.00%)' in body, body
    assert '落在市短: 2/4 (50.00%)' in body, body
    assert '落在中性: 0/4 (0.00%)' in body, body
    assert '剔除/缺赛果 1 场，不计入阵营分母' in body, body
    assert '市短命中率' not in body and '市热命中率' not in body


def test_battle_review_lists_every_match_with_its_side() -> None:
    body = _review_body(_five_matches())
    assert 'S1｜实际 0-0 → 市短' in body, body
    assert 'H1｜实际 1-1 → 市热' in body, body
    assert 'M1｜实际 3-3 → 已剔除/未入池（缺赔）' in body, body
    assert 'N1｜实际 2-2 → 市热' in body, body
    start = body.index('【去水概率差口径 · 实际比分阵营统计】')
    camp = body[start:body.find('——', start)]
    assert '首选' not in camp and '次选' not in camp, camp
    assert '口径矛盾' not in camp and '分组标' not in camp, camp
    assert 'missing_odds' not in camp


def test_battle_review_never_says_a_short_hit_was_missed_on_the_short_side() -> None:
    """实际比分落在市短的场次里，`市热全列` 那一侧不得单独写成「未中」。"""
    body = _review_body(_five_matches())
    assert '市热全列未中' not in body, body
    assert '市热全列未含此比分' in body, body


def test_battle_review_does_not_put_missing_odds_into_either_denominator() -> None:
    """把缺赔那场塞进分母，两个分母的数字就会变成 3/3 与 2/2——断言它没有。"""
    body = _review_body(_five_matches())
    assert '市短命中率: 3/3' not in body, body
    assert '市热命中率: 2/2' not in body, body


# --------------------------------------------------------------------------- #
# 3. 学习报告的双口径段
# --------------------------------------------------------------------------- #
def test_daily_learning_report_has_the_two_denominator_block() -> None:
    """`daily_result_learning_report` 的第二步统计必须带双口径四行。"""
    import datetime
    yesterday = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    pack = _pack(drop=('3-3',))
    history = {
        's1': {'status': 'completed', 'match': 'S1', 'time': f'{yesterday} 20:00',
               'actual_score': '0-0', 'predicted_score': '1-2', 'second_score': '0-0',
               'theo_mkt_31_pack': _pack()},
        'm1': {'status': 'completed', 'match': 'M1', 'time': f'{yesterday} 20:00',
               'actual_score': '3-3', 'predicted_score': '1-1', 'second_score': '0-0',
               'theo_mkt_31_pack': pack},
    }
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'os') as fake_os, \
         contextlib.redirect_stdout(io.StringIO()), \
         contextlib.redirect_stderr(io.StringIO()):
        fake_os.path.exists.return_value = True
        text = app.daily_result_learning_report()
    assert '【去水概率差口径 · 实际比分阵营统计】' in text, text
    assert '落在市短:' in text, text
    assert '不计入阵营分母' in text, text
    assert '综合命中率' in text
    for line in text.splitlines():
        if line.strip().startswith('落在市热') or '实际比分阵营统计' in line or line.strip().startswith('有效完赛'):
            assert '命中率' not in line, line
