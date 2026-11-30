# 工作区约定（长期）

## 服务器

- 地址：`angli@222.29.136.18`
- 项目目录：`/data/angli/madd-selforg/`、`/data/angli/selforg-harness/`
- MADD 数据与 grader：`/data/angli/sciMAS/`

## Harness / skill 设计原则（必须遵守）

这些原则优先级高于“把当前 10 道题分数做高”。

1. **禁止把数据集字段硬编码成提交规则**
   - 不得把题目金标、每题交付物清单、`task_info` 里的 subtask 列表、评分器细节写进 harness、skill 或配置；
   - 尤其禁止用这些信息作为 `submit` / `submit_goal` 的硬闸门；
   - 评测适配层可以准备输入、调用官方 grader，但不能把“答案应该包含什么”的清单交给 agent。

2. **需要完整性检查时，用通用组织行为**
   - 让 agent 自己从 `TASK.md` / goal / acceptance 推导交付物；
   - 交付物较多时，安排一个 peer/reviewer 做最终完成度检查；
   - 对“本应交付但没有交付”的 agent，明确督促其补完，而不是由 harness 直接判缺项。

3. **任何优化先问可迁移性**
   - 换一个数据集、换一道题、换一个模型，这个机制还成立吗？
   - 只对当前 10 道 MADD 题有效的硬编码，不进入 harness；
   - 可以留在 adapter 的数据准备/评分层，但不能变成 agent 的“作弊脚手架”。

4. **不读取隐藏答案**
   - 不读 grader、答案文件、其他 run 的答案；
   - 保留已有的 MCP 文件工具黑名单和路径白名单。

5. **记录改动**
   - 每次改 skill/harness 都写清楚：这是通用机制，还是只服务当前数据集；
   - 后者默认不采用。

## 当前状态备注

- 2026-11-26：已移除 MADD 的 `checklist_file` 硬闸门和每题 case-code 提示；
- 改为在 `organization/{hybrid,single,centralized,decentralized}/SKILL.md` 中加入通用“最终完成度复核”软提示；
- 历史 run 中的 `input/CHECKLIST.json` 只是当时产物，不再用于新 run；
- 2026-11-26 通用完整性版（无 checklist、无每题 case 提示）实测 **0.950 / 185k 输入**，coverage 0.8；
  作为当前推荐方向，优先于依赖硬清单的 0.95 版本。
- 2026-11-29 移除 MADD_GUIDE 后的干净基线：单 agent 10 题 **0.30**（8/10 有答案）；
  双 agent 在 1800s 下前 3 题全部超时；把时限提高到 3600s 后 10/10 完成，但只有 **0.40**，
  输入约 79 万/题。单 agent 同样 3600s 时为 **0.375**（10/10），
  即双 agent 只多 0.025 分却多约 4 倍 token。此前的 0.95 含 benchmark 专用指南，不能当作模型能力。
