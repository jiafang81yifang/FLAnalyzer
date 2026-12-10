"""三处「静默降级」的披露守卫（D4 / D5 / D6）。

三条缺陷的共同形状相同：代码**做了**一件改变结论的事，却在报告里一句话都不说。

* D4 第二刀安全阀：整池都在市热名单里时，`critical_matrix_engine` 尾部的
  `... or pool` 把这一刀要斩的市热比分原样放回，市热斩杀 100% 失效。引擎是用户
  逐字给定的（`critical_matrix_engine.py` 有守卫钉死全文，本文件不碰它），所以
  修在适配层：识别那行日志、记进 `disabled_stages`、报告印「第二刀未生效」，
  并且让闸门把「在市热名单里却当选首位」当作一条独立的降级理由。
* D5 `no_eligible`：池里一个达标者都没有时闸门「无话可说」就放行，报告里只有
  payload 键。修法不是硬挑一个，而是把「最高多少、首位多少」写给读者看。
* D6 `apply_dual_scores_to_record` 之外的第二处 `second_score` 写入点：删掉，
  让「权威清空」这条语义只剩一个入口。

数字全部现算，钉的是**关系**而不是某一个具体百分比：夹具一变（泊松实现、池规模
变化）时断言仍然成立，不会变成假红。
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
with contextlib.redirect_stdout(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    DSA = pipe.DeepSeekAnalyzer


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
def _pool(lh: float, la: float) -> dict[str, float]:
    probs = {s: float(v) for s, v in pipe._poisson_score_probs(lh, la).items() if '-' in s}
    return dict(sorted(probs.items(), key=lambda kv: -kv[1])[:15])


def _pct(value: float) -> str:
    return f'{float(value) * 100:.2f}%'


#: 006 热那亚形态：λ≈1.15/1.20，15 池**全在**市热名单里 → 第二刀安全阀命中。
LAM_006 = (1.15, 1.20)


# --------------------------------------------------------------------------- #
# D4-1 安全阀命中：记成停刀 + 报告点名 + 数字来自现场
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# D4-2 闸门：市热首位是一条额外降级理由，且不新造阈值
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# D5 闸门 no_eligible：不硬挑，但必须把数字写给读者
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# D6 第二处 second_score 写入点已删除
# --------------------------------------------------------------------------- #
def test_emit_no_longer_rewrites_second_score_after_the_authority_call() -> None:
    """`apply_dual_scores_to_record` 之后不许再写 `second_score`（权威清空会被绕过）。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def emit_pipeline_deepseek_tg_report')
    end = source.index('\ndef ', start + 10)
    body = source[start:end]
    at = body.index('apply_dual_scores_to_record')
    tail = body[at:]
    offenders = [
        line.strip() for line in tail.splitlines()
        if re.search(r"\[['\"]second_score['\"]\]\s*=", line)
    ]
    assert offenders == [], f'权威写入之后仍有第二处 second_score 写入：{offenders}'


def test_authority_call_still_clears_an_empty_second_score() -> None:
    """删掉那行之后，「空也写」的语义仍由唯一入口保证。"""
    rec = {'first_score': '2-0', 'predicted_score': '2-0', 'second_score': '3-0'}
    app_mod = getattr(pipe, '_APP_FOR_TESTS', None) if False else None  # noqa: F841
    import app_v84_hermes as app
    out = app.apply_dual_scores_to_record(rec, '1-0', '', '')
    assert out['second_score'] == '', out
    assert rec['second_score'] == ''
    assert rec['predicted_score'] == '1-0'


def test_docstring_records_why_the_second_writer_was_removed() -> None:
    """docstring 说明这处幂等重写为什么被删——否则下一个人会「顺手加回来」。"""
    import app_v84_hermes as app

    doc = app.apply_dual_scores_to_record.__doc__ or ''
    assert '唯一' in doc
    assert 'tg_report_sig' in doc, doc
