---
name: statistical-analysis
description: >-
  对科研数据执行规范、可复核的统计分析与结果解读，产出完整 result.json 与证据包。当任务要求
  描述统计、独立/配对/多组比较、相关分析、分类关联、t 检验/方差分析/非参数检验、效应量与
  置信区间、结果解释，或缺失值/异常值/重复记录/数据库字段与单位核对时使用。先读实际任务、
  数据字典和输出契约，再编写显式分析计划；所有计划项一次计算并逐项核验。缺失值不当 0、不静默
  删除；异常值与重复记录先报告再处理；p 值同时给出效应量、自由度与 95% 置信区间；保留代码、
  版本、种子、哈希、图表和日志。不用于单纯绘图、实验设计、样本量估算或论文正文写作。
---

# 统计分析与结果解读

核心分工：**Agent 判断研究语义并编写计划；Python 只做确定性计算；独立校验器按计划验收。**
不得根据列名猜测唯一结局，不得只完成最方便的一项分析，也不得把数据质量警告自动等同于失败。

## 0. 必做清单

开始前逐项确认，并在交付前重新销号：

- [ ] 已读 `/input/case.json`、`/input/task.md`，递归检查数据源、表名、字段类型、单位、缺失哨兵和 `output_contract`。
- [ ] `/app/work/analysis_plan.json` 明确列出题目要求的全部结局、配对、相关或分类关联；没有无关的“全数值列遍历”。
- [ ] 分组、配对、单位换算和多重检验族与研究设计一致。
- [ ] 每个计划项均有描述统计、方法/统计量/df/p（纯描述项除外）、效应量及有效 95% CI。
- [ ] 多组总体检验后有校正事后比较；多个相关默认 Holm 校正，其他多项分析可显式 `adjust: "holm"`。
- [ ] 已报告缺失、IQR 异常值、重复、畸形行、转换失败、单位和限制；没有把缺失写成 0。
- [ ] `result.json` 保留契约原字段，且 `plan_coverage` 中无未解释的 pending/failed。
- [ ] 每项分析有对应 PNG；`tables/`、`report.md`、清洗表、原始/输入/计划快照、代码、哈希和日志齐全。
- [ ] 独立校验通过，最终回答概括实际结果与限制，不只复述操作过程。

## 1. 读取输入并建立计划

复制模板后按实际任务修改：

```bash
cp /skills/weekly-skill/templates/analysis_plan.json /app/work/analysis_plan.json
```

最小独立多结局计划：

```json
{
  "version": 1,
  "data": {"path": "/input/measurements.csv"},
  "columns": {
    "units": {"response_1": "mg", "response_2": "score"},
    "missing_sentinels": {"response_1": [-999]},
    "unit_conversions": {},
    "numeric": [],
    "categorical": []
  },
  "cleaning": {"deduplicate": true},
  "bootstrap": 200,
  "analyses": [
    {"id": "treatment_all_outcomes", "design": "independent", "group": "treatment",
     "outcomes": ["response_1", "response_2"], "adjust": "holm"}
  ],
  "report_fields": {}
}
```

`id` 是稳定且唯一的计划标识。一个 `independent` 规格会展开为每个结局一项；不得在后续步骤遗漏展开项。
可选 `levels` 指定顺序和子集；数值水平按数值规范化匹配，重复水平、无观测水平会报错。其他水平会被排除并计数。

### 其他设计

配对设计（联合完整观测；差值正态性决定是否使用配对 t 或 Wilcoxon）：

```json
{"id": "pre_post", "design": "paired", "x": "baseline", "y": "followup"}
```

配对两侧单位必须一致。若两侧单位都未记录，只有在数据字典确认相容后才可添加 `"units_compatible": true`；不能仅凭列名假定可相减。

多个相关（同一规格内默认 Holm；不需要校正时写 `"adjust": "none"`）：

```json
{"id": "strength_predictors", "design": "correlation", "adjust": "holm", "pairs": [
  {"id": "corr_cement", "x": "cement", "y": "strength"},
  {"id": "corr_water", "x": "water", "y": "strength"}
]}
```

分类关联（联合完整；2×2 稀疏表用 Fisher，其他稀疏表用固定种子 Monte Carlo 置换）：

```json
{"id": "arm_response", "design": "categorical", "x": "arm", "y": "response_category"}
```

仅描述统计（不虚构 p 值或效应量）：

