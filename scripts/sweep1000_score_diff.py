#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1000 场规模的首选/次选比分分布测量 + 融合后稳定性回归基准。

======================================================================
一、为什么接在 `scripts/sweep_100k_e2e.py` 上
======================================================================

用户要在合并后跑「不少于 1000 次融合调试」，并确认「识别判断不得固化、必须每场
单一结论」。这两件事都只能在**大批量、真实形状的输入**上验证，所以本脚本的默认
取数路径是 sweep 自己的用例生成器：

    `sweep_100k_e2e._build_case(seed)` → 真实记录（真实抓包 31 表 + 市均 +
    冻结 λ + 抓包来源表）

用例内容与 sweep **同源同参**：同一个 `--seed` 生成同一批用例。这样两边的数字可以
直接对读，也不用在本脚本里另造一套夹具。

## 两条取数路径

  `--legacy production`（默认）
      对每条记录跑 `app_v84_hermes.run_match_analysis_pipeline`——即
      `analyze_match` 阶段 1 早期仲裁所走的同一条纯函数链，取
      `final_first_score` / `final_second_score`。**这是会随赔率变化的那条路**。

  `--sweep-json FILE`
      读 sweep `--runs 2` 落盘的 JSON，做两遍逐场对比。注意 sweep 当前的
      `_score_pair()` 是**预先注入**一张 10 对同向表（`_SAME_DIRECTION_PAIRS`），
      所以它记录里的 `predicted_score` 不由赔率决定；这条路径只能核对两遍是否
      一致，不能用来判断「结论是否随赔率变化」。脚本会在输出里把这一点写明。

  `--new FILE` / `--new-module`
      修复后链路：读 `arbitrate_match_prediction` 的返回值，或现场 import 新模块
      调用（签名用 `inspect` 探测，只传它接受的参数）。

======================================================================
二、它输出什么
======================================================================

一个「总览 + 三张表 + 一组断言」的报告，全部等宽对齐、中文、两位小数：

  表 0 输入多样性      本批市均/竞彩/λ 各自的去重值个数（夹具健康度）
  表 1 首选分布        去重值个数、**最大单一取值占比**、各值频次、成对去重、次选非空率
  表 2 方向分布        三向占比、方向内去重值、方向内最高频
  表 3 两遍逐场对比    第一遍 vs 第二遍，逐场标「一致 / 不一致」，并给汇总
  表 4 抽样平移敏感性  抽 40 场、市均 ×scale+add 前后，逐场标「变化 / 不变」
  表 5 全量首选变化率  全批 1000 场、市均纯 ×1.10 前后，逐场标「首选是否改变」
  断言 A0~A5 + D1~D2   任何一条不达标就显式打 FAIL 并点名，退出码 1

断言定义：

  A0 输入多样性        本批市均字段的去重值个数必须 ≥ **半数场次**（上限由
                       `--min-input-kinds` 封顶）。这是**前置门禁**：
                       `correct_score_books_avg` 在 sweep 夹具里 1000 场只有
                       1 种取值，任何读那个字段量出来的分布都是夹具的、不是
                       链路的。不达标直接红，并点名「夹具退化，本批结果不可用
                       于判断链路」。
  A1 两遍逐场一致      同一批、同一 `--order-seed` 连跑两遍，逐场比对
                       首选/次选/方向。不一致的场次逐条列出。
  A2 跨场首选分布      **两个口径同时报，任一不达标即红**：
                         * 去重值个数 ≥ `--min-distinct`（取值种类是否够多）
                         * 最大单一取值占比 ≤ `--max-first-share`
                           （分布是否塌在一个点上）
                       「19 个取值」和「51.2% 挤在 0-2」是两种不同的病，只报
                       前者会漏掉后者。
  A3 方向分布          任一方向占比超过 `--max-direction-share` 判 FAIL。
  A4 抽样平移敏感性    抽 `--sensitivity-cases` 场，市均 ×`--shift-scale`
                       + `--shift-add`，变化率低于 `--min-sensitivity` 判 FAIL。
                       加常数会把整表抬高，连退化表也会动，所以它只是**必要**
                       条件。
  A5 全量首选变化率    **全批每一场**市均纯 ×`--full-shift-scale`（不加常数），
                       首选改变率低于 `--min-first-change-rate` 判 FAIL。
                       整体缩放不改变任何一项的相对大小，比 A4 严：这是用来兜
                       「换了个恒等式仍然同质化」的情形。实测基线 5.90%，
                       见 `check_scale_invariance` 的 docstring。
  D1 同参逐字节一致    同一 `--seed` + 同一 `--order-seed` 跑两遍，结论的规范化
                       JSON 哈希必须相同。
  D2 换顺序不改结论    只换**处理顺序**（`--order-seed`），每场结论不得变。
                       这条钉的是「链路里不许有跨场状态」。**A1/D1 抓不到它**：
                       同顺序下带跨场状态的实现会给出同一串答案。

======================================================================
三、种子怎么分工（这一点容易混，单独写）
======================================================================

  `--seed`        用例**内容**的种子，与 sweep `--seed` 语义相同：同值 → 同一批用例。
  `--order-seed`  只决定**处理顺序**（`random.Random` 洗牌），不参与任何比分计算。

所以：`--seed` 相同 + `--order-seed` 相同 → stdout 逐字节可复现；
`--seed` 相同 + `--order-seed` 不同 → 只是顺序不同，每场结论必须完全一样（D2）。

======================================================================
四、用法
======================================================================

    # 基线：1000 场，两遍 + 断言 + 40 场敏感性抽样
    python3 sweep1000_score_diff.py --repo /path/to/FLAnalyzer \\
        --cases 1000 --check --json baseline-1000.json

    # 合并后在新树上复跑，并与基线对比
    python3 sweep1000_score_diff.py --repo /path/to/merged_checkout \\
        --cases 1000 --check --compare baseline-1000.json

    # 修复后：现场调新模块
    python3 sweep1000_score_diff.py --new-module --check --cases 1000

    # 读 sweep --runs 2 的 JSON（只做两遍一致性，不做敏感性）
    python3 sweep1000_score_diff.py --sweep-json sweep-runs2.json --check

    # 小样快跑
    python3 sweep1000_score_diff.py --cases 50 --check

======================================================================
五、耗时与产物
======================================================================

`--legacy production` 单场约 6 毫秒（用例生成约 18 毫秒，import app 约 2 秒），
1000 场两遍 + 40 场敏感性抽样实测 **约 1 分钟**。输出较长，建议重定向到文件。

`--repo` 指向任何 checkout 即可（也可用 `FLANALYZER_REPO`）。脚本只读该树，
`MODELS_DIR` 固定到临时目录，不在任何 checkout 留写入痕迹。
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import inspect
import io
import json
import os
import random
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
#: 失败明细最多逐行打印多少条，其余指向 --json。
DETAIL_CAP = 20

#: 断言全集，顺序即打印顺序。main 用它统计失败条数，别在两处各写一份。
ASSERTION_KEYS = ('A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'D1', 'D2')

NEW_FIRST_KEYS = (
    'final_first_score', 'first_score', 'primary_score', 'primary',
    'predicted_score', 'first', '首选', '首选比分',
)
NEW_SECOND_KEYS = (
    'final_second_score', 'second_score', 'secondary_score', 'secondary',
    'predicted_second', 'second', '次选', '次选比分',
)
NEW_DIRECTION_KEYS = ('final_direction', 'direction', 'predicted_result', 'predicted_direction')
REC_FIRST_KEYS = ('predicted_score', 'first_score', 'final_first_score', 'score')
REC_SECOND_KEYS = ('predicted_second', 'second_score', 'final_second_score')


# =========================================================================== #
# 等宽排版（CJK / 全角记 2 列）
# =========================================================================== #
def dwidth(text) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1 for ch in str(text))


def pad(text, width: int, align: str = 'left') -> str:
    text = str(text)
    gap = width - dwidth(text)
    if gap <= 0:
        return text
    if align == 'right':
        return ' ' * gap + text
    if align == 'center':
        left = gap // 2
        return ' ' * left + text + ' ' * (gap - left)
    return text + ' ' * gap


def table(headers, rows, aligns=None) -> str:
    aligns = aligns or ['left'] * len(headers)
    rows = [[str(c) for c in row] for row in rows]
    widths = [max([dwidth(h)] + [dwidth(r[i]) for r in rows]) for i, h in enumerate(headers)]
    out = [' | '.join(pad(h, widths[i]) for i, h in enumerate(headers)),
           '-+-'.join('-' * w for w in widths)]
    for row in rows:
        out.append(' | '.join(pad(row[i], widths[i], aligns[i]) for i in range(len(row))))
    return '\n'.join(out)


def pct(value) -> str:
    number = _to_float(value)
    return '-' if number is None else f'{number * 100:.2f}%'


def num(value) -> str:
    number = _to_float(value)
    return '-' if number is None else f'{number:.2f}'


def delta(value, as_pct: bool = False) -> str:
    number = _to_float(value)
    if number is None:
        return '-'
    return f'{number * 100:+.2f}%' if as_pct else f'{number:+.2f}'


