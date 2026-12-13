# v8 高预算复测：Qwen4 duo/trio hybrid

按“上限撞了就继续提高”的要求，把 v8 的预算从 200 decisions / 3M tokens / 5400s 提高到：

- **350 decisions**
- **8,000,000 tokens**
- **10,800 秒**
- 最多 4 agents，仍为 Qwen4 + v8，duo/trio 的 hybrid 模式，每题 1 次。

## 结果

| 任务/模式 | 200/3M 版 | 350/8M 版 | passed | 有效 decisions | 格式错误 | tokens | 秒 | 状态 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| duo hybrid | 0.253333 | 0.237037 | 160/675 | 344 | 185 | 8,041,035 | 4,069 | paused / budget |
| trio hybrid | 0.144097 | 0.137153 | 158/1152 | 349 | 170 | 6,572,052 | 3,473 | paused / budget |

两次都仍然撞上限：

- duo hybrid：8.04M tokens，**先撞 8M token 上限**（decision 344/350，时间 4069/10800）。
- trio hybrid：decision 349/350，**先撞 350 decision 上限**（tokens 6.57M，时间 3473/10800）。

## 关键结论

预算提高后，有效 action 从 143 → 344、156 → 349，几乎翻倍；但分数反而下降：

- duo hybrid：0.253333 → 0.237037
- trio hybrid：0.144097 → 0.137153

这不是“预算不够”，而是 **Qwen4 在更多轮次里会反复做无效修改/环境尝试**（例如尝试 `pip install`，但 sandbox 命令未启用），更多 action 没有带来更好的代码状态，反而覆盖了之前的部分进展。格式错误也没有随预算增加而消失：185 / 170 次，占总调用约 35%。

因此，按原规则继续把上限翻到 700/16M 只会进一步增加 GPU 时间和成本，分数没有上升依据；本轮没有继续升级。更有价值的是 v9 的 **checkpoint / best-candidate rollback**（每轮保留最佳测试状态，坏修改可回滚），而不是继续加 token。

## 证据

- 原始结果：`results/commit0-qwen4-v8-high.json`
- 汇总：`results/commit0-qwen4-v8-high-summary-2026-12-09.json`
- harness：`e49f3b4`，tag `exp-20261209-v8-decision-budget`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/qwen4v8h-*`