```json
{"id": "describe_all", "design": "descriptive", "columns": ["age", "biomarker", "site"]}
```

同一计划可组合上述全部规格。`bootstrap` 控制均值差、配对差等效应区间；稀疏分类表至少执行 2000 次置换。

### 数据与单位规则

- CSV/TSV：`data.path`，可选 `encoding`、`delimiter`、`no_header`。
- SQLite：单表可写 `table`；多表必须显式 `table` 或只读 `query`（SELECT/WITH）。查询必须消除重复列名。
- `columns.numeric` / `columns.categorical` 可覆盖自动类型推断；转换失败逐行记录，不强制填 0。
- `missing_sentinels` 支持按列声明；原始缺失、声明哨兵和 `NA/NaN/null` 等均保留缺失计数。
- 混合单位必须先换算，例如 `{"columns":{"unit_conversions":{"dose":{"target":"g","default_unit":"mg","factors":{"mg":0.001,"g":1.0}}}}}`。
- 未确认的单位保持空字符串并列入限制，不编造 `%`、mg、cm 等标签。
- `report_fields` 只用于契约中的额外自定义字段，例如 `project_note`；禁止覆盖 `status`、`summary`、`analyses` 等保留字段。

## 2. 一次执行全部计划

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json \
  --plan /app/work/analysis_plan.json \
  --task /input/task.md \
  --output /app/output
```

运行器按稳定 ID 逐项保存检查点；某一项失败不会阻止其他项计算。主要产物：

- `result.json`：契约字段、全局/分组描述、每项推断、效应/CI、事后比较、解释、限制和计划覆盖；
- `analysis_plan.json`、`input_snapshot/`、`raw_snapshot.*`、`cleaned.csv`、`cleaning_rules.json`；
- `figures/`：每项分析一张图，文件名含 ID 哈希，避免中文或标点 ID 冲突；
- `tables/descriptive.csv`、`inference.csv`、`posthoc.csv`；
- `code/`、`run_log.json`、`report.md`。

重复记录默认按**原始整行**去重。若存在重复，每项推断都保存保留重复的同口径敏感性结果，使用相同 bootstrap 次数和族校正；显著性反转是已完成分析的重要发现，必须同时报告两种样本口径，但不因此误判为交付不完整。敏感性无法执行才属于实际失败并降为 `partial`。

## 3. 方法与解释底线

- 两组独立：学生/Welch t 或 Mann–Whitney；多组：ANOVA/Welch ANOVA 或 Kruskal–Wallis。方差、正态性和样本量依据保留在结果中。
- 配对检验使用联合完整对；相关使用联合完整对；分类关联也按联合完整记录计数。
- 多组参数检验事后用 Tukey–Kramer；非参数用 Dunn–Holm。各对均保留统计量、适用 df、原始/校正 p、效应和 CI。
- 效应区间遵循各自方法标签：参数效应、稳健/秩效应、bootstrap、Fisher z 或非中心分布反演不能混称。
- Cramér’s V 为非负强度，方向由列联比例解释；Fisher 的无穷优势比以 null 安全记录，不写成有限数值。
- 统计显著不等于实际重要；非显著不等于证明无差异。每个计划项都要写实际结果、单位、n、效应和适用限制。

## 4. 独立校验与完成语义

```bash
python /skills/weekly-skill/scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
```

校验器检查标准/契约字段、严格 JSON、p/df/效应 CI、计划与实际变量映射、completed/failed/pending 分区、计划/数据/代码哈希、表格和每项图形。

`completed` 要求：计划项均完成，推断项 p/效应/CI 有效，契约和必需图/表/报告完整，敏感性可执行，且所有显著性反转均已披露。
缺失、异常、未知单位、畸形行和重复本身只是已披露的数据质量事实，不自动导致 `partial`；敏感性下结论不单一也是结果而非缺失交付。
只有实际分析、数值、必需交付或未解决契约失败才降级；`partial/failed` 必须说明原因，不得用占位 null 冒充完成。

## 5. 900 秒预算策略

先用一次计划执行覆盖所有题目要求，不要逐项反复启动解释性试验。预算优先级：输入/契约与计划 → 全部数值和检查点 → 图/表/代码/哈希 → 独立校验 → 解释。若接近上限，保留已完成结果和明确 pending，不删除较弱但仍真实的结果。自检：

```bash
python /skills/weekly-skill/scripts/selftest.py
```
