# statistical-analysis Skill（统计分析与结果解读）

把「科研数据分析」做成可复核的最小流程：从带缺失值、异常值、重复记录和字段语义
不清的数据，走到能写进报告、可被第三方复算的结论。

## 这个 Skill 解决什么

Agent 或统计工具几分钟就能算出一串数字，问题往往出在数字之外：缺失值被当 0、
异常值静默进入均值、重复记录让样本量虚增、三组塞进两样本 t 检验、只报 p 值不报
效应量与区间、代码换台机器就报错、数据库字段单位与类型没人交代。本 Skill 用一套
**可检查的规则**把这些坑逐一堵住。

## 文件结构

```
SKILL.md                      # 主文档：必做清单、铁律、11 步工作流、方法决策表、完整示例
scripts/statskit.py           # 规范实现（numpy+scipy）：描述/清洗/假设/检验/效应量/区间/Tukey HSD
scripts/selftest.py           # 自检：27 项数值与边界检查（python scripts/selftest.py）
references/datasets.md        # 三个固定案例（Concrete/Iris/Wine）数据字典参考（无统计结论）
templates/result_template.json# result.json 结构模板
requirements.txt              # 依赖（numpy>=1.24, scipy>=1.10）
README.md                     # 本文件
```

## 调用方式

- **触发**：任务涉及描述统计、组间/配对比较、推断统计、效应量、置信区间、结果
  解释或数据清洗（缺失/异常/重复/数据库字段）时，加载本 Skill 并按其流程执行。
- **输入**：任务说明 + 数据字典 + 数据文件（CSV / SQLite / 其他），以及输出契约
  `output_contract`（若有）。
- **输出**：`result.json`（含 `case_id` + 全部 output_contract 字段 + 状态/来源/
  不确定性/变更记录），以及清洗表、图表、代码、日志、规则表等可复算证据。

## 关键方法与口径

- **清洗**：缺失值不当 0、不静默删除；异常值（1.5×IQR / |z|>3）先报告再决定；
  重复记录先报数再去重。
- **假设检验**：正态性用 Shapiro-Wilk（n<50）/Anderson-Darling 等；方差齐性用
  Levene（默认，稳健）。先检验、后选方法，结果写入报告。
- **方法选择**：两独立组 → Student t / Welch t / Mann-Whitney U；配对 → paired t /
  Wilcoxon；≥3 组 → ANOVA / Welch ANOVA / Kruskal-Wallis + 校正后的事后比较。
- **效应量与区间**：Cohen's d / Hedges g / η² / ω² / rank-biserial r / Cramér's V，
  每个都给 95% CI 与方向；结论区分统计显著与实际意义。
- **可复现**：代码 + 版本 + 种子 + 数据 sha256 + 清洗规则表 + 日志。

## 适用场景与限制

- **适用**：样本来自观测/实验记录，需要"组间是否有差异、差异多大、结论多确定"的
  报告；数据结构为数值/分类/日期，含缺失、异常、重复、字段语义问题。
- **不适用**：实验方案设计、样本量/功效估算、论文正文写作；字段单位/语义完全
  无法确认且任务不提供依据时，应追问或显式声明假设，而非硬算。

## 失败处理

样本量不足（组内 n<2）、组内方差为零、缺失比例过高、假设不成立、数据库连接失败
等情形，SKILL.md §5 给出对应处置：如实报告、降级为描述统计或非参数方法、`status=
partial/failed` 并写明缺失，绝不编造。

## 最小调用示例（示意，非正式案例结果）

```python
# 见 SKILL.md §7；示意输入与接口，实际数值以正式案例为准
from scripts.statskit import compare_two, describe, iqr_outliers, normality
```

## 自查方法

1. `python scripts/selftest.py`：27 项数值与边界检查，全过才算环境与函数可用。
2. 复算性检查：固定种子与版本后重跑，所有统计量应逐位一致。
3. 完整性检查：每个 p 值旁是否有效应量、自由度、95% CI 与解释；result.json 是否
   含 `case_id`、`data_quality`、`descriptive`、`assumptions`、`inference`、
   `effect_size`、`confidence_intervals`、`interpretation` 等全部字段。
4. 方法匹配检查：推断方法是否与正态性/方差齐性判定一致（如 Levene p<0.05 且
   max/min 组标准差比 >2 → 用 Welch，而非标准 ANOVA）。

## 已验证（本地测试记录）

- 数值正确性：Iris 花瓣长度三组 Levene p=3.1e-8（方差不齐）→ 正确路由 Welch's
  ANOVA；Wine 酒精三组 → one-way ANOVA F(2,175)≈135、η²≈0.61；Concrete 检出 25 行
  完全重复、去重 1030→1005。
- 三次测试通过：`selftest.py` 27 项、工作流仿真 17 项、其余路径（相关/配对/SQLite/
  边界）13 项，共 57 项检查全过。
- SQLite 陷阱已覆盖：空串 `''` 不是 NULL，`COUNT(列)` 会误计，须显式排除。
