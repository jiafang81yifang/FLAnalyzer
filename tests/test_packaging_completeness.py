"""打包完整性守卫（2026-12-10 第六条阻断）。

## 为什么必须有这条

`d1be3ab` 上 `scripts/build_single_file.py` 的 `MODULES` 是 26 项，
**既没有 `score_direction_v3` 也没有 `score_attribution_rules`**。于是单文件版
跑到判别层时 `ModuleNotFoundError`，被 `except Exception` 吞成
`available: False`，程序照常启动、七项门禁全绿——**本 PR 的功能在分发形态里等于零**。

这类缺陷没有任何现有测试能发现，因为所有测试都在源码树里跑（那里同名 `.py`
文件就在旁边）。本文件在**打包层**设两道守卫：

1. `MODULES` 必须覆盖全部顶层运行模块（白名单显式写出排除项与理由）；
2. 内嵌 `_sources` 里每个模块的正文必须与仓库文件**逐字节相同**。

两条都可被植入缺陷打红，见 `test_removing_a_module_from_MODULES_is_detected`。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / 'scripts'):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

BUILD = ROOT / 'scripts' / 'build_single_file.py'
APP = ROOT / 'app_v84_hermes.py'

#: **明确排除**的顶层模块：既不打包、也不应当被打包。
#: 每一项都要给理由，否则「漏掉」会被伪装成「排除」。
EXCLUDED = {
    'app_v84_hermes': '应用本体（内嵌块的宿主），不能把自己嵌进自己',
    'critical_matrix_engine': '五阶绞杀引擎将由另一分支整块删除',
    'market_heat_shortfall': '同上，随五阶引擎删除',
    'okooo_sniffed_parser': '同上，随五阶引擎删除',
    'okooo_api_sniffer': '同上，随五阶引擎删除',
    # 由安装器单独下载分发，不随内嵌块走。证据：
    #   install_blade_quant.ps1:118 `$ScraperName = 'okooo_jczq_scraper.py'`
    #   scripts/full_audit.py:1457 `('ScraperName', 'okooo_jczq_scraper.py',
    #                                'installer:downloads-scraper')`
    # 它是给用户手动跑的 CLI（`python okooo_jczq_scraper.py --html ...`），
    # 不参与单文件版启动路径，所以不进内嵌表是对的。
    'okooo_jczq_scraper': '安装器单独下载分发（installer:downloads-scraper），不随内嵌块',
}

#: 只用于开发/测试、不需要进分发包的辅助模块。
DEV_ONLY = {
    'sweep_1000_regression', 'sweep_10000', 'sweep_100k_e2e',
    'calibrate_thresholds', 'calibrate_draw_protection',
    'full_audit', 'check_all', 'verify_embedded_modules',
    'market_guardrails_revert_control', 'build_single_file',
}


def _modules_list() -> list[str]:
    """从 build 脚本里解析 `MODULES = [...]`。"""
    src = BUILD.read_text(encoding='utf-8')
    m = re.search(r'^MODULES = \[(.*?)^\]', src, re.DOTALL | re.MULTILINE)
    assert m, 'build_single_file.py 里找不到 MODULES 列表'
    body = re.sub(r'#[^\n]*', '', m.group(1))
    return re.findall(r"'([^']+)'", body)


def _top_level_runtime_modules() -> set[str]:
    """仓库根目录下、应当随分发包一起走的模块名。"""
    out: set[str] = set()
    for path in ROOT.glob('*.py'):
        name = path.stem
        if name in EXCLUDED or name in DEV_ONLY:
            continue
        if name.startswith('test_'):
            continue
        out.add(name)
    return out


def test_the_two_delivered_modules_are_packaged() -> None:
    """本 PR 交付的两个核心模块必须在 `MODULES` 里。

    这条是第六条阻断的直接守卫：缺任何一个，单文件版的功能就是零。
    """
    mods = _modules_list()
    for required in ('score_direction_v3', 'score_attribution_rules'):
        assert required in mods, (
            f'{required} 不在 MODULES 里 —— 单文件版会在 import 处 ModuleNotFoundError'
        )


def test_modules_covers_every_top_level_runtime_module() -> None:
    """`MODULES` 必须覆盖全部顶层运行模块。

    排除项写在 `EXCLUDED` / `DEV_ONLY` 里并逐项给理由，所以「漏掉」不会被
    当成「有意排除」——漏掉的会出现在下面的差集里。
    """
    mods = set(_modules_list())
    runtime = _top_level_runtime_modules()
    missing = sorted(runtime - mods)
    assert missing == [], (
        f'这些顶层运行模块没被打包，单文件版会 ModuleNotFoundError：{missing}\n'
        f'要么加进 MODULES，要么在 EXCLUDED/DEV_ONLY 里写明排除理由'
    )


def test_dependency_order_is_respected() -> None:
    """`score_attribution_rules` 必须排在 `score_matrix_attribution` 之后。

    它在**模块体**就 `import score_matrix_attribution`，而内嵌是按 MODULES 顺序
    逐个 `exec`；排在前面会在 exec 时直接 ModuleNotFoundError。
    """
    mods = _modules_list()
    assert 'score_matrix_attribution' in mods, 'score_matrix_attribution 不在 MODULES'
    assert 'score_attribution_rules' in mods, 'score_attribution_rules 不在 MODULES'
    assert mods.index('score_matrix_attribution') < mods.index('score_attribution_rules'), (
        f"score_attribution_rules 排在 score_matrix_attribution 之前，exec 时会 "
        f"ModuleNotFoundError；当前顺序：{mods}"
    )


def _embedded_hashes() -> dict[str, str]:
    """从内嵌块解析 `_FLANALYZER_EMBEDDED_HASHES`（每模块的 sha256）。"""
    text = APP.read_text(encoding='utf-8')
    m = re.search(r'_FLANALYZER_EMBEDDED_HASHES = \{(.*?)\}', text, re.DOTALL)
    assert m, 'app_v84_hermes.py 里找不到 _FLANALYZER_EMBEDDED_HASHES'
    return dict(re.findall(r'"([^"]+)":\s*"([0-9a-f]{64})"', m.group(1)))


def _repo_sha(text: str) -> str:
    """与 build_single_file.py 的 `source_sha256` 同一算法。"""
    import hashlib
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def test_embedded_sources_are_identical_to_the_repo_files() -> None:
    """内嵌哈希必须与仓库文件当前内容的 sha256 一致（= 内嵌正文与源码逐字节相同）。

    这条挡的是「改了源码没重建」：`d1be3ab` 上内嵌的 `blade_deepseek_pipeline`
    是更早的版本（`dd30f92b1e98` vs 仓库 `421b28c6c51f`），而没有任何测试发现。
    用 sha256 比对而不是比字节数：字节数相同而内容不同（等长替换）也能抓到。
    """
    embedded = _embedded_hashes()
    assert embedded, '内嵌哈希表为空'
    mismatched = []
    missing = []
    for name in _modules_list():
        repo = ROOT / f'{name}.py'
        if not repo.exists():
            missing.append(f'{name}（仓库里没有这个文件）')
            continue
        if name not in embedded:
            mismatched.append(f'{name}: 内嵌哈希表里没有这一项')
            continue
        want = _repo_sha(repo.read_text(encoding='utf-8'))
        if embedded[name] != want:
            mismatched.append(
                f'{name}: 内嵌 {embedded[name][:12]} ≠ 仓库 {want[:12]}')
    assert missing == [], f'MODULES 里有仓库不存在的模块：{missing}'
    assert mismatched == [], (
        '内嵌副本与仓库文件不一致（改了源码没重建）：'
        + '；'.join(mismatched)
        + ' —— 跑 scripts/build_single_file.py'
    )


def test_embedded_hash_table_covers_exactly_the_modules_list() -> None:
    """内嵌哈希表的键集合必须与 MODULES 完全相等（不多不少）。

    「多」意味着残留了已从 MODULES 移除的模块；「少」意味着某个模块的正文
    根本没被打包——后者正是第六条阻断的形状。
    """
    embedded = set(_embedded_hashes())
    mods = set(_modules_list())
    assert mods - embedded == set(), f'这些模块在 MODULES 里但没被打包：{sorted(mods - embedded)}'
    assert embedded - mods == set(), f'这些模块被打包了但不在 MODULES 里：{sorted(embedded - mods)}'


def test_removing_a_module_from_MODULES_is_detected(monkeypatch) -> None:
    """变异验证：从 `MODULES` 删掉一个模块，上面两条都必须红。

    这条证明守卫不是假绿。删的是 `score_direction_v3`（本 PR 的交付物），
    正是第六条阻断里真实缺失的那一个。
    """
    real = _modules_list()

    def _patched() -> list[str]:
        return [m for m in real if m != 'score_direction_v3']

    monkeypatch.setattr(sys.modules[__name__], '_modules_list', _patched)
    with pytest.raises(AssertionError):
        test_the_two_delivered_modules_are_packaged()
    with pytest.raises(AssertionError):
        test_modules_covers_every_top_level_runtime_module()
