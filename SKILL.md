---
name: multidoc-synthesis-matrix
description: 面向两篇及以上科研文献与比较工单的跨文档对齐与证据整合技能；构建七字段三态对照矩阵、实施六轴可比性门禁、执行冲突归因并保留逐字原文锚点，绝不跨异质体系或量纲强行汇总。
---

# 多文献协同对照与可比性门禁操作指南

## 一、定位与触发边界

多篇研究同一议题的论文，数字表面接近并不代表可以直接并列排名或定量合并：任务机理、评价指标、物理量纲、主体材料、目标底物/数据集或实验工况任一维度失配，都会导致虚假比较。本技能依次完成全语料清点、七字段三态抽取、六轴可比性门禁与五类冲突归因，交付可逐格回溯原文且便于后续追加新论文的对照矩阵、证据卡与审计报告。

- **应触发**：输入包含两篇及以上科研文献与比较工单（或目标字段清单），要求共同字段抽取、条件对齐、可比性核查、冲突解释或受控证据整合。
- **仅诊断边界**：若指令仅要求诊断可比性或评估整合可行性，只交付六轴核查清单与冲突归因表（含字段、各文条件、差异点、裁定与原文依据），严禁定量合并或宣称已完成数值综合。
- **不触发红线**：仅有单篇可读论文却要求多篇对照（单篇总结不等于多文档对比），或指令试图将不同染料、材料、数据集、指标定义或不可换算量纲强行合并至同一结论列。

## 二、动态运行时契约与语义路由

评测时 `/input/case.json` 是唯一权威契约来源，键名与形态均在运行时下发，严禁硬编码样例字段或留空占位。主输出 `/app/output/result.json` 须在字节 0 优先排布 `case_id`、`status` 与 `output_contract` 声明的全部键，且严格控制在 `<= 19,500 B`：

1. **多形态契约兼容**：统一解析扁平字典（`{"key": "说明"}`）、路径对象（`{"key": {"type": "path"}}`）、JSON Schema 包装（`{"properties": {...}}`）以及数组（`["key"]` 或 `[{"name": "...", "description": "..."}]`）。
2. **路径与内联分流**：路径型键输出 `{"type": "path", "value": "<单份连字符规范文件名>"}`，绝不生成下划线副本；内联型键按语义路由填入非空实质结构，杜绝 `null` 占位。
3. **契约键语义路由优先级**（靠前规则优先命中，避免泛化误配）：

| 键名关键词 | 路由语义 | 承载内容与结构约束 |
|---|---|---|
| `provenance_and_changes`, `change`, `modification`, `history` | `change_log` | 读入文献、段落切分、表格核对与合并审计记录（优先于 `provenance`） |
| `editable_source` | `editable_sources` | 实际读取文件、解析后端与可读状态（优先于泛化 `source`） |
| `evidence_map`, `content_map`, `page_evidence_map` | `evidence_map` | 卡片/论断到官方 ID、`paragraph_id` 与逐字原句的映射 |
| `comparison_matrix`, `matrix`, `comparison_field` | `matrix` | 七字段三态对照矩阵、缺失文献行及显式未报告条件 |
| `target_field` | `target_fields` | 存在 `target-fields.json` 或工单自定义字段时按 `field_id` 作答 |
| `comparab`, `audit`, `alignment`, `subset`, `pooling` | `audit` | 六轴两两裁定、`comparable_subsets` 与纳入/排除登记表 |
| `card` | `cards` | 跨文献独立证据卡片（含工况包络、缺失项与去重段落锚点） |
| `conflict`, `discrepanc`, `contradict` | `conflicts` | 五类冲突归因、双方原始指标/工况对照及双边逐字依据 |
| `uncertain`, `exception`, `limit`, `open_question`, `human_review`, `gap`, `anomaly` | `uncertainties` | 结构化条目（`kind`/`item`/`detail`/`resolution`），不重复输出双份键 |
| `unanswered`, `unanswered_parts` | `unanswered` | 材料无法支撑的问题与缺口明细及人工接管建议 |
| `coverage`, `scope`, `read_scope` | `coverage` | 真实打开的 `files_read`、`paragraphs_read`、章节清单与 `not_read` |
| `preserved`, `retained`, `unchanged` | `preserved` | 原样守恒的数字、单位、引文编号与图表编号锚点 |
| `evidence`, `anchor`, `locator`, `provenance`, `sources` | `evidence` | 去重全语料逐字证据（官方 ID + 段落号 + 定位 + 原句） |
| `claim`, `conclusion`, `finding` / `answer`, `qa` | `claims` / `answers` | 带 `kind`、`source_id`、`location` 与逐字 `evidence` 的论断/问答 |
| `report`, `synthes`, `deliverable`, `summary`, `result` | `report` / `result_overview` | 综合报告正文或紧凑总览，明示可比子集与拒合并边界 |

