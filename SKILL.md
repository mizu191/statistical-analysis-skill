---
name: statistical-analysis
description: >-
  对科研数据执行规范、可复核的统计分析与结果解读，产出完整 result.json。当任务要求
  （1）描述统计、（2）组间/配对比较或推断统计（t 检验/方差分析/非参数检验）、
  （3）效应量与置信区间、（4）结果解释，或（5）数据清洗（缺失值、异常值、重复记录、
  数据库字段/单位核对）时使用。核心：先读数据字典；缺失值不当 0、不静默删除；异常值
  与重复记录先报告再处理；先做正态性/方差齐性再选方法；p 值必须同时给出效应量、自由度
  与 95% 置信区间；区分统计显著与实际意义；保留代码、版本、种子、数据哈希与日志。
  不用于实验方案设计、样本量估算、论文正文写作。
---

# 统计分析与结果解读（Statistical Analysis & Result Interpretation）

把「科研数据分析」做成一条可复核的最小流程：从带缺失值、异常值、重复记录和字段
语义不清的数据，走到能写进报告、可被第三方复算的结论。**每条规则以"第三方能重算
并核对"为目标。**

## 0. 必做清单（先读这段，再动手；每一条都不可省）

对每个案例，产出**一份完整的 `result.json`**（路径 `/app/output/result.json`，以环境
为准）。这是唯一必须交付物，其余（图表、代码、日志）都是支撑证据。

**执行顺序（尽量少的代码执行次数）：**
0. （可选，约 1 次）运行 `python scripts/selftest.py` 确认 numpy/scipy 环境与统计
   函数可用；失败则如实记录环境问题。
1. 读 `/input/case.json` + `task.md`：提取 `case_id`、**任务要求**、数据字典（字段
   语义/单位/类型）、输出契约 `output_contract`（若有）。
2. 读数据文件/SQLite：核对字段类型与单位。
3. **用一个 Python 脚本完成**：加载 → 数据质量检查 → 描述统计 → 假设检验 → 推断 →
   效应量 + 置信区间 → 生成 result.json 的全部数值字段。
4. 用自然语言写 `interpretation`（区分统计显著与实际意义）与 `uncertainty`。
5. 写完整 result.json；**先保证字段齐全，再补图表/额外解释。**

**result.json 必含字段（缺一项即不完整）：**
`case_id`、`status`、`summary`、`data_quality`（缺失/异常/重复）、`descriptive`、
`assumptions`（正态性/方差齐性）、`inference`（方法/统计量/df/p）、`effect_size`
（名称/值/CI/方向）、`confidence_intervals`、`interpretation`、`sources`、
`uncertainty`、`change_records`、`reproducibility`。

**预算策略**：模型请求与时间有硬上限。用"一个脚本算完"减少请求次数；若预算将尽，
先写出已完成的 result.json（`status=partial` 并写明缺什么），绝不空手结束。

## 1. 铁律（任何情况下不得违反）

1. **先读数据字典与字段语义**再计算；单位（μg/mg、MPa/kPa）不明时显式标注"单位
   未确认"，绝不默认。
2. **缺失值绝不当作 0**、绝不静默整行删除：先报每个字段的缺失数/比例，再选策略
   （列表删除/成对删除/有依据插补），并记录"删了多少、为什么"。
3. **异常值先识别、先报告，再决定**（Tukey 1.5×IQR 或 |z|>3）；不得静默剔除；若
   剔除，必须给出剔除前/后两组结果。
4. **重复记录先去重、先报数**（整行完全匹配才算重复）；报告去重前后 n，不虚增样本量。
5. **先做正态性/方差齐性，再选推断方法**，检验结果必须写入报告。
6. **p 值永远与效应量、自由度、95% 置信区间同时报告**；只报 p = 不完整。
7. **多重比较必须校正**（Tukey HSD / Holm / Bonferroni），不得反复换方法凑显著。
8. **区分统计显著与实际意义**：用"证据支持/不一致"，不用"证明"。
9. **可复现**：完整代码 + 依赖版本 + 随机种子 + 数据 sha256 + 清洗规则表 + 日志。
10. **诚实报告**：`completed/partial/failed` 三态；缺失、异常、失败、无法解释、
    需人工确认的环节逐条列出，不掩盖、不编造数据或分数。

## 2. 运行时执行契约（测评环境）

- **输入**：`/input/case.json` + `task.md`（及题面材料）。**读实际文件内容**，不依据
  文件名/目录名/领域标签臆测数据。
- **工作目录**：中间产物放 `/app/work`（或环境给定目录）。
- **输出**：最终结果与可编辑产物放 `/app/output`；`result.json` 必须含 `case_id` 与
  output_contract 全部字段。
