# Qwen4 v10 final：直接 pi vs 中心化/去中心化

## 设置

- harness：main `13c6871`，native runtime **默认开启**
- 模型：`qwen4/Qwen4-35B-A3B-Q6_K`，thinking off
- 30 分钟/题；bubblewrap + qwen4 Unix socket bridge
- 直接 pi baseline：`results/commit0-pi-isolated-summary-2026-12-09.json`

## 结果

### A. single vs 直接 pi

直接 pi 是 standalone 单 agent，没有 centralized/decentralized 对应物；它只能作为
**single 的基线**，不能当成中心化/去中心化的“同模式对照”。

| 任务 | 直接 pi（single） | v10 single | 差值 |
|---|---:|---:|---:|
| flask | 26/477（0.0545） | **0/477（0.0000）** | -26 |
| sqlparse | 42/460（0.0913） | **0/460（0.0000）** | -42 |
| trio | 215/1152（0.1866） | **215/1152（0.1866）** | 持平 |
| duo | 203/675（0.3007） | **202/675（0.2993）** | -1 |

### B. duo 上的组织模式

这里直接 pi 仍然只是 **single baseline**，不是 central/decentral 的同模式 baseline。

| 模式 | 直接 pi（single baseline） | v10 | 相对 baseline |
|---|---:|---:|---:|
| single | 203/675（0.3007） | 202/675（0.2993） | -1 |
| centralized | 203/675（0.3007） | **209/675（0.3096）** | +6 |
| decentralized | 203/675（0.3007） | **354/675（0.5244）** | **+151（1.75×）** |

## 关键观察

- **single 没有超过直接 pi**：duo/trio 持平，flask/sqlparse 更差。
  - flask：v10 代码 `flask/json/provider.py` 的 `_default` 未定义，0/477。
  - sqlparse：v10 测试挂起，grader 120s timeout，0/460。
- **centralized**：3 个 agent，plan 已 done，但 execute 任务都停在 ready；最终 cachetools 209/215，sqlparse 0。
- **decentralized**：只有 1 个 agent，但 workspace 实际完成 cachetools 215/215、sqlparse 139/460，354/675，明显高于 single baseline 203。
- 所有 v10 run 的 summary 都是 `paused / time_budget_exhausted`；分数来自 workspace，不是 gate 成功后的交付。

## 与 v9 的差异

v9 native single 的参考值：

| 任务 | v9 single | v10 single |
|---|---:|---:|
| flask | 0/477 | 0/477 |
| sqlparse | 175/460 | 0/460 |
| duo | 260/675 | 202/675 |
| trio | 308/1152 | 215/1152 |

v10 的 single 明显退化，说明“统一 runtime + 单初始 agent + 单 goal task + skill”并没有自动保住 v9 的分数；flask/sqlparse 还出现了代码挂起。decentralized 反而拿到 354，说明当前代码下组织模式本身仍会显著影响结果。

## 注意

- 直接 pi 的 trio 是 312s 提前结束，v10 trio 是 1800s；两者并不完全同预算。
- 直接 pi 旧结果的 qwen4 maxTokens 是 8192，v10 现在是 32768。
- 所有分数仍是 `passed/denominator`，没有按失败数扣分；v10 的 paused 状态不代表 gate 通过。
