# r20 已上线构建（2026-12-11）

> 状态：**已发布**。PR #139 以合并提交合入 master（`59992ea`），tag `v2026.12.11-r20` 指向 `59992ea`，GitHub release 已发布并挂附件，`/releases/latest` 指向 r20；安装器 pin 未单独钉 r20（发布时仍为 r19 `da59ebb`），由 r21 直接前移到 `b32bcf4`，见 [r21](2026-12-11-shipped-build-r21.md)。

## 一句话

`v2026.12.11-r20` 把四条分支合流到 `cursor/integration-all`：验收门禁自检（#136）、删除五阶绞杀引擎、`score_direction_v3` 独立模块（#137，含侧别反推空组回落）、核心判别逻辑逐场拆解（#138）。比分只剩统一收敛仲裁一个出处。

## 版本坐标

| 项 | 值 |
|---|---|
| tag | `v2026.12.11-r20`（annotated，tag 对象 `ade589aea5ba`，指向合并提交 `59992ea`；已推送） |
| master 合并提交 | `59992ea407727711ac0050956ed0d870886c3816`（`Merge pull request #139`，父 `7043056` + `99b9297`；树与 `99b9297` 相同） |
| 门禁实测 commit | `d00232c974b86f1a3ab6c763ec5647a62fefce76`（`test(v3): 平局保护四式与布尔 hint 守卫补到会变红`）；其后 `99b9297` 只加本文档 |
| 分支 / PR | `cursor/integration-all` / [#139](https://github.com/jiafang81yifang/FLAnalyzer/pull/139)（base `master`） |
| 安装器 pin | 发布时仍为 r19：`install_blade_quant.ps1` 第 112 行 = `da59ebbce5d1cb69fa8dde6c74b9394550cb51db`；未单独钉 r20，由 r21 直接前移到 `b32bcf48c513cbcac5c4ec9c8db82370e9dc1ffc`（见下文「安装器」） |
| 附件 | `app_v84_hermes_single.py` **4 479 885 B**（`stat -c %s` 实测） |
| sha256 | `bb2ab1db1e1fe793eb499b58820b521d793d9f3d4dacf5f5a70803aea6f33413` |
| `[build] app_sha256` 前 12 位 | `bb2ab1db1e1f` |
| 内嵌 build id | `672df1690ed05c696936516721afe73caef549aa319edd5be4e1b3169fd650b7` |
| 内嵌模块 | **26** 个（AST 解析 `_FLANALYZER_EMBEDDED_HASHES` 实数） |
| release 页 | <https://github.com/jiafang81yifang/FLAnalyzer/releases/tag/v2026.12.11-r20> |
| 附件直链 | <https://github.com/jiafang81yifang/FLAnalyzer/releases/download/v2026.12.11-r20/app_v84_hermes_single.py>（4 479 885 B，下载实测 sha256 `bb2ab1db…33413`） |

单文件与仓库内 `app_v84_hermes.py`（`d00232c`）逐字节相同（`cmp` 无差异，sha256 同上）。

r19 → r20 体积 −36 386 B（−0.81%）：五阶绞杀引擎三模块删除，三个新模块加入。

### tag 原文

```
$ git cat-file -p v2026.12.11-r20
object 59992ea407727711ac0050956ed0d870886c3816
type commit
tag v2026.12.11-r20
tagger Cursor Agent <cursoragent@cursor.com> 1796975612 +0000

v2026.12.11-r20：五阶绞杀删除 + v3 方向判别独立 + 报告拆解 + 门禁自检（PR #139 合入 master）

单文件 app_v84_hermes_single.py：4479885 B，sha256 bb2ab1db1e1fe793eb499b58820b521d793d9f3d4dacf5f5a70803aea6f33413，内嵌模块 26。
合并提交树与门禁实测提交 d00232c 之后的 PR head 99b9297 逐字相同。

$ git ls-remote --tags origin 'v2026.12.11-r20*'
ade589aea5bada06913a5be73cf3d7c1a47240b7	refs/tags/v2026.12.11-r20
59992ea407727711ac0050956ed0d870886c3816	refs/tags/v2026.12.11-r20^{}
```

在 master（`59992ea`）上重建单文件：`stat -c %s` = `4479885`，`sha256sum` = `bb2ab1db1e1fe793eb499b58820b521d793d9f3d4dacf5f5a70803aea6f33413`，与 `d00232c` 实测值相同，build 后 `git status` 空。

## 合并链（`--no-ff`，未 squash，基于 `origin/master` = `7043056`）

| 合并提交 | 来源 | 内容 |
|---|---|---|
| `c7774e2` | `cursor/gate-self-test-0fa9` @ `78b9c81` | #136 门禁自检（每类植入缺陷，红不了就 FAIL） |
| `18c7742` | `cursor/remove-five-stage-siege` @ `caa695f` | 删除五阶绞杀引擎三模块 |
| `6d7523b` | `cursor/direction-v3-standalone` @ `120c85a` | #137 `score_direction_v3` 独立模块 |
| `50d9606` | `cursor/report-discrimination-breakdown` @ `fd0bdcf` | #138 核心判别逻辑逐场拆解 |
| `8e5f4d2` | `cursor/gate-self-test-0fa9` @ `1d91db3` | #136 追加：`reports/` 泄漏修复、`audit_commands` 恢复全局 |
| `7eaa818` | `cursor/direction-v3-standalone` @ `17c5398` | #137 追加：侧别反推空组回落 |

合并后本分支自己的提交：`24b0389`（引擎删除收尾）、`2c68272`（重建内嵌块）、`2944fe3`（自检植入名与新模块撞名）、`d820371`（加回两条仍有生产符号的删测）、`d00232c`（守卫加强）。

## 改动的实质

**一、比分只有一个出处**
五阶绞杀引擎（`critical_matrix_engine` / `market_heat_shortfall` / `okooo_sniffed_parser`）整体删除，`run_critical_matrix` 等三个入口全仓零定义。主推赛果与两个比分只由统一收敛仲裁给出。

**二、`score_direction_v3` 独立模块**
方向 / 平局保护 / 分流的判别本体，内嵌进单文件。`score_direction_v3.py` 与 `17c5398` 逐字相同。侧别反推的判据原文不动（`dev_delta >= 0.5 or (short_cnt - hot_cnt) >= 2`），判完后加可达性：倾向侧 0 项且另一侧有项则回落另一侧，两侧都 0 则「未定」并标 degraded。布尔 hint 层整条删除，五个旧名字在生产代码零命中。

**三、逐场拆解段**
`score_discrimination_report` 渲染层接入三处报告面（DeepSeek 研判 / 机器学习 / 复盘），渲染层不持有阈值。

**四、门禁自检**
`full_audit --self-test` 与 `verify_embedded_modules --self-test` 对每类检查植入一个缺陷，没变红就 FAIL。期望模块集合从 `build_single_file.MODULES` 同源推导，不再有第二份手写清单。

**五、平局保护四式的守卫有牙了**
`C_draw` / `W_balance` / `S_draw,prot` / `P_hot|draw` 逐位对拍，α/τ/β/γ1/γ2 钉现值；缺项分支不许给出 `c_draw`；布尔 hint 原名写回、改名写回、改成不含 hint 字样的名字写回都会红。公式与标定值本身未改。

## 门禁（`d00232c` 实测，严格串行，原始尾部）

| # | 项 | 原始尾部 |
|---|---|---|
| 1 | `verify_embedded_modules.py` | `TOTAL 26  PROBLEMS 0` / `EXIT=0` |
| 2 | `full_audit.py`（`NODE_PATH` 已导出） | `TOTAL 721  PASS 719  FAIL 0  GAP 2` / `EXIT=0`；仓库根无 `reports/` |
| 3 | `full_audit.py --self-test` | `SELFTEST 类别 45  已自检 45  无法自检 0  用例 48  变红 48  未变红 0` / `EXIT=0` |
| 4 | `pytest --collect-only -q` | `3578 tests collected in 2.81s` / `EXIT=0` |
| 5 | `pytest -q -rs`（无 deselect） | `3575 passed, 3 skipped in 1712.56s (0:28:32)` / `EXIT=0` |
| 6 | `build_single_file.py` ×2 | 两次 `bb2ab1db1e1fe793eb499b58820b521d793d9f3d4dacf5f5a70803aea6f33413`，`cmp` IDENTICAL，与已提交的 app 相同，`git status` 空 |
| 7 | `sweep_1000_regression.py` | `1000 组长跑汇总：通过 1000 / 失败 0 / 共 1000` / `ALL GREEN` / `EXIT=0` |
| 8 | `ruff check . --output-format=concise` | master 153 / r20 151；去行列号排序后 `comm -13` 0 行，`comm -23` 2 行 |
| 9 | 单文件启动（空目录只放单文件） | AppTest `exceptions: 0`、`st.error blocks: 0`；`streamlit run` headless `health: ok`、`GET / -> 200`、`Traceback count: 0` / `EXIT=0` |

- 3 个 skip 都是 master 上已有的条件：粘度乘数 TODO、缺 `openpyxl`、live AH HTTP 405。相对 master 测试目录无新增 skip。
- ruff 减少的 2 行：`scripts/runtime_module_self_check.py` 的 F401（#136 新增的 `check_unified_sources` 用上了 `unified_odds_evaluator`）；`tests/test_lock_arbitration_vote.py` 的 C408（siege 改写该测试时去掉了 `dict(...)`）。

## 已知缺口（GAP 2 条，单独计数，不算 PASS，本版不动）

1. **`market_guardrails`**：四道护栏 + 五阶段清算已内嵌进单文件并随程序分发，但 `app_v84_hermes.py` 从不 import、从不调用；程序用的是更老的 `RiskFirstDecisionEngine` / `apply_hard_risk_gate`。要接线还是从构建清单摘掉，需要单独决定。
2. **`score_attribution_rules`**：31 项归因规则层（W-1/L-1/WL-2/D-1/D-2/D-3/O-1/O-2，`order_engine_survivors`）唯一的生产调用点在已删的五阶绞杀 `run_critical_matrix` 里；引擎删除后程序不再 import 它，只有测试与 `scripts/calibrate_thresholds.py` 在用。要接到统一收敛仲裁上还是从构建清单摘掉，需要单独决定。

原第二条 `score_attribution_rules` 已由 PR #140 在 master `b32bcf4` 关掉（统一收敛仲裁每场调 `arbitration_inputs` → `order_engine_survivors` → `settle_arbitration`，方向仍只出自 v3，规则层只在仲裁候选内定序），**未打进 r20 附件**（附件是 `59992ea` 的树，GAP 2）；含它的单文件是 r21，见 [r21](2026-12-11-shipped-build-r21.md)。

## 安装器

`install_blade_quant.ps1` 不读 release 附件，也不钉 tag 或资产名：它在第 385/386 行按 `$PinCommit` 从
`raw.githubusercontent.com/$RepoSlug/$PinCommit/$FileName`（及 jsDelivr 镜像）下载 `app_v84_hermes.py`、
`configure_blade_quant.ps1` 与抓取器文件。所以用户装到哪一版只由第 112 行决定。

r20 发布时 master（`59992ea`）第 112 行 = `da59ebb…`，安装命令装到 r19（`9ca9de0d7435`）。

安装器没有单独钉 r20：r20 附件是 `59992ea` 的树，不含 PR #140 的归因接线，比随后的 master `b32bcf4` 旧。
pin 由 r21 直接从 `da59ebb` 前移到 `b32bcf4`，改动与实测见 [r21](2026-12-11-shipped-build-r21.md)。r20 附件只经 release 页分发。

## 安装命令

```
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/jiafang81yifang/FLAnalyzer/master/install_blade_quant.ps1 | iex"
```

r20 附件不经安装器分发（`[build] app_sha256=bb2ab1db1e1f` 只出现在手动下载的 r20 单文件里）；安装命令现在装到 r21，核对值见 r21 文档。

## 下一版候选

1. 两条 GAP 的去留（见上；第二条已由 PR #140 关掉）。
2. 安装器 pin：未单独钉 r20，由 r21 直接前移到 `b32bcf4`。
