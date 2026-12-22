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
        'api_football_usage': {
            'used': True, 'reason_code': 'ok', 'reason': '', 'fixture_id': FID,
        },
        'analysis_invalid': False,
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
    '🧠【数据分析研判报告】\n'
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
    # 记录里带一份仲裁结果：阶段1 的比分唯一出处就是它（原引擎结果已删）。
    # 重建路径只读这一份、不重算，所以「落盘 = 记录里那份」才是可观察对象。
    rec['api_football_market'] = {
        'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
        'total_goals': {'0球': 8.00, '2球': 3.20},
    }
    rec['unified_arbitration'] = {
        'final_first_score': '0-0', 'final_second_score': '0-1',
        'final_direction': '平', 'writes_first_score': False,
        'api_football_market': dict(rec['api_football_market']),
    }
    rec['predicted_score'] = '0-0'
    rec['second_score'] = '0-1'
    rec['predicted_result'] = '平'
    saved, _lines, _sent = _run_emit(monkeypatch, tmp_path, rec, POISONED_BODY)
    # 两个比分的唯一出处是统一收敛仲裁（原引擎结果 `critical_matrix` 已删）。
    stored = saved.get('unified_arbitration') or {}
    assert stored, '记录里没有仲裁结果'
    want_first = str(stored.get('final_first_score') or '')
    want_second = str(stored.get('final_second_score') or '')
    want_dir = str(stored.get('final_direction') or '')
    assert want_first, stored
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


def test_engine_primary_on_the_counterexample_is_draw() -> None:
    """先把反例钉死：这份输入下仲裁判平，方向不是泊松累加的主胜。"""
    arb = _run_arbitration()
    assert arb, '仲裁没有给出结果'
    assert str(arb.get('final_direction') or '') == '平', arb.get('arbitration_log')
    assert str(arb.get('final_first_score') or ''), arb.get('final_first_score')
    assert arb.get('final_first_score') == ((arb.get('recognition') or {}).get('funnel') or {}).get('primary_score')
    assert '防误触' not in str(arb.get('arbitration_log') or '')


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


#: 反例赔率形状：**市均把平局定得最便宜**（0-0 / 1-1）。
#: 0-0 竞彩 5.5 不高于市均 6.0，不算抬赔放任，2026-12-13 的虚假平局防线不改写。
#: 这套输入下仲裁判「平 / 0-0」，而纯泊松累加判「胜」——两者可分，
#: 才能证明结论不是来自泊松。
ARB_DRAW_MARKET = {
    '1-0': 15.0, '2-0': 18.0, '2-1': 10.0, '0-0': 6.0, '1-1': 5.5,
    '2-2': 9.7, '0-1': 12.8, '0-2': 14.6,
}
ARB_DRAW_JC = {
    '1-0': 16.0, '2-0': 19.0, '2-1': 10.5, '0-0': 5.5, '1-1': 8.5,
    '2-2': 10.0, '0-1': 13.0, '0-2': 15.0,
}


def _run_arbitration(market=None, jc=None) -> dict[str, Any]:
    """按生产形状跑一次统一收敛仲裁（比分的唯一出处）。"""
    import contextlib as _ctx
    import io as _io

    rows = app.ScoreOddsAnalyzer.frame_from_odds(
        dict(market or ARB_DRAW_MARKET), dict(jc or ARB_DRAW_JC),
    ).to_dict(orient='records')
    ctx = {
        'ou_line': 2.5, 'ah_line': -0.5, 'asian_handicap': -0.5,
        'api_football_market': {
            'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
            'total_goals': {'0球': 8.00, '1球': 4.60, '2球': 3.20, '3球': 4.10},
            'asian_handicap': -0.5,
            'asian_handicap_odds': {'home': 1.92, 'away': 1.96},
            'ou_line': 2.5,
            'ou_over': 1.88,
            'ou_under': 1.96,
        },
        'match_name': '甲 vs 乙', 'home_team': '', 'away_team': '',
    }
    with _ctx.redirect_stdout(_io.StringIO()), _ctx.redirect_stderr(_io.StringIO()):
        return app.run_match_analysis_pipeline(FID, ctx, rows) or {}


def test_predicted_result_comes_from_the_engine_not_from_poisson() -> None:
    """反例输入下结论必须是 `平`（仲裁），不是 `胜`（泊松）。

    两件事一起钉：
      1. **仲裁**在这份输入下判 `平`，而**纯泊松累加**判 `胜`
         （见上一条 `test_poisson_direction_alone_would_say_home_win`）；
      2. `execute_15to2_matrix` **不写** `predicted_result` —— 比分只由仲裁给出、
         方向只由判定块从首选比分反推，所以「第二处方向来源」不存在。
    """
    arb = _run_arbitration()
    assert arb.get('final_direction') == '平', arb.get('arbitration_log')
    assert str(arb.get('final_first_score') or ''), arb.get('final_first_score')
    assert arb.get('final_first_score') == ((arb.get('recognition') or {}).get('funnel') or {}).get('primary_score')

    # 判定块读仲裁已经写下的方向，不从首选比分改写。
    fj = pipe_mod.build_final_judgement(arb, 2.5)
    assert fj['direction'] == '平', fj
    assert fj['direction_basis'] == 'api_football', fj
    assert fj['source']['direction'] == 'api_football', fj['source']
    assert fj['source']['primary_score'] == 'arbitration', fj['source']

    # 矩阵不产出比分、也不写 predicted_result。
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
    assert _fs == '' and _ss == '', (_fs, _ss)
    assert _payload.get('score_source') == 'unified_arbitration'
    assert 'predicted_result' not in _payload, (
        'execute_15to2_matrix 不该自己写 predicted_result；比分出自统一收敛仲裁'
    )


