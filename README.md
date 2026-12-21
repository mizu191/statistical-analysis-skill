# statistical-analysis Skill

把科研统计分析做成一条可复核的最小流程：从带缺失值、异常值、重复记录和字段语义不清的
数据，走到能写进报告、可被第三方复算的结论。核心是**必做清单 + 方法选择决策表 +
11 步工作流 + 铁律**，配套规范数值实现 `scripts/statskit.py`、自检脚本，以及一个
**可选**的多结局/多设计批处理运行器。

## 适用边界

适用于 CSV/SQLite 中的数值与分类科研数据，尤其是含缺失、异常、重复候选、文本数值或
单位混用的记录。不用于实验设计、样本量估算、论文成稿或单纯绘图；字段语义、目标表或
单位无法确认时，显式标注"未确认"并写入 uncertainty，不硬算。

## 文件结构

```text
SKILL.md                     # 必做清单、铁律、工作流、决策表、预算策略
scripts/
  statskit.py                # 规范数值实现（numpy+scipy）
  selftest.py                # 数值与边界自检（69 项）
  analyze_case.py            # 可选：计划驱动的批处理运行器
  resultcheck.py             # 可选：独立字段/数值/证据校验
references/datasets.md       # 结构字典提示（不含统计结论）
templates/
  result_template.json       # result.json 结构模板
  analysis_plan.json         # 可选运行器的分析计划模板
requirements.txt
README.md
SUBMISSION.md
GITHUB_URL.txt
```

## 安装

Python 3.10+，依赖 NumPy、SciPy（运行器图形另需 Matplotlib）：

```bash
python -m pip install -r requirements.txt
```

脚本按自身目录解析模块，不依赖作者机器路径或当前工作目录。SQLite 以只读 URI 打开，
自定义查询仅接受 SELECT/WITH。

## 快速开始（推荐路径：一个脚本算完）

按 `SKILL.md` §0–§3：读 `/input/case.json` 与 `task.md` → 核对数据字典/单位/类型 →
在一个 Python 脚本中完成加载、数据质量检查、描述统计、假设检验、推断、效应量与
置信区间 → 写完整 `result.json`（14 个必含字段）。`statskit.py` 可直接调用：

```python
import sys; sys.path.insert(0, "/skills/weekly-skill/scripts")
import statskit as S
result = S.compare_two(group_a_values, group_b_values)   # 自动路由 t/Welch/Mann-Whitney
```

### 可选：多结局/多设计批处理

任务明确要求多个结局或多种设计时，复制 `templates/analysis_plan.json` 填写计划，然后：

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json --plan /app/work/analysis_plan.json \
  --task /input/task.md --output /app/output

python /skills/weekly-skill/scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
```

运行器按计划 ID 逐项计算并保存检查点，自动生成每项分析的图、descriptive/inference/
posthoc CSV、report.md、清洗表、原始/输入/计划/代码快照与哈希。

## 示意输出（接口示例，未执行计算）

以下 JSON 仅演示 `result.json` 的结构与口径，数值为占位示意，不是任何正式案例的结果：

```json
{
  "case_id": "EXAMPLE-ONLY",
  "status": "completed",
  "summary": {"main_result": "示意：A 组均值高于 B 组（占位）"},
  "inference": {"method": "Welch's t-test", "statistic": 2.86, "df": 46, "p": 0.0063},
  "effect_size": {"name": "Cohen's d", "value": 0.82, "ci95": [0.23, 1.41], "direction": "A > B"},
  "confidence_intervals": {"mean_difference": [1.9, 10.5]},
  "interpretation": "示意：效应方向 + 大小(CI) + 证据强度(p, df) + 适用条件",
  "uncertainty": ["示意字段，实际运行时填写"]
}
```

完整字段见 `templates/result_template.json`；含图表/代码/哈希的完整示意见 `SKILL.md` §6。

## 数值方法概要

- 描述统计：n、均值、中位数、样本标准差（ddof=1）、分位数、IQR、偏度、峰度、均值 CI；
- 假设检验：Shapiro-Wilk/大样本替代、Levene/Bartlett、配对差值正态性；
- 推断：Student/Welch t、Mann–Whitney、paired t、Wilcoxon、ANOVA/Welch ANOVA/
  Kruskal–Wallis、Pearson/Spearman、χ²/Yates/Fisher（稀疏 RxC 表用固定种子 Monte Carlo）；
- 事后与多重比较：Tukey–Kramer（学生化范围分布）、Dunn/Welch + Holm；多相关默认 Holm 族；
- 效应量与区间：Cohen d/Hedges g、配对 dz、rank-biserial r、η²/ω²/η²(H)、Cramér's V，
  区间方法（近似/非中心分布/bootstrap）逐项标明；
- 数据质量：缺失哨兵、IQR 异常值、原始整行判重与保留重复的敏感性双报。

## 自检与维护

```bash
python scripts/selftest.py     # 69 项数值与边界检查
```

修改公式须增加独立参考值或数值性质测试；修改输出结构须同步模板与校验器。
公开仓库地址见 `GITHUB_URL.txt`。本地测试用于发现实现错误，不构成隐藏评测分数承诺。