- **预算**：题面约 64 次请求 / 900 秒 / 每响应 16384 tokens；尽早保存部分结果、增量完善。
- **对比由平台负责**：三案例由平台以相同输入分别交给基础 Agent 与加载本 Skill 的
  Agent；参赛者不提供隐藏测试、白板或预制答案。

## 3. 标准工作流（每步带完成标准，全部落证据）

### 3.0 读任务与数据字典
- 读取 `/input/case.json` 与 `task.md`；先看任务要求、数据字典、输出契约。
- 记录 `case_id`、数据来源版本、原始文件路径/表名与大小。
- **完成标准**：已明确"要回答什么统计问题"、"字段语义/单位/类型"、"结果要写到哪"。

### 3.1 加载数据（CSV / SQLite / 其他）
- CSV：显式指定分隔符、编码、表头；勿把数值列读成字符串、勿让缺失混成空串。
- SQLite：显式列名查询，区分 `COUNT(*)` 与 `COUNT(列)`（后者忽略 NULL）；注意 TEXT
  与 NUMERIC 类型混用，必要时 `CAST`；导出前确认单位列含义。
  **空串 `''` 不是 NULL**：缺失值常被存成 `''`、`'NA'`、`'null'`、`'NaN'` 等字符串，
  会被 `COUNT(列)` 计入。须显式排除：`WHERE col<>'' AND col IS NOT NULL`（或按字典
  约定的缺失哨兵值），并报告"空串/哨兵值作为缺失"的规则，不能只依赖 COUNT 忽略 NULL。
- 加载后立即核对每列 dtype、唯一值数、示例值、单位；把 "1,234"、"12.5mg" 等清洗为
  数值并记录规则。保留原始快照（哈希）。
- **完成标准**：每列类型/单位已确认，清洗规则已记录，原始数据哈希已保存。

### 3.2 数据质量（缺失 / 异常 / 重复）
- **缺失**：逐字段报 n_missing 与百分比；处理策略与理由写入 `data_quality` 与
  `change_records`。
- **异常**：连续变量用 Tukey 1.5×IQR（或 |z|>3）识别；报数量、值、规则与处置。
- **重复**：整行完全匹配去重；报去重前 n、重复行数、去重后 n。
- **完成标准**：三类问题各有"规则 + 数量 + 处置"，无静默修改。

### 3.3 描述统计
- 连续变量：n、均值、中位数、样本标准差（ddof=1）、min/max、Q1/Q3、IQR、偏度、峰度。
- 分类变量：各类别频数与占比。每个数字带单位与有效数字，口径写清。
- **完成标准**：`descriptive` 含上述字段且带单位；分布形态有直方图+箱线图（§3.9）。

### 3.4 统计假设（决定方法，必须做）
- **正态性**：n≤5000 用 Shapiro-Wilk（n 很小时也要给 skew/kurtosis 与 QQ 图辅助判断）；
  n>5000 用 Anderson-Darling / D'Agostino。p<0.05 判非正态，但结合图形与样本量判断。
- **方差齐性**：默认 Levene（对非正态稳健）；明显正态时可用 Bartlett。p<0.05 判不齐；
  同时报告 **max/min 组标准差比值**：Levene 显著且比值明显 >2 时确认方差不齐，改用
  Welch；若比值接近 1 且各组样本量均衡（n≥30），可注明"ANOVA 对轻度异方差稳健"但
  仍以 Levene 结论为主。
- **完成标准**：`assumptions` 含方法、统计量、p、方差比与判定结论，作为方法选择依据。

### 3.5 选推断方法（决策表）
| 设计 | 条件（已检验） | 方法 | 效应量 |
|---|---|---|---|
| 两独立组 | 正态+方差齐 | Student's t（pooled） | Cohen's d / Hedges g |
| 两独立组 | 正态+方差不齐 | Welch's t | Cohen's d / Hedges g |
| 两独立组 | 非正态 | Mann-Whitney U | rank-biserial r |
| 两配对组 | 差值正态 | paired t | Cohen's dz |
| 两配对组 | 差值非正态 | Wilcoxon signed-rank | rank-biserial r |
| ≥3 独立组 | 正态+方差齐 | one-way ANOVA + Tukey HSD | η² / ω² |
| ≥3 独立组 | 正态+方差不齐 | Welch ANOVA + Welch-t(Holm) | η² / ω² |
| ≥3 独立组 | 非正态 | Kruskal-Wallis H + Dunn(Holm) | ε²（或 η²(H)） |
| 两连续变量 | 双变量正态 | Pearson r | r |
| 两连续变量 | 非正态 | Spearman ρ | ρ |
| 两分类变量 | 计数表 | χ² / Fisher | Cramér's V / φ |

