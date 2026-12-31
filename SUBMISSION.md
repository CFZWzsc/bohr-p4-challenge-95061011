# 作品说明：`paper-conflict-arbiter` 跨论文六维可比性裁决与分歧归因技能

## 好任务

在科研综述与多文献综合分析中，最隐蔽的错误并非遗漏单篇摘要，而是忽略实验口径差异后直接横向排榜或做均值合并：例如不同研究分别报告终点百分率、表观一级速率常数或局部电流密度，或采用异质晶相催化剂、不同目标污染物、不同电解液与光照预算，同时省略催化剂载量、暗吸附时间或重复次数。若缺乏“先核验六维可比性、再决定归并或拒并、并对冲突给出原文锚定归因”的闭环流程，跨文献结论就难以复核。本作品针对多文档比较与整合中的字段统一、可比性门控、分歧溯源与未报告项诚实保留四个核心痛点设计。

## 好作品

本作品采用 **首轮完整直出 + 三步无损精修（`run -> la4_enrichment.json -> finalize --autofix`）洁净室架构**，由统一命令行入口 `/skills/weekly-skill/scripts/run_skill.py` 与纯标准库引擎 `scripts/lit_arbiter/`（`la4_types.py`、`la4_ingest.py`、`la4_axes.py`、`la4_pack.py`、`la4_selftest.py`）协同大模型领域推理完成高时效交付：

1. **第一步：首轮独立完整基线（`run`）**：自动识别多种输入拓扑（`/input/case.json`、`/input/input.json`、嵌套目录、`--case`）及 `/input/comparison-workorder.json`、`target-fields.json`，自动排除模板示例 JSON，解析 Markdown/TXT/PDF（可选后端受控降级至标准库解析）/DOCX/XLSX/CSV/TSV/JSON/HTML/TeX 语料，提取表格行列坐标并筛查正文-表格数值分歧与高重合度多版本文稿；同时完成七字段提取、六轴（`task / metric / unit / material / pollutant / budget`）可比性门控、最大可比团划分与原文锚定冲突归因，**首轮即直接输出完整终态 `status="answered"` 的 `/app/output/result.json`（`<= 19 KB`）与全部 6 份伴生交付件**（`comparison-matrix.csv`、`comparability-audit.json`、`evidence-cards.json`、`synthesis-report.md`、`anomaly-report.json`、`run-review.md`），并同步生成内含六轴裁决、核验引文与单文件模板的 `<= 4.2 KB` 精简清单 `/app/work/la4_workorder_manifest.md`。
2. **第二步：单读清单 + 单写精修文件（`/app/work/la4_enrichment.json`）**：智能体仅读取 `/app/work/la4_workorder_manifest.md`，依清单模板一次写出单份紧凑精修文件 `/app/work/la4_enrichment.json`（`<= 9.5 KB`，涵盖三级可比性复核、驱动轴冲突归因、带条件限定结论、未报告缺口及直接并入 `synthesis-report.md` 的 `synthesis_markdown` 深度综述）。
3. **第三步：无损核验与立即收敛（`finalize --autofix`）**：逐条核验大模型引文是否在对应论文中逐字连续存在（零省略号）、硬拦截跨越不可比轴的违规混算、强制所有 `not_reported` 保持 `null` 而非填零、保护路径型及结构化契约槽位不被字符串覆盖、清除主机路径与占位符残留；**若精修文件缺失、为空或 JSON 损坏，则 100% 无损保留首轮完整的 `status="answered"` `result.json` 与全部伴生交付件并安全退出（exit 0）**，打印 `"next_action": "DONE_STOP_NOW"` 立即收敛。

## 好效果

正式案例表现与增益由评测平台在固定案例上对比基础 Agent 与加载本 Skill 的 Agent 统一产生，本文不杜撰评测分数。离线自检（`/skills/weekly-skill/scripts/run_skill.py --selftest`）与合成多论文压测验证了全链路行为：
- 首轮 `run` 独立运行即可一次性产出完整 `status="answered"` 的 `result.json`、全部 6 份伴生交付件与含精修模板的 `<= 4.2 KB` 清单，显著压缩交互轮次；
- 终轮 `finalize --autofix` 在精修文件缺失或损坏时无损保留首轮全部交付件；在提供 `/app/work/la4_enrichment.json` 时成功合并 `synthesis_markdown` 深度综述、拦截跨催化剂/产物/单位违规混算并拒收跨篇错配引文；
- 单篇多文档工单诚实输出 `insufficient_evidence`，单篇常规阅读演示案例正确输出 `answered` 与 `single_document_scope`，损坏 PDF 与缺失目录均零崩溃退出（exit 0）。

## 资源清单

| 路径 | 职责 |
|---|---|
| `SKILL.md` | 开放环境无关的快通协议（`run -> la4_enrichment.json -> finalize --autofix`）、六轴裁决规则、六类冲突归因与动态契约路由说明 |
| `scripts/run_skill.py` | 统一非阻塞 CLI 入口（`run`、`finalize --autofix`、`--selftest`） |
| `scripts/lit_arbiter/la4_*.py` | 五个洁净室标准库模块（类型清洗、多格式摄取与分块、七字段与六轴核验、基线与无损合并封装、离线自检） |
| `assets/` | 字段/六轴/三级可比性词表（`schema_taxonomy.json`）与预算及无损合并规则（`verification_rules.json`） |
| `references/` | 六维可比性与冲突归因指南、三步契约路由说明 |
| `examples/` | 三篇合成电催化 CO2RR 演示集与快速上手说明 |
| `environment/` | 运行环境清单（`resources.yaml`、`runtime.txt`） |
