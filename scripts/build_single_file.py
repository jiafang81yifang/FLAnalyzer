"""Embed runtime support modules into app_v84_hermes.py for single-file deployment.

The sibling module files remain the source of truth. Running this script refreshes
an embedded-source block in app_v84_hermes.py and writes an optional copy to
`dist/app_v84_hermes_single.py`.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app_v84_hermes.py'
MODULES = [
    # 「`blade_ml_engine` 必须先于 `blade_deepseek_pipeline`，因为后者在类体中取用
    # 前者的常量」—— 不要把这个顺序「整理」回字母序/原顺序。
    #
    # 具体：`blade_deepseek_pipeline.DeepSeekAnalyzer` 的类体里
    # `POOL_TAG_* = blade_ml_engine.POOL_*`（用户 2026-12-08 要求复用、不另立
    # 字面量），而**类体是在模块执行时求值的**。内嵌版按本表顺序逐个 `exec`
    # 注册模块，若 ml_engine 排在后面，`blade_deepseek_pipeline` 执行到类体时
    # `import blade_ml_engine` 必然 ModuleNotFoundError（已实测，单文件版直接
    # 启动失败）。守卫：`tests/test_embedded_module_order.py`。
    'blade_ml_engine',
    # 市热/市短唯一分类器。管道在函数里导入它，必须先于管道注册。
    'hot_short_dejuice',
    'daily_dejuice_review',
    # 大小球只读本场 API-Football。管道与风控都惰性导入它。
    'ou_tension',
    # 盘口桶标签只读接口亚盘、大小球和总进球。须先于 risk_control。
    'handicap_bucket_tags',
    # 覆盖校验、配额缓存与槽位快照。依赖盘口桶打标，须排在其后。
    'api_football_slot_pipeline',
    # 归一化、陷阱门控、状态路由。risk_control.judge_rows 每场调用，须先于 risk_control。
    'trap_gate_score_engine',
    # 31 项缺赔目录必须先于管道注册。管道审计在目录模块尚未进入
    # sys.modules 时若拿到空集合，会把胜其它/平其它/负其它误报成市场缺项。
    'score_matrix_attribution',
    'blade_deepseek_pipeline',
    'okooo_mobile_cs',
    'odds_index_math',
    'odds_fallback',
    'sporttery_jc',
    'convergence_arbitrator',
    'ProductionRunnerBridge',
    'blade_monitor_panel',
    'unified_odds_evaluator',
    'tg_goal_table',
    'score_matrices',
    # 核心判别逻辑逐场拆解段的渲染层（三处报告面共用）。它惰性 import
    # `score_direction_v3`（外部依赖），但**本模块自己**必须内嵌，否则单文件版
    # 走到这一段就是 ModuleNotFoundError。
    'score_discrimination_report',
    # 31 项归因规则层（方向/平局/候选定序的规则来源）。统一收敛仲裁
    # `UnifiedConvergenceArbitrator.arbitrate` 每场 import 它定序仲裁候选；不内嵌时
    # 单文件版这一路 import 直接 ModuleNotFoundError（历史上漏打包过，且被静默吞掉）。
    # 四层漏斗。识别器选首选、次选时导入，须先于 system_recognizer。
    'four_layer_score_funnel',
    # 2026-12-14 系统识别器。risk_control.judge_rows 每场 import recognize；
    # 必须排在 risk_control 之前，否则单文件版执行到 import 时找不到模块。
    'system_recognizer',
    # 2026-12-13 核心风控。仲裁每场 import judge_rows；不内嵌则单文件版这条链路导入失败。
    'risk_control',
    'score_attribution_rules',
    # 核心判别逻辑 v3 的判别本体（方向 / 平局保护 / 分流）。渲染层按契约
    # `import score_direction_v3` 取它；不内嵌则单文件版这一段永远「未定」。
    'score_direction_v3',
    'market_guardrails',
    'okooo_analysis_tabs',
    'live500_board',
    'match_data_matrix',
    'score_books',
    'number_text',
    'api_football_fixtures',
    'fixture_id_map',
    'okooo_api_sniffer',
    'zero_sum_score',
    'result_comparison',

]
START = '# >>> FLANALYZER_EMBEDDED_RUNTIME_MODULES >>>'
END = '# <<< FLANALYZER_EMBEDDED_RUNTIME_MODULES <<<'
KB_DIR = ROOT / 'knowledge_base'
#: Every knowledge_base file the program ships. The skill files are embedded into
#: SkillMatchingEngine._SEED_SKILLS; the two API-Football lookup tables are embedded
#: into api_football_fixtures.py (which in turn rides inside the `_sources` payload).
SKILL_KB_FILES = ['statistical_skills.json', 'strategy_skills.json']
#: file name -> (payload key, constant name in api_football_fixtures.py)
MAP_KB_FILES = {
    'team_name_map.json': ('teams', 'EMBEDDED_TEAM_NAME_MAP'),
    'league_map.json': ('leagues', 'EMBEDDED_LEAGUE_MAP'),
}
KB_FILES = [*SKILL_KB_FILES, *MAP_KB_FILES]
SEED_START = '# >>> FLANALYZER_EMBEDDED_KNOWLEDGE_BASE >>>'
SEED_END = '# <<< FLANALYZER_EMBEDDED_KNOWLEDGE_BASE <<<'
MAPS_MODULE = ROOT / 'api_football_fixtures.py'
MAPS_START = '# >>> FLANALYZER_EMBEDDED_FIXTURE_MAPS >>>'
MAPS_END = '# <<< FLANALYZER_EMBEDDED_FIXTURE_MAPS <<<'


def knowledge_base_skills() -> dict[str, list[dict]]:
    """Read the canonical knowledge_base JSON files that ship in the repository."""
    out: dict[str, list[dict]] = {}
    for name in SKILL_KB_FILES:
        path = KB_DIR / name
        if not path.exists():
            raise RuntimeError(f'knowledge base seed missing: {path}')
        data = json.loads(path.read_text(encoding='utf-8'))
        skills = data.get('skills') if isinstance(data, dict) else None
        if not isinstance(skills, list) or not skills:
            raise RuntimeError(f'knowledge base seed is empty: {path}')
        out[name] = skills
    return out


def build_seed_block() -> str:
    """Emit the `_SEED_SKILLS` class attribute body for SkillMatchingEngine."""
    seeds = knowledge_base_skills()
    payload = json.dumps(seeds, ensure_ascii=False, indent=4)
    # indent under the class body (4 spaces) and keep it a single statement.
    payload = payload.replace('\n', '\n    ')
    return (
        f'{SEED_START}\n'
        f'    # Generated from knowledge_base/*.json by scripts/build_single_file.py. Do not hand-edit.\n'
        f'    _SEED_SKILLS: ClassVar[dict[str, list[dict[str, Any]]]] = {payload}\n'
        f'{SEED_END}'
    )


def refresh_seed_block(text: str) -> str:
    """Replace (or insert) the embedded knowledge-base seed inside SkillMatchingEngine."""
    block = build_seed_block()
    if SEED_START in text and SEED_END in text:
        before = text.split(SEED_START, 1)[0]
        after = text.split(SEED_END, 1)[1]
        return before + block + after
    # 未带 sentinel 的旧文件：整段 `_SEED_SKILLS: ClassVar[...] = <literal>` 替换掉。
    pattern = re.compile(
        r'^[ \t]*_SEED_SKILLS: ClassVar\[dict\[str, list\[dict\[str, Any\]\]\]\] = \{[\s\S]*?\n(?=[ \t]*\n|class |[ \t]*@)',
        re.MULTILINE,
    )
    match = pattern.search(text)
    if not match:
        raise RuntimeError('SkillMatchingEngine._SEED_SKILLS anchor not found')
    return text[:match.start()] + block + '\n' + text[match.end():]


def knowledge_base_maps() -> dict[str, dict]:
    """Read the two API-Football lookup tables (whole documents) from knowledge_base/."""
    out: dict[str, dict] = {}
    for name, (key, _const) in MAP_KB_FILES.items():
        path = KB_DIR / name
        if not path.exists():
            raise RuntimeError(f'knowledge base map missing: {path}')
        data = json.loads(path.read_text(encoding='utf-8'))
        payload = data.get(key) if isinstance(data, dict) else None
        if not isinstance(payload, dict) or not payload:
            raise RuntimeError(f'knowledge base map is empty: {path}')
        out[name] = data
    return out


def _python_literal(doc: dict, key: str) -> str:
    """Render a map document as a Python dict literal, one mapping entry per line."""
    lines = ['{']
    for field, value in doc.items():
        label = json.dumps(field, ensure_ascii=False)
        if field == key and isinstance(value, dict):
            lines.append(f'    {label}: {{')
            for name, spec in value.items():
                lines.append(
                    f'        {json.dumps(name, ensure_ascii=False)}: {json.dumps(spec, ensure_ascii=False)},'
                )
            lines.append('    },')
        else:
            lines.append(f'    {label}: {json.dumps(value, ensure_ascii=False)},')
    lines.append('}')
    text = '\n'.join(lines)
    # JSON true/false/null would not be Python literals; refuse instead of shipping a
    # table that silently differs from the repository file.
    if ast.literal_eval(text) != doc:
        raise RuntimeError(f'map payload for {key!r} does not round-trip as a Python literal')
    return text


def build_maps_block() -> str:
    """Emit the EMBEDDED_TEAM_NAME_MAP / EMBEDDED_LEAGUE_MAP block for api_football_fixtures.py."""
    docs = knowledge_base_maps()
    parts = [
        MAPS_START,
        '# Generated from knowledge_base/team_name_map.json + league_map.json by',
        '# scripts/build_single_file.py. Do not hand-edit.',
    ]
    for name, (key, const) in MAP_KB_FILES.items():
        parts.append(f'{const}: dict[str, Any] = {_python_literal(docs[name], key)}')
    parts.append(MAPS_END)
    return '\n'.join(parts)


def refresh_maps_module() -> None:
    """Rewrite the embedded-maps block in api_football_fixtures.py (only when it changed)."""
    text = MAPS_MODULE.read_text(encoding='utf-8')
    if MAPS_START not in text or MAPS_END not in text:
        raise RuntimeError(f'embedded map sentinels missing in {MAPS_MODULE.name}')
    before = text.split(MAPS_START, 1)[0]
    after = text.split(MAPS_END, 1)[1]
    updated = before + build_maps_block() + after
    if updated != text:
        MAPS_MODULE.write_text(updated, encoding='utf-8')


def source_sha256(text: str) -> str:
    """Hash of a module's text (as read with universal newlines), shared with the loader."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def build_id(hashes: dict[str, str]) -> str:
    """One id for the whole embedded set: sha256 over the sorted name=hash lines."""
    joined = '\n'.join(f'{name}={hashes[name]}' for name in sorted(hashes))
    return hashlib.sha256(joined.encode('utf-8')).hexdigest()