- 报告统计量、**df**、精确 p（如 p=0.0008，不只写 p<0.05）；双侧为默认，单侧须预先
  指定并说明。**绝不**把三组塞进两样本 t 检验、**绝不**在非正态小样本硬套参数法。
- **完成标准**：`inference` 含方法、统计量、df、p，且方法选择与 §3.4 判定一致。

### 3.6 效应量（标方向与置信区间）
- Cohen's d=(m1-m2)/pooled_sd；Hedges g=d×(1-3/(4·df-1))。阈值 |d|=0.2/0.5/0.8。
- η²=SS_between/SS_total；ω²=(SS_between-(k-1)·MS_within)/(SS_total+MS_within)（优先
  报 ω²）。阈值 0.01/0.06/0.14。rank-biserial r=1-2U/(n1n2)。
- 每个效应量给 95% CI 与方向。**完成标准**：`effect_size` 含名称/值/CI/方向/量级解读。

### 3.7 置信区间
- 均值/均值差/效应量给 95% CI（t 分布，报 df）。含义是"总体参数的可信范围"，非个体
  取值范围。CI 跨 0 时写"不能排除无差异"，不写"无差异"。
- **完成标准**：`confidence_intervals` 与检验结论、样本量、不确定性水平一致。

### 3.8 结果解释
- 句式：**效应方向 + 效应大小(含 CI) + 证据强度(p、df) + 适用条件 + 剩余不确定性**。
- 明确区分统计显著与实际意义；列出假设与不适用条件、需人工确认的环节。
- **完成标准**：`interpretation` 含上述要素，且与数字一致。

### 3.9 图表选择
- 单连续变量：直方图+箱线图；两组/多组：箱线图/小提琴图+均值±95%CI；两连续：散点图；
  分类：条形图。所有图标单位与 n，且从同一份清洗后数据生成。
- **交付格式**：图保存为 PNG/PDF 到 `/app/output`（渲染预览），并保留生成代码
  （可编辑源码），供复核。

### 3.10 可复现性
- 完整代码 + 依赖版本（numpy/scipy 等）+ 随机种子 + 数据 sha256（原始/清洗后）+
  清洗规则表 + 运行日志（报错警告如实保留）。

### 3.11 写 result.json
- 先写骨架再填充；`status` 取 `completed/partial/failed`；`partial` 写明缺什么、为什么。
- **完成标准**：§0 列出的全部字段齐全，数字与代码/图表一致。

## 4. 关键数值与口径备忘

- 样本标准差 ddof=1；普查/总体描述时才用 ddof=0 并说明。
- α=0.05 默认，报精确 p；p 极小时写 p<1e-3。
- 有效数字：均值/标准差 2–3 位，p 3 位，效应量 2–3 位小数。
- Cohen's d 近似 SE=sqrt((n1+n2)/(n1·n2)+d²/(2·(n1+n2-2)))；95% CI=d±1.96·SE
  （Hedges & Olkin；更精确用非中心 t）。

## 5. 常见失败与处置

| 情形 | 处置 |
|---|---|
| 字段单位不明 | 标注"单位未确认"，按任务字典核实；无法核实写入 uncertainty，不硬算 |
| 样本量不足（n<3 或组内 n<2） | 不做推断，报"样本量不足"，只给描述统计 |
| 组内方差为零 | 方差齐性无法进行，报原因，转描述/非参数 |
| 缺失比例过高（>20%） | 不直接列表删除，报缺失机制，说明无法可靠推断 |
| 假设不成立 | 改用稳健/非参数方法并说明 |
| 数据库连接/查询失败 | 如实记录错误，status=partial/failed，不编造查询结果 |
| 重复/异常影响结论 | 双报"处理前/后"，说明稳健性 |
| 图与数字不一致 | 重新核对，图必须从同一份清洗后数据生成 |

## 6. 完整示例（两独立组，示意数值，非正式案例结果）

任务：比较 A/B 两组的某指标（单位 mg/dL）。A 组含 1 缺失与 1 重复，B 组含 1 异常。

处理后：去重 1 行、缺失列表删除 1 行、异常值保留（说明原因）。示意 result.json：

