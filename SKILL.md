---
name: statistical-analysis
description: >-
  对科研数据执行规范、可复核的统计分析与结果解读，产出完整 result.json 与证据包。当任务要求
  描述统计、独立/配对/多组比较、相关分析、t 检验/方差分析/非参数检验、效应量与置信区间、
  结果解释，或缺失值/异常值/重复记录/数据库字段与单位核对时使用。先读实际任务与数据字典；
  缺失值不当 0、不静默删除；异常值与重复记录先报告再处理；先检验假设再选方法；p 值同时给出
  效应量、相应自由度与 95% 置信区间；区分统计证据与实际意义；保留代码、版本、种子、哈希和日志。
  不用于单纯绘图、只做算术汇总、实验方案设计、样本量估算或论文正文写作。
---

# 统计分析与结果解读

目标是从实际输入生成可重算的统计证据，而不是按数据名称补写常见结论。所有数值来自运行时数据；
设计、单位、缺失规则和输出字段存在歧义时，明确保留限制或停止相关推断。

## 0. 必做清单与交付物

最终目录以 `/app/output` 为准，至少包含：

- `result.json`：完整结构化结果，含原始 `output_contract` 要求的全部字段；
- `cleaned.csv` 或等价清洗表，以及原始数据快照；
- `primary_analysis.png` 或适合设计的图表；无法作图时说明原因；
- 可执行代码、显式 SQL（如适用）、清洗规则、运行日志；
- 输入/代码/数据哈希、依赖版本、随机种子和警告记录。

`result.json` 必含：`case_id`、`status`、`summary`、`data_quality`（缺失/异常/重复）、
`descriptive`、`assumptions`、`inference`（方法/统计量/df/p）、`effect_size`（名称/值/CI/方向）、
`confidence_intervals`、`interpretation`、`sources`、`uncertainty`、`change_records`、
`reproducibility`。详细分析放入 `analyses`，不能用主结果掩盖次要分析失败。

预算约 64 次请求、900 秒、每响应 16384 tokens 时，优先完成数值结果和契约字段，再补图与解释。
每项分析后保存检查点；中断时保留 `partial`，说明已完成与未完成部分，绝不空手结束或编造补齐。

## 1. 首选执行入口

先读 `/input/case.json` 和 `task.md`，再运行：

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json --input-dir /input --output /app/output
```

任务或数据字典能确定设计时，显式给出参数，避免自动回退：

```bash
python /skills/weekly-skill/scripts/analyze_case.py \
  --case /input/case.json --data /input/measurements.csv \
  --group-by treatment --outcome response --output /app/output
```

SQLite 多表时必须增加 `--table 表名` 或只读 `--query 'SELECT ...'`；配对设计增加
`--x baseline --y followup --paired`。无表头 CSV 用 `--no-header`；已知编码/分隔符用
`--encoding`、`--delimiter` 固定。默认仅分析一个任务结局；多结局任务由 Agent 按题意分别指定，
不得用“遍历所有数值列”代替研究问题。

运行器会保存数值检查点、原始快照、清洗表、代码和日志，并进行缺失哨兵、混合单位、畸形行、
多数据源/多表、配对联合缺失及输出契约检查。它是计算草稿，不代替 Agent 核对任务语义。

完成后必须独立校验：

```bash
python /skills/weekly-skill/scripts/resultcheck.py \
  /app/output/result.json --case /input/case.json --strict
