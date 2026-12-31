# Selforg Harness

一个面向通用任务的单机自组织 **meta-harness（元编排框架）**。Python 3.11+，核心包只使用标准库（`dependencies = []`）。

Selforg 作为外层 meta-harness，负责目标与验收、组织模式约束、共享任务板（SQLite 权威状态、租约与 fencing）、动态 spawn、token/时间预算收口与提交快照；具体干活的是可插拔的内部 **Sub-harness**（Pi、Claude Code、Codex、Kimi Code CLI 等完整 agent 进程，各自使用原生工具循环）。

旧一代“模型每轮输出一个 JSON action、由 harness `Toolset` 执行”的运行时（`Toolset`、`protocol.py`、`context.py`、`backends.py`、`demo.py` 及本地逐题 `benchmark.py` 驱动）已整体退役删除。

## 架构与解耦边界

```text
Harbor Trial (本地 Docker 或云端 Daytona/E2B 容器)
└── Selforg Meta-Harness
      ├── Store / Organization (任务账本、租约 fencing、组织交付闸门)
      ├── StateBackend 端口 (state_port.py)
      │     ├── SQLiteStateBackend   (默认，包装 Store)
      │     └── InMemoryStateBackend (纯内存实现，测试与轻量编排用)
      ├── Board 协作层 (coord.py)
      │     ├── MCP stdio server: python3 -m selforg.mcp_board  (支持 MCP 的 harness)
      │     └── CLI: python3 -m selforg.coord_cli               (Bash/CLI harness)
      └── SubHarness 接口 (subharness/)
            ├── PiSubHarness      (pi -p --mode json)
            ├── ClaudeCodeSubHarness (claude --output-format stream-json --print)
            ├── CodexSubHarness   (codex exec --json ...)
            └── KimiCodeSubHarness (kimi --prompt ... --output-format stream-json)
```

- **Subagent harness 解耦**：`MetaRunner`（`selforg/meta.py`）只调用 `SubHarness` 接口（`SubAgentSpec` / `SubAgentEvent` / `SubAgentResult`），通过 `capabilities` 判断内层是否支持原生 MCP 工具。
- **存储/通信解耦**：`MetaRunner` 和 `Board` 只依赖 `StateBackend` 协议接口，不直接操作 SQLite；接口提供 `wait_for_activity` 事件唤醒等待（借鉴 Kimi Code Tower 的 inbox wake 思路，减少空转轮询）。
- **Benchmark 解耦**：评测任务转成 Harbor 任务格式（`instruction.md` + `task.toml` + `environment/Dockerfile` + `tests/`），selforg 只是 Harbor 中的一种 Agent，也可随时换成 Harbor 内置的 `claude-code`、`codex` 等裸 harness 做对照。

## 组织模式

在 `[run]` 中设置 `organization`。初始化后固定，不同模式请用新 run 目录对比。

| 配置值 | 核心约束 | 提交快照条件 |
|---|---|---|
| `hybrid`（默认） | agent 自行选择独做、分工、spawn 同伴或交付；初始 1 个 agent | goal 显式完成后写 `<run_dir>/submitted/`（含 `READY`） |
| `single` | 1 个 agent，不使用任务板、不能 spawn，直接在工作区干活 | 豁免 goal submit，评 live workspace |
| `centralized` | 仅初始协调者规划、分配和验收；至少 2 容量 | goal 显式完成后写提交快照 |
| `decentralized` | 无固定规划者；至少 2 名实质贡献者才能交付 | goal 显式完成后写提交快照 |

`team` 模式已在早期移除，不属于当前有效模式（`organization.MODES` 只含以上四种）。

### Hybrid 如何调整分工

初始成员会读到[组织指南](selforg/skills/organization/hybrid/SKILL.md)，受邀成员会读到[协作指南](selforg/skills/organization/hybrid/peer.md)和实际邀请内容。两份指南沿用历史 v1.7 中关于独立交付、共享依赖、限时验证和交接的建议。模型自行决定是否邀请同伴、如何分工及何时调整。指南不绑定特定题目或库。

直接邀请的同伴可以按 brief 工作。调用 `preflight` 时，它不会自动认领无关任务。带任务 ID 的受邀者只会自动认领分配给自己的就绪任务。显式 `claim` 始终遵循原有的任务板规则。

