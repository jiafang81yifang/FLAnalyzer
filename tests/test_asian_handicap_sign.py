"""亚盘符号口径：全仓统一「主让为负」（负数 = 主队让球 = 主队强）。

下游所有消费者都按这个口径写：
  * `AsianHandicapEngine.settle_bet`：虚拟净胜 = ΔG + handicap_line；
  * `MLEBivariatePoissonEngine.ah_home_win_prob`：margin = h - a + handicap；
  * `calibrate_lambdas_by_market`：λ主 = (OU - AH)/2，λ客 = (OU + AH)/2；
  * `_rtm_dir_for_calib`：AH <= -0.5 → 'home'；
  * 500 亚盘 `ref`（「受半球」= 0.500）与让球页 `handicapline`（-1 = 主让 1）。

中文盘口里「受」是主队受让（主队弱），所以「受X」必须是正数，不带前缀 /「让」是负数。

用真实抓包钉住（萨格勒布 vs 勒沃库森，欧联，MatchID=1347776）：
  * 竞彩官方 4.55 / 4.20 / 1.47 → 归一化 主 19.31% / 平 20.92% / 客 59.77%，客队大热门；
  * 双泊松（ρ=0）拟合 λ主≈1.079、λ客≈2.050；
  * 澳**票 最新 2.17 受半球 1.61：去水后主方 42.59%。
    「主队受让 +0.5」模型主覆盖 40.23%（对得上）；「主队让 -0.5」只有 19.31%（差一倍多）。
  * Matchbook 初盘 1.25 受两球 4.50：去水后主方 78.26%。
    「主队受让 +2」模型 77.63%；「主队让 -2」只有 2.13%。
"""
from __future__ import annotations

import importlib
import math
import os
import re
import sys
from pathlib import Path

import pytest

os.environ.setdefault('BLADE_HEADLESS', '1')
os.environ.setdefault('OKOOO_ROUTE', 'direct')

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

app = importlib.import_module('app_v84_hermes')
okooo = importlib.import_module('okooo_mobile_cs')
live500 = importlib.import_module('live500_board')

FIXTURES = ROOT / 'tests' / 'fixtures'
AH_FIXTURE = FIXTURES / 'okooo_mobile_ah.html'
X12_FIXTURE = FIXTURES / 'okooo_mobile_1x2.html'


# ---------------------------------------------------------------------------
# 1. 词表符号
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text,expected', [
    ('受半球', 0.5), ('半球', -0.5),
    ('受一球', 1.0), ('一球', -1.0),
    ('受半/一', 0.75), ('半/一', -0.75),
    ('受两球', 2.0), ('受三/三半', 3.25), ('三/三半', -3.25),
    ('受让一球', 1.0), ('让一球', -1.0), ('让半球', -0.5),
    ('平手', 0.0), ('受平/半', 0.25), ('平/半', -0.25),
])
def test_okooo_text_sign_is_home_give_negative(text: str, expected: float) -> None:
    assert okooo.ah_text_to_line(text) == expected


def test_shou_is_positive_and_only_home_giving_is_negative() -> None:
    assert okooo.ah_text_to_line('受一球') > 0
    assert okooo.ah_text_to_line('一球') < 0
    assert okooo.ah_text_to_line('让一球') < 0


@pytest.mark.parametrize('text,expected', [
    ('受平手/半球', 0.25), ('平手/半球', -0.25),
    ('受让一球', 1.0), ('一球', -1.0), ('受半球/一球', 0.75),
])
def test_500_chinese_line_uses_same_sign(text: str, expected: float) -> None:
    assert app._500_clean_line(text) == expected
    assert app._500_clean_line(text) == okooo.ah_text_to_line(text)


def test_500_ref_attribute_and_okooo_text_agree() -> None:
    """500 亚盘小表：「受半球」ref=0.500，「半球」ref=-0.500（live500_board 实测）。"""
    html = (
        '<table class="pl_table_data"><tr><td>0.83</td>'
        '<td ref="0.500">受半球</td><td>0.75</td><td></td></tr></table>'
        '<table class="pl_table_data"><tr><td>0.83</td>'
        '<td ref="-0.500">半球</td><td>0.75</td><td></td></tr></table>'
    )
    groups = live500._pl_groups(html)
    assert [(g['line_text'], g['line']) for g in groups] == [('受半球', 0.5), ('半球', -0.5)]
    for group in groups:
        assert okooo.ah_text_to_line(group['line_text']) == group['line']


def test_jingcai_boundary_sign_matches() -> None:
    """竞彩 `Boundary.SportteryWDL`：+1 = 主队受让一球，与「受一球」同号。"""
    assert okooo._jc_line_of_boundary('+1') == okooo.ah_text_to_line('受一球')
    assert okooo._jc_line_of_boundary('-1') == okooo.ah_text_to_line('一球')


# ---------------------------------------------------------------------------
# 2. 真实抓包：1x2 与亚盘必须给出同一个强弱方向
# ---------------------------------------------------------------------------