```json
{
  "case_id": "EXAMPLE-01",
  "status": "completed",
  "summary": {"main_result": "A 组均值高于 B 组，差异有统计学意义", "interpretation": "…"},
  "data_quality": {
    "missing": {"x": {"n_missing": 1, "pct": 4.2, "handling": "listwise 删除并记录"}},
    "outliers": {"x": {"rule": "1.5*IQR", "n_outliers": 1, "values": [99.0], "decision": "保留并说明"}},
    "duplicates": {"n_duplicate_rows": 1, "n_before": 25, "n_after": 24}
  },
  "descriptive": {
    "x": {"unit": "mg/dL", "group": "A", "n": 23, "mean": 30.2, "median": 29.8,
          "sd": 4.1, "q1": 27.4, "q3": 32.9, "iqr": 5.5, "min": 22.0, "max": 39.0}
  },
  "assumptions": {
    "normality": {"method": "Shapiro-Wilk", "W": 0.981, "p": 0.61, "normal_at_0.05": true},
    "variance_homogeneity": {"method": "Levene", "statistic": 1.05, "p": 0.31, "homogeneous_at_0.05": true}
  },
  "inference": {"design": "two independent groups", "method": "Student's t-test (equal variances)",
                "statistic": 2.86, "df": 46, "p": 0.0063},
  "effect_size": {"name": "Cohen's d", "value": 0.82, "ci95": [0.23, 1.41],
                  "direction": "A > B", "interpretation": "large"},
  "confidence_intervals": {"mean_difference": [1.9, 10.5],
                           "note": "总体均值差的可信范围，非个体取值范围"},
  "interpretation": "A 组均值比 B 组高 6.2 mg/dL（95% CI [1.9,10.5]），d=0.82 属大效应，t(46)=2.86, p=0.0063。在正态性与方差齐性满足的前提下，证据支持两组均值存在差异；实际意义需结合领域阈值判断。",
  "sources": ["/input/case.json", "data.csv"],
  "uncertainty": ["B 组 99.0 为异常值但无证据表明录入错误，已保留"],
  "change_records": [{"step": "去重", "reason": "整行完全匹配", "n_affected": 1},
                     {"step": "缺失处理", "reason": "listwise", "n_affected": 1}],
  "reproducibility": {"code": "scripts/statskit.py", "dependencies": {"numpy": "1.24+", "scipy": "1.10+"},
                      "random_seed": null, "data_sha256": {"raw": "…", "cleaned": "…"}}
}
```

> 以上数值均为**示意**，仅演示结构与口径；实际数值以正式案例数据计算为准。

## 7. 参考实现与自检

- `scripts/statskit.py`：规范实现（numpy+scipy），含描述/清洗/假设/两样本/多样本/
  效应量/区间/Tukey HSD 与 Holm 校正；可直接调用或作为核对基准。
- `scripts/selftest.py`：本地自检（验证 statskit 的关键数值与边界情形）。
- `references/datasets.md`：三案例数据字典与结构提示（**不含统计结论**，以运行时
  数据字典为最高依据）。
- `templates/result_template.json`：result.json 结构模板。
- `scripts/analyze_case.py` + `templates/analysis_plan.json`：**可选**批处理运行器（§7.1），
  用于多结局/多设计任务的一次性执行。
- `scripts/resultcheck.py`：**可选**独立校验器（§7.1），核对字段、数值与证据文件。

### 7.1 可选：多结局/多设计批处理运行器

当任务**明确要求多个结局或多种设计**（如"比较全部 13 个化学特征"、"相关+分组+描述
都要"）时，可把分析写成显式计划，一次执行并自动生成全部图表与校验，避免遗漏或
逐项手写脚本：

1. 复制 `templates/analysis_plan.json` 到 `/app/work/analysis_plan.json`，按任务填写
   `data.path`（或 SQLite `table`/`query`）、`columns.units`、缺失哨兵，以及
   `analyses` 中每个 `independent`（group+outcomes）/`paired`/`correlation`/
   `categorical`/`descriptive` 项；多重比较族可加 `"adjust": "holm"`。
2. 运行：

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json \
  --plan /app/work/analysis_plan.json \
  --task /input/task.md \
  --output /app/output
```

3. 独立校验：

```bash
python /skills/weekly-skill/scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
```

运行器按计划 ID 逐项计算并保存检查点，输出 result.json、每项分析图、
descriptive/inference/posthoc CSV、report.md、清洗表、原始/输入/计划/代码快照与哈希。
单一明确比较仍推荐 §3 的手写脚本路径（步骤最少）；两条路径使用同一数值内核，
铁律与完成标准完全一致。

**自查清单（提交前逐项核对）**：①result.json 全字段；②p 旁有效应量+df+CI；③方法
与假设检验判定一致；④异常/缺失/重复有"规则+数量+处置"；⑤代码可复跑、版本/种子/
哈希齐全；⑥图与数字一致；⑦未含凭证或二进制。
