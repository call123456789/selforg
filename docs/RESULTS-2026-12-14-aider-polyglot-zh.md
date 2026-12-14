# selforg-harness：Aider Polyglot 工程基准实验报告

日期：2026-12-14　基准：Aider Polyglot 官方习题固定子集　后端：DeepSeek 官方 `deepseek-flash`　Harness：`v6.3-eng@885db1f` 与最新 `main@46406db`

## 0. 结论

本报告合并三组 Aider Polyglot 实验。它们使用同一模型族和相同/重叠题集，但 harness
版本和题数不同，因此按实验分别报告：

| 实验 | single | hybrid | hybrid agent 数 | 主要结论 |
|---|---:|---:|---:|---|
| `v6.3-eng` × 四题 pilot | 3/4 | **4/4** | 1 | 模式层面正向，但未发生 fan-out |
| `v6.3-eng` × 八题扩展 | **7/8** | 6/8 | 2 | 扩展到八题后方向反转 |
| 最新 `main` × 同一八题 | **7/8** | **7/8** | 4 | hybrid 真正分工，但质量持平、token 约 3.51× |

核心结论：

> 最新 native-v10 的 hybrid 可以真实创建 4 个 agent，并把 JavaScript、Go、Rust
> 分配给不同 peer；但在这些小型独立编程练习上，分工没有提高通过题数，反而显著
> 增加 token。Aider Polyglot 适合作为低复杂度工程基线，不适合单独证明多 agent
> 的长期价值。

## 1. Benchmark 是什么

Aider Polyglot 是 Aider 团队使用的多语言代码编辑基准，题目来自 Exercism 风格的
小型工程练习。每题提供一个带未实现函数或 stub 的项目，要求 agent 根据题意补全代码，
并使用该语言的官方单元测试评分。

本轮只使用官方题集中的固定小子集，覆盖四种语言：

- Python：`unittest`
- JavaScript：Jest，按 Aider 官方脚本把 `xtest` 激活为 `test`
- Go：`go test`
- Rust：`cargo test -- --include-ignored`

四题 pilot：

| 任务 | 语言 | 内容 |
|---|---|---|
| `python-food-chain` | Python | 生成累计歌曲歌词 |
| `javascript-sum-of-multiples` | JavaScript | 计算限定值以内所有因子的倍数之和 |
| `go-trinary` | Go | 解析三进制字符串并处理 int64 溢出 |
| `rust-acronym` | Rust | 从短语生成缩写，处理标点、撇号和 CamelCase |

八题扩展：

| 任务 | 语言 |
|---|---|
| `python-proverb` | Python |
| `python-two-bucket` | Python |
| `javascript-binary` | JavaScript |
| `javascript-space-age` | JavaScript |
| `go-octal` | Go |
| `go-protein-translation` | Go |
| `rust-gigasecond` | Rust |
| `rust-luhn-from` | Rust |

每题保留官方 stub 和公开测试；参考答案目录 `.meta/` 不进入 agent 工作区。

## 2. 为什么这个 benchmark 对研究有用

1. **提供明确的正面工程基线。** 与问答题不同，agent 必须修改真实多语言项目文件，
   并通过该语言的官方测试。
2. **可以验证多语言 shard 是否能带来收益。** 一轮任务天然可按 Python、JavaScript、
   Go、Rust 分工，适合观察 hybrid 是否会建立语言级任务。
3. **适合发现 harness 版本差异。** 最新 native-v10 的 single 比旧版显著节省 token，
   同时 hybrid 的 spawn 和 token 分布也更易观察。
4. **也可作为低复杂度负对照。** 单题通常只有少量文件，单 agent 上下文足够；如果
   hybrid 在这种任务上也不能带来收益，就不能把问题简单归因于“没有拆分任务”。

## 3. 实验协议

### 3.1 公共设置

- 模型：DeepSeek 官方 `deepseek-flash`，thinking off；
- 模式：`single` 与 `hybrid`；
- 四题和八题均在运行前固定，不按模型结果筛题；
- agent 工作区不含 `.meta` 参考解；
- agent 没有本地 shell 和测试执行权限，只通过文件工具读取和修改；
- 最终由外部语言容器执行官方测试；
- 测试文件不允许修改；
- 评分完整性检查确认模型没有额外改写测试。

### 3.2 三种配置

1. **`v6.3-eng` × 四题：**
   - 相同四题、相同 50 万 token 上限；
   - 两种模式各 1 个正式 run。
2. **`v6.3-eng` × 八题：**
   - 同一组扩展题；
   - 相同 50 万 token 上限；
   - 两种模式最终都在 token 上限处停止。
