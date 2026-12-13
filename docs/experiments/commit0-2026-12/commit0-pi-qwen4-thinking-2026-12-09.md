# Qwen4 开思考：Commit0 四题直接 pi 复测

## 设置

- 模型：`qwen4/Qwen4-35B-A3B-Q6_K`，Q6_K GGUF，llama.cpp，2×RTX 3090。
- **thinking = high**：pi 使用 `--thinking high`，provider 的 `thinkingFormat="qwen-chat-template"` 发送 `enable_thinking=true`。
- 服务端临时把 `--chat-template-kwargs` 从 `reasoning_effort=off` 改为 `reasoning_effort=high`；否则 `enable_thinking=true` 会与 off 冲突并 500。
- pi 的 `maxTokens` 从 8192 提到 32768；context 仍 131072。
- 直接 pi 原生工具，bubblewrap 隔离（隐藏 `/data3`、`/data4`、`/data1`、`/data/c0repos` 和 benchmark 仓库；Flask site-package 已移除）。
- 每题 30 分钟上限，四题各 1 次。

## 结果

| 任务 | thinking off | **thinking high** | passed / 总数 | tool calls | tokens | 状态 |
|---|---:|---:|---:|---:|---:|---|
| flask | 26 / 477（0.0545） | **139 / 477（0.2914）** | 139 / 477 | 281 | 17.42M | 30 min timeout |
| sqlparse | 42 / 460（0.0913） | **0 / 460（0.0000）** | 0 / 460 | 20 | 0.76M | 正常结束，提前放弃 |
| duo | 203 / 675（0.3007） | **215 / 675（0.3185）** | 215 / 675 | 92 | 4.88M | 30 min timeout |
| trio | 215 / 1152（0.1866） | **241 / 1152（0.2092）** | 241 / 1152 | 126 | 7.25M | 30 min timeout |

duo 的 215/675 全部来自 cachetools（215/215），sqlparse 仍为 0。trio 的 241 = sqlparse 26/460 + cachetools 215/215 + flask 0/477。

## 解读

- **思考对 flask 帮助最大**：26 → 139 passed，约 5.3 倍；duo/trio 也有小幅提升（+12、+26 个测试）。
- **sqlparse 反而变差**：thinking high 下只做了 20 次工具调用就正常结束（不是 30 分钟超时），没有修好导入链；off 模式下还能做 42 个测试。
- 思考模式的代价很大：flask 单题 17.4M tokens、281 次工具调用，30 分钟仍超时；duo/trio 也都在 30 分钟上限被截断。
- 仍远低于 DeepSeek 的直接 pi：DeepSeek flask 481/482、trio 1080/1152；Qwen4-35B-A3B 开思考后 flask 139、trio 241。

## 服务端状态

- 实验期间临时使用 `reasoning_effort=high`；跑完后已恢复为原来的 `reasoning_effort=off`，并验证 `pi --thinking off` 返回 `READY`。
- `/data2/angli/selforg-pi-keys/models.json` 的 qwen4 `maxTokens` 现在是 32768（原 8192），备份在 `models.json.bak-20261209-195955`。
- 没有修改模型权重或量化格式；仍是 Qwen4-35B-A3B Q6_K，不是 Qwen4-Max。

## 证据

- 原始结果：`results/commit0-pi-qwen4-thinking.json`
- 汇总：`results/commit0-pi-qwen4-thinking-summary-2026-12-09.json`
- 服务器 run 目录：`/data/angli/selforg-benchmarks-v4/runs/pi-qwen4-*-20261209-200921/`
- runner：`run_pi_standalone_commit0.py`（新增 `--thinking` 参数）