def _poisson_matrix(lam_h: float, lam_a: float, n: int = 12) -> list[list[float]]:
    ph = [math.exp(-lam_h) * lam_h ** k / math.factorial(k) for k in range(n)]
    pa = [math.exp(-lam_a) * lam_a ** k / math.factorial(k) for k in range(n)]
    return [[ph[h] * pa[a] for a in range(n)] for h in range(n)]


def _wdl(mat: list[list[float]]) -> tuple[float, float, float]:
    n = len(mat)
    home = sum(mat[h][a] for h in range(n) for a in range(n) if h > a)
    draw = sum(mat[h][h] for h in range(n))
    return home, draw, 1.0 - home - draw


def _fit_lambdas(p_home: float, p_away: float) -> tuple[float, float]:
    """独立泊松拟合到胜/负概率（坐标下降，零依赖、确定性）。"""
    lam_h, lam_a = 1.3, 1.3
    step = 0.5
    def loss(lh: float, la: float) -> float:
        h, _, a = _wdl(_poisson_matrix(lh, la))
        return (h - p_home) ** 2 + (a - p_away) ** 2
    best = loss(lam_h, lam_a)
    while step > 1e-5:
        moved = False
        for dh, da in ((step, 0), (-step, 0), (0, step), (0, -step)):
            lh, la = lam_h + dh, lam_a + da
            if lh <= 0.05 or la <= 0.05:
                continue
            cur = loss(lh, la)
            if cur < best:
                lam_h, lam_a, best, moved = lh, la, cur, True
                break
        if not moved:
            step /= 2
    return lam_h, lam_a


def _model_home_cover(mat: list[list[float]], line: float) -> float:
    """以 settle_bet（主让为负）结算，返回两路口径的主方覆盖率 win/(win+lose)。"""
    win = lose = 0.0
    n = len(mat)
    for h in range(n):
        for a in range(n):
            mult = app.AsianHandicapEngine.settle_bet(h, a, line)['multiplier']
            if mult > 0:
                win += mat[h][a] * mult
            elif mult < 0:
                lose += mat[h][a] * -mult
    return win / (win + lose)


def _company_row(text: str, name: str) -> tuple[dict, dict]:
    for row in re.findall(r'<tr[^>]*>([\s\S]*?)</tr>', text, re.IGNORECASE):
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', row, re.IGNORECASE)
        if len(cells) >= 3 and name in cells[0]:
            return (okooo._tag_text(cells[1], None, ['zhu', 'chu', 'ke']),
                    okooo._tag_text(cells[2], None, ['xinzhu', 'xin', 'xinke']))
    raise AssertionError(f'夹具里找不到 {name} 这一行')


@pytest.fixture(scope='module')
def zagreb() -> dict:
    x12 = okooo._mobile_1x2(okooo.decode_okooo_html(X12_FIXTURE.read_bytes()))['odds_1x2']
    inv = [1 / x12['home'], 1 / x12['draw'], 1 / x12['away']]
    probs = [v / sum(inv) for v in inv]
    lam_h, lam_a = _fit_lambdas(probs[0], probs[2])
    return {
        'odds': x12, 'probs': probs, 'lam': (lam_h, lam_a),
        'mat': _poisson_matrix(lam_h, lam_a),
        'ah_text': okooo.decode_okooo_html(AH_FIXTURE.read_bytes()),
    }


def test_zagreb_1x2_says_away_is_the_heavy_favourite(zagreb: dict) -> None:
    assert (zagreb['odds']['home'], zagreb['odds']['draw'], zagreb['odds']['away']) == (4.55, 4.2, 1.47)
    assert [round(p * 100, 2) for p in zagreb['probs']] == [19.31, 20.92, 59.77]
    lam_h, lam_a = zagreb['lam']
    assert lam_h == pytest.approx(1.079, abs=2e-3)
    assert lam_a == pytest.approx(2.050, abs=2e-3)


def test_1x2_and_ah_agree_on_who_is_stronger(zagreb: dict) -> None:
    parsed = okooo._mobile_ah_line(zagreb['ah_text'])
    assert parsed['line_text'] == '受一球'
    home_fav_by_1x2 = zagreb['odds']['home'] < zagreb['odds']['away']
    home_fav_by_ah = parsed['asian_handicap'] < 0
    assert home_fav_by_1x2 is False
    assert home_fav_by_ah == home_fav_by_1x2, (
        f"1x2 说主队{'强' if home_fav_by_1x2 else '弱'}，"
        f"亚盘 {parsed['line_text']}={parsed['asian_handicap']} 却说主队{'强' if home_fav_by_ah else '弱'}"
    )
    assert parsed['asian_handicap'] == 1.0
    assert parsed['mode_line'] == 0.75


def test_captured_six_market_pack_numbers_match_its_own_text() -> None:
    import json
    pack = json.loads((FIXTURES / 'okooo_six_market_pack_1347776.json').read_text(encoding='utf-8'))
    assert pack['asian_handicap'] == okooo.ah_text_to_line(pack['asian_handicap_text']) == 0.75
    assert pack['ah_start_line'] == okooo.ah_text_to_line(pack['ah_start_text']) == 0.75


