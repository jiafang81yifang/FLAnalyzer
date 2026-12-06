"""澳客接口嗅探 + 解析的离线测试：全部无浏览器、无网络。

三层
----
1. **解析器**：用手写的嗅探 JSON 夹具覆盖四类真实响应形状（JSON 欧赔、HTML 表格
   亚盘/大小球、JSONP 必发、空/脏数据），断言解析结果与每个字段的 `provenance`。
2. **合成值守卫**：走合成兜底路径时 `is_synthetic` 为真、合成字段逐个点名，且
   `decide()` 拒绝产出主推赛果 / 首选比分。这是本仓库踩过两次的坑，钉死在这里。
3. **懒导入 + CLI**：
   * 屏蔽 `playwright` 后 `import okooo_api_sniffer` 不抛异常，只有调用 `run()`
     才报那条中文提示（用子进程验证，不污染本进程的 `sys.modules`）；
   * `--parse-okooo-json` 在 tmp 沙箱里跑通并打印关键行；
   * `--sniff-okooo` 在没有 playwright 时给中文提示、退出码非 0、不出 traceback。

所有落盘都在 `tmp_path` 里；导出路径用 `OKOOO_SNIFF_DIR` 之外显式传 `--out`，
默认路径另有一条单独的断言。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (str(ROOT),):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import okooo_api_sniffer as sniffer_mod
import okooo_sniffed_parser as parser_mod


# --------------------------------------------------------------------------- #
# 夹具：四类真实响应形状（手写，按字段语义构造，不依赖任何在线抓包）
# --------------------------------------------------------------------------- #
def _record(stage: str, url: str, data: Any) -> dict[str, Any]:
    return {
        'timestamp': '20:01:02.003',
        'trigger_stage': stage,
        'method': 'GET',
        'status': 200,
        'url': url,
        'request_headers': {'referer': 'https://m.okooo.com/', 'x-requested-with': ''},
        'response_type': 'JSON' if isinstance(data, (dict, list)) else 'RAW_TEXT_OR_HTML',
        'source': sniffer_mod.CAPTURE_SOURCE,
        'data': data,
    }


EURO_JSON = {'last': {'home': 2.10, 'draw': 3.40, 'away': 3.60}}
AH_JSON = {
    'init': {'handicap': 0.5, 'home': 2.00, 'away': 1.90},
    'now': {'handicap': 0.25, 'home': 2.10, 'away': 1.80},
}
OU_JSON = {'init': {'over': 1.95}, 'now': {'line': 2.5, 'over': 1.85, 'under': 1.95}}
BETFAIR_JSON = {
    'list': [
        {'item': '主胜', 'odds': 2.10, 'percent': 55, 'buy_vol': 9000, 'sell_vol': 2000,
         'profit': -8000},
        {'item': '平局', 'odds': 3.40, 'percent': 25, 'profit': 6000},
        {'item': '客胜', 'odds': 3.60, 'percent': 20, 'profit': 4000},
        {'item': '2-1', 'odds': 8.5, 'percent': 9, 'profit': -3000},
        {'item': '1-0', 'odds': 6.0, 'percent': 7, 'profit': 2500},
    ]
}

#: HTML 表格片段：澳客部分 ajax 直接返回 `<tr>` 片段，不是 JSON。
AH_HTML = (
    '<table><tr><td>澳门</td><td>1.90</td><td>0.85</td><td>1.95</td><td>0.90</td></tr>'
    '<tr><td>Bet365</td><td>2.00</td><td>0.90</td><td>1.80</td><td>1.00</td></tr></table>'
)
OU_HTML = (
    '<table><tr><td>Bet365</td><td>2.5</td><td>1.85</td><td>1.95</td></tr>'
    '<tr><td>澳门</td><td>2.5</td><td>1.90</td><td>1.90</td></tr></table>'
)

FULL_DUMP: dict[str, Any] = {
    'target_match_url': 'https://m.okooo.com/soccer/match/1347776/',
    'sniff_time': '2026-12-05 01:00:00',
    'provenance': 'playwright_live_capture',
    'synthetic_fields': [],
    'records': [
        _record('切换标签页: 欧赔/百家欧赔', 'https://m.okooo.com/ajax/oupei.json?a=1', EURO_JSON),
        _record('切换标签页: 亚盘/让球盘', 'https://m.okooo.com/ajax/yapan.json', AH_JSON),
        _record('切换标签页: 大小球/进球数', 'https://m.okooo.com/ajax/daxiao.json', OU_JSON),
        _record('切换标签页: 必发盈亏/交易', 'https://m.okooo.com/ajax/bifa.json', BETFAIR_JSON),
    ],
}


def _write(tmp_path: Path, name: str, dump: dict[str, Any]) -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(dump, ensure_ascii=False), encoding='utf-8')
    return path


@pytest.fixture()
def full_dump_path(tmp_path: Path) -> Path:
    return _write(tmp_path, 'sniffed.json', FULL_DUMP)


# --------------------------------------------------------------------------- #
# 1. 解析器
# --------------------------------------------------------------------------- #
def test_full_capture_parses_every_market_with_captured_provenance() -> None:
    wrapped = parser_mod.OkoooSniffedParser(FULL_DUMP).build_match_context()
    assert wrapped.decision_allowed
    assert wrapped.synthetic_fields == ()
    assert set(wrapped.provenance.values()) == {parser_mod.CAPTURED}
    ctx = wrapped.context
    assert ctx.ou_line == 2.5
    assert ctx.over_odds == 1.85
    assert ctx.ah_trajectory == 'home_weaken'
    assert ctx.ou_trajectory == 'over_strengthen'
    # 必发：主胜盈亏 -8000 是最大亏损方向；2-1 是亏损比分
    assert ctx.max_exposure_dir == 'home'
    assert ctx.hot_score == '2-1'
    assert ctx.defense_focus == 'home_win'
    # 候选池来自抓到的比分，按**成交占比**降序（钱最多的在前）。
    # 不许按隐含概率/赔率排：赔率低只说明定价便宜，不等于钱压在那
    # （用户 2026-12-06 硬约束）。夹具里 2-1 成交 9%、1-0 成交 7%，
    # 所以 2-1 在前——旧口径按 1/赔率 会把 1-0（6.0 倍）排到前面。
    assert ctx.candidates_15 == ['2-1', '1-0']
    assert set(ctx.poisson_probs) == {'1-0', '2-1'}


def test_jsonp_betfair_envelope_is_unwrapped() -> None:
    """`callback({...});` 要剥壳；没剥壳时 data 只是一段字符串，价格一条都读不到。"""
    body = 'callback(' + json.dumps(BETFAIR_JSON, ensure_ascii=False) + ');'
    body_parsed, kind = sniffer_mod.OkoooApiSniffer('https://x/')._decode_body(body)
    assert kind == 'JSON'
    assert body_parsed == BETFAIR_JSON


def test_html_table_fragments_parse_for_asia_and_over_under() -> None:
    """澳客部分 ajax 直接返回 `<tr>` 片段：亚盘/大小球必须能从 HTML 里读出来。"""
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            _record('切换标签页: 亚盘/让球盘', 'https://m.okooo.com/ajax/yapan', AH_HTML),
            _record('切换标签页: 大小球/进球数', 'https://m.okooo.com/ajax/daxiao', OU_HTML),
        ],
    }
    wrapped = parser_mod.OkoooSniffedParser(dump).build_match_context()
    assert wrapped.provenance['ah_info'] == parser_mod.CAPTURED
    assert wrapped.provenance['ou_info'] == parser_mod.CAPTURED
    assert wrapped.context.ou_line == 2.5
    assert wrapped.context.over_odds == 1.85
    assert wrapped.context.ah_trajectory == 'home_weaken'


def test_dirty_payload_without_odds_yields_missing_not_synthetic() -> None:
    """没有成交价的必发条目算不出隐含概率：跳过，绝不编一个 2.5 出来。"""
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            _record('初始首屏加载', 'https://m.okooo.com/match/1/',
                    '<html><body>暂无数据</body></html>'),
            _record('切换标签页: 必发盈亏/交易', 'https://m.okooo.com/ajax/bifa.json',
                    {'list': [{'item': '主胜', 'percent': 50}]}),
        ],
    }
    wrapped = parser_mod.OkoooSniffedParser(dump).build_match_context()
    assert wrapped.provenance['euro_odds'] == parser_mod.MISSING
    assert wrapped.provenance['candidates_15'] == parser_mod.MISSING
    assert wrapped.context.candidates_15 == []
    assert wrapped.context.poisson_probs == {}
    assert wrapped.provenance['betfair_dirs'] == parser_mod.MISSING
    # 没抓到就是没抓到：报告里说的是"missing"，不是"合成"
    assert wrapped.synthetic_fields == ()


def test_empty_records_is_an_explicit_error() -> None:
    """不是嗅探器的产物时明确报错，而不是静默返回一个空 context。"""
    with pytest.raises(ValueError, match='records'):
        parser_mod.OkoooSniffedParser({'records': []}).build_match_context()


def test_dump_may_be_a_file_path(full_dump_path: Path) -> None:
    wrapped = parser_mod.OkoooSniffedParser(full_dump_path).build_match_context()
    assert wrapped.decision_allowed
    assert wrapped.target_url.endswith('/1347776/')


# --------------------------------------------------------------------------- #
# 2. 合成值守卫（本仓库踩过两次的坑）
# --------------------------------------------------------------------------- #
def _dirty_dump() -> dict[str, Any]:
    return {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [_record('初始首屏加载', 'https://m.okooo.com/match/1/', '<html/>')],
    }


def test_synthetic_path_marks_every_filled_field() -> None:
    """走兜底时，用户代码里那批占位值必须逐个被点名成合成。"""
    wrapped = parser_mod.OkoooSniffedParser(_dirty_dump()).build_match_context(
        allow_synthetic=True,
    )
    assert wrapped.is_synthetic
    for name in ('euro_odds', 'ah_info', 'ou_info', 'betfair_dirs',
                 'betfair_scores', 'candidates_15', 'poisson_probs'):
        assert name in wrapped.synthetic_fields, name
    assert not wrapped.decision_allowed
    # 上游代码的占位值得以保留（便于看结构），但来源明确是合成
    assert wrapped.context.ou_line == 2.5
    assert wrapped.context.over_odds == 1.90
    assert len(wrapped.context.candidates_15) == 15
    assert set(wrapped.context.poisson_probs.values()) == {0.06}


def test_synthetic_values_never_reach_the_decision_fields() -> None:
    """合成路径 `decide()` 必须拒绝：不出主推赛果、不出首选比分、不出复盘归因。"""
    result = parser_mod.OkoooSniffedParser(_dirty_dump()).decide(allow_synthetic=True)
    assert result['decision_allowed'] is False
    assert '主推赛果' not in result
    assert '首选波胆' not in result
    assert '完整推演排序' not in result
    assert result['synthetic_fields']
    assert result['block_reasons']


def test_strict_path_also_refuses_when_a_decision_field_is_missing() -> None:
    """严格模式没补数，但缺字段同样不许出结论 —— 空池跑引擎会给出假的"系统兜底"。"""
    result = parser_mod.OkoooSniffedParser(_dirty_dump()).decide()
    assert result['decision_allowed'] is False
    assert '首选波胆' not in result
    assert result['block_reasons']


def test_real_capture_is_the_only_path_that_produces_a_pick() -> None:
    result = parser_mod.OkoooSniffedParser(FULL_DUMP).decide()
    assert result['decision_allowed'] is True
    assert result['synthetic_fields'] == []
    assert result['主推赛果'] in {'胜', '平', '负'}
    assert result['首选波胆']


def test_partial_capture_does_not_silently_invent_the_missing_markets() -> None:
    """只有必发比分、没有大小球/亚盘时，绝不许用占位 2.5/1.90 去跑引擎。

    这正是"用户代码原样照抄"的真实缺陷：它不抛异常，而是拿
    `ou_info = {2.5, 1.90, 1.90}` 与 `default_15 + 0.06` 一起组一个看起来
    完全正常的 context，然后引擎给出一个**有把握的**主推赛果。实测（同一份
    只有必发比分的 JSON）：上游代码 → 主推「平」/ 首选「0-0」；本模块 → 拒绝。
    """
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            _record('切换标签页: 必发盈亏/交易', 'https://m.okooo.com/ajax/bifa.json',
                    {'list': [
                        {'item': '主胜', 'odds': 2.1, 'percent': 55, 'profit': -8000},
                        {'item': '平局', 'odds': 3.4, 'percent': 25, 'profit': 6000},
                        {'item': '客胜', 'odds': 3.6, 'percent': 20, 'profit': 4000},
                        {'item': '2-1', 'odds': 8.5, 'percent': 9, 'profit': -3000},
                    ]}),
        ],
    }
    wrapped = parser_mod.OkoooSniffedParser(dump).build_match_context()
    # 大小球/亚盘根本没抓到：严格模式不许填 2.5/1.90，也不许造 15 个 0.06 的池
    assert wrapped.provenance['ou_info'] == parser_mod.MISSING
    assert wrapped.provenance['ah_info'] == parser_mod.MISSING
    assert wrapped.context.ou_line == 0.0
    assert wrapped.context.over_odds == 0.0
    assert wrapped.synthetic_fields == ()
    assert wrapped.decision_allowed is False
    # 候选池只放抓到的比分（2-1 是唯一比分项），不是 15 个兜底
    assert wrapped.context.candidates_15 == ['2-1']
    result = parser_mod.OkoooSniffedParser(dump).decide()
    assert result['decision_allowed'] is False
    assert '主推赛果' not in result


def test_report_lines_name_the_synthetic_fields_explicitly() -> None:
    """报告层读到合成标记时必须说明"这是合成/推演，不是抓取值"。"""
    wrapped = parser_mod.OkoooSniffedParser(_dirty_dump()).build_match_context(
        allow_synthetic=True,
    )
    text = '\n'.join(wrapped.report_lines())
    assert '不是抓取到的市场数据' in text
    assert 'euro_odds' in text
    assert '未给出主推赛果' in text


def test_synthetic_dir_snapshot_values_match_the_upstream_constants() -> None:
    """那批具体数字（0.72/0.28/±15000、sim_pnl -10000/+8000）原样保留但标合成。

    这条钉的是"数值没被悄悄改掉"——用户给的代码是规格，改数值要单独说。
    两个分支都要验：低水大球（over<=1.45）走 0.72/0.28 与 ±15000，否则走
    0.50/0.50 与 ±1000。
    """
    parser = parser_mod.OkoooSniffedParser(_dirty_dump())
    parser.parse_records()
    parser._fill_synthetic()
    by_key = {item.key: item for item in parser.betfair_dirs}
    # _dirty_dump 的占位大小球是 2.5/1.90（>1.45）→ 非低水分支
    assert by_key['over'].volume_share == 0.50
    assert by_key['under'].volume_share == 0.50
    assert {by_key['over'].bookmaker_pnl, by_key['under'].bookmaker_pnl} == {-1000.0, 1000.0}
    # 欧赔反推的方向快照：sim_pnl 只取 -10000 / +8000 两个值。
    # 占位欧赔是 2.50/3.20/2.80，三路都 >=2.10，所以按上游口径全是 +8000。
    sim_pnls = {item.bookmaker_pnl for item in parser.betfair_dirs[:3]}
    assert sim_pnls == {8000.0}

    # 有热门时（odds<2.10）才出现 -10000：这条钉住上游那条分支没被抹平。
    hot = parser_mod.OkoooSniffedParser(_dirty_dump())
    hot.parse_records()
    hot.euro_odds = {'home': 1.80, 'draw': 3.40, 'away': 4.20}
    hot._fill_synthetic()
    hot_pnls = {item.bookmaker_pnl for item in hot.betfair_dirs[:3]}
    assert hot_pnls == {-10000.0, 8000.0}

    # 低水分支：把占位大小球改成 1.40 再看
    low = parser_mod.OkoooSniffedParser(_dirty_dump())
    low.parse_records()
    low.ou_info = {'line': 2.5, 'over_odds': 1.40, 'under_odds': 2.20, 'trajectory': 'neutral'}
    low._fill_synthetic()
    low_by_key = {item.key: item for item in low.betfair_dirs}
    assert low_by_key['over'].volume_share == 0.72
    assert low_by_key['under'].volume_share == 0.28
    assert low_by_key['over'].bookmaker_pnl == -15000.0
    assert low_by_key['under'].bookmaker_pnl == 15000.0


def test_candidates_pool_ranks_by_money_not_by_odds() -> None:
    """候选池是判断：只许按成交占比（钱）排，不许按 1/赔率 取前 15。

    用户 2026-12-06：市均赔率低只说明庄家定价便宜，不等于钱压在它身上。
    这里构造一场「赔率最低的比分成交最少」的数据：按赔率排会把它顶到第一，
    按成交排它会掉到最后。
    """
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            _record('切换标签页: 必发盈亏/交易', 'https://m.okooo.com/ajax/bifa.json',
                    {'list': [
                        # 赔率最低（6.0）但成交最少（2%）
                        {'item': '1-0', 'odds': 6.0, 'percent': 2, 'profit': 100},
                        # 赔率最高（20.0）但成交最多（40%）
                        {'item': '2-1', 'odds': 20.0, 'percent': 40, 'profit': -900},
                        {'item': '0-0', 'odds': 12.0, 'percent': 18, 'profit': -200},
                    ]}),
        ],
    }
    ctx = parser_mod.OkoooSniffedParser(dump).build_match_context().context

    assert ctx.candidates_15 == ['2-1', '0-0', '1-0'], (
        '候选池按成交占比降序：40% > 18% > 2%，与赔率高低无关'
    )


def test_odds_lowest_direction_is_not_written_as_exposure() -> None:
    """欧赔最低赔率只记「热门」，绝不写成引擎的敞口方向（第一刀斩杀目标）。

    反证：旧实现在没有必发盈亏时把 `min(euro_odds)` 的方向写进
    `max_exposure_dir`，引擎第一刀就会整方向斩杀——而「赔率最低」只是定价
    便宜，没有任何成交量证据（用户 2026-12-06 硬约束）。
    """
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            _record('切换标签页: 欧赔/百家欧赔', 'https://m.okooo.com/ajax/oupei.json',
                    {'last': {'home': 1.60, 'draw': 4.00, 'away': 6.50}}),
        ],
    }
    wrapped = parser_mod.OkoooSniffedParser(dump).build_match_context()
    ctx = wrapped.context

    # 欧赔确实抓到了，赔率最低的是主胜。
    assert wrapped.provenance['euro_odds'] == parser_mod.CAPTURED
    assert wrapped.favourite_dir == 'home'
    # 但它不是敞口：引擎拿到的敞口是「没证据」，不是「主胜」。
    assert ctx.max_exposure_dir == 'neutral'
    assert ctx.defense_focus == 'neutral'
    assert wrapped.provenance['favourite_dir_derived'] == parser_mod.DERIVED


def test_is_trap_does_not_duplicate_the_engine_calculation() -> None:
    """引擎自己算 `ou_line<=2.0 and over_odds<=1.40`；映射器只补亚指走弱信号。

    反证：把 OU 条件也塞进映射器，`is_trap` 会在引擎不该触发时提前为真，
    两边判定互相打架。这里构造"大小球是陷阱形状、亚指没有走弱"的一场：
    映射器必须给 `is_trap=False`（它只管亚指走弱这条引擎算不出来的信号）。
    """
    dump = {
        'target_match_url': 'https://m.okooo.com/match/1/',
        'records': [
            # 大小球是"陷阱形状"（低水大球），但亚指走强
            _record('切换标签页: 大小球/进球数', 'https://m.okooo.com/ajax/daxiao.json',
                    {'init': {'over': 1.40}, 'now': {'line': 2.0, 'over': 1.35, 'under': 2.10}}),
            _record('切换标签页: 亚盘/让球盘', 'https://m.okooo.com/ajax/yapan.json',
                    {'init': {'handicap': 0.5, 'home': 1.90, 'away': 1.90},
                     'now': {'handicap': 0.75, 'home': 1.85, 'away': 1.95}}),
        ],
    }
    wrapped = parser_mod.OkoooSniffedParser(dump).build_match_context()
    assert wrapped.context.ah_trajectory == 'home_strengthen'
    assert wrapped.context.is_trap is False, '映射器不应重复判定 OU 陷阱'
    # 引擎侧仍然会因为它自己那条规则把它认成陷阱——判据只有一份，在引擎里
    assert wrapped.context.ou_line <= 2.0 and wrapped.context.over_odds <= 1.40


def test_outcome_market_data_positional_order_matches_the_real_dataclass() -> None:
    """六位置参数顺序必须与真实 dataclass 一致，否则字段会静默错位。"""
    import dataclasses

    import market_heat_shortfall as mhs

    names = [f.name for f in dataclasses.fields(mhs.OutcomeMarketData)]
    assert names == ['key', 'implied_prob', 'volume_share', 'back_pending_vol',
                     'lay_pending_vol', 'bookmaker_pnl']
    parser = parser_mod.OkoooSniffedParser(FULL_DUMP)
    parser.parse_records()
    home = next(item for item in parser.betfair_dirs if item.key == 'home')
    assert home.implied_prob == round(1.0 / 2.10, 4)
    assert home.volume_share == 0.55
    assert home.bookmaker_pnl == -8000.0


# --------------------------------------------------------------------------- #
# 3a. 懒导入：没装 playwright 时 import 不炸，只有 run() 才报中文提示
# --------------------------------------------------------------------------- #
_LAZY_IMPORT_PROBE = r'''
import sys, builtins
_real_import = builtins.__import__
def _blocked(name, *args, **kwargs):
    if name.split('.')[0] == 'playwright':
        raise ImportError('blocked for test: no playwright on this machine')
    return _real_import(name, *args, **kwargs)
builtins.__import__ = _blocked
sys.modules.pop('playwright', None)

import okooo_api_sniffer as mod   # 必须不抛
print('IMPORT_OK')
try:
    mod.sniff('https://m.okooo.com/soccer/match/1/')
except mod.PlaywrightUnavailable as exc:
    print('HINT:' + exc.message.replace('\n', ' | '))
else:
    print('NO_ERROR')
'''


def test_import_survives_without_playwright_but_run_reports_a_chinese_hint(tmp_path: Path) -> None:
    """没装 playwright：import 不炸，`run()` 抛中文提示。

    这里只断言**两条分支共有**的部分。具体提示哪一条由
    `test_install_hint_*` 两条守卫按目录内容分别钉住——这条测试的 cwd 是仓库根，
    而仓库根**有** `requirements-browser.txt`，所以它会走 `-r` 分支；不要把
    "必须出现 requirements-browser.txt" 写进这条，否则等于把"文件不存在时的
    正确降级"排除在外。
    """
    proc = subprocess.run(
        [sys.executable, '-c', _LAZY_IMPORT_PROBE],
        cwd=str(ROOT), capture_output=True, text=True, timeout=120, check=False,
        env={k: v for k, v in os.environ.items() if k != 'PYTHONPATH'} | {'PYTHONIOENCODING': 'utf-8'},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert 'IMPORT_OK' in proc.stdout
    assert 'NO_ERROR' not in proc.stdout
    hint = next(line for line in proc.stdout.splitlines() if line.startswith('HINT:'))
    assert '未安装 playwright' in hint
    assert 'pip install' in hint
    assert 'playwright install chromium' in hint


def _run_hint_in(directory: Path, module_dir: Path, cwd: Path | None = None) -> str:
    """在 `directory` 里当"安装目录"跑一次 `install_hint()`，返回提示原文。

    `sys.path` 指向 `module_dir`（可以是真安装目录里那份模块副本），
    `sys.argv[0]` 指向 `directory/app_v84_hermes.py`，cwd 默认也是 `directory` ——
    这正是用户双击/命令行进安装目录后触发的那套相对路径基准。
    """
    probe = textwrap.dedent('''
        import sys
        sys.path.insert(0, {module_dir!r})
        sys.argv = [{script!r}]
        import okooo_api_sniffer as mod
        print(mod.install_hint())
    ''').format(module_dir=str(module_dir), script=str(directory / 'app_v84_hermes.py'))
    proc = subprocess.run(
        [sys.executable, '-c', probe],
        cwd=str(cwd or directory), capture_output=True, text=True, timeout=120, check=False,
        env={k: v for k, v in os.environ.items() if k != 'PYTHONPATH'} | {'PYTHONIOENCODING': 'utf-8'},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc.stdout


def test_install_hint_falls_back_when_requirements_file_is_absent(tmp_path: Path) -> None:
    """安装目录里没有 `requirements-browser.txt` 时，提示**不许**再让人 `-r` 它。

    这是用户实测到的缺陷：安装器只下 app / 向导 / 抓取器 / okooo_mobile_cs，
    没有 `requirements-browser.txt`，照着原提示敲第一条就是
    `Could not open requirements file: [Errno 2] No such file or directory`。
    提示词号称"可直接照抄"，就必须先确认文件在；不在则退回不依赖任何本地文件的
    `-m pip install playwright`。

    夹具照真实安装目录摆：目录里有 `app_v84_hermes.py` 与模块本身，**唯独**没有
    清单文件；cwd 与 `sys.argv[0]` 都在这个目录里。
    反证：去掉 `install_hint` 里的存在性探测、永远输出 `-r requirements-browser.txt`
    → 本条红。
    """
    isolated = tmp_path / 'install_dir'
    isolated.mkdir()
    shutil.copy2(ROOT / 'okooo_api_sniffer.py', isolated / 'okooo_api_sniffer.py')
    assert not (isolated / 'requirements-browser.txt').exists(), '夹具目录必须不含该文件'

    hint = _run_hint_in(isolated, module_dir=isolated)
    assert '-r' not in hint or 'requirements-browser.txt' not in hint, (
        f'文件不在时提示仍让人 -r 它，照抄必报 Errno 2：\n{hint}'
    )
    assert '-m pip install playwright' in hint
    # 解释器路径仍带引号（可能含空格），命令本身不被整段包成一个字符串
    assert f'"{sys.executable}" -m pip install playwright' in hint
    assert 'playwright install chromium' in hint


def test_install_hint_uses_the_relative_form_inside_the_install_dir(tmp_path: Path) -> None:
    """文件就在当前目录时，用最短的 `-r requirements-browser.txt`（用户要求的形态）。

    这条同时钉住"不要因为探测就把相对写法一律换成绝对路径"：pip 按 cwd 解析相对
    路径，装完在安装目录里照抄是最常见的用法。
    """
    isolated = tmp_path / 'install_dir'
    isolated.mkdir()
    shutil.copy2(ROOT / 'okooo_api_sniffer.py', isolated / 'okooo_api_sniffer.py')
    shutil.copy2(ROOT / 'requirements-browser.txt', isolated / 'requirements-browser.txt')

    hint = _run_hint_in(isolated, module_dir=isolated)
    assert '-m pip install -r requirements-browser.txt' in hint
    assert 'playwright install chromium' in hint


def test_install_hint_uses_an_absolute_path_when_cwd_differs_from_the_install_dir(
    tmp_path: Path,
) -> None:
    """文件在安装目录、但用户在**别的目录**启动时，相对写法会失败，必须换绝对路径。

    这条是被守卫抓出来的真实缺陷：`pip -r` 按 cwd 解析，而模块能找到文件并不等于
    `-r` 能找到。此时给出带引号的绝对路径，照抄仍然能跑。
    """
    install_dir = tmp_path / 'install_dir'
    install_dir.mkdir()
    shutil.copy2(ROOT / 'okooo_api_sniffer.py', install_dir / 'okooo_api_sniffer.py')
    shutil.copy2(ROOT / 'requirements-browser.txt', install_dir / 'requirements-browser.txt')
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()

    hint = _run_hint_in(install_dir, module_dir=install_dir, cwd=elsewhere)
    expected = f'-m pip install -r "{install_dir / "requirements-browser.txt"}"'
    assert expected in hint, hint
    assert 'playwright install chromium' in hint


def test_installer_download_list_ships_the_requirements_file() -> None:
    """安装器必须真的去取 `requirements-browser.txt`（锚在调用上，不是字符串出现）。

    这条守的是"两条腿走路"：
      * 只改提示不改安装器 → 用户在目录里永远看不到清单，提示只能一直降级；
      * 只改安装器不改提示 → 提示仍写 `-r`，文件即使在了也可能被旧版本覆盖前的
        窗口期坑到（且 pin 早于该文件时就是 404）。
    所以两处必须同时成立，各有一条守卫。

    锚定 `Get-RemoteArtifact -FileName $BrowserReqName` 这个**调用**，不是
    `requirements-browser.txt` 这个字符串：后者出现在注释或 `$BrowserReqName = '...'`
    赋值里就够骗过一个子串检查，而用户仍然收不到文件（这条教训
    `full_audit._installer_download_call` 的 docstring 已记录过一次）。
    """
    installer = (ROOT / 'install_blade_quant.ps1').read_text(encoding='utf-8-sig')
    assert re.search(
        r"^\s*\$BrowserReqName\s*=\s*'requirements-browser\.txt'\s*$",
        installer, re.MULTILINE,
    ), '安装器缺少 $BrowserReqName 赋值'
    assert re.search(
        r'Get-RemoteArtifact\s+-FileName\s+\$BrowserReqName\b', installer
    ), '安装器只是提到了文件名，却没有真正调用 Get-RemoteArtifact 去取它'
    # 目标路径必须落在安装目录里，而不是当前工作目录
    assert re.search(
        r'^\s*\$BrowserReqFile\s*=\s*Join-Path\s+\$InstallDir\s+\$BrowserReqName\s*$',
        installer, re.MULTILINE,
    ), '下载目标没有 Join-Path $InstallDir，装完用户目录里不会有它'
    # 该项是**可缺省**的：pin 早于该文件时取不到，不能因此让整个安装 Fail
    block = installer[installer.index('$BrowserReqName ='):]
    browser_section = block[block.index('if (Get-RemoteArtifact -FileName $BrowserReqName'):]
    head = browser_section[:browser_section.index('\n}') + 2]
    head = head.split('\n}', 1)[0]
    assert 'Fail ' not in head, (
        'requirements-browser.txt 缺失时必须跳过而不是 Fail：当前 pin 早于该文件，'
        '强 Fail 会让整台机器装不下去'
    )


def test_parser_module_never_needs_playwright() -> None:
    """解析器只依赖 bs4 + 两个纯逻辑模块：它必须能在没有浏览器的机器上跑完整流程。"""
    import ast
    source = (ROOT / 'okooo_sniffed_parser.py').read_text(encoding='utf-8')
    assert 'playwright' not in source
    tree = ast.parse(source)
    imported = {
        (alias.name if isinstance(node, ast.Import) else node.module or '').split('.')[0]
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert 'okooo_api_sniffer' not in imported, '解析器不该反向依赖嗅探器（那边才有浏览器）'


# --------------------------------------------------------------------------- #
# 3b. 嗅探器内部：体积上限与目标过滤（不起浏览器，直接喂假响应）
# --------------------------------------------------------------------------- #
class _FakeHeadersRequest:
    def __init__(self, resource_type: str = 'xhr', headers: dict[str, str] | None = None) -> None:
        self.resource_type = resource_type
        self.method = 'GET'
        self.headers = headers or {}


class _FakeResponse:
    def __init__(self, url: str, text: str, content_type: str = 'application/json',
                 resource_type: str = 'xhr', status: int = 200) -> None:
        self.url = url
        self._text = text
        self._headers = {'content-type': content_type}
        self.status = status
        self.request = _FakeHeadersRequest(resource_type)

    async def all_headers(self) -> dict[str, str]:
        return dict(self._headers)

    async def text(self) -> str:
        return self._text


def _run_response(sniffer: sniffer_mod.OkoooApiSniffer, response: _FakeResponse) -> None:
    import asyncio
    asyncio.run(sniffer._handle_response(response))


def test_oversized_body_is_skipped_and_only_the_url_is_recorded() -> None:
    """`document` 放行整页 HTML，必须有体积上限，否则一场比赛能把 JSON 撑到几十 MB。"""
    sniffer = sniffer_mod.OkoooApiSniffer('https://m.okooo.com/match/1/',
                                          max_body_bytes=1024)
    big = 'x' * 4096
    _run_response(sniffer, _FakeResponse('https://m.okooo.com/match/1/', big,
                                        content_type='text/html', resource_type='document'))
    assert sniffer.intercepted_records == []
    assert len(sniffer.skipped_records) == 1
    skipped = sniffer.skipped_records[0]
    assert skipped['skipped'] == 'body_too_large'
    assert skipped['bytes'] == 4096
    assert 'data' not in skipped


def test_asset_and_tracker_urls_are_not_captured() -> None:
    sniffer = sniffer_mod.OkoooApiSniffer('https://m.okooo.com/match/1/')
    assert sniffer._is_target_api('https://m.okooo.com/static/x.png', 'image/png') is False
    assert sniffer._is_target_api('https://hm.baidu.com/collect', 'application/json') is False
    assert sniffer._is_target_api('https://m.okooo.com/ajax/oupei.json?a=1',
                                  'application/json') is True


def test_export_lands_where_told_and_marks_provenance(tmp_path: Path) -> None:
    out = tmp_path / 'nested' / 'sniff.json'
    sniffer = sniffer_mod.OkoooApiSniffer('https://m.okooo.com/match/1/', output_file=str(out))
    _run_response(sniffer, _FakeResponse('https://m.okooo.com/ajax/oupei.json',
                                        json.dumps(EURO_JSON)))
    summary = sniffer.export()
    assert out.exists()
    written = json.loads(out.read_text(encoding='utf-8'))
    assert written['provenance'] == 'playwright_live_capture'
    assert written['synthetic_fields'] == []
    assert written['total_captured_apis'] == 1
    assert written['records'][0]['source'] == sniffer_mod.CAPTURE_SOURCE
    assert summary['total_captured_apis'] == 1


def test_default_output_path_is_under_reports_and_timestamped() -> None:
    import datetime
    path = sniffer_mod.default_output_path(datetime.datetime(2026, 12, 5, 1, 2, 3))
    assert path.replace('\\', '/') == 'reports/okooo_sniff_20261205_010203.json'


def test_sniff_works_inside_an_existing_event_loop() -> None:
    """已有事件循环（Streamlit 等）时不能直接 `asyncio.run`：要换线程，不许静默失败。

    关键断言：`run()` 在**新线程自己的 loop** 里被 await（否则 await 直接炸），
    且调用方所在的 loop 没有被阻塞破坏。
    """
    import asyncio
    from unittest import mock

    seen: dict[str, Any] = {}

    async def fake_run(self, **kwargs):
        seen['loop_in_thread'] = asyncio.get_running_loop()
        seen['thread'] = __import__('threading').current_thread().name
        return {'ok': True, 'total_captured_apis': 0, 'output_file': 'x'}

    with mock.patch.object(sniffer_mod.OkoooApiSniffer, 'run', new=fake_run), \
            mock.patch.object(sniffer_mod, '_load_playwright', lambda: None):
        async def _inside_loop():
            return sniffer_mod.sniff('https://m.okooo.com/match/1/')

        result = asyncio.run(_inside_loop())
    assert result == {'ok': True, 'total_captured_apis': 0, 'output_file': 'x'}
    assert 'loop_in_thread' in seen
    assert seen['thread'] == 'okooo-sniffer-loop'


def test_sniff_propagates_a_worker_exception_instead_of_swallowing_it() -> None:
    """线程里抛的异常必须原样回到调用方——静默失败正是本仓库反复踩的坑。"""
    import asyncio
    from unittest import mock

    async def boom(self, **kwargs):
        raise sniffer_mod.PlaywrightUnavailable('未安装 playwright，无法嗅探', 'cmd')

    with mock.patch.object(sniffer_mod.OkoooApiSniffer, 'run', new=boom):
        async def _inside_loop():
            return sniffer_mod.sniff('https://m.okooo.com/match/1/')

        with pytest.raises(sniffer_mod.PlaywrightUnavailable):
            asyncio.run(_inside_loop())


# --------------------------------------------------------------------------- #
# 3c. CLI 冒烟（真实 app 文件，tmp 沙箱，无浏览器无网络）
# --------------------------------------------------------------------------- #
def _app_env() -> dict[str, str]:
    blocked = ('PYTHONPATH', 'TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY', 'AUTO_CHAT_ID',
               'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR', 'RUFF_CACHE_DIR', 'API_FOOTBALL_KEY',
               'BLADE_API_FOOTBALL_KEY', 'SNIPER_BOT_TOKEN', 'BLADE_PREFER_SIBLING_MODULES')
    return {k: v for k, v in os.environ.items() if k not in blocked} | {'PYTHONIOENCODING': 'utf-8'}


def _copy_app_tree(dst: Path) -> Path:
    """把 app 与它 import 的兄弟模块拷进 tmp，避免写回仓库根。"""
    import shutil
    modules = [
        'blade_deepseek_pipeline', 'blade_ml_engine', 'okooo_mobile_cs', 'odds_index_math',
        'odds_fallback', 'sporttery_jc', 'convergence_arbitrator', 'ProductionRunnerBridge',
        'blade_monitor_panel', 'unified_odds_evaluator', 'tg_goal_table', 'score_matrices',
        'market_guardrails', 'okooo_analysis_tabs', 'live500_board', 'match_data_matrix',
        'score_books', 'number_text', 'api_football_fixtures', 'fixture_id_map',
        'critical_matrix_engine', 'market_heat_shortfall', 'okooo_jczq_scraper',
        'okooo_api_sniffer', 'okooo_sniffed_parser', 'zero_sum_score',
    ]
    for module in modules:
        source = ROOT / f'{module}.py'
        if source.exists():
            shutil.copy2(source, dst / f'{module}.py')
    shutil.copy2(ROOT / 'app_v84_hermes.py', dst / 'app_v84_hermes.py')
    kb = ROOT / 'knowledge_base'
    if kb.is_dir():
        shutil.copytree(kb, dst / 'knowledge_base', dirs_exist_ok=True)
    return dst / 'app_v84_hermes.py'


def test_cli_parse_okooo_json_prints_the_key_fields(tmp_path: Path) -> None:
    app = _copy_app_tree(tmp_path)
    dump = _write(tmp_path, 'sniffed.json', FULL_DUMP)
    proc = subprocess.run(
        [sys.executable, str(app), '--parse-okooo-json', str(dump)],
        cwd=str(tmp_path), env=_app_env(), capture_output=True, text=True, timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    out = proc.stdout
    assert 'MatchContextV2 关键字段' in out
    assert 'candidates_15' in out
    assert 'max_exposure_dir' in out
    assert '2.5' in out            # ou_line
    assert '主推赛果/首选波胆' in out
    assert 'Traceback' not in proc.stderr


def test_cli_parse_okooo_json_reports_synthetic_and_refuses_a_pick(tmp_path: Path) -> None:
    app = _copy_app_tree(tmp_path)
    dump = _write(tmp_path, 'dirty.json', _dirty_dump())
    proc = subprocess.run(
        [sys.executable, str(app), '--parse-okooo-json', str(dump), '--allow-synthetic'],
        cwd=str(tmp_path), env=_app_env(), capture_output=True, text=True, timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    assert '合成/推演字段' in proc.stdout
    assert '未给出主推赛果/首选比分' in proc.stdout
    # 拒绝出结论时不该打印主推赛果那一行
    assert '主推赛果/首选波胆' not in proc.stdout


def test_cli_sniff_okooo_without_playwright_gives_a_chinese_hint_and_nonzero_exit(
    tmp_path: Path,
) -> None:
    """没装浏览器时：中文提示、退出码非 0、不出 traceback。

    用 `-S`-free 的普通子进程并把 `playwright` 从导入路径里拿掉（`sitecustomize`
    太重，这里直接用一个拒绝 playwright 的 `sys.meta_path` 钩子）。
    """
    app = _copy_app_tree(tmp_path)
    blocker = tmp_path / 'no_playwright.py'
    blocker.write_text(
        'import sys\n'
        'class _Block:\n'
        '    def find_spec(self, name, path=None, target=None):\n'
        "        if name.split('.')[0] == 'playwright':\n"
        "            raise ImportError('blocked: playwright not installed')\n"
        '        return None\n'
        'sys.meta_path.insert(0, _Block())\n'
        'sys.argv = sys.argv[1:]\n'
        "exec(compile(open(sys.argv[0], encoding='utf-8').read(), sys.argv[0], 'exec'),"
        " {'__name__': '__main__', '__file__': sys.argv[0]})\n",
        encoding='utf-8',
    )
    proc = subprocess.run(
        [sys.executable, str(blocker), str(app), '--sniff-okooo',
         'https://m.okooo.com/soccer/match/1234567/'],
        cwd=str(tmp_path), env=_app_env(), capture_output=True, text=True, timeout=300,
        check=False,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined[-3000:]
    assert '未安装 playwright' in combined
    # 这个 tmp 目录里**没有** requirements-browser.txt（`_copy_app_tree` 只拷模块），
    # 正是真实安装目录的形状：提示必须退回不依赖本地文件的那条，否则用户照抄报 Errno 2。
    assert '-m pip install playwright' in combined
    assert '-r requirements-browser.txt' not in combined, (
        f'提示让人 -r 一个不存在的文件，照抄必报 Errno 2：\n{combined[-800:]}'
    )
    assert 'Traceback' not in combined


def test_cli_sniff_okooo_without_url_explains_what_is_missing(tmp_path: Path) -> None:
    app = _copy_app_tree(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(app), '--sniff-okooo'],
        cwd=str(tmp_path), env=_app_env(), capture_output=True, text=True, timeout=300,
        check=False,
    )
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert '需要比赛详情页 URL' in proc.stdout
    assert 'Traceback' not in proc.stderr


def test_playwright_is_not_in_the_default_requirements() -> None:
    """普通用户不该为按需工具多下 54MB wheel + 415MB 内核。"""
    main = (ROOT / 'requirements.txt').read_text(encoding='utf-8').lower()
    assert 'playwright' not in main
    browser = (ROOT / 'requirements-browser.txt').read_text(encoding='utf-8')
    lines = [line.strip() for line in browser.splitlines()
             if line.strip() and not line.strip().startswith('#')]
    assert lines == ['playwright>=1.40']
