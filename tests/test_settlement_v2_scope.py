"""清算v2 的成功行必须自己写明覆盖面：只覆盖三项，其余看缺口横幅。

背景：同一份 TG 报告里，「六盘口×市均清算v2 status=可用」与「本场缺口：六盘口缺…」
会同时出现。两者判的本来就不是一个东西——

  * 缺口横幅：读 payload，判六盘口**六项**齐不齐；
  * 清算v2：读记录 `rec`，只判 ou / ah / 比分盘**三项**。

三项是六项的真子集，容器也不同，所以两句话同时成立是对的。唯一的瑕疵是
成功行没说清自己只管三项，读者会把「可用」读成「六盘口全齐」。

本文件的守卫只管文案，不碰判据：

  1. 真跑一遍抓取路径，从 stdout 里取那一行，断言它点名了三项并指向缺口横幅；
  2. 反证：把覆盖面说明去掉，第 1 条必须变红（说明不是摆设）；
  3. 说明全仓只有一处字面量、两个调用点都复用它（否则迟早各写一份、互相漂移）；
  4. `status=可用` 这个取值不许跟着改（下游与测试都认它）。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
APP_SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')

#: 说明里必须点名的三项，逐字取自 v2 的判据字段：
#: ou_line（大小球）/ asian_handicap（亚盘）/ 比分盘。写死中文名而不是字段名，
#: 是因为读者看的是这一行，不是记录里的键。
SCOPE_ITEMS = ('大小球', '亚盘', '比分盘')


def _stub_scrape(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """把抓取全部短路成「三项都在」，只留下真实的分支与打印。"""
    monkeypatch.setenv('OKOOO_CACHE_DIR', str(tmp_path / 'cache'))
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_cs_zuizhi',
        lambda *a, **k: {
            'available': True,
            'correct_score_channel': 'okooo_cs',
            # 比分盘在场（第三项）；给两项就够让 v2 判 available。
            'correct_score_page_avg': {'1-0': 8.0, '2-1': 9.0},
        },
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_six_markets',
        lambda *a, **k: {
            'available': True, 'channel': 'mobile',
            'asian_handicap': -0.5, 'ou_line': 2.5,
            'odds_1x2': {'home': 2.0, 'draw': 3.0, 'away': 4.0},
            'boards_hit': {'亚盘让球': True, '大小球': True, '胜平负': True},
            'missing': [], 'source_report': {},
        },
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_ah_ou_books',
        lambda *a, **k: {'available': False},
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_exchange_pnl',
        lambda *a, **k: {'available': False},
    )
    monkeypatch.setattr(
        app, 'scrape_okooo_mobile_lineup',
        lambda *a, **k: {'available': False},
    )
    monkeypatch.setattr(app, '_WATER_FULL_SCRAPE_IDS', set())
    monkeypatch.setattr(app, '_WATER_GAP_LOGGED', set())


def _success_line(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                  capsys: pytest.CaptureFixture[str]) -> str:
    """真跑 `scrape_okooo_detail`，返回清算v2 的那条成功行。

    不用「在源码里找字符串」代替：源码里出现说明 ≠ 打印出来的那一行带着说明，
    中间还隔着分支与 f-string。断言打在真实输出上才有意义。
    """
    _stub_scrape(monkeypatch, tmp_path)
    app.scrape_okooo_detail('1347776')
    out = capsys.readouterr().out
    hits = [ln for ln in out.splitlines() if '六盘口×市均清算v2' in ln and 'status=可用' in ln]
    assert len(hits) == 1, f'成功行应当恰好一行，实际 {len(hits)} 行：{hits}'
    return hits[0]


def _assert_line_names_scope(line: str) -> None:
    """这一行的文案契约：点名三项 + 指向缺口横幅 + 不碰 status 取值。"""
    assert 'status=可用' in line, f'status 取值被改了：{line}'
    for item in SCOPE_ITEMS:
        assert item in line, f'成功行没点名「{item}」：{line}'
    assert '三项' in line, f'成功行没说只覆盖三项：{line}'
    assert '缺口横幅' in line, f'成功行没指向缺口横幅：{line}'
    # 一行的要求：不许换行成两行（splitlines 已保证），也别长到读不下去。
    assert len(line) <= 120, f'成功行过长（{len(line)} 字），已经读不成一行：{line}'


def test_success_line_says_it_only_covers_three_items(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """成功行必须自己写明覆盖面：大小球/亚盘/比分盘三项，其余看缺口横幅。"""
    _assert_line_names_scope(_success_line(monkeypatch, tmp_path, capsys))


def test_removing_the_scope_note_turns_the_guard_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """反证：把说明去掉，上面那条断言必须失败——否则它测的不是文案。

    去掉的方式是把这个唯一常量置空，而不是改测试：打印路径原样跑，
    只是不再带说明，于是「点名三项」那条断言必须红。
    """
    # `raising=False`：修前连这个常量都不存在，那时同样应当是「说明缺失 → 断言红」，
    # 而不是 AttributeError 把反证变成另一个错误类型。
    monkeypatch.setattr(app, 'SETTLEMENT_V2_SCOPE_NOTE', '', raising=False)
    line = _success_line(monkeypatch, tmp_path, capsys)
    assert 'status=可用' in line  # 取值没被动过，红的原因只能是说明没了
    with pytest.raises(AssertionError):
        _assert_line_names_scope(line)


def test_scope_note_has_one_literal_and_two_call_sites() -> None:
    """说明只写一处，两个调用点都复用它；字面量不许在别处再抄一份。"""
    note = app.SETTLEMENT_V2_SCOPE_NOTE
    assert note.strip(), '说明常量是空的'
    assert APP_SOURCE.count(repr(note)) == 1, '说明字面量出现了不止一处（会漂移）'
    assert APP_SOURCE.count('status=可用{SETTLEMENT_V2_SCOPE_NOTE}') == 2, (
        '两个清算v2 成功行（抓取末 / 分析段）都该带上同一份说明'
    )
    # 未形成分支不该蹭这份说明：它写的是缺哪几项，不需要覆盖面。
    index = APP_SOURCE.index("⚠️ [六盘口×市均清算v2] 未形成")
    window = APP_SOURCE[max(0, index - 200): index + 400]
    assert 'SETTLEMENT_V2_SCOPE_NOTE' not in window
