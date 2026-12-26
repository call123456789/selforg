# Selforg Harness

一个面向通用任务的单机自组织多智能体原型。Python 3.11+，运行核心只依赖标准库，支持 macOS/Linux。无需 Gitea、Mattermost 或外部数据库。

默认使用 `hybrid` 混合模式，从一个初始 agent 启动。该模式下每个 agent 观察相同任务空间，自行选择规划、协调、监督或执行，并按需创建同伴，没有固定 leader 或强制规划阶段。还可选择单 agent、中心化、无中心化三种固定组织模式。所有模式共用任务、消息、成果和后端接口；模式决定组织边界。默认身份按 run 全局递增（`agent-1`、`agent-2`、`agent-3`），ID 不表示角色；`parent_id` 记录创建来源。恢复时保留身份和组织模式。策略位于随包分发的 `selforg/skills/`。这一版不实现自进化。

## 组织模式

在配置文件的 `[run]` 中选择 `organization`。省略时使用当前的混合策略 `hybrid`。

| 配置值 | 固定行为 | 交付条件 |
|---|---|---|
| `hybrid` | agent 自行决定独做、规划、分工或复核 | 已创建的任务结束，可直接交付简单问题 |
| `single` | 始终由一个 agent 完成；禁止扩容和请求同伴复核 | 自己完成并交付；有效 `max_agents` 为 1 |
| `centralized` | 唯一初始 agent 规划、分配和监督；其他 agent 完成被分配的工作；异常由协调者重新规划、分配和检查 | 有协调者的计划、worker 的执行成果，以及协调者读取准确 artifact 后的验收记录；仅协调者交付 |
| `decentralized` | 没有统一规划者；各 peer 选择有边界的工作、协商分工并按需扩容 | 至少两名不同 agent 实际贡献执行或检查成果，且至少一个 execute；任何空闲 peer 可综合交付 |

例如，保留原配置的后端、预算和权限，修改这一项即可选择中心化模式：

```toml
[run]
organization = "centralized"  # hybrid / single / centralized / decentralized
workers = 1
max_agents = 4
```

[examples/organization.toml](examples/organization.toml) 提供完整的 Pi 配置，可用于普通任务或作为两个 benchmark 的 `--config` 参数。中心化只允许一个初始 agent；中心化和无中心化的容量至少为 2。混合与无中心化也支持配置多个初始 agent，默认仍从一个开始。


### Native agent runtime (v10+)

**Sub-harness meta runtime (default when `native_runtime = true` and no `native_command`):**
`MetaRunner` (`selforg/meta.py`) orchestrates inner CLI harnesses through a pluggable
`SubHarness` interface (`selforg/subharness/`), decoupled from storage via the
`StateBackend` port (`selforg/state_port.py`, SQLite by default).

- `subharness` selects the inner CLI harness: `"pi"`, `"claude"`, `"codex"`, or `"kimi"`;
  custom options go in `subharness_options` (including `executable` and `extra_args`).
- `single` works directly in the workspace without the task board; other modes use
  native MCP board tools (server `selforg.mcp_board`, when the sub-harness supports MCP)
  or the Bash CLI `python3 -m selforg.coord_cli` (or legacy `selforg_agent_cli.py`).
  Identity is injected via `SELFORG_ROOT`/`SELFORG_AGENT_ID` environment variables.
- Dynamic `spawn` is tracked from the shared roster; sub-agent token usage feeds team
  budgets (`max_tokens`, `max_seconds`) and cancellation cleans up whole process groups.
- **hybrid/centralized/decentralized** grade the submitted snapshot in `<run_dir>/submitted/`,
  written only when the goal is explicitly `done`; without it there is no submitted snapshot.
- **single** is exempt from goal submit and is graded from its live workspace.
- `team` is not an active organization mode; it was removed after v5.

If `native_command` is explicitly set, the legacy external-wrapper native runtime still
runs for compatibility; otherwise no external private wrapper script is required.

### Harbor integration (`evals/harbor/`)

