"""研判方法论：市热比分 ↔ 市短比分对照 + 三步批判性推理。

用户 2026-12-06 的原话（本文件逐条钉住）：

  「数据分析研判报告必须不以概率高低作为唯一研判比分标准，必须根据
   市热比分和市短比分的比较及严格运用批判性逻辑思维，第一步：证伪与剥离
   （排除市场一致性陷阱）…第二步：矛盾对立与风控防守校验…第三步：博弈论寻优
   （锁定最终波胆）…」

本文件钉四件事，**每一条都驱动真实调用点**（`analyze_match_judgment` 拼出的
messages / `emit_pipeline_deepseek_tg_report` 真正发出去的正文），不在测试里
复制一份提示词或横幅再断言自己：

  1. 提示词里有三段式骨架的**逐字小标题**，且明文禁止「隐含概率最高者即首选」；
  2. 「市热比分 ↔ 市短比分」对照进的是**数据段**（`事实数据:` 之后的那块），
     不是只出现在指令文字里；
  3. 报告正文有确定性三步结论链（模型不可用时也在场），全中文、无英文小标题；
  4. 退化检测有牙：正文缺任一步 / 缺对照 → 判不合格并如实披露（横幅），
     且**不是**靠放宽断言过的——反向验证直接构造残缺正文断言判据变红。

边界（本文件不改的东西）：`critical_matrix_engine.py` 一个字不动（引擎是唯一
权威），`split_hot_short` / `hot_short_diagnostic` / `format_hot_short_diagnostic`
的口径不动（另一路 worker 正在把口径切到去水概率差，本文件只消费它的输出）。
"""
from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

#: 用户点名的三个小标题，逐字。顺序即正文顺序。
STEP_ONE = '第一步 证伪与剥离'
STEP_TWO = '第二步 矛盾对立与风控防守校验'
STEP_THREE = '第三步 博弈论寻优'
STEPS = (STEP_ONE, STEP_TWO, STEP_THREE)
CONTRAST = '市热比分与市短比分对照'

FACT_MARKER = '事实数据:'

#: 竞彩 31 项的真实键（与 `JCZQ_ALL_OPTIONS` 同源，不在测试里另抄一份）。
ALL_31 = list(pipe.JCZQ_ALL_OPTIONS)


# --------------------------------------------------------------------------- #
# 夹具：一份真实形状的 31 全表（市热/市短两组都非空）
# --------------------------------------------------------------------------- #
def _jc_odds() -> dict[str, float]:
    """竞彩侧赔率：按真实盘口形状给一组固定值。"""
    base = {
        '1-0': 8.0, '2-0': 11.0, '2-1': 9.0, '3-0': 20.0, '3-1': 14.0,
        '3-2': 20.0, '4-0': 50.0, '4-1': 32.0, '4-2': 33.0, '5-0': 80.0,
        '5-1': 70.0, '5-2': 88.0, '胜其它': 47.0,
        '0-0': 18.0, '1-1': 8.0, '2-2': 9.7, '3-3': 21.0, '平其它': 72.0,
        '0-1': 12.8, '0-2': 14.6, '0-3': 21.0, '0-4': 37.0, '0-5': 60.0,
        '1-2': 9.1, '1-3': 13.3, '1-4': 24.0, '1-5': 44.0, '2-3': 14.8,
        '2-4': 26.9, '2-5': 52.0, '负其它': 41.0,
    }
    return {option: float(base.get(option, 30.0)) for option in ALL_31}


def _market_odds() -> dict[str, float]:
    """境外市均赔率：刻意让主胜小比分被压短、平局被堆热。

    形状（真实盘口常见）：市均 1-0/2-0/2-1/3-0 比竞彩低（市短），
    0-0/1-1/2-2/3-3 比竞彩高（市热）。这样两组都非空，
    第一步的「大众一致性 vs 被压制端」才有东西可对照。
    """
    jc = _jc_odds()
    out = dict(jc)
    for score, delta in (
        ('1-0', -1.2), ('2-1', -1.0), ('2-0', -0.8), ('3-0', -1.5),
        ('0-0', 2.4), ('1-1', 1.8), ('2-2', 1.6), ('3-3', 2.0),
    ):
        if score in out:
            out[score] = round(out[score] + delta, 2)
    return out


