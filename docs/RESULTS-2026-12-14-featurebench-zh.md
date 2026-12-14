# selforg-harness：FeatureBench 黑盒复杂功能实现实验报告

日期：2026-12-14　基准：FeatureBench `v1.1` fast split 固定两题　后端：DeepSeek 官方 `deepseek-flash`　Harness：最新 `main@46406db` native-v10

## 0. 结论

在 FeatureBench fast split 的两个 pytest 仓库级任务上：

| 模式 | agent 数 | 模型调用 | token | 非空补丁 | 官方 resolved | 官方 F2P 通过率 |
|---|---:|---:|---:|---:|---:|---:|
| single | 1 | 33 | 1,137,935 | 0/2 | **0/2** | **0.0%** |
| hybrid | 1 | 34 | 1,421,325 | 0/2 | **0/2** | **0.0%** |

即：

- 两种模式都没有生成任何 source patch，官方评分均为 0；
- hybrid 没有创建 peer，始终只有 1 个 agent；
- 官方 gold check 为 `1/1 resolved`、`100% F2P`，空补丁为 `0% F2P`，评分链路有效；
- 0 分主要来自 agent 把“已有测试通过”误判为“功能已经实现”，不是评分器故障。

因此本结果不能外推为“multi-agent 无效”，它更准确地说明：

> FeatureBench 的纯黑盒设置在缺少失败验收反馈时，会让当前模型过早认定无需修改。

## 1. Benchmark 是什么

FeatureBench 的目标是在真实 Python 仓库中完成复杂 feature，而不是回答知识题或补写
单个函数。每个实例基于真实仓库的一个历史状态，包含：

- 官方 mask patch，用于隐藏待实现 feature 的部分改动；
- 公开的 `problem_statement`；
- 一组 `FAIL_TO_PASS` 测试，用来验证目标 feature；
- 官方评分容器和 evaluator。

本轮使用官方 `LiberCoders/FeatureBench` 的 `v1.1 / fast` split，并固定两题：

| 任务 | 仓库 | 官方镜像 |
|---|---|---|
| `pytest-dev__pytest.68016f0e.raises_group.c28bf36a.lv1` | `pytest-dev/pytest` | `libercoders/featurebench-specs_pytest-instance_2b74d6c4` |
| `pytest-dev__pytest.68016f0e.test_local.40fb2f1f.lv1` | `pytest-dev/pytest` | 同上 |

单个镜像约 28GB，而本机 WSL 剩余磁盘不足以继续拉取其他仓库镜像，因此保留同一
pytest 镜像中的两个 Level-1 任务。两题各有独立工作区副本，但底层仓库相同。

## 2. 为什么这个 benchmark 对研究有用

1. **最接近组员提出的“真实复杂工程”。** 它要求在已有大型代码库中定位并实现新增
   feature，涉及理解接口、兼容性和隐藏验收条件。
2. **提供比公开测试更严格的质量标准。** 即使旧测试通过，隐藏 F2P 测试仍能判断
   feature 是否真正实现，可以避免简单“改测试”或“代码能跑”的假阳性。
3. **可以用来研究任务可观测性。** 同一任务在 black-box、tests-visible、white-box
   条件下可能给出完全不同的 agent 行为，本轮 black-box 结果正好暴露了这一点。
4. **适合检查 harness 是否过度 fan-out。** hybrid 面对只有两个工作区副本的单仓库
   任务是否创建 peer，本身就是一个组织策略观察点。

## 3. 实验协议

- 模型：DeepSeek 官方 `deepseek-flash`，thinking off；
- Harness：`main@46406db`，native-v10 runtime；
- Agent：Pi `1.10.0`，hybrid 最大 4 个 agent；
- 两个模式使用相同任务、相同预算和相同官方评分器；
- 任务准备按 FeatureBench 官方推理流程：
  - 从官方镜像的 `/root/my_repo` 复制仓库；
  - 应用该实例的官方 mask patch；
  - 删除实例的 `FAIL_TO_PASS` 测试文件；
  - 清除 `.git` 和 Python 字节码，重建单 root commit 仓库；
  - 写入公开 `problem_statement` 作为 `TASK.md`。
- 工作区不包含 `gold_patch`、`hidden_tests_patch` 或隐藏测试；
- 模型运行容器使用 Docker `--network none`；
- 隐藏原镜像中的 `/root` 和 `/testbed`；
- 只读挂载 `selforg/` 包和 CLI，不挂载本地实验目录；
- 真实 API key 留在宿主机代理，容器内只有占位 key；
- 容器内保留 FeatureBench 的 `testbed` Python 环境和项目依赖；
- 运行结束后将 source diff 转成官方 predictions JSONL，再调用 FeatureBench 官方
  evaluator 评分。

## 4. 结果细节

### 4.1 single

- 33 次模型调用；
- 1,137,935 token；
- 1 个 agent；
- 模型主动结论“两个仓库的可见接口和现有测试已经满足，无需修改”；
- 最终 source patch 为空；
- 官方结果 0/2 resolved，F2P 通过率 0%。

### 4.2 hybrid

- 34 次模型调用；
- 1,421,325 token；
- 始终只有 1 个 agent，没有创建 peer；
- 最终 source patch 为空；
- 官方结果 0/2 resolved，F2P 通过率 0%。

