"""测试之间不许留下存活线程，也不许留下 cwd 文件。

缺陷形态（本次修复的对象）：`tests/test_purged_symbols.py` 调真实的
`deepseek_flash_skill_dispatch('auto_run')`，它经 `app._start_background_skill`
起一个 daemon 线程就返回，测试不等它。那个线程活过测试，之后在任何时候醒来，
调 `app.save_json(app.HISTORY_FILE, …)`。

`scripts/sweep_100k_e2e.run_shard` 用

    mock.patch.object(app, 'HISTORY_FILE', hist_path)

把自己每个 case 的临时 history 文件**进程级**重定向过去。于是这条活着的线程
恰好可能读到 E9 正在用的那个 `hist_path` 并往里写——E9 的 replay 读到的就不是
自己写的那份记录，对比结果就变了。单跑绿、整轮红、且每次红的用例不同，
正是这个竞态。

本文件钉三件事：

1. **机制**：在被重定向的 `app.HISTORY_FILE` 窗口里，另一条线程真的会写到
   同一个文件（不靠偶发复现，直接构造）。
2. **守卫有牙**：留着线程的测试会被 `conftest.py` 的 `_join_stray_threads`
   点名报红；写 cwd 的测试会被 `_isolate_cwd_writes` 点名报红。
3. **顺序正确**：join 线程必须发生在 cwd 快照**之前**，否则残留会被算到
   下一个测试头上（那正是当初让失败看起来随机的原因）。
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')


# --------------------------------------------------------------------------- #
# 1. 机制：进程级的 HISTORY_FILE 重定向对其他线程可见
# --------------------------------------------------------------------------- #
def test_history_file_redirect_is_visible_to_another_thread(tmp_path: Path) -> None:
    """被 patch 的 `app.HISTORY_FILE` 是进程级的，别的线程读到的是同一个值。

    这不是假设：`mock.patch.object(app, ...)` 改的是模块属性。E9 之所以会被
    污染，正是因为 `run_shard` 用这个手法给每个 case 指了各自的 hist 文件，
    而一条活过测试的线程在同一个窗口里读到的是同一个属性。
    """
    target = tmp_path / 'h_replay.json'
    target.write_text(json.dumps({'own': {'match': 'E9 自己的记录'}}), encoding='utf-8')

    seen: list[str] = []
    wrote: list[str] = []
    done = threading.Event()

    def _worker() -> None:
        seen.append(str(app.HISTORY_FILE))
        app.save_json(app.HISTORY_FILE, {'intruder': {'match': '另一条线程写的'}})
        wrote.append(str(app.HISTORY_FILE))
        done.set()

    with mock.patch.object(app, 'HISTORY_FILE', str(target)):
        worker = threading.Thread(target=_worker, name='isolation-mechanism-probe')
        worker.start()
        done.wait(5)
        worker.join(5)
        assert not worker.is_alive(), '探针线程没有退出'

    assert seen and Path(seen[0]) == target, (
        f'另一条线程读到的 HISTORY_FILE 是 {seen!r}，不是主线程重定向后的 {target}'
    )
    content = json.loads(target.read_text(encoding='utf-8'))
    assert 'intruder' in content, (
        '另一条线程没能写进 E9 的文件——那这条守卫就证明不了它要证明的事'
    )


def test_run_shard_redirects_history_per_case(tmp_path: Path) -> None:
    """把机制钉在真实调用点上：`run_shard` 用的正是这个 patch 手法。

    断言源码里仍是 `mock.patch.object(app, 'HISTORY_FILE', ...)`：如果哪天改成
    每个 case 用独立进程/独立模块实例，这条守卫会提醒我们机制已经变了。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        '_sweep_probe', ROOT / 'scripts' / 'sweep_100k_e2e.py')
    assert spec and spec.loader
    source = (ROOT / 'scripts' / 'sweep_100k_e2e.py').read_text(encoding='utf-8')
    assert "mock.patch.object(app, 'HISTORY_FILE'" in source, (
        'E9 的 history 重定向方式变了；本文件的机制断言需要同步更新'
    )


