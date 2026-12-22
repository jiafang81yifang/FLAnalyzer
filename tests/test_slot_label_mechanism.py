"""槽位拼装、优先级、降权分档与双层输出。

缺亚盘不分桶、不挂 proxy_bucket。核心胜平负或波胆缺失不生成方向锁。
P3 禁止把闷胜锁为首选。P4 解除单边穿盘锁。P5 做交集排序。
penalty >= 0.50 禁止主推。市短压阻不另造阈值。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

tags = importlib.import_module('handicap_bucket_tags')
risk = importlib.import_module('risk_control')
app = importlib.import_module('app_v84_hermes')
guard = importlib.import_module('tests.tg_text_guard')
FAKE_KEY = 'feedface' + '0' * 8 + '1' * 8 + 'cafebabe'

EXAMPLE_GOALS = {
    0: 15.0, 1: 8.5, 2: 4.6, 3: 4.33, 4: 4.33, 5: 6.0, 6: 5.0,
}
EXAMPLE_CS = {
    '1-0': 8.50,
    '2-1': 7.20,
    '1-1': 7.80,
    '2-2': 9.40,
    '1-2': 10.00,
    '0-1': 11.00,
    '3-2': 13.00,
    '0-0': 12.50,
    '2-0': 14.00,
}


def _example(**extra):
    payload = dict(
        handicap=-0.25,
        fav_side_odds=(2.01, 1.86),
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.74,
        goal_odds=dict(EXAMPLE_GOALS),
        cs_odds=dict(EXAMPLE_CS),
        has_7_plus_market=False,
    )
    payload.update(extra)
    return tags.build_full_label(**payload)


def test_user_example_with_cs_builds_slots_and_observe_tier() -> None:
    result = _example()
    assert result.bucket == 'T1'
    assert result.fav_side == 'home'
    assert result.direction_lock is True
    assert '高水承压' in result.s1
    assert '极端大球' in result.s2
    assert result.s3 in {'零封主导', '带球对攻/常规双核'}
    assert result.confidence_penalty == 0.45
    assert result.action_tier == 'observe_verify'
    assert result.forbid_primary is False
    assert result.writes_first_score is False
    assert 'unlock_unilateral_cover' in result.tags
    assert 'conflict_ou35_under_vs_ou25_over' in result.tags
    assert result.core_scores[0] != '1-0'
    assert 'proxy_bucket' not in result.tags
    assert result.snapshot_hash
    assert len(result.snapshot_hash) == 64


def test_missing_ah_does_not_proxy_or_lock_direction() -> None:
    result = tags.build_full_label(
        handicap=None,
        odds_1x2=(2.25, 3.70, 2.62),
        cs_odds=dict(EXAMPLE_CS),
        ou_25_over=1.39,
        goal_odds=dict(EXAMPLE_GOALS),
        has_7_plus_market=False,
    )
    assert result.bucket_valid is False
    assert result.direction_lock is False
    assert result.core_scores == []
    assert '接口亚盘未取到' in result.label_text_cn
    assert 'proxy_bucket' not in result.tags
    source = (ROOT / 'handicap_bucket_tags.py').read_text(encoding='utf-8')
    assert 'tags.append("proxy_bucket")' not in source
    assert "tags.append('proxy_bucket')" not in source
    assert 'gap < 0.35' not in source


def test_missing_core_1x2_or_cs_forbids_direction_lock() -> None:
    no_wdl = tags.build_full_label(
        handicap=-0.25,
        odds_1x2=None,
        cs_odds=dict(EXAMPLE_CS),
    )
    no_cs = tags.build_full_label(
        handicap=-0.25,
        odds_1x2=(2.25, 3.70, 2.62),
        cs_odds=None,
    )
    for result in (no_wdl, no_cs):
        assert result.direction_lock is False
        assert result.action_tier == 'hold_missing'
        assert result.forbid_primary is True
        assert result.core_scores == []
        assert '禁止方向锁' in result.label_text_cn


def test_p3_conflict_does_not_lock_mute_win_first() -> None:
    cs = dict(EXAMPLE_CS)
    cs['1-0'] = 5.10
    result = tags.build_full_label(
        handicap=-0.50,
        fav_side_odds=(1.80, 2.05),
        odds_1x2=(1.90, 3.50, 4.00),
        ou_25_over=1.40,
        ou_35_under=1.70,
        goal_odds={0: 12.0, 1: 6.0, 2: 4.0, 3: 5.0, 4: 7.0, 5: 9.0, 6: 11.0},
        cs_odds=cs,
        has_7_plus_market=True,
    )
    assert result.bucket == 'T2'
    assert 'conflict_ou35_under_vs_ou25_over' in result.tags
    assert result.core_scores[0] != '1-0'


def test_p4_unlocks_unilateral_cover_and_raises_hedge() -> None:
    result = _example()
    assert 'unlock_unilateral_cover' in result.tags
    assert 'raise_mirror_hedge' in result.tags
    assert 'raise_high_draw' in result.tags
    assert '1-2' in result.hedge_scores
    assert '0-1' in result.hedge_scores


def test_p5_intersection_sort_prefers_edge_valley_then_cs() -> None:
    result = _example()
    # 盘口桶一结算边是平局；谷值是三球、四球。2-2 同时落在结算边与四球谷。
    assert result.core_scores[0] == '2-2'


def test_penalty_hold_forbids_primary_score() -> None:
    result = tags.build_full_label(
        handicap=-0.25,
        fav_side_odds=(2.10, 1.80),
        odds_1x2=(2.25, 3.70, 2.62),
        ou_25_over=1.39,
        ou_35_under=1.70,
        goal_odds={0: 15.0, 1: 8.5, 2: 4.6, 3: 4.0, 4: 5.0, 5: 6.0, 6: 5.0},
        cs_odds=dict(EXAMPLE_CS),
        has_7_plus_market=False,
        fetch_error_10054=True,
    )
    # 高水 0.10 + 冲突 0.15 + 尾倒挂 0.15 + 缺七球 0.05 + 10054 0.10 = 0.55
    assert result.confidence_penalty >= 0.50
    assert result.action_tier == 'hold_missing'
    assert result.forbid_primary is True


def test_tg_slot_label_is_chinese_two_decimals() -> None:
    result = _example()
    text = '\n'.join(tags.format_bucket_tg_lines(tags.full_label_as_dict(result)))
    assert '盘口桶一' in text
    assert '主让' in text
    assert '高水承压' in text
    assert '0.45' in text
    assert 'pen=' not in text
    assert 'T1' not in text
    assert 'proxy_bucket' not in text
    assert guard.latin_tokens(text) == []


def test_no_invented_short_pressure_threshold() -> None:
    source = (ROOT / 'handicap_bucket_tags.py').read_text(encoding='utf-8')
    assert '市短压阻' not in source or '不另造刻度' in source
    assert 'SHORT_PRESSURE' not in source
    assert 'JC_DIFF_THRESHOLD' not in source


def _rows():
    rows = []
    for score, market, jc in (
        ('2-1', 8.0, 8.4),
        ('1-1', 7.5, 7.8),
        ('1-0', 7.2, 7.6),
        ('2-2', 12.0, 11.5),
        ('0-0', 11.0, 10.5),
        ('0-1', 9.0, 9.2),
        ('1-2', 8.8, 9.1),
    ):
        rows.append({
            'score': score,
            'market_odds': market,
            'jc_odds': jc,
            'in_hot': False,
            'in_short': True,
            'level': False,
        })
    return rows


def test_hold_penalty_clears_primary_after_trap_gate() -> None:
    judged = risk.judge_rows(
        _rows(),
        match_id='slot-hold',
        model_probs={'W': 0.55, 'D': 0.25, 'L': 0.20},
        lam_home=1.4,
        lam_away=1.1,
        gate_inputs={
            'api_football_market': {
                'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
                'asian_handicap': -0.25,
                'asian_handicap_odds': {'home': 2.10, 'away': 1.80},
                'ou_line': 2.5,
                'ou_over': 1.39,
                'ou_under': 2.90,
                'ou_25_over': 1.39,
                'ou_35_under': 1.70,
                'total_goals': {
                    '0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.0,
                    '4球': 5.0, '5球': 6.0, '6球': 5.0,
                },
                'correct_score': dict(EXAMPLE_CS),
                'fetch_error_10054': True,
            },
        },
    )
    pack = judged['handicap_bucket_tags']
    assert pack['confidence_penalty'] >= 0.50
    assert pack['action_tier'] == 'hold_missing'
    if judged['regime'] not in {'拒判观望', '高波动需校准'}:
        assert judged['primary_score'] == ''
        assert judged['status'] == 'hold_missing_penalty'


def test_trap_gate_still_owns_execution_when_penalty_observes() -> None:
    judged = risk.judge_rows(
        _rows(),
        match_id='slot-refuse',
        model_probs={'W': 0.62, 'D': 0.22, 'L': 0.16},
        lam_home=1.6,
        lam_away=0.9,
        gate_inputs={
            'snapshot_time': '2026-12-21T12:00:00+00:00',
            'kickoff': '2026-12-20T12:00:00+00:00',
            'api_football_market': {
                'match_winner': {'Home': 2.25, 'Draw': 3.70, 'Away': 2.62},
                'asian_handicap': -0.25,
                'asian_handicap_odds': {'home': 2.01, 'away': 1.86},
                'ou_line': 2.5,
                'ou_over': 1.39,
                'ou_under': 2.90,
                'ou_25_over': 1.39,
                'ou_35_under': 1.74,
                'total_goals': {
                    '0球': 15.0, '1球': 8.5, '2球': 4.6, '3球': 4.33,
                    '4球': 4.33, '5球': 6.0, '6球': 5.0,
                },
                'correct_score': dict(EXAMPLE_CS),
            },
        },
    )
    assert judged['regime'] == '拒判观望'
    assert judged['primary_score'] == ''
    assert judged['status'] == 'blocked_trap_gate'


def test_jitter_10054_retries_then_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_SYSTEMIC_STREAK', 0)
    monkeypatch.setattr(app, '_API_FOOTBALL_RETRY_SLEEP_ENABLED', False)
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    calls = {'n': 0}
    payload = {
        'response': [{
            'bookmakers': [{
                'id': 4,
                'name': 'Pinnacle',
                'bets': [{
                    'id': 1,
                    'name': 'Match Winner',
                    'values': [
                        {'value': 'Home', 'odd': '2.10'},
                        {'value': 'Draw', 'odd': '3.20'},
                        {'value': 'Away', 'odd': '3.40'},
                    ],
                }],
            }],
        }],
    }

    class _Resp:
        status_code = 200
        headers = {}

        def json(self):
            return payload

    def _fetch(*args, **kwargs):
        calls['n'] += 1
        if calls['n'] == 1:
            err = ConnectionResetError(10054, 'reset')
            err.winerror = 10054
            raise err
        return _Resp()

    out = app.fetch_api_football_odds('slot-10054', fetch=_fetch)
    assert out['available'] is True
    assert calls['n'] == 2
    assert out.get('fetch_error_10054') is False


def test_systemic_429_jitters_then_stops_storm(monkeypatch) -> None:
    monkeypatch.setattr(app, 'API_FOOTBALL_KEY', FAKE_KEY)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_CACHE', {})
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    monkeypatch.setattr(app, '_API_FOOTBALL_SYSTEMIC_STREAK', 0)
    monkeypatch.setattr(app, '_API_FOOTBALL_RETRY_SLEEP_ENABLED', False)
    monkeypatch.setattr(app, '_API_FOOTBALL_QUOTA_STATE', {})
    calls = {'n': 0}

    class _Resp:
        status_code = 429
        headers = {}

        def json(self):
            return {}

    def _fetch(*args, **kwargs):
        calls['n'] += 1
        return _Resp()

    out = app.fetch_api_football_odds('slot-429', fetch=_fetch)
    assert out['available'] is False
    assert out['reason'] == 'quota_exhausted'
    assert out['systemic_failure'] is True
    assert out['source_not_collected'] is True
    assert calls['n'] == 3
    monkeypatch.setattr(app, '_API_FOOTBALL_SYSTEMIC_STREAK', 2)
    monkeypatch.setattr(app, '_API_FOOTBALL_ODDS_FAILED', set())
    calls['n'] = 0
    again = app.fetch_api_football_odds('slot-429-cluster', fetch=_fetch)
    assert again['systemic_failure'] is True
    assert again['fetch_error_10054'] is True
    assert calls['n'] == 1
