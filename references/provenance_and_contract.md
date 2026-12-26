# 逐篇来源锚定、动态契约映射与体积压紧规范

## 1. 单元格级三元溯源纪律

每一条共同字段记录、可比性排除理由、冲突归因与证据卡片，必须同时绑定所属论文的三个定位要素：

1. `source_document_id`：优先采用 `/input/comparison-workorder.json` 声明的标准文档 ID；工单未声明的补充语料按文件名确定性分配唯一 ID，严禁混用或留空。
2. `paragraph_id`：严格引用阶段一生成的稳定段落/表行锚点（`P001`、`P002`……），严禁臆造行号。
3. `quote`（或 `verbatim_quote`）：必须是从该 `source_document_id` 对应原文中**原样截取的连续片段**（建议 `<= 160` 字符，保留原语种、数字与单位符号），严禁跨句删节拼接、严禁翻译改写、严禁把 A 论文原句挂到 B 论文名下。

## 2. 未报告项（`not_reported`）与异常留痕铁律

- **防补零铁律**：当某篇论文未测量或未交代催化剂负载量、空白对照、置信区间、特定时间点转化率等字段时，`reporting_state` 必须标为 `"not_reported"`，`value` 记 `"not_reported"`，**严禁填 `0`、`0.0` 或估算均值**。
- **诚实空数组**：当运行全程无解析错误（`processing_errors`）、无重复多版本文件（`duplicate_documents`）或无满足条件的可比子集（`comparable_subsets`）时，保留诚实空数组 `[]`，不得编造凑数记录。
- **多版本与解析异常**：阶段一对同哈希或高文本重叠（5-gram Jaccard `>= 0.84`）文档标记多版本告警，对损坏、加密或无文本层扫描 PDF 登记至 `/app/output/anomaly-report.json` 与 `uncertainties`。

## 3. 动态运行时契约（`output_contract`）全兼容映射

评测平台在运行时通过 `/input/case.json` 注入 `output_contract`（支持字典或字段列表两种形态）。阶段三 `finalize --autofix` 执行以下非破坏性保障：

- **根层键完整覆盖**：自动将误放入 `contract_fields`、`data`、`outputs` 等嵌套容器的契约键提升至 `result.json` 顶层，并保留原样 `case_id`。
- **路径型交付物同步**：凡契约声明 `{"type": "path", "value": "<relpath>"}` 的键，确保 `/app/output/<relpath>` 真实存在且非空，同时同步落盘 `synthesis-report.md`、`comparison-matrix.csv`、`comparability-audit.json`、`evidence-cards.json`、`anomaly-report.json` 与 `run-review.md`。
- **状态枚举对齐**：优先匹配契约显式声明的 `status` 枚举；默认严格归一化至 `answered`（`>= 2` 篇可读且核验完备）、`partial`（存在部分损坏/缺失语料但主体可比）、`insufficient_evidence`（可读语料 `< 2` 篇）或 `input_error`（输入契约缺失/损坏且无可读语料）。

## 4. `<= 22,528 B`（22 KiB）分层无损压紧机制

为防止超大 JSON 导致评测解析超时或截断，阶段三对 `/app/output/result.json` 执行五级渐进压紧（恒返回 `exit 0`）：
1. 紧凑 JSON 分隔符序列化（零信息损失）；
2. 去重顶层与子对象间的重复镜像列表；
3. 对超长自由叙述字段按句界截断并指引查阅同目录完整 `synthesis-report.md`；
4. 在词边界收敛过长引文前缀（仍保持 100% 原文连续子串可核验）；
5. 严格锁死顶层全部 `output_contract` 键、`case_id`、`status`、`source_document_id` 与 `paragraph_id` 零丢失。
