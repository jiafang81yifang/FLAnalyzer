"""B. 显示审计守卫：API-Football 抓到的每个点都必须出现在 TG 报告里。

缺陷现场：`analyze_match` 里有两处抓 API-Football。

  1. 抓取循环早段的一次「四项市场」请求（波胆 / 1x2 / 亚盘 / 大小球）。它拿到的
     四个值随后被澳客那一段**逐个覆盖**（`odds_correct_score = {}`、
     `asian_handicap = None`、`ou_line = None`、`odds_1x2_dict = {}`），只有三个
    字符串活了下来——而它们只进提示词与日志。**报告里一个字都看不到。**
  2. `【市场主源】`那一段。波胆进了 31 表；1x2 / 亚盘 / 大小球只写在
     `api_football_market` 这个记录字段里，没有任何渲染点读它。

本文件把结论钉成可执行断言：

  * 抓取点只留一处（重复的那次已删）；
  * 三项市场在六盘口事实板里各出现一行 `外盘（公司名）`，且**不覆盖**澳客那行；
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
def test_six_market_board_shows_every_api_football_board_it_has() -> None:
    """1x2 / 亚盘 / 大小球 / 总进球 各有一行 `外盘（Bet365）`，数值逐项可核对。"""
    src = {'six_market_mobile': {'api_football_boards': dict(AF_BOARDS)}}
    lines = DA.format_six_market_fact_lines(src, {'boards': []})
    text = '\n'.join(lines)
    assert '外盘（Bet365）：主胜=2.1 平=3.4 客胜=3.6' in text
    assert '外盘（Bet365）：让球 -0.25' in text
    assert '外盘（Bet365）：大 2.5（1.95） / 小 2.5（1.85）' in text
    assert '外盘（Bet365）：0球=15 1球=6.5 2球=4 3球=4 4球=5 5球=8 6球=15 7+=17' in text


def test_api_football_rows_do_not_overwrite_the_okooo_rows() -> None:
    """澳客那行照旧，外盘另起一行：两套盘口不混成一行。"""
    src = {
        'asian_handicap': -0.5,
        'six_market_mobile': {'api_football_boards': dict(AF_BOARDS)},
    }
    lines = DA.format_six_market_fact_lines(src, {'boards': []})
    idx_okooo = next(i for i, ln in enumerate(lines) if ln.startswith('  亚盘让球：'))
    assert '-0.5' in lines[idx_okooo]
    assert '外盘（Bet365）：让球 -0.25' in lines[idx_okooo + 1]


def test_api_football_boards_help_when_only_the_market_side_has_data() -> None:
    """澳客那块缺、API-Football 有：`无数据` 行后面紧跟外盘行，不是一片空白。"""
    src = {'six_market_mobile': {'api_football_boards': dict(AF_BOARDS)}}
    lines = DA.format_six_market_fact_lines(src, {'boards': []})
    idx = next(i for i, ln in enumerate(lines) if ln.startswith('  大小球：'))
    assert '无数据（原因：' in lines[idx]
    assert '外盘（Bet365）：大 2.5' in lines[idx + 1]


def test_no_api_football_boards_means_no_extra_lines() -> None:
    """一家都没有时不追加任何行（六盘口仍恰好六行）。"""
    lines = DA.format_six_market_fact_lines({'six_market_mobile': {}}, {'boards': []})
    assert len(lines) == 1 + len(DA.SIX_MARKET_BOARDS)
    assert not any('外盘' in ln for ln in lines)


def test_total_goals_board_keys_are_not_rendered_as_unknown_fields() -> None:
    """总进球盘的键是进球档位，不许印成「未登记字段（0）」。"""
    lines = DA.format_six_market_fact_lines(
        {'total_goals_odds': {'0': 3.1, '7+': 22.0}}, {'boards': []},
    )
    text = '\n'.join(lines)
    assert '未登记字段' not in text
    assert '0球=3.1' in text and '7+=22' in text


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
