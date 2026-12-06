"""「市均报价最低前8」与「市热」是两份名单，展示文案不许用同一个词指它们。

这个名字还必须自曝**口径边界**：榜按市均报价最低取前 8，是定价读数，
不是资金拥挤的证据。所以每个展示点后面都跟着「仅定价，不代表资金拥挤」。

缺陷现场（用户 2026-12-06 贴的周日 005 海伦芬 vs 坎布尔，完场 2-1）：

    📐 [市热全列] [竞彩-周日005] 海伦芬 vs 坎布尔 赛果2-1 不在市热全列
    比分归因：实际比分 2-1 出自市热（市均 16.47 高于竞彩 6.75，差 +9.72，市热第 6 位）

两行都对，错在名字：

  * `hot_top8_scores` / `evaluate_result_in_hot_top8` 取的是**市均赔率最低的
    8 项**（有界）。2-1 的市均 16.47 排不进前 8，所以「不在」是对的。
  * `split_hot_short` 的市热是**差 = 市均 − 竞彩 > 0 的全集**（无界）。2-1 的
    差是 +9.72，在这份 11 项名单里排第 6，所以「市热第 6 位」也是对的。

同一个词「市热全列」同时指这两份名单，读者只能读出一个结论：程序自相矛盾。
修法是给有界的那一份改成它真实的名字（`市均报价最低前8`），判据一个字不动。

守卫分三层：
  1. 两份名单在同一个 2-1 上**确实分叉**（把缺陷的事实钉成可执行的输入）；
  2. 自动取分那行的两个标签是**两个独立事实**，且都自曝口径；
  3. 全仓源码/测试的**展示文案**里不再出现「市热全列」。
"""
from __future__ import annotations

import ast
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

DSA = pipe.DeepSeekAnalyzer

# 005 的真实读数：2-1 市均 16.47 / 竞彩 6.75。其余 30 项按下面这组赔率摆放，
# 让 2-1 同时满足两件事——市热（差 +9.72）排第 6 位、市均 16.47 排不进最低 8 项。
#   市热 11 项（差 > 0）、市短 20 项（差 < 0）；
#   市均最低的 8 项：2-4 8.00 / 1-2 9.00 / 0-2 10.00 / 3-3 11.50 /
#                    1-1 12.00 / 0-0 13.00 / 0-3 14.00 / 0-1 15.00。
_HOT_MARKET = {
    '3-0': 21.00, '2-0': 20.00, '1-0': 19.00, '3-1': 25.00, '4-0': 30.00,
    '2-1': 16.47, '2-2': 18.00, '1-1': 12.00, '0-0': 13.00, '0-1': 15.00,
    '3-2': 40.00,
}
_HOT_JC = {
    '3-0': 6.00, '2-0': 6.50, '1-0': 7.00, '3-1': 14.00, '4-0': 20.00,
    '2-1': 6.75, '2-2': 10.00, '1-1': 6.00, '0-0': 8.00, '0-1': 11.00,
    '3-2': 37.00,
}
_SHORT_MARKET = {
    '2-4': 8.00, '1-2': 9.00, '0-2': 10.00, '3-3': 11.50, '0-3': 14.00,
}
_SHORT_JC = {
    '2-4': 11.00, '1-2': 12.00, '0-2': 13.00, '3-3': 15.00, '0-3': 17.00,
}


def _pack_005() -> dict:
    """31 全表：2-1 差 +9.72、市热第 6 位，市均 16.47 排不进最低 8 项。"""
    market = {**_HOT_MARKET, **_SHORT_MARKET}
    jc = {**_HOT_JC, **_SHORT_JC}
    for score in pipe.JCZQ_ODDS_ORDER:
        market.setdefault(score, 40.00)
        jc.setdefault(score, 45.00)
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
        market_provenance={k: 'desktop_cs' for k in market},
    )


def _hot_board_005() -> dict:
    """市均赔率最低的 8 项：2-1（16.47）比这 8 项都贵，排在第 9。"""
    ranking = [
        {'score': '2-4', 'odds': 8.00},
        {'score': '1-2', 'odds': 9.00},
        {'score': '0-2', 'odds': 10.00},
        {'score': '3-3', 'odds': 11.50},
        {'score': '1-1', 'odds': 12.00},
        {'score': '0-0', 'odds': 13.00},
        {'score': '0-3', 'odds': 14.00},
        {'score': '0-1', 'odds': 15.00},
        {'score': '2-1', 'odds': 16.47},  # 第 9 项：不进榜
    ]
    return {'score_market_heat': {'available': True, 'ranking': ranking}}


