"""v3 方向判别模块的**独立性守卫**：AST 级 + 运行时 + 空环境三面夹。

## 这份文件钉什么、为什么需要三道

另一条分支正在把五阶绞杀引擎**整块删除**（引擎模块本体、推演入口、TG 渲染段、
以及它的上下文 dataclass 与该 dataclass 上的引擎类）。`score_direction_v3` 必须
在那之后**照常工作**，否则方向判别会随引擎一起消失。

判据不能只做一种，因为三种失效方式互不覆盖：

1. **AST 静态面**（`test_module_ast_has_no_engine_import` /
   `test_module_ast_has_no_engine_symbol_reference`）：源码里出现对引擎模块的
   导入、或任何一处引用被删符号，都直接红。抓的是「写的时候引了」。
2. **运行时面**（`test_module_never_imports_the_engine_at_runtime`）：在
   `sys.meta_path` 里插一个「见到引擎模块就炸」的 finder，再跑一次**完整判别**。
   抓的是「函数体里惰性 import 了」——AST 只看 import 节点的话，`importlib`
   与 `__import__` 拼出来的名字都会漏掉。
3. **空环境面**（`test_module_runs_in_a_directory_without_the_engine`）：临时目录
   里只放 `score_direction_v3.py` 和它真的会 import 的那几个模块，子进程跑一次
   完整判别。抓的是「本机能跑只是因为我这台机器上恰好在同一个目录里」。

第 3 面必须用**子进程**：同进程里 `blade_deepseek_pipeline` 早已在 `sys.modules`
里，临时目录里的副本根本不会被加载，测试会假绿。

## 为什么「AST 里出现禁词」要连注释一起查

注释里写「本模块不 import 某某引擎」本身无害，但它会让「全仓 grep 零命中」
这条更粗的门禁失效——删除分支的核对脚本按字符串找残留，注释命中会让人以为
有活代码。所以这里**注释也禁**，模块的说明改用不含这些字面量的写法
（`test_module_source_text_has_no_engine_reference_even_in_comments` 钉住这一点）。

本文件自身也必须不命中那几个字面量：禁词表按 `'critical' + '_matrix_engine'`
这种拼法构造，与 `test_direction_v3_equivalence.py` 里 `_FORBIDDEN_CONST` 的
做法一致（那里是为了避免本文件被自己的 grep 扫到）。
"""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODULE = ROOT / 'score_direction_v3.py'

#: 会被另一条分支整块删除的模块名与符号名。**逐个列出**，不写通配：
#: 通配会把 `MarketContext`（`unified_odds_evaluator` 里同名不同物）也扫进来。
#: 拼接构造，避免本文件自身被「全仓 grep 禁词」扫到（同 `_FORBIDDEN_CONST` 的做法）。
FORBIDDEN_MODULES = ('critical' + '_matrix_engine',)
FORBIDDEN_SYMBOLS = (
    'Critical' + 'MatrixEngineV2',
    'Match' + 'ContextV2',
    'run_' + 'critical_matrix',
    'format_' + 'critical_matrix' + '_tg_lines',
)

#: 引擎模块名，供下面的断言直接引用（避免在断言里重复字面量）。
ENGINE_MODULE = FORBIDDEN_MODULES[0]
ENGINE_FILE = ENGINE_MODULE + '.py'

#: 本模块**允许**从标准库以外的模块。任何新增都必须是本表里的一项，
#: 否则 `test_module_import_graph_is_a_known_whitelist` 红——「悄悄多一个依赖」
#: 正是这次要把 v3 从引擎里剥出来时要防的事。
ALLOWED_NON_STDLIB: frozenset[str] = frozenset({
    'blade_deepseek_pipeline',  # 惰性 import，只用四个纯函数（见 V3_PIPELINE_DEPENDENCIES）
})

#: `V3_PIPELINE_DEPENDENCIES` 里充当**命名空间**而非依赖的成员。
#: `DeepSeekAnalyzer` 是被取用的容器，后面挂着的成员才是真依赖。
_DEPENDENCY_CONTAINERS: frozenset[str] = frozenset({'DeepSeekAnalyzer'})

#: 判别层的最小可用输入：三向指标 + 三向分组矩阵 + λ。
#: 与 `test_direction_v3_equivalence.py` 里那条「非零信息必须能判出方向」同源，
#: 这里再写一份是为了让本文件**单独**也能证明「真的跑通了一次判别」。
_METRICS = {
    '胜': {'signed_diff': -9.0, 'deviation': 9.0},
    '平': {'signed_diff': -2.0, 'deviation': 2.0},
    '负': {'signed_diff': -1.0, 'deviation': 1.0},
}
_SHORT = {'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']}
_HOT = {'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']}