3. **最新 `main@46406db` × 同一八题：**
   - native-v10 runtime、Pi `1.10.0`；
   - 总 token 上限 100 万；
   - `hybrid` 最大 4 个 agent；
   - agent 沙箱没有 Go/Rust 工具链，因此只能静态编辑，测试由外部官方容器执行。

## 4. 结果细节

### 4.1 `v6.3-eng` × 四题 pilot

| 模式 | 通过任务 | 通过测试项 | 决策 | 模型调用 | agent 数 | token |
|---|---:|---:|---:|---:|---:|---:|
| single | 3/4 | 36/37 | 13 | 19 | 1 | 144,503 |
| **hybrid** | **4/4** | **37/37** | 24 | 29 | 1 | 320,228 |

按题：

| 任务 | single | hybrid |
|---|---|---|
| `python-food-chain` | PASS | PASS |
| `javascript-sum-of-multiples` | PASS | PASS |
| `go-trinary` | FAIL（编译溢出） | PASS |
| `rust-acronym` | PASS | PASS |

解释：

- 两种模式相对 skeleton 都是明显正向；
- 唯一差异是 Go 编译溢出，hybrid 多完成一题；
- hybrid 只有 1 个 agent，没有创建 peer，因此这不是 fan-out 收益证据；
- hybrid 使用约 2.2 倍 token。

### 4.2 `v6.3-eng` × 八题扩展

| 模式 | 状态 | 通过任务 | 决策 | 格式错误 | 模型调用 | agent 数 | token |
|---|---|---|---:|---:|---:|---:|---:|
| **single** | paused | **7/8** | 23 | 17 | 35 | 1 | 506,689 |
| hybrid | paused | 6/8 | 41 | 14 | 47 | 2 | 506,777 |

失败：

- `rust-luhn-from`：两种模式都只实现了部分 `From<T>` trait；
- `rust-gigasecond`：hybrid 到 50 万 token 上限时仍保留未实现 stub。

与四题 pilot 合并看：

- 4 题时 hybrid 多 1 题；
- 8 题时 single 多 1 题；
- 每种配置只有一次运行，结果高度依赖任务组合和单次波动，不能声称任一模态稳定胜出。

### 4.3 最新 `main@46406db` × 同一八题

| 模式 | 通过任务 | agent 数 | 模型调用 | token | 失败任务 |
|---|---:|---:|---:|---:|---|
| single | **7/8** | 1 | 22 | 281,981 | `go-octal` |
| hybrid | **7/8** | 4 | 74 | 990,255 | `go-octal` |

按题：

| 任务 | single | hybrid |
|---|---|---|
| `python-proverb` | PASS | PASS |
| `python-two-bucket` | PASS | PASS |
| `javascript-binary` | PASS | PASS |
| `javascript-space-age` | PASS | PASS |
| `go-octal` | FAIL | FAIL |
| `go-protein-translation` | PASS | PASS |
| `rust-gigasecond` | PASS | PASS |
| `rust-luhn-from` | PASS | PASS |

hybrid 的 token 分布：

| agent | 承担范围 | token |
|---|---|---:|
| `agent-1` | lead + Python | 492,752 |
| `agent-2` | JavaScript peer | 43,601 |
| `agent-3` | Go peer | 181,954 |
| `agent-4` | Rust peer | 271,948 |

关键观察：

1. peer 确实完成了分工，不是只创建空 agent；
2. lead 仍消耗约一半 token，主要用于拆分、集成和复核；
3. Go/Rust 分片消耗明显高于 JavaScript；
4. hybrid 使用约 `990,255 / 281,981 = 3.51×` token，但最终仍为 7/8；
5. 唯一失败题 `go-octal` 在两种模式中都存在：
   - single 写错函数签名，导致官方测试无法编译；
   - hybrid 签名正确，但对非法输入返回了 `nil` error，不满足测试。

### 4.4 与旧版八题对照

| 模式 | `v6.3-eng` | 最新 `main` | 变化 |
|---|---:|---:|---|
| single | 7/8，506,689 token | 7/8，281,981 token | 质量相同，token 明显下降 |
| hybrid | 6/8，506,777 token | 7/8，990,255 token | 多完成一题，但 token 接近翻倍，仍只与 single 持平 |

## 5. 这个实验对研究有什么帮助

1. **证明模式链路可以产出正向分数。** 两代 harness 都显著高于未实现 skeleton，
   说明数据集、评分器和模型调用链路有效。
2. **证明 hybrid 能真实 fan-out。** 最新 main 的 hybrid 创建了 4 个 agent，并按语言
   分配 JS、Go、Rust，分工不是名义上的。
3. **建立“复杂度门槛”证据。** 小型单文件/少文件练习即使拆分，也缺乏足够的并行
   收益来覆盖协调开销。
