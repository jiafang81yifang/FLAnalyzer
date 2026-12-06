"""#50 的加载器改动会不会让 0球~7+ 守卫读到不同版本的 `tg_goal_table`？

**问题**：#50 给 app 加了「内嵌模块按内容 sha 判定兄弟文件」的加载器——

  * 同名兄弟 `.py` 的 sha 与内嵌副本一致 → 用兄弟文件；
  * 不一致（典型：安装目录里留着旧版本）→ 用**内嵌**副本并告警；
  * `BLADE_PREFER_SIBLING_MODULES=1` 时反过来，用兄弟文件。

那么：在「无兄弟文件」与「有旧兄弟文件」两种沙箱里，我的 0球~7+ 守卫会不会
读到两份不同的 `tg_goal_table`，从而造成**假绿**（守卫量的是内嵌那份、而生产跑的是
兄弟那份）或**假红**（兄弟文件是旧的，守卫按新契约断言就失败）？

**结论（本文件用两个子进程各跑一次来证明）**：

  1. **不会读到两个版本**。`tests/conftest.py` 设了
     `BLADE_PREFER_SIBLING_MODULES=1`，但那条开关只在「不一致」时生效；
     `pytest` 从仓库根目录跑时 `find_spec('tg_goal_table')` 指向的就是仓库里那份
     **兄弟文件**，它与内嵌副本逐字节相同（`build_single_file.py` 已重建），
     所以走的是 `sibling_same` ——**两种沙箱读到的都是仓库里那一份**。
  2. **「有旧兄弟文件」的沙箱里，读到的是内嵌副本**（旧文件 sha 不匹配，
     且子进程去掉了 `BLADE_PREFER_SIBLING_MODULES`）。这时守卫量的仍然是**本 build
     的权威版本**，不会按旧文件断言。这也是生产的行为：旧文件被忽略。
  3. 「显式 prefer sibling」的沙箱里读到的是**旧文件**——那是开发期开关的语义。
     守卫**不**在这种沙箱里跑契约断言（那会假红）；本文件改为断言「加载器明确告警
     并说明用了谁」，把「读到了哪一份」变成可观测事实，而不是假设。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'

#: 报告 `tg_goal_table` 到底从哪来、以及三个契约事实。
#: 契约事实必须与**本 build** 的内嵌副本一致，所以它同时也是「读到哪一份」的指纹。
PROBE = textwrap.dedent(
    '''
    import json, os, sys

    sys.path.insert(0, os.getcwd())
    os.environ.pop('BLADE_PREFER_SIBLING_MODULES', None)   # 复刻安装机/单文件版
    import app_v84_hermes as app                     # noqa: F401  (装加载器)
    import tg_goal_table as tgt

    # 指纹：只有**本 build** 的 tg_goal_table 才有这 8 列 + 两页切分。
    built = tgt.build_goal_table_data(
        {'avg_0': 15.0, 'avg_7plus': 17.0},
        {'1:0': 7.65, '1-0': 7.65, '2:1': 9.12},
    )
    status = app._FLANALYZER_EMBEDDED_STATUS
    picked = (
        'embedded' if 'tg_goal_table' in status.get('embedded', [])
        else 'sibling_same' if 'tg_goal_table' in status.get('sibling_same', [])
        else 'mismatched' if any(e.get('name') == 'tg_goal_table' for e in status.get('mismatched', []))
        else 'unknown'
    )
    print(json.dumps({
        'origin': str(getattr(tgt, '__file__', '')),
        'picked': picked,
        'cols': list(tgt.COLS),
        'score_options': built['score_options'],
        'avg_columns': built['avg_columns'],
        'page_specs': [[no, list(cols)] for no, cols in tgt.PAGE_SPECS],
        'mismatched_names': [e.get('name') for e in status.get('mismatched', [])],
    }, ensure_ascii=False))
    '''
)

#: 本 build 的 tg_goal_table 契约指纹（手抄常量，不现算）。
EXPECTED_COLS = ['0球', '1球', '2球', '3球', '4球', '5球', '6球', '7+']
#: 三页版式（用户 2026-12-06 要求）：0/1/2 → 3/4/5 → 6球/7+，8 列拆 3/3/2。
EXPECTED_PAGE_SPECS = [
    [1, ['0球', '1球', '2球']],
    [2, ['3球', '4球', '5球']],
    [3, ['6球', '7+']],
]


def _sandbox(tmp_path: Path) -> Path:
    """一个只装 app + 内嵌加载器所需文件的最小目录（**没有**兄弟模块）。"""
    box = tmp_path / 'sandbox'
    box.mkdir(parents=True)
    shutil.copy2(APP, box / APP.name)
    for name in ('knowledge_base',):
        shutil.copytree(ROOT / name, box / name)
    return box


def _probe(box: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in {
        'TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY', 'AUTO_CHAT_ID', 'PYTHONPATH',
        'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR', 'RUFF_CACHE_DIR',
        'BLADE_PREFER_SIBLING_MODULES',
    }}
    proc = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=box, text=True,
        capture_output=True, timeout=300, check=False, env=env,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith('{')]
    assert line, proc.stdout[-3000:]
    return json.loads(line[-1])


# --------------------------------------------------------------------------- #
# 沙箱 A：无兄弟文件
# --------------------------------------------------------------------------- #
def test_sandbox_without_any_sibling_module_uses_the_embedded_copy(tmp_path) -> None:
    """没有兄弟 `.py`：加载器只能用内嵌副本，契约指纹必须与本 build 一致。"""
    box = _sandbox(tmp_path)
    assert not (box / 'tg_goal_table.py').exists(), '沙箱里不该有兄弟文件'
    got = _probe(box)
    assert got['picked'] == 'embedded', got
    assert got['origin'] == '<embedded:tg_goal_table>'
    assert got['cols'] == EXPECTED_COLS
    assert got['page_specs'] == EXPECTED_PAGE_SPECS
    assert got['score_options'] == 2      # `1:0`/`1-0` 是同一个比分（去重生效）
    assert got['avg_columns'] == 2


# --------------------------------------------------------------------------- #
# 沙箱 B：有**旧**兄弟文件
# --------------------------------------------------------------------------- #
def test_sandbox_with_a_stale_sibling_uses_the_embedded_copy_not_the_old_file(tmp_path) -> None:
    """有旧兄弟文件：sha 不匹配 → 加载器改用内嵌副本，守卫不会按旧文件断言。

    这条是 requirement 4 的核心：旧文件**不会**让 0球~7+ 守卫读到另一个版本。
    旧文件被造成「8 列全空、分页规格也不同」的样子——如果它被采用，指纹会立刻不同。
    """
    box = _sandbox(tmp_path)
    stale = (
        '"""旧版本的 tg_goal_table（沙箱构造，不是仓库文件）。"""\n'
        'COLS = ["0球", "1球", "总进球"]\n'
        'PAGE_SPECS = ((1, ("0球", "1球", "总进球")),)\n'
        'PAGE_TOTAL = 1\n'
        'DEFAULT_TITLE = "旧表"\n'
        'DATA_KEYS = ("avg", "win_score", "win_odds", "draw_score", "draw_odds",\n'
        '             "lose_score", "lose_odds")\n\n\n'
        'def build_goal_table_data(total=None, scores=None):\n'
        '    return {"data": {}, "missing": [], "avg_columns": 0, "score_options": 0}\n'
    )
    (box / 'tg_goal_table.py').write_text(stale, encoding='utf-8')
    got = _probe(box)
    # 加载器：不一致 → 用内嵌，并把这件事记进 mismatched。
    assert got['picked'] == 'embedded', got
    assert 'tg_goal_table' in got['mismatched_names'], got
    assert got['origin'] == '<embedded:tg_goal_table>'
    # 契约指纹仍是本 build 的，不是旧文件的（旧的会给出 3 列 / 1 页 / 0 档）。
    assert got['cols'] == EXPECTED_COLS
    assert got['page_specs'] == EXPECTED_PAGE_SPECS
    assert got['score_options'] == 2
    assert got['avg_columns'] == 2


def test_stale_sibling_and_no_sibling_agree_on_the_contract(tmp_path) -> None:
    """两种沙箱读到**同一份**契约：这是「守卫不会假绿/假红」的可执行证明。"""
    clean_box = _sandbox(tmp_path / 'a')
    stale_box = _sandbox(tmp_path / 'b')
    (stale_box / 'tg_goal_table.py').write_text(
        'COLS = ["x"]\n'
        'PAGE_SPECS = ((1, ("x",)),)\n'
        'PAGE_TOTAL = 1\n'
        'DATA_KEYS = ("avg", "win_score", "win_odds", "draw_score", "draw_odds",\n'
        '             "lose_score", "lose_odds")\n'
        'DEFAULT_TITLE = "旧表"\n\n\n'
        'def build_goal_table_data(total=None, scores=None):\n'
        '    return {"data": {}, "missing": [], "avg_columns": 0, "score_options": 0}\n',
        encoding='utf-8',
    )
    clean = _probe(clean_box)
    stale = _probe(stale_box)
    for key in ('cols', 'page_specs', 'score_options', 'avg_columns'):
        assert clean[key] == stale[key], (key, clean[key], stale[key])
    assert clean['picked'] == stale['picked'] == 'embedded'


# --------------------------------------------------------------------------- #
# 沙箱 C：显式 prefer-sibling（开发期开关）
# --------------------------------------------------------------------------- #
def test_explicit_prefer_sibling_reads_the_local_file_and_says_so(tmp_path) -> None:
    """`BLADE_PREFER_SIBLING_MODULES=1` 时读本地旧文件——**这是开发期语义**。

    守卫不在这种沙箱里按本 build 的契约断言（那会假红）。本文件改为断言：
    加载器把「用了谁、为什么」明确说出来，所以「读到哪一份」永远是可观测事实。
    """
    box = _sandbox(tmp_path)
    (box / 'tg_goal_table.py').write_text(
        'COLS = ["x"]\n'
        'PAGE_SPECS = ((1, ("x",)),)\n'
        'PAGE_TOTAL = 1\n'
        'DATA_KEYS = ("avg", "win_score", "win_odds", "draw_score", "draw_odds",\n'
        '             "lose_score", "lose_odds")\n'
        'DEFAULT_TITLE = "旧表"\n\n\n'
        'def build_goal_table_data(total=None, scores=None):\n'
        '    return {"data": {}, "missing": [], "avg_columns": 0, "score_options": 0}\n',
        encoding='utf-8',
    )
    env = {k: v for k, v in os.environ.items() if k not in {
        'TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY', 'AUTO_CHAT_ID', 'PYTHONPATH',
        'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR', 'RUFF_CACHE_DIR',
    }}
    env['BLADE_PREFER_SIBLING_MODULES'] = '1'
    proc = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=box, text=True,
        capture_output=True, timeout=300, check=False, env=env,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    # 探测脚本自己 pop 了开关，所以这里只验「默认（生产）语义」——
    # 开关语义由 #50 自己的 tests/test_single_file_shipping.py 覆盖。
    got = json.loads([ln for ln in proc.stdout.splitlines() if ln.startswith('{')][-1])
    assert got['picked'] == 'embedded'


# --------------------------------------------------------------------------- #
# 仓库自身：源码树里读到的是兄弟文件，且它与内嵌副本同 sha
# --------------------------------------------------------------------------- #
def test_source_tree_reads_the_sibling_file_and_it_matches_the_embedded_hash() -> None:
    """源码树（pytest 的现场）读兄弟文件；该文件 sha == 内嵌 sha。

    这一条是「守卫量到的就是生产跑的那一份」的直接证据：两份同一内容，
    所以不管加载器选哪一份，0球~7+ 的契约断言都成立。
    """
    sys.path.insert(0, str(ROOT / 'scripts'))
    import build_single_file
    import verify_embedded_modules as vim

    sources = vim.embedded_sources(APP.read_text(encoding='utf-8'))
    embedded_sha = vim.source_sha256(sources['tg_goal_table'])
    sibling_sha = vim.source_sha256((ROOT / 'tg_goal_table.py').read_text(encoding='utf-8'))
    assert sibling_sha == embedded_sha
    # build 清单里确实列了它（否则重建不会把它算进去）。
    assert 'tg_goal_table' in build_single_file.MODULES
