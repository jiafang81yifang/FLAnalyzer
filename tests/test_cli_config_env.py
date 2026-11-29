"""`--diagnose` 必须读到 `config.env`（缺陷 4）。

缺陷现场：

    DeepSeek key: missing
    Telegram token: missing
    API-Football key: missing (market data from okooo only)
    Telegram getMe: missing_token

紧接着配置向导读同一个 `config.env` 说「TELEGRAM_BOT_TOKEN 已设置 /
DEEPSEEK_API_KEY 已设置」。`--diagnose` 这条路没加载 `config.env`，只有
`start.cmd` 会加载，于是自检说「配置丢了」——这条自检本来就是为了确认配置，
报错了等于没用。

第二条是真实子进程测试：把一份 `config.env` 放到临时目录、用同一个 app 文件
跑 `--diagnose`，断言输出里三项都是 present。这条走的是**真实 CLI 入口**，
不是 mock 出来的函数调用。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import app_v84_hermes as app

ROOT = Path(__file__).resolve().parents[1]

# 形态合法的假凭据（不是真 key/token，只为让形态守卫放行）。
FAKE_DEEPSEEK_KEY = 'sk-' + 'a1b2c3d4e5f6g7h8i9j0'  # noqa: S105 - offline test fixture
FAKE_TG_TOKEN = '123456789:' + 'AAFakeOfflineTokenForTestsOnly'  # noqa: S105 - offline test fixture
FAKE_API_FOOTBALL_KEY = 'a' * 31 + 'b'  # noqa: S105 - offline test fixture


def test_config_env_value_reads_the_program_directory(tmp_path, monkeypatch) -> None:
    """`_blade_config_env_value` 按程序目录读，注释/引号/等号都能处理。"""
    cfg = tmp_path / 'config.env'
    cfg.write_text(
        '# 注释行\n'
        f'DEEPSEEK_API_KEY="{FAKE_DEEPSEEK_KEY}"\n'
        f"TELEGRAM_BOT_TOKEN='{FAKE_TG_TOKEN}'\n"
        'EMPTY=\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(app, '__file__', str(tmp_path / 'app_v84_hermes.py'))
    assert app._blade_config_env_value('DEEPSEEK_API_KEY') == FAKE_DEEPSEEK_KEY
    assert app._blade_config_env_value('TELEGRAM_BOT_TOKEN') == FAKE_TG_TOKEN
    assert app._blade_config_env_value('EMPTY') == ''
    assert app._blade_config_env_value('NOT_THERE') == ''


def test_config_env_value_is_utf8_sig_tolerant(tmp_path, monkeypatch) -> None:
    """带 BOM 的 config.env 也要能读（Windows 编辑器常写 BOM）。"""
    cfg = tmp_path / 'config.env'
    cfg.write_bytes(b'\xef\xbb\xbf' + f'DEEPSEEK_API_KEY={FAKE_DEEPSEEK_KEY}\n'.encode())
    monkeypatch.setattr(app, '__file__', str(tmp_path / 'app_v84_hermes.py'))
    assert app._blade_config_env_value('DEEPSEEK_API_KEY') == FAKE_DEEPSEEK_KEY


def test_diagnostics_reads_resolved_constants_not_raw_environment(monkeypatch) -> None:
    """自检凭据状态读的是**已解析的模块常量**，不直接看 `os.environ`。

    这是缺陷 4 的核心：常量已经把 `config.env` 算进去了，直接看环境变量会漏。
    """
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    monkeypatch.setattr(app, 'DEEPSEEK_API_KEY', FAKE_DEEPSEEK_KEY)
    monkeypatch.setattr(app, 'SNIPER_BOT_TOKEN', FAKE_TG_TOKEN)
    monkeypatch.setattr(app, '_tg_validate_bot_token_once', lambda force=False: {
        'ok': True, 'status': 'ok', 'username': 'fake_bot',
    })
    diag = app.build_system_diagnostics(force_tg_check=False)
    assert diag['deepseek_key_present'] is True
    assert diag['telegram_token_present'] is True
    text = app.format_system_diagnostics_text(force_tg_check=False)
    assert 'DeepSeek key: present' in text
    assert 'Telegram token: present' in text
    assert 'DeepSeek key: missing' not in text
    assert 'Telegram token: missing' not in text


def test_diagnostics_reports_api_football_present_when_key_was_configured(monkeypatch) -> None:
    """填了 key 但形态被守卫判非法：报 present（用户确实配了东西）。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY_CONFIGURED', True)
    monkeypatch.setattr(app, 'API_FOOTBALL_ENABLED', False)
    monkeypatch.setattr(app, 'API_FOOTBALL_AVAILABLE', False)
    text = app.format_system_diagnostics_text(force_tg_check=False)
    assert 'API-Football key: present' in text
    assert 'API-Football key: missing' not in text


