"""B. 显示审计守卫：API-Football 抓到的每个点都必须出现在 TG 报告里。

缺陷现场：`analyze_match` 里有两处抓 API-Football。

  1. 抓取循环早段的一次「四项市场」请求（波胆 / 1x2 / 亚盘 / 大小球）。它拿到的
     四个值随后被澳客那一段**逐个覆盖**（`odds_correct_score = {}`、
     `asian_handicap = None`、`ou_line = None`、`odds_1x2_dict = {}`），只有三个
    字符串活了下来——而它们只进提示词与日志。**报告里一个字都看不到。**
  2. `【市场主源】`那一段。波胆进了 31 表；1x2 / 亚盘 / 大小球 / 总进球记在
     `api_football_market`。六盘口事实板已删除；本场取到的报价由
     `format_api_football_match_data_tg_lines` 列在「本场已用」之下。

本文件把结论钉成可执行断言：

  * 抓取点只留一处（重复的那次已删）；
  * 三项市场的「外盘」附注行随六盘口事实板一起删除（该段已整段下线）；
    抓取点、总进球 8 档进 0球~7+ 表、记录→payload 折叠这三条仍然成立；
  * 总进球 8 档出现在 0球~7+ 表的均赔行与出处行；
  * 死参数（`api_football_odds_response`，一直是 `{'response': []}`）已删除。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
pipe = importlib.import_module('blade_deepseek_pipeline')

DA = pipe.DeepSeekAnalyzer
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

#: 六盘口事实板里，API-Football 三项市场对应的盘口键。
AF_BOARD_KEYS = ('odds_1x2', 'asian_handicap', 'ou_line', 'total_goals_odds')

AF_BOARDS = {
    'available': True,
    'bookmaker': 'Bet365',
    'match_winner': {'Home': 2.1, 'Draw': 3.4, 'Away': 3.6},
    'asian_handicap': -0.25,
    'asian_handicap_label': '-0.25',
    'ou_line': 2.5,
    'ou_over': 1.95,
    'ou_under': 1.85,
    'total_goals': {'0球': 15.0, '1球': 6.5, '2球': 4.0, '3球': 4.0,
                    '4球': 5.0, '5球': 8.0, '6球': 15.0, '7+': 17.0},
}


# --------------------------------------------------------------------------- #
# 1. 抓取点唯一：重复的那次请求已删
# --------------------------------------------------------------------------- #
def test_only_one_api_football_odds_fetch_point_remains_in_analyze_match() -> None:
    """`analyze_match` 里 `fetch_api_football_odds` 只出现一次。

    反证：把早段那段请求加回去 → 计数变 2 → 红。那一段拿到的四个值会在 400 行后
    被澳客逐个覆盖，等于每个 fixture 白烧一次配额且报告里看不见。
    """
    body = APP_SOURCE.split('def analyze_match(', 1)[1]
    # 只截到下一个顶层 def，避免把后面的函数算进来。
    body = body.split('\ndef ', 1)[0]
    assert body.count('fetch_api_football_odds(') == 1, body.count('fetch_api_football_odds(')


def test_the_dead_early_fetch_block_is_gone() -> None:
    """早段的四项市场请求（`_af_markets_fixture`）与它的四个覆盖型赋值已删除。"""
    assert '_af_markets_fixture' not in APP_SOURCE
    assert '[API-Football 市场] fixture=' not in APP_SOURCE
    # 那次请求的三个「只进日志」的字符串不再由它产生。
    assert 'odds_handicap_str = (\n                f"主{_af_markets' not in APP_SOURCE


def test_dead_api_football_odds_response_parameter_is_removed() -> None:
    """`api_football_odds_response` 从来没被读过（恒为 `{'response': []}`），已删。"""
    assert 'api_football_odds_response' not in APP_SOURCE


def test_odds_res_placeholder_is_gone_from_the_realtime_path() -> None:
    """实时链路里的 `odds_res = {'response': []}` 占位已删（它是死代码的化石）。"""
    body = APP_SOURCE.split('def analyze_match(', 1)[1].split('\ndef ', 1)[0]
    assert "odds_res = {'response': []}" not in body


# --------------------------------------------------------------------------- #
# 2. 三项市场 + 总进球：真的出现在报告段落里
# --------------------------------------------------------------------------- #
def test_six_market_fact_board_is_gone_from_the_report_surface() -> None:
    """六盘口事实板已按用户要求整段删除（删代码，不是隐藏开关）。

    原来那 5 条守卫断言的是这一节的逐行渲染（外盘附注、六行固定内容、
    总进球档位中文名）。功能删除后它们只能断言一个不存在的函数，所以连同功能
    一起删除；**没有**因此放宽任何仍然有效的断言——API-Football 抓取点、
    总进球 8 档进 0球~7+ 表、记录→payload 折叠这三组守卫都原样保留在上面与下面。
    """
    assert not hasattr(DA, 'format_six_market_fact_lines')
    assert not hasattr(DA, '_format_api_football_board_lines')
    assert 'format_six_market_fact_lines' not in APP_SOURCE
    # 只允许剩下「已删除」这类迁移说明；功能性的段名与函数名一律不许出现。
    residue = [
        ln for ln in APP_SOURCE.splitlines()
        if '六盘口事实板' in ln and '已按用户要求整段删除' not in ln
    ]
    assert not residue, residue
    assert 'format_six_market_fact_lines' not in APP_SOURCE



# --------------------------------------------------------------------------- #
# 3. 记录 → payload：抓到的必须进报告的读取路径
# --------------------------------------------------------------------------- #
def test_record_boards_are_folded_into_the_report_payload() -> None:
    """`six_market_mobile` 与 `api_football_market`/`tg_avg_odds` 都随 payload 走。"""
    rec = {
        'six_market_mobile': {'api_football_boards': dict(AF_BOARDS), 'total_goals_odds': {'0': 9.0}},
        'api_football_market': {'available': True, 'total_goals': {'0球': 15.0}},
        'tg_avg_odds': {'avg_0': 18.05},
    }
    payload = app._fold_record_boards_into_payload({}, rec)
    assert payload['six_market_mobile']['api_football_boards']['bookmaker'] == 'Bet365'
    assert payload['api_football_market']['total_goals'] == {'0球': 15.0}
    assert payload['tg_avg_odds'] == {'avg_0': 18.05}


def test_goal_table_reads_the_market_board_through_the_payload() -> None:
    """报告阶段只拿到 payload 时，0球~7+ 表仍能读到市场 8 档。"""
    rec = {
        'api_football_market': {'available': True, 'total_goals': dict(AF_BOARDS['total_goals'])},
    }
    payload = app._fold_record_boards_into_payload({}, rec)
    built = app.goal_table_payload(rec, payload)
    assert built['available'] is True
    assert built['avg_columns'] == 8
    assert built['data']['avg']['7+'] == '17.00'


def test_500_tg_avg_odds_is_written_back_to_the_record() -> None:
    """500 网总进球均赔必须落进 rec（以前只 print 一行就丢了）。"""
    body = APP_SOURCE.split("tg_avg_odds = data_500.get('tg_avg_odds', {})", 1)[1]
    body = body.split('def ', 1)[0]
    assert "rec['tg_avg_odds'] = dict(tg_avg_odds)" in body


# --------------------------------------------------------------------------- #
# 4. 唯一解析器：回填路径也只做形状转换
# --------------------------------------------------------------------------- #
def test_backfill_path_delegates_to_the_single_parser() -> None:
    """`_parse_backfill_odds_payload` 是统一解析的薄封装（没有第二份 bets 循环）。"""
    body = APP_SOURCE.split('def _parse_backfill_odds_payload(', 1)[1].split('\ndef ', 1)[0]
    assert 'parse_api_football_markets(' in body
    assert "bet.get('name')" not in body
    # 它仍然产出特征向量要的那几个键。
    for key in ('opening_1x2', 'instant_1x2', 'asian_handicap', 'ou_line'):
        assert f"'{key}'" in body
