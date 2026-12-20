# statistical-analysis Skill

面向科研数据的描述统计、独立/配对/多组比较、相关与分类关联、效应量、95% 置信区间及结果解读。
v4 采用 **显式分析计划 → 一次执行全部计划项 → 独立计划覆盖校验**，由 Agent 负责语义判断，Python 负责确定性计算。

## 适用边界

适用于 CSV/TSV/SQLite 中的数值与分类科研数据，包括缺失、异常、重复候选、文本数值、混合单位和多表输入。
不用于单纯绘图、实验设计、样本量估算或论文写作。数据源、研究设计或单位不明确时，不根据列名补造答案。

## 文件结构

```text
SKILL.md
scripts/
  analyze_case.py       # 计划驱动的端到端运行器与证据包
  statskit.py           # 描述、检验、效应量、区间与多重比较
  resultcheck.py        # 独立的契约、数值、计划覆盖和产物校验
  selftest.py           # 数值与边界回归
references/datasets.md  # 结构字典提示，不含案例答案
templates/
  analysis_plan.json    # 显式分析计划模板
  result_template.json  # 完整输出结构模板
requirements.txt
README.md
SUBMISSION.md
GITHUB_URL.txt
```

## 安装

Python 3.10+，依赖 NumPy、SciPy 和 Matplotlib：

```bash
python -m pip install -r requirements.txt
```

脚本按自身目录解析模块，不依赖作者机器路径或当前工作目录。SQLite 以只读 URI 打开，查询仅接受 SELECT/WITH。

## 快速开始

读取 `/input/case.json`、`/input/task.md` 和其中的 `output_contract`，复制并填写计划：

```bash
cp templates/analysis_plan.json /app/work/analysis_plan.json
```

独立组多结局示例：

```json
{
  "data": {"path": "/input/measurements.csv"},
  "columns": {"units": {"response_1": "mg", "response_2": "score"}},
  "bootstrap": 200,
  "analyses": [
    {"id": "all_outcomes", "design": "independent", "group": "treatment",
     "outcomes": ["response_1", "response_2"], "adjust": "holm"}
  ]
}
```

`paired` 使用 `x/y`；`correlation` 和 `categorical` 可用 `pairs`；`descriptive` 使用 `columns`。完整语法和单位换算见 `SKILL.md`。
一个计划可包含多种设计，并展开为多个稳定分析 ID。

运行全部计划：

```bash
python scripts/analyze_case.py \
  --case /input/case.json \
  --plan /app/work/analysis_plan.json \
  --task /input/task.md \
  --output /app/output
```

独立验收：

```bash
python scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
```

以下仅为**未执行计算的接口示例**，不是正式案例结果；完整字段见 `templates/result_template.json`：

```json
{
  "case_id": "EXAMPLE-ONLY",
  "status": "partial",
  "summary": {
    "main_result": "示意：等待实际数据计算",
    "n_analyses_planned": 2,
    "n_analyses_completed": 0,
    "n_analyses_failed": 0
  },
  "plan_coverage": {
    "planned_ids": ["all_outcomes:response_1", "all_outcomes:response_2"],
    "completed_ids": [],
    "pending_ids": ["all_outcomes:response_1", "all_outcomes:response_2"]
  },
  "uncertainty": ["仅为接口示例，未执行统计计算"]
}
```

## 输出

- `result.json`：原始契约字段、描述/推断/效应/CI、全部 `analyses`、逐项解释、限制和 `plan_coverage`；
- 每项分析一张 PNG，以及 `tables/descriptive.csv`、`inference.csv`、`posthoc.csv`；
- `report.md`、`cleaned.csv`、`cleaning_rules.json`；
- 原始数据、case/task、计划和实际代码快照；
- 数据/计划/代码 SHA-256、依赖版本、随机种子、参数化命令和运行日志。

缺失、异常、未知单位、重复或畸形行是被披露的数据质量事实，不自动导致 `partial`。计划项、数值、必需产物或契约实际失败时才降级。

## 数值方法

- Student/Welch t、Mann–Whitney、paired t、Wilcoxon、ANOVA/Welch ANOVA、Kruskal–Wallis；
- Pearson/Spearman 联合完整对；2×2 卡方/Yates 或 Fisher，稀疏 RxC 表固定种子 Monte Carlo 置换；
- Tukey–Kramer、Welch/Dunn 事后比较及 Holm 校正；多相关默认 Holm，其他多项计划可声明 Holm 族；
- Cohen d/Hedges g、配对 dz、rank-biserial r、η²/ω²/η²(H)、相关系数、Cramér’s V 及方法明确的 95% CI；
- 原始整行去重，并为每项推断保存同 bootstrap、同族校正的保留重复敏感性结果。

Cramér’s V 的非中心卡方区间为渐近近似并限制到 $[0,1]$；零卡方时给出保守区间。Fisher 的无穷优势比安全记录为 null，不伪造有限值。

## 维护

```bash
python scripts/selftest.py
```

修改公式须增加独立参考值或数值性质测试；修改输出结构须同步运行器、模板和校验器。公开仓库地址见 `GITHUB_URL.txt`。
本地测试用于发现实现错误，不构成隐藏 Benchmark 分数承诺。
