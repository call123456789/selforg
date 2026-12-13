# Preflight 实验：Qwen4 / Agents-A1，single + hybrid

## 设置

- harness main + preflight commit `fa82847`
- 任务：flask、sqlparse、trio；模式：single、hybrid
- 每个 run 1800s；native runtime 默认
- Qwen4：`qwen4/Qwen4-35B-A3B-Q6_K`
- A1：`agensh/Agents-A1`（全局可用 key）
- single：**不使用 task board**
- hybrid：启动后 `preflight --mode hybrid` 读取 skill 并 claim 一个 ready task；prompt 要求 claim 后再编辑、退出前 submit

## Qwen4

| 任务 | 直接 pi | v10 single | v10 hybrid |
|---|---:|---:|---:|
| flask | 26/477（0.0545） | **112/477（0.2348）** | 0/477（0.0000） |
| sqlparse | 42/460（0.0913） | 0/460（0.0000） | **112/460（0.2435）** |
| trio | 215/1152（0.1866） | 215/1152（0.1866） | 207/1152（0.1797） |

## Agents-A1

| 任务 | 直接 pi | v10 single | v10 hybrid |
|---|---:|---:|---:|
| flask | 0/477（0.0000） | 0/477（0.0000） | 0/477（0.0000） |
| sqlparse | 5/460（0.0109） | 3/460（0.0065） | 0/460（0.0000） |
| trio | 153/1152（0.1328） | **197/1152（0.1710）** | 153/1152（0.1328） |

## Preflight 是否生效

| 模式 | skill_read | claim | task submit（candidate） |
|---|---:|---:|---:|
| Qwen4 hybrid flask | 1 | 1 | 0 |
| Qwen4 hybrid sqlparse | 1 | 1 | 0 |
| Qwen4 hybrid trio | 2 | 2 | 0 |
| A1 hybrid flask | 1 | 1 | 0 |
| A1 hybrid sqlparse | 1 | 1 | 0 |
| A1 hybrid trio | 1 | 1 | 0 |

结论：

- **preflight 的“读 skill + claim”生效了**：所有 hybrid run 都有 `skill_read` 和 `task_claimed`；
- **submit 仍然没有发生**：所有 hybrid run candidates 都是 0；
- A1 hybrid 还在 claim 后提前结束（summary `native_finished_incomplete`），没有进入完整工作/提交；
- 因此 hybrid 分数仍然来自 workspace，不是来自 task 提交；summary 多为 paused。

## 解读

- single 去掉 task board 后，Qwen4 flask 从 0 提升到 112；trio 持平；sqlparse 仍然 0。
- Qwen4 hybrid 的 sqlparse 到 112，但 flask 仍 0；trio 207。
- A1 single trio 从 153 提升到 197；A1 hybrid 没有超过 single。
- 当前 preflight 只解决了 **claim 前状态**，没有解决 **工作完成后 submit**；下一层需要强制 submit 或只按 candidate 评分。

## 文件

- 结果 JSON：`results/commit0-preflight-qwen4-a1-2026-12-11.json`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/v10pf-*`
- 代码：harness commit `fa82847`
