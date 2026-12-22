"""2026-12-14 赛果学习报告决策。九条行为各有一条守卫。"""
from __future__ import annotations

import contextlib
import importlib
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_boot = io.StringIO()
with contextlib.redirect_stdout(_boot), contextlib.redirect_stderr(_boot):
    pipe = importlib.import_module('blade_deepseek_pipeline')
    ml = importlib.import_module('blade_ml_engine')

DSA = pipe.DeepSeekAnalyzer


def _pack() -> dict:
    market = {'0-0': 18.05, '1-1': 8.05, '1-0': 14.55}
    jc = {'0-0': 13.05, '1-1': 9.05, '1-0': 10.00}
    return DSA.build_theo_mkt_31_pack(
        [], jc_score_odds=jc, extra_market_odds=market,
        lam_home=1.45, lam_away=1.10,
    )


def test_negative_spread_never_says_market_is_higher() -> None:
    """价差 = 市均 − 竞彩。差为负时不写「市均高于竞彩」。本场归属只留分组的一个标签。"""
    pack = _pack()
    hot = DSA.attribute_actual_score(pack, '1-1')
    assert hot['diff'] < 0, hot
    assert '市均高于竞彩' not in hot['verdict_text'], hot['verdict_text']
    assert '市场隐含概率更高' in hot['verdict_text'], hot['verdict_text']
    assert '低于竞彩' not in hot['verdict_text']
    assert '出自市热' in hot['verdict_text'], hot['verdict_text']
    assert '口径矛盾' not in hot['verdict_text'], hot['verdict_text']
    assert '矛盾' not in hot['verdict_text'], hot['verdict_text']
    short = DSA.attribute_actual_score(pack, '0-0')
    assert short['diff'] > 0, short
    assert '出自市短' in short['verdict_text'], short['verdict_text']
    assert '口径矛盾' not in short['verdict_text'], short['verdict_text']
    assert '矛盾' not in short['verdict_text'], short['verdict_text']


