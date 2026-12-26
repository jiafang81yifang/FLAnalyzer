"""Local deterministic ML helpers for FLAnalyzer.

The real app can use sklearn when present, but this module is importable without
optional ML dependencies and provides stable Poisson-based fallbacks.
"""
from __future__ import annotations

import json
import math
import os

# Trusted local model-cache compatibility; load paths are constrained before use.
import pickle  # nosec B403
from pathlib import Path
from typing import Any

try:
    import sklearn  # type: ignore  # noqa: F401

    SKLEARN_OK = True
except ImportError:
    SKLEARN_OK = False

ML_SKLEARN_OK = SKLEARN_OK


def ml_predict_enabled() -> bool:
    return True


def _safe_float(value: Any, default: float | None = None) -> float | None:
    """数值转换；缺值/非数/非有限一律回 default（默认 None = 显式缺失）。

    历史实现默认回 0.0，于是「赔率缺失」与「赔率是 0」无法区分，下游
    再把 0.0 当成真实盘口。缺就是缺，由调用方显式处理。
    """
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _line_or_none(primary: Any, secondary: Any) -> Any:
    """盘口线取值：primary 只要 is not None 就用（0.0 = 平手盘是真实值）。

    `primary or secondary` 会把平手盘 0.0 当成缺失，于是特征退化成默认 0.0，
    和真实的平手盘再也分不开。
    """
    if primary is not None:
        return primary
    return secondary


def _bundle_value(bundle: dict[str, Any], key: str) -> float | None:
    """训练包的均值只接受有限正数；没有就返回 None，绝不回落到写死的 1.2/0.9。"""
    value = _safe_float(bundle.get(key))
    return value if value is not None and value > 0 else None


def calc_bivariate_poisson_matrix(
    lam_h: Any,
    lam_a: Any,
    lambda_shared: Any = 0.0,
    max_goals: int = 10,
) -> dict[str, float]:
    """双变量泊松矩阵。λ 缺失/非法时不编造，返回空矩阵由调用方判 aborted。"""
    lh_raw = _safe_float(lam_h)
    la_raw = _safe_float(lam_a)
    if lh_raw is None or la_raw is None or lh_raw <= 0 or la_raw <= 0:
        return {}
    lh, la = lh_raw, la_raw
    limit = max(1, int(max_goals or 10))
    out: dict[str, float] = {}
    total = 0.0
    for h in range(limit + 1):
        ph = math.exp(-lh) * (lh**h) / math.factorial(h)
        for a in range(limit + 1):
            pa = math.exp(-la) * (la**a) / math.factorial(a)
            p = ph * pa
            out[f'{h}-{a}'] = p
            total += p
    if total > 0:
        out = {k: v / total for k, v in out.items()}
    return out


# ---- Persistent training bundle ----
def _models_dir() -> str:
    return os.environ.get('MODELS_DIR') or os.environ.get('FLANALYZER_MODELS_DIR') or 'models'


def _models_root() -> Path:
    return Path(_models_dir()).expanduser().resolve()


def _bundle_path() -> str:
    return str(_models_root() / 'blade_ml_bundle.pkl')


def _constrained_bundle_path() -> Path:
    root = _models_root()
    path = Path(_bundle_path()).expanduser().resolve()
    if root not in path.parents and path != root:
        raise ValueError(f'model bundle path escapes MODELS_DIR: {path}')
    return path


def _api_football_used(rec: dict[str, Any]) -> bool | None:
    """本场是否已用接口。True/False 是明示；None 表示旧记录没有用量章。"""
    usage = rec.get('api_football_usage')
    if isinstance(usage, dict) and 'used' in usage:
        return bool(usage.get('used'))
    market = rec.get('api_football_market')
    if isinstance(market, dict) and market:
        return True
    return None


def _api_football_training_lines(rec: dict[str, Any]) -> tuple[float | None, float | None]:
    """训练用的大小球、亚盘盘口只读本场已取到的 API-Football。

    不读澳客、500，也不把总进球顶替大小球。接口三项不齐就回空，不编造。
    """
    try:
        import ou_tension as _api_lines
    except ImportError:
        return None, None
    ou = _api_lines.read_api_football_ou(rec, rec)
    ah = _api_lines.read_api_football_ah(rec, rec)
    ou_line = _safe_float(ou.get('line')) if ou.get('available') else None
    ah_line = _safe_float(ah.get('line')) if ah.get('available') else None
    return ou_line, ah_line


def resolve_training_columns(rec: Any) -> dict[str, Any]:
    """解析现行四列契约。缺列保持空，不用均值、零或赔率反推 λ 填。

    * λ 只认本场冻结值 `lam_h/lam_a`、`lambda_home/lambda_away`，
      以及冻结点写下的 `frozen_lambda.home/away`。
    * 本场已用或未用接口时，大小球/亚盘只认 API-Football。
    * 没有用量章的旧记录仍读顶层 `ou_line` / `asian_handicap`，兼容既有样本。
    """
    empty = {
        'lam_h': None, 'lam_a': None, 'ou_line': None, 'ah_line': None,
        'missing': ['lam_h', 'lam_a', 'ou_line', 'ah_line'],
        'api_used': None,
    }
    if not isinstance(rec, dict):
        return empty
    lam_h = _safe_float(_line_or_none(rec.get('lam_h'), rec.get('lambda_home')))
    lam_a = _safe_float(_line_or_none(rec.get('lam_a'), rec.get('lambda_away')))
    frozen = rec.get('frozen_lambda') if isinstance(rec.get('frozen_lambda'), dict) else {}
    if lam_h is None:
        lam_h = _safe_float(frozen.get('home'))
    if lam_a is None:
        lam_a = _safe_float(frozen.get('away'))
    used = _api_football_used(rec)
    if used is True:
        ou_line, ah_line = _api_football_training_lines(rec)
        # 分析落盘会把接口盘口写到顶层。接口读数缺报价但顶层已是接口盘口时，
        # 只收顶层已有的有限值，不回头去捡澳客/500。
        if ou_line is None and str(rec.get('ou_channel') or '') == 'api_football':
            ou_line = _safe_float(rec.get('ou_line'))
        if ah_line is None and str(rec.get('ah_channel') or '') == 'api_football':
            ah_line = _safe_float(_line_or_none(rec.get('asian_handicap'), rec.get('ah_line')))
    elif used is False:
        ou_line, ah_line = None, None
    else:
        ou_line = _safe_float(rec.get('ou_line'))
        ah_line = _safe_float(_line_or_none(rec.get('asian_handicap'), rec.get('ah_line')))
    missing = [
        name for name, value in (
            ('lam_h', lam_h), ('lam_a', lam_a), ('ou_line', ou_line), ('ah_line', ah_line),
        ) if value is None
    ]
    return {
        'lam_h': lam_h,
        'lam_a': lam_a,
        'ou_line': ou_line,
        'ah_line': ah_line,
        'missing': missing,
        'api_used': used,
    }


def _parse_completed_score(rec: dict[str, Any]) -> tuple[int, int] | None:
    score = str(rec.get('actual_score') or '').replace(' (进行中)', '').replace(':', '-')
    if '-' not in score:
        return None
    left, right = [part.strip() for part in score.split('-', 1)]
    if not (left.isdigit() and right.isdigit()):
        return None
    return int(left), int(right)


def _extract_training_rows(history: Any) -> list[dict[str, Any]]:
    """只收「四项盘口都有」的样本行；缺任一项就整行跳过并在 skipped 里点名。

    历史实现给缺失的 λ/盘口写死 1.2 / 0.9 / 2.5 / 0.0，等于把「没抓到」
    训练成「主队必进 1.2 球」。缺数据的样本对模型只有污染，不参与训练。
    """
    rows = []
    skipped: list[dict[str, Any]] = []
    source = history.values() if isinstance(history, dict) else (history or [])
    for rec in source:
        if not isinstance(rec, dict):
            continue
        parsed = _parse_completed_score(rec)
        if parsed is None:
            continue
        h, a = parsed
        cols = resolve_training_columns(rec)
        missing = list(cols.get('missing') or [])
        if missing:
            skipped.append({
                'actual_score': str(rec.get('actual_score') or ''),
                'missing': missing,
            })
            continue
        rows.append({
            'lam_h': cols['lam_h'],
            'lam_a': cols['lam_a'],
            'ou_line': cols['ou_line'],
            'ah_line': cols['ah_line'],
            'home_goals': h,
            'away_goals': a,
        })
    _extract_training_rows.last_skipped = skipped  # type: ignore[attr-defined]
    return rows


#: 训练契约的四列（λ 回归）。**顺序即 `feature_names`**，不许重排：重排会让
#: 已落盘 bundle 的特征顺序与新代码不一致，而两边都不报错。
TRAINING_FEATURE_NAMES: tuple[str, ...] = ('lam_h', 'lam_a', 'ou_line', 'ah_line')


def train_from_history(history: Any, save: bool = True) -> dict[str, Any]:
    rows = _extract_training_rows(history)
    skipped = list(getattr(_extract_training_rows, 'last_skipped', []) or [])
    bundle = {
        'trained': False,
        'rows': len(rows),
        'sklearn_ok': SKLEARN_OK,
        'model_type': 'poisson_mean',
        'created_from': 'history',
        # ---- 训练口径留痕四字段（用户 2026-12-09 第 4 条）------------------
        # 目的：消灭「底稿前后数字不一致」。日志与落盘用**同一份**读数，
        # 不再一处打印样本数、另一处打印特征数而互相对不上。
        'feature_count': len(TRAINING_FEATURE_NAMES),
        'feature_names': list(TRAINING_FEATURE_NAMES),
        'train_rows': len(rows),
        'eval_matched_rows': 0,
    }
    if skipped:
        bundle['skipped_rows'] = skipped
    if not rows:
        # 没有可用样本就是没有模型：不给 home_mean/away_mean 编造均值。
        bundle['reason'] = 'no_usable_completed_scores'
    else:
        bundle['home_mean'] = sum(r['home_goals'] for r in rows) / len(rows)
        bundle['away_mean'] = sum(r['away_goals'] for r in rows) / len(rows)
        bundle['trained'] = True
        if SKLEARN_OK and len(rows) >= 5:
            try:
                from sklearn.ensemble import GradientBoostingRegressor  # type: ignore

                x_rows = [[r['lam_h'], r['lam_a'], r['ou_line'], r['ah_line']] for r in rows]
                yh = [r['home_goals'] for r in rows]
                ya = [r['away_goals'] for r in rows]
                mh = GradientBoostingRegressor(random_state=42).fit(x_rows, yh)
                ma = GradientBoostingRegressor(random_state=43).fit(x_rows, ya)
                bundle.update({'model_type': 'gradient_boosting', 'home_model': mh, 'away_model': ma})
                # 样本内回代：只作读数，**不是**样本外评估（n<30 一律不落盘）。
                bundle['eval_matched_rows'] = len(x_rows)
            except (ImportError, AttributeError, TypeError, ValueError) as exc:
                bundle['train_warning'] = f'{type(exc).__name__}: {str(exc)[:120]}'
    if save:
        save_bundle(bundle)
    return bundle


def training_trace_line(bundle: Any) -> str:
    """训练口径的一行读数：四个字段同时出现，供日志与报告共用。

    同一份 `bundle` 渲染，避免「日志打印样本数、报告打印特征数」各说各话。
    """
    b = bundle if isinstance(bundle, dict) else {}
    names = b.get('feature_names') or list(TRAINING_FEATURE_NAMES)
    feature_count = b.get('feature_count')
    if feature_count is None:
        feature_count = len(names)
    return (
        f"feature_count={int(feature_count)}｜"
        f"feature_names={','.join(str(n) for n in names)}｜"
        f"train_rows={int(b.get('train_rows') or b.get('rows') or 0)}｜"
        f"eval_matched_rows={int(b.get('eval_matched_rows') or 0)}"
    )


def save_bundle(bundle: dict[str, Any]) -> bool:
    path = _constrained_bundle_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as fh:
        pickle.dump(bundle, fh)
    return True


def load_bundle() -> dict[str, Any] | None:
    path = _constrained_bundle_path()
    if not path.exists():
        return None
    # Trusted local model cache constrained to MODELS_DIR.
    with path.open('rb') as fh:
        bundle = pickle.load(fh)  # nosec B301
    return bundle if isinstance(bundle, dict) else None