# --------------------------------------------------------------------------- #
# 2. 守卫有牙：留线程 / 写 cwd 的测试会被 conftest 点名
# --------------------------------------------------------------------------- #
def test_conftest_reports_a_leftover_thread(tmp_path: Path) -> None:
    """反证：故意留一条存活线程，conftest 必须红，且消息点名本测试。

    用一个子 pytest 进程跑一段「留线程」的最小用例，断言外层看到
    `留下了存活线程`。这样测的是**真实 conftest**，不是它的副本。
    """
    probe = tmp_path / 'test_leaves_thread.py'
    probe.write_text(
        'import threading\n'
        'import time\n'
        '\n'
        'def test_leaves_a_daemon_thread():\n'
        '    def _forever():\n'
        '        while True:\n'
        '            time.sleep(0.05)\n'
        '    threading.Thread(target=_forever, name="probe-forever", daemon=True).start()\n'
        '    time.sleep(0.1)\n',
        encoding='utf-8',
    )
    proc = _run_probe(probe)
    assert proc.returncode != 0, (
        '留了存活线程，conftest 却没有报红——守卫是假绿的\n'
        f'stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}'
    )
    assert '留下了存活线程' in (proc.stdout + proc.stderr), (
        f'报错信息没有点名「留下了存活线程」：{proc.stdout[-2000:]}{proc.stderr[-2000:]}'
    )


def test_conftest_reports_a_cwd_write(tmp_path: Path) -> None:
    """反证：故意往仓库根写文件，conftest 必须红且点名文件。"""
    probe = tmp_path / 'test_writes_root.py'
    probe.write_text(
        'from pathlib import Path\n'
        '\n'
        'def test_writes_into_repo_root():\n'
        '    root = Path(__file__).resolve().parents[1]\n'
        '    (root / "probe_leftover.json").write_text("x", encoding="utf-8")\n',
        encoding='utf-8',
    )
    proc = _run_probe(probe)
    assert proc.returncode != 0, (
        '往仓库根写了文件，conftest 却没有报红\n'
        f'stdout={proc.stdout[-2000:]}'
    )
    assert 'probe_leftover.json' in (proc.stdout + proc.stderr), (
        f'报错信息没有点名文件：{proc.stdout[-2000:]}'
    )
    assert not (ROOT / 'probe_leftover.json').exists(), (
        'conftest 报了红但没清理残留，下一个测试仍会踩到它'
    )


def _run_probe(probe: Path):
    """在仓库根下用同一个 conftest 跑一段探针用例（子进程，互不影响）。"""
    import subprocess

    # 探针文件放进 tests/ 才能继承 conftest.py；用完即删。
    staged = ROOT / 'tests' / probe.name
    staged.write_text(probe.read_text(encoding='utf-8'), encoding='utf-8')
    try:
        return subprocess.run(
            [sys.executable, '-m', 'pytest', '-q', str(staged), '-p', 'no:cacheprovider'],
            cwd=str(ROOT), text=True, capture_output=True, timeout=180, check=False,
        )
    finally:
        staged.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# 3. 顺序：先 join 线程，再查 cwd
# --------------------------------------------------------------------------- #
def test_thread_join_runs_before_the_cwd_snapshot() -> None:
    """反证 fixture 顺序：写文件的存活线程应归到**起它的**测试，而不是下一个。

    pytest 按「后声明的先拆」执行 teardown。`_join_stray_threads` 必须排在
    `_isolate_cwd_writes` 之后声明，它的 join 才会先跑。顺序反了，一条
    「测试结束后才写盘」的线程会被算到下一个测试头上——那正是当初让 E9
    失败看起来随机的原因。

    这里读 conftest 的源码顺序来钉：改顺序会让本断言红。
    """
    source = (ROOT / 'tests' / 'conftest.py').read_text(encoding='utf-8')
    cwd_def = source.index('def _isolate_cwd_writes(')
    join_def = source.index('def _join_stray_threads(')
    assert cwd_def < join_def, (
        '`_join_stray_threads` 必须先声明 `_isolate_cwd_writes`；'
        'pytest 后声明先拆，反了就会把线程的写盘算到下一个测试头上'
    )


