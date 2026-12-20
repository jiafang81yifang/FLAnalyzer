"""冻结 λ → ML 的交接链路。

实机日志每场都同时出现两行：

    🧊 [λ冻结] FROZEN λ_home=1.8148 λ_away=1.8573（MLE+市场校准最终值，下游禁止篡改）
    ℹ️ [ML] 进球期望 λ 未形成（上游拒绝补默认值）

第二行与第一行矛盾：λ 明明形成了，只是 `predict_match_ml(feature_vector, …)`
只收到了特征向量，而 `build_feature_vector` 从来不产出 `lam_h/lam_a`
（它只有赔率反推的 `base_lambda_*`）。这里钉住四件事：

  1. 冻结 λ 以关键字参数交给 ML，ML 用的就是这一对；
  2. 只有冻结 λ 真的缺失才报 `lambda_not_formed`，文案不再声称「上游拒绝」；
  3. 有 λ 但 ML 自身失败（梯度模型缺盘口列、矩阵为空）各报各的原因；
  4. 冻结 λ 不许混进 `feature_vector`（否则 GBDT 用校准后的 λ 预测 λ，循环）。
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import importlib.util
import io
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

engine = importlib.import_module('blade_ml_engine')
pipe = importlib.import_module('blade_deepseek_pipeline')

FROZEN_H = 1.8148
FROZEN_A = 1.8573
LAMBDA_KEYS = ('lam_h', 'lam_a', 'lambda_home', 'lambda_away')


def _load_app():
    module = sys.modules.get('_ml_handoff_app')
    if module is not None:
        return module
    spec = importlib.util.spec_from_file_location('_ml_handoff_app', ROOT / 'app_v84_hermes.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules['_ml_handoff_app'] = module
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        spec.loader.exec_module(module)
    return module


class _ConstModel:
    def __init__(self, value: float) -> None:
        self.value = value
        self.seen: list[list[float]] = []

    def predict(self, rows: list[list[float]]) -> list[float]:
        self.seen.extend(rows)
        return [self.value for _ in rows]


def _gbdt_bundle() -> dict[str, Any]:
    return {
        'trained': True,
        'rows': 40,
        'model_type': 'gradient_boosting',
        'home_mean': 1.4,
        'away_mean': 1.1,
        'home_model': _ConstModel(1.62),
        'away_model': _ConstModel(1.21),
    }


def _feature_vector_like() -> dict[str, Any]:
    """真实 feature_vector 的形状：只有赔率反推 λ，没有冻结 λ。"""
    return {
        'base_lambda_home_open': 1.31,
        'base_lambda_away_open': 1.02,
        'base_lambda_home_instant': 1.35,
        'base_lambda_away_instant': 0.98,
        'ou_line_instant': 2.75,
        'asian_handicap_instant': -0.25,
    }


@pytest.fixture
def no_bundle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, 'load_bundle', lambda: None)


# --------------------------------------------------------------------------- #
# 1. 冻结 λ 在场 → ML 可用，且用的就是冻结 λ
# --------------------------------------------------------------------------- #
def test_frozen_lambda_reaches_ml(no_bundle: None) -> None:
    out = engine.predict_match_ml(
        _feature_vector_like(),
        lam_h=FROZEN_H, lam_a=FROZEN_A, ou_line=2.75, asian_handicap=-0.25,
    )
    assert out['reason'] != 'lambda_not_formed'
    assert out['available'] is True
    assert out['poisson_lambda'] == {'home': FROZEN_H, 'away': FROZEN_A}
    assert out['expected_total_goals'] == pytest.approx(FROZEN_H + FROZEN_A)
    assert out['preferred_score'] == ''
    assert out['top_scores']


def test_frozen_lambda_feeds_the_gradient_model_with_all_four_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    bundle = _gbdt_bundle()
    monkeypatch.setattr(engine, 'load_bundle', lambda: bundle)
    out = engine.predict_match_ml(
        _feature_vector_like(),
        lam_h=FROZEN_H, lam_a=FROZEN_A, ou_line=2.75, asian_handicap=-0.25,
    )
    assert out['available'] is True
    assert out['reason'] == 'trained_bundle'
    assert out['poisson_lambda'] == {'home': pytest.approx(1.62), 'away': pytest.approx(1.21)}
    assert bundle['home_model'].seen == [[FROZEN_H, FROZEN_A, 2.75, -0.25]]


# --------------------------------------------------------------------------- #
# 2. 只有冻结 λ 真缺失才是 lambda_not_formed；训练均值不许顶替
# --------------------------------------------------------------------------- #
def test_missing_frozen_lambda_is_lambda_not_formed(no_bundle: None) -> None:
    out = engine.predict_match_ml(_feature_vector_like(), lam_h=None, lam_a=None)
    assert out['reason'] == 'lambda_not_formed'
    assert out['available'] is False
    assert out['missing'] == ['lam_h', 'lam_a']


def test_missing_frozen_lambda_is_not_backfilled_by_bundle_means(monkeypatch: pytest.MonkeyPatch) -> None:
    """poisson_mean 训练包的 home_mean/away_mean 不是这一场的 λ。"""
    bundle = {'trained': True, 'rows': 12, 'model_type': 'poisson_mean', 'home_mean': 1.4, 'away_mean': 1.1}
    monkeypatch.setattr(engine, 'load_bundle', lambda: bundle)
    out = engine.predict_match_ml(_feature_vector_like(), lam_h=None, lam_a=FROZEN_A)
    assert out['reason'] == 'lambda_not_formed'
    assert out['available'] is False
    assert out['missing'] == ['lam_h']


# --------------------------------------------------------------------------- #
# 3. 有 λ 但 ML 自己失败：各报各的原因，不冒充「λ 未形成」
# --------------------------------------------------------------------------- #
def test_gradient_bundle_missing_ou_line_is_feature_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, 'load_bundle', _gbdt_bundle)
    out = engine.predict_match_ml(
        _feature_vector_like(),
        lam_h=FROZEN_H, lam_a=FROZEN_A, ou_line=None, asian_handicap=-0.25,
    )
    assert out['reason'] != 'lambda_not_formed'
    assert out['reason'] == 'ml_feature_incomplete'
    assert out['available'] is False
    assert out['missing'] == ['ou_line']
    assert out['poisson_lambda'] == {'home': None, 'away': None}


def test_gradient_bundle_missing_both_lines_names_both(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, 'load_bundle', _gbdt_bundle)
    out = engine.predict_match_ml(_feature_vector_like(), lam_h=FROZEN_H, lam_a=FROZEN_A)
    assert out['reason'] == 'ml_feature_incomplete'
    assert out['missing'] == ['ou_line', 'asian_handicap']


def test_empty_poisson_matrix_keeps_its_own_reason(no_bundle: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, 'calc_bivariate_poisson_matrix', lambda *a, **k: {})
    out = engine.predict_match_ml({}, lam_h=FROZEN_H, lam_a=FROZEN_A)
    assert out['reason'] == 'poisson_matrix_empty'
    assert out['available'] is False


# --------------------------------------------------------------------------- #
# 4. 文案：λ 未形成如实描述；新原因码有中文
# --------------------------------------------------------------------------- #
def test_lambda_not_formed_label_no_longer_claims_upstream_refusal() -> None:
    label = pipe.reason_label('lambda_not_formed')
    assert '上游拒绝' not in label
    assert label == '进球期望 λ 未形成（本场没有可用 λ）'


def test_ml_feature_incomplete_and_local_poisson_have_chinese_labels() -> None:
    assert pipe.REASON_LABELS.get('ml_feature_incomplete') == '模型特征不全（λ 已形成，缺盘口列）'
    assert pipe.REASON_LABELS.get('local_poisson') == '本地泊松（冻结 λ）'


def test_ml_log_line_tells_formed_lambda_apart_from_missing_lambda(no_bundle: None) -> None:
    app = _load_app()
    formed = engine.predict_match_ml({}, lam_h=FROZEN_H, lam_a=FROZEN_A)
    line = app.ml_result_log_line(formed)
    assert 'λ 未形成' not in line
    assert '1.8148' in line and '1.8573' in line
    missing = app.ml_result_log_line(engine.predict_match_ml({}, lam_h=None, lam_a=None))
    assert missing == '进球期望 λ 未形成（本场没有可用 λ）'
    assert '上游拒绝' not in missing


# --------------------------------------------------------------------------- #
# 5. 交接走关键字，不走特征向量（反向守卫：防循环特征）
# --------------------------------------------------------------------------- #
def _predict_calls(tree: ast.AST) -> list[ast.Call]:
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'predict_match_ml'
    ]


def test_frozen_lambda_handed_by_keyword_not_by_feature_vector() -> None:
    tree = ast.parse((ROOT / 'app_v84_hermes.py').read_text(encoding='utf-8'))
    calls = [c for c in _predict_calls(tree) if c.args and isinstance(c.args[0], ast.Name) and c.args[0].id == 'feature_vector']
    assert len(calls) == 1
    kwargs = {kw.arg: kw.value for kw in calls[0].keywords}
    assert isinstance(kwargs.get('lam_h'), ast.Name) and kwargs['lam_h'].id == 'lam_h_dyn'
    assert isinstance(kwargs.get('lam_a'), ast.Name) and kwargs['lam_a'].id == 'lam_a_dyn'
    assert 'ou_line' in kwargs and 'asian_handicap' in kwargs

    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.value, ast.Name) and target.value.id == 'feature_vector'
                    and isinstance(target.slice, ast.Constant) and target.slice.value in LAMBDA_KEYS
                ):
                    pytest.fail(f'feature_vector[{target.slice.value!r}] 在第 {node.lineno} 行被写入：冻结 λ 不是特征')


def test_build_feature_vector_has_no_frozen_lambda_keys_and_keeps_base_lambda() -> None:
    app = _load_app()
    fv = app.build_feature_vector(
        {}, {},
        {'opening_1x2': {'home': 1.9, 'draw': 3.5, 'away': 4.0}, 'ou_line': 2.5, 'asian_handicap': -0.5},
    )
    assert not [k for k in LAMBDA_KEYS if k in fv]
    for key in ('base_lambda_home_open', 'base_lambda_away_open', 'base_lambda_home_instant', 'base_lambda_away_instant'):
        assert key in fv
