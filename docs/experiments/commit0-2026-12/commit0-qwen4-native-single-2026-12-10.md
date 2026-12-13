# selforg single 模式改造：用 pi 原生工具替代 JSON action 循环

## 为什么直接 pi 比 selforg single 强

selforg 的 `single` 只是“一个 agent”，并不等于“和直接 pi 相同的 agent”。实际上它仍然走：

- `pi_a1_wrapper.py --no-tools`，每轮只允许返回 **一个 JSON action**；
- `read_file` / `write_file`（单文件 <2500 字符）/ `run_command`（argv，无 shell、无管道、无 heredoc）；
- 每轮重建有限上下文（source 32k、history 6 turns），tool 输出还有截断；
- 决策/时间/Token 预算（旧 single sqlparse 是 150 decisions、1.37M input tokens、1366s）。

直接 pi 用的是原生 `read/bash/edit/write`、持久 session，可以连续跑测试、用 `edit` 改大文件、用 shell/heredoc，30 分钟能迭代几百次。**瓶颈不是“single”，而是 JSON action 接口。** 所以“单 agent 应该差不多”这个前提不成立。

## 改了什么

新增 `native_single` 单 agent 路径（分支 `native-single-v9`，commit `0b0ddb7`）：

- `selforg/runtime.py`
  - `Runner.run()`：`organization=single` 且 `native_single=true` 时走 `run_native_single()`。
  - `run_native_single()`：用 harness 的 goal/acceptance/input 生成原生 prompt，启动一个 pi native agent，记录 session/usage，成功时提交 goal；workspace、评分、summary 仍由 harness 管理。
  - 不再走 JSON action 循环。
- `selforg/cli.py`
  - 新增 `native_single`、`native_thinking`、`native_command`、`native_pi_config`、`native_env`、`native_pythonpath` 配置与校验。
- `native_pi_wrapper.py`
  - bubblewrap 隔离；qwen4 本地模型通过 **Unix socket bridge** 访问，bwrap `--unshare-net`，外部网络被切断（第一次未断网的 native 测试通过 GitHub 偷看 Flask，已丢弃）。
- `bench_runtime.py` / `bench.py`
  - 新增 `--native-single`、`--native-thinking`、`--native-pi-config`、`--native-pythonpath`；commit0 自动设置 `PYTHONPATH`（flask `/workspace/src`，sqlparse `/workspace`，duo/trio `/workspace/packages`）。

## Qwen4 结果（30 分钟/题，isolated）

| 任务 | 旧 selforg JSON single | 直接 pi | **selforg native single** | vs 直接 pi |
|---|---:|---:|---:|---:|
| flask | — | 26 / 477（0.0545） | **0 / 477（0.0000）** | 退步，生成代码有语法错误 |
| sqlparse | 0 / 460（150 decisions） | 42 / 460（0.0913） | **175 / 460（0.3804）** | +133 tests，4.2× |
| duo | — | 203 / 675（0.3007） | **260 / 675（0.3852）** | +57 tests |
| trio | — | 215 / 1152（0.1866） | **308 / 1152（0.2674）** | +93 tests |
| 平均 | — | 0.1583 | **0.2582** | +63% |

- sqlparse 旧 JSON single 是 0/460；native single 175/460，说明主要差距确实来自接口。
- duo/trio 都超过了直接 pi。
- flask 是唯一退步：native 运行 1800s，生成代码在 `src/flask/ctx.py:101` 语法错误，0/477；直接 pi 也只有 26/477，属于低分区的单次波动，但仍需复测或用更明确的“先让 import 成功”提示。
- 所有最终 native 结果审计：`api.github.com` / `raw.githubusercontent` / `unset PROXY` 命中数为 **0**；网络隔离生效。

## 用法

```bash
python bench.py --harness /data/angli/selforg-harness-v9 \
  run commit0 --task duo --name qwen4-native-duo \
  --mode single --native-single \
  --model qwen4/Qwen4-35B-A3B-Q6_K \
  --seconds 1800 --grade-timeout 120
```

## 限制

- native single 本质上是“harness 管任务/评分，agent 用 pi 原生工具”；它不是保留 JSON action 的 single。若必须保留 JSON 接口，需要另一套 action 层优化，不能只调预算。
- 结果各 1 次，Qwen4 随机性明显；flask 需要复测。
- qwen4 网络隔离通过 Unix socket 代理，其他远程 provider（DeepSeek/A1）的 native single 还没有做同样的 allowlist 代理。

## 证据

- 汇总：`results/commit0-qwen4-native-single-2026-12-10.json`
- run 目录：`/data/angli/selforg-benchmarks-v4/runs/qwen4-v9net2-{flask,sqlparse,duo,trio}/`
- harness 分支：`native-single-v9`，commit `0b0ddb7`
- 服务器 harness：`/data/angli/selforg-harness-v9`