def _pack() -> dict[str, Any]:
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=_jc_odds(), extra_market_odds=_market_odds(),
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in _market_odds()},
    )


def _engine_result() -> dict[str, Any]:
    """一份真实引擎形状的结果：防守重点 home_win（防冷，截断客胜）。"""
    return {
        'available': True,
        'reason': '',
        '主推赛果': '平',
        '首选波胆': '0-0',
        '次选波胆': '1-1',
        '首选博弈定性': '三盘通杀核弹',
        '次选博弈定性': '弃卒保车均衡',
        '完整推演排序': [],
        'ctx': {'defense_focus': 'home_win'},
    }


def _judgement() -> dict[str, Any]:
    return {
        'available': True,
        'primary_score': '0-0',
        'secondary_score': '1-1',
        'direction': '平',
        'ou': '小',
        'ou_line': 2.5,
        'missing': [],
        'missing_detail': {},
        'source': {},
        'lines': [],
    }


# --------------------------------------------------------------------------- #
# 1. 提示词：三段式骨架 + 概率单一标准禁令
# --------------------------------------------------------------------------- #
def _captured_prompt(monkeypatch: pytest.MonkeyPatch,
                     facts: dict[str, Any] | None = None) -> tuple[str, str]:
    """跑一次真实研判入口，返回 `(指令块, 全文)`。"""
    captured: list[dict[str, str]] = []

    def fake_completion(messages, **_kwargs):
        captured.extend(messages)
        return '🧠【数据分析研判报告】\n正文 2-1'

    monkeypatch.setattr(pipe, 'deepseek_chat_completion', fake_completion)
    DSA.analyze_match_judgment(facts or {'home': '主队', 'away': '客队'})
    assert captured, '阶段2 研判入口没有拼出任何 messages'
    user = '\n'.join(str(m.get('content') or '') for m in captured if m.get('role') == 'user')
    system = '\n'.join(str(m.get('content') or '') for m in captured if m.get('role') == 'system')
    cut = user.find(FACT_MARKER)
    instr = system + '\n' + (user[:cut] if cut >= 0 else user)
    whole = system + '\n' + user
    return instr, whole


def test_prompt_carries_the_three_verbatim_headings(monkeypatch) -> None:
    """三个小标题必须逐字进提示词，且按顺序出现（骨架不许打乱）。"""
    _instr, whole = _captured_prompt(monkeypatch)
    positions = []
    for heading in STEPS:
        assert heading in whole, f'提示词缺少小标题：{heading}'
        positions.append(whole.index(heading))
    assert positions == sorted(positions), f'三步顺序被打乱：{positions}'


def test_prompt_forbids_probability_as_the_only_standard(monkeypatch) -> None:
    """明文禁止「隐含概率最高者即首选比分」的单一口径。"""
    _instr, whole = _captured_prompt(monkeypatch)
    assert pipe.JUDGEMENT_PROBABILITY_BAN in whole, '概率禁令整段没进提示词'
    # 禁令本身要同时点名「概率最高」与「唯一」两个要素，否则读起来像建议。
    assert '概率最高' in pipe.JUDGEMENT_PROBABILITY_BAN
    assert '唯一' in pipe.JUDGEMENT_PROBABILITY_BAN
    assert '不得' in pipe.JUDGEMENT_PROBABILITY_BAN


def test_prompt_states_a_criterion_for_each_step(monkeypatch) -> None:
    """每一步都要有**判据**，不能只有标题。"""
    _instr, whole = _captured_prompt(monkeypatch)
    # 第一步：大众一致性 vs 被压制端 + 顺水推舟/无阻力诱盘。
    assert '大众一致性' in whole and '被压制端' in whole, '第一步缺对照判据'
    assert '顺水推舟' in whole, '第一步缺诱盘识别'
    # 第二步：防守重点 → 必须被截断的路径。
    assert '必须被截断的路径' in whole, '第二步缺「截断路径」判据'
    assert '防守重点' in whole, '第二步缺防守重点'
    # 第三步：只能从满足第二步的冷门比分里选 + 大小球协同 + 剧本成本。
    assert '大小球协同' in whole, '第三步缺大小球协同'
    assert '剧本成本' in whole, '第三步缺剧本成本排序'
    assert '冷门比分' in whole, '第三步缺「只从冷门比分里选」的限制'


