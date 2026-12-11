"""r23 的 pipeline 改动：阶段2 换成精简载荷 + 中文约束，删旧提示词装配。

只改 `blade_deepseek_pipeline.py` 的三处：
  1. `analyze_match_judgment` 的装配体（key_facts 七键 + 六段 task + assemble_prompt）；
  2. 新增 `_compact_judgment_payload` / `_compact_top5` / `_metric_dicts`；
  3. 删除 `build_jc_cross_only_payload`、`attach_score_odds_cold_hedge`、
     `missing_judgement_reasoning_steps`，以及只被旧装配体消费的两个口径常量
     （`SCORE_BOOK_TERMINOLOGY_NOTE` / `SCORE_BOOK_BOUNDARY_CELLS_NOTE`）与
     `JUDGEMENT_REASONING_PROMPT`。

`FULL_CHINESE_DIRECTIVE` **保留**：调用侧组装 messages 时要复用它。

用法：
    python3 scripts/apply_r23_pipeline_edits.py [--check]
"""
from __future__ import annotations

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PIPE = ROOT / 'blade_deepseek_pipeline.py'

HELPERS = '''    @staticmethod
    def _compact_judgment_payload(facts: dict[str, Any], analysis: dict[str, Any]) -> dict[str, Any]:
        """把阶段1 已落盘的事实收成精简载荷的入参（**不重算任何判据**）。

        四组数各有唯一出处：

        * `s_draw_prot` / `s_win` / `s_loss`：`score_direction_v3` 的
          `draw_protection.s_draw_prot` 与三向 `score_for_direction`；
        * `model_top_direction`：31 项归因头向（`count_attribution` →
          `head_direction_from_attribution`），缺就 `''`（载荷里如实空着）；
        * `top_discounted_scores` / `draw_gate`：`scoreline_arbitration` 的产物，
          调用方（app）已经算好并放进 `facts['scoreline_arbitration']`；这里只读；
        * 缺口清单：`missing_data_block`（调用方算好）或 `data_gap_report`。
        """
        from scoreline_arbitration import finite_number as _finite_number

        rows = DeepSeekAnalyzer._raw_odds_rows(
            facts.get('theo_mkt_31_pack') if isinstance(facts.get('theo_mkt_31_pack'), dict)
            else {'rows': facts.get('theo_mkt_31_pack') or []}
        )
        valid = [r for r in rows if r.get('market') is not None and r.get('jc') is not None]
        missing = [str(r.get('score') or '') for r in rows
                   if r.get('market') is None or r.get('jc') is None]

        precomputed = facts.get('scoreline_arbitration')
        precomputed = precomputed if isinstance(precomputed, dict) else {}
        v3_block = precomputed.get('v3') if isinstance(precomputed.get('v3'), dict) else {}
        scores = v3_block.get('scores') if isinstance(v3_block.get('scores'), dict) else {}
        draw_prot = (v3_block.get('draw_protection')
                     if isinstance(v3_block.get('draw_protection'), dict) else {})
        s_draw_prot = _finite_number(draw_prot.get('s_draw_prot'))
        # 三向得分只从 v3 快照取；两边都缺就是 None，**不补 0**——0 分会让门控
        # 「得分没算出来」变成「得分是零」。
        s_win = _finite_number(scores.get('胜'))
        if s_win is None:
            s_win = _finite_number(analysis.get('s_win'))
        s_loss = _finite_number(scores.get('负'))
        if s_loss is None:
            s_loss = _finite_number(analysis.get('s_loss'))

        gate = dict(precomputed.get('draw_gate') or {})
        gate.setdefault('s_draw_prot', s_draw_prot)
        if s_win is not None and s_loss is not None:
            gate.setdefault('best_non_draw_score', max(s_win, s_loss))

        if 'top5_discounted' in precomputed:
            top5 = list(precomputed.get('top5_discounted') or [])
        else:
            top5 = DeepSeekAnalyzer._compact_top5(
                rows, s_draw_prot, s_win, s_loss,
                analysis.get('model_top_direction'), facts.get('ou_line'))
        # 逐比分条目的 schema 由 `UnifiedScorelineMetric.to_llm_dict` 定义一次：
        # `jc_discount_pct`（比值百分数）与 `raw_odds_diff`（绝对差值）量纲不同。
        top5 = DeepSeekAnalyzer._metric_dicts(rows, top5)

        return {
            'top_discounted_scores': list(top5)[:5],
            'gate_result': gate,
            'valid_count': len(valid),
            'missing_count': len(missing),
        }

    @staticmethod
    def _compact_top5(rows: list[dict[str, Any]], s_draw_prot: Any, s_win: Any, s_loss: Any,
                      model_top_direction: Any, ou_line: Any) -> list[dict[str, Any]]:
        """调用方没给现成仲裁结果时，用**同一个函数**现算一次 Top 5。"""
        from scoreline_arbitration import ScorelineOdds, arbitrate_match_prediction

        items = [
            ScorelineOdds(str(r.get('score') or ''), float(r['market']), float(r['jc']))
            for r in rows if r.get('market') is not None and r.get('jc') is not None
        ]
        line = ou_line if isinstance(ou_line, (int, float)) else None
        out = arbitrate_match_prediction(
            items,
            s_draw_prot=float(s_draw_prot) if isinstance(s_draw_prot, (int, float)) else None,
            s_win=float(s_win) if isinstance(s_win, (int, float)) else None,
            s_loss=float(s_loss) if isinstance(s_loss, (int, float)) else None,
            model_top_direction=model_top_direction if model_top_direction in ('胜', '平', '负') else None,
            ou_line=float(line) if line is not None else None,
        )
        return list(out.get('top5_discounted') or [])

    @staticmethod
    def _metric_dicts(rows: list[dict[str, Any]], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """把 Top N 的比分条目换成 `UnifiedScorelineMetric.to_llm_dict()` 的 schema。

        载荷里每条比分要同时给两个「差」：`jc_discount_pct`（`(市均−竞彩)/市均`
        的百分数，**比值**）与 `raw_odds_diff`（`市均−竞彩`，**绝对差值**）。
        这两者的字段名、量纲与正负含义只由 `unified_scoreline_metric` 定义一次。
        """
        from unified_scoreline_metric import UnifiedScorelineMetric

        by_score = {str(r.get('score') or ''): r for r in rows if isinstance(r, dict)}
        out: list[dict[str, Any]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            score = str(entry.get('score') or '')
            row = by_score.get(score) or {}
            mkt_fair = None
            jc_fair = None
            if row.get('market_pct') is not None:
                mkt_fair = float(row['market_pct']) / 100.0
                if row.get('prob_diff') is not None:
                    jc_fair = mkt_fair - float(row['prob_diff']) / 100.0
            out.append(UnifiedScorelineMetric(
                score=score,
                side=str(row.get('wdl') or DeepSeekAnalyzer._score_wdl(score)),
                market_odds=entry.get('market_odds'),
                jc_odds=entry.get('jc_odds'),
                mkt_fair_prob=mkt_fair,
                jc_fair_prob=jc_fair,
            ).to_llm_dict())
        return out

'''