`evals/harbor/agent.py` provides `SelforgAgent` (`BaseInstalledAgent`) which uploads the
selforg package into a Harbor task sandbox and runs `MetaRunner` inside it, publishing
only submitted snapshots to `/logs/artifacts/submitted` and live workspaces to
`/logs/artifacts/workspace`. Metrics and selforg metadata are backfilled through
`AgentContext`. `evals/harbor/runner.py` is a thin wrapper that generates official Harbor
job configs (agent × task cross-product, local `-e docker` or cloud providers such as
`-e daytona`) and summarizes rewards into `summary.csv`. Run it with an environment that
has Harbor installed, keeping `selforg` core dependency-free.

每次决策都会注入 `skills/organization/<模式>/SKILL.md`，共同的 plan/coordinate/supervise/execute 技能仍按任务加载，组织规则优先。`status.json` 和共享状态的 `organization` 记录模式、中心化协调者 ID 和实质贡献者。模式初始化后固定；比较不同模式应使用新的 run 目录，恢复旧运行时沿用其模式；早期没有模式字段的运行按 hybrid 处理。

最新完整 80 例真实对照（4 模式 × HotpotQA 10 + MATH 10）：77/80 交付、0 stalled、3 个 budget_exhausted。完整报告保留在本地 `runs/full-2026-11-16/REPORT.md`；按 `.gitignore`，运行产物不纳入 git。旧结果仍在 `runs/organization-comparison/`，未被覆盖。

这些模式约束由 harness 检查，但计划内容、任务创建、分配、扩容、检查和修订均由 agent 显式调用工具完成。无中心化下，单纯创建一个空闲同伴、发消息或提交协调说明不算第二名贡献者；可将小任务分成“求解”和“针对该成果的独立检查”。中心化 worker 通过 spawn 的 `task_id` 或接受协调者的任务请求获得工作范围；协调者需在复核记录或 supervise 报告的 evidence 中引用被检查的准确 artifact ID。

## 快速运行

从本目录直接运行，无需安装：

```bash
python3 -m selforg demo runs/demo
python3 -m selforg status runs/demo
python3 -m selforg events runs/demo --limit 20
```

`demo` 使用确定性脚本 worker，不调用模型、不需要登录。它通过相同的工具路径演示共享任务空间中的动态扩容，并验证发现任务、认领竞争、角色切换、请求与接受协作、独立复核、最终成果交付。**它不是模型自组织能力或涌现组织的实验证明。** 再跑演示请用一个新目录。

默认 `run.workers=1`，即一个初始 agent；`run.max_agents=8` 限制初始 agent 与所有后代的总身份数，可设为 1。多个初始 seed 仍兼容。agent 可按需调用 `spawn_agent{key,reason,backend?,task_id?,brief?}`：`key` 在同一创建者下幂等，重复调用返回既有 child；`backend` 只能选择 operator 预配的具名 profile，省略时继承创建者 profile。调用者不能传入任意命令或修改预算。新 agent 立即加入同一共享任务空间并获得相同的 spawn 能力与 skills；创建 task 本身不会自动扩容。

扩容服从所选模式：hybrid/decentralized 允许任意 peer 创建同伴，centralized 仅协调者可创建，single 禁止创建。优先复用已有空闲同伴。作者不能评审自己的成果。上下文提供 `capacity`（`max_agents`、`created`、`remaining`、`available_backends`）及 agent 的 `parent_id`、`backend_profile`、`brief`、`task_id`。运行配置可用 `[backend_profiles.claude]` 等具名档案指定类型；`default` 档案来自 `[backend]`。暂停恢复会从数据库恢复所有已创建 agent 并保持 ID。预算和具名 profile 仍由 operator 配置。

例如，在 `examples/mixed.toml` 配置下，任意 agent 都可以返回下面的动作；省略 `backend` 即继承自己的后端：

```json
{"action":"spawn_agent","arguments":{"key":"evidence-peer","reason":"需要并行整理证据并独立复核","backend":"pi","brief":"读取共享目标和任务，选择一项适合的证据整理或复核工作；按需继续创建同伴。"},"reason":"已有工作可并行推进"}
```