def test_absent_api_football_key_still_says_okooo_only(monkeypatch) -> None:
    """真的没有 key 时，那句「market data from okooo only」是**正确文案**，保留。"""
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', '')
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY_CONFIGURED', False)
    text = app.format_system_diagnostics_text(force_tg_check=False)
    assert 'API-Football key: missing (market data from okooo only)' in text


def _run_diagnose_in(directory: Path) -> subprocess.CompletedProcess:
    """在临时目录里用同一个 app 文件跑真实 `--diagnose`（无网络、无 key 泄露）。

    app 依赖的兄弟模块也要一起拷过去：`--diagnose` 走的是真实的模块导入路径，
    少一个模块就是 ImportError（不是我们要测的东西）。
    """
    for module in ('blade_deepseek_pipeline', 'blade_ml_engine', 'okooo_mobile_cs',
                   'odds_index_math', 'odds_fallback', 'sporttery_jc',
                   'convergence_arbitrator', 'ProductionRunnerBridge',
                   'blade_monitor_panel', 'score_convergence_engine',
                   'unified_odds_evaluator', 'tg_goal_table', 'score_matrices',
                   'market_guardrails', 'okooo_analysis_tabs', 'live500_board',
                   'match_data_matrix', 'score_books', 'number_text',
                   'api_football_fixtures', 'fixture_id_map'):
        source = ROOT / f'{module}.py'
        if source.exists():
            shutil.copy2(source, directory / f'{module}.py')
    kb_source = ROOT / 'knowledge_base'
    if kb_source.is_dir():
        shutil.copytree(kb_source, directory / 'knowledge_base', dirs_exist_ok=True)
    app_copy = directory / 'app_v84_hermes.py'
    if not app_copy.exists():
        shutil.copy2(ROOT / 'app_v84_hermes.py', app_copy)
    env = {
        key: value for key, value in os.environ.items()
        if key not in ('DEEPSEEK_API_KEY', 'TELEGRAM_BOT_TOKEN', 'API_FOOTBALL_KEY',
                       'SNIPER_BOT_TOKEN', 'AUTO_CHAT_ID', 'PYTHONPATH')
    }
    env['PYTHONIOENCODING'] = 'utf-8'
    return subprocess.run(
        [sys.executable, str(app_copy), '--diagnose'],
        cwd=str(directory), env=env, capture_output=True, text=True, timeout=180,
    )


def test_cli_diagnose_reports_present_when_config_env_has_the_keys(tmp_path) -> None:
    """真实 `--diagnose`：`config.env` 里有 key 就报 present。"""
    (tmp_path / 'config.env').write_text(
        f'TELEGRAM_BOT_TOKEN={FAKE_TG_TOKEN}\n'
        f'DEEPSEEK_API_KEY={FAKE_DEEPSEEK_KEY}\n',
        encoding='utf-8',
    )
    result = _run_diagnose_in(tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'DeepSeek key: present' in result.stdout, result.stdout
    assert 'Telegram token: present' in result.stdout, result.stdout
    # 没有 API-Football key 时那句文案保持原样。
    assert 'API-Football key: missing (market data from okooo only)' in result.stdout
    # 假 token 形态合法 → getMe 会去连网；离线环境里它失败也不能崩，
    # 只要不是 missing_token 就说明 token 真的被读到了。
    assert 'Telegram getMe: missing_token' not in result.stdout, result.stdout


def test_cli_diagnose_still_says_missing_without_config_env(tmp_path) -> None:
    """对照组：没有 `config.env` 时仍然如实报 missing。"""
    result = _run_diagnose_in(tmp_path)
    assert result.returncode == 0, result.stderr
    assert 'DeepSeek key: missing' in result.stdout, result.stdout
    assert 'Telegram token: missing' in result.stdout, result.stdout


@pytest.mark.parametrize('line', [
    'DEEPSEEK_API_KEY={key}',
    '  DEEPSEEK_API_KEY = {key}  ',
])
def test_config_env_line_shapes_are_accepted(tmp_path, monkeypatch, line: str) -> None:
    """向导写的是 `KEY=VALUE`；带空格也要能读。"""
    (tmp_path / 'config.env').write_text(
        line.format(key=FAKE_DEEPSEEK_KEY) + '\n', encoding='utf-8'
    )
    monkeypatch.setattr(app, '__file__', str(tmp_path / 'app_v84_hermes.py'))
    assert app._blade_config_env_value('DEEPSEEK_API_KEY') == FAKE_DEEPSEEK_KEY