4. **四值状态枚举**：`status` 仅取 `answered` / `partial` / `insufficient_evidence` / `input_error`。两篇及以上文献已完成六轴裁定且自检通过标 `answered`（“不可比”属有效科学结论，勿惯性标 `partial`）；要求多篇对照而仅 1 篇可读标 `insufficient_evidence`；部分声明文献缺失或自检不过标 `partial`。

## 三、四轮高效工作流与防探源纪律

单案例预算 64 轮请求、900 秒、每次响应 16,384 tokens。执行期间**严禁**阅读或 `grep` 本包 `scripts/*.py`，**严禁**运行 `--help`、`python3 -c` 探针或自建临时 `.py` 文件，也**严禁**对二进制 `.pdf` 调用 `read_file`：

### 第 1 轮：运行确定性取证与六轴预检
```bash
python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --input /input --work /app/work --out /app/output
```
递归读取全部语料（Markdown/TXT/PDF/CSV/TSV/JSON/JSONL/XML/HTML/TeX/BibTeX/RIS/DOCX/XLSX），解析表格坐标、七字段矩阵与六轴预检，生成 `/app/work/stage_brief.md`（`<= 6 KB`）、`corpus_manifest.json`、`agent_tasks.json` 及初版 `/app/output/` 交付件（先落合法骨架抗超时）。

### 第 2 轮：并行读取契约、工单与速查单
同轮并行读取 `/input/case.json` 与 `/app/work/stage_brief.md`（若有 `/input/comparison-workorder.json`、`/input/task.md` 或 `/input/target-fields.json` 一并读入）。确认全部官方 `source_document_id`、哈希摘要、精确 `paragraph_id`、连续逐字原句、`output_contract` 键名与表格冲突线索。

### 第 3 轮：一次写入领域研判 `/app/work/agent_synthesis.json`
直接复制速查单中的精确 `source_document_id`、`paragraph_id` 与连续逐字 `quote`（不加 `...` 省略号、不改写数字单位）；深合并不会抹除基线嵌套字典：
```json
{
  "case_id": "<与 case.json 原样一致>",
  "summary": "<精炼概括可比子集结论、阻断轴及拒合并依据>",
  "claims": [{"text": "<带工况限定的发现或冲突结论>", "kind": "reported", "evidence": [{"source_document_id": "<官方ID>", "paragraph_id": "P001", "quote": "<连续逐字原句>"}]}],
  "answers": [{"question": "<工单问题>", "answer": "<基于可比子集作答并注明不可比与未报告项>", "evidence": [{"source_document_id": "<官方ID>", "paragraph_id": "P001", "quote": "<连续逐字原句>"}]}],
  "deliverable": "<综合报告或矩阵审校要点>",
  "contract_fields": {"<非路径契约键名>": "<仅补充需深化的实质结构，禁填 null 或空容器>"},
  "uncertainties": [{"kind": "explicit_not_reported_condition", "item": "<文献与缺失项>", "detail": "<客观说明>", "resolution": "<保留 null 或分列呈现>"}]
}
```

### 第 4 轮：校验合并并直接收尾
```bash
python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --input /input --work /app/work --out /app/output --agent-json /app/work/agent_synthesis.json
```
确认终端紧凑 JSON 满足 `status` 准确、`rejected_quotes == 0`、`illegal_pooling_blocked == 0`、`result_bytes <= 19500` 后立即结束汇报（无需回读 `result.json`）；若 `rejected_quotes > 0`，修正引文后重跑一次。离线自检命令：`python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --selftest`。

## 四、七字段三态字典、六轴门禁与冲突归因

1. **七组统一字段**（清点全语料版本与哈希，每篇成行）：
   - `research_object`（研究客体与体系）、`data_source`（样本来源与重复数 `n`）；
   - `method_setting`（材料/投加量/协议基线）、`experimental_condition`（浓度/温区/pH/光源/时长/循环）；
   - `evaluation_metric`（主指标、数值与单位）、`main_conclusion`（结论方向与限定语）、`limitation`（局限及省略项）。
   - 若输入附 `target-fields.json` 或工单自定义字段，同步按 `field_id` 抽取并交叉校对正文与表格单元格。
2. **三态严格隔离**：
   - `reported`：附官方 ID + `paragraph_id` + `locator` + 连续逐字 `verbatim_quote`（`<= 300` 字符）；
   - `not_reported`：原文未提或明示省略，恒置 `value = null`（严禁填 `0` 或猜测）；
   - `not_applicable`：结构性不适用，恒置 `value = null` 并注明原因。
