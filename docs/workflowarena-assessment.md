# WorkflowArena 接入评估

对象：<https://github.com/Einsia/WorkflowArena>（论文 arXiv 2611.12856）
评估目标：能否在本项目（selforg-harness）里增加 WorkflowArena 测评；这个测试集各任务需要什么依赖；能否在本机跑。
评估日期：2026-11-19。逐题清单见同目录 [`workflowarena-tasks.csv`](workflowarena-tasks.csv)（145 行，含资源、基础镜像、工具链、本机判定）。

---

## 0. 结论速览

| 问题 | 结论 |
|---|---|
| 能不能接入？ | 能，但不是"加一个 `dataset/xxx/` 目录"那种接入。WorkflowArena 的契约是**容器 + 共享文件工作区 + 隐藏测试判分**，与本项目"每 agent 私有 `work/` + 单个 JSON 动作 + 文本交付物"的模型有三处结构性差异，需要改造 harness（见 §3、§7）。 |
| 官方流程能否本机跑？ | **不能**。硬性要求 Linux x86-64 + Docker + 固定版本 Codex/Claude CLI + provider 端点 + Gemini-3.8-Flash（32 道内容/3D 题判分）。本机是 Apple M2 / macOS 15.6 / 8GB / 剩余磁盘 9.2GB，且未装 Docker。 |
| 有没有能在本机跑的部分？ | **有，而且是真判分**：OPS 18、FIN 16、LAW 22、SCI 3 这一层（共 59 题）的判分脚本是**纯 Python + sqlite/csv**，运行环境是**纯文件 + 一个 Python CLI**，不依赖 Docker。其中 19 题（OPS 18 + LAW-014）本机可跑，39 题临界（吃满 8GB 内存或 8GB 磁盘），SCI-015 另需 R+EpiEstim 故排除。其余 86 题本机不可行（MATH 24 题要 32c/64GB 跑 Lean+Mathlib；SWE/CDN/3D 要 16–32c/32GB 和 amd64 专用镜像）。 |
| 建议 | 先做 **OPS 18 题的无 Docker 子集适配**（1–2 天，可产出四种组织模式的真实对照）；要论文级全量数字，再上 Linux x86 机器（16c/64GB/200GB）。不要全量移植。 |

---

## 1. 这个基准是什么

- **145 道长程任务，8 个域，17 种任务形式**，每题**统一 14,400 秒（4 小时）共享 agent 预算**，最多 16 个并发 worker。
- 计分两个口径：**Resolved rate**（所有验收条件全过）与 **continuous score**（0–100 部分分）。论文最好成绩 Opus 5.5 max effort：resolved 36.95%、score 79.94。
- 题目来源是真实工作产物：上游 PR 快照（SWE）、SEC 10-K/半年报（FIN）、并购协议全文（LAW）、冷冻科研数据（SCI）、Lean 定理补洞（MATH）、帧级剪辑与 PPT 制作（CDN）、Blender 场景与短片（3D）。

| 域 | 题数 | 典型形式 | 交付物 | 判分方式 |
|---|---:|---|---|---|
| SWE | 17 | 从上游 PR 逆向重实现 / 子系统补全 | 改后的源码树（`/work`、`/app`） | 隐藏 pytest / cargo test / go test |
| OPS | 18 | 走 ERP、工单、跨系统流程 | `submission/*.csv` + 状态库 | 进程重放（G/P/F 三维） |
| SCI | 16 | 盲预测 / 论文复现 | CSV + 代码 + 日志 | 参考基线比对 + 数值容差 |
| MATH | 24 | Lean 定理补洞 / 新模块 | `.lean` 文件 | `lake build` + `#print axioms` |
| FIN | 16 | 财报分析 / 合并报表 | `submission.json`、CSV 账套 | 答案树 + 勾稽硬校验 |
| LAW | 22 | 协议条款抽取 / 刑事裁判 | CSV、`judgment.json` | exact match / F1 / 量刑距离 |
| CDN | 14 | 帧级剪辑、董事会 PPT | mp4、pptx、pdf | 确定性帧检查 + Gemini rubric |
| 3D | 18 | Blender 场景/短片 | `.blend`、渲染图、mp4+分轨音频 | 确定性几何/媒体检查 + Gemini rubric |

---

## 2. 它的运行契约（决定接入成本）

每个任务是一个 Harbor 风格包：

```
benchmark/tasks/<ID>/
  instruction.md         # 任务书
  task.toml              # 资源、网络、verifier 配置
  metadata.json          # 域/形式/来源/评分契约
  environment/           # 解题侧 Docker 构建上下文（只挂这个）
evaluation/tasks/<ID>/   # test.sh、grade_entry.py、verify.py、参考数据
```

