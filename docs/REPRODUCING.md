# 复现指南：DeepSeek 模型在 selforg Harbor 集成下的多 harness / 多组织模式实验

本仓库 fork（https://github.com/yibotongxue/selforg ）包含复现所需的全部代码、Dockerfile 与脚本。同学只需自备 Docker、Python（>=3.11）和自己的 DeepSeek API key 即可复现。

实验的核心结构：
- 外层：selforg `MetaRunner`（Harbor `SelforgAgent(BaseInstalledAgent)` 在任务沙箱内拉起）；
- 内层 Sub-harness 可换：`pi`（Pi CLI）或 `claude`（Claude Code CLI）；
- 模型：DeepSeek `deepseek-flash`（Pi 走 OpenAI 兼容接口 `thinking=xhigh`→DeepSeek `reasoning_effort="max"`；Claude Code 走 DeepSeek Anthropic 兼容接口 `https://api.deepseek.com/anthropic` + `--effort max`）。

## 1. 环境准备

```bash
# 1) 克隆仓库（例如 fork）
git clone https://github.com/yibotongxue/selforg.git
cd selforg

# 2) 建议用 uv 创建独立 Harbor 虚拟环境（不污染系统 Python）
uv venv ~/.venvs/harbor --python 3.12
VIRTUAL_ENV=~/.venvs/harbor uv pip install harbor
# 或不用 uv：python3 -m venv ~/.venvs/harbor && ~/.venvs/harbor/bin/pip install harbor

# 3) 准备 DeepSeek API key（两种方式任选；切勿把 .env 提交进 git）
export DEEPSEEK_API_KEY="sk-你的key"
# 或者写到本地文件 ~/ds.env（.gitignore 已忽略 *.env），运行时传 --env-file ~/ds.env：
#   DEEPSEEK_API_KEY=sk-你的key
```

注意：下文跑 `run` 命令时，**推荐用 Harbor 虚拟环境的 Python** 执行模块（`~/.venvs/harbor/bin/python -m evals.harbor.experiments ...`），这样脚本会自动调用同一环境的 `harbor` CLI。如果脚本以普通系统 `python3` 运行，只要 `PATH` 里能找到 `harbor` 也可以。

## 2. 内层工具链怎么进容器：两种方案任选

### 方案 A：预烘焙基础镜像（本地 build 一次，trial 零安装）
适合 Commit0 这类我们自己生成任务目录的 benchmark：

```bash
# 构建自带 Node 22 + Pi(0.73.1) + Claude Code(2.1.358) + pytest 依赖的基础镜像（默认走国内镜像源加速）
~/.venvs/harbor/bin/python -m evals.harbor.experiments build-base --tag selforg-runtime-base:latest
# 海外网络环境加 --official 走官方 nodejs/npm/pypi 源

# 自动克隆 Commit0 官方骨架（commit-0/{flask,sqlparse,cachetools} 的 commit0_combined 分支）并生成 Harbor 任务
~/.venvs/harbor/bin/python -m evals.harbor.experiments prepare-commit0 \
  --base-image selforg-runtime-base:latest \
  --output-dir runs/commit0-tasks
```

生成的 `runs/commit0-tasks/commit0-{flask,sqlparse,duo,trio}` 即标准 Harbor 任务目录（任务 Dockerfile `FROM selforg-runtime-base`，verifier 为独立镜像并内置 pristine 测试）。

### 方案 B：只读 `type: image` 运行时挂载（不改任务镜像，本地 Docker 专用）
适合直接跑 **TB 2.1 官方原任务**（镜像里没有内层 CLI 的 `python:slim` 或 `ubuntu:24.04` 镜像）：

```bash
# 一次性构建把工具链集中在 /opt/selforg-runtime 下的专用 bundle 镜像
~/.venvs/harbor/bin/python -m evals.harbor.experiments build-base \
  --bundle --tag selforg-runtime-bundle:v1

# 跑的时候通过 --runtime-bundle-image 挂载（Harbor 的 environment.mounts 用 Docker Compose type:image）
# SelforgAgent 会自动跳过现场 npm/apt 安装并把挂载的 bin 加到 PATH
```

如果以后有自己的 Docker registry，把 bundle 镜像 `docker tag` 成 registry 地址并 `docker push`，`--runtime-bundle-image` 直接填 registry 地址即可（Docker 本地会自动拉取/复用）。注意 **`type: image` 挂载只在本地 `docker` provider 下可用**；云沙箱（Daytona/E2B 等）请用方案 A 预烘焙 `docker_image`（或通过 `--runtime-bundle-image` 以外的 tarball 上传方式）。

## 3. 跑实验

### 3.1 Commit0 复现（Pi vs Claude × single vs hybrid，默认共 16 个 trial）

用方案 A 预烘焙镜像（推荐，trial 直接跑、零现场安装）：

```bash
~/.venvs/harbor/bin/python -m evals.harbor.experiments run \
  --task-path runs/commit0-tasks/commit0-flask \
  --task-path runs/commit0-tasks/commit0-sqlparse \
  --task-path runs/commit0-tasks/commit0-duo \
  --task-path runs/commit0-tasks/commit0-trio \
  --subharness pi,claude \
  --modes single,hybrid \
  --max-seconds 1800 --max-tokens 40000000 \
  --n-concurrent 2 -e docker \
  --jobs-dir runs/repro-harbor --prefix commit0-ds \
  --verifier-mode commit0
```