3. **六轴可比性门禁与纳入/排除登记**：
   - `task`（任务与机理一致）、`metric`（指标定义通约，`%` 与 `min^-1`、电导率与面积阻抗不可混比）；
   - `units`（量纲一致或具确定线性换算，换算项标 `needs_confirmation`）；
   - `material`（主体材料一致，晶相/修饰差异标 `needs_confirmation`）；
   - `pollutant`（目标底物/染料/盐体系/基准集一致，跨染料或跨数据集坚决 `noncomparable`）；
   - `budget`（投加量、浓度、温区、pH、光源、时长与重复数 `n` 对齐）。
   - 任一轴 `noncomparable` 即阻断定量合并；含 `needs_confirmation`/`not_reported` 仅定性并列；仅六轴全 `comparable` 的等价子集允许定量综合，并在 `pooling_inclusion_exclusion` 登记每篇纳入或排除依据。
4. **五类冲突归因**（双边锚点、不臆造因果）：
   - `metric_unit_incommensurability`（指标/量纲不可通约）；
   - `sample_material_heterogeneity`（底物/材料异质）；
   - `methodological_condition_gap`（实验工况差异）；
   - `unreported_parameter_confounding`（缺失参数混杂）；
   - `unresolved_empirical_contradiction`（六轴对齐后仍显著分歧的实证矛盾）。

## 五、规范交付清单与六项质量闸门

`/app/output/` 单份连字符命名落盘：
- `result.json`（主契约交付，`<= 19.5 KB`）与 `run-review.md`（人类复核证据索引）；
- `comparison-matrix.json` / `comparison-matrix.md` / `comparison-matrix.csv`（可复算与追加新论文）；
- `comparability-audit.json`、`evidence-cards.json`、`conflict-analysis.json`、`synthesis-report.md`；
- `anomaly-report.json`（`self_reported: true`，含状态计数、未报告单元格、正文-表格冲突与阻断对）。

提交前逐条核查：
1. `result.json` 含全部契约键且非空、`case_id` 原样、字节 `<= 19,500 B`；
2. 每篇语料均入矩阵并带精确 `source_document_id` + `paragraph_id`；
3. 六轴逐对有裁定与依据，不可比项独立保留未合并；
4. 数值与论断对应连续逐字原句，未报告恒为 `not_reported`/`null`；
5. 无跨染料/材料/数据集/量纲强行合并，可比子集具纳入/排除记录；
6. 缺口、表格冲突与阻断对已同步入 `uncertainty`/`uncertainties` 与 `anomaly-report.json`，且与自检 `status` 一致。

## 六、异常边界处置表与已知限制

| 异常或边界情形 | 正确处置与退路 |
|---|---|
| 扫描件 PDF 无文本层或加密 | 标 `scanned_no_text_layer`/`encrypted_pdf`；OCR 结果标推断，全不可读标 `insufficient_evidence` |
| 工单文献缺失或损坏 | 矩阵保留缺失行并记 `missing_document`；余下多篇可读标 `partial`，不足两篇标 `insufficient_evidence` |
| 契约键陌生或无说明 | 按词尾/结构规则输出非空语义结构并记入 `uncertainty`，绝不留 `null` |
| 文献超长或局部未读 | `coverage` 如实列已读范围与 `not_read` 原因，不虚报覆盖 |
| 仅一篇可读但要求多篇对比 | 保留单篇抽取并显式拒答多篇对照，标 `insufficient_evidence` |
| 指标单位同但底物/材料异 | 判 `noncomparable` 并写差异依据，阻断数值合并 |
| 某字段全部文献均未报告 | 每篇记 `not_reported`/`null`，结论写“材料未报告”，禁填 `0` |
| 工单缺失或自定义字段不全 | 仍扫描全部语料完成七字段与六轴审计，缺失信息记入 `uncertainty` |
| 正文与表格冲突或同表冲突 | 双方原值与行列坐标入 `anomaly-report.json`（`value_conflicts`/`table_conflicts`）与 `uncertainty` |
| 多版本重复论文 | 重合度 `>= 0.88` 自动标 `potential_multi_version_duplicate`，合并前防重复计权 |
| 接近 64 轮 / 900 秒预算 | 停止扩展，保存已验证成果并标 `partial` |
| 内部脚本异常 | 顶层捕获并写出合法 `result.json`（`input_error`），退出码 `0` |

**已知限制与参考索引**：纯离线确定性运行，不联网、不引入随机性、不依错误标签补造数据；材料未找到一律写入 `uncertainty`；严禁编造数字/引文与自我评分。进阶细则见 `references/field-schema-and-axes.md`、`references/conflict-and-boundary-rules.md`、`references/contract-and-workflow-guide.md`、`assets/field-dictionary.json`、`assets/output-policy.json` 及 `examples/quickstart.md`。