# =========================================================================== #
# 定位仓库 / 静默导入
# =========================================================================== #
def find_repo(explicit) -> Path:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit).expanduser().resolve())
    if os.environ.get('FLANALYZER_REPO'):
        cands.append(Path(os.environ['FLANALYZER_REPO']).expanduser().resolve())
    for parent in [SCRIPT_DIR, *SCRIPT_DIR.parents]:
        cands += [parent, parent / 'repos' / 'FLAnalyzer', parent / 'FLAnalyzer']
    seen: set[Path] = set()
    for cand in cands:
        if cand in seen:
            continue
        seen.add(cand)
        if (cand / 'app_v84_hermes.py').is_file():
            return cand
    raise SystemExit('找不到仓库根目录（含 app_v84_hermes.py）。用 --repo /path/to/checkout '
                     '或环境变量 FLANALYZER_REPO 指定。')


def import_quiet(repo: Path, name: str):
    """导入仓库模块：静默 import 期打印，且不往当前目录写任何东西。"""
    os.environ.setdefault('BLADE_HEADLESS', '1')
    if not os.environ.get('MODELS_DIR'):
        scratch = Path(tempfile.gettempdir()) / 'flanalyzer-scoreline-sweep'
        scratch.mkdir(parents=True, exist_ok=True)
        os.environ['MODELS_DIR'] = str(scratch)
    for path in (str(repo), str(repo / 'scripts')):
        if path not in sys.path:
            sys.path.insert(0, path)
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return importlib.import_module(name)


# =========================================================================== #
# 字段归一
# =========================================================================== #
def norm_score(value) -> str:
    text = str(value or '').strip()
    return text.replace('：', '-').replace(':', '-') if text else ''


def direction_of(score) -> str:
    text = norm_score(score)
    if not text:
        return ''
    if '-' not in text:
        for cn in ('胜', '平', '负'):
            if cn in text:
                return cn
        return ''
    try:
        home, away = (int(x) for x in text.split('-', 1))
    except (TypeError, ValueError):
        return ''
    return '胜' if home > away else ('平' if home == away else '负')


