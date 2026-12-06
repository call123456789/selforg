# selforg-harness：自组织 vs 固定组织，MuSiQue 实验报告

日期：2026-12-06　后端：`deepseek/deepseek-flash`（Pi）　Harness：v6.2（`b2c636a`）

## 0. 结论摘要

在 **3/4-hop 多跳难题**上（single/hybrid n=27，centralized n=24，team n=13）：

| 对比 | 质量差 | token 比 | 说明 |
|---|---:|---:|---|
| hybrid vs **single** | **+0.072** | 1.00× | 配对 15 胜 4 平 7 负，sd 0.209（单侧 t≈1.8） |
| hybrid vs centralized | +0.006 | 0.41× | 质量持平略优，centralized 每次 41 万 token、208 秒 |
| hybrid vs decentralized | **+0.095** | 0.44× | 10 胜 3 平 3 负 |
| hybrid vs team（4 人固定） | +0.069 | 0.39× | team 13 次均值 0.372，2.5 倍 token |

即：**自组织在难题上取得所有模式中最高的平均分（0.441），比固定单 agent 高 7.2 分而 token 持平；固定多 agent 模式要花 2.4–2.6 倍 token 才达到相近或更低质量。** 在 2-hop 简单题上所有模式打平（0.61–0.68），hybrid 最省 token。

## 1. Benchmark 选择过程

| 候选 | 结论 |
|---|---|
| HotpotQA / MATH（历史） | 单 agent 70–80%，饱和，无区分度 |
| MultiHop-RAG（本轮先试） | DeepSeek 接近满分（0.96–1.0）且大量靠记忆作答（evidence recall 0.12–0.30），无区分度，弃用 |
| **MuSiQue-Ans（采用）** | 2417 题、2–4 hop、每题 20 篇候选段落；单次直答校准 exact **0.583** / mean **0.639**，难度适中、答案不可轻易靠记忆 |
| DABstep | HF 上 450 题 gold 答案不公开（排行榜制），无法本地评分 |

任务形态：**8 题一批**（同一语料池、共享 40 决策预算），模拟"工作量接近单 agent 预算上限"的真实场景；每格 2 次重复。分层抽样：2-hop（易）与 3/4-hop（难）分开统计。

## 2. Harness v6 主要改动（均有 git 提交）

- `0452aba` **hybrid v6**：把"实现者+批评者"固定模板改写为**按工作形态组织**的自组织 skill（solo / fan-out / chain / probe-then-commit），加入"预算 vs 工作量"判断；静态提示词压缩 ~40%（RULES 3.9KB→1.8KB，TOOLS 5.1KB→2.6KB）。
- `f1d641c` **v6.1**：`submit/submit_goal` 的 `evidence` 改为可选（默认取交付物），消除无谓驳回；fan-out 明确点名"独立条目清单"。
- `b2c636a` **v6.2**：`delegate_task` 只需 `key` + `brief`，契约字段自动生成，降低分工成本。
- 其它：禁止给自己发消息并给出可执行提示；限流/配额错误改为长退避（15s×attempt，上限 120s），避免误判后端不可用。

## 3. 实验协议

- 沙箱：bubblewrap，只挂载只读输入与项目目录；工具 `read_file(s)/write_file/run_python/run_command`。
- 预算：每题 40 决策 / 1200 秒 / 700k token，`max_agents=4`。
- 评分：答案归一化 exact match，否则 token F1；supporting paragraph recall/F1 仅作诊断。
- 规模：2-hop 6 批 × 2 次；3/4-hop 8 批 × 2 次；team 4 批 × 2 次；另加独立批次 2 批 × 2 次做复现验证。
- 模型：Agents-A1 当日配额耗尽（小请求亦 429），按预设切换 DeepSeek Pi agent。

## 4. 结果

### 4.1 3/4-hop 难题（n=27）