用真实后端执行同一个通用任务：

```bash
python3 -m selforg init runs/venue-team \
  --goal '依据提供的场地资料，为30人读书会选择预算不超过3000元且无障碍的场地，解释取舍' \
  --acceptance '比较全部三个候选；逐项核对容量、费用、无障碍；明确建议与输入依据' \
  --input examples/venues.json \
  --config examples/codex.toml

python3 -m selforg run runs/venue-team
```

接入 Codex、Claude Code、Pi 混合团队，初始化时改用 `--config examples/mixed.toml`。先在终端分别确认所选 CLI 已安装、登录且能正常完成普通请求；harness 沿用它们的本机凭据与默认模型。`model` 与 `executable` 都可在 backend 配置中覆盖。没有为你自动安装或登录任何 CLI。

可选安装命令为 `python3 -m pip install -e .`，安装后可用 `selforg` 代替 `python3 -m selforg`。

## 协作 skill 如何实际生效

| Skill | 何时使用 | 具体行为 |
|---|---|---|
| `organization/<模式>` | 每个 worker 的每次决策 | 遵守所选组织模式，观察任务/消息/成果，选择职责范围内的工作 |
| `plan` | 目标存在真实依赖、范围或验收歧义 | 创建有限、可验证的任务，声明依赖，提交计划成果 |
| `coordinate` | 存在可并行工作、接口或证据核查缺口 | 发起限定 task 的请求；对方接受后记录协作关系；提交分工或综合产物 |
| `supervise` | 检查候选成果或处理具体监督工作 | 读取准确候选，按 acceptance 复核；批准或给出可执行的退回理由 |
| `execute` | 工作边界已经足够明确 | 读取资料，执行分析/研究/写作/代码等工作，提交实际成果与证据 |

所选组织 skill 默认注入 prompt。其他 skill 在 `claim_task` 时按任务 kind 自动加载；组织模式规定谁可领取哪些工作。调用者可省略租约参数，Store 仍以 fencing token 拒绝过期 owner 的写入。每人同时只能认领一个任务。文件放在项目包内，不会安装进你的全局技能目录。

agent 每次只返回一个动作，例如：

```json
{"action":"claim_task","arguments":{"task_id":"task_123"},"reason":"依赖已完成，当前没有其他人认领"}
```

`action` 必须直接是 `AVAILABLE ACTIONS` 中的工具名，例如 `read_file`、`submit_goal`；不要返回 `action="tool"`，也不要把工具名嵌在 `arguments` 里。缺参、未知参数和错对象会返回具体缺项、可用参数列表或应使用的准确 task/artifact ID，而不是底层异常。

harness 执行动作，将结果与新的共享状态交给下一次决策。`AgentContext` 由 harness 持有，按 source 去重并保存带参数的动作历史；空闲协调时仅投影输入索引，认领后恢复缓存正文，避免每轮重发全部材料；跨后端切换及暂停/重启恢复时继续使用同一上下文。完整动作约定在 `selforg/protocol.py`；可用 `read_files` 批量读取文件、`list_tasks`、`get_task`、`search_notes` 读取默认上下文中省略的数据。提交必须恰好给出一个交付正文：`content`（内联文本）、`content_path`（自己写在 `work/` 下的文件）或 `content_ref`（工作上下文中的 `composed:*` 草稿）；`summary` 和 `evidence` 是元数据。`content_source` 只是旧引用，不能作为参数或文件路径；`content_ref` 只用于 submit/submit_goal，不能传给 `read_file` 或 `content_path`。

## 共享空间与可靠性