在运行中的智能体环境里，`python3 -m selforg.coord_cli list --brief` 或 MCP 的 `list_tasks(brief=true)` 可查询剩余时间、成员、分工、可用名额及未读消息数。Pi 的随附扩展每隔至少 30 秒在下一次工具结果中附上简短状态。它不会重写命令或自动把测试切到后台。在 `[run]` 设置 `backend_options = { hybrid_status = false }` 可以关闭提示。禁止自动发现扩展时可单独开启 `hybrid_status = true`。

### 复现工作区评分配置

以下命令适用于已准备好任务和 Pi 运行环境的 Harbor 实验。矩阵脚本的多人模式默认最多 5 人，含初始成员。Single 只有 1 人。Pi 的 Hybrid 组会显式加载随附的状态提示。

```bash
python3 -m evals.harbor.experiments run \
  --task-path runs/commit0-tasks/commit0-duo \
  --subharness pi --modes single,centralized,decentralized,hybrid \
  --max-agents 5 --max-seconds 1800 --max-tokens 0 \
  --verifier-mode commit0 --grade-workspace --dry-run
```

`--dry-run` 仅生成配置。删去该选项后才会调用模型。`--grade-workspace` 让所有模式按最终工作区评分，即使未提交也计算成绩。不传该选项时，Commit0 多人组沿用提交快照评分。工作区得分与是否自然结束应分别记录。

## 配置与本地运行

配置为 TOML，**只接受 `[run]` 和 `[backend]` 两个顶层表**，未知字段直接报错：

```toml
[run]
organization = "hybrid"      # hybrid | single | centralized | decentralized
subharness = "claude"        # pi | claude | codex | kimi（也接受 claude-code / kimi-code 别名）
workers = 1                  # 初始 agent 数（single/centralized 固定为 1）
max_agents = 4
max_seconds = 1800           # 单次运行墙钟预算，超时取消所有子进程组
max_tokens = 0               # 累计 input+output token 预算，0 表示不限
shared_workspace = true      # true 共用 workspace_dir，false 每个 agent 用独立子目录
protect_hidden_answers = false

[backend]
model = ""                   # 留空使用内层 CLI 的默认模型；也可用 [run].model 指定
```

可选高级字段：`subharness_options`（如 `executable` 自定义二进制路径、`extra_args` 附加参数、Claude 的 `skip_permissions`、Codex 的 `bypass_sandbox`）、`subharness_executable`、`subharness_extra_args`、`backend_options`、`thinking`（Pi `--thinking` 或 Codex `model_reasoning_effort`）、`extra_instructions`、`workspace_dir`（显式指定共享工作目录，如 `/app`）。

常用命令（直接从仓库根目录运行，无需安装）：

```bash
# 初始化一个 run
python3 -m selforg init runs/my-run \
  --goal '要完成的目标' \
  --acceptance '可检查的验收条件' \
  --config examples/codex.toml \
  --input examples/venues.json

# 运行 / 查看 / 导出
python3 -m selforg run runs/my-run
python3 -m selforg status runs/my-run
python3 -m selforg events runs/my-run --limit 20
python3 -m selforg export runs/my-run
```

退出码：`run` 完成 goal 返回 0，未完成（超时/预算耗尽/子 agent 提前退出未交付）返回 2；配置或运行错误返回 1；Ctrl-C 返回 130。同一 run 目录通过 `runner.lock`（`flock`）保证单 runner 互斥。`resume` 是 `run` 的别名（沿用同一 SQLite 与固定组织模式）。

典型 run 目录：
- `state.sqlite3`：权威任务板/消息/成果/组织状态；`status.json`、`result.md`（goal 完成时生成）、`events.jsonl` 为导出投影。
- `submitted/`（仅非 single 且 goal 显式完成时生成）：`READY` 标记 + `work/shared/` 工作区快照，是 Harbor separate verifier 评分的依据。
- `subharness-<agent_id>.jsonl` 与 `subharness-*.state/`：每个子 harness 的原始 JSONL 事件流日志和状态目录。

注意：旧 `dataset/protected.toml` 等带旧字段（`tools`、`native_runtime` 等）的配置已更新为新格式；`protect_hidden_answers = true` 现在只校验输入文件不含答案字段，**内层 CLI 原生 bash/文件工具的隔离必须由外层 Harbor 容器和独立 verifier 提供**。

## Harbor 集成（`evals/harbor/`）

> 完整复现说明（预烘焙镜像与只读运行时挂载两种方案、DeepSeek Pi/Claude 实验命令、Commit0 污染审计与评分口径）见 **[docs/REPRODUCING.md](docs/REPRODUCING.md)**。