def _predict_lambdas_from_bundle(bundle: dict[str, Any], info: dict[str, Any]) -> tuple[float | None, float | None]:
    """按训练包预测 λ；输入或模型缺失时返回 (None, None)，不填 1.2/0.9/2.5。

    模型特征必须四列齐全（λh/λa/OU/AH）。任何一列缺就说明这一场的特征
    没形成，不能用写死的 2.5/0.0 冒充，交回调用方判 unavailable。
    """
    home_mean = _bundle_value(bundle, 'home_mean')
    away_mean = _bundle_value(bundle, 'away_mean')
    lam_h = _safe_float(_line_or_none(info.get('lam_h'), info.get('lambda_home')))
    lam_a = _safe_float(_line_or_none(info.get('lam_a'), info.get('lambda_away')))
    ou_line = _safe_float(info.get('ou_line'))
    ah_line = _safe_float(_line_or_none(info.get('asian_handicap'), info.get('ah_line')))
    if bundle.get('model_type') == 'gradient_boosting' and bundle.get('home_model') and bundle.get('away_model'):
        if None in (lam_h, lam_a, ou_line, ah_line):
            return None, None
        base = [lam_h, lam_a, ou_line, ah_line]
        try:
            return (
                max(0.05, float(bundle['home_model'].predict([base])[0])),
                max(0.05, float(bundle['away_model'].predict([base])[0])),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            bundle['predict_warning'] = f'{type(exc).__name__}: {str(exc)[:120]}'
    # 无梯度模型时按「记录里的 λ → 训练包均值」的顺序取；两个来源都没有就是没有。
    return (
        lam_h if lam_h is not None else home_mean,
        lam_a if lam_a is not None else away_mean,
    )


def ensure_ml_bundle(force_train: bool = False) -> dict[str, Any]:
    bundle = None if force_train else load_bundle()
    if bundle is None:
        return {
            'enabled': True,
            'reason': 'no_trained_bundle',
            'poisson': None,
            'sample_count': 0,
            'sklearn_ok': SKLEARN_OK,
            'bundle_path': _bundle_path(),
        }
    return {
        'enabled': True,
        'reason': 'trained_bundle_loaded',
        'poisson': bundle,
        'sample_count': int(bundle.get('rows') or 0),
        'sklearn_ok': SKLEARN_OK,
        'bundle_path': _bundle_path(),
    }


#: 调用方可用关键字显式交给 ML 的输入 → 它在 match_info 里的别名。
#: 冻结 λ 不是特征，不进 feature_vector；它和两列盘口单独走关键字。
_HANDOFF_ALIASES = {
    'lam_h': 'lambda_home',
    'lam_a': 'lambda_away',
    'ou_line': None,
    'asian_handicap': 'ah_line',
}


def _ml_inputs(info: dict[str, Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """match_info 叠加关键字输入。关键字一旦给出（哪怕是 None）就以它为准，别名一并作废。"""
    merged = dict(info)
    for key, alias in _HANDOFF_ALIASES.items():
        if key in kwargs:
            merged[key] = kwargs[key]
            if alias:
                merged.pop(alias, None)
    return merged


def _gradient_missing_features(bundle: dict[str, Any], info: dict[str, Any]) -> list[str]:
    """梯度模型要四列（λh/λa/OU/AH）；λ 已形成时，点名缺的是哪几列盘口。"""
    if not (bundle.get('model_type') == 'gradient_boosting' and bundle.get('home_model') and bundle.get('away_model')):
        return []
    lines = (
        ('ou_line', _safe_float(info.get('ou_line'))),
        ('asian_handicap', _safe_float(_line_or_none(info.get('asian_handicap'), info.get('ah_line')))),
    )
    return [name for name, value in lines if value is None]


def _ml_unavailable(reason: str, missing: list[str], lam_h: Any, lam_a: Any) -> dict[str, Any]:
    return {
        'enabled': True,
        'used': False,
        'available': False,
        'reason': reason,
        'missing': missing,
        'preferred_score': '',
        'top_scores': [],
        'poisson_lambda': {'home': lam_h, 'away': lam_a},
        'expected_total_goals': None,
    }


def predict_match_ml(match_info: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
    """ML 参考读数。λ 取不到时如实报 unavailable，绝不按 1.2/0.9 造一个矩阵。

    本版本它只出参考读数，不产出概率矩阵、也不参与概率矩阵（PAR-79）：
    概率矩阵始终是冻结 λ 的 Dixon-Coles。

    原因码各管一件事：
      - `lambda_not_formed`：本场 λ 真的没有（训练包均值不是本场 λ，不顶替）；
      - `ml_feature_incomplete`：λ 有，但梯度模型要的盘口列缺；
      - `poisson_matrix_empty`：λ 有，矩阵没算出来。
    """
    info = _ml_inputs(match_info if isinstance(match_info, dict) else {}, kwargs)
    record_h = _safe_float(_line_or_none(info.get('lam_h'), info.get('lambda_home')))
    record_a = _safe_float(_line_or_none(info.get('lam_a'), info.get('lambda_away')))
    bundle = load_bundle()
    lambda_missing = [name for name, value in (('lam_h', record_h), ('lam_a', record_a)) if value is None]
    if lambda_missing:
        return _ml_unavailable('lambda_not_formed', lambda_missing, record_h, record_a)
    if bundle:
        feature_missing = _gradient_missing_features(bundle, info)
        if feature_missing:
            return _ml_unavailable('ml_feature_incomplete', feature_missing, None, None)
        lam_h, lam_a = _predict_lambdas_from_bundle(bundle, info)
    else:
        lam_h, lam_a = record_h, record_a
    matrix = calc_bivariate_poisson_matrix(lam_h, lam_a, max_goals=7)
    if lam_h is None or lam_a is None or not matrix:
        return _ml_unavailable('poisson_matrix_empty', [], lam_h, lam_a)
    # 单一泊松只出分布，不得直接定首选。执行资格由陷阱门控裁决。
    sorted_scores = sorted(matrix.items(), key=lambda kv: kv[1], reverse=True)[:8]
    return {
        'enabled': True,
        'used': True,
        'available': True,
        'reason': 'trained_bundle' if bundle else 'local_poisson',
        'preferred_score': '',
        'top_scores': sorted_scores,
        'poisson_lambda': {'home': lam_h, 'away': lam_a},
        'expected_total_goals': round(lam_h + lam_a, 4),
        'score_interval': [score for score, _prob in sorted_scores[:5]],
    }


# --------------------------------------------------------------------------- #
# 「学习研判」口径：两个分母永久分栏 + 缺源不补造 + 首选/次选逐场分写
#
# 这一段是**纯函数**：不抓取、不落盘、不写预测。它把用户 2026-12-08 研判原文的
# 三条口径做成可断言的读数：
#
#   1. `market_heat_column_hit`（全列口径）与 `score_attribution_hit`（比分归因
#      口径，市热/市短各一对分子/分母）**永远同时出现**，各带 `(分子/分母=百分比)`；
#      两者字段名不同、分母不同，谁也不能顶替谁。分母为 0 印 `0/0=—`。
#   2. 31 项赔率差不可用时落显式 `missing_source` 原因码，该场只记「缺源不计入」：
#      不出组内第几位、不出差值、不出命中结论，也不拿 0 / 默认值 / 插值补齐。
#   3. `pick[0].pool` 与 `pick[1].pool` 是两个独立字段（市热 / 市短 / 不在池 /
#      缺源），并给每个候选落「步号 + 步名 + 原因」。
#
# 归属判据不在这里重写：分类只问 `blade_deepseek_pipeline.DeepSeekAnalyzer`
# 的唯一归因入口（它自己走 `split_hot_short`）。候选自带 `pool` 标签时以标签为准
# （另一路 worker 正在做「只数比较 → 归因 → 定方向」），缺失才自行分类。
# --------------------------------------------------------------------------- #
POOL_HOT = '市热'
POOL_SHORT = '市短'
POOL_OUT = '不在池'
POOL_MISSING = '缺源'
#: `pick[N].pool` 的取值域。**没有**「本场方向」这种合并值。
POOL_LABELS: tuple[str, ...] = (POOL_HOT, POOL_SHORT, POOL_OUT, POOL_MISSING)

#: `missing_source` 原因码。每一种都指明**缺的是哪一份源**，不许合成一个「缺数据」。
MISSING_NO_PACK = 'no_31_pack'             # 无 31 全表
MISSING_BOUNDARY_ODDS = 'missing_boundary_odds'  # 该比分缺赔（含不在 31 项里）
MISSING_JINGCAI = 'missing_jingcai'        # 竞彩一侧缺赔
MISSING_EMPTY_POOLS = 'empty_both_pools'   # 31 表在，但市热/市短两组全空
MISSING_NO_SCORE = 'no_actual_score'       # 没有可判定的赛果
MISSING_REASON_TEXT: dict[str, str] = {
    MISSING_NO_PACK: '无 31 全表',
    MISSING_BOUNDARY_ODDS: '缺赔边界（该比分没有市均报价）',
    MISSING_JINGCAI: '竞彩缺失（该比分没有竞彩报价）',
    MISSING_EMPTY_POOLS: '市热与市短两组全空（两套分布都没有项）',
    MISSING_NO_SCORE: '无可用赛果',
}


def _pipeline_analyzer() -> Any:
    """惰性取唯一归因入口；模块顶层不 import，避免内嵌顺序与循环依赖。"""
    from blade_deepseek_pipeline import DeepSeekAnalyzer

    return DeepSeekAnalyzer


def _score_outside_catalog(score: Any) -> bool:
    token = str(score or '').replace(':', '-').strip()
    if not token:
        return False
    from blade_deepseek_pipeline import JCZQ_ODDS_ORDER

    return token not in set(JCZQ_ODDS_ORDER)


def _user_missing_label(code: str) -> str:
    """用户可见的缺源说法。目录外赛果另走「不在三十一项」，不写缺赔。"""
    return {
        MISSING_NO_PACK: '无三十一项全表',
        MISSING_BOUNDARY_ODDS: '该比分没有市均报价',
        MISSING_JINGCAI: '该比分没有竞彩报价',
        MISSING_EMPTY_POOLS: '市热与市短两组全空',
        MISSING_NO_SCORE: '无可用赛果',
    }.get(code, '缺源')


def _visible_group(pool: str, diff: Any) -> str:
    """本场归属只留分组给出的一个标签。价差不另写一套市热或市短。"""
    del diff
    return pool


def ratio_text(hit: Any, denominator: Any) -> str:
    """`(分子/分母=百分比)` 的唯一渲染口。分母为 0 印 `0/0=—`，**不印 0.00%**。"""
    try:
        n = max(int(hit or 0), 0)
        d = int(denominator or 0)
    except (TypeError, ValueError):
        return '0/0=—'
    if d <= 0:
        return '0/0=—'
    return f'{n}/{d}={n / d * 100:.2f}%'


def _side_pool(verdict: str, *, market_odds: Any, jc_odds: Any, both_empty: bool) -> tuple[str, str]:
    """判据结论 → (`pick[N].pool` 取值, `missing_source` 原因码)。

    只做映射，不重算差：结论来自 `attribute_actual_score`（全仓唯一判据）。
    """
    if verdict == 'hot_only':
        return POOL_HOT, ''
    if verdict == 'short_only':
        return POOL_SHORT, ''
    if verdict == 'no_pack':
        return POOL_MISSING, MISSING_NO_PACK
    if verdict == 'no_odds':
        if market_odds is None and jc_odds is not None:
            return POOL_MISSING, MISSING_BOUNDARY_ODDS
        if jc_odds is None and market_odds is not None:
            return POOL_MISSING, MISSING_JINGCAI
        return POOL_MISSING, MISSING_BOUNDARY_ODDS
    if verdict == 'unknown':
        return POOL_MISSING, MISSING_NO_SCORE
    if both_empty:
        # 两组全空不等于「不在池」：没有任何一项进过市热或市短，这一场缺的是
        # 可比较的分布本身，按口径只记缺源，不许落进任一方向。
        return POOL_MISSING, MISSING_EMPTY_POOLS
    # boundary（同价）/ neither（组外）/ both（两组口径冲突）：都「不在池」，
    # 谁也不能靠同值或只数去认领它。
    return POOL_OUT, ''


def classify_score_pool(score: Any, *, pool: Any = None, pack: Any = None) -> dict[str, Any]:
    """比分 → 市热 / 市短 / 不在池 / 缺源。纯函数，additive，不改任何既有调用。

    优先级（用户点名的交接口径）：

      1. 候选自带 `pool` 标签且落在 `POOL_LABELS` 里 → 直接采信（`basis='candidate'`）；
      2. 没有标签但有 31 全表 → 问 `attribute_actual_score`（`basis='split_hot_short'`）；
      3. 两者都没有 → `缺源`（`basis='missing'`），带 `missing_source` 原因码。
    """
    out: dict[str, Any] = {
        'score': str(score or '').strip(),
        'pool': POOL_MISSING,
        'missing_source': MISSING_NO_SCORE,
        'basis': 'missing',
        'verdict': 'unknown',
        'boundary': False,
        'note': '',
    }
    label = str(pool or '').strip()
    if label in POOL_LABELS:
        out['pool'] = label
        out['basis'] = 'candidate'
        out['missing_source'] = '' if label != POOL_MISSING else MISSING_NO_PACK
        return out
    token = str(score or '').strip()
    if not token:
        out['note'] = '未形成'
        return out
    p = pack if isinstance(pack, dict) else {}
    if not p.get('rows'):
        out['missing_source'] = MISSING_NO_PACK
        return out
    analyzer = _pipeline_analyzer()
    att = analyzer.attribute_actual_score(p, token)
    groups = analyzer._attribution_groups(p)
    both_empty = not groups['hot_order'] and not groups['short_order']
    verdict = str(att.get('verdict') or 'unknown')
    side, missing = _side_pool(
        verdict,
        market_odds=att.get('market_odds'),
        jc_odds=att.get('jc_odds'),
        both_empty=both_empty,
    )
    out['verdict'] = verdict
    out['pool'] = side
    out['missing_source'] = missing
    out['outside_31'] = bool(att.get('outside_31') or att.get('reason') == 'score_not_in_31')
    out['structural_dash'] = att.get('reason') == 'structural_dash'
    out['basis'] = 'split_hot_short'
    out['boundary'] = verdict == 'boundary'
    out['rank'] = att.get('hot_rank') if side == POOL_HOT else (
        att.get('short_rank') if side == POOL_SHORT else None)
    out['diff'] = att.get('diff')
    out['market_odds'] = att.get('market_odds')
    out['jc_odds'] = att.get('jc_odds')
    return out


def _match_pack(rec: dict[str, Any]) -> dict[str, Any]:
    """一条记录里的 31 全表：直接给的那份优先，其次由管线按落盘位置取。"""
    pack = rec.get('theo_mkt_31_pack')
    if isinstance(pack, dict) and pack.get('rows'):
        return pack
    analyzer = _pipeline_analyzer()
    return analyzer.record_31_pack(rec)


def _first_score(rec: dict[str, Any]) -> str:
    return str(rec.get('predicted_score') or rec.get('first_score') or '').strip()


def _second_score(rec: dict[str, Any]) -> str:
    return str(rec.get('second_score') or '').strip()


def _candidate_label(rec: dict[str, Any], index: int, key_prefix: str) -> Any:
    """候选自带的 `pool` 标签：先读 `pick[N].pool`，再读 `<prefix>_pool`。"""
    picks = rec.get('pick')
    if isinstance(picks, (list, tuple)) and len(picks) > index and isinstance(picks[index], dict):
        label = picks[index].get('pool')
        if label:
            return label
    return rec.get(f'{key_prefix}_pool')


def _candidate_trace(rec: dict[str, Any], index: int) -> dict[str, Any]:
    """候选自带的步骤记录：`pick[N]` 上的 `step_no`/`step_name`，其次 `pick_trace[N]`。"""
    picks = rec.get('pick')
    if isinstance(picks, (list, tuple)) and len(picks) > index and isinstance(picks[index], dict):
        pick = picks[index]
        if pick.get('step_no') not in (None, '') or pick.get('step_name'):
            return pick
    trace = rec.get('pick_trace')
    if isinstance(trace, (list, tuple)) and len(trace) > index and isinstance(trace[index], dict):
        return trace[index]
    return {}


def _candidate_steps(
    pool: dict[str, Any], index: int, actual: str, score: str,
    trace: Any = None,
) -> dict[str, Any]:
    """一个候选的「步号 + 步名 + 原因」。

    `trace` 是候选自带的步骤记录（`pick[N]` 上的 `step_no` / `step_name`，或
    `pick_trace[N]`）；缺失时用矩阵排序第一/第二作步名（这两个步名不含
    「首选/次选」——报告出口禁那对词）。缺源或未形成时不写采纳也不写丢弃——
    那是「不知道」，不是「放弃」。
    """
    step_no = index + 1
    step_name = '矩阵排序第二' if index else '矩阵排序第一'
    origin = trace if isinstance(trace, dict) else {}
    if origin.get('step_no') not in (None, ''):
        try:
            step_no = int(origin['step_no'])
        except (TypeError, ValueError):
            pass
    if str(origin.get('step_name') or '').strip():
        step_name = str(origin['step_name']).strip()
    if not score:
        return {'step_no': step_no, 'step_name': step_name, 'action': '未形成',
                'reason': '本场没有落盘该候选'}
    if pool.get('missing_source'):
        if pool.get('outside_31'):
            reason = '不在三十一项，不进市热/市短分母'
            action = '不在三十一项'
        elif pool.get('structural_dash'):
            reason = '—'
            action = '缺源不计入'
        else:
            reason = _user_missing_label(str(pool.get('missing_source') or ''))
            action = '缺源不计入'
        return {
            'step_no': step_no, 'step_name': step_name, 'action': action,
            'reason': reason,
        }
    if actual and score == actual:
        return {'step_no': step_no, 'step_name': step_name, 'action': '采纳',
                'reason': f'与实际比分 {actual} 一致（{pool["pool"]}）'}
    if actual:
        same_dir = bool(_score_direction(score) and _score_direction(score) == _score_direction(actual))
        reason = (
            f'方向对但位置错（{pool["pool"]}，实际 {actual}）' if same_dir
            else f'方向错（{_score_direction(score) or "未形成"}，实际 {actual}）'
        )
        return {'step_no': step_no, 'step_name': step_name, 'action': '丢弃', 'reason': reason}
    return {'step_no': step_no, 'step_name': step_name, 'action': '丢弃',
            'reason': '无可用赛果，不能判定采纳/丢弃'}


def _score_direction(score: Any) -> str:
    """比分的胜平负方向。复用管线唯一实现 `_score_wdl`，缺就是空串。"""
    token = str(score or '').strip()
    if not token:
        return ''
    from blade_deepseek_pipeline import _score_wdl

    return str(_score_wdl(token) or '')


def _column_verdict(actual: str, pack: dict[str, Any]) -> dict[str, Any]:
    """全列口径：赛果是否落在该场市热组（市均去水概率高于竞彩）。判据只问既有唯一实现。"""
    if not actual or not isinstance(pack, dict) or not pack.get('rows'):
        return {'eligible': False, 'hit': False, 'missing_source': MISSING_NO_PACK
                if not (isinstance(pack, dict) and pack.get('rows')) else MISSING_NO_SCORE}
    analyzer = _pipeline_analyzer()
    out = analyzer.evaluate_result_in_hot_top8({'theo_mkt_31_pack': pack}, actual)
    if not out.get('available'):
        reason = str(out.get('reason') or '')
        code = MISSING_BOUNDARY_ODDS if '赔率' in reason else (
            MISSING_NO_SCORE if '赛果' in reason else MISSING_NO_PACK)
        return {'eligible': False, 'hit': False, 'missing_source': code}
    return {'eligible': True, 'hit': bool(out.get('in_hot8')), 'missing_source': '',
            'rank': out.get('rank'), 'diff': out.get('diff')}


def _priced_catalog_cells(pack: dict[str, Any]) -> list[str]:
    """有双边报价的三十一项目录格。结构性没有市均的 9 格不进项数兑现分母。"""
    from blade_deepseek_pipeline import JCZQ_ODDS_ORDER, STRUCTURAL_NO_MARKET_CELLS

    analyzer = _pipeline_analyzer()
    catalog = set(JCZQ_ODDS_ORDER)
    cells: list[str] = []
    for row in analyzer._raw_odds_rows(pack if isinstance(pack, dict) else {}):
        score = str(row.get('score') or '')
        if score not in catalog or score in STRUCTURAL_NO_MARKET_CELLS:
            continue
        if row.get('missing') or analyzer._row_diff(row) is None:
            continue
        cells.append(score)
    return cells


def build_learning_judgement(matches: Any) -> dict[str, Any]:
    """5 场（或任意场）→ 三条口径的读数。纯函数，不改落盘、不改预测。

    返回固定键（名字即口径，不许合并）：

      * `market_heat_column_hit`：`{hit, denominator, pct, text}`——全列口径；
      * `score_attribution_hit`：`{'hot': {...}, 'short': {...}}`——比分归因口径，
        两组各一对分子/分母；
      * `missing_source_counts`：各原因码的场数；
      * `boundary_or_missing` / `out_of_pool`：不进任何分母的两类场数；
      * `rows`：逐场 `pick[0].pool` / `pick[1].pool` 与采纳/丢弃步骤；
      * `lines`：两条口径**同时**出现的正文行。
    """
    items = list(matches or []) if not isinstance(matches, dict) else list(matches.values())
    column_hit = column_n = 0
    hot_hit = hot_n = short_hit = short_n = 0
    item_hit = item_n = 0
    boundary_or_missing = out_of_pool = 0
    missing_counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []

    for rec in items:
        if not isinstance(rec, dict):
            continue
        actual = str(rec.get('actual_score') or '').replace(' (进行中)', '').replace(':', '-').strip()
        if not actual or actual in ('➖', '⟖', '?', '无'):
            continue
        pack = _match_pack(rec)
        first = _first_score(rec)
        second = _second_score(rec)
        first_rec = classify_score_pool(
            first, pool=_candidate_label(rec, 0, 'first'), pack=pack)
        second_rec = classify_score_pool(
            second, pool=_candidate_label(rec, 1, 'second'), pack=pack)
        actual_rec = classify_score_pool(actual, pack=pack)
        column = _column_verdict(actual, pack)

        for code in {actual_rec.get('missing_source'), column.get('missing_source')}:
            if code:
                missing_counts[code] = missing_counts.get(code, 0) + 1

        if column.get('eligible'):
            column_n += 1
            column_hit += 1 if column.get('hit') else 0

        # 项数兑现单独分母：有报价的目录格。赛果不在三十一项的场次整场不进。
        if not actual_rec.get('outside_31'):
            cells = _priced_catalog_cells(pack)
            item_n += len(cells)
            if actual in cells:
                item_hit += 1

        hit = bool(actual) and actual in {first, second}
        pool = actual_rec.get('pool')
        if pool == POOL_HOT:
            hot_n += 1
            hot_hit += 1 if hit else 0
            bucket = '市热'
        elif pool == POOL_SHORT:
            short_n += 1
            short_hit += 1 if hit else 0
            bucket = '市短'
        elif pool == POOL_OUT:
            out_of_pool += 1
            bucket = '不在池'
        else:
            boundary_or_missing += 1
            bucket = '缺源不计入'

        rows.append({
            'match': str(rec.get('match') or ''),
            'actual': actual,
            'bucket': bucket,
            'missing_source': actual_rec.get('missing_source') or column.get('missing_source') or '',
            # ---- 五个独立字段：位次与差值各自成字段，不与命中率合并 ----------
            # 组内位次 / 差值只来自 `classify_score_pool`（唯一归因入口），缺源时为 None。
            'market_rank': actual_rec.get('rank') if pool in (POOL_HOT, POOL_SHORT) else None,
            'market_diff': actual_rec.get('diff') if pool in (POOL_HOT, POOL_SHORT) else None,
            # 「是否落在市热全列」是**另一个独立布尔**，与「实际比分归属」分开：
            # #5–#7 那种「预测比分落在市短、但不在市热全列」的场次，两者取值本就不同，
            # 合并成一个字段会把「未落在市热全列」误读成「预测未覆盖」。
            'in_hot_column': bool(column.get('hit')) if column.get('eligible') else None,
            'outside_31': bool(actual_rec.get('outside_31')),
            'structural_dash': bool(actual_rec.get('structural_dash')),
            'pick': [
                {'pool': first_rec['pool'], 'score': first,
                 'diff': first_rec.get('diff'),
                 'missing_source': first_rec.get('missing_source') or ''},
                {'pool': second_rec['pool'], 'score': second,
                 'diff': second_rec.get('diff'),
                 'missing_source': second_rec.get('missing_source') or ''},
            ],
            'steps': [
                _candidate_steps(first_rec, 0, actual, first, trace=_candidate_trace(rec, 0)),
                _candidate_steps(second_rec, 1, actual, second, trace=_candidate_trace(rec, 1)),
            ],
            'hit': hit,
            'column_hit': bool(column.get('hit')) if column.get('eligible') else None,
            'verdict': actual_rec.get('verdict') or '',
            # 分歧场特征：第一候选市热 / 第二候选市短（或反向）。
            'group_conflict': (
                (first_rec['pool'] == POOL_HOT and second_rec['pool'] == POOL_SHORT)
                or (first_rec['pool'] == POOL_SHORT and second_rec['pool'] == POOL_HOT)
            ),
        })

    column_pct = (column_hit / column_n * 100.0) if column_n else None
    hot_pct = (hot_hit / hot_n * 100.0) if hot_n else None
    short_pct = (short_hit / short_n * 100.0) if short_n else None
    column_text = ratio_text(column_hit, column_n)
    hot_text = ratio_text(hot_hit, hot_n)
    short_text = ratio_text(short_hit, short_n)
    item_text = ratio_text(item_hit, item_n)
    item_pct = (item_hit / item_n * 100.0) if item_n else None

    # ---- 五个独立字段之「市热组内位次」与「差值」--------------------------
    # 这两项**只统计实际比分落在市热的场次**，各自独立成字段；不参与任何命中率
    # 分母，也不与 4/8（全列）或 0/4（归因）互相替代。缺源的场次不进分母。
    hot_rank_rows = [r for r in rows if r.get('bucket') == '市热' and r.get('market_rank') is not None]
    hot_diff_rows = [r for r in rows if r.get('bucket') == '市热' and r.get('market_diff') is not None]
    rank_avg = (
        round(sum(float(r['market_rank']) for r in hot_rank_rows) / len(hot_rank_rows), 2)
        if hot_rank_rows else None)
    diff_avg = (
        round(sum(float(r['market_diff']) for r in hot_diff_rows) / len(hot_diff_rows), 2)
        if hot_diff_rows else None)

    # ---- 分歧场统计：第一候选市热 / 第二候选市短（或反向）------------------
    conflict_rows = [r for r in rows if r.get('group_conflict')]
    # 两组口径分开数，**不许混**：
    #   * 按比分接近 —— 实际比分是否被任一候选直接命中；
    #   * 按归属接近 —— 实际比分所属池是否与第一候选同池（粗一档的判断）。
    conflict_by_score = sum(1 for r in conflict_rows if r.get('hit'))
    conflict_by_pool = sum(
        1 for r in conflict_rows
        if r.get('bucket') == (r.get('pick') or [{}])[0].get('pool'))

    lines = [
        (
            f'全列命中：{column_text}'
            '（赛果是否落在该场市热组；不在三十一项与无报价的场次不计入）'
        ),
        (
            f'比分归因：市热 {hot_text}｜市短 {short_text}'
            '（市热、市短各一对分子与分母；不在三十一项与边界不计入）'
        ),
        (
            f'项数兑现：{item_text}'
            '（有双边报价的三十一项目录格；不与全列命中、比分归因共用分母）'
        ),
        (
            '市热组内位次: '
            + (f'均值 {rank_avg} 位 / {len(hot_rank_rows)} 场' if hot_rank_rows else '0/0（无可用场次）')
            + '｜差值: '
            + (f'均值 {diff_avg:+.2f} / {len(hot_diff_rows)} 场' if hot_diff_rows else '0/0（无可用场次）')
            + '（两项独立成字段，不进上面三个分母）'
        ),
        f'缺源不计入: {boundary_or_missing} 场｜不在池: {out_of_pool} 场',
    ]
    user_missing: dict[str, int] = {}
    for row in rows:
        if row.get('outside_31'):
            user_missing['不在三十一项'] = user_missing.get('不在三十一项', 0) + 1
            continue
        code = str(row.get('missing_source') or '')
        if code:
            label = _user_missing_label(code)
            user_missing[label] = user_missing.get(label, 0) + 1
    if user_missing:
        detail = '；'.join(f'{label} {user_missing[label]} 场' for label in sorted(user_missing))
        lines.append(f'缺源场次: {detail}')

    return {
        'total': len(rows),
        'market_heat_column_hit': {
            'hit': column_hit, 'denominator': column_n, 'pct': column_pct,
            'text': column_text, 'label': '全列口径',
        },
        'score_attribution_hit': {
            'hot': {'hit': hot_hit, 'denominator': hot_n, 'pct': hot_pct, 'text': hot_text},
            'short': {'hit': short_hit, 'denominator': short_n, 'pct': short_pct, 'text': short_text},
        },
        'item_fulfillment': {
            'hit': item_hit, 'denominator': item_n, 'pct': item_pct, 'text': item_text,
            'label': '项数兑现',
        },
        # 五个独立字段之三/四：市热组内位次与差值（各自成字段，不进命中率分母）。
        'market_heat_rank': {
            'average': rank_avg, 'samples': len(hot_rank_rows),
            'values': [r['market_rank'] for r in hot_rank_rows],
        },
        'market_heat_diff': {
            'average': diff_avg, 'samples': len(hot_diff_rows),
            'values': [r['market_diff'] for r in hot_diff_rows],
        },
        # 分歧场统计（第一候选市热 / 第二候选市短，或反向）：两种接近口径分开数。
        'group_conflict': {
            'matches': len(conflict_rows),
            'by_score_near': conflict_by_score,
            'by_pool_near': conflict_by_pool,
            'labels': [str(r.get('match') or '') for r in conflict_rows],
        },
        'missing_source_counts': missing_counts,
        'boundary_or_missing': boundary_or_missing,
        'out_of_pool': out_of_pool,
        'rows': rows,
        'lines': lines,
    }


def dual_caliber_line(matches: Any) -> str:
    """两条口径压成**一行**但仍是两个独立读数：各自带自己的 `(分子/分母=百分比)`。

    任何报表/日志/推文都能用这一行保证「全列口径」与「比分归因口径」同时出现，
    又不会因为其中一条被省略而让读者把 75.00% 误读成比分命中率。字段名放在
    中文名后的括号里（`市热全列命中率（market_heat_column_hit）`），读者读中文、
    排障认字段，两者都不丢。
    """
    report = build_learning_judgement(matches)
    column = report['market_heat_column_hit']
    score = report['score_attribution_hit']
    item = report['item_fulfillment']
    return (
        f'全列命中：{column["text"]}｜'
        f'比分归因：市热 {score["hot"]["text"]}｜市短 {score["short"]["text"]}｜'
        f'项数兑现：{item["text"]}'
    )


def pick_pool_line(match: Any, indent: str = '  ') -> str:
    """一场比赛的 `pick[0].pool` / `pick[1].pool` 分写一行（两个独立字段）。"""
    report = build_learning_judgement([match])
    if not report['rows']:
        return f'{indent}第一候选归属=缺源｜第二候选归属=缺源（无完场比分）'
    row = report['rows'][0]
    first = row['pick'][0]
    second = row['pick'][1]
    actual_tag = '不在三十一项' if row.get('outside_31') else (
        '—' if row.get('structural_dash') else row['bucket'])
    return (
        f"{indent}{row['match'] or '未命名'}｜实际 {row['actual']} → {actual_tag}｜"
        f"第一候选归属={_visible_group(first['pool'], first.get('diff'))}（{first['score'] or '未形成'}）｜"
        f"第二候选归属={_visible_group(second['pool'], second.get('diff'))}（{second['score'] or '未形成'}）"
    )


def format_learning_judgement_lines(matches: Any, indent: str = '  ') -> list[str]:
    """报告出口：两条口径**同时**出现，逐场 `pick[0].pool` / `pick[1].pool` 分写。

    缺源的场次不印组内第几位、不印差值、不印命中结论——只印原因码与「缺源不计入」。
    """
    report = build_learning_judgement(matches)
    out = [f'{indent}【学习研判·双口径】']
    for line in report['lines']:
        out.append(f'{indent}{line}')
    if not report['rows']:
        out.append(
            f'{indent}逐场归属（第一候选归属／第二候选归属分列）: '
            '无可归因场次（无完场比分）')
        return out
    out.append(f'{indent}逐场归属（第一候选归属／第二候选归属分列）:')
    for row in report['rows']:
        first = row['pick'][0]
        second = row['pick'][1]
        if row.get('outside_31'):
            actual_tag = '不在三十一项'
        elif row.get('structural_dash'):
            actual_tag = '—'
        else:
            actual_tag = row['bucket']
        bits = [
            f"{row['match'] or '未命名'}｜实际 {row['actual']} → {actual_tag}",
            f"第一候选 {first['score'] or '未形成'} 归属{_visible_group(first['pool'], first.get('diff'))}（第一候选归属）",
            f"第二候选 {second['score'] or '未形成'} 归属{_visible_group(second['pool'], second.get('diff'))}（第二候选归属）",
        ]
        if row.get('outside_31'):
            bits.append('不在三十一项，不进市热/市短分母')
        elif row.get('missing_source'):
            bits.append(f"缺源不计入（{_user_missing_label(str(row['missing_source']))}）")
        else:
            bits.append('命中实际比分' if row['hit'] else '未中实际比分')
        out.append(f'{indent}  ' + '｜'.join(bits))
        for step in row['steps']:
            out.append(
                f"{indent}    第{step['step_no']}步 {step['step_name']}："
                f"{step['action']}｜{step['reason']}"
            )
    return out


def _history_for_training(info: dict[str, Any], history: Any) -> dict[str, Any]:
    """把本场并进训练历史。调用方没给历史时读 HISTORY_FILE，读不到就只训本场。"""
    merged: dict[str, Any] = {}
    if isinstance(history, dict):
        merged = {str(key): value for key, value in history.items() if isinstance(value, dict)}
    else:
        hist_path = os.environ.get('HISTORY_FILE', 'match_history.json')
        if os.path.exists(hist_path):
            try:
                with open(hist_path, encoding='utf-8') as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    merged = {
                        str(key): value for key, value in loaded.items()
                        if isinstance(value, dict)
                    }
            except (OSError, json.JSONDecodeError):
                merged = {}
    fid = str(info.get('fixture_id') or info.get('id') or '').strip() or '_current'
    previous = merged.get(fid) if isinstance(merged.get(fid), dict) else {}
    row = dict(previous)
    row.update(info)
    merged[fid] = row
    return merged


def learn_match_after_result(
    info: Any,
    history: Any = None,
    save: bool = True,
) -> dict[str, Any]:
    """完场单场入口：四列齐全才入训练集，缺列点名，不填默认盘口或 λ。"""
    if not isinstance(info, dict):
        return {
            'ok': False,
            'sample_count': 0,
            'feature_count': 0,
            'actual_score': None,
            'admitted': False,
            'missing': ['lam_h', 'lam_a', 'ou_line', 'ah_line'],
            'reason': '无比分记录',
        }
    cols = resolve_training_columns(info)
    parsed = _parse_completed_score(info)
    missing = list(cols.get('missing') or [])
    pack: dict[str, Any] = {
        'ok': True,
        'sample_count': 1 if parsed is not None else 0,
        'feature_count': 0,
        'actual_score': info.get('actual_score'),
        'admitted': False,
        'missing': missing,
        'training_columns': {
            'lam_h': cols.get('lam_h'),
            'lam_a': cols.get('lam_a'),
            'ou_line': cols.get('ou_line'),
            'ah_line': cols.get('ah_line'),
        },
        'api_used': cols.get('api_used'),
    }
    if parsed is None:
        pack['ok'] = False
        pack['reason'] = '无比分'
        return pack
    if cols.get('api_used') is False:
        pack['reason'] = '本场未用接口，不入训练集'
        pack['missing'] = missing or ['api_football']
        return pack
    if missing:
        pack['reason'] = '训练契约缺列'
        return pack
    # 四列都是本场实测：写回记录，后续按同一契约复训时不再丢列。
    info['lam_h'] = cols['lam_h']
    info['lam_a'] = cols['lam_a']
    info['ou_line'] = cols['ou_line']
    info['ah_line'] = cols['ah_line']
    info['asian_handicap'] = cols['ah_line']
    bundle = train_from_history(_history_for_training(info, history), save=save)
    pack['admitted'] = True
    pack['feature_count'] = len(TRAINING_FEATURE_NAMES)
    pack['trained'] = bool(bundle.get('trained'))
    pack['train_rows'] = int(bundle.get('rows') or 0)
    pack['model_type'] = bundle.get('model_type')
    pack['reason'] = 'admitted'
    return pack


def train_daily_poisson(force: bool = True) -> tuple[bool, str, int, int]:
    hist_path = os.environ.get('HISTORY_FILE', 'match_history.json')
    history = {}
    if os.path.exists(hist_path):
        try:
            with open(hist_path, encoding='utf-8') as fh:
                history = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"   ⚠️ [ML引擎] 历史样本读取失败，使用空样本: {type(exc).__name__}")
            history = {}
    bundle = train_from_history(history, save=True)
    return bool(bundle.get('trained')), str(bundle.get('model_type') or 'poisson_mean'), int(bundle.get('rows') or 0), 4


# --------------------------------------------------------------------------- #
# 【1】命中/未命中主因 ·【1b】逐场批判性成因解析
# 【2】机器学习与研判对照 ·【4】下周操作建议
#
# 这四块是研判原文里 A–D（双口径分栏 / 缺源不补造 / 逐场分写）**之外**的部分。
# 它们只**读** `build_learning_judgement` 的读数：不重算任何口径、不改判据、
# 不改落盘。分母仍是那两个，组仍由 `split_hot_short` 切，缺源仍只记不计入。
#
# 一条硬规则贯穿全块：**没有对照记录就说「0 场对照记录」，绝不补造。**
# 研判原文【2】逐条都是「底稿未给出可对照结果，不能补造比分（0场对照记录）」，
# 把缺数写成一个数就是把「没取到」打扮成「取到了」。
# --------------------------------------------------------------------------- #

#: 主因最多几条（研判原文【1】的标题写死「3条内」）。
LEARNING_MAX_MAIN_CAUSES = 3
#: 主因少于这个条数时**不硬凑**：有几条写几条。
#: 留这个常量是为了让「不硬凑」这件事在代码里有名字，而不是散在注释里。
LEARNING_MIN_MAIN_CAUSES = 1

#: 【4】的条数下限/上限（用户要求 2–4 条）。
LEARNING_NEXT_ACTIONS_MIN = 2
LEARNING_NEXT_ACTIONS_MAX = 4

_CN_ORDINAL = {1: '一', 2: '二', 3: '三', 4: '四'}


def _cn_ordinal(n: int) -> str:
    """1/2/3 → 一/二/三（研判原文写「主因一 / 主因二」）。"""
    return _CN_ORDINAL.get(int(n), str(n))


def _score_rank_detail(actual: str, pack: dict[str, Any]) -> dict[str, Any]:
    """实际比分的**组内位次与差值**——只走 `classify_score_pool`。

    `classify_score_pool` 内部问 `attribute_actual_score`（再走 `split_hot_short`），
    是全仓唯一的归因入口。这里**不自己算差、不排第二份名次**：两处各算一次，
    迟早在某个取整口径上分叉。

    无 31 表时 `classify_score_pool` 给 `pool=缺源` + `missing_source=no_31_pack`，
    这里就把 `rank` / `diff` 留空 —— **绝不补造名次与差值**。
    """
    out = classify_score_pool(actual, pack=pack)
    missing = str(out.get('missing_source') or '')
    rank = out.get('rank')
    diff = out.get('diff')
    if missing or out.get('pool') == POOL_MISSING:
        return {'pool': POOL_MISSING, 'missing_source': missing or MISSING_NO_PACK,
                'rank': None, 'diff': None, 'quote': ''}
    if rank is None:
        return {
            'pool': str(out.get('pool') or ''),
            'missing_source': '',
            'rank': None,
            'diff': diff,
            'quote': f'实际 {actual} 落在{out.get("pool")}（组内位次未取到）',
        }
    diff_text = f'{float(diff):+.2f}' if isinstance(diff, (int, float)) else '未取到'
    return {
        'pool': str(out.get('pool') or ''),
        'missing_source': '',
        'rank': rank,
        'diff': diff,
        'quote': f'实际 {actual} 落在{out.get("pool")}第 {rank} 位（差 {diff_text}）',
    }


def _ml_pick_of(rec: dict[str, Any]) -> str:
    """本场是否落过机器学习首选。没有就是空串——**不拿研判比分顶替**。"""
    ml = rec.get('ml_prediction')
    if not isinstance(ml, dict):
        return ''
    return str(ml.get('preferred_score') or '').strip()


def build_learning_diagnosis(matches: Any) -> dict[str, Any]:
    """【1】【1b】【2】【4】四块读数。纯函数，additive，只读不产。

    入参与 `build_learning_judgement` 同一份（记录列表）。四块的数字**全部**取自
    `build_learning_judgement(matches)` 的返回值，不新造第二份口径。

    返回固定键：

      * `main_causes`     ：主因（≤3 条），每条 `{title, detail, numbers}`；
      * `critical_causes` ：逐场成因解析（位次/差值/缺源，缺源不补造）；
      * `ml_comparison`   ：ML 与研判的对照，逐项写明「有几场对照记录」；
      * `next_actions`    ：下周操作建议（2–4 条），由缺源计数与分母规模导出；
      * `lines`           ：上述四块的正文行。
    """
    judgement = build_learning_judgement(matches)
    items = list(matches or []) if not isinstance(matches, dict) else list(matches.values())
    rows = list(judgement.get('rows') or [])
    column = judgement.get('market_heat_column_hit') or {}
    score_hit = judgement.get('score_attribution_hit') or {}
    hot_part = score_hit.get('hot') or {}
    short_part = score_hit.get('short') or {}
    missing_counts: dict[str, int] = dict(judgement.get('missing_source_counts') or {})
    boundary_or_missing = int(judgement.get('boundary_or_missing') or 0)
    out_of_pool = int(judgement.get('out_of_pool') or 0)
    total = int(judgement.get('total') or 0)

    column_text = str(column.get('text') or ratio_text(0, 0))
    column_n = int(column.get('denominator') or 0)
    hot_text = str(hot_part.get('text') or ratio_text(0, 0))
    hot_n = int(hot_part.get('denominator') or 0)
    short_text = str(short_part.get('text') or ratio_text(0, 0))
    short_n = int(short_part.get('denominator') or 0)

    # ---- 【1b】逐场成因：位次与差值只在实际比分那一侧给 ---------------------
    critical: list[dict[str, Any]] = []
    for rec, row in zip(items, rows):
        if not isinstance(rec, dict):
            continue
        actual = str(row.get('actual') or '')
        detail = _score_rank_detail(actual, _match_pack(rec)) if actual else {
            'pool': POOL_MISSING, 'missing_source': MISSING_NO_SCORE,
            'rank': None, 'diff': None, 'quote': '',
        }
        picks = list(row.get('pick') or [])
        first = picks[0] if picks else {}
        second = picks[1] if len(picks) > 1 else {}
        if actual and not detail['quote']:
            if _score_outside_catalog(actual):
                detail['quote'] = f'实际 {actual} 不在三十一项：不给组内位次与差值'
            else:
                reason = _user_missing_label(str(detail['missing_source'] or MISSING_NO_PACK))
                detail['quote'] = f'实际 {actual} 缺源（{reason}）：不给组内位次与差值'
        critical.append({
            'match': str(row.get('match') or ''),
            'actual': actual,
            'bucket': str(row.get('bucket') or ''),
            'missing_source': str(row.get('missing_source') or '') or detail['missing_source'],
            'rank': detail['rank'],
            'diff': detail['diff'],
            'rank_quote': detail['quote'],
            'first_score': str(first.get('score') or ''),
            'first_pool': str(first.get('pool') or ''),
            'first_diff': first.get('diff'),
            'second_score': str(second.get('score') or ''),
            'second_pool': str(second.get('pool') or ''),
            'second_diff': second.get('diff'),
            'hit': bool(row.get('hit')),
        })

    # ---- 【1】主因（≤3 条；有几条写几条，不硬凑）-------------------------
    main_causes: list[dict[str, Any]] = []
    if column_n:
        main_causes.append({
            'title': '方向组别可见，但精确比分兑现弱',
            'detail': (
                f'全列口径 {column_text} 说明赛果确实落在市热组，'
                f'但比分归因口径只有 市热 {hot_text}、市短 {short_text}；'
                '两个候选覆盖到实际比分的场次极少。'
            ),
            'numbers': {
                'market_heat_column_hit': column_text,
                'score_attribution_hot': hot_text,
                'score_attribution_short': short_text,
            },
        })
    if hot_n or short_n:
        sparse: list[str] = []
        if hot_n <= 3:
            sparse.append(f'市热比分分母仅 {hot_n}')
        if short_n <= 1:
            sparse.append(f'市短比分分母仅 {short_n}')
        main_causes.append({
            'title': '细分组可计入样本少，全列命中率不能当比分命中率',
            'detail': (
                f'市热比分分母 {hot_n}、市短比分分母 {short_n}'
                + (f"（{'；'.join(sparse)}）" if sparse else '')
                + f'；全列 {column_text} 与比分归因 {hot_text}、{short_text} 分母不同，'
                '不得互相替代。'
            ),
            'numbers': {
                'hot_denominator': hot_n,
                'short_denominator': short_n,
                'column_denominator': column_n,
            },
        })
    if len(main_causes) < LEARNING_MAX_MAIN_CAUSES and (boundary_or_missing or out_of_pool):
        main_causes.append({
            'title': '缺赔/边界与不在池场次必须单列，逐场采纳/丢弃步骤需展开',
            'detail': (
                f'缺源不计入 {boundary_or_missing} 场、不在池 {out_of_pool} 场，'
                '这些场次不进任何分母；逐场采纳/丢弃已按候选分写，'
                '但缺 31 项赔率差的场次给不出组内位次。'
            ),
            'numbers': {
                'boundary_or_missing': boundary_or_missing,
                'out_of_pool': out_of_pool,
                'missing_source_counts': dict(missing_counts),
            },
        })
    main_causes = main_causes[:LEARNING_MAX_MAIN_CAUSES]
    no_cause_reason = ''
    if not main_causes:
        # 不硬凑：一场可用读数都没有时，明说推不出来。
        no_cause_reason = '本批无可用对照场次，主因无法从数据推出，不补造'

    # ---- 【2】ML 与研判对照：有几场对照记录就说几场 -----------------------
    bundle = load_bundle()
    if bundle:
        trained = bool(bundle.get('trained'))
        sample_count = int(bundle.get('rows') or bundle.get('sample_count') or 0)
        feature_count = int(bundle.get('feature_count') or 0)
        bundle_missing = ''
    else:
        trained = False
        sample_count = 0
        feature_count = 0
        bundle_missing = 'no_bundle'

    compared = ml_hit = judge_hit = divergent = ml_closer = judge_closer = 0
    for rec, entry in zip(items, critical):
        if not isinstance(rec, dict) or not entry.get('actual'):
            continue
        ml_score = _ml_pick_of(rec)
        if not ml_score:
            continue
        compared += 1
        judge_first = str(entry.get('first_score') or '')
        if ml_score != judge_first:
            divergent += 1
        ml_ok = ml_score == entry['actual']
        judge_ok = judge_first == entry['actual']
        ml_hit += 1 if ml_ok else 0
        judge_hit += 1 if judge_ok else 0
        if ml_ok and not judge_ok:
            ml_closer += 1
        elif judge_ok and not ml_ok:
            judge_closer += 1

    # 没有落盘机器学习首选（对照 0 场）不得写训练成功。
    # 样本过少的例子：20 条、4 个特征、对照 0 场，不更新方向。
    too_small = compared == 0 or (sample_count <= 20 and feature_count <= 4 and compared == 0)
    updates_direction = compared > 0 and not too_small
    if compared == 0:
        if not bundle:
            train_text = '未形成（没有训练包）；样本 0 条；特征 0 个；对照 0 场'
        else:
            train_text = (
                f'未形成；样本 {sample_count} 条；特征 {feature_count} 个；对照 0 场'
            )
    elif trained:
        train_text = f'训练成功；样本 {sample_count} 条；特征 {feature_count} 个；对照 {compared} 场'
    else:
        train_text = f'训练未成功；样本 {sample_count} 条；特征 {feature_count} 个；对照 {compared} 场'

    if compared == 0:
        conclusion = (
            '本批 0 场对照记录：没有任何场次落过机器学习的第一候选，'
            '不给「机器学习命中」结论，也不补造比分。'
        )
    elif divergent == 0:
        conclusion = (
            f'{compared} 场对照中机器学习与研判的第一候选完全一致，'
            '无分歧场次可判谁更接近实际（0 场分歧记录）。'
        )
    else:
        conclusion = (
            f'{compared} 场对照中 {divergent} 场分歧；'
            f'机器学习更接近 {ml_closer} 场、研判更接近 {judge_closer} 场。'
        )

    ml_comparison = {
        'trained': trained,
        'sample_count': sample_count,
        'feature_count': feature_count,
        'bundle_missing_reason': bundle_missing,
        'train_text': train_text,
        'updates_direction': updates_direction,
        'compared_matches': compared,
        'ml_hit': ml_hit,
        'judgement_hit': judge_hit,
        'divergent_matches': divergent,
        'ml_closer': ml_closer,
        'judgement_closer': judge_closer,
        'conclusion': conclusion,
    }

    # ---- 【4】下周操作建议：由缺源计数与分母规模导出（2–4 条）-------------
    next_actions: list[str] = []
    if missing_counts:
        named = []
        for code, n in sorted(missing_counts.items()):
            if code == MISSING_BOUNDARY_ODDS and any(
                _score_outside_catalog(entry.get('actual')) for entry in critical
                if entry.get('missing_source') == code
            ):
                named.append(f'不在三十一项 {n} 场')
            else:
                named.append(f'{_user_missing_label(code)} {n} 场')
        codes = '、'.join(named)
        next_actions.append(
            f'先补齐三十一项赔率差与组内排序源：本批缺源为 {codes}；'
            '补齐之前这些场次只记「缺源不计入」，不并入命中率。'
        )
    else:
        next_actions.append(
            '本批全部场次都有 31 项赔率差，可继续按组内位次与差值量化提前程度。'
        )
    if hot_n <= 3 or short_n <= 1:
        next_actions.append(
            f'继续累积可分栏样本：市热比分分母 {hot_n}、市短比分分母 {short_n}，'
            '样本未过 5 场前不对外发布比分命中率。'
        )
    next_actions.append(
        '逐场强制记录第一/第二候选各自的市热或市短归属与采纳/丢弃步号，'
        '赛后只补归属与步号，不补造比分。'
    )
    if compared == 0:
        next_actions.append(
            '机器学习对照需先在赛前落盘机器学习首选；'
            '未落盘前对照恒为 0 场，不拿研判比分顶替，也不记成已训完。'
        )
    next_actions = next_actions[:LEARNING_NEXT_ACTIONS_MAX]
    # 用户 2026-12-11：不许为了凑条数补一句与场次无关的固定话术。原来这里的
    # `while len(next_actions) < MIN: append('继续按双口径分栏复算…')` 正是
    # 「不管哪场都印同一句」的固化填充；现在条数由本场真实缺源/分母决定，
    # 少就是少。

    # ---- 正文行 ---------------------------------------------------------
    lines: list[str] = ['【1】命中/未命中主因（3条内）']
    if no_cause_reason:
        lines.append(no_cause_reason)
    for idx, cause in enumerate(main_causes, 1):
        lines.append(f'主因{_cn_ordinal(idx)}：{cause["title"]}。{cause["detail"]}')
    lines.append('【1b】实际比分批判性成因解析')
    # 这句只许在**整张 31 表都没取到**时说。
    #
    # 判据必须是「全部场次的缺源码都是 no_31_pack」，不能写成「全部场次都有缺源码」：
    # `missing_boundary_odds`（表在、只是该比分缺价）与 `no_31_pack`（整表没取到）
    # 是两个原因，混成一个会让「本场有 31 表、只是 6-1 不在 31 项里」的场次
    # 被打上「底稿无可用 31 项赔率差」——那句话对它是假的（实测复现过）。
    missing_codes = {str(entry.get('missing_source') or '') for entry in critical}
    if critical and missing_codes == {MISSING_NO_PACK}:
        lines.append(
            '底稿无可用 31 项赔率差，无法给出每场「差多少、第几位」；'
            '缺的是 31 项赔率差与组内排序源。'
        )
    elif MISSING_NO_PACK in missing_codes and len(missing_codes) > 1:
        # 混合场景：有的场次整表没取到、有的只是该比分不在目录或没有报价。分开说。
        others = []
        for entry in critical:
            code = str(entry.get('missing_source') or '')
            if not code or code == MISSING_NO_PACK:
                continue
            if _score_outside_catalog(entry.get('actual')):
                others.append('不在三十一项')
            else:
                others.append(_user_missing_label(code))
        lines.append(
            '部分场次无三十一项全表，另一些场次'
            + '、'.join(sorted(set(others)) or ['没有报价'])
            + '；两类都不给组内位次与差值，且互不替代。'
        )
    for entry in critical:
        hit_text = '命中' if entry.get('hit') else '未命中'
        lines.append(
            f"{entry.get('match') or '未命名'}｜{entry.get('rank_quote') or entry.get('bucket')}｜"
            f"第一候选 {entry.get('first_score') or '未形成'} 归属{_visible_group(str(entry.get('first_pool') or ''), entry.get('first_diff'))}"
            f"｜第二候选 {entry.get('second_score') or '未形成'} 归属{_visible_group(str(entry.get('second_pool') or ''), entry.get('second_diff'))}"
            f'｜{hit_text}'
        )
    lines.append('【2】机器学习与研判对照')
    lines.append(f'{train_text}；对照 {compared} 场。')
    lines.append(conclusion)
    lines.append('【4】下周操作建议')
    for action in next_actions:
        lines.append(f'- {action}')

    return {
        'total': total,
        'main_causes': main_causes,
        'main_cause_gap_reason': no_cause_reason,
        'critical_causes': critical,
        'ml_comparison': ml_comparison,
        'next_actions': next_actions,
        'lines': lines,
    }


#: 三层召回的口径名 —— 名字本身就是口径，不许互相解释、不许合并。
#:
#: 2026-12-09 查清的事实（004 深审 §8 定案）：报告里说的「系统顺位前 8」是
#: `build_probability_rankings` 的**纯泊松概率排序**（落盘为 `top15_scores`），
#: 而第一/第二候选来自**候选池排名**（`candidate_pool_ranking`）。**这是两个不同的名单**：
#: 004 的 0-0 不在泊松 top8 却在候选池里并成为第二候选；002 的 3-2 在泊松第 7
#: 却没能进候选。所以三层必须分开记，任何一层都不能用来说明另一层。
RECALL_L1_NAME = 'poisson_top8_recall'        # L1 泊松 top8 召回
RECALL_L2_NAME = 'candidate_pool_recall'      # L2 候选池召回
RECALL_L3_NAME = 'hit'                        # L3 命中（第一/第二候选命中实际）

RECALL_L1_LABEL = 'L1 泊松 top8 召回'
RECALL_L2_LABEL = 'L2 候选池召回'
RECALL_L3_LABEL = 'L3 命中'

#: 候选池排名在历史记录里的键名（候选池顺序，按优先次序尝试）。
KNOCKOUT_RANKING_KEYS: tuple[str, ...] = (
    'candidate_pool_ranking', 'knockout_ranking', 'engine_ranking',
)


def _top8_scores(rec: dict[str, Any]) -> list[str]:
    """泊松 top8（L1 的分子来源）：`top15_scores` 前 8 项。

    这个列表是 `build_probability_rankings` 的产物（纯泊松概率降序），
    **不是**候选池排名的顺序，两者不可互换。
    """
    out: list[str] = []
    for item in list(rec.get('top15_scores') or [])[:8]:
        token = item[0] if isinstance(item, (list, tuple)) and item else item
        text = str(token or '').replace(':', '-').strip()
        if text:
            out.append(text)
    return out


def _knockout_pool(rec: dict[str, Any]) -> list[str]:
    """候选池排名的顺序（L2 的分子来源）。取不到时返回空 list。

    **取不到就是取不到**：调用方必须据此把 L2 记成 `not_available`，不许拿
    L1（泊松 top8）或 L3（两个候选）顶替 —— 那正是「两个名单被混成一个」的病根。

    查找顺序：记录顶层 → `anomaly_payload`。两处都没有就是「本场没落盘
    候选池顺序」，不是「池里没有这个比分」。
    """
    containers: list[dict[str, Any]] = [rec]
    payload = rec.get('anomaly_payload')
    if isinstance(payload, dict):
        containers.append(payload)
    for container in containers:
        for key in KNOCKOUT_RANKING_KEYS:
            value = container.get(key)
            if not isinstance(value, (list, tuple)) or not value:
                continue
            out: list[str] = []
            for item in value:
                token = item[0] if isinstance(item, (list, tuple)) and item else item
                if isinstance(token, dict):
                    token = token.get('score')
                text = str(token or '').replace(':', '-').strip()
                if text:
                    out.append(text)
            if out:
                return out
    return []


class RecallLayers:
    """一场比赛的三层召回读数。每层各自 `hit/denominator/text`，互不替代。

    不用 `@dataclass`（理由同 pipeline：反证测试把源码 `exec` 到未注册进
    `sys.modules` 的模块对象里，dataclass 解析注解会 `AttributeError`）。
    """

    def __init__(self, *, match: Any = '', actual: Any = '') -> None:
        self.match = str(match or '')
        self.actual = str(actual or '')
        self.poisson_top8_hit = None
        self.poisson_top8_rank = None
        self.candidate_pool_hit = None
        self.candidate_pool_rank = None
        self.candidate_pool_missing_reason = ''
        self.hit = None
        self.hit_candidate = ''


def build_recall_layers(matches: Any) -> dict[str, Any]:
    """三层召回统计：L1 泊松 top8 / L2 候选池 / L3 命中，**各带自己的分母**。

    这三层的分母相同（都是「有实际比分的场次数」），但**分子来源不同**，
    所以任何一层都不能用来说明另一层：

      * L1 问的是「泊松排序前 8 有没有它」；
      * L2 问的是「候选池有没有它」；
      * L3 问的是「第一/第二候选有没有它」。

    002（维京 3-2）：L1 有（第 7）、L2 有、L3 无 —— 「池里有，没选」。
    004（罗马 0-0）：L1 无、L2 有、L3 有 —— 「泊松没有，候选池有，选上了」。
    两场合起来正是两种相反的失效，只看 L3 会把它们混成一类。
    """
    items = list(matches or []) if not isinstance(matches, dict) else list(matches.values())
    layers: list[RecallLayers] = []
    l1_hit = l2_hit = l3_hit = 0
    l1_n = l2_n = l3_n = 0
    l2_unavailable = 0
    for rec in items:
        if not isinstance(rec, dict):
            continue
        actual = str(rec.get('actual_score') or '').replace(' (进行中)', '').replace(':', '-').strip()
        if not actual or actual in ('➖', '⟖', '?', '无'):
            continue
        first = _first_score(rec)
        second = _second_score(rec)
        top8 = _top8_scores(rec)
        pool = _knockout_pool(rec)

        entry = RecallLayers(match=str(rec.get('match') or ''), actual=actual)
        # L1
        if top8:
            l1_n += 1
            entry.poisson_top8_hit = actual in top8
            entry.poisson_top8_rank = (top8.index(actual) + 1) if actual in top8 else None
            l1_hit += 1 if entry.poisson_top8_hit else 0
        else:
            entry.poisson_top8_hit = None
        # L2
        if pool:
            l2_n += 1
            entry.candidate_pool_hit = actual in pool
            entry.candidate_pool_rank = (pool.index(actual) + 1) if actual in pool else None
            l2_hit += 1 if entry.candidate_pool_hit else 0
        else:
            entry.candidate_pool_hit = None
            entry.candidate_pool_missing_reason = 'knockout_ranking_not_persisted'
            l2_unavailable += 1
        # L3
        if actual in {first, second} and actual:
            l3_n += 1
            entry.hit = True
            entry.hit_candidate = '第一候选' if actual == first else '第二候选'
            l3_hit += 1
        elif first or second:
            l3_n += 1
            entry.hit = False
        else:
            entry.hit = None
        layers.append(entry)

    def _blk(hit: int, n: int, name: str) -> dict[str, Any]:
        return {'name': name, 'hit': hit, 'denominator': n, 'text': ratio_text(hit, n)}

    l2_text = (
        ratio_text(l2_hit, l2_n) if l2_n
        else f'0/0=—（{l2_unavailable} 场未落盘候选池顺序，不拿 L1/L3 顶替）')
    lines = [
        (
            f'{RECALL_L1_LABEL}（{RECALL_L1_NAME}）: {ratio_text(l1_hit, l1_n)}'
            '（实际比分是否出现在泊松概率排序前 8；来源 top15_scores）'
        ),
        (
            f'{RECALL_L2_LABEL}（{RECALL_L2_NAME}）: {l2_text}'
            '（实际比分是否出现在候选池；与 L1 是两个不同名单，不可互换）'
        ),
        (
            f'{RECALL_L3_LABEL}（{RECALL_L3_NAME}）: {ratio_text(l3_hit, l3_n)}'
            '（实际比分是否等于第一或第二候选）'
        ),
    ]
    return {
        'l1_poisson_top8': _blk(l1_hit, l1_n, RECALL_L1_NAME),
        'l2_candidate_pool': {'name': RECALL_L2_NAME, 'hit': l2_hit, 'denominator': l2_n,
                              'text': l2_text, 'unavailable': l2_unavailable},
        'l3_hit': _blk(l3_hit, l3_n, RECALL_L3_NAME),
        'rows': [
            {
                'match': e.match, 'actual': e.actual,
                'poisson_top8_hit': e.poisson_top8_hit,
                'poisson_top8_rank': e.poisson_top8_rank,
                'candidate_pool_hit': e.candidate_pool_hit,
                'candidate_pool_rank': e.candidate_pool_rank,
                'candidate_pool_missing_reason': e.candidate_pool_missing_reason,
                'hit': e.hit, 'hit_candidate': e.hit_candidate,
            }
            for e in layers
        ],
        'lines': lines,
    }


#: 大小球口径 —— 两种算法**并列印出**，绝不只印一个。
#:
#: 官方基线写 4/8=50.00%，但按八份报告原文逐场核出 2/8=25.00%。差异来源未定，
#: 所以这里同时算两种口径，报告里两数并列 + 标注「口径待确认」：
#:   * `predicted_direction`：记录里落盘的预测方向（大/小）vs 实际总球相对盘口；
#:   * `first_candidate_score`：第一候选比分总球 vs 盘口线（r16 三格同源口径）。
OU_CALIBER_PREDICTED = 'predicted_direction'
OU_CALIBER_FIRST_SCORE = 'first_candidate_score'

#: 大球偏好的保护条件：预测为「大」时，若盘口线偏低且总进球分布上沿不占优，
#: 必须回落到「小」。`OU_SMALL_PROTECT_MAX_LINE` 是保护线，不靠 λ 抬权重。
OU_SMALL_PROTECT_MAX_LINE = 2.5
OU_OVER_BIAS_WARN_RATIO = 0.75


def _goals_of(score: Any) -> int | None:
    """比分 → 总进球。复用管线唯一实现 `_parse_score_goals`，缺就是 None。"""
    token = str(score or '').strip()
    if not token:
        return None
    from blade_deepseek_pipeline import _parse_score_goals as _impl

    return _impl(token)


def ou_verdict_guarded(over_prob: Any = None, line: Any = None,
                       top_region_mass: Any = None) -> dict[str, Any]:
    """大小球不由盘口线或分布另判。调用方改读接口总进球。"""
    del over_prob, line, top_region_mass
    return {
        'available': False, 'verdict': '', 'reason': '接口大小球未取到',
        'over_prob': None, 'line': None, 'top_region_mass': None, 'protected': False,
    }


def build_ou_audit(matches: Any) -> dict[str, Any]:
    """大小球逐场可审计明细 + 两种口径的合计（4/8 与 2/8 并列，不只印一个）。

    用户 2026-09 §5：官方基线 4/8 与逐场核出的 2/8 不一致，差异来源未定。
    在查清之前，两个数**并列印出**并注明「口径待确认」，不许只印一个；
    同时统计「预测为大」的场次数，用来暴露系统性大球偏好。
    """
    items = list(matches or []) if not isinstance(matches, dict) else list(matches.values())
    rows: list[dict[str, Any]] = []
    pred_hit = pred_n = score_hit = score_n = 0
    over_predicted = 0
    for rec in items:
        if not isinstance(rec, dict):
            continue
        actual = str(rec.get('actual_score') or '').replace(' (进行中)', '').replace(':', '-').strip()
        if not actual:
            continue
        goals = _goals_of(actual)
        if goals is None:
            continue
        line = rec.get('ou_line')
        try:
            ln = float(line) if line is not None and not isinstance(line, bool) else None
        except (TypeError, ValueError, OverflowError):
            ln = None
        pred = str(rec.get('big_small') or rec.get('predicted_ou') or '').strip()
        if '大' in pred:
            pred = '大'
            over_predicted += 1
        elif '小' in pred:
            pred = '小'
        else:
            pred = ''
        # 口径 A：预测方向 vs 实际（相对盘口）
        pred_verdict = ''
        if ln is not None and pred:
            pred_verdict = '大' if goals > ln else ('小' if goals < ln else '走')
        a_ok = bool(pred and pred_verdict and pred == pred_verdict)
        if pred and pred_verdict:
            pred_n += 1
            pred_hit += 1 if a_ok else 0
        # 口径 B：第一候选比分总球 vs 盘口（r16 三格同源）
        first = _first_score(rec)
        first_goals = _goals_of(first) if first else None
        b_ok = bool(first_goals is not None and ln is not None
                    and (('大' if first_goals > ln else ('小' if first_goals < ln else '走')) == pred))
        if first_goals is not None and ln is not None and pred:
            score_n += 1
            score_hit += 1 if b_ok else 0
        rows.append({
            'match': str(rec.get('match') or ''), 'actual': actual, 'total_goals': goals,
            'line': ln, 'predicted': pred, 'actual_vs_line': pred_verdict,
            'hit_predicted_direction': a_ok if (pred and pred_verdict) else None,
            'first_candidate': first, 'hit_first_candidate_score': b_ok if (first_goals is not None and ln is not None and pred) else None,
        })
    total = len(rows)
    over_ratio = (over_predicted / total) if total else 0.0
    lines = [
        f'大小球命中（口径 A 预测方向 vs 实际，{OU_CALIBER_PREDICTED}）: {ratio_text(pred_hit, pred_n)}',
        f'大小球命中（口径 B 第一候选比分总球 vs 盘口，{OU_CALIBER_FIRST_SCORE}）: {ratio_text(score_hit, score_n)}',
        (f'两口径不一致：官方基线记 4/8=50.00%，逐场核出 {pred_hit}/{pred_n}'
         f'（{ratio_text(pred_hit, pred_n)}）—— **口径待确认**，两数并列，不擅自选一个'),
        (f'大球偏好检查：本批预测「大」{over_predicted}/{total} 场'
         f'（{over_ratio*100:.2f}%），'
         + ('存在系统性大球偏好，须由盘口线与总进球分布推出、禁止默认大球'
            if over_ratio >= OU_OVER_BIAS_WARN_RATIO else '未触发大球偏好告警')),
    ]
    return {
        'total': total,
        'predicted_direction': {'hit': pred_hit, 'denominator': pred_n,
                                'text': ratio_text(pred_hit, pred_n),
                                'name': OU_CALIBER_PREDICTED},
        'first_candidate_score': {'hit': score_hit, 'denominator': score_n,
                                  'text': ratio_text(score_hit, score_n),
                                  'name': OU_CALIBER_FIRST_SCORE},
        'over_predicted': over_predicted,
        'over_ratio': over_ratio,
        'caliber_unconfirmed': pred_hit != score_hit,
        'rows': rows,
        'lines': lines,
    }


def format_learning_diagnosis_lines(matches: Any, indent: str = '  ') -> list[str]:
    """【1】【1b】【2】【4】四块的报告出口（供复盘/学习报告渲染）。"""
    diagnosis = build_learning_diagnosis(matches)
    return [f'{indent}{line}' for line in diagnosis['lines']]


# --------------------------------------------------------------------------- #
# 概率面留痕守卫（ProbSharePersistenceGuard）与自适应权重学习器
#
# 这一段属**赛后**路径（`ReviewInputs`）：用实际结果调权重不是后视泄漏，
# 前提是「样本内拟合、样本外应用」。赛前选号路径不得引用本段任何符号。
#
# 2026-12-09 审核修掉的五个缺陷，逐个在代码里有对应常量与注释：
#   1. `signal_hit["high_total"][3/3]` → KeyError（`3/3` 是浮点 1.0）；
#   2. `prob_face` 零权重被 `min_w` 悄悄抬回 0.05（8/8 未落盘仍占 5.13%）；
#   3. 市短分母 3/3 应为 3/4（台账 06 被摘出分母）；
#   4. 市热 0/4 与市短 3/4 被选号偏差混杂，不能直接调市场面权重；
#   5. `direction_face` 净零是两个单样本桶精确抵消，不是「没信号」。
# --------------------------------------------------------------------------- #
#: 落盘状态：份额与降幅**都**落盘才算「有概率面」。
PROB_FACE_AVAILABLE = 'available'
PROB_FACE_NOT_PERSISTED = 'not_persisted'

#: `normalize_missing` 的缺失原因码。与 #126 的 `missing_source` 同一套命名风格，
#: 目的就是不让「字符串拼错」静默失效。
MISSING_PROB_SHARE = 'prob_share_missing'
MISSING_PROB_DROP = 'prob_drop_missing'
MISSING_BOTH = 'prob_share_and_drop_missing'

#: **未实现**的字段：全仓只有读侧、没有任何写侧。
#:
#: 2026-12-09 核实：`rg -uu max_drop_wdl_matrix` 全仓只命中两处读
#: （`app_v84_hermes.py:46323`、`:46555`），**零处赋值**。所以「降幅概率面 8/8
#: 未落盘」不是「数据没抓到」，是这个键从来没被生产过。这与 `direction_lock` /
#: `wdl_pct` 曾经「只有读侧没有写侧」是同一个病（第三次出现）。
#:
#: 把它从「未落盘」改标为「未实现」，是不让它继续伪装成数据缺失；补生产者是
#: 另一件事（需要逐方向的降幅曲线，本批 8 场没有可验证输入）。
FIELD_NOT_IMPLEMENTED = 'field_not_implemented'
UNIMPLEMENTED_FIELDS: dict[str, str] = {
    'prob_drop': 'max_drop_wdl_matrix（全仓零写侧）',
}

#: 概率面票权的分档界（与 `diff_tier` 对齐：`<0.05` 记 0 票，不是 0.5）。
PROB_VOTE_MIN_ABS = 0.05

#: 权重下限/上限。`min_w` **不保护「根本没有数据的面」** —— 那种面必须显式归零。
#: 上限必须放得过初始值 `direction_face = 0.50`，否则 `_clip` 会把「没有更新」
#: 也压低成 0.40，等于凭空改了一次权重。
WEIGHT_MIN = 0.05
WEIGHT_MAX = 0.85

#: 市场面差值的缩放系数（审核 §3：`(short_rate - heat_rate) * 0.5`）。
MARKET_DELTA_SCALE = 0.5

#: 初始权重（用户 2026-12-09 给定）。`update()` 一律从这里出发，绝不原地累加。
BASE_WEIGHTS: dict[str, float] = {
    'direction_face': 0.50,
    'market_side_face': 0.25,
    'prob_face': 0.10,
    'game_face': 0.10,
    'score_pool_face': 0.05,
}

#: 样本外评估门槛：不足这个场次只出统计表，**权重不得写回任何落盘配置**。
MIN_SAMPLES_FOR_APPLY = 30

#: 分桶更新的最小桶样本量。`total < 5` 的桶不参与更新（只进 `bucket_stat`）。
MIN_BUCKET_SAMPLES = 5

#: `game_face` 的更新幅度系数。依据 8 场账本：高信号组 1/4、低信号组 3/4，
#: `0.10 + (0.25 - 0.75) * 0.10 = 0.05`，与审核 §9 的修正表一致。
GAME_FACE_SCALE = 0.10

#: 市场面本轮冻结值（选号偏差混杂，见审核 §4）。
MARKET_FACE_FROZEN_VALUE = 0.25
MARKET_FACE_FROZEN_REASON = 'confounded_by_selection_bias'


def normalize_missing(value: Any) -> dict[str, Any]:
    """把「未落盘」的各种写法折叠成 `None`，并**同时**给出原因码枚举。

    审核 §10：字符串折叠可以采纳，但必须配枚举输出 —— 否则又回到「拼错一个字
    就静默失效」。返回值里的 `missing_reason` 是枚举（`None` 表示已落盘）。
    """
    if value is None:
        return {'value': None, 'missing': True, 'missing_reason': None}
    text = str(value).strip().lower()
    if text in ('', '未落盘', '无', 'none', 'null', 'nan', '-'):
        return {'value': None, 'missing': True, 'missing_reason': None}
    try:
        return {'value': float(value), 'missing': False, 'missing_reason': None}
    except (TypeError, ValueError, OverflowError):
        # 有值但不是数：那不是「未落盘」，是「数据坏了」。两者分开说。
        return {'value': None, 'missing': True, 'missing_reason': 'not_numeric'}


def audit_prob_face(row: Any) -> dict[str, Any]:
    """一条概率面记录 → 落盘审计（份额、降幅各自独立）。

    「两字段都落盘才计票」：只有一份落盘时**不算**有概率面，也不拿单边去凑。

    缺**降幅**时的原因码是 `field_not_implemented`，不是「未落盘」：`max_drop_wdl_matrix`
    全仓零写侧（见 `UNIMPLEMENTED_FIELDS`），把它记成「数据缺失」会掩盖真正的病根。
    """
    r = row if isinstance(row, dict) else {}
    share = normalize_missing(r.get('prob_share'))
    drop = normalize_missing(r.get('prob_drop'))
    if not share['missing'] and not drop['missing']:
        state, reason = PROB_FACE_AVAILABLE, ''
    elif share['missing'] and drop['missing']:
        state, reason = PROB_FACE_NOT_PERSISTED, MISSING_BOTH
    elif share['missing']:
        state, reason = PROB_FACE_NOT_PERSISTED, MISSING_PROB_SHARE
    else:
        # 份额有、降幅没有：降幅这一侧是**没实现**，不是没抓到。
        state, reason = PROB_FACE_NOT_PERSISTED, FIELD_NOT_IMPLEMENTED
    return {
        'state': state,
        'missing_reason': reason,
        'prob_share': share['value'],
        'prob_drop': drop['value'],
        'counts_for_vote': state == PROB_FACE_AVAILABLE,
        'unimplemented_field': UNIMPLEMENTED_FIELDS.get('prob_drop', '')
        if reason == FIELD_NOT_IMPLEMENTED else '',
    }


def prob_face_vote(delta: Any) -> dict[str, Any]:
    """概率面票权：`|Δ| < 0.05` 记 **0 票**（与 `diff_tier` 对齐，不是 0.5）。

    审核 §11 明确：原实现 `<0.05 → 0.5` 与 `diff_tier` 的「`<0.05` 记 0」冲突，
    同一条原则在两处不同实现，迟早在某个阈值上分叉。
    """
    try:
        value = float(delta)
    except (TypeError, ValueError, OverflowError):
        return {'weight': 0.0, 'delta': None, 'reason': 'delta_missing'}
    if not math.isfinite(value):
        return {'weight': 0.0, 'delta': None, 'reason': 'delta_missing'}
    magnitude = abs(value)
    if magnitude < PROB_VOTE_MIN_ABS:
        return {'weight': 0.0, 'delta': value, 'reason': 'below_min_abs'}
    return {'weight': 1.0, 'delta': value, 'reason': ''}


def build_guard_report(rows: Any) -> dict[str, Any]:
    """概率面守卫汇总：可用场次、未落盘场次、逐条原因码分布、一行摘要。"""
    items = list(rows or [])
    audited = [audit_prob_face(r) for r in items]
    available = sum(1 for a in audited if a['counts_for_vote'])
    reasons: dict[str, int] = {}
    for a in audited:
        code = a.get('missing_reason') or ''
        if code:
            reasons[code] = reasons.get(code, 0) + 1
    total = len(audited)
    summary = (
        f'概率面落盘 {available}/{total} 场'
        + (f'，未落盘原因：{"；".join(f"{k} {v} 场" for k, v in sorted(reasons.items()))}'
           if reasons else '')
    )
    return {
        'total': total,
        'available': available,
        'not_persisted': total - available,
        'missing_reason_counts': reasons,
        'rows': audited,
        'summary_line': summary,
        'prob_ratio': (available / total) if total else 0.0,
    }


class LearningSample:
    """一条赛后学习样本。`blocked` 的场次不参与任何权重更新。不用 `@dataclass`。"""

    def __init__(self, *, lambda_ratio: Any = None, game_signal_count: Any = None,
                 check_result: Any = '', actual_market_diff: Any = None,
                 score_hit: Any = None, prob_share: Any = None,
                 prob_drop: Any = None, ibi: Any = None,
                 blocked: bool = False) -> None:
        self.lambda_ratio = lambda_ratio
        self.game_signal_count = game_signal_count
        self.check_result = check_result
        self.actual_market_diff = actual_market_diff
        self.score_hit = score_hit
        self.prob_share = prob_share
        self.prob_drop = prob_drop
        self.ibi = ibi
        self.blocked = blocked

    def prob_available(self) -> bool:
        return bool(audit_prob_face(
            {'prob_share': self.prob_share, 'prob_drop': self.prob_drop})['counts_for_vote'])


def _lambda_bucket(ratio: Any) -> str:
    """λ 比值 → 桶名。缺值单独一桶，不并进任何一侧。"""
    try:
        value = float(ratio) if ratio is not None and not isinstance(ratio, bool) else None
    except (TypeError, ValueError, OverflowError):
        value = None
    if value is None or not math.isfinite(value):
        return 'missing'
    if value >= 1.50:
        return 'high_home'
    if value <= 0.85:
        return 'high_away'
    if 0.90 <= value <= 1.10:
        return 'balanced'
    return 'mild'


class AdaptiveWeightLearner:
    """赛后自适应权重学习器。**只出建议，不写回任何落盘配置**。不用 `@dataclass`。

    三条结构性纪律（审核 §7、§8、§9）：

      1. `update()` 从 `base_weights` 出发算，**不原地累加** —— 同一输入跑 100 次
         与跑 1 次结果相同（幂等），不会漂到 `max_w` 顶格；
      2. `self.weights` 只在显式 `commit()` 时更新，`reset()` 回到 `base_weights`；
      3. `n_samples < MIN_SAMPLES_FOR_APPLY` 时返回 `insufficient_sample`，
         权重可以打印但**不得写回**（返回体 `apply_allowed=False`）。
    """

    def __init__(self, base_weights: Any = None) -> None:
        self.base_weights = dict(base_weights or BASE_WEIGHTS)
        self.weights = dict(self.base_weights)

    # ---- 幂等 / 复位 ---------------------------------------------------
    def reset(self) -> dict[str, float]:
        """回到初始权重。"""
        self.weights = dict(self.base_weights)
        return dict(self.weights)

    def commit(self, new_weights: Any = None) -> dict[str, float]:
        """显式提交一组权重。`update()` 自己不改 `self.weights`。"""
        if isinstance(new_weights, dict) and new_weights:
            self.weights = {k: float(v) for k, v in new_weights.items()}
        else:
            self.weights = dict(self.base_weights)
        return dict(self.weights)

    # ---- 工具 ---------------------------------------------------------
    @staticmethod
    def _clip(value: Any) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return WEIGHT_MIN
        if not math.isfinite(number):
            return WEIGHT_MIN
        return max(WEIGHT_MIN, min(WEIGHT_MAX, number))

    def update(self, samples: Any) -> dict[str, Any]:
        """由一批赛后样本算出**权重建议**。不改 `self.weights`（见 `commit()`）。"""
        items = [s if isinstance(s, LearningSample) else LearningSample()
                 for s in (samples or [])]
        usable = [s for s in items if not s.blocked]
        n = len(usable)

        # ---- 分桶统计（方向面）----
        buckets: dict[str, dict[str, int]] = {}
        for s in usable:
            name = _lambda_bucket(s.lambda_ratio)
            slot = buckets.setdefault(name, {'consistent': 0, 'total': 0})
            slot['total'] += 1
            if str(s.check_result) == '一致':
                slot['consistent'] += 1
        bucket_stat = {
            name: {
                'consistent': slot['consistent'],
                'total': slot['total'],
                'rate': round(slot['consistent'] / slot['total'], 4) if slot['total'] else None,
            }
            for name, slot in buckets.items()
        }
        excluded = [name for name, slot in bucket_stat.items()
                    if slot['total'] < MIN_BUCKET_SAMPLES]
        qualified = {name: slot for name, slot in bucket_stat.items()
                     if slot['total'] >= MIN_BUCKET_SAMPLES}

        # ---- 方向面：只用合格桶重算（本批四桶 total≤4，全部排除 → 不更新）----
        dir_delta = 0.0
        if qualified and n:
            dir_delta = sum(
                (slot['rate'] - 0.5) * (slot['total'] / n)
                for slot in qualified.values()
            )

        # ---- 市场面：冻结（选号偏差混杂）----
        # 口径照审核 §4：这里的「命中」是**比分命中**（第一候选是否等于实际比分），
        # 分母是「实际比分落在该池的场次」。0/4 与 3/4 测的是选号规则偏向，
        # 不是市热信息量，所以只记录、不调权重。
        heat_hit = heat_total = short_hit = short_total = 0
        for s in usable:
            diff = s.actual_market_diff
            if diff is None:
                continue
            # 归属由 31 表分类产物给出：>0 市热、<0 市短、=0 不进任一分母。
            # 分母一律由「落在该池的场次」决定，**不用命中场次反推**
            # （那会把 06 从市短分母里摘掉，正是 3/3 vs 3/4 的成因）。
            side = 'hot' if diff > 0 else ('short' if diff < 0 else '')
            hit = bool(s.score_hit)
            if side == 'hot':
                heat_total += 1
                heat_hit += 1 if hit else 0
            elif side == 'short':
                short_total += 1
                short_hit += 1 if hit else 0
        market_stat = {
            'heat': {'hit': heat_hit, 'total': heat_total,
                     'rate': round(heat_hit / heat_total, 4) if heat_total else None},
            'short': {'hit': short_hit, 'total': short_total,
                      'rate': round(short_hit / short_total, 4) if short_total else None},
            'delta_raw': (
                round(((short_hit / short_total) - (heat_hit / heat_total)) * MARKET_DELTA_SCALE, 4)
                if (heat_total and short_total) else None),
            'caliber': '比分命中（第一候选是否等于实际比分）',
            'denominator': '实际比分落在该池的场次',
        }

        # ---- 概率面：ratio == 0 时**严格归零**，绕过 `_clip` 的 min_w ----
        prob_guard = build_guard_report([
            {'prob_share': s.prob_share, 'prob_drop': s.prob_drop} for s in usable])
        prob_ratio = float(prob_guard.get('prob_ratio') or 0.0)
        prob_zeroed_reason = ''
        if prob_ratio <= 0:
            prob_face_value = 0.0
            prob_zeroed_reason = 'prob_share_missing_all'
        else:
            prob_face_value = self._clip(0.10 * prob_ratio + 0.01)

        # ---- 信号面：高/低信号组一致率（分母是**组内场次数**）----
        high_consistent = high_total = low_consistent = low_total = 0
        for s in usable:
            if s.game_signal_count is None or isinstance(s.game_signal_count, bool):
                continue
            try:
                count = int(s.game_signal_count)
            except (TypeError, ValueError, OverflowError):
                continue
            hit = 1 if str(s.check_result) == '一致' else 0
            if count >= 9:
                high_total += 1
                high_consistent += hit
            else:
                low_total += 1
                low_consistent += hit
        high_rate = (high_consistent / high_total) if high_total else None
        low_rate = (low_consistent / low_total) if low_total else None
        game_delta = (
            (high_rate - low_rate) if (high_rate is not None and low_rate is not None) else 0.0)
        game_face_value = self._clip(self.base_weights['game_face'] + game_delta * GAME_FACE_SCALE)

        before = dict(self.weights)
        suggestion = {
            'direction_face': round(self._clip(self.base_weights['direction_face'] + dir_delta), 4),
            'market_side_face': MARKET_FACE_FROZEN_VALUE,
            'prob_face': round(prob_face_value, 4),
            'game_face': round(game_face_value, 4),
            'score_pool_face': round(self._clip(self.base_weights['score_pool_face']), 4),
        }
        # 归一化：零权重不参与分母（否则「归零」又会被平均掉）。
        positive = {k: v for k, v in suggestion.items() if v > 0}
        total_pos = sum(positive.values())
        normalized = ({k: round(v / total_pos, 4) for k, v in positive.items()}
                      if total_pos > 0 else {})

        state = ('insufficient_sample' if n < MIN_SAMPLES_FOR_APPLY else 'ready')
        return {
            'n_samples': n,
            'n_features_effective': 5,
            'weights_before': before,
            'weights_suggestion': dict(suggestion),
            'weights_suggestion_normalized': normalized,
            'weights_suggestion_state': state,
            'apply_allowed': state == 'ready',
            # `n < 30` 时权重**不得写回任何落盘配置**（审核 §8）。
            'writeback_blocked_reason': (
                '' if state == 'ready' else f'insufficient_sample(n={n}<{MIN_SAMPLES_FOR_APPLY})'),
            'direction_delta': round(dir_delta, 4),
            'bucket_stat': bucket_stat,
            'buckets_excluded_for_size': excluded,
            'market_stat': market_stat,
            'market_face_frozen_reason': MARKET_FACE_FROZEN_REASON,
            'prob_ratio': prob_ratio,
            'prob_face_zeroed_reason': prob_zeroed_reason,
            'prob_guard_summary': prob_guard['summary_line'],
            'signal_stat': {
                'high': {'consistent': high_consistent, 'total': high_total, 'rate': high_rate},
                'low': {'consistent': low_consistent, 'total': low_total, 'rate': low_rate},
            },
        }
