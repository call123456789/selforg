# 版本与部署对照

本仓库同时保留多代 selforg-harness。版本以 **git tag** 为准。

## 目录结构：一个仓库 + git worktree

服务器上只有一个真正的仓库 `/data/angli/selforg-harness-repo`（canonical，持有全部 branch/tag）；
各版本目录都是它的 **worktree**，共享同一份 `.git` 对象与 refs：

```
/data/angli/selforg-harness-repo     (canonical, branch v7-bootstrap)
/data/angli/selforg-harness          worktree @ improve-madd   (v4)
/data/angli/selforg-harness-v5       worktree @ multi-agent-v5 (v5.2)
/data/angli/selforg-harness-v6       worktree @ tag v6.2
/data/angli/selforg-harness-v6.3     worktree @ tag v6.3-eng
/data/angli/selforg-harness-v7       worktree @ tag v7
```

管理命令（都在 canonical 里执行）：

```bash
git -C /data/angli/selforg-harness-repo worktree list
git -C /data/angli/selforg-harness-repo worktree add <path> <tag-or-branch>
git -C /data/angli/selforg-harness-repo worktree remove <path>
```

不要再复制整份仓库当部署目录：那样 tag 会各存一份、目录容易漂移（v6 目录就曾因此变成 v7 内容）。

## 开发流程

**直接在 `main` 上开发**（2026-12-07 起）：

```bash
git switch main            # 本地主线，跟踪 origin/main
git commit ...
git push origin main       # 或 git push server main 同步到服务器 canonical
```

历史上用过的 `v7-bootstrap` 分支已删除（内容与 `main` 相同）；`legacy-import` 分支已转成同名 tag
（旧的独立导入历史 `caa39e4`），不再以分支形式出现。

## GitHub

仓库：<https://github.com/call123456789/selforg>

- 默认分支 `main` 已指向主干 `ea833ee`（与 `v7-bootstrap` 相同）
- 旧的独立导入历史（`caa39e4`）保留为 `legacy-import` 分支
- 发布点用 tag：`v6.2` / `v6.3-eng` / `v7`
- 主干上还有历史分支标签：`multi-agent-v5`（v5.2）、`hybrid-reviewed-v4` 与 `improve-madd`（v4）、`hybrid-protocol-v3`（v3）、`hybrid-opt-review-v2`（v2）

## 同步（本地 → 服务器）

本地工作副本（Mac 上的 `selforg-harness-v5` 目录）是编辑入口，已配置 remote：

```bash
git remote -v            # server ssh://angli@222.29.136.18/data/angli/selforg-harness-repo
git push server v7-bootstrap --tags
```

canonical 仓库设置了 `receive.denyCurrentBranch=updateInstead`，push 后 canonical 工作区会自动同步；
所有 worktree 共享 refs，push tag 后在各 worktree 里 `git describe --tags --exact-match` 立刻可见。

## 当前发布的版本

| tag | commit | 主要内容 | 部署目录 |
|---|---|---|---|
| `v6.2` | `b2c636a` | hybrid 自组织 skill（solo / fan-out / chain / probe-then-commit）、RULES/TOOLS 压缩约 40%、`delegate_task` 只需 key+brief、自消息拒绝、限流长退避 | `/data/angli/selforg-harness-v6` |
| `v6.3-eng` | `885db1f` | 在 v6.2 之上做工程加固：先可导入再并行、单文件单 owner、lead 保留集成预算、语法错误即时反馈、`checkpoint`/`restore` | `/data/angli/selforg-harness-v6.3` |
| `v7` | `eef72ce` | 在 v6.3 之上：不可导入的树视为 chain，先 solo bootstrap 再拆分 | `/data/angli/selforg-harness-v7` |

三个目录都已 `git checkout -f <tag>`（detached HEAD），133 项单元测试通过。

## 历史实验用的是哪个版本

| 实验 | 版本 | 备注 |
|---|---|---|
| MuSiQue 主实验（`v6pilot` … `v74cen`） | v6 早期提交（`0452aba`/`f1d641c`/`b2c636a`） | 不同批次随提交推进 |
| Commit0 早期 pilot（`c0pilot`、`c0pilot2`、`c0sp`） | `b2c636a`（v6.2） | 还没有工程协作规则 |
| flask / sqlparse 第二轮（`c0p3`、`c0sp2`） | `76539b1` | 工程协作纪律 |
| `c0p6`、`c0sp5` | `fb8dcd1` | 语法错误即时反馈 |
| `c0p7`、`c0sp6`、duo 主实验（`c0duo*`） | `885db1f`（v6.3-eng） | checkpoint/restore |
| trio 主实验（`c0trio`、`c0trio2`、`c0trio3`） | `885db1f`（v6.3-eng） | 同上 |
| trio 公平基线（`c0trioS`） | `c883d3f`（v7 分支上的 single 验收检查提交） | 只改了 single skill |
| flask v7 重测（`c0flaskv7`） | `eef72ce`（v7） | bootstrap-first |

注：历史 run 的 `experiment.json` 当时没有记录 harness commit，上表由提交时间与 run 目录时间反推。
`bench.py` 已改为在每次运行的 `experiment.json` 里写入 `harness_commit`（benchmark 仓库 `09f6604`），后续运行可精确溯源。

## 用法

```bash
# 用某个版本跑实验
/data/angli/selforg-benchmarks-v4/.venv/bin/python run_multihop.py ... \
  --harness /data/angli/selforg-harness-v6.3

# 查看目录当前版本
git -C /data/angli/selforg-harness-v6.3 describe --tags --exact-match
```

部署目录是 detached HEAD，不要在目录里直接提交；需要改动时从 tag 建分支：
`git switch -c my-change v6.3-eng`。

## 复现报告数字该用哪个版本

- duo / trio 的 +15.4% / +26.0%：`v6.3-eng`
- trio 公平基线（single 加验收检查）：`c883d3f`（等价于 `v7` 之前的 single skill）
- flask 单包对照：`v6.2` 与 `v6.3-eng` 结果一致（多 agent 均无法救回关键路径）
