# r21 构建（2026-12-11）

> 状态：**已发布**。tag `v2026.12.11-r21`（annotated，tag 对象 `5399a7f2b304f175ed6be701c71e74335d860072`）指向 master `1bfa224`；GitHub release id `478160456`（<https://github.com/jiafang81yifang/FLAnalyzer/releases/tag/v2026.12.11-r21>，非 draft）已挂附件；安装器 pin 已前移到 `b32bcf4`（`9a74db9` 推上 master）。

## 一句话

r21 = master `b32bcf4`（PR #140「31 项归因规则接回生产」的合并提交）。在 r20 的基础上，31 项归因规则层接回统一收敛仲裁：每场调 `arbitration_inputs` → `order_engine_survivors` → `settle_arbitration`，方向仍只出自 `score_direction_v3`，规则层只在仲裁候选内定序。已知缺口从 2 条降到 1 条（只剩 `market_guardrails`）。

## 版本坐标

| 项 | 值 |
|---|---|
| commit | `b32bcf48c513cbcac5c4ec9c8db82370e9dc1ffc`（`Merge pull request #140`，父 `59992ea`（r20）+ `38f9bea`） |
| 安装器 pin | `install_blade_quant.ps1` 第 115 行 = `b32bcf48c513cbcac5c4ec9c8db82370e9dc1ffc`（指向 `b32bcf4` 本身，不指向改 pin 的提交） |
| 附件（单文件） | `app_v84_hermes_single.py` **4 505 033 B**（`stat -c %s` 实测） |
| sha256 | `82fea9afe594af27ee110734e1e54c40b15984c305469bb019cff67ea457c210` |
| `[build] app_sha256` 前 12 位 | `82fea9afe594` |
| 内嵌 build id | `d594cd01947cd5572beb169fa192a7e4af4fb16d87ce28642a6444c0d58e76fc` |
| 内嵌模块 | **26** 个（AST 解析 `_FLANALYZER_EMBEDDED_HASHES` 实数） |
| 已知缺口 | **GAP 1**：`market_guardrails` |
| tag | `v2026.12.11-r21`（annotated，tag 对象 `5399a7f2b304f175ed6be701c71e74335d860072`，指向 `1bfa224c44a80dca677b572ec03adfb2e9b8aee0`） |
| release 页 | release id `478160456`：<https://github.com/jiafang81yifang/FLAnalyzer/releases/tag/v2026.12.11-r21> |
| 附件直链 | <https://github.com/jiafang81yifang/FLAnalyzer/releases/download/v2026.12.11-r21/app_v84_hermes_single.py>（4 505 033 B，下载实测 sha256 `82fea9af…c210`） |

单文件与 `b32bcf4` 的 `app_v84_hermes.py` 逐字节相同。改 pin 的提交不改 `app_v84_hermes.py`，所以安装命令装到的 app 与本附件逐字节相同。

r20 → r21 体积 +25 148 B（4 479 885 → 4 505 033）。

## 改动的实质（相对 r20）

**归因规则层接回统一收敛仲裁（PR #140）**
r20 删除五阶绞杀引擎后，`score_attribution_rules` 失去唯一的生产调用点，只被打进单文件却不被调用（r20 的 GAP 第二条）。#140 把它接到统一收敛仲裁上：
`app_v84_hermes.py` 第 3468 / 3473 / 3480 行依次调 `arbitration_inputs`、`order_engine_survivors`、`settle_arbitration`。
方向判别没有第二个出处，规则层只对仲裁候选内的比分定序。`scripts/full_audit.py` 的 `KNOWN_UNWIRED_GAPS` 删去该条，`tests/test_runtime.py` 钉 `gaps == 1`，且唯一的 gap 名必须是 `api-import:known-gap:market_guardrails`。

## 门禁（实测于 `1bfa224`（tag commit），严格串行，原始尾部）

`1bfa224` = `b32bcf4` + 改 pin 的提交 `9a74db9`（安装器 pin 与注释、`full_audit` pin 锚点、r20 / r21 文档）+ sweep E5 判据修正
（`scripts/sweep_100k_e2e.py`、`tests/test_sweep_e5_mode_aware.py`），不改任何被构建的模块，所以单文件与 `b32bcf4` 逐字节相同。
九项都在 `1bfa224` 上单跑过，原始输出在 Project store `internal/integration-all-raw/r21-ship-e2e-1bfa224/gates/`。

实测于 `1bfa224`（tag commit）：