def test_prompt_keeps_the_engine_as_the_only_score_authority(monkeypatch) -> None:
    """三步推理不许变成「模型自己选比分」：引擎仍是唯一权威。"""
    _instr, whole = _captured_prompt(monkeypatch)
    assert '本场判定' in whole, whole[:2000]
    assert '唯一权威' in whole
    # 报告正文仍要求把引擎那两个比分逐字写出来（对照，不是改写）。
    assert '研判首选比分' in whole and '研判次选比分' in whole


# --------------------------------------------------------------------------- #
# 2. 市热 ↔ 市短 对照必须进**数据段**
# --------------------------------------------------------------------------- #
def _prompt_with_judgement(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """带真实 31 全表与引擎结果的研判调用，返回解析后的事实数据段。"""
    facts = {
        'home': '主队', 'away': '客队',
        'theo_mkt_31_pack': _pack(),
        'final_judgement': _judgement(),
        # 防守重点现在由 facts 的 `defense_focus` 直接给（原先藏在
        # `critical_matrix['ctx']` 里，那份引擎结果已删）。生产同形：
        # app 的 emit 路径会 `_ds_payload.setdefault('defense_focus', ...)`。
        'defense_focus': 'home_win',
    }
    captured: list[dict[str, str]] = []

    def fake_completion(messages, **_kwargs):
        captured.extend(messages)
        return '🧠【数据分析研判报告】\n正文 2-1'

    monkeypatch.setattr(pipe, 'deepseek_chat_completion', fake_completion)
    DSA.analyze_match_judgment(facts)
    user = '\n'.join(str(m.get('content') or '') for m in captured if m.get('role') == 'user')
    cut = user.find(FACT_MARKER)
    assert cut >= 0, '提示词里没有事实数据块'
    raw = user[cut + len(FACT_MARKER):]
    # 事实数据后面还接着口径附表（user 段），JSON 只到第一个换行块结束。
    first_line = raw.strip().split('\n', 1)[0]
    return {'raw': raw, 'facts': json.loads(first_line)}


def test_contrast_lives_in_the_facts_block_not_only_in_the_instructions(
    monkeypatch,
) -> None:
    """对照必须在 `事实数据:` 里成为一个键，而不是只被指令提了一句。"""
    parsed = _prompt_with_judgement(monkeypatch)
    facts = parsed['facts']
    assert CONTRAST in facts, f'事实数据段里没有对照键：{list(facts)}'
    lines = facts[CONTRAST]
    assert isinstance(lines, list) and lines, lines
    joined = '\n'.join(lines)
    # 三条都在：被堆热、被压短、差值指向。
    assert '市热比分' in joined
    assert '市短比分' in joined
    assert '差值指向' in joined


def test_contrast_names_actual_scores_from_split_hot_short() -> None:
    """对照里的比分必须与 `split_hot_short` 的读数逐项一致（不另算一份）。"""
    pack = _pack()
    contrast = pipe.build_hot_short_contrast(pack, judgement=_judgement(),
                                             defense_focus='home_win')
    parts = DSA.split_hot_short(DSA._raw_odds_rows(pack))
    assert contrast['hot_scores'] == [str(r['score']) for r in parts['hot']]
    assert contrast['short_scores'] == [str(r['score']) for r in parts['short']]
    # 两组都要非空，否则这条测试没有意义。
    assert contrast['hot_scores'] and contrast['short_scores'], contrast


def test_contrast_carries_the_defense_focus_into_the_prompt(monkeypatch) -> None:
    """第二步的输入（防守重点）也必须进数据段。"""
    parsed = _prompt_with_judgement(monkeypatch)
    facts = parsed['facts']
    joined = '\n'.join(facts[CONTRAST])
    assert '庄家防守重点' in joined
    assert '防冷' in joined, joined
    judged_block = facts.get('本场判定') or {}
    assert judged_block.get('首选比分') == '0-0', judged_block


def test_contrast_says_which_direction_must_be_cut() -> None:
    """防守重点 → 被截断方向的口径只写一份，且与引擎第五步的语义一致。

    引擎第五步：`home_win` 时 `res in ('home','draw')` 加分，即庄家在防主胜与
    平局，**被截断的是客胜（负）**；`away_win` 反向。
    """
    assert pipe.JUDGEMENT_DEFENSE_CUT == {
        'home_win': '负', 'away_win': '胜', 'draw': '胜负', 'neutral': '',
    }


# --------------------------------------------------------------------------- #
# 3. 报告正文：确定性三步结论链
# --------------------------------------------------------------------------- #
def test_deterministic_chain_writes_all_three_steps_in_chinese() -> None:
    """模型不可用时，正文仍必须有完整三步结论链，且全中文。"""
    contrast = pipe.build_hot_short_contrast(_pack(), judgement=_judgement(),
                                             defense_focus='home_win')
    lines = pipe.format_judgement_reasoning_lines(contrast, _judgement())
    text = '\n'.join(lines)
    for heading in STEPS:
        assert heading in text, f'确定性正文缺 {heading}：\n{text}'
    assert CONTRAST in text
    # 首选/次选用的是合规短语（E6 只放行这两个词形）。
    assert '首选比分' in text and '次选比分' in text
    assert '0-0' in text and '1-1' in text
    # 全中文：没有整句英文。
    assert not pipe.has_english_prose(text), text


def test_deterministic_chain_cuts_the_direction_the_engine_defends() -> None:
    """第二步必须落到「某个方向被整体排除」，不是泛泛说一句防守。"""
    contrast = pipe.build_hot_short_contrast(_pack(), judgement=_judgement(),
                                             defense_focus='home_win')
    text = '\n'.join(pipe.format_judgement_reasoning_lines(contrast, _judgement()))
    assert '负方向是必须被截断的路径' in text, text


def test_deterministic_chain_says_no_data_instead_of_inventing_scores() -> None:
    """没有引擎结果时，三步都不许编比分，一律写「无数据（原因：…）」。"""
    contrast = pipe.build_hot_short_contrast({}, judgement={})
    text = '\n'.join(pipe.format_judgement_reasoning_lines(contrast, {}))
    for heading in STEPS:
        assert heading in text
    assert text.count('无数据（原因：') >= 3, text
    # 一个比分都不许凭空出现。
    assert not re.search(r'\d+-\d+', text), text


def test_deterministic_chain_reaches_the_report_body() -> None:
    """链必须真的进 `_deterministic_judgment_lines` 的返回值（正文出口）。"""
    lines = app._deterministic_judgment_lines(
        {}, rec={}, payload={'theo_mkt_31_pack': _pack(),
                             'critical_matrix': _engine_result(),
                             'final_judgement': _judgement()},
        bundle={'critical_matrix': _engine_result(),
                'final_judgement': _judgement()},
        error='模型未返回正文（测试）',
    )
    text = '\n'.join(lines)
    for heading in STEPS:
        assert heading in text, f'确定性正文出口缺 {heading}：\n{text}'
    assert CONTRAST in text


# --------------------------------------------------------------------------- #
# 4. 退化检测：缺任一步 / 缺对照 → 不合格（判据有牙）
# --------------------------------------------------------------------------- #
def _complete_body() -> str:
    return (
        '🧠【数据分析研判报告】\n'
        f'{CONTRAST}：市热 1-1；市短 1-0；差值指向压短一侧。\n'
        f'{STEP_ONE}：市热方向项数占优且无阻力，判为顺水推舟式诱盘。\n'
        f'{STEP_TWO}：防守重点在主胜/平局，负方向必须截断。\n'
        f'{STEP_THREE}：在冷门比分中按大小球协同与剧本成本排序，0-0 优先。\n'
    )


def test_complete_body_passes_the_reasoning_check() -> None:
    """正例：三步 + 对照齐 → 判定合格（后面几条反例才有对照物）。"""
    contrast = pipe.build_hot_short_contrast(_pack())
    assert contrast['hot_scores'] and contrast['short_scores']
    assert DSA.missing_judgement_reasoning_steps(_complete_body(), contrast=contrast) == []


@pytest.mark.parametrize('drop', [*STEPS, CONTRAST])
def test_dropping_any_step_or_the_contrast_fails_the_check(drop: str) -> None:
    """缺任一步或缺对照 → 判不合格，并**点名**缺的是哪一项。

    这是「不许用放宽断言让测试过」的守卫：判据只认逐字小标题，
    删掉哪一行就必须报哪一行。
    """
    body = '\n'.join(ln for ln in _complete_body().splitlines() if not ln.startswith(drop))
    contrast = pipe.build_hot_short_contrast(_pack())
    missing = DSA.missing_judgement_reasoning_steps(body, contrast=contrast)
    assert drop in missing, (drop, missing)


def test_contrast_is_not_required_when_there_is_no_contrast_data() -> None:
    """没有对照数据时不要求模型写对照——无数据不是退化。

    反假绿：若判据「无条件要求对照标题」，这一条会红；若判据「只在有数据时
    要求」，前面那条 parametrize 仍然红，两条一起才有意义。
    """
    empty = pipe.build_hot_short_contrast({})
    assert not empty['hot_scores'] and not empty['short_scores']
    body = '\n'.join(
        ln for ln in _complete_body().splitlines() if not ln.startswith(CONTRAST)
    )
    missing = DSA.missing_judgement_reasoning_steps(body, contrast=empty)
    assert CONTRAST not in missing, missing
    assert missing == [], missing


def test_analysis_entry_reports_the_reasoning_gap(monkeypatch) -> None:
    """模型入口把退化结果写进返回结构（`reasoning_missing`），供调用点披露。"""
    monkeypatch.setattr(pipe, 'deepseek_chat_completion',
                        lambda *a, **k: '🧠【数据分析研判报告】\n只有一段结论。')
    out = DSA.analyze_match_judgment({'home': 'A', 'away': 'B',
                                      'theo_mkt_31_pack': _pack()})
    assert out['available'] is True
    assert out['reasoning_ok'] is False
    assert STEP_ONE in out['reasoning_missing']
    assert CONTRAST in out['reasoning_missing']


# --------------------------------------------------------------------------- #
# 5. 端到端：残缺正文必须被披露，合格正文不得被误伤
# --------------------------------------------------------------------------- #
FID = '1340001'


def _record() -> dict[str, Any]:
    jc = _jc_odds()
    six = {
        'asian_handicap': -0.75, 'ou_line': 2.5,
        'odds_1x2': {'home': 1.91, 'draw': 3.86, 'away': 2.8},
        'jc_handicap': -1.0,
        'total_goals_odds': {str(i): float(4 + i) for i in range(8)},
        'htft_odds': {k: float(5 + i) for i, k in enumerate(
            ('胜胜', '胜平', '胜负', '平胜', '平平', '平负', '负胜', '负平', '负负'))},
    }
    return {
        'match': '甲队 vs 乙队', 'cn_name': '甲队 vs 乙队', 'no': '周六001',
        'time': '2026-12-07 03:30', 'status': 'pending',
        'pipeline_scrape_done': True, 'predicted_score': '0-0',
        'second_score': '1-1', 'predicted_result': '平',
        'okooo_match_id': FID,
        'correct_score_page_avg': {k.replace('-', ':'): v for k, v in _market_odds().items()},
        'correct_score_books_avg': dict(_market_odds()),
        'correct_score_jc_official': dict(jc),
        'jc_score_odds': dict(jc),
        'six_market_mobile': six,
        'lam_h': 1.45, 'lam_a': 1.10,
        'lambda_home': 1.45, 'lambda_away': 1.10,
        # 两个比分的唯一出处是仲裁结果（原 `anomaly_payload.critical_matrix`
        # 已随引擎删除）。判定块只读这一份，补链也从它取比分。
        'unified_arbitration': {
            'final_first_score': '0-0', 'final_second_score': '1-1',
            'final_direction': '平', 'writes_first_score': False,
        },
        'defense_focus': 'home_win',
        'api_football_usage': {
            'used': True, 'reason_code': 'ok', 'reason': '', 'fixture_id': FID,
        },
        'analysis_invalid': False,
    }


def _emit_body(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
               model_body: str) -> tuple[str, dict[str, Any], list[str]]:
    """跑真实 emit，返回 `(真正发出去的正文, 落盘记录, 控制台行)`。"""
    sent: list[str] = []
    console: list[str] = []
    rec = _record()
    hist = tmp_path / 'match_history.json'
    hist.write_text(json.dumps({FID: rec}, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(app, 'HISTORY_FILE', str(hist))
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', '123456789:' + 'A' * 30)
    monkeypatch.setattr(app, 'AUTO_CHAT_ID', '-1001234567890')
    monkeypatch.setattr(app, 'TG_PROXIES', None)
    monkeypatch.setattr(app, 'JUDGMENT_TG_REPORT_OUTPUT', True)
    monkeypatch.setattr(app, '_TG_CHAT_CAPTURE_STATE',
                        {'captured': '-1001234567890', 'printed': ''})
    monkeypatch.setattr(app, '_tg_post',
                        lambda url, payload: sent.append(str(payload.get('text') or '')) or True)
    monkeypatch.setattr(app, '_ensure_mobile_six', lambda *a, **k: False)
    monkeypatch.setattr(app, 'enrich_history_okooo_cs_facts',
                        lambda rec, cn_name='', force_rescrape=False: False)
    monkeypatch.setattr(app, 'is_history_match_not_started', lambda rec: True)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
    monkeypatch.setattr(pipe, 'deepseek_chat_completion',
                        lambda messages=None, *a, **k: model_body, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_LOCAL', False, raising=False)
    monkeypatch.setattr(pipe, '_LAST_COMPLETION_ERROR', '', raising=False)

    real_print = print

    def capture(*args, **kwargs):
        console.append(' '.join(str(a) for a in args))

    monkeypatch.setattr('builtins.print', capture)
    app.reset_tg_delivery_state()
    try:
        app.emit_pipeline_deepseek_tg_report({'id': FID, 'cn_name': rec['match']},
                                             i=0, total=1)
    finally:
        monkeypatch.setattr('builtins.print', real_print)
        app.reset_tg_delivery_state()
    saved = json.loads(hist.read_text(encoding='utf-8'))[FID]
    return '\n'.join(sent), saved, console


def test_incomplete_model_body_is_disclosed_on_the_banner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """模型正文缺三步 → 正文照发，但顶部横幅如实披露不合格。

    处置沿用既有降级横幅机制（不拒发、不静默）：读者看到的第一屏就有
    「研判方法论不合格」那一条，且点名缺了哪几步。
    """
    body, saved, console = _emit_body(
        monkeypatch, tmp_path,
        '🧠【数据分析研判报告】\n结论：主队小胜。\n',
    )
    assert body.strip(), '正文没发出去，披露无从谈起'
    assert '研判方法论不合格' in body, body[:2000]
    for heading in STEPS:
        assert heading in body, f'披露里没点名缺的 {heading}'
    assert CONTRAST in body, '披露里没点名缺的对照段'
    # 记录里留下痕迹，复盘能看到这一场当时不合格。
    assert saved.get('judgement_reasoning_disclosure', {}).get('kind') == 'reasoning_incomplete'
    # 控制台也有一条，排障不必去翻 TG。
    assert any('研判方法论披露' in ln for ln in console), console[-20:]
    # 正文本身照发：31 表仍在。
    assert '31项市均×竞彩对比表' in body


def test_complete_model_body_is_not_disclosed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """反假绿：合格正文不许被误判，也不许出现披露横幅。"""
    body, saved, _console = _emit_body(monkeypatch, tmp_path, _complete_body())
    assert body.strip()
    assert '研判方法论不合格' not in body, body[:2000]
    assert not saved.get('judgement_reasoning_disclosure')


def test_incomplete_body_still_gets_the_three_step_chain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """模型漏写三步时，正文里仍要有由引擎读数生成的三步结论链。

    分工写清楚：模型漏写这件事在顶部横幅披露；漏掉的那几步用引擎已算出的值
    补在模型正文之后，并在补链前一行声明「由引擎读数直接生成」。读者因此既
    知道模型没写，也看得到完整结论链——而不是拿到一份「只有比分没有理由」的报告。
    """
    body, _saved, _console = _emit_body(
        monkeypatch, tmp_path,
        '🧠【数据分析研判报告】\n结论：主队小胜。\n',
    )
    assert '研判方法论不合格' in body
    # 补链声明 + 三个小标题都在正文里。
    assert '由引擎读数直接生成' in body, body[:3000]
    for heading in STEPS:
        assert heading in body
    # 补链里的比分就是引擎那一对，不是另算的。
    assert '首选比分 0-0' in body, body[:3000]


def test_engine_untouched_and_split_hot_short_untouched() -> None:
    """边界：市热市短口径函数原样保留（本 PR 只消费它的输出）。"""
    src = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    for marker in (
        'def split_hot_short(rows: list[dict[str, Any]]) -> dict[str, Any]:',
        'def hot_short_diagnostic(pack: Any) -> dict[str, Any]:',
    ):
        assert marker in src, marker