- 只想跑某一个内层 harness（如只跑 Claude）：把 `--subharness pi,claude` 改成 `--subharness claude`。
- 评分口径（`--verifier-mode commit0` 自动按模式注入 operator 控制的 `GRADING_SOURCE`）：
  - `single`：`GRADING_SOURCE=live`，评工作区；
  - `hybrid`：`GRADING_SOURCE=submitted`，严格评 `goal` 显式 `done` 后生成的提交快照（未提交就是 0 分，评分在独立的 separate verifier 容器里恢复 pristine 测试后执行）。
- 输出汇总：每个 job 目录下有 Harbor 原生结果与 `summary.csv`，总目录有 `<prefix>_all_results.json`（含 reward、token 等字段）。

### 3.2 Terminal-Bench 2.1 原题复现

先下载几个官方任务（以下示例与本次实验使用的 4 题一致）：

```bash
HB=~/.venvs/harbor/bin/harbor
$HB download terminal-bench/log-summary-date-ranges@sha256:27b074a2f10fff7606e096f3abd8dced418ad8fda0f53d88acbe477f2d9ceaf6 -o runs/tb21-dl
$HB download terminal-bench/openssl-selfsigned-cert@sha256:d4afa2bd2a9ba1420db8d6cfde42ffdb4873ae2d955c35014e8da94444c83302 -o runs/tb21-dl
$HB download terminal-bench/cancel-async-tasks@sha256:a3d048d351136e48070696cda8bb79660dfd74db1fea3b6da88559f0332699c1 -o runs/tb21-dl
$HB download terminal-bench/polyglot-c-py@sha256:25570ccacf63f573a252eaa2a9c62ee8b55f5aa228cc803b5beb39dd6d8afeb7 -o runs/tb21-dl
# 下载目录形如 runs/tb21-dl/<task-name>（若多套了一层子目录，用 find 找到含 task.toml 的目录）
```

用方案 B 的 `type: image` 运行时挂载直接跑官方未修改任务（`--verifier-mode task` 会自动给 verifier 注入 uv 的 GitHub 代理与 PKU PyPI 镜像环境变量，解决 TB `test.sh` 从 GitHub 下载 `uv` 失败的问题）：

```bash
~/.venvs/harbor/bin/python -m evals.harbor.experiments run \
  --task-path runs/tb21-dl/log-summary-date-ranges \
  --task-path runs/tb21-dl/openssl-selfsigned-cert \
  --task-path runs/tb21-dl/cancel-async-tasks \
  --task-path runs/tb21-dl/polyglot-c-py \
  --subharness pi,claude --modes hybrid \
  --runtime-bundle-image selforg-runtime-bundle:v1 \
  --max-seconds 800 --max-tokens 20000000 \
  --n-concurrent 2 -e docker \
  --jobs-dir runs/repro-tb21 --prefix tb21 \
  --verifier-mode task
```

TB 评分由 Harbor 原生 verifier 在任务容器内执行 `tests/test.sh` 判定（reward 通常为 0 或 1）。

## 4. 复现时必看的注意事项

1. **Commit0 网络污染问题（最重要）**：
   Commit0 的库都是 PyPI 公开包。在允许公网访问的环境（`network_mode="public"`）里，实测模型（尤其 Claude Code）会主动执行 `pip download sqlparse==...` 或从 PyPI 拉 sdist 后直接复制官方源码来拿满分！
   - 我们在 WSL2 本地 Docker 下复现时因微软定制内核不支持 Harbor 本地 egress nftables 规则，网络只能开 `public`，因此对每条轨迹都**必须做污染审计**。检查各 trial 的 `<trial>/agent/selforg/subharness-*.jsonl` 里工具调用命令是否包含 `pip download`、非 `-e` 的 `pip install <包名>`、`urlopen(`、`curl` 下载等，把下载参考源码的样本标注为“污染/非从零实现”（不要混入干净成绩）。
   - 要严格跑无污染 Commit0，请在支持 `network_mode = "allowlist"`（只允许 `api.deepseek.com`）的环境跑：例如云端 Daytona（Harbor `-e daytona` 原生支持白名单），或内核支持 nftables fib 规则的 Linux 服务器。
2. **判分分母口径**：Commit0 reward 公式与文档一致为 `min(1.0, passed / denominator)`，分母是参考实现通过数（477/460/675/1152），不是总测试数，因此 `passed` 略高于分母属于正常现象，reward 一律封顶 1.0；请结合 `failed` 一起看。
3. **token 与成本口径**：`input_tokens` 包含命中缓存的 token（缓存单价便宜得多）；Claude Code 对非 Anthropic 模型输出的 `cost_usd` 按 Anthropic 默认单价估算、明显虚高，不要当真实 DeepSeek 账单。
4. **耗时口径**：笔记本/宿主休眠会拉长 Harbor 墙钟时长，准确的工作耗时请看各 trial `agent/selforg_result.json` 里的 `elapsed_seconds`（monotonic 计时）。
5. **并发与预算**：本地跑建议 `-n 2`（容器内存开销很小但长思考任务耗时受 API 速率限制）；单题 token 安全阀默认 40M，想要纯 30 分钟时间限制对比可把 `--max-tokens` 设为 `0`（表示不限 token 预算）。
