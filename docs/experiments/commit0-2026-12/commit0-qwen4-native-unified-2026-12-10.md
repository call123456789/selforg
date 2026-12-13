# native runtime 统一：单初始 agent、单种子任务、无固定角色

## 统一后的规则

按你的要求，去掉了 native runtime 里的模式化编排：

- **所有模式初始只有 1 个 agent**；
- **所有模式只 seed 一个任务**：标题 `Complete the goal`，description 就是 goal 文本，acceptance 就是 goal acceptance；
- **不再指定 coordinator/worker**；
- prompt 只包含 goal、acceptance、任务板、CLI、当前 agents，以及组织 skill 的路径；
- agent 自己决定 solo / create task / spawn peer；
- 组织方式的差异只来自：
  1. `/opt/selforg/selforg/skills/organization/<mode>/SKILL.md`；
  2. Store 的 `Organization.violation` gate；
  3. 配置里的 `max_agents` / `min_contributors`（属于 gate）。
- `spawn` 加进了 `selforg_agent_cli.py`；Runner 轮询 Store，新 agent 自动启动。
- 单 agent 路径不再用 coordinator/worker 角色 prompt。

## 代码

- harness：`native-runtime-v10`，commit `f0cfa6f`
  - `selforg/runtime.py`：`native_team_prompt(agent)` 不再接受 coordinator；所有模式同一个 prompt 模板；seed 统一 `goal-task`；`run_native_team()` 只启动第一个 agent，动态发现并启动 spawned agents。
  - `selforg_agent_cli.py`：新增 `spawn`；`list` 返回 agents/capacity。
  - `selforg/cli.py`：`native_runtime` 强制 1 个初始 agent。
- benchmark：`bench_runtime.py` 在 `native_runtime` 下强制 `workers=1`；`max_agents/min_contributors` 仍由 Store gate 使用。

## Qwen4 结果（duo，30 分钟，隔离）

| 模式 | 初始 agent | seed | 实际 agents | score | passed | 说明 |
|---|---:|---|---:|---:|---:|---|
| single | 1 | goal-task | 1 | 0.2993 | 202/675 | 与直接 pi 203 持平 |
| **hybrid（统一后）** | 1 | goal-task | 2 | 0.3185 | 215/675 | 只完成 cachetools；sqlparse 0 |
| **team（统一后）** | 1 | goal-task | 4 | 0.2919 | 197/675 | 只完成 cachetools；team gate 未满足 |
| hybrid（统一前，2 初始 + 强制 coordinator/plan） | 2 | plan | 2 | **0.7763** | **524/675** | 对照：角色/计划编排曾是主要增益 |
| team（统一前，3 初始 + 强制 coordinator/plan） | 3 | plan | 3 | 0.3185 | 215/675 | 只有 agent-1 贡献 |
| 直接 pi | 1 | — | 1 | 0.3007 | 203/675 | baseline |

## 关键发现

统一后差异确实只剩 skill + Store gate，但 **Qwen4 目前不会仅凭 skill 自己组织起来**：

- hybrid 只 spawn 了 1 个 peer；任务板留下 `Complete the goal` 和 `Implement sqlparse ...` 都是 ready，没有 owner/submit；
- team spawn 了 4 个 agent，但只有 `agent-4` 成为 contributor；`min_contributors=3` 和两个 execute 作者都没有满足；
- 统一前的 hybrid 524 分，主要来自“强制 coordinator + plan seed”这套编排，而不是 agent 自己读 skill 后的自发组织。

所以现在可以诚实地说：

> 运行时和 seed 已经统一，差异只剩 skill 和 Store gate；但 skill 目前只是“可读文档”，Qwen4 并不会主动读并执行它。要真正只靠 skill 达到原来的 524，需要把组织方法写得更可执行，或者增加一个通用的“如何组织”skill/工具，而不是恢复固定 coordinator 角色。

## 下一步建议

1. 把 `organization/<mode>/SKILL.md` 改成**可执行 checklist**（第一步 list、第二步判断 solo/fan-out、第三步 create/claim/submit、第四步 spawn 条件），而不是描述性文本。
2. 在 native prompt 中加一个通用 `skills` 命令/索引，让 agent 不必猜路径；仍由 agent 自己决定读哪个。
3. 给 `spawn` 增加“自动带上 task 的 brief”或 `delegate` 命令，降低多 agent 的协调成本。
4. team gate 保留；但需要让 lead 能明确看到“还差几个 contributor / execute 作者”，这可以由 Store gate 错误信息和 skill checklist 提供。

## 证据

- 汇总：`results/commit0-qwen4-native-unified-2026-12-10.json`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/v10u-{single,hybrid,team}-*`
- harness：`native-runtime-v10`，commit `f0cfa6f`；服务器 `/data/angli/selforg-harness-v10`