执行链（`orchestrator/run.py`）：

1. `harbor.prepare()` 校验发布字节 → 用 `environment/` 建**解题镜像** → 建干净 git 工作区；
2. `execute()` 起容器，模型经 **broker relay** 进容器（容器网络只放行 relay），工作目录 `/workspace` 或 `/work`；
3. 到 14400s 或完成 → 停容器 → 导出 `candidate-artifacts.tar`；
4. `harbor.verify()` 起**独立 verifier 容器**（139 题 separate / 6 题 shared），挂 `/tests` 跑 `test.sh` → `reward.json`、`reward.txt`；
5. `normalize_score.py` 把 native reward 归一成 `100 * reward` 与 `full_success`。

硬性前提（`harness/README.md`）：**Linux x86-64 主机**、Docker、Git、Python 3.11+、Node 22，以及固定版本 CLI —— Codex `0.164.0`、Claude Code `2.1.280`（Linux x64 二进制，仓库不重分发）。内容/3D 的 32 题还要 verifier 侧连 Gemini-3.8-Flash。

---

## 3. 与本项目 harness 的结构性差异

| 维度 | selforg-harness | WorkflowArena | 影响 |
|---|---|---|---|
| 工作空间 | 每个 agent 私有 `runs/<run>/work/<agent>/`，只能读 `input/` 和自己的 `work/` | 全试验**单一共享** `/workspace`，多 agent 同写一个文件树 | **必须新增共享工作区模式**，否则数据库/源码树无法协作 |
| 动作接口 | 每次决策返回**一个 JSON 动作**（read/write/claim/submit…），`run_command` 默认关闭且需 `allowed_commands` 精确匹配 | agent 自由 shell：编译、跑测试、调 `erp`/`sys`/`blender` | 需要命令策略与执行器改造 |
| 交付物 | `submit_goal` 恰好一个文本/Markdown/JSON（`content`/`content_path`/`content_ref`） | 目录树、二进制、视频、`state.db` 终态 | 判分对象变成"工作区快照"，不是提交正文 |
| 隔离 | 逻辑隔离：`protect_hidden_answers=true` 时**禁止一切命令**、拒绝含答案字段的输入 | 容器隔离：隐藏测试在另一个镜像里 | 两者机制不同，不能简单复用 `dataset/protected.toml` |
| 预算 | `max_seconds`（默认 1800）、`max_decisions`、`max_tokens` | 14400s 硬预算 + 16 并发 + 每任务 CPU/内存/磁盘配额 | 要调参并统计 token/时间 |
| 判分 | 本地 `evaluate.py`（HotpotQA / MATH / HumanEval） | 容器内隐藏测试 + 可能的 Gemini rubric | 需要 verifier 执行层 |

**一句话**：WorkflowArena 测的是"能不能真的把一件长流程的活干完"，selforg 目前测的是"多 agent 能不能在共享任务账本上组织并交付文本成果"。要接，就得把前者当作 selforg 的**执行沙箱层**。

---

## 4. 依赖全景（按域）

原始数据：`docs/workflowarena-tasks.csv`（每题一行）。下面是汇总。

### 4.1 资源分布（145 题）

| 指标 | 分布 |
|---|---|
| vCPU | 2（33 题）、4（58）、8（5）、16（22）、24（1）、32（26） |
| 内存 | 4GB（19）、8GB（54）、16GB（23）、32GB（22）、64GB（27） |
| 磁盘 | 4GB（48）、8GB（12）、10–20GB（17）、20–64GB（68） |
| 网络 | 解题侧 145/145 全部 `no-network`；**构建期**普遍需要联网（pip / apt / git clone / 数据抓取） |
| verifier | 139 题独立环境，6 题共享环境（SWE 子系统） |

### 4.2 各域依赖

