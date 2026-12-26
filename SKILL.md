---
name: duowen-comparability-synthesizer
description: 面向两篇及以上科研论文与比较工单（/input/comparison-workorder.json），先执行单位、实验/评测协议、数据集与划分、材料体系、目标物种及预算条件确定性等价预检，构建带精确 source_document_id、paragraph_id 与逐字原文短引的共同字段矩阵；严格分离可比子集与异质不可比研究（零异质池化），解释跨文冲突并交付中文整合报告与不超 22,528 B 的契约完备 result.json。
---

# 多篇科研论文等价门控与跨文档证据整合工作台

## 1. 适用边界与四项核心铁律

- **触发范围**：输入含两篇及以上科研文献（PDF/MD/TXT/CSV/TSV/JSON/JSONL/LaTeX/HTML/DOCX/XLSX）及 `/input/comparison-workorder.json`、`/input/case.json`，要求共同字段抽取、定量合成前可比性检定、冲突条件归因与跨文档证据整合。离线运行，不凭经验补造缺失数据。
- **前置等价门禁（零异质池化）**：定量对比前必须完成八轴等价性检验（必检六轴 `task`、`metric`、`units`、`material`、`pollutant`、`budget` 加数据集/基质 `dataset` 与划分/装置协议 `protocol`）。凡跨异质数据集或基质、不等价样本划分或装置协议、不同污染物或染料、不同预算条件或跨量纲单位（如 `%` vs `min^-1`、`%` vs `ug h^-1 mg_cat^-1`、`AUROC` vs `F1`）的文献，一律判为 `noncomparable`，**严禁合并求均值或强行排优劣**，并单独完整保留。
- **逐篇三元锚定**：每个单元格、排除依据、冲突归因与证据卡均须绑定该篇自身的 `source_document_id`、`paragraph_id`（`P001..`）与连续原文短引 `quote`（`<= 160` 字符，保留原语种与数值符号），严禁跨篇串引或改写。
- **防补零与诚实拒答**：原文未披露参数一律记 `"not_reported"`（绝不填 `0`）；零错误、零重复或零可比子集时保留诚实空数组 `[]`；若独立可读论文少于 2 篇，强制输出 `status = "insufficient_evidence"`，绝不用单篇摘要冒充多文档比较。

## 2. 三阶段五步确定性执行规程（目标 5–6 轮闭环）

运行预算：64 次请求 / 900 秒 / 单次响应 16,384 tokens。`/input` 只读，中间底稿写 `/app/work`，正式产物写 `/app/output`。
**零探路禁令**：全程**严禁**执行 `ls`、`head`、`cat`、`tail`、`find`、`grep`、`python3 -c`，**严禁**读取 `scripts/*.py`、`scripts/duowen_gate/*.py` 或对 `.pdf` 二进制文件调用 `read_file`。Shell **仅允许**调用下方阶段一与阶段三两条固定命令。

### 阶段一（第 1 轮）：工单摄取、共同字段抽取与可比性等价预检（`precheck`）
```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py precheck --input /input --work /app/work --output /app/output
```
解析 `/input/comparison-workorder.json`、`/input/case.json` 与全部语料，完成稳定段落/表行编号、重复版本与损坏 PDF 检出、七组共同字段候选提取及八轴两两等价性划分，生成紧凑中文底稿 `/app/work/precheck_dossier.md`（`<= 6.5 KB`）、完整段落账本 `/app/work/indexed_paragraphs.txt`，并在 `/app/output/` 预置 `comparison-matrix.csv`、`comparability-audit.json`、`evidence-cards.json` 与 `anomaly-report.json`。

### 阶段二（第 2–4 轮）：精读底稿并分步写出中文对比报告与 `result.json`
1. **第 2 轮（单轮并行 `read_file`）**：并行读取 `/app/work/precheck_dossier.md` 与 `/input/case.json`（仅在底稿提示长文折叠时补读 `/app/work/indexed_paragraphs.txt` 或 `/input/task.md`），无需翻读 `/app/output/*.csv`/`*.json`。
2. **第 3 轮（单独一次 `write_file` 写中文对比报告）**：写入 `/app/output/synthesis-report.md`（若 `output_contract` 指定其他 Markdown 路径则直接写该路径；切勿与 `result.json` 同轮双写防 16K 截断）。用严谨中文依次呈现：① 语料盘点与可读性诊断；② 七大共同字段逐篇对照表（含 `source_document_id`、`paragraph_id`、单位与 `not_reported`）；③ 八轴等价检定矩阵，**显式分开** `comparable_subsets` 与拒绝池化的 `noncomparable_studies`；④ 仅限可比子集内的受控定量差值对比（零异质池化）；⑤ 跨文献一致/部分一致/冲突/无法归因的条件解释；⑥ 跨文档逐字证据卡与复核边界。
3. **第 4 轮（单独一次 `write_file` 写紧凑 `result.json`）**：写入 `/app/output/result.json`（每条说明 1–2 句，原始体积 `10–18 KB`，上限 `<= 22,528 B`）：
```json
{
  "case_id": "<原样复制 /input/case.json>",
  "status": "answered | partial | insufficient_evidence | input_error",
  "summary": "<精炼中文核心结论：指明可比子集受控差值与被拦截异质研究>",
  "<其余 output_contract 根键>": "<逐项填充：comparison_matrix 每格带 source_document_id/paragraph_id/reporting_state/quote；comparable_subsets 仅含等价文献；noncomparable_studies 写清失配轴与拒绝池化理由；无错误时 processing_errors 保持 []>"
}
```

### 阶段三（第 5 轮）：非阻塞终审修复、引文核链与无损压紧（`finalize --autofix`）
```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --output /app/output --autofix
```
非阻塞终审（恒 `exit 0`）：自动提升嵌套 `output_contract` 根键、同步全部路径型产物与 `run-review.md`/`anomaly-report.json`、校准 `status` 枚举、拆解任何误混入可比子集的异质文献对、将 `not_reported` 误填的 `0` 修复回 `"not_reported"`、核验所属论文逐字引文并对 `>= 0.88` 轻度空白标点漂移无损贴合、拦截库外伪造 DOI，且无损压紧确保 `result.json <= 22,528 B`。看到返回 JSON `"ok": true` 后**立即停止一切工具调用**，输出简明中文交付摘要。

## 3. 异常降级、参考规范与离线自检

| 边界场景 | 强制处置规则 |
| --- | --- |
| 独立可读文献 `< 2` 篇或语料为空 | 严禁单篇冒充多篇对比，固定 `status = "insufficient_evidence"` 并在 `uncertainties` 写明 |
| 异质数据集、划分协议、物种或单位 | 判 `noncomparable`，拒绝定量池化，保留各篇原值、段落锚点与失配轴说明 |
| PDF 加密、损坏或无文本层扫描件 | 记入 `anomaly-report.json` 与 `uncertainties`，绝不臆测正文；其余可读文献正常对比或降级 `partial` |
| 同一论文多版本或重复副本 | 按 SHA-256 与 5-gram 重叠率自动去重，仅保留主本参与独立计数 |
| 结论矛盾但缺失关键判别条件 | 标 `unattributable_conflict`，并列双方原句与缺失条件，不强编因果 |

- 渐进参考与资产：`references/equivalence_precheck_rules.md`、`references/provenance_and_contract.md`、`assets/field_taxonomy.json`、`assets/report_outline_zh.md`。
- 离线自检：`python3 -B /skills/weekly-skill/scripts/run_skill.py --selftest`（基于 `samples/hetero_bench_case/` 合成电催化案例运行十项功能与对抗门检，非正式评测答案）。
