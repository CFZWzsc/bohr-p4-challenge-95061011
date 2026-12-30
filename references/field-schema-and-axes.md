# 七字段三态字典、表格坐标与六轴可比性细则

## 一、七组统一字段与三态取值约束

每格同时记录 `reporting_state`、`value`、`unit` 与原文定位（`source_document_id`、`paragraph_id`、`locator`、`verbatim_quote`），确保任何读者都能回溯到具体论文段落：

| 字段键名 | 抽取范围 | 常见误区与防错约束 |
|---|---|---|
| `research_object` | 目标材料、污染物/底物、样本体系与研究问题 | 保留具体晶相、盐体系、模型或人群特征，避免泛写大类 |
| `data_source` | 数据来源、样本量 `n`、平行样与重复批次数 | 未报告时置 `value: null` + `reporting_state: "not_reported"`，严禁填 `0` |
| `method_setting` | 制备方法、催化剂投加量、膜厚、协议或对照基线 | 区分“实验未报告投加量”与“零投加空白对照” |
| `experimental_condition` | 初始浓度、温湿度、pH、光源波长、反应时长、循环倍率 | 完整随值保留物理量纲（如 `mg/L`、`°C`、`nm`、`min`、`A/g`） |
| `evaluation_metric` | 主指标定义、实测数值、统计量与单位 | 严禁混淆终点百分率 `%` 与速率常数 `min^-1`，或电导率与面积阻抗 |
| `main_conclusion` | 核心结论方向、效应强度与限定语 | 保留作者工况包络，不外推为普适优劣排序 |
| `limitation` | 局限性及原文明确声明的省略/未测条件 | 将 `omitted` / `not reported` 子句单独拆条归档，避免误抽为实测值 |

三态定义与自定义目标字段：
- **`reported`**：原文可逐字核验的陈述或实测数据，`value` 非空且附 `>= 0.85` 逐字短引。
- **`not_reported`**：原文未提及或明确省略，`value` 强制为 `null`（绝不用 `0` 或 `"N/A"` 猜测值替代）。
- **`not_applicable`**：因研究类型不同而结构性不适用，`value` 强制为 `null` 并写明原因。
- **自定义目标字段与表格定位**：当输入附带 `target-fields.json` 或工单自定义 `fields` 时，按 `field_id` 逐项输出 `reported` / `not_reported` / `source_conflict` / `extraction_failed`；对 Markdown 管道表与 CSV/TSV 表格保留 `table_id`、`row_index`、`column_index`、`column_name` 与 `line_start` 坐标，并自动核查同表冲突与正文-表格数值冲突。

## 二、六轴可比性前置门禁与量纲换算表

定量整合前对每对文献逐轴判定，并将每篇论文写入 `pooling_inclusion_exclusion` 登记表：

| 工单轴 ID | 通用对齐维度 | `comparable` 条件 | `needs_confirmation` 条件 | `noncomparable` 阻断条件 |
|---|---|---|---|---|
| `task` | 研究设计与机理 | 同一科学任务与机理类别 | 相关子任务边界待人工核实 | 任务或机理本质不同（如暗吸附 vs 光催化、力学 vs 电化学） |
| `metric` | 评价指标定义 | 同一主指标估计量定义 | 口径接近但计算细节微差 | 指标定义不可通约（如 `%` vs `min^-1`、`S/cm` vs `ohm·cm^2`） |
| `units` | 量纲与归一化尺度 | 物理单位完全一致 | 同物理量纲且存在确定线性换算（如 `mS/cm` 与 `S/cm`、`min` 与 `h`、`MPa` 与 `GPa`） | 量纲不同或缺少换算所需摩尔质量/截面积 |
| `material` | 材料、体系或人群 | 主体与关键修饰一致 | 同主体但晶相、孔道或修饰不同（如锐钛矿 vs 介孔 TiO2） | 主体材料、电解质或研究人群不同（如 LLZO vs LATP） |
| `pollutant` | 底物、染料或基准集 | 同一底物、污染物或数据集 | 缩写或版本待进一步核实 | 不同污染物/染料/基准集（如 MB vs RhB、ImageNet vs CIFAR-10） |
| `budget` | 工况包络与统计基础 | 投加量、浓度、温区、pH、光源、时长与重复数一致 | 关键工况在至少一篇缺失（`not_reported`） | 关键工况显著偏离（如 25°C vs 60°C、UV-A 60 min vs 可见光 120 min、pH 差 > 0.5） |

**整对裁定规则**：任一轴 `noncomparable` → 阻断定量合并（`allow_quantitative_pooling: false`）；无阻断但含 `needs_confirmation` / `not_reported` → 仅作定性对照；仅六轴全 `comparable` 的等价极大团方可进入 `comparable_subsets` 实施定量综合。