评测适配代码放在独立的 `evals/` 目录，不进入核心包，不要求 `selforg` 安装 Harbor。

- `SelforgAgent`（`evals.harbor.agent:SelforgAgent`）：Harbor 的 `BaseInstalledAgent`。把本地 `selforg/` 包上传进任务沙箱（`/opt/selforg-meta`），运行 `MetaRunner` 后：
  - 仅当存在已提交快照时，将 `submitted/` 发布到 `/logs/artifacts/submitted/`；
  - 同时把 live 工作区拷到 `/logs/artifacts/workspace/`（single 模式评分用）；
  - 任务 `tests/` 只进入独立 verifier 容器（`environment_mode = "separate"`），绝不出现在 agent 容器内；
  - 通过 `populate_context_post_run` 把 selforg token 用量和 `selforg_reason`、`selforg_agents_started` 等元数据写回 Harbor `AgentContext`。
- `runner.py`（薄实验矩阵封装）：生成官方 Harbor job `config.json`（`agents` × 任务原生笛卡尔积），调用官方 `harbor run --config ...`，跑完汇总 `summary.csv`（含 reward、token、cost 和 selforg 元数据）。底层 local Docker 与云厂商沙箱 API（如 Daytona、E2B）切换只需改 `-e` 参数。

本地 Docker 示例（用 Harbor 虚拟环境的 Python 执行）：

```bash
# 单个任务直接用官方 Harbor CLI
PYTHONPATH=. ~/.local/share/venvs/harbor/bin/harbor run \
  -p <harbor-task-dir> \
  -a evals.harbor.agent:SelforgAgent \
  --ak organization=hybrid --ak subharness=claude \
  -e docker -n 1 -y

# 矩阵实验（selforg 不同模式 + 裸 claude-code 对照）
PYTHONPATH=. ~/.local/share/venvs/harbor/bin/python -m evals.harbor.runner \
  --task <task-1> --task <task-2> \
  --agent selforg:organization=single,subharness=claude \
  --agent selforg:organization=hybrid,subharness=claude \
  --agent claude-code \
  --model <model-id> \
  -e docker -n 2

# 切换到云端沙箱（以 Daytona 为例）
# export DAYTONA_API_KEY=...
# ... -e daytona -n 16
```

## Benchmark 数据辅助模块（`dataset/`）

本地旧逐题运行脚本（`dataset/runner.py` 和各数据集的 `benchmark.py`）已随旧 JSON 循环删除。保留的纯数据与评分模块供 Harbor 任务生成器/verifier 复用或离线使用：
- `dataset/download.py`、`dataset/prepare.py`：下载与按白名单导出无答案公开输入（输出必须在 `dataset/` 外）。
- `dataset/math/{download,validate,evaluate}.py`、`dataset/hotpotqa/{validate,evaluate}.py`：输入校验与离线评分。
- `dataset/humaneval/evaluate.py`：在受限 Docker 容器内评分不可信 HumanEval completion。

## 测试

核心标准库测试（无需模型、无需 Harbor、无需 Docker）：

```bash
python3 -m unittest discover -s tests
```

Harbor 集成层测试（需要 Harbor venv；Docker E2E 用假模型脚本验证提交快照得 1 分、未提交得 0 分，不消耗 API）：

```bash
PYTHONPATH=. ~/.local/share/venvs/harbor/bin/python -m unittest discover -s evals/tests
```

## 安全边界

- 核心保持纯标准库；不要把金标、评分细节或 benchmark 专用 hard gate 写进通用 harness/skill（见 `docs/PRINCIPLES.md`）。
- 内层 Sub-harness（Claude Code、Codex、Pi、Kimi Code）使用原生文件与 bash 工具运行，拥有容器内对应 OS 用户的权限。多 agent 评测应在 Harbor 容器（本地 Docker 或云端沙箱）内运行，并使用 separate verifier 隔离测试与金标。
- `Codex` 默认在 `subharness` 适配器里加 `--dangerously-bypass-approvals-and-sandbox`，Claude 默认加 `--dangerously-skip-permissions`，**前提是它们跑在 Harbor/外层容器里**；直接在裸宿主机跑时请注意工作目录与权限风险（可通过 `subharness_options` 关闭）。
- SQLite 是权威状态，不要从导出的 JSON/Markdown 反向导入作为可信状态。