def test_three_denominators_stay_separate() -> None:
    """全列命中、比分归因、项数兑现分栏，分母不混用。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        'golden_learning', ROOT / 'tests' / 'test_ml_learning_judgement.py',
    )
    golden = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(golden)  # type: ignore[union-attr]
    report = ml.build_learning_judgement(golden.golden_matches())
    column = report['market_heat_column_hit']['denominator']
    hot = report['score_attribution_hit']['hot']['denominator']
    item = report['item_fulfillment']['denominator']
    assert column == 4, report
    assert hot != column and item != column and item != hot, report
    text = '\n'.join(report['lines'])
    assert '全列命中：' in text and '比分归因：' in text and '项数兑现：' in text
    assert text.count(f'{report["market_heat_column_hit"]["hit"]}/{column}=') == 1


def test_outside_31_is_named_and_kept_out_of_hot_short() -> None:
    """0-6、1-6、6-5 写「不在三十一项」，不写缺赔、不写抓取失败，不进分母。"""
    pack = _pack()
    for score in ('0-6', '1-6', '6-5'):
        out = DSA.attribute_actual_score(pack, score)
        assert out['verdict_text'] == f'实际比分 {score} 不在三十一项', out
        assert '缺赔' not in out['verdict_text'] and '抓取失败' not in out['verdict_text']
        body = '\n'.join(DSA.format_actual_score_attribution_lines(pack, score))
        assert '不在三十一项' in body, body
        assert '缺赔' not in body and '抓取失败' not in body, body
    summary = DSA.summarize_actual_score_attribution([
        {'match': '外', 'actual_score': '6-5', 'predicted_score': '1-0',
         'theo_mkt_31_pack': pack},
    ])
    assert summary['valid_settled_count'] == 0
    assert summary['hot_count'] == 0 and summary['short_count'] == 0
    assert summary['excluded_or_missing_count'] == 1
    assert '不在三十一项' in DSA.attribute_actual_score(pack, '6-5')['verdict_text']


def test_structural_cell_without_market_stays_a_dash() -> None:
    """结构性没有市均的目录格写 —。"""
    pack = {'rows': [{
        'score': '胜其它', 'market': None, 'jc': 40.0,
        'market_odds_raw': None, 'jc_odds_raw': 40.0, 'missing': True,
    }]}
    out = DSA.attribute_actual_score(pack, '胜其它')
    assert out['verdict_text'].endswith('—'), out
    assert '缺赔' not in out['verdict_text'] and '抓取失败' not in out['verdict_text']


def test_unformed_face_does_not_print_a_lock_first() -> None:
    """没有同一次识别结果时，方向锁写未形成，不先写锁定=胜/平/负。"""
    info = {
        'direction_lock': {'locked': True, 'direction': '平'},
        'predicted_score': '2-2',
        'theo_mkt_31_pack': _pack(),
    }
    share = pipe.persist_computable_probability_share(info)
    assert isinstance(share, dict) and share.get('胜') not in (None, 0, 0.0), share
    snap = pipe.learning_direction_snapshot(info)
    assert snap['learning_status'] == '未形成', snap
    assert snap['direction_lock'] == '未形成', snap
    assert snap['allow_weight_learning'] is False
    assert snap['prob_share'] not in (0, 0.0)
    assert snap['prob_drop'] is None
    line = (
        f"方向锁={snap['direction_lock']}|学习状态={snap['learning_status']}"
    )
    assert '锁定=平' not in line and '锁定=胜' not in line and '锁定=负' not in line
    gate = pipe.batch_ledger_integrity_gate([{
        'record_id': '台账01',
        'lock_side': '平',
        'lambda_home': 1.2,
        'lambda_away': 0.8,
        'learning_status': '未形成',
        'allow_weight_learning': False,
        'prob_share': share,
        'drop_curve': None,
    }])
    assert '台账01' in gate['blocked_records'], gate


def test_share_present_and_empty_drop_is_not_an_unformed_batch() -> None:
    """份额在、降幅空：不得整批未形成，也不因缺降幅阻断，不新造降幅。"""
    share = {'胜': 40.0, '平': 30.0, '负': 30.0}
    rows = []
    for index, direction, score, side in (
        (1, 'W', '1-0', '胜'),
        (2, 'D', '1-1', '平'),
    ):
        info = {
            'score_prob_matrix': {'wdl_pct': dict(share)},
            'recognition': {'direction': direction, 'primary_score': score},
        }
        snap = pipe.learning_direction_snapshot(info)
        assert snap['learning_status'] == '已形成', snap
        assert snap['direction_lock'] == snap['matrix_direction'] == snap['primary_direction'] == side
        assert snap['allow_weight_learning'] is True, snap
        assert snap['prob_drop'] is None, snap
        assert snap['prob_share'] == share, snap
        assert snap['filled_zero'] is False
        assert 'max_drop_wdl_matrix' not in info
        rows.append({
            'record_id': f'台账{index:02d}',
            'lock_side': side,
            'lambda_home': 1.2,
            'lambda_away': 0.9,
            'learning_status': snap['learning_status'],
            'allow_weight_learning': snap['allow_weight_learning'],
            'prob_share': snap['prob_share'],
            'drop_curve': None,
        })
    gate = pipe.batch_ledger_integrity_gate(rows)
    assert gate['blocked_records'] == [], gate
    assert gate['usable_records'] == ['台账01', '台账02'], gate
    assert all('drop_curve' not in fields for fields in gate['missing_fields'].values())


def test_uncomputable_share_is_unformed_without_zero_fill() -> None:
    """份额算不出才未形成。不补 0，不进权重学习。缺降幅不是这条的原因。"""
    info = {
        'recognition': {'direction': 'L', 'primary_score': '0-1'},
        'theo_mkt_31_pack': {},
    }
    assert pipe.persist_computable_probability_share(info) is None
    snap = pipe.learning_direction_snapshot(info)
    assert snap['learning_status'] == '未形成', snap
    assert snap['direction_lock'] == snap['matrix_direction'] == snap['primary_direction'] == '未形成'
    assert snap['allow_weight_learning'] is False
    assert snap['prob_share'] is None
    assert snap['prob_drop'] is None
    assert snap['filled_zero'] is False
    assert 'max_drop_wdl_matrix' not in info
    gate = pipe.batch_ledger_integrity_gate([{
        'record_id': '台账01',
        'lock_side': '负',
        'lambda_home': 1.1,
        'lambda_away': 1.4,
        'learning_status': snap['learning_status'],
        'allow_weight_learning': False,
        'prob_share': None,
        'drop_curve': None,
    }])
    assert gate['blocked_records'] == ['台账01'], gate
    missing = gate['missing_fields']['台账01']
    assert 'drop_curve' not in missing, missing
    assert 'prob_share' in missing and 'probability_face' in missing, missing


def test_one_recognition_result_feeds_all_three_directions() -> None:
    """方向锁、矩阵方向、首选方向来自同一次识别结果。对不上就一起未形成。"""
    share = {'胜': 20.0, '平': 30.0, '负': 50.0}
    drop = {'directions': {'负': {'max_score': {'score': '0-1', 'drop_pct': 3.0}}}}
    agreed = {
        'score_prob_matrix': {'wdl_pct': share},
        'max_drop_wdl_matrix': drop,
        'recognition': {'direction': 'L', 'primary_score': '0-1', 'status': 'ok'},
    }
    snap = pipe.learning_direction_snapshot(agreed)
    assert snap['direction_lock'] == snap['matrix_direction'] == snap['primary_direction'] == '负'
    assert snap['primary_score'] == '0-1'
    split = {
        'score_prob_matrix': {'wdl_pct': share},
        'max_drop_wdl_matrix': drop,
        'recognition': {'direction': 'L', 'primary_score': '0-1'},
        'risk_control': {'direction_cn': '平', 'primary_score': '2-2'},
    }
    broken = pipe.learning_direction_snapshot(split)
    assert broken['direction_lock'] == broken['matrix_direction'] == broken['primary_direction'] == '未形成'


def test_no_persisted_ml_pick_is_not_training_success(monkeypatch) -> None:
    """没有落盘机器学习首选时不写训练成功，对照 0 场，不更新方向。"""
    monkeypatch.setattr(ml, 'load_bundle', lambda: {
        'trained': True, 'rows': 20, 'feature_count': 4,
    })
    out = ml.build_learning_diagnosis([
        {'match': '甲 vs 乙', 'actual_score': '1-0', 'predicted_score': '2-2'},
    ])
    comp = out['ml_comparison']
    assert comp['compared_matches'] == 0, comp
    assert comp['updates_direction'] is False, comp
    assert '训练成功' not in comp['train_text'], comp
    assert '对照 0 场' in comp['train_text'], comp
    text = '\n'.join(out['lines'])
    assert '训练成功' not in text, text


def test_learning_text_is_chinese_except_vs() -> None:
    """用户可见学习正文去掉英文术语，抬头里的 vs 保留。"""
    raw = (
        '甲队 vs 乙队\n'
        'gradient_boosting local_poisson missing_boundary_odds pick[0].pool\n'
        'Haven加权 DTI IBI AdaptiveWeightLearner\n'
    )
    text = pipe.sanitize_learning_visible_text(raw)
    assert '甲队 vs 乙队' in text
    for token in (
        'gradient_boosting', 'local_poisson', 'missing_boundary_odds',
        'pick[0].pool', 'Haven', 'DTI', 'IBI', 'AdaptiveWeightLearner',
    ):
        assert token not in text, text
    assert '梯度提升' in text and '偏差趋势指数' in text and '庄家防备指数' in text


def test_pages_do_not_splice_one_ledger_into_another() -> None:
    """分页不得把一场台账串进另一场。续页只续同一场。"""
    block04 = '\n'.join([f'台账04|第{i}行' for i in range(30)] + ['6-5'])
    block07 = '台账07|另一场'
    pages = pipe.paginate_learning_report(block04 + '\n' + block07, max_len=80).split('\x0c')
    assert len(pages) > 1, pages
    for page in pages:
        if '台账07' in page:
            assert '6-5' not in page, page
        if '6-5' in page:
            assert '台账04' in page or '续 台账04' in page, page
            assert '台账07' not in page, page


def test_critical_review_is_not_duplicated_in_the_daily_report() -> None:
    """批判复盘只出现一次：逐场段不再另拼一份归因。"""
    source = (ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8')
    start = source.index('def daily_result_learning_report')
    end = source.index('\ndef daily_noon_analysis_report')
    body = source[start:end]
    assert '_api_football_review_report' in body
    assert '候选一命中率' not in body
    assert '市热全列命中率' not in body
    assert '泊松模型增量学习' not in body
    assert 'format_actual_score_attribution_lines' not in body
    task_start = source.index('def _model_performance_task')
    task_end = source.index('\ndef _match_identity_names')
    task = source[task_start:task_end]
    assert 'AdaptiveWeightLearner' not in task
    assert 'directional_weight_hint' not in task
    assert 'probability_share_gap_guard' not in task
    assert '0.05' not in task and '0.95' not in task


def test_matrix_learning_prints_critical_review_once() -> None:
    body = '\n'.join(DSA.format_matrix_learning_tg_lines(
        {'actual_score': '0-0', 'theo_mkt_31_pack': _pack()}, '0-0',
    ))
    assert '批判复盘' not in body
    assert '本场未用 API-Football，分析无效' in body
