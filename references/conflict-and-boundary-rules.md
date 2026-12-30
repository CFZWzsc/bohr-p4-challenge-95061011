# 冲突归因分类、核验闸门与异常退路手册

## 一、五类跨文献差异与冲突归因模型

当两篇及以上论文的数值或结论存在分歧时，禁止主观判定某篇错误或强行求均值，须按可核查证据归入下列五类之一并同时保留双边原文定位：

1. **`metric_unit_incommensurability`（指标或量纲不可通约）**：表面数值差异源于指标定义或物理量纲不同（如终点去除率 `%` 与动力学常数 `min^-1`、离子电导率 `S/cm` 与面积比电阻 `ohm·cm^2`）。处置：并列展示双方原值与单位，阻断跨口径排序与合并。
2. **`sample_material_heterogeneity`（样本、材料或底物异质）**：差异源于目标污染物/染料、盐体系、主体材料或评测基准不同。处置：按底物或材料家族分层对照，拒绝跨体系外推。
3. **`methodological_condition_gap`（实验工况与方法差异）**：差异来自温度、pH、光源波长、反应时长、初始浓度、投加量或基线协议不同。处置：在每条结论后显式绑定对应工况包络。
4. **`unreported_parameter_confounding`（缺失参数混杂）**：至少一篇论文未报告关键工况或重复数 `n`，无法验证等价性。处置：将全部缺失项登记入 `uncertainty` 与 `anomaly-report.json`，暂停定量汇总。
5. **`unresolved_empirical_contradiction`（同条件未解决实证矛盾）**：六轴全面对齐后实测结果仍显著偏离（如相对差异超 15% 或方向相反）。处置：同等权重并列双方数据、样本量与双边锚点，客观标注为待复现分歧，不臆造未证实因果。

## 二、引文吸附核验与非法合并拦截闸门

- **分级原文匹配**：先在提示段落（`paragraph_id`）与提示文献（`source_document_id`）中查找精确原文子串（`1.0`）或空白归一化切片（`0.98`）；若存在轻微标点偏差，滑动窗口相似度 `>= 0.85` 时吸附回真实原文片段并同步回填精确坐标；低于 `0.85` 则标 `verified: false` 并记入 `rejected_quotes` 与 `uncertainty`。
- **非法跨异质合并拦截**：若 `agent_synthesis.json` 中的 `synthesis_groups` / `pooled_subsets` 试图对未通过六轴预检的论文对启用 `pool_quantitative: true`，合并器会保留确定性阻断判定并在 `anomaly-report.json` 中记入 `illegal_pooling_alerts`。
- **递归无损深合并**：合并 `contract_fields` 与嵌套字典时，仅以非空键补充或精炼基线结构，绝不以空容器或 `null` 覆写已有字段。

## 三、十二类异常与边界情形处置矩阵

1. **扫描件或加密 PDF**：内置四级 PDF 解析链路（PyMuPDF 静默模式 → pypdf → pdfplumber → 纯标准库 FlateDecode/BT-ET）自动识别 `scanned_no_text_layer` 与 `encrypted_pdf`；全不可读时输出 `status="insufficient_evidence"`。
2. **缺失输入目录或非法 `case.json`**：不抛未捕获异常，输出合法 `result.json`（`status="input_error"`）与退出码 `0`。
3. **空 `{}` 契约且无文献**：输出 `status="insufficient_evidence"`，绝不编造字段或结论。
4. **单篇文献不足**：工单或任务指令要求多篇比较而仅 1 篇可读时强制标 `insufficient_evidence`，拒绝单篇冒充多篇对照。
5. **工单声明文献部分缺失**：在 `document_manifest` 与矩阵 `missing_documents` 中保留缺失行，标 `status="partial"`。
6. **未附带图表/外部表格文件**：正文提及 `Figure`/`Table` 但输入无对应图像或表格文件时，登记 `unattached_visual_or_table_reference`，不伪造读图数值。
7. **正文与表格数值冲突 / 同表槽位冲突**：自动写入 `value_conflicts` 与 `table_conflicts`，供人工复核。
8. **近似重复多版本论文**：词元重合度 `>= 0.88` 自动标记 `potential_multi_version_duplicate`，防止重复计权。
9. **陌生契约键名**：按键名词尾/结构规则输出非空语义结构并记入 `uncertainty`，避免空壳占位。
10. **多形态 `output_contract`**：统一支持扁平 dict、路径型 dict、JSON Schema `properties` 及 `list[str]` / `list[dict]`。
11. **独立结构自检不通过**：`ResultSelfChecker` 检出缺键、空值或无证据论断时，自动降级为 `partial` 并在 `status_reason` 说明原因。
12. **逼近预算上限**：立即停止扩展并保留已落盘骨架，以诚实 `partial` 退出。
