"""对照表升级：r10 的 145 队旧表必须在 r11 安装时**真的被升级**。

缺陷现场（用户 2026-12-05，PR #61 合并后实测）：`seed_map_files()` 旧语义是
「文件已存在且能解析出非空表 → 一个字节都不动」。r10 装过的用户机上已经有
145 队旧表，于是 r11 装上去以后：

    seed says: ['league_map.json(已补种)']      ← team_name_map 不在结果里
    loaded teams after upgrade install: 145
    map_status: 145 file                        ← 用的是文件，不是内嵌的 499

后果是 PR #61 的全部修复（扩表、`全北现代→Jeonbuk Motors`、短名解析）
**对升级上来的用户一条都不生效**，只有全新安装才有效。用 r10 那份表回放用户
日志七场，其中 6 场仍然匹配不上。

修法（`api_football_fixtures.seed_map_files`）：合并而非跳过——
结果 = 内嵌表 ∪ 文件表，**同名键以内嵌为准**（内嵌每条英文名都用真实
`/teams?league=&season=` 返回值核对过，见
`tests/fixtures/api_football_teams_snapshot.json`；旧表的
`全北现代 → Jeonbuk Hyundai Motors` 必须被 `Jeonbuk Motors` 覆盖），
文件独有键（用户自己加的队）原样保留；合并结果与磁盘完全一致时不写盘。

每条守卫都做过先红后绿的验证（红色读数是旧实现下的实际输出，见
`internal/2026-12-05-team-map-upgrade.md`）。
"""
from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

af = importlib.import_module('api_football_fixtures')

#: r10 那版写进用户文件的错误英文名（API 实际返回 `Jeonbuk Motors`）。
LEGACY_WRONG = {'全北现代': ['Jeonbuk Hyundai Motors']}

#: 用户日志七场：(中文主队, 中文客队, fixture_id, API 主队名, API 客队名)。
#: fixture_id / 英文名都取自真实的 `/fixtures/headtohead` 调用。
SEVEN = (
    ('广岛三箭', '神户胜利', 1504794, 'Sanfrecce Hiroshima', 'Vissel Kobe'),
    ('全北现代', '仁川联', 1507049, 'Jeonbuk Motors', 'Incheon United'),
    ('悉尼FC', '墨尔本胜利', 1630344, 'Sydney', 'Melbourne Victory'),
    ('巴黎FC', '勒芒', 603048, 'Paris FC', 'Le Mans'),
    ('斯特拉斯', '洛里昂', 1387971, 'Strasbourg', 'Lorient'),
    ('阿尔克马', '埃因霍温', 1599182, 'AZ Alkmaar', 'PSV Eindhoven'),
    ('海伦芬', '坎布尔', 872421, 'Heerenveen', 'Cambuur'),
)

#: 北京时间 2026-05-06 14:00 = UTC 2026-05-06T06:00:00+00:00。
KICKOFF_CN = '2026-05-06 14:00'
KICKOFF_TS = 1778047200


def _legacy_doc(count: int = 145) -> dict:
    """造一份 r10 形态的旧表：内嵌表的前 `count` 条 + 那条错误英文名。"""
    embedded = af.EMBEDDED_TEAM_NAME_MAP['teams']
    teams = dict(list(embedded.items())[:count])
    teams.update(LEGACY_WRONG)
    return {
        'schema_version': 1,
        'kind': 'team_name_map',
        'note': 'r10 的旧说明（用户文件里的 note）',
        'teams': teams,
    }


@pytest.fixture()
def kb(tmp_path: Path) -> Path:
    path = tmp_path / 'knowledge_base'
    path.mkdir()
    (path / 'league_map.json').write_text(
        json.dumps({'schema_version': 1, 'kind': 'league_map',
                    'note': 'old', 'leagues': {}}, ensure_ascii=False),
        encoding='utf-8',
    )
    return path


def _write(kb: Path, doc: dict) -> Path:
    path = kb / 'team_name_map.json'
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    return path