def _to_float(value) -> float | None:
    """转有限 float；`10**400` 这类超大整数、NaN/inf、非数一律视为不可用。

    `float(10**400)` 抛的是 `OverflowError` 而不是 `ValueError`——sweep 的
    `corrupt_record` 用例族正是这个形状，必须显式接住。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and number not in (float('inf'), float('-inf')) else None


def _flat_odds(source) -> dict:
    """`{比分: 赔率}` 或 `{比分: {'odds': x}}` 两种形状都吃下。"""
    out = {}
    if not isinstance(source, dict):
        return out
    for key, value in source.items():
        if isinstance(value, dict):
            value = value.get('odds', value.get('avg'))
        number = _to_float(value)
        if number is not None and number > 1.0:
            out[norm_score(key)] = number
    return out


def record_odds(rec: dict, market_field: str = 'page_avg') -> tuple[dict, dict]:
    """从一条 history 记录取 (市均, 竞彩)。

    ## `market_field` 为什么必须可配（实测发现）

    生产早期仲裁（app 第 40862 行）读的是 `correct_score_books_avg`——原始市均页。
    但 `scripts/sweep_100k_e2e.py` 第 377 行给的是
    `books_avg = dict(DESKTOP_PAGE['books_avg'])`：**未经逐场扰动**，1000 场完全
    相同（实测去重 1 种）。而 `correct_score_page_avg`（`stored_avg`）是
    `merge_cs31` 后的 31 键表，逐场扰动（实测去重 1000 种）。

    所以：拿 books_avg 跑 sweep 用例，等于让 1000 场共用一张市均表，量出来的
    同质化是**夹具的**而不是链路的。默认改用 `page_avg`（本场数据真正落在这里）；
    需要复刻生产早期仲裁的取数时用 `--market-field books_avg`，并知道那样 1000 场
    共用一张市均表。
    """
    order = {
        'page_avg': ('correct_score_page_avg', 'correct_score_site_avg',
                     'correct_score_books_avg'),
        'books_avg': ('correct_score_books_avg', 'correct_score_page_avg',
                      'correct_score_site_avg'),
        'site_avg': ('correct_score_site_avg', 'correct_score_page_avg',
                     'correct_score_books_avg'),
    }.get(market_field, ('correct_score_page_avg', 'correct_score_books_avg'))
    market = {}
    for key in order:
        market = _flat_odds(rec.get(key))
        if market:
            break
    jc = {}
    for key in ('correct_score_jc_official', 'jc_score_odds'):
        jc = _flat_odds(rec.get(key))
        if jc:
            break
    return market, jc


def record_lambda(rec: dict) -> tuple:
    for pair in (('lambda_home', 'lambda_away'), ('lam_h', 'lam_a'), ('lam_home', 'lam_away')):
        h, a = rec.get(pair[0]), rec.get(pair[1])
        if h is not None and a is not None:
            return h, a
    return None, None


def market_hottest(market: dict) -> str:
    priced = {k: v for k, v in (market or {}).items() if v and v > 1.0}
    return min(priced, key=lambda k: priced[k]) if priced else ''


def table_state(market: dict, jc: dict) -> str:
    n = len(jc)
    return f'齐({n})' if n >= 31 else f'不齐({n})'


def lambda_state(lam: tuple) -> str:
    h, a = _to_float(lam[0]), _to_float(lam[1])
    return '成形' if h is not None and a is not None and h > 0 and a > 0 else '未成形'


# =========================================================================== #
# 用例：来自 sweep 生成器 / sweep JSON / 修复后接口
# =========================================================================== #
def load_sweep_cases(repo: Path, count: int, seed: int) -> tuple[list[dict], str]:
    """用 sweep 自己的用例生成器造 count 条记录。返回 (cases, 说明)。"""
    sweep = import_quiet(repo, 'sweep_100k_e2e')
    if not hasattr(sweep, '_build_case'):
        raise SystemExit(f'{repo}/scripts/sweep_100k_e2e.py 里没有 _build_case')
    cases = []
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        for index in range(count):
            built = sweep._build_case(seed + index)
            rec = built.get('rec') if isinstance(built, dict) else None
            if not isinstance(rec, dict):
                continue
            # `rec['id']` 是赛事 id（`MATCH_IDS` 里只有有限几个），跨用例会重复，
            # 不能当主键。这里的 `id` 是 (seed 偏移) —— 与 sweep 的用例序号一一对应。
            cases.append({'id': f'#{index}',
                          'case_seed': seed + index,
                          'match_id': str(rec.get('id') or ''),
                          'family': str(built.get('family') or ''),
                          'rec': rec})
    if not cases:
        raise SystemExit('sweep 用例生成器没有产出任何记录')
    note = (f'scripts/sweep_100k_e2e._build_case（seed={seed} 起 {count} 条）'
            f'，用例族分布：{_family_note(cases)}')
    return cases, note


def _family_note(cases: list[dict]) -> str:
    freq: dict[str, int] = {}
    for case in cases:
        freq[case['family'] or '?'] = freq.get(case['family'] or '?', 0) + 1
    return '、'.join(f'{k}{v}' for k, v in sorted(freq.items()))


# =========================================================================== #
# 四段取数来源
# =========================================================================== #
def make_production(repo: Path, market_field: str = 'page_avg'):
    """修复前链路：analyze_match 早期仲裁走的同一条纯函数链。"""
    app = import_quiet(repo, 'app_v84_hermes')

    def runner(case: dict) -> dict:
        rec = case['rec']
        market, jc = record_odds(rec, market_field)
        lam_h, lam_a = record_lambda(rec)
        frame = app.ScoreOddsAnalyzer.frame_from_odds(market, jc)
        ctx = {'match_name': rec.get('cn_name') or case['id'],
               'lam_home': lam_h, 'lam_away': lam_a,
               'direction_lock_payload': rec.get('direction_lock')}
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            result = app.run_match_analysis_pipeline(
                case['id'], ctx, frame.to_dict(orient='records'))
        result = result if isinstance(result, dict) else {}
        return {'id': case['id'], 'seed': case.get('case_seed'),
                'first': norm_score(result.get('final_first_score')),
                'second': norm_score(result.get('final_second_score')),
                'direction': str(result.get('final_direction') or '')}

    runner.market_sensitive = True
    return runner


def make_new_module(repo: Path, module_name: str, market_field: str = 'page_avg'):
    """修复后链路：现场调用新模块。"""
    app = import_quiet(repo, 'app_v84_hermes')
    try:
        module = import_quiet(repo, module_name)
    except ImportError as exc:
        raise SystemExit(
            f'导入新模块 {module_name!r} 失败：{exc}\n'
            '若新模块还没落在本 checkout，改用 --new FILE 读它的返回值；'
            '或用 --new-module-name 指定实际模块名。') from exc
    func = getattr(module, 'arbitrate_match_prediction', None)
    if func is None:
        raise SystemExit(f'{module_name} 里没有 arbitrate_match_prediction')
    params = inspect.signature(func).parameters

    def kwargs_for(case: dict, market: dict, jc: dict) -> dict:
        rec = case['rec']
        lam_h, lam_a = record_lambda(rec)
        rows = app.ScoreOddsAnalyzer.frame_from_odds(market, jc).to_dict(orient='records')
        hints = {
            'market_odds': market, 'jc_odds': jc, 'market': market, 'jc': jc,
            'odds': {'market': market, 'jc': jc}, 'rows': rows,
            'lam_home': lam_h, 'lam_away': lam_a,
            'direction_lock': rec.get('direction_lock'),
            'fixture': rec, 'case': rec, 'match': rec,
            'match_id': case['id'], 'fixture_id': case['id'],
        }
        kwargs = {}
        for name, spec in params.items():
            if name in ('self', 'cls'):
                continue
            if name in hints:
                kwargs[name] = hints[name]
            elif spec.default is inspect.Parameter.empty and spec.kind not in (
                    inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                raise SystemExit(
                    f'新接口 {func.__name__} 有个本脚本不认识的必填入参 {name!r}；'
                    '请把它的取值加进 kwargs_for 的 hints 表。')
        return kwargs

    def runner(case: dict) -> dict:
        market, jc = record_odds(case['rec'], market_field)
        sink = io.StringIO()
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            result = func(**kwargs_for(case, dict(market), dict(jc)))
        if not isinstance(result, dict):
            raise SystemExit(f'arbitrate_match_prediction 对 {case["id"]} 返回了 '
                             f'{type(result).__name__}，本脚本只认 dict')
        direction = next((result.get(k) for k in NEW_DIRECTION_KEYS if result.get(k)), '')
        return {'id': case['id'],
                'first': next((norm_score(result.get(k)) for k in NEW_FIRST_KEYS
                               if norm_score(result.get(k))), ''),
                'second': next((norm_score(result.get(k)) for k in NEW_SECOND_KEYS
                                if norm_score(result.get(k))), ''),
                'direction': str(direction or '')}

    runner.market_sensitive = True
    return runner


def make_new_file(path: Path):
    """修复后链路：读预计算的返回值。"""
    if not path.exists():
        raise SystemExit(f'--new 文件不存在: {path}')
    data = json.loads(path.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        if any(k in data for k in NEW_FIRST_KEYS):
            items = [dict(data, id=data.get('id') or data.get('fixture_id') or 'single')]
        else:
            items = []
            for fid, res in data.items():
                if isinstance(res, dict):
                    item = dict(res)
                    item.setdefault('id', fid)
                    items.append(item)
    elif isinstance(data, list):
        items = [r for r in data if isinstance(r, dict)]
    else:
        raise SystemExit(f'--new 形状不认识（需要 dict 或 list）: {path}')

    by_id = {}
    for item in items:
        direction = next((item.get(k) for k in NEW_DIRECTION_KEYS if item.get(k)), '')
        by_id[str(item.get('id') or item.get('fixture_id') or '')] = {
            'id': str(item.get('id') or item.get('fixture_id') or ''),
            'first': next((norm_score(item.get(k)) for k in NEW_FIRST_KEYS
                           if norm_score(item.get(k))), ''),
            'second': next((norm_score(item.get(k)) for k in NEW_SECOND_KEYS
                            if norm_score(item.get(k))), ''),
            'direction': str(direction or ''),
        }

    def runner(case: dict) -> dict:
        return dict(by_id.get(case['id'], {'id': case['id'], 'first': '', 'second': '',
                                           'direction': ''}))

    runner.market_sensitive = False
    return runner


def load_sweep_json(path: Path) -> tuple[list[tuple[dict, dict]], str]:
    """读 sweep `--runs 2` 落盘的 JSON，返回 [(第一遍, 第二遍)]。

    形状兼容三种：`{'runs': [run1, run2]}`、`{'run_a':…, 'run_b':…}`、
    以及每场一条 `{'cases': [{id, run_a:{...}, run_b:{...}}]}`。
    """
    if not path.exists():
        raise SystemExit(f'--sweep-json 文件不存在: {path}')
    data = json.loads(path.read_text(encoding='utf-8'))

    def one_pick(item: dict, suffix: str = '') -> dict:
        def pick(keys):
            for key in keys:
                if suffix:
                    value = item.get(f'{key}{suffix}')
                    if norm_score(value):
                        return norm_score(value)
                value = item.get(key)
                if norm_score(value):
                    return norm_score(value)
            return ''
        return {'id': str(item.get('id') or item.get('fid') or ''),
                'first': pick(NEW_FIRST_KEYS), 'second': pick(NEW_SECOND_KEYS),
                'direction': str(next((item.get(k) for k in NEW_DIRECTION_KEYS
                                       if item.get(k)), '') or '')}

    pairs: list[tuple[dict, dict]] = []
    if isinstance(data, dict) and isinstance(data.get('runs'), list) and len(data['runs']) >= 2:
        run_a = {str(r.get('id')): r for r in data['runs'][0].get('cases', []) if isinstance(r, dict)}
        run_b = {str(r.get('id')): r for r in data['runs'][1].get('cases', []) if isinstance(r, dict)}
        for cid in run_a:
            pairs.append((one_pick(run_a[cid]), one_pick(run_b.get(cid, {}))))
        note = f'{path.name} 的 runs[0] vs runs[1]（{len(pairs)} 场）'
    elif isinstance(data, dict) and isinstance(data.get('run_a'), list) and isinstance(data.get('run_b'), list):
        run_a = {str(r.get('id')): r for r in data['run_a'] if isinstance(r, dict)}
        run_b = {str(r.get('id')): r for r in data['run_b'] if isinstance(r, dict)}
        for cid in run_a:
            pairs.append((one_pick(run_a[cid]), one_pick(run_b.get(cid, {}))))
        note = f'{path.name} 的 run_a vs run_b（{len(pairs)} 场）'
    elif isinstance(data, dict) and isinstance(data.get('cases'), list):
        for item in data['cases']:
            if not isinstance(item, dict):
                continue
            left = item.get('run_a') or item.get('run1') or item.get('first_run')
            right = item.get('run_b') or item.get('run2') or item.get('second_run')
            left = left if isinstance(left, dict) else item
            right = right if isinstance(right, dict) else item
            pairs.append(({**one_pick(left), 'id': str(item.get('id') or '')},
                          {**one_pick(right), 'id': str(item.get('id') or '')}))
        note = f'{path.name} 的逐场 run_a / run_b（{len(pairs)} 场）'
    else:
        raise SystemExit(f'--sweep-json 形状不认识: {path}\n'
                         '支持 {runs:[…, …]} / {run_a:[…], run_b:[…]} / '
                         '{cases:[{id, run_a, run_b}]}')
    return pairs, note


# =========================================================================== #
# 统计
# =========================================================================== #
def summarize(rows: list[dict], hottest: dict[str, str]) -> dict:
    firsts = [r['first'] for r in rows if r['first']]
    seconds = [r['second'] for r in rows if r['second']]
    pairs = [(r['first'], r['second']) for r in rows if r['first']]

    freq: dict[str, int] = {}
    for value in firsts:
        freq[value] = freq.get(value, 0) + 1
    pair_freq: dict[tuple, int] = {}
    for pair in pairs:
        pair_freq[pair] = pair_freq.get(pair, 0) + 1
    by_dir: dict[str, dict[str, int]] = {}
    for value in firsts:
        bucket = by_dir.setdefault(direction_of(value) or '其它', {})
        bucket[value] = bucket.get(value, 0) + 1

    hits = sum(1 for r in rows if r['first'] and hottest.get(r['id']) == r['first'])
    comparable = sum(1 for r in rows if r['first'] and hottest.get(r['id']))
    dir_counts = {d: sum(b.values()) for d, b in by_dir.items()}
    return {
        'n': len(rows),
        'filled': len(firsts),
        'distinct_first': len(freq),
        'distinct_pair': len(pair_freq),
        'second_filled': len(seconds),
        'second_rate': (len(seconds) / len(rows)) if rows else 0.0,
        'hottest_hits': hits,
        'hottest_comparable': comparable,
        'hottest_rate': (hits / comparable) if comparable else 0.0,
        'freq': sorted(freq.items(), key=lambda kv: (-kv[1], kv[0])),
        'pair_freq': sorted(pair_freq.items(), key=lambda kv: (-kv[1], str(kv[0]))),
        'by_direction': {d: sorted(b.items(), key=lambda kv: (-kv[1], kv[0]))
                         for d, b in sorted(by_dir.items())},
        'direction_counts': dir_counts,
        'max_direction_share': (max(dir_counts.values()) / len(firsts))
        if firsts and dir_counts else 0.0,
        # 「19 个取值」与「51.2% 挤在 0-2」是两种不同的病：前者说取值少，
        # 后者说分布塌在一个点上。两个口径同时报，缺一个都会漏。
        'max_first_value': (freq and sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]) or '',
        'max_first_share': (max(freq.values()) / len(firsts)) if firsts and freq else 0.0,
    }


def render_summary(title: str, s: dict, top_n: int = 15) -> str:
    total = s['filled'] or 1
    freq_rows, running = [], 0
    for value, count in s['freq'][:top_n]:
        running += count
        freq_rows.append([value, str(count), pct(count / total), pct(running / total)])

    dir_rows = []
    for d, bucket in s['by_direction'].items():
        top = bucket[0] if bucket else ('-', 0)
        dir_rows.append([d, str(len(bucket)), pct(sum(c for _, c in bucket) / total),
                         str(top[0]), str(top[1])])

    pair_rows = [[f'{a} / {b or "-"}', str(c), pct(c / total)]
                 for (a, b), c in s['pair_freq'][:10]]

    head = (f'【{title}】 n={s["n"]}  首选非空 {s["filled"]}  '
            f'首选去重值 {s["distinct_first"]}  成对去重 {s["distinct_pair"]}  '
            f'次选非空率 {pct(s["second_rate"])}  '
            f'市场最热重合率 {pct(s["hottest_rate"])}'
            f'（{s["hottest_hits"]}/{s["hottest_comparable"]}）')
    return '\n\n'.join([
        head,
        f'首选频次（前 {top_n} 名，占首选总数）：\n' + table(
            ['首选', '次数', '占比', '累计'], freq_rows or [['-', '0', '0.00%', '0.00%']],
            ['left', 'right', 'right', 'right']),
        '方向分布与方向内去重：\n' + table(
            ['方向', '方向内去重值', '方向占比', '方向内最高频', '该值次数'],
            dir_rows or [['-', '0', '0.00%', '-', '0']],
            ['left', 'right', 'right', 'left', 'right']),
        '成对频次（前 10，占首选总数）：\n' + table(
            ['(首选, 次选)', '次数', '占比'], pair_rows or [['-', '0', '0.00%']],
            ['left', 'right', 'right']),
    ])


# =========================================================================== #
# 两遍逐场对比
# =========================================================================== #
def diff_runs(rows_a: list[dict], rows_b: list[dict], label_a: str, label_b: str,
              top_n: int = DETAIL_CAP) -> dict:
    a, b = {r['id']: r for r in rows_a}, {r['id']: r for r in rows_b}
    ids = sorted(set(a) | set(b))
    diffs = []
    for cid in ids:
        left = (a.get(cid, {}).get('first', ''), a.get(cid, {}).get('second', ''),
                a.get(cid, {}).get('direction', ''))
        right = (b.get(cid, {}).get('first', ''), b.get(cid, {}).get('second', ''),
                 b.get(cid, {}).get('direction', ''))
        if left != right:
            diffs.append({'id': cid, label_a: list(left), label_b: list(right)})
    return {'n': len(ids), 'same': len(ids) - len(diffs), 'diffs': diffs,
            'label_a': label_a, 'label_b': label_b, 'top_n': top_n}


def render_diff(diff: dict) -> str:
    rows = [[d['id'],
             f'{d[diff["label_a"]][0] or "-"}/{d[diff["label_a"]][1] or "-"}',
             f'{d[diff["label_b"]][0] or "-"}/{d[diff["label_b"]][1] or "-"}', '不一致']
            for d in diff['diffs'][:diff['top_n']]]
    head = (f'【两遍逐场对比】{diff["label_a"]} vs {diff["label_b"]}：'
            f'{diff["same"]}/{diff["n"]} 场一致，{len(diff["diffs"])} 场不一致'
            + (f'（只列前 {diff["top_n"]} 条，全量见 --json）'
               if len(diff['diffs']) > diff['top_n'] else ''))
    if not rows:
        return head + '\n  ' + table(['fixture', '第一遍', '第二遍', '结论'],
                                    [['-', '-', '-', '全部一致']],
                                    ['left', 'left', 'left', 'left'])
    return head + '\n  ' + table(['fixture', '第一遍', '第二遍', '结论'], rows,
                                 ['left', 'left', 'left', 'left'])


# =========================================================================== #
# 赔率敏感性
# =========================================================================== #
def _shift_odd(value, scale: float, shift: float):
    """把单个赔率值平移；不可用（超大整数/NaN/非数）原样保留。"""
    number = _to_float(value)
    if number is None:
        return value
    return max(1.01, round(number * scale + shift, 2))


def shift_record(rec: dict, scale: float, shift: float) -> dict:
    """把记录里的市均整体平移；竞彩与 λ 不动，只动「市场」这一路。"""
    out = dict(rec)
    for key in ('correct_score_books_avg', 'correct_score_page_avg', 'correct_score_site_avg'):
        source = rec.get(key)
        if not isinstance(source, dict) or not source:
            continue
        moved = {}
        for option, value in source.items():
            if isinstance(value, dict):
                inner = dict(value)
                odd_key = 'odds' if inner.get('odds') is not None else (
                    'avg' if inner.get('avg') is not None else None)
                if odd_key:
                    inner[odd_key] = _shift_odd(inner[odd_key], scale, shift)
                moved[option] = inner
            else:
                moved[option] = _shift_odd(value, scale, shift)
        out[key] = moved
    return out


_MARKET_KEYS = ('correct_score_books_avg', 'correct_score_page_avg',
                'correct_score_site_avg')


def _map_market(rec: dict, fn) -> dict:
    """对记录里每条市均表逐项套 `fn(option, 原始值)`；`fn` 返回 None 表示原样保留。"""
    out = dict(rec)
    for key in _MARKET_KEYS:
        source = rec.get(key)
        if not isinstance(source, dict) or not source:
            continue
        moved = {}
        for option, value in source.items():
            if isinstance(value, dict):
                odd_key = 'odds' if value.get('odds') is not None else (
                    'avg' if value.get('avg') is not None else None)
                if odd_key is None:
                    moved[option] = value
                    continue
                new = fn(option, value[odd_key])
                moved[option] = value if new is None else {**value, odd_key: new}
            else:
                new = fn(option, value)
                moved[option] = value if new is None else new
        out[key] = moved
    return out


#: 等比缩放要动的**两路**赔率：市均与竞彩。
#: 只缩放市均会改变「市均/竞彩」的比值，那不是等比缩放，而是把折价率整体乘 k
#: ——实测那样做会让 58/100 场翻结论，全是变换自己制造的，不是判据的问题。
_SCALE_KEYS = _MARKET_KEYS + ('correct_score_jc_official', 'jc_score_odds')


def scale_market_exact(rec: dict, factor: float) -> dict:
    """把**整张赔率表**（市均 + 竞彩）逐项 x factor，不取整、不夹到 1.01。

    ## 为什么必须同时缩放竞彩

    A5 断言的是「**等比**缩放后结论不变」。等比缩放要保住每一项之间的**比值**；
    只缩放市均会把 `市均/竞彩` 整体乘 k，折价率、去水概率差 ΔP 全都跟着变，
    于是结论必然变——那是变换没做对，不是判据有缺陷。

    实测（100 场，`page_avg`）：

        只缩放市均   ：58/100 场结论改变   ← 变换改了相对关系，不是等比
        市均+竞彩同缩： 2/100 场结论改变   ← 真正的等比缩放

    ## 为什么必须精确（实现上的坑，不是洁癖）

    若变换里带 `round(..., 2)`，本来**恰好相等**的两个折价率会被舍入拆成不同值，
    判据就可能因此翻结论——那是变换制造的假红。实测取整版 1000 场多 9 场假红。

    `max(1.01, ...)` 同理不能用：它是**绝对下限**，会把缩放后低于 1.01 的项拉平，
    等于在变换里又埋一个绝对量。
    """
    def _scale_value(value):
        number = _to_float(value)
        return None if number is None else number * factor

    out = dict(rec)
    for key in _SCALE_KEYS:
        source = rec.get(key)
        if not isinstance(source, dict) or not source:
            continue
        moved = {}
        for option, value in source.items():
            if isinstance(value, dict):
                odd_key = 'odds' if value.get('odds') is not None else (
                    'avg' if value.get('avg') is not None else None)
                if odd_key is None:
                    moved[option] = value
                    continue
                scaled = _scale_value(value[odd_key])
                moved[option] = value if scaled is None else {**value, odd_key: scaled}
            else:
                scaled = _scale_value(value)
                moved[option] = value if scaled is None else scaled
        out[key] = moved
    return out


def invert_market_structure(rec: dict) -> dict:
    """把本场市均**按大小整体倒置**：最贵的变最便宜，反之亦然。

    关键性质：赔率的**多重集合完全不变**（还是那几个数），只有「哪个比分配哪个价」
    被反转；绝对量级一点没动。所以它只改相对结构——这正是 A6a 要测的东西。
    """
    out = dict(rec)
    for key in _MARKET_KEYS:
        source = rec.get(key)
        if not isinstance(source, dict) or len(source) < 2:
            continue
        priced = []
        for option, value in source.items():
            raw = value.get('odds') if isinstance(value, dict) else value
            number = _to_float(raw)
            if number is not None:
                priced.append((option, number))
        if len(priced) < 2:
            continue
        priced.sort(key=lambda pair: pair[1])
        order = [option for option, _ in priced]
        desc = [number for _, number in reversed(priced)]
        flipped = dict(source)
        for option, number in zip(order, desc):
            original = source[option]
            flipped[option] = ({**original, 'odds': number}
                               if isinstance(original, dict) else number)
        out[key] = flipped
    return out


def deepen_hottest_jc(rec: dict, factor: float = 0.45) -> dict:
    """只把**本场市均最低（最热）**那个比分的**竞彩**赔率 x factor。

    只动一个点、只动竞彩那一路；市均整张表一个数都不改，所以绝对量级完全不变。
    一个真在用相对折价信息的判据必须能感觉到这一下，感觉不到就等于没读竞彩那一路。
    """
    market, _jc = record_odds(rec, 'page_avg')
    if not market:
        return dict(rec)
    hottest = min(market, key=lambda option: market[option])
    out = dict(rec)
    for key in ('correct_score_jc_official', 'jc_score_odds'):
        source = rec.get(key)
        if not isinstance(source, dict) or hottest not in source:
            continue
        value = source[hottest]
        if isinstance(value, dict):
            number = _to_float(value.get('odds'))
            if number is None:
                continue
            new = {**value, 'odds': number * factor}
        else:
            number = _to_float(value)
            if number is None:
                continue
            new = number * factor
        out[key] = {**source, hottest: new}
        break
    return out


def check_sensitivity(runner, cases: list[dict], scale: float, shift: float,
                      limit: int) -> dict:
    picked = cases[:limit] if limit > 0 else list(cases)
    rows, changed = [], 0
    for case in picked:
        before = runner(case)
        after = runner({'id': case['id'], 'family': case.get('family', ''),
                        'rec': shift_record(case['rec'], scale, shift)})
        same = (before['first'], before['second']) == (after['first'], after['second'])
        changed += 0 if same else 1
        rows.append({'id': case['id'],
                     'before': f'{before["first"] or "-"}/{before["second"] or "-"}',
                     'after': f'{after["first"] or "-"}/{after["second"] or "-"}',
                     'changed': not same})
    return {'rows': rows, 'changed': changed, 'n': len(rows),
            'rate': (changed / len(rows)) if rows else 0.0,
            'scale': scale, 'shift': shift}


#: 用户定死的三档绝对规则（不是缺陷；等比缩放后命中集合会变，A5 按场排除）。
#: 数值与 `system_recognizer` / `risk_control` 保持一致。
ABS_NOISE_ODDS = 50.0
ABS_EXPLOSIVE_MIN = 15.0
ABS_EXPLOSIVE_MAX = 25.0
ABS_NOISE_GOALS = 7


def absolute_rule_hits(rec: dict) -> frozenset:
    """这一场会被三档绝对规则**剔掉或标记**哪些比分。

    判据是规则条件本身（赔率与进球数），**不比对结论**——拿结论倒推会把真正的
    缺陷也一起豁免掉。

    返回 frozenset；两个版本相等 = 命中集合没变 = 这一场不受三档规则影响。
    """
    market, jc = record_odds(rec, 'page_avg')
    hits = set()
    for score, value in list(market.items()) + list(jc.items()):
        number = _to_float(value)
        if number is None:
            continue
        text = str(score or '')
        goals = None
        if '-' in text:
            try:
                home, away = (int(x) for x in text.split('-', 1))
                goals = home + away
            except (TypeError, ValueError):
                goals = None
        if number >= ABS_NOISE_ODDS or (goals is not None and goals >= ABS_NOISE_GOALS):
            hits.add(text)
        elif ABS_EXPLOSIVE_MIN <= number <= ABS_EXPLOSIVE_MAX:
            hits.add(text)
    return frozenset(hits)


def check_scale_invariance(runner, cases: list[dict],
                           factors: tuple = (1.10, 0.80)) -> dict:
    """A5：市均**整体等比缩放后，首选/次选/方向三者逐场必须完全不变**。

    ## 这条是**不变性**断言，不是敏感性断言（方向曾经设错过）

    等比缩放 `x k` 不改变任何**相对**位置：哪项更贵、哪项更便宜、两项之比、本场内的
    分位数与 z 分数，全都逐一保持。所以一个由「本场相对位置」构成的判据，在 `x k` 下
    结论**必然逐位不变**——这不是迟钝，这是相对判据的定义。

    实测（另一条线独立复验）：z(log 市均去水隐含概率)、z(折价率)、两分量相加，
    在 x1.10 前后最大差都在 1e-15 量级，即浮点噪声。

    **所以「缩放后结论改变」才是缺陷**：说明判据里混进了**绝对量**——绝对赔率差、
    绝对门槛、未经标准化的量级。

    ## 它探的正是 `market >= 8.5` 这类缺陷

    本仓 `ScoreOddsAnalyzer._is_cold_hedge` 里有 `market_f >= 8.5`。这是**分类**阈值
    而不是判定阈值：它不改方向，它改「哪些比分算冷门票」。实测（1000 场，page_avg）：

        x1.10 等比：首选 5.00%  次选/成对 15.00%  方向 2.50%
        x0.80 等比：首选 0.50%  次选/成对 46.00%  方向 0.00%

    「首选只变 0.5%、次选变了 46%」就是这个签名的指纹：候选池的次选整批换掉。
    三者并看才看得出 52.20% 的场次被绝对门槛改写。

    ## 门槛

    零容忍：任何一场的首选/次选/方向变了即红（`changed == 0` 才算过）。
    `rate` 只用于报告。

    ## 变换必须精确

    缩放走 `scale_market_exact`（无 `round`、无 `max(1.01, ...)`）。取整会把本来相等的
    两个折价率拆成不同值，制造假红（实测取整版 1000 场多 9 场假红）。
    """
    rows = []
    changed_any = 0
    excluded = 0
    for case in cases:
        before = runner(case)
        _base_hits = absolute_rule_hits(case['rec'])
        _absolute_rules_shifted = False
        per_factor = []
        case_changed = False
        for factor in factors:
            scaled_rec = scale_market_exact(case['rec'], factor)
            if absolute_rule_hits(scaled_rec) != _base_hits:
                _absolute_rules_shifted = True
            after = runner({'id': case['id'], 'family': case.get('family', ''),
                            'rec': scaled_rec})
            triple_same = (before['first'] == after['first']
                           and before['second'] == after['second']
                           and before['direction'] == after['direction'])
            case_changed = case_changed or not triple_same
            per_factor.append({'factor': factor,
                               'after': f'{after["first"] or "-"}/{after["second"] or "-"}',
                               'direction': after['direction'] or '-',
                               'same': triple_same})
        if case_changed and _absolute_rules_shifted:
            # 三档绝对规则（>=50 / >=7球 / 15~25）是用户定死的，不是缺陷。
            # 只有「缩放让这三档的命中集合发生变化」时才排除这一场；
            # 命中集合没变却改结论的场次仍然判红（那才是判据的问题）。
            excluded += 1
            rows.append({'id': case['id'],
                         'before': f'{before["first"] or "-"}/{before["second"] or "-"}',
                         'direction': before['direction'] or '-',
                         'per_factor': per_factor,
                         'changed': case_changed,
                         'excluded': True})
            continue
        changed_any += 1 if case_changed else 0
        rows.append({'id': case['id'],
                     'before': f'{before["first"] or "-"}/{before["second"] or "-"}',
                     'direction': before['direction'] or '-',
                     'per_factor': per_factor,
                     'changed': case_changed,
                     'excluded': False})
    judged = [r for r in rows if not r.get('excluded')]
    n = len(judged)
    return {'rows': rows, 'changed': changed_any, 'n': n, 'excluded': excluded,
            'rate': (changed_any / n) if n else 0.0,
            'factors': list(factors)}


def render_scale_invariance(a5: dict) -> str:
    factors = a5['factors']
    headers = ['fixture', '原首选/次选']
    for factor in factors:
        headers += [f'x{num(factor)}', f'方向x{num(factor)}']
    headers.append('结论')
    rows = []
    for r in a5['rows'][:DETAIL_CAP]:
        cells = [r['id'], r['before']]
        for entry in r['per_factor']:
            cells += [entry['after'], entry['direction']]
        if r.get('excluded'):
            cells.append('排除')
        else:
            cells.append('不变' if not r['changed'] else '★变')
        rows.append(cells)
    factor_text = ' / '.join(f'x{num(f)}' for f in factors) or '-'
    excluded = a5.get('excluded', 0)
    head = (f'【等比缩放不变性】判定 {a5["n"]} 场 {factor_text} 后'
            f'结论改变 {a5["changed"]}/{a5["n"]} = {pct(a5["rate"])}'
            f'（要求 0，任何一场变了即红）')
    if excluded:
        head += (f'\n  另有 {excluded} 场因跨过三档绝对规则（≥50 / ≥7球 / 15~25）'
                 f'的命中集合变化而排除，不计入判定')
    if a5['n'] > DETAIL_CAP:
        head += f'（只列前 {DETAIL_CAP} 条）'
    aligns = ['left', 'left'] + ['left', 'left'] * len(factors) + ['left']
    return head + '\n  ' + table(headers, rows or [['-'] * len(headers)], aligns)


def check_relative_structure(runner, cases: list[dict],
                             floor: float = 0.20,
                             deepen_factor: float = 0.45) -> dict:
    """A6：改**相对结构**、不改绝对量级，首选改变率必须 >= floor。两个子判据都要。

      A6a 结构倒置  把本场市均按大小整体倒置（最贵变最便宜）。
                    赔率的多重集合完全不变，只换「谁配哪个价」。
      A6b 单点深压  只把本场市均**最低（最热）**那个比分的**竞彩**赔率 x deepen_factor。
                    市均一个数都不改，只加深一个点上的折价。

    与 A5 正交互补：A5 管「量级不许影响结论」，A6 管「结构必须影响结论」。
    两条合起来才说明判据**真的**建立在相对信息上。

    ## 门槛 0.20 的依据

    参照判据取 `z(市均去水隐含概率) - z(竞彩去水隐含概率)` 的最大者（纯本场标准化，
    在 A5 侧实测 0.00% 随缩放改变）。同一批变换喂给参照判据：

        结构倒置    100.00%
        单点深压     22.00%（x0.5）

    所以 0.20 是「参照判据实测值之下留一点余量」的落点：它能通过一个真在用相对信息的
    判据，又能拒掉「结构反转了首选却基本不动」的判据。深压用 x0.45（比标定时的 x0.5
    更深），参照判据在这个深度上的改变率只会更高，所以 0.20 依然成立。
    """
    rows = []
    invert_changed = deepen_changed = n = 0
    for case in cases:
        before = runner(case)
        inverted = runner({'id': case['id'], 'family': case.get('family', ''),
                           'rec': invert_market_structure(case['rec'])})
        deepened = runner({'id': case['id'], 'family': case.get('family', ''),
                           'rec': deepen_hottest_jc(case['rec'], deepen_factor)})
        inv_changed = before['first'] != inverted['first']
        dep_changed = before['first'] != deepened['first']
        n += 1
        invert_changed += 1 if inv_changed else 0
        deepen_changed += 1 if dep_changed else 0
        rows.append({'id': case['id'],
                     'before': before['first'] or '-',
                     'inverted': inverted['first'] or '-',
                     'deepened': deepened['first'] or '-',
                     'invert_changed': inv_changed,
                     'deepen_changed': dep_changed})
    return {
        'rows': rows, 'n': n,
        'invert': {'changed': invert_changed,
                   'rate': (invert_changed / n) if n else 0.0,
                   'floor': floor},
        'deepen': {'changed': deepen_changed,
                   'rate': (deepen_changed / n) if n else 0.0,
                   'floor': floor, 'factor': deepen_factor},
        'floor': floor,
    }


def render_relative_structure(a6: dict) -> str:
    inv, dep = a6['invert'], a6['deepen']
    headers = ['fixture', '原首选', '结构倒置后', f'最热竞彩x{num(dep["factor"])}后',
               '倒置', '深压']
    rows = [[r['id'], r['before'], r['inverted'], r['deepened'],
             '变' if r['invert_changed'] else '不变',
             '变' if r['deepen_changed'] else '不变']
            for r in a6['rows'][:DETAIL_CAP]]
    head = (f'【相对结构敏感性】全批 {a6["n"]} 场：'
            f'结构倒置改变 {inv["changed"]}/{a6["n"]} = {pct(inv["rate"])}'
            f'（门槛 >= {pct(inv["floor"])}）｜'
            f'最热竞彩x{num(dep["factor"])} 改变 {dep["changed"]}/{a6["n"]}'
            f' = {pct(dep["rate"])}（门槛 >= {pct(dep["floor"])}）')
    if a6['n'] > DETAIL_CAP:
        head += f'（只列前 {DETAIL_CAP} 条）'
    return head + '\n  ' + table(headers, rows or [['-'] * 6], ['left'] * 6)


def render_sensitivity(a4: dict) -> str:
    rows = [[r['id'], r['before'], r['after'], '变化' if r['changed'] else '不变']
            for r in a4['rows'][:DETAIL_CAP]]
    head = (f'【赔率敏感性】市均 ×{num(a4["scale"])} + {num(a4["shift"])}（竞彩与 λ 不动）：'
            f'{a4["changed"]}/{a4["n"]} 场结论变化 = {pct(a4["rate"])}')
    if len(a4['rows']) > DETAIL_CAP:
        head += f'（只列前 {DETAIL_CAP} 条）'
    return head + '\n  ' + table(['fixture', '平移前首选/次选', '平移后首选/次选', '结论'],
                                 rows or [['-', '-', '-', '-']],
                                 ['left', 'left', 'left', 'left'])


# =========================================================================== #
# 断言
# =========================================================================== #
def canonical_hash(rows: list[dict]) -> str:
    blob = json.dumps([{'id': r['id'], 'first': r['first'], 'second': r['second'],
                        'direction': r['direction']}
                       for r in sorted(rows, key=lambda r: r['id'])],
                      ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def build_checks(*, diff_rerun, diff_order, summary, a4, a5, a6, division,
                 hash_rerun, sensitive, order_a, order_c, args) -> dict:
    return {
        'A0': {'market_kinds': division['market_kinds'],
               # 门槛随批量伸缩：要求**至少一半场次**的市均表互不相同。
               # 绝对下限 `--min-input-kinds` 只在小批量时才起作用——30 场跑
               # 30 种是健康的，用固定的 100 会把它误判成退化。
               'floor': max(2, min(division.get('n') or args._cases_n,
                                   args.min_input_kinds) // 2),
               'absolute_floor': args.min_input_kinds,
               'market_field': division['market_field'],
               'jc_kinds': division['jc_kinds'], 'lambda_kinds': division['lambda_kinds'],
               'n': division.get('n', 0),
               'available': bool(division.get('available', True))},
        'A1': {'same': diff_rerun['same'], 'n': diff_rerun['n'],
               'diffs': diff_rerun['diffs']},
        'A2': {'value': summary['distinct_first'], 'floor': args.min_distinct,
               'n': summary['n'],
               'share': summary['max_first_share'], 'top_value': summary['max_first_value'],
               'share_ceiling': args.max_first_share,
               # 第三个口径：**首选非空率**。前两个口径只在非空场次上算占比，
               # 一批里 22% 的场次因「并列不投票」直接交白卷时它们完全看不见——
               # 这是真实踩过的坑，所以门禁必须单独堵「大面积无结论」。
               'filled': summary['filled'],
               'fill_rate': (summary['filled'] / summary['n']) if summary['n'] else 0.0,
               'fill_floor': args.min_fill_rate},
        'A3': {'share': summary['max_direction_share'],
               'ceiling': args.max_direction_share, 'counts': summary['direction_counts']},
        'A4': (dict(a4, floor=args.min_sensitivity, available=True) if sensitive else {
            'rows': [], 'changed': 0, 'n': 0, 'rate': 0.0,
            'scale': args.shift_scale, 'shift': args.shift_add,
            'floor': args.min_sensitivity, 'available': False,
            'reason': '该段读的是预计算结果，市均平移无法改变它'}),
        # A5 是**不变性**断言：等比缩放不改变任何相对位置，结论必须逐场不变。
        'A5': (dict(a5, available=True) if sensitive else {
            'rows': [], 'changed': 0, 'n': 0, 'rate': 0.0, 'factors': [],
            'available': False,
            'reason': '该段读的是预计算结果，等比缩放无法重放'}),
        # A6 是**相对结构**敏感性：只改结构、不改量级，首选必须相当比例改变。
        'A6': (dict(a6, available=True) if sensitive else {
            'rows': [], 'n': 0,
            'invert': {'changed': 0, 'rate': 0.0, 'floor': args.relative_floor},
            'deepen': {'changed': 0, 'rate': 0.0, 'floor': args.relative_floor,
                       'factor': args.deepen_factor},
            'floor': args.relative_floor, 'available': False,
            'reason': '该段读的是预计算结果，结构变换无法重放'}),
        'D1': {'hash_a': hash_rerun[0], 'hash_b': hash_rerun[1],
               'seed': args.seed, 'order_seed': args.order_seed},
        'D2': {'same': diff_order['same'], 'n': diff_order['n'],
               'diffs': diff_order['diffs'],
               'seed_a': args.seed,
               'order_a': order_a, 'order_c': order_c},
    }


def render_checks(checks: dict) -> str:
    lines = ['【回归断言】']
    failed = 0
    blocks = []

    a0 = checks['A0']
    if not a0.get('available', True):
        a0['pass'] = True
        blocks.append(('N/A', 'A0 输入多样性',
                       a0.get('reason') or '不适用', []))
    else:
        ok = a0['market_kinds'] >= a0['floor']
        a0['pass'] = ok
        failed += 0 if ok else 1
        detail = []
        if not ok:
            detail = [f'市均字段 {a0["market_field"]} 在本批只有 {a0["market_kinds"]} 种取值，'
                      f'下限 {a0["floor"]}',
                      '夹具退化，本批结果不可用于判断链路——换回 books_avg 就会这样']
        blocks.append(('PASS' if ok else 'FAIL', 'A0 输入多样性',
                       f'市均 {a0["market_kinds"]} 种（下限 ≥ {a0["floor"]}'
                       f'，即半数场次）、'
                       f'竞彩 {a0["jc_kinds"]} 种、λ 对 {a0["lambda_kinds"]} 种'
                       f'｜字段={a0["market_field"]}', detail))

    a1 = checks['A1']
    ok = not a1['diffs']
    a1['pass'] = ok
    failed += 0 if ok else 1
    blocks.append(('PASS' if ok else 'FAIL', 'A1 两遍逐场一致',
                   f'{a1["same"]}/{a1["n"]} 场一致（要求 100.00%）',
                   [f'{d["id"]}：第一遍={d.get("第一遍")} 第二遍={d.get("第二遍")}'
                    for d in a1['diffs']]))

    a2 = checks['A2']
    ok_distinct = a2['value'] >= a2['floor']
    ok_share = a2['share'] <= a2['share_ceiling']
    ok_fill = a2['fill_rate'] >= a2['fill_floor']
    ok = ok_distinct and ok_share and ok_fill
    a2['pass'] = ok
    a2['pass_distinct'] = ok_distinct
    a2['pass_share'] = ok_share
    a2['pass_fill'] = ok_fill
    failed += 0 if ok else 1
    detail = []
    if not ok_fill:
        empty = a2['n'] - a2['filled']
        detail.append(f'首选非空率 {pct(a2["fill_rate"])} 低于门槛 '
                      f'{pct(a2["fill_floor"])}（{empty}/{a2["n"]} 场没有结论）')
    if not ok_distinct:
        detail.append(f'{a2["n"]} 场里只有 {a2["value"]} 个不同首选取值，'
                      f'门槛 {a2["floor"]}；取值种类过少')
    if not ok_share:
        detail.append(f'最大单一取值 {a2["top_value"]} 占 {pct(a2["share"])}，'
                      f'上限 {pct(a2["share_ceiling"])}；分布塌在一个点上')
    blocks.append(('PASS' if ok else 'FAIL', 'A2 跨场首选分布（三口径）',
                   f'非空率 {pct(a2["fill_rate"])}（门槛 ≥ {pct(a2["fill_floor"])}）｜'
                   f'去重值 {a2["value"]} 个（门槛 ≥ {a2["floor"]}）｜'
                   f'最大单一取值 {a2["top_value"] or "-"} 占 {pct(a2["share"])}'
                   f'（上限 {pct(a2["share_ceiling"])}）', detail))

    a3 = checks['A3']
    ok = a3['share'] <= a3['ceiling']
    a3['pass'] = ok
    failed += 0 if ok else 1
    detail = []
    if not ok:
        top = max(a3['counts'], key=lambda k: a3['counts'][k]) if a3['counts'] else '-'
        detail = [f'方向 {top} 占 {pct(a3["share"])}，上限 {pct(a3["ceiling"])}；方向塌成一侧']
    blocks.append(('PASS' if ok else 'FAIL', 'A3 方向分布',
                   f'最大方向占比 {pct(a3["share"])}（上限 {pct(a3["ceiling"])}），'
                   f'分布={a3["counts"]}', detail))

    a4 = checks['A4']
    if not a4.get('available', True):
        a4['pass'] = True
        blocks.append(('N/A', 'A4 读取证明（必要）', a4.get('reason') or '不适用', []))
    else:
        ok = a4['rate'] >= a4['floor']
        a4['pass'] = ok
        failed += 0 if ok else 1
        detail = []
        if not ok:
            detail = [f'结论对赔率不敏感：{a4["changed"]}/{a4["n"]} 场变化，'
                      f'门槛 {pct(a4["floor"])}']
            detail += [f'{r["id"]}：{r["before"]} → {r["after"]}（不变）'
                       for r in a4['rows'] if not r['changed']]
        blocks.append(('PASS' if ok else 'FAIL', 'A4 读取证明（必要）',
                       f'{a4["changed"]}/{a4["n"]} 场结论随平移改变 = {pct(a4["rate"])}'
                       f'（门槛 ≥ {pct(a4["floor"])}；平移=×{num(a4["scale"])}'
                       f'+{num(a4["shift"])}）', detail))

    a5 = checks['A5']
    if not a5.get('available', True):
        a5['pass'] = True
        blocks.append(('N/A', 'A5 等比缩放不变性', a5.get('reason') or '不适用', []))
    else:
        ok = a5['changed'] == 0
        a5['pass'] = ok
        failed += 0 if ok else 1
        detail = []
        if not ok:
            detail = [f'{a5["changed"]}/{a5["n"]} 场结论随等比缩放改变（要求 0）；'
                      '判据里混进了绝对量（例如 market >= 8.5 这类绝对门槛）']
            for row in a5['rows']:
                if not row['changed']:
                    continue
                shifts = '、'.join(
                    f'×{num(e["factor"])}→{e["after"]}' for e in row['per_factor']
                    if not e['same'])
                detail.append(f'{row["id"]}：原 {row["before"]} ｜ {shifts}')
        factors = '/'.join(f'×{num(f)}' for f in a5['factors']) or '-'
        _excluded = a5.get('excluded', 0)
        _note = (f'{factors} 后结论改变 {a5["changed"]}/{a5["n"]}'
                 f' = {pct(a5["rate"])}（要求 0）')
        if _excluded:
            _note += (f'｜另有 {_excluded} 场因跨过三档绝对规则'
                      f'（≥50 / ≥7球 / 15~25）而排除')
        blocks.append(('PASS' if ok else 'FAIL', 'A5 等比缩放不变性', _note, detail))

    a6 = checks['A6']
    if not a6.get('available', True):
        a6['pass'] = True
        blocks.append(('N/A', 'A6 相对结构敏感性', a6.get('reason') or '不适用', []))
    else:
        inv, dep = a6['invert'], a6['deepen']
        ok_inv = inv['rate'] >= inv['floor']
        ok_dep = dep['rate'] >= dep['floor']
        ok = ok_inv and ok_dep
        a6['pass'] = ok
        a6['pass_invert'] = ok_inv
        a6['pass_deepen'] = ok_dep
        failed += 0 if ok else 1
        detail = []
        if not ok_inv:
            detail.append(f'结构倒置后只有 {inv["changed"]}/{a6["n"]} 场首选改变'
                          f'= {pct(inv["rate"])}，门槛 {pct(inv["floor"])}')
            detail += [f'{r["id"]}：{r["before"]} → {r["inverted"]}（倒置后首选不变）'
                       for r in a6['rows'] if not r['invert_changed']]
        if not ok_dep:
            detail.append(f'最热竞彩 ×{num(dep["factor"])} 后只有 {dep["changed"]}/{a6["n"]}'
                          f' 场首选改变 = {pct(dep["rate"])}，门槛 {pct(dep["floor"])}')
            detail += [f'{r["id"]}：{r["before"]} → {r["deepened"]}（深压后首选不变）'
                       for r in a6['rows'] if not r['deepen_changed']]
        blocks.append(('PASS' if ok else 'FAIL', 'A6 相对结构敏感性',
                       f'结构倒置 {pct(inv["rate"])}（门槛 ≥ {pct(inv["floor"])}）｜'
                       f'最热竞彩×{num(dep["factor"])} {pct(dep["rate"])}'
                       f'（门槛 ≥ {pct(dep["floor"])}）', detail))

    d1 = checks['D1']
    ok = d1['hash_a'] == d1['hash_b']
    d1['pass'] = ok
    failed += 0 if ok else 1
    blocks.append(('PASS' if ok else 'FAIL', 'D1 同参逐字节一致',
                   f'种子={d1["seed"]} 顺序种子={d1["order_seed"]}  '
                   f'哈希={d1["hash_a"][:12]}… / {d1["hash_b"][:12]}…',
                   [] if ok else ['两次运行的规范化哈希不同，输出不可复现']))

    d2 = checks['D2']
    if not d2.get('available', True):
        d2['pass'] = True
        blocks.append(('N/A', 'D2 换顺序不改结论',
                       d2.get('reason') or '不适用', []))
    else:
        ok = not d2['diffs']
        reordered = d2['order_a'] != d2['order_c']
        detail = [f'{d["id"]}：{d}' for d in d2['diffs']]
        if ok and not reordered:
            ok = False
            detail = ['换顺序种子后处理顺序没变——种子没接上，这条检查形同虚设']
        d2['pass'] = ok
        failed += 0 if ok else 1
        blocks.append(('PASS' if ok else 'FAIL', 'D2 换顺序不改结论',
                       f'种子={d2.get("seed_a", "-")} 换顺序种子后 '
                       f'{d2["same"]}/{d2["n"]} 场结论不变'
                       f'（顺序{"已改变" if reordered else "未改变"}）', detail))

    width = max(dwidth(name) for _, name, _, _ in blocks)
    for verdict, name, note, detail in blocks:
        lines.append(f'  {verdict:<4s} {pad(name, width)}  {note}')
        for line in detail[:DETAIL_CAP]:
            lines.append(f'         ✗ {line}')
        if len(detail) > DETAIL_CAP:
            lines.append(f'         ✗ …另有 {len(detail) - DETAIL_CAP} 条，见 --json 输出')

    applicable = sum(1 for k in ASSERTION_KEYS if checks[k].get('available', True))
    lines.append(f'  小结：{applicable - failed}/{applicable} 通过'
                 f'（{len(ASSERTION_KEYS) - applicable} 条不适用），{failed} 条失败')
    if failed:
        lines.append('  ↑ 失败行即回归信号：修复后这些行必须全部转为 PASS。')
    return '\n'.join(lines)


# =========================================================================== #
# 与基线对比
# =========================================================================== #
METRIC_FIELDS = (('n', 'n'), ('首选非空', 'filled'),
                 ('首选去重值', 'distinct_first'), ('成对去重', 'distinct_pair'),
                 ('次选非空率', 'second_rate'), ('市场最热重合率', 'hottest_rate'),
                 ('最大方向占比', 'max_direction_share'))


def render_compare(baseline: dict, current: dict) -> str:
    base, cur = baseline.get('summary'), current.get('summary')
    if not isinstance(base, dict) or not isinstance(cur, dict):
        return '【与基线对比】基线文件里没有 summary，跳过。'
    rows = []
    for label, field in METRIC_FIELDS:
        bv, cv = base.get(field), cur.get(field)
        if isinstance(bv, float):
            rows.append([label, pct(bv), pct(cv), delta(cv - bv, as_pct=True)])
        elif isinstance(bv, int):
            rows.append([label, str(bv), str(cv), f'{int(cv) - int(bv):+d}'])
        else:
            rows.append([label, str(bv), str(cv), '-'])
    head = (f'【与基线对比】（差值 = 本轮 − 基线；'
            f'基线 n={base.get("n")}，本轮 n={cur.get("n")}）')
    return head + '\n' + table(['指标', '基线', '本轮', '差值'], rows,
                               ['left', 'right', 'right', 'right'])


# =========================================================================== #
# main
# =========================================================================== #
def build_source(args):
    """返回 (runner, cases, 说明, 是否可以整体跳过 runner)。"""
    if args.sweep_json:
        pairs, note = load_sweep_json(Path(args.sweep_json))
        cases = [{'id': left['id'], 'family': '', 'rec': {}}
                 for left, _ in pairs]
        note += ('。注意：sweep 的 _score_pair() 是预先注入的同向固定表'
                 '（_SAME_DIRECTION_PAIRS），记录里的 predicted_score 不由赔率决定，'
                 '所以这条路径的 A4 会标 N/A')
        return {'pairs': pairs}, cases, note, True

    repo = find_repo(args.repo)
    cases, note = load_sweep_cases(repo, args.cases, args.seed)
    note += f'；市均取自 {args.market_field}'
    if args.new_module:
        return (make_new_module(repo, args.new_module_name, args.market_field),
                cases, note, False)
    if args.new_path:
        return make_new_file(Path(args.new_path)), cases, note, False
    return make_production(repo, args.market_field), cases, note, False


def input_diversity(cases: list[dict], market_field: str) -> dict:
    """这一批 fixture 的**输入**其实有几种不同取值。

    不量输入多样性就问「输出去重值几个」，会把夹具的退化算到链路头上。实测
    sweep 的 `correct_score_books_avg` 1000 场只有 1 种，`page_avg` 有 1000 种。
    """
    market_sig, jc_sig, lam_sig = {}, {}, {}
    for case in cases:
        market, jc = record_odds(case['rec'], market_field)
        lam = record_lambda(case['rec'])
        market_sig[json.dumps(market, sort_keys=True)] = 1
        jc_sig[json.dumps(jc, sort_keys=True)] = 1
        lam_sig[json.dumps(lam)] = 1
    kinds = {'market_field': market_field, 'n': len(cases),
             'market_kinds': len(market_sig),
             'jc_kinds': len(jc_sig), 'lambda_kinds': len(lam_sig),
             'available': True}
    if not market_sig or (len(market_sig) == 1 and len(market_sig) == 1
                          and next(iter(market_sig)) == '{}'):
        kinds['available'] = False
        kinds['reason'] = '本批记录里读不到任何市均（字段为空）'
    return kinds


def render_inputs(div: dict, n: int) -> str:
    warn = ''
    if div['market_kinds'] < max(2, n // 10):
        warn = ('\n  ⚠ 市均只有 %d 种——这批 fixture 的市均退化了，'
                '下面所有比例都应理解为「在这张市均表上」的结果' % div['market_kinds'])
    return ('【输入多样性】' + f'用例 {n} 场：市均 {div["market_kinds"]} 种、'
            f'竞彩 {div["jc_kinds"]} 种、λ 对 {div["lambda_kinds"]} 种'
            f'（市均取自 {div["market_field"]}）' + warn)


def run_pass(source, cases: list[dict], order_seed: int) -> list[dict]:
    """跑一遍：按 `order_seed` 洗牌后逐场取值。"""
    ordered = list(cases)
    random.Random(order_seed).shuffle(ordered)
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        return [source(case) for case in ordered]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='1000 场规模首选/次选分布测量 + 融合后稳定性回归基准（等宽中文表）')
    parser.add_argument('--repo', default=None, help='任意 checkout 根目录')
    parser.add_argument('--cases', type=int, default=1000, help='用例数（默认 1000）')
    parser.add_argument('--seed', type=int, default=20261127,
                        help='用例内容种子（与 sweep --seed 同义）')
    parser.add_argument('--order-seed', type=int, default=0,
                        help='只决定处理顺序的种子（不参与比分计算）')
    parser.add_argument('--market-field', default='page_avg',
                        choices=('page_avg', 'books_avg', 'site_avg'),
                        help='市均取记录的哪个字段（默认 page_avg；'
                             'books_avg 在 sweep 夹具里 1000 场共用一张表）')
    parser.add_argument('--order-seed-b', type=int, default=1,
                        help='D2 用的第二个顺序种子')
    parser.add_argument('--new', dest='new_path', default=None,
                        help='修复后：arbitrate_match_prediction 返回值 json')
    parser.add_argument('--new-module', action='store_true', help='修复后：现场调新模块')
    parser.add_argument('--new-module-name', default='scoreline_arbitration')
    parser.add_argument('--sweep-json', default=None,
                        help='读 sweep --runs 2 落盘的 JSON（只做两遍一致性）')
    parser.add_argument('--check', action='store_true', help='打开回归断言段')
    parser.add_argument('--min-distinct', type=int, default=8,
                        help='A2 门槛之一：首选去重值个数')
    parser.add_argument('--max-first-share', type=float, default=0.40,
                        help='A2 门槛之二：最大单一首选取值占比上限')
    parser.add_argument('--min-input-kinds', type=int, default=100,
                        help='A0 门槛：本批市均去重值个数下限（防夹具退化）')
    parser.add_argument('--scale-factors', type=float, nargs='+',
                        default=[1.10, 0.80],
                        help='A5 用的等比缩放倍数（要求结论逐场不变）')
    parser.add_argument('--relative-floor', type=float, default=0.20,
                        help='A6 门槛：结构倒置与单点深压的首选改变率下限')
    parser.add_argument('--deepen-factor', type=float, default=0.45,
                        help='A6b 用的竞彩乘数')
    parser.add_argument('--min-fill-rate', type=float, default=0.95,
                        help='A2 门槛：首选非空率下限（防大面积无结论）')
    parser.add_argument('--max-direction-share', type=float, default=0.70,
                        help='A3 上限：单一方向占比')
    parser.add_argument('--min-sensitivity', type=float, default=0.20,
                        help='A4 门槛：赔率平移后结论变化率')
    parser.add_argument('--shift-scale', type=float, default=1.10, help='A4 市均乘数')
    parser.add_argument('--shift-add', type=float, default=0.5, help='A4 市均加数')
    parser.add_argument('--sensitivity-cases', type=int, default=40,
                        help='A4 抽样场数（0=全部）')
    parser.add_argument('--top-n', type=int, default=15, help='首选频次列前几名')
    parser.add_argument('--json', dest='json_out', default=None, help='结构化结果落盘')
    parser.add_argument('--compare', default=None, help='与基线 JSON 对比')
    args = parser.parse_args(argv)

    started = time.time()
    source, cases, note, frozen = build_source(args)
    args._cases_n = len(cases)

    if frozen:
        # sweep --runs 2 的 JSON：两遍都在里面，只能做「两遍一致性」。
        pairs = source['pairs']
        rows_first = [left for left, _ in pairs]
        rows_second = [right for _, right in pairs]
        rows_reordered = rows_first            # 只有一种顺序可用
    else:
        rows_first = run_pass(source, cases, args.order_seed)
        rows_second = run_pass(source, cases, args.order_seed)
        rows_reordered = run_pass(source, cases, args.order_seed_b)

    hottest, division = {}, {}
    if not frozen:
        for case in cases:
            market, _ = record_odds(case['rec'], args.market_field)
            hottest[case['id']] = market_hottest(market)
        division = input_diversity(cases, args.market_field)
    else:
        division = {'market_field': args.market_field, 'market_kinds': 0, 'n': 0,
                    'jc_kinds': 0, 'lambda_kinds': 0, 'available': False,
                    'reason': '该段读的是预计算结果，本批没有赔率输入可供统计'}
    summary = summarize(rows_first, hottest)

    blocks = [f'【取数】{note}',
              render_inputs(division, len(cases)),
              render_summary('首选/次选分布（第一遍）', summary, args.top_n)]
    payload = {'cases': args.cases, 'seed': args.seed, 'order_seed': args.order_seed,
               'source_note': note, 'summary': summary,
               'rows_first': sorted(rows_first, key=lambda r: r['id'])}

    if args.check:
        diff_rerun = diff_runs(rows_first, rows_second, '第一遍', '第二遍')
        if frozen:
            diff_order = {'n': len(rows_first), 'same': len(rows_first), 'diffs': [],
                          'label_a': '顺序A', 'label_b': '顺序B', 'top_n': DETAIL_CAP}
        else:
            diff_order = diff_runs(rows_first, rows_reordered, '顺序A', '顺序B')

        sensitive = bool(not frozen and getattr(source, 'market_sensitive', False))
        a4 = (check_sensitivity(source, cases, args.shift_scale, args.shift_add,
                                args.sensitivity_cases) if sensitive else {})
        a5 = (check_scale_invariance(source, cases, tuple(args.scale_factors))
              if sensitive else {})
        a6 = (check_relative_structure(source, cases, args.relative_floor,
                                       args.deepen_factor)
              if sensitive else {})

        checks = build_checks(diff_rerun=diff_rerun, diff_order=diff_order,
                              summary=summary, a4=a4, a5=a5, a6=a6,
                              division=division,
                              hash_rerun=(canonical_hash(rows_first), canonical_hash(rows_second)),
                              sensitive=sensitive,
                              order_a=[r['id'] for r in rows_first],
                              order_c=[r['id'] for r in rows_reordered],
                              args=args)
        if frozen:
            # 没有第二份顺序可用，D2 对本段不适用。
            checks['D2'] = {'same': 0, 'n': 0, 'diffs': [], 'seed_a': args.seed,
                            'order_a': [], 'order_c': [], 'available': False,
                            'reason': '该段只有一份预计算顺序，换顺序检查不适用'}

        blocks.append(render_diff(diff_rerun))
        if not frozen:
            blocks.append(render_diff(diff_order).replace('两遍逐场对比', '换顺序逐场对比'))
        if sensitive:
            blocks.append(render_sensitivity(checks['A4']))
            blocks.append(render_scale_invariance(checks['A5']))
            blocks.append(render_relative_structure(checks['A6']))
        blocks.append(render_checks(checks))
        payload['checks'] = checks

    if args.compare:
        baseline = json.loads(Path(args.compare).read_text(encoding='utf-8'))
        blocks.append(render_compare(baseline, payload))

    failed = 0
    if args.check:
        for key in ASSERTION_KEYS:
            if not payload['checks'][key].get('pass', True):
                failed += 1
        blocks.append('【回归结论】' + ('全部通过' if not failed else f'{failed} 条断言失败（见上）'))

    print('\n\n' + ('\n\n' + '=' * 78 + '\n\n').join(blocks))

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True), encoding='utf-8')
        print(f'\n结构化结果已写入 {args.json_out}')

    print(f'[耗时] {time.time() - started:.1f}s  用例={len(cases)}', file=sys.stderr)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
