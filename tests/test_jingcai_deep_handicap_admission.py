"""让 2 / 让 3 必须进在售名单，并且让球整数要留在场次上。

两条旧缺口：

* 手机卡片只要出现一枚 `ctrl_not_sale` 就把整场标成未开售。让 2、让 3
  经常只开让球胜平负，胜平负整组未开售，场次因此进不了建场。
* 让球数只在桌面 `data-rq` 上用 `int()` 读。`-2.0` / 「让2球」会抛掉，
  手机卡片上的 `data-v="-2"` / `"-3"` 根本不读。

符号：主让为负。±1 的场次仍按原规则进。两边玩法都未开售的场次仍不进。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault('BLADE_HEADLESS', '1')
os.environ.setdefault('OKOOO_ROUTE', 'direct')

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app_v84_hermes as app  # noqa: E402
import okooo_jczq_scraper as scraper  # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures'
LIST_FIXTURE = FIXTURES / 'okooo_jczq_list_20261126.html'
NOW = datetime(2026, 12, 17, 12, 0)


def _card(mid: str, no: str, home: str, away: str, line: str, *, wdl_open: bool, rq_open: bool) -> str:
    def opts(open_sale: bool, labels: str) -> str:
        cls = 'ctrl_betopt' if open_sale else 'ctrl_betopt ctrl_not_sale'
        return ''.join(
            f'<div class="{cls}"><p class="ctrl_txt">{ch}</p><p class="ctrl_odds">1.80</p></div>'
            for ch in labels
        )
    return f'''
    <div class="clearfix center listItem ctrl_eachmatch jsMatchItem" data-mid="1">
      <p class="xuhao">{no}</p>
      <time class="timetxt">18:00</time>
      <a class="liansai" href="/saishi/1/">联赛</a>
      <a href="/match/history.php?MatchID={mid}">析</a>
      <a href="/match/odds.php?MatchID={mid}">赔</a>
      <div href="/match/note.php?MatchID={mid}">态度</div>
      <div matchid="{mid}"></div>
      <em class="ctrl_homename">{home}</em>
      <span class="zVS">VS</span>
      <em class="ctrl_awayname">{away}</em>
      <div class="ctrl_betway_wrap" betway="0">
        <em class="rangqiu">0</em>
        {opts(wdl_open, '胜平负')}
      </div>
      <div class="ctrl_betway_wrap" betway="1">
        <em class="rangqiu" data-type="rangfen" data-v="{line}">{line}</em>
        {opts(rq_open, '胜平负')}
      </div>
    </div>
    '''


def _page() -> str:
    cards = [
        _card('9102', '四011', '让二主', '让二客', '-2', wdl_open=False, rq_open=True),
        _card('9103', '四012', '让三主', '让三客', '-3', wdl_open=False, rq_open=True),
        _card('9202', '四013', '受二主', '受二客', '+2', wdl_open=False, rq_open=True),
        _card('9203', '四014', '受三主', '受三客', '+3', wdl_open=True, rq_open=True),
        _card('9001', '四015', '让一主', '让一客', '-1', wdl_open=True, rq_open=True),
        _card('9000', '四016', '平手主', '平手客', '0', wdl_open=True, rq_open=True),
        _card('9099', '四017', '双关主', '双关客', '-2', wdl_open=False, rq_open=False),
    ]
    return '<div class="jsContentBar">12-17 周四</div>' + ''.join(cards)


def test_parse_accepts_integer_lines_of_two_and_three():
    assert app._parse_jc_handicap_int('-2') == -2
    assert app._parse_jc_handicap_int('+3') == 3
    assert app._parse_jc_handicap_int('-2.0') == -2
    assert app._parse_jc_handicap_int('让2球') == -2
    assert app._parse_jc_handicap_int('让3球') == -3
    assert app._parse_jc_handicap_int('两球') == -2
    assert app._parse_jc_handicap_int('三球') == -3
    assert app._parse_jc_handicap_int('受让2球') == 2
    assert app._parse_jc_handicap_int('0') == 0
    assert app._parse_jc_handicap_int('-1') == -1


def test_desktop_data_rq_keeps_two_and_three():
    html = '''
    <div data-mid="1" data-ordercn="周四011" data-hname="甲" data-aname="乙" data-rq="-2"></div>
    <div data-mid="2" data-ordercn="周四012" data-hname="丙" data-aname="丁" data-rq="-3"></div>
    <div data-mid="3" data-ordercn="周四013" data-hname="戊" data-aname="己" data-rq="让2球"></div>
    <div data-mid="4" data-ordercn="周四014" data-hname="庚" data-aname="辛" data-rq="-2.0"></div>
    <div data-mid="5" data-ordercn="周四015" data-hname="壬" data-aname="癸" data-rq="+3"></div>
    <div data-mid="6" data-ordercn="周四016" data-hname="子" data-aname="丑" data-rq="0"></div>
    '''
    mapped = app.fetch_okooo_jingcai_match_map(html=html)
    assert mapped['周四011']['jc_handicap_int_okooo'] == -2
    assert mapped['周四012']['jc_handicap_int_okooo'] == -3
    assert mapped['周四013']['jc_handicap_int_okooo'] == -2
    assert mapped['周四014']['jc_handicap_int_okooo'] == -2
    assert mapped['周四015']['jc_handicap_int_okooo'] == 3
    assert mapped['周四016']['jc_handicap_int_okooo'] == 0


def test_sale_status_suffix_is_not_stored_on_the_team_name():
    """客队节点写成「红色小鬼 未开售」时，队名去掉后缀，开售状态仍看玩法按钮。"""
    page = (
        '<div class="jsContentBar">12-17 周四</div>'
        + _card('9301', '四018', '摩纳哥', '红色小鬼 未开售', '-1', wdl_open=False, rq_open=True)
        + _card('9302', '四019', '根特', '[周四019 未开售] 库普斯', '-2', wdl_open=False, rq_open=False)
    )
    rows = app.fetch_okooo_mobile_jingcai_board(html=page, now=NOW)
    by_id = {row['okooo_match_id']: row for row in rows}
    assert by_id['9301']['sale_status'] == '已开售'
    assert by_id['9301']['away_team'] == '红色小鬼'
    assert by_id['9301']['home_team'] == '摩纳哥'
    assert '未开售' not in by_id['9301']['away_team']
    assert by_id['9302']['sale_status'] == '未开售'
    assert by_id['9302']['away_team'] == '库普斯'


def test_mobile_board_admits_handicap_two_and_three_when_wdl_is_closed():
    rows = app.fetch_okooo_mobile_jingcai_board(html=_page(), now=NOW)
    by_id = {row['okooo_match_id']: row for row in rows}
    assert set(by_id) >= {'9102', '9103', '9202', '9203', '9001', '9000', '9099'}
    for mid, line in (('9102', -2), ('9103', -3), ('9202', 2), ('9203', 3), ('9001', -1), ('9000', 0)):
        assert by_id[mid]['sale_status'] == '已开售', mid
        assert by_id[mid]['jc_handicap_int'] == line
    assert by_id['9099']['sale_status'] == '未开售'
    assert by_id['9099']['jc_handicap_int'] == -2


def test_attach_keeps_deep_handicap_matches_with_the_line(monkeypatch: pytest.MonkeyPatch):
    rows = app.fetch_okooo_mobile_jingcai_board(html=_page(), now=NOW)
    monkeypatch.setattr(app, 'fetch_okooo_mobile_jingcai_board', lambda *a, **k: rows)
    monkeypatch.setattr(app, 'fetch_okooo_jingcai_match_map', lambda *a, **k: {})
    built = app.attach_okooo_ids_to_matches([])
    by_id = {str(m['okooo_match_id']): m for m in built}
    assert '9099' not in by_id
    for mid, line in (('9102', -2), ('9103', -3), ('9202', 2), ('9203', 3)):
        assert mid in by_id, mid
        assert by_id[mid]['jc_handicap_int'] == line
        assert by_id[mid]['sale_status'] == '已开售'
    kept = app.filter_today_onsale_not_started(built, now=NOW)
    kept_ids = {str(m['okooo_match_id']) for m in kept}
    assert {'9102', '9103', '9202', '9203', '9001', '9000'} <= kept_ids
    assert '9099' not in kept_ids


def test_fixture_cards_record_minus_two_not_the_wdl_zero():
    listing = scraper.fetch_match_list(html=LIST_FIXTURE.read_bytes())
    deep = [m for m in listing['matches'] if m['handicap'] in ('-2', '+2', '-3', '+3')]
    assert {m['match_id'] for m in deep} >= {'1347783', '1347784', '1347663'}
    assert all(m['handicap'] == '-2' for m in deep)


def test_scraper_keeps_a_minus_three_card():
    html = _page()
    listing = scraper.fetch_match_list(html=html)
    by_id = {m['match_id']: m for m in listing['matches']}
    assert by_id['9103']['handicap'] == '-3'
    assert by_id['9202']['handicap'] == '+2'
    assert by_id['9102']['handicap'] == '-2'
    assert by_id['9203']['handicap'] == '+3'


def test_live_fixture_board_records_minus_two_on_the_row():
    html = LIST_FIXTURE.read_bytes().decode('gbk', 'replace')
    rows = app.fetch_okooo_mobile_jingcai_board(html=html, now=datetime(2026, 11, 26, 12, 0))
    by_id = {row['okooo_match_id']: row for row in rows}
    for mid in ('1347783', '1347784', '1347663'):
        assert by_id[mid]['jc_handicap_int'] == -2
