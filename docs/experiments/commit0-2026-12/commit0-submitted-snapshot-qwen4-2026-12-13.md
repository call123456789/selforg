# Qwen4：submit snapshot 评分实验

## 改了什么

- hybrid/centralized/decentralized：
  - preflight 读 skill + claim；
  - agent 退出时仍 claimed 的 task 由 harness auto-submit；
  - 所有 task 完成后 auto goal-submit；
  - goal 完成后把 `work/shared` 快照到 `run/submitted/work/shared`，写 `submitted/READY`；
  - **grader 只评 submitted snapshot，不再直接评 live workspace。**
- 如果非 single 模式没有 `submitted/READY`，benchmark 直接 score 0。
- single：仍然没有 task board，直接从 live workspace 评分。
- native prompt 中 task description 的 JSON action 指令已剥离。

## Qwen4 结果（1800s/题）

| 任务 | 直接 pi | single | hybrid |
|---|---:|---:|---:|
| flask | 26/477（0.0545） | 38/477（0.0797） | **87/477（0.1824）** |
| sqlparse | 42/460（0.0913） | 0/460（0.0000） | **119/460（0.2587）** |
| trio | 215/1152（0.1866） | **318/1152（0.2760）** | **330/1152（0.2865）** |

## Submit / snapshot 审计

所有 hybrid run：

| 项目 | 结果 |
|---|---|
| task status | `done` |
| goal status | `done` |
| candidates | 2（task + goal） |
| `submitted/READY` | 存在 |
| evaluation `graded_workspace` | `submitted` |

- flask：`auto_submit=1`（agent 未自己 submit，harness 自动提交）
- sqlparse：`auto_submit=1`
- trio：`auto_submit=0`，agent 自己完成了 submit，harness 仍然生成最终 snapshot

single：

- 无 task board，无 claim/submit；
- 直接从 live workspace 评分，`graded_workspace=workspace`。

## 解读

- submit 现在真的影响评分：非 single 没有 submitted snapshot 就是 0。
- Qwen4 hybrid 三个任务都明显高于直接 pi：flask +61、sqlparse +77、trio +115 个测试。
- Qwen4 single 仍然波动很大：flask 38、sqlparse 0、trio 318；trio 很好，sqlparse 仍为 0。
- 单次实验，不能把差异当成稳定均值；同模型之前 single/sqlparse 曾出现 0/112 的不同结果。

## 注意

- 直接 pi baseline 是旧配置（maxTokens 8192），trio direct 为 312s 提前结束；不是完全同预算对照。
- snapshot 在 goal 完成后生成；如果 agent 在 submit 后继续修改 workspace，最终 snapshot 会包含这些修改（harness 在进程退出后拍摄）。
- 评分仍然使用 workspace 内容，只是来源从 live workspace 变成 submitted snapshot；candidate 的 text summary 不参与 pytest。

## 文件

- 结果 JSON：`results/commit0-submitted-snapshot-qwen4-2026-12-13.json`
- 代码：harness `2ea796f` + `178ced2`；bench `97d505e`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/v10snap-qwen4-*`