4. **暴露 native-v10 的版本收益与代价。** 对 single，最新版显著更省 token；对 hybrid，
   最新版更愿意 spawn，但总 token 增加很多且质量不升。

## 6. 主要问题可能在哪里

1. **任务太小。** 每题只需要实现少量函数，single 可以在连续上下文中迅速完成；peer
   重新读取题面、测试和接口约定后，收益不足以抵消协调成本。
2. **缺少本地验证工具。** agent 沙箱没有 Go/Rust 编译器，不能提前运行测试；它只能
   静态修改，容易在签名、边界条件和错误值上出错。最终失败仍由外部评分器揭示。
3. **按语言拆分不等于工作量均衡。** JavaScript 只消耗 43,601 token，而 Go/Rust
   分别消耗 181,954 和 271,948；任务粒度太粗，分片难度差异很大。
4. **lead 复用了大量预算。** lead 承担 Python 并做集成，消耗 492,752 token；hybrid
   的“额外能力”没有超过其协调开销。
5. **单次运行方差高。** 四题与八题结果方向相反，且每格只有一次正式重复；少量差异
   很容易被任务选择和随机性主导。
6. **格式与流程错误仍占总调用的一部分。** 旧版八题 single 有 17 次格式错误，hybrid
   有 14 次；这些错误消耗预算，但不直接提高工程正确性。
7. **任务与组员要求的“复杂工程”仍有距离。** 这些题目是工程编辑，但不是需要长程
   设计、多模块联调或跨仓库协作的大型项目。

## 7. 启发与改进建议

1. 小型独立练习默认使用 single；只有单次任务确实超过单 agent 的有效上下文，或存在
   多个可独立验收的复杂模块时，才值得启用 hybrid。
2. 若要用 Polyglot 研究多 agent，应选择一个完整子集而不是 4～8 个函数题，并记录
   每个 peer 的任务数、复杂度和 token 效率。
3. 为编译器类任务提供只读或受限的本地编译/测试工具，否则 peer 无法验证自己的修改，
   分工退化为并行静态猜测。
4. 不应按语言简单地平均拆分；应先估计每个子任务的实现量，再决定 agent 数和预算。
5. 后续至少做 3 次重复后再比较模态。当前每组 1 次运行只能形成 pilot 结论。
6. 与组员历史报告比较时，必须同时列出 harness 版本、模型、题集、工具权限和 token
   上限，避免把版本差异当成组织策略差异。

## 8. 局限

- 只覆盖 Aider Polyglot 的 4 题和 8 题，不是完整 225 题；
- 每种配置每个模式只有 1 次正式 run；
- 最新 main 的 `hybrid` 与 `single` 共享 100 万总预算，不是每 agent 独立预算；
- agent 沙箱没有 Go/Rust 工具链；
- 公开测试虽可读，但不能本地执行，反馈是延迟的；
- 四题与八题使用不同题集，不能直接做因果配对；
- 八题在旧版和最新版之间是同一题集，但 harness/runtime 已变化，不能把全部差异
  归因于模型或 prompt 单一因素；
- 结果不能直接与 Aider 完整排行榜百分数比较。

## 9. 复现

### 9.1 `v6.3-eng` 四题与八题

本地材料分别位于：

```text
runs/deepseek-polyglot-20261214/
runs/deepseek-polyglot-expanded-20261214/
```

包含：

- 无参考解工作区生成脚本；
- gold 验证脚本；
- Python/JavaScript/Go/Rust 官方测试评分脚本；
- 测试完整性检查；
- `results.json` 与 `summary.md`。

### 9.2 最新 `main` 八题

本地材料位于：

```text
runs/main-deepseek-pi-20261214/polyglot/
```

包含：

- `run_polyglot.sh`：初始化、准备固定八题并运行最新版 harness；
- `prepare_workspaces.py`：生成无 `.meta` 的独立工作区；
- `score_polyglot.py`：使用官方语言容器评分；
- `collect_results.py`：生成 `results.json`；
- 测试完整性与隔离审计记录。

## 10. 提交

随本实验上传到仓库的文件：

- `docs/RESULTS-2026-12-14-aider-polyglot-zh.md`
  - 合并四题 pilot、八题扩展以及最新 main 八题对照。

本轮没有修改 harness、dataset 或 tests；上游版本信息为：

- 旧对照：`v6.3-eng@885db1f`（已有版本）；
- 最新对照：`main@46406db`（已有版本）。

以下内容不提交：

- `runs/deepseek-polyglot-20261214/`；
- `runs/deepseek-polyglot-expanded-20261214/`；
- `runs/main-deepseek-pi-20261214/polyglot/`；
- `.meta` 参考解、Docker 镜像、API key、模型代理配置和评分日志。
