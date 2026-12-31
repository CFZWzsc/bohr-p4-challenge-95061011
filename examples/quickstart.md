# Quickstart (Offline Synthetic CO2RR Demo)

The files under `examples/demo-case/` provide an offline synthetic three-paper CO2 electroreduction example illustrating the fast `run -> la4_enrichment.json -> finalize --autofix` workflow (not an official evaluation case).

## 1. Step 1 — Execute Turn-1 Complete Baseline (`run`)

```bash
python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py run \
  --input /skills/weekly-skill/examples/demo-case \
  --work /tmp/la4_demo_work \
  --out /tmp/la4_demo_out
```

This immediately writes a complete `status="answered"` `/tmp/la4_demo_out/result.json` (`<= 19 KB`), all 6 companion deliverables (`comparison-matrix.csv`, `comparability-audit.json`, `evidence-cards.json`, `synthesis-report.md`, `anomaly-report.json`, `run-review.md`), and `/tmp/la4_demo_work/la4_workorder_manifest.md` (`<= 4.2 KB`) with the copy-ready `la4_enrichment.json` template.

## 2. Step 2 & 3 — Read Manifest & Write `/tmp/la4_demo_work/la4_enrichment.json` (`<= 9,500 B`)

Read `/tmp/la4_demo_work/la4_workorder_manifest.md` and write ONE concise `/tmp/la4_demo_work/la4_enrichment.json` matching its copy-ready JSON template (including `executive_summary`, `pairwise_comparability`, `conflict_attribution`, `claims`, `uncertainties`, and `synthesis_markdown`).

## 3. Step 4 — Lossless Finalize (`finalize --autofix`)

```bash
python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py finalize --autofix \
  --input /skills/weekly-skill/examples/demo-case \
  --work /tmp/la4_demo_work \
  --out /tmp/la4_demo_out
```

Step 4 verifies every verbatim quote, blocks illegal cross-axis pooling, merges `/tmp/la4_demo_work/la4_enrichment.json` cleanly (or retains the complete Turn-1 baseline intact if absent/malformed), and prints `DONE_STOP_NOW`.

## 4. Run Offline Selftest Suite

```bash
python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py --selftest
```