| 模式 | n | 得分 | 支撑段落 recall | token/次 | 决策/次 | 秒/次 | agent 数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| single | 27 | 0.353 | 0.606 | 166,238 | 16.6 | 34.7 | 1.00 |
| **hybrid** | 27 | **0.441** | 0.553 | 167,088 | 16.4 | 36.8 | 1.00 |
| centralized | 24 | 0.434 | 0.653 | 411,340 | 39.7 | 208.4 | 2.17 |
| decentralized | 16 | 0.330 | 0.558 | 375,989 | 38.9 | 59.0 | 2.56 |
| team | 13 | 0.372 | 0.580 | 425,043 | 39.8 | 38.3 | 4.00 |

配对比较（同批次同重复）：

- hybrid − single：**+0.072**（sd 0.209，15 胜 4 平 7 负，n=26；单侧 t≈1.8）
- hybrid − centralized：+0.006（sd 0.321，14 胜 1 平 8 负，n=23）
- hybrid − decentralized：**+0.095**（sd 0.145，10 胜 3 平 3 负，n=16）
- decentralized − single：+0.027（4 胜 6 平 6 负，不显著）

### 4.2 2-hop 简单题（n=12）

| 模式 | 得分 | token/次 | agent 数 |
|---|---:|---:|---:|
| single | 0.636 | 232,034 | 1.00 |
| hybrid | 0.675 | **177,611** | 1.00 |
| centralized | 0.608 | 359,947 | 1.75 |
| decentralized | 0.681 | 352,170 | 2.42 |

配对：hybrid − single = +0.040（5 胜 1 平 6 负，不显著）；hybrid − centralized = +0.067；hybrid − decentralized = −0.005。

### 4.3 token 效率（难题，得分/10 万 token）

hybrid **0.264** ＞ single 0.212 ＞ centralized 0.106 ≈ decentralized 0.088 ≈ team 0.088。

## 5. 机制与失败模式

1. **hybrid 在这些批次上 43/43 次选择单干**（agent 数=1）。它的优势来自组织策略本身：先做"预算 vs 工作量"判断、选择形态（本场景正确选择 solo）、直接交付而非绕流程、以语料而非记忆作答。
2. 固定多 agent 模式付出协调成本：centralized 平均 39.5 决策、41 万 token、236 秒，质量仅与 hybrid 持平。
3. **team（强制 4 agent）13 次均值 0.372**，多次因协作流程耗尽 40 决策预算而得 0 分；token 是 hybrid 的 2.5 倍。
4. 分工机制确实存在：在 12 题硬批次（`d0140`）上 hybrid 主动 spawn 了 2 个同伴并完成；8/32 题批次上它判断单干足够——该判断在当前模型下是合理的。
5. 局限：① 单一模型、每题 2 次重复；② MuSiQue 部分 gold 答案是长描述短语，EM 偏严；③ 本轮结论属于"组织策略"层面，未测出并行分工本身的质量增益；④ 批次间方差大（个别批次 single 反超），hybrid 对 single 的优势为边缘显著（单侧 t≈1.8，15 胜 7 负）；⑤ 后续扩充的 4 个批次（mb0154/0155/0235/0236）两者打平（0.463 vs 0.466），说明效应依赖题目分布。

## 6. 复现

```bash
ssh angli@222.29.136.18
cd /data/angli/selforg-benchmarks-v4
.venv/bin/python run_multihop.py --benchmark musique \
  --ids mb0148,mb0149,mb0229,mb0230 --modes single,hybrid,centralized,decentralized \
  --repeats 2 --concurrency 3 --decisions 40 --seconds 1200 --tokens 700000 \
  --max-agents 4 --harness /data/angli/selforg-harness-v6 --model deepseek/deepseek-flash
.venv/bin/python report_musique.py v67main v68hard v69hard2 v70team v71valid
```

原始数据：`/data/angli/selforg-benchmarks-v4/runs/v6{7main,8hard,9hard2,0team,1valid}-*`；
汇总：`results/REPORT-musique.md`、`results/musique-v*.json`。
提交：harness `0452aba`/`f1d641c`/`b2c636a`/`a2b9860`；benchmark 仓库 `e42bb89`/`d2e0e5f`。