| 域 | 资源 | 基础镜像 | 关键软件 | 输入数据 | 判分 |
|---|---|---|---|---|---|
| OPS | 2c/4GB/4GB | `python:3.12-slim` | pandas、openpyxl；`erp`/`sys`/`npc` 三个 SQLite CLI（纯 Python） | `workspace/`（`state.db` 78KB + `policies/` 65 份 md） | 纯 Python：G 结果 / P 进程重放 / F 保护，乘积 |
| FIN | 4c/8GB/4–8GB | `python:3.12-slim-bookworm` | bs4/lxml/html5lib（ANA）、pandas（ACCT） | ANA：154 份 SEC HTML（约 190MB）；ACCT：合成账套 CSV | 纯 Python：答案树、勾稽硬校验 |
| LAW | 2–4c/4–8GB/4GB | `python:3.12-slim-bookworm` | pandas/lxml/bs4 | TXN：12–20 份并购协议全文（约 80MB/题）；ADJ：中文事实 + 闭合刑法库（约 2MB） | 纯 Python：exact match / F1 / 量刑对数距离 |
| SCI | 4–32c/8–64GB/4–64GB | `python:3.12-slim-bookworm`、`rocker/r-ver` | rdkit、openbabel、vina、USalign、quantum-espresso 6.7、pyscf、openmm、ViennaRNA、pymatgen、R+EpiEstim、octave | 3 个 GBDT 任务除外，多数要构建期抓 4GB（SCI-001 诱饵 PDB）/7GB（SCI-016 的 33 个 .mat） | 参考基线与数值容差 |
| SWE | 8–24c/16–32GB/20–51GB | python 3.8–3.12、rust 1.96/1.99、golang 1.26 | gcc/g++/gfortran、cmake、meson+ninja、cython、cargo、go、libfaketime | 上游仓库快照（`start.tar.gz` 最大 60MB） | 隐藏 pytest / cargo test / go test |
| MATH | 32c/64GB/60GB | `python:3.12-slim-bookworm` | elan + Lean 4（24 题 **20 个不同 toolchain**，v4.11.0-rc2 → v4.36.0-rc1）+ Mathlib 缓存 | 精简仓库或完整 mathlib4 检出（`workspace.tar.gz` 最大 23MB，展开数 GB） | `lake build` + `#print axioms`（只许 propext/Quot.sound/Classical.choice） |
| CDN | 2c/8GB/32GB | `workflowarena-cdc-avb-repurpose`（1.25GB 归档）、`workflowarena-original-cdc-tools`（1.63GB 归档） | ffmpeg/ffprobe、OpenCV、python-pptx、LibreOffice | 40+ 个视频片段 / 报告 PDF / 模板 | 帧级确定性检查 + Gemini rubric（文档 ≥75 / 视频 ≥90） |
| 3D | 4c/16GB/32GB | 同上 `original-cdc-tools` | Blender 4.3 headless、ffmpeg、espeak-ng、sox | 图纸 PNG、site CSV、transcript | 几何/媒体确定性检查 + Gemini rubric（≥80） |

**几个具体的"坑点"任务**

- `WFA-SCI-001`：构建期下载约 4.0GB、17,895 个诱饵 PDB；判分用 USalign/TMalign（需源码编译）。
- `WFA-SCI-016`：33 个 `.mat` 共约 7GB（在 GitHub Release 里，不在 Git 里）。
- `WFA-MATH-017`–`024`：完整 mathlib4 检出 + 预构建 Mathlib，单镜像数十 GB 级构建。
- `WFA-CDN-010`：构建期要联网抓源文档，但包内缺 `fetch/`，**按当前 Dockerfile 会构建失败**。
- `WFA-SWE-001/002`：必须 `LD_PRELOAD libfaketime` 把时钟钉在 PR 合并日期，否则日期断言失效。
- CDN/3D 的 `input/`、`CREDITS.md` 与 `evaluation/` 里的 `checks.py`/`rubric_score.py` 在本次下载的包里不齐（需要 release 资产 + 完整 clone）。

仓库体量：**Git 工作树 3.67GB**（其中 CDN 2.2GB、SCI 0.5GB、SWE 0.23GB、FIN 0.2GB、MATH 0.32GB；OPS 只有 2.5MB + verifier 0.7MB）；**Release 附件另 9.93GB**（媒体镜像 2.87GB + SCI-016 数据约 7GB）。本机剩余磁盘 9.2GB，**全量下载放不下**。

---

## 5. 本机可行性

本机事实：Apple M2 / 8 核（4P+4E）/ **8GB 统一内存** / 数据卷剩余 **9.2GB** / macOS 15.6.1 / Python 3.12.7 / Node 22.14 / 已装 `pi`、`claude`，**未装 Docker**，无 `codex`。

### 5.1 官方流程：不可行（5 个硬阻断）

