# MATH 测评

部署的是原版 MATH 的完整划分：训练集 7,500 题、测试集 5,000 题。测评默认从 **test** 选题，不是 MATH-500 子集。

数据来自保留原始划分的 [DigitalLearningGmbH/MATH-lighteval](https://huggingface.co/datasets/DigitalLearningGmbH/MATH-lighteval)，固定版本 `0530c78699ea5e8eb5530600900e1f328b48acad`。只使用 `data/` 下的两份 Parquet，不重复加载按学科划分的其他配置。数据及原作者代码遵循 MIT 许可，见 [原项目](https://github.com/hendrycks/math) 和 [许可证](vendor/LICENSE)。

## 数据与答案隔离

- `source/`：完整原始 Parquet、规范化的 `train.jsonl.gz` / `test.jsonl.gz`、来源和校验和；含参考解答，保持在 agent 输入之外。
- agent 只能得到 `task_id` 和 `problem`。`solution`、最终参考答案、学科和难度标签均被过滤。
- ID 形如 `math/test/00000`，对应固定 Parquet 中的行号，属于本地稳定标识，不冒充原始文件编号。
- `validate.py` 只检查公开题目 ID、答案字符串及覆盖范围；不读取参考答案，也不向 agent 返回正确率。
- 所有模型工作结束后，operator 才运行 `evaluate.py` 评分。参考答案和评分代码不会复制进单题 `input/`。

## 下载或重新部署

当前环境已经部署完成。换环境时，Parquet 转换需要 `requirements.txt` 中的 pyarrow；harness 和评分器本身仍只需要 Python 标准库。

```bash
python3 -m pip install -r dataset/math/requirements.txt
python3 dataset/math/download.py
```

下载器校验固定 SHA-256，转换时保持行顺序；来源记录在 `source/provenance.json`，文件校验和列在 `dataset/SHA256SUMS`。

## 用真实 harness 测 10 题

在项目根目录运行：

```bash
python3 dataset/math/benchmark.py --run-dir runs/math-10 --limit 10
```

这是 **10 次独立的 harness 运行**。每题从一个 seed agent 开始；默认 hybrid 模式下，agent 自行判断是否直接完成、拆分工作、邀请同伴或请求独立复核。通过 `--config examples/organization.toml` 可选择 single、centralized 或 decentralized，届时每题都遵守所选模式。各题上下文互不共享。默认按顺序运行，单题内部按模式规则扩容。

```text
runs/math-10/
  manifest.json                  # 本次选题和单题目录映射
  input/                         # 本次所有选题的无答案副本
  cases/00000/                   # 第一道题的完整 harness run
    input/case.json              # 只含这一题
    config.toml
    state.sqlite3
    events.jsonl
    work/agent-*/
    artifacts/
    result.md                    # 总目标完成后生成；复核由 agent 自主选择
    predictions.json
  cases/00001/ ...
  partial_predictions.json        # 已完成题目，持续保存
  predictions.json               # 全部完成后汇总
  metrics.json
  status.json
```

只初始化目录、暂不调用模型：

```bash
python3 dataset/math/benchmark.py --run-dir runs/math-10 --limit 10 --prepare-only
```

恢复时使用相同命令和 `--limit`。已完成题目跳过模型调用；某题暂停时立即停止启动后续题。恢复前会检查选题、输入指纹和隔离配置，避免悄悄换题。默认后端为 Pi / Shusheng `Agents-A1`，可通过 `--config` 换配置；必须保留 protected 模式。预算配置按单题生效。

## 评分

预测格式是一个最终答案映射，不应在 answer 字符串里夹带推导：

```json
{"answer":{"math/test/00000":"\\frac{1}{2}"}}
```

也接受最终 `\boxed{...}` 包裹。独立评分示例：

```bash
python3 dataset/math/evaluate.py runs/math-10/predictions.json --input-dir runs/math-10/input
```

`--input-dir` 决定固定分母，包括缺失预测；省略时按完整 5,000 题测试集评分。输出包括准确率、缺失/无效答案数，以及学科、难度分组指标。默认不输出参考答案。

评分器提取参考解答的最后一个 `\boxed{...}` / `\fbox{...}`，调用原作者 `math_equivalence.py` 的归一化字符串比较。代码固定于官方版本 `985bdc1696e88e8643f081a0ff4719da39f2ae2a`，保存在 `vendor/`。**这不是通用符号代数判等**；例如并非所有等价分数或代数变形都会自动判为相同。指标口径固定，不在测评中调用额外模型裁判。

图形题保留原始题面中的 Asymptote 代码，没有自动渲染图像。

## 部署验证范围

已检查完整测试集 5,000 个参考最终答案可提取，并做了公开输入隔离、逐题初始化、聚合、暂停恢复和评分边界的离线测试。部署阶段没有调用模型答题，也没有生成可被误认为真实成绩的 MATH benchmark 分数。
