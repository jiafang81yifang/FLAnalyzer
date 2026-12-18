# 2026-12-18 安装器 pin 前移到 `8c2cefd`（PR #181 合并提交）

> 状态：**pin 已前移。未打 tag、未发 release。** 本文件只记录 pin 与单文件的版本坐标。

## 一句话

`install_blade_quant.ps1` 的 `$PinCommit` 从 `e8f7f5c`（PR #179，已取到的波胆写入 31 项市均列）前移到 `8c2cefd`——PR #181「去掉由首选比分反推的研判结论」合进 master 的那次 **merge commit**。

## 版本坐标

| 项 | 值 |
|---|---|
| 新 pin（`$PinCommit`） | `8c2cefdee8740396cb81119216559c050ccc82c0` |
| 该提交的性质 | merge commit，`parents=f765174 d95cc17`（PR #181，非 squash） |
| 旧 pin | `e8f7f5c83dfa72272bccd703fd282fbab49e4301`（PR #179） |
| 单文件 | `app_v84_hermes.py` **4 817 331 B**（`git cat-file -s` 实测） |
| 单文件 sha256 | `1df8b7f58f566d9bb44ee58f4d47eef06518ccca2d70158bf5822d4ab54e2aa1` |
| 去水 / 识别器 | 相对 `f765174` 未改（`hot_short_dejuice.py`、`system_recognizer.py`、`score_direction_v3.py` diff 为空） |

## 为什么 pin 指向合并提交本身

pin 指向 `8c2cefd`，**不指向改 pin 的这个提交**。改 pin 的提交只动 `install_blade_quant.ps1` 与本文档，不改任何被构建的模块，因此这个提交上的 `app_v84_hermes.py` 与 `8c2cefd` 逐字节相同。

`scripts/full_audit.py` 的 pin 自检锚点用正则（`$PinCommit = '[0-9a-f]{40}'`），不绑定具体版本。