# --------------------------------------------------------------------------- #
# 1. 两份名单在 2-1 上分叉：这就是「两个都对」的证据
# --------------------------------------------------------------------------- #
def test_the_two_lists_disagree_on_the_exact_score_from_the_log() -> None:
    """2-1 在 `split_hot_short` 的市热里（第 6 位），却不在市均最低前 8 里。"""
    pack = _pack_005()

    att = DSA.attribute_actual_score(pack, '2-1')
    assert att['verdict'] == 'hot_only', att
    assert att['in_hot'] is True and att['in_short'] is False, att
    assert att['diff'] == 9.72, att
    assert att['hot_n'] == 11, att
    assert att['hot_rank'] == 6, att
    assert '市热第 6 位' in att['verdict_text'], att['verdict_text']
    assert '市均 16.47' in att['verdict_text'], att['verdict_text']
    assert '竞彩 6.75' in att['verdict_text'], att['verdict_text']

    board = DSA.evaluate_result_in_hot_top8({**_hot_board_005()}, '2-1')
    assert board['available'] is True, board
    assert board['in_hot8'] is False, board
    assert board['rank'] == 0, board
    assert board['hot8_count'] == 8, board
    assert '2-1' not in board['hot8'], board


def test_the_attribution_text_does_not_borrow_the_bounded_board_name() -> None:
    """归因说的是市热（无界），措辞里不许出现「市均报价最低前8」。"""
    att = DSA.attribute_actual_score(_pack_005(), '2-1')
    assert '市均报价最低前8' not in att['verdict_text'], att['verdict_text']


# --------------------------------------------------------------------------- #
# 2. 自动取分那行的两个标签：两个事实、各自自曝口径
# --------------------------------------------------------------------------- #
def test_candidate_label_and_board_label_are_two_separate_facts() -> None:
    """1-1 是周日007 的形状：候选 A/B 都没中，但 1-1 在市均最低前 8 的第 5 位。"""
    board = DSA.evaluate_result_in_hot_top8(_hot_board_005(), '1-1')
    assert board['in_hot8'] is True and board['rank'] == 5, board
    hit_status, hot8_status = app._result_status_labels('2-1', '0-1', '1-1', board)
    assert hit_status == '候选A/B均未中', hit_status
    assert hot8_status.startswith('市均报价最低前8'), hot8_status
    assert '命中' in hot8_status and '第5位' in hot8_status, hot8_status
    # 旧文案的两个毛病：笼统的「未中」、以及把这份榜叫成「市热全列」。
    assert hit_status != '❌未中', hit_status
    assert '市热' not in hot8_status, hot8_status
    assert '市热全列' not in (hit_status + hot8_status)


def test_board_label_says_not_contained_rather_than_missed() -> None:
    """2-1 不在市均最低前 8：写「未含此比分」，不写「未中」——它不是失败。"""
    board = DSA.evaluate_result_in_hot_top8(_hot_board_005(), '2-1')
    _, hot8_status = app._result_status_labels('1-1', '0-1', '2-1', board)
    assert hot8_status == '市均报价最低前8: 未含此比分', hot8_status


def test_board_label_is_explicit_when_there_is_no_board() -> None:
    """没有榜：写「无榜（不计入）」，与「未含此比分」分开。"""
    board = DSA.evaluate_result_in_hot_top8({}, '1-1')
    _, hot8_status = app._result_status_labels('1-1', '', '1-1', board)
    assert hot8_status == '市均报价最低前8: 无榜（不计入）', hot8_status


def test_candidate_labels_still_name_which_candidate_hit() -> None:
    board = DSA.evaluate_result_in_hot_top8(_hot_board_005(), '1-1')
    assert app._result_status_labels('1-1', '0-1', '1-1', board)[0] == '候选A命中'
    assert app._result_status_labels('2-1', '1-1', '1-1', board)[0] == '候选B命中'


