"""联赛名从**已经抓到**的盈亏页 title 回填，让三重确认的第三重真的能成立。

缺陷链（43 场连跑日志）：

    ↳ [22/43] 正在精算 [竞彩-周日005] 海伦芬 vs 坎布尔 (联赛:竞彩赛事)...

`竞彩赛事` 是 `aligned_item` 的默认值，不是联赛。它去 `league_map.json` 查必然查不到，
于是每场都退化成「按日期取全量」，每场都打一条「不写入映射表」，`fixture_id_map`
因此永远写不进去、每场都要重新走一次 API 匹配（白烧配额）。

真实联赛名本来就在同一场的必发盈亏日志里：

    📡 [必发盈亏] 手机盈亏页: HTTP=200 bytes=15316 title=交易盈亏-海伦芬vs坎布尔【荷甲】-澳客

所以修法只有两件事：从**已有的** title 里正则取 `【…】`，再在记录里把占位符换成它。
本文件不联网：`parse_league_from_title` 是纯函数，回填逻辑与 `_api_football_league_spec`
都用构造的数据跑。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
okooo = importlib.import_module('okooo_mobile_cs')
af = importlib.import_module('api_football_fixtures')
fmap = importlib.import_module('fixture_id_map')

#: 实机 43 场日志里出现过的五种写法，逐条对应一份真实 title。
REAL_TITLES = {
    'J联赛': '交易盈亏-广岛三箭vs大阪钢巴【J联赛】-澳客',
    'K联赛': '交易盈亏-蔚山现代vs全北现代【K联赛】-澳客',
    '澳超': '交易盈亏-墨尔本城vs悉尼FC【澳超】-澳客',
    '荷甲': '交易盈亏-海伦芬vs坎布尔【荷甲】-澳客',
    '意甲': '交易盈亏-国际米兰vs尤文图斯【意甲】-澳客',
}


# --------------------------------------------------------------------------- #
# 1. 纯函数：只从 title 里取名字，不查表
# --------------------------------------------------------------------------- #
def test_parse_league_from_title_reads_the_five_real_titles() -> None:
    """五种实机 title 都必须取到联赛名（43 场里能看到的全部写法）。"""
    for expected, title in REAL_TITLES.items():
        assert okooo.parse_league_from_title(title) == expected, title


@pytest.mark.parametrize('title', ['', None, 0, [], {}, '交易盈亏-海伦芬vs坎布尔-澳客'])
def test_parse_league_from_title_returns_empty_without_brackets(title) -> None:
    """没有 `【】` 或 title 为空/非字符串 → 空串，不猜。"""
    assert okooo.parse_league_from_title(title) == ''


@pytest.mark.parametrize(
    'title',
    [
        '交易盈亏-海伦芬vs坎布尔【澳客】-澳客',
        '【交易盈亏】海伦芬vs坎布尔',
        '交易盈亏-海伦芬vs坎布尔【】-澳客',
        '交易盈亏-海伦芬vs坎布尔【   】-澳客',
        # 占位符本身不是联赛名：回填成它等于没回填。
        '交易盈亏-海伦芬vs坎布尔【竞彩赛事】-澳客',
        # 超过 20 字的是整段标题，不是联赛名。
        '交易盈亏-海伦芬vs坎布尔【一二三四五六七八九十一二三四五六七八九十一】-澳客',
    ],
)
def test_parse_league_from_title_rejects_noise(title) -> None:
    """噪声（站点名/区块名/空/占位符/超长）一律返回空串。"""
    assert okooo.parse_league_from_title(title) == ''


def test_parse_league_from_title_strips_whitespace_inside_brackets() -> None:
    """`【 荷甲 】` 取到 `荷甲`——空白不该跟着名字走。"""
    assert okooo.parse_league_from_title('交易盈亏-海伦芬vs坎布尔【 荷甲 】-澳客') == '荷甲'


def test_parse_league_from_title_does_not_consult_league_map() -> None:
    """名字在表里查不到也照原样返回：查表是下游的事，不是这里的事。"""
    assert okooo.parse_league_from_title('交易盈亏-某队vs某队【不存在的联赛】-澳客') == '不存在的联赛'


# --------------------------------------------------------------------------- #
# 2. 回填优先级：真值优先，绝不覆盖已确认的联赛名
# --------------------------------------------------------------------------- #
def test_backfill_replaces_placeholder_and_names_its_source(capsys) -> None:
    """占位符 → 真名，并打一行点名来源与原始值。"""
    rec = {'league': '竞彩赛事'}
    got = app._backfill_league_from_title(rec, REAL_TITLES['荷甲'])
    assert got == '荷甲'
    assert rec['league'] == '荷甲'
    out = capsys.readouterr().out
    assert '🈯 [联赛] 从澳客盈亏页 title 回填：荷甲（原值=竞彩赛事）' in out, out


def test_backfill_replaces_empty_league(capsys) -> None:
    """空值同样回填，原值记为「空」。"""
    rec = {'league': ''}
    assert app._backfill_league_from_title(rec, REAL_TITLES['意甲']) == '意甲'
    assert rec['league'] == '意甲'
    out = capsys.readouterr().out
    assert '回填：意甲（原值=空）' in out, out


def test_backfill_never_overwrites_a_confirmed_league(capsys) -> None:
    """`英超` + title 里是荷甲 → 保持英超，且一个字都不打印。"""
    rec = {'league': '英超'}
    got = app._backfill_league_from_title(rec, REAL_TITLES['荷甲'])
    assert got == ''
    assert rec['league'] == '英超'
    assert capsys.readouterr().out == ''


def test_backfill_is_silent_when_title_has_no_league(capsys) -> None:
    """title 里没有 `【…】` → 不动记录，也不打印。"""
    rec = {'league': '竞彩赛事'}
    assert app._backfill_league_from_title(rec, '交易盈亏-海伦芬vs坎布尔-澳客') == ''
    assert rec['league'] == '竞彩赛事'
    assert capsys.readouterr().out == ''


def test_backfill_from_record_reads_the_pack_title_not_the_network(capsys) -> None:
    """记录里已抓到的 `mobile_exchange_pnl.source_report.title` 就够，无需新抓页面。"""
    rec = {
        'league': '竞彩赛事',
        'mobile_exchange_pnl': {
            'available': True,
            'source_report': {'title': REAL_TITLES['K联赛']},
        },
    }
    m_obj = {'league': '竞彩赛事'}
    got = app._backfill_league_from_record_pnl(rec, m_obj)
    assert got == 'K联赛'
    assert rec['league'] == 'K联赛'
    assert m_obj['league'] == 'K联赛'
    out = capsys.readouterr().out
    # 两个持有者各写一次，但日志只打一行。
    assert out.count('🈯 [联赛]') == 1, out


def test_backfill_from_record_keeps_a_confirmed_league_on_the_other_holder(capsys) -> None:
    """`rec` 是占位符、`m_obj` 已是真名 → `m_obj` 不被覆盖，只回填 `rec`。"""
    rec = {'league': '竞彩赛事', 'mobile_exchange_pnl': {'source_report': {'title': REAL_TITLES['澳超']}}}
    m_obj = {'league': '英超'}
    assert app._backfill_league_from_record_pnl(rec, m_obj) == '澳超'
    assert rec['league'] == '澳超'
    assert m_obj['league'] == '英超'


def test_backfill_from_record_is_a_noop_without_a_pack(capsys) -> None:
    """没有盈亏包 → 什么都不做（不联网、不猜）。"""
    rec = {'league': '竞彩赛事'}
    assert app._backfill_league_from_record_pnl(rec, {'league': '竞彩赛事'}) == ''
    assert rec['league'] == '竞彩赛事'
    assert capsys.readouterr().out == ''


# --------------------------------------------------------------------------- #
# 2.5 调用点：`scrape_betfair_profit_loss` 用**这一页**的 title 回填
# --------------------------------------------------------------------------- #
PNL_HTML = (
    '<html><head><title>交易盈亏-海伦芬vs坎布尔【荷甲】-澳客</title></head><body>'
    '<section class="exchange-box"><div class="exchange-title">竞足保存盈亏</div>'
    '<table><tr><td>胜</td><td>2.10</td><td>1,234</td><td>56,789</td></tr>'
    '<tr><td>平</td><td>3.40</td><td>987</td><td>-12,345</td></tr>'
    '<tr><td>负</td><td>3.60</td><td>654</td><td>7,890</td></tr></table></section>'
    '</body></html>'
)


class _PnlResp:
    status_code = 200

    def __init__(self, html: str) -> None:
        self.content = html.encode('utf-8')
        self.headers: dict[str, str] = {}
        self.encoding = 'utf-8'
        self.text = html


def _stub_pnl_routes(monkeypatch, html: str = PNL_HTML) -> None:
    """把这一页的 HTTP 换成本地构造的响应：不联网，但走真实的解析与回填路径。"""
    monkeypatch.setattr(app, '_okooo_http_routes', lambda: [app._DIRECT_PROXIES])
    monkeypatch.setattr(app.requests, 'get', lambda *a, **k: _PnlResp(html))
    # 后面两个数据源（桌面页 / 足彩网）与本次断言无关，短路掉。
    monkeypatch.setattr(app, '_http_get_with_routes', lambda *a, **k: None)
    monkeypatch.setattr(app, '_SIX_STAGE_PRINTS', set())


def test_pnl_call_writes_the_parsed_league_back_into_match_info(monkeypatch, capsys) -> None:
    """占位符 + title 有荷甲 → `match_info['league']` 变成 `荷甲`，并打一行点名来源。"""
    _stub_pnl_routes(monkeypatch)
    info = {'cn_name': '海伦芬 vs 坎布尔', 'okooo_match_id': '1341682', 'league': '竞彩赛事'}
    app.scrape_betfair_profit_loss(info)
    assert info['league'] == '荷甲'
    out = capsys.readouterr().out
    assert '🈯 [联赛] 从澳客盈亏页 title 回填：荷甲（原值=竞彩赛事）' in out, out


def test_pnl_call_does_not_overwrite_a_confirmed_league(monkeypatch, capsys) -> None:
    """`英超` + title 有荷甲 → 保持英超，且不打印回填行（真值不被覆盖）。"""
    _stub_pnl_routes(monkeypatch)
    info = {'cn_name': '海伦芬 vs 坎布尔', 'okooo_match_id': '1341682', 'league': '英超'}
    app.scrape_betfair_profit_loss(info)
    assert info['league'] == '英超'
    assert '🈯 [联赛]' not in capsys.readouterr().out


def test_pnl_call_parses_the_full_title_not_the_40_char_log_slice(monkeypatch, capsys) -> None:
    """队名很长时 40 字日志切片会切掉 `【】`；解析必须用完整 title。

    这份 title 的 `【意甲】` 在第 47 个字上——`[:40]` 一定切不到它。用完整 title
    解析才拿得到名字，这正是本用例要钉住的那一点。
    """
    long_title = (
        '交易盈亏-' + '甲乙丙丁戊己庚辛壬癸' * 2 + 'vs' + '子丑寅卯辰巳午未申酉' * 2 + '【意甲】-澳客'
    )
    assert long_title.index('【') > 40, long_title
    html = (
        f'<html><head><title>{long_title}</title></head><body>'
        '<section class="exchange-box">'
        '<div class="exchange-title">竞足保存盈亏</div><table>'
        '<tr><td>胜</td><td>2.10</td><td>1,234</td><td>56,789</td></tr>'
        '</table></section></body></html>'
    )
    _stub_pnl_routes(monkeypatch, html)
    info = {'cn_name': '海伦芬 vs 坎布尔', 'okooo_match_id': '1341682', 'league': '竞彩赛事'}
    app.scrape_betfair_profit_loss(info)
    assert info['league'] == '意甲'
    assert '回填：意甲' in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# 3. 端到端：回填后 `_api_football_league_spec` 真的拿到 (88, 2026, '荷甲')
# --------------------------------------------------------------------------- #
def test_league_spec_returns_88_for_heerenveen_after_backfill(monkeypatch, capsys) -> None:
    """回填前是 (None, None, '竞彩赛事')；回填后是 (88, 2026, '荷甲')。"""
    rec = {'league': '竞彩赛事'}
    assert app._api_football_league_spec(rec, {}) == (None, None, '竞彩赛事')

    app._backfill_league_from_title(rec, REAL_TITLES['荷甲'])
    assert app._api_football_league_spec(rec, {}) == (88, 2026, '荷甲')
    assert '🈯 [联赛]' in capsys.readouterr().out


def test_league_spec_return_contract_is_unchanged_for_unknown_league() -> None:
    """返回契约不变：查不到仍是三元组 `(None, None, 名字)`，不是二元组、不抛错。"""
    assert app._api_football_league_spec({'league': '不存在的联赛'}, {}) == (
        None, None, '不存在的联赛',
    )
    assert app._api_football_league_spec({}, {}) == (None, None, '')


def test_backfilled_league_lets_the_third_confirmation_hold(tmp_path, monkeypatch, capsys) -> None:
    """回填后三重确认成立：映射表**真的**被写入，而不是每场重建。

    以前联赛恒为占位符 → `league_id is None` → 永远走「不写入」那条分支。
    这里用荷甲（id=88）跑一遍第 2 级匹配，断言 `fixture_id_map` 落盘。
    """
    kickoff_cn = '2026-11-29 20:00'
    kickoff_utc = '2026-11-29T12:00:00+00:00'
    fixtures = [{
        'fixture': {'id': 1570479, 'date': kickoff_utc, 'timestamp': 1795953600},
        'league': {'id': 88, 'name': 'Eredivisie', 'season': 2026},
        'teams': {'home': {'id': 1, 'name': 'Heerenveen'}, 'away': {'id': 2, 'name': 'Cambuur'}},
    }]

    class _Resp:
        status_code = 200

        @staticmethod
        def json():
            return {'response': fixtures}

    def _fetch(url, headers=None, timeout=None, params=None, **kwargs):
        return _Resp()

    map_file = tmp_path / 'fixture_id_map.json'
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', 'a' * 31 + 'b')
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', True)
    monkeypatch.setattr(app, '_API_FOOTBALL_SCHEDULE_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_FIXTURE_MATCH_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    monkeypatch.setattr(app, '_LEAGUE_UNMAPPED_LOGGED', set())

    rec = {
        'home_team': '海伦芬',
        'away_team': '坎布尔',
        'time': kickoff_cn,
        'league': '竞彩赛事',
        'okooo_match_id': '1341682',
        'mobile_exchange_pnl': {'source_report': {'title': REAL_TITLES['荷甲']}},
    }
    app._backfill_league_from_record_pnl(rec, {})
    assert rec['league'] == '荷甲'

    got = app.api_football_fixture_for_auto(rec, {}, fetch=_fetch, map_file=map_file)
    assert got == '1570479'
    saved = json.loads(map_file.read_text(encoding='utf-8'))
    assert saved['fixtures']['okooo:1341682']['fixture_id'] == '1570479'
    assert saved['fixtures']['okooo:1341682']['league'] == '荷甲'
    out = capsys.readouterr().out
    assert '已写入映射表' in out, out
    assert '联赛名未取到' not in out, out


# --------------------------------------------------------------------------- #
# 4. 两句缺口措辞（占位符 / 真名不在表里）各一条断言
# --------------------------------------------------------------------------- #
def test_placeholder_league_reports_missing_name_not_missing_table_entry() -> None:
    """占位符 → 第一句：说「联赛名未取到」，不说「不在 league_map.json」。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    anchor = '联赛名未取到（占位符「{LEAGUE_PLACEHOLDER}」）'
    assert anchor in source
    index = source.index(anchor)
    # 只看占位符这一条 print(...) 自己，别把后面 else 分支的措辞算进来。
    window = source[index: source.index('else:', index)]
    assert '请补充' not in window, window
    assert '不在 league_map.json' not in window, window