@pytest.mark.parametrize('company,which,expected_line', [
    ('澳**票', 'latest', 0.5),     # 2.17 受半球 1.61
    ('澳**票', 'start', 0.75),     # 1.93 受半/一 1.85
    ('Matchb', 'start', 2.0),      # 1.25 受两球 4.50
])
def test_parsed_line_explains_real_waters(zagreb: dict, company: str, which: str,
                                          expected_line: float) -> None:
    start, latest = _company_row(zagreb['ah_text'], company)
    if which == 'latest':
        home_w, text, away_w = float(latest['xinzhu']), latest['xin'], float(latest['xinke'])
    else:
        home_w, text, away_w = float(start['zhu']), start['chu'], float(start['ke'])
    line = okooo.ah_text_to_line(text)
    assert line == expected_line
    market_home = (1 / home_w) / (1 / home_w + 1 / away_w)
    parsed_cover = _model_home_cover(zagreb['mat'], line)
    flipped_cover = _model_home_cover(zagreb['mat'], -line)
    assert abs(parsed_cover - market_home) < 0.05, (text, parsed_cover, market_home)
    assert abs(flipped_cover - market_home) > 0.20, (text, flipped_cover, market_home)


# ---------------------------------------------------------------------------
# 3. 7 场实机日志：MLE（只用 1x2 + 软线，不含 AH，与亚盘符号无关）vs 亚盘反推
#
# `old_ah` 是旧解析器写进日志的数，`text` 是旧解析器会映射到该数的页面文字
# （旧口径「受」为负、不带前缀为正）。旧口径下 7 场 implied 的主客强弱全部与 MLE 相反。
# ---------------------------------------------------------------------------

REAL_LOG_MATCHES = [
    # (场次, MLE λ主, MLE λ客, 页面文字, 旧 AH, OU)
    ('西悉尼 vs 珀斯光荣', 2.264, 0.992, '一球', 1.0, 3.25),
    ('蒙扎 vs 科莫', 0.78, 2.24, '受球半', -1.5, 3.0),
    ('莱比锡 vs 美因茨', 2.40, 1.11, '一球', 1.0, 3.5),
    ('奥格斯堡 vs 科隆', 1.69, 1.18, '半球', 0.5, 3.5),
    ('柏林联合 vs 汉堡', 1.20, 1.03, '平/半', 0.25, 2.5),
    ('弗赖堡 vs 霍芬海姆', 1.92, 1.09, '半/一', 0.75, 3.0),
    ('利兹联 vs 伊普斯', 2.01, 0.75, '一/球半', 1.25, 2.75),
]


@pytest.mark.parametrize('match,mle_h,mle_a,text,old_ah,ou', REAL_LOG_MATCHES,
                         ids=[row[0] for row in REAL_LOG_MATCHES])
def test_real_log_1x2_and_ah_agree_on_direction(match: str, mle_h: float, mle_a: float,
                                                 text: str, old_ah: float, ou: float) -> None:
    ah = okooo.ah_text_to_line(text)
    assert ah == -old_ah
    implied_h, implied_a = (ou - ah) / 2.0, (ou + ah) / 2.0
    assert (implied_h > implied_a) == (mle_h > mle_a), (
        f'{match}: MLE λ=({mle_h},{mle_a})，AH={ah:+g} OU={ou} → implied=({implied_h},{implied_a})'
    )
    old_h, old_a = (ou - old_ah) / 2.0, (ou + old_ah) / 2.0
    assert (old_h > old_a) != (mle_h > mle_a)


# ---------------------------------------------------------------------------
# 4. 用户实机日志：西悉尼 vs 珀斯光荣（OU=3.25，页面「一球」= 主队让一球）
# ---------------------------------------------------------------------------

def test_western_sydney_market_lambda_follows_mle_direction() -> None:
    """MLE 只用 1x2 得 λ=(2.264, 0.992)，主队强；盘口「一球」也必须说主队强。

    符号反着时 AH 记成 +1.0，implied=(1.125, 2.125)，主客强弱整个翻过来。
    """
    hist_h, hist_a = 2.264, 0.992
    ou = 3.25
    ah = okooo.ah_text_to_line('一球')
    assert ah == -1.0
    implied_h, implied_a = (ou - ah) / 2.0, (ou + ah) / 2.0
    assert (implied_h, implied_a) == (2.125, 1.125)
    assert (implied_h > implied_a) == (hist_h > hist_a)
    final_h, final_a = app.calibrate_lambdas_by_market(
        hist_h, hist_a, [], ref_ah_line=ah, ref_ou_line=ou, rtm_direction='home',
    )
    assert final_h > final_a
    # 同一份 λ 生成的矩阵，「主队让一球」的主方覆盖率要低于主胜率、高于主队赢两球以上。
    derived = app.derive_markets_from_matrix(
        {f'{h}-{a}': p for h, row in enumerate(_poisson_matrix(final_h, final_a, 10))
         for a, p in enumerate(row)},
        asian_handicap=ah, ou_line=ou,
    )
    assert derived['ah']['home_win'] > derived['ah']['away_win']