def test_emit_writes_predicted_result_from_the_engine(monkeypatch, tmp_path) -> None:
    """端到端：落盘 `predicted_result` 必须来自仲裁那一对，不得是泊松 argmax（胜）。

    三条与结论取值无关的不变式（原样保留）：

      1. `predicted_result` 必须等于「首选比分推出的方向」（唯一出处）；
      2. 它**不得**等于泊松 argmax「胜」（否则就是被泊松顶替了）；
      3. 正文里的方向与落盘方向同向（三格同源）。

    引擎删除后，判据 1 的对照物从 `主推赛果` 换成判定块 `direction`。
    """
    rec = _record(attribution_head='负')
    rec['prob_dict'] = dict(DIRECTION_REPRO_PROBS)
    rec['predicted_result'] = ''
    rec['unified_arbitration'] = {
        'final_first_score': '0-0', 'final_second_score': '1-1',
        'final_direction': '平', 'writes_first_score': False,
        'api_football_market': {
            'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
            'total_goals': {'0球': 8.00, '2球': 3.20},
        },
    }
    rec['api_football_market'] = dict(rec['unified_arbitration']['api_football_market'])
    rec['predicted_score'] = '0-0'
    rec['second_score'] = '1-1'
    saved, lines, sent = _run_emit(monkeypatch, tmp_path, rec, POISONED_BODY)

    want_dir = pipe_mod.build_final_judgement(
        rec['unified_arbitration'], rec.get('ou_line'),
    )['direction']
    assert want_dir, '判定块没有给出方向：这条断言失去依据'
    assert saved['predicted_result'] == want_dir, (
        f"predicted_result={saved.get('predicted_result')!r} 与判定块方向 "
        f"{want_dir!r} 不一致：落盘值不是仲裁给的"
    )
    assert saved['predicted_result'] != '胜', (
        'predicted_result 等于泊松 argmax（胜）：说明又被泊松方向覆盖了'
    )
    text = sent or '\n'.join(lines)
    assert f'胜平负：{want_dir}' in text, text[:1200]


