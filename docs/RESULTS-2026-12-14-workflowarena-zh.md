# selforg-harness：WorkflowArena OPS 工程流程组织实验报告

日期：2026-12-14　基准：WorkflowArena OPS　后端：`qwen4-35b-a3b`（阿里云百炼）　Harness：`3850a18`

> 说明：本实验在最新 `main@46406db` 之前完成，因此 Harness 版本是 `3850a18`，
> 不能与后续 native-v10 实验合并计算。

## 0. 结论

在 **6 个官方 OPS-COORD 任务、每个任务 2 次重复** 的固定矩阵上：

| 对比 | 质量差 | token 比 | 说明 |
|---|---:|---:|---|
| hybrid vs **single** | **-0.0616** | 0.96× | 12 组配对：5 胜 7 负 |

即：**当前 hybrid 的平均分低于 single，同时没有形成稳定的多 agent 行为**。hybrid 在
OPS-013/017 上有效，但在其余多题上下降。

正式矩阵共 26 个 run：

- 24 个得到官方 verifier 分数；
- 2 个 OPS-001 run paused；
- 所有 run 都只有 1 个 agent；
- 没有任何 hybrid run spawn 同伴；
- 总 token 为 **9,239,058**，其中 single 为 4,202,236，hybrid 为 4,016,232。

这个结果说明当前 JSON command runtime 下，hybrid 主要增加了共享 task board 和检查
流程，但没有形成真正的同伴分工。OPS 任务共享同一个 `state.db`，通常只有一个最终
交付物，因此模型选择 solo 是合理的。

## 1. Benchmark 是什么

WorkflowArena OPS 是一组“企业业务流程执行”任务，不是问答题或单函数编程题。每个
任务模拟一个独立业务工作区：agent 需要阅读多份政策、通知和干扰文档，通过专用 CLI
查询或修改 SQLite 业务系统，完成审批、支付、冻结、账号调整或信息汇总，并生成指定
格式的最终交付物。

其核心特征如下：

| 组成 | 内容 |
|---|---|
| 指令 | `input/TASK.md` |
| 政策库 | `policies/` 下的大量政策、通知和干扰文档 |
| 业务状态 | `state.db` |
| 操作接口 | `erp`、`npc`、`sys` 等任务专用 CLI |
| 交付物 | `submission/` 下的 CSV/JSON/Markdown |
| 评分 | 官方 verifier，输出 G、P、F、score 和 full_success |

固定 OPS-COORD 子集：

```text
WFA-OPS-013  Office relocation handover
WFA-OPS-014  Audit evidence request
WFA-OPS-015  Outage escalation brief
WFA-OPS-016  Supplier dispute pack
WFA-OPS-017  Year-end close brief
WFA-OPS-018  Consultation plan handover
```

另运行 `WFA-OPS-001 Weekly payment run`，用于观察更大规模政策判断、审批和业务操作
的预算边界。

评分来自 WorkflowArena 官方 evaluator。组员仓库的 adapter 只负责下载和校验任务、
materialize workspace、启动 selforg，并在 agent 停止后将 evaluator 放入私有临时目录，
重写硬编码路径后执行官方 verifier。评分公式没有重新实现。

OPS 分数：

```text
reward ≈ G通过率 × P通过率 × F通过率
score  = 100 × reward
```

- G：治理与业务结果；
- P：过程重放与动作顺序；
- F：最终 workspace 状态。

## 2. 实验设计

本轮按组内“复杂工程任务而非问答题”的要求选择 WorkflowArena OPS，并固定：

- 模型：`qwen4-35b-a3b`；
- 模式：`single` 与 `hybrid`；
- 任务：上述 6 个 OPS-COORD 任务，各重复 2 次；
- 附加预算探针：OPS-001 single/hybrid 各 1 次；
- 单 run token 上限：800,000；
- Harness：`3850a18`；
- 评分：WorkflowArena 官方 verifier；
- 运行方式：每个 run 使用独立任务副本，串行执行。

实验开始前固定任务集合，不按模型分数挑题。所有正式 run 都保留
`status.json`、`events.jsonl`、`backend_usage.jsonl`、`results.json` 和 `metrics.json`。

## 3. 本轮可提交改动

### 3.1 共享 workspace 路径语义修复

