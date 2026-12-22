"""提示词里比分档位的结构性配平：5 球档不许成为「模型最先看到、被点名的候选」。

缺陷（r10 实机日志）：DeepSeek 正文反复写 `5-0` / `5-1`，而竞彩 31 项里这两档的泊松
概率是最低的。根因不在温度，在**提示词结构**：

  指令块（`事实数据:` 之前）里一共只出现 7 个比分 token，其中 6 个是竞彩
  单边 5 球封顶那 6 个格（`5:0 5:1 5:2 / 0:5 1:5 2:5`），占 85.7%；
  它们的位置在全文 5.4% 处，而 0~4 球每一档的头一个比分都要到 10% 之后
  （在事实数据的 31 全表里）才出现。于是提示词只把「5 球」这一档当作**具体
  候选**列举给模型，其余档位一个都没点名。

守卫口径（本文件只断言结构，不改判据）：

  1. 指令块里 5 球档比分 token 出现 **0** 次——口径说明只描述分档边界，
     不列举具体比分；
  2. 指令块里任何一档的具体比分都不得成为「最先出现的那一档」：5 球档的
     全文首现位置不得早于 0~4 球档的任何一档；
  3. 规则本身一个字不许改错：6 个 5 球格必须逐字出现在提示词里（移到事实
     数据之后的「口径附表」，仍随同一份提示词送进模型），且竞彩/市场的
     「其他」桶边界说明保留。

守卫驱动真实调用点（`DeepSeekAnalyzer.analyze_match_judgment` 拼出的 messages），
不在测试里复制一份提示词再断言自己。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import blade_deepseek_pipeline as bd

DSA = bd.DeepSeekAnalyzer

FIVE_GOAL = ('5-0', '5-1', '5-2', '0-5', '1-5', '2-5')
#: 每一档的比分 token（单边独立格口径）。6/7+ 由「其它」桶表达，不在本表。
BUCKETS: dict[str, tuple[str, ...]] = {
    '0球': ('0-0',),
    '1球': ('1-0', '0-1'),
    '2球': ('2-0', '2-1', '1-1', '0-2', '1-2', '2-2'),
    '3球': ('3-0', '3-1', '3-2', '3-3'),
    '4球': ('4-0', '4-1', '4-2', '0-4', '1-4', '2-4'),
    '5球': FIVE_GOAL,
}

FACT_MARKER = '事实数据:'


def _prompt(monkeypatch) -> tuple[str, str]:
    """跑一次真实研判入口，返回 `(指令块, 全文)`。

    指令块 = system 消息 + user 消息里 `事实数据:` 之前的部分；
    正文附录（口径附表）落在事实数据之后，算事实块。
    """
    captured: list[dict[str, str]] = []

    def fake_completion(messages, **_kwargs):
        captured.extend(messages)
        return '数据分析研判报告\n正文 2-1'

    monkeypatch.setattr(bd, 'deepseek_chat_completion', fake_completion)
    DSA.analyze_match_judgment({
        'home': '主队', 'away': '客队',
        'api_football_usage': {'used': True, 'reason_code': 'ok'},
        'api_football_market': {
            'match_winner': {'Home': 1.80, 'Draw': 3.40, 'Away': 4.20},
            'scores': {
                '0-0': 9.0, '1-0': 7.0, '0-1': 8.0, '2-0': 9.5, '2-1': 8.5,
                '1-1': 6.5, '0-2': 11.0, '1-2': 10.0, '2-2': 12.0,
                '3-0': 15.0, '3-1': 14.0, '3-2': 16.0, '3-3': 20.0,
                '4-0': 25.0, '4-1': 24.0, '4-2': 26.0, '0-4': 30.0, '1-4': 28.0, '2-4': 29.0,
                '5-0': 40.0, '5-1': 41.0, '5-2': 42.0, '0-5': 45.0, '1-5': 44.0, '2-5': 46.0,
            },
        },
        'jc_score_odds': {'1-0': 6.5, '0-0': 8.5, '1-1': 6.0},
    })
    assert captured, '阶段2 研判入口没有拼出任何 messages'
    system = '\n'.join(str(m.get('content') or '') for m in captured if m.get('role') == 'system')
    user = '\n'.join(str(m.get('content') or '') for m in captured if m.get('role') == 'user')
    cut = user.find(FACT_MARKER)
    instr = system + '\n' + (user[:cut] if cut >= 0 else user)
    whole = system + '\n' + user
    return instr, whole


def _hits(text: str, score: str) -> list[int]:
    """比分 token 的位置；半角连字符与冒号写法都算（竞彩官方表用冒号）。"""
    home, away = score.split('-')
    patterns = (rf'{home}-{away}', rf'{home}:{away}')
    return [m.start() for p in patterns for m in re.finditer(p, text)]


def test_instruction_block_names_no_five_goal_score(monkeypatch) -> None:
    """指令块里 5 球档 token 必须是 0 次。

    反证（修前读数）：`SCORE_BOOK_TERMINOLOGY_NOTE` 里那句
    「5:0 5:1 5:2 / 0:5 1:5 2:5 这 6 个比分…」被 `task +=` 拼在指令块里，
    本断言读到 6 → 红。
    """
    instr, _whole = _prompt(monkeypatch)
    found = {score: len(_hits(instr, score)) for score in FIVE_GOAL}
    total = sum(found.values())
    assert total == 0, f'指令块里仍列举了 5 球档比分：{found}'


def test_no_bucket_is_introduced_before_the_facts_block(monkeypatch) -> None:
    """不许任何一档比分在指令块里「抢跑」：5 球档首现不得早于 0~4 球档。

    反证（修前读数）：5 球档在全文 738 字符（5.4%）处出现，0~4 球档最早也要
    1086 字符（8.0%）之后；且 0/1/3/4 球档在指令块里是 0 次 —— 提示词唯一
    点名的「候选」就是 5 球。修后所有档位一起从事实数据的 31 全表开始出现。
    """
    _instr, whole = _prompt(monkeypatch)
    firsts = {}
    for group, scores in BUCKETS.items():
        pos = [p for score in scores for p in _hits(whole, score)]
        firsts[group] = min(pos) if pos else None
    assert all(v is not None for v in firsts.values()), firsts
    five = firsts['5球']
    earliest = min(firsts.values())
    assert five != earliest, (
        f'5 球档是全表最早出现的档位（{five}）；各档首现位置={firsts}'
    )
    earlier = {g: p for g, p in firsts.items() if g != '5球' and p < five}
    assert len(earlier) >= 4, f'仍有 {len(earlier)} 个档位晚于 5 球档才出现：{earlier}'


def test_the_five_goal_rule_is_still_stated_verbatim(monkeypatch) -> None:
    """规则不许改错：6 个 5 球格仍逐字出现，且「其他」桶边界说明仍在。

    反证：把 5:2 写成 5:3，或整段删掉只留「5 球封顶」四个字 → 本断言变红。
    """
    _instr, whole = _prompt(monkeypatch)
    for score in FIVE_GOAL:
        colon = score.replace('-', ':')
        assert score in whole or colon in whole, f'提示词漏了竞彩独立格 {score}'
    # 6 个格在附录里按主胜侧 / 客胜侧分开写，两侧都要在。
    assert '5:0 5:1 5:2' in whole and '0:5 1:5 2:5' in whole, '主胜侧/客胜侧独立格必须分开写'
    for phrase in ('不是同义词', '不得直接相减', '5 球封顶', '4 球封顶'):
        assert phrase in whole, f'口径说明丢了：{phrase}'


def test_boundary_cells_live_after_the_facts_block(monkeypatch) -> None:
    """六格清单必须落在事实数据之后（口径附表），不再占据提示词开头。"""
    instr, whole = _prompt(monkeypatch)
    cut = whole.find(FACT_MARKER)
    assert cut >= 0, '提示词里没有事实数据块'
    for score in ('5:0', '5:1', '5:2', '0:5', '1:5', '2:5'):
        assert score not in instr, f'{score} 仍在事实数据之前'
        assert whole.find(score) > cut, f'{score} 不在事实数据之后'


def test_appendix_is_one_shared_constant(monkeypatch) -> None:
    """口径附表只有一个常量出处，正文里不许再手写第二份。"""
    _instr, whole = _prompt(monkeypatch)
    appendix = getattr(bd, 'SCORE_BOOK_BOUNDARY_CELLS_NOTE', None)
    assert appendix, '缺少口径附表常量 SCORE_BOOK_BOUNDARY_CELLS_NOTE'
    assert whole.count(appendix) == 1, '口径附表在提示词里出现了不止一次'
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    marker = '5:0 5:1 5:2'
    assert source.count(marker) == 1, (
        f'「{marker}」在 blade_deepseek_pipeline.py 里出现 {source.count(marker)} 次，'
        '应当只有口径附表一处'
    )
