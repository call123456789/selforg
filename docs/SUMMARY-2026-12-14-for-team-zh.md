# 2026-12-14 实验总结：多 benchmark 对照与当前发现

作者：kls（AI 辅助整理与执行）

日期：2026-12-14

本文用于快速同步本轮全部实验的结论、上传内容、现有不足和需要组员确认的问题。
详细实验协议与全部分数见同目录四份 `RESULTS-2026-12-14-*.md`。

## 阅读说明（请先看）

- 本轮实验的准备、脚本实现、运行辅助、数据整理和文字总结主要是在 AI 协助下完成的。
- 我对这个研究方向的背景、指标含义和实验设计仍在学习。本文中的 benchmark 评价、
  机制解释和下一步建议都待组员复核的初步意见，不宜直接当作最终论文结论。
- 表中的数字来自实际运行日志和官方评分输出；但实验协议是否严谨、结论强度是否合适，
  以及是否适合写入正式材料，仍请组员帮忙把关。

## 0. 当前初步判断

**在这轮实验里，最新 `main@46406db` 的 hybrid 确实创建了 peer 并分配了独立仓库；
但在无参考实现泄漏、等总 token 预算、同模型协议下，本轮还没有复现历史
`v6.3-eng` 的正向收益。**

目前能观察到几个可能与结果有关的因素，但还不能确定因果：

1. 4 个 peer 共享同一总预算，每个 peer 实际可用的上下文可能偏少；
2. 本轮 native-v10 没有向 native agent 暴露 checkpoint/restore；
3. 部分任务中，peer 自测后缺少 lead 的全量集成验证；
4. 当前部分 benchmark/task 可能没有提供足够独立、可验收的 shard。

因此，本轮数据不能用来判断“多 agent 是否有效”，更谨慎的表述是：

> 在这轮特定配置下，hybrid 的组织链路可以运行，但组织行为没有稳定转化为质量收益。
> 这是否主要由预算制度、工具能力、任务形态或单次运行波动造成，还需要组员复核并通过
> 重复实验和消融实验确认。

## 1. 快速结果总览

### 1.1 WorkflowArena OPS

| 模型 | Harness | 结果 | 说明 |
|---|---|---|---|
| `qwen4-35b-a3b` | `3850a18` | single **30.54** vs hybrid **24.38** | 12 组配对 5 胜 7 负；26 个 run 中 0 个发生 spawn |

- 24 个 run 获得官方 partial score，2 个 OPS-001 run paused；
- 没有 full success；
- 任务共享 `state.db` 和单一交付物，按我的初步理解较难进行独立 fan-out；这一点想请
  组员复核；
- 初步看，这组结果可以作为“共享状态任务与 hybrid 不匹配”的负对照案例，但任务形态
  是否适合 fan-out 仍需组员判断。

详见 `docs/RESULTS-2026-12-14-workflowarena-zh.md`。

### 1.2 Commit0

#### `v6.3-eng` × `qwen4-35b-a3b`

| 预算 | single | hybrid |
|---|---:|---:|
| 100 万 | 99/502 | 99/502 |
| 200 万 | **496/502** | 248/502 |

- 100 万预算下两边都停在 skeleton 基线；
- 200 万预算下 single 正常完成，hybrid 创建 4 个 agent 后耗尽预算；
- 本轮没有复现历史正收益。

#### 最新 `main@46406db` × DeepSeek Flash

| 总预算 | single | hybrid | hybrid agent 数 |
|---|---:|---:|---:|
| 100 万 | **105/502** | 92/502 | 4 |
| 200 万 | **130/502** | 40/502 | 4 |
| 300 万 | **136/502** | 69/502 | 4 |

- 三次 hybrid 都创建 4 个 agent，并把四个独立库分配给不同 owner；
- 三档预算下 hybrid 都低于 single；
- 3M hybrid 的 `simpy` 出现死循环，官方 evaluator 300 秒超时后计 `0/141`；
- 这提示在本轮任务中，“已经分工”没有同步带来更高的最终质量；具体原因仍需进一步
  对照实验确认。

详见 `docs/RESULTS-2026-12-14-commit0-zh.md`。

### 1.3 Aider Polyglot

| 配置 | single | hybrid | hybrid agent 数 | 说明 |
|---|---:|---:|---:|---|
| `v6.3-eng` 四题 | 3/4 | 4/4 | 1 | 正向 pilot，但未 fan-out |
| `v6.3-eng` 八题 | 7/8 | 6/8 | 2 | 扩题后方向反转 |
| 最新 `main` 八题 | 7/8 | 7/8 | 4 | 真正分工，token 约 3.51× |

- 最新 main 中 hybrid 确实把 JS/Go/Rust 分配给 3 个 peer；
- 质量与 single 持平，只有 `go-octal` 失败；
- 在这组小型独立练习中，没有观察到稳定的多 agent 并行收益；这一结果不能直接外推到
  完整 Polyglot 或更复杂工程任务。

