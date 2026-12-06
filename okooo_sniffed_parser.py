"""澳客嗅探 JSON → `MatchContextV2` 映射器：抓取值与合成值严格分流。

三件必须做对的事
----------------
1. **导入映射到本仓库的真实模块。** 上游代码里的 `market_distribution_extractor`
   / `critical_score_filter_v2` 在本仓库不存在，真实定义在 `market_heat_shortfall`
   （`OutcomeMarketData` 六字段顺序：key / implied_prob / volume_share /
   back_pending_vol / lay_pending_vol / bookmaker_pnl）与 `critical_matrix_engine`
   （`MatchContextV2`）里。

2. **合成值必须自报家门。** 上游代码在抓不到数据时会补一批"看起来像真的"数值：
   欧赔 2.50/3.20/2.80、亚盘 0.0/1.90、大小球 2.5/1.90、必发成交量占比 0.72/0.28、
   庄家盈亏 -15000/15000、`sim_pnl=-10000/+8000`、15 个兜底比分各 0.06 概率。这些
   数值一旦混进决策字段，报告就会把"猜的"当成"抓的"——本仓库已经为此踩过两次坑。
   所以这里每个字段都带 `provenance`：

   * `captured` —— 来自嗅探 JSON 的响应正文（浏览器网络层原文）；
   * `derived`  —— 由抓到的赔率/盈亏按定义算出来的（如 1/odds 隐含概率）；
   * `synthetic`—— 抓不到时补的占位值，**不是市场数据**。

   `synthetic_fields` 非空时 `decision_allowed` 恒为 False：合成路径可以用于调试与
   结构检查，但**不产出**主推赛果、首选比分或复盘归因（`decide()` 直接拒绝）。

3. **`is_trap` 不重复计算。** 引擎 `_stage3_trap_counter_kill` 自己算
   `ou_line <= 2.0 and over_odds <= 1.40`；映射器只补引擎算不出来的那一个信号
   （亚指走弱 = `ah_trajectory == 'home_weaken'`），避免两处口径互相打架。

纯解析、无副作用、不联网，可被 `scripts/build_single_file.py` 内嵌。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

from critical_matrix_engine import CriticalMatrixEngineV2, MatchContextV2
from market_heat_shortfall import OutcomeMarketData, extract_market_heat_and_shortfall

#: 上游代码里的 15 个兜底比分。它是**候选池结构**，不是任何一场的概率主张。
DEFAULT_15: tuple[str, ...] = (
    '0-0', '1-0', '0-1', '1-1', '2-0', '2-1', '1-2', '0-2', '3-0',
    '2-2', '3-1', '0-3', '1-3', '4-0', '3-2',
)

CAPTURED = 'captured'
DERIVED = 'derived'
SYNTHETIC = 'synthetic'
MISSING = 'missing'
"""四个来源口径，互斥且穷尽。