def _run_full_identification(v3) -> object:
    """跑一次完整判别，并断言它**真的给出了方向**（不是恒 degrarded 的空转）。"""
    result = v3.identify_direction_and_matrix(
        dir_metrics=_METRICS,
        short_matrix=_SHORT,
        hot_matrix=_HOT,
        lam_home=2.6,
        lam_away=2.6,
    )
    assert result.predicted_direction in v3.DIRECTIONS, (
        f'完整判别没给出方向（{result.predicted_direction!r}），'
        f'本文件的「跑通」断言会变成假绿：{result.missing}'
    )
    assert result.degraded is False, result.missing
    return result


def _source_ast() -> ast.Module:
    return ast.parse(MODULE.read_text(encoding='utf-8'), filename=str(MODULE))


# --------------------------------------------------------------------------- #
# 1. AST 静态面
# --------------------------------------------------------------------------- #
def _imported_module_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split('.')[0])
        elif (
            isinstance(node, ast.ImportFrom)
            and node.level == 0
            and node.module
        ):
            names.add(node.module.split('.')[0])
    return names


def test_module_ast_has_no_engine_import() -> None:
    """源码里不许出现对引擎模块的 import（顶层、函数内、`from ... import` 全算）。"""
    imported = _imported_module_names(_source_ast())
    hit = imported & set(FORBIDDEN_MODULES)
    assert not hit, f'仍然 import 了将被删除的模块：{sorted(hit)}'


def test_module_ast_has_no_engine_symbol_reference() -> None:
    """AST 里不许出现被删符号的 `Name` / `Attribute` 节点。

    只查 import 节点是不够的：`engine.<推演入口>(...)` 这种写法里，模块名只
    出现在属性名上，import 可能写成 `import <引擎模块> as engine`。
    """
    tree = _source_ast()
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.Call):
            # `importlib.import_module('<引擎模块>')` 的字符串实参不会出现在
            # Name/Attribute 里，单独收一遍。
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    used.add(arg.value)
    hit = used & set(FORBIDDEN_SYMBOLS)
    assert not hit, f'仍然引用将被删除的符号：{sorted(hit)}'


def test_module_source_text_has_no_engine_reference_even_in_comments() -> None:
    """源码**全文**（含注释与文档字符串）零命中那几个字面量。

    这条是给另一条分支的删除核对脚本用的：它按字符串找残留，注释命中会让
    「零命中」这条粗门禁失效，于是没人再看真的有没有活代码。
    """
    text = MODULE.read_text(encoding='utf-8')
    hits = [token for token in (*FORBIDDEN_MODULES, *FORBIDDEN_SYMBOLS) if token in text]
    assert not hits, (
        f'源码（含注释）里仍有 {hits}；说明性文字请改用不含这些字面量的措辞'
    )


def test_module_import_graph_is_a_known_whitelist() -> None:
    """非标准库依赖只允许白名单里的那些。

    白名单是**穷举后写死**的，不是「过滤掉已知的几个」：新增一个 import 会让
    这条红，逼迫改动者显式说明为什么 v3 需要它。
    """
    imported = _imported_module_names(_source_ast())
    stdlib = set(sys.stdlib_module_names)
    extra = {name for name in imported if name not in stdlib and name != '__future__'}
    unexpected = extra - set(ALLOWED_NON_STDLIB)
    assert not unexpected, (
        f'v3 多了白名单外的依赖 {sorted(unexpected)}；'
        f'当前白名单 {sorted(ALLOWED_NON_STDLIB)}'
    )


def test_declared_pipeline_dependencies_are_really_the_only_ones() -> None:
    """`V3_PIPELINE_DEPENDENCIES` 必须与源码里真实用到的 pipeline 成员一一对上。

    这张表是给删除分支核对的依据，写多写少都是错：写多了会让核对者去确认
    根本没用到的函数，写少了会让真正的耦合漏检。所以直接从 AST 里数出
    `_pipe.` / `analyzer.` 上取了哪些成员，与表比对。
    """
    import score_direction_v3 as v3

    declared = set(v3.V3_PIPELINE_DEPENDENCIES)
    suffixes = {name.split('.')[-1] for name in declared}

    # 源码里所有 `_pipe.<name>` 与 `analyzer.<name>`（`analyzer = _pipe.DeepSeekAnalyzer`）。
    # `DeepSeekAnalyzer` 本身是**容器**不是依赖，单独放行：真正被调用的成员在后面。
    raw: set[str] = set()
    for node in ast.walk(_source_ast()):
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
            continue
        if node.value.id in ('_pipe', 'analyzer'):
            raw.add(node.attr)
    unlisted = raw - suffixes - _DEPENDENCY_CONTAINERS
    assert not unlisted, f'源码用了但表里没登记：{sorted(unlisted)}'

    # 反方向：表里列的每个成员都得在源码里真的出现过，否则表在虚报耦合面。
    text = MODULE.read_text(encoding='utf-8')
    stale = {name for name in declared if name.split('.')[-1] not in text}
    assert not stale, f'V3_PIPELINE_DEPENDENCIES 里这些成员源码根本没用到：{sorted(stale)}'


