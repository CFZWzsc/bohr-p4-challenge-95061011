# Three-Step Turn-1-Complete Artifacts & Dynamic `output_contract` Routing Guide

## 1. Supported Input Topologies

`/skills/weekly-skill/scripts/run_skill.py` resolves case descriptors and corpus materials across four runtime layouts:
1. `/input/case.json` with sibling or nested corpus papers plus optional `comparison-workorder.json` and `target-fields.json`.
2. `/input/input.json` (with external files or inline embedded `documents` / `papers` arrays).
3. Nested case trees such as `environment/cases/C01/input.json` under `--input`.
4. Explicit `--case <path/to/case.json>` paired with `--out <dir_or_result.json>`.

Template and example files (`*.example.*`, `*.template.*`, and template JSON artifacts) are automatically excluded from paper ingestion.

## 2. Workspace `/app/work/la4_*` Artifacts (`run -> la4_enrichment.json -> finalize --autofix`)

| Artifact | Producer | Budget | Role |
|---|---|---|---|
| `/app/work/la4_workorder_manifest.md` | Step 1 (`run`) | `<= 6,500 B` | Case inventory, contract keys, 6-axis verdicts, full inlined passages for small corpora (`<= 4 KB`), copy-ready `la4_enrichment.json` template |
| `/app/work/la4_paper_chunk_01.md`.. | Step 1 (`run`) | `<= 6,000 B` each | Full untruncated workorder + paper paragraphs tagged `[DOC_ID:pNNN]` (read only if manifest trims long text) |
| `/app/work/la4_arbiter_ctx.json` | Step 1 (`run`) | compact JSON | Deterministic Step-1 index for finalize continuity |
| `/app/work/la4_enrichment.json` | Step 3 (`write_file`, optional) | `<= 10,000 B` | Single-file domain enrichment: executive summary, field refinements, 6-axis verdicts, conflict attribution, scoped claims, uncertainties, and optional `<= 900 B` `synthesis_markdown` addendum |

## 3. Contract Materialization, Anti-Clobber & Lossless Fallback

- `output_contract` formats supported: flat dict, `{"type": "path"}` dict, JSON Schema `properties`, or key list.
- Path-typed slots emit `{"type": "path", "value": "<canonical-deliverable>"}` pointing to real files under `/app/output/` (`comparison-matrix.csv`, `comparability-audit.json`, `evidence-cards.json`, `synthesis-report.md`, `anomaly-report.json`, `run-review.md`).
- Step 1 (`run`) immediately writes complete `status="answered"` `/app/output/result.json` (`100..19,000 B`) and all 6 companion deliverables.
- Finalize (`finalize --autofix`) protects path-typed, dict, and list contract slots against plain-string clobbering, merges `/app/work/la4_enrichment.json` (including `synthesis_markdown` -> `/app/output/synthesis-report.md`), preserves the complete Step-1 baseline byte-for-byte intact if optional enrichment is absent, empty, or malformed JSON, and exits `0` cleanly with `"next_action": "DONE_STOP_NOW"`.