# --------------------------------------------------------------------------- #
# 3. 全仓不许再用「市热全列」这个词指那份有界榜
# --------------------------------------------------------------------------- #
_LEGACY = '市热全列'
_EMBED_START = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
_EMBED_END = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'


def _docstring_ids(tree: ast.AST) -> set[int]:
    """所有 docstring 常量的 `id()`：它们在讲「旧名为什么被改掉」，允许提到旧名。"""
    out: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = getattr(node, 'body', None) or []
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            out.add(id(body[0].value))
    return out


def _negated_string_ids(tree: ast.AST) -> set[int]:
    """`'市热全列' not in x` 里的那个常量：它是守卫本身，不是会被印出去的文案。"""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and any(isinstance(op, ast.NotIn) for op in node.ops):
            for operand in (node.left, *node.comparators):
                if isinstance(operand, ast.Constant) and isinstance(operand.value, str):
                    out.add(id(operand))
    return out


def _display_strings(path: Path) -> list[tuple[int, str]]:
    """源码里**真会被印出去**的字符串常量。

    只按行 grep 会把三件事误判成违规：

      * docstring 里「旧名为什么被改」的说明；
      * `assert '市热全列' not in body` 这种守卫本身；
      * app 里内嵌模块块（那是 blade_deepseek_pipeline 的整份源码副本）。

    AST 比字符串搜索准：注释本来就不在 AST 里，docstring 与 `not in` 的
    操作数能按节点排除，剩下的就是真正的展示文案。
    """
    source = path.read_text(encoding='utf-8')
    if _EMBED_START in source and _EMBED_END in source:
        head, rest = source.split(_EMBED_START, 1)
        _block, tail = rest.split(_EMBED_END, 1)
        source = head + tail
    tree = ast.parse(source)
    skip = _docstring_ids(tree) | _negated_string_ids(tree)
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in skip and _LEGACY in node.value):
            out.append((getattr(node, 'lineno', 0), node.value))
    return out


def _legacy_hits() -> list[str]:
    hits: list[str] = []
    for path in sorted(ROOT.glob('*.py')):
        for number, text in _display_strings(path):
            hits.append(f'{path.name}:{number}:{text[:60]}')
    return hits


def test_legacy_name_is_gone_from_every_production_module() -> None:
    """生产代码里旧名只许留在 docstring 的「为什么改名」说明里。"""
    assert _legacy_hits() == [], _legacy_hits()


def test_no_test_or_script_asserts_the_legacy_name_is_still_expected() -> None:
    """反向检查：旧的断言都换成了新名，没有哪条还在要求输出旧名。"""
    stale: list[str] = []
    for pattern in ('tests/*.py', 'scripts/*.py'):
        for path in sorted(ROOT.glob(pattern)):
            if path.name == 'test_hot_column_naming.py':
                continue
            for number, text in _display_strings(path):
                stale.append(f'{path.name}:{number}:{text[:60]}')
    assert stale == [], stale


def test_app_emits_the_bounded_board_name_on_every_display() -> None:
    """app 的展示文案必须是「市均报价最低前8」；旧名只许留在解释它被改掉的注释里。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    # 内嵌模块块是 blade_deepseek_pipeline 的整份源码，不是本文件的展示文案。
    start = source.index('# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>')
    end = source.index('# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<')
    body = source[:start] + source[end:]
    offenders = [
        f'{number}:{line.strip()[:80]}'
        for number, line in enumerate(body.splitlines(), 1)
        if _LEGACY in line and not line.strip().startswith('#')
    ]
    assert offenders == [], offenders
    assert '市均报价最低前8' in body


def test_ranked_board_line_never_reads_as_a_hit_or_miss_verdict() -> None:
    """榜位行只报位次，不报「未中」：它回答的是「在不在榜里」。"""
    facts = app._review_match_facts({
        'match': '甲队 vs 乙队', 'actual_score': '2-1',
        'predicted_score': '1-1', 'second_score': '0-1',
        'theo_mkt_31_pack': _pack_005(),
        'hot_top8_result': DSA.evaluate_result_in_hot_top8(_hot_board_005(), '2-1'),
    })
    board_line = next(ln for ln in facts.splitlines() if ln.startswith('市均报价最低前8'))
    assert re.search(r'市均报价最低前8: (命中|未含此比分)', board_line), board_line
    assert '未中' not in board_line, board_line
    assert '市热' not in board_line, board_line
