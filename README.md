# statistical-analysis Skill

面向科研数据的描述统计、独立/配对/多组比较、相关分析、效应量与置信区间，以及结果解释。
它将数据质量、方法选择、数值计算和复现证据整合为一个可运行工作流，而不是只给 Agent 一段
统计建议。

## 适用边界

适用于 CSV/TSV/SQLite 中的数值与分类科研数据，尤其是含缺失、异常、重复候选、文本数值或
单位后缀的记录。任务需要回答“差异或关联是否存在、大小多少、结论有多确定”时使用。

不用于单纯绘图、只做算术汇总、实验设计、样本量/功效估算或论文正文写作。字段语义、目标表或
单位不能唯一确定时，运行器停止猜测或保留 `partial`，不以文件名和领域标签补造结论。

## 文件结构

```text
SKILL.md
scripts/
  analyze_case.py       # 端到端运行器：输入核验、清洗、分析、检查点、图表与证据包
  statskit.py           # 数值实现：假设、检验、效应量、区间与多重比较
  resultcheck.py        # 独立 JSON/契约/数值/哈希校验
  selftest.py           # 确定性数值与边界回归
references/
  datasets.md           # 结构字典提示，不含预制统计答案
templates/
  result_template.json  # 可解析的输出模板
requirements.txt
README.md
SUBMISSION.md
GITHUB_URL.txt
```

## 安装与依赖

Python 3.10+；数值计算依赖 NumPy、SciPy，图形依赖 Matplotlib。运行环境已提供这些包时无需安装；
否则在隔离环境中执行：

```bash
python -m pip install -r requirements.txt
```

脚本从所在 Skill 目录解析 `statskit.py`，不依赖作者机器路径或当前工作目录。SQLite 以只读 URI
打开，查询仅接受 SELECT/WITH。

## 最小调用示例

输入目录包含 `case.json`、`task.md` 和数据文件。`case.json` 至少提供 `case_id`，最好明确
`data_path`、`group_by`、`outcome`、单位和 `output_contract`。例如，一项比较处理组结局的任务
可这样调用（字段名为接口示例，不对应正式案例）：

```bash
python scripts/analyze_case.py \
  --case /input/case.json \
  --data /input/measurements.csv \
  --group-by treatment --outcome response \
  --output /app/output
```

配对设计使用 `--x baseline --y followup --paired`；SQLite 多表使用 `--table observations`
或只读 `--query 'SELECT group_id, response FROM observations'`。未指定参数时运行器可以识别简单
单文件/单表输入，但回退结局会阻止自动标记 `completed`，需 Agent 根据任务确认。

示意输出结构如下；null 表示必须由实际运行填充，不是统计答案：

```json
{
  "case_id": "EXAMPLE-01",
  "status": "partial",
  "summary": {"main_result": "由实际数据生成", "n_analyses": 0},
  "inference": {"method": null, "statistic": null, "df": null, "p": null},
  "effect_size": {"name": null, "value": null, "ci95": null},
  "uncertainty": ["模板尚未用实际任务数据填充"]
}
```

实际输出还包括 `input`、`data_quality`、`descriptive`、`assumptions`、`confidence_intervals`、
`interpretation`、`analyses`、`sources`、`change_records`、`reproducibility` 和
`completion_blockers`。完整字段见 `templates/result_template.json`。

## 运行产物

`/app/output` 中保留：

- `result.json` 与逐项分析检查点；
- `cleaned.csv`、`cleaning_rules.json` 和原始数据快照；
- `primary_analysis.png`（有适用主分析且图形库可用）；
- `code/` 中实际执行代码、`run_log.json`、case/task 输入快照；
- 原始/清洗数据与代码 SHA-256、依赖版本、参数化命令和随机种子。

每项分析后即写入诚实 `partial`；后置绘图失败不会清空数值结果。`completed` 仅在所有目标分析、
效应区间、必需证据和输出契约均完整，且无格式、转换、高缺失等阻断项时使用。

## 方法概要

- 描述统计：n、均值、中位数、样本标准差、分位数、IQR、偏度、峰度与均值 CI；分类频数和占比。
- 方法选择：Shapiro-Wilk/大样本替代检验、Levene；Student/Welch/Mann–Whitney、paired t/
  Wilcoxon、ANOVA/Welch ANOVA/Kruskal–Wallis、Pearson/Spearman。
- 事后比较：Tukey–Kramer 同时区间，或 Welch-t/Dunn 加 Holm/Bonferroni；跨预测变量相关使用
  Holm 族校正。事后比较同时保留效应量与区间。
- 效应与区间：Cohen d/Hedges g、配对 dz、rank-biserial r、η²/ω²/η²(H)，近似、非中心 F 或
  确定性 bootstrap 区间均标明口径。
- 异常与重复：不静默删除；重复候选出现时保留去重前后敏感性结果。

详细规则和限制见 `SKILL.md`。

## 校验与维护

```bash
python scripts/selftest.py
python scripts/resultcheck.py /app/output/result.json --case /input/case.json --strict
```

本地验证分为数值/边界回归、端到端故障注入、独立反例与数值性质扫描，共 138 项；同时用公开
Concrete/Iris/Wine 快照做真实数据冒烟测试，但提交包不含这些正式测试输出或预制答案。隐藏案例
与评分由平台生成，本地通过不代表预先声称 Benchmark 分数。

维护与问题报告请使用公开仓库 Issues；修改统计公式时须增加独立参考值或数值性质测试，修改
输出结构时须同步模板、运行器与校验器。仓库地址见 `GITHUB_URL.txt`。