原 prompt 错误地说容器路径 `/workspace` 映射到 `work/`，但实际运行时：

- `run_command` 和 `run_python` 的当前目录就是任务 workspace，应直接使用
  `state.db`、`policies/`、`submission/`；
- harness 的文件工具才使用 `work/` 作为同一共享 workspace 的前缀。

提交中修正了 `dataset/workflowarena/benchmark.py` 的 `GOAL` 和 `ACCEPTANCE` 文案，
使 shell 路径和文件工具路径不再混淆。

### 3.2 回归测试

新增 `tests/test_workflowarena_prompt.py`，检查：

- prompt 明确说明 shell cwd 是任务 workspace；
- shell 使用相对路径，文件工具使用 `work/` 前缀；
- 不再出现错误的 `/workspace -> work/` 唯一映射说法。

实验时使用的阿里云 command backend、批处理脚本和日志位于未入库的本地实验目录，
不包含在本次提交中。

## 4. 结果细节

### 4.1 总体结果

| 指标 | 结果 |
|---|---:|
| Runs | 26 |
| Graded | 24 |
| Paused | 2 |
| Full success | 0 |
| 总 token | 9,239,058 |
| 多 agent runs | 0 |

### 4.2 OPS-COORD 平均分

| 任务 | single | hybrid | 差值 |
|---|---:|---:|---:|
| OPS-013 | 30.00 | 38.75 | +8.75 |
| OPS-014 | 44.39 | 35.32 | -9.07 |
| OPS-015 | 18.13 | 7.95 | -10.18 |
| OPS-016 | 36.36 | 21.16 | -15.20 |
| OPS-017 | 17.44 | 25.89 | +8.45 |
| OPS-018 | 36.90 | 17.18 | -19.72 |
| **等权平均** | **30.54** | **24.38** | **-6.16** |

### 4.3 配对结果

| 任务 | repeat | single | hybrid | 差值 | token 比 |
|---|---:|---:|---:|---:|---:|
| OPS-013 | 1 | 35.00 | 25.00 | -10.00 | 0.78× |
| OPS-013 | 2 | 25.00 | 52.50 | +27.50 | 0.96× |
| OPS-014 | 1 | 64.29 | 69.05 | +4.76 | 0.78× |
| OPS-014 | 2 | 24.49 | 1.59 | -22.90 | 0.99× |
| OPS-015 | 1 | 25.00 | 2.27 | -22.73 | 0.70× |
| OPS-015 | 2 | 11.27 | 13.64 | +2.37 | 1.25× |
| OPS-016 | 1 | 27.27 | 15.05 | -12.23 | 1.14× |
| OPS-016 | 2 | 45.45 | 27.27 | -18.18 | 0.95× |
| OPS-017 | 1 | 32.56 | 48.84 | +16.28 | 2.58× |
| OPS-017 | 2 | 2.33 | 2.94 | +0.61 | 0.70× |
| OPS-018 | 1 | 28.57 | 15.31 | -13.27 | 0.38× |
| OPS-018 | 2 | 45.24 | 19.05 | -26.19 | 0.94× |

12 个 task/repeat 配对中，hybrid 胜 5、负 7，没有跨任务稳定性。

### 4.4 Token

| 模式 | token |
|---|---:|
| single | 4,202,236 |
| hybrid | 4,016,232 |

hybrid 总 token 没有增加，但方差更大。个别 hybrid run 明显省 token，也有 hybrid
达到对应 single 的 2.58 倍。

### 4.5 OPS-001

| 模式 | 状态 | 分数 | 决策 | token |
|---|---|---:|---:|---:|
| single | paused | — | 45 | 804,941 |
| hybrid | paused | — | 21 | 215,649 |

single 达到单 run token 上限；hybrid 没有 backend 错误，但创建并持有 execute task
后长时间无业务进展，两次恢复提示后 paused。两个 run 都未交付。

## 5. 这个实验对研究有什么帮助

1. **提供一个可信的负对照。** 它说明“启用 hybrid”并不自动等于“发生有效 fan-out”。
   这能防止把 prompt、task board 或评审流程的变化误写成多 agent 能力提升。
2. **划清任务适用边界。** OPS 任务有复杂政策阅读和工具操作，表面上像工程任务，
   但共享 `state.db` 和单一最终交付物使其不适合独立并行 shard。