def _fixtures(fid, home_en, away_en) -> list[dict]:
    return [{
        'fixture': {'id': fid, 'date': '2026-05-06T06:00:00+00:00', 'timestamp': KICKOFF_TS},
        'league': {'id': 98, 'name': 'J1 League', 'season': 2026},
        'teams': {'home': {'id': 1, 'name': home_en}, 'away': {'id': 2, 'name': away_en}},
    }]


def _replay(table: dict) -> list[bool]:
    out = []
    for home, away, fid, home_en, away_en in SEVEN:
        rec = {'match': f'{home} vs {away}', 'home_team': home, 'away_team': away,
               'time': KICKOFF_CN}
        result = af.match_fixture(rec, _fixtures(fid, home_en, away_en), team_map=table)
        out.append(bool(result.get('matched')))
    return out


# --------------------------------------------------------------------------- #
# 1. 升级：145 队旧表 → 内嵌 499 队，且错误的英文名被改写
# --------------------------------------------------------------------------- #
def test_a_legacy_145_team_file_fails_the_replay_before_the_upgrade(kb: Path) -> None:
    """反证：这份 145 队旧表本身就是坏的——七场**一场都匹配不上**。

    这条保证下面几条守卫不是在「表格本来就没问题」的假现场里绿的。

    预期 0/7 而不是 1/7：这份旧表取内嵌表的前 145 条（字典序），恰好连
    `阿尔克马` 都不在里面；协调者那份 r10 表里 `阿尔克马` 在、所以是 1/7。
    两份都证明同一件事——旧表覆盖率不够，必须升级。
    """
    _write(kb, _legacy_doc())
    table = af.load_team_name_map(kb / 'team_name_map.json')
    assert len(table) == 145
    hits = _replay(table)
    assert hits == [False] * 7, hits
    assert table['全北现代'] == ['Jeonbuk Hyundai Motors'], '旧表里那条错误英文名'


def test_seed_upgrades_an_existing_smaller_map(kb: Path) -> None:
    """`seed_map_files()` 之后重新加载必须 ≥ 499 队，且 `全北现代` 用正确英文名。

    改坏这里会红：把 `seed_map_files` 改回「文件能解析就 continue」——重新加载
    仍是 145 队，`全北现代` 仍是 `Jeonbuk Hyundai Motors`。
    """
    _write(kb, _legacy_doc())
    results = af.seed_map_files(kb)
    assert any('team_name_map.json(已升级:' in item for item in results), results

    table = af.load_team_name_map(kb / 'team_name_map.json')
    assert len(table) >= 499, len(table)
    assert table['全北现代'] == ['Jeonbuk Motors'], table['全北现代']
    # 内嵌表里的每一条都在（不能漏、不能改值）。
    for cn, aliases in af.EMBEDDED_TEAM_NAME_MAP['teams'].items():
        assert table[cn] == aliases, cn


def test_upgrade_result_line_reports_the_real_counts(kb: Path) -> None:
    """返回的说明里必须有新增/修正条数，且数字与真实变化一致（不写死）。"""
    doc = _legacy_doc()
    _write(kb, doc)
    embedded = af.EMBEDDED_TEAM_NAME_MAP['teams']
    expected_added = sum(1 for cn in embedded if cn not in doc['teams'])
    expected_corrected = sum(
        1 for cn, aliases in embedded.items()
        if cn in doc['teams'] and doc['teams'][cn] != aliases
    )
    line = next(item for item in af.seed_map_files(kb) if item.startswith('team_name_map.json'))
    assert line == f'team_name_map.json(已升级:+{expected_added}队/修正{expected_corrected}条)', line
    assert expected_added > 0 and expected_corrected == 1


# --------------------------------------------------------------------------- #
# 2. 用户自己加的队必须留着
# --------------------------------------------------------------------------- #
def test_seed_keeps_user_only_teams(kb: Path) -> None:
    """旧表里塞一条内嵌没有的队 → 升级后仍在，且总条数 = 内嵌条数 + 1。

    改坏这里会红：把合并写成「用内嵌整份覆盖」——用户自己加的 `测试队` 会消失。
    """
    doc = _legacy_doc()
    doc['teams']['测试队'] = ['Test FC']
    _write(kb, doc)
    af.seed_map_files(kb)

    table = af.load_team_name_map(kb / 'team_name_map.json')
    assert table.get('测试队') == ['Test FC'], '用户自己加的队被删了'
    assert len(table) == len(af.EMBEDDED_TEAM_NAME_MAP['teams']) + 1, len(table)


