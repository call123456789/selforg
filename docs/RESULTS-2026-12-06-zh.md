# selforg-harness：自组织 vs 固定组织，MuSiQue 实验报告

日期：2026-12-06　后端：`deepseek/deepseek-flash`（Pi）　Harness：v6.2（`b2c636a` + 后续）

## 0. 一句话结论

在 **3/4-hop 难题**上，自组织模式（hybrid）得分为 **0.425**，固定单 agent 为 **0.303**（配对差 **+0.122**，9 胜 3 平 4 负），而 **token 反而少 7%**；与固定多 agent 模式相比，hybrid 用 **约 1/3 的 token** 达到同级质量。在 2-hop 简单题上所有模式打平，hybrid 最省 token。

## 1. Benchmark 选择过程

| 候选 | 结论 |
|---|---|
| HotpotQA / MATH（历史） | 单 agent 70–80%，饱和，无区分度 |
| MultiHop-RAG（本轮先试） | DeepSeek 接近满分（0.96–1.0）且大量靠记忆作答（evidence recall 0.12–0.30），无区分度，弃用 |
| **MuSiQue-Ans（采用）** | 2417 题、2–4 hop、每题 20 篇候选段落；单次直答校准 exact **0.583** / mean **0.639**，难度适中且答案不可轻易靠记忆 |
| DABstep | HF 上 450 题 gold 答案不公开（排行榜制），无法本地评分 |

MuSiQue 任务形态：**8 题一批**（同一语料池、共享 40 决策预算），模拟"工作量超出单 agent 单位预算"的真实场景；2 次重复降方差。

## 2. Harness v6 主要改动（均有 git 提交）

- `0452aba` **hybrid v6**：把"实现者+批评者"固定模板改写为**按工作形态组织**的自组织 skill（solo / fan-out / chain / probe-then-commit），并加入"预算 vs 工作量"判断；协议提示词压缩 ~40%（RULES 3.9KB→1.8KB，TOOLS 5.1KB→2.6KB）。
- `f1d641c` **v6.1**：`submit/submit_goal` 的 `evidence` 改为可选（默认取交付物），减少无谓驳回；fan-out 明确点名"独立条目清单"。
- `b2c636a` **v6.2**：`delegate_task` 只需 `key` + `brief`，其余契约字段自动生成，降低分工成本。
- 其它：禁止给自己发消息并给出可执行提示；限流/配额错误改为长退避（15s×attempt，上限 120s），避免误判为后端不可用。

## 3. 实验协议

- 沙箱：bubblewrap，只挂载只读输入与项目目录；工具 `read_file(s)/write_file/run_python/run_command`。
- 预算：每题 40 决策 / 1200 秒 / 700k token，`max_agents=4`。
- 评分：答案归一化 exact match，否则 token F1；supporting paragraph recall/F1 仅作诊断。
- 分层：2-hop（易）6 批 × 2 次；3/4-hop（难）8 批 × 2 次；固定 team 模式 4 批 × 2 次。
- 模型：Agents-A1 的 API 配额当日耗尽（连小请求均 429），按预设切换 DeepSeek Pi agent。

## 4. 结果

### 4.1 3/4-hop 难题（n=16，team 为 n=5）

| 模式 | 得分 | 支撑段落 recall | token/次 | 决策/次 | 秒/次 | agent 数 |
|---|---:|---:|---:|---:|---:|---:|
| single | 0.303 | 0.641 | 153,858 | 15.8 | 33.1 | 1.00 |
| **hybrid** | **0.425** | 0.542 | **142,550** | 14.6 | 32.5 | 1.00 |
| centralized | 0.433 | 0.666 | 412,324 | 39.5 | 236.5 | 2.12 |
| decentralized | 0.330 | 0.558 | 375,989 | 38.9 | 59.0 | 2.56 |
| team | 0.463 | 0.585 | 424,317 | 40.0 | 36.4 | 4.00 |

配对比较：

- hybrid − single：**+0.122**（sd 0.172，9 胜 3 平 4 负）
- hybrid − centralized：−0.008（sd 0.368，质量持平，token 为其 35%）
- hybrid − decentralized：**+0.095**（sd 0.145，10 胜 3 平 3 负，token 为其 38%）
- decentralized − single：+0.027（4 胜 6 平 6 负，不显著）

### 4.2 2-hop 简单题（n=12）

| 模式 | 得分 | token/次 | agent 数 |
|---|---:|---:|---:|
| single | 0.636 | 232,034 | 1.00 |
| hybrid | 0.675 | **177,611** | 1.00 |
| centralized | 0.608 | 359,947 | 1.75 |
| decentralized | 0.681 | 352,170 | 2.42 |

配对：hybrid − single = +0.040（5 胜 1 平 6 负，不显著）；hybrid − centralized = +0.067；hybrid − decentralized = −0.005。

### 4.3 每 10 万 token 的得分（难题）

hybrid **0.298** vs single 0.197 vs decentralized 0.088 vs centralized 0.105 vs team 0.109 —— 自组织的 token 效率是固定多 agent 模式的 2.7–3.4 倍。

## 5. 机制与失败模式

1. **hybrid 在这些任务上 43/43 次选择单干**（agent 数=1）。它的优势来自组织策略本身：先判断"预算 vs 工作量"、决定形态（多数场景正确选择 solo）、直接交付而不是绕流程、以语料为答案来源。
2. 固定多 agent 模式付出了协调成本：centralized 需要 plan→spawn→review→交付，平均 39.5 决策、41 万 token、236 秒，质量却没有超过 hybrid。
3. **team（强制 4 agent）在 8 次中 3 次得 0 分**（40 决策预算被协作流程耗尽），均值 0.289（全量口径）；能完成的 5 次质量尚可但 token 是 hybrid 的 3 倍。
4. 分工确实能触发：在 12 题硬批次（`d0140`）上 hybrid 主动 spawn 了 2 个同伴并正确完成；8 题/32 题批次上它判断单干足够——这个判断在当前模型下是正确的。
5. 局限：① 只有一个模型、2 次重复；② MuSiQue 部分 gold 答案是长描述短语，EM 偏严；③ 结论是"组织策略"层面的，本轮没有测出并行分工本身的质量增益。

## 6. 复现

```bash
ssh angli@222.29.136.18
cd /data/angli/selforg-benchmarks-v4
.venv/bin/python run_multihop.py --benchmark musique \
  --ids mb0148,mb0149,mb0229,mb0230 --modes single,hybrid,centralized,decentralized \
  --repeats 2 --concurrency 3 --decisions 40 --seconds 1200 --tokens 700000 \
  --max-agents 4 --harness /data/angli/selforg-harness-v6 --model deepseek/deepseek-flash
.venv/bin/python report_musique.py v67main v68hard v69hard2 v70team
```

原始数据：`/data/angli/selforg-benchmarks-v4/runs/v6{7main,8hard,9hard2,0team}-*`；
汇总：`results/REPORT-musique.md`、`results/musique-v*.json`。
提交：harness `0452aba`/`f1d641c`/`b2c636a`；benchmark 仓库 `e42bb89`/`d2e0e5f`。
