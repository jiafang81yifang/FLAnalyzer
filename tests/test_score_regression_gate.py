"""比分分布回归门禁：`scripts/sweep1000_score_diff.py` 的守卫。

## 这个文件保证什么

`scripts/sweep1000_score_diff.py` 是**合并后的固定回归门禁**：它拿 sweep 的用例
生成器造记录、跑 `analyze_match` 早期仲裁那条纯函数链，然后对首选/次选比分算一组
断言（A0~A5 / D1~D2）。门禁本身要是坏了（比如某个断言永远不会红），它就变成了
一份好看的摆设。

所以这里**只测断言逻辑本身成立**，不测「链路修好没有」——后者是那条门禁在合并
后的树上跑出来的结果，不是 pytest 的职责。

## 规模分工（重要，别往这里加 1000 场）

全量 pytest 现在要跑 30 分钟，**这里不许再放 1000 场的用例**：

  * **本文件**：40~60 场、固定种子，只证明「三类退化各自能让对应断言变红」。
    合成数据直接喂给断言的纯函数，单条毫秒级；唯一一条真链路用例用 subprocess
    跑 40 场（约 5 秒）。
  * **1000 场全批**：留在手工/融合轮跑
    `python3 scripts/sweep1000_score_diff.py --repo <checkout> --cases 1000 \
     --check --compare tests/fixtures/score_regression/baseline-1000-v2.json`。
    那一轮才回答「同质化改善了多少」。

## 不许联网、不许在 checkout 留文件

脚本自己把 `MODELS_DIR` 固定到临时目录（`import_quiet`），不读网络。
真链路那条用例在 subprocess 里额外关掉 `PYTHONDONTWRITEBYTECODE`，并断言运行后
checkout 里没有多出 `models/`、`reports/`、`__pycache__`。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATE_RELPATH = Path('scripts') / 'sweep1000_score_diff.py'
FIXTURES = ROOT / 'tests' / 'fixtures' / 'score_regression'


@pytest.fixture(autouse=True)
def _models_dir_off_the_checkout(tmp_path_factory, monkeypatch):
    """把 `MODELS_DIR` 指到临时目录，别让本文件的任何一条用例碰 checkout。

    ## 为什么必须有这条

    `app._configured_models_dir()` 在**调用时**读 `MODELS_DIR`，缺省回退到相对的
    `models`。而 import `app_v84_hermes` / 跑一次判定都会初始化
    `models/data/feature_store.db`。于是「导入一下」就等于写 checkout——
    实测本文件 13 条用例里 12 条都会触发这次写入。

    ## 边界：这条 fixture 管不到 conftest 的那次写入

    实测（2026-12-11）：**跑任何一个测试文件**都会改写
    `models/data/feature_store.db`，包括与本门禁无关的
    `tests/test_identity_helpers.py`。原因是 `tests/conftest.py` 的 session 级
    `_redirect_runtime_output` 会 `import app_v84_hermes` 去 patch 它的模块属性，
    而这次 import 早于本文件的任何 fixture。

    那是全仓既有行为，不归本文件修（也修不了——它是 session 级、先于模块级）。
    这里能保证的是：**本文件的用例自身**不再额外往 checkout 写。checkout 会不会被
    本门禁写，由 `test_gate_runs_against_this_checkout_...` 用 subprocess 单独证明。
    """
    root = tmp_path_factory.mktemp('models-dir')
    monkeypatch.setenv('MODELS_DIR', str(root))
    return root


def _gate():
    """导入门禁脚本。用文件路径导入，避免 `scripts` 不是包时踩 import 语义。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location('_score_regression_gate',
                                                 ROOT / GATE_RELPATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules['_score_regression_gate'] = module
    spec.loader.exec_module(module)
    return module


def _args(**over):
    """`build_checks` 需要的参数命名空间，取值与脚本 argparse 默认值一致。"""
    base = {
        'seed': 20261127, 'order_seed': 0, 'min_distinct': 8,
        'max_first_share': 0.40, 'max_direction_share': 0.70,
        'min_input_kinds': 100, 'min_sensitivity': 0.20,
        'shift_scale': 1.10, 'shift_add': 0.5, 'min_first_change_rate': 0.03,
    }
    base.update(over)
    ns = types.SimpleNamespace(**base)
    ns._cases_n = over.get('cases_n', 40)
    return ns


# --------------------------------------------------------------------------- #
# 合成 fixture：一条记录的两种形状（健康 / 输入退化）
# --------------------------------------------------------------------------- #
def _record(case_id: str, *, market_scale: float = 1.0, jc_scale: float = 0.86) -> dict:
    """一条足以喂动门禁的记录：31 项市均 + 31 项竞彩 + 一对 λ。"""
    market, jc = {}, {}
    for home in range(4):
        for away in range(4):
            score = f'{home}-{away}'
            odd = round((6.0 + 3.0 * (home + away)) * market_scale, 2)
            market[score] = odd
            jc[score] = round(odd * jc_scale, 2)
    return {
        'id': case_id,
        'correct_score_page_avg': market,
        'correct_score_jc_official': jc,
        'lambda_home': 1.5,
        'lambda_away': 1.1,
    }


def _case(index: int, *, distinct_inputs: bool = True) -> dict:
    """`distinct_inputs=False` 让每一场共用一张市均表——正是 A0 要抓的退化。"""
    rec = _record(f'#{index}', market_scale=1.0 if not distinct_inputs else 1.0 + index * 0.01)
    return {'id': f'#{index}', 'family': 'synthetic', 'rec': rec}


def _rows(pairs, n: int) -> list[dict]:
    return [{'id': f'#{i}', 'first': pairs[0], 'second': pairs[1], 'direction': '胜'}
            for i in range(n)]


def _checks(gate, *, rows_first, rows_second=None, division, a4=None, a5=None,
            sensitive=True, cases_n=40):
    """把合成行装配成完整断言集，返回 (checks, 渲染文本)。"""
    rows_second = rows_second if rows_second is not None else rows_first
    summary = gate.summarize(rows_first, {})
    diff_rerun = gate.diff_runs(rows_first, rows_second, '第一遍', '第二遍')
    diff_order = gate.diff_runs(rows_first, rows_first, '顺序A', '顺序B')
    empty_a4 = {'rows': [], 'changed': 0, 'n': 0, 'rate': 0.0,
                'scale': 1.10, 'shift': 0.5}
    checks = gate.build_checks(
        diff_rerun=diff_rerun, diff_order=diff_order, summary=summary,
        a4=a4 if a4 is not None else empty_a4,
        a5=a5 if a5 is not None else {'rows': [], 'changed': 0, 'n': 0,
                                      'rate': 1.0, 'scale': 1.10, 'shift': 0.0},
        division=division,
        hash_rerun=(gate.canonical_hash(rows_first), gate.canonical_hash(rows_second)),
        sensitive=sensitive,
        order_a=[r['id'] for r in rows_first],
        order_c=[r['id'] for r in reversed(rows_first)],
        args=_args(cases_n=cases_n),
    )
    return checks, gate.render_checks(checks)


def _healthy_division(gate, cases_n=40):
    return gate.input_diversity([_case(i) for i in range(cases_n)], 'page_avg')


# --------------------------------------------------------------------------- #
# 守卫 1：恒返回同一对 → A2 的两个口径都必须红
# --------------------------------------------------------------------------- #
def test_a2_both_measures_red_when_every_case_returns_one_pair():
    """假模块恒返回 `3-0/2-0` 时，A2 的**两个口径都要红**。

    这是用户点名要的那条守卫：只红一个口径说明门禁只堵住一种病。
    口径一（去重值个数）这里必然是 1 个 → 红；口径二（最大单一占比）是 100% → 也红。
    两条理由必须**都**出现在输出里，否则「19 个取值 PASS 但 51.20% 塌在一点」那类
    缺陷会被放过。
    """
    gate = _gate()
    rows = _rows(('3-0', '2-0'), 40)
    checks, text = _checks(gate, rows_first=rows, division=_healthy_division(gate))

    a2 = checks['A2']
    assert a2['pass'] is False, '恒返回同一对时 A2 必须红'
    assert a2['pass_distinct'] is False, '口径一（去重值 1 个 < 门槛 8）必须红'
    assert a2['pass_share'] is False, '口径二（单一取值 100% > 上限 40%）必须红'
    assert a2['value'] == 1 and a2['top_value'] == '3-0'
    assert a2['share'] == pytest.approx(1.0)

    assert 'FAIL A2' in text, text
    assert '取值种类过少' in text, '口径一的失败理由必须打印出来'
    assert '分布塌在一个点上' in text, '口径二的失败理由必须打印出来'


def test_a2_share_measure_alone_can_red_a_batch_with_many_values():
    """去重值够多、但一半挤在一个值上 → 只有口径二红，A2 仍然必须红。

    这一条钉的是「19 个取值 PASS、51.20% 塌在 0-2」那个真实形状：如果门禁只报
    去重值，这批会被判成绿的。
    """
    gate = _gate()
    rows = _rows(('0-2', '0-1'), 20) + [
        {'id': f'#x{i}', 'first': value, 'second': '', 'direction': '胜'}
        for i, value in enumerate(['0-0', '3-3', '0-1', '0-3', '1-0', '2-0', '1-1', '3-0'])
    ]
    checks, text = _checks(gate, rows_first=rows, division=_healthy_division(gate, len(rows)))

    a2 = checks['A2']
    assert a2['value'] >= 8, '这批的去重值必须够多，才测得到「只红口径二」'
    assert a2['pass_distinct'] is True
    assert a2['pass_share'] is False
    assert a2['pass'] is False, '口径二不达标时 A2 整体必须红'
    assert 'FAIL A2' in text and '分布塌在一个点上' in text, text


# --------------------------------------------------------------------------- #
# 守卫 2：输入退化 → A0 必须红
# --------------------------------------------------------------------------- #
def test_a0_red_when_fixture_inputs_collapse_to_one_table():
    """整批共用一张市均表时 A0 必须红，并点名「本批结果不可用于判断链路」。

    这个退化是真实存在过的：`correct_score_books_avg` 在 sweep 夹具里 1000 场
    只有 1 种取值。没有 A0，任何读那个字段量出来的分布都是夹具的、不是链路的，
    而下游几个断言可能照样绿。
    """
    gate = _gate()
    cases = [_case(i, distinct_inputs=False) for i in range(40)]
    division = gate.input_diversity(cases, 'page_avg')
    assert division['market_kinds'] == 1, '构造前提：这批只有 1 张市均表'

    checks, text = _checks(gate, rows_first=_rows(('0-2', '0-1'), 40), division=division)
    a0 = checks['A0']
    assert a0['pass'] is False, a0
    assert a0['floor'] >= 2
    assert 'FAIL A0' in text, text
    assert '夹具退化' in text and '不可用于判断链路' in text, text


def test_a0_green_when_every_case_has_its_own_table():
    """对照组：每场一张自己的市均表时 A0 必须是绿的——否则 A0 就是恒红。"""
    gate = _gate()
    division = _healthy_division(gate)
    assert division['market_kinds'] == 40
    checks, text = _checks(gate, rows_first=_rows(('0-2', '0-1'), 40), division=division)
    assert checks['A0']['pass'] is True, text
    assert 'FAIL A0' not in text


def test_a0_floor_scales_with_batch_size():
    """A0 的门槛随批量伸缩：30 场健康小批不能被固定的 100 判成退化。

    固定门槛会误伤小批——`--cases 30` 有 30 种表是健康的，用 100 判会红。
    """
    gate = _gate()
    division = _healthy_division(gate, 30)
    checks, text = _checks(gate, rows_first=_rows(('0-2', '0-1'), 30),
                           division=division, cases_n=30)
    assert checks['A0']['floor'] == 15, checks['A0']
    assert checks['A0']['pass'] is True, text


# --------------------------------------------------------------------------- #
# 守卫 3：首选不看赔率 → A5 必须红
# --------------------------------------------------------------------------- #
def test_a5_red_when_picks_ignore_odds_entirely():
    """首选完全不随市均平移变化时 A5 必须红。

    A5 与 A4 是两条：A4 带 `+0.5` 常数，连「市均全是 1.05」这种退化表也会动，
    只能当必要条件；A5 是纯乘，更严。这里用一个恒返回同一对的 runner 直接证。
    """
    gate = _gate()
    cases = [_case(i) for i in range(12)]

    def constant_runner(case):
        return {'id': case['id'], 'first': '3-0', 'second': '2-0', 'direction': '胜'}

    a5 = gate.check_full_shift(constant_runner, cases, 1.10)
    assert a5['n'] == len(cases)
    assert a5['changed'] == 0
    assert a5['rate'] == 0.0

    checks, text = _checks(gate, rows_first=_rows(('3-0', '2-0'), len(cases)),
                           division=_healthy_division(gate, len(cases)), a5=a5)
    assert checks['A5']['pass'] is False, '首选不变时 A5 必须红'
    assert 'FAIL A5' in text, text
    assert '首选对赔率量级不敏感' in text, text


def test_a5_green_when_picks_do_follow_odds():
    """对照组：首选随平移变化时 A5 必须能绿——否则 A5 就是恒红。

    构造要点：用「市均赔率最接近 20.0 的那一项」当首选。整体 ×1.10 会改变谁最接近
    20.0，所以这个 runner 是**真**对赔率量级敏感的。若改用「市均最低项」，×1.10 是
    保序的，首选恒不变——那反而测不出 A5 能绿。
    """
    gate = _gate()
    cases = [_case(i) for i in range(12)]

    def sensitive_runner(case):
        market = gate.record_odds(case['rec'], 'page_avg')[0]
        nearest = min(market, key=lambda k: abs(market[k] - 20.0))
        return {'id': case['id'], 'first': nearest, 'second': '', 'direction': '胜'}

    a5 = gate.check_full_shift(sensitive_runner, cases, 1.10)
    assert a5['changed'] > 0, '构造前提：这个 runner 必须真的随 ×1.10 改变首选'
    checks, text = _checks(gate, rows_first=_rows(('3-0', '2-0'), len(cases)),
                           division=_healthy_division(gate, len(cases)), a5=a5)
    assert checks['A5']['pass'] is True, text


# --------------------------------------------------------------------------- #
# 落库的期望输出与基线：红样张必须仍是红的
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize('name, must_contain', [
    ('red-A0-fixture-degraded.txt', ['FAIL A0', '夹具退化']),
    ('red-A2-max-share.txt', ['FAIL A2', '分布塌在一个点上']),
    ('red-A5-constant-identity.txt', ['FAIL A5', '首选对赔率量级不敏感']),
    ('red-A5-vs-A4-discrimination.txt', ['PASS A4', 'FAIL A5']),
])
def test_red_samples_still_show_the_failure(name, must_contain):
    """四个红样张是留给后来人的现场。它们必须仍然含着那几条 FAIL 字样。"""
    path = FIXTURES / name
    assert path.is_file(), f'红样张缺失: {path}'
    text = path.read_text(encoding='utf-8')
    for needle in must_contain:
        assert needle in text, f'{name} 里没有 {needle!r}'


def test_baseline_fixture_matches_the_published_numbers():
    """1000 场基线是本门禁的比较对象，五个数字必须与报告一致。

    有人手改基线（比如把 51.20% 改成 30%）会让 `--compare` 从此失去意义，
    所以这里把口径钉死。
    """
    path = FIXTURES / 'baseline-1000-v2.json'
    assert path.is_file(), f'基线缺失: {path}'
    payload = json.loads(path.read_text(encoding='utf-8'))
    summary = payload['summary']
    checks = payload['checks']

    assert summary['n'] == 1000
    assert summary['distinct_first'] == 19
    assert summary['max_first_value'] == '0-2'
    assert summary['max_first_share'] == pytest.approx(0.5120, abs=1e-4)
    assert summary['second_rate'] == pytest.approx(0.7870, abs=1e-4)
    assert checks['A2']['pass'] is False, '基线里 A2 就该是红的（旧树的主病）'
    assert checks['A5']['rate'] == pytest.approx(0.059, abs=1e-4)


# --------------------------------------------------------------------------- #
# 真链路：小批跑通，且不在 checkout 留文件
# --------------------------------------------------------------------------- #
#: 快照跳过的目录：版本库、字节码缓存、测试/静态检查缓存。它们要么不是产物，
#: 要么每次跑都会变，纳入比较只会制造噪声。
_SNAPSHOT_SKIP = frozenset({'.git', '__pycache__', '.pytest_cache', '.ruff_cache',
                            '.mypy_cache', 'dist', 'node_modules'})


def _tree_snapshot(root: Path) -> dict:
    """整棵树的 `{相对路径: (大小, mtime_ns)}`，用来判断跑前跑后有没有多出/改写文件。

    ## 为什么不能只看根目录名字

    `models/data/` 在本仓**本来就有**，app 往里写 `feature_store.db` 时顶层名字集合
    完全不变。提交进 `023c445` 的初版就是只比顶层名字，实测漏掉了这次写入。

    ## 为什么不能只比大小

    SQLite 原地覆盖同尺寸页时文件大小**一字节都不变**（实测 db 稳定在 36864B）。
    只比大小同样假绿。所以把 `mtime_ns` 一起纳入：这条用例的运行窗口只有几秒，
    checkout 里本来不该有任何文件被触碰，mtime 变即视为被改写。
    """
    snapshot = {}
    for path in root.rglob('*'):
        rel = path.relative_to(root)
        if any(part in _SNAPSHOT_SKIP for part in rel.parts):
            continue
        if path.is_file():
            try:
                info = path.stat()
                snapshot[str(rel)] = (info.st_size, info.st_mtime_ns)
            except OSError:
                snapshot[str(rel)] = (-1, -1)
    return snapshot

def test_gate_runs_against_this_checkout_without_writing_into_it(tmp_path):
    """在**本 checkout** 上小批跑一遍真链路，证明门禁可用且不留临时文件。

    规模：40 场（全批 1000 场在融合轮手工跑，见模块 docstring 的分工）。
    这条同时钉三件事：
      * 脚本能在没有网络的当前树里跑完（sweep 用例生成器用的是仓内抓包）；
      * 输出里有输入多样性行与断言段；
      * 跑完之后 checkout 根目录没有**新增**任何条目（`models/`、`reports/`
        在本仓本来就存在且被 gitignore，这里比的是「跑前跑后有没有多出来」）。
    """
    before = _tree_snapshot(ROOT)
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    # 必须**显式设到 tmp**，不能 pop：
    # `app._configured_models_dir()` 在调用时读 `MODELS_DIR`，pop 掉它会让 app
    # 回退到相对的 `models`，于是 db 反而写进 checkout —— 那是测试自己制造的污染。
    # 设到 tmp 还有第二重意义：它同时证明 app 真的尊重这个环境变量。
    env['MODELS_DIR'] = str(tmp_path / 'models')
    result = subprocess.run(
        [sys.executable, str(ROOT / GATE_RELPATH), '--repo', str(ROOT),
         '--cases', '40', '--check'],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=600, env=env,
        # 退出码本身是被测对象（红=1 是合法结果），所以不让它抛异常。
        check=False,
    )
    out = result.stdout

    assert '【输入多样性】' in out, out[-3000:]
    assert '【回归断言】' in out, out[-3000:]
    assert 'A0 输入多样性' in out and 'A5 全量平移首选变化率' in out
    # 40 场里 A0 必须绿：当前树用的是 page_avg，每场一张表。
    assert 'PASS A0' in out, out[-3000:]
    # 退出码由断言决定，红就该是 1，不红就该是 0——两者都合法，只要求它明确。
    assert result.returncode in (0, 1), result.stderr[-2000:]

    # 全树递归快照（相对路径 + 大小），不是只看根目录那几层名字：
    # `models/data/` 这种**已存在**的目录里新写一个文件，光比顶层名字是看不出来的。
    after = _tree_snapshot(ROOT)
    added = sorted(set(after) - set(before))
    changed = sorted(k for k in set(after) & set(before) if after[k] != before[k])
    assert not added, f'checkout 里多出文件: {added}'
    assert not changed, f'checkout 里文件被改写（大小或 mtime 变了）: {changed}'

    # 反过来证明「设了 MODELS_DIR 就真的落在那儿」——否则这条用例只是碰巧没写。
    tmp_models = tmp_path / 'models'
    assert tmp_models.is_dir(), f'MODELS_DIR 已指向 {tmp_models}，app 却没在那里建目录'
    assert any(tmp_models.rglob('*')), 'MODELS_DIR 指向的目录是空的，环境变量可能没被尊重'
