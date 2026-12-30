# 动态运行时契约适配、两阶段合并与交付规范

## 一、运行时 `output_contract` 的四种合法形态

正式评测时，`/input/case.json` 中的 `output_contract` 只在运行时下发，可能采用以下任一形态，`ContractAdapter.parse_contract()` 均会自动兼容：

1. **扁平键值说明**：`{"comparison_matrix": "对比矩阵说明", "uncertainties": "不确定项"}`
2. **路径型交付对象**：`{"comparison_matrix": {"type": "path"}, "synthesis_report": {"type": "path"}}`，脚本自动映射至规范连字符单文件并输出 `{"type": "path", "value": "<filename>"}`。
3. **JSON Schema 包装**：`{"type": "object", "properties": {"result": {...}, "evidence": {...}}}`，自动解包 `properties` 下的真实键名。
4. **数组形式**：`["result", "evidence"]` 或 `[{"name": "comparison_matrix", "description": "..."}]`，依次读取 `name` / `key` / `field` / `id`。

## 二、字节 0 优先排布与防重复护栏

- **字节 0 契约键置顶**：`result.json` 顶层先输出 `case_id`、`status`，紧接着按声明顺序输出 `output_contract` 全部键，随后追加过程审计与交付清单，避免评测解析器在截断预览时遗漏主字段。
- **零双份不确定性键**：当 `output_contract` 已声明 `uncertainties` 时，不再额外追加同义键 `uncertainty`，且 `anomaly-report.json` 中的 `counts.uncertainties_logged` 在合并与自检完成后再行统计，保证计数 100% 一致。
- **19,500 B 紧凑护栏**：面对 5–20 篇大型内联契约语料，封包器采用六级词边界压缩策略（绝不中途截断单词、绝不在逐字引文末尾添加 `...`），在保留全部 `document_ids`、计数与 `full_artifact` 指针的前提下确保 `result.json <= 19,500 B`。

## 三、两阶段协同与 `agent_tasks.json` / `agent_synthesis.json`

1. **阶段一（确定性基线）**：执行 `run_skill_safe.py --input /input --work /app/work --out /app/output`，产出 `/app/work/stage_brief.md`（`<= 6 KB`）、`/app/work/corpus_manifest.json`、`/app/work/agent_tasks.json` 及完整确定性交付件。
2. **阶段二（领域研判）**：执行 Agent 结合 `case.json` 与 `stage_brief.md`，一次性写出 `/app/work/agent_synthesis.json`，其中 `claims` / `answers` / `contract_fields` 的每条 `quote` 均取自连续原文片段。
3. **阶段三（校验合并与自检）**：执行 `run_skill_safe.py --input /input --work /app/work --out /app/output --agent-json /app/work/agent_synthesis.json`：
   - 对全部 `quote` 执行 `>= 0.85` 逐字吸附核验，低于阈值则标 `verified: false` 并记入 `rejected_quotes` 与 `uncertainty`；
   - 自动回填采用 `claims` 的 `kind`、`source_id`、`source_document_id` 与 `location`；
   - 拦截试图定量合并不可比论文对的 `synthesis_groups`（`illegal_pooling_blocked`）；
   - 执行 `ResultSelfChecker` 结构自检，任一硬性缺损自动降级为 `partial`。

## 四、可复核与可复用交付清单

| 文件名 | 格式 | 用途与复用价值 |
|---|---|---|
| `result.json` | JSON | 动态契约主交付（`<= 19.5 KB`），供平台与自动化脚本直接校验 |
| `comparison-matrix.json` | JSON | 全量七字段三态对照矩阵（附可选自定义目标字段与缺失文献行） |
| `comparison-matrix.md` | Markdown | 人类审阅用七字段对照表，每行带定位与逐字短引 |
| `comparison-matrix.csv` | CSV | 电子表格与统计脚本直接复用的规范化长表，便于后续追加新论文 |
| `comparability-audit.json` | JSON | 六轴两两裁定、等价子集 `comparable_subsets` 与 `pooling_inclusion_exclusion` 登记表 |
| `evidence-cards.json` | JSON | 逐篇去重段落锚点证据卡片，支持跨轮次与跨团队共享 |
| `conflict-analysis.json` | JSON | 五类冲突归因、双方原始指标/工况位置与双边逐字依据 |
| `synthesis-report.md` | Markdown | 主题综合报告（含子集纳入/排除表、六轴详单、表格核对与不确定性汇总） |
| `run-review.md` | Markdown | 人类复核用证据索引、文档覆盖度与 Agent 合并审计摘要 |
| `anomaly-report.json` | JSON | `self_reported: true` 异常自报（状态计数、未报告单元格、表格/正文冲突与阻断对） |
