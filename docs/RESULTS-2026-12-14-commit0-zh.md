# selforg-harness：Commit0 工程基准实验报告

日期：2026-12-14　基准：Commit0 官方 lite 固定四库　后端：`qwen4-35b-a3b` 与 DeepSeek 官方 `deepseek-flash`　Harness：`v6.3-eng@885db1f` 与最新 `main@46406db`

## 0. 结论

本报告合并两组严格控制、无参考实现泄漏的 Commit0 实验。两组使用的模型、harness 和
预算制度不同，必须分别看，不能混成一个平均分：

1. **`v6.3-eng` × `qwen4-35b-a3b`：**
   - 100 万 token 下，single 和 hybrid 都停留在 skeleton 基线 `99/502`；
   - 200 万 token 下，single 正常完成并达到 `496/502`，hybrid 创建 4 个 agent 后
     耗尽预算，仅达到 `248/502`；
   - 没有复现组员历史报告中的 hybrid 正收益。
2. **最新 `main@46406db` × DeepSeek Flash：**
   - 100 万：single `105/502`，hybrid `92/502`；
   - 200 万：single `130/502`，hybrid `40/502`；
   - 300 万：single `136/502`，hybrid `69/502`；
   - 三档预算下 hybrid 均低于 single，且三次都真实创建了 4 个 agent。

核心结论：

> 最新 native-v10 的多 agent 链路能够创建 peer，并把独立仓库分配给不同 owner；
> 但在当前无泄漏、等总预算、同模型协议下，hybrid 没有超过 single。当前主要瓶颈是
> 共享总预算导致每个 peer 实际可用的上下文很小、native 工具缺少 checkpoint/rollback、
> 以及提交前没有强制全量集成验证。

## 1. Benchmark 是什么

Commit0 把真实 Python 库的函数体替换为 `pass`，保留函数签名、docstring、包结构和
公开测试，要求 agent 从零骨架恢复库的实现。评分不是在问答层面判断，而是运行该库
的官方测试，按通过测试数/参考测试数计算得分。

本轮固定四个相互独立的官方 `lite` 任务：

| 任务 | 内容 | 官方测试数 |
|---|---|---:|
| `simpy` | 离散事件仿真、process、event 和资源模型 | 141 |
| `deprecated` | deprecation decorator、class/metaclass 和 Sphinx 适配 | 172 |
| `wcwidth` | Unicode 显示宽度、零宽字符和 emoji 序列 | 39 |
| `voluptuous` | schema、validator 和错误信息系统 | 150 |

合计 502 个测试。四个任务均来自官方 `lite` split，运行前固定，不按模型得分挑题。
官方清单中的 `tinydb` 因 skeleton 自带非法的 Poetry 元数据、无法在当前工具链中生成
可用环境，按运行前固定规则替换为清单中的下一个未使用任务 `voluptuous`。

## 2. 为什么这个 benchmark 对研究有用

Commit0 同时具有两个对多 agent 研究很重要的属性：

1. **天然可拆分。** 四个库几乎无 import 耦合，每个 repo 可以由一个 peer 独占，符合
   fan-out 所需的“独立路径、独立验收”条件。
2. **工作量真实且长。** 它不是几个函数的小练习；每个库都需要理解接口、读测试、
   编写大量实现并持续修复回归，因此可以测试单 agent 上下文与工作容量是否成为瓶颈。

如果 hybrid 在独立多库上仍然不能超过 single，那么问题至少不只是“任务不够可拆”，
还可能来自预算分配、任务创建成本、上下文重建、并发修改和缺少回滚机制。

## 3. 实验协议

### 3.1 两种组织模式

- **single：** 1 个 agent 在共享 workspace 中顺序处理四个仓库；
- **hybrid：** 1 个初始 agent 观察四个独立 repo，可创建 peer，并把不同仓库分配给
  不同 owner；
- 两个模式使用同一模型、同一组任务、同一公开测试环境和同一官方 Docker evaluator；
- `hybrid` 的最大 agent 数为 4，但允许按需选择 solo。

### 3.2 预算设置

#### A. `v6.3-eng` × Qwen4