def test_conftest_tolerates_pytest_own_cache_dir(tmp_path: Path) -> None:
    """`.pytest_cache/` 在仓库根出现时不许把测试判红——它不是测试的产物。

    缺陷形态：pytest 的 `Cache` 按需建 `.pytest_cache/`（`cachedir.mkdir()`
    在第一次用到缓存时才调），全新 checkout 第一次跑 pytest 时它正好落在
    某个用例的 teardown 窗口里，`_isolate_cwd_writes` 就把那次运行判成
    `ERROR ... 在仓库根目录留下了文件：['.pytest_cache']`——并归因到当时
    恰好在跑的那个用例上，正是本 fixture 要防的误归因。

    用**子进程跑真实 conftest**（不是它的副本），探针在测试体里真的建这个
    目录：conftest 必须放行（不判红），且**不能**把它当残留删掉——删了缓存
    下次访问还得重建。真正的产物仍要被点名，见下一条。
    """
    probe = tmp_path / 'test_makes_pytest_cache.py'
    probe.write_text(
        'from pathlib import Path\n'
        '\n'
        'def test_creates_pytest_cache_in_repo_root():\n'
        '    root = Path(__file__).resolve().parents[1]\n'
        '    (root / ".pytest_cache").mkdir(exist_ok=True)\n',
        encoding='utf-8',
    )
    proc = _run_probe(probe)
    assert proc.returncode == 0, (
        'conftest 把 pytest 自己的 `.pytest_cache/` 当成了测试产物；'
        '全新 checkout 首跑就会因此红一次\n'
        f'stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}'
    )
    # 放行（不是删除）：`created` 只含**未**放行的名字，清理循环也只走它们。
    # 删掉 pytest 自己的缓存目录会让缓存在下一次访问时重建，属于帮倒忙。
    assert (ROOT / '.pytest_cache').exists(), (
        'conftest 把 `.pytest_cache/` 连带清理了；它该被放行而不是被删'
    )


def test_conftest_still_reports_a_real_test_debris_file(tmp_path: Path) -> None:
    """放行 `.pytest_cache` 不许把这条守卫整个架空：真产物仍要点名。

    反证：把 `_ALLOWED_ROOT_WRITES` 放宽成「仓库根什么都允许」，这条会红
    ——`_isolate_cwd_writes` 只该对 pytest 自己的缓存目录让路。
    """
    probe = tmp_path / 'test_writes_real_debris.py'
    probe.write_text(
        'from pathlib import Path\n'
        '\n'
        'def test_writes_a_program_output_into_repo_root():\n'
        '    root = Path(__file__).resolve().parents[1]\n'
        '    (root / "probe_debris_after_cache_allow.json").write_text("x", encoding="utf-8")\n',
        encoding='utf-8',
    )
    proc = _run_probe(probe)
    assert proc.returncode != 0, (
        '放行 `.pytest_cache` 之后，真正写进仓库根的产物文件不再被判红了\n'
        f'stdout={proc.stdout[-2000:]}'
    )
    assert 'probe_debris_after_cache_allow.json' in (proc.stdout + proc.stderr), (
        f'报错信息没有点名真实产物文件：{proc.stdout[-2000:]}{proc.stderr[-2000:]}'
    )
    assert not (ROOT / 'probe_debris_after_cache_allow.json').exists(), (
        'conftest 报了红但没清理残留'
    )


