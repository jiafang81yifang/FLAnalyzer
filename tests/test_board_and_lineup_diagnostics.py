"""缺陷 8 的诊断性守卫：只钉住「日志口径必须写清」，不改抓取行为。

缺陷 8 的两条都**不是**本轮要修的功能缺陷：

1. `[手机阵容] 不可用 reason=okooo_formation_parse_empty /
   external_okooo_formation_fetch_failed` —— 阵容抓取失败率高。
   这两个 reason 的含义完全不同（见 `okooo_mobile_cs._parse_lineup_page`
   与 `scrape_okooo_mobile_lineup`）：
     * `external_okooo_formation_fetch_failed`：**页面没拿到**（非 200、
       被拦、超时）。上游/网络问题，重试可能好；
     * `okooo_formation_parse_empty`：页面 200 拿到了，但
       `_parse_lineup_page` 找不到 `div.match-battle-field`（`stage` 会写
       `no_battle_field`）或切不出球员。这是**解析器**要跟进的问题。
   两份仓库内真实样本（`tests/fixtures/okooo_formation_1347776.html` /
   `_1347778.html`）都能解析出 22 名首发，所以「样本能解析、线上解析空」
   说明线上抓到的是另一种页面（未公布阵容 / 改版 / 拦页），必须用真实抓取
   才能确认——本轮不修，只写进报告。

2. `[两源矩阵·500盘面] 场次=29` 而本轮 27 场：29 是 **500 盘面自己的**
   场次数，不是「本轮应分析的场次数」。两个口径混在一个「场次=」里才会被
   当成 bug。修法只是把口径写进日志（不动任何计数逻辑）。
"""
from __future__ import annotations

import pathlib

from okooo_mobile_cs import _parse_lineup_page

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')


def test_board_log_names_both_counts_explicitly() -> None:
    """500 盘面日志要把「本盘面场次」与「可join竞彩」分开写。"""
    index = SOURCE.index('[两源矩阵·500盘面]')
    window = SOURCE[max(0, index - 700): index + 400]
    assert '本盘面场次=' in window
    assert '可join竞彩=' in window
    # 旧的裸「场次=」不再出现（它会与「本轮场次」混淆）。
    assert '场次={len(board' not in window


def test_board_log_mentions_rows_without_an_order() -> None:
    """`zqdc.php` 的行没有 order：日志必须能看出来，否则 join 不上时无从判断。"""
    index = SOURCE.index('[两源矩阵·500盘面]')
    window = SOURCE[max(0, index - 700): index + 500]
    assert '无order行=' in window


def test_lineup_fixtures_still_parse_so_the_reason_codes_are_distinguishable() -> None:
    """两份真实样本都能解析出 11+11 首发：`parse_empty` 一定是另一种页面。

    这条是诊断依据本身：如果样本都解析不出来，那 `parse_empty` 就可能是
    解析器缺陷，而不是「线上页面不一样」。
    """
    parsed = []
    for path in sorted((ROOT / 'tests' / 'fixtures').glob('okooo_formation_*.html')):
        html = path.read_bytes().decode('gb18030', errors='replace')
        out = _parse_lineup_page(html)
        assert out['available'] is True, path.name
        assert out['stage'] == 'ok', path.name
        assert len(out['starters']) == 22, path.name
        assert len((out['home'] or {}).get('starters') or []) == 11, path.name
        assert len((out['away'] or {}).get('starters') or []) == 11, path.name
        parsed.append(path.name)
    assert parsed == ['okooo_formation_1347776.html', 'okooo_formation_1347778.html']


def test_parse_empty_stage_says_what_was_missing() -> None:
    """没有 `match-battle-field` 时 `stage=no_battle_field`，日志据此能定位。"""
    out = _parse_lineup_page('<html><body>阵容未公布</body></html>')
    assert out['available'] is False
    assert out['stage'] == 'no_battle_field'