1. **操作系统/架构**：要求 Linux x86-64 主机；本机是 macOS arm64。
2. **容器**：需要 Docker 做解题/判分隔离，本机没有；且装 Docker Desktop 后仍需 ≥30–60GB 空间给镜像与构建缓存。
3. **专用镜像**：CDN/3D 的 2.87GB 镜像是 `linux/amd64` only，在 Apple Silicon 上只能 Rosetta/QEMU 模拟，Blender 渲染实际不可用。
4. **资源**：MATH 32c/64GB、SWE 16–32c/32GB、SCI 32c/64GB —— 8GB 机器无论怎么调参都跑不了。
5. **凭据**：32 题判分要 Gemini-3.8-Flash，且 verifier 需要公网；还要固定版本的 Codex/Claude Linux 二进制。

### 5.2 可以本机跑的子集（不需要 Docker）

关键发现：**OPS / FIN / LAW 三域的判分是纯 Python + sqlite/csv，没有 Docker、没有 Gemini**。已在本机核对 `test.sh`、`grade_entry.py`、`verify.py`、`run_native.sh` 与 `normalize_score.py`（OPS-001、FIN-011、LAW-014），依赖只有标准库；运行环境就是"一个目录 + 一个 Python CLI"：

- OPS：`OOO_DB=/workspace/state.db`，`erp` 只是 `python3 ooo_erp.py "$@"` 的壳；`state.db` 只有 78KB。
- FIN-ACCT：输入是 4MB 级 CSV，`pandas` 即可。
- LAW-ADJ：`facts.md` 245KB + 刑法库约 2MB。

| 判定 | 题数 | 分布 |
|---|---:|---|
| ✓ 本机可跑 | 19 | OPS 18、LAW-014 |
| △ 临界（吃满 8GB 内存或 8GB 磁盘） | 39 | FIN 16、LAW 21、SCI 2 |
| ✗ 本机不可行 | 87 | MATH 24、SWE 17、CDN 14、3D 18、SCI 14 |

注意事项：这是**自建驱动**跑出来的分，不是官方 Harbor 流程的分。差别在于（a）没有容器隔离，隐藏判分文件必须靠目录权限/复制隔离；（b）OPS/FIN/LAW 判分脚本里有 `/workspace`、`/tests`、`/logs/verifier` 硬编码路径，需要 5–10 行 shim 或改路径；（c）官方 `test.sh` 用 `python3 -I` 隔离模式。写报告时必须声明这些偏差。

---

## 6. 三条接入路线

| | A. 忠实适配（Docker + Linux x86） | B. 无 Docker 子集 pilot（OPS 18） | C. 仅 prompt 冒烟 |
|---|---|---|---|
| 做法 | 复刻 `prepare → execute → verify`，selforg 作为 agent runtime 进容器 | 本地目录当工作区，`python3` 白名单执行，本地跑判分脚本 | 把 `instruction.md` + 输入塞给 selforg，人工看交付物 |
| 本机 | 不行 | **可行** | 可行 |
| 产出可信度 | 与论文可比 | 子集内可比（需声明无容器隔离） | 只能定性 |
| 工作量 | 1–2 周（容器层、broker、镜像管理、判分编排） | 1–2 天 | 2–3 小时 |
| 风险 | 镜像体积、amd64、Gemini、4h×145 成本 | 路径 shim、共享工作区改造、进程重放依赖 CLI | 分数无意义 |

**推荐 B**，理由：OPS 恰好是 WorkflowArena 里"最像自组织多 agent"的域（跨系统流程、策略判定、审批链），资源只要 2c/4GB/4GB，18 题全部本机可跑，且判分纯粹程序化（可复现）。它能在不碰 Docker 的前提下，第一次给出 selforg 四种组织模式在**真实长流程工作**上的对照数字。

---

## 7. 路线 B 的落地设计（若继续做）

### 7.1 目录

```
dataset/workflowarena/
  README.md            # 数据来源、许可、与官方的偏差声明
  download.py          # 只拉选定题目的 environment/ + evaluation/（OPS 约 3.2MB）
  prepare.py           # 建本地工作区：workspace/ + bin/ooo_erp.py + submission/
  benchmark.py         # 主驱动：建 suite → 逐题跑 selforg → 判分 → metrics.json
  validate.py          # 交付物结构校验（CSV 列名、行数）
  tasks/<ID>/          # 本地缓存的任务包（gitignored）
```

### 7.2 运行

1. 一题一个 run：`runs/<suite>/cases/00000/{input,work,config.toml}`；
2. 把 `environment/workspace/` 拷进该 agent 的 `work/`，`OOO_DB` 指向它；
3. `tools.allow_commands = ["python3"]`，配合 `run_command` 跑 `python3 bin/ooo_erp.py ...`；
4. `run.max_seconds = 14400`（要改默认上限校验不需要，已是可配项）、`max_decisions` 放宽；
5. 结束后把 `work/submission/` 与 `state.db` 快照出来，跑判分。