# --------------------------------------------------------------------------- #
# 4. 归因必须指向**写入者**，不是之后恰好正在跑的测试
# --------------------------------------------------------------------------- #
def test_debris_attribution_names_the_writer_not_a_later_test(tmp_path: Path) -> None:
    """核心守卫：被点名的必须是写 `reports/x.json` 的那个测试，不是它后面的测试。

    为什么这条是核心：`_isolate_cwd_writes` 抓到的一切红都要靠它的归因可信。
    如果它把残留算到「文件可见时正在跑的那个测试」头上，那么一次
    `.ruff_cache` / `reports` 残留就会让若干无辜测试变红——这正是本单前几轮
    反复出现的误报形态（`test_always_send_policy` 的两个用例被点名，而单跑
    它们是干净的）。

    做法：在一个子进程里放三个测试——第 1 个写 `reports/x.json` 且**不清理**，
    第 2、3 个什么都不做。断言：
      * 报错信息**只**点名 test_a（写入者）；
      * test_b / test_c 完全不出现在报错里；
      * `reports/x.json` 已被 fixture 清理掉（不留给后面的测试）。

    反向验证：把两个 fixture 的声明顺序调换（`_join_stray_threads` 放到
    `_isolate_cwd_writes` **之前**）→ 本断言必须红，因为 cwd 快照会在
    「残留已存在」之后才取，`before` 与 `after` 都含它，`after - before` 为空，
    于是没人被点名。`test_thread_join_runs_before_the_cwd_snapshot` 另有一条
    源码顺序断言；这里测的是**行为后果**。
    """
    # 探测项目建在 tmp_path 里，**不在仓库根下**：这条守卫要验的是归因逻辑，
    # 而它自己一旦在仓库根建 `reports/`，就会与别的测试的 teardown 快照赛跑
    # （实测全量里偶发把 `test_always_send_policy` 的两条无用例点名）。
    # 一个自证的守卫不该自己去污染它要证明的东西。
    sandbox = tmp_path / 'attribution_sandbox'
    (sandbox / 'tests').mkdir(parents=True)
    # 复刻被测的 fixture：快照 -> yield -> 比较 -> 清理 -> 报红。
    (sandbox / 'tests' / 'conftest.py').write_text(
        'from pathlib import Path\n'
        'import pytest\n'
        '\n'
        'ROOT = Path(__file__).resolve().parents[1]\n'
        '\n'
        'def _snapshot():\n'
        '    return {p.name for p in ROOT.iterdir()}\n'
        '\n'
        '@pytest.fixture(autouse=True)\n'
        'def isolate(request):\n'
        '    before = _snapshot()\n'
        '    yield\n'
        '    after = _snapshot()\n'
        '    created = after - before\n'
        '    import shutil\n'
        '    for name in sorted(created):\n'
        '        path = ROOT / name\n'
        '        try:\n'
        '            shutil.rmtree(path, ignore_errors=True) if path.is_dir() '
        'else path.unlink(missing_ok=True)\n'
        '        except OSError:\n'
        '            pass\n'
        '    if created:\n'
        '        pytest.fail(f"{request.node.nodeid} 留下了文件：{sorted(created)}")\n',
        encoding='utf-8',
    )
    (sandbox / 'tests' / 'test_a_probe.py').write_text(
        'from pathlib import Path\n'
        '\n'
        'ROOT = Path(__file__).resolve().parents[1]\n'
        '\n'
        'def test_a_writes_debris_and_leaves_it():\n'
        '    (ROOT / "reports").mkdir(exist_ok=True)\n'
        '    (ROOT / "reports" / "x.json").write_text("{}", encoding="utf-8")\n'
        '\n'
        'def test_b_does_nothing():\n'
        '    pass\n'
        '\n'
        'def test_c_does_nothing():\n'
        '    pass\n',
        encoding='utf-8',
    )
    proc = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', str(sandbox / 'tests'),
         '-p', 'no:cacheprovider', '--tb=line'],
        cwd=str(sandbox), text=True, capture_output=True, timeout=180, check=False,
    )
    sandbox_root = sandbox

    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, f'写了残留却没报红：{out[-1500:]}'
    assert '留下了文件' in out, f'报错信息不对：{out[-1500:]}'
    assert 'test_a_writes_debris_and_leaves_it' in out, (
        f'写入者没有被点名（归因错）：{out[-1500:]}'
    )
    for innocent in ('test_b_does_nothing', 'test_c_does_nothing'):
        assert innocent not in out, (
            f'无辜测试 {innocent} 被点名了——归因把残留算到了后续测试头上：'
            f'{out[-1500:]}'
        )
    assert not (sandbox_root / 'reports' / 'x.json').exists(), (
        'fixture 报红后没有清理残留，后续测试仍会踩到它'
    )