# --------------------------------------------------------------------------- #
# 2. 运行时面：见引擎就炸
# --------------------------------------------------------------------------- #
class _EngineBlocker:
    """`sys.meta_path` 里的守门人：任何一次引擎导入都立刻抛错。"""

    def __init__(self) -> None:
        self.attempts: list[str] = []

    def find_module(self, fullname, path=None):  # pragma: no cover - 旧协议，转下面那个
        return self.find_spec(fullname, path)

    def find_spec(self, fullname, path=None, target=None):
        root = fullname.split('.')[0]
        if root in FORBIDDEN_MODULES:
            self.attempts.append(fullname)
            raise AssertionError(
                f'score_direction_v3 试图导入将被删除的模块 {fullname!r}'
            )
        # 其余模块一律放行（隐式 None）——`find_spec` 的约定就是「不接管」。


def test_module_never_imports_the_engine_at_runtime() -> None:
    """插一个「见引擎就炸」的 finder，再跑完整判别——一次都不许碰引擎。

    用 `sys.modules.pop` 先把引擎摘掉，否则 `import` 命中缓存、finder 根本
    不会被调用，这条就永远绿。
    """
    import importlib

    saved = {k: sys.modules.pop(k) for k in list(sys.modules)
             if k.split('.')[0] in FORBIDDEN_MODULES}
    blocker = _EngineBlocker()
    sys.meta_path.insert(0, blocker)
    try:
        v3 = importlib.import_module('score_direction_v3')
        result = _run_full_identification(v3)
        # 也走一遍两个数据入口：它们才是真正惰性 import pipeline 的地方。
        rows = [
            {'score': '1-0', 'wdl': '胜', 'market': 9.0, 'jc': 10.0,
             'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': 1.0, 'missing': False},
            {'score': '0-0', 'wdl': '平', 'market': 11.0, 'jc': 12.0,
             'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': 2.0, 'missing': False},
            {'score': '0-1', 'wdl': '负', 'market': 12.0, 'jc': 13.0,
             'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': -3.0, 'missing': False},
        ]
        assert v3.per_match_matrices(rows)['available'] is True
        assert set(v3.per_match_dir_metrics(rows)['metrics']) == set(v3.DIRECTIONS)
        contract = v3.to_attribution_contract(result)
        assert contract['direction'] in v3.DIRECTIONS
        # 断言放在 finally 之前：`sys.modules.update(saved)` 会把引擎放回去，
        # 放在之后断言等于什么都没查（这个进程里别的测试早就 import 过它）。
        assert blocker.attempts == [], f'运行时试图导入引擎：{blocker.attempts}'
        assert ENGINE_MODULE not in sys.modules, (
            '跑完整判别后引擎又被导入了 —— 说明某条路径确实需要它'
        )
    finally:
        sys.meta_path.remove(blocker)
        sys.modules.update(saved)


# --------------------------------------------------------------------------- #
# 3. 空环境面：临时目录里只有必需文件
# --------------------------------------------------------------------------- #
_STANDALONE_SCRIPT = textwrap.dedent(
    """
    import sys

    BLOCKED = ('__ENGINE__',)


    class Blocker:
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split('.')[0] in BLOCKED:
                raise AssertionError('试图导入 ' + fullname)
            return None


    sys.meta_path.insert(0, Blocker())

    import score_direction_v3 as v3

    result = v3.identify_direction_and_matrix(
        dir_metrics={
            '胜': {'signed_diff': -9.0, 'deviation': 9.0},
            '平': {'signed_diff': -2.0, 'deviation': 2.0},
            '负': {'signed_diff': -1.0, 'deviation': 1.0},
        },
        short_matrix={'胜': ['3-1'], '平': ['0-0'], '负': ['0-1']},
        hot_matrix={'胜': ['1-0'], '平': ['2-2'], '负': ['1-2']},
        lam_home=2.6,
        lam_away=2.6,
    )
    assert result.predicted_direction in v3.DIRECTIONS, result.predicted_direction
    assert result.degraded is False, result.missing

    rows = [
        {'score': '1-0', 'wdl': '胜', 'market': 9.0, 'jc': 10.0,
         'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': 1.0, 'missing': False},
        {'score': '0-0', 'wdl': '平', 'market': 11.0, 'jc': 12.0,
         'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': 2.0, 'missing': False},
        {'score': '0-1', 'wdl': '负', 'market': 12.0, 'jc': 13.0,
         'diff': -1.0, 'diff_exact': -1.0, 'prob_diff': -3.0, 'missing': False},
    ]
    mats = v3.per_match_matrices(rows)
    assert mats['available'] is True, mats
    dm = v3.per_match_dir_metrics(rows)
    assert dm['metrics'], dm

    contract = v3.to_attribution_contract(result)
    assert set(contract) == {'direction', 'from_counts', 'side', 'counts'}, contract
    assert set(contract['counts']) == {'胜', '平', '负'}, contract

    assert '__ENGINE__' not in sys.modules
    print('STANDALONE_OK', result.predicted_direction, contract['direction'])
    """
).replace('__ENGINE__', ENGINE_MODULE)