def test_real_league_missing_from_map_asks_to_extend_the_table() -> None:
    """真名不在表里 → 第二句：点名联赛名，并写「请补充到 knowledge_base/league_map.json」。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    anchor = '联赛「{league_name}」不在 league_map.json'
    assert anchor in source
    index = source.index(anchor)
    assert '{league_name}' in source[index: index + 40]
    window = source[index: index + 500]
    assert '请补充到 knowledge_base/league_map.json' in window, window
    # 真名不缺，就不许说成「联赛名未取到」。
    assert '联赛名未取到' not in window, window


def test_two_gap_wordings_are_distinguished_by_the_helper() -> None:
    """判定入口只有一个：占位符/空 → True；真名 → False。"""
    assert app._league_name_missing('竞彩赛事') is True
    assert app._league_name_missing('') is True
    assert app._league_name_missing(None) is True
    assert app._league_name_missing('荷甲') is False
    assert app.LEAGUE_PLACEHOLDER == '竞彩赛事'


# --------------------------------------------------------------------------- #
# 5. 知识库补 `J联赛`：id=98，与 `日职` / `J1联赛` 同联赛
# --------------------------------------------------------------------------- #
def test_league_map_knows_j_league() -> None:
    """`J联赛` 与 `日职` / `J1联赛` 必须指向同一个 API-Football 联赛 id=98。"""
    table = af.load_league_map()
    assert table['J联赛']['id'] == 98, table.get('J联赛')
    assert table['J联赛']['season'] == 2026
    assert table['J联赛'] == table['J1联赛'] == table['日职']


def test_league_map_file_keeps_its_document_shape() -> None:
    """补一条不许改错层级：`leagues` 仍在顶层文档里，其余键原样保留。"""
    raw = json.loads((ROOT / 'knowledge_base' / 'league_map.json').read_text(encoding='utf-8'))
    assert set(raw) == {'schema_version', 'kind', 'note', 'leagues'}
    assert raw['schema_version'] == 1
    assert raw['kind'] == 'league_map'
    assert raw['leagues']['J联赛'] == {'id': 98, 'season': 2026}


def test_log_title_examples_all_resolve_through_the_map() -> None:
    """43 场里可见的五种写法，除 `J联赛` 外本来就在表里；五种都要能取到 id。"""
    table = af.load_league_map()
    for name in REAL_TITLES:
        assert name in table, name
        assert isinstance(table[name].get('id'), int), name
    assert table['荷甲']['id'] == 88
    assert table['意甲']['id'] == 135
    assert table['K联赛']['id'] == 292
    assert table['澳超']['id'] == 188
    assert table['J联赛']['id'] == 98


def test_fixture_id_map_entry_is_only_written_with_a_real_league(tmp_path) -> None:
    """边界：三重确认规则没被放宽——联赛真名缺失时仍然不写映射表。"""
    map_file = tmp_path / 'fixture_id_map.json'
    assert not map_file.exists()
    assert fmap.load_map(map_file) == {}
