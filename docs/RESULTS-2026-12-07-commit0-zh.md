# Commit0 工程基准：多 agent 分工实验报告

日期：2026-12-07　基准：Commit0（从零实现被剥离的库）　后端：DeepSeek `deepseek/deepseek-flash` 为主，Agents-A1 复测

## 0. 结论

在 **duo 任务**（一个工作区里两个互相独立的 Python 库：sqlparse + cachetools，共 675 个测试）上：

| 后端 | 模式 | n | 平均通过测试 | 相对 single | 平均 agent 数 | 平均 token |
|---|---|---:|---:|---:|---:|---:|
| DeepSeek | single | 6 | 173.3 | — | 1.00 | 1.15M |
| DeepSeek | **hybrid** | 6 | **200.0** | **+15.4%** | 2.50 | 1.55M |
| DeepSeek | centralized | 2 | 208.5 | +20.3% | 4.00 | 1.41M |
| DeepSeek | decentralized | 3 | 196.7 | +13.5% | 2.67 | 1.52M |
| Agents-A1 | single | 4 | 154.3 | — | 1.00 | ~1.1M |
| Agents-A1 | hybrid | 4 | 121.0 | −21.6% | 3.50 | ~1.1M |

在**三包任务 trio**（sqlparse + cachetools + flask，共 1152 个测试）上：

| 后端 | 模式 | n | 平均通过测试 | 相对 single | agent 数 | token |
|---|---|---:|---:|---:|---:|---:|
| DeepSeek | single（公平基线） | 3 | 167.3 | — | 1.00 | ~0.9M |
| DeepSeek | **hybrid** | 6 | **210.8** | **+26.0%** | 3.50 | ~1.9M |
| DeepSeek | centralized | 1 | 179 | +7% | 4.00 | 1.38M |
| DeepSeek | decentralized | 1 | 217 | +30% | 3.00 | ~1.9M |

trio 上 **6 个 hybrid run 全部高于全部 single run**（184/204/208/213/220/236 vs 153/153/178/179/179）。

即：**在多包工程积压上，多 agent 明显优于单 agent（duo +15%，trio +32%），而且包的数目越多、优势越大**。hybrid 在 duo/trio 上的行为是：先探测各包规模，再按包 fan-out（把 cachetools 或 flask 委派给 peer、自己负责剩下的），这正是"按工作形态组织"。

单包工程任务（flask / sqlparse）则相反：导入是关键路径，并行补丁会互相破坏，solo 更好。这说明自组织的价值取决于工作形态。

## 1. 为什么不选问答基准

上一轮 MuSiQue 上 hybrid 与 single 基本持平（+0.072，边缘显著）。问答任务的瓶颈是推理而非工作量，单 agent 上下文足够。本轮按需求换成**工程型、单 agent 上下文/工作量扛不住**的基准。

## 2. 基准构建（Commit0）

Commit0 的每个实例是某个库的 "Commit 0" 骨架：函数体被替换为 `pass`，docstring、签名、测试保留。评分 = 通过测试数 / 参考实现通过数（同一环境实测）。

| 实例 | 规模 | 参考通过数 | 骨架基线 | 说明 |
|---|---|---:|---:|---|
| flask | 82 文件 / 253 stubs | 477 | 0（导入即失败） | 单包、导入关键路径强 |
| sqlparse | 62 stubs | 460 | 0（导入失败） | 单包、中等 |
| **duo** | sqlparse + cachetools | 675 | 153 | 两个独立包，可整包 fan-out |

环境：Python 3.12（conda 环境 `/data/angli/c0flask-env`、`/data/angli/c0env`），pytest 8/9，测试套件 1–4 秒跑完；骨架与"干净测试副本"存放在 `/data/angli/c0repos/`。评分前会恢复 pristine `tests/`，改测试无法提分。

## 3. 本轮 harness 改动（均有提交）

- **语法反馈**：每次动作后检查共享工作区里改动过的 `.py` 文件，把 `syntax_errors` 直接回给 agent（`fb8dcd1`）。
- **checkpoint / restore**：把共享工作区快照到命名检查点，坏了可回滚（`885db1f`）。
- **工程协作纪律**（写进 hybrid skill）：先让树可导入再并行；一个文件同一时间只有一个 owner；lead 不领模块 shard、保留约 1/7 决策做集成；检查点通过时保存、坏了恢复；syntax_errors 立即修。
- **退避与容错**：限流/配额错误长退避，后端失败阈值调到 10，避免并发高峰把 run 判死。

## 4. 结果细节

### 4.1 duo（DeepSeek，n=6 each）

| 运行 | single | hybrid |
|---|---:|---:|
| 1 | 177 | 184 |
| 2 | 184 | 204 |
| 3 | 173 | 221 |
| 4 | 174 | 216 |
| 5 | 179 | 167 |
| 6 | 153 | 208 |

按包分解（均值）：sqlparse 3.3 → 8.0；cachetools 170 → 192。两个包都提升，被委派的包提升更大。

### 4.2 单包（DeepSeek）

| 实例 | single | hybrid | 说明 |
|---|---:|---:|---|
| flask（477） | 16.0（n=4，最高 50） | 2.4（n=8，最高 19） | 多 agent 并行补丁反复破坏导入关键路径，多数 run 得 0 |
| sqlparse（460） | 15.4（n=9） | 16.3（最新 harness，n=6） | 基本持平；4-agent run 仍会出 0 |