先运行 100 万 token；观察到两边都未产生有效代码后，再运行 200 万 token。
200 万轮次的配置为：

```text
max_agents = 4
max_decisions = 240 (single) / 320 (hybrid)
max_tokens = 2,000,000
wall clock = 3 hours
```

token 上限在每次后端调用前检查，所以并发中的最后一次调用可能使记录值略超上限；
hybrid 的 `2,056,010` 属于这种尾差。

#### B. 最新 `main` × DeepSeek Flash

- Pi `1.10.0`，deepseek-flash，thinking off；
- `single`：1 个 agent，顺序处理四个仓库；
- `hybrid`：最多 4 个 agent，共享一个总预算；
- 分别测试 1,000,000、2,000,000、3,000,000 三档总 token 上限；
- 所有 run 最终都由 Commit0 官方 Docker evaluator 评分。

### 3.3 无参考实现泄漏的隔离

早期 Commit0 pilot 的工作区保留了原仓库 `.git` 父提交，并且虚拟环境中可见参考包；
审计发现至少一次 agent 尝试过 `HEAD~1` 和 `site-packages`，所得近满分不可作为有效
证据。该组数据已重命名并排除。

正式实验做了以下隔离：

- 用 `git archive commit0` 只导出 skeleton tree；
- 每个 repo 新建只有单个 root commit 的仓库，不保留父提交；
- 删除 `voluptuous/bin` 中随仓库携带的预构建虚拟环境；
- 整个 harness 运行在 `bubblewrap` 中；
- agent 只能看到当前 run 工作区、公开测试、Python 运行时和 selforg 源码；
- 不暴露原 benchmark 仓库、用户 home 或 Docker socket；
- 本地测试 venv 只装测试依赖，不安装四个目标包的参考版本；
- run 结束后把 source diff 转移到外部历史副本评分；
- 评分前恢复 `tests/` 和 README；
- 最终由 Commit0 官方 Docker evaluator 评分。

泄漏审计确认：

- clean run 的 SQLite 状态中没有原始 benchmark 路径；
- `HEAD~1` 只出现在针对 root commit 的失败命令中；
- editable 包路径只指向当前净化工作区；
- 所有进入评分的测试文件均为 skeleton 原版；
- 提交给 evaluator 的 patch 只包含 source changes。

## 4. 结果细节

### 4.1 `v6.3-eng` × Qwen4

| 预算 | 模式 | 完成 | 官方通过 | 平均通过率 | agent 数 | token |
|---|---|---:|---:|---:|---:|---:|
| 100 万 | single | 否 | 99/502 | 0.1754 | 1 | 855,964 |
| 100 万 | hybrid | 否 | 99/502 | 0.1754 | 4 | 1,024,815 |
| 200 万 | single | **是** | **496/502** | **0.9858** | 1 | 1,101,151 |
| 200 万 | hybrid | 否 | 248/502 | 0.4237 | 4 | 2,056,010 |

200 万预算的分库结果：

| 仓库 | skeleton | single | hybrid |
|---|---:|---:|---:|
| `simpy` | 83/141 | **140/141** | 83/141 |
| `deprecated` | 15/172 | **169/172** | 15/172 |
| `wcwidth` | 1/39 | **38/39** | 1/39 |
| `voluptuous` | 0/150 | **149/150** | **149/150** |
| **合计** | **99/502** | **496/502** | **248/502** |

关键观察：

- 100 万预算对两种模式都不够，主要消耗在阅读测试、理解骨架、拆任务和重复验证；
- 200 万时 single 完成全部四个库，只漏 6 个测试；
- hybrid 确实创建 4 个 repo task 和 4 个 owner，但只有 `voluptuous` 产出有效实现；
- hybrid 在 2,056,010 token 处触发上限，说明分工行为存在，但没有转化为整体产能。

### 4.2 最新 `main` × DeepSeek Flash

