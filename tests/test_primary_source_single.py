"""主推唯一出处：正文解析不回写、`predicted_result` 由引擎写、第三刀拿到大球赔率。

三条守卫，对应 PR #57 复核时提出的三个实质问题（同一个根：主推/赛果在不同层被
第二次计算或被覆盖）。每一条都钉住「引擎说 A、别的层说 B」时最终落的是 A。

1. `emit_pipeline_deepseek_tg_report` 里原来从模型正文重抽①②比分并写进
   `first_score`/`second_score`，排在 `execute_15to2_matrix` 之后 —— 引擎的 `0-0`
   会被正文里的 `1.18-4.50` / `2026-12-07` 覆盖成 `18-4`（用户日志里的 `①=18-4`）。
   现在正文比分只写进 `extracted_*` 留档，不参与落盘与渲染。

2. `predicted_result` 原来由 `ranked_scores` 的泊松方向 argmax + 方向锁重算，与引擎的
   `主推赛果` 并列。实测反例：引擎 `主推=平`、泊松 `胜 0.71`，报告里同时出现
   「🎯 终极主推赛果: 平」和「赛果方向：胜」。现在只有引擎能写它。

3. `execute_15to2_matrix` 的 `over_odds` 原来取 `odds_1x2_dict.get('Over')`，而全仓
   没有任何地方写那个键，于是第三刀「超低水大球诱盘」在真实链路上永不触发。
   现在由调用方透传；本文件直接给形参传值验证第三刀真的会斩。
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os_env = __import__('os').environ
os_env.setdefault('BLADE_HEADLESS', '1')

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    app = importlib.import_module('app_v84_hermes')
    pipe_mod = importlib.import_module('blade_deepseek_pipeline')

DSA = pipe_mod.DeepSeekAnalyzer
FID = '1328189'


# --------------------------------------------------------------------------- #
# 共用夹具：一条带完整六盘口/31 表的记录 + 真实 emit 入口
# --------------------------------------------------------------------------- #
def _record(*, lam: bool = True, attribution_head: str = '') -> dict[str, Any]:
    """一条能走完阶段2的记录。字段形状照 `tests/test_always_send_policy.py`。

    ## `attribution_head`

    2026-12-09 起候选池**先按只数归因方向收窄、再跑五刀**，而第一刀是「斩杀
    `max_exposure_dir` 那一向的全部比分」。本文的敞口固定为 `home`（那条
    反例用例 `test_predicted_result_comes_from_the_engine_not_from_poisson` 依赖它
    把引擎压到「平」），而原始 `jc_score_odds` 在去水口径下把归因头向算成「胜」
    —— 两者同向，收窄后的池会被第一刀整批斩掉，引擎给不出结论（收成「未形成」），
    端到端断言因此失去可观察对象。

    传 `attribution_head='负'` 时用 #133 的 `devig_fixtures` 在**概率空间**里重算
    竞彩列（市热点名项 = 负向、市短点名项 = 正向），于是归因头向落在「负」、
    与敞口 `home` 不撞车，池能活到五刀之后。**必须传全精度赔率**：取整会破坏
    「边界项两侧概率逐位相等」这条性质，20 个边界项会被划到某一侧。
    """
    jc_scores = {
        '1-0': 16.0, '2-0': 19.0, '2-1': 10.5, '3-0': 28.0, '3-1': 16.5,
        '3-2': 17.5, '4-0': 55.0, '4-1': 33.0, '4-2': 34.0, '5-0': 81.0,
        '5-1': 71.0, '5-2': 89.0, '胜其它': 46.0,
        '0-0': 19.0, '1-1': 8.5, '2-2': 10.0, '3-3': 22.0, '平其它': 73.0,
        '0-1': 13.0, '0-2': 15.0, '0-3': 22.0, '0-4': 38.0, '0-5': 61.0,
        '1-2': 9.5, '1-3': 13.8, '1-4': 25.0, '1-5': 45.0, '2-3': 15.2,
        '2-4': 27.5, '2-5': 53.0, '负其它': 42.0,
    }
    if attribution_head:
        import devig_fixtures

        market = {
            '1-0': 15.0, '2-0': 18.0, '2-1': 10.0, '3-0': 27.0, '3-1': 16.0,
            '3-2': 17.0, '4-0': 54.0, '4-1': 32.0, '4-2': 33.0, '5-0': 80.0,
            '5-1': 70.0, '5-2': 88.0, '胜其它': 47.0,
            '0-0': 18.0, '1-1': 8.0, '2-2': 9.7, '3-3': 21.0, '平其它': 72.0,
            '0-1': 12.8, '0-2': 14.6, '0-3': 21.0, '0-4': 37.0, '0-5': 60.0,
            '1-2': 9.1, '1-3': 13.3, '1-4': 24.0, '1-5': 44.0, '2-3': 14.8,
            '2-4': 26.9, '2-5': 52.0, '负其它': 41.0,
        }
        assert attribution_head == '负', '本夹具只备了「负」这一档的市热/市短点名项'
        built = devig_fixtures.build(
            DSA, list(pipe_mod.JCZQ_ALL_OPTIONS),
            hot=['0-1', '0-2', '1-2', '0-3', '1-3', '2-3'],
            short=['1-0', '2-0', '2-1', '3-1', '3-0'],
            market=market,
        )
        jc_scores = {r['score']: float(r['jc_odds_raw']) for r in built['rows']}
        # 构造完就断言归因头向：口径再变时在这里响亮失败，而不是让端到端断言
        # 红成「引擎没给结论」这种误导形态。
        parts = DSA.split_hot_short(DSA._raw_odds_rows(built))
        attr = DSA.count_attribution(
            DSA.three_way_counts([str(r['score']) for r in parts['hot']]),
            DSA.three_way_counts([str(r['score']) for r in parts['short']]),
        )
        decided = DSA.attribution_direction(attr, [str(r['score']) for r in parts['hot']], None)
        assert decided['direction'] == attribution_head, (
            f'夹具归因头向 {decided["direction"]!r} ≠ 本意 {attribution_head!r}；判据或夹具口径变了'
        )
    rec: dict[str, Any] = {
        'id': FID,
        'okooo_match_id': FID,
        'match': '海登海姆 vs 纽伦堡',
        'cn_name': '海登海姆 vs 纽伦堡',
        'home_team': '海登海姆',
        'away_team': '纽伦堡',
        'no': '周六001',
        'time': '2026-12-07 03:30',
        'match_time': '2026-12-07 03:30',
        'kickoff_time': '03:30',
        'kickoff_source': 'okooo',
        'league': '德甲',
        'status': 'pending',
        'pipeline_scrape_done': True,
        'pipeline_phase': 'stage1',
        'predicted_score': '',
        'second_score': '',
        'predicted_result': '',
        'correct_score_available': True,
        'mobile_market_ready': True,
        'ou_line': 2.5,
        'asian_handicap': -0.5,
        'odds_1x2': {'home': 2.10, 'draw': 3.40, 'away': 3.20},
        'odds_correct_score': {
            '1-0': 15.0, '2-0': 18.0, '2-1': 10.0, '3-0': 27.0, '3-1': 16.0,
            '3-2': 17.0, '4-0': 54.0, '4-1': 32.0, '4-2': 33.0, '5-0': 80.0,
            '5-1': 70.0, '5-2': 88.0, '胜其它': 47.0,
            '0-0': 18.0, '1-1': 8.0, '2-2': 9.7, '3-3': 21.0, '平其它': 72.0,
            '0-1': 12.8, '0-2': 14.6, '0-3': 21.0, '0-4': 37.0, '0-5': 60.0,
            '1-2': 9.1, '1-3': 13.3, '1-4': 24.0, '1-5': 44.0, '2-3': 14.8,
            '2-4': 26.9, '2-5': 52.0, '负其它': 41.0,
        },
        'jc_score_odds': jc_scores,
        'six_market_mobile': {
            'asian_handicap': -0.5,
            'ou_line': 2.5,
            'ou_over': 1.35,
            'ou_under': 3.10,
            'odds_1x2': {'home': 2.10, 'draw': 3.40, 'away': 3.20},
            'jc_handicap': -1,
            'total_goals_odds': {'0': 9.0, '1': 4.2, '2': 3.4, '3': 3.9,
                                 '4': 5.2, '5': 8.0, '6': 13.0, '7+': 20.0},
            'htft_odds': {'胜胜': 3.4},
        },
        'mobile_exchange_pnl': {'available': False, 'reason': 'fixture_absent'},
        'ai_fund_signal': {
            'exposure_direction': 'home', 'exposure_score': '2-0',
            'defense_focus': 'draw', 'fund_concentration': 'medium',
        },
        'ai_handicap_signal': {
            'ah_trajectory': 'neutral', 'ou_trajectory': 'neutral',
            'synergy': False, 'trap_signal': False,
        },
    }
    if lam:
        rec.update({'lam_h': 1.45, 'lam_a': 1.10, 'lambda_home': 1.45, 'lambda_away': 1.10})
    return rec


@pytest.fixture(autouse=True)
def _reset_tg_state():
    app.reset_tg_delivery_state()
    yield
    app.reset_tg_delivery_state()


def _run_emit(monkeypatch, tmp_path: Path, rec: dict[str, Any], model_body: str):
    """跑真实 `emit_pipeline_deepseek_tg_report`，返回 (落盘记录, 打印行, 发送文本)。"""
    history_file = tmp_path / 'match_history.json'
    history_file.write_text(json.dumps({FID: rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(history_file))
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda rec: True)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '-1001234567890')
    monkeypatch.setattr(app, 'TG_PROXIES', None)
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE',
                        {'captured': '-1001234567890', 'printed': ''})
    sent: list[str] = []
    # 发送层直接收文本：`_tg_post` 拿到的是分块后的 payload，正文会被分页器
    # 与 HTML 渲染再切一遍，断言起来噪音太大。
    monkeypatch.setattr(app, 'send_tg',
                        lambda text, parse_mode=None: sent.append(str(text)) or True, raising=False)
    monkeypatch.setattr(app, 'send_judgment_report_tg',
                        lambda text, parse_mode=None: sent.append(str(text)) or True, raising=False)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
    monkeypatch.setattr(pipe_mod, 'deepseek_chat_completion',
                        lambda *a, **k: model_body, raising=False)
    monkeypatch.setattr(pipe_mod, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe_mod, '_LAST_COMPLETION_ERROR', '', raising=False)
    lines: list[str] = []
    real_print = print

    def capture(*args, **kwargs):
        lines.append(' '.join(str(a) for a in args))

    monkeypatch.setattr('builtins.print', capture)
    try:
        app.emit_pipeline_deepseek_tg_report(
            {'id': FID, 'cn_name': rec['match']}, i=0, total=1,
        )
    finally:
        monkeypatch.setattr('builtins.print', real_print)
    saved = json.loads(history_file.read_text(encoding='utf-8'))[FID]
    return saved, lines, '\n'.join(sent)


# --------------------------------------------------------------------------- #
# 1. 正文里的假比分不许覆盖引擎结果
# --------------------------------------------------------------------------- #
#: 一个「引擎给 0-0 / 0-1，而模型正文写了两个会被正则吃成比分的数字」的正文。
#: `1.18-4.50` 会被 `\d+\s*[-:]\s*\d+` 读成 `18-4`，`2026-12-07` 读成 `2026-12`。
POISONED_BODY = (
    '🧠【DeepSeek 数据分析研判报告】\n'
    '本场研判只围绕市短比分与市热比分展开。\n'
    '① 1.18-4.50 ② 2026-12-07\n'
    '结论：焦灼平局。\n'
)


def test_fake_scores_in_model_body_never_reach_the_record(monkeypatch, tmp_path) -> None:
    """引擎给 0-0 / 次选，正文写 `①1.18-4.50 ②2026-12-07` → 落盘仍是引擎那份。"""
    # `attribution_head='负'`：见 `_record` 的同名参数。本文的敞口是 `home`，
    # 而归因方向若也是「胜」，第一刀会把收窄后的池整批斩掉、引擎给不出比分，
    # 「落盘 = 引擎那份」就没有可观察对象。改用「负」头向的 31 表后两者不撞车。
    rec = _record(attribution_head='负')
    # emit 会从 history 重建 bundle（重建路径自己跑引擎），所以「引擎结论」
    # 以**落盘 bundle 里那一份**为准，不以这里手工跑的那份为准。
    saved, _lines, _sent = _run_emit(monkeypatch, tmp_path, rec, POISONED_BODY)
    stored = (saved.get('pipeline_report_bundle') or {}).get('critical_matrix') or {}
    assert stored.get('available') is True, stored.get('reason')
    want_first = stored['首选波胆']
    want_second = stored['次选波胆']
    want_dir = stored['主推赛果']
    # 这条钉的是「正文里的假比分不许改写引擎结论」，不是某个具体比分：
    # 期望值取自引擎自己报的那两个，硬编码会在引擎输入变化时变成假红
    # （第二刀真的开火后次选就从 0-1 变成了 1-1）。
    assert saved['predicted_score'] == want_first, saved.get('predicted_score')
    assert saved['second_score'] == want_second, saved.get('second_score')
    assert saved['first_score'] == want_first
    assert saved['predicted_result'] == want_dir
    assert '18-4' != saved['predicted_score']
    assert '2026-12' not in saved['predicted_score']
    # 留档字段：模型的原文比分若抽得出**合法比分**就记进 extracted_*，供复盘比对。
    #
    # 这一条在 PR #59 合并后**语义变了**，不是放宽而是契约收口：`POISONED_BODY`
    # 里的 `① 1.18-4.50 ② 2026-12-07` 在 PR #59 的清洗（日期 → 百分号 → 小数）
    # 之后**不存在任何合法比分**，于是 `extract_dual_scores_from_judgment_text`
    # 正确地返回空——`18-4` / `2026-12` 这两个脏值从源头就不该被抽出来，
    # 更不该作为「留档」继续存在。旧断言要求 `extracted_first_score == '18-4'`
    # 等于要求把脏值留下来，与 PR #59 的修复目标直接冲突。
    #
    # 现在钉的是：正文里的脏数字**一个都不许**落到任何字段上（决策字段与留档
    # 字段都不行）。留档标记也只在真的抽到合法比分时才写，抽出为空就没有标记——
    # 这是「没东西可留档」的如实结果。
    judge = saved.get('deepseek_judgment') or {}
    for _key in ('extracted_first_score', 'extracted_second_score'):
        _val = str(judge.get(_key) or '')
        assert '18-4' not in _val, (_key, _val)
        assert '2026-12' not in _val, (_key, _val)
    # 抽出为空 → 不留档、不写标记；抽出有值 → 标记必须是「不参与决策」。
    if judge.get('extracted_first_score'):
        assert judge.get('extracted_writes_decision') is False
    # 渲染出来的正文里第一行比分必须是引擎那个。
    if _sent:
        assert '0-0' in _sent


def test_emit_source_no_longer_assigns_first_score_from_text() -> None:
    """源码级：`extract_dual_scores_from_judgment_text` 的结果不许进 first_score。

    判据用正则扫「probe 段里有没有 `first_score =` / `second_score =` 赋值」，而不是
    比对某个具体字面量：后者只能抓住「`first_score = _dual_ex`」这一种写法，
    换成 `first_score = str(_dual_ex.get('first') or '')` 照样漏（实测过）。
    """
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def emit_pipeline_deepseek_tg_report')
    end = source.index('\ndef ', start + 10)
    body = source[start:end]
    assert 'extract_dual_scores_from_judgment_text' in body, '解析函数被整段删掉了？'
    probe = body[body.index('extract_dual_scores_from_judgment_text'):]
    probe = probe[:probe.index('except Exception')]
    offenders = [
        line.strip() for line in probe.splitlines()
        if re.match(r'\s*(first_score|second_score)\s*=', line)
    ]
    assert offenders == [], (
        f'正文解析仍在回写决策字段：{offenders}；应该只写 extracted_*'
    )
    assert 'extracted_writes_decision' in probe


def test_text_extraction_cannot_produce_a_fake_score() -> None:
    """真比分仍抽得出，假比分（小数赔率 / 日期 / 百分比）抽不出。

    用户日志里的 `①=18-4` 有两个成因：正则会吃小数赔率与日期，且结果会**回写**。
    回写已在 `emit_pipeline_deepseek_tg_report` 断开；这里再钉住另一半——
    解析函数本身不许把 `1.18-4.50` / `2026-12-07` 当比分。

    PR #59 已收紧该正则（`_DECIMAL_RE` / `_DATE_RE` / `_THOUSANDS_RE` 预处理 +
    `(?<![\\d.])(\\d{1,2})[-:](\\d{1,2})(?![\\d.])`），本守卫驱动真实函数验证效果，
    不复制正则。
    """
    poisoned = '🧠 body\n① 1.18-4.50 ② 2026-12-07\n百分比 45.50%\n结论：焦灼平局。'
    out = DSA.extract_dual_scores_from_judgment_text(poisoned, None)
    assert out['available'] is False, out
    assert out['first'] == '' and out['second'] == '', out
    # 真比分仍然抽得出来（别把正则收紧成废的函数）。
    ok = DSA.extract_dual_scores_from_judgment_text('①比分 0-1 ②比分 1-2', None)
    assert ok['available'] is True and ok['first'] == '0-1' and ok['second'] == '1-2', ok


# --------------------------------------------------------------------------- #
# 2. `predicted_result` 只能来自引擎的「主推赛果」
# --------------------------------------------------------------------------- #
#: 协调者给的反例输入：泊松方向 `胜 0.71`，而引擎判 `主推=平`。
DIRECTION_REPRO_PROBS = {
    '1-0': 0.16, '2-0': 0.15, '2-1': 0.14, '3-0': 0.10, '3-1': 0.09,
    '1-1': 0.07, '2-2': 0.05, '0-1': 0.05, '0-0': 0.04, '1-2': 0.04,
    '0-2': 0.03, '3-2': 0.03, '4-0': 0.02, '4-1': 0.02, '0-3': 0.01,
}


def _engine_on_repro() -> dict:
    return DSA.run_critical_matrix(
        pack={},
        candidates_15=list(DIRECTION_REPRO_PROBS),
        poisson_probs=dict(DIRECTION_REPRO_PROBS),
        max_exposure_dir='home', hot_score='2-0', defense_focus='draw',
        market_heat_dirs=['home'], market_heat_scores=['2-1', '3-1'],
        market_short_dirs=['draw', 'under'], market_short_scores=['0-0', '1-1'],
        heat_concentration_ratio=0.70, ou_line=2.5, over_odds=1.90,
    )


def test_engine_primary_on_the_counterexample_is_draw() -> None:
    """先把反例钉死：这份输入下引擎确实判 `平 / 0-0 / 1-1`。"""
    out = _engine_on_repro()
    assert out['available'] is True
    assert (out['主推赛果'], out['首选波胆'], out['次选波胆']) == ('平', '0-0', '1-1')


def test_poisson_direction_alone_would_say_home_win() -> None:
    """证明这个反例不是空跑：纯泊松累加的方向是 `胜`（0.71）。"""
    dir_scores = {'胜': 0.0, '平': 0.0, '负': 0.0}
    for score, prob in DIRECTION_REPRO_PROBS.items():
        h, a = (int(x) for x in score.split('-'))
        dir_scores['胜' if h > a else '负' if h < a else '平'] += prob
    total = sum(dir_scores.values())
    normalized = {k: v / total for k, v in dir_scores.items()}
    assert max(normalized, key=normalized.get) == '胜'
    assert normalized['胜'] == pytest.approx(0.71, abs=0.01)


def test_predicted_result_comes_from_the_engine_not_from_poisson() -> None:
    """反例输入下 `predicted_result` 必须是 `平`（引擎），不是 `胜`（泊松）。

    两件事一起钉：
      1. 引擎在这份输入下判 `平`（而纯泊松累加判 `胜`，见上一条）；
      2. `execute_15to2_matrix` **不写** `predicted_result` —— 它只把引擎结果放进
         `anomaly_payload_out['critical_matrix']`，落盘字段由 emit 从引擎取。
         这条是「第二处方向来源」不再存在的直接证据。
    """
    _payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        _fs, _ss, _log = app.execute_15to2_matrix(
            dict(DIRECTION_REPRO_PROBS),
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5,
            lam_h=1.45, lam_a=1.10,
            ai_fund_signal=_record()['ai_fund_signal'],
            ai_handicap_signal=_record()['ai_handicap_signal'],
            anomaly_payload_out=_payload,
        )
    assert _payload['critical_matrix']['主推赛果'] == '平'
    assert 'predicted_result' not in _payload, (
        'execute_15to2_matrix 不该自己写 predicted_result；它只回传引擎结果'
    )


def test_emit_writes_predicted_result_from_the_engine(monkeypatch, tmp_path) -> None:
    """端到端：落盘 `predicted_result` 必须来自引擎，不得是泊松 argmax（胜）。

    **不在测试里预打补丁**：记录里只放 `prob_dict`（泊松方向 = 胜），其余字段让
    `emit` 自己走 `rebuild_pipeline_bundle_from_history` 重建出 bundle 与引擎结果。
    这样 `predicted_result` 的值只可能来自 `execute_15to2_matrix` 里那段
    「引擎主推 → pred_dir_str」的接线；把那段换成泊松 argmax 就会红。

    ## 为什么不再写死 `== '平'`

    2026-12-08 的市短/市热只数归因会把本夹具的引擎方向从「平」改成「负」：
    重建出的 31 表里 29 项落在市短（夹具的竞彩列只比市均高一档），市短在
    「负」多 13 只 → 预判方向=负。那是**引擎给出的新结论**，不是泊松覆盖。
    写死 `'平'` 会把「引擎结论变了」误报成「又被泊松覆盖了」。

    所以这里改钉三条与结论取值无关的不变式：

      1. `predicted_result` 必须等于引擎的 `主推赛果`（唯一出处）；
      2. 它**不得**等于泊松 argmax「胜」（否则就是被泊松顶替了）；
      3. 正文「终极主推赛果」与「赛果方向」必须同向（r16 三格同源）。
    """
    # `attribution_head='负'`：同上一条，避免归因方向与敞口 `home` 撞车。
    # 这条用例的关键判据是「`predicted_result` ≠ 泊松 argmax 胜」，方向取「负」
    # 反而更贴题（负 ≠ 胜）。
    rec = _record(attribution_head='负')
    rec['prob_dict'] = dict(DIRECTION_REPRO_PROBS)
    # 只留一个空的方向字段，确保落盘值必须由本流程算出。
    rec['predicted_result'] = ''
    engine_dir = ''
    _orig = DSA.run_critical_matrix

    def _spy(*args: Any, **kwargs: Any):
        nonlocal engine_dir
        out = _orig(*args, **kwargs)
        engine_dir = str(out.get('主推赛果') or '')
        return out

    monkeypatch.setattr(DSA, 'run_critical_matrix', staticmethod(_spy))
    saved, lines, sent = _run_emit(monkeypatch, tmp_path, rec, POISONED_BODY)
    assert engine_dir, '引擎没有给出主推赛果：这条断言失去依据'
    assert saved['predicted_result'] == engine_dir, (
        f"predicted_result={saved.get('predicted_result')!r} 与引擎主推 "
        f"{engine_dir!r} 不一致：落盘值不是引擎给的"
    )
    assert saved['predicted_result'] != '胜', (
        "predicted_result 等于泊松 argmax（胜）：说明又被泊松方向覆盖了"
    )
    # 报告里「终极主推赛果」与「赛果方向」必须同向。
    text = sent or '\n'.join(lines)
    assert f'终极主推赛果: {engine_dir}' in text, text[:1200]
    other = next(d for d in ('胜', '平', '负') if d != engine_dir)
    for pattern in (f'赛果方向：{other}', f'赛果方向: {other}'):
        assert pattern not in text, (pattern, text[:1200])


def test_predicted_result_is_empty_and_explained_without_an_engine() -> None:
    """没有引擎结果时 `predicted_result` 留空并写原因，不拿泊松方向顶替。"""
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.execute_15to2_matrix(
            dict(DIRECTION_REPRO_PROBS),
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5,
            lam_h=1.45, lam_a=1.10,
            # 不给 A1 15 池以外的任何东西也无所谓——这里刻意让引擎缺 candidates：
            ai_fund_signal={}, ai_handicap_signal={},
            anomaly_payload_out=payload,
        )
    cm = payload.get('critical_matrix') or {}
    if not cm.get('available'):
        assert payload.get('predicted_result_absent_reason')


# --------------------------------------------------------------------------- #
# 3. 第三刀真的拿到大球赔率并斩掉大球
# --------------------------------------------------------------------------- #
def test_stage_three_kills_high_goals_when_over_odds_are_passed() -> None:
    """`ou_line=2.0` + `over_odds=1.35` → 第三刀斩掉所有总进球 ≥2 的比分。

    这是「超低水大球诱盘」那条判据在真实链路上第一次真正成立：
    以前 `over_odds` 恒为 None，`is_over_trap` 永假。

    断言对象是**第三刀自己报的剩余池**（`剩余 N 个: [...]`），不是
    `ctx.candidates_15` —— 后者是引擎的**输入**池，五刀不会就地改它。
    """
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.execute_15to2_matrix(
            {'0-0': 0.10, '1-0': 0.10, '2-0': 0.10, '2-1': 0.10, '3-0': 0.10,
             '1-1': 0.10, '0-1': 0.10, '3-1': 0.10, '2-2': 0.10, '0-2': 0.10},
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.0,
            lam_h=1.45, lam_a=1.10,
            ai_fund_signal={'exposure_direction': 'away', 'exposure_score': '9-9',
                            'defense_focus': 'neutral'},
            ai_handicap_signal={'ah_trajectory': 'neutral', 'ou_trajectory': 'neutral',
                                'trap_signal': False},
            anomaly_payload_out=payload,
            over_odds=1.35,
        )
    cm = payload.get('critical_matrix') or {}
    assert cm.get('available') is True, cm.get('reason')
    stage3 = [ln for ln in cm['五阶绞杀日志'] if '第三刀' in ln]
    assert stage3, cm['五阶绞杀日志']
    assert '大球诱盘=True' in stage3[0]
    # 第三刀之后剩下的比分：每一个总进球都必须 < 2。
    import re as _re
    survivors = _re.findall(r"'(\d+-\d+)'", stage3[0])
    assert survivors, stage3[0]
    assert all(int(s.split('-')[0]) + int(s.split('-')[1]) < 2 for s in survivors), survivors
    assert set(survivors) == {'0-0', '1-0'}, survivors
    # 最终首选/次选也落在这两个里（第四刀不会再引入高球比分）。
    assert cm['首选波胆'] in ('0-0', '1-0')
    assert cm['次选波胆'] in ('0-0', '1-0')


def test_stage_three_stays_disabled_without_over_odds() -> None:
    """不传 `over_odds` 时第三刀如实标「未启用」，不拿 1.90 顶上。"""
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.execute_15to2_matrix(
            {'0-0': 0.10, '2-0': 0.10, '2-1': 0.10},
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.0, lam_h=1.45, lam_a=1.10,
            ai_fund_signal={'exposure_direction': 'away', 'exposure_score': '9-9',
                            'defense_focus': 'neutral'},
            ai_handicap_signal={'ah_trajectory': 'neutral', 'ou_trajectory': 'neutral'},
            anomaly_payload_out=payload,
        )
    cm = payload.get('critical_matrix') or {}
    assert cm.get('disabled_stages', {}).get('第三刀') == ['over_odds']
    stage3 = [ln for ln in cm['五阶绞杀日志'] if '第三刀' in ln]
    assert stage3 and '未启用' in stage3[0], stage3
    assert '2-0' in cm['ctx']['candidates_15'], '未启用第三刀时不该斩掉大球'


def test_execute_15to2_matrix_accepts_over_odds_keyword() -> None:
    """形参存在且默认 None（不是 1.90）。"""
    import inspect
    sig = inspect.signature(app.execute_15to2_matrix)
    assert 'over_odds' in sig.parameters
    assert sig.parameters['over_odds'].default is None


# --------------------------------------------------------------------------- #
# 4. 重建路径也必须把方向锁传给引擎（复核时发现的空闸）
# --------------------------------------------------------------------------- #
def test_rebuild_bundle_passes_the_direction_lock_into_the_engine() -> None:
    """`rebuild_pipeline_bundle_from_history` 要把本场的锁作为引擎入参。

    这条是复核过程中发现的：重建路径原先不传 `direction_lock`，于是操作员
    `/方向 胜|平|负` 在这条路上对引擎完全无效——引擎照自己的五刀出比分，
    只有报告标题写着「已按方向重算」。修法是把它作为 `run_critical_matrix`
    的入参（收窄候选池），不是事后改比分。
    """
    rec = _record()
    rec['direction_lock'] = {
        'locked': True, 'direction': '负', 'scores': ['0-1', '1-2'], 'source': 'operator',
    }
    with contextlib.redirect_stdout(io.StringIO()):
        bundle = app.rebuild_pipeline_bundle_from_history(
            rec, fid=FID, cn_name=rec['match'],
        )
    cm = bundle.get('critical_matrix') or {}
    assert cm.get('available') is True, cm.get('reason')
    assert cm.get('direction_lock_applied') == '负', cm.get('direction_lock_applied')
    # 候选池被收窄到负向：每个候选的胜平负都必须是「负」。
    assert cm['ctx']['candidates_15'], cm['ctx']
    assert all(pipe_mod._score_wdl(s) == '负' for s in cm['ctx']['candidates_15']), \
        cm['ctx']['candidates_15']
    assert bundle['pred_dir_str'] == '负'


def test_rebuild_bundle_without_a_lock_does_not_narrow_the_pool() -> None:
    """没有锁时不许「顺手」收窄：`direction_lock_applied` 为空、池保持原样。"""
    rec = _record()
    with contextlib.redirect_stdout(io.StringIO()):
        bundle = app.rebuild_pipeline_bundle_from_history(
            rec, fid=FID, cn_name=rec['match'],
        )
    cm = bundle.get('critical_matrix') or {}
    assert cm.get('direction_lock_applied') in ('', None)
    assert len(cm['ctx']['candidates_15']) > 2