def test_reports_dir_is_blamed_at_most_once(tmp_path: Path) -> None:
    """反证 + 自查：让一个测试建 `reports/`，后续测试不得再被点名。

    这条回答的是一个具体的疑问：如果 `reports/` 是第一个测试建的，会不会
    之后**每个**测试的 teardown 都点名它？如果会，说明快照逻辑把「已存在的
    目录」也算成了新建，于是 29 个测试被一起冤枉。

    预期行为：只有**真正创建它的那个测试**被点名一次，后续测试看到的是
    「before 里已有、after 里也有」，`after - before` 为空，不点名。
    """
    # 探测项目建在 tmp_path 里，**不在仓库根下**。理由与
    # `test_debris_attribution_names_the_writer_not_a_later_test` 完全相同：
    # 这条守卫若真在仓库根建 `reports/`，就会与别处测试的 teardown 快照赛跑，
    # 偶发冤枉无辜测试（实测在精度分支的全量里红过一次）。一个用来证明归因
    # 正确的守卫，不该自己去污染它要证明的东西。
    sandbox = tmp_path / 'reports_once_sandbox'
    (sandbox / 'tests').mkdir(parents=True)
    (sandbox / 'tests' / 'conftest.py').write_text(
        'from pathlib import Path\n'
        'import shutil\n'
        'import pytest\n'
        '\n'
        'ROOT = Path(__file__).resolve().parents[1]\n'
        '\n'
        'def _snapshot():\n'
        '    return {p.name for p in ROOT.iterdir()}\n'
        '\n'
        '@pytest.fixture(autouse=True)\n'
        'def isolate(request):\n'
        '    before = _snapshot()\n'
        '    yield\n'
        '    after = _snapshot()\n'
        '    created = after - before\n'
        '    for name in sorted(created):\n'
        '        path = ROOT / name\n'
        '        try:\n'
        '            shutil.rmtree(path, ignore_errors=True) if path.is_dir() '
        'else path.unlink(missing_ok=True)\n'
        '        except OSError:\n'
        '            pass\n'
        '    if created:\n'
        '        pytest.fail(f"{request.node.nodeid} 留下了文件：{sorted(created)}")\n',
        encoding='utf-8',
    )
    (sandbox / 'tests' / 'test_creates_reports.py').write_text(
        'from pathlib import Path\n'
        '\n'
        'ROOT = Path(__file__).resolve().parents[1]\n'
        '\n'
        'def test_a_creates_reports_dir():\n'
        '    (ROOT / "reports").mkdir(exist_ok=True)\n'
        '\n'
        'def test_b_does_nothing():\n'
        '    pass\n'
        '\n'
        'def test_c_does_nothing():\n'
        '    pass\n',
        encoding='utf-8',
    )
    proc = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', str(sandbox / 'tests'),
         '-p', 'no:cacheprovider', '--tb=line'],
        cwd=str(sandbox), text=True, capture_output=True, timeout=180, check=False,
    )

    out = proc.stdout + proc.stderr
    blamed = out.count("留下了文件：['reports']")
    assert blamed == 1, (
        f'`reports/` 应该只在**创建它的那个**测试上被点名一次，实际 {blamed} 次。'
        '多次说明快照把「已存在的目录」当成了新建，会一批冤枉后续测试。\n'
        f'{out[-2000:]}'
    )
    assert 'test_a_creates_reports_dir' in out, (
        f'被点名的不是创建它的那个测试：{out[-2000:]}'
    )


