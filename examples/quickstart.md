# Quickstart：五分钟离线运行合成示例

> 本指南使用 `examples/demo-case/` 中合成的固态电解质对照包（LLZO-PEO vs LATP-PVDF）演示完整接口与两阶段合并流程，并非正式评测案例或官方结论。

## 第 1 步：运行离线多场景自检

```bash
python3 -B scripts/run_skill_safe.py --selftest
```

该自检会在隔离临时目录依次验证：常规多文献对照、三态 `null` 隔离、无损 `--agent-json` 合并与伪引文拒收、非法跨异质合并拦截、数组/JSON Schema 动态契约适配、表格-正文冲突检出、5 篇与 18 篇内联大语料 `<= 19,500 B` 压缩，以及缺失/空输入/单篇不足/扫描件 PDF 四类边界退路。

## 第 2 步：阶段一预检（生成速查单与完整确定性交付件）

```bash
python3 -B scripts/run_skill_safe.py \
  --input examples/demo-case \
  --work /tmp/demo_work \
  --out /tmp/demo_out
```

输出文件：
- `/tmp/demo_work/stage_brief.md`（`<= 6 KB`）：官方 `source_document_id`（`SSE-LLZO-2025A`、`SSE-LATP-2025B`）、段落号、逐字短引与六轴预检摘要；
- `/tmp/demo_work/agent_tasks.json`：运行时契约键语义、待回答问题与锚点目录；
- `/tmp/demo_out/`：`result.json`、`comparison-matrix.{json,md,csv}`、`comparability-audit.json`、`evidence-cards.json`、`conflict-analysis.json`、`synthesis-report.md`、`run-review.md` 与 `anomaly-report.json`。

## 第 3 步：阶段二无损合并示例判断文件

参照模板 `examples/demo-case/agent_synthesis.example.json` 编写领域判断并运行：

```bash
python3 -B scripts/run_skill_safe.py \
  --input examples/demo-case \
  --work /tmp/demo_work \
  --out /tmp/demo_out \
  --agent-json examples/demo-case/agent_synthesis.example.json
```

核对终端紧凑输出满足 `"status":"answered"`、`"agent_json_adopted":true`、`"rejected_quotes":0`、`"illegal_pooling_blocked":0` 且 `"result_bytes" <= 19500`。

## 复用到自有论文集合

将自有文献（Markdown / PDF / CSV / JSON / DOCX / XLSX 等）与按 `examples/demo-case/comparison-workorder.json` 编写的工单置于同一目录，重复第 2–3 步即可生成可直接在电子表格中打开的 `comparison-matrix.csv` 与全套审计文件。
