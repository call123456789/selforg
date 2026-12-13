# selforg 全模式 native runtime（Qwen4）

## 结论

上一版只改了 single，hybrid/team 仍然是 JSON action；这次把 **所有组织模式** 的底层 agent 都换成了真正的 native pi：

- 每个 agent 是一个长期运行的 pi 进程；
- 原生 `read/bash/edit/write`，持久 session；
- harness 不再解析 JSON action；
- 多 agent 通过 Store 暴露的 **CLI 任务板** 协调：`list` / `create` / `claim` / `submit` / `send` / `messages` / `goal-submit`；
- `single`、`hybrid`、`team` 只改变 agent 数量、任务分配和协调 prompt，不再改变 agent runtime。

## 代码

- harness 分支 `native-runtime-v10`，commit `82bab55`
  - `selforg/runtime.py`
    - `native_runtime=true` 时所有模式走 `run_native_team()`。
    - 每个 agent 启动一个 native pi 进程；协调通过 `selforg_agent_cli.py`。
    - 如果没有任务：single 自动建一个 execute 任务；hybrid/team 建一个 plan 任务，由 coordinator 分解。
  - `selforg_agent_cli.py`
    - `list`、`create`、`claim`、`submit`、`release`、`send`、`messages`、`goal-submit`。
    - 直接读写 `Store`，保留 claim/lease/submit 语义。
  - `selforg/cli.py`
    - 新增 `native_runtime` 配置。
- benchmark
  - `native_pi_wrapper.py`：把 `/runstate` 和 `/opt/selforg` 暴露给 agent；qwen4 仍用 `--unshare-net` + Unix socket bridge。
  - `bench.py` / `bench_runtime.py`：新增 `--native-runtime`。

## Qwen4 结果（duo，30 分钟，隔离）

| 模式 | agents | score | passed | sqlparse | cachetools | 对比直接 pi |
|---|---:|---:|---:|---:|---:|---:|
| 直接 pi | 1 | 0.3007 | 203/675 | 0 | 203/215 | — |
| **native single** | 1 | **0.2993** | 202/675 | 0 | 202/215 | 基本持平 |
| **native hybrid** | 2 | **0.7763** | **524/675** | **309/460** | 215/215 | **2.58×** |
| native team | 3 | 0.3185 | 215/675 | 0 | 215/215 | +6% |

关键点：

- **single 不再掉分**：202 vs 直接 pi 203，基本一致。
- **hybrid 大幅提升**：524/675，sqlparse 309，cachetools 满；两个 native agent 的任务板协调确实产生了 1+1>2。
- **team 这次没协调好**：3 个 agent 创建了重复的 cachetools/sqlparse 任务，只有 agent-1 贡献；sqlparse 0，只有 cachetools 215。team 的 `min_contributors=3` 也没有满足，summary 是 paused。这是协调 prompt/任务去重问题，不是 agent runtime 问题。
- 所有最终 run 的网络审计：`api.github.com` / `raw.githubusercontent` / `unset PROXY` 命中数为 **0**。

## 任务板观察

hybrid 的任务板：

```text
plan        done
execute     done     Implement cachetools package
execute     ready    Implement sqlparse package
```

虽然 sqlparse 任务状态还是 ready，但 workspace 里 sqlparse 已过 309 个测试；agent 做完了但没有正确 submit，导致 summary 停在 paused。评分只读 workspace，所以分数有效，但 turn 级语义还不完整。

team 的任务板出现重复的 cachetools/sqlparse 任务，说明 coordinator 的“先列任务、去重、再创建”约束不够强。

## 下一步

1. 强化 coordinator prompt：先 `list`，已有任务不得重复创建；每个任务必须有唯一 key/包名。
2. worker 完成后强制 `submit`，否则任务板一直 ready；harness 可以在检测到 workspace 改善后提示/强制 submit。
3. team 模式需要显式 contributor 检查；当前只有 agent-1 贡献，min_contributors=3 不满足。
4. 用 sqlparse/trio 再复测 hybrid，确认 524 不是 duo 特例。

## 证据

- 汇总：`results/commit0-qwen4-native-allmodes-2026-12-10.json`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/v10native-{single,hybrid,team}-duo*/`
- harness：`native-runtime-v10`，commit `82bab55`；服务器 `/data/angli/selforg-harness-v10`
