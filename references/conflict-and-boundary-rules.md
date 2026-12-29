# 冲突归因分类与异常边界处置手册

## 一、五类跨文献差异与冲突归因

当两篇及以上文献的结论或数值表现不一致时，严禁简单判定某篇“错误”或直接取均值，而应按证据链归入以下类别之一：

1. **`metric_unit_incommensurability`（指标或量纲不可通约）**：表面数值差异源于指标定义或单位维度不同（例如终点去除率 `%` 与准一级动力学常数 `min^-1`，或离子电导率 `S/cm` 与面积比电阻 `ohm·cm^2`）。处置：并列呈现原值与单位，阻断跨口径排序。
2. **`sample_material_heterogeneity`（样本、材料或底物异质）**：差异可归因于目标污染物/染料、盐体系、晶相或测试数据集不同。处置：分底物或分材料家族独立讨论。
3. **`methodological_condition_gap`（方法与实验工况差异）**：差异来自温度、光源波长、反应时长、初始浓度、投加量或基线设置不同。处置：在结论中显式绑定各自工况包络。
4. **`unreported_parameter_confounding`（未报告参数混杂）**：至少一篇文献缺失关键工况或重复次数 `n`，导致无法确认是否在同等条件下测试。处置：将缺失字段登记于 `uncertainty` 并暂停定量综合。
5. **`unresolved_empirical_contradiction`（同条件未解决实证矛盾）**：六轴全面对齐后实测结果仍出现显著背离（如相对偏差超过 15% 或结论方向相反）。处置：同等权重并列双方原值、样本量与逐字锚点，明确标注为待复现实验分歧。

## 二、逐字引文核验与 `--agent-json` 合并规则

- **精确匹配优先**：首先在提示段落（`paragraph_id`）和提示文献（`source_document_id`）内执行精确原文切片匹配（`match_score = 1.0`），其次执行空白归一化原文还原（`0.98`）。
- **严格 `>= 0.85` 吸附门槛**：若 Agent 撰写引文含轻微标点或截断偏差，滑动窗口相似度达到 `>= 0.85` 时自动吸附回真实原文片段并同步修正 `source_document_id` 与 `paragraph_id`；低于 `0.85` 的引文标记 `verified: false` 并记入 `rejected_quotes` 与 `uncertainty`，绝不静默篡改为无关句子。
- **无损深度合并**：合并 `contract_fields` 及嵌套对象时，仅用非空 Agent 键补充或覆盖基线键，绝不把基线字典覆写为空字典或占位字符串。

## 三、边界与异常情形处置清单

- **扫描件 PDF 无文本层**：内置解析器标注 `issue: "scanned_no_text_layer"`，若全部文献不可读则输出 `status: "insufficient_evidence"`，绝不依文件名或标签编造内容。
- **单篇文献不足**：工单声明 `>= 2` 篇或任务要求多篇对比而实际仅 1 篇可读时，强制返回 `status: "insufficient_evidence"`，拒绝以单篇摘要冒充多篇对照。
- **多版本/重复文献**：词元集合重合度 `>= 0.88` 时自动标记 `potential_multi_version_duplicate`，防止同一论文不同版本被重复计权。
- **缺失或空输入**：输入路径不存在时输出 `status: "input_error"`；空 `{}` 契约且无文献时输出 `status: "insufficient_evidence"`，均返回合法 JSON 与退出码 `0`。