| 总预算 | 模式 | agent | 模型调用 | token | 官方通过 | 等权平均通过率 |
|---|---:|---:|---:|---:|---:|---:|
| 100 万 | single | 1 | 25 | 958,239 | **105/502** | **0.2138** |
| 100 万 | hybrid | 4 | 57 | 1,003,088 | 92/502 | 0.1534 |
| 200 万 | single | 1 | 32 | 2,000,430 | **130/502** | **0.3741** |
| 200 万 | hybrid | 4 | 95 | 2,011,316 | 40/502 | 0.0708 |
| 300 万 | single | 1 | 66 | 2,934,970 | **136/502** | **0.4126** |
| 300 万 | hybrid | 4 | 125 | 3,055,146 | 69/502 | 0.1052 |

骨架基线为 `99/502`。分库结果：

| 预算 | 模式 | `simpy` | `deprecated` | `wcwidth` | `voluptuous` |
|---|---:|---:|---:|---:|---:|
| 100 万 | single | 83/141 | 15/172 | **7/39** | 0/150 |
| 100 万 | hybrid | 46/141 | **45/172** | 1/39 | 0/150 |
| 200 万 | single | 83/141 | 15/172 | **32/39** | 0/150 |
| 200 万 | hybrid | 24/141 | 15/172 | 1/39 | 0/150 |
| 300 万 | single | 83/141 | 15/172 | **38/39** | 0/150 |
| 300 万 | hybrid | 0/141（超时） | **68/172** | 1/39 | 0/150 |

关键观察：

- 最新 main 的 hybrid 三次都创建了 4 个 agent，并把四个仓库分配为独立任务；
- single 的得分全部主要来自 `wcwidth`，随着预算从 1M 增至 3M，从 7 提到 38/39；
- hybrid 在 1M 时分别推进 `simpy` 和 `deprecated`，但两项都低于原 skeleton；
- 2M/3M 时未产生稳定累计进展，且破坏已有通过测试；
- 3M hybrid 的 `simpy` 出现死循环，官方 evaluator 在 300 秒后超时，计 `0/141`；
  正常 `simpy` 只需数秒，因此这是实现问题，不是评分器环境故障。

## 5. 这个实验对研究有什么帮助

1. **它是最直接的多库独立 shard 测试。** 任务本身满足 fan-out 条件，不需要人为把
   无关问题拼在一起。
2. **它区分了“会分工”和“分工后更有效”。** hybrid 可以正确创建 4 个 owner，但
   最终通过测试数没有增加，说明组织行为存在与组织收益是两件事。
3. **它暴露了预算公平性的定义问题。** 当 hybrid 有 4 个 agent 共享同一总预算时，
   每个 peer 平均只获得 `总预算/agents`，而 single 可以把整个预算用于同一上下文。
   即使总 token 完全相同，信息与推理容量也并不对等。
4. **它提供版本对照。** `v6.3-eng` 和 `main@46406db` 在同一四库上都没有正收益，
   说明当前问题不只是一次旧版 prompt 或单次随机波动。
5. **它为后续工程改进提供了具体抓手。** 最值得修的是 checkpoint/rollback、
   每 agent 预算、提交前全量验证和可观测的 token 拆分。

## 6. 主要问题可能在哪里

1. **共享总预算挤压每个 peer。** 200 万预算分给 4 个 peer 后，平均约 50 万；每个
   peer 都要重新读 repo、测试和任务说明，实际写实现的容量不足。
2. **native-v10 没有把 checkpoint/restore 暴露给 native agent。** 旧版工程协作规则
   依赖 checkpoint/restore，但当前 Pi 工具只有 read/bash/edit/write；peer 修改破坏已
   通过测试后无法自动回滚。
3. **提交前集成不足。** 多个 owner 分别完成后，没有强制 lead 对最终 workspace
   运行全量公开测试，导致局部修改覆盖或破坏已有通过项。
4. **single 的连续上下文更有效。** 同一 agent 可以连续利用上一轮测试输出和修改状态；
   hybrid 为四个 peer 建立四份上下文，并额外消耗 token 做任务描述、汇总和检查。
5. **任务分配与 token 分布不稳定。** 三次 hybrid 都创建 4 个 agent，但不同 run 中
   lead 和 peer 的实际工作量差异很大，难以归因到固定分工策略。
