"""规则称呼与规则库链路必须从仓库里消失。

用户 2026-12-22：系统及代码中不得再出现该称呼。业务判据本身保留，
只删称呼、展示和规则库读写。本文件用码位拼出被禁词，避免测试源码再写出它。
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault('BLADE_HEADLESS', '1')

# U+94C1 U+5F8B
_BANNED = '\u94c1\u5f8b'
_SKIP_DIRS = {'.git', '__pycache__', 'node_modules', '.pytest_cache', '.ruff_cache', 'dist'}
_TEXT_SUFFIXES = {
    '.py', '.md', '.txt', '.ps1', '.json', '.js', '.html', '.yml', '.yaml',
    '.toml', '.cfg', '.ini', '.css',
}


def _iter_repo_files() -> list[Path]:
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [name for name in dirnames if name not in _SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix.lower() in _TEXT_SUFFIXES or name in {'.gitignore', 'Dockerfile'}:
                files.append(path)
    return files


def test_banned_label_is_absent_from_the_repository() -> None:
    hits: list[str] = []
    for path in _iter_repo_files():
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        if _BANNED in text:
            hits.append(str(path.relative_to(ROOT)))
    assert hits == [], hits


def test_rules_library_symbols_are_gone() -> None:
    app = importlib.import_module('app_v84_hermes')
    for name in (
        'RULES_FILE',
        'load_brain_rules',
        'save_brain_rules',
        '_ur_lesson_items',
        '_page_render_lessons',
    ):
        assert not hasattr(app, name), name
    assert 'lessons' not in app.UNIFIED_REPORT_SECTION_KEYS
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    assert 'brain_rules.txt' not in source
    assert 'load_brain_rules' not in source
    assert 'save_brain_rules' not in source
