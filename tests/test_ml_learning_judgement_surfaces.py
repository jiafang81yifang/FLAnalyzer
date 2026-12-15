"""学习研判在**报告出口**的落地：两条口径同时出现，逐场归属分列两格。

`tests/test_ml_learning_judgement.py` 钉的是机器学习模块里的纯函数读数；这里钉
四个真实出口——复盘统计段（`post_match_review`）、学习报告
（`daily_result_learning_report`）、单场事实包（`_review_match_facts`）与本场
机器学习正文（`learn_completed_match` 推出去的那条）——都必须：

  * 同时带「市热全列命中率（market_heat_column_hit）」与
    「比分归因命中率（score_attribution_hit）」两条口径，各自带自己的
    `(分子/分母=百分比)`；
  * 逐场把第一候选与第二候选的归属**分开写**，不许只写一个方向；
  * 缺源场次只写原因码，不写成未中。

所有出口都只在本地拼正文，不联网、不调模型（flash 一律 stub 成空串）。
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
    ml = importlib.import_module('blade_ml_engine')

DSA = pipe.DeepSeekAnalyzer

MARKET: dict[str, float] = {
    '1-0': 14.55, '2-0': 18.30, '2-1': 10.11, '3-0': 27.18, '3-1': 16.45,
    '4-0': 54.23, '4-1': 32.46, '4-2': 33.36, '胜其它': 47.10,
    '0-0': 18.05, '3-3': 21.58, '平其它': 72.49, '0-1': 12.84, '2-4': 26.95,
    '3-2': 16.82, '1-1': 8.05, '2-2': 9.79, '0-2': 14.62, '0-3': 21.06,
    '1-2': 9.10, '1-3': 13.30, '0-4': 37.63, '1-4': 24.29, '2-3': 14.86,
    '负其它': 41.07,
    '5-0': 80.0, '5-1': 70.0, '5-2': 88.0, '0-5': 60.0, '1-5': 44.0, '2-5': 52.0,
}


def _pack(hot=(), short=()) -> dict:
    """按「哪些项市热 / 哪些项市短」精确构造 31 全表（去水口径）。

    市热 = 市均去水概率高于竞彩 ⟺ 市均赔率更低；其余项精确落边界。
    逐项乘系数在去水口径下凑不出精确边界，故走 `devig_fixtures`（推导见那个模块）。
    """
    import devig_fixtures

    hot, short = list(hot), list(short)
    options = list(MARKET)
    edge = [o for o in options if o not in set(hot) | set(short)]
    return devig_fixtures.build(
        DSA, options, hot=hot, short=short, edge=edge, market=MARKET)


def _today() -> str:
    import datetime

    return datetime.datetime.now().strftime('%Y-%m-%d')


def _golden_history() -> dict:
    """研判原文【1b】5 场，时间设为今天（复盘按今日筛场次）。"""
    today = _today()
    rows = [
        ('m1', '周一001 威尼斯 对 萨索洛', '2-1', '0-0', '1-0',
         _pack(['2-1', '0-0', '1-0', '1-1', '2-2'], ['3-1', '3-0', '0-1', '1-2'])),
        ('m2', '周一002 佛罗伦萨 对 卡利亚里', '3-1', '1-1', '0-0',
         _pack(['3-1', '1-1', '2-1'], ['0-0', '1-0', '0-1'])),
        ('m3', '周一003 罗德兹 对 兰斯', '0-1', '0-0', '0-1',
         _pack(['0-1', '1-1', '2-1'], ['0-0', '1-0', '2-0'])),
        ('m4', '周一004 塞维利亚 对 马拉加', '6-1', '0-0', '0-1',
         _pack(['0-0', '1-1'], ['0-1', '1-0'])),
        ('m5', '周一005 艾华卡 对 摩雷伦斯', '4-2', '0-0', '0-2',
         _pack(['1-1', '2-2'], ['4-2', '0-0', '0-2', '1-0'])),
    ]
    out = {}
    for key, name, actual, first, second, pack in rows:
        out[key] = {
            'status': 'completed', 'match': name, 'time': f'{today} 20:00',
            'actual_score': actual, 'predicted_score': first, 'second_score': second,
            'theo_mkt_31_pack': pack,
            'top15_scores': [(first, {'prob': 0.2}), (second, {'prob': 0.1})],
            'big_small': '大', 'predicted_result': '胜',
        }
    return out


def _review_body(history: dict) -> str:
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


# --------------------------------------------------------------------------- #
# 1. 复盘统计段：两条口径 + 逐场两格
# --------------------------------------------------------------------------- #
def test_battle_review_carries_both_calibers_at_once() -> None:
    body = _review_body(_golden_history())
    assert '【学习研判·双口径】' in body, body[-4000:]
    assert '全列命中：3/4=75.00%' in body, body[-4000:]
    assert '比分归因：市热 1/3=33.33%｜市短 0/1=0.00%' in body, body[-4000:]
    assert '项数兑现：' in body, body[-4000:]


def test_battle_review_writes_each_pick_separately() -> None:
    body = _review_body(_golden_history())
    assert '第一候选 0-0 归属市短（第一候选归属）' in body, body[-4000:]
    assert '第二候选 0-1 归属市热（第二候选归属）' in body, body[-4000:]
    # 003 的首选在市短、次选在市热：两个分组必须同时出现，不许只留一个，
    # 也不许把其中一格改写成矛盾。
    line = next(ln for ln in body.splitlines()
                if '周一003' in ln and '第一候选归属' in ln)
    assert '归属市短' in line and '归属市热' in line, line
    assert '矛盾' not in line and '分组标' not in line, line
    assert '市均高于竞彩' not in line, line


def test_battle_review_names_the_missing_source_without_calling_it_a_miss() -> None:
    body = _review_body(_golden_history())
    line = next(ln for ln in body.splitlines()
                if '周一004' in ln and '第一候选归属' in ln)
    assert '不在三十一项' in line, line
    assert 'missing_boundary_odds' not in line, line
    assert '缺赔' not in line and '抓取失败' not in line, line
    assert '未中实际比分' not in line, line


# --------------------------------------------------------------------------- #
# 2. 学习报告：同一段也要有
# --------------------------------------------------------------------------- #
def test_daily_learning_report_carries_the_two_calibers() -> None:
    import datetime

    yesterday = (datetime.datetime.now() - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    history = _golden_history()
    for rec in history.values():
        rec['time'] = f'{yesterday} 20:00'
    with mock.patch.object(app, 'load_json', return_value=history), \
         mock.patch.object(app, 'os') as fake_os, \
         contextlib.redirect_stdout(io.StringIO()), \
         contextlib.redirect_stderr(io.StringIO()):
        fake_os.path.exists.return_value = True
        text = app.daily_result_learning_report()
    assert '【学习研判·双口径】' in text, text[-4000:]
    assert '全列命中：3/4=75.00%' in text, text[-4000:]
    assert '比分归因：市热 1/3=33.33%｜市短 0/1=0.00%' in text, text[-4000:]
    assert '第一候选归属' in text and '第二候选归属' in text, text[-4000:]
    assert 'pick[0].pool' not in text and 'gradient_boosting' not in text, text[-4000:]


# --------------------------------------------------------------------------- #
# 3. 单场事实包：两个候选归属分列 + 两条口径
# --------------------------------------------------------------------------- #
def test_review_match_facts_carries_both_picks_and_both_calibers() -> None:
    rec = _golden_history()['m3']
    facts = app._review_match_facts(rec)
    assert '第一候选归属=市短（0-0）' in facts, facts
    assert '第二候选归属=市热（0-1）' in facts, facts
    assert '口径矛盾' not in facts and '分组标' not in facts, facts
    assert '全列命中：' in facts, facts
    assert '比分归因：' in facts, facts


# --------------------------------------------------------------------------- #
# 4. 本场机器学习正文：同样两条口径 + 两格归属
# --------------------------------------------------------------------------- #
def test_per_match_learning_body_carries_the_learning_judgement(monkeypatch, tmp_path) -> None:
    sent: list[str] = []
    monkeypatch.setattr(app, 'HISTORY_FILE', str(tmp_path / 'match_history.json'))
    monkeypatch.setattr(app, 'send_tg',
                        lambda text, *a, **k: sent.append(str(text)) or True)
    rec = dict(_golden_history()['m2'])
    rec['fixture_id'] = 'fx-m2'
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        app.learn_completed_match('fx-m2', rec, notify=True)
    body = '\n'.join(sent)
    assert '【本场机器学习】' in body, body
    assert '全列命中：' in body, body
    assert '比分归因：' in body, body
    assert '第一候选归属' in body and '第二候选归属' in body, body
    assert '口径矛盾' not in body and '分组标' not in body, body
    assert '第二候选归属=市短' in body, body
    assert 'pick[0].pool' not in body, body


def test_learning_judgement_keeps_direction_lock_untouched() -> None:
    """只做读数：学习研判不改方向锁、不改首选/次选。"""
    rec = dict(_golden_history()['m1'])
    rec['direction_lock'] = {'locked': True, 'direction': '胜', 'scores': ['2-1']}
    snapshot = (rec['predicted_score'], rec['second_score'],
                rec['direction_lock']['direction'], tuple(rec['direction_lock']['scores']))
    ml.build_learning_judgement([rec])
    ml.format_learning_judgement_lines([rec])
    assert (rec['predicted_score'], rec['second_score'],
            rec['direction_lock']['direction'], tuple(rec['direction_lock']['scores'])) == snapshot
