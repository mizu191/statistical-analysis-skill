# 固定案例数据字典参考（Reference data dictionaries）

> **重要**：以下字典来自 UCI 公开数据集描述，仅作**背景参考**，帮助 Agent 识别
> 字段语义与单位。**运行时以 `/input/case.json` 与 `task.md` 中提供的实际数据字典
> 为最高依据**；若两者冲突，以运行时材料为准，并在结果中注明。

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
| Age | 龄期 | 天 (day) | |
| Concrete compressive strength（或 strength） | 抗压强度 | MPa | 目标变量 |

已知特性（用于自检，非预制答案）：
- 原始数据中存在约 **25 行完全重复**（去重是本题「重复记录」的典型考查点）。
- 无缺失值；全部连续变量。强度范围约 2.3–82.6 MPa，均值约 35.8 MPa。
- 若任务比较龄期组（如早龄期 vs 标准 28 天 vs 长龄期），分组后先检验正态性与
  方差齐性，再选 t 检验/Welch/非参数或 ANOVA。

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

已知特性（自检用）：
- 无缺失、无精确重复行；三组等样本量（50/50/50）。
- 花瓣长度组均值约：setosa 1.46、versicolor 4.26、virginica 5.55 cm；
  单因素 ANOVA F(2,147) ≈ 1180，η² ≈ 0.94（极强效应）。
- 典型任务：跨物种比较某一特征（描述统计 + 假设检验 + 效应量 + 置信区间 + 解释）。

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

已知特性（自检用）：
- 无缺失、无精确重复行。
- 酒精含量组均值约：class1 13.74、class2 12.28、class3 13.15 % vol；
  单因素 ANOVA F(2,175) ≈ 135，η² ≈ 0.61（大效应）。
- 典型任务：跨品种比较某一化学特征。

## 使用建议

1. 先按 §3.0 读运行时数据字典，确认列名、单位、类型；本文件列名只是常见拼写
   （如 `superplastic` vs `superplasticizer`、`class` vs `species`），**以实际为准**。
2. 数值字段若被读成字符串（如数据库 TEXT 列），先显式转换并记录规则。
3. 任何"已知特性"只用于**交叉自检**（算出来的数字与量级是否一致），不得当作
   预制答案写入 result.json。