def test_seed_keeps_unknown_top_level_fields(kb: Path) -> None:
    """用户加的其它顶层字段也留着；note 用内嵌的（它说明文件来源）。"""
    doc = _legacy_doc()
    doc['my_custom_field'] = {'hello': 'world'}
    _write(kb, doc)
    af.seed_map_files(kb)
    saved = json.loads((kb / 'team_name_map.json').read_text(encoding='utf-8'))
    assert saved['my_custom_field'] == {'hello': 'world'}
    assert saved['note'] == af.EMBEDDED_TEAM_NAME_MAP['note']


# --------------------------------------------------------------------------- #
# 3. 已经是最新的文件：一个字节都不动
# --------------------------------------------------------------------------- #
def test_seed_does_not_touch_an_already_current_file(kb: Path) -> None:
    """文件已等于内嵌表 → 返回列表里不含该文件，且 mtime / 字节都不变。

    改坏这里会红：去掉「合并结果与磁盘一致就 continue」——每次安装都会重写文件、
    mtime 变化，用户的 diff 也会被无谓改动。
    """
    path = kb / 'team_name_map.json'
    path.write_text(af.format_map_document(af.EMBEDDED_TEAM_NAME_MAP, 'teams'),
                    encoding='utf-8')
    before = (path.stat().st_mtime_ns, path.read_bytes())

    results = af.seed_map_files(kb)
    assert not any('team_name_map' in item for item in results), results
    assert (path.stat().st_mtime_ns, path.read_bytes()) == before


def test_seed_is_idempotent_after_an_upgrade(kb: Path) -> None:
    """升级一次之后再跑必须无事可做（第二次返回空/不含该文件）。"""
    _write(kb, _legacy_doc())
    assert any('team_name_map' in item for item in af.seed_map_files(kb))
    assert not any('team_name_map' in item for item in af.seed_map_files(kb))


# --------------------------------------------------------------------------- #
# 4. 联赛表同样处理
# --------------------------------------------------------------------------- #
def test_league_map_is_upgraded_too(kb: Path) -> None:
    """联赛表旧文件（缺项）也会被合并升级，条数到内嵌的 61。"""
    (kb / 'league_map.json').write_text(
        json.dumps({'schema_version': 1, 'note': 'old',
                    'leagues': {'英超': {'id': 39, 'season': 2026}}}, ensure_ascii=False),
        encoding='utf-8',
    )
    results = af.seed_map_files(kb)
    assert any('league_map.json(已升级:' in item for item in results), results
    leagues = af.load_league_map(kb / 'league_map.json')
    assert len(leagues) == len(af.EMBEDDED_LEAGUE_MAP['leagues']), len(leagues)
    assert leagues['英超'] == {'id': 39, 'season': 2026}


# --------------------------------------------------------------------------- #
# 5. 端到端：用「升级后」的目录跑七场
# --------------------------------------------------------------------------- #
def test_replay_seven_logged_matches_after_a_real_upgrade(kb: Path) -> None:
    """真实升级流程（写 145 队旧文件 → `seed_map_files` → 重新加载）后 7/7。

    改坏这里会红：任何一条让旧表「不被升级」的实现改动都会让其中 6 场退回
    `team_not_in_map` / `team_mismatch`。
    """
    _write(kb, _legacy_doc())
    af.seed_map_files(kb)
    table = af.load_team_name_map(kb / 'team_name_map.json')
    hits = _replay(table)
    assert hits == [True] * 7, hits

    # `map_status` 仍报 file：用户在文件里确实能看到 499 队，这是对的。
    status = af.map_status(kb / 'team_name_map.json', kb / 'league_map.json')
    assert status['team_source'] == 'file', status
    assert status['teams'] >= 499, status