详见 `docs/RESULTS-2026-12-14-aider-polyglot-zh.md`。

### 1.4 FeatureBench 黑盒

| 模式 | agent 数 | token | 非空 patch | 官方 resolved |
|---|---:|---:|---:|---:|
| single | 1 | 1,137,935 | 0/2 | 0/2 |
| hybrid | 1 | 1,421,325 | 0/2 | 0/2 |

- 官方 gold patch 为 `1/1 resolved`、`100% F2P`，空补丁为 0%，评分链路有效；
- 两种模式都没有产生补丁，hybrid 也没有 spawn；
- 主要问题可能是可见旧测试都通过，模型误判“无需修改”，且任务没有提供可操作的
  失败验收反馈。

详见 `docs/RESULTS-2026-12-14-featurebench-zh.md`。

## 2. 我做了什么

1. 对比并整理了 2026-12-14 的全部 Commit0、Polyglot、FeatureBench 和
   WorkflowArena 实验记录，剔除早期存在参考实现泄漏或网络暴露的作废 run。
2. 为 Commit0 搭建了无父提交、无参考包、bubblewrap 隔离的工作区，并用官方
   Docker evaluator 评分。
3. 在最新 `main@46406db` 的 native-v10 runtime 上，用 DeepSeek Flash 跑了：
   - Commit0 1M/2M/3M 三档预算；
   - Aider Polyglot 同一组八题；
   - FeatureBench fast split 两题。
4. 验证了测试文件完整性、官方 gold/空补丁评分、无网络隔离和代理隔离。
5. 修复了 WorkflowArena 任务 prompt 中 shell cwd 与 harness `work/` 路径混淆的问题，
   并新增回归测试。
6. 把零散结果合并成四份可独立阅读的 Result 文档和本总结。

## 3. 本轮观察到的现象和初步解释

1. **本轮 hybrid 出现了 spawn 行为。** 在 Commit0 和最新 Polyglot 中，hybrid 都能
   创建 4 个 agent。这至少说明在本轮配置下 spawn 链路可以工作，但稳定性仍需更多
   重复实验验证。
2. **创建任务没有自动带来质量提升。** Commit0 中 hybrid 建立了 4 个 repo task，
   但多轮仍低于 single，部分修改还破坏了 skeleton 原本能通过的测试。这提示任务拆分
   与最终实现质量之间还隔着预算、集成和验证等环节。
3. **共享总预算可能是重要影响因素。** 4 个 peer 共享总预算时，每个 peer 的平均可用
   token 约为 single 的 1/4，还要承担拆分、重读上下文和集成成本。这是一个解释假设，
   还需要用“每 agent 独立预算”的对照实验验证。
4. **缺少 checkpoint/rollback 可能是当前的一个重要限制。** 本轮 native agent 只能
   使用 read/bash/edit/write；出现回归后没有旧版工具那样方便的恢复路径。从部分结果
   看，这可能是影响之一，但也不能排除模型自身实现质量的问题。
5. **任务可观测性可能是重要变量。** FeatureBench 黑盒中，旧测试通过让模型认为无需
   修改。这个现象提示失败验收反馈可能很关键，但仍需用 white-box/tests-visible 对照
   实验确认。
6. **任务形态可能与 fan-out 收益高度相关。** 本轮结果与“独立多库较适合拆分、共享
   状态任务较难拆分”的判断一致，但样本数量有限，不能据此确定一般规律。

## 4. 我想请组员确认的问题

1. **后续主结果以哪个版本为准？**
   是以最新 `main@46406db` 的 native-v10 为主，还是先严格复现历史 `v6.3-eng`？
2. **token 公平性采用哪种协议？**
   - 总 token 上限相同（本轮采用，研究整体成本公平）；
   - 每个 agent 独立上限相同（更接近比较不同组织的单体能力上限）。
   两者回答的问题不同，最好都保留。
3. **能否把 checkpoint/restore 和提交前全量测试暴露给 native agent？**
   我的初步理解是，这可能会降低回滚和集成难度；是否值得优先改，想请组员判断。
4. **Commit0 四库组合是否可作为内部证据？**
   本轮使用四个官方 lite 任务合并运行，不是人为拼接无关回答；但如果论文只接受官方
   单库任务，需要明确组合任务是否只能用于内部机制诊断。
5. **是否应为 FeatureBench 使用 tests-visible/white-box 变体？**
   当前纯黑盒下模型基本停在“无需修改”，这可能掩盖了 single 与 hybrid 在实现能力上
   的差异；请组员判断是否适合改用该变体。