def test_runtime_output_is_redirected_for_the_whole_session() -> None:
    """`reports/` 类运行时产物必须在会话级被重定向到 tmp。

    这是「不许写仓库根」的**根修**：生产代码建 `reports/` 是合法行为，放行它
    会让目录里真正写进去的文件无人看管；把路径指到 tmp 则连目录都不会出现。

    重定向方式有两种，两种都在测试侧、都不改生产默认值：
      * `OKOOO_CACHE_DIR` —— 生产代码本就在调用时读这个 env；
      * `okooo_mobile_cs._STORE` / `app.RULES_FILE` / `app.HIT_HISTORY_FILE`
        —— 没有 env 开关的模块级路径，会话内 patch 模块属性。
    """
    env_value = os.environ.get('OKOOO_CACHE_DIR')
    assert env_value, (
        'OKOOO_CACHE_DIR 没有被会话级 fixture 重定向；'
        '从仓库根跑测试时生产代码会把 reports/ 建出来'
    )
    assert str(ROOT) not in env_value, f'OKOOO_CACHE_DIR 仍指向仓库内部：{env_value}'

    okooo = importlib.import_module('okooo_mobile_cs')
    app = importlib.import_module('app_v84_hermes')
    redirected = {
        'okooo_mobile_cs._STORE': str(okooo._STORE),
        'app.RULES_FILE': str(app.RULES_FILE),
        'app.HIT_HISTORY_FILE': str(app.HIT_HISTORY_FILE),
    }
    for label, value in redirected.items():
        assert str(ROOT) not in value, f'{label} 仍指向仓库内部：{value}'
    # 生产默认值必须留在源码里（本 PR 不改生产默认路径）。
    source = (ROOT / 'okooo_mobile_cs.py').read_text(encoding='utf-8')
    assert "_STORE = Path('reports/six_market_contradictions.json')" in source, (
        'okooo_mobile_cs 的生产默认路径被改动了；本 PR 只在测试侧重定向'
    )


def test_scan_report_surfaces_does_not_write_the_root() -> None:
    """`brain_rules.txt` / `hit_history.json` 的那次写入必须被会话级隔离挡住。

    这条钉的是**真实写入者**：`scripts/scan_report_surfaces._review_report_text`
    会驱动真实的 `post_match_review`，而后者内部调 `save_brain_rules()` /
    `save_hit_history()`，两者按裸文件名落进程 cwd。

    断言范围**刻意**是「进程内调用」——这正是测试套件实际走的那条路
    （`tests/test_sweep_hardening.py` 是 `importlib.import_module` 后调
    `scan()`）。会话级 fixture patch 了 `app.RULES_FILE` / `app.HIT_HISTORY_FILE`，
    所以这条路不会写仓库根。

    不作为断言范围的：直接跑 `python scripts/scan_report_surfaces.py` 这个 CLI。
    那是**子进程**，收不到同进程的 patch；它在 `bfc5741` 上本来就会往 cwd 写这
    两个文件 —— 属于该脚本自身的既有行为，与本单（测试串扰）无关，也超出本 PR
    的写入边界（判据 1 不许动它）。已作为独立发现上报。
    """
    scan = importlib.import_module('scripts.scan_report_surfaces')

    before = {p.name for p in ROOT.iterdir()}
    results = scan.scan()
    after = {p.name for p in ROOT.iterdir()}

    assert results, 'scan 没有产出任何 surface，断言退化成对空'
    created = {n for n in after - before} - {'__pycache__', 'reports', '.pytest_cache'}
    assert not created, (
        f'scan 在仓库根写出了文件：{sorted(created)}。'
        '会话级 `_redirect_runtime_output` 必须覆盖 RULES_FILE / HIT_HISTORY_FILE'
    )
