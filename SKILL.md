---
name: paper-conflict-arbiter
description: Turn-1-complete comparability arbiter aligning papers across seven fields, gating six axes (task/metric/unit/material/pollutant/budget), attributing conflicts with verbatim anchors, and refining via lossless finalize.
---

# Paper Conflict Arbiter — 6-Axis Comparability & Conflict Synthesis

## 1. Fast 4-Step Execution Protocol (Target 4-5 Turns Total)

### Step 1 — Immediate First Action (`run`)
Run this command **IMMEDIATELY** after reading `SKILL.md` — skip inspecting `/input/*`, `SUBMISSION.md`, `references/*`, or `scripts/*` first:
```bash
python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py run --input /input --work /app/work --out /app/output
```
`run` ingests workorder, `target-fields.json`, and papers (MD/TXT/CSV/TSV/JSON/HTML/DOCX/XLSX/PDF; `*.example.*` excluded), audits 6 axes, and immediately writes:
1. Complete `status="answered"` `/app/output/result.json` (`<= 19 KB`, all declared `output_contract` keys ordered and non-null);
2. All 6 companions in `/app/output/`: `comparison-matrix.csv`, `comparability-audit.json`, `evidence-cards.json`, `synthesis-report.md`, `anomaly-report.json`, `run-review.md`;
3. Compact `/app/work/la4_workorder_manifest.md` (`<= 6.5 KB`, loaded untruncated in 1 call) with `output_contract`, 7-field baseline, 6-axis verdicts, full passages (`<= 4 KB` corpora), and copy-ready template.

### Step 2 — One Read (`/app/work/la4_workorder_manifest.md`)
Read **ONLY** `/app/work/la4_workorder_manifest.md` — it already inlines `output_contract` descriptions, Turn-1 extracted 7-field values, 6-axis verdicts, and full untruncated passages for small corpora (`<= 4 KB`).
- **HARD 6-TURN BUDGET — ZERO PEEKING**: Your VERY NEXT tool call after reading `/app/work/la4_workorder_manifest.md` MUST be `write_file("/app/work/la4_enrichment.json")`! Never inspect `/input/case.json`, `/input/*.md`, `/app/output/result.json`, or `/app/output/evidence-cards.json` — `run_skill.py` already enforces the full `output_contract` and 7-field evidence cards automatically.

### Step 3 — One Concise Write (`/app/work/la4_enrichment.json`, `<= 10,000 B`)
Write `/app/work/la4_enrichment.json` ONCE (concise JSON with short 1-line values, `synthesis_markdown` omitted or `<= 900 B`; any file `<= 10,000 B` is accepted immediately — NEVER trim, measure bytes, or rewrite after writing; run Step 4 `finalize --autofix` on the very next turn!).
- **Single-document shortcut**: When `Papers: 1/1`, set `"pairwise_comparability": []`, `"conflict_attribution": []` and write directly from the inlined `[DOC_ID:pNNN]` passages in the manifest!
- Turn-1 + `finalize --autofix` ALREADY renders full `synthesis-report.md` and auto-compacts `result.json <= 19 KB`; keep `"synthesis_markdown"` empty (`""`) or `<= 900 B` addendum, 2-4 concise items/array:
```json
{
  "executive_summary": "<concise synthesis separating comparable subgroups from refused exclusions>",
  "common_field_refinements": [
    {"source_document_id": "<DOC_ID>", "field": "<7-field>", "reporting_state": "reported|not_reported|ambiguous", "value": "<val|null>", "unit": "<unit>", "condition": "<ctx>", "paragraph_id": "p001", "quote": "<verbatim>"}
  ],
  "pairwise_comparability": [
    {
      "doc_a": "<A>", "doc_b": "<B>",
      "verdict": "directly_comparable|conditionally_comparable_after_normalization|non_comparable_apples_to_oranges",
      "axis_assessment": {"task": "aligned|conditional|divergent", "metric": "...", "unit": "...", "material": "...", "pollutant": "...", "budget": "..."},
      "normalization_applied_or_refused": "<1-line conversion rule or refusal rationale>",
      "pooling_permitted": false
    }
  ],
  "conflict_attribution": [
    {
      "documents_compared": ["<A>", "<B>"],
      "consistency_status": "consistent|partial_agreement|conflict|unattributable_conflict",
      "driving_axes": ["metric", "unit", "pollutant"],
      "attribution_category": "<one of 6 conflict classes below>",
      "condition_deltas": ["<delta>"],
      "explanation": "<1-line root-cause attribution naming driving axes>",
      "evidence": [{"source_document_id": "<A>", "paragraph_id": "p002", "quote": "<verbatim>"}]
    }
  ],
  "claims": [{"text": "<1-line scoped claim>", "kind": "reported|inferred", "evidence": [{"source_document_id": "<DOC_ID>", "paragraph_id": "p003", "quote": "<verbatim>"}]}],
  "uncertainties": [{"kind": "<gap>", "item": "<doc|axis>", "detail": "<1-line detail>", "resolution": "<guardrail>"}],
  "synthesis_markdown": ""
}
```
Include only refined cells in `common_field_refinements` (Step 1 populates baseline 7-field cells).