`missing` 与 `synthetic` 必须分开：`missing` 是"这场没抓到"（严格模式下不补），
`synthetic` 是"补了一个占位值"。两者都禁止参与决策，但只有后者要在报告里点明
"这是合成/推演出来的数字"——把没抓到的字段也说成合成的，等于给出一个并不存在的
数值。
"""

_DIR_MAP = {
    '主胜': 'home', '胜': 'home', '3': 'home', 'home': 'home',
    '平局': 'draw', '平': 'draw', '1': 'draw', 'draw': 'draw',
    '客胜': 'away', '负': 'away', '0': 'away', 'away': 'away',
}
_SCORE_RE = re.compile(r'^\d+-\d+$')

_DECISION_FIELDS = ('candidates_15', 'poisson_probs', 'max_exposure_dir',
                    'hot_score', 'defense_focus', 'ou_line', 'over_odds')


@dataclass
class SniffedMarketContext:
    """映射结果：`MatchContextV2` + 每个字段的来源 + 决策是否被拦住。"""

    context: MatchContextV2
    target_url: str = ''
    provenance: dict[str, str] = field(default_factory=dict)
    synthetic_fields: tuple[str, ...] = ()
    block_reasons: tuple[str, ...] = ()
    captured_paths: tuple[str, ...] = ()
    skipped_oversize: tuple[str, ...] = ()
    record_stats: dict[str, Any] = field(default_factory=dict)
    #: 欧赔最低赔率的方向（只表示热门，**不是**敞口）。展示用。
    favourite_dir_derived: str = ''

    @property
    def is_synthetic(self) -> bool:
        return bool(self.synthetic_fields)

    @property
    def decision_allowed(self) -> bool:
        """有任何一个合成/缺失值参与决策输入就不许出结论。"""
        return not self.synthetic_fields and not self.block_reasons

    @property
    def favourite_dir(self) -> str:
        """欧赔最低赔率的方向——**只是热门**，不是敞口。

        用户 2026-12-06：赔率低只说明庄家定价便宜，不说明钱压在那。所以这个
        值只供展示/排障，绝不写进 `max_exposure_dir`（引擎第一刀的斩杀方向）。
        """
        return self.favourite_dir_derived

    def report_lines(self) -> list[str]:
        """给 `--parse-okooo-json` 打印的核对行（只陈述事实，不给结论）。"""
        lines = [
            f'目标: {self.target_url or "(未记录)"}',
            f'抓到的接口: {len(self.captured_paths)} 个去重路径',
        ]
        for path in self.captured_paths:
            lines.append(f'   - {path}')
        if self.skipped_oversize:
            lines.append(f'跳过超大响应 {len(self.skipped_oversize)} 条（超体积上限，未收正文）')
        lines.append('字段来源:')
        for name in sorted(self.provenance):
            lines.append(f'   {name:24s} {self.provenance[name]}')
        if self.is_synthetic:
            lines.append('⚠️ 合成/推演字段（不是抓取到的市场数据）: '
                         + ', '.join(self.synthetic_fields))
        if not self.decision_allowed:
            lines.append('⛔ 未给出主推赛果/首选比分：')
            for reason in self.block_reasons:
                lines.append(f'   - {reason}')
        return lines


def _safe_float(value: Any, default: float = 0.0) -> float:
    """安全提取浮点数，过滤百分号与异常字符。"""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r'[^\d.\-+]', '', str(value))
    try:
        return float(cleaned) if cleaned else default
    except ValueError:
        return default


class OkoooSniffedParser:
    """把 `okooo_api_sniffer` 的 JSON 解析成 `MatchContextV2` 与来源清单。"""

    def __init__(self, dump: dict[str, Any] | str | Path) -> None:
        if isinstance(dump, (str, Path)):
            self.raw_dump: dict[str, Any] = json.loads(Path(dump).read_text(encoding='utf-8'))
        else:
            self.raw_dump = dict(dump or {})
        self.records: list[dict[str, Any]] = list(self.raw_dump.get('records') or [])
        self.skipped_records: list[dict[str, Any]] = list(self.raw_dump.get('skipped_records') or [])
        self.target_url: str = str(self.raw_dump.get('target_match_url') or '')

        # 中间态：值 + provenance 一起走，绝不出现"有值但不知道哪来的"
        self.euro_odds: dict[str, float] = {}
        self.euro_prov = MISSING
        self.ah_info: dict[str, Any] = {}
        self.ah_prov = MISSING
        self.ou_info: dict[str, Any] = {}
        self.ou_prov = MISSING
        self.betfair_dirs: list[OutcomeMarketData] = []
        self.betfair_dir_prov = MISSING
        self.betfair_scores: list[OutcomeMarketData] = []
        self.betfair_score_prov = MISSING
        self.poisson_probs: dict[str, float] = {}
        #: 没有必发盈亏时，从欧赔得出的「赔率最低的方向」。它只表示热门，
        #: **不是**敞口，绝不写进 `max_exposure_dir`（用户 2026-12-06）。
        self.favourite_dir_derived: str = ''

    # ------------------------------------------------------------------ #
    # 各市场解析（只写"抓到了什么"，不补数）
    # ------------------------------------------------------------------ #
    def _parse_euro_odds(self, data: Any) -> bool:
        """解析欧赔（JSON 字典或 HTML 表格）；返回是否真的抓到了三路赔率。"""
        if isinstance(data, dict):
            for key in ('last', 'now', 'avg', 'odds', 'data'):
                sub = data.get(key, data)
                if isinstance(sub, dict) and any(k in sub for k in ('home', 'win', '3', 'h')):
                    home = self._first_float(sub, ('home', 'win', '3', 'h'))
                    draw = self._first_float(sub, ('draw', '1', 'd'))
                    away = self._first_float(sub, ('away', 'lose', '0', 'a'))
                    if home > 1.0 and draw > 1.0 and away > 1.0:
                        self.euro_odds = {'home': home, 'draw': draw, 'away': away}
                        self.euro_prov = CAPTURED
                        return True
        elif isinstance(data, str) and '<table' in data.lower():
            soup = BeautifulSoup(data, 'html.parser')
            for row in soup.find_all('tr'):
                text = row.get_text(' ', strip=True)
                if any(k in text for k in ('平均欧赔', '均值', '竞彩', 'Bet365', '威廉')):
                    nums = [float(x) for x in re.findall(r'\b\d+\.\d{2}\b', text)]
                    if len(nums) >= 3 and min(nums[-3:]) > 1.0:
                        self.euro_odds = {'home': nums[-3], 'draw': nums[-2], 'away': nums[-1]}
                        self.euro_prov = CAPTURED
                        return True
        return False

    @staticmethod
    def _first_float(mapping: dict[str, Any], keys: tuple[str, ...], default: float = 0.0) -> float:
        for key in keys:
            if mapping.get(key) not in (None, ''):
                return _safe_float(mapping.get(key), default)
        return default

    def _parse_asia_handicap(self, data: Any) -> bool:
        """解析亚盘即时盘口、水位与升降水轨迹。"""
        if isinstance(data, dict):
            sub = data.get('now') or data.get('last') or data
            init = data.get('init') or data.get('first') or {}
            if isinstance(sub, dict) and ('handicap' in sub or 'pan' in sub or 'home' in sub):
                home_odds = self._first_float(sub, ('home', 'up'), 0.0)
                away_odds = self._first_float(sub, ('away', 'down'), 0.0)
                line = self._first_float(sub, ('handicap', 'pan'), 0.0)
                if home_odds <= 1.0 or away_odds <= 1.0:
                    return False
                init_home = self._first_float(init, ('home', 'up'), home_odds)
                init_line = self._first_float(init, ('handicap', 'pan'), line)
                self.ah_info = {
                    'line': line,
                    'home_odds': home_odds,
                    'away_odds': away_odds,
                    'trajectory': self._ah_trajectory(line, init_line, home_odds, init_home),
                }
                self.ah_prov = CAPTURED
                return True
        elif isinstance(data, str) and '<tr' in data.lower():
            soup = BeautifulSoup(data, 'html.parser')
            for row in soup.find_all('tr'):
                text = row.get_text(' ', strip=True)
                if any(k in text for k in ('Macauslot', '澳门', 'Bet365', 'Crown', '皇冠')):
                    nums = [float(x) for x in re.findall(r'\b\d+\.\d{2,3}\b', text)]
                    if len(nums) >= 4:
                        init_home, now_home, now_away = nums[0], nums[-2], nums[-1]
                        self.ah_info = {
                            'line': self.ah_info.get('line', 0.0),
                            'home_odds': now_home,
                            'away_odds': now_away,
                            'trajectory': (
                                'home_strengthen' if now_home < init_home - 0.04
                                else 'home_weaken' if now_home > init_home + 0.04
                                else 'neutral'
                            ),
                        }
                        self.ah_prov = CAPTURED
                        return True
        return False

    @staticmethod
    def _ah_trajectory(line: float, init_line: float, home_odds: float, init_home: float) -> str:
        if line > init_line or (line == init_line and home_odds < init_home - 0.05):
            return 'home_strengthen'
        if line < init_line or (line == init_line and home_odds > init_home + 0.05):
            return 'home_weaken'
        return 'neutral'

    def _parse_over_under(self, data: Any) -> bool:
        """解析大小球盘口、水位与轨迹。"""
        if isinstance(data, dict):
            sub = data.get('now') or data.get('last') or data
            init = data.get('init') or data.get('first') or {}
            if isinstance(sub, dict) and any(k in sub for k in ('over', 'big', 'da')):
                over = self._first_float(sub, ('over', 'big', 'da'), 0.0)
                under = self._first_float(sub, ('under', 'small', 'xiao'), 0.0)
                line = self._first_float(sub, ('line', 'pan', 'goal'), 0.0)
                if over <= 1.0 or under <= 1.0 or line <= 0.0:
                    return False
                init_over = self._first_float(init, ('over', 'big'), over)
                self.ou_info = {
                    'line': line,
                    'over_odds': over,
                    'under_odds': under,
                    'trajectory': (
                        'over_strengthen' if over < init_over - 0.04
                        else 'under_strengthen' if over > init_over + 0.04
                        else 'neutral'
                    ),
                }
                self.ou_prov = CAPTURED
                return True
        elif isinstance(data, str) and '<tr' in data.lower():
            soup = BeautifulSoup(data, 'html.parser')
            for row in soup.find_all('tr'):
                text = row.get_text(' ', strip=True)
                if any(k in text for k in ('Bet365', '澳门', '皇冠', '平均')):
                    pan_match = re.search(r'\b([1-4](?:\.5)?)\b', text)
                    odds_nums = [float(x) for x in re.findall(r'\b[12]\.\d{2}\b', text)]
                    if pan_match and len(odds_nums) >= 2:
                        over, under = odds_nums[-2], odds_nums[-1]
                        if over <= 1.0 or under <= 1.0:
                            continue
                        self.ou_info = {
                            'line': float(pan_match.group(1)),
                            'over_odds': over,
                            'under_odds': under,
                            'trajectory': (
                                'over_strengthen' if over <= 1.45
                                else 'under_strengthen' if under <= 1.55
                                else 'neutral'
                            ),
                        }
                        self.ou_prov = CAPTURED
                        return True
        return False

    def _parse_betfair_pnl(self, data: Any) -> int:
        """解析必发成交量占比、挂牌量与庄家盈亏；返回新增的方向/比分条数。"""
        added = 0
        if isinstance(data, dict):
            items = data.get('list') or data.get('data') or data.get('betfair') or []
            if isinstance(items, dict):
                items = [
                    {'key': key, **value} if isinstance(value, dict) else {'key': key, 'val': value}
                    for key, value in items.items()
                ]
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_key = str(
                    item.get('item') or item.get('name') or item.get('key')
                    or item.get('score') or ''
                ).strip()
                volume_share = _safe_float(
                    item.get('vol_percent') or item.get('percent') or item.get('rate')
                )
                if volume_share > 1.0:
                    volume_share /= 100.0
                back_vol = _safe_float(item.get('buy_vol') or item.get('back') or item.get('buy'))
                lay_vol = _safe_float(item.get('sell_vol') or item.get('lay') or item.get('sell'))
                pnl = _safe_float(item.get('profit') or item.get('pnl') or item.get('yingkui'))
                odds = _safe_float(item.get('odds') or item.get('price'), 0.0)
                if odds <= 1.0:
                    # 没有成交价就算不出隐含概率：跳过，不编一个 2.5
                    continue
                implied = round(1.0 / odds, 4)
                if raw_key in _DIR_MAP:
                    self.betfair_dirs.append(OutcomeMarketData(
                        _DIR_MAP[raw_key], implied, volume_share, back_vol, lay_vol, pnl,
                    ))
                    added += 1
                elif _SCORE_RE.match(raw_key):
                    self.betfair_scores.append(OutcomeMarketData(
                        raw_key, implied, volume_share, back_vol, lay_vol, pnl,
                    ))
                    self.poisson_probs[raw_key] = implied
                    added += 1
        elif isinstance(data, str) and '<tr' in data.lower():
            soup = BeautifulSoup(data, 'html.parser')
            for row in soup.find_all('tr'):
                cols = [cell.get_text(strip=True) for cell in row.find_all(['td', 'th'])]
                if len(cols) < 4:
                    continue
                label = cols[0]
                odds = _safe_float(cols[1], 0.0)
                if odds <= 1.0:
                    continue
                volume_share = _safe_float(cols[3], 0.0) / 100.0
                pnl = _safe_float(cols[-1], 0.0)
                implied = round(1.0 / odds, 4)
                if label in _DIR_MAP:
                    self.betfair_dirs.append(OutcomeMarketData(
                        _DIR_MAP[label], implied, volume_share, 0.0, 0.0, pnl,
                    ))
                    added += 1
                elif _SCORE_RE.match(label):
                    self.betfair_scores.append(OutcomeMarketData(
                        label, implied, volume_share, 0.0, 0.0, pnl,
                    ))
                    self.poisson_probs[label] = implied
                    added += 1
        if added:
            if self.betfair_dirs:
                self.betfair_dir_prov = CAPTURED
            if self.betfair_scores:
                self.betfair_score_prov = CAPTURED
        return added

    # ------------------------------------------------------------------ #
    # 遍历报文
    # ------------------------------------------------------------------ #
    def parse_records(self) -> dict[str, Any]:
        """按 trigger_stage / URL 把每条报文分派给对应解析器。"""
        stats = {'euro': 0, 'ah': 0, 'ou': 0, 'betfair_items': 0, 'records': len(self.records)}
        for record in self.records:
            stage = str(record.get('trigger_stage') or '')
            url = str(record.get('url') or '').lower()
            data = record.get('data')
            if 'data' not in record:
                continue
            if '欧赔' in stage or 'oupei' in url or 'odds' in url:
                stats['euro'] += int(self._parse_euro_odds(data))
            if '亚盘' in stage or 'yapan' in url or 'asia' in url or 'handicap' in url:
                stats['ah'] += int(self._parse_asia_handicap(data))
            if '大小球' in stage or 'daxiao' in url or 'overunder' in url or 'total' in url:
                stats['ou'] += int(self._parse_over_under(data))
            if '必发' in stage or 'bifa' in url or 'betfair' in url or 'pnl' in url:
                stats['betfair_items'] += self._parse_betfair_pnl(data)
        return stats

    # ------------------------------------------------------------------ #
    # 推导（只用抓到的数据按定义算，不编造）
    # ------------------------------------------------------------------ #
    def _infer_exposure_and_defense(self) -> tuple[str, str, str, str]:
        """返回 `(max_exposure_dir, hot_score, defense_focus, provenance)`。

        **敞口只能来自成交量/盈亏证据**（用户 2026-12-06 硬约束）：赔率低只说明
        庄家定价便宜，不等于钱压在那个方向上。所以没有必发盈亏时敞口一律
        `neutral`，欧赔最低赔率只作为**派生展示**（`favourite_dir_derived`）
        带出去，绝不写成 `max_exposure_dir`——那是引擎第一刀的斩杀方向。

        `hot_score` 同理：只认必发盈亏最大的那个比分（成交量证据）。
        两样都没有就是 `missing`：`neutral` 是"没证据"，不是"算出来中性"。
        """
        max_exp_dir, hot_score = 'neutral', ''
        provenance = MISSING
        if self.betfair_dirs:
            worst = min(self.betfair_dirs, key=lambda item: item.bookmaker_pnl)
            if worst.bookmaker_pnl < 0:
                max_exp_dir = worst.key
            provenance = CAPTURED
        elif self.euro_odds:
            # 只记「欧赔上赔率最低的方向」，名字与语义都只到「热门」这一层；
            # 它**不是**敞口，因此不回写 max_exp_dir。
            lowest = min(self.euro_odds.items(), key=lambda item: item[1])
            self.favourite_dir_derived = lowest[0] if lowest[1] <= 2.15 else ''
            provenance = DERIVED
        if self.betfair_scores:
            worst_score = min(self.betfair_scores, key=lambda item: item.bookmaker_pnl)
            if worst_score.bookmaker_pnl < 0:
                hot_score = worst_score.key
        defense_map = {'home': 'home_win', 'away': 'away_win', 'draw': 'draw'}
        return max_exp_dir, hot_score, defense_map.get(max_exp_dir, 'neutral'), provenance

    # ------------------------------------------------------------------ #
    # 合成兜底（全部进 synthetic_fields，永不参与决策）
    # ------------------------------------------------------------------ #
    def _fill_synthetic(self) -> list[str]:
        """补齐上游代码那批兜底值，并返回被标记为合成的字段名。"""
        filled: list[str] = []
        if not self.euro_odds:
            self.euro_odds = {'home': 2.50, 'draw': 3.20, 'away': 2.80}
            self.euro_prov = SYNTHETIC
            filled.append('euro_odds')
        if not self.ah_info:
            self.ah_info = {'line': 0.0, 'home_odds': 1.90, 'away_odds': 1.90,
                            'trajectory': 'neutral'}
            self.ah_prov = SYNTHETIC
            filled.append('ah_info')
        if not self.ou_info:
            self.ou_info = {'line': 2.5, 'over_odds': 1.90, 'under_odds': 1.90,
                            'trajectory': 'neutral'}
            self.ou_prov = SYNTHETIC
            filled.append('ou_info')

        if not self.betfair_dirs and self.euro_odds:
            total_inv = sum(1.0 / value for value in self.euro_odds.values())
            for key, odds in self.euro_odds.items():
                implied = (1.0 / odds) / total_inv
                sim_vol = implied * (1.35 if odds < 2.10 else 0.80)
                sim_pnl = -10000.0 if odds < 2.10 else 8000.0
                self.betfair_dirs.append(OutcomeMarketData(
                    key, round(implied, 3), round(sim_vol, 3), 0.0, 0.0, sim_pnl,
                ))
            self.betfair_dir_prov = SYNTHETIC
            filled.append('betfair_dirs')

        if not any(item.key in ('over', 'under') for item in self.betfair_dirs):
            over_implied = round(1.0 / max(self.ou_info['over_odds'], 1.01), 3)
            under_implied = round(1.0 / max(self.ou_info['under_odds'], 1.01), 3)
            low_over = self.ou_info['over_odds'] <= 1.45
            self.betfair_dirs.append(OutcomeMarketData(
                'over', over_implied, 0.72 if low_over else 0.50, 0.0, 0.0,
                -15000.0 if low_over else 1000.0,
            ))
            self.betfair_dirs.append(OutcomeMarketData(
                'under', under_implied, 0.28 if low_over else 0.50, 0.0, 0.0,
                15000.0 if low_over else -1000.0,
            ))
            if 'betfair_dirs' not in filled:
                filled.append('betfair_dirs(over/under)')

        if not self.betfair_scores:
            for score in DEFAULT_15:
                self.betfair_scores.append(OutcomeMarketData(score, 0.06, 0.06, 0.0, 0.0, 0.0))
            self.betfair_score_prov = SYNTHETIC
            filled.append('betfair_scores')
        return filled

    # ------------------------------------------------------------------ #
    # 组装
    # ------------------------------------------------------------------ #
    def build_match_context(self, is_knockout_second_leg: bool = False,
                            allow_synthetic: bool = False) -> SniffedMarketContext:
        """解析全部报文并组装 `MatchContextV2`。

        `allow_synthetic=False`（默认）：绝不编造。缺哪个市场就留空，并把该字段的
        provenance 记为 `missing`；`candidates_15` 只放真抓到的比分。

        `allow_synthetic=True`：按上游代码补齐兜底值（便于看结构/调 UI），但每个被
        补齐的字段都进 `synthetic_fields`，`decision_allowed` 因此仍为 False。
        """
        if not self.records and not self.skipped_records:
            raise ValueError('嗅探 JSON 里没有 records：这不是 okooo_api_sniffer 的产物？')
        stats = self.parse_records()

        synthetic_fields: list[str] = []
        if allow_synthetic:
            synthetic_fields.extend(self._fill_synthetic())

        reasons: list[str] = []
        if self.euro_prov == SYNTHETIC:
            reasons.append('欧赔未抓到，用的是合成兜底 2.50/3.20/2.80（不是抓取值）')
        elif self.euro_prov == MISSING:
            reasons.append('欧赔未抓到')
        if self.ah_prov == SYNTHETIC:
            reasons.append('亚盘未抓到，用的是合成占位 0.0/1.90/1.90（不是抓取值）')
        elif self.ah_prov == MISSING:
            reasons.append('亚盘未抓到')
        if self.ou_prov == SYNTHETIC:
            reasons.append('大小球未抓到，用的是合成占位 2.5/1.90/1.90（不是抓取值）')
        elif self.ou_prov == MISSING:
            reasons.append('大小球未抓到')
        if self.betfair_dir_prov == SYNTHETIC:
            reasons.append('必发方向资金未抓到，欧赔反推的成交量/盈亏（sim_vol/-10000/+8000、'
                           '0.72/0.28、±15000）是模拟值')
        elif self.betfair_dir_prov == MISSING:
            reasons.append('必发方向资金未抓到')
        if self.betfair_score_prov == SYNTHETIC:
            reasons.append('必发比分资金未抓到，15 个兜底比分各 0.06 概率是占位值')
        elif self.betfair_score_prov == MISSING:
            reasons.append('必发比分资金未抓到')

        if self.betfair_scores:
            # 候选池是**判断**（决定引擎第一刀从哪些比分里挑），所以不许按
            # 「赔率最低」取前 15（用户 2026-12-06 硬约束：赔率低只说明定价
            # 便宜，不等于钱压在那）。排序键只用成交量证据：
            #   1. 成交占比降序（钱最多的在前）
            #   2. 庄家亏损降序（亏得最多的在前，同一占比时）
            #   3. 比分键升序（确定性，不受上游顺序影响）
            # 赔率与隐含概率**一个都不参与排序**，只作为 `poisson_probs` 的
            # 概率输入随行带走。
            ranked = sorted(
                self.betfair_scores,
                key=lambda item: (-item.volume_share, item.bookmaker_pnl, str(item.key)),
            )
            candidates_15 = [item.key for item in ranked][:15]
            candidates_prov = self.betfair_score_prov
        elif allow_synthetic:
            candidates_15 = list(DEFAULT_15)
            candidates_prov = SYNTHETIC
        else:
            candidates_15 = []
            candidates_prov = MISSING

        poisson_probs = dict(self.poisson_probs)
        if poisson_probs:
            poisson_prov = self.betfair_score_prov
        elif allow_synthetic:
            poisson_probs = {score: 0.06 for score in DEFAULT_15}
            poisson_prov = SYNTHETIC
        else:
            poisson_prov = MISSING

        heat_features = extract_market_heat_and_shortfall(
            dir_snapshots=self.betfair_dirs,
            score_snapshots=self.betfair_scores,
        )
        max_dir, hot_score, defense_focus, exposure_prov = self._infer_exposure_and_defense()

        # 引擎自己算 ou_line<=2.0 且 over_odds<=1.40 那一条；映射器只补它算不出来的
        # 亚指走弱信号，避免同一个"陷阱"被两套口径各判一次。
        is_trap = self.ah_info.get('trajectory') == 'home_weaken'

        context = MatchContextV2(
            candidates_15=candidates_15,
            poisson_probs=poisson_probs,
            max_exposure_dir=max_dir,
            hot_score=hot_score,
            defense_focus=defense_focus,
            ou_line=_safe_float(self.ou_info.get('line'), 0.0),
            over_odds=_safe_float(self.ou_info.get('over_odds'), 0.0),
            ah_trajectory=str(self.ah_info.get('trajectory') or 'neutral'),
            ou_trajectory=str(self.ou_info.get('trajectory') or 'neutral'),
            is_trap=is_trap,
            is_knockout_second_leg=bool(is_knockout_second_leg),
            **heat_features,
        )
        # 报告层要能说出"这是在说哪一场"，但 MatchContextV2 是引擎的入参契约，
        # 不往里塞非引擎字段：目标 URL 与解析统计挂在包装对象上。
        provenance = {
            'euro_odds': self.euro_prov,
            'ah_info': self.ah_prov,
            'ou_info': self.ou_prov,
            'betfair_dirs': self.betfair_dir_prov,
            'betfair_scores': self.betfair_score_prov,
            'candidates_15': candidates_prov,
            'poisson_probs': poisson_prov,
            'max_exposure_dir': exposure_prov,
            'hot_score': exposure_prov,
            'defense_focus': exposure_prov,
            'heat_concentration_ratio': self.betfair_dir_prov,
        }
        # 派生展示：欧赔最低赔率的方向。只表示「热门」，不是敞口，引擎不读
        # （`max_exposure_dir` 才是引擎第一刀的斩杀方向）。有值才记来源。
        # 派生展示：欧赔最低赔率的方向。只表示「热门」，不是敞口，引擎不读
        # （`max_exposure_dir` 才是引擎第一刀的斩杀方向）。来源恒为 derived：
        # 它是由赔率**推出来**的，不是成交量证据（即便欧赔本身是抓到的）。
        if self.favourite_dir_derived:
            provenance['favourite_dir_derived'] = DERIVED
        for name in ('candidates_15', 'poisson_probs'):
            if provenance[name] == SYNTHETIC and name not in synthetic_fields:
                synthetic_fields.append(name)
        # 兜底池/兜底概率一旦被合成填充，决策输入就已经不干净
        if self.betfair_dir_prov == SYNTHETIC and 'betfair_dirs' not in synthetic_fields:
            synthetic_fields.append('betfair_dirs')
        if self.betfair_score_prov == SYNTHETIC and 'betfair_scores' not in synthetic_fields:
            synthetic_fields.append('betfair_scores')

        unique_paths = sorted({str(record.get('url') or '').split('?')[0]
                               for record in self.records if record.get('url')})
        skipped = tuple(str(item.get('url') or '') for item in self.skipped_records)
        return SniffedMarketContext(
            context=context,
            target_url=self.target_url,
            provenance=provenance,
            synthetic_fields=tuple(synthetic_fields),
            block_reasons=tuple(reasons),
            captured_paths=tuple(unique_paths),
            skipped_oversize=skipped,
            record_stats=dict(stats),
            favourite_dir_derived=self.favourite_dir_derived,
        )

    def decide(self, is_knockout_second_leg: bool = False,
               allow_synthetic: bool = False) -> dict[str, Any]:
        """跑五阶引擎。有任何合成值参与决策输入时**拒绝出结论**。"""
        wrapped = self.build_match_context(
            is_knockout_second_leg=is_knockout_second_leg, allow_synthetic=allow_synthetic,
        )
        if not wrapped.decision_allowed:
            return {
                'decision_allowed': False,
                'reason': '合成/缺失字段参与决策输入，按规矩不给主推赛果与首选比分',
                'synthetic_fields': list(wrapped.synthetic_fields),
                'block_reasons': list(wrapped.block_reasons),
                'provenance': dict(wrapped.provenance),
                'context': wrapped.context,
            }
        result = CriticalMatrixEngineV2(wrapped.context).execute()
        result['decision_allowed'] = True
        result['synthetic_fields'] = []
        result['block_reasons'] = []
        result['provenance'] = dict(wrapped.provenance)
        result['context'] = wrapped.context
        return result


def parse_okooo_json(path: str | Path, is_knockout_second_leg: bool = False,
                     allow_synthetic: bool = False) -> SniffedMarketContext:
    """便捷入口：JSON 文件 → 带来源清单的 `MatchContextV2`。"""
    return OkoooSniffedParser(path).build_match_context(
        is_knockout_second_leg=is_knockout_second_leg, allow_synthetic=allow_synthetic,
    )
