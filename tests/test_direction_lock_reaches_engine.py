"""方向锁必须真的生效：`/方向 胜|平|负` 在任何一条产出路径上都不许失效。

## 改动史（2026-12-10）

研判引擎已整体删除，「锁 → 引擎入参 → 引擎收窄候选池」这一跳随之消失。
本文件原先钉的三件事里，第一件与被删引擎绑定：

1. ~~`/方向 负` + 引擎可用 → `predicted_result == '负'`~~
   —— 引擎没了，`predicted_result` 改由判定块从首选比分反推。
2. **锁的读取契约**（`matrix_direction_lock` 的 `locked` / `direction` /
   `scores` / `source`）—— 仍在，且是十几处下游过滤器的唯一入口。
3. **operator 锁优先级最高**（显式覆盖归因）—— 仍在。

所以本文件保留 2、3 两类断言，第 1 类改为对**存活路径**的断言：
锁读出来是命令方向、锁内比分被过滤到同向、operator 来源可被识别。

端到端的 `/方向` 命令链路（真实 `handle_tg_command` → history → seed）住在
`tests/test_operator_direction_lock.py`，那里不依赖引擎，覆盖完整。
本文件不重复它，只补「锁作为入参被谁消费」这一层。

## 为什么不再有 ast 扫描调用点那条

原先有一条 `test_every_run_critical_matrix_call_site_passes_the_direction_lock`：
扫全仓 `run_critical_matrix(...)` 的实参，确保每个调用点都传 `direction_lock=`。
函数已删除，调用点为 0，那条守卫的断言对象不存在了——留着它只会永远红
（`assert sites` 会因「一个都没扫到」而失败，正是它自己设计的假绿防线触发）。
锁的传递责任现在落在仲裁入参装配上，由 `test_operator_direction_lock.py`
的真链路覆盖。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pipe = importlib.import_module('blade_deepseek_pipeline')
DSA = pipe.DeepSeekAnalyzer


def _lock_payload(direction: str = '负',
                  scores: list[str] | None = None,
                  source: str = 'operator') -> dict[str, Any]:
    return {'direction_lock': {
        'locked': True,
        'direction': direction,
        'scores': list(scores if scores is not None else ['0-1', '0-2']),
        'source': source,
    }}


# --------------------------------------------------------------------------- #
# 1. 读取契约：锁读回来必须就是命令方向
# --------------------------------------------------------------------------- #
def test_lock_reads_back_as_the_command_direction() -> None:
    """三个方向都要原样读出，且 `locked=True`、来源是 operator。

    这是十几处下游过滤器（`filter_scores_to_direction_lock`、
    `lock_probability_cluster` 与各处 `.get('direction')`）唯一的读取契约：
    少了 `locked` 键，每一处都当成「无锁」放行，锁就等于不存在。
    """
    for direction in ('胜', '平', '负'):
        read = DSA.matrix_direction_lock(_lock_payload(direction))
        assert read['locked'] is True, read
        assert read['available'] is True, read
        assert read['direction'] == direction, read
        assert read['source'] == 'operator', read


def test_lock_scores_are_filtered_to_the_locked_direction() -> None:
    """锁内比分只保留同向的那些；别的方向一个都不许留下。"""
    read = DSA.matrix_direction_lock(_lock_payload('负', ['0-1', '2-1', '0-2', '1-0']))
    assert read['scores'] == ['0-1', '0-2'], read
    for score in read['scores']:
        assert pipe._score_wdl(score) == '负', score


def test_lock_with_a_non_wdl_direction_is_refused_not_guessed() -> None:
    """方向不是 胜/平/负 时如实拒绝，不猜一个方向出来。"""
    read = DSA.matrix_direction_lock(_lock_payload('home'))
    assert read['locked'] is False, read
    assert read['direction'] == '', read
    assert str(read.get('reason') or '').startswith('direction_not_wdl'), read


def test_no_lock_in_the_payload_reports_a_reason_code() -> None:
    """载荷里没有锁时说清是「本来就没有」，而不是静默返回空。"""
    read = DSA.matrix_direction_lock({})
    assert read['locked'] is False, read
    assert read['reason'] == 'no_lock_in_payload', read


def test_unlocked_flag_is_not_treated_as_a_lock() -> None:
    """`locked=False` 的载荷不算锁——下游必须据此放行，不是按方向收窄。"""
    read = DSA.matrix_direction_lock(
        {'direction_lock': {'locked': False, 'direction': '负', 'scores': ['0-1']}}
    )
    assert read['locked'] is False, read
    assert read['direction'] == '', read


# --------------------------------------------------------------------------- #
# 2. operator 锁优先：显式覆盖压过其它来源
# --------------------------------------------------------------------------- #
def test_operator_source_is_distinguishable_from_other_sources() -> None:
    """只有 `source == 'operator'` 才允许压过归因方向，所以来源必须读得出来。"""
    operator = DSA.matrix_direction_lock(_lock_payload('平', source='operator'))
    seeded = DSA.matrix_direction_lock(_lock_payload('平', source='seeded'))
    assert operator['source'] == 'operator', operator
    assert seeded['source'] == 'seeded', seeded
    # 来源不同，方向本身都要原样读出——判断优先级是调用方的事。
    assert operator['direction'] == seeded['direction'] == '平'


def test_source_defaults_when_the_payload_omits_it() -> None:
    """载荷没写来源时给一个固定默认值，不让 `source` 变成空串。"""
    payload = {'direction_lock': {'locked': True, 'direction': '胜',
                                  'scores': ['2-1']}}
    read = DSA.matrix_direction_lock(payload)
    assert read['source'] == 'payload', read


# --------------------------------------------------------------------------- #
# 3. 判定块：方向由首选比分推出，锁只作参考（不得改写结论）
# --------------------------------------------------------------------------- #
def test_judgement_direction_follows_the_primary_score_not_the_lock() -> None:
    """识别写「平」、锁说「负」、首选是 0-0：方向仍是「平」，锁只作参考。"""
    judgement = pipe.build_final_judgement(
        {
            'final_first_score': '0-0',
            'final_direction': '平',
            'api_football_market': {
                'match_winner': {'Home': 2.40, 'Draw': 2.10, 'Away': 3.50},
                'total_goals': {'0球': 8.00, '2球': 3.20},
            },
        },
        2.5,
        lock_direction='负',
    )
    assert judgement['direction'] == '平', judgement
    assert judgement['source']['direction'] == 'api_football', judgement
    note = str(judgement.get('lock_note') or '')
    assert '方向锁' in note and '仅作参考' in note, judgement
    assert '以比分预判为准' not in note
    assert '由首选比分反推' not in '\n'.join(judgement['lines'])


def test_judgement_without_a_primary_score_has_no_direction() -> None:
    """没有识别方向时不拿锁顶替，也不从比分读出。"""
    judgement = pipe.build_final_judgement(
        {'final_first_score': '0-0'}, 2.5, lock_direction='负',
    )
    assert judgement['direction'] == '', judgement
    assert judgement['direction_basis'] == 'missing', judgement
    assert 'direction' in judgement['missing'], judgement
    assert '由首选比分反推' not in '\n'.join(judgement['lines'])
