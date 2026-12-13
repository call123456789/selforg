# 直接用 pi agent 测 Commit0（不经过 selforg-harness）

## 设置

- 直接运行 `pi` 原生 coding agent（read/bash/edit/write 工具），不经过 selforg 的 JSON action 循环。
- 模型：`deepseek/deepseek-flash`、`qwen4/Qwen4-35B-A3B-Q6_K`。
- 每个任务最多 30 分钟；任务：flask、sqlparse、duo、trio。
- 工作区是 Commit0 的 stripped repo；评分用原有 `commit0_adapter`，pristine tests 恢复后跑 pytest。
- **隔离**：pi 跑在 bubblewrap 里，隐藏 `/data3`、`/data4`、`/data1`、`/data/angli/c0repos` 和 benchmark 仓库；Flask 的 site-package 引用已从 `c0flask-env` 删除。模型 API 可达，但 shell 的外网请求被无效代理拦截。

## 结果

| 任务 | 模型 | adapter score | passed / 总数 | failed | skipped | 时间 | tokens | tool calls |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| flask | DeepSeek | **1.000000**（capped） | 481 / 477 | 1 | 2 | 20.1 min | 86.1M | 470 |
| flask | Qwen4 | 0.054507 | 26 / 477 | 126 | 2 | 30 min（timeout） | 40.3M | 639 |
| sqlparse | DeepSeek | 0.000000 | 0 / 460 | — | — | 20.5 min | 102.1M | 756 |
| sqlparse | Qwen4 | 0.091304 | 42 / 460 | 418 | 0 | 30 min（timeout） | 51.2M | 743 |
| duo | DeepSeek | 0.308148 | 208 / 675 | 7 | 0 | 15.0 min | 79.6M | 702 |
| duo | Qwen4 | 0.300741 | 203 / 675 | 12 | 0 | 30 min（timeout） | 56.5M | 792 |
| trio | DeepSeek | **0.937500** | 1080 / 1152 | 77 | 2 | 26.4 min | 45.3M | 311 |
| trio | Qwen4 | 0.186632 | 215 / 1152 | 0 | 0 | 5.2 min | 5.4M | 115 |

### Agents-A1

新加的 `agensh1/2/3`（来自 sciMAS 的 a1/a2/a3 key）当前仍全部 `429 quota_exceeded`；**原有全局 `agensh` key 可以正常调用**，因此用 `agensh/Agents-A1` 跑完了四题。

| 任务 | adapter score | passed / 总数 | 时间 | tokens | tool calls | 说明 |
|---|---:|---:|---:|---:|---:|---|
| flask | 0.000000 | 0 / 477 | 14.5 min | 2.18M | 74 | 正常结束，未超时 |
| sqlparse | 0.010870 | 5 / 460 | 12.8 min | 1.23M | 51 | 正常结束 |
| duo | 0.226667 | 153 / 675 | 1.7 min | 0.13M | 14 | 只有 cachetools 153/215；提前结束 |
| trio | 0.132812 | 153 / 1152 | 2.2 min | 0.18M | 20 | 只有 cachetools 153/215；flask/sqlparse 0 |

A1 的 API 本身可用，但直接 pi 下的 coding agent 行为明显弱于 DeepSeek：flask/sqlparse 基本没修好，duo/trio 只完成 cachetools 就提前结束，不是 30 分钟超时。

**注意 grader 公式**：`commit0_adapter` 的 score 是 `passed / denominator`，且封顶 1.0，**不扣 failures**。所以 DeepSeek flask 显示 1.0，但实际是 481 passed + 1 failed + 2 skipped；按 `passed/(passed+failed)` 是 0.9979。DeepSeek trio 的 0.9375 是 1080/1152，实际还有 77 failed、2 skipped。

DeepSeek sqlparse 的 0 分不是简单“没做”：pi 会话跑了 20.5 分钟、102M tokens、756 次工具调用，但生成的代码让测试挂起，grader 120 秒超时，无法得到通过的测试数。Qwen4 trio 的 215/1152 只来自 cachetools（215/215），sqlparse 和 flask 都是 0。

## 与 selforg-harness 的对比

| 任务 | selforg DeepSeek | 直接 pi DeepSeek | selforg Qwen4 | 直接 pi Qwen4 | 直接 pi A1 |
|---|---:|---:|---:|---:|---:|
| flask | 0.0126–0.0168（v7） | **1.000（481/482）** | 0.0 | 0.0545（26/477） | 0.0（0/477） |
| sqlparse | 0.028–0.035（single） | 0（测试挂起） | 0.0–0.0109 | 0.0913（42/460） | 0.0109（5/460） |
| duo | 0.227–0.327 | 0.308（208/675） | 0.227–0.259 | 0.301（203/675） | 0.227（153/675） |
| trio | 0.160–0.205 | **0.9375（1080/1152）** | 0.133–0.148 | 0.187（215/1152） | 0.133（153/1152） |

直接 pi 对 DeepSeek 的提升非常明显，尤其是 flask/trio；duo 与 selforg 高端接近；sqlparse 反而因生成代码挂起而失败。Qwen4 在 duo 上从约 0.23–0.26 提升到 0.30，trio 从 0.13–0.15 提升到 0.187，flask 也从 0 提升到 0.055；但整体仍明显弱于 DeepSeek。

## 重要污染与修正

第一轮未隔离的直接 pi 结果不能使用：

- DeepSeek 在 `/data3/yqqiu/anaconda3/lib/python3.12/site-packages/flask` 找到参考实现并复制，得到 478 passed/4 failed 的假高分。
- Qwen4 曾对 `c0flask-env` 执行 editable install，把 `site-packages/flask` 变成指向自己工作区的 symlink。
- 另外发现 `commit0_adapter` 的 sqlparse 题面硬编码了 `src/flask/` 和 `import flask`，已在 `4036ed3` 修正。
- 已删除污染 run、移除 `c0flask-env` 里的 Flask 引用，并用 bubblewrap 隐藏参考目录后重跑；上面的表全部来自隔离后的第二轮。

## 限制

- 每题只跑 1 次，30 分钟上限；直接 pi 没有 selforg 的决策预算/agent 预算概念。
- 直接 pi 可以使用模型自身的预训练知识（例如 Flask 的实现），这不是读取参考文件；本题面本身是公开库，无法区分“重建”与“记忆”。
- 评分器的 `passed/denominator` 公式会忽略 failures 并封顶 1.0，本文同时报告 passed/failed/skipped。
- Agents-A1 的新 key（agensh1/2/3）仍然 `429 quota_exceeded`；本轮用原有可用的 `agensh` key 跑了四题。

## 证据

- 汇总：`results/commit0-pi-isolated-summary-2026-12-09.json`
- 原始批次：`results/commit0-pi-isolated.json`
- 补评分记录：`results/commit0-pi-isolated-graded.json`
- A1 汇总：`results/commit0-pi-a1-summary-2026-12-09.json`
- runner：`run_pi_standalone_commit0.py`
- 服务器 run 目录：`/data/angli/selforg-benchmarks-v4/runs/pi-{deepseek,qwen4}-*-20261209-154501/`
