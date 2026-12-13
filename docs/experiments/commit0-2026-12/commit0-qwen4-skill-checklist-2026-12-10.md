# 可执行 skill checklist 实测（Qwen4）

## 改了什么

把 `organization/hybrid/SKILL.md` 和 `organization/team/SKILL.md` 从描述性文字改成了可执行 runbook：

- 每一步都有具体 CLI 命令；
- 有 `list` JSON 字段检查、claim/submit 的精确参数；
- 有“何时 solo、何时 spawn”的硬条件；
- 有 lease 错误、gate 错误、未完成任务的分支处理；
- 不指定 coordinator/worker 角色，所有 agent 读同一份 runbook。

harness commit `1c32e49`。

## Qwen4 结果（duo，30 分钟，隔离）

| 模式 | agents | score | passed | sqlparse | cachetools | 对比改 skill 前 |
|---|---:|---:|---:|---:|---:|---:|
| hybrid | 3 | **0.3378** | 228/675 | 17/460 | 211/215 | 215 → 228（+13） |
| team | 1 | 0.2874 | 194/675 | 0/460 | 194/215 | 197 → 194（-3） |
| 直接 pi | 1 | 0.3007 | 203/675 | 0/460 | 203/215 | baseline |
| hybrid（统一前，强制 coordinator/plan） | 2 | **0.7763** | 524/675 | 309/460 | 215/215 | 对照 |

## 发生了什么

### hybrid

- 初始 1 个 agent，自动 spawn 到 3 个；
- agent-1 确实读了三份 skill 中的 hybrid runbook；
- 它创建了 `Complete the goal`、`Implement sqlparse package`、`Implement cachetools package`、`Freeze cachetools edits`；
- 但 30 分钟结束时，所有任务仍是 `ready`，没有 owner/submit；
- contributors 为 `[]`，summary 是 paused；
- 工作本身有进展：cachetools 211/215、sqlparse 17/460。

也就是说：**checklist 让 agent 更会“建任务”，但没有让它完成 claim → work → submit 的闭环。**

### team

- 初始 1 个 agent；
- **没有 spawn 任何 peer**，全程只有 agent-1；
- 任务板只剩 `Complete the goal`，仍是 ready；
- team gate 要求 3 contributors / 2 execute 作者，自然不满足；
- 会话里没有出现读 team skill 的命令。

team 这次比 hybrid 更差，因为 agent 既没有读 team runbook，也没有触发 spawn。

## 结论

- 可执行 checklist 只带来 hybrid 的小幅提升（+13 个测试），没有恢复统一前的 524。
- 主要问题不是 skill 写得不够具体，而是 **Qwen4 不会稳定执行长流程**：
  - 会建任务，但不 claim/不 submit；
  - 会读 skill，但不一定按步骤走完；
  - team 甚至没有读 skill、没有 spawn。
- 524 分的旧 hybrid 主要依赖 **强制 coordinator + plan seed + 初始 2 agent**；这些是 runtime 编排，不是 skill 文本。
- 如果坚持“差异只在 skill + Store gate”，下一步需要让 skill 的执行变成**不可跳过的 preflight**，例如：
  1. 在 claim/spawn/submit 前，CLI 强制要求先读当前 mode skill（记录 read token）；
  2. 增加 `next` 命令，根据 Store 状态返回“下一步唯一命令”，agent 只执行；
  3. 对“任务 done 但未 submit”加自动提示/强制 submit（这属于 gate/工具，不是角色）。
- 如果这些也不做，只靠 Qwen4 自由读 Markdown，score 仍会在 0.29–0.34 附近。

## 证据

- 汇总：`results/commit0-qwen4-skill-checklist-2026-12-10.json`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/v10c-{hybrid,team}-full/`
- skill：`selforg/skills/organization/{hybrid,team}/SKILL.md`（commit `1c32e49`）
