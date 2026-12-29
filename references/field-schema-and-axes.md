# 七字段三态字典与六轴可比性核查细则

## 一、七组统一字段与三态取值规则

每个单元格必须同时记录 `reporting_state`、`value`、`unit` 及原文锚点（`source_document_id`、`paragraph_id`、`locator`、`verbatim_quote`）：

| 字段键名 | 抽取范围 | 常见误区与防错约束 |
|---|---|---|
| `research_object` | 目标材料、污染物/底物、样本体系与研究目的 | 保留具体晶相、盐体系或模型版本，避免泛写大类 |
| `data_source` | 数据来源、样本量 `n`、平行样/重复批次数 | 未报告时置 `value: null` + `reporting_state: "not_reported"`，禁填 `0` |
| `method_setting` | 制备方法、催化剂投加量、膜厚、模型结构或对照基线 | 区分“已测但未报告投加量”与“零投加对照组” |
| `experimental_condition` | 初始浓度、温湿度、光源波长、反应时长、循环倍率 | 完整保留量纲（如 `mg/L`、`°C`、`nm`、`min`、`A/g`） |
| `evaluation_metric` | 指标口径、数值与单位 | 严禁混淆终点百分率 `%` 与表观速率常数 `min^-1`，或混淆电导率与面积阻抗 |
| `main_conclusion` | 核心结论方向与强度 | 保留作者限定条件（如温度/光源区间），不外推为普适优劣 |
| `limitation` | 局限性及原文写明的省略/未测项 | 将 `omitted` / `not reported` 原句单独归档，不误抽为已测指标 |

三态定义：
- `reported`：原文存在可核验陈述或实测数据，`value` 非空且附带 `match_score >= 0.85` 逐字短引。
- `not_reported`：原文未提及或明确声明省略/未测，`value` 强制为 `null`（绝不用 `0` 或 `"N/A"` 猜测值替代）。
- `not_applicable`：因研究类型差异该字段结构性不适用，`value` 强制为 `null` 并注明原因。

## 二、六轴可比性前置检验映射表

定量整合前对任意两篇文献逐轴裁定：

| 工单轴 ID | 通用科研对齐维度 | `comparable` 条件 | `needs_confirmation` 条件 | `noncomparable` 阻断条件 |
|---|---|---|---|---|
| `task` | 研究设计与任务机制 | 同一机理与评价目标 | 相关子任务需人工确认边界 | 机理或任务完全不同（如暗吸附 vs 光催化） |
| `metric` | 指标定义与估计量 | 同一指标定义 | 可近似关联但口径有微差 | 指标本质不可通约（如 `%` vs `min^-1`、`S/cm` vs `ohm·cm^2`） |
| `units` | 量纲与归一化尺度 | 单位完全一致 | 同量纲可严格线性换算（如 `mS/cm` 与 `S/cm`） | 物理量纲不同或缺少换算所需摩尔质量/面积 |
| `material` | 材料、样本或人群主体 | 主体与关键修饰一致 | 同主体但晶相/孔结构/修饰不同（如锐钛矿 vs 介孔 TiO2） | 主体材料或研究人群不同（如 LLZO vs LATP） |
| `pollutant` | 目标污染物、染料或基准集 | 同一底物/染料/数据集 | 名称简写待核实 | 不同染料/污染物/基准集（如 MB vs RhB、ImageNet vs CIFAR-10） |
| `budget` | 工况包络、基线与统计基础 | 投加、温区、光源、时长与重复数一致 | 关键参数部分缺失（标记 `not_reported`） | 关键实验条件显著偏离（如 25°C vs 60°C、UV-A 60 min vs 可见光 120 min） |

**整对裁定**：任一轴 `noncomparable` → 阻断定量合并（`allow_quantitative_pooling: false`）；无阻断但存在 `needs_confirmation` 或 `not_reported` → 仅定性并列；六轴全 `comparable` → 纳入 `comparable_subsets`。
