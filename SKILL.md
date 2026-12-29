---
name: multidoc-synthesis-matrix
description: 面向两篇及以上科研文献与比较工单，构建七字段三态对照矩阵、执行六轴可比性前置门禁、完成冲突归因与逐字锚点核验的整合工作流。
---

# 多文献协同对照与可比性门禁指南

本技能用于跨论文证据整合：清点 `/input` 全部文献并绑定工单官方 `source_document_id`，抽取七组统一字段，先通过六轴可比性前置门禁划分可汇总子集与阻断清单，再交付可逐格回溯原文的紧凑结果包。

## 防循环执行纪律（严格 4 轮收敛）

- **禁止内部源码探测**：执行任务期间**严禁**读取、搜索或 `grep` 技能包内的 `scripts/*.py`、`references/*.md`、`SUBMISSION.md`、`environment/resources.yaml` 或示例文件；**严禁**运行 `--help`、`python3 -c` 探测脚本或新建临时 `.py` 文件。
- **第 1 轮（直接取证与预检）**：立即运行一次主脚本生成 `/app/work/stage_brief.md`（≤ 6 KB）与全套确定性产物：
  ```bash
  python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --input /input --work /app/work --out /app/output
  ```
- **第 2 轮（并行读取输入与速查单）**：同轮仅 `read_file` `/input/case.json`、`/app/work/stage_brief.md`（以及 `/input/comparison-workorder.json`、`/input/task.md` 若存在）。速查单已提炼全部文本/PDF 官方 ID、段落号、逐字原句与六轴预检，勿对二进制 `.pdf` 调 `read_file`。
- **第 3 轮（一次写入判断文件）**：直接写 `/app/work/agent_synthesis.json`（深度合并不会抹除已有嵌套字典；每条 `quote` 须直接复制速查单连续逐字片段，不加省略号）：
  ```json
  {
    "case_id": "<与 case.json 原样一致>",
    "summary": "<概括可比子集、阻断轴与拒绝跨异质合并的依据>",
    "claims": [{"text": "<核心发现或冲突结论>", "evidence": [{"source_document_id": "<官方ID>", "paragraph_id": "P001", "quote": "<连续逐字原句>"}]}],
    "answers": [{"question": "<工单问题>", "answer": "<带工况边界的回答>", "evidence": [{"source_document_id": "<官方ID>", "paragraph_id": "P001", "quote": "<连续逐字原句>"}]}],
    "contract_fields": {"<非路径契约键>": "<仅补充需精炼的实质结构>"},
    "uncertainties": [{"kind": "explicit_not_reported_condition", "item": "<对象>", "detail": "<缺失或不可比明细>", "resolution": "<保留 null 或分列呈现>"}]
  }
  ```
- **第 4 轮（合并并直接收尾）**：运行无损合并命令：
  ```bash
  python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --input /input --work /app/work --out /app/output --agent-json /app/work/agent_synthesis.json
  ```
  核对终端紧凑 JSON（`<= 2 KB`）确认 `status` 准确、`rejected_quotes == 0`、`result_bytes <= 19500` 后**立即结束汇报**，无需回读 `result.json`（如需离线诊断可单独执行 `run_skill_safe.py --selftest`）。

## 运行时契约与产物边界

- `/app/output/result.json` 严格控制在 `<= 19,500 B`，顶层必须完整覆盖 `/input/case.json` 中 `output_contract` 全部键与原样 `case_id`，并内置顶层 `conflict_attribution`、`noncomparable_conditions`、`evidence`、`uncertainty`、`verification`、`deliverables`。
- 路径型契约键（`{"type": "path"}`）按 `{"type": "path", "value": "<单份规范文件名>"}` 输出，绝不生成连字符与下划线重复文件。
- 合法状态枚举：`answered` / `partial` / `insufficient_evidence` / `input_error`。两篇及以上文献已完成六轴裁定应标 `answered`（不可比本身属于有效科学结论，勿默认 `partial`）；任务要求多篇对比但仅 1 篇可读时必须标 `insufficient_evidence`。

## 七组字段、三态隔离与六轴门禁

- **七组统一字段**：`research_object`（研究客体与体系）、`data_source`（样本/介质来源与重复次数 `n`）、`method_setting`（材料/投加量/协议基线）、`experimental_condition`（浓度/温区/光源/时长/循环）、`evaluation_metric`（指标定义、数值与单位）、`main_conclusion`（结论方向与限定语）、`limitation`（原文省略/未测与局限子句）。
- **三态诚实隔离**：`reported`（带 `source_document_id` + `paragraph_id` + `locator` + `>= 0.85` 逐字 `verbatim_quote`） vs `not_reported`（`value` 恒为 `null`，严禁填 `0` 或猜测） vs `not_applicable`（`value` 恒为 `null`）。显式省略的每项子条件与未附带图表引用均登记至 `uncertainty` 与 `anomaly-report.json`。
- **六轴可比性前置门禁**：
  1. `task`：研究任务与实验机制一致。
  2. `metric`：评价指标定义可通约（终点 `%` 不等于速率常数 `min^-1`，电导率不等于面积阻抗）。
  3. `units`：物理量纲一致或存在确定换算。
  4. `material`：主体材料/人群体系一致（同主体不同晶相或修饰判 `needs_confirmation`）。
  5. `pollutant`：目标污染物/染料/盐体系/基准集一致（跨染料或跨数据集坚决判 `noncomparable` 阻断合并）。
  6. `budget`：投加量、浓度、温区、光源波长、反应时长、基线与重复数 `n` 均对齐。
- **裁定与五类冲突归因**：任一轴 `noncomparable` 阻断定量合并；存在 `needs_confirmation`/`not_reported` 仅作定性对照；六轴皆 `comparable` 方可进入 `comparable_subsets`。冲突按 `metric_unit_incommensurability`、`sample_material_heterogeneity`、`methodological_condition_gap`、`unreported_parameter_confounding` 与 `unresolved_empirical_contradiction` 归类。

## 规范交付清单与异常护栏

- 规范单份文件：`result.json`、`comparison-matrix.json`、`comparison-matrix.md`、`comparability-audit.json`、`evidence-cards.json`、`conflict-analysis.json`、`synthesis-report.md`、`anomaly-report.json`。
- 缺失文件、空契约或无文本层扫描 PDF 均如实落盘合法 `result.json`（退出码 `0`）；高重叠多版本重复文献自动标警；单案例预算 64 轮 / 900 秒 / 16384 tokens。