| # | 项 | 原始尾部 |
|---|---|---|
| 1 | `verify_embedded_modules.py` | `TOTAL 26  PROBLEMS 0` / `EXIT=0` |
| 2 | `full_audit.py`（`NODE_PATH` 已导出） | `TOTAL 720  PASS 719  FAIL 0  GAP 1` / `EXIT=0`；`pin:*` 六项全 PASS；仓库根无 `reports/` |
| 3 | `full_audit.py --self-test` | `SELFTEST 类别 45  已自检 45  无法自检 0  用例 48  变红 48  未变红 0` / `EXIT=0` |
| 4 | `pytest --collect-only -q` | `3611 tests collected in 2.71s` / `EXIT=0` |
| 5 | `pytest -q -rs`（无 deselect） | `3608 passed, 3 skipped in 1772.60s (0:29:32)` / `EXIT=0` |
| 6 | `build_single_file.py` ×2 | 两次 `82fea9afe594af27ee110734e1e54c40b15984c305469bb019cff67ea457c210`、`stat -c %s` 两次 `4505033`，`cmp` IDENTICAL，与已提交的 app 相同，`git status` 空 |
| 7 | `sweep_1000_regression.py` | `1000 组长跑汇总：通过 1000 / 失败 0 / 共 1000` / `ALL GREEN` / `EXIT=0` |
| 8 | `ruff check . --output-format=concise` | 基线 `b32bcf4` 151 / `1bfa224` 151；去行列号排序后 `comm -13` 0 行，`comm -23` 0 行 |
| 9 | 单文件启动（空目录只放单文件） | AppTest `exceptions: 0`、`st.error blocks: 0`，`score_direction_v3` / `score_discrimination_report` / `score_attribution_rules` 均 `loaded from <embedded:…>`；`streamlit run` headless `health: ok`、`GET / -> 200`、`Traceback count: 0` / `EXIT=0` |

`05d4de1`（回填前那次）实测 3605 collected / 3602 passed, 3 skipped，加 6 条正控前。

- 3 个 skip 与 r20 相同：粘度乘数 TODO、缺 `openpyxl`、live AH HTTP 405。
- sweep E5 模式感知修正：`scripts/sweep_100k_e2e.py` 的逐块标签平衡只判按 HTML 投递的正文，`parse_mode=None` 的空渲染回落正文（Telegram 不做 HTML 解析）不再被误判 `chunk_tag_unbalanced`；不改 app 与内嵌模块，单文件 sha 不变。正控在 `tests/test_sweep_e5_mode_aware.py`（6 条，第 4/5 行比 `05d4de1` 多出的就是这 6 条）。
- 单文件隔离端到端（`1bfa224` worktree 构建产物单独放进空目录，`sweep_100k_e2e.py --cases 1000`）：`REPORT n_cases=1000 produced=1000 failed=0`，E1–E10 全 0，`SWEEP_RC= 0 ISOLATION_OK= True`。
- 方向锁覆盖（第 7 项）：`{'none': 252, '胜': 252, '平': 248, '负': 248}`；表形覆盖 `hot_many/short_many/all_equal/many_missing` 各 250。

## 已知缺口（GAP 1 条，单独计数，不算 PASS）

1. **`market_guardrails`**：四道护栏 + 五阶段清算已内嵌进单文件并随程序分发，但 `app_v84_hermes.py` 从不 import、从不调用；程序用的是更老的 `RiskFirstDecisionEngine` / `apply_hard_risk_gate`。要接线还是从构建清单摘掉，需要单独决定。

## 安装器

`install_blade_quant.ps1` 不读 release 附件：它在第 388/389 行按 `$PinCommit` 从
`raw.githubusercontent.com/$RepoSlug/$PinCommit/$FileName`（及 jsDelivr 镜像）下载 `app_v84_hermes.py`、
`configure_blade_quant.ps1` 与抓取器文件，所以用户装到哪一版只由 `$PinCommit` 那一行决定。

r20 没有单独钉（r20 附件是 `59992ea` 的树，不含 #140，比 master 旧），pin 从 r19 直接前移到 r21：

```
-$PinCommit = 'da59ebbce5d1cb69fa8dde6c74b9394550cb51db'
+$PinCommit = 'b32bcf48c513cbcac5c4ec9c8db82370e9dc1ffc'
```

上方 r19 注释后补了三行 r21 注释，所以 pin 行从第 112 行移到第 115 行。`b32bcf4` 处的 `app_v84_hermes.py`
（`raw.githubusercontent.com/…/b32bcf4…/app_v84_hermes.py` HTTP 200，4 505 033 B，sha256 `82fea9af…`）、
`…/configure_blade_quant.ps1`（HTTP 200）与 jsDelivr 镜像（HTTP 200）均实测可取。

同一提交里 `scripts/full_audit.py` 自检缺陷「pin」的植入锚点同步改成新字面量：锚点就是 pin 行原文，不同步则该缺陷落不了地，
`full_audit --self-test` 报「未变红」。

## 安装命令

```
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/jiafang81yifang/FLAnalyzer/master/install_blade_quant.ps1 | iex"
```

装完核对 `[build] app_sha256=82fea9afe594`（r19 是 `9ca9de0d7435`；r20 未经安装器分发）。

## 下一版候选

1. `market_guardrails` 的去留（接线还是从构建清单摘掉）。