6. **长程代码实现本身困难。** Commit0 是完整库重建，不是局部 bug 修复；模型在 3M
   token 内仍未完成任一完整库，说明单个任务的推理深度可能主导结果。

## 7. 启发与改进建议

1. **先修 native 工具链，再增加题目。** 把 checkpoint/restore、提交前全量测试和
   每个 peer 的验收结果暴露给 native agent。
2. **重新定义 token 公平性。** 至少并行比较两种协议：
   - 全局总预算相同；
   - 每个 agent 独立预算相同；
   二者回答的是不同问题，不能只保留一种。
3. **按仓库预估分配预算。** 先让 lead 做只读规模估计，再按任务难度分配预算，而不是
   让四个 peer 同时争抢共享上限。
4. **限制每个 peer 的范围。** 一个 peer 只负责一个 repo，不允许 lead 同时承担主要
   实现；完成后先由 peer 自测，再由 lead 集成测试，最后统一提交。
5. **记录阶段级 token。** 把分析、任务创建、编码、测试、集成和返工分别统计，才能
   判断 hybrid 的开销来自哪一步。
6. **先做少量多重复验证。** 每个预算至少 3 次，而不是继续增加单次题数；当前每次
   只有 1 个正式 run。
7. **复现组员历史结果时固定全部变量。** 若要直接对比，应同时固定同一 harness
   版本、同一模型、同一任务组合、同一隔离方式和同一预算制度。

## 8. 局限

- `v6.3-eng` 与 `main@46406db` 使用不同模型和不同协议，两组结果不能直接求差；
- 每个预算/模式只有一个正式重复，无法估计运行方差；
- 四个仓库难度不均，`wcwidth` 明显主导 single 得分，另三库完成度低；
- 2M 和 3M 的预算设定允许 hybrid 创建 4 个 agent，但不保证每个 peer 有足够预算；
- native agent 工具集缺少旧版 checkpoint/restore；
- 3M hybrid 的 `simpy` 死循环按超时计 0 分，不能还原真实完成度；
- 未覆盖 Commit0 的全部官方 lite 任务，不是排行榜提交；
- 早期污染 pilot 只保留作泄漏审计，不进入任何正式统计。

## 9. 复现

### 9.1 `v6.3-eng` clean 实验

本地材料位于：

```text
runs/commit0-no-leak-20261214/
```

其中：

- `prepare_workspace.py`：导出无历史 skeleton；
- `run_sandbox.sh`：bubblewrap、公开测试和模型运行；
- `score_sandbox.py`：转移到外部历史副本并执行官方评分；
- `collect_results.py`：汇总 token、agent、task 和官方分数；
- `summary.md`：内部执行记录与泄漏审计。

### 9.2 最新 main × DeepSeek Flash

本地材料位于：

```text
runs/main-deepseek-pi-20261214/commit0/
```

其中：

- `run_commit0.sh`：准备三档预算的净化工作区并启动最新 main；
- `score_sandbox.py`：按 main 规则从 single 实时工作区或 hybrid `submitted/` 快照
  生成 patch，再调用官方 Commit0 evaluator；
- `collect_results.py`：生成 `clean-results.json`；
- `summary.md`：执行记录、隔离审计和作废 run 说明。

## 10. 提交

随本实验上传到仓库的文件：

- `docs/RESULTS-2026-12-14-commit0-zh.md`
  - 合并 `v6.3-eng` clean 实验、最新 `main` × DeepSeek 预算曲线和全部结论。

未发现需要新增或修改的仓库源码；本实验没有修改 harness、dataset 或 tests。
以下内容均保留在本地、不提交：

- `runs/commit0-no-leak-20261214/`；
- `runs/main-deepseek-pi-20261214/commit0/`；
- 官方 benchmark 原始仓库、Docker 镜像和公开测试环境；
- `invalid-isolation-*`、`invalid-cancelled-*` 等作废 run；
- API key、代理配置和本地模型环境。

报告中使用的 upstream 版本信息：

- 旧对照：`v6.3-eng@885db1f`（实验当时已有版本，不是本轮新提交）；
- 最新对照：`main@46406db`（实验当时已有版本，不是本轮新提交）。