### 4.3 评分器有效性

运行模型前，对 `pytest_raises_group` 应用官方 gold patch：

- 1/1 completed；
- 1/1 resolved；
- 平均 F2P 通过率 100%。

模型结束后，对空补丁评分：

- 两题均 completed；
- 0/2 resolved；
- 平均 F2P 通过率 0%；
- 没有 evaluator error；
- 两题均被识别为“未生成补丁”，不是 patch apply 失败。

这证明镜像、mask 和评分链路有效，0 分来自模型没有写出补丁。

## 5. 这个实验对研究有什么帮助

1. **说明“任务够复杂”不等于“多 agent 会自然分工”。** 两项目录虽可独立处理，但
   hybrid 仍只使用 1 个 agent。
2. **揭示信息可见性对组织策略的影响。** 当没有可操作的失败测试时，模型会把大量
   预算花在阅读和确认，最后以“不需要改动”结束；此时即使增加 agent 数量，也很难
   得到有效结果。
3. **为评测设计提供黑盒负对照。** 它说明官方隐藏测试能防止作弊，但若 agent 在运行
   时完全没有目标失败信号，评分就会同时测到“缺口发现能力”，而不只是“实现能力”。
4. **验证了 native-v10 的真实容器链路。** Python 3.12 harness、Pi 1.10、代理桥和
   项目测试环境都已在无网络容器里正常运行。

## 6. 主要问题可能在哪里

1. **旧测试通过造成假完成信号。** 工作区里已有的可见测试大多通过，但目标的 feature
   缺口只在隐藏 F2P 测试中体现；模型因此误判“已经实现”。
2. **problem statement 信息不足。** 如果没有具体失败例子、预期行为或可运行验收测试，
   模型难以从大仓库中定位新增 feature 的准确边界。
3. **hybrid 不会为单目标任务自动 fan-out。** 即使有两项目录，模型仍把全部预算用于
   阅读和验证，没有把两题拆成两个 peer。
4. **缺失败反馈时容易过早停止。** single 在约 114 万 token 时主动停止，并非耗尽上限；
   它对自己的“无需改动”结论过于确信。
5. **同一仓库镜像限制分工。** 两题来自同一 pytest 仓库，不是两个独立 repo shard；
   即使 fan-out，也会遇到高重叠代码和验收边界不清的问题。
6. **本地磁盘限制降低了题量。** 只覆盖 fast split 的 2/100 个实例，无法代表整个
   FeatureBench。

## 7. 启发与改进建议

1. **不要把纯黑盒 FeatureBench 作为当前 selforg 的唯一 benchmark。** 应先解决奖励
   信号可见性，否则很难判断失败来自模型能力、hybrid 策略还是题目信息不足。
2. **优先尝试官方 tests-visible / white-box 变体，或公开一个失败的验收测试。**
   让 agent 知道“什么条件没有满足”，再比较 single 与 hybrid 的实现能力。
3. **选择多仓库或同一仓库中低耦合的 feature 组合。** 只有各 shard 的文件可变范围
   和验收条件清晰时，hybrid 才存在真实分工空间。
4. **把调查阶段与实现阶段分开记录。** 统计 agent 在定位缺口、读代码、写 patch 和
   跑测试上的 token；本轮几乎全部预算停在定位/验证阶段。
5. **保留官方 evaluator，但为 agent 提供最小可运行失败样例。** 这样既保留隐藏测试
   的防作弊性质，也避免把任务变成无反馈猜测。
6. 若继续扩题，应先在磁盘空间更充足的机器上准备多仓库镜像，并固定更大的题集。

## 8. 局限

- 每种模式只有一个正式 run；
- 两题来自同一 pytest 仓库镜像，不是独立的跨仓库 shard；
- 只覆盖 fast split 的 2/100 个实例；
- hybrid 没有 spawn，不能作为多 agent 效果证据；
- 本轮采用纯黑盒设置，没有把隐藏失败测试提供给 agent；
- agent 最终补丁为空，无法比较不同实现的代码质量；
- 本地磁盘限制导致无法扩展到其他仓库；
- 早期暴露外网的调试 run 已重命名为 `invalid-cheating-*` 并排除。

## 9. 复现

本地材料位于：

```text
runs/main-deepseek-pi-20261214/featurebench/
```

包含：

- `prepare_tasks.py`：应用官方 mask、删除 F2P 测试并建立新工作区；
- `run_featurebench.sh`：创建隔离容器和宿主 Unix socket 代理；
- `collect_predictions.py`：从工作区生成官方 predictions JSONL；
- `collect_results.py`：汇总 `results.json`；
- `fast-dataset-summary.json`：本地 fast split 元数据摘要；
- `summary.md`：执行记录、隔离审计和作废 run 说明。

## 10. 提交

随本实验上传到仓库的文件：

- `docs/RESULTS-2026-12-14-featurebench-zh.md`
  - 本报告。

本轮没有修改 harness、dataset 或 tests；Harness 版本为已有
`main@46406db`。以下内容不提交：

- `runs/main-deepseek-pi-20261214/featurebench/`；
- `invalid-cheating-*` 作废 run；
- FeatureBench 原始数据、Docker 镜像和官方评分目录；
- `gold_patch`、`hidden_tests_patch` 与隐藏测试；
- API key、代理配置、本地缓存。