- **任务账本**：原子认领、整数租约版本、依赖、阻塞/解除阻塞、取消、进度和候选成果。旧租约不能提交；心跳延长在运行 worker 的租约。
- **共享记忆**：observation/fact/failure/decision，短摘要加按需检索的详情。不启发式合并不同结论；保留作者、时间和任务来源。
- **异步消息**：定向或广播；请求需要对方显式接受。请求接受后建立限定任务范围的 relation，不产生全局指挥权。普通消息显式 ack，待响应请求不会因一次快照读取而丢失。
- **成果**：文本、Markdown 或 JSON 内容作为不可变 artifact，具有 ID、SHA-256、作者和来源任务。可以在内容中引用私有工作文件，但需要跨 agent 检查的内容应完整提交为 artifact。
- **提交与可选复核**：满足组织约束后，`submit` 和 `submit_goal` 默认直接完成对应工作；成果记为 `unreviewed`，表示尚无复核结论。允许同伴复核的模式中，agent 可显式设置 `request_review=true`，由 harness 建立其请求的 supervise 任务并等待复核；single 禁止该请求。作者不能自审；评审者必须读取准确 artifact。通过后候选被接受，退回则重新开放原工作。agent 也可主动创建普通 supervise 任务并提交检查报告；普通 supervise 任务用 `submit` 完成，`review` 只用于带 `review_candidate_id` 的复核任务。提交正文含控制字符会被拒绝（常见于 JSON 中 LaTeX 反斜杠未双写），并提示改为双写或纯文本。
- **完成判定**：所有已创建任务结束且满足所选组织模式的贡献与验收条件后，才可提交总目标。hybrid/single 可直接 `submit_goal`。若显式请求总目标复核，复核完成后才结束。预算或停滞停止均是 paused，不会冒充完成。

`parent_id` 只表达工作分组，执行顺序通过显式 `dependencies` 声明；规划任务可以在它发现的执行工作完成前提交计划。依赖必须引用已存在任务，所以当前只支持增量构造的无环依赖，不提供任意改图功能。

预算支持累计决策次数、每轮运行的时间上限，以及后端提供 usage 时的累计 token 上限。token 统计来自 CLI 输出而不是模型自报；CLI 不提供完整 usage 时无法严格约束 token。并发在途请求可能使实际 token 超过阈值。`max_decisions` 是所有后端都可执行的确定性上限。

worker 的 `wait` 不会因其他人的等待日志而重新调用模型；harness 轮询共享状态，实质状态改变才唤醒。长时间没有业务事件时，只要仍存在待复核、阻塞、可认领、被持有或已闭工但未交付的状态，或者目标尚未交付，harness 会注入有界恢复提示（`max_stall_recoveries`，默认 2 次），提醒 agent 认领、复核、解除阻塞、提交或释放；没有待处理业务时则提示直接交付或先创建有界工作。提示耗尽后仍无实质进展才暂停并报告 `stalled`。恢复提示不改变组织约束，也不会无限重试。后端异常会有限重试并释放持有工作。

## 后端适配

统一接口是 `async decide(prompt, workspace) -> Reply(action, arguments, reason, usage)`，定义于 `selforg/backends.py`。每个 agent 可单独配置后端，角色与后端无绑定。

| 类型 | 原生接入方式 |
|---|---|
| `codex` | `codex exec --json`，解析 `item.completed/agent_message`，使用只读模式 |
| `claude` | `claude -p --output-format json`，解析 result，禁用内置工具与持久会话 |
| `pi` | `pi --mode json --no-session --no-tools`，使用中性 system prompt，并禁用本机 context files、skills、MCP 与 prompt templates |
| `command` | 指定 argv 启动进程，stdin 接收完整 prompt，stdout 返回一个动作 JSON |

CLI 参数按本机 help 和原生文档核对；测试通过伪 CLI 验证协议、stdin、错误、取消与超时。本项目没有通过离线测试声称真实模型的能力、登录或额度已经验证。

参考 Agensh 的“组织协议与单 agent runtime 分离”思想，本版选择一次决策一次原生非交互调用，而没有移植其完整 ACP/sidecar 服务。调用上下文由 harness 持久化和恢复，不依赖 CLI 内部会话或本机 Pi 的 context/skill 配置。