```

校验器报错时修正结果或如实降级；不得删除校验步骤来让输出看似通过。

## 2. 输入、字段与清洗规则

1. **任务与契约优先**：记录研究问题、目标变量、分组/配对关系、数据字典、单位和所需输出。
   `output_contract` 可为字段列表、`required`/`properties`、`fields` 映射；未生成字段保持 null
   并列入 `unresolved_output_contract_fields`，状态不得为 `completed`。
2. **来源不得猜测**：case 声明的文件不存在时停止；多源不能唯一确定时用 `--data`，不得按文件
   大小选。SQLite 不得默认选最大表；保存实际只读 SQL、表名和列名。
3. **类型与单位**：区分 TEXT 与 NUMERIC，解析千分位和数值后缀；单位不一致（如 mg/g）必须先按
   明确规则换算，否则停止该字段分析。配对列单位必须相容。单位未确认时明确标注，不默认推断。
4. **缺失**：逐字段报 n 和比例；识别 `NULL`、空串及字典声明的数值哨兵（如 -999），不得当 0。
   配对与相关分析使用联合完整观测；独立分组分别报各组原始 n、排除数和最终 n。缺失 >20% 时，
   列表删除不足以证明完成，需分析缺失机制、敏感性或保持 `partial`。
5. **畸形行**：字段数不符的原始记录隔离并保留源行号、原值和数量，不得截断或补 null 后继续当
   正常观测。全缺失观测仍计入缺失报告。
6. **异常值**：用 Tukey 1.5×IQR 或预先说明的规则报告值和行索引；标记不等于删除。剔除或 winsorize
   必须给出处理前后结果。
7. **重复记录**：整行相等只是重复候选，不必然是重复实验单位。核对 ID、时间戳和字典；运行器
   默认保留首次出现，同时在发现重复候选时输出保留候选的敏感性结果。解释前比较 n、方法、效应和 CI。

## 3. 描述统计与图形

- 连续变量：n、均值、中位数、样本标准差（ddof=1）、min/max、Q1/Q3、IQR、偏度、峰度及均值 CI；
- 分类变量：类别频数、非缺失占比和缺失数；所有数值注明单位与分母；
- 单变量用直方图/箱线图，分组比较用箱线图或散点叠加，相关用散点图，分类计数用条形图；
- 图标明变量、单位和 n，并从同一清洗数据生成。Pearson 选择前还需检查线性与异常点，边际正态
  不等于双变量正态。

## 4. 假设与方法选择

- n≤5000 用 Shapiro-Wilk，n>5000 用 Anderson-Darling 或 D'Agostino；结合偏度、峰度和图形判断。
- 方差齐性默认 Levene；同时报告 max/min 组标准差比。决策使用未舍入 p，序列化后再展示。
- 配对 t 检验检验的是**差值**正态性；独立/相关/配对分析分别使用其所需完整观测。

| 设计 | 已检验条件 | 方法与事后比较 | 效应量 |
|---|---|---|---|
| 两独立组 | 正态、方差齐 | Student t | Cohen d / Hedges g |
| 两独立组 | 正态、方差不齐 | Welch t | Cohen d / Hedges g |
| 两独立组 | 非正态 | Mann–Whitney U | 独立样本 rank-biserial r |
| 两配对组 | 差值正态 | paired t | Cohen dz |
| 两配对组 | 差值非正态 | Wilcoxon signed-rank | 配对 rank-biserial r |
| ≥3 独立组 | 正态、方差齐 | one-way ANOVA + Tukey–Kramer | η² / ω² |
| ≥3 独立组 | 正态、方差不齐 | Welch ANOVA + Welch-t(Holm) | η² / ω²，注明其经典口径 |
| ≥3 独立组 | 非正态 | Kruskal–Wallis + Dunn(Holm) | η²(H) / ε² |
| 两连续变量 | 线性且分布/异常点允许 | Pearson | r |
| 两连续变量 | 单调但非正态或异常点明显 | Spearman | ρ |

双侧为默认，单侧须预先指定。三组不得反复做未校正两样本 t 检验；跨预测变量相关也需声明检验族，
运行器使用 Holm 校正并同时保留原始 p。所有事后比较须报告效应量与区间，而不只报校正 p。

## 5. 效应量、区间与解释

- Cohen d 使用 pooled SD；Hedges g 做小样本校正。独立样本若 `U=MannWhitneyU(x,y)`，则
  `rank_biserial_r = 2U/(n_x*n_y) - 1`，正值表示 x 倾向大于 y；不得写成未定义 U 的反向公式。
- 配对 dz 为差值均值/差值标准差；Wilcoxon 的效应按非零差值秩计算，并报告有效非零对数。
- η²=SS_between/SS_total；ω²按相应均方校正。Kruskal–Wallis 的 η²(H) 不与参数 η²混称。
- Tukey 区间是学生化范围同时区间；Welch/Dunn 的事后 p 校正与效应量 CI 口径分别标注。
- Pearson 使用 Fisher-z；Spearman 的 Fisher-z 仅近似，小样本或大量 ties 时需说明并考虑专用/
  bootstrap 区间。|r|=1、n≤3、零方差等无法估计时保留 null 与原因，不填假区间。
- 内部保留精确 p，展示可给足够有效数字；只有数值下溢时才报告可复核上界，不一律写 p<0.001。

解释顺序为：研究设计与单位 → 效应方向和大小（95% CI）→ 统计量、df、原始/校正 p → 实际意义
→ 假设、清洗和剩余限制。CI 跨 0 写“不能排除无差异”，不写“证明无差异”；统计显著不自动等于
实际重要，实际意义需领域阈值。

## 6. 状态、复现与最终自查

- `completed`：所有目标分析有效，必需字段与证据齐全，无未解决契约、空效应区间、畸形/转换/
  高缺失等阻断项；描述统计型任务可以在明确无需推断时完成。
- `partial`：已有可复核结果，但仍有未完成分析、图表/代码失败、需确认设计或敏感性限制；
  `completion_blockers` 逐项列明。
- `failed`：没有可用统计结果；保留错误、日志和契约字段，不编造主结果。

复现证据包括参数化 `command_argv`、代码副本及哈希、case/task/原始/清洗数据哈希、依赖版本、
随机种子 20261220、实际 SQL、清洗规则和运行警告。旧图/旧表不得混入新运行。

提交前逐项核对：

1. result.json 与原始 output_contract 全部字段一致，`case_id` 匹配；
2. 每个主分析和事后比较均有方法、统计量、适用 df、p、效应值和有效 95% CI；
3. 缺失/异常/重复有规则、数量、行定位、处置和必要敏感性；
4. 描述统计、图、表、推断来自同一数据版本，单位和 n 一致；
5. `resultcheck.py --case ... --strict` 通过，或失败原因已诚实保留；
6. 代码可在新目录重跑，无凭证、缓存、预制案例答案或正式测试输出。

## 7. 资源

- `scripts/analyze_case.py`：端到端严格运行器，支持 CSV/TSV/SQLite、检查点、敏感性与证据包；
- `scripts/statskit.py`：描述统计、假设检验、效应量、CI、Tukey–Kramer、Dunn、Holm/Bonferroni；
- `scripts/resultcheck.py`：独立结构、数值、契约、自由度和哈希校验；
- `scripts/selftest.py`：可重复的数值与边界回归测试；
- `templates/result_template.json`：可解析的字段模板，填充前状态为 partial；
- `references/datasets.md`：结构字典提示，不含预制统计答案，运行时任务和字典优先。