### 7.3 判分

- 复制 `evaluation/tasks/<ID>/{grade_entry.py,verify.py,ref_truth.py,feed_cfg.py,...}` 到私有目录（**不进 agent 可见工作区**）；
- 改 2 处硬编码：`sys.path.insert(0,"/tests")` → 本地评测目录；`open("/logs/verifier/reward.json")` → 输出目录；
- 归一化：`OPS` 的 reward = `G_ratio × P_ratio × F_ratio`，`full_success = G≥0.9 且 P≥0.9 且 F=1`（`evaluation/README.md` 公开口径，5 行实现，不必复制脚本）；
- 写 `metrics.json`：`resolved_rate`、`mean_score`、以及 G/P/F 三维均值（这是 WorkflowArena 相对 HotpotQA 的信息增量）。

### 7.4 需要改 selforg 的 4 处

| 改动 | 位置 | 说明 |
|---|---|---|
| 共享工作区模式 | `selforg/runtime.py`（`self.workspace = store.root/"work"/agent`） | 新增 `[run] shared_workspace = true`，所有 agent 写同一 `work/`，这是 4 模式对比的前提 |
| 每 run 环境变量 | `selforg/runtime.py:run_command` | `OOO_DB` 等需要按任务注入，目前子进程只继承全局 env |
| 命令白名单语义 | `cli.py`/`runtime.py` | 现在按 `argv[0]` 精确匹配；OPS 需要 `python3 <脚本>`，可放宽为"允许的脚本路径前缀" |
| 预算与计时 | `cli.py` `max_seconds` | 4h 预算 + 每 agent 实际耗时统计（对比论文的 14400s 口径） |

另外 `protect_hidden_answers=true` 与 `run_command` 互斥（`cli.py:186`），WorkflowArena 这类"要动手"的题**不能**开保护模式，改用"工作区里不放答案 + 判分目录物理隔离"。

---

## 8. 风险与坑

1. **amd64 镜像**：CDN/3D 在 Apple Silicon 上只能模拟，Blender 渲染不可用；即便在 x86 Linux 上也吃 32GB 磁盘/16GB 内存。
2. **路径硬编码**：`/workspace`、`/work`、`/tests`、`/logs/verifier`；macOS 上 `/logs` 需要 sudo，必须 shim。
3. **构建期联网**：145/145 题解题期禁网，但**构建期**普遍要 pip/apt/git。本机到 PyPI/GitHub 实测只有 ~8KB/s 量级，建一个 SCI 镜像可能要几小时。
4. **版本固定**：论文钉 Codex 0.164.0 / Claude Code 2.1.280；本机是 `pi` + 新版 `claude`，分数与论文不可直接比。
5. **成本**：145 题 × 4h × 4 种组织模式，即使按低强度也要数千次模型会话。
6. **许可**：各题来源许可不同（BSD-3、CC BY-SA、SEC 公开件、法律条文等），任务数据不宜整体进 git；大文件走 gitignore + 下载脚本。
7. **判分错误 ≠ 0 分**：WorkflowArena 明确"评测器跑不完整算 grading error"，不能当作失败；接入时要在 metrics 里区分。
8. **部分判分脚本不在本次下载包内**：`tests/normalize_score.py`、CDN/3D 的 `checks.py`/`rubric_score.py`、MATH 的 `test.sh` 需要完整 clone 才能取到；OPS/FIN/LAW 的已拿到并核对。

---

## 9. 建议的下一步

1. **（1–2 天）** 按路线 B 做 OPS 18 题：`dataset/workflowarena/` + 共享工作区改造，先跑 `single` 与 `hybrid` 两种模式各 3 题，验证管线与分数合理性。
2. **（可选）** 把 FIN-ACCT 6 题纳入（同样纯 Python 判分，输入只有几 MB），补一组"数值勾稽"类型的任务。
3. **（要论文级数字时）** 租 Linux x86-64、16c/64GB/200GB 的机器，跑官方 `orchestrator/run.py` 复现 2–3 题作为 sanity check，再决定是否全量。

---

### 附：本次评估用到的本地材料

- 逐题清单：[`workflowarena-tasks.csv`](workflowarena-tasks.csv)
- 已下载的 145 题元数据（`instruction.md`/`task.toml`/`metadata.json`/`Dockerfile`）：`runs/.wa-research/`（gitignored，约 3.1MB）
- 已核对判分脚本：`WFA-OPS-001`、`WFA-FIN-011`、`WFA-LAW-014` 的 `evaluation/tasks/*/`