扩展后端可以实现 `decide` 并在 `build_backend` 注册，或直接配置 `examples/command.toml` 的外部程序；后者无需修改 Python。backend 异常应抛出 `BackendError`，不要把错误伪装成合法完成。

## 输入、工具和执行边界

默认只提供输入读取、私有文件读写与协作工具，适合资料调研、方案比较、文档写作等任务。输入文件或目录通过 `--input` 复制进 `input/`；当前文件工具读取 UTF-8 文本，二进制文档应先提取文本或接入相应工具。

agent 的文件路径使用 `input/文件名` 或 `work/文件名`；work 实际映射到每个 agent 的私有目录。要执行本机分析程序，可以在配置中显式开启：

```toml
[tools]
allow_commands = true
allowed_commands = ["python3"]
command_timeout_seconds = 60
```

此时 `run_command` 接收 argv 数组，工作目录是该 worker 的私有目录；无 shell 字符串插值，输出及执行时间有限制。**这允许执行受信任的本机程序，不是 OS 沙箱。** Python 等解释器仍有当前用户权限；需要强隔离时在容器或其他受限环境运行整个 harness。Codex 的只读设置也不能证明所有本机扩展与钩子均被隔离。默认不会替你发送外部消息、下单或操作第三方账号。

agent 复核属于模型判断。harness 强制版本、身份与状态约束，不把 `evidence` 文本当成客观测试证明。可在 operator 配置 `[validation]`，用 argv 指定外部校验器；校验器通过 stdin 接收 JSON `{task,content,input_dir}`，并返回 `{ok,summary}` 或 `{ok:false,error}`。它由提交路径调用，不是 agent 工具；protected 模式仍禁止 agent 命令工具。需要机械验收的领域应保留总目标验收条件。

## 暂停、恢复与观察

运行时按 Ctrl-C 会结束 worker、保留数据库与工具结果，并输出可读投影。恢复使用同一条命令或别名：

```bash
python3 -m selforg resume runs/venue-team
python3 -m selforg status runs/venue-team
python3 -m selforg events runs/venue-team --limit 40
python3 -m selforg export runs/venue-team
```

决策/token 上限是累计值；耗尽后先提高该 run 的 `config.toml` 中的上限再恢复。`max_tasks` 是初始化时写入账本的任务上限。恢复时保持 agent ID 不变，可以更换各自的后端或模型。操作系统强杀留下的认领会在租约到期后重新开放，过期 owner 的提交会被拒绝。

```
runs/venue-team/
  config.toml       # operator 配置
  state.sqlite3     # 共享状态的权威来源，含候选内容和运行记录
  input/            # 共享输入
  work/agent-*/     # worker 私有工作区
  artifacts/*.md    # 所有候选成果的导出副本，含被退回的版本
  events.jsonl      # 结构化决策、任务、协作和评审事件
  status.json       # 最后一次导出的状态；实时状态用 CLI status 查询
  result.md         # 只有总目标通过独立复核后生成
```

同一 run 只允许一个 runner，内部 worker 并发运行。SQLite 是权威状态；导出文件用于阅读，不会被重新导入为可信状态。当前运行记录会保存模型的简短决策理由，不要求或保存隐含思维链。

## 验证

```bash
python3 -m unittest discover -s tests -v
```

覆盖事务认领竞争、租约 fencing、依赖与评审、错误候选退回、请求接受、预算停止、恢复、空闲等待、有界停滞恢复、协议参数与错对象反馈、虚拟内容引用与文件路径隔离、命令默认禁用、CLI 协议与超时进程清理，以及从一个初始 agent 动态创建子孙、并发扩容上限、幂等与恢复、独立复核的离线协作链路。真实模型的质量、成本与角色分化需要独立实验，不能用这些确定性测试替代。

设计参考：[Agensh](https://github.com/microsoft/Agensh)、[Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)、[Claude Code](https://github.com/anthropics/claude-code)、[Pi coding agent](https://github.com/earendil-works/pi/tree/main/packages/coding-agent)。参考其接口与协作思想，没有引入 Gitea/Mattermost/ACP 部署依赖。
