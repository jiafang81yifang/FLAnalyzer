"""首选比分不得再反推方向、大小球、次选或结论。"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    rules = importlib.import_module('score_attribution_rules')


def test_primary_draw_does_not_set_direction_or_ou() -> None:
    """首选 0-0、盘口 3.5、识别方向为负：方向保持负，大小球留空。"""
    judgement = pipe.build_final_judgement(
        {
            'final_first_score': '0-0',
            'final_second_score': '1-0',
            'final_direction': '负',
        },
        3.5,
        ou_pred='大球',
        lock_direction='胜',
        prob_wdl_pct={'胜': 49.24, '平': 22.68, '负': 28.08},
    )
    assert judgement['direction'] == '负'
    assert judgement['source']['direction'] == 'recognition'
    assert judgement['direction_basis'] == 'recognition'
    assert judgement['ou'] == ''
    assert judgement['source']['ou'] == ''
    assert judgement['missing_detail']['ou'] == '大小球不由首选比分推出'
    text = '\n'.join(judgement['lines'])
    assert '由首选比分反推' not in text
    assert '以比分预判为准' not in text
    assert '主推方向: 负' in text
    assert '大小球不由首选比分推出' in text
    assert '仅作参考' in judgement['lock_note']
    assert '以比分预判为准' not in judgement['prob_note']


def test_verdict_from_score_refuses() -> None:
    got = pipe.verdict_from_score('0-0', 3.5)
    assert got['available'] is False
    assert got['wdl'] == '' and got['ou'] == ''
    assert got['reason'] == 'not_from_score'
    assert pipe.format_model_reference_note('大球', '小', 3.2, 3.5) == ''


def test_missing_direction_is_not_filled_from_the_score() -> None:
    judgement = pipe.build_final_judgement(
        {'final_first_score': '1-0', 'final_second_score': '2-0'},
        2.5,
    )
    assert judgement['direction'] == ''
    assert '识别未给出主推方向' in judgement['missing_detail']['direction']
    assert '由首选比分反推' not in '\n'.join(judgement['lines'])


def test_wl2_does_not_infer_a_direction_from_the_first_score() -> None:
    out = rules.decide_attribution(
        ['0-2', '1-0'],
        odds_ctx={'probs': {'0-2': 0.9, '1-0': 0.1}},
    )
    assert out['effective_direction'] == ''
    assert out['direction_rule'] == ''
    assert '不由候选比分反推方向' in out['direction_reason']
    assert all(item.get('rule') != 'WL-2' for item in out['rules'])


def test_judgement_source_does_not_call_the_score() -> None:
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    start = source.index('def build_final_judgement(')
    end = source.index('\ndef _format_lock_reference_note(')
    body = source[start:end]
    assert 'verdict_from_score(' not in body
    assert '_score_wdl(' not in body
    assert "source['direction'] = 'recognition'" in body
    assert "detail['ou'] = '大小球不由首选比分推出'" in body