NEW_JUDGMENT = '''    @staticmethod
    def analyze_match_judgment(payload: Any = None, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """阶段2 研判入口：精简载荷 + 中文约束 → DeepSeek。

        载荷由 `deepseek_compact_payload.build_deepseek_compact_payload` 组装，
        只有 `match` / `market_audit` / `top_discounted_scores` /
        `draw_override_gate` / `data_gaps` 五个键。旧的三万五千字符事实包与六段
        提示词装配已整段删除（保留它等于让模型在两套口径之间挑一套）。

        中文约束挂在 messages 的 system 段（`FULL_CHINESE_DIRECTIVE` 原文）：
        `COMPACT_SYSTEM_PROMPT` 是用户逐字给定的常量，不能往里加字，而 TG 报告的
        硬规矩是除队名外不得出现英文。

        没有 DEEPSEEK_API_KEY 时 `deepseek_chat_completion` 返回本地确定性摘要，
        这里把它包装成统一结构，保证阶段2 永远有 available/content/model 三个键。
        """
        from deepseek_compact_payload import build_compact_messages, build_deepseek_compact_payload

        facts = payload if isinstance(payload, dict) else {}
        timeout = kwargs.get('timeout')
        model = str(kwargs.get('model') or kwargs.get('model_name') or '') or None
        home = str(facts.get('home') or '')
        away = str(facts.get('away') or '')
        match_name = str(facts.get('match') or f'{home} vs {away}'.strip())

        analysis = facts.get('judgment_analysis') if isinstance(facts.get('judgment_analysis'), dict) else {}
        packed = DeepSeekAnalyzer._compact_judgment_payload(facts, analysis)

        gap_block = str(facts.get('missing_data_block') or '').strip()
        if not gap_block:
            gap_report = facts.get('data_gap_report')
            if isinstance(gap_report, dict):
                gap_block = str(gap_report.get('prompt_block') or '').strip()
        gaps = [ln.strip(' -·') for ln in gap_block.splitlines() if ln.strip()]

        payload_json = build_deepseek_compact_payload(
            {'home': home, 'away': away, 'kickoff': str(facts.get('kickoff') or '')},
            valid_count=int(packed['valid_count']),
            missing_count=int(packed['missing_count']),
            model_top_direction=str(analysis.get('model_top_direction') or ''),
            model_top_prob=float(analysis.get('model_top_prob') or 0.0),
            top_discounted_scores=list(packed['top_discounted_scores']),
            gate_result=dict(packed['gate_result']),
            data_gaps=gaps,
        )
        messages = build_compact_messages(payload_json, chinese_directive=FULL_CHINESE_DIRECTIVE)
        try:
            text = deepseek_chat_completion(
                messages, model=model, max_retries=1, timeout=timeout,
            )
            if has_english_prose(text):
                retry_messages = [*messages, {
                    'role': 'user',
                    'content': (
                        '上一版输出里出现了英文句子或英文小标题，不符合要求。'
                        '请把整段研判重写一遍：所有分析文字必须是简体中文，'
                        '包括小标题与术语（赔率/盘口/让球/水位/大小球等）；'
                        '比分、赔率数字、百分比、Δ、pp 原样保留。'
                    ),
                }]
                text = deepseek_chat_completion(
                    retry_messages, model=model, max_retries=1, timeout=timeout,
                )
        except Exception as exc:  # noqa: BLE001 - network/API failure must degrade to a reportable error
            return {
                'available': False,
                'content': '',
                'error': f'{type(exc).__name__}: {exc}',
                'model': model or deepseek_config()['chat_model'],
            }
        if completion_failed(text):
            return {
                'available': False,
                'content': '',
                'error': completion_error() or 'empty_completion',
                'model': model or deepseek_config()['chat_model'],
                'provider': 'deepseek' if deepseek_config()['api_key'] else 'local',
            }
        body = str(text or '').strip()
        return {
            'available': bool(body),
            'content': body,
            'error': '' if body else 'empty_completion',
            'model': model or deepseek_config()['chat_model'],
            'provider': 'deepseek' if deepseek_config()['api_key'] else 'local',
            # 三段结论由载荷的三个键（资金防线 / 门控结论 / 风险提示）界定，
            # 不再做「三步批判性推理」的逐标题校验：那套骨架已随旧提示词删除。
            'reasoning_missing': [],
            'reasoning_ok': True,
            'compact_payload_chars': len(payload_json),
        }

'''

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    text = PIPE.read_text(encoding='utf-8')

    problems = []
    if 'def build_jc_cross_only_payload(' in text:
        problems.append('build_jc_cross_only_payload 仍在')
    if 'def attach_score_odds_cold_hedge(' in text:
        problems.append('attach_score_odds_cold_hedge 仍在')
    if 'def missing_judgement_reasoning_steps(' in text:
        problems.append('missing_judgement_reasoning_steps 仍在')
    if 'SCORE_BOOK_TERMINOLOGY_NOTE =' in text:
        problems.append('SCORE_BOOK_TERMINOLOGY_NOTE 仍在')
    if 'JUDGEMENT_REASONING_PROMPT =' in text:
        problems.append('JUDGEMENT_REASONING_PROMPT 仍在')
    if '_compact_judgment_payload' not in text:
        problems.append('_compact_judgment_payload 未落地')

    if args.check:
        print('pipeline 待处理项：' + ('、'.join(problems) if problems else '无'))
        raise SystemExit(0 if not problems else 1)
    if not problems:
        print('pipeline 已经是目标状态')
        raise SystemExit(0)

    import re

    # 1) 删整段函数/常量
    def cut_function(src: str, marker: str) -> str:
        start = src.index(marker)
        # 回退到紧邻的装饰器行
        head = src[:start]
        lines = head.rstrip('\n').split('\n')
        while lines and lines[-1].lstrip().startswith('@'):
            lines.pop()
        start = len('\n'.join(lines)) + 1
        # 找下一个顶层 def/class/常量块起点
        rest = src[start:]
        match = re.search(r'\n(?=    @staticmethod\n|(?m)^[A-Z_]+ = |^def |^class )', rest)
        end = start + (match.start() + 1 if match else len(rest))
        return src[:start] + src[end:]

    for marker in (
        '    def build_jc_cross_only_payload(',
        '    def attach_score_odds_cold_hedge(',
        '    def missing_judgement_reasoning_steps(',
    ):
        if marker in text:
            text = cut_function(text, marker)
            print('removed function:', marker.strip())

    for marker in (
        'SCORE_BOOK_TERMINOLOGY_NOTE = (',
        'SCORE_BOOK_BOUNDARY_CELLS_NOTE = (',
        'JUDGEMENT_REASONING_PROMPT = (',
    ):
        if marker in text:
            start = text.index(marker)
            head = text[:start]
            lines = head.rstrip('\n').split('\n')
            while lines and lines[-1].lstrip().startswith('#'):
                lines.pop()
            start = len('\n'.join(lines)) + 1
            close = text.index('\n)\n', start) + 3
            text = text[:start] + text[close:]
            print('removed constant:', marker.split(' =')[0])

    # 2) 替换 analyze_match_judgment 整个函数体
    start = text.index('    @staticmethod\n    def analyze_match_judgment(')
    rest = text[start:]
    match = re.search(r'\n(?=    @staticmethod\n)', rest[40:])
    end = start + 40 + (match.start() + 1 if match else len(rest))
    text = text[:start] + HELPERS + NEW_JUDGMENT + text[end:]
    print('replaced analyze_match_judgment + added helpers')

    PIPE.write_text(text, encoding='utf-8')
    print('done. 跑 scripts/build_single_file.py 重建内嵌块。')
