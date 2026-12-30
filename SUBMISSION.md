# 提交说明：多文献协同对照、六轴可比性门禁与可复核整合引擎

## 好任务

科研综述与方案选型里最隐蔽的失真，并非漏读某段文字，而是把口径并不相通的论文数值强行排进同一张对比栏：一篇报告终点百分率，另一篇只给表观速率常数；两项工作更换了目标染料、盐体系、测试温区或基准数据集，甚至省略投加量与平行样次数 `n`。如果不先核验条件可比性就把数值并列汇总，整份跨文结论都会失去复现依据。本作品围绕科研阅读中的“对得齐、填得准、说得清、查得回”四大痛点，构建可离线复跑、逐格可回溯、诚实保留缺失与不可比边界的多文档对照与整合技能。

## 好作品

本包采用纯标准库零强制依赖的五模块引擎（`scripts/doc_synthesis_lab/` + 入口 `scripts/run_skill_safe.py`），并配套机器可读字段字典、输出政策资产、三份细则手册及合成演示包，形成清晰的两阶段协同闭环：

- **全格式语料与锚点摄取（`corpus_loader.py`）**：递归扫描输入目录，兼容 Markdown、TXT、PDF（四级降级链：静默 PyMuPDF → pypdf → pdfplumber → 纯标准库 FlateDecode/BT-ET，并识别扫描件与加密文件）、CSV/TSV、JSON/JSONL、XML、HTML、TeX、BibTeX/RIS、DOCX/XLSX（含纯标准库压缩包 XML 兜底）；严格按 `comparison-workorder.json` 多种别名绑定官方 `source_document_id`，自动警报多版本重复文献，并提供 `>= 0.85` 逐字原句吸附核验器。
- **七字段三态抽取与六轴门禁（`matrix_comparator.py`）**：逐篇抽取研究客体、样本来源、方法设置、实验工况、评价指标、主要结论与局限性七大字段组，强制区分 `reported`、`not_reported`（`value=null`，杜绝补零）与 `not_applicable`；定量整合前审查 `task`、`metric`、`units`、`material`、`pollutant`、`budget` 六轴，划分可汇总等价子集 `comparable_subsets`、生成逐篇纳入/排除登记表 `pooling_inclusion_exclusion`，并将差异归入五类冲突归因模型。
- **表格定位、目标字段与覆盖审计（`table_and_field_auditor.py`）**：提取 Markdown 管道表与 CSV/TSV 表格的精确行列号坐标，同步支持 `/input/target-fields.json` 与工单自定义字段的逐项抽取，自动检出同表冲突与正文-表格数值分歧，输出真实阅读覆盖度 `coverage`、须守恒锚点集与独立结构自检器。
- **多形态契约路由与紧凑封包（`synthesis_packager.py`）**：统一适配扁平字典、路径对象、JSON Schema `properties` 及数组形态 `output_contract`，在 `result.json` 字节 0 优先排布契约键；支持通过 `--agent-json` 递归无损合入 Agent 领域研判、拦截非法跨异质合并并同步更新 `anomaly-report.json` 计数，同时写出 `comparison-matrix.{json,md,csv}`、`comparability-audit.json`、`evidence-cards.json`、`conflict-analysis.json`、`synthesis-report.md`、`run-review.md` 与 `anomaly-report.json`，并将主结果稳定压缩在 19.5 KB 以内。

**使用方式**：
1. 预检取证：`python3 -B scripts/run_skill_safe.py --input /input --work /app/work --out /app/output`
2. 审阅速查单 `/app/work/stage_brief.md` 与 `agent_tasks.json` 后撰写 `/app/work/agent_synthesis.json`
3. 校验合并：`python3 -B scripts/run_skill_safe.py --input /input --work /app/work --out /app/output --agent-json /app/work/agent_synthesis.json`
4. 离线自检：`python3 -B scripts/run_skill_safe.py --selftest`

## 好效果

所有正式案例由平台在隔离环境中统一对比基础 Agent 与加载技能的 Agent，本说明不臆造任何基准分值。离线自检与多场景合成验证确认了四项可核查能力：

- **异质合并硬阻断**：在固态电解质（LLZO-PEO `S/cm` @ 25°C vs LATP-PVDF `ohm·cm^2` @ 60°C）与光催化跨染料（MB `%` vs RhB `min^-1`）合成样例中，100% 准确阻断跨口径、跨底物与跨温区合并，且当 Agent 判断文件试图强行合并不可比论文对时自动触发 `illegal_pooling_blocked` 告警。
- **三态诚实与表格交叉核验**：显式省略和隐式缺失条件均以 `not_reported` + `value=null` 保留，零误填 `0`；正文与表格数值冲突在 `anomaly-report.json` 中自动留痕并带单元格坐标。
- **高密度低轮次闭环**：`<= 6 KB` 速查单与 `agent_tasks.json` 将精确官方 ID、段落号与六轴预检一次性递交 Agent，配合词边界 19.5 KB 封包护栏（已通过 18 篇大语料内联契约压测）与四态容错（缺失/空输入/单篇拒答/扫描件 PDF 均退出码 `0`），显著降低返工与超预算风险。

---

## 提交包结构清单

| 路径 | 职责 |
|---|---|
| `SKILL.md` | 技能操作指南：触发边界、运行时契约路由表、四轮工作流、七字段/六轴/冲突规则、质量闸门与异常处置矩阵 |
| `scripts/run_skill_safe.py` | 确定性主入口与多场景离线 `--selftest` |
| `scripts/doc_synthesis_lab/` | 五个洁净室核心模块（`schema_models` / `corpus_loader` / `matrix_comparator` / `table_and_field_auditor` / `synthesis_packager`） |
| `assets/` | 机器可读 `field-dictionary.json` 与 `output-policy.json` |
| `references/` | 字段与六轴细则、冲突与异常手册、契约与工作流规范 |
| `examples/` | 合成演示包 `demo-case/`（含 `agent_synthesis.example.json`）及 `quickstart.md` |
| `environment/resources.yaml` | 运行环境、依赖回退链与交付物清单 |
| `LICENSE` | MIT 开源许可协议 |
