"""单文件版 / 安装器装出来的机器上，程序本体必须自给自足。

两个根因，都是「仓库里能跑、用户机上不能」：

1. **API-Football 对照表只在 git 仓库里。** `knowledge_base/team_name_map.json`
   （499 队）与 `league_map.json`（62 联赛）既没被安装器写出，也没被单文件版内嵌，
   用户机上 `load_team_name_map()` 是 `{}`，每场 `team_not_in_map`，补源整块跳过。
   现在两张表内嵌在 `api_football_fixtures` 里：文件非空以文件为准，缺失/损坏/空表
   回落内嵌；安装器从内嵌数据补种（不联网）。

2. **安装目录里的旧兄弟 .py 顶替内嵌副本。** 加载器以前只要 `find_spec` 找到同名
   模块就跳过内嵌副本，用户机上残留的旧 `blade_deepseek_pipeline.py`（单参数
   `evaluate_result_in_hot_top8`）于是顶掉了新版。现在按内容 sha256 比：一致才用
   兄弟文件，不一致一律用内嵌副本并告警。

所有会落盘的场景都在 `tmp_path` 里做，子进程 cwd 也在 tmp 里：仓库根一个字节都不动。
单文件场景的子进程去掉 `BLADE_PREFER_SIBLING_MODULES`（conftest 为源码树打开了它）。
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts'
for extra in (str(ROOT), str(SCRIPTS)):
    if extra not in sys.path:
        sys.path.insert(0, extra)

import build_single_file  # noqa: E402
import verify_embedded_modules as vim  # noqa: E402

af = importlib.import_module('api_football_fixtures')

APP = ROOT / 'app_v84_hermes.py'
SINGLE = 'app_v84_hermes_single.py'
KB = ROOT / 'knowledge_base'
REPO_TEAMS: dict[str, Any] = json.loads((KB / 'team_name_map.json').read_text(encoding='utf-8'))['teams']
REPO_LEAGUES: dict[str, Any] = json.loads((KB / 'league_map.json').read_text(encoding='utf-8'))['leagues']

#: 只执行单文件里的加载器段（与 `python app_v84_hermes_single.py` 启动时第一步完全相同），
#: 不启动整个 app：要测的是「加载器 + 内嵌模块」本身。
LOADER_PRELUDE = textwrap.dedent('''
    import inspect, json, sys
    from pathlib import Path
    _text = Path(%(single)r).read_text(encoding='utf-8')
    _start = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
    _end = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
    _ns = {'__name__': 'single_file_loader'}
    exec(compile(_text.split(_start, 1)[1].split(_end, 1)[0], %(single)r, 'exec'), _ns)
    STATUS = _ns['_FLANALYZER_EMBEDDED_STATUS']
''') % {'single': SINGLE}


def _single_file_env() -> dict[str, str]:
    return {
        key: value for key, value in os.environ.items()
        if key not in ('PYTHONPATH', 'BLADE_PREFER_SIBLING_MODULES', 'API_FOOTBALL_KEY',
                       'BLADE_API_FOOTBALL_KEY', 'DEEPSEEK_API_KEY', 'TELEGRAM_BOT_TOKEN',
                       'SNIPER_BOT_TOKEN', 'AUTO_CHAT_ID')
    } | {'PYTHONIOENCODING': 'utf-8'}


def _install_single(directory: Path) -> Path:
    """把构建产物（`app_v84_hermes.py` 就是构建写出的那一份）放进目录，只放这一个文件。"""
    target = directory / SINGLE
    shutil.copy2(APP, target)
    return target


def _run_python(directory: Path, code: str, env: dict[str, str] | None = None,
                timeout: int = 120) -> subprocess.CompletedProcess:
    # `python -c`：sys.path[0] 是 cwd，与双击启动单文件版时「脚本目录在最前」同构。
    return subprocess.run(
        [sys.executable, '-c', code], cwd=str(directory), env=env or _single_file_env(),
        capture_output=True, text=True, timeout=timeout, check=False,
    )


def _last_json(proc: subprocess.CompletedProcess) -> Any:
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


# =========================================================================== #
# 第一部分：对照表随程序分发
# =========================================================================== #
def test_single_file_in_an_empty_dir_has_the_full_repository_tables(tmp_path: Path) -> None:
    """空目录 + 单文件：499 队 / 全表联赛，且逐条与仓库 knowledge_base 相同。"""
    _install_single(tmp_path)
    code = LOADER_PRELUDE + textwrap.dedent('''
        import api_football_fixtures as af
        print(json.dumps({
            'teams': af.load_team_name_map(), 'leagues': af.load_league_map(),
            'status': af.map_status(), 'file': af.__file__,
        }, ensure_ascii=False))
    ''')
    out = _last_json(_run_python(tmp_path, code))
    assert len(out['teams']) == len(REPO_TEAMS)
    assert len(out['teams']) >= 499, len(out['teams'])
    assert len(out['leagues']) == len(REPO_LEAGUES)
    assert out['teams'] == REPO_TEAMS
    assert out['leagues'] == REPO_LEAGUES
    assert sum(len(v) for v in out['teams'].values()) == sum(len(v) for v in REPO_TEAMS.values())
    assert out['status']['team_source'] == 'embedded'
    assert out['status']['league_source'] == 'embedded'
    assert out['file'] == '<embedded:api_football_fixtures>'
    assert sorted(p.name for p in tmp_path.iterdir()) == [SINGLE], '只读不写：目录里不该多出任何文件'


def test_single_file_matches_a_real_fixture_shape_from_an_empty_dir(tmp_path: Path) -> None:
    """空目录里用 API-Football 真实返回形状（fixture 1557480 埃弗顿 vs 利物浦）匹配成功。"""
    _install_single(tmp_path)
    fixture = [{
        'fixture': {'id': 1557480, 'date': '2026-11-29T12:00:00+00:00', 'timestamp': 1795953600},
        'league': {'id': 39, 'season': 2026},
        'teams': {'home': {'name': 'Everton'}, 'away': {'name': 'Liverpool'}},
    }]
    code = LOADER_PRELUDE + textwrap.dedent(f'''
        import api_football_fixtures as af
        rec = {{'home_team': '埃弗顿', 'away_team': '利物浦', 'time': '2026-11-29 20:00'}}
        print(json.dumps(af.match_fixture(rec, {fixture!r}), ensure_ascii=False))
    ''')
    result = _last_json(_run_python(tmp_path, code))
    assert result['reason'] == 'ok', result
    assert result['matched'] is True
    assert result['fixture_id'] == '1557480'
    assert result['evidence'] == '埃弗顿/利物浦 ↔ Everton/Liverpool'


def test_missing_file_falls_back_and_a_non_empty_file_wins(tmp_path: Path) -> None:
    """文件缺失 → 内嵌；文件只有 1 个队 → 结果就是那 1 个队（用户的文件为准）。"""
    team_file = tmp_path / 'team_name_map.json'
    league_file = tmp_path / 'league_map.json'
    assert af.load_team_name_map(team_file) == REPO_TEAMS
    assert af.load_league_map(league_file) == REPO_LEAGUES
    assert af.map_status(team_file, league_file)['team_source'] == 'embedded'

    # 同一路径先回落过一次，随后文件出现：缓存不能卡在回落结果上。
    team_file.write_text(json.dumps({'teams': {'测试队': ['Test FC']}}, ensure_ascii=False), encoding='utf-8')
    league_file.write_text(json.dumps({'leagues': {'测试联赛': {'id': 999, 'season': 2026}}},
                                      ensure_ascii=False), encoding='utf-8')
    assert af.load_team_name_map(team_file) == {'测试队': ['Test FC']}
    assert af.load_league_map(league_file) == {'测试联赛': {'id': 999, 'season': 2026}}
    status = af.map_status(team_file, league_file)
    assert (status['teams'], status['team_source']) == (1, 'file')
    assert (status['leagues'], status['league_source']) == (1, 'file')

    # 文件被改写（换成 2 个队）→ 重读，不吃旧缓存。
    team_file.write_text(json.dumps({'teams': {'甲队': ['A FC'], '乙队': ['B FC', 'B United']}},
                                    ensure_ascii=False), encoding='utf-8')
    assert af.load_team_name_map(team_file) == {'甲队': ['A FC'], '乙队': ['B FC', 'B United']}

    # 文件删掉 → 再次回落内嵌。
    team_file.unlink()
    assert af.load_team_name_map(team_file) == REPO_TEAMS


@pytest.mark.parametrize('body', [
    '{not json',
    '',
    '[]',
    '{"teams": {}}',
    '{"teams": null}',
    '{"teams": {"": ["X"], "空写法": []}}',
    '{"leagues": {"英超": {"id": 39}}}',
])
def test_corrupt_or_empty_team_file_falls_back_without_crashing(tmp_path: Path, body: str) -> None:
    """损坏 / 空 `teams` / 清洗后为空 → 回落内嵌，不抛异常。"""
    team_file = tmp_path / 'team_name_map.json'
    team_file.write_text(body, encoding='utf-8')
    assert af.load_team_name_map(team_file) == REPO_TEAMS
    assert af.map_status(team_file, tmp_path / 'absent.json')['team_source'] == 'embedded'


@pytest.mark.parametrize('body', [
    '{"leagues": {"英超": {"id": "abc"}}}',
    '{"leagues": {}}',
    '{"leagues": ',
])
def test_corrupt_or_empty_league_file_falls_back_without_crashing(tmp_path: Path, body: str) -> None:
    league_file = tmp_path / 'league_map.json'
    league_file.write_text(body, encoding='utf-8')
    assert af.load_league_map(league_file) == REPO_LEAGUES


def test_embedded_tables_equal_the_repository_files() -> None:
    """源码树里的内嵌常量与 knowledge_base 逐条相等（不是只比条数）。"""
    for name, (key, const) in build_single_file.MAP_KB_FILES.items():
        repo_doc = json.loads((KB / name).read_text(encoding='utf-8'))
        assert getattr(af, const) == repo_doc, name
        assert af.format_map_document(getattr(af, const), key) == (KB / name).read_text(encoding='utf-8')


def test_build_kb_list_ships_both_tables() -> None:
    assert 'team_name_map.json' in build_single_file.KB_FILES
    assert 'league_map.json' in build_single_file.KB_FILES
    assert set(build_single_file.SKILL_KB_FILES) <= set(build_single_file.KB_FILES)


def _copy_tree(dst: Path) -> Path:
    """仓库里构建/校验需要的那部分拷到 tmp：app、全部内嵌模块、构建脚本、知识库。"""
    shutil.copy2(APP, dst / APP.name)
    for module in build_single_file.MODULES:
        shutil.copy2(ROOT / f'{module}.py', dst / f'{module}.py')
    (dst / 'scripts').mkdir()
    shutil.copy2(SCRIPTS / 'build_single_file.py', dst / 'scripts' / 'build_single_file.py')
    shutil.copytree(KB, dst / 'knowledge_base')
    return dst


def test_verifier_flags_a_table_that_drifted_from_the_repository(tmp_path: Path) -> None:
    """仓库表改了却没重建 → verify 点名该表；未改动的副本 → 零问题。"""
    root = _copy_tree(tmp_path)
    assert vim.verify(root) == []

    doc = json.loads((root / 'knowledge_base' / 'team_name_map.json').read_text(encoding='utf-8'))
    doc['teams']['埃弗顿'] = ['Everton FC']  # 条数不变，只改内容：只比长度的校验抓不到
    (root / 'knowledge_base' / 'team_name_map.json').write_text(
        json.dumps(doc, ensure_ascii=False), encoding='utf-8',
    )
    problems = vim.verify(root)
    assert any(p.startswith('knowledge_base/team_name_map.json: 表内容与仓库不一致') for p in problems), problems
    assert not any(p.startswith('knowledge_base/league_map.json') for p in problems), problems


def test_verifier_flags_a_skill_seed_that_drifted(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    doc = json.loads((root / 'knowledge_base' / 'strategy_skills.json').read_text(encoding='utf-8'))
    doc['skills'] = doc['skills'][:-1]
    (root / 'knowledge_base' / 'strategy_skills.json').write_text(json.dumps(doc, ensure_ascii=False),
                                                                encoding='utf-8')
    problems = vim.verify(root)
    assert any(p.startswith('knowledge_base/strategy_skills.json: 内嵌技能与仓库不一致') for p in problems), problems


# --------------------------------------------------------------------------- #
# 安装器补种（PowerShell 里那段 Python 辅助脚本，原样抽出来跑）
# --------------------------------------------------------------------------- #
def _installer_helper(tmp_path: Path) -> Path:
    text = (ROOT / 'install_blade_quant.ps1').read_text(encoding='utf-8')
    body = text.split("$KbScript = @'\n", 1)[1].split("\n'@", 1)[0]
    helper = tmp_path / 'kb_seed_helper.py'
    helper.write_text(body, encoding='utf-8')
    return helper


def _seed(tmp_path: Path, install: Path) -> str:
    # 与安装器一致：`$KbDir` 在跑辅助脚本之前就已建好。
    (install / 'knowledge_base').mkdir(exist_ok=True)
    helper = _installer_helper(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(helper), str(install), str(install / 'knowledge_base')],
        cwd=str(install), env=_single_file_env(), capture_output=True, text=True, timeout=180, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith('KB_SEED:')]
    assert lines, proc.stdout + proc.stderr
    return lines[-1]


def test_installer_seeds_both_tables_byte_identical_to_the_repository(tmp_path: Path) -> None:
    install = tmp_path / 'install'
    install.mkdir()
    shutil.copy2(APP, install / 'app_v84_hermes.py')
    first = _seed(tmp_path, install)
    assert first == (
        'KB_SEED:statistical_skills.json(已补种); strategy_skills.json(已补种); '
        'team_name_map.json(已补种); league_map.json(已补种)'
    ), first
    assert 'league_map.json(已补种)' in first, first
    for name in ('team_name_map.json', 'league_map.json'):
        assert (install / 'knowledge_base' / name).read_bytes() == (KB / name).read_bytes(), name

    # 第二次：全都已存在且非空 → 一个字节都不动。
    stamps = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in (install / 'knowledge_base').iterdir()}
    assert _seed(tmp_path, install) == 'KB_SEED:ok'
    assert stamps == {
        p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in (install / 'knowledge_base').iterdir()
    }


def test_installer_keeps_user_teams_and_repairs_a_corrupt_league_table(tmp_path: Path) -> None:
    """用户自己加的队必须留着；坏掉的联赛表要补种。

    旧语义是「文件能解析就一个字节都不动」，那会把从 r10 升级上来的用户永远
    钉在 145 队旧表上（PR #61 的 499 队一条都用不上）。现在改成合并：
    文件独有键保留、同名键以内嵌为准、合并后有变化才写。这条钉住「保留用户内容」
    这一半；升级那一半在 `tests/test_team_map_upgrade.py`。
    """
    install = tmp_path / 'install'
    kb = install / 'knowledge_base'
    kb.mkdir(parents=True)
    shutil.copy2(APP, install / 'app_v84_hermes.py')
    (kb / 'team_name_map.json').write_text('{"teams": {"我的队": ["My FC"]}}', encoding='utf-8')
    (kb / 'league_map.json').write_text('{"leagues": {}}', encoding='utf-8')
    line = _seed(tmp_path, install)
    assert 'team_name_map.json(已升级:' in line, line
    assert 'league_map.json(已补种)' in line, line
    # 用户自己加的队还在，内嵌的 499 队也进来了。
    upgraded = json.loads((kb / 'team_name_map.json').read_text(encoding='utf-8'))
    assert upgraded['teams']['我的队'] == ['My FC']
    assert len(upgraded['teams']) == len(REPO_TEAMS) + 1
    for cn, aliases in REPO_TEAMS.items():
        assert upgraded['teams'][cn] == aliases, cn
    assert (kb / 'league_map.json').read_bytes() == (KB / 'league_map.json').read_bytes()


# --------------------------------------------------------------------------- #
# 自检 / 诊断 / 运行期日志
# --------------------------------------------------------------------------- #
def test_check_api_football_in_an_empty_dir_names_tables_and_the_missing_key(tmp_path: Path) -> None:
    """真实 `--check-api-football`（单文件、空目录、无 key）：对照表行 + 「无 key，未启用」。"""
    single = _install_single(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(single), '--check-api-football'], cwd=str(tmp_path),
        env=_single_file_env(), capture_output=True, text=True, timeout=180, check=False,
    )
    lines = proc.stdout.splitlines()
    assert (
        f'对照表: 队名 {len(REPO_TEAMS)} 队（来源: 内嵌）｜联赛 {len(REPO_LEAGUES)} 项（来源: 内嵌）'
        in lines
    ), proc.stdout[-3000:]
    assert '状态: 无 key，未启用——不会向 API-Football 发任何请求，市场数据只用澳客（这不是匹配失败）' in lines
    assert lines[-1] == '结论: ❌ 未连通（无 key：请运行 configure_blade_quant.ps1 配置 API_FOOTBALL_KEY）'
    assert not any('匹配不可能成功' in ln for ln in lines)


def test_self_check_warns_when_the_team_table_is_empty(monkeypatch, tmp_path: Path) -> None:
    app = importlib.import_module('app_v84_hermes')
    monkeypatch.setattr(af, 'TEAM_MAP_FILE', tmp_path / 'absent.json')
    monkeypatch.setattr(af, 'EMBEDDED_TEAM_NAME_MAP', {})
    result = app.api_football_check_lines(key='')
    assert result['maps']['teams'] == 0
    assert result['maps']['team_source'] == 'empty'
    assert (
        f'对照表: 队名 0 队（来源: 无）｜联赛 {len(REPO_LEAGUES)} 项（来源: 文件）' in result['lines']
    ), result['lines']
    assert any(ln.startswith('⚠️ 队名对照表为空：API-Football 匹配不可能成功') for ln in result['lines'])
    assert result['lines'][-1].startswith('结论: ❌ 未连通'), '结论仍须是最后一行'


def test_disabled_api_football_says_so_once_per_process(monkeypatch, capsys) -> None:
    """无 key 不再「连日志都不打」：说一次为什么，第二场不重复。"""
    app = importlib.import_module('app_v84_hermes')
    monkeypatch.setattr(app, '_API_FOOTBALL_ONCE_NOTES', set())
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY_CONFIGURED', False)
    app._api_football_note_disabled_once()
    app._api_football_note_disabled_once()
    out = capsys.readouterr().out
    needle = 'API-Football 未启用（config.env / 环境变量里没有 API_FOOTBALL_KEY），市场数据只用澳客'
    assert out.count(needle) == 1, out


# =========================================================================== #
# 第二部分：兄弟 .py 不得顶替内嵌副本
# =========================================================================== #
OLD_SIGNATURE = 'def evaluate_result_in_hot_top8(info: Any) -> dict[str, Any]:'
NEW_SIGNATURE = 'def evaluate_result_in_hot_top8(info: Any, actual_score: Any = None) -> dict[str, Any]:'

PROBE_PIPELINE = LOADER_PRELUDE + textwrap.dedent('''
    import blade_deepseek_pipeline as pipe
    fn = pipe.DeepSeekAnalyzer.evaluate_result_in_hot_top8
    try:
        called = fn({}, '1-0')
        call_error = ''
    except TypeError as exc:
        called, call_error = None, str(exc)
    print(json.dumps({
        'file': pipe.__file__, 'signature': str(inspect.signature(fn)),
        'call_error': call_error, 'called_ok': isinstance(called, dict),
        'status': STATUS,
    }, ensure_ascii=False))
''')


def _stale_pipeline(directory: Path) -> Path:
    source = (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8')
    assert source.count(NEW_SIGNATURE) == 1, '仓库签名变了，这条守卫的锚点需要同步'
    stale = directory / 'blade_deepseek_pipeline.py'
    stale.write_text(source.replace(NEW_SIGNATURE, OLD_SIGNATURE), encoding='utf-8')
    return stale


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_text(encoding='utf-8').encode('utf-8')).hexdigest()


def test_stale_sibling_is_ignored_in_favour_of_the_embedded_copy(tmp_path: Path) -> None:
    _install_single(tmp_path)
    stale = _stale_pipeline(tmp_path)
    proc = _run_python(tmp_path, PROBE_PIPELINE)
    out = _last_json(proc)
    assert out['file'] == '<embedded:blade_deepseek_pipeline>'
    assert out['signature'] == "(info: 'Any', actual_score: 'Any' = None) -> 'dict[str, Any]'"
    assert out['call_error'] == '' and out['called_ok'] is True, out
    embedded_sha = build_single_file.source_sha256(
        (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8'),
    )
    expected = (
        f'⚠️ [内嵌模块] blade_deepseek_pipeline.py 与内置版本不一致'
        f'（本地 {_sha(stale)[:12]} / 内置 {embedded_sha[:12]}），已改用内置版本'
    )
    assert expected in proc.stdout, proc.stdout[-2000:]
    assert [m['name'] for m in out['status']['mismatched']] == ['blade_deepseek_pipeline']
    assert out['status']['mismatched'][0]['used'] == 'embedded'


def test_stale_sibling_is_named_by_diagnose(tmp_path: Path) -> None:
    """真实 `--diagnose`：逐条点名被顶替的兄弟文件。"""
    single = _install_single(tmp_path)
    stale = _stale_pipeline(tmp_path)
    proc = subprocess.run(
        [sys.executable, str(single), '--diagnose'], cwd=str(tmp_path),
        env=_single_file_env(), capture_output=True, text=True, timeout=180, check=False,
    )
    embedded_sha = build_single_file.source_sha256(
        (ROOT / 'blade_deepseek_pipeline.py').read_text(encoding='utf-8'),
    )
    expected = (
        f'Embedded modules: {len(build_single_file.MODULES)} 个，1 个同名兄弟文件与内置不一致：'
        f'blade_deepseek_pipeline.py（本地 {_sha(stale)[:12]} / 内置 {embedded_sha[:12]}，已改用内置）'
    )
    assert expected in proc.stdout.splitlines(), proc.stdout[-3000:] + proc.stderr[-2000:]


def test_identical_sibling_is_used_without_a_warning(tmp_path: Path) -> None:
    _install_single(tmp_path)
    shutil.copy2(ROOT / 'blade_deepseek_pipeline.py', tmp_path / 'blade_deepseek_pipeline.py')
    proc = _run_python(tmp_path, PROBE_PIPELINE)
    out = _last_json(proc)
    assert out['file'] == str((tmp_path / 'blade_deepseek_pipeline.py').resolve())
    assert '[内嵌模块]' not in proc.stdout + proc.stderr
    assert out['status']['mismatched'] == []
    assert out['status']['sibling_same'] == ['blade_deepseek_pipeline']


def test_identical_sibling_with_crlf_line_endings_counts_as_identical(tmp_path: Path) -> None:
    """Windows 上下载/解压的 .py 常是 CRLF：内容一样就是一样，不能因换行误判为旧文件。"""
    _install_single(tmp_path)
    source = (ROOT / 'blade_deepseek_pipeline.py').read_bytes()
    (tmp_path / 'blade_deepseek_pipeline.py').write_bytes(source.replace(b'\n', b'\r\n'))
    out = _last_json(_run_python(tmp_path, PROBE_PIPELINE))
    assert out['status']['sibling_same'] == ['blade_deepseek_pipeline'], out['status']


def test_explicit_switch_keeps_a_differing_sibling_and_says_so(tmp_path: Path) -> None:
    _install_single(tmp_path)
    _stale_pipeline(tmp_path)
    env = _single_file_env() | {'BLADE_PREFER_SIBLING_MODULES': '1'}
    proc = _run_python(tmp_path, PROBE_PIPELINE, env=env)
    out = _last_json(proc)
    assert out['signature'] == "(info: 'Any') -> 'dict[str, Any]'"
    assert 'BLADE_PREFER_SIBLING_MODULES=1，按开关使用本地文件' in proc.stdout
    assert out['status']['mismatched'][0]['used'] == 'sibling'


SIGNATURES = textwrap.dedent('''
    import importlib, inspect, json
    MODULES = %r
    out = {}
    for name in MODULES:
        mod = importlib.import_module(name)
        sigs = {}
        for attr, obj in sorted(vars(mod).items()):
            if inspect.isfunction(obj) and obj.__module__ == name:
                sigs[attr] = str(inspect.signature(obj))
            elif inspect.isclass(obj) and obj.__module__ == name:
                for meth, fn in sorted(vars(obj).items()):
                    fn = getattr(fn, '__func__', fn)
                    if inspect.isfunction(fn):
                        sigs[f'{attr}.{meth}'] = str(inspect.signature(fn))
        out[name] = {'file': str(getattr(mod, '__file__', '')), 'sigs': sigs}
    print(json.dumps(out, ensure_ascii=False))
''') % (list(build_single_file.MODULES),)


def test_empty_dir_runs_every_module_from_the_embedded_copy_with_repo_signatures(tmp_path: Path) -> None:
    """无兄弟文件：21 个模块全部走内嵌，且每个函数/方法签名与仓库源码一致。"""
    _install_single(tmp_path)
    proc = _run_python(tmp_path, LOADER_PRELUDE + 'print(json.dumps(STATUS))\n' + SIGNATURES)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    status = json.loads(proc.stdout.strip().splitlines()[-2])
    embedded = json.loads(proc.stdout.strip().splitlines()[-1])
    assert sorted(status['embedded']) == sorted(build_single_file.MODULES)
    assert status['mismatched'] == [] and status['sibling_same'] == []

    repo_cwd = tmp_path / 'repo_probe'
    repo_cwd.mkdir()
    repo_proc = subprocess.run(
        [sys.executable, '-c', SIGNATURES], cwd=str(repo_cwd),
        env=_single_file_env() | {'PYTHONPATH': str(ROOT)},
        capture_output=True, text=True, timeout=120, check=False,
    )
    repo = _last_json(repo_proc)
    for name in build_single_file.MODULES:
        assert embedded[name]['file'] == f'<embedded:{name}>'
        assert embedded[name]['sigs'] == repo[name]['sigs'], name
    assert embedded['blade_deepseek_pipeline']['sigs']['DeepSeekAnalyzer.evaluate_result_in_hot_top8'] == (
        "(info: 'Any', actual_score: 'Any' = None) -> 'dict[str, Any]'"
    )


def test_build_twice_in_a_sandbox_is_byte_identical_to_the_committed_app(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    digests = []
    for _ in range(2):
        proc = subprocess.run(
            [sys.executable, str(root / 'scripts' / 'build_single_file.py')], cwd=str(root),
            env=_single_file_env(), capture_output=True, text=True, timeout=180, check=False,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        digests.append((
            hashlib.sha256((root / APP.name).read_bytes()).hexdigest(),
            hashlib.sha256((root / 'dist' / SINGLE).read_bytes()).hexdigest(),
        ))
    assert digests[0] == digests[1]
    assert digests[0][0] == digests[0][1] == hashlib.sha256(APP.read_bytes()).hexdigest()


def test_verifier_flags_embedded_hashes_that_disagree_with_the_repository(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    app_path = root / APP.name
    text = app_path.read_text(encoding='utf-8')
    hashes, _build = vim.embedded_hashes(text)
    real = hashes['score_books']
    assert text.count(real) == 1
    app_path.write_text(text.replace(real, '0' * 64), encoding='utf-8')
    problems = vim.verify(root)
    assert any(p.startswith('score_books: 内嵌哈希与仓库不符') for p in problems), problems
    assert any(p.startswith('score_books: 内嵌哈希与内嵌源码不符') for p in problems), problems
    assert '_FLANALYZER_EMBEDDED_BUILD_ID: does not match the embedded hashes' in problems


def test_verifier_flags_a_sibling_edited_without_rebuilding(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    module = root / 'tg_goal_table.py'
    module.write_text(module.read_text(encoding='utf-8') + '\n# drift\n', encoding='utf-8')
    problems = vim.verify(root)
    assert any(p.startswith('tg_goal_table: 内嵌哈希与仓库不符') for p in problems), problems
