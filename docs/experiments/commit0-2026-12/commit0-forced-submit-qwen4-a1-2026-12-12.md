# 强制 submit 实验：Qwen4 / Agents-A1，single + hybrid

## 设置

- harness main + `3850a18`：preflight + 强制 submit + 清理 native task 文本里的 JSON 指令
- 任务：flask、sqlparse、trio；模式：single、hybrid
- 1800s/run；native runtime 默认
- single：无 task board
- hybrid：preflight 读 skill + claim；结束后如果仍有 claimed task，harness 自动 submit；然后自动 goal-submit

## Qwen4

| 任务 | 直接 pi | single | hybrid |
|---|---:|---:|---:|
| flask | 26/477（0.0545） | 0/477（0.0000） | **28/477（0.0587）** |
| sqlparse | 42/460（0.0913） | **112/460（0.2435）** | 87/460（0.1891） |
| trio | 215/1152（0.1866） | 209/1152（0.1814） | 209/1152（0.1814） |

## Agents-A1

| 任务 | 直接 pi | single | hybrid |
|---|---:|---:|---:|
| flask | 0/477（0.0000） | 0/477 | 0/477 |
| sqlparse | 5/460（0.0109） | **6/460（0.0130）** | 5/460（0.0109） |
| trio | 153/1152（0.1328） | 153/1152 | 153/1152 |

## 强制 submit 是否生效

所有 hybrid run：

| 项目 | 结果 |
|---|---|
| task 数 | 1 |
| task status | done |
| goal status | done |
| candidates | 2（task + goal） |
| auto_submit | 1 |
| skill_read | 1–2 |
| claims | 1 |

single：

- 无 task board / 无 task；
- A1 single 由 harness 在结束时自动提交 goal；
- Qwen4 single 如果超时则 goal 保持 ready。

结论：**强制 submit 生效了**。hybrid 不再是“workspace 有改动但 task board ready”，而是 task done + goal done；但分数仍来自 workspace，submit 的 content 只是自动摘要。

## 关键观察

- Qwen4 hybrid flask 28，略高于 direct 26；sqlparse 87，高于 direct 42；trio 209，略低于 direct 215。
- Qwen4 single sqlparse 112，高于 direct 42；flask 0，低于 direct 26；trio 209，略低。
- A1 基本不变：single/hybrid 与直接 pi 在 sqlparse/trio 上只有几个测试的差异。
- 单次波动仍然很大（Qwen4 flask 上轮 single 112，这轮 0），不能把单次差异当成稳定提升。

## 注意

- 任务文本里的 selforg JSON 指令已从 native prompt 的 task description 中剥离；之前 `CURRENT TASKS` 会把 “respond exactly one JSON object” 带进 native prompt，这是上一轮 hybrid 行为异常的重要原因。
- 强制 submit 只是让 task/ goal 状态闭环，不改变 grader 从 workspace 取分的逻辑。
- 直接 pi baseline 是旧配置（maxTokens 8192），当前是 32768；trio direct 是 312s 提前结束。