def build_block() -> str:
    sources = {name: (ROOT / f'{name}.py').read_text(encoding='utf-8') for name in MODULES}
    hashes = {name: source_sha256(text) for name, text in sources.items()}
    payload = json.dumps(sources, ensure_ascii=False, indent=2)
    hash_payload = json.dumps(hashes, indent=4)
    module_list = ', '.join(repr(name) for name in MODULES)
    return f'''{START}
# Generated by scripts/build_single_file.py. Do not hand-edit this block.
#
# A sibling `<name>.py` next to the app is only used when its text hashes to the
# embedded copy. Anything else (typically a stale file left in the install folder by
# an older release) is ignored in favour of the embedded copy, which is the
# authoritative version of this build. BLADE_PREFER_SIBLING_MODULES=1 flips that for
# local development (edited a module, have not rebuilt yet).
_FLANALYZER_EMBEDDED_BUILD_ID = {build_id(hashes)!r}
_FLANALYZER_EMBEDDED_HASHES = {hash_payload}
_FLANALYZER_EMBEDDED_STATUS = {{}}


def _flanalyzer_install_embedded_runtime_modules():
    """Install embedded runtime modules unless an identical sibling .py is importable."""
    import hashlib as _fl_embed_hashlib
    import importlib.util as _fl_embed_importlib_util
    import os as _fl_embed_os
    import sys as _fl_embed_sys
    import types as _fl_embed_types

    def _fl_embed_file_sha(path):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                return _fl_embed_hashlib.sha256(handle.read().encode('utf-8')).hexdigest()
        except (OSError, UnicodeDecodeError, ValueError):
            return ''

    _prefer_sibling = str(
        _fl_embed_os.environ.get('BLADE_PREFER_SIBLING_MODULES') or ''
    ).strip().lower() in ('1', 'true', 'yes', 'on')
    _status = _FLANALYZER_EMBEDDED_STATUS
    _status.update({{
        'build_id': _FLANALYZER_EMBEDDED_BUILD_ID,
        'total': len(_FLANALYZER_EMBEDDED_HASHES),
        'prefer_sibling': _prefer_sibling,
        'embedded': [], 'sibling_same': [], 'already_loaded': [],
        'mismatched': [],
    }})
    _sources = {payload}
    for _name in ({module_list},):
        _want = _FLANALYZER_EMBEDDED_HASHES.get(_name, '')
        if _name in _fl_embed_sys.modules:
            _loaded_file = str(getattr(_fl_embed_sys.modules[_name], '__file__', '') or '')
            _loaded_sha = _fl_embed_file_sha(_loaded_file) if _fl_embed_os.path.isfile(_loaded_file) else _want
            if _loaded_sha and _loaded_sha != _want:
                _status['mismatched'].append({{
                    'name': _name, 'path': _loaded_file, 'local': _loaded_sha,
                    'embedded': _want, 'used': 'sibling', 'why': 'already_loaded',
                }})
            else:
                _status['already_loaded'].append(_name)
            continue
        _src = _sources.get(_name)
        if not _src:
            continue
        _origin = ''
        try:
            _spec = _fl_embed_importlib_util.find_spec(_name)
            _origin = str(getattr(_spec, 'origin', '') or '') if _spec is not None else ''
        except (ImportError, ValueError, AttributeError):
            _spec = None
        if _spec is not None:
            _local = _fl_embed_file_sha(_origin) if _fl_embed_os.path.isfile(_origin) else ''
            if _local and _local == _want:
                _status['sibling_same'].append(_name)
                continue
            _entry = {{
                'name': _name, 'path': _origin, 'local': _local or 'unreadable',
                'embedded': _want, 'used': 'embedded', 'why': 'content_mismatch',
            }}
            if _prefer_sibling:
                _entry['used'] = 'sibling'
                _status['mismatched'].append(_entry)
                print(
                    f"ℹ️ [内嵌模块] {{_name}}.py 与内置版本不一致（本地 {{_entry['local'][:12]}} / "
                    f"内置 {{_want[:12]}}），BLADE_PREFER_SIBLING_MODULES=1，按开关使用本地文件",
                    flush=True,
                )
                continue
            _status['mismatched'].append(_entry)
            print(
                f"⚠️ [内嵌模块] {{_name}}.py 与内置版本不一致（本地 {{_entry['local'][:12]}} / "
                f"内置 {{_want[:12]}}），已改用内置版本"
                "（开发期要用本地改动请设 BLADE_PREFER_SIBLING_MODULES=1）",
                flush=True,
            )
        _mod = _fl_embed_types.ModuleType(_name)
        _filename = f"<embedded:{{_name}}>"
        _mod.__file__ = _filename
        _mod.__package__ = ''
        _fl_embed_sys.modules[_name] = _mod
        _status['embedded'].append(_name)
        # The embedded payload is generated from trusted repository module files.
        exec(compile(_src, _filename, 'exec'), _mod.__dict__)  # noqa: S102  # nosec B102


_flanalyzer_install_embedded_runtime_modules()
{END}'''


def refresh_app() -> str:
    refresh_maps_module()
    text = APP.read_text(encoding='utf-8')
    block = build_block()
    if START in text and END in text:
        before = text.split(START, 1)[0]
        after = text.split(END, 1)[1]
        text = before + block + after
    else:
        anchor = 'from typing import Any, ClassVar, cast, overload\n'
        if anchor not in text:
            raise RuntimeError('typing import anchor not found')
        text = text.replace(anchor, anchor + '\n' + block + '\n', 1)
    text = refresh_seed_block(text)
    APP.write_text(text, encoding='utf-8')
    return text


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='dist/app_v84_hermes_single.py')
    args = parser.parse_args()
    text = refresh_app()
    out = ROOT / args.output
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding='utf-8')
    print(out)


if __name__ == '__main__':
    main()