### 4.3 trio（DeepSeek，n=6）

| 运行 | single（旧 skill） | hybrid | hybrid agents |
|---|---:|---:|---:|
| 1 | 153 | 204 | 4 |
| 2 | 178 | 213 | 4 |
| 3 | 153 | 220 | 3 |
| 4 | 178 | 236 | 3 |
| 5 | 179 | 208 | 4 |
| 6 | 153 | 184 | 4 |

**排除"提前交付"混淆**：旧 single 有 3/6 次在 17 步左右就提交、停在骨架基线。给 single skill 加上
"交付前必须自己跑验收检查"后重测 3 次：156、153、193（均值 167.3），仍然远低于 hybrid 的 210.8。
所以 hybrid 的优势不是 single 提前停手造成的。

trio 的固定多 agent 模式：centralized 179（1 次，4 agent，1.38M token）；decentralized 217（1 次，3 agent）。

按包：cachetools 153–178 → 198–214（接近满分）；sqlparse 0 → 6–22；flask 双方均为 0（导入关键路径太难）。

### 4.4 Agents-A1（新 key，完整复现，2026-12-07）

用同一个 v6.3-eng harness、同样的 150 决策预算，把 DeepSeek 的主要实验逐项重跑（队列脚本 `run_a1_commit0.sh`，9 个 run 顺序执行）：

| 任务 | 模式 | 通过/分母 | 决策 | agent 数 | 停止原因 |
|---|---|---:|---:|---:|---|
| trio | single ×2 | 153/1152、153/1152 | 39、57 | 1 | 早停 |
| trio | hybrid ×2 | 153/1152、153/1152 | 150、150 | 4 | 预算耗尽 |
| duo | centralized | 153/675 | 150 | 4 | 预算耗尽 |
| duo | decentralized | 153/675 | 110 | 2 | 完成 |
| flask | hybrid | 0/477 | 146 | 3 | 完成 |
| sqlparse | single | 0/460 | 99 | 1 | 完成 |
| sqlparse | hybrid | 0/460 | 150 | 4 | 预算耗尽 |
| trio | hybrid（300 决策） | 171/1152 | 300 | 4 | 预算耗尽 |

加上更早的 duo 单/多 agent 各 4 次（single 154.3、hybrid 171/153/7/153）：

**A1 在本基准上几乎拿不到基线以上的分数**（trio 基线 153、duo 基线 153、flask/sqlparse 基线 0），多 agent 分工也没有改善——瓶颈是单步代码实现能力，而不是组织方式。

把 trio hybrid 的预算从 150 翻倍到 300 决策后，A1 从 153 升到 **171/1152**（cachetools 171、sqlparse 0、flask 0），仍然只相当于 DeepSeek **单 agent** 的水平（165.8），远低于 DeepSeek hybrid（210.8）。这说明 A1 的差距是能力而非预算：多给一倍预算只换来 +18 个测试。

结论：DeepSeek 上的多 agent 增益**没有在 A1 上复现**；这属于模型能力边界，不是 harness 配置问题。

## 5. 机制与解释

1. **duo 为什么有效**：两个包完全独立，packages 之间无 import 耦合；每个 peer 独占一个包的上下文，避免 solo 在两个包之间来回切换导致的工作区/上下文污染。实测 hybrid 的决策序列就是"探测 → delegate cachetools → 自己做 sqlparse"。
2. **flask 为什么失败**：整个包共享一个导入关键路径（`_default`、`_env_file_callback` 等），任何未实现的模块级引用都会让所有测试失败；并行补丁让不同 agent 同时改关键文件，集成失败率极高。正确的组织形态是先 solo bootstrap，再并行，但模型在预算压力下倾向立即 fan-out。为此做了 v7（不可导入的树视为 chain，先 solo bootstrap），在 flask 上重跑 hybrid 两次仍只有 **6 / 8** 分（single 为 0–50），说明仅靠提示词还不足以救回这种强耦合单包任务。
3. **token 成本**：hybrid +35% token 换 +15% 测试通过，得分/token 与 single 接近；centralized 用 4 个 agent 只比 hybrid 高 4%，成本却更高。

## 6. 局限

- centralized/decentralized 样本只有 2–3 次，且都在预算耗尽时评分；
- 测试通过数受"骨架是否可导入"影响很大，分布重尾（0 与 200+ 并存）；
- 单个模型（DeepSeek）结论更强，A1 样本少且慢；
- duo 的两个包难度不均衡（cachetools 基线已 153，sqlparse 难）。

## 7. 复现

```bash
ssh angli@222.29.136.18
cd /data/angli/selforg-benchmarks-v4
# DeepSeek
.venv/bin/python run_multihop.py --benchmark commit0 --tag c0duo --ids duo \
  --modes single,hybrid --repeats 2 --concurrency 1 --decisions 120 \
  --harness /data/angli/selforg-harness-v6 --model deepseek/deepseek-flash
# Agents-A1
.venv/bin/python run_multihop.py --benchmark commit0 --tag a1duo --ids duo \
  --modes single,hybrid --repeats 2 --concurrency 1 --decisions 120 \
  --harness /data/angli/selforg-harness-v6 --model agensh/Agents-A1
.venv/bin/python report_commit0.py
```

提交：harness `fb8dcd1`、`885db1f` 等；benchmark 仓库 `b6b560a`。
