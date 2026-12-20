# 固定案例数据字典参考（Reference data dictionaries）

> **重要**：以下字典来自 UCI 公开数据集描述，仅作**背景参考**，帮助 Agent 识别
> 字段语义、单位与结构。**运行时以 `/input/case.json` 与 `task.md` 中提供的实际
> 数据字典为最高依据**；若两者冲突，以运行时材料为准，并在结果中注明。
>
> 本文**不提供任何统计结论**（均值、p 值、效应量等均须由 Agent 按 SKILL.md 在
> 实际数据上计算）。运行时数据可能与原始公开版本不同（例如被注入缺失值、异常值
> 或重复记录），因此务必按 SKILL.md 的必做清单检查**实际读入的数据**，不要用
> 本文件的结构描述替代实测。

## 1. Concrete（混凝土抗压强度，UCI，1030 行）

来源：I-Cheng Yeh, "Modeling of strength of high performance concrete using
artificial neural networks", Cement and Concrete Research, 1998。1030 个样本，
8 个配料/养护特征 + 1 个目标变量，全部数值型。

| 字段 | 含义 | 单位 | 备注 |
|---|---|---|---|
| Cement | 水泥用量 | kg/m³ | |
| Blast Furnace Slag（或 slag） | 高炉矿渣 | kg/m³ | |
| Fly Ash（或 ash） | 粉煤灰 | kg/m³ | |
| Water | 用水量 | kg/m³ | |
| Superplasticizer（或 superplastic） | 高效减水剂 | kg/m³ | |
| Coarse Aggregate（或 coarseagg） | 粗骨料 | kg/m³ | |
| Fine Aggregate（或 fineagg） | 细骨料 | kg/m³ | |
| Age | 龄期 | 天 (day) | 常见分组变量（早龄期/28 天/长龄期） |
| Concrete compressive strength（或 strength） | 抗压强度 | MPa | 目标变量 |

结构提示：原始公开版本存在**部分完全重复的行**（去重是「重复记录」的典型考查点）；
是否仍有重复、以及是否有缺失/异常，须以实际读入数据为准，逐项实测并报告。

## 2. Iris（鸢尾花，UCI/Fisher，150 行，bezdek 变体）

来源：R. A. Fisher 经典数据；UCI 仓库的 `iris.data` 常署名 Bezdek。150 样本，
3 个物种各 50 个，4 个连续特征 + 1 个分类标签。

| 字段 | 含义 | 单位 | 备注 |
|---|---|---|---|
| sepal length | 萼片长度 | cm | |
| sepal width | 萼片宽度 | cm | |
| petal length | 花瓣长度 | cm | |
| petal width | 花瓣宽度 | cm | |
| species / class | 物种 | 分类 | setosa / versicolor / virginica，各 50 |

结构提示：三组等样本量（50/50/50）。任务可要求跨物种比较一个或多个明确指定的特征（描述统计 +
假设检验 + 效应量 + 置信区间 + 解释）；应逐项写入分析计划，不按区分度高低自行删减。

## 3. Wine（葡萄酒化学分析，UCI，178 行）

来源：UCI Wine 数据集，意大利同一产区三种栽培品种（cultivar）的化学分析。
178 样本，13 个连续化学特征 + 1 个分类标签。

| 字段 | 含义 | 单位 | 备注 |
|---|---|---|---|
| alcohol | 酒精 | % vol | |
| malic_acid | 苹果酸 | g/L | |
| ash | 灰分 | g/L | |
| alcalinity_of_ash | 灰分碱度 | —（UCI 未给标准单位） | 单位需按运行时字典确认 |
| magnesium | 镁 | mg/L | |
| total_phenols | 总酚 | — | 单位需按运行时字典确认 |
| flavanoids | 类黄酮 | mg/L | |
| nonflavanoid_phenols | 非类黄酮酚 | mg/L | |
| proanthocyanins | 原花青素 | mg/L | |
| color_intensity | 颜色强度 | 吸光度 | |
| hue | 色调 | — | |
| od280_od315 | OD280/OD315（稀释葡萄酒） | — | |
| proline | 脯氨酸 | mg/L | |
| class / cultivar | 品种 | 分类 | UCI 为 1/2/3（59/71/48）；sklearn 为 0/1/2 |

结构提示：三组样本量 59/71/48。按任务明确要求跨品种比较一个或多个化学特征；注意 UCI 与
sklearn 的类别编码可能不同（1/2/3 vs 0/1/2），以实际数据字典为准。

## 使用建议

1. 先按 SKILL.md §0–1 读运行时数据字典，确认列名、单位、类型；本文件列名只是
   常见拼写（如 `superplastic` vs `superplasticizer`、`class` vs `species`），
   **以实际为准**。
2. 数值字段若被读成字符串（如数据库 TEXT 列），先显式转换并记录规则。
3. 对实际数据执行缺失值 / 异常值 / 重复记录检查，结果写入 `result.json` 的
   `data_quality`，不要以本文件的结构描述代替实测。
