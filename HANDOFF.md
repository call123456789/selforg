# Selforg Harness 交接（简版）

## 项目与约束

- 项目：本仓库根目录 `selforg-harness`。通用任务 harness 从 1 个 agent 开始，按需 spawn；hybrid 不能强制规划或复核。固定 `single`、`centralized`、`decentralized` 已实现，通过 `[run].organization` 选择。
- 本轮后端：Pi / shusheng Agents-A1，high thinking。模型输入与源数据参考答案隔离。

## 最新对照结果

80 次运行已结束：69 次交付、11 次未完成（9 stalled、2 budget_exhausted）。详细数据以 `runs/organization-comparison/summary.json` 为准。

| 模式 | 交付 | HotpotQA EM | MATH 准确率 |
|---|---:|---:|---:|
| hybrid | 19/20 | 80% | 70% |
| single | 20/20 | 80% | 80% |
| centralized | 14/20 | 50% | 40% |
| decentralized | 16/20 | 60% | 40% |

## 待修问题（目前均未修）

1. 无效动作示例 `action=tool`；hybrid skill 还指向已删除的旧 skill 路径。
2. `submit_goal` / `submit` / `claim_task` 的错误反馈不清；review 错对象可能被泛化成 lease 错误。
3. `draft:goal` 等虚拟内容来源会被当成真实文件路径。
4. 180 秒无业务事件就停止；交接、验收和等待缺少有界恢复。

核心实现：`selforg/protocol.py`、`context.py`、`runtime.py`、`store.py`、`organization.py`。最新结果说明：`runs/organization-comparison/README.md`。

建议先修上述问题，再做小规模验证。不要覆盖旧结果、放宽组织模式约束或向模型提供参考答案。

## 2026-11-16 修复状态

上述四项均已修复，旧 run 数据未改动：

1. `RULES` 与后端提示改为直接在 `action` 写工具名，不再出现 `action="tool"`；hybrid skill 移除已删除的 `selforg/skills/self-organize/SKILL.md` 引用。
2. 提交/认领/复核增加参数、所有权和状态检查：缺失正文、未知参数、未持有 task、把原始工作 task 当作 review task、未完成依赖、目标待复核等都会返回具体下一步和准确 ID；不再泄漏 `Store.submit() missing ...` 一类 Python 异常。
3. 工作上下文写入改为 `content_ref` + `composed:*` 引用；`content_path` 只接受 `work/` 下真实文件，`content_ref` 可直接作为 submit/submit_goal 的正文草稿来源；`draft:*`/`content_source`/artifact 引用等不能再被当作真实文件路径。
4. 新增 `max_stall_recoveries`（默认 2）：停滞但仍有待复核、阻塞、可认领、被持有或已闭工未交付状态时，注入有界恢复提示并唤醒等待者；纯空闲时提示直接交付或先创建有界工作。提示耗尽后才 `stalled`。

验证：`python3 -m unittest discover -s tests` 当时通过 105 项；新增 `tests/test_protocol_feedback.py`、`tests/test_recovery.py`。离线 demo、2 题 MATH/HotpotQA answer-free prepare 均通过；Pi 真实冒烟测试（2+2，无参考答案）1 次决策经 `submit_goal` 交付成功。第二轮修复后当前为 110 项通过。

## 2026-11-16 真实小样本回归与第二轮修复

在 `runs/post-fix-live/` 跑了 24 个真实 Pi 案例（每模式 MATH 前 4 题、HotpotQA 前 2 题；旧 `organization-comparison` 结果未动）。结果：24/24 交付，0 stalled，仅有 1 次有界恢复；MATH 正确数为 hybrid 3/4、single 3/4、centralized 3/4、decentralized 4/4，HotpotQA 四模式 EM 均为 0.5（样本仅 2 题）。中央/无中心模式的决策与 token 成本仍高。

这轮又定位并修复了以下问题（均已加回归测试）：

1. 失败的 `write_file` 会把尝试路径缓存成 `inspection_report.txt@0`，随后 `read_file` 被误判成虚拟引用；现在失败写入只用 `composed:*`，裸文件名不再当引用。
2. MATH 答案 `"\boxed{i}"` 的单反斜杠被 JSON 解码成控制字符 `\b`，格式检查通过但评分错误；现在提交内容含控制字符时拒绝并提示双写反斜杠或纯文本。single 与 centralized 各有一题因此被判错。
3. `review` 用在普通 supervise 任务上只提示“用 review task”；现在明确提示改用 `submit` 提交检查报告。
4. 对已关闭任务或 goal 发 `send_message(request=true)` 会浪费回合；现在直接拒绝并给出可执行下一步。
5. 模型会把工作上下文里的 `content_ref` 直接传回 submit/submit_goal；现在 `content_ref` 是受支持的 `composed:*` 草稿来源，`content_source` 仍作为旧引用拒绝。
6. HotpotQA 结构校验只报“answer/sp 必须是 map”；现在会带上请求的 task_id、收到的形状和精确示例。
7. 中心化交付反馈明确“读取 artifact 不等于验收”，并给出 review task 或 supervise report 的具体动作。
8. 输入/工作文件缺失、文件当目录、裸写入路径等错误改为可执行提示；`candidate_*`/`artifact_*` 误当 task_id 时也给出专门提示。

针对性新代码验证见 `runs/post-fix-live-verify/`：single MATH 00000 由错变对；centralized MATH 00003 由错变对；centralized HotpotQA 00000 从 43 决策/11 错误降到 23/3；decentralized MATH 00000 从 46/12 降到 30/7。完整测试 110 项通过。尚未重跑完整 80 次对照。

## 2026-11-16 完整 80 例对照（当前代码）

在 `runs/full-2026-11-16/` 重跑 4 模式 × HotpotQA 10 题 + MATH 10 题，共 80 例；使用同一组预算、Pi `shusheng/Agents-A1` high thinking、Python 3.11.9，旧 `runs/organization-comparison/` 未改。MATH 套件在补上“JSON 转义控制字符”校验后统一重跑，HotpotQA 套件不受影响。

| 模式 | 交付 | HotpotQA EM / F1 | MATH 准确率 | 决策数 | token 总量 | agent 数量 |
|---|---:|---:|---:|---:|---:|---|
| hybrid | 20/20 | 70% / 85.71% | 70% | 75 | 348,598 | 全 20 例 1 个，均值 1.00 |
| single | 20/20 | 70% / 87.50% | 80% | 63 | 252,622 | 全 20 例 1 个，均值 1.00 |
| centralized | 17/20 | 70% / 84.17% | 60% | 625 | 4,766,989 | 2 个:16 例，3 个:4 例，均值 2.20 |
| decentralized | 20/20 | 70% / 85.38% | 70% | 490 | 3,308,027 | 2 个:16 例，3 个:4 例，均值 2.20 |
| 合计 | 77/80 | — | — | 1,253 | 8,676,236 | — |

停止原因：3 个 `budget_exhausted`（centralized HotpotQA 1、centralized MATH 2），**0 stalled**（有界恢复 5 次：centralized 4、decentralized 1）。未完成按错计入固定 10 题分母。与上一轮 80 例相比：交付 69→77，stalled 9→0；hybrid/single MATH 保持 70/80%；centralized MATH 40→60%、decentralized MATH 40→70%；HotpotQA EM hybrid/single 80→70%、centralized 50→70%、decentralized 60→70%。决策总量 1,254→1,253，token 7.96M→8.68M（主要来自 central/decentral 更多实际执行）。

详细表格和逐例数据见 `runs/full-2026-11-16/REPORT.md`、`summary.json`、`summary.csv`。当前单元测试 111 项通过。
