"""C. 0球~7+ 表均赔必须真值（8 档），且逐档标来源。

缺陷现场（用户实测 2026-11-29）：

    📋 [0球~7+表] available=True 均赔=0/8 比分=31项

`goal_table_payload()` 只认 `payload['tg_avg_odds']`，而它只由 `scrape_500_detail`
提供——那个函数是 unavailable 桩，所以均赔结构性恒空。市场侧（API-Football 的
`Exact Goals Number`）与竞比（竞彩官方 `SportteryTotalGoals`）明明抓到了，
一格都没进过这张表。

用户固定的来源优先级：
    市场（API-Football，白名单公司，`more 7` → `7+`）
    > 竞比（竞彩官方 SportteryTotalGoals，标「竞比」）
    > 500均（`tg_avg_odds`，第三顺位保留）

本文件钉住：
  1. 实测参考 fixture=1557480（Bet365）的 8 档逐值正确、`more 7` 落 `7+`；
  2. 三个来源逐档优先，且**绝不混成一套无标注均赔**——逐列有来源名；
  3. 守卫断言**内容**（8 个具体数值 + 每列来源），不只比长度；
  4. 无 key 安装走竞比那一路也照样出 8 档、零 API 请求、不报错；
  5. 全仓只有一个 API-Football 解析器，项数守卫基于新版内嵌 `tg_goal_table`。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
tgt = importlib.import_module('tg_goal_table')

#: 实测参考（用户给的原文，逐值手抄，不用 format 现算）。
#: fixture=1557480，公司 Bet365：
#:   [(0,'15.00'),(1,'6.50'),(2,'4.00'),(3,'4.00'),(4,'5.00'),(5,'8.00'),
#:    (6,'15.00'),('more 7','17.00')]
BET365_VALUES = [
    {'value': '0', 'odd': '15.00'},
    {'value': '1', 'odd': '6.50'},
    {'value': '2', 'odd': '4.00'},
    {'value': '3', 'odd': '4.00'},
    {'value': '4', 'odd': '5.00'},
    {'value': '5', 'odd': '8.00'},
    {'value': '6', 'odd': '15.00'},
    {'value': 'more 7', 'odd': '17.00'},
]

#: 手抄的期望 8 档（`more 7` 已并进 `7+`）。
EXPECTED_MARKET_AVG = {
    '0球': 15.0, '1球': 6.5, '2球': 4.0, '3球': 4.0,
    '4球': 5.0, '5球': 8.0, '6球': 15.0, '7+': 17.0,
}

#: 竞比那一路（竞彩官方 SportteryTotalGoals 的 8 档，`_JCZQ_TOTAL_GOALS_CODES`）。
EXPECTED_JC_AVG = {
    '0球': 9.0, '1球': 4.4, '2球': 3.3, '3球': 3.6,
    '4球': 5.6, '5球': 9.8, '6球': 17.0, '7+': 26.0,
}


def _odds_payload(bets, bookmaker='Bet365'):
    return {
        'get': 'odds', 'parameters': {'fixture': '1557480'},
        'errors': [], 'results': 1, 'paging': {'current': 1, 'total': 1},
        'response': [{
            'fixture': {'id': 1557480, 'date': '2026-11-29T12:00:00+00:00'},
            'bookmakers': [{'id': 8, 'name': bookmaker, 'bets': bets}],
        }],
    }


def _af_market_payload():
    return _odds_payload([
        {'id': 1, 'name': 'Exact Goals Number', 'values': BET365_VALUES},
    ])


# --------------------------------------------------------------------------- #
# 1. 唯一解析器：`Exact Goals Number` → 8 档，`more 7` → `7+`
# --------------------------------------------------------------------------- #
def test_market_total_goals_parse_the_reference_fixture_exactly() -> None:
    """fixture=1557480 的 8 档逐值比对（手抄常量），`more 7` 落 `7+`。"""
    markets = app.parse_api_football_markets(_af_market_payload())
    assert markets['total_goals'] == EXPECTED_MARKET_AVG
    # 8 档，不是 9 档：`more 7` 是 7+ 的另一种写法，不是第 8 个进球数 + 1。
    assert len(markets['total_goals']) == 8
    assert list(markets['total_goals']) == list(tgt.COLS)


def test_more_seven_never_becomes_its_own_column() -> None:
    """`more 7` / `over 7` / `7+` / 裸 `8` 全部并进 `7+`（同一档，不是新列）。"""
    for raw in ('more 7', 'over 7', '7+', '8', '7plus'):
        assert app._af_total_goals_key(raw) == '7+', raw
    # 7 以下的裸数字是它们自己那一档。
    for number in range(7):
        assert app._af_total_goals_key(str(number)) == f'{number}球'


def test_total_goals_parser_ignores_bogus_odds_and_never_fills_zero() -> None:
    """非法赔率是「没有」，绝不补 0（0 会被下游当成真实盘口）。"""
    markets = app.parse_api_football_markets(_odds_payload([
        {'id': 1, 'name': 'Exact Goals Number', 'values': [
            {'value': '0', 'odd': '0'},
            {'value': '1', 'odd': 'abc'},
            {'value': '2', 'odd': '1.00'},
            {'value': '3', 'odd': '4.40'},
        ]},
    ]))
    assert markets['total_goals'] == {'3球': 4.4}


def test_whitelisted_bookmaker_is_preferred_for_total_goals() -> None:
    """白名单公司优先：Pinnacle 排在 Bet365 前面时取 Pinnacle 的价。"""
    payload = {
        'response': [{
            'bookmakers': [
                {'name': 'Random Book', 'bets': [
                    {'name': 'Exact Goals Number', 'values': [{'value': '0', 'odd': '99.0'}]}]},
                {'name': 'Pinnacle', 'bets': [
                    {'name': 'Exact Goals Number', 'values': [{'value': '0', 'odd': '12.0'}]}]},
            ],
        }],
    }
    assert app.parse_api_football_markets(payload)['total_goals'] == {'0球': 12.0}


# --------------------------------------------------------------------------- #
# 2. 装配：市场 > 竞比 > 500均，逐档标来源
# --------------------------------------------------------------------------- #
def test_goal_table_payload_uses_market_8_columns_from_the_reference_fixture() -> None:
    """只给市场来源时，表就是 8/8 档，逐值等于实测参考。"""
    markets = app.parse_api_football_markets(_af_market_payload())
    built = app.goal_table_payload(
        rec={'api_football_market': {'available': True, 'total_goals': markets['total_goals']}},
        payload={},
    )
    assert built['available'] is True
    assert built['avg_columns'] == 8
    for col, expected in EXPECTED_MARKET_AVG.items():
        assert built['data']['avg'][col] == f'{expected:.2f}', col
    assert built['avg_provenance'] == {col: 'market' for col in tgt.COLS}
    assert built['avg_source_counts'] == {'market': 8, 'jc': 0, 'tg_avg': 0}


def test_jc_official_fills_8_columns_when_market_is_absent() -> None:
    """无 key 安装（市场拿不到）：竞比那一路必须照样出 8 档。"""
    built = app.goal_table_payload(
        rec={'six_market_mobile': {'total_goals_odds': {
            '0': 9.0, '1': 4.4, '2': 3.3, '3': 3.6, '4': 5.6, '5': 9.8, '6': 17.0, '7+': 26.0,
        }}},
        payload={},
    )
    assert built['available'] is True
    assert built['avg_columns'] == 8
    for col, expected in EXPECTED_JC_AVG.items():
        assert built['data']['avg'][col] == f'{expected:.2f}', col
    assert set(built['avg_provenance'].values()) == {'jc'}
    assert built['avg_source_counts'] == {'market': 0, 'jc': 8, 'tg_avg': 0}


def test_market_beats_jc_per_column_and_the_labels_say_which_is_which() -> None:
    """两套盘都给时按列取值，**逐列来源标注不同**：不许混成一套无标注均赔。"""
    built = app.goal_table_payload(
        rec={
            'api_football_market': {'total_goals': {'0球': 15.0, '1球': 6.5}},
            'six_market_mobile': {'total_goals_odds': {
                '0': 9.0, '1': 4.4, '2': 3.3, '3': 3.6, '4': 5.6, '5': 9.8, '6': 17.0, '7+': 26.0,
            }},
        },
        payload={},
    )
    assert built['available'] is True
    assert built['avg_columns'] == 8
    # 市场有的两档用市场价，其余六档用竞比价——数值与来源同时可核对。
    assert built['data']['avg']['0球'] == '15.00'
    assert built['data']['avg']['1球'] == '6.50'
    assert built['data']['avg']['2球'] == '3.30'
    assert built['avg_provenance']['0球'] == 'market'
    assert built['avg_provenance']['1球'] == 'market'
    for col in ('2球', '3球', '4球', '5球', '6球', '7+'):
        assert built['avg_provenance'][col] == 'jc', col
    assert built['avg_source_counts'] == {'market': 2, 'jc': 6, 'tg_avg': 0}


def test_tg_avg_odds_is_only_the_third_choice() -> None:
    """`tg_avg_odds`（500均）只在市场与竞比都没有的那一档补上。"""
    built = app.goal_table_payload(
        rec={
            'api_football_market': {'total_goals': {'0球': 15.0}},
            'six_market_mobile': {'total_goals_odds': {'0': 9.0, '1': 4.4}},
            'tg_avg_odds': {'avg_0': 18.05, 'avg_1': 13.7, 'avg_2': 13.66, 'avg_7plus': 40.0},
        },
        payload={},
    )
    assert built['avg_provenance'] == {
        '0球': 'market', '1球': 'jc', '2球': 'tg_avg', '7+': 'tg_avg',
    }
    assert built['avg_source_counts'] == {'market': 1, 'jc': 1, 'tg_avg': 2}
    assert built['data']['avg']['2球'] == '13.66'
    assert built['data']['avg']['7+'] == '40.00'


def test_source_note_names_the_source_of_every_column() -> None:
    """出处行逐档点名：`0球市场｜1球市场｜…`，不能只说「8/8 档」。"""
    built = app.goal_table_payload(
        rec={
            'api_football_market': {'total_goals': {'0球': 15.0}},
            'six_market_mobile': {'total_goals_odds': {'1': 4.4}},
        },
        payload={},
    )
    note = app.goal_table_source_note(built)
    assert '0球市场' in note
    assert '1球竞比' in note
    assert '2球缺' in note
    assert '合计 市场 1 档、竞比 1 档、500均 0 档' in note


def test_unavailable_reason_names_how_many_columns_each_source_gave() -> None:
    """0/8 时 reason 必须点名三个来源各给了几档，而不是一句「均赔缺」。"""
    built = app.goal_table_payload(rec={}, payload={'tg_avg_odds': {'avg_0': 18.0}})
    # 500均给了一档 → 表其实是可用的；换成完全空的三源才走不可用分支。
    assert built['available'] is True
    built = app.goal_table_payload(rec={}, payload={})
    assert built['available'] is False
    assert '市场 0 档、竞比 0 档、500均 0 档' in built['reason']


# --------------------------------------------------------------------------- #
# 3. 渲染：8 档逐值出现在三页里（比内容，不只比长度）
# --------------------------------------------------------------------------- #
def test_rendered_pages_carry_all_eight_true_values() -> None:
    """三页合计 8 个真值全部出现，且 7+ 那一格是市场价 17.00（compact 下 17）。"""
    markets = app.parse_api_football_markets(_af_market_payload())
    built = app.goal_table_payload(
        rec={'api_football_market': {'total_goals': markets['total_goals']}}, payload={},
    )
    messages = app.build_goal_table_tg_messages(built)
    assert len(messages) == 3
    first, second, third = messages
    assert '0球~2球（1/3）' in first
    assert '3球~5球（2/3）' in second
    assert '6球~7+（3/3）' in third
    assert '0球~7+ 表出处:' in first
    # 第 1 页的均赔行：15 / 6.5 / 4
    avg_row_1 = next(ln for ln in first.splitlines() if ln.strip().startswith('|   均'))
    assert [cell.strip() for cell in avg_row_1.split('|')[2:-1]] == ['15', '6.5', '4']
    # 第 2 页的均赔行：4 / 5 / 8
    avg_row_2 = next(ln for ln in second.splitlines() if ln.strip().startswith('|   均'))
    assert [cell.strip() for cell in avg_row_2.split('|')[2:-1]] == ['4', '5', '8']
    # 第 3 页的均赔行：15 / 17
    avg_row_3 = next(ln for ln in third.splitlines() if ln.strip().startswith('|   均'))
    assert [cell.strip() for cell in avg_row_3.split('|')[2:-1]] == ['15', '17']


def test_single_parser_only_one_definition_in_repo() -> None:
    """全仓只许有一个 API-Football 解析器（禁止新建第二个）。"""
    app_source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert app_source.count('def parse_api_football_markets(') == 1
    assert app_source.count('def parse_api_football_correct_score(') == 1
    # `_parse_backfill_odds_payload` 只做形状转换，不许自己再解析 bets。
    body = app_source.split('def _parse_backfill_odds_payload(', 1)[1].split('\ndef ', 1)[0]
    assert 'parse_api_football_markets(' in body
    assert "'Match Winner'" not in body
    assert "bet.get('name')" not in body


# --------------------------------------------------------------------------- #
# 4. 项数守卫：基于新版内嵌 `tg_goal_table`（有去重），不是旧兄弟模块
# --------------------------------------------------------------------------- #
def test_score_option_count_is_asserted_against_the_embedded_goal_table() -> None:
    """31 项盘口的比分项数 = 31，不是 59/34 —— 比对内嵌 `tg_goal_table` 的去重结果。

    旧兄弟模块把 `1:0` 与 `1-0` 当两项，于是同一份数据在两张表里数出两个数。
    守卫只认内嵌那一份：先把两种写法喂进去，断言 `score_options` 仍是唯一计数。
    """
    market = {f'{home}-{away}': 8.0 for home in range(4) for away in range(4)}
    jc = {key.replace('-', ':'): 9.0 for key in market}
    built = app.goal_table_payload(
        rec={
            'correct_score_page_avg': market,
            'correct_score_jc_official': jc,
        },
        payload={'api_football_market': {'total_goals': EXPECTED_MARKET_AVG}},
    )
    assert built['score_options'] == 16, built['score_options']
    # 换一种写法（同一份数据）结果不变。
    assert tgt.build_goal_table_data({'avg_0': 1.0}, market)['score_options'] == 16
    assert tgt.build_goal_table_data({'avg_0': 1.0}, jc)['score_options'] == 16


def test_embedded_goal_table_block_matches_the_sibling_module() -> None:
    """内嵌的 `tg_goal_table` 与兄弟文件逐字节一致（守卫必须量新版那一份）。"""
    sys.path.insert(0, str(ROOT / 'scripts'))
    import verify_embedded_modules as vim

    problems = [p for p in vim.verify(ROOT) if p.startswith('tg_goal_table')]
    assert problems == [], problems


# --------------------------------------------------------------------------- #
# 5. 无 key 安装：零 API 请求、不报错、竞比 8 档照出
# --------------------------------------------------------------------------- #
def test_no_key_install_still_produces_eight_columns_from_jc(monkeypatch) -> None:
    """没有 API-Football key：0 次请求，竞比那一路 8 档照出，且不抛异常。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    calls: list[str] = []

    def _boom(*args, **kwargs):  # pragma: no cover - 不该被调用
        calls.append('called')  # 记下来：这条断言失败就是闸门被拆了

    monkeypatch.setattr(app.requests, 'get', _boom)
    built = app.goal_table_payload(
        rec={'six_market_mobile': {'total_goals_odds': {
            '0': 9.0, '1': 4.4, '2': 3.3, '3': 3.6, '4': 5.6, '5': 9.8, '6': 17.0, '7+': 26.0,
        }}},
        payload={},
    )
    assert calls == []
    assert built['available'] is True
    assert built['avg_columns'] == 8
    assert app.goal_table_source_note(built).count('竞比') >= 2
