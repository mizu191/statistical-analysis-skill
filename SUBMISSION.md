# 统计分析与结果解读 —— v4 提交说明

## 好任务

科研统计交付需要同时回答研究语义、数值证据和可复现性：分析哪些结局、观测是否独立或配对、字段单位是否相容、缺失与重复如何改变样本量、检验假设是否成立，以及效应大小和不确定区间是否支持实际解释。只给单个 p 值或一张主图，无法核验这些环节。

本作品面向 CSV/TSV/SQLite 的常见科研观测数据，将描述统计、组间/配对/相关/分类关联、效应量、95% CI、多重比较和结果解释组织为可执行、可审计的闭环。它不覆盖所有统计模型，不用于实验设计、样本量估算或论文写作。

## 好作品

### 计划—计算—审计架构

Agent 先读 `/input/case.json`、`task.md` 和 `output_contract`，再编写 `/app/work/analysis_plan.json`。计划显式列出所有结局、配对、相关和分类关联，运行器不按列名选择唯一结局，也不以数据质量警告代替任务完成判断。

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json --plan /app/work/analysis_plan.json \
  --task /input/task.md --output /app/output

python /skills/weekly-skill/scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
```

一个 `independent` 规格可展开多个结局；`paired`、`correlation`、`categorical` 和 `descriptive` 可共存。每项使用稳定 ID，异常项不会阻断其他计划项，检查点在每项计算后写入。

### 数值与证据

- 联合完整配对/相关/分类记录；配对差值正态性路由；Student/Welch、秩检验、ANOVA/Welch ANOVA/Kruskal–Wallis。
- Tukey–Kramer 使用学生化范围分布，Dunn/Welch 事后比较使用 Holm；多相关默认 Holm，其他多项计划可显式声明检验族。
- Cohen d/Hedges g、配对 dz、rank-biserial r、η²/ω²/η²(H)、相关系数和 Cramér’s V 均带方法明确的区间。
- 稀疏 2×2 表使用 Fisher，稀疏 RxC 表使用固定种子 Monte Carlo 置换；Cramér’s V 使用非中心卡方反演或有依据的保守边界。
- 缺失哨兵、混合单位显式换算、畸形行隔离、原始整行判重；每项推断保存相同 bootstrap 与族校正的重复敏感性结果。
- 每项分析均有 PNG，并输出全局/分组描述、推断、事后比较 CSV，及 `report.md`、原始/输入/计划/代码快照、哈希、版本、种子和日志。

独立校验器不只检查字段是否存在，还核对 p/df/效应 CI、计划与实际变量映射、completed/failed/pending 互斥覆盖、计划/数据/代码哈希、表格和每项图形。自定义契约字段不能覆盖状态或分析结果。

### 完成语义

`completed` 表示所有计划分析、敏感性计算和必需交付均已完成。缺失、异常、未知单位或重复披露不自动导致 `partial`；敏感性下显著性反转是需同时报告的研究发现，也不是缺失交付。实际计划项失败、数值/CI 无效、必需图表缺失、敏感性无法执行或契约未解决时才降级，并写明原因。

## 好效果

最终冻结代码进行了三轮完整本地核验：

1. 数值与边界回归 **69/69**，计划工作流、故障注入、契约恢复、映射/覆盖/哈希篡改反例 **39/39**。
2. 上述工作流再次通过；真实数据 Iris **5/5**、Wine **14/14**、Concrete **9/9** 计划项均为 `completed`，严格校验无错误或警告。
3. 两套回归再次全绿；三个真实结果重复运行 SHA-256 均一致，独立严格校验再次通过。

Concrete 的 `corr_ash` 在去重与保留重复时发生显著性反转，结果被完整披露且交付保持完成状态，验证了“证据敏感”与“工作未完成”的区分。提交包只含通用代码、合成测试和结构模板，不含上述真实案例输出或预制数值答案。

公开仓库：<https://github.com/mizu191/statistical-analysis-skill>。本地验证用于发现实现错误，不构成隐藏 Benchmark 分数承诺。