6. **后续优先做“精确复现”还是“新 benchmark 搜索”？**
   精确复现需要明确历史 harness 版本、模型、任务 ID、预算和重复次数；新 benchmark
   则需要组员确认选择标准。
7. **是否接受先做少量任务、多重复，而不是继续增加单次题数？**
   当前很多格只有 1 次正式重复，随机波动可能大于模态差异。

## 5. 当前实验的主要不足

1. **重复次数不足。** Commit0 综合预算、Polyglot 和 FeatureBench 多数配置每格只有
   1 次正式 run，无法估计方差或做显著性判断。
2. **版本与模型不完全一致。** `v6.3-eng` 用 Qwen4，最新 main 用 DeepSeek Flash；
   不能把差异直接归因于组织模式。
3. **Commit0 任务难度差异较大。** `wcwidth` 主导 single 得分，`simpy` 等完整库仍远未
   完成。
4. **Polyglot 题目规模相对较小。** 4～8 个函数题符合工程编辑要求，但可能不足以代表
   需要多 agent 的复杂长程工程。
5. **FeatureBench 覆盖少且同源。** 只有同一 pytest 镜像中的 2 个任务，且黑盒设置下
   模型没有写出任何 patch。
6. **WorkflowArena 是旧 harness。** 结果为 `3850a18` + 35B 模型，尚未在最新 native
   runtime 和大模型上复测。
7. **工具链不完整。** Polyglot 的 agent 沙箱没有 Go/Rust 编译器；native agent 没有
   checkpoint/restore；部分任务的测试反馈是延迟的。
8. **同一任务可能同时改变多个变量。** 例如 prompt 修复、runtime、模型和预算同时变化，
   不能做严格消融。

## 6. 我希望组员接下来安排我做什么

按优先级，我希望先得到以下一种或几种明确安排：

1. **给出历史正结果的最小复现配方。**
   包括 harness commit、模型名、任务 ID、预算、重复次数和隔离方式；我可以严格复现，
   判断收益来自 harness 版本、模型、任务组合还是预算制度。
2. **确认主版本和 token 公平性协议。**
   至少明确后续表格以 `main@46406db` 还是 `v6.3-eng` 为主，以及是否同时报告
   “等总预算”和“每 agent 等预算”。
3. **指定下一轮重点 benchmark。**
   我的初步建议是优先考虑“一个仓库内多个低耦合模块”或“多个独立服务/仓库”的真实
   复杂工程任务，而不是继续增加小型 Exercism 函数题；如果组员有更合适的方向，请直接
   调整。
4. **如果你们先改机制，我可以负责系统跑批和验证。**
   如果组员认为合适，我可以在 AI 辅助下承担：
   - 新 benchmark 调研与隔离准备；
   - 自动跑批、重复实验、token/agent 统计；
   - 官方 evaluator 接入；
   - 测试完整性与泄漏审计；
   - Result 文档和对比表整理。
5. **如果暂时不改代码，我也可以在 AI 辅助下继续做资源与 benchmark 调查。**
   输出可筛选的任务表：是否复杂工程、是否可并行拆分、是否需要编译工具、评分是否
   稳定、单题预计 token 和是否已有官方 evaluator。

我个人目前倾向于先确认版本、预算协议和任务选择标准，再决定是否继续增加题目。当前
少量数据提示：**任务选择、共享预算和集成机制可能比单纯增加一两个单次 run 更影响
结果**，但这仍是一个初步判断，需要组员进一步确认。

## 7. 本次上传文件清单

以下为本轮计划提交的清单。如果组员认为实验设计或结论需要调整，建议先修订文档，再
决定最终提交内容。

### 实验报告

- `docs/RESULTS-2026-12-14-workflowarena-zh.md`
  - WorkflowArena OPS 实验与负对照分析。
- `docs/RESULTS-2026-12-14-commit0-zh.md`
  - Commit0 两代 harness、两种模型、三档预算合并报告。
- `docs/RESULTS-2026-12-14-aider-polyglot-zh.md`
  - Polyglot 四题、八题和最新 main 对照。
- `docs/RESULTS-2026-12-14-featurebench-zh.md`
  - FeatureBench 黑盒实验与可观测性分析。
- `docs/SUMMARY-2026-12-14-for-team-zh.md`
  - 本文，快速结论、问题与下一步建议。

### 源码与测试

- `dataset/workflowarena/benchmark.py`
  - 修正 shell cwd 与 harness `work/` 文件工具路径说明。
- `tests/test_workflowarena_prompt.py`
  - 新增对应回归测试。

### 明确不上传

- `runs/` 下全部原始 run、脚本、日志、缓存、API 配置和作废 run；
- `AGENTS.md` 等本地工作文件；
- Docker 镜像、benchmark 原始数据、gold/hidden patch；
- 旧拆分报告与工作日志（已保存在本机 `runs/local-private-20261214/`）。