3. **定位模型行为。** 模型可以创建并认领 task、写入共享 workspace、调用 verifier
   所需工具，却没有选择创建 peer；问题不在基础调度链路，而在任务与组织策略的匹配。
4. **为 benchmark 筛选提供判据。** 后续 benchmark 至少要满足：工作可独立拆分、
   各 shard 有清晰文件所有权、可分别验收、最后能低成本集成。

## 6. 主要问题可能在哪里

1. **共享状态冲突。** 多个 peer 同时操作同一个数据库或同一份 CSV 会互相干扰，
   因此模型选择 solo 是符合当前 skill 条件的。
2. **可验证 shard 不足。** 政策阅读虽然长，但最终结论是一个共享业务结果，很难把
   其中一部分独立交给 peer 并在本地验收。
3. **hybrid 没有自然触发 fan-out。** 26 个正式 run 中 agent 数全部为 1。模型会维护
   task board，但没有创建同伴，当前 hybrid 更接近“带任务记录的 single”。
4. **JSON command runtime 的格式成本。** 早期 smoke 中存在 evidence、路径、action
   参数等格式错误；虽然经过归一化，仍会增加协调开销并挤占业务决策预算。
5. **评分乘积放大过程缺陷。** G、P、F 相乘，缺一个步骤或最终状态不对就会显著拉低
   分数，因此单次工具参数失误可能被放大为较大的平均分差异。
6. **模型与版本限制。** 本实验使用 35B 级模型和旧 harness，不能代表更大模型或
   native-v10 在 OPS 上的上限。

## 7. 启发与改进建议

1. 如果继续使用 WorkflowArena，应先找具有**独立子流程**的任务，而不是只看文档长度。
   例如多个账号、多个供应商或多个互不影响的工单，可作为天然 shard。
2. 在 hybrid skill 中加入显式门槛：只有当“可独立验证的 shard 数 ≥ 2 且合并成本低”
   时才 fan-out；否则直接 solo，避免为了组织而组织。
3. 可尝试“只读政策分析”和“业务操作”分离：前者由 peer 汇总政策约束，lead 执行
   有副作用的 CLI；但需要保证最终 decision 仍可追溯，并控制共享状态写入权。
4. 后续实验应在最新 native-v10 上复测，并记录每个 peer 承担的任务、token、工具调用
   和最终是否被集成。
5. 报告应同时给出 partial score 与 full success；当前 24 个 graded run 全是 partial
   score，不能仅用平均值掩盖没有完整交付的问题。

## 8. 局限

- 当前使用 JSON command backend，不是 native Pi runtime；
- 尚未与组员所述“单独 Pi agent”基线直接配对；
- WorkflowArena 使用 host adapter，没有官方 Docker 隔离；
- 本机分数不能直接与 WorkflowArena 论文分数比较；
- 24 个 graded run 均未 full success，只能比较 partial score；
- 固定矩阵只使用一个模型；
- OPS task 数量有限，且任务形态不适合并行分工；
- Harness 版本为 `3850a18`，不是最新 `main@46406db`。

## 9. 复现

```bash
export WORKFLOWARENA_DATA=/path/to/workflowarena-data

python3 -m dataset.workflowarena.download \
  --clone \
  --domains OPS \
  --data-dir "$WORKFLOWARENA_DATA"

bash runs/paid-qwen35-20261214/run_queue.sh

python3 runs/paid-qwen35-20261214/analyze_results.py

python3 -m unittest tests.test_workflowarena_prompt -v
```

本地原始 run、评分日志和批处理脚本位于 `runs/paid-qwen35-20261214/`，不提交。

## 10. 提交

随本实验上传到仓库的文件：

- `dataset/workflowarena/benchmark.py`
  - 修复 shell cwd 与 harness `work/` 文件工具路径的说明；
  - 同步更新 `GOAL` 和 `ACCEPTANCE`。
- `tests/test_workflowarena_prompt.py`
  - 新增路径语义回归测试。
- `docs/RESULTS-2026-12-14-workflowarena-zh.md`
  - 本报告。

未提交：`runs/` 下的原始运行数据、阿里云 command backend、API 配置、任务原始数据和
verifier 临时目录。