### Step 4 — Finalize & Stop Immediately (`finalize --autofix`)
```bash
python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py finalize --autofix --input /input --work /app/work --out /app/output
```
Verifies verbatim quotes, blocks cross-axis pooling, enforces `not_reported -> null`, merges `/app/work/la4_enrichment.json` (losslessly preserving Step-1 baseline if absent/malformed), refreshes all 7 `/app/output/` deliverables (`result.json <= 19 KB`), and prints `"contract_verified": true`, `"all_6_companions_written": true`, `"next_action": "DONE_STOP_NOW..."`. **STOP IMMEDIATELY** and return a concise answer (zero follow-up tool calls).

## 2. Scope, Six-Axis Gate, Seven Fields & Guardrails

- **Single-paper rule**: Workorders declaring `>= 2` papers with `< 2` readable papers emit `insufficient_evidence`. Single-material non-multi-doc cases emit `answered` with `single_document_scope`.
- **Non-pooling rule**: Refuse pooling across unlike catalysts, crystal phases, dyes, analytes, datasets, or incommensurable units (`%` vs `min^-1` or `mA/cm2`). Keep omissions as `not_reported` (`value=null`, never `0`).
- **Conflict classes**: `metric_unit_incommensurability`, `sample_material_heterogeneity`, `methodological_condition_gap`, `unreported_parameter_confounding`, `unresolved_empirical_contradiction`, `aligned_within_comparable_axes`.

| Axis | Directly Comparable | Conditional / Normalization | Hard Non-Comparable (Refuse) |
|---|---|---|---|
| `task` | Same reaction/benchmark | Documented variant | Different reaction/benchmark |
| `metric` | Same KPI definition | Derivable equivalent KPI | Distinct KPIs (`%` vs `k_app`) |
| `unit` | Same unit & denominator | Same dimension (`s^-1`/`min^-1`) | Incommensurable (`%` vs `mA/cm2`) |
| `material` | Same base/phase family | Same base + dopant | Distinct base or crystal phase |
| `pollutant` | Same dye/analyte/dataset | Canonicalized alias | Distinct dyes/products/datasets |
| `budget` | Aligned load/electrolyte/time | Non-overlapping aux param | Divergent electrolyte/potential/time |

- **Seven fields**: `object_or_material`, `pollutant_or_target`, `dataset_or_sample`, `method_and_protocol`, `experimental_conditions_and_budget`, `metric_and_units`, `main_finding_and_limitations`.
- **Contract & edge cases**: Path slots emit `{"type":"path","value":"<file>"}`; PDFs fall back (`fitz`->`pypdf`->`pdfplumber`->stdlib); missing files keep `MISSING_DOCUMENT` rows; duplicates (`>= 0.88`) & table conflicts log in `anomaly-report.json`; all CLI actions exit `0` cleanly with sanitized paths.