def test_predicted_result_is_empty_and_explained_without_an_engine() -> None:
    """没有仲裁结果时判定块不编方向，逐项点名缺什么。"""
    fj = pipe_mod.build_final_judgement({}, 2.5)
    assert fj['direction'] == '', fj
    assert 'direction' in fj['missing'], fj
    assert fj['missing_detail']['direction'], fj

    # 矩阵任何情况下都不写 `predicted_result`（它连比分都不产出）。
    payload: dict[str, Any] = {}
    with contextlib.redirect_stdout(io.StringIO()):
        app.execute_15to2_matrix(
            dict(DIRECTION_REPRO_PROBS),
            {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
            -0.5, 2.5,
            lam_h=1.45, lam_a=1.10,
            ai_fund_signal={}, ai_handicap_signal={},
            anomaly_payload_out=payload,
        )
    assert 'predicted_result' not in payload, payload.get('predicted_result')
    assert 'predicted_result_absent_reason' not in payload


# --------------------------------------------------------------------------- #
# 3. 大球赔率（`over_odds`）不得影响比分对
#
# 原用例断言「第三刀拿到 over_odds 就斩掉大球」。第三刀随引擎删除，
# 但**同样的风险仍在**：`over_odds` 这个入参若还能改变比分，就等于存在
# 第二条产出路径。所以判据改为「给不给 over_odds，比分与方向都不变」——
# 这是「比分只有一个出处（仲裁）」的直接体现。
# --------------------------------------------------------------------------- #
def test_stage_three_kills_high_goals_when_over_odds_are_passed() -> None:
    """传了 `over_odds` 也**不能**改变比分：比分只由仲裁给出。"""
    def _run(**kw):
        payload: dict[str, Any] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            fs, ss, _log = app.execute_15to2_matrix(
                {'0-0': 0.10, '1-0': 0.10, '2-0': 0.10, '2-1': 0.10, '3-0': 0.10,
                 '1-1': 0.10, '0-1': 0.10, '3-1': 0.10, '2-2': 0.10, '0-2': 0.10},
                {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
                -0.5, 2.0,
                lam_h=1.45, lam_a=1.10,
                ai_fund_signal={'exposure_direction': 'away', 'exposure_score': '9-9',
                                'defense_focus': 'neutral'},
                ai_handicap_signal={'ah_trajectory': 'neutral',
                                    'ou_trajectory': 'neutral', 'trap_signal': False},
                anomaly_payload_out=payload,
                **kw,
            )
        return (fs, ss), payload

    with_odds, pay_yes = _run(over_odds=1.35)
    without_odds, pay_no = _run()
    # 两种输入下矩阵都不产出比分（=不存在第二套产出路径）。
    assert with_odds == without_odds == ('', '')
    assert pay_yes.get('score_source') == pay_no.get('score_source') == 'unified_arbitration'
    # 也都不写 predicted_result / 不产生引擎结果。
    for _p in (pay_yes, pay_no):
        assert 'predicted_result' not in _p
        assert 'critical_matrix' not in _p


def test_stage_three_stays_disabled_without_over_odds() -> None:
    """缺 `over_odds` 时不许编一个默认赔率把「大球诱盘」判定打开。

    第三刀删除后，这条的**实质**变成：`over_odds` 缺省（`None`）与显式给值
    必须产生完全相同的比分对——缺赔既不改变结论，也不触发任何额外分支。
    """
    def _run(**kw):
        payload: dict[str, Any] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            fs, ss, _log = app.execute_15to2_matrix(
                {'0-0': 0.10, '2-0': 0.10, '2-1': 0.10},
                {'Home': 2.1, 'Draw': 3.4, 'Away': 3.2},
                -0.5, 2.0, lam_h=1.45, lam_a=1.10,
                ai_fund_signal={'exposure_direction': 'away',
                                'exposure_score': '9-9', 'defense_focus': 'neutral'},
                ai_handicap_signal={'ah_trajectory': 'neutral',
                                    'ou_trajectory': 'neutral'},
                anomaly_payload_out=payload,
                **kw,
            )
        return (fs, ss), payload

    (fs_missing, ss_missing), pay_missing = _run()
    (fs_given, ss_given), pay_given = _run(over_odds=1.90)
    assert (fs_missing, ss_missing) == (fs_given, ss_given) == ('', '')
    # 缺赔不产生「未启用」之类的引擎字段，也不产生任何比分。
    for _p in (pay_missing, pay_given):
        assert 'critical_matrix' not in _p
        assert _p.get('score_source') == 'unified_arbitration'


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
    """重建路径**不重算比分**：它只把记录里仲裁结论原样透出。

    原用例钉的是「把 direction_lock 作为 run_critical_matrix 的入参」，那条链随
    引擎删除而不存在。现在同一条意图由两件事保证：比分只有一个出处（记录里的
    仲裁结果），重建不做第二次挑选；方向锁则作为判定块的参考素材流入
    `final_judgement`，与比分不一致时如实披露（不静默改方向）。
    """
    rec = _record()
    rec['api_football_market'] = {
        'match_winner': {'Home': 3.80, 'Draw': 3.40, 'Away': 1.85},
        'total_goals': {'1球': 4.10, '2球': 3.20},
    }
    rec['unified_arbitration'] = {
        'final_first_score': '0-1', 'final_second_score': '1-2',
        'final_direction': '负', 'writes_first_score': False,
        'api_football_market': dict(rec['api_football_market']),
    }
    rec['predicted_score'] = '0-1'
    rec['second_score'] = '1-2'
    rec['predicted_result'] = '负'
    rec['direction_lock'] = {
        'locked': True, 'direction': '负', 'scores': ['0-1', '1-2'], 'source': 'operator',
    }
    with contextlib.redirect_stdout(io.StringIO()):
        bundle = app.rebuild_pipeline_bundle_from_history(
            rec, fid=FID, cn_name=rec['match'],
        )
    # 比分原样透出，没有被重算成别的。
    assert bundle['first_score'] == '0-1', bundle['first_score']
    assert bundle['second_score'] == '1-2', bundle['second_score']
    assert bundle['pred_dir_str'] == '负', bundle['pred_dir_str']
    # 锁作为判定块的参考素材流入；方向由比分推出（负），与锁一致 → 无 lock_note。
    fj = bundle.get('final_judgement') or {}
    assert fj.get('direction') == '负', fj
    assert not str(fj.get('lock_note') or '').strip(), fj.get('lock_note')


def test_rebuild_bundle_without_a_lock_does_not_narrow_the_pool() -> None:
    """没有锁时判定块照常成型，且不出现任何「方向锁」措辞。"""
    rec = _record()
    rec['api_football_market'] = {
        'match_winner': {'Home': 1.70, 'Draw': 3.60, 'Away': 4.80},
        'total_goals': {'1球': 4.10, '2球': 3.20},
    }
    rec['unified_arbitration'] = {
        'final_first_score': '1-0', 'final_second_score': '2-1',
        'final_direction': '胜', 'writes_first_score': False,
        'api_football_market': dict(rec['api_football_market']),
    }
    rec['predicted_score'] = '1-0'
    rec['second_score'] = '2-1'
    with contextlib.redirect_stdout(io.StringIO()):
        bundle = app.rebuild_pipeline_bundle_from_history(
            rec, fid=FID, cn_name=rec['match'],
        )
    fj = bundle.get('final_judgement') or {}
    assert fj.get('primary_score') == '1-0', fj
    assert fj.get('direction') == '胜', fj
    text = '\n'.join(fj.get('lines') or [])
    assert '方向锁' not in text, text
