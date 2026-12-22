"""报告措辞与模型/落盘文件名一致性（小项，但都是实机日志能对上的）。

三条：

  1. 学习报告里那一行的口径词必须是 `市均前15池命中率`——「前15」是**候选池**，
     不是 15 个进球数或 15 个方向；少了「池」字会被读成另一种口径。
     同一个词全仓只许有一处（第二处漏改就是措辞漂移）。
  2. `daily_result_learning_report` 的 docstring 说的落盘文件名必须与代码真实
     写的文件一致：`blade_ml_engine.save_bundle` 写的是
     `models/blade_ml_bundle.pkl`，docstring 里曾写 `models/poisson_regression.pkl`。
  3. 矩阵抬头的队名只能有一个事实来源：`[矩阵抬头]` 说「队名未形成」时，
     同一份报告里任何一段都不得打出完整队名；反过来能切出队名时，
     一处「队名未形成」都不许留。
"""
from __future__ import annotations

import contextlib
import importlib
import io
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer

OLD_LABEL = '市均前15' + '命中率'
NEW_LABEL = '市均前15池命中率'


# --------------------------------------------------------------------------- #
# 1. 措辞：市均前15池命中率
# --------------------------------------------------------------------------- #
def test_learning_report_uses_the_pool_wording() -> None:
    """学习报告不再写候选池命中率。旧的「前15命中率」措辞也不能回来。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def daily_result_learning_report')
    end = source.index('\ndef daily_noon_analysis_report')
    body = source[start:end]
    assert NEW_LABEL not in body
    assert '市热全列命中率' not in body
    assert '候选一命中率' not in body
    # 「前15」后面紧跟「命中率」就是把池子读成了别的口径。
    offenders = re.findall(r'市均前15(?!池)命中率', source)
    assert not offenders, f'仍有旧措辞 {OLD_LABEL}：{len(offenders)} 处'

def test_old_wording_has_no_second_site_in_the_repo() -> None:
    """全仓（产品文件 + 脚本 + 文档 + 测试）只允许「前15池」这一种写法。"""
    hits = []
    for path in ROOT.rglob('*'):
        if not path.is_file() or path.suffix not in ('.py', '.md', '.ps1', '.js', '.json'):
            continue
        if any(part in {'.git', 'node_modules', 'dist', '__pycache__', '.ruff_cache'}
               for part in path.parts):
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except (UnicodeDecodeError, OSError):
            continue
        if OLD_LABEL in text:
            hits.append(str(path.relative_to(ROOT)))
    assert not hits, f'旧措辞 {OLD_LABEL} 仍出现在：{hits}'


# --------------------------------------------------------------------------- #
# 2. docstring 里的落盘文件名
# --------------------------------------------------------------------------- #
def test_learning_report_docstring_names_the_real_bundle_file() -> None:
    """docstring 说的文件必须是代码真正写的那个。"""
    import blade_ml_engine as ml

    real = Path(ml._bundle_path()).name            # 真实落盘文件名
    app = importlib.import_module('app_v84_hermes')
    doc = str(app.daily_result_learning_report.__doc__ or '')
    assert real in doc, f'docstring 没写真实文件名 {real}'
    assert 'poisson_regression.pkl' not in doc, (
        'docstring 仍写着不存在的 models/poisson_regression.pkl'
    )


# --------------------------------------------------------------------------- #
# 3. 队名只有一个事实来源
# --------------------------------------------------------------------------- #
def _pack() -> dict:
    return {
        'available': True,
        'rows': [
            {'score': opt, 'theory': 0.03, 'market': 0.031 + i * 0.0001,
             'market_odds_raw': 30.0 + i, 'jc_odds_raw': 25.0 + i,
             'jc_odds_pct': 0.031, 'market_source': 'okooo_cs'}
            for i, opt in enumerate(pipe.JCZQ_ODDS_ORDER)
        ],
    }


def _render(title: str, **kwargs) -> tuple[str, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        lines = DSA.build_deepseek_only_tg_sections(
            title_line=title,
            kickoff='2026-12-06 21:30',
            match_no='周日017',
            ds_payload={'match': title, 'theo_mkt_31_pack': _pack()},
            deepseek_section_lines=['🧠【数据分析研判报告】', '  正文'],
            **kwargs,
        )
    return '\n'.join(lines), buf.getvalue()


@pytest.mark.parametrize('title', [
    '[竞彩-周日017] 埃沃斯堡VS斯图加特',        # 无空格的 VS（实机 cn_name 的真实形状）
    '[竞彩-周日017] 埃沃斯堡 vs 斯图加特',
    '[竞彩-周日017] 埃沃斯堡 对 斯图加特',
])
def test_title_and_body_never_disagree_about_team_names(title: str) -> None:
    """能切出队名时，报告里一处「队名未形成」都不许有。

    反证（修前读数）：`VS` 无空格那一条抬头打出完整队名，正文里却出现
    6 次「队名未形成（缺主队与客队名）」，并打印「[矩阵抬头] 主客队名均缺失」。
    """
    text, log = _render(title)
    assert '埃沃斯堡 对 斯图加特' in text, text[:400]
    assert '队名未形成' not in text, text[:400]
    assert '队名未形成' not in log, log[:400]


def test_untokenizable_match_text_says_missing_everywhere() -> None:
    """切不出队名时，抬头与正文必须**都**写缺件，不许一处有队名。"""
    text, _log = _render('[竞彩-周日017] 单队名')
    assert '队名未形成（缺主队与客队名）' in text
    # 没有第二处凭空出现的完整队名。
    assert '对 未形成' not in text


@pytest.mark.parametrize('title', [
    '[竞彩-周日017] 埃沃斯堡-斯图加特',   # 破折号：不是受支持的分隔符
    '[竞彩-周日017] 埃沃斯堡/斯图加特',
])
def test_unsupported_separator_also_says_missing_on_both_sides(title: str) -> None:
    """分隔符认不出时，抬头也必须写「vs 未形成（缺队名）」，与矩阵抬头同时缺。

    反证（修前读数）：这两个输入下抬头写成
    `[周日017] 埃沃斯堡-斯图加特 vs 未形成（缺队名）`——把整串当成了「主队名」，
    而 6 段矩阵同时写「队名未形成（缺主队与客队名）」，一处有、一处没有。
    """
    text, _log = _render(title)
    assert '队名未形成（缺主队与客队名）' in text
    first = text.splitlines()[0]
    # 抬头按既有契约写 `未形成（缺队名）`（两边都缺时不印 `vs`）。
    assert '未形成（缺队名）' in first, first
    # 抬头里不许把整串当队名印出来。
    assert '埃沃斯堡-斯图加特' not in first, first
    assert '埃沃斯堡/斯图加特' not in first, first


def test_split_helper_handles_the_real_cn_name_shapes() -> None:
    """队名切分必须认实机 `cn_name` 的写法。"""
    assert DSA._team_pair_from_match_text('[竞彩-周日017] 埃沃斯堡VS斯图加特') == (
        '埃沃斯堡', '斯图加特')
    assert DSA._team_pair_from_match_text('[竞彩-周日017] 埃沃斯堡vs斯图加特') == (
        '埃沃斯堡', '斯图加特')
    assert DSA._team_pair_from_match_text('[竞彩-周日017] 埃沃斯堡 对 斯图加特') == (
        '埃沃斯堡', '斯图加特')
    # 切不出来仍然如实给空（不猜）。
    assert DSA._team_pair_from_match_text('单队名') == ('', '')