def test_module_runs_in_a_directory_without_the_engine(tmp_path: Path) -> None:
    """临时目录只放 v3 + 它真的会 import 的模块，子进程跑一次完整判别。

    放进去的四个文件是**穷举**出来的（不是「试试看缺什么就补」）：

    * `score_direction_v3.py` —— 被测模块；
    * `blade_deepseek_pipeline.py` —— 唯一的白名单依赖；
    * `blade_ml_engine.py` —— pipeline 在类体里就要 `_market_pool_labels()`
      （`POOL_*` 字面量的唯一出处），缺它 pipeline 连 import 都过不去；
    * `hot_short_dejuice.py` —— `split_hot_short` 在分组时才导入分类器，
      缺它 `per_match_matrices` 跑到一半才炸。

    刻意**不放**引擎模块、`app_v84_hermes.py`、`score_matrix_attribution.py`：
    少了引擎还要能跑，才是「独立」的定义。
    """
    for name in (
        'score_direction_v3.py', 'blade_deepseek_pipeline.py',
        'blade_ml_engine.py', 'hot_short_dejuice.py',
    ):
        src = ROOT / name
        assert src.is_file(), f'缺少前置文件 {src}'
        shutil.copy(src, tmp_path / name)
    script = tmp_path / 'run_standalone.py'
    script.write_text(_STANDALONE_SCRIPT, encoding='utf-8')

    # `-S`：不加载 site，确保没有第三方包被顺带塞进来（本模块一个都不需要）。
    # `PYTHONPATH` 清空 + cwd=tmp_path：确保导入到的是临时目录里的副本，
    # 而不是仓库里那份（否则这条测的是仓库，不是独立目录）。
    env = {
        k: v for k, v in os.environ.items()
        if k not in ('PYTHONPATH', 'TELEGRAM_BOT_TOKEN', 'DEEPSEEK_API_KEY',
                     'AUTO_CHAT_ID', 'OKOOO_STORE_PATH', 'OKOOO_CACHE_DIR',
                     'RUFF_CACHE_DIR', 'API_FOOTBALL_KEY',
                     'BLADE_API_FOOTBALL_KEY', 'SNIPER_BOT_TOKEN')
    }
    env['PYTHONPATH'] = str(tmp_path)

    # 参数是写死的（固定文件名 + pytest 给的 tmp_path），不经任何外部输入。
    proc = subprocess.run(
        [sys.executable, '-S', str(script)],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, (
        f'独立环境跑不起来（returncode={proc.returncode}）\n'
        f'--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}'
    )
    assert 'STANDALONE_OK' in proc.stdout, proc.stdout
    assert not (tmp_path / ENGINE_FILE).exists()


def test_the_standalone_run_imports_the_copy_not_the_repository(tmp_path: Path) -> None:
    """反证：上一条不能因为「导入的是仓库里那份」而假绿。

    子进程报出的 `v3.__file__` 必须落在临时目录里。落在仓库根目录，说明
    上一条独立环境测试实际跑的是仓库那份，什么都没证明。
    """
    for name in ('score_direction_v3.py', 'blade_deepseek_pipeline.py', 'blade_ml_engine.py'):
        shutil.copy(ROOT / name, tmp_path / name)

    copy_path = tmp_path / 'score_direction_v3.py'
    script = tmp_path / 'which_copy.py'
    script.write_text(
        'import score_direction_v3 as v3\nprint("FILE:", v3.__file__)\n',
        encoding='utf-8',
    )

    env = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
    env['PYTHONPATH'] = str(tmp_path)

    # 参数写死，目录由 pytest 提供。
    proc = subprocess.run(
        [sys.executable, '-S', str(script)],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        timeout=120, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith('FILE:'))
    imported = Path(line.split('FILE:', 1)[1].strip()).resolve()
    assert imported == copy_path.resolve(), (
        f'导入的是 {imported}，不是临时目录里的副本 {copy_path}'
    )
